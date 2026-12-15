"""Build and exercise the portable archive. Python 3.11+ standard library only.

Run cargo build --release --locked first. The existing versioned archive is
left untouched on failure. Other versions are never replaced.
"""
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import tomllib
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
VERSION = tomllib.loads((ROOT / 'Cargo.toml').read_text(encoding='utf-8'))['package']['version']
OUTPUT = Path('output/v0.7.0')
OLD = Path('output/v0.8.0')
NEW = Path('output/v0.9.0')
LATEST = Path('output/v0.10.0')
CURRENT = Path('output/v0.11.0')
JOBS = Path('output/v0.12.0')
CASES = ['analog', 'crossing', 'filter', 'filter4', 'mcu', 'quad', 'stm32', 'stm32-4', 'f405', 'coupon6', 'coupon8', 'f405-clock', 'conditioner','distribution','distribution-best','stm32-pullups','f405-sync']
BIN = Path('dist/aieda.exe')


def package(dest):
    binary = Path(os.getenv('AIEDA_PACKAGE_EXE', ROOT / 'target/release/aieda.exe')).read_bytes()
    pe, = struct.unpack_from('<I', binary, 60)
    if binary[pe:pe+6] != b'PE\0\0\x64\x86':
        raise ValueError('Expected x86-64 PE executable')
    entries = {BIN.as_posix(): binary}
    patterns = ['README.md', 'CHANGELOG.md', 'docs/*.md', 'library/*.json', 'library/*.sha256',
                'library/materials/*.json','library/materials/*.sha256','experiments/*_070.py',
                'library/electrical/*.json', 'library/electrical/*.sha256',
                'examples/*.board', 'examples/*.circuit', 'examples/edit_session.py', 'experiments/*_060.py', 'experiments/bench_040.py',
                'experiments/check_exports.py', 'experiments/verify_stm32.py',
                'experiments/validate_incremental.py', 'experiments/bench_050.py',
                'experiments/verify_050.py', 'experiments/validate_050.py',
                'experiments/compare_050.py', 'experiments/search_lab_050.py',
                'experiments/review_050.py',
                f'{OUTPUT.as_posix()}/*.json', f'{OUTPUT.as_posix()}/views/*.svg', f'{OUTPUT.as_posix()}/conditioning-*/*',
                f'{OUTPUT.as_posix()}/experiments/*.json*']
    patterns.extend(f'{OUTPUT.as_posix()}/{case}/*' for case in CASES)
    patterns.extend(['examples/intent/*.intent','examples/intent/*.json','experiments/*_080.py'])
    for group in ('topologies','mux','roles'):
        patterns.extend([f'library/{group}/*.json',f'library/{group}/*.sha256'])
    patterns.extend([f'{NEW.as_posix()}/*.json',f'{NEW.as_posix()}/*/*.intent',
                     f'{NEW.as_posix()}/*/*.json',f'{NEW.as_posix()}/*/*/*'])
    patterns.extend([f'{OLD.as_posix()}/*.json',f'{OLD.as_posix()}/*/*.intent',
                     f'{OLD.as_posix()}/*/*.json',f'{OLD.as_posix()}/*/*/*',
                     'knowledge/*.py','knowledge/*.json','knowledge/facts/*.csv','experiments/*_090.py',
                     'library/knowledge/index.json','library/knowledge/index.sha256',
                     'library/knowledge/devices/*.json','library/knowledge/devices/*.sha256',
                     'library/knowledge/electrical/*.json','library/knowledge/electrical/*.sha256',
                     'library/knowledge/fixtures/*.circuit','library/knowledge/records/*.json',
                     'library/knowledge/views/*.svg','library/knowledge/curves/*.json'])
    patterns.extend(['library/options/devices/*.json','library/options/devices/*.sha256',
                     'library/options/electrical/*.json','library/options/electrical/*.sha256',
                     'library/supply/market.json','library/supply/LICENSE.txt',
                     'experiments/*_010.py','supply/*.py','supply/estimate.json'])
    # Only release benchmarks, never the user's local ERP, quote DB or credentials.
    patterns.extend(f'{LATEST.as_posix()}/{name}.json' for name in
                    ('catalog','procurement','joint-lab','oracle','performance','pre-index',
                     'reference','screened','faults'))
    for group in ['reference','optimization','faults']:
        for path in sorted((ROOT/LATEST/group).rglob('*')):
            if path.is_file():
                if path.suffix not in ('.board','.csv','.drl','.gbr','.intent','.json','.svg'):
                    raise ValueError(path)
                patterns.append(path.relative_to(ROOT).as_posix())
    patterns.extend(['library/process/*.json','experiments/*_011.py'])
    for group in ('industrial','sense','sense-variant','sense-panel','batch-10','batch-100','batch-1000',
                  'B2opt-vcut','B2opt-2x2','distribution-2x2','distribution-vcut','repair','test-plan'):
        patterns.append(f'{CURRENT.as_posix()}/{group}/*')
    for name in ('history','samples','electrical','panels','faults','performance','repair-evidence','review','cross'):
        patterns.append(f'{CURRENT.as_posix()}/{name}.json')
    patterns.extend(['experiments/*_012.py','library/job/heights.json','examples/jobs/*.json'])
    for name in ('engineering','faults','performance','integrity'):
        patterns.append(f'{JOBS.as_posix()}/{name}.json')
    report = json.loads((ROOT/JOBS/'engineering.json').read_bytes())['cases']
    for name,record in report.items():
        if not name.isascii() or not name.replace('-','').isalnum():
            raise ValueError(name)
        folder = JOBS/'jobs'/name
        patterns.append((folder/'job.json').as_posix())
        patterns.append((folder/'revisions/*.json').as_posix())
        for path in (ROOT/folder/'objects').iterdir():
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=path.name:
                raise ValueError(path)
            patterns.append(path.relative_to(ROOT).as_posix())
        if record['summary'].get('candidate'):
            folder=JOBS/'cam'/name
            manifest=json.loads((ROOT/folder/'manifest.json').read_bytes())
            for file in [*manifest['sha256'],'manifest.json']:
                if Path(file).name!=file or Path(file).suffix not in ('.gbr','.drl','.csv','.json','.txt','.svg','.board','.gbrjob'):
                    raise ValueError(file)
                patterns.append((folder/file).as_posix())
    patterns.extend(['experiments/*_013.py','examples/review/*.json'])
    for name in ('audit','engineering','joint','merges','performance'):
        patterns.append(f'output/v0.13.0/{name}.json')
    for group in ('edge-25-edge-50','edge-25-edge-100','edge-50-edge-100'):
        for name in ('index.html','pcb.svg','changes.svg','impact.svg','review.json','review.sha256'):
            patterns.append(f'output/v0.13.0/reports/{group}/{name}')
    patterns.extend(['experiments/*_014.py','examples/assembly/*.json','library/mechanical/packages.a3lib'])
    for name in ('accuracy','boards','faults','performance','margins'):
        patterns.append(f'output/v0.14.0/{name}.json')
    for name in ('edge','sense','adc','mcu'):
        for file in ('assembly.json','assembly.stl','assembly.glb','index.html','manifest.json','report.json','review.sha256'):
            patterns.append(f'output/v0.14.0/{name}/{file}')
    patterns.append('experiments/*_015.py')
    # Explicit lab allow-list. Never collect local instrument downloads or unrelated captures.
    for stem in ('plan','edge','adc','mcu','import','instrument','simulate','fixture','report',
                 'diagnose','validate','capture-template','dimensions-template','protocol'):
        patterns.append(f'examples/experiment/{stem}.json')
    patterns.append('examples/experiment/synthetic.csv')
    for file in ('wiring.csv','accuracy.json','boards.json','performance.json','faults.json','signals.json',
                 'overlay/record.json','overlay/review.sha256','deviation/record.json',
                 'deviation/review.sha256','deviation/review.html'):
        patterns.append(f'output/v0.15.0/{file}')
    for file in ('assembly.json','assembly.stl','assembly.glb','index.html','manifest.json','report.json','review.sha256'):
        patterns.append(f'output/v0.15.0/fixture/{file}')
    for group in ('prediction','capture','plan','dimensions'):
        for file in ('record.json','review.sha256'):
            patterns.append(f'output/v0.15.0/{group}/{file}')
    for file in ('dimensions-input.json','capture/source.bin','capture/rows.f64'):
        patterns.append(f'output/v0.15.0/{file}')
    for name in ('controller', 'economy', 'expand', 'industrial', 'holdout', 'acceptance'):
        patterns.append(f'examples/system/{name}.json')
    patterns.append('examples/system/freeze.sha256')
    for stem in ('envelopes','f103','devices/CRCW0805120RFKEA','devices/THVD1410DR','devices/THVD1450DR'):
        patterns.extend(f'library/system/{stem}.{ext}' for ext in ('json','sha256'))
    for stem in ('engineer','common','reference','verify','faults','bench','report','regression'):
        patterns.append(f'experiments/{stem}_016.py')
    for name in ('engineering.json','validation.json','faults.json','performance.json','index.html','regression.json'):
        patterns.append('output/v0.16.0/'+name)
    for key in 'ABCE':
        prefix=f'output/v0.16.0/{key}/'
        patterns.append(prefix+'inventory.json')
        for name,digest in json.loads((ROOT/prefix/'inventory.json').read_bytes()).items():
            if Path(name).is_absolute() or '..' in Path(name).parts or any(c in name for c in '*?[:'):
                raise ValueError('invalid system file '+name)
            if hashlib.sha256((ROOT/prefix/name).read_bytes()).hexdigest()!=digest:
                raise ValueError('changed system evidence '+name)
            patterns.append(prefix+name)
    patterns.extend(['experiments/*_017.py', 'examples/family/*.json',
                     'examples/family/freeze.sha256', 'library/modules/*/*.json'])
    root = Path('output/v0.17.0')
    read = lambda p: json.loads((ROOT / root / p).read_bytes())
    records = read('products.json')
    engine = hashlib.sha256(binary).hexdigest()
    historical='3b26c2e4de8544ba5dba56940d073cd008c611fd6dda5c157c1e4fe4592b3668'
    assert records['engine'] == read('performance.json')['exe'] == historical
    assert read('incremental.json')['engine'] == read('eco.json')['engine'] == historical
    assert read('cases.json')['sha256'] == historical and len(records['runs']) == 16
    evidence = {'products.json', 'engineering.json', 'migration.json', 'cases.json',
                'incremental.json', 'performance.json', 'eco.json', 'index.html', 'development.json'}
    for key in [*records['runs'], 'chain']:
        chain = key == 'chain'
        manifest = key + ('/manifest.json' if chain else '/inventory.json')
        evidence.add(manifest)
        inventory = read(manifest)
        for name, digest in (inventory['sha256'] if chain else inventory).items():
            path = Path(key) / name
            if path.is_absolute() or '..' in path.parts or any(c in str(path) for c in '*?[:'):
                raise ValueError('unsafe family entry ' + str(path))
            if hashlib.sha256((ROOT / root / path).read_bytes()).hexdigest() != digest:
                raise ValueError('changed family evidence ' + str(path))
            evidence.add(path.as_posix())
    actual = {p.relative_to(ROOT/root).as_posix() for p in (ROOT/root).rglob('*') if p.is_file()}
    if evidence != actual:
        raise ValueError('unexpected family files ' + str(actual ^ evidence))
    patterns.extend((root / p).as_posix() for p in sorted(evidence))
    current_engine = engine
    root = Path('output/v0.18.0')
    engine = 'c12d20f4fa7bb8c1db92ce703a8d5ba24e1ac69e2bc25e424c6349b0ab810832'
    assert read('bench.json')['current']['engine']==engine==read('cases.json')['engine']==read('edits.json')['engine']
    assert read('bench.json')['previous']['engine']==historical
    assert read('cases.json')['total']==read('cases.json')['passed']>=200
    assert read('hardware.json')['engine']==engine and read('hardware.json')['history']['count']==198
    sealed = read('hardware.json')['sealed_revisions']
    assert set(sealed) == set(json.loads((ROOT/JOBS/'engineering.json').read_bytes())['cases'])
    assert sealed['edge-25'] == json.loads((ROOT/'examples/review/edge-conflict.json').read_bytes())['revision']
    assert read('4ch.json')['engine']==engine==read('8ch.json')['engine']
    for case in ('4ch.json','8ch.json'):
        report = read(case)
        assert report['rollback'] and report['stale_rejected']
        assert all(c['verify']['status']=='exact_replay' for c in report['placement'])
    for scale in ('250','500','1000'):
        trials = read('stress.json')[scale]['regional']
        assert len(trials)==6
        assert any(t['kinds']=='UABCDEF' and t['policy']=='escape'
                   and t.get('independent_holes') and t['verify']['status']=='pass' for t in trials)
    cuts = read('returns.json')['current']['cuts']
    assert len(cuts)==305 and sum(c['was']=='unresolved' for c in cuts)==192
    assert hashlib.sha256((ROOT/'examples/pcb18/gates.json').read_bytes()).hexdigest()==read('cases.json')['gates']
    for name,sha in json.loads((ROOT/'examples/pcb18/gates.json').read_bytes())['inputs'].items():
        if Path(name).is_absolute() or '..' in Path(name).parts:raise ValueError(name)
        assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==sha
    for stem in ['structures','common','edits','cases','engineer','hardware','report']:
        patterns.append('experiments/'+stem+'_018.py')
    for name in ['gates.json','cross.board','pair.board','250.board','500.board','1000.board','auto1000.board']:
        patterns.append('examples/pcb18/'+name)
    artifacts={v+'.json'for v in ('bench','cases','returns','edits','stress','4ch','8ch','f405','hardware')}|{'index.html'}
    if {x.relative_to(ROOT/root).as_posix()for x in (ROOT/root).rglob('*') if x.is_file()}!=artifacts:
        raise ValueError('Unexpected physical verification files')
    patterns.extend((root/p).as_posix()for p in sorted(artifacts))
    root = Path('output/v0.19.0')
    manifest = read('inventory.json')
    assert manifest['engine'] == 'd9857bb27e722ee4c3b6481b905a200a7dbdc0c6daec23be71668b79f4582594' == read('bench.json')['engine']
    assert read('verification.json')['rust_release'] >= 184 and read('verification.json')['old_targeted'] == 238
    assert read('verification.json')['open_numeric'] == ['galerkin-20um']
    assert len(read('cluster/tracking.json')) == 305 and len(read('coupons/index.json')) == 15
    assert set(manifest['files']) | {'inventory.json'} == {
        p.relative_to(ROOT/root).as_posix() for p in (ROOT/root).rglob('*') if p.is_file()}
    for name, expected in manifest['files'].items():
        if Path(name).is_absolute() or '..' in Path(name).parts:
            raise ValueError(name)
        assert hashlib.sha256((ROOT/root/name).read_bytes()).hexdigest() == expected
        patterns.append((root/name).as_posix())
    patterns.extend(['output/v0.19.0/inventory.json','experiments/*_019.py','examples/em19/oracles.json'])
    root = Path('output/v0.20.0')
    manifest = read('inventory.json')
    check = read('verification.json')
    assert check['engine'] == manifest['engine'] == '70d2cedb3202b7bb6dbd0df8f1577c4fd55daad0aeea23302305e5f7583bc9c4' == read('bench.json')['engine']
    assert check['rust_debug'] == check['rust_release'] >= 194
    assert check['total'] == check['passed'] == 336 and check['historic']['v019'] == 248
    assert check['mechanical_release'] is False and check['measured'] is False
    assert hashlib.sha256((ROOT/'examples/power20/oracles.json').read_bytes()).hexdigest() == read('cases.json')['frozen']
    assert set(manifest['files']) | {'inventory.json'} == {
        p.relative_to(ROOT/root).as_posix() for p in (ROOT/root).rglob('*') if p.is_file()}
    for name, sha in manifest['files'].items():
        if Path(name).is_absolute() or '..' in Path(name).parts or any(c in name for c in '*?[:'):
            raise ValueError('invalid power file '+name)
        if hashlib.sha256((ROOT/root/name).read_bytes()).hexdigest() != sha:
            raise ValueError('changed power evidence '+name)
        patterns.append((root/name).as_posix())
    patterns.extend(['output/v0.20.0/inventory.json','experiments/*_020.py','examples/power20/*.json',
                     'library/power/devices/*.json','library/power/devices/*.sha256'])
    root = Path('output/v0.21.0')
    manifest = read('inventory.json')
    check = read('verification.json')
    assert '166a6fda2ea2bcb14860b78d6803e397b89ccb24ddf80ea34e5bd3b7a3092705' == manifest['engine'] == check['engine'] == read('cases.json')['engine']
    assert check['passed'] == check['total'] == 468 and check['v020'] == 336
    assert check['rust_debug'] == check['rust_release'] >= 198
    assert check['measured'] is False and check['engineering_release'] is False
    assert read('freeze/outcome.json')['success'] == 9
    for stage in ('before', 'pre_board', 'after'):
        assert read('freeze/'+stage+'.json')['sha256'] == read('coverage.json')['core']
    index = ROOT / 'library/components/index.sqlite'
    assert manifest['library'] == read('coverage.json')['sha256'] == hashlib.sha256(index.read_bytes()).hexdigest()
    assert set(manifest['files']) | {'inventory.json'} == {
        p.relative_to(ROOT/root).as_posix() for p in (ROOT/root).rglob('*') if p.is_file()}
    for name, expected in manifest['files'].items():
        if Path(name).is_absolute() or '..' in Path(name).parts or any(c in name for c in '*?[:'):
            raise ValueError('invalid component file '+name)
        if hashlib.sha256((ROOT/root/name).read_bytes()).hexdigest() != expected:
            raise ValueError('changed component evidence '+name)
        patterns.append((root/name).as_posix())
    patterns.extend(['output/v0.21.0/inventory.json', 'experiments/*_021.py', 'knowledge/data21/*.json',
                     'examples/component21/*.json', 'examples/component21/*.board',
                     'library/components/index.sqlite', 'library/components/index.sha256', 'library/components/pack.json'])
    root = Path('output/v0.22.0')
    manifest = read('inventory.json')
    assert '00bdddb10e490642f66644af212b216a42085d51e14445e18bb3651631cbe6f4' == manifest['engine'] == read('cases.json')['engine']
    assert not read('cases.json')['failures'] and read('cases.json')['total'] >= 200
    assert read('freeze-before.json') == read('freeze-after.json')
    assert read('regression21.json')['passed'] == 468
    assert sorted(manifest['files']) == sorted(p.relative_to(ROOT/root).as_posix() for p in (ROOT/root).rglob('*') if p.is_file() and p.name!='inventory.json')
    for name, expected in manifest['files'].items():
        assert not Path(name).is_absolute() and '..' not in Path(name).parts
        assert hashlib.sha256((ROOT/root/name).read_bytes()).hexdigest() == expected
        patterns.append((root/name).as_posix())
    patterns.extend(['output/v0.22.0/inventory.json','examples/hdi/*.json','experiments/*_022.py',
                     'library/hdi/index.json','library/hdi/index.sha256','knowledge/data22/*.json'])
    root = Path('output/v0.23.0')
    manifest = read('inventory.json')
    assert '954aab46f0e5590a80dca399012ee18fe3b95065928ddc2937f69d8e5609d443' == manifest['engine'] == read('cases.json')['engine']
    assert read('freeze-before.json') == read('freeze-after.json')
    assert not read('cases.json')['failures'] and read('cases.json')['total'] >= 300
    assert read('regression21.json')['passed']==468 and not read('regression22.json')['failures']
    assert sorted(manifest['files']) == sorted(p.relative_to(ROOT/root).as_posix() for p in (ROOT/root).rglob('*') if p.is_file() and p.name!='inventory.json')
    for name, expected in manifest['files'].items():
        assert not Path(name).is_absolute() and '..' not in Path(name).parts and not any(c in name for c in '*?[:')
        assert hashlib.sha256((ROOT/root/name).read_bytes()).hexdigest()==expected
        patterns.append((root/name).as_posix())
    patterns.extend(['output/v0.23.0/inventory.json','examples/route23/*.json','experiments/*_023.py',
                     'library/hdi/parts23.json','library/hdi/parts23.sha256','knowledge/data23/*.json'])
    root = Path('output/v0.24.0')
    manifest = read('inventory.json')
    assert '6d3ac3a8c11c3f2567fc776314e52adac0836338781795665698e308fde61450' == manifest['engine'] == read('cases.json')['engine'] == read('bench.json')['engine']
    assert read('freeze-before.json') == read('freeze-after.json')
    assert not read('cases.json')['failures'] and read('cases.json')['total']>=300
    assert not read('regression23.json')['failures'] and read('regression23.json')['total']==523
    assert read('A/envelope.json')['passing']==36 and read('holdout.json')['ok']
    assert sorted(manifest['files']) == sorted(p.relative_to(ROOT/root).as_posix() for p in (ROOT/root).rglob('*') if p.is_file() and p.name!='inventory.json')
    for name, expected in manifest['files'].items():
        assert not Path(name).is_absolute() and '..' not in Path(name).parts and not any(c in name for c in '*?[:')
        assert hashlib.sha256((ROOT/root/name).read_bytes()).hexdigest()==expected
        patterns.append((root/name).as_posix())
    patterns.extend(['output/v0.24.0/inventory.json','examples/power24/*.json','examples/power24/*.board',
                     'library/power/models24/*.json','library/power/models24/*.sha256','experiments/*_024.py'])
    root = Path('output/v0.25.0')
    manifest = read('inventory.json')
    assert '531a036829a09bfca3d7826b789364af98170699f037fb5557128e386b1b31bf' == manifest['engine'] == read('cases.json')['engine'] == read('bench.json')['engine']
    assert read('freeze-before.json') == read('freeze-after.json')
    assert not read('cases.json')['failures'] and read('cases.json')['total'] >= 400
    assert read('acceptance.json')['targeted']['24']['passed'] == 422
    assert read('optimization.json')['ok'] and read('comparison.json')['gain'] >= 0.1
    assert sorted(manifest['files']) == sorted(p.relative_to(ROOT/root).as_posix() for p in (ROOT/root).rglob('*') if p.is_file() and p.name!='inventory.json')
    for name, expected in manifest['files'].items():
        assert not Path(name).is_absolute() and '..' not in Path(name).parts and not any(c in name for c in '*?[:')
        assert hashlib.sha256((ROOT/root/name).read_bytes()).hexdigest()==expected
        patterns.append((root/name).as_posix())
    patterns.extend(['output/v0.25.0/inventory.json','examples/pulse25/*.json','experiments/*_025.py',
                     'library/power/dynamic25/*.json','library/power/dynamic25/*.sha256'])
    engine26 = '67fff87c8791fddf861303248dcd5c73259deb5c95f38cba078226e4b7153705'
    root = Path('output/v0.26.0')
    manifest = read('inventory.json')
    assert engine26 == manifest['engine'] == read('acceptance.json')['engine'] == read('bench.json')['engine']
    assert read('freeze-before.json') == read('freeze-after.json')
    assert read('cases.json')['engine'] == engine26 and not read('cases.json')['failures'] and read('cases.json')['total'] >= 400
    assert read('acceptance.json')['targeted']['25']['passed'] == 581
    assert read('C/screen.json')['robust'] is not None and len(read('D/hardware.json')['rows']) == 12
    assert sorted(manifest['files']) == sorted(p.relative_to(ROOT/root).as_posix() for p in (ROOT/root).rglob('*') if p.is_file() and p.name!='inventory.json')
    for name, expected in manifest['files'].items():
        assert not Path(name).is_absolute() and '..' not in Path(name).parts and not any(c in name for c in '*?[:')
        assert hashlib.sha256((ROOT/root/name).read_bytes()).hexdigest()==expected
        patterns.append((root/name).as_posix())
    patterns.extend(['output/v0.26.0/inventory.json','examples/field26/*.json','experiments/*_026.py',
                     'library/power/dynamic26/*.json','library/power/dynamic26/*.sha256',
                     'library/power/package26/*.json','library/power/package26/*.sha256'])
    root = Path('output/v0.27.0')
    engine27='75d257933e5984204d5241b17ad26a570ec0bb34b62b1ee64a3dbc9cac06adc9'
    manifest = read('inventory.json')
    assert engine27 == manifest['engine'] == read('acceptance.json')['engine'] == read('bench.json')['engine']
    assert read('freeze-before.json') == read('freeze-after.json')
    assert read('cases.json')['engine'] == engine27 and not read('cases.json')['failures'] and read('cases.json')['total'] >= 500
    assert read('acceptance.json')['targeted']['26']['passed'] == 1315
    assert read('E/erc.json')['ok'] and read('F/erc.json')['ok']
    assert sorted(manifest['files']) == sorted(p.relative_to(ROOT/root).as_posix() for p in (ROOT/root).rglob('*') if p.is_file() and p.name!='inventory.json')
    for name, expected in manifest['files'].items():
        assert not Path(name).is_absolute() and '..' not in Path(name).parts and not any(c in name for c in '*?[:')
        assert hashlib.sha256((ROOT/root/name).read_bytes()).hexdigest()==expected
        patterns.append((root/name).as_posix())
    patterns.extend(['output/v0.27.0/inventory.json','examples/system27/*.json','experiments/*_027.py',
                     'library/power/servo27/*.json','library/power/servo27/*.sha256'])
    root = Path('output/v0.28.0')
    manifest = read('inventory.json')
    assert current_engine == manifest['engine'] == read('acceptance.json')['engine'] == read('bench.json')['engine']
    assert read('freeze-before.json') == read('freeze-after.json')
    assert read('cases.json')['engine'] == current_engine and not read('cases.json')['failures'] and read('cases.json')['total'] >= 500
    assert read('acceptance.json')['targeted']['27']['passed'] == 1448
    assert read('F/revised/erc.json')['ok'] and read('F/erc.json')['ok']
    assert sorted(manifest['files']) == sorted(p.relative_to(ROOT/root).as_posix() for p in (ROOT/root).rglob('*') if p.is_file() and p.name!='inventory.json')
    for name, expected in manifest['files'].items():
        assert not Path(name).is_absolute() and '..' not in Path(name).parts and not any(c in name for c in '*?[:')
        assert hashlib.sha256((ROOT/root/name).read_bytes()).hexdigest()==expected
        patterns.append((root/name).as_posix())
    patterns.extend(['output/v0.28.0/inventory.json','examples/repair28/*.json','experiments/*_028.py',
                     'library/power/repair28/*.json','library/power/repair28/*.sha256'])
    for pattern in patterns:
        paths = list(ROOT.glob(pattern))
        if not paths:
            raise ValueError(f'Missing files for {pattern}')
        for path in paths:
            name = path.relative_to(ROOT).as_posix()
            if path.is_symlink() or not path.is_file():
                raise ValueError(name)
            data = path.read_bytes()
            if path.suffix in ('.md', '.py'):
                data = data.replace(b'\r\n', b'\n')
            entries[name] = data
    with ZipFile(dest, 'w') as z:
        for name, data in sorted(entries.items()):
            # Stable ZIP metadata makes repeated packaging of the same inputs comparable.
            info = ZipInfo(name)
            info.create_system = 0
            info.external_attr = 0x20
            z.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    return len(entries)


