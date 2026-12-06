"""Combine each queue head's gate qualification with link occupancy."""
from typing import NamedTuple

from wiretide.gates.clock import Clock, Window
from wiretide.gates.eligibility import eligibility, start_window

from .backlog import Backlog


class Choice(NamedTuple):
    kind: int
    frame: object
    hop: int
    offset: int
    payload: int
    overhead: int
    final: bool
    window: Window


class Egress:
    def __init__(self, port):
        self.port = port
        self.clock = Clock(port.table)
        self.free_at = 0
        self.queues = {kind: Backlog(port.queue_bytes[kind]) for kind in sorted(port.queue_bytes, reverse=True)}
        self.partials = {}
        self.current = None

    def explain(self, now, kind, octets):
        permit = self._permit(now, kind, octets, False)
        return permit.reason, permit.earliest

    def _candidate(self, kind):
        partial = self.partials.get(kind)
        if partial is not None:
            return partial['frame'], partial['hop'], partial['offset']
        head = self.queues[kind].head()
        if head is None:
            return None
        frame, hop = head
        return frame, hop, 0

    def _permit(self, now, kind, remaining, resumed):
        cfg = self.port.preemption
        if cfg is None:
            return eligibility(self.clock, now, kind, self.port.duration(remaining))
        overhead = cfg.fragment_overhead if resumed else 0
        whole = self.port.duration(remaining + overhead)
        fragment = None
        if remaining >= 2 * cfg.min_fragment_bytes:
            fragment = self.port.duration(cfg.min_fragment_bytes + cfg.fragment_overhead)
        return start_window(self.clock, now, kind, whole, fragment)

    def _shape(self, now, window, remaining, resumed):
        cfg = self.port.preemption
        if cfg is None:
            return remaining, 0, True
        overhead = cfg.fragment_overhead if resumed else 0
        if now + self.port.duration(remaining + overhead) <= window.usable_until:
            return remaining, overhead, True
        cap = min(remaining - cfg.min_fragment_bytes,
                  (window.usable_until - now) * self.port.rate_mbps // 8 - cfg.fragment_overhead)
        payload = cap - cap % cfg.fragment_granularity
        return payload, cfg.fragment_overhead, False

    def next_send(self, now):
        if self.free_at > now:
            return self.free_at, None
        future = None
        for kind in self.queues:
            candidate = self._candidate(kind)
            if candidate is None:
                continue
            frame, hop, offset = candidate
            remaining = frame.stream.octets - offset
            permit = self._permit(now, kind, remaining, offset > 0)
            if permit.earliest == now:
                payload, overhead, final = self._shape(now, permit.window, remaining, offset > 0)
                return None, Choice(kind, frame, hop, offset, payload, overhead, final, permit.window)
            if permit.earliest is not None and (future is None or permit.earliest < future):
                future = permit.earliest
        return future, None

    def cut(self, now):
        """Yield the in-flight fragment to a higher-class head at a legal boundary."""
        cfg = self.port.preemption
        if cfg is None or self.current is None or self.free_at <= now:
            return None
        current = self.current
        partial = self.partials[current['kind']]
        victim = partial['frame']
        heads = [(kind, queue.head()) for kind, queue in self.queues.items()
                 if kind > current['kind'] and queue.head() is not None]
        if not heads:
            return None
        remaining = victim.stream.octets - partial['offset']
        denied = None
        if remaining < 2 * cfg.min_fragment_bytes:
            denied = 'tail-too-short'
        else:
            sent = (now - current['start']) * self.port.rate_mbps // 8
            boundary = max(sent, cfg.min_fragment_bytes)
            granularity = cfg.fragment_granularity
            boundary = (boundary + granularity - 1) // granularity * granularity
            if boundary > remaining - cfg.min_fragment_bytes:
                denied = 'tail-too-short'
            else:
                cut_end = current['start'] + self.port.duration(boundary + cfg.fragment_overhead)
                if cut_end < current['end']:
                    for kind, (express, _) in heads:
                        permit = eligibility(self.clock, cut_end, kind,
                                             self.port.duration(express.stream.octets))
                        if permit.earliest == cut_end:
                            current['payload'] = boundary
                            current['end'] = cut_end
                            current['cut'] = True
                            event = current['event']
                            event['end'] = cut_end
                            fragment = event['fragment']
                            fragment['payload'] = boundary
                            fragment['overhead'] = cfg.fragment_overhead
                            fragment['final'] = False
                            event.pop('arrival', None)
                            self.free_at = cut_end
                            return {'type': 'cut', 'express': express, 'cut_end': cut_end}
                    denied = 'gate'
                elif cut_end == current['end'] and current['cut']:
                    return None
                else:
                    denied = 'too-late'
        express, express_hop = heads[0][1]
        return {'type': 'denied', 'express': express, 'express_hop': express_hop,
                'reason': denied, 'remaining': remaining}
