"""Reproducible headless Windows kit. Package tracked runtime data only."""

from pathlib import Path
from zipfile import ZipFile
import json
import os
import struct
import subprocess
import tempfile
import tomllib

from pack_021 import ROOT, archive, sha


def smoke_peers(folder, run, project, generation):
    """Cold default CLI replay in the unpacked kit, checked against the audited archives."""
    from cold_052 import request
    from peer_origin_061 import inventory, semantic_signature
    from peer_061 import verify_schedule, check_blocked_compact, recorded_action, fabrication_action
    from wire_guard_060 import integer, parse, same

    def read(file):
        return parse(file.read_bytes())

    public=read(folder/"examples/acceptance/public.json")
    batch = read(project.parent / "current_public.json")
    peers = batch["peer_sha256"]
    assert peers and batch["engine"] == sha((folder / "dist/aieda.exe").read_bytes())
    verify_schedule(project, generation, peers)
    for key, digest in peers.items():
        n = int(key)
        q=request(n,public)
        q.pop("detail")
        if n == 1:
            assert read(folder/"examples/adc_data/request.json")==q
        base=project/"peers"/str(n)
        assert sha((base/"contract.json").read_bytes())==digest
        expected=read(base/"contract.json")
        assert expected["project"] == n
        assert sha((folder/"dist/aieda.exe").read_bytes())==expected["engine"]
        if expected.get("failure"):
            assert not expected.get("revision")
            if generation < 66 or not any("diagnostic" in r for r in expected["failure"]):
                continue
        dest=folder/f"ordinary-{n}"
        timeout=q["common"]["budget"]["time_s"]
        reply=parse(run("hdi",json.dumps(q),"--out",dest.name,timeout=timeout))
        archived=read(base/"compact/stdout.json")
        if expected.get("failure"):
            check_blocked_compact(expected, archived, base/"compact/package", timeout*1_000_000)
            check_blocked_compact(expected, reply, dest, timeout*1_000_000)
            continue
        index=read(dest/"receipt.json")
        # Compare the entire ordinary reply, including absent fields and JSON
        # types. Each run owns its clock and its own verified receipt bytes.
        assert integer(reply["elapsed_us"]) and reply["elapsed_us"] <= timeout * 1_000_000
        assert integer(archived["elapsed_us"])
        assert sha((dest/"receipt.json").read_bytes())==reply["receipt_sha256"]
        assert sha((base/"compact/package/receipt.json").read_bytes())==archived["receipt_sha256"]
        # The CLI command is bound to each --out location. Validate both
        # paths before comparing a kit replay with a relocated archive.
        if (index["engine"] == "ddr_controller"
                or "BOM-accessories.csv" in index["entries"]
                or "fabrication" in archived):
            trace = read(base / "compact/mcp.json")
            assert archived["next"] == recorded_action(base / "compact/package", trace)
            archived = dict(archived, next=fabrication_action(Path(dest.name)))
        assert same(reply, dict(archived, elapsed_us=reply["elapsed_us"], receipt_sha256=reply["receipt_sha256"]))
        assert reply["written"] is True and "receipt" not in reply and reply["evidence"]["index"]=="receipt.json"
        assert all(reply[k] is False for k in ("qualified","measured","production"))
        hold=index.get("engineering_hold")
        assert reply["sheet_held"] is index["projection"]["held"] is (hold is not None)
        assert reply["ok"] is (hold is None) and same(reply.get("engineering_hold"), hold)
        assert index["revision"]==reply["revision"]==expected["revision"]
        assert index["board"]==reply["board"]==expected["board"]
        assert semantic_signature(read(dest/"source.json"),index)==read(base/"origin.json")["semantic"]
        assert inventory(dest)==index["entries"]


