"""One integration owner. Validate the output of the same locked Windows build."""
import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

from acceptance_029 import frozen
from common_024 import EXE, read, save, sha

WORK=Path('build/s31')
OUT=WORK/'results'
REPLAY=WORK/'replay'
ROOT=Path(__file__).resolve().parents[1]


def suite():
    env=dict(os.environ,CHECK29=str(REPLAY),CHECK31=str(OUT),ENDPOINTS30_OUT=str(OUT),
             COPPER31_OUT=str(OUT/'rc.json'),AIEDA_EXE=str(EXE))
    OUT.mkdir(parents=True,exist_ok=True)
    REPLAY.mkdir(parents=True,exist_ok=True)
    def script(name,*args):
        print(name,flush=True)
        subprocess.run([sys.executable,'-B','experiments/'+name+'.py',*args],check=True,env=env)
    script("copper_031")
    script("mcu_031","--exe",EXE,"--out",OUT/"mcu")
    script("evidence_031","--system","--out",OUT/"evidence")
    script("integrate_031")
    script("brief_030")
    script("endpoints_030")
    script("feedback_030","--exe",EXE,"--baseline",env.get("AIEDA_029","build/s29/ship.exe"),"--out",OUT/"feedback.json")
    script("acceptance_029","inject","new")
    script("session_029","new")
    script("transfer_029")
    script("history_029")
    script("holdout_v1","check")
    script("holdout_v1","self-test")
    for_test=[Path("output/v0.5.0")/name for name in ("stm32","stm32-4","f405","coupon6","coupon8")]
    with (WORK/'cam-legacy.log').open('wb') as stream:
        subprocess.run([sys.executable,'experiments/verify_050.py',*for_test],stdout=stream,check=True,env=env)


def rust_checks(work, tests=Path("tests"), *, version=None):
    """Compute totals and SHA-256 from the same bytes for replay and publication."""
    checks, digests = {}, {}
    expected = 1 + len(list(tests.glob("*.rs")))
    for name in ("test", "release"):
        data = (work / (name + ".log")).read_bytes()
        digests[name] = hashlib.sha256(data).hexdigest()
        log = data.decode("utf8")
        if version is not None:
            # An incremental cargo run can omit the compiler banner.
            versions = re.findall(r"(?m)^\s*Compiling aieda v(\S+)", log)
            profiles = re.findall(r"(?m)^\s*Finished `([^`]+)` profile", log)
            if set(versions) - {version} or set(profiles) - {name}:
                raise ValueError("wrong Rust version or profile: " + name)
        totals = re.findall(r"test result: ok\. (\d+) passed; 0 failed; (\d+) ignored;", log)
        if len(totals) != expected or "FAILED" in log:
            raise ValueError("missing or failed Rust suites: " + name)
        checks[name] = dict(passed=sum(int(a) for a,b in totals), ignored=sum(int(b) for a,b in totals))
    if checks["test"] != checks["release"]:
        raise ValueError("Rust test profiles disagree")
    return checks, digests


def gate(version="0.31.0"):
    frozen()
    assert subprocess.check_output([EXE,"-V"]).strip()==f"aieda {version}".encode()
    engine=sha(EXE)
    checks, _ = rust_checks(WORK)
    raw={}
    def get(name):
        p=WORK/name
        raw[name]=sha(p)
        v=read(p)
        assert all(s["engine"]==engine for s in (v if isinstance(v,list) else [v]))
        return v
    report=get("results/integration.json")
    assert report['carrier']['summary']['sha256']==sha(OUT/'mcu/fab/source.board')
    assert report['carrier']['cam']['connectivity']=='pass'
    assert sha(EXE)==read(OUT/'mcu/summary.json')['exe_sha256']==read(OUT/'rc.json')['executable_sha256']
    assert report['request']==sha('examples/acceptance/public.json')
    art=read(WORK/'cam-legacy.log')['results']
    assert len(art)==5 and all(s['connectivity']=='pass' for s in art.values())
    fixed=get("results/endpoints.json")
    placements=get("results/feedback.json")
    assert len(fixed['cases'])==11 and len(placements['cases'])==10
    assert all(r["history"]["current"]==r["history"]["baseline"] for r in placements["cases"])
    earlier=read('output/v0.30.0/endpoints.json')
    for a,b in zip(earlier['cases'],fixed['cases'],strict=True):
        assert (a["id"],a["sha256"]) == (b["id"],b["sha256"])
        if a["endpoints"]["open"] and tuple(map(int,version.split("."))) >= (0,35,0):
            # Same bound ports. The new router must close every remaining open.
            assert a["endpoints"]["key"] == b["endpoints"]["key"]
            assert b["endpoints"]["connected"] == a["endpoints"]["nets"]
            assert not b["endpoints"]["open"]
        else:
            for k in ('key','connected','length_um','via','open','expanded'):
                assert a['endpoints'][k]==b['endpoints'][k]
    assert len(get('replay/brief.json')['cases'])==3
    history=get('replay/history.json')
    assert history['replay']==read('output/v0.29.0/history.json')['replay'] and not history['cases']['failures']
    stress=get('replay/new.json')
    assert len(stress['cases'])==70
    for a,b in zip(stress['cases'],read('output/v0.29.0/new.json')['cases'],strict=True):
        assert a['ok'] and a['input']==b['input'] and a['routes']==b['routes']
    extra=get('replay/transfer.json')['cases']
    assert len(extra)==8 and all(x["candidate"]["ok"] for x in extra)
    mcp=get("replay/mcp-new.json")
    assert len(mcp)==2 and all(x["retained"]+1==x["nets"] for x in mcp)
    for name in ('mcu/summary.json','mcu/fab/manifest.json','rc.json','evidence/summary.json'):
        raw["results/"+name]=sha(OUT/name)
    for branch in ('original','alternative'):
        for key in ('candidate','readback'):
            assert report[branch][key]==sha(OUT/'evidence'/branch/(key+'.json'))
        assert read(OUT/'evidence/summary.json')[branch]['cam']['status']=='PASS'
    summary=dict(engine=engine,checks=checks,cases=history['cases'],samples=history['replay']['samples'],
        stress={k:stress[k] for k in ('1200','20000')},mcp=mcp,legacy_cam=sorted(art),
        files=raw,blind=None,manufactured=None,physical_measurements=None)
    save(OUT/'validation.json',summary)
    print(checks,summary['stress'],engine)


if __name__=="__main__":
    if not __debug__ or ROOT!=Path.cwd() or sys.argv[1:] not in (['all'],['gate']):
        raise SystemExit("python experiments/verify_031.py all|gate")
    if sys.argv[1]=='all':
        suite()
    gate()