def smoke(archive, work):
    bundle = work / 'portable'
    with ZipFile(archive) as z:
        assert z.testzip() is None
        z.extractall(bundle)
    env = os.environ.copy()
    for name in ('AIEDA_LIBRARY', 'AIEDA_COMPONENTS', 'CARGO_MANIFEST_DIR', 'PYTHONPATH'):
        env.pop(name, None)
    env['PATH'] = str(Path(os.environ['SYSTEMROOT']) / 'System32')

    def run(*args):
        return subprocess.check_output(args, cwd=work, env=env, timeout=180)

    exe = bundle / BIN
    assert run(exe, '-V').decode().strip() == 'aieda ' + VERSION
    em = bundle / 'output/v0.19.0'
    def field(q):
        return json.loads(run(exe, 'field', json.dumps(q)))
    root22 = bundle / 'output/v0.22.0'
    for key in 'ABCE':
        report = json.loads((root22/key/'verified.json').read_bytes())
        assert report['status']=='consistent' and not report['qualified']
        folder = work / ('hdi-' + key)
        request=work/('legacy-'+key+'.json')
        request.write_bytes(json.dumps(dict(json.loads((root22/key/'solve.json').read_bytes()),solver='v22')).encode())
        r = json.loads(run(exe, 'hdi', request, '--out', folder))
        assert r['ok'] and r['nets']==report['nets'] and r['escaped_confirmed']==r['balls']
        for name in json.loads((root22/key/'cam/manifest.json').read_bytes()):
            original=(root22/key/'cam'/name).read_bytes()
            if name.endswith('.drl'):
                original=original.replace(b'%\nG90\n',b'G90\n%\n')
            assert (folder/name).read_bytes()==original
        for file, digest in json.loads((folder/'manifest.json').read_bytes()).items():
            assert hashlib.sha256((folder/file).read_bytes()).hexdigest()==digest
    print('Four HDI candidates replayed with only G90 header order changed')
    root23=bundle/'output/v0.23.0'
    for k in 'ABCDEF':
        dest=work/('route-'+k)
        q=bundle/'examples/route23'/(k+'.json')
        r=json.loads(run(exe,'hdi',q,'--out',dest))
        ref=json.loads((root23/k/'result.json').read_bytes())
        assert r['ok'] and r['connected']==ref['nets'] and r['key']==ref['key']
        assert (dest/'manifest.json').read_bytes()==(root23/k/'cam/manifest.json').read_bytes()
        for name,digest in json.loads((dest/'manifest.json').read_bytes()).items():
            assert hashlib.sha256((dest/name).read_bytes()).hexdigest()==digest
    print('Six native routes and all Gerber and drill files replayed from isolated archive')
    root28=bundle/'output/v0.28.0'
    for case in ['qualify','repair','tree','record','regen','faults','assembly']:
        r=json.loads(run(exe,'hdi',bundle/f'examples/repair28/{case}.json'))
        assert r['ok']
        if case=='qualify':
            assert r['summary']==json.loads((root28/'verification.json').read_bytes())['summary']
            assert r['summary']['status']!='PASS'
    for label in ['F/revised/control','F/revised/power','F/follow/power','G/power']:
        folder=work/('closed-'+label.replace('/','-'))
        r=json.loads(run(exe,'hdi',root28/label/'thermal-request.json','--out',folder))
        assert r['ok'] and (folder/'manifest.json').read_bytes()==(root28/label/'cam/manifest.json').read_bytes()
    print('v0.28 acceptance, protection, energy and rebuilt CAM replay passed')
    root27=bundle/'output/v0.27.0'
    for case in ['A-RC','A-bridge','A-three','budget','assembly','field-wall','faults']:
        report=json.loads(run(exe,'hdi',bundle/f'examples/system27/{case}.json'))
        if case=='faults':
            assert not report['qualified'] and report['pass'] < report['total']
        else:
            assert report['ok']
    for label in ['D','E/power','F/power','E/stress/thick/power','B/27/hardware']:
        folder=work/('servo-'+label.replace('/','-'))
        r=json.loads(run(exe,'hdi',root27/label/'thermal-request.json','--out',folder))
        assert r['ok'] and (folder/'manifest.json').read_bytes()==(root27/label/'cam/manifest.json').read_bytes()
    print('v0.27 PSS, axial, fault, systems, D/E/F CAM isolated replay passed')
    root26=bundle/'output/v0.26.0'
    def proof(name):
        return json.loads((root26/name).read_bytes())
    for name in ['A','B','D','E','F']:
        answer=json.loads(run(exe,'hdi',bundle/f'examples/field26/{name}.json'))
        if name=='B':
            assert answer['metrics']==proof('B/models.json')['CSD18540Q5B']['rows'][1]['dpt']['metrics']
        elif name=='D':
            ref=proof('D/base/0/result.json')
            assert answer['peaks_v']==ref['peaks_v'] and answer['sampling']['filters']==ref['sampling']['filters']
        elif name=='A':
            assert answer==proof('A/ports.json')
        elif name=='E':
            assert answer==proof('E/analog.json')
        else:
            assert answer==proof('F/check.json')['rows'][1]['field']
    answer=json.loads(run(exe,'hdi',bundle/'examples/field26/C.json'))
    keys=iter(json.loads((root28/'keys26.json').read_bytes()))
    for trial in answer['trials']:
        for row in trial['rows']:
            old_key,new_key=next(keys)
            assert row['key']==new_key
            row['key']=old_key
    assert next(keys,None) is None and answer==proof('C/screen.json')
    for label in ['D/pcb4/hardware','F','C/hardware/7']:
        folder=work/('capture-'+label.replace('/','-'))
        r=json.loads(run(exe,'hdi',root26/label/'thermal-request.json','--out',folder))
        assert r['ok'] and (folder/'manifest.json').read_bytes()==(root26/label/'cam/manifest.json').read_bytes()
    print('v0.26 A-F, full robust matrix, joint ADC and three CAM replays passed')
    root25=bundle/'output/v0.25.0'
    for folder in ['B/tol-1','C/tol-1','C/optimized','F/CSD18533Q5A-12','F/CSD18534Q5A-24']:
        saved=json.loads((root25/folder/'result.json').read_bytes())
        actual=json.loads(run(exe,'hdi',root25/folder/'request.json'))
        replay=json.loads((root28/'legacy.json').read_bytes())[folder]
        assert actual['key']==replay['key'] and saved['key']==replay['old_key']
        assert actual['metrics']==replay['metrics']
        for k,x in saved['metrics'].items():
            y=actual['metrics'][k]
            if x!=y:
                assert [x,y]==replay['delta'][k] and abs(x-y)<=(2e-8 if k=='balance_rel' else 1e-6*max(abs(x),1e-8))
        assert actual['numeric']['converged'] and actual['outside_rating']==saved['outside_rating']
        assert len(actual['wave'])==actual['numeric']['steps']+1
    d=json.loads(run(exe,'hdi',bundle/'examples/pulse25/D.json','--out',work/'kelvin'))
    assert d['ok'] and (work/'kelvin/manifest.json').read_bytes()==(root25/'D/cam/manifest.json').read_bytes()
    print('Offline switching, holdouts, optimized board and Kelvin CAM replay passed')
    root24=bundle/'output/v0.24.0'
    for k in 'ABCDEF':
        dest=work/('power24-'+k)
        q=bundle/'examples/power24'/(k+'.json')
        v=json.loads(run(exe,'hdi',q,'--out',dest))
        ref=json.loads((root24/k/'report.json').read_bytes())
        assert v['ok'] and not v['qualified'] and v['revision']==ref['revision']
        assert v['junction_c'] is None and all(a['numeric']['converged'] for a in v['results'])
        if k=='A':
            rows=json.loads((root24/k/'envelope.json').read_bytes())['rows']
            assert len(v['results'])==len(rows)==36
            assert all(a['metrics']==b['metrics'] for a,b in zip(v['results'],rows))
        else:
            assert v['results'][0]['metrics']==ref['summary']['metrics']
        assert (dest/'manifest.json').read_bytes()==(root24/k/'cam/manifest.json').read_bytes()
        for name,digest in json.loads((dest/'manifest.json').read_bytes())['sha256'].items():
            assert hashlib.sha256((dest/name).read_bytes()).hexdigest()==digest
    print('Six power boards, p06 envelope, switched holdout, thermal and CAM replay passed')
    root21 = bundle / 'output/v0.21.0'
    def component(**q):
        return json.loads(run(exe, 'component', json.dumps(q)))
    assert component(op='audit')['sha256'] == json.loads((root21/'inventory.json').read_bytes())['library']
    assert component(op='inspect', mpn='LMR54410DBVR')['mpn'] == 'LMR54410DBVR'
    assert component(op='curve', mpn='TLV75533PDBVR', id='TLV755P-5-13-3', x='250 mA')['kind']=='typical'
    for name in ('A/p06','A/rails','A/sensitive','B/ldo','B/buck','B/fixture','B/ldo4'):
        folder = root21/name
        board = folder/'source.board'
        if (folder/'intent.json').is_file():
            assert field(json.loads((folder/'intent.json').read_bytes()))['board'].encode()==board.read_bytes()
        result = json.loads(run(exe, 'eval', board))
        assert result['erc']=='pass' and result['constraints']['hard']=='pass'
        real = json.loads(run(exe,'physics',board,(folder/'request.json').read_text(encoding='utf8')))
        saved = json.loads((folder/'report.json').read_bytes())['electrothermal']
        assert real['numeric']['converged'] and real['metrics']==saved['metrics']
        assert json.loads(run(exe,'manufacturing_verify',folder/'cam'))['status']=='exact_replay'
    print('Portable Component IR, characteristic curve, seven ERC, reroute, electrothermal and CAM replays passed')
    power = bundle/'output/v0.20.0'
    examples = bundle/'examples/power20'
    trial = field(json.loads((examples/'industrial.json').read_bytes()))
    assert trial['topology']=='sync' and trial['selected']=='LMR51420XDDCR'
    assert trial['board'].encode() == (power/'supplies/p00/source.board').read_bytes()
    assert field(json.loads((examples/'linear.json').read_bytes()))['topology']=='ldo'
    for q in json.loads((examples/'models.json').read_bytes())['cases'].values():
        assert field(q)['status']=='computed'
    for t in json.loads((examples/'oracles.json').read_bytes())['tests'][-2:]:
        assert field(t['q'])['s'][0][0][1][0] == t['expect']['s.0.0.1.0']
    for leaf in ('supplies/p06','coupons/repeat'):
        folder = power/leaf
        ref = json.loads((folder/('prediction.json' if leaf.startswith('coupons') else 'electrothermal.json')).read_bytes())
        response = json.loads(run(exe,'physics',folder/'source.board',(folder/'request.json').read_text()))
        assert response['numeric']['converged'] and response['metrics']==ref['metrics']
        assert response.get('transient') == ref.get('transient')
    assert json.loads(run(exe,'manufacturing_verify',power/'supplies/p06/cam'))['status']=='exact_replay'
    print('Portable power synthesis, nonreciprocal two-port, device, LC, electrothermal, cycle and CAM checks passed')
    path = dict(op='path', plating_um=20, series=['R2'], to='J4.3')
    path['from'] = 'U1.PA5'
    response = json.loads(run(exe,'physics',bundle/'examples/f405.board',json.dumps(path)))
    assert response['metrics']['length_um'] > 30000 and response['status']=='computed'
    coupon = em/'coupons/slot/input.board'
    assert json.loads(run(exe,'physics',coupon,json.dumps(dict(op='emc',ground='GND',hz=[1e6],budget_ohm=1))))['metrics']['selected'] > 0
    plane = json.loads((em/'coupons/plane/analysis.json').read_bytes())
    assert json.loads(run(exe,'physics',em/'coupons/plane/input.board',json.dumps(plane['dc']['request'])))['metrics'] == plane['dc']['metrics']
    assert field(dict(op='touchstone',text='# MHz S RI R 50\n10 0 0 1 0 1 0 0 0',ports=2))['passive_samples']
    assert field(dict(op='multiport',r_ohm=[[0.01]],l_h=[[2e-9]],hz=[1e6,1e7]))['edge_limited']
    assert field(dict(op='section_matrix',width_um=200,height_um=100,pitch_um=10,er=4,traces=[dict(x_um=0,width_um=200)]))['metrics']['energy_relative']<1e-6
    print('Portable segmented SCK, slot, FEM, S2P, multiport and Maxwell checks passed')
    names = json.loads(run(exe, 'catalog', 'list'))['devices']
    for mpn in names:
        assert json.loads(run(exe, 'catalog', mpn))['mpn'] == mpn
    run(sys.executable, '-I', '-S', bundle / 'examples/edit_session.py')
    electrical = bundle / 'library/electrical'
    models = sorted(electrical.glob('*.json'))
    for path in models:
        assert path.stem in names
        assert hashlib.sha256(path.read_bytes()).hexdigest() == path.with_suffix('.sha256').read_text().strip()
        assert json.loads(path.read_bytes())['mpn'] == path.stem
    print(f'Validated {len(names)} devices, {len(models)} electrical records and the stdio MCP session')
    assert json.loads(run(exe, 'stack', bundle / 'examples/f405.board'))['via']['last'] == 6
    net = json.loads(run(exe, 'space', bundle / 'examples/coupon8.board',
                         '{"op":"net","net":"V"}'))
    assert net['layers'] == [1, 6] and net['vias'] == 2
    assert json.loads(run(exe, 'sim', bundle/'examples/rc.circuit'))['status']=='pass'
    assert json.loads(run(exe, 'sim', bundle/'examples/divider.circuit'))['status']=='pass'
    assert json.loads(run(exe, 'sim', bundle/'examples/f405.board'))['status']=='unknown'
    goal = json.dumps(dict(goal='divider', vin=5, target=2, resistors=[10000,15000]))
    assert json.loads(run(exe, 'synthesize', goal))['status']=='pass'
    for kind in ('ac','tran'):
        path=bundle/OUTPUT/('conditioning-'+kind)
        new_case=work/f'sim-{kind}'
        run(exe,'simout',path/'source.txt',(path/'request.json').read_text(),new_case)
        assert json.loads(run(exe, 'simcheck', new_case))['analysis_status']=='pass'
        for file in ['wave.csv','wave.svg']:
            assert (new_case/file).read_bytes()==(path/file).read_bytes()
    print('Verified standalone numerical examples and replay of both sampled signals')
    fixture=json.loads((bundle/OUTPUT/'fixture.json').read_bytes())
    source=bundle/'examples/distribution.board'
    def physics(q):
        return json.loads(run(exe,'physics',source,json.dumps(q)))
    for op in ('power','thermal','ac'):
        r=physics(fixture['conditions'][op])
        label={'power':'dc','thermal':'control','ac':'pdn'}[op]
        assert r['status']=='computed' and r['metrics']==fixture[label]['metrics']
    q=json.loads((bundle/OUTPUT/'optimization.json').read_bytes())
    best=physics(q['request'])
    assert best['source']==q['source'] and best['pareto']==q['pareto']
    assert best['metrics']==q['metrics'] and not best['committed']
    for record in ('microstrip','stripline','pair'):
        a=json.loads((bundle/OUTPUT/'oracle.json').read_bytes())[record]['rust'][-1]
        check=json.loads(run(exe,'field',json.dumps(a['input'])))
        assert check['metrics']==a['metrics']
    run(sys.executable,'-I','-S',bundle/'experiments/views_070.py',exe,bundle/OUTPUT,work/'views')
    for p in (bundle/OUTPUT/'views').glob('*.svg'):
        assert p.read_bytes()==(work/'views'/p.name).read_bytes(),p
    print('Verified standalone PI, PDN, electrothermal feedback, optimizer, sections and review SVGs')
    total = 0
    for case in CASES:
        src, _, variant = case.partition('-v')
        expected = bundle / OUTPUT / case
        actual = work / case
        extra = ['--variant', variant] if variant else []
        assert json.loads(run(exe, 'verify', expected))['status'] == 'pass'
        source = expected / 'source.board' if case in ('f405-clock','f405-sync','distribution-best','stm32-pullups') else bundle / 'examples' / (src + '.board')
        run(exe, 'export', source, *extra, '--out', actual, '--views')
        assert json.loads(run(exe, 'verify', actual))['status'] == 'pass'
        assert sorted(p.name for p in expected.iterdir()) == sorted(p.name for p in actual.iterdir())
        for p in actual.iterdir():
            before=(expected/p.name).read_bytes()
            if p.name=='manifest.json':
                before=before.replace(b'"engine": "0.7.0"',b'"engine": "'+VERSION.encode()+b'"')
            assert p.read_bytes() == before, (case, p.name)
            total += 1
        print(case, 'identical')
    print(f'{total} legacy export files matched after updating manifest engine version')
    new_cases=sorted((bundle/OLD).glob('*/search.json'))+sorted((bundle/NEW).glob('*/search.json'))
    assert len(new_cases)==9
    for path in new_cases:
        result=json.loads(run(exe,'designcheck',path.parent))
        assert result['status']=='verified' and result['candidates']>0
        print(path.parent.name, 'design replay', result['search_status'],result['candidates'])
    assert json.loads(run(exe,'design',bundle/'examples/intent/filter18.intent'))['status']=='feasible'
    records=bundle/'library/knowledge'
    for mpn,entry in json.loads((records/'index.json').read_bytes())['parts'].items():
        c=json.loads(run(exe,'component',json.dumps(dict(op='validate_component',mpn=mpn))))
        assert c['status']==entry['status']
        if 'simulation' in c['capabilities']:
            assert json.loads(run(exe,'sim',records/'fixtures'/(mpn+'.circuit')))['status']=='pass'
    for name in ['sensor','sensor_gain']:
        v=json.loads(run(exe,'design',bundle/f'examples/intent/{name}.intent',
                        json.dumps(json.loads((bundle/NEW/'engineering.json').read_bytes())[name]['request'])))
        assert v['status']=='feasible' and v['metrics']['corner_misses']==0
    assert json.loads(run(sys.executable,'-S',bundle/'knowledge','decode',
                      '{"mpn":"ERA6AEB104V"}'))['order']=='rule_only'
    print('Offline catalog gates, generated fixtures and revised corner sweeps passed')
    current=bundle/LATEST
    supply=json.loads((current/'procurement.json').read_bytes())
    req=dict(snapshot='market',expected=supply['snapshot'],as_of=supply['as_of'],
             policy=supply['policy'],op='price_lookup',mpn='TLV9002IDR')
    assert json.loads(run(exe,'supply',json.dumps(req)))['count']>0
    del req['mpn'],req['op']
    req.update(projects=[dict(name='B2',quantity=100,
        folder=str(next((bundle/NEW/'sensor_gain').glob('*/bom.csv')).parent))])
    r=json.loads(run(sys.executable,'-S','-X','utf8',bundle/'supply','procurement',json.dumps(req)))
    assert r['cost']==supply['production']['B2-100']['cost']
    paths=sorted(current.rglob('search.json'))
    assert len(paths)>1
    for path in paths:
        assert json.loads(run(exe,'designcheck',path.parent))['status']=='verified'
    print('Portable offline supply, original and replacement evidence replayed',len(paths))
    print('Portable offline intent compilation and replay complete')
    for folder in sorted((bundle/CURRENT).iterdir()):
        if folder.is_dir():
            assert json.loads(run(exe,'manufacturing_verify',folder))['status']=='exact_replay'
    target=work/'panel'
    q=dict(profile='economy',panel=dict(method='route',cols=2,rows=2,rotation=90))
    score=json.loads(run(exe,'manufacture',bundle/'examples/industrial.board',json.dumps(q),'--out',target))
    assert score['dft']['accessible']==7 and score['panel']['count']==4
    assert json.loads(run(exe,'manufacturing_verify',target))['status']=='exact_replay'
    print('Portable offline manufacturing snapshots and fresh panel replayed')
    jobs=json.loads((bundle/JOBS/'engineering.json').read_bytes())['cases']
    for name,entry in jobs.items():
        d=bundle/JOBS/'jobs'/name
        # Historical checkpoints have a different solver lock. Read and verify lineage offline.
        q=json.dumps(dict(op='snapshot',base=str(d)))
        old=json.loads(run(exe,'review',q))
        assert old['provenance']['job']==entry['summary']['job']
        if entry['summary'].get('candidate'):
            assert old['provenance']['state']==entry['summary']['candidate']
            assert json.loads(run(exe,'manufacturing_verify',bundle/JOBS/'cam'/name))['status']=='exact_replay'
    trial=work/'autonomous'
    summary=json.loads(run(exe,'design_job',trial,bundle/'examples/jobs/adc-1.json'))
    assert summary.get('candidate') and json.loads(run(exe,'design_job',trial,'{"op":"verify"}'))['match']
    print('Read-only historical design jobs',len(jobs),'fresh autonomous ADC verified')
    def request(name):
        obj=json.loads((bundle/'examples/review'/f'{name}.json').read_bytes())
        return json.loads(subprocess.check_output([exe,'review','-'],input=json.dumps(obj).encode(),env=env,cwd=bundle,timeout=180))
    assert request('summary')['same_schematic_inputs']
    assert request('edge-conflict')['status']=='conflict'
    assert request('edge-eco')['accepted']
    assert request('edge-merge')['accepted']
    assert request('edge-resolve')['accepted']
    assert len(request('channels')['after']['instances'])==4
    assert request('report')['status']=='review_required'
    assert (bundle/'build/review/industrial/index.html').stat().st_size>2000
    call={"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"inspect","arguments":{"topic":"review","query":dict(op="equivalence",base="examples/filter.board",candidate="examples/filter.board")}}}
    hello=dict(jsonrpc="2.0",id=1,method="initialize",params=dict(protocolVersion="2025-11-25",capabilities={},clientInfo=dict(name="archive",version="1")))
    ready=dict(jsonrpc="2.0",method="notifications/initialized")
    raw=('\n'.join(map(json.dumps,[hello,ready,call]))+'\n').encode()
    answer=subprocess.check_output([exe,'mcp'],input=raw,env=env,cwd=bundle,timeout=30)
    block=json.loads(answer.splitlines()[-1])['result']
    assert not block['isError'] and json.loads(block['content'][0]['text'])['semantic']=='equivalent'
    print('Portable review, ECO, merge, conflict, joint resolution, offline report and MCP passed')
    def spatial(*args,success=True):
        reply=subprocess.run([exe,'assembly',*args],capture_output=True,cwd=bundle,env=env,timeout=180)
        assert reply.returncode==int(not success),reply.stdout[:500]
        return json.loads(reply.stdout)
    report=spatial('examples/assembly/check.json')
    assert report['status']=='unknown' and report['counts']==dict(issues=2,unknown=2,fail=0,motions=21)
    assert spatial('examples/assembly/merge.json',success=False)['first']['depth_lower_um']==450
    assert spatial('examples/assembly/repair.json')['accepted']
    assert spatial('examples/assembly/pcb-eco.json')['status']==['unknown']
    for sample in ('edge','sense','adc','mcu'):
        path=bundle/'output/v0.14.0'/sample
        new=work/('export-'+sample)
        cmd=dict(op='export',design='examples/assembly/'+sample+'.json',out=str(new))
        if sample=='edge':
            cmd['measure']=json.loads((bundle/'examples/assembly/export.json').read_bytes())['measure']
        fresh=spatial(json.dumps(cmd))
        assert fresh['status']=='unknown'
        historic=json.loads((path/'manifest.json').read_bytes())
        assert historic['engine']=='0.14.0'
        assert json.loads((new/'manifest.json').read_bytes())==dict(historic,engine=VERSION)
        for name,digest in json.loads((path/'manifest.json').read_bytes())['sha256'].items():
            assert hashlib.sha256((path/name).read_bytes()).hexdigest()==digest
            assert (new/name).read_bytes()==(path/name).read_bytes()
    call['params']['arguments']=dict(topic='assembly',query=dict(op='open',design='examples/assembly/edge.json'))
    get=dict(call,id=3,params=dict(name='inspect',arguments=dict(topic='assembly',query=dict(op='probe',net='GND'))))
    raw=('\n'.join(map(json.dumps,[hello,ready,call,get]))+'\n').encode()
    answer=subprocess.check_output([exe,'mcp'],input=raw,env=env,cwd=bundle,timeout=30)
    block=json.loads(answer.splitlines()[-1])['result']
    assert not block['isError'] and json.loads(block['content'][0]['text'])['items'][0]['status']=='pass'
    print('Portable 3D, repair, blocked merge, conditional PCB ECO, four bit-exact payload exchanges and MCP passed')
    def lab(name):
        return json.loads(subprocess.check_output([exe,'experiment','examples/experiment/'+name+'.json'],cwd=bundle,env=env,timeout=180))
    assert lab('plan')['count']==22
    assert lab('instrument')['status']=='simulated'
    assert lab('fixture')['status']=='clear'
    assert lab('simulate')['status']=='predicted'
    assert lab('import')['samples']==8
    assert lab('report')['status']=='deviation'
    assert lab('diagnose')['top'][0]=='reference'
    assert lab('validate')['reproduced']
    replay=json.dumps(dict(record='output/v0.15.0/capture'))
    archived=json.loads(subprocess.check_output([exe,'experiment','replay',replay],cwd=bundle,env=env,timeout=60))
    assert archived['status']=='reproduced' and archived['samples']==64
    call['params']['arguments']=dict(topic='experiment',query=dict(op='replay',record='build/lab/samples'))
    raw=('\n'.join(map(json.dumps,[hello,ready,call]))+'\n').encode()
    answer=subprocess.check_output([exe,'mcp'],input=raw,env=env,cwd=bundle,timeout=60)
    block=json.loads(answer.splitlines()[-1])['result']
    assert not block['isError'] and json.loads(block['content'][0]['text'])['status']=='reproduced'
    def scanner(q):
        return json.loads(subprocess.check_output([exe,'system','-'], input=json.dumps(q).encode(),cwd=bundle,env=env,timeout=240))
    for key,sample in zip("ABCE",("controller","economy","expand","holdout")):
        p=json.loads((bundle/f'examples/system/{sample}.json').read_bytes())
        verified=scanner(dict(product=p,op="verify",dir=f"output/v0.16.0/{key}"))
        assert verified["delivery"]["evidence"]["status"]=="consistent",verified
    q=dict(product=json.loads((bundle/"examples/system/controller.json").read_bytes()),op="export",out="build/portable-controller")
    assert scanner(q)["status"]=="review_required"
    call['params']['arguments']=dict(topic='system',query=dict(op='budget',product=q["product"]))
    raw=('\n'.join(map(json.dumps,[hello,ready,call]))+'\n').encode()
    block=json.loads(subprocess.check_output([exe,'mcp'],input=raw,env=env,cwd=bundle,timeout=60).splitlines()[-1])['result']
    assert not block["isError"] and json.loads(block["content"][0]["text"])["channels"]==4
    family = bundle / 'examples/family'
    models = json.loads(run(exe, 'family', family / 'products.json'))
    assert len(models) == 8 and models['5ch']['channels'] == 5
    design = json.loads((family / 'gateway.json').read_bytes())
    sample = json.loads(run(exe, 'family', family / 'gateway.json'))
    assert sample['status'] == 'review_required' and sample['selected'] == 1
    for folder in ('cluster/cam', 'chain', 'common-basic/cam'):
        assert json.loads(run(exe, 'manufacturing_verify', bundle / 'output/v0.17.0' / folder))['status'] == 'exact_replay'
    calls = [hello, ready]
    for i, query in enumerate([design, dict(op='query', field='/geometry_hash'),
                              dict(op='build', edit={'/case_um':12000})]):
        calls.append(dict(call, id=i+2, params=dict(name='inspect', arguments=dict(topic='family',query=query))))
    raw = ('\n'.join(map(json.dumps, calls))+'\n').encode()
    rows = subprocess.check_output([exe,'mcp'],input=raw,cwd=work,env=env,timeout=90).splitlines()
    a, b, c = [json.loads(json.loads(line)['result']['content'][0]['text']) for line in rows[-3:]]
    assert a['rev'] == b['rev'] == sample['rev'] and c['rev'] != a['rev']
    assert a['geometry'] == b['value'] == c['geometry'] and 'routing' in c['hits']
    demo=bundle/'examples/pcb18'
    assert json.loads(run(exe,'eval',demo/'pair.board'))['vias']==4
    assert json.loads(run(exe,'eval',demo/'1000.board'))['parts']==1000
    auto = json.loads(run(exe,'eval',demo/'auto1000.board'))
    assert auto['parts']==1000 and auto['constraints']['hard']=='pass'
    assert json.loads(run(exe,'pcb',demo/'cross.board','{}'))['analog_max_um']>0
    assert (bundle/'build/portable-controller/interfaces.json').is_file()
    assert not any(p.suffix.lower() in ('.elf','.hex','.c','.h','.o')or 'firmware' in p.parts for p in bundle.rglob('*'))
    print('Physical PCB, paired layer changes, cross-domain link, controller interface and 1000 parts passed')
    print('Portable product derivatives, gateway, three CAM replays and incremental MCP passed')
    print('Four sealed systems verified, fresh scanner export and MCP budget passed')
    print('Portable lab CLI, seven probe fixture, simulated transcript, fault, report, overlay revalidation and MCP replay passed')


def main():
    if tuple(map(int, VERSION.split('.')[:2])) >= (0,29):
        if not __debug__:
            raise RuntimeError("assertions required")
        from portable import package as portable_kit
        return portable_kit()
    if not __debug__ or os.name != 'nt':
        raise SystemExit('Run on Windows with assertions enabled')
    dist = ROOT / 'dist'
    dist.mkdir(exist_ok=True)
    name = f'AI-EDA-v{VERSION}-windows-x64.zip'
    with tempfile.TemporaryDirectory(dir=dist) as build, tempfile.TemporaryDirectory() as temp:
        archive = Path(build) / name
        count = package(archive)
        smoke(archive, Path(temp))
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        target = ROOT / BIN
        if not target.exists() or target.read_bytes() != (Path(temp) / 'portable' / BIN).read_bytes():
            target.write_bytes((Path(temp) / 'portable' / BIN).read_bytes())
        archive.replace(dist / name)
        print(name, count, 'files', (dist / name).stat().st_size, 'bytes', digest)


if __name__ == '__main__':
    main()
