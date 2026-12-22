"""Exercise review edits over the real MCP pipe and compare a cold CLI reconstruction."""
import argparse
import json
from pathlib import Path
import subprocess
from time import perf_counter
import hashlib
from common_024 import EXE, enc, read, run, save, sha
from hardware_037 import tokenizer
import cam_022


class Client:
    def __init__(self, p, *, wire=None):
        self.proc = p
        self.wire = wire
        self.bpe = tokenizer()
        self.rows = []

    def call(self, q, fail=False):
        body = enc(dict(jsonrpc="2.0", id=len(self.rows)+1, method="tools/call",
                        params=dict(name="inspect",arguments=dict(topic="hdi",query=q))))+b"\n"
        t = perf_counter()
        self.proc.stdin.write(body)
        self.proc.stdin.flush()
        raw = self.proc.stdout.readline()
        ms = (perf_counter()-t)*1000
        if self.wire is not None:
            self.wire.append((body, raw, ms))
        result = json.loads(raw)
        err = "error" in result or result["result"]["isError"]
        assert err == fail, str(result)[:320]
        row = dict(op=q["op"], ms=ms, query_bytes=len(body), reply_bytes=len(raw), error=err)
        if self.bpe:
            row.update(query_tokens=len(self.bpe.encode_ordinary(body.decode())),
                       reply_tokens=len(self.bpe.encode_ordinary(raw.decode())))
        self.rows.append(row)
        if not fail:
            return json.loads(result["result"]["content"][0]["text"])

    def open_detail(self, package):
        """The proof harness needs the complete manifest and change set."""
        if (package.get("op") == "hardware_project"
                and (package.get("brief") or {}).get("instances")
                and "detail" not in package):
            package = dict(package, detail=True)
        return self.call(dict(op="review_open", package=package))

    def get(self, rev, filename=None):
        q=dict(op="review_read",revision=rev)
        if filename:
            q["file"]=filename
        r=self.call(q)
        if not filename:
            return r
        data=r["content"]
        if filename == "receipt.json":
            return data
        assert hashlib.sha256(data.encode()).hexdigest()==r["sha256"]
        return json.loads(data) if filename.endswith(".json") else data


def bound_files(report, folder):
    # Validate the raw serialized receipt first. Its inventory binds every file,
    # including the current design, drawings, review, manufacturing and BOM.
    assert report["receipt_sha256"] == sha(folder / "receipt.json")
    receipt = read(folder / "receipt.json")
    assert report["revision"] == receipt["revision"]
    assert report["design_sha256"] == receipt["entries"]["design.json"]
    assert report["manifest_sha256"] == receipt["entries"]["cam/manifest.json"]
    assert report["independent_review"] == "UNKNOWN"
    assert all(sha(folder / k) == v for k,v in receipt["entries"].items())
    return receipt, read(folder / "design.json")


def replay(exe, root, q, selected, revision):
    profile = dict(op="review_replay",package=q,moves=[selected],expected=revision)
    save(root/"replay.json",profile)
    fresh=root/"cold"
    t=perf_counter()
    wire = []
    cold=run(profile,fresh,exe=exe,wire=wire)
    cold_s=perf_counter()-t
    assert cold["revision"]==revision and cold["written"]
    return fresh,cold_s,wire


def preview_shift(client, base, refs, **options):
    """Try the same bounded, deterministic moves in detailed and brief trials."""
    failed = []
    for ref in refs[:24]:
        for delta in ([100, 0], [0, 100], [-100, 0], [0, -100]):
            step = {"from": base, "shifts": [dict(id=ref, delta_um=delta)], "budget": 3000}
            test = client.call(dict(op="review_move", step=step, preview=True, **options))
            assert not test["committed"] and test["head"] == base
            if test["ok"]:
                return step, test, failed
            failed.append(dict(step=step, reason=test["rejection"]))
    raise AssertionError(failed)


