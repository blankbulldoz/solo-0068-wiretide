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
    assert set(call('/api/samples')) == {'coupled', 'forked', 'boundary'}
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


def admission(call):
    envelope = call('/api/admission-sample/coupled')
    result = call('/api/admit', envelope)
    assert result['version'] == 'wiretide-admission-1'
    assert result['verdict'] == 'admitted', result['summary']
    assert result['reason'] == 'joint-combination-found'
    plan = result['plan']
    assert (plan['space_size'], plan['evaluated'], plan['search_complete']) == (9, 9, True)

    rec = result['recommended']
    assert rec['offsets'] == {'grid-a': 8, 'grid-c': 12}
    assert rec['min_new_slack'] == 11 and rec['sum_new_slack'] == 88
    assert all(row['status'] == 'on-time' and row['slack'] == 11
               for row in rec['new_frames'])
    clock = [(f['id'], f['arrival'], f['slack'], f['status'])
             for f in rec['report']['frames'] if f['id'].startswith('clock:')]
    assert clock == [('clock:1', 22, 6, 'on-time'), ('clock:2', 62, 6, 'on-time'),
                     ('clock:3', 102, 6, 'on-time'), ('clock:4', 142, 6, 'on-time')]
    assert rec['report']['totals'] == {'on-time': 12, 'late': 4, 'dropped': 4,
                                       'pending-expired': 2}
    changed_existing = [row for row in rec['comparison_vs_baseline']['rows']
                        if row['base'] is not None and row['changed']]
    assert changed_existing == []
    assert all(probe['decision'] == 'pass' for probe in result['solo']), result['solo']

    conflict = next(combo for combo in result['combos']
                    if combo['label'] == 'grid-a=13|grid-c=12')
    assert conflict['decision'] == 'fail' and conflict['conflict'] and conflict['solo_all_pass']
    codes = {(item['code'], item['frame']) for item in conflict['violations']}
    assert ('existing-slack-worse', 'clock:2') in codes
    assert conflict['first_failure']['events'], '冲突组合必须带逐跳出口证据'
    assert result['conflicts'], '顶层冲突诊断不能为空'

    trace = call('/api/trace', {'scenario': rec['scenario'], 'frame': 'grid-c:1'})
    assert [(hop['port'], hop['start'], hop['next_arrival']) for hop in trace['hops']] == [
        ('inlet', 12, 18), ('outlet', 23, 31)]
    replayed = call('/api/replay', rec['scenario'])
    grid_c4 = next(frame for frame in replayed['frames'] if frame['id'] == 'grid-c:4')
    assert (grid_c4['arrival'], grid_c4['slack'], grid_c4['status']) == (151, 11, 'on-time')
    alias = call('/api/admission', envelope)
    assert alias['verdict'] == 'admitted'

    blocked = call('/api/admit', call('/api/admission-sample/blocked'))
    assert blocked['verdict'] == 'infeasible'
    assert blocked['reason'] == 'no-feasible-combination'
    assert len(blocked['combos']) == 6
    assert all(combo['decision'] == 'fail' and combo['first_failure']
               for combo in blocked['combos'])
    evidence = blocked['combos'][0]['first_failure']
    assert evidence['code'] == 'new-drop'
    assert (evidence['drop']['port'], evidence['drop']['queued_bytes'],
            evidence['drop']['capacity'], evidence['drop']['octets']) == (
        'outlet', 170, 180, 120)

    budget = deepcopy(envelope)
    budget['admission']['limits'] = {'max_combinations': 1}
    bounded = call('/api/admit', budget)
    assert bounded['verdict'] == 'undetermined'
    assert bounded['reason'] == 'combination-budget'
    assert bounded['undetermined']['space_size'] == 9
    assert bounded['undetermined']['evaluated'] == 0
    assert bounded['combos'] == []

    range_request = {'scenario': envelope['scenario'], 'admission': {'streams': [
        {'id': 'cut-probe', 'class': 7, 'bytes': 32, 'deadline': 60,
         'path': ['inlet', 'outlet'], 'period': 1, 'count': 1,
         'candidates': [169]}]}}
    ranged = call('/api/admit', range_request)
    assert ranged['verdict'] == 'undetermined'
    assert ranged['reason'] == 'verification-range'
    assert ranged['combos'][0]['decision'] == 'inconclusive'
    assert any(item['frame'] == 'cut-probe:1'
               for item in ranged['combos'][0]['cutoff']['queued'])

    bad_id = deepcopy(envelope)
    bad_id['admission']['streams'][0]['id'] = 'clock'
    assert '重复' in call('/api/admit', bad_id, expected=400)['error']
    bad_offset = deepcopy(envelope)
    bad_offset['admission']['streams'][0]['candidates'] = [999]
    assert call('/api/admit', bad_offset, expected=400)['error']


OPERATIONS = {operation.__name__: operation for operation in
              (workspace, intake, replay, contention, boundary, gate, trace, occupancy,
               compare, seal, download, verify, admission)}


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
