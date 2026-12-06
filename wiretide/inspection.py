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
    assert set(call('/api/samples')) == {'coupled', 'forked', 'boundary',
                                          'credit-coupled', 'credit-monitor', 'credit-beat'}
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


def _events(data):
    return data['events']


def _credit_zero(events, at, mode=None):
    matches = [e for e in events if e['kind'] == 'credit'
               and e.get('credit_phase') == 'credit-zero' and e['at'] == at
               and (mode is None or e.get('mode') == mode)]
    assert len(matches) == 1, f'credit-zero @{at} not unique: {matches}'
    return matches[0]


def _send(events, frame, port=None):
    matches = [e for e in events if e['kind'] == 'send' and e['frame'] == frame
               and (port is None or e['port'] == port)]
    assert len(matches) == 1, f'send {frame}@{port} not unique: {[e["at"] for e in matches]}'
    return matches[0]


def credit(call):
    # Short beat control: exact in-window zero (A) and post-guard boundary (B).
    beat = call('/api/replay', sample(call, 'credit-beat'))
    za = _credit_zero(_events(beat), 100, 'wait')
    assert (za['credit_before'], za['credit_after'], za['exact']) == (-4, 0, True)
    sa = _send(_events(beat), 'wait-a:1')
    assert (sa['at'], sa['end'], sa['window']['slot'], sa['window']['usable_until'],
            sa['credit_before']) == (100, 108, 0, 110, 0)
    zb = _credit_zero(_events(beat), 32, 'wait')
    assert (zb['credit_before'], zb['credit_after'], zb['exact']) == (-4, 0, True)
    sb = _send(_events(beat), 'wait-b:1')
    assert (sb['at'], sb['end'], sb['window']['cycle'], sb['window']['slot']) == (48, 56, 1, 0)
    assert _send(_events(beat), 'hi:1')['at'] == 32
    assert _send(_events(beat), 'lo:1')['at'] == 40
    assert any(e['kind'] == 'enqueue' and e['frame'] == 'lo:1' and e['at'] == 32
               for e in _events(beat))

    # Coupled-derived retest: both placements on the coupled outlet gate.
    cc = call('/api/replay', sample(call, 'credit-coupled'))
    events = _events(cc)
    seed_b = _send(events, 'case-b-seed:1')
    assert (seed_b['at'], seed_b['end'], seed_b['credit_before'], seed_b['credit_after']) == (664, 672, 0, -48)
    zb2 = _credit_zero(events, 688, 'wait')
    assert (zb2['credit_before'], zb2['credit_after'], zb2['exact']) == (-3, 0, True)
    assert any(e['kind'] == 'credit' and e['credit_phase'] == 'pause-start'
               and e['at'] == 688 and e['port'] == 'outlet' for e in events)
    gap7 = _send(events, 'case-b-gap7:1')
    assert (gap7['at'], gap7['end']) == (689, 697)
    head_b = _send(events, 'case-b-head:1')
    assert (head_b['at'], head_b['end'], head_b['window']['slot'],
            head_b['window']['start'], head_b['window']['usable_until'],
            head_b['credit_before']) == (700, 708, 1, 700, 712, 0)
    seed_a = _send(events, 'case-a-seed:1')
    assert (seed_a['at'], seed_a['end'], seed_a['credit_after']) == (820, 821, -6)
    za2 = _credit_zero(events, 823, 'wait')
    assert (za2['credit_before'], za2['credit_after'], za2['exact']) == (-3, 0, True)
    head_a = _send(events, 'case-a-head:1')
    assert (head_a['at'], head_a['end'], head_a['window']['slot'],
            head_a['window']['usable_until'], head_a['credit_before']) == (823, 831, 1, 832, 0)
    # The original coupled traffic and its drop/head-change evidence survive.
    assert any(f['id'] == 'telemetry:5' and f['status'] == 'dropped' for f in cc['frames'])
    assert _send(events, 'telemetry:2', 'outlet')['at'] == 100

    # 1.8 s monitoring replay: idle debt cleared at 1,240,100; the 1,800,000
    # three-class burst still waits past the guard until 1,802,000.
    mon_raw = sample(call, 'credit-monitor')
    mon = call('/api/replay', mon_raw)
    mevents = _events(mon)
    zm = _credit_zero(mevents, 1_240_100, 'idle')
    assert (zm['credit_before'], zm['credit_after'], zm['exact']) == (-1, 0, True)
    enq_t = next(e for e in mevents if e['kind'] == 'enqueue' and e['frame'] == 'mon-tele:1')
    assert enq_t['at'] == 1_800_000 and enq_t['credit_at_enqueue'] == 0
    same_time = [e['frame'] for e in mevents if e['kind'] == 'enqueue' and e['at'] == 1_800_000]
    assert set(same_time) == {'mon-tele:1', 'mon-urgent:1'}
    send_t = _send(mevents, 'mon-tele:1')
    assert (send_t['at'], send_t['end'], send_t['window']['usable_until']) == (1_802_000, 1_802_008, 1_842_000)
    assert _send(mevents, 'mon-bulk:1')['at'] == 1_820_000
    assert _send(mevents, 'mon-urgent:1')['at'] == 1_842_000
    pause_pairs = {(e['at'], e.get('pause_start')) for e in mevents
                   if e['kind'] == 'credit' and e['credit_phase'] == 'pause-end'}
    assert (62_000, 42_000) in pause_pairs and (1_162_000, 1_142_000) in pause_pairs

    # Handoff-machine contract: one complete parse+replay+report under 2 s.
    from wiretide.credit_report import measure_report
    _, elapsed_ms = measure_report(mon_raw)
    assert elapsed_ms < 2000, f'monitor report took {elapsed_ms:.0f} ms'

    # Sealed recompute must keep working for a credit-shaped scenario.
    key = call('/api/seal', mon_raw)['checksum']
    artifact = call(f'/api/archive/{key}')
    verified = call('/api/verify', artifact)
    assert verified['valid'] and verified['checksum'] == key
    print(f'credit: ok (monitor report {elapsed_ms:.1f} ms, seal {key[:12]})')


OPERATIONS = {operation.__name__: operation for operation in
              (workspace, intake, replay, contention, boundary, gate, trace, occupancy, compare, seal, download, verify, credit)}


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
