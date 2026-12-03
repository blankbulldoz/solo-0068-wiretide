"""Build a single run's engineering evidence and network context."""
from wiretide.engine.replay import Replay
from wiretide.fabric.topology import describe_fabric

from .outcomes import outcomes


def report(scenario):
    events = Replay(scenario).run()
    frames, totals = outcomes(scenario, events)
    return {'title': scenario.title, 'horizon': scenario.horizon, 'ports': describe_fabric(scenario.ports),
            'frames': frames, 'events': events, 'totals': totals}
