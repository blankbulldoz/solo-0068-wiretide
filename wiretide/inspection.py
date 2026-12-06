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
    assert set(call('/api/samples')) == {
        'coupled', 'forked', 'boundary', 'rival-base', 'rival-candidate',
        'twin-base', 'twin-candidate-full', 'twin-base-cut', 'twin-candidate-cut'}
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


def contention_attribution(call):
    # Single upstream propagation change flips the trunk arbitration order.
    base = call('/api/sample/rival-base')
    candidate = call('/api/sample/rival-candidate')
    compare = call('/api/compare', {'base': base, 'candidate': candidate})
    assert compare['changed_frames'] == ['east-io:1', 'west-io:1']
    winner = call('/api/contention', {'base': base, 'candidate': candidate, 'frame': 'west-io:1'})
    assert winner['classification'] == 'contention' and winner['resolved'] is True
    unique = [row for row in winner['candidates'] if row['viable']]
    assert len(unique) == 1 and unique[0]['rival'] == 'east-io:1'
    lineage = unique[0]['propagation_lineage'][0]
    assert lineage['upstream_port'] == 'east' and lineage['enqueue_observed'] is True
    loser = call('/api/contention', {'base': base, 'candidate': candidate, 'frame': 'east-io:1'})
    assert loser['classification'] == 'propagation-only' and loser['resolved'] is True

    # Concurrent group, full horizon: the observed arbitration order resolves uniquely.
    full_base = call('/api/sample/twin-base')
    full_candidate = call('/api/sample/twin-candidate-full')
    full = call('/api/contention',
                {'base': full_base, 'candidate': full_candidate, 'frame': 'probe:1'})
    assert full['classification'] == 'contention' and full['resolved'] is True
    assert len([row for row in full['candidates'] if row['viable']]) == 1
    assert full['watch_beyond_horizon'] == []

    # Concurrent group, horizon cut: two explanations survive and the segment to
    # continue watching is named; the deadline result stays visible.
    cut_base = call('/api/sample/twin-base-cut')
    cut_candidate = call('/api/sample/twin-candidate-cut')
    cut = call('/api/contention',
               {'base': cut_base, 'candidate': cut_candidate, 'frame': 'probe:1'})
    assert cut['classification'] == 'contention' and cut['resolved'] is False
    viable = sorted(row['rival'] for row in cut['candidates'] if row['viable'])
    assert viable == ['north-io:1', 'south-io:1']
    assert cut['watch_beyond_horizon'] and all(
        row['frame'] in viable for row in cut['watch_beyond_horizon'])
    probe = next(row for row in call('/api/replay', cut_candidate)['frames']
                 if row['id'] == 'probe:1')
    assert probe['status'] == 'pending-expired' and probe['slack'] is None
    assert call('/api/contention', {'base': base, 'candidate': base, 'frame': 'east-io:1'})[
        'classification'] == 'unchanged'
    call('/api/contention', {'base': base, 'candidate': candidate, 'frame': 'ghost:9'},
         expected=400)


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
              (workspace, intake, replay, contention, boundary, gate, trace, occupancy,
               compare, contention_attribution, seal, download, verify)}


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
