"""Run a bounded operation through a temporary instance of the actual HTTP service."""
import argparse
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from wiretide.duty import burst_scenario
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
    assert set(call('/api/samples')) == {'coupled', 'forked', 'boundary', 'preempt', 'preempt-duty'}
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


def fragment_durations(events, rate_mbps=100):
    sends = [event for event in events if event['kind'] == 'send' and 'fragment' in event]
    return all(event['end'] - event['at']
               == -(-(event['fragment']['payload'] + event['fragment']['overhead']) * 8 // rate_mbps)
               for event in sends)


def preemption(call):
    raw = sample(call, 'preempt')
    result = call('/api/replay', raw)
    base = deepcopy(raw)
    for port in base['ports']:
        port.pop('preemption', None)
    diff = call('/api/compare', {'base': base, 'candidate': raw})
    row = next(row for row in diff['rows'] if row['frame'] == 'control:1')
    assert (row['base']['status'], row['candidate']['status']) == ('late', 'on-time')
    assert (row['base']['slack'], row['candidate']['slack'], row['slack_delta']) == (-20, 78, 98)
    same = next(row for row in diff['rows'] if row['frame'] == 'control-tail:1')
    assert not same['changed'] and same['candidate']['status'] == 'late'
    preempt = next(event for event in result['events'] if event['kind'] == 'preempt')
    assert (preempt['frame'], preempt['by'], preempt['cut_end']) == ('bulk:1', 'control:1', 12)
    denied = [event for event in result['events'] if event['kind'] == 'preempt-denied']
    assert len(denied) == 1
    assert (denied[0]['frame'], denied[0]['reason'], denied[0]['blocked_by'],
            denied[0]['remaining']) == ('control-tail:1', 'tail-too-short', 'bulk-tail:1', 300)
    fragments = [event['fragment'] for event in result['events']
                 if event['kind'] == 'send' and event['frame'] == 'bulk:1' and event['port'] == 'up']
    assert [(f['offset'], f['payload'], f['overhead'], f['final']) for f in fragments] == [
        (0, 125, 25, False), (125, 875, 25, True)]
    assert all('fragment' not in event for event in result['events']
               if event['port'] == 'down' and event['kind'] == 'send')
    ports = call('/api/ports', {'scenario': raw, 'port': 'up'})
    assert (ports['busy_us'], ports['payload_bytes'], ports['overhead_bytes'],
            ports['preemptions']) == (124, 1500, 50, 1)
    assert fragment_durations(ports['events'])


def duty(call):
    raw = burst_scenario()
    assert call('/api/sample/preempt-duty') == raw
    started = monotonic()
    result = call('/api/replay', raw)
    assert monotonic() - started < 2
    assert result['horizon'] == 1_800_000 and len(result['events']) < 10_000
    assert result['totals'] == {'on-time': 172, 'late': 86}
    events = result['events']
    preempts = [event for event in events if event['kind'] == 'preempt' and event['frame'] == 'bulk:1']
    assert [event['by'] for event in preempts] == ['ctrl-a:1', 'ctrl-b:1']
    fragments = [event for event in events
                 if event['kind'] == 'send' and event['frame'] == 'bulk:1' and event['port'] == 'up']
    assert [(event['at'], event['end'], event['fragment']['payload']) for event in fragments] == [
        (0, 12, 125), (20, 32, 125), (60, 92, 375), (100, 132, 375)]
    assert fragments[2]['end'] == fragments[2]['window']['usable_until'] == 92
    assert fragments[3]['at'] == fragments[2]['window']['end'] + 8 == 100
    catch = next(event for event in events
                 if event['kind'] == 'send' and event['frame'] == 'ctrl-a:1' and event['port'] == 'down')
    assert catch['end'] == catch['window']['usable_until'] == 30
    miss = next(event for event in events
                if event['kind'] == 'enqueue' and event['frame'] == 'ctrl-b:1' and event['port'] == 'down')
    assert miss['gate_reason'] == 'guard' and miss['at'] + 8 == 50
    late_send = next(event for event in events
                     if event['kind'] == 'send' and event['frame'] == 'ctrl-b:1' and event['port'] == 'down')
    assert late_send['at'] == 150
    ports = call('/api/ports', {'scenario': raw, 'port': 'up'})
    assert (ports['busy_us'], ports['payload_bytes'], ports['overhead_bytes'],
            ports['preemptions']) == (104 * 86, 1200 * 86, 100 * 86, 2 * 86)
    assert fragment_durations(ports['events'])
    trace = call('/api/trace', {'scenario': raw, 'frame': 'ctrl-b:1'})
    first, second = trace['hops']
    assert (first['port'], first['wait']) == ('up', 2)
    assert (second['port'], second['wait'], second['next_arrival']) == ('down', 108, 160)
    segment = second['segments'][0]
    assert (segment['start'], segment['end'], segment['payload'], segment['overhead']) == (150, 158, 100, 0)
    trace = call('/api/trace', {'scenario': raw, 'frame': 'bulk:1'})
    segments = trace['hops'][0]['segments']
    assert [segment['offset'] for segment in segments] == [0, 125, 250, 625]
    assert [event['by'] for event in trace['hops'][0]['preemptions']] == ['ctrl-a:1', 'ctrl-b:1']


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


OPERATIONS = {operation.__name__: operation for operation in
              (workspace, intake, replay, contention, boundary, gate, trace, occupancy, compare,
               preemption, duty, seal, download, verify)}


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
