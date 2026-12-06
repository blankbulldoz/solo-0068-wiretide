"""Run a bounded operation through a temporary instance of the actual HTTP service."""
import argparse
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from wiretide.exchange.codec import decode, digest, encode
from wiretide.web.http import Server


def client(port):
    def call(path, value=None, expected=200, text=False):
        data = None if value is None else encode(value)
        request = Request(f'http://127.0.0.1:{port}{path}', data=data,
                          headers={'Content-Type': 'application/json'} if data is not None else {})
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as error:
            response = error
        with response:
            if response.status != expected:
                raise RuntimeError(f'{path}: HTTP {response.status}, expected {expected}')
            body = response.read()
        return body.decode() if text else decode(body)
    return call


def sample(call, name='coupled'):
    return call(f'/api/sample/{name}')


def workspace(call):
    markup = call('/', text=True)
    assert '出口门控回放' in markup and '场景输入' in markup
    assert 'renderTimeline' in call('/desk.js', text=True) and '.layout' in call('/desk.css', text=True)
    assert set(call('/api/samples')) == {'coupled', 'forked', 'boundary', 'switchover'}
    call('/api/sample/unknown', expected=404)


def intake(call):
    raw = sample(call)
    assert len(call('/api/replay', raw)['ports']) == 2
    raw['streams'][0]['path'].reverse()
    assert '不连续' in call('/api/replay', raw, expected=400)['error']


def replay(call):
    data = call('/api/replay', sample(call))
    assert data['totals'] == {'on-time': 4, 'late': 4, 'dropped': 4, 'pending-expired': 2}
    telemetry = next(row for row in data['frames'] if row['id'] == 'telemetry:4')
    assert telemetry['arrival'] == data['horizon'] == 170
    assert telemetry['slack'] == -48


def contention(call):
    data = call('/api/ports', {'scenario': sample(call, 'forked'), 'port': 'trunk'})
    simultaneous = [e['frame'] for e in data['events'] if e['kind'] == 'enqueue' and e['at'] == 10]
    assert simultaneous == ['east-io:1', 'urgent:1', 'west-io:1']
    drop = next(e for e in data['events'] if e['kind'] == 'drop')
    assert (drop['at'], drop['frame'], drop['queued_bytes'], drop['capacity']) == (18, 'west-io:2', 200, 205)
    first_send = next(e for e in data['events'] if e['kind'] == 'send')
    assert (first_send['frame'], first_send['at'], first_send['end']) == ('east-io:1', 20, 30)


def boundary(call):
    data = call('/api/replay', sample(call, 'boundary'))
    send = next(e for e in data['events'] if e['kind'] == 'send' and e['frame'] == 'exact:1')
    assert send['end'] == send['window']['usable_until'] == 15
    assert any(e['gate_reason'] == 'no-fitting-window' for e in data['events'] if e['kind'] == 'enqueue')
    assert data['totals'].get('pending') == 1 and data['totals'].get('pending-expired') == 2


def gate(call):
    query = {'scenario': sample(call, 'boundary'), 'port': 'bench', 'time': 0}
    win = call('/api/gate', query)['window']
    assert (win['cycle'], win['start'], win['end']) == (-1, -3, 7)
    query['time'] = 7
    assert call('/api/gate', query)['window']['slot'] == 0
    query['time'] = -1
    call('/api/gate', query, expected=400)


def trace(call):
    query = {'scenario': sample(call), 'frame': 'clock:1'}
    response = call('/api/trace', query)
    assert response['frame']['arrival'] == 22
    assert [(hop['port'], hop['start'], hop['next_arrival']) for hop in response['hops']] == [
        ('inlet', 0, 10), ('outlet', 10, 22)]
    query['frame'] = 'clock:9'
    call('/api/trace', query, expected=400)


def occupancy(call):
    query = {'scenario': sample(call), 'port': 'outlet'}
    response = call('/api/ports', query)
    assert response['busy_us'] == 80 and all(e['port'] == 'outlet' for e in response['events'])
    query['port'] = 'ghost'
    call('/api/ports', query, expected=400)