def smoke_compositions(folder, run):
    """Exercise tracked declarations using only the unpacked offline runtime."""
    from composition import audit
    from peer_origin_061 import inventory
    from wire_guard_060 import parse, same

    examples = folder / "examples/composition"
    names = sorted(examples.glob("*.json"))
    assert names and {p.name for p in names} == {
        p.name for p in (ROOT / "examples/composition").glob("*.json")
    }
    # The layout folder also holds data for controlled negative trials.
    # Exercise both free-size positive declarations with different topologies.
    layout = examples / "layout"
    assert {p.name for p in layout.glob("*.json")} == {
        p.name for p in (ROOT / "examples/composition/layout").glob("*.json")
    }
    names.extend(layout / name for name in ("serial-free.json", "controller-swd.json"))
    for sample in names:
        request = parse(sample.read_bytes())
        assert request["op"] == "hardware_project" and request["brief"]["instances"]
        budget = request["common"]["budget"]
        assert budget["manual_edits"] == 0 and 0 < budget["time_s"] <= 1800
        dest = folder / ("demo-" + sample.stem)
        result = parse(run("hdi", str(sample.relative_to(folder)), "--out", dest.name,
                           timeout=budget["time_s"]))
        receipt = dest / "receipt.json"
        assert result["ok"] is result["written"] is True and result["status"] == "review_only"
        assert result["receipt_sha256"] == sha(receipt.read_bytes())
        index = parse(receipt.read_bytes())
        assert same(request["brief"], parse((dest / "request.json").read_bytes()))
        assert result["revision"] == index["revision"] and result["board"] == index["board"]
        assert result["independent_review"] == "UNKNOWN" and result["evidence"]["index"] == receipt.name
        assert all(obj[k] is False for obj in (result, index) for k in ("measured", "production", "qualified"))
        assert {"design.json", "schematic.json", "source.json", "cam/manifest.json",
                "cam/BOM.csv", "cam/placement.csv"} <= index["entries"].keys()
        assert inventory(dest) == index["entries"]
        if sample.parent == layout:
            assert result["sizing"]["policy"] == "free"
            assert {"BOM-harness.csv", "sizing.json", "cam/Silk1.gbr"} <= index["entries"].keys()
        external = audit(dest)
        assert external["revision"] == index["revision"] and external["board"] == index["board"]
        assert set(external["checks"]) == {"l2", "geometry", "cam", "M09", "M10", "M11"}
        assert all(row["status"] == "PASS" for row in external["checks"].values())
    print("offline composition examples", len(names), flush=True)


def parallel_replay():
    if os.getenv("AIEDA_SPLIT_RELEASE") != "1":
        return False
    import psutil

    try:
        # Windows can report host-wide cpu_count for a restricted process.
        return len(psutil.Process().cpu_affinity()) >= 8
    except (psutil.Error, OSError, AttributeError, NotImplementedError):
        return False


def _peer_archive(version, release):
    if release < (0, 61, 0):
        return None
    project = ROOT / "output" / ("v" + version) / f"project{release[1]}"
    if project.is_dir() and (project.parent / "current_public.json").is_file():
        return project, release[1]
    return None


def smoke(folder, version):
    release=tuple(map(int,version.split('.')))
    exe = folder / "dist/aieda.exe"
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("PYTHON", "AIEDA", "CARGO"))
    }
    env["PATH"] = str(Path(env["SYSTEMROOT"]) / "System32")

    def run(*args, timeout=180):
        return subprocess.check_output([exe, *args], cwd=folder, env=env, timeout=timeout)

    assert run("-V").decode().strip() == "aieda " + version
    peer_info = _peer_archive(version, release)
    if release >= (0, 61, 0) and parallel_replay():
        from concurrent.futures import ThreadPoolExecutor

        # Separate CLI processes write to generated/, ordinary-N/, and legacy example folders.
        with ThreadPoolExecutor(max_workers=2) as pool:
            primary = pool.submit(_generate, folder, release, run)
            peers = (
                pool.submit(smoke_peers, folder, run, peer_info[0], peer_info[1])
                if peer_info is not None
                else None
            )
            _checks(folder, version, release, run, exe, env, peers, primary)
    else:
        _checks(folder, version, release, run, exe, env, None, None)


def _generate(folder, release, run):
    example = "examples/acceptance/hardware-project.json"
    budget = json.loads((folder / example).read_bytes())["common"]["budget"]
    assert 0 < budget["time_s"] <= 1800 and budget["manual_edits"] == 0
    # The thermal branch is opt-in. It is intentionally absent from a normal reply.
    diagnostic = (json.dumps({**json.loads((folder / example).read_bytes()),"detail":True})
                  if release >= (0,61,0) else example)
    return json.loads(run("hdi",diagnostic,"--out","generated",timeout=budget["time_s"]))


