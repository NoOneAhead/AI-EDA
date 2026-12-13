"""Reconstruct connectivity from DSL and assembly exports, never from synthesis IR.
Use a separate dense complex solver and independent Gerber/Excellon contact graph.
"""
import csv
from importlib.metadata import version
import json
import re
import sys
from pathlib import Path

import numpy as np
from scipy.optimize import brentq
from verify_050 import check
from verify_stm32 import rotate, lands, um

ROOT = Path(__file__).resolve().parents[1]


def read(p):
    return json.loads(p.read_bytes())


def quantity(q):
    if isinstance(q, (int, float)):
        return q
    v, scale = re.fullmatch(r"([.0-9+-]+)([pnumkM]?)(?:V|Ohm|R|F|Hz|dB|mm)?", q).groups()
    return float(v) * {'p': 1e-12, 'n': 1e-9, 'u': 1e-6, 'm': .001, 'k': 1000, 'M': 1e6, '': 1}[scale]


def package(row):
    ref, mpn = row['Ref'], row['MPN']
    if ref[0] == 'J':
        n = int(mpn.split('-')[1]) - 100
        for i in range(n):
            for y in [1270, -1270]:
                yield 1270 * (2*i-n+1), y, 1800, 1800, 1020
    elif mpn in ('ATtiny412-SSN', 'TLV9002IDR'):
        for i in range(8):
            yield (-2700 if i < 4 else 2700), (3-2*min(i, 7-i))*635, 1550, 600, 0
    elif mpn == "REF3433IDBVR":  # SBAS804G, p27, DBV0006A top view
        for i in range(6):
            yield (-1300 if i<3 else 1300), (1-min(i,5-i))*950,1100,600,0
    elif ref.startswith('U'):
        yield from lands({'STM32F103C8T6': 'U1', 'TLV75533PDBVR': 'U2'}[mpn])
    else:
        yield from lands(ref)


def decode(folder):
    board = (folder/'source.board').read_text(encoding='utf8')
    catalog = dict(re.findall(r'^(\w+) = device\("([^"]+)"\)', board, re.M))
    def rows(f):
        with (folder/f).open(encoding='utf8', newline='') as h:
            return list(csv.DictReader(h))
    bom = rows('bom.csv')
    assert len(bom) == len(catalog)
    assert {p['Ref']: p['MPN'] for p in bom} == catalog
    paths, pin_names = {}, {}
    for row in bom:
        ref = row['Ref']
        path = ROOT/'library'/(row['MPN']+'.json')
        d = read(next(p for p in (path, ROOT/'library/knowledge/devices'/path.name, ROOT/'library/options/devices'/path.name) if p.is_file()))
        pin_names[ref] = [s['name'] for s in d['pins']]
        if ref[0] in 'RC':
            assert row['Value'] == d['parameters']['value']
    for net, pins in re.findall(r'^net (\w+) = \[([^\]]+)\]', board, re.M) + [
            ('~', group) for group in re.findall(r'^nc = \[([^\]]+)\]', board, re.M)]:
        for pin in pins.split(','):
            ref, key = pin.split('.')
            pad = int(key) if key.isdigit() else pin_names[ref].index(key)+1
            assert (ref, pad) not in paths
            paths[ref, pad] = net if net != '~' else '~'+pin
    position = {p['Ref']: p for p in rows('placement.csv')}
    assert set(position) == catalog.keys()
    pads = []
    for item in bom:
        ref = item['Ref']
        pl = position[ref]
        angle = int(pl['Angle_ccw'])
        shapes = list(package(item))
        assert len(shapes) == len(pin_names[ref])
        for i, (x, y, w, h, hole) in enumerate(shapes, 1):
            x, y = rotate(x, y, angle)
            if angle % 180:
                w, h = h, w
            pads.append((um(float(pl['X_mm']))+x, um(float(pl['Y_mm']))+y, w, h,
                         hole, bool(hole), paths[ref, i]))
    assert len(pads) == len(paths)
    return bom, paths, pads