def compare(call):
    raw = sample(call)
    candidate = deepcopy(raw)
    candidate['ports'][1]['gate']['phase'] = 0
    candidate['streams'] = [stream for stream in candidate['streams'] if stream['id'] != 'oversize']
    data = call('/api/compare', {'base': raw, 'candidate': candidate})
    assert next(row for row in data['rows'] if row['frame'] == 'clock:1')['slack_delta'] == -2
    row = next(row for row in data['rows'] if row['frame'] == 'oversize:1')
    assert row['base']['status'] == 'dropped' and row['candidate'] is None
    assert call('/api/compare', {'base': raw, 'candidate': raw})['changed'] == 0


def seal(call):
    raw = sample(call)
    assert call('/api/seal', raw) == call('/api/seal', raw)
    call('/api/seal', {'title': '缺少时序'}, expected=400)


def download(call):
    raw = sample(call)
    key = call('/api/seal', raw)['checksum']
    artifact = call(f'/api/archive/{key}')
    assert artifact['checksum'] == key and artifact['scenario'] == raw
    call(f'/api/archive/{"0" * 64}', expected=404)


def verify(call):
    raw = sample(call)
    key = call('/api/seal', raw)['checksum']
    artifact = call(f'/api/archive/{key}')
    assert call('/api/verify', artifact)['valid']
    artifact['result']['totals']['on-time'] = 14
    assert '摘要' in call('/api/verify', artifact, expected=400)['error']
    artifact.pop('checksum')
    artifact['checksum'] = digest(artifact)
    assert '重新回放' in call('/api/verify', artifact, expected=400)['error']


def switchover(call):
    raw = sample(call, 'switchover')
    data = call('/api/replay', raw)
    assert data['totals'] == {'on-time': 4}
    switches = {event['port']: event for event in data['events'] if event['kind'] == 'switch'}
    # Effective times are derived from each port's own cycle start, and differ.
    assert set(switches) == {'inlet', 'outlet'}
    assert switches['inlet']['at'] == 40 and switches['inlet']['planned_at'] == 37
    assert switches['outlet']['at'] == 78 and switches['outlet']['planned_at'] == 50
    assert switches['inlet']['window']['generation'] == 'new'
    # New table's first cycle starts at the effective instant and is counted from zero.
    assert (switches['inlet']['window']['cycle'], switches['inlet']['window']['start']) == (0, 40)
    assert (switches['outlet']['window']['cycle'], switches['outlet']['window']['start']) == (0, 78)
    by_frame = {}
    for event in data['events']:
        if event['frame'] is not None:
            by_frame.setdefault(event['frame'], []).append(event)
    # preload: enqueued before the inlet switch, only admitted after it, by the new table.
    preload = by_frame['preload:1']
    assert preload[0]['kind'] == 'enqueue' and preload[0]['at'] == 20
    assert preload[0]['gate_earliest'] == 40
    inlet_send = next(e for e in preload if e['kind'] == 'send' and e['port'] == 'inlet')
    assert (inlet_send['at'], inlet_send['window']['generation']) == (40, 'new')
    # ontick: enqueued exactly at the inlet effective instant, arbitrated on the new table.
    ontick = by_frame['ontick:1']
    assert ontick[0]['at'] == 40 and ontick[0]['gate_reason'] == 'eligible'
    # inflight: frame authorized under the old table still propagating at the outlet switch.
    inflight_outlet_send = next(e for e in by_frame['inflight:1']
                                if e['kind'] == 'send' and e['port'] == 'outlet')
    assert inflight_outlet_send['at'] == 66 and inflight_outlet_send['end'] == 74
    inflight_delivery = next(e for e in by_frame['inflight:1'] if e['kind'] == 'delivered')
    assert inflight_delivery['at'] == 79
    # local: enters arbitration exactly at the outlet effective instant, uses the new table.
    local_send = next(e for e in by_frame['local:1'] if e['kind'] == 'send')
    assert (local_send['at'], local_send['window']['generation']) == (78, 'new')
    # Frames already queued and in transit survive the switch and all reach their last hop.
    assert all(any(e['kind'] == 'delivered' for e in events) for events in by_frame.values())
    # Port cycles and phases differ across the two egresses.
    inlet, outlet = (next(p for p in data['ports'] if p['port'] == name) for name in ('inlet', 'outlet'))
    assert (inlet['cycle'], inlet['phase']) != (outlet['cycle'], outlet['phase'])
    assert inlet['switch']['planned_at'] == 37 and outlet['switch']['planned_at'] == 50