def verify(c,q,exe,root,*,on_net=None,local_parent=None,profile=False):
    assert not profile or local_parent
    options = {"profile": True} if profile else {}
    opened = c.open_detail(q)
    assert opened["ok"] and not opened["qualified"]
    base = opened["revision"]
    if local_parent:
        receipt,old = bound_files(opened,local_parent)
    else:
        receipt = c.get(base,"receipt.json")
        old = c.get(base,"design.json")
    assert old["key"]==receipt["board"]
    c.call(dict(op="review_open",package=q),True)
    c.call(dict(op="review_read",revision=base,file="../design.json"),True)
    c.call(dict(op="review_close",revision="stale"),True)
    bad = dict(op="review_move",step=dict(**{"from":base},budget=3000,
               shifts=[dict(id="MISSING",delta_um=[100,0])]))
    assert not c.call(bad)["ok"] and c.get(base)["revision"]==base
    # Derive the candidate set from actual components, never from recorded coordinates.
    if on_net is None:
        parts=[p for p in old["board"]["parts"] if p["id"].startswith(("R","C"))]
    else:
        parts=[p for p in old["board"]["parts"]
               if len(p.get("bind",{}))==2 and on_net in p["bind"].values()]
    parts.sort(key=lambda p:(len(p.get("bind",{})),p["id"]))
    step, test, failed = preview_shift(c, base, [p["id"] for p in parts], **options)
    if local_parent:
        assert bound_files(c.get(base),local_parent) == (receipt,old)
        assert test["next"] == dict(op="review_move",step=step,expected=test["revision"])
        updated=c.call(dict(test["next"],**options))
    else:
        assert c.get(base,"design.json")==old
        updated=c.call(dict(op="review_move",step=step))
    revision=updated["revision"]
    assert updated["ok"] and updated["committed"] and revision==test["revision"]!=base
    assert updated["manifest_sha256"]!=opened["manifest_sha256"]
    c.call(dict(op="review_move",step=step),True)
    c.call(dict(op="review_undo",revision=base),True)
    c.call(dict(op="review_move",step=dict(step,**{"from":revision,"routes":[]})),True)
    if local_parent:
        changes = c.call(dict(op="review_read",revision=revision,changes_from=base))
        assert changes["impact"] == test["impact"]
        fresh,cold_s,wire = replay(exe,root,q,step,revision)
        manifest,new = bound_files(updated,fresh)
        assert bound_files(test,fresh) == bound_files(changes,fresh) == (manifest,new)
    else:
        new = c.get(revision,"design.json")
        manifest = c.get(revision,"receipt.json")
    if receipt["engine"] == "mcu_carrier":
        assert old["regulation"] == new["regulation"] and old["bypass"]==new["bypass"]
        count=len(old["physical"]["cases"])
        assert (3<=count<=8 if q["op"]=="hardware_project" else count==3)
        assert old["physical"]["cases"]==new["physical"]["cases"]
        screens = manifest["power"]["cases"]
        assert len(screens)==count
        for row in screens:
            gate=row["regulation"]
            assert gate["ok"] and gate["dropout_margin_v"]>0 and gate["rail_margin_v"]>0
        assert len(manifest["links"]["bypass"])==len(new["bypass"]) and len(manifest["links"]["clock"])==2
        for category in manifest["links"]["clock"],manifest["links"]["bypass"]:
            assert all(0 < v["upper_um"]<=v["limit_um"] for v in category)
        for field,value in (("rated_ma",1),("dropout_max_v",4)):
            limits=dict(new["regulation"]["limits"])
            limits[field]=value
            bad=dict(new, regulation=dict(new["regulation"],limits=limits))
            stale=run(dict(op="fabrication_review",design=bad,fixture=new["fixture"],repair=False),
                      exe=exe,strict=False)
            assert not stale["ok"] and "power_or_thermal" in stale["holds"]
    assert manifest["parent"]==base and manifest["moves"]==[step]
    assert new["schematic"]==old["schematic"] and new["contacts"]==old["contacts"]
    before={p["id"]:p for p in old["board"]["parts"]}
    after={p["id"]:p for p in new["board"]["parts"]}
    assert before.keys()==after.keys()
    id=step["shifts"][0]["id"]
    assert [k for k in before if before[k]!=after[k]]==[id]
    assert [b-a for a,b in zip(before[id]["at"],after[id]["at"])]==step["shifts"][0]["delta_um"]
    allowed=set(before[id]["bind"].values())
    orig={r["net"]:r for r in old["routes"]}
    changed={r["net"] for r in new["routes"] if r!=orig[r["net"]]}
    assert changed and changed<=allowed and len(changed)<len(orig)
    detail=updated["delta"]
    assert 0<detail["segments_retained"]<detail["segments_old"]
    save(root/"before.json",old)
    save(root/"after.json",new)
    if not local_parent:
        fresh,cold_s,wire = replay(exe,root,q,step,revision)
    assert read(fresh/"design.json")==new
    copy=read(fresh/"receipt.json")
    for f,h in copy["entries"].items():
        assert sha(fresh/f)==h
        if f in ("design.json","schematic.json") or f.startswith("cam/"):
            assert h==manifest["entries"][f]
    for f in ("cam/manifest.json","cam/L1.gbr","page-001.svg"):
        assert c.get(revision,f) == (read(fresh/f) if f.endswith(".json") else
                                     (fresh/f).read_bytes().decode("utf-8"))
    assert run(dict(op="check",board=new["board"],routes=new["routes"]),exe=exe)["ok"]
    restored = c.call(dict(op="review_undo",revision=revision))
    assert restored["revision"] == base
    if local_parent:
        assert bound_files(restored,local_parent) == bound_files(c.get(base),local_parent) == (receipt,old)
    else:
        assert c.get(base,"design.json")==old
        assert c.get(base,"receipt.json")==receipt
    if profile:
        # Same guarded request on the restored parent, without a pending preview.
        # A cold solve must reproduce the committed receipt and the entire inventory.
        control = c.call(dict(test["next"], **options))
        assert control["committed"] and bound_files(control,fresh) == (manifest,new)
        assert bound_files(c.call(control["next"]),local_parent) == (receipt,old)
    c.call(dict(op="review_undo",revision=base),True)
    assert c.call(dict(op="review_close",revision=base))["status"]=="closed"
    c.call(dict(op="review_read",revision=base),True)
    lib = read("library/hdi/index.json")["entries"] | read("library/hdi/parts23.json")
    cam=cam_022.verify(fresh/"cam",new["board"],new["routes"],lib)
    row=dict(engine=sha(exe),opened=opened,preview=test,updated=updated,failed=failed,
             changed=sorted(changed),unaffected=len(orig)-len(changed),cam=cam,
             mcp=c.rows,cold_s=cold_s,qualified=False)
    if profile:
        row["fresh_commit"] = control
    if q["op"] == "hardware_project":
        row["replay_cli"] = wire
    save(root/"summary.json",row)
    print(root,changed,len(orig),round(cold_s,2),updated["elapsed_us"],updated["local_us"],flush=True)


