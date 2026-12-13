"""Replay the same real-board edits, branch, export, check CAM independently and restore.
Use a Windows x64 release executable, Gerbonara, Shapely and psutil.
"""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

from bench_040 import Probe, ROOT, edited_code
from verify_stm32 import check


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('exe', type=Path)
    parser.add_argument('benchmark', type=Path)
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit('Requires assertions')
    exe = args.exe.resolve()
    code = (ROOT / 'examples/stm32.board').read_text(encoding='utf-8')
    results = {}
    scenarios = json.loads(args.benchmark.read_text(encoding='utf-8'))['stm32']['pairs']
    with tempfile.TemporaryDirectory(prefix='aieda-040-') as folder:
        probe = Probe(exe, cwd=folder)
        try:
            def run(name, ok=True, **kw):
                data, item = probe.call(name, **kw)
                assert item['ok'] == ok, data
                return data

            rev = run('eval', code=code)['rev']
            run('tx', action='checkpoint', tag='initial', base=rev)
            for case in scenarios:
                name, ops = case['name'], case['edits']
                preview = run('eval', base=rev, edits=ops, preview=True, delta=True)
                assert preview['rev'] == rev
                branch = run('eval', base=rev, edits=ops, branch=name, delta=True)
                assert branch['delta'] == preview['delta']
                assert run('inspect', topic='source')['code'] == code
                diff = run('tx', action='compare', tag=name, base=rev)
                assert diff['delta'] == branch['delta']
                rev = run('tx', action='checkout', tag=name, base=rev)['rev']
                run('export', dir=name, base=rev)
                base = Path(folder) / name
                cli = json.loads(subprocess.check_output([exe, 'verify', base]))
                assert cli['status'] == 'pass'
                # Independent complete reparse and placement replay, with no
                # session data. Verify every requested part moved as specified.
                poses = json.loads(subprocess.check_output([exe, 'place', base / 'source.board']))['parts']
                for e in ops:
                    assert poses[e['id']] == [*e['at_um'], e['rot']]
                verified = check(base)
                # Rebuild the exact same intent in a fresh CLI process. Do not
                # use exported replay poses for all the other auto parts here.
                full = Path(folder) / (name + '-cold')
                subprocess.run([exe, 'export', '-', '--out', full], check=True,
                               input=edited_code(code, ops).encode(), stdout=subprocess.PIPE)
                assert json.loads(subprocess.check_output([exe, 'verify', full]))['status'] == 'pass'
                fresh = check(full)
                for key in ('parts', 'terminals', 'nets', 'isolated_nc', 'connectivity',
                            'clearance_200um', 'mask_paste', 'profile'):
                    assert fresh[key] == verified[key], (name, key)
                full_poses = json.loads(subprocess.check_output(
                    [exe, 'place', full / 'source.board']))['parts']
                for edit in ops:
                    assert full_poses[edit['id']] == poses[edit['id']]
                before = json.loads((base / 'erc.json').read_text(encoding='utf-8'))
                after = json.loads((full / 'erc.json').read_text(encoding='utf-8'))
                for key in ('devices', 'issues', 'pins', 'pullups', 'status'):
                    assert before[key] == after[key], (name, key)
                assert (base / 'bom.csv').read_bytes() == (full / 'bom.csv').read_bytes()
                results[name] = dict(delta=diff['delta'], cost=branch['cost'], independent=verified,
                                     full_independent=fresh, same_bom_logic_and_requested_poses=True)
                rev = run('tx', action='rollback', tag='initial', base=rev)['rev']
                assert run('inspect', topic='source')['code'] == code
            # Failure after the first edit cannot mutate the current design.
            bad = run('eval', False, base=rev, edits=[*scenarios[0]['edits'], dict(id='U1', at_um=[100, 100])])
            voltage = run('eval', False, base=rev, patch={'pin J1.1': 'source(6V)'})
            stale = run('eval', False, base=rev-1, edits=scenarios[0]['edits'])
            for reply in (bad, voltage, stale):
                assert reply['rev'] == rev
            assert run('inspect', topic='source')['code'] == code
            assert run('erc')['status'] == 'pass'
            print(json.dumps(dict(cases=results, rejected=[v['code'] for v in (bad, voltage, stale)],
                                  rollback='exact source', verified_baseline_erc=True), indent=2))
        finally:
            probe.close()


if __name__ == '__main__':
    main()