def switchgate(call):
    raw = sample(call, 'switchover')
    # Inlet: old window before the effective instant, new window at and after it.
    before = call('/api/gate', {'scenario': raw, 'port': 'inlet', 'time': 39})
    assert before['active_table'] == 'old' and before['effective_at'] == 40
    assert before['window']['generation'] == 'old'
    at = call('/api/gate', {'scenario': raw, 'port': 'inlet', 'time': 40})
    assert at['active_table'] == 'new' and at['new_phase'] == 40
    assert (at['window']['cycle'], at['window']['slot'], at['window']['start']) == (0, 0, 40)
    assert at['window']['generation'] == 'new'
    after = call('/api/gate', {'scenario': raw, 'port': 'inlet', 'time': 52})
    assert after['active_table'] == 'new' and after['window']['cycle'] == 0 and after['window']['slot'] == 1
    # Outlet effective instant differs; the same global time is old there but new at the inlet.
    outlet = call('/api/gate', {'scenario': raw, 'port': 'outlet', 'time': 52})
    assert outlet['active_table'] == 'old' and outlet['effective_at'] == 78
    outlet_new = call('/api/gate', {'scenario': raw, 'port': 'outlet', 'time': 78})
    assert outlet_new['active_table'] == 'new'
    assert (outlet_new['window']['cycle'], outlet_new['window']['start']) == (0, 78)
    # A port without a switch keeps the single-table answer and reports no switch.
    plain = call('/api/gate', {'scenario': sample(call, 'boundary'), 'port': 'bench', 'time': 0})
    assert plain['switch'] is None and 'active_table' not in plain


def switchseal(call):
    raw = sample(call, 'switchover')
    key = call('/api/seal', raw)['checksum']
    artifact = call(f'/api/archive/{key}')
    verdict = call('/api/verify', artifact)
    assert verdict['valid'] and verdict['totals'] == {'on-time': 4}
    # Tampering with the new-table result must fail the independent recompute.
    artifact['result']['totals']['on-time'] = 9
    assert '摘要' in call('/api/verify', artifact, expected=400)['error']
    # Re-signing the tampered result is detected as a recompute mismatch.
    artifact.pop('checksum')
    artifact['checksum'] = digest(artifact)
    assert '重新回放' in call('/api/verify', artifact, expected=400)['error']
    # Removing the switch from the scenario changes the recomputed result.
    restored = call(f'/api/archive/{key}')
    restored['scenario']['ports'][0]['gate'].pop('switch')
    restored.pop('checksum')
    restored['checksum'] = digest(restored)
    assert '重新回放' in call('/api/verify', restored, expected=400)['error']


OPERATIONS = {operation.__name__: operation for operation in
              (workspace, intake, replay, contention, boundary, gate, trace, occupancy,
               compare, seal, download, verify, switchover, switchgate, switchseal)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=OPERATIONS)
    options = parser.parse_args()
    with TemporaryDirectory(prefix='wiretide-inspect-') as folder, Server(0, Path(folder)) as server:
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05})
        thread.start()
        try:
            OPERATIONS[options.operation](client(server.server_port))
            print(f'{options.operation}: ok')
        finally:
            server.shutdown()
            thread.join()


if __name__ == '__main__':
    main()