def confirmation(exe, folder, *, repeats=2):
    """Profile the same preview, confirmation, undo and uncached control."""
    from transport_060 import Recorder
    job = read(folder / "cold/initial/input.json")
    step, = read(folder / "branch/replay.json")["moves"]
    with subprocess.Popen([exe, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
        proxy = Recorder(process)
        c = Client(proxy)
        try:
            opened = c.call(dict(op="review_open", package=job))
            assert opened["revision"] == step["from"]
            for _ in range(repeats):
                proposal = c.call(dict(op="review_move", step=step, preview=True, profile=True))
                assert proposal["ok"]
                for _ in range(2):
                    result = c.call(dict(proposal["next"], profile=True))
                    assert result["committed"]
                    c.call(result["next"])
            c.call(dict(op="review_close", revision=opened["revision"]))
        finally:
            process.stdin.close()
    assert process.returncode == 0
    return dict(engine=sha(exe), rows=c.rows, frames=proxy.frames)


def verify_confirmation(data, folder, expected, *, phase=None, repeats=2):
    from peer_061 import inspect_calls
    from acceptance_stages import totals

    assert __debug__ and data["engine"] == expected
    parent, child = folder / "cold/initial/package", folder / "branch/cold"
    job = read(folder / "cold/initial/input.json")
    step, = read(folder / "branch/replay.json")["moves"]
    history = read(folder / "branch/summary.json")
    invoke, stream = inspect_calls(data)
    opened = invoke(dict(op="review_open", package=job))
    bound_files(opened, parent)
    assert opened.get("precision") == history["opened"].get("precision")
    for _ in range(repeats):
        offer = invoke(dict(op="review_move", step=step, preview=True, profile=True))
        bound_files(offer, child)
        assert offer["status"] == "candidate" and not offer["committed"] and offer["head"] == opened["revision"]
        assert offer["impact"] == history["preview"]["impact"]
        guarded = dict(op="review_move", step=step, expected=offer["revision"])
        assert offer["next"] == guarded
        for pending in (True, False):
            result = invoke(dict(offer["next"], profile=True))
            bound_files(result, child)
            assert result["committed"] and result["status"] == "updated" and result["head"] == offer["revision"]
            assert result["delta"] == offer["delta"] == history["updated"]["delta"]
            assert result.get("precision") == offer.get("precision") == history["updated"].get("precision")
            if phase:
                assert phase+"_solved" in offer["phases_us"]
                assert (phase+"_reused" in result["phases_us"]) == pending
                assert (phase+"_solved" in result["phases_us"]) != pending
            assert result["next"] == dict(op="review_undo", revision=result["revision"])
            restored = invoke(result["next"])
            bound_files(restored, parent)
            assert restored["status"] == "restored" and restored.get("precision") == opened.get("precision")
    assert invoke(dict(op="review_close", revision=opened["revision"]))["status"] == "closed"
    assert next(stream, None) is None
    rows = data["rows"]
    return {name: totals(group, "query_bytes", "reply_bytes", "query_tokens", "reply_tokens", "ms")
            for name, group in [("all", rows), ("preview", rows[1:-1:5]),
                                ("confirmed", rows[2:-1:5]), ("uncached", rows[4:-1:5])]}


def compare_confirmation(root, reference, *, fresh=None, builds=None, logs=None):
    """Store byte-identical parent and child packages once in the reference tree."""
    import composition
    from acceptance_stages import replay_cli_cost

    assert __debug__
    baseline = read(reference.parent / "freeze.json")["frozen"]
    if fresh is not None:
        before, after = map(composition.fingerprint, builds)
        assert before == baseline and before["library_json"] == after["library_json"]
        costs = read(fresh / "cold/cold.json")
        audit = read(fresh / "branch/summary.json")
        assert costs["engine"] == audit["engine"] == after["executable"]
        matches = {}
        for path in ("cold/initial/package", "cold/repeat/package", "branch/cold"):
            expected = reference / path
            actual = fresh / path
            def entries(p):
                return {f.relative_to(p).as_posix(): sha(f) for f in sorted(p.rglob("*")) if f.is_file()}
            matches[path] = entries(actual)
            assert matches[path] == entries(expected)
        assert not root.exists()
        save(root / "identity.json", dict(engine=after, files=matches, replay=audit["replay_cli"],
                                         cold=costs, updated=audit["updated"]))
        for k, sample in logs.items():
            save(root / (k + ".json"), sample)
    identity = read(root / "identity.json")
    engine = identity["engine"]
    assert engine["library_json"] == baseline["library_json"]
    assert identity["cold"]["engine"] == engine["executable"] != baseline["executable"]
    assert identity["cold"]["repeated"] and identity["cold"]["within_budget"]
    count = 0
    for path in ("cold/initial/package", "cold/repeat/package", "branch/cold"):
        pkg = reference / path
        files = identity["files"][path]
        receipt = read(pkg / "receipt.json")
        assert files == dict(receipt["entries"], **{"receipt.json": sha(pkg / "receipt.json")})
        assert all(sha(pkg / key) == h for key, h in files.items())
        count += len(files)
    result = {}
    for k in ("concurrent", "first", "control", "repeat"):
        changed = k in ("first", "repeat")
        result[k] = verify_confirmation(read(root / (k + ".json")), reference,
                                        (engine if changed else baseline)["executable"],
                                        phase="precision" if changed else None)
    branch = reference / "branch"
    replay_cost = replay_cli_cost(dict(replay_cli=identity["replay"], updated=identity["updated"]),
                                  read(branch / "replay.json"), read(branch / "cold/receipt.json"), 72)
    summary = dict(records=result, matching_files=count, replay=replay_cost,
                   before=baseline, after=engine, measured=False, qualified=False)
    if fresh is not None:
        save(root / "summary.json", summary)
    assert summary == read(root / "summary.json")
    return summary


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--exe",type=Path,default=EXE)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--quick",action="store_true")
    a=p.parse_args()
    if not __debug__ or a.out.exists():
        raise SystemExit("fresh output path and enabled assertions required")
    inputs={"sar":read("examples/acceptance/review-package.json")}
    if not a.quick:
        inputs["sensor"]=dict(op="review_package",brief=read("examples/acceptance/sensor-brief.json"))
        inputs["fpga"]=dict(op="review_package",brief=read("examples/acceptance/fpga-wide.json"))
        inputs["mcu"]=read("examples/acceptance/mcu-package.json")
    with subprocess.Popen([a.exe,"mcp"],stdin=subprocess.PIPE,stdout=subprocess.PIPE) as proc:
        try:
            for name,req in inputs.items():
                verify(Client(proc),req,a.exe,a.out/name)
        finally:
            proc.stdin.close()


if __name__=="__main__":
    main()
