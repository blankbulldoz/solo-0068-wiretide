"""Reproduce the guard-unit review evidence against the live Wiretide HTTP API.

The Wiretide source is intentionally untouched.  Byte-unit tables are compiled
to the microsecond guard the current integer engine needs, and the review also
records where that compilation is *not* a faithful byte-domain replay.

Run from anywhere (it inserts the repository root on sys.path):
    python3 review/guard-units/evidence.py --output review/guard-units/evidence.json
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from wiretide.exchange.codec import decode, digest, encode  # noqa: E402
from wiretide.web.http import Server  # noqa: E402

SAMPLE = ROOT / 'examples' / 'boundary.json'


def line_time(octets: int, rate_mbps: int) -> int:
    """Integer microsecond egress duration used by fabric/link.py."""
    return (octets * 8 + rate_mbps - 1) // rate_mbps


def guard_time(octets: int, rate_mbps: int) -> int:
    """Smallest integer microsecond guard that isolates the given line bytes."""
    return (octets * 8 + rate_mbps - 1) // rate_mbps


def guard_bytes(microseconds: int, rate_mbps: int) -> int:
    """Largest whole-byte margin that is still inside the microsecond guard."""
    return (microseconds * rate_mbps) // 8


def post(port: int, path: str, value) -> tuple[int, dict]:
    """POST and return status plus parsed body, including 4xx bodies."""
    request = Request(f'http://127.0.0.1:{port}{path}', data=encode(value),
                      headers={'Content-Type': 'application/json'})
    try:
        response = urlopen(request, timeout=10)
    except HTTPError as error:
        response = error
    with response:
        return response.status, decode(response.read())


def replay(port: int, scenario) -> tuple[int, dict]:
    return post(port, '/api/replay', scenario)


def get(port: int, path: str) -> tuple[int, dict]:
    """GET and return status plus JSON body."""
    request = Request(f'http://127.0.0.1:{port}{path}')
    try:
        response = urlopen(request, timeout=10)
    except HTTPError as error:
        response = error
    with response:
        body = response.read()
    return response.status, decode(body)


def summarize(result: dict) -> dict:
    return {
        'totals': result['totals'],
        'frames': [[f['id'], f['status'], f['arrival'], f['deadline'], f['slack']]
                   for f in result['frames']],
        'sends': [[e['frame'], e['port'], e['at'], e['end'], e['arrival'],
                   e['window']['cycle'], e['window']['slot'], e['window']['start'],
                   e['window']['end'], e['window']['usable_until']]
                  for e in result['events'] if e['kind'] == 'send'],
        'enqueues': [[e['frame'], e['port'], e['at'], e['gate_reason'], e['gate_earliest']]
                     for e in result['events'] if e['kind'] == 'enqueue'],
        'drops': [[e['frame'], e['port'], e['at'], e['queued_bytes'], e['capacity']]
                  for e in result['events'] if e['kind'] == 'drop'],
        'deliveries': [[e['frame'], e['at']] for e in result['events'] if e['kind'] == 'delivered'],
    }


def scenario_from(base: dict, port_ids: set[str], streams: list[dict], horizon: int,
                  guards: dict | None = None) -> dict:
    """Clone boundary ports/streams and optionally set per-slot guard declarations.

    guards maps port id to a list with one entry per slot.  An int is already a
    microsecond guard; ('bytes', n) is compiled to ceil(8n/rate) microseconds.
    """
    scenario = {
        'title': 'guard unit probe',
        'horizon': horizon,
        'ports': copy.deepcopy([p for p in base['ports'] if p['id'] in port_ids]),
        'streams': copy.deepcopy(streams),
    }
    if guards:
        for port in scenario['ports']:
            for index, slot in enumerate(port['gate']['slots']):
                value = guards[port['id']][index]
                slot['guard'] = guard_time(value[1], port['rate_mbps']) \
                    if isinstance(value, tuple) else value
    return scenario


def collect(port: int, base: dict) -> dict:
    out = {}

    # E1: legacy microsecond table -> byte table -> microsecond table.
    legacy = base
    conversion = []
    compiled = copy.deepcopy(legacy)
    for source, target in zip(legacy['ports'], compiled['ports']):
        rows = []
        for index, slot in enumerate(source['gate']['slots']):
            octets = guard_bytes(slot['guard'], source['rate_mbps'])
            micros = guard_time(octets, source['rate_mbps'])
            rows.append({'slot': index, 'slot_duration_us': slot['duration'],
                         'guard_us': slot['guard'], 'guard_bytes': octets,
                         'recompiled_us': micros, 'exact': micros == slot['guard'],
                         'slot_capacity_bytes': (slot['duration'] * source['rate_mbps']) // 8})
            target['gate']['slots'][index]['guard'] = micros
        conversion.append({'port': source['id'], 'rate_mbps': source['rate_mbps'], 'slots': rows})
    status, result = replay(port, legacy)
    status_candidate, candidate = replay(port, compiled)
    status_compare, comparison = post(port, '/api/compare', {'base': legacy, 'candidate': compiled})
    status_legacy_seal, legacy_seal = post(port, '/api/seal', legacy)
    status_migrated_seal, migrated_seal = post(port, '/api/seal', compiled)
    out['E1_migration'] = {
        'conversion': conversion,
        'legacy_replay_status': status,
        'legacy_totals': result['totals'],
        'recompiled_status': status_candidate,
        'recompiled_totals': candidate['totals'],
        'frames_identical': result['frames'] == candidate['frames'],
        'events_identical': result['events'] == candidate['events'],
        'result_digest_equal': digest(result) == digest(candidate),
        'compare_status': status_compare,
        'compare_changed': comparison['changed'],
        'legacy_seal_status': status_legacy_seal,
        'legacy_bundle_checksum': legacy_seal.get('checksum'),
        'migrated_seal_status': status_migrated_seal,
        'migrated_bundle_checksum': migrated_seal.get('checksum'),
        'note': 'the byte round-trip reproduces both the report and the sealed digest for this sample',
    }

    # E1b: writing the migrated byte count straight into the v1 microsecond field.
    literal_cases = []
    for label, port_id, slot_index, value, expected in [
            ('bench_slot0_guard_20', 'bench', 0, 20, 400),
            ('observer_slot0_guard_50', 'observer', 0, 50, 400),
            ('bench_slot1_guard_10', 'bench', 1, 10, 200)]:
        scenario = copy.deepcopy(legacy)
        scenario['ports'] = [copy.deepcopy(p) for p in scenario['ports'] if p['id'] == port_id]
        scenario['streams'] = [{'id': 'probe', 'class': 7, 'bytes': 10, 'deadline': 100,
                                'path': [port_id], 'releases': [0]}]
        scenario['horizon'] = 60
        for index, slot in enumerate(scenario['ports'][0]['gate']['slots']):
            slot['guard'] = value if index == slot_index else 0
        status, body = replay(port, scenario)
        literal_cases.append({'case': label, 'literal_guard': value,
                              'http_status': status, 'expected_status': expected,
                              'error': body.get('error')})
    effect_stream = [{'id': 'probe', 'class': 7, 'bytes': 40, 'deadline': 10,
                      'path': ['bench'], 'releases': [47]}]
    intent = copy.deepcopy(legacy)
    intent['ports'] = [copy.deepcopy(p) for p in intent['ports'] if p['id'] == 'bench']
    intent['streams'] = effect_stream
    intent['horizon'] = 60
    intent['ports'][0]['gate']['slots'][1]['guard'] = guard_time(10, 80)
    literal = copy.deepcopy(intent)
    literal['ports'][0]['gate']['slots'][1]['guard'] = 10
    out['E1b_literal_byte_fill'] = {
        'cases': literal_cases,
        'slot1_10_bytes_intent': {'guard_us': 1, 'replay': summarize(replay(port, intent)[1])},
        'slot1_literal_10': {'guard_us': 10, 'replay': summarize(replay(port, literal)[1])},
        'note': 'guard 10 is accepted because slot duration is 10, yet at 80 Mb/s it removes 100 bytes of usable tail',
    }

    # E2: two-hop chain, microsecond plan versus shared and per-port byte plans.
    chain_stream = [{'id': 'probe', 'class': 7, 'bytes': 40, 'deadline': 8,
                     'path': ['bench', 'observer'], 'releases': [11]}]
    plans = {
        'microseconds_2_each': {'bench': [2, 1, 0], 'observer': [2, 0]},
        'bytes_20_each': {'bench': [('bytes', 20), ('bytes', 10), 0],
                          'observer': [('bytes', 20), 0]},
        'bytes_20_bench_50_observer': {'bench': [('bytes', 20), ('bytes', 10), 0],
                                      'observer': [('bytes', 50), 0]},
    }
    out['E2_chain'] = {'octets': 40, 'bench_line_time_us': line_time(40, 80),
                       'observer_line_time_us': line_time(40, 200),
                       'deadline': 19}
    for label, guards in plans.items():
        status, result = replay(port, scenario_from(base, {'bench', 'observer'},
                                                    chain_stream, 60, guards))
        out['E2_chain'][label] = {'status': status, 'replay': summarize(result)}

    # E3: 200 Mb/s byte quantization, 50 versus 51 bytes at a 2 us boundary.
    shot = [{'id': 'probe', 'class': 7, 'bytes': 80, 'deadline': 5,
             'path': ['observer'], 'releases': [12]}]
    out['E3_observer_quantization'] = {
        'octets': 80, 'line_time_us': line_time(80, 200), 'deadline': 17,
        'slot0': {'start': 4, 'end': 18},
        'guard_50_bytes_us': guard_time(50, 200),
        'guard_51_bytes_us': guard_time(51, 200),
    }
    for label, guards in {
            'microseconds_2': {'observer': [2, 0]},
            'bytes_50': {'observer': [('bytes', 50), 0]},
            'bytes_51': {'observer': [('bytes', 51), 0]},
    }.items():
        status, result = replay(port, scenario_from(base, {'observer'}, shot, 60, guards))
        out['E3_observer_quantization'][label] = {'status': status, 'replay': summarize(result)}

    # E4: the same 50 bytes is 2 us at 200 Mb/s but 5 us at 80 Mb/s.
    slow = [{'id': 'probe', 'class': 7, 'bytes': 40, 'deadline': 5,
             'path': ['bench'], 'releases': [11]}]
    fast = copy.deepcopy(slow)
    fast[0]['path'] = ['observer']
    out['E4_rate_dependence'] = {
        'octets': 40, 'deadline': 16,
        'bench_guard_2us': guard_time(0, 80) + 2,
        'bench_guard_50_bytes_us': guard_time(50, 80),
        'observer_guard_50_bytes_us': guard_time(50, 200),
    }
    for label, scenario in [
            ('bench_microseconds_2', scenario_from(base, {'bench'}, slow, 60, {'bench': [2, 1, 0]})),
            ('bench_bytes_50', scenario_from(base, {'bench'}, slow, 60,
                                             {'bench': [('bytes', 50), ('bytes', 10), 0]})),
            ('observer_bytes_50', scenario_from(base, {'observer'}, fast, 60,
                                                {'observer': [('bytes', 50), 0]})),
    ]:
        status, result = replay(port, scenario)
        out['E4_rate_dependence'][label] = {'status': status, 'replay': summarize(result)}

    # The same shared plan applied to both 80 and 200 Mb/s ports in one run.
    dual = [
        {'id': 'bench-probe', 'class': 7, 'bytes': 40, 'deadline': 5,
         'path': ['bench'], 'releases': [11]},
        {'id': 'observer-probe', 'class': 7, 'bytes': 40, 'deadline': 5,
         'path': ['observer'], 'releases': [11]},
    ]
    for label, guards in {
            'shared_2_us': {'bench': [2, 1, 0], 'observer': [2, 0]},
            'shared_50_bytes': {'bench': [('bytes', 50), ('bytes', 10), 0],
                                'observer': [('bytes', 50), 0]},
    }.items():
        status, result = replay(port, scenario_from(base, {'bench', 'observer'},
                                                    dual, 60, guards))
        out['E4_rate_dependence'][label] = {'status': status, 'replay': summarize(result)}

    # E5: byte sums exactly fill a slot; separate integer ceilings do not.
    for label, port_id, octets, guard_b, duration, rate, release, deadline in [
            ('bench', 'bench', 49, 51, 10, 80, 7, 10),
            ('observer', 'observer', 301, 49, 14, 200, 4, 20)]:
        stream = [{'id': 'probe', 'class': 7, 'bytes': octets, 'deadline': deadline,
                   'path': [port_id], 'releases': [release]}]
        guards = {port_id: [('bytes', guard_b), 0, 0]}
        status, result = replay(port, scenario_from(base, {port_id}, stream, 100, guards))
        out.setdefault('E5_byte_sum_versus_time_ceiling', {})[label] = {
            'rate_mbps': rate, 'slot_duration_us': duration,
            'slot_capacity_bytes': (duration * rate) // 8,
            'octets': octets, 'guard_bytes': guard_b,
            'byte_sum': octets + guard_b,
            'line_time_us': line_time(octets, rate),
            'guard_us': guard_time(guard_b, rate),
            'time_sum_us': line_time(octets, rate) + guard_time(guard_b, rate),
            'byte_sum_fits': octets + guard_b <= (duration * rate) // 8,
            'time_sum_fits': line_time(octets, rate) + guard_time(guard_b, rate) <= duration,
            'http_status': status,
            'replay': summarize(result),
        }

    # E6: ending exactly at the guard start is allowed; one byte more is not.
    tail = [{'id': 'probe', 'class': 7, 'bytes': 60, 'deadline': 6,
             'path': ['bench'], 'releases': [9]}]
    out['E6_tail_equality'] = {
        'octets': 60, 'line_time_us': line_time(60, 80), 'deadline': 15,
        'slot0': {'start': 7, 'end': 17},
        'guard_20_bytes_us': guard_time(20, 80),
        'guard_21_bytes_us': guard_time(21, 80),
    }
    for label, guards in {
            'bytes_20': {'bench': [('bytes', 20), ('bytes', 10), 0]},
            'bytes_21': {'bench': [('bytes', 21), ('bytes', 10), 0]},
    }.items():
        status, result = replay(port, scenario_from(base, {'bench'}, tail, 60, guards))
        out['E6_tail_equality'][label] = {'status': status, 'replay': summarize(result)}

    # E7: reinterpreting sealed microsecond integers as bytes changes the run.
    reinterpreted = copy.deepcopy(legacy)
    for port_record in reinterpreted['ports']:
        for slot in port_record['gate']['slots']:
            slot['guard'] = guard_time(slot['guard'], port_record['rate_mbps'])
    status_legacy, legacy_result = replay(port, legacy)
    status_reinterpreted, reinterpreted_result = replay(port, reinterpreted)
    status_compare, comparison = post(port, '/api/compare',
                                     {'base': legacy, 'candidate': reinterpreted})
    out['E7_reinterpret_legacy'] = {
        'legacy_status': status_legacy,
        'reinterpreted_status': status_reinterpreted,
        'legacy_totals': legacy_result['totals'],
        'reinterpreted_totals': reinterpreted_result['totals'],
        'frames_identical': legacy_result['frames'] == reinterpreted_result['frames'],
        'events_identical': legacy_result['events'] == reinterpreted_result['events'],
        'result_digest_equal': digest(legacy_result) == digest(reinterpreted_result),
        'compare_changed_frames': comparison['changed'],
        'note': 'frame-level compare can report zero change while send windows differ; '
                'unit migrations must compare gate windows/events, not only slack',
    }
    flip = [{'id': 'probe', 'class': 7, 'bytes': 60, 'deadline': 7,
             'path': ['bench'], 'releases': [10]}]
    old_guard = scenario_from(base, {'bench'}, flip, 60, {'bench': [2, 1, 0]})
    as_two_bytes = copy.deepcopy(old_guard)
    for slot in as_two_bytes['ports'][0]['gate']['slots']:
        slot['guard'] = guard_time(2, 80)
    out['E7_reinterpret_legacy']['outcome_flip'] = {
        'octets': 60, 'deadline': 17, 'slot0': {'start': 7, 'end': 17},
        'legacy_guard_us_2_usable': 15,
        'two_bytes_at_80_guard_us': guard_time(2, 80), 'two_bytes_usable': 17,
        'legacy': summarize(replay(port, old_guard)[1]),
        'as_two_bytes': summarize(replay(port, as_two_bytes)[1]),
    }

    # E8: sealed v1 bundles, version dispatch, and schema strictness.
    status_seal, sealed = post(port, '/api/seal', legacy)
    checksum = sealed['checksum']
    status_archive, artifact = get(port, f'/api/archive/{checksum}')
    status_verify, verified = post(port, '/api/verify', artifact) if status_archive == 200 else (status_archive, {})
    # Re-label a self-consistent bundle as v2: version dispatch must reject it.
    renamed = copy.deepcopy(artifact)
    renamed['version'] = 'wiretide-replay-2'
    renamed['checksum'] = digest({key: value for key, value in renamed.items() if key != 'checksum'})
    status_v2, v2_body = post(port, '/api/verify', renamed)
    # Replace the scenario with the byte reinterpretation, keep v1 and recompute
    # the checksum: the bundle is self-consistent but no longer re-runs identically.
    swapped = copy.deepcopy(artifact)
    swapped['scenario'] = reinterpreted
    swapped['checksum'] = digest({key: value for key, value in swapped.items() if key != 'checksum'})
    status_swapped, swapped_body = post(port, '/api/verify', swapped)
    # Add a byte-named field without bumping version: v1 parser must reject it.
    byte_named = copy.deepcopy(legacy)
    byte_named['ports'][0]['gate']['slots'][0]['guard_bytes'] = 20
    status_bytes, bytes_body = post(port, '/api/seal', byte_named)
    out['E8_sealed_evidence'] = {
        'seal_status': status_seal,
        'checksum': checksum,
        'archive_status': status_archive,
        'artifact_keys': sorted(artifact) if status_archive == 200 else None,
        'artifact_version': artifact.get('version') if status_archive == 200 else None,
        'gate_slot_keys': sorted(artifact['scenario']['ports'][0]['gate']['slots'][0])
        if status_archive == 200 else None,
        'verify_status': status_verify,
        'verify': verified,
        'relabelled_v2_status': status_v2,
        'relabelled_v2_error': v2_body.get('error'),
        'swapped_scenario_status': status_swapped,
        'swapped_scenario_error': swapped_body.get('error'),
        'guard_bytes_field_status': status_bytes,
        'guard_bytes_field_error': bytes_body.get('error'),
    }

    # E9: microsecond -> byte conversion exactness.
    live = []
    for rate in (80, 200):
        rows = []
        for micros in range(0, 11):
            octets = guard_bytes(micros, rate)
            rows.append({'guard_us': micros, 'guard_bytes': octets,
                         'recompiled_us': guard_time(octets, rate),
                         'exact': guard_time(octets, rate) == micros})
        live.append({'rate_mbps': rate, 'rows': rows,
                     'all_exact': all(row['exact'] for row in rows)})
    low = []
    for rate in range(1, 8):
        for micros in range(1, 6):
            octets = guard_bytes(micros, rate)
            if guard_time(octets, rate) != micros:
                low.append({'rate_mbps': rate, 'guard_us': micros, 'guard_bytes': octets,
                            'recompiled_us': guard_time(octets, rate)})
    out['E9_conversion_exactness'] = {
        'live_rates': live,
        'below_8_mbps_mismatches': low,
        'below_8_mbps_mismatch_count': len(low),
        'exactness_condition': 'B=floor(g*R/8) compiles back to g iff R>=8, or g*R mod 8 < R; below 8 Mb/s some guards collapse to zero or the previous microsecond',
    }

    # E10: byte buckets that compile to one microsecond of guard.
    buckets = {}
    for rate in (80, 200):
        rows = []
        for micros in range(1, 6):
            first = (rate * (micros - 1) + 7) // 8 + 1
            first = 1 + (rate * (micros - 1)) // 8
            last = (rate * micros) // 8
            rows.append({'guard_us': micros, 'first_byte': first, 'last_byte': last,
                         'byte_count': max(0, last - first + 1)})
        buckets[str(rate)] = rows
    out['E10_byte_buckets'] = buckets
    # Show the error of compiling many-to-one byte buckets: ceil picks the
    # smallest byte in each bucket, floor picks the largest.
    bucket_error = []
    for rate in (80, 200):
        rows = []
        for micros in range(1, 6):
            first = 1 + (rate * (micros - 1)) // 8
            last = (rate * micros) // 8
            rows.append({'guard_us': micros, 'first_byte': first, 'last_byte': last,
                         'floor_recompiled_us': guard_time(last, rate),
                         'ceil_recompiled_us': guard_time(first, rate),
                         'floor_matches_target': guard_time(last, rate) == micros,
                         'ceil_matches_target': guard_time(first, rate) == micros})
        bucket_error.append({'rate_mbps': rate, 'rows': rows})
    out['E10_bucket_compile_check'] = bucket_error

    # E11: exact rational byte domain versus the integer-microsecond compiler.
    def rational_case(rate, octets, guard_b, slot_start, slot_end, at):
        frame_us = Fraction(octets * 8, rate)
        guard_us = Fraction(guard_b * 8, rate)
        byte_end = Fraction(at) + frame_us
        guard_start = Fraction(slot_end) - guard_us
        return {
            'rate_mbps': rate, 'octets': octets, 'guard_bytes': guard_b,
            'start_us': at, 'slot_start': slot_start, 'slot_end': slot_end,
            'frame_line_us_exact': f'{float(frame_us):.4f}',
            'guard_line_us_exact': f'{float(guard_us):.4f}',
            'byte_domain_last_bit_us': f'{float(byte_end):.4f}',
            'byte_domain_guard_start_us': f'{float(guard_start):.4f}',
            'byte_domain_admits': byte_end <= guard_start,
            'compiled_frame_us': line_time(octets, rate),
            'compiled_guard_us': guard_time(guard_b, rate),
            'compiled_last_bit_us': at + line_time(octets, rate),
            'compiled_guard_start_us': slot_end - guard_time(guard_b, rate),
            'compiled_admits': at + line_time(octets, rate) <= slot_end - guard_time(guard_b, rate),
        }
    out['E11_byte_domain_versus_compiler'] = {
        'E3_bytes_51_at_200': rational_case(200, 80, 51, 4, 18, 12),
        'E5_bench': rational_case(80, 49, 51, 7, 17, 7),
        'E5_observer': rational_case(200, 301, 49, 4, 18, 4),
    }

    # E12: storing only the compiled microsecond guard loses byte intent.
    loss = []
    for rate, octets in [(80, 11), (80, 15), (80, 35), (200, 26), (200, 51), (200, 74)]:
        compiled_us = guard_time(octets, rate)
        recovered = guard_bytes(compiled_us, rate)
        loss.append({'rate_mbps': rate, 'intended_bytes': octets,
                     'compiled_us': compiled_us, 'recovered_bytes': recovered,
                     'byte_loss': recovered - octets,
                     'roundtrip_exact': recovered == octets})
    out['E12_byte_intent_loss'] = loss

    # E13: a 20-byte guard is "the same 2 us" at 80 but only 1 us at 200.
    # A 325-byte frame that the legacy 2 us promise deferred is admitted.
    big = [{'id': 'probe', 'class': 7, 'bytes': 325, 'deadline': 14,
            'path': ['observer'], 'releases': [4]}]
    out['E13_under_protection_at_200'] = {
        'octets': 325, 'line_time_us': line_time(325, 200), 'deadline': 18,
        'slot0': {'start': 4, 'end': 18},
        'legacy_guard_us': 2, 'legacy_usable_until': 16,
        'twenty_bytes_guard_us_at_200': guard_time(20, 200), 'twenty_bytes_usable_until': 17,
        'legacy_fits_at_4': 4 + line_time(325, 200) <= 16,
        'twenty_bytes_fits_at_4': 4 + line_time(325, 200) <= 17,
    }
    for label, guards in {
            'legacy_microseconds_2': {'observer': [2, 0]},
            'bytes_20': {'observer': [('bytes', 20), 0]},
    }.items():
        status, result = replay(port, scenario_from(base, {'observer'}, big, 60, guards))
        out['E13_under_protection_at_200'][label] = {'status': status, 'replay': summarize(result)}

    # E14: on a rate that is not a multiple of 8, time->byte migration must use
    # the floor byte count and compile with ceil; the ceil byte count recompiles
    # to a larger microsecond guard and can flip a deadline.
    custom_port = {
        'id': 'line100', 'source': 'in', 'target': 'out', 'rate_mbps': 100,
        'propagation': 0,
        'queues': [{'class': 7, 'bytes': 800}],
        'gate': {'phase': 0, 'slots': [{'duration': 10, 'open': [7], 'guard': 1}]},
    }
    custom_stream = [{'id': 'probe', 'class': 7, 'bytes': 70, 'deadline': 8,
                      'path': ['line100'], 'releases': [3]}]
    floor_bytes, ceil_bytes = guard_bytes(1, 100), -(-(1 * 100) // 8)
    floor_us = guard_time(floor_bytes, 100)
    ceil_us = guard_time(ceil_bytes, 100)
    custom = {'title': 'custom guard unit', 'horizon': 60,
              'ports': [copy.deepcopy(custom_port)], 'streams': custom_stream}
    results = {}
    for label, guard_us in (('legacy', 1), ('floor_bytes', floor_us),
                            ('ceil_bytes', ceil_us)):
        case = copy.deepcopy(custom)
        case['ports'][0]['gate']['slots'][0]['guard'] = guard_us
        status, result = replay(port, case)
        results[label] = {'guard_us': guard_us, 'status': status,
                          'replay': summarize(result)}
    out['E14_non_multiple_of_8_migration'] = {
        'rate_mbps': 100, 'legacy_guard_us': 1,
        'floor_migration_bytes': floor_bytes, 'floor_recompiled_us': floor_us,
        'ceil_migration_bytes': ceil_bytes, 'ceil_recompiled_us': ceil_us,
        'results': results,
    }

    out['checks'] = verify_claims(out)
    return out


def verify_claims(out: dict) -> list[dict]:
    """Turn the recorded replays into pass/fail statements about the review."""
    e1 = out['E1_migration']
    e2 = out['E2_chain']
    e3 = out['E3_observer_quantization']
    e4 = out['E4_rate_dependence']
    e6 = out['E6_tail_equality']
    e7 = out['E7_reinterpret_legacy']
    e8 = out['E8_sealed_evidence']
    e11 = out['E11_byte_domain_versus_compiler']
    # Bytefit-but-timeover witnesses in the exact byte domain:
    # the last bit lands before the guard start, yet ceil(line)+ceil(guard)>slot.
    byte_fit_time_fail = []
    for rate, duration, start in [(80, 10, 7), (200, 14, 4)]:
        capacity = duration * rate // 8
        for octets in range(capacity, 0, -1):
            remaining = capacity - octets
            frame_us = (octets * 8 + rate - 1) // rate
            guard_us = (remaining * 8 + rate - 1) // rate
            exact_last_bit = octets * 8 / rate
            exact_guard_start = duration - remaining * 8 / rate
            if frame_us + guard_us > duration and exact_last_bit <= exact_guard_start:
                byte_fit_time_fail.append({
                    'rate_mbps': rate, 'slot_duration_us': duration,
                    'slot_start': start, 'slot_end': start + duration,
                    'slot_capacity_bytes': capacity, 'octets': octets,
                    'guard_bytes': remaining, 'byte_sum': octets + remaining,
                    'line_time_us': frame_us, 'guard_us': guard_us,
                    'time_sum_us': frame_us + guard_us,
                    'byte_domain_last_bit_offset_us': f'{exact_last_bit:.4f}',
                    'byte_domain_guard_start_offset_us': f'{exact_guard_start:.4f}',
                    'byte_domain_admits': exact_last_bit <= exact_guard_start,
                })
                break
    out['E11_byte_fit_compiler_refusal'] = byte_fit_time_fail
    e13 = out['E13_under_protection_at_200']
    e14 = out['E14_non_multiple_of_8_migration']
    e5 = out['E5_byte_sum_versus_time_ceiling']

    def status(replay):
        return replay['frames'][0][1], replay['frames'][0][4]

    def send(replay, port):
        return next(row for row in replay['sends'] if row[1] == port)

    claims = [
        ('E1: byte round-trip at 80/200 reproduces every frame, event and total',
         e1['frames_identical'] and e1['events_identical'] and e1['result_digest_equal']
         and e1['compare_changed'] == 0),
        ('E1: per-port migration recompiles to the legacy microsecond guard exactly',
         all(row['exact'] for port in e1['conversion'] for row in port['slots'])),
        ('E1b: literal 20/50 byte values are rejected by the v1 strict schema',
         out['E1b_literal_byte_fill']['cases'][0]['http_status'] == 400
         and out['E1b_literal_byte_fill']['cases'][1]['http_status'] == 400),
        ('E1b: literal 10 in a 10 us slot is silently a tenfold guard and strands the frame',
         status(out['E1b_literal_byte_fill']['slot1_10_bytes_intent']['replay'])[0] == 'on-time'
         and status(out['E1b_literal_byte_fill']['slot1_literal_10']['replay'])[0] == 'pending-expired'),
        ('E2: microseconds-2 plan and 20 bytes everywhere disagree on the chain (late -2 vs on-time +1)',
         status(e2['microseconds_2_each']['replay']) == ('late', -2)
         and status(e2['bytes_20_each']['replay']) == ('on-time', 1)),
        ('E2: faithful per-port bytes (20/50) preserves the legacy late -2 conclusion',
         status(e2['bytes_20_bench_50_observer']['replay']) == ('late', -2)),
        ('E2: hop arrival is send end plus propagation (15 + 1 = 16, 17 + 1 = 18)',
         send(e2['bytes_20_each']['replay'], 'observer')[3] + 1
         == e2['bytes_20_each']['replay']['frames'][0][2]),
        ('E3: 50 and 51 bytes straddle a whole microsecond at 200 Mb/s (2 us vs 3 us)',
         e3['guard_50_bytes_us'] == 2 and e3['guard_51_bytes_us'] == 3
         and status(e3['bytes_50']['replay']) == ('on-time', 0)
         and status(e3['bytes_51']['replay']) == ('late', -6)),
        ('E4: the same 50 bytes is 5 us at 80 Mb/s and 2 us at 200 Mb/s',
         e4['bench_guard_50_bytes_us'] == 5 and e4['observer_guard_50_bytes_us'] == 2
         and status(e4['bench_bytes_50']['replay']) == ('late', -5)
         and status(e4['observer_bytes_50']['replay']) == ('on-time', 2)),
        ('E4: one shared plan cannot serve both rates (2 us both passes, 50 bytes both fails at 80)',
         e4['shared_2_us']['replay']['totals'] == {'on-time': 2}
         and e4['shared_50_bytes']['replay']['totals'] == {'on-time': 1, 'late': 1}),
        ('E5: whole bytes can exactly fill a slot while the two integer ceilings overflow it',
         all(row['byte_sum_fits'] and not row['time_sum_fits']
             for row in out['E5_byte_sum_versus_time_ceiling'].values())),
        ('E6: ending exactly at the guard start is admitted; 21 bytes is deferred',
         status(e6['bytes_20']['replay']) == ('on-time', 0)
         and status(e6['bytes_21']['replay']) == ('late', -8)),
        ('E7: reading a sealed 2 us guard as 2 bytes flips late -6 to on-time +1',
         status(e7['outcome_flip']['legacy']) == ('late', -6)
         and status(e7['outcome_flip']['as_two_bytes']) == ('on-time', 1)),
        ('E7: the flip leaves frame totals unchanged but changes send windows and the result digest',
         e7['frames_identical'] and not e7['events_identical'] and not e7['result_digest_equal']),
        ('E7: frame-level compare scores zero change although gate windows changed',
         e7['compare_changed_frames'] == 0 and not e7['events_identical']),
        ('E8: v1 sealed bundle verifies, a v2 relabel and a byte-named field are rejected',
         e8['verify_status'] == 200 and e8['verify']['valid']
         and e8['relabelled_v2_status'] == 400 and e8['guard_bytes_field_status'] == 400),
        ('E8: a self-consistent checksum over a reinterpreted scenario still fails re-execution',
         e8['swapped_scenario_status'] == 400),
        ('E11: the byte domain admits 51 bytes at 200 while the integer compiler defers it',
         e11['E3_bytes_51_at_200']['byte_domain_admits']
         and not e11['E3_bytes_51_at_200']['compiled_admits']),
        ('E11: a time-fit can never overflow the byte sum (compiler is only ever conservative)',
         e11['E5_bench']['byte_domain_admits'] is False
         or (e11['E5_bench']['byte_domain_admits']
             and not e11['E5_bench']['compiled_admits'])),
        ('E13: copying a 20-byte guard to 200 Mb/s shrinks 2 us to 1 us and admits a 325-byte frame',
         not e13['legacy_fits_at_4'] and e13['twenty_bytes_fits_at_4']
         and status(e13['legacy_microseconds_2']['replay']) == ('late', -14)
         and status(e13['bytes_20']['replay']) == ('on-time', 0)),
        ('E14: at 100 Mb/s floor gives 12 bytes / 1 us exact, ceil gives 13 bytes / 2 us and flips a deadline',
         e14['floor_recompiled_us'] == e14['legacy_guard_us'] == 1
         and e14['ceil_recompiled_us'] == 2
         and status(e14['results']['floor_bytes']['replay']) == ('on-time', 2)
         and status(e14['results']['ceil_bytes']['replay']) == ('late', -5)),
        ('E11/E5: tight byte fill is allowed by exact last-bit time but refused once both terms ceil',
         all(row['byte_sum'] <= row['slot_capacity_bytes']
             and row['time_sum_us'] > row['slot_duration_us']
             and row['byte_domain_admits']
             for row in out['E11_byte_fit_compiler_refusal'])
         and all(row['byte_sum'] == row['slot_capacity_bytes'] and not row['time_sum_fits']
                 for row in e5.values())),
        ('E9: microsecond-to-byte conversion is exact at 80 and 200 Mb/s for 0..10 us',
         all(rate['all_exact'] for rate in out['E9_conversion_exactness']['live_rates'])),
    ]
    return [{'claim': text, 'pass': bool(ok)} for text, ok in claims]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=None)
    options = parser.parse_args()
    # Ensure replaying this script never mutates the checked-in examples.
    base = decode(SAMPLE.read_bytes())
    with TemporaryDirectory(prefix='guard-units-') as folder, Server(0, Path(folder)) as server:
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05})
        thread.start()
        try:
            evidence = collect(server.server_port, base)
        finally:
            server.shutdown()
            thread.join()
    text = json.dumps(evidence, ensure_ascii=False, indent=2, sort_keys=True)
    if options.output:
        options.output.parent.mkdir(parents=True, exist_ok=True)
        options.output.write_text(text + '\n')
    failed = [row for row in evidence['checks'] if not row['pass']]
    for row in evidence['checks']:
        print(('PASS  ' if row['pass'] else 'FAIL  ') + row['claim'], file=sys.stderr)
    print(f'{len(evidence["checks"]) - len(failed)}/{len(evidence["checks"])} claims pass',
          file=sys.stderr)
    print(text)
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