def analog(intent, bom, nets, row):
    # Eliminate ideal voltage sources. Amp outputs use voltage constraints
    # with the same explicitly assumed low-frequency gain, no Rust stamps.
    source, load = intent['input'], intent['output']
    fixed = {'GND': 0., 'VCC': quantity(intent.get('rail', intent['supply']))}
    fixed['VIN'] = quantity(intent['supply'])
    assert nets['J1', 3] == 'IN' and nets['J2', 1] == 'OUT'
    resistance = quantity(source['resistance'])
    parts = []
    amps = []
    for p in bom:
        k = p['Ref']
        if k[0] in 'RC':
            parts.append((k, nets[k, 1], nets[k, 2], quantity(p['Value'])))
        elif p['MPN'] == 'TLV9002IDR':
            assert nets[k, 8] == 'VCC' and nets[k, 4] == 'GND'
            amps.extend([(nets[k, o], nets[k, a], nets[k, b]) for o, a, b in [(1, 3, 2), (7, 5, 6)]])
        elif p["MPN"] == "REF3433IDBVR":
            assert [nets[k, i] for i in range(1,7)] == ["GND","GND","VIN","VIN","VREF","VREF"]
            fixed["VREF"]=3.3
        elif p['MPN'] == 'TLV75533PDBVR':
            assert [nets[k, i] for i in (1, 2, 3, 5)] == ['VIN', 'GND', 'VIN', 'VCC']
        else:
            assert k[0] == 'J'
    parts.append(('Rload', 'OUT', 'GND', quantity(load['load'])))
    if resistance:
        parts.append(('Rsrc', 'source', 'IN', resistance))
    fixed['source' if resistance else 'IN'] = quantity(source['bias'])
    nodes = sorted({v for v in nets.values() if not v.startswith('~')} - fixed.keys())
    idx = {n: i for i, n in enumerate(nodes)}

    def calc(f, alter=None):
        bias = f is None
        drive = fixed if bias else {k: float(k in ('source', 'IN')) for k in fixed}
        a = np.zeros((len(nodes), len(nodes)), dtype=complex)
        b = np.zeros(len(nodes), dtype=complex)
        def stamp(i, net, y):
            if net in idx:
                a[i, idx[net]] += y
            else:
                b[i] -= drive[net]*y
        for name, p, q, value in parts:
            v = (alter or {}).get(name, value)
            y = 1j*2*np.pi*(f or 0)*v if name[0] == 'C' else 1/v
            for x, z in [(p, q), (q, p)]:
                if x in idx:
                    stamp(idx[x], x, y)
                    stamp(idx[x], z, -y)
        for out, pos, neg in amps:
            i = idx[out]
            a[i], b[i] = 0, 0
            stamp(i, out, 1)
            stamp(i, pos, -100000)
            stamp(i, neg, 100000)
        return np.linalg.solve(a, b)[idx['OUT']]

    dc = calc(None).real
    gain = calc(.001).real
    wave = row['electrical']['ac']['waveform']
    error = max(abs(calc(sample[0])-complex(*sample[3:5])) for sample in wave)
    fc = brentq(lambda f: abs(calc(f))-abs(gain)/np.sqrt(2), .001, wave[-1][0])
    m = row['metrics']
    assert abs(m['bias_v']-dc) < 1e-8 and abs(gain-m['gain']) < 1e-8 and error < 1e-7
    assert abs(m['cutoff_hz']/fc-1) < .003
    if 'pass' in intent:
        for name, sign in [('pass', 1), ('stop', -1)]:
            hz, db = map(quantity, intent[name])
            value = -20*np.log10(abs(calc(hz)))
            assert sign*(value-db) <= 1e-8 and abs(m[name+'_db']-value) < 1e-8
    else:
        for k, value in [('bias', dc), ('gain', gain), ('cutoff', fc)]:
            lo, hi = map(quantity, load[k])
            assert lo <= value <= hi
    axes = row['electrical']['axes']
    parts_by_id = {p[0]: p[3] for p in parts}
    corners = row['electrical']['corners']
    assert len(corners) == 2**len(axes)
    for sample in corners:
        alt = {name: parts_by_id[name]*(1+tol*(1 if sample['mask'] & 1 << i else -1))
               for i, (_, name, _, tol) in enumerate(axes)}
        assert abs(calc(None, alt).real - sample['bias_v']) < 1e-8
        if 'gain' in sample:
            assert abs(calc(.001, alt).real-sample['gain']) < 1e-8
        for band in ('pass', 'stop'):
            if band in intent:
                loss = -20*np.log10(abs(calc(quantity(intent[band][0]), alt)))
                assert abs(loss - sample[band+'_db']) < 1e-7
    return dict(bias_v=dc, gain=gain, cutoff_hz=fc, complex_max_abs=error,
                ac_points=len(wave), corners=len(corners))


def audit(root):
    results = {}
    for report in sorted(root.glob('*/search.json')):
        obj = read(report)
        intent = read(report.parent/'source.intent')
        assert intent == obj['intent']
        for row in obj['candidates']:
            folder = report.parent/row['id']
            bom, nets, pads = decode(folder)
            board = intent['board']
            supplied = dict(size=tuple(float(v.removesuffix('mm')) for v in board['size']),
                            layers=board['layers'], pads=pads)
            rail = re.search(r"^class rail power width=([0-9.]+)mm gap=([0-9.]+)mm = (.+)$",
                             (folder/'source.board').read_text(encoding="utf8"),re.M)
            width = um(float(rail.group(1)))
            assert width>=250 and um(float(rail.group(2)))==200
            supplied.update(power_width_um=width,rail_nets=rail.group(3).split(','))
            assert {'VCC','GND'}<=set(supplied['rail_nets'])
            result = dict(artwork=check(folder, supplied=supplied))
            if intent['function'] == 'mcu':
                group = row['trace']['mux']
                assert row['status'] == 'unknown'
                units = set()
                for i in group['selected']:
                    assert i['unit'] not in units
                    units.add(i['unit'])
                    for pin in i['assignments'].values():
                        assert nets[group['controller'], pin['pad']] == nets[i['header'], pin['header_pin']]
                result['units'] = sorted(units)
            else:
                result['numeric'] = analog(intent, bom, nets, row)
            results[report.parent.name+'/'+row['id']] = result
            print(report.parent.name, row['id'], 'checked')
    assert results
    data = dict(results=results, versions={k: version(k) for k in ('scipy','numpy','gerbonara','shapely')})
    (root/'independent.json').write_text(json.dumps(data, indent=2)+'\n', encoding='utf8')


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('assertions required')
    audit(Path(sys.argv[1]))
