"""Build a single run's engineering evidence and network context."""
from wiretide.engine.replay import Replay
from wiretide.fabric.topology import describe_fabric

from .outcomes import outcomes


def credit_ledger(events):
    return sorted((event for event in events if event['kind'] == 'credit'),
                  key=lambda event: (event['at'], event['port'], event['class'],
                                     event['credit_phase']))


def report(scenario):
    replay = Replay(scenario)
    events = replay.run()
    frames, totals = outcomes(scenario, events)
    return {'title': scenario.title, 'horizon': scenario.horizon,
            'ports': describe_fabric(scenario.ports),
            'frames': frames, 'events': events, 'credit': credit_ledger(events),
            'totals': totals}
