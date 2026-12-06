"""Advance a deterministic store-and-forward transmission replay."""
from wiretide.gates.eligibility import eligibility

from .agenda import Agenda
from .egress import Egress
from .journal import Journal, window_data


class Replay:
    def __init__(self, scenario):
        self.scenario = scenario
        self.agenda = Agenda()
        self.journal = Journal()
        self.egresses = {name: Egress(port, self.journal)
                         for name, port in scenario.ports.items()}
        self.beats = []
        for frame in scenario.frames:
            self.agenda.arrive(frame.release, frame, 0)

    def _beat_snapshot(self, stamp, arrivals, ready, event_slice):
        ports = {}
        for name, egress in self.egresses.items():
            active = egress.active
            ports[name] = {
                'free_at': egress.free_at,
                'active': None if active is None else {
                    'class': active[0], 'start': active[1], 'end': active[2],
                    'frame': active[3]},
                'queues': {str(kind): {'head': queue.head()[0].id if queue.head() else None,
                                       'used': queue.used, 'depth': len(queue.items)}
                           for kind, queue in egress.queues.items()},
                'meters': {str(kind): {'credit': meter.credit, 'mode': meter.mode,
                                       'at': meter.at, 'pause_start': meter.pause_start}
                           for kind, meter in egress.meters.items()}}
        self.beats.append({'at': stamp,
                           'arrivals': [{'frame': frame.id, 'hop': hop + 1}
                                        for frame, hop in arrivals],
                           'ready': sorted(ready), 'ports': ports,
                           'events': event_slice})

    def _receive(self, stamp, frame, hop):
        if hop == len(frame.stream.path):
            self.journal.record('delivered', stamp, frame, hop)
            return None
        port = frame.stream.path[hop]
        egress = self.egresses[port.id]
        kind = frame.stream.traffic_class
        queue = egress.queues[kind]
        before = queue.used
        if not queue.offer(frame, hop):
            self.journal.record('drop', stamp, frame, hop, queued_bytes=before,
                                capacity=queue.capacity, octets=frame.stream.octets)
            return None
        egress.note_arrival(kind, stamp)
        gate = eligibility(egress.clock, stamp, kind, port.duration(frame.stream.octets))
        fields = {'queued_bytes': queue.used,
                  'prior_bytes': before,
                  'line_free_at': max(stamp, egress.free_at),
                  'gate_reason': gate.reason, 'gate_earliest': gate.earliest}
        meter = egress.meters.get(kind)
        if meter is not None:
            fields['credit_at_enqueue'] = meter.credit
            if meter.mode == 'wait':
                fields['credit_ready_at'] = meter.earliest_nonnegative(egress.clock, stamp)
            else:
                fields['credit_ready_at'] = None
        self.journal.record('enqueue', stamp, frame, hop, **fields)
        return port.id

    def _start_eligible(self, port, stamp):
        egress = self.egresses[port]
        egress.pump(stamp)
        next_time, choice = egress.next_send(stamp)
        if choice is None:
            self.agenda.wake(port, next_time)
            return
        queue, duration, window, kind = choice
        frame, hop = queue.begin()
        credit_before = egress.begin_send(kind, stamp, duration, frame.id)
        egress.free_at = stamp + duration
        arrival = egress.free_at + egress.port.propagation
        fields = {'end': egress.free_at, 'arrival': arrival,
                  'window': window_data(window), 'queued_bytes': queue.used}
        meter = egress.meters.get(kind)
        if meter is not None and credit_before is not None:
            config = meter.cfg
            fields.update({'credit_before': credit_before,
                           'credit_after': max(config.lower,
                                               credit_before - config.debit * duration),
                           'credit_gain': config.gain,
                           'credit_debit_rate': config.debit,
                           'credit_lower': config.lower,
                           'credit_upper': config.upper})
        self.journal.record('send', stamp, frame, hop, **fields)
        self.agenda.arrive(arrival, frame, hop + 1)
        self.agenda.wake(port, egress.free_at)

    def run(self):
        for stamp, arrivals, ready in self.agenda.batches(self.scenario.horizon):
            first_event = len(self.journal.events)
            for frame, hop in arrivals:
                port = self._receive(stamp, frame, hop)
                if port is not None:
                    ready.add(port)
            if stamp < self.scenario.horizon:
                for port in sorted(ready):
                    self._start_eligible(port, stamp)
            self._beat_snapshot(stamp, arrivals, ready,
                                self.journal.events[first_event:])
        return self.journal.events
