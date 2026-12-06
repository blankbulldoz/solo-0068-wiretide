"""Coordinate replay, engineer views, comparison and handoff operations."""
from wiretide.analysis.comparison import compare_frames
from wiretide.analysis.contention import attribute_contention, changed_frames
from wiretide.analysis.portview import gate_view, port_events, select_port
from wiretide.analysis.report import report
from wiretide.analysis.trace import frame_trace
from wiretide.contracts import shape
from wiretide.exchange.archive import Archive
from wiretide.exchange.bundle import seal, verify
from wiretide.scenario import parse_scenario


class Workbench:
    def __init__(self, archive):
        self.archive = Archive(archive)

    def replay(self, raw):
        return report(parse_scenario(raw))

    def trace(self, request):
        shape(request, ('scenario', 'frame'))
        return frame_trace(self.replay(request['scenario']), request['frame'])

    def ports(self, request):
        shape(request, ('scenario', 'port'))
        scenario = parse_scenario(request['scenario'])
        port = select_port(scenario, request['port'])
        return port_events(report(scenario), port.id)

    def gate(self, request):
        shape(request, ('scenario', 'port', 'time'))
        return gate_view(parse_scenario(request['scenario']), request['port'], request['time'])

    def compare(self, request):
        shape(request, ('base', 'candidate'))
        base_result = self.replay(request['base'])
        candidate_result = self.replay(request['candidate'])
        summary = compare_frames(base_result, candidate_result)
        summary['changed_frames'] = changed_frames(base_result, candidate_result)
        return summary

    def contention(self, request):
        shape(request, ('base', 'candidate', 'frame'))
        base_result = self.replay(request['base'])
        candidate_result = self.replay(request['candidate'])
        return attribute_contention(base_result, candidate_result, request['frame'],
                                    request['base'], request['candidate'])

    def seal(self, raw):
        return {'checksum': self.archive.put(seal(raw, self.replay(raw)))}

    def verify(self, raw):
        return verify(raw)
