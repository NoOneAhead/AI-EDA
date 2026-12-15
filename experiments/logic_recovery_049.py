"""Cold replay of opt-in board receiver edits and independent port plateaus.

Only the public examples are consumed. Each directory is created once. DFT
CAM here is a geometric probe review and remains blocked for manufacture.
"""
import argparse
import copy
import json
import math
import subprocess
from pathlib import Path


def read(path):
    return json.loads(Path(path).read_bytes())


def example_claims():
    # Assumed peer specifications, not an assertion about actual accessories.
    uart = dict(rx_vih_v=2, rx_vil_v=.8, rx_ceiling_v=3.6, rx_load_ma=.1,
                tx_voh_v=2.7, tx_vol_v=.4, tx_ceiling_v=3.1, tx_drive_ma=1)
    i2c = dict(total_pf=120, sink_ma_at_0v4=3, rx_ceiling_v=3.6,
               open_drain=True, local_pullups_only=True)
    return [dict(port='uart1', draw_ma=[1, 20], uart=uart),
            dict(port='uart2', draw_ma=[2, 30], uart=dict(uart)),
            dict(port='i2c1', draw_ma=[3, 30], i2c=i2c)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--examples', default=Path('examples/acceptance'), type=Path)
    parser.add_argument('--reuse-system', type=Path)
    parser.add_argument('--reuse-mcu', type=Path)
    parser.add_argument('--extended', action='store_true', help='Also replay two-board scopes and bad peer contracts')
    parser.add_argument('--cam', action='store_true', help='Read back review CAM with cam_022 and Shapely')
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError('run without python optimization')
    args.out.mkdir(parents=True, exist_ok=False)

    def save(name, value):
        (args.out / (name + '.json')).write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')

    def run(name, q, *, folder=None, reuse=None):
        save(name + '.source', q)
        if reuse:
            data = read(reuse)
        else:
            cmd = [str(args.exe.resolve()), 'hdi', '-']
            if folder:
                cmd += ['--out', str(folder)]
            p = subprocess.run(cmd, input=json.dumps(q).encode(), capture_output=True, timeout=600)
            if not p.stdout:
                raise RuntimeError(p.stderr[:1000])
            data = json.loads(p.stdout)
        save(name, data)
        return data

    spec = dict(read(args.examples / 'system-brief.json'), recover=True, detail=True)
    result = run('system', spec, reuse=args.reuse_system)
    assert result['wiring_ok'] and not result['ok'] and not result['qualified'] and not result['production']
    preserved = len([x for issue in result['holds'] for x in issue.get('issues', []) if x.endswith('.input_range')])
    assert preserved == 8
    recovered = result['recovery']
    assert recovered['conditional_dc'] and recovered['geometry_ok'] and not recovered['ok']
    assert not recovered['local_power_screen'] and not recovered['measured']
    old = {x['id']: x['design'] for x in result['materialized']['boards']}
    assert old.keys() == {b['id'] for b in recovered['boards']}
    baseline = dict(result['materialized'])
    del baseline['recover']
    raw = run('baseline', baseline)
    assert raw['key'] == result['key'] and raw['cables'] == result['cables'] and 'recovery' not in raw
    report = {'boards': [], 'input_domains_preserved': preserved, 'qualified': False,
              'measured': False, 'release_slew_risk': recovered.get('pull_only_slew_risk_count')}
    for i, board in enumerate(recovered['boards']):
        prefix = f'eco-{i}'
        parent = old[board['id']]
        design = board['design']
        a, b = parent['solution'], design['solution']
        assert parent['key'] == board['source_key'] != design['key']
        assert b['ok'] and not b['open']
        for key in ('grid', 'size', 'line', 'gap', 'process', 'copper', 'planes', 'dielectric', 'rules', 'budget'):
            assert b['board'][key] == a['board'][key], key
        old_parts = {x['id']: x for x in a['board']['parts']}
        for part in b['board']['parts']:
            if part['id'] in old_parts:
                for attr in ('at', 'rot', 'bottom'):
                    assert part[attr] == old_parts[part['id']][attr]
        changed = {g['net'] for g in board['gates']}
        routing = {r['net']: r for r in b['routes']}
        clean = 0
        for r in a['routes']:
            net = r['net']
            if net in changed:
                continue
            if net in {b['board']['ground'], 'V33'}:
                for shape in ('lines', 'vias'):
                    assert routing[net][shape][:len(r[shape])] == r[shape]
            else:
                assert routing[net] == r
                clean += 1
        review = board['review']
        candidate = review['candidate']
        assert review['access']['status'] == 'geometry_pass'
        assert not review['ok'] and review['artifact']['status'] == 'blocked'
        # Re-read only geometric artwork through the probe operation.
        cam = args.out / f'{prefix}-probe-cam'
        cold = run(prefix + '-dft', dict(op='power_access', board=b['board'], routes=b['routes'],
                                        detail=True, repair=True), folder=cam if args.cam else None)
        assert cold['ok'] and cold['key'] == candidate['key'] and cold['routes'] == candidate['routes']
        parsed = None
        if args.cam:
            from cam_022 import verify
            lib = read('library/hdi/index.json')['entries'] | read('library/hdi/parts23.json')
            parsed = verify(cam, cold['board'], cold['routes'], lib)
        power = run(prefix + '-rail', dict(op='rail_audit', board=cold['board'], routes=cold['routes'],
                                          conditions=design['recommended_conditions']))
        assert power['board'] == candidate['key']
        assert power['ok'] == review['power']['ok']
        assert math.isclose(power['max_rise_k'], review['power']['max_rise_k'], abs_tol=2e-6)
        # Intentionally remove an entire new receiver branch and keep the
        # claimed ok flag in the original. Physical check must expose the open.
        damaged = [r for r in b['routes'] if r['net'] != board['gates'][0]['external_net']]
        rejected = run(prefix + '-open', dict(op='check', board=b['board'], routes=damaged))
        assert not rejected.get('ok') and (rejected.get('error') or rejected.get('open'))
        report['boards'].append(dict(board=board['id'], key=design['key'], probe_key=cold['key'],
            parts=len(b['board']['parts']), nets=len(b['routes']), frozen_signal_runs=clean,
            added_receivers=len(changed), rise_k=power['max_rise_k'], electrical_hold=not power['ok'],
            positions=board['positions'], expanded=board['expanded'], cam=parsed))
    assert any(b['electrical_hold'] for b in report['boards'])

    q = dict(op='mcu_carrier', source=dict(read(args.examples / 'mcu.json'), detail=True),
             detail=True, stage='review', claims=example_claims())
    z = run('claims', q, reuse=args.reuse_mcu)
    assert z['ok'] and not z['accepted']
    normalized = [{key: val for key, val in c.items() if val is not None} for c in z['replay']['claims']]
    assert normalized == q['claims']
    assessment = z['port_review']
    assert assessment['ok'] and assessment['total_ma'] == [6, 80] and assessment['dft_key'] == z['dft_key']
    assert not assessment['transient_verified']
    rise = assessment['ports'][2]['evaluation']
    assert rise['screen_total_pf'] == 120
    assert math.isclose(rise['rise_ns'], z['rise_ns'], abs_tol=1e-9)
    contact = z['review']['candidate']
    planes = []
    for i, case in enumerate(assessment['power_cases']):
        c = case['conditions']
        second = run(f'plateau-{i}', dict(op='rail_audit', board=contact['board'], routes=contact['routes'], conditions=c))
        assert case['ok'] and second['ok'] and second['board'] == assessment['dft_key']
        assert math.isclose(second['max_rise_k'], case['result']['max_rise_k'], abs_tol=2e-6)
        loads = {tuple(x['sink']): x['amps'] for x in c['loads']}
        for p in assessment['ports']:
            assert math.isclose(loads[tuple(p['power'])], p['draw_ma'][i]*.001, abs_tol=1e-12)
        planes.append(dict(rise_k=second['max_rise_k'], rail_margin_v=case['rail_margin_v'],
                           current_ma=case['load_a'] * 1e3))
    report['carrier'] = dict(key=z['dft_key'], external_ma=assessment['total_ma'], plateau=planes, rise_ns=rise['rise_ns'])
    if args.extended:
        for i, edge in enumerate(baseline['links']):
            ids = {edge[side]['board'] for side in ('a', 'b')}
            two = dict(baseline, boards=[b for b in baseline['boards'] if b['id'] in ids], links=[edge], recover=True)
            y = run(f'pair-{i}', two)
            assert y['wiring_ok'] and not y['recovery']['ok']
            assert y['recovery']['channels'] == (3 if edge['protocol'] == 'uart' else 5)
            report.setdefault('pair_geometry', {})[edge['id']] = y['recovery']['geometry_ok']
        rejected = []
        for name in ('budget', 'duplicate', 'debug', 'sink', 'leakage', 'range', 'drive', 'load', 'direction'):
            bad = copy.deepcopy(q)
            claims = bad['claims']
            if name == 'budget':
                claims[2]['draw_ma'][1] += .1
            elif name == 'duplicate':
                claims[1]['port'] = claims[0]['port']
            elif name == 'debug':
                claims[0]['port'] = 'debug'
            elif name == 'sink':
                claims[2]['i2c']['sink_ma_at_0v4'] = .5
            elif name == 'leakage':
                claims[1]['uart']['tx_drive_ma'] = .0001
            elif name == 'range':
                claims[1]['uart']['tx_ceiling_v'] = 5.
            elif name == 'drive':
                claims[0]['uart']['rx_load_ma'] = 8.1
            elif name == 'load':
                claims[2]['i2c']['total_pf'] = 159
            else:
                claims[2]['i2c']['open_drain'] = False
            ans = run('reject-' + name, bad)
            assert not ans.get('ok') and (ans.get('error') or ans.get('port_review', {}).get('failures')), name
            rejected.append(name)
        report['mcu_rejected'] = rejected
    save('summary', report)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()