def _checks(folder, version, release, run, exe, env, peers, primary):
    if release >= (0, 72, 0):
        smoke_compositions(folder, run)
    assert json.loads(run("component", '{"op":"audit"}'))["sha256"] == sha(
        (folder / "library/components/index.sqlite").read_bytes()
    )
    baseline = json.loads(run("hdi", "examples/repair28/qualify.json"))
    assert baseline["ok"] and baseline["summary"]["status"] != "PASS"
    for example in ("filter", "stm32", "stm32-4", "f405"):
        r = json.loads(run("eval", f"examples/{example}.board"))
        assert r["checks"] == "connectivity+geometry", r
    result = json.loads(
        run("hdi", "examples/acceptance/passive.json", "--out", "verified")
    )
    assert result["ok"] and result["erc"] == "pass" and not result["qualified"]
    cam = folder / "verified"
    assert all(
        (cam / f).is_file()
        for f in ("board.svg", "source.board", "schematic.svg", "manifest.json")
    )
    v = json.loads(run("verify", "verified"))
    assert v["status"] == result["export"]["readback"]
    brief = json.loads(run("hdi", "examples/acceptance/brief.json"))
    assert brief["ok"] and not brief["qualified"] and not brief["electrical"]["truncated"]
    audit = json.loads(run("hdi", json.dumps({
        "op": "qualify_parts",
        "items": [{"id": "R", "mpn": "CRCW080510K0FKEA", "parameters": {"r_ohm": 10000}}],
        "detail": True,
    })))
    assert audit["rows"][0]["parameters"] == "PASS"
    assert audit["rows"][0]["ratings"] == "UNKNOWN"
    carrier = json.loads(run("hdi","examples/acceptance/mcu.json","--out","carrier"))
    assert carrier["ok"] and carrier["erc"] == "pass" and not carrier["qualified"]
    assert json.loads(run("verify","carrier"))["status"] == "pass"
    extra = json.loads(run("hdi", json.dumps({
        "op":"qualify_parts", "coverage":True, "detail":True,
        "items":[{"id":"D","mpn":"SMBJ26A","geometry":"chip(4.4mm,2.3mm,2.4mm,5.8mm,4mm)"}]
    })))
    assert extra["rows"][0]["geometry"] == "PASS"
    assert extra["rows"][0]["ratings"] == "UNKNOWN"
    request = json.loads((folder/"examples/acceptance/brief.json").read_bytes())
    request["feedback"] = {"temp_c":30, "plating_um":20}
    rc=json.loads(run("hdi",json.dumps(request)))
    assert rc["ok"] and rc["selected"]["feedback"]["ok"] and not rc["measured"]
    request = json.loads((folder/"examples/acceptance/usb.json").read_bytes())
    base = json.loads(run("hdi", json.dumps(request), "--out", "original"))
    assert not base["qualified"] and (base["ok"] or not (folder/"original").exists())
    request.update(max_stub_um=8000)
    trial = json.loads(run("hdi", json.dumps(request), "--out", "explore"))
    assert trial["ok"] and not trial["qualified"] and trial["electrical"]["current_limit"]=="unknown"
    assert (folder/"explore/manifest.json").is_file()
    link = json.loads(run("hdi", "examples/acceptance/usb-return.json", "--out", "strict"))
    assert link["ok"] and not link["qualified"] and link["link_metrics"]["full_trunk"]["failed_pair_corners"] == 0
    bus = json.loads(run("hdi", "examples/acceptance/can485.json", "--out", "overload"))
    assert bus["status"] == "screen_failed" and not bus["ok"] and not (folder/"overload").exists()
    assert bus["coupled"]["status"] == "limit_exceeded"
    design = json.loads((folder/"examples/acceptance/can485.json").read_bytes())
    del design["screening"]
    carrier = json.loads(run("hdi", json.dumps(design), "--out", "bus"))
    assert carrier["ok"] and not carrier["qualified"] and (folder/"bus/manifest.json").exists()
    # Large designs travel via stdin, including a literal copy of the dry export.
    detailed = json.loads(run("hdi", json.dumps(dict(design, detail=True))))
    review = dict(op="fabrication_review", design=detailed, repair=True)
    def check_artwork(request, *args):
        return json.loads(subprocess.check_output(
            [exe, "hdi", "-", *args], cwd=folder, env=env, timeout=180,
            input=json.dumps(request).encode()))
    repaired = check_artwork(review, "--out", "repaired")
    assert repaired["ok"] and not repaired["production"] and repaired["access"]["added"] == 3
    files = {p.name:p.read_bytes().decode() for p in (folder/"repaired").iterdir()}
    exact = check_artwork(dict(review,files=files))
    assert exact["ok"] and exact["artifact"]["status"]=="exact"
    files["placement.csv"] += "bad"
    assert check_artwork(dict(review,files=files))["holds"] == ["artifact_mismatch"]
    analog = json.loads(run("hdi", "examples/acceptance/analog.json","--out","analog"))
    assert analog["geometry_ok"] and not analog["ok"] and not (folder/"analog").exists()
    assert analog["physical"]["single_pin_rise_k"] > 30
    assert not analog["dc"]["guaranteed"] and analog["acceptance"] == "unknown"
    controller = json.loads((folder/"examples/acceptance/bga.json").read_bytes())
    controller["portfolio"] = dict(strategies=["current","channel","inner_channel"],
                                   prefer_return=True, total_limit=4500000, trial_limit=1500000)
    controller["detail"] = True
    assembly = json.loads(run("hdi", json.dumps(controller)))
    assert assembly["geometry_ok"] and assembly["acceptance"]=="unknown"
    assert assembly["portfolio"]["attempts"]==3 and not assembly["qualified"]
    power=check_artwork(dict(op="rail_envelope", board=assembly["solution"]["board"],
        routes=assembly["solution"]["routes"], domains=assembly["power_domains"],
        copper_c=75,pitch_um=1000,plane_refinement=4,max_drop_fraction=0.02))
    assert power["board"]==assembly["key"] and not power["qualified"] and len(power["domains"])==7
    project=json.loads((folder/"examples/acceptance/hardware.json").read_bytes())
    interpreted=json.loads(run("hdi",json.dumps(dict(project,stage="compile"))))
    assert interpreted["spec"]==json.loads((folder/"examples/acceptance/precision.json").read_bytes())
    candidate=json.loads(run("hdi","examples/acceptance/hardware.json","--out","precision"))
    assert candidate["ok"] and not candidate["qualified"] and candidate["acceptance"]=="unknown"
    assert candidate["artifact"]["status"]=="review_export" and (folder/"precision/manifest.json").is_file()
    assert candidate["access"]["missing"]==[] and candidate["power"]["status"]=="screened"
    public = json.loads((folder/"examples/acceptance/public.json").read_bytes())
    row = next(r for r in public["projects"] if r["id"]==4)
    query = dict(op="hardware_brief",text=row["requirement"],size_mm=row["size_mm"],layers=row["layers"],stage="review")
    buck = json.loads(run("hdi",json.dumps(query),"--out","buck"))
    assert buck["ok"] and buck["power"]["cases"]==8 and not buck["qualified"]
    assert (folder/"buck/physical.json").is_file() and (folder/"buck/manifest.json").is_file()
    assert buck["artifact"]["status"]=="review_export" and buck["status"]=="conditional_only"
    memory=json.loads(run("hdi","examples/acceptance/memory.json"))
    assert memory["generated"] and memory["hard_failures"] and not memory["ok"]
    lane=dict(json.loads((folder/"examples/acceptance/ddr.json").read_bytes()),coupon="lane")
    generated=json.loads(run("hdi",json.dumps(lane)))
    routes=json.loads(run("hdi",json.dumps(generated["request"])))
    assert routes["ok"] and routes["connected"]==routes["nets"] and not routes["qualified"]
    ether=json.loads(run("hdi","examples/acceptance/ether.json"))
    assert ether["ok"] and not ether["placed"] and not ether["qualified"]
    integrated=json.loads(run("hdi","examples/acceptance/integrated.json"))
    assert integrated["routed"] and not integrated["ok"] and not integrated["qualified"]
    assert integrated["holds"] and integrated["solution"]["ok"] and integrated["placement"]["ok"]
    bridge=json.loads(run("hdi","examples/acceptance/drive.json"))
    assert bridge["offline_only"] and not bridge["ok"] and not bridge["qualified"]
    assert bridge["holds"] and bridge["routed"] and bridge["audit"]["power_paths"]["ok"]
    adc=json.loads(run("hdi","examples/acceptance/acquisition.json","--out","sar"))
    assert adc["ok"] and adc["adc_mpn"] and not adc["qualified"] and (folder/"sar/manifest.json").is_file()
    assert adc["power"]["ok"] and adc["power"]["max_rise_k"]<=30
    regulator=json.loads(run("hdi","examples/acceptance/bus-converter.json","--out","no-release"))
    assert regulator["conditional_screen"] and regulator["local_pickup"] and not regulator["ok"]
    assert not (folder/"no-release").exists()
    for name in ("usb-margin","mixed-margin"):
        link=json.loads(run("hdi","examples/acceptance/"+name+".json"))
        assert link["branch"]["ok"] and not link["branch"]["source_ok"]
        assert not link["ok"] and not link["branch"]["adopted"]
    logic = json.loads(run("hdi", "examples/acceptance/fpga-brief.json", "--out", "logic"))
    assert logic["ok"] and not logic["qualified"] and logic["evidence_gaps"]
    assert logic["connected"] == logic["nets"] and logic["access"]["added"] == 2
    assert (folder / "logic/manifest.json").is_file()
    ram = json.loads(run("hdi", "examples/acceptance/ddr-recover.json"))
    assert ram["branch"]["attempts"] and not ram["branch"]["adopted"]
    assert ram["hard_failures"] and not ram["ok"] and not ram["qualified"]
    sensing=json.loads(run("hdi","examples/acceptance/sensor-brief.json","--out","sensor"))
    assert sensing["ok"] and not sensing["qualified"] and sensing["board_screen"]["ok"]
    assert sensing["connected"]==sensing["nets"] and (folder/"sensor/manifest.json").is_file()
    linked=json.loads(run("hdi","examples/acceptance/interconnect.json"))
    assert linked["wiring_ok"] and not linked["ok"] and linked["status"]=="electrical_hold"
    joint=json.loads(run("hdi","examples/acceptance/system-brief.json"))
    assert joint["wiring_ok"] and not joint["ok"] and not joint["qualified"]
    assert joint["status"]=="electrical_hold" and joint["source_sha256"]
    variant=json.loads(run("hdi","examples/acceptance/bga-package.json","--out","revision"))
    assert variant["ok"] and not variant["qualified"] and variant["connected"]==38
    assert (folder/"revision/Mask1.gbr").is_file()
    bundle=json.loads(run("hdi","examples/acceptance/review-package.json","--out","dossier"))
    assert bundle["ok"] and not bundle["qualified"] and bundle["written"]
    assert bundle["nets"]==13 and bundle["adc_mpn"]=="ADS7866IDBVR"
    directory=folder/"dossier"
    receipt=directory/"receipt.json"
    assert sha(receipt.read_bytes())==bundle["receipt_sha256"]
    for name,h in json.loads(receipt.read_bytes())["entries"].items():
        assert sha((directory/name).read_bytes())==h
    recovered=json.loads(run("hdi","examples/acceptance/usb-repair.json"))
    assert recovered["link_ok"] and recovered["status"]=="stress_failed" and not recovered["ok"]
    precision=json.loads(run("hdi","examples/acceptance/precision-review.json"))
    assert precision["status"]=="conditional" and not precision["ripple_verified"]
    assert 0 < precision["margin_uv"] < 30 and len(precision["channels"])==4
    public=json.loads((folder / "examples/acceptance/public.json").read_bytes())
    dual=next(v for v in public["projects"] if v["id"]==6)
    repaired=json.loads(run("hdi",json.dumps(dict(op="hardware_brief",stage="review",
        size_mm=dual["size_mm"],layers=dual["layers"],text=dual["requirement"],recover=True))))
    assert repaired["recovery"]["conditional_screen"] and not repaired["recovery"]["accepted"] and not repaired["qualified"]
    mcu=json.loads(run("hdi","examples/acceptance/mcu-package.json"))
    assert mcu["status"]=="review_only" and mcu["ok"] and mcu["terminals"]==119
    assert mcu["nets"]==18 and not mcu["qualified"] and not mcu["production"]
    mixed=json.loads((folder/"examples/acceptance/mixed-brief.json").read_bytes())
    mixed["stage"]="design"
    capture=json.loads(run("hdi",json.dumps(mixed)))
    assert capture["engine"]=="mixed_capture" and capture["connected"]==capture["nets"]==29
    assert capture["ok"] and capture["port"]["timing"]=="conditional" and not capture["qualified"]
    peer_info = _peer_archive(version, release)
    if peer_info is not None:
        if peers is None:
            smoke_peers(folder, run, peer_info[0], peer_info[1])
        else:
            peers.result()
    project = primary.result() if primary is not None else _generate(folder, release, run)
    assert project["ok"] and project["written"] and not project["qualified"]
    generated=folder/"generated"
    receipt=json.loads((generated/"receipt.json").read_bytes())
    assert receipt["revision"]==project["revision"]
    source=json.loads((generated/"source.json").read_bytes())
    if source.get("supply_audit",{}).get("supply_groups"):
        from hashlib import sha256
        key=sha256(json.dumps(source["routes"],ensure_ascii=False,separators=(",",":")).encode()).hexdigest()
        assert source["timing"]["routes_sha256"]==key
        (trial,)=[row for t in receipt["earlier_attempts"] if t["stage"]=="copper" and t.get("ok")
                  and t["revision"]==receipt["board"] for row in t["trials"] if row.get("ok") and row["route_sha256"]==key]
        search=trial["ordered_ports"]
        samples=search["before"]
        if trial.get("reinforcement",{}).get("accepted"):
            branch=trial["reinforcement"]
            assert branch["final"]["route_sha256"]==branch["thermal"][-1]["route_sha256"]==key
            assert branch["final"]["board"]==receipt["board"] and branch["thermal"][-1]["ok"]
            assert branch["pockets"]["resolved"] and branch["balance"]["after_sha256"]==key
            samples=branch["final"]["after"]
            assert all(row["cut"]["proved"] and row["cut"]["lower_bound_uv"]==0 for row in samples)
        elif search.get("thermal_ok"):
            chosen=search["attempts"][search["selected"]]
            assert chosen["route_sha256"]==key
            samples=chosen["after"]
        else:
            assert search["before_sha256"]==key
        assert len(samples)==2 and all(x["minimum_uv"]>=0 and x["solver"]["residual_a"]<1e-7 for x in samples)
    if release >= (0,55,0):
        supply=source["supply_audit"]
        assert supply["accuracy"]["schema"]=="RailRating/1"
        assert source["timing"]["contract"]["fitted_proof"]["binding"]["conditions"]["design_key"]==receipt["board"]
        assert source["physical"]["all_screens_met"]==receipt["power"]["ok"]
        assert trial["reinforcement"]["accepted"] and trial["reinforcement"]["final"]["board"]==receipt["board"]
        headers=source["header_design"]
        assert headers["ok"] and not any(headers[k] for k in ("contacts_requalified","qualified","measured","production"))
        parts=json.loads((generated/"assembly.json").read_bytes())["parts"]
        mounted={p["id"]:p for p in parts if p["header"]}
        assert set(mounted)==set(headers["mating"]) and mounted
        for ref,part in mounted.items():
            pins=headers["mating"][ref]
            assert part["mpn"]==headers["ratings"][ref]["mpn"] and pins
            for pad,post in zip(part["pins"],pins,strict=True):
                assert pad["at"]==post["pad_um"] and pad["post_um"]==post["post_um"] and pad["id"]==ref+"."+post["pin"]
                unused=pad["id"] in source["schematic"]["nc"]
                assert unused==(post["net"] is None)==(pad["net"]=="")
                if not unused:
                    assert pad["net"]==post["net"] and pad["id"] in source["schematic"]["nets"][pad["net"]]
        drill=source["drill_design"]
        assert drill["margin_um"]>=0 and drill["through_um"]==source["board"]["through_um"]
    if version=="0.54.0":
        assert (source["supply_audit"]["supply_groups"] and trial["reinforcement"]["accepted"]
                and source["supply_audit"]["demand"]["schema"]=="RailDemand/1")
        assert source["physical"]["all_screens_met"]==receipt["power"]["ok"]
    if release >= (0,56,0):
        def invoke(**request):
            payload=json.dumps(request,ensure_ascii=False,separators=(",",":")).encode("utf8")
            answer=subprocess.check_output([exe,"hdi","-"],cwd=folder,env=env,input=payload,timeout=240)
            return json.loads(answer)
        if release >= (0,60,0):
            auto=project["control_alternatives"]
            assert auto==invoke(op="control_header",source=source)
            assert auto["ok"] and auto["source_key"]==receipt["board"]
            assert not any(auto[k] for k in ("adopted","qualified","measured","production"))
            connected=[r for r in auto["candidates"] if r["connected"]]
            assert len(connected)==auto["search"]["connected_candidates"]>0
            assert all(r["selected"]["connected"] and not r["selected"]["duplicate"] for r in connected)
            cases=source["supply_audit"]["cases"]
            hot=max((r["conditions"] for r in cases),key=lambda c:sum(c["watts"].values()))
            first=dict(hot,pitch_um=200,plane_refinement=1,h_w_m2k=6,heat_model="slices")
            spread=invoke(op="thermal_spread",board=source["board"],routes=source["routes"],
                          bypass=source["bypass"],conditions=first,pitches_um=[200,250,500],
                          evaluations=8,detail=True)
            assert spread["board"]==receipt["board"] and spread["ok"] and spread["final_checked"]==3
            assert spread["evaluations"]==len(spread["trace"])<=spread["budget"]==8
            assert not any(spread[k] for k in ("adopted","qualified","measured","production"))
            for pitch,step in zip((200,250,500),spread["trace"][-3:],strict=True):
                assert step["ok"] and step["copper"]==spread["final"] and step["pitch_um"]==pitch
                direct=invoke(op="rail_audit",board=source["board"],routes=spread["routes"],
                              conditions=dict(first,pitch_um=pitch))
                assert direct["ok"] and abs(direct["max_rise_k"]-step["rise_k"])<1e-6
            assert sha((generated/"source.json").read_bytes())==receipt["entries"]["source.json"]
        fitted=invoke(op="mcu_supply_trials",source_json=(generated/"source.json").read_bytes().decode(),place_and_route=True)
        assert fitted["source_sha256"]==receipt["entries"]["source.json"]
        assert fitted["eligible_count"]==0 and len(fitted["layout"])==len(fitted["alternatives"])>0
        assert all(x["status"]!="REJECTED" for x in fitted["layout"])
        if release >= (0,57,0):
            assert all(x["status"] == "ROUTED_GEOMETRY_ONLY" and x["repair"]["cut_grids"] == 2
                       and x["repair"]["ground_bonds"] == 2 and not x["repair"]["rejected"]
                       for x in fitted["layout"])
        if release >= (0,58,0):
            trial=invoke(op="rail_envelope",board=source["board"],routes=source["routes"],
                         domains=source["supply_audit"]["domains"],copper_c=75.,
                         max_drop_fraction=0.015,pitch_um=400,plane_refinement=4,
                         contact_refine_max=5,circular_land=True,detail=True)
            assert trial["board"]==receipt["board"] and trial["circular_land"]
            assert not trial["qualified"] and not trial["measured"]
            assert not trial["contact_retries"] and trial["conductors"]
            for net in source["board"]["planes"].values():
                data=trial["conductors"][net]
                assert data["plane"]["tap_model"]=="line_circle_intersection"
                assert 0<=data["residual_a"]<1e-7
        cfg=source["timing"]["conditions"]
        clock=invoke(op="clock_margin",design={k:source[k] for k in ("key","board","schematic","routes")},
                     contract=True,shunt_pair=dict(skew_pf=1.,mutual_max_pf=3.,assumed_gm_max_ms=10.,assumed_rf_min_ohm=200000.),
                     **{k:cfg[k] for k in ("anchor","er","ambient_c","test","bus_pf")})
        assert clock["parent"]==receipt["board"] and not clock["applied"] and clock["compared"]>1
        case=max(source["physical"]["cases"],key=lambda x:sum(x["conditions"]["watts"].values()))
        plate=invoke(op="rail_audit",board=source["board"],routes=source["routes"],
                     conditions=dict(case["conditions"],heat_model="refined",pitch_um=500,h_w_m2k=7,plane_refinement=1))
        assert plate["board"]==receipt["board"] and plate["converged"] and not plate["qualified"]
        assert plate["refined"]["cells"]>0 and abs(plate["balance_w"])<1e-7
        if release >= (0,59,0):
            fine=invoke(op="rail_envelope",board=source["board"],routes=source["routes"],
                        domains=source["supply_audit"]["domains"],copper_c=75.,
                        max_drop_fraction=0.015,pitch_um=400,plane_refinement=4,
                        polar_sheet=True,detail=True)
            assert fine["board"]==receipt["board"] and fine["polar_sheet"]
            assert not fine["qualified"] and not fine["measured"]
            for net in source["board"]["planes"].values():
                data=fine["conductors"][net]
                assert data["plane"]["tap_model"]=="polygonal_p1" and data["plane"]["triangles"]>0
                assert 0<=data["residual_a"]<1e-7
            query=dict(op="rail_audit",board=source["board"],routes=source["routes"],detail=True,
                       conditions=dict(case["conditions"],heat_model="refined",pitch_um=500,
                                       h_w_m2k=7,plane_refinement=1,face_copper=True,wall_anchor=True,
                                       channel_parents=1,rebuild_channels=True))
            key=sha256(json.dumps(query,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
            query["conditions"]["basis"]+=" | request-sha256="+key
            hot=invoke(**query)
            assert hot["board"]==receipt["board"] and hot["converged"] and not hot["qualified"]
            assert abs(hot["balance_w"])<1e-7 and hot["channel_refinement"]["applied"]
            assert not hot["channel_refinement"]["stroke_indices"]["truncated"]
    if version=="0.53.0":
        assert source["supply_audit"]["supply_groups"]
        assert source["signal_check"]["service"]["guaranteed_hz"] is None
    assert receipt["signal_check"]==project["signal_check"] and "rate_margin_hz" in receipt["signal_check"]
    assert receipt["access"]["status"]=="geometry_pass" and not receipt["access"]["missing"]
    assert all(sha((generated/k).read_bytes())==h for k,h in receipt["entries"].items())
    assert "assembly.svg" in receipt["entries"] and "cam/placement.csv" in receipt["entries"]
    sweep=json.loads(run("hdi","examples/acceptance/stack-search.json"))
    assert sweep["status"]=="conditional_repair" and sweep["ok"] and not sweep["production"]
    assert not sweep["qualified"] and max(sweep["final_rise_k"])<30<sweep["baseline_peak_k"]
    assert "clock_external_stray_not_recomputed" in sweep["evidence_gaps"]
    port=json.loads(run("hdi","examples/acceptance/rmii-port.json"))
    assert port["ok"] and len(port["paired_routes"])==2 and not port["qualified"]
    assert port["bypass"]["direct"] and port["connected"]==port["nets"]==23
    assert port["link_report"]["ok"] and port["link_report"]["board_key"]==port["key"]
    print("isolated runtime", version, result["selected"], v["status"], flush=True)


def package():
    version = tomllib.loads((ROOT / "Cargo.toml").read_text("utf8"))["package"][
        "version"
    ]
    pe = Path(os.environ.get("AIEDA_PACKAGE_EXE", ROOT / "target/release/aieda.exe"))
    binary = pe.read_bytes()
    (offset,) = struct.unpack_from("<I", binary, 60)
    assert binary[:2] == b"MZ" and binary[offset : offset + 6] == b"PE\0\0\x64\x86"
    data = {"dist/aieda.exe": binary}
    tracked = (
        subprocess.check_output(
            [
                "git",
                "ls-files",
                "-z",
                "--",
                "library",
                "docs",
                "examples",
                "README.md",
                "CHANGELOG.md",
                "LICENSE",
                "CONTRIBUTING.md",
            ],
            cwd=ROOT,
        )
        .decode()
        .split("\0")
    )
    major, minor, _ = map(int, version.split("."))
    last = minor if major == 0 else 999
    suffixes = tuple(f"-{v:03}.md" for v in range(28, last + 1))
    for name in filter(None, tracked):
        p = ROOT / name
        if name.startswith("docs/") and not (
            name.endswith(suffixes) or name in ("docs/acceptance-v1.md", "docs/development.md")
            or ((major, minor) >= (0, 72) and p.parent == ROOT / "docs" and p.suffix in (".md", ".svg"))
        ):
            continue
        if name.startswith("examples/") and not (
            name.startswith(("examples/acceptance/", "examples/repair28/", "examples/adc_data/"))
            or ((major, minor) >= (0, 72) and p.parent in (ROOT / "examples/composition", ROOT / "examples/composition/layout")
                and p.suffix == ".json")
            or (p.parent == ROOT / "examples" and p.suffix in (".board", ".circuit"))
        ):
            continue
        assert not p.is_symlink() and p.resolve().is_relative_to(ROOT)
        assert p.name == "LICENSE" or p.suffix in (
            ".md",
            ".json",
            ".txt",
            ".circuit",
            ".sqlite",
            ".sha256",
            ".a3lib",
            ".svg",
            ".board",
        ), name
        data[name] = p.read_bytes()
    if major == 0:
        assert f"docs/validation-{minor:03}.md" in data
    dest = ROOT / "dist" / f"AI-EDA-v{version}-windows-x64.zip"
    dest.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as td:
        tmp = Path(td)
        z = tmp / dest.name
        archive(z, data)
        archive(tmp / "again.zip", data)
        assert z.read_bytes() == (tmp / "again.zip").read_bytes()
        with ZipFile(z) as bundle:
            assert bundle.testzip() is None and sorted(data) == sorted(
                bundle.namelist()
            )
            assert all(bundle.read(n) == b for n, b in data.items())
            bundle.extractall(tmp / "iso")
        smoke(tmp / "iso", version)
        if dest.exists():
            assert dest.read_bytes() == z.read_bytes(), (
                "refuse to overwrite another build"
            )
        else:
            z.replace(dest)
        print(
            dest.name,
            sha(dest.read_bytes()),
            dest.stat().st_size,
            "PE",
            sha(binary),
            len(data),
        )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("requires assertions")
    package()
