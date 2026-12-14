//! Candidate design changes are isolated. Only validated revisions may be used as a baseline.
use super::*;
fn diff(a: &mut Scene, b: &mut Scene, q: &Value) -> Res<Value> {
    let mut changes = vec![];
    let mut dirty = Names::new();
    let ids: Names = a.ids.keys().chain(b.ids.keys()).cloned().collect();
    for id in ids {
        let old = a.get(&id).ok();
        let new = b.get(&id).ok();
        if let (Some(x), Some(y)) = (old, new)
            && x.same(y)
        {
            continue;
        }
        dirty.insert(id.clone());
        let mut kinds = vec![];
        match (old, new) {
            (None, _) => kinds.push("added"),
            (_, None) => kinds.push("removed"),
            (Some(x), Some(y)) => {
                if x.frame.p != y.frame.p {
                    kinds.push("moved")
                }
                if x.frame.x != y.frame.x || x.frame.y != y.frame.y || x.frame.z != y.frame.z {
                    kinds.push("orientation")
                }
                if x.bounds.size().2 != y.bounds.size().2 {
                    kinds.push("height")
                }
                if x.shape.def != y.shape.def {
                    kinds.push("geometry")
                }
                if x.tol != y.tol {
                    kinds.push("tolerance")
                }
                if *x.meta != *y.meta {
                    kinds.push("attributes")
                }
            }
        }
        changes.push(json!({"id":id,"kinds":kinds,"before":old.map(|x|x.bounds.data()),"after":new.map(|x|x.bounds.data())}))
    }
    let (before, _) = a.inspect()?;
    let reusable = a.design["relations"] == b.design["relations"]
        && a.design["clearance"] == b.design["clearance"];
    if reusable {
        b.pairs = a.pairs.clone();
        b.reused = b.nodes.iter().filter(|n| !dirty.contains(&n.id)).count();
        b.evaluate_pairs(Some(&dirty))?;
    }
    let (after, _) = b.inspect()?;
    let added: Vec<_> = after.iter().filter(|x| !before.contains(x)).collect();
    let fixed: Vec<_> = before.iter().filter(|x| !after.contains(x)).collect();
    Ok(
        json!({"base":a.revision,"candidate":b.revision,"changes":page(changes.into_iter(),q),"motion_changed":a.motions!=b.motions,"constraints_changed":a.design["constraints"]!=b.design["constraints"],"relations_changed":a.design["relations"]!=b.design["relations"],"source_changed":a.source!=b.source,"reused":b.reused,"rechecked_pairs":b.compared,"new_issues":added,"resolved":fixed,"scope":"rigid checks only; electrical and copper results not inherited"}),
    )
}
use crate::job::review;
fn load(v: &Value) -> Res<Value> {
    if let Some(p) = v.as_str() {
        parse(&read(Path::new(p))?)
    } else {
        Ok(v.clone())
    }
}
fn authorize(base: &Value, cand: &Value, q: &Value) -> Res<Vec<Value>> {
    let changes = review::assembly_authorize(base, cand, q)?;
    for k in [
        "board",
        "seating",
        "dimensions",
        "packages",
        "clearance",
        "unit",
        "constraints",
        "relations",
        "frozen",
        "identities",
        "models",
        "placement_tolerance",
        "estimated_height",
    ] {
        ensure(base[k] == cand[k], &format!("protected {k}"))?
    }
    ensure(
        q.get("ranges").is_none_or(Value::is_object),
        "expected interval map",
    )?;
    for (key, obj) in obj(&base["objects"]) {
        let y = &cand["objects"][key];
        ensure(y.is_object(), "removed object")?;
        for attr in [
            "role",
            "owner",
            "quality",
            "passive",
            "tolerance",
            "source",
            "parent",
            "envelope",
            "seat",
            "model",
        ] {
            ensure(obj[attr] == y[attr], "object contract changed")?
        }
    }
    for (key, m) in obj(&base["motions"]) {
        ensure(m == &cand["motions"][key], "motion contract changed")?
    }
    for k in ["plug", "fasteners", "insert_board"] {
        ensure(base["case"][k] == cand["case"][k], "case contract changed")?
    }
    ensure(base["probe"] == cand["probe"], "fixture changed")?;
    for (path, r) in obj(&q["ranges"]) {
        let v = num(cand.pointer(path).ok_or("E_3D missing range")?)?;
        ensure(
            v >= num(&r[0])? && v <= num(&r[1])?,
            "outside allowed interval",
        )?
    }
    Ok(changes)
}
fn locked(a: &Scene, b: &Scene) -> Res<()> {
    for id in arr(&a.design["frozen"]) {
        let name = text(id)?;
        let mut count = 0;
        for n in a.nodes.iter().filter(|n| n.matches(name)) {
            ensure(n.same(b.get(&n.id)?), "frozen assembly changed")?;
            count += 1;
        }
        ensure(
            count > 0
                || a.frames
                    .get(name)
                    .is_some_and(|f| b.frames.get(name) == Some(f)),
            "unknown or modified fixed frame",
        )?;
    }
    ensure(a.source == b.source, "source or library changed")
}
fn metrics(scene: &Scene, check: &Value, edits: usize, extra: f64) -> Value {
    let volume = scene.board["case"]["volume_mm3"]
        .as_f64()
        .unwrap_or_else(|| {
            let s = scene.tree.bounds().size();
            s.0 * s.1 * s.2 / 1e9
        });
    json!({"fail":check["counts"]["fail"],"unknown":check["counts"]["unknown"],"issues":check["counts"]["issues"],"volume_mm3":volume,"edits":edits,"cost_delta":extra,"motions":check["counts"]["motions"]})
}
fn isolated(a: &mut Scene, proposal: &Value, q: &Value, price: f64) -> Res<Value> {
    let edits = authorize(&a.design, proposal, q)?;
    let mut candidate = Scene::build(proposal, Some(a))?;
    locked(a, &candidate)?;
    let delta = diff(a, &mut candidate, &json!({"limit":128}))?;
    let report = candidate.check(&json!({"view":"full"}))?;
    let mut cold = Scene::build(proposal, None)?;
    let replay = cold.check(&json!({"view":"full"}))?;
    ensure(
        candidate.revision == cold.revision
            && report["issues"] == replay["issues"]
            && report["motions"] == replay["motions"],
        "cold verification mismatch",
    )?;
    let score = metrics(&candidate, &report, edits.len(), price);
    let accepted = report["status"] == "pass";
    Ok(
        json!({"revision":candidate.revision,"status":report["status"],"accepted":accepted,"metrics":score,"edits":edits,"design":proposal,"delta":delta,"report":report,"cold_match":true,"reuse":"same board only; no electrical change"}),
    )
}
fn repair(a: &mut Scene, q: &Value) -> Res<Value> {
    let axes = arr(&q["variables"]);
    ensure((1..=8).contains(&axes.len()), "bounded variables required")?;
    let mut batch = vec![(vec![], 0.)];
    for axis in axes {
        let k = text(&axis["path"])?;
        let mut values = arr(&axis["values"]).to_vec();
        if let Some(step) = axis.get("step") {
            let step = pos(step)?;
            let mut p = num(&axis["min"])?;
            let end = num(&axis["max"])?;
            while p <= end + EPS && values.len() < 257 {
                values.push(json!(p));
                p += step;
            }
        }
        if axis["infer"] == true {
            let mut level = 0f64;
            if k == "/case/top" || k == "/case/bottom" {
                for n in a.nodes.iter().filter(|n| {
                    !n.passive() && matches!(n.kind(), "component" | "pin" | "head" | "heatsink")
                }) {
                    let extent = if k.ends_with("top") {
                        n.bounds.hi.2
                    } else {
                        -n.bounds.lo.2 - num(&a.board["summary"]["size_um"][2])?
                    };
                    level = level.max(extent + n.tol + number(&a.design, "clearance", 0.)?)
                }
                values.push(json!(level.ceil()))
            } else if let Some(id) = k.strip_prefix("/case/posts/") {
                let h = arr(&a.board["holes"])
                    .iter()
                    .find(|x| x["id"] == id)
                    .ok_or("E_3D missing hole")?;
                values.push(h["from"].clone())
            } else if let Some(id) = k.strip_prefix("/case/openings/") {
                let p = a.get(&format!("part/{id}"))?.frame.p;
                values.push(json!([p.0.round() as i64, p.1.round() as i64]))
            } else if k == "/sequence" {
                let mut todo: Names = obj(&a.motions).map(|(k, _)| k.clone()).collect();
                let mut order = vec![];
                while !todo.is_empty() {
                    let choice = todo
                        .iter()
                        .find(|k| {
                            arr(&a.motions[*k]["after"])
                                .iter()
                                .all(|v| order.contains(v))
                        })
                        .cloned()
                        .ok_or("E_3D dependency cycle")?;
                    todo.remove(&choice);
                    order.push(json!(choice));
                }
                values.push(json!(order))
            } else {
                return Err("E_3D unsupported inference".into());
            }
        }
        ensure(
            !values.is_empty() && batch.len() * values.len() <= 256,
            "search budget 1..256",
        )?;
        let mut next = vec![];
        for (items, price) in batch {
            for (i, v) in values.iter().enumerate() {
                let mut rows = items.clone();
                rows.push(json!({"path":k,"set":v}));
                let cost = axis["cost"].get(i).map(num).transpose()?.unwrap_or(0.);
                next.push((rows, price + cost))
            }
        }
        batch = next
    }
    let mut trials = vec![];
    let mut best = None;
    let mut best_key = None;
    for (edits, cost) in batch {
        let trial =
            review::assembly_patch(&a.design, &json!(edits)).and_then(|v| isolated(a, &v, q, cost));
        match trial {
            Ok(result) => {
                let v = &result["metrics"];
                let key = (
                    if result["accepted"] == true {
                        0
                    } else if result["status"] == "unknown" {
                        1
                    } else {
                        2
                    },
                    v["fail"].as_u64().unwrap_or(0),
                    v["issues"].as_u64().unwrap_or(0),
                    (cost * 1e6).round() as i64,
                    v["edits"].as_u64().unwrap_or(0),
                    v["volume_mm3"].as_f64().unwrap_or(0.) as u64,
                );
                if best_key.is_none_or(|x| key < x) {
                    best_key = Some(key);
                    best = Some(result.clone())
                }
                trials.push(json!({"patch":edits,"status":result["status"],"metrics":v,"cold_match":true,"id":result["revision"],"first":result["report"]["first"]}));
            }
            Err(e) => trials.push(json!({"patch":edits,"status":"rejected","error":e})),
        }
    }
    let mut result = best.unwrap_or(json!({"status":"rejected","accepted":false}));
    result["trials"] = json!(trials);
    result["objective"] = json!([
        "verified",
        "fail",
        "issues",
        "declared cost delta",
        "edits",
        "volume"
    ]);
    Ok(result)
}
fn branch(d: &Value, v: &Value) -> Res<Value> {
    if let Some(p) = v.get("patch") {
        review::assembly_patch(d, p)
    } else {
        load(v)
    }
}
pub fn run(q: &Value) -> Res<Value> {
    if q["op"] == "pcb_eco" {
        return board_change(q, None);
    }
    let design = load(&q["base"])?;
    let mut a = Scene::build(&design, None)?;
    if matches!(string(&q["op"]), "diff" | "compare") {
        let mut b = Scene::build(&load(&q["candidate"])?, Some(&a))?;
        return diff(&mut a, &mut b, q);
    }
    ensure(q["revision"] == a.revision, "expected baseline revision")?;
    for (k, v) in obj(&q["preconditions"]) {
        ensure(design.pointer(k) == Some(v), "stale precondition")?;
    }
    let initial = a.check(&json!({"view":"full"}))?;
    let mut result = match string(&q["op"]) {
        "repair" => repair(&mut a, q)?,
        "eco" => {
            ensure(!string(&q["reason"]).is_empty(), "ECO reason required")?;
            let v = review::assembly_patch(&design, &q["patch"])?;
            isolated(&mut a, &v, q, 0.)?
        }
        "merge" => {
            let left = branch(&design, &q["a"])?;
            let right = branch(&design, &q["b"])?;
            let mut proofs = vec![];
            for side in [&left, &right] {
                let r = isolated(&mut a, side, q, 0.)?;
                proofs.push(json!({"status":r["status"],"revision":r["revision"],"first":r["report"]["first"]}))
            }
            let combined = review::assembly_merge(&design, &left, &right)?;
            let mut r = if !arr(&combined["conflicts"]).is_empty() {
                json!({"accepted":false,"status":"conflict","conflicts":combined["conflicts"]})
            } else {
                isolated(&mut a, &combined["design"], q, 0.)?
            };
            if proofs.iter().any(|p| p["status"] != "pass") {
                r["accepted"] = json!(false);
                r["blocked_branch"] = json!(true)
            }
            r["branches"] = json!(proofs);
            r["provenance"] = combined["changes"].clone();
            r
        }
        _ => return Err("E_3D decision".into()),
    };
    result["base"] = json!(a.revision);
    result["initial"] = initial;
    result["request"] = q.clone();
    if let Some(path) = q.get("out") {
        let dest = Path::new(text(path)?);
        let tmp = review::stage3(dest)?;
        ensure(
            Scene::build(&load(&q["base"])?, None)?.revision == a.revision,
            "base changed",
        )?;
        if result["design"].is_object() {
            fs::write(tmp.join("candidate.json"), result["design"].to_string())
                .map_err(|e| e.to_string())?;
        }
        review::finish3(&tmp, dest, "decision.json", &result)?;
    }
    if q["view"] == "full" {
        return Ok(result);
    }
    Ok(
        json!({"accepted":result["accepted"],"status":result["status"],"base":a.revision,"revision":result["revision"],"out":q["out"],"branches":result["branches"],"conflict":result["conflicts"][0],"first":result["report"]["first"],"trials":arr(&result["trials"]).len(),"metrics":result["metrics"],"cold_match":result["cold_match"]}),
    )
}

// Route PCB edits through the original job pipeline. A geometric proposal alone cannot change a land.
pub(crate) fn board_change(q: &Value, published: Option<&Path>) -> Res<Value> {
    let design = load(&q["base"])?;
    let mut a = Scene::build(&design, None)?;
    ensure(q["revision"] == a.revision, "stale assembly revision")?;
    let job = text(&q["job"])?;
    let cam = text(&design["board"])?;
    let key =
        review::api(&json!({"op":"snapshot","base":{"job":job,"cam":cam}}))?["revision"].clone();
    let dest = Path::new(text(&q["out"])?);
    let orders = proposals(q, &a)?;
    ensure(
        (1..=16).contains(&orders.len()),
        "one to sixteen PCB ECO orders",
    )?;
    let tmp = review::stage3(dest)?;
    let mut trials = vec![];
    let mut best = None;
    for (i, eco) in orders.iter().enumerate() {
        let name = format!("pcb-{i}");
        let req = json!({"op":"eco","base":job,"eco":eco,"out":tmp.join(&name),"view":"full"});
        let trial = pcb_trial(&mut a, &req, published.unwrap_or(dest), &name, q).unwrap_or_else(
            |e| json!({"path":name,"accepted":false,"status":"rejected","error":e}),
        );
        let m = &trial["metrics"];
        if trial["accepted"] == true || trial["status"] == "unknown" {
            let solver = &trial["solver"]["metrics"];
            let rank = (
                trial["accepted"] != true,
                m["issues"].as_u64(),
                (solver["total_usd"].as_f64().unwrap_or(f64::INFINITY) * 1e6) as i64,
                solver["vias"].as_u64().unwrap_or(u64::MAX),
                solver["length_um"].as_u64().unwrap_or(u64::MAX),
                m["edits"].as_u64(),
                i,
            );
            if best.is_none_or(|k| rank < k) {
                best = Some(rank)
            }
        }
        trials.push(trial)
    }
    ensure(
        Scene::build(&load(&q["base"])?, None)?.revision == a.revision
            && review::api(&json!({"op":"snapshot","base":{"job":job,"cam":cam}}))?["revision"]
                == key,
        "base changed",
    )?;
    let selected = best.filter(|k| !k.0).map(|k| k.6);
    let suggested = best.map(|k| k.6);
    let result = json!({"base":a.revision,"job":key,"selected":selected,"review_first":suggested,"accepted":selected.is_some(),"out":published.unwrap_or(dest),"orders":orders,"trials":trials,"scope":"isolated PCB alternatives, electrical hard checks then 3D constraints, unresolved count, total USD, vias, length, scope. review_first may need evidence"});
    review::finish3(&tmp, dest, "decision.json", &result)?;
    if q["view"] == "full" {
        Ok(result)
    } else {
        Ok(
            json!({"accepted":selected.is_some(),"selected":selected,"review_first":suggested,"out":dest,"status":trials.iter().map(|v|&v["status"]).collect::<Vec<_>>()}),
        )
    }
}

// Compile a bounded mechanical search into the same scoped ECO records as manual edits.
// Neither poses nor substitutions expand the caller's allow-list.
fn proposals(q: &Value, a: &Scene) -> Res<Vec<Value>> {
    let Some(spec) = q.get("search") else {
        return Ok(arr(&q["orders"]).to_vec());
    };
    ensure(
        q.get("orders").is_none(),
        "choose explicit orders or one search",
    )?;
    let id = text(&spec["ref"])?;
    ensure(
        id.chars().all(|c| c.is_ascii_alphanumeric() || c == '_'),
        "part reference",
    )?;
    let node = a.get(&format!("part/{id}"))?;
    let template = &spec["order"];
    let prefix = text(&template["id"])?;
    ensure(
        template.get("edits").is_none() && template.get("expected").is_none(),
        "use unmodified ECO template",
    )?;
    let mut proposals = vec![];
    let existing_faces = if arr(&spec["faces"]).is_empty() {
        Value::Null
    } else {
        review::api(&json!({"op":"snapshot","base":q["job"],"view":"document"}))?["board"]["manufacture"]["faces"].clone()
    };
    let mut emit = |path: String, set: Value| -> Res<()> {
        ensure(proposals.len() < 16, "PCB search budget")?;
        let mut r = template.clone();
        r["edits"] = json!([{"path":path,"set":set}]);
        r["expected"][&path] = set;
        r["id"] = json!(format!("{prefix}-{}", proposals.len()));
        proposals.push(r);
        Ok(())
    };
    for step in arr(&spec["offsets"]) {
        let [dx, dy] = [num(&step[0])?, num(&step[1])?];
        ensure(
            dx.fract() == 0. && dy.fract() == 0.,
            "integer um pose offsets",
        )?;
        let x = (node.frame.p.0 + dx) * 0.001;
        let y = (node.frame.p.1 + dy) * 0.001;
        for rot in arr(&spec["rotations"]) {
            let angle = rot.as_i64().ok_or("E_3D rotation")?;
            ensure(matches!(angle, 0 | 90 | 180 | 270), "PCB rotation")?;
            if dx == 0. && dy == 0. && node.meta["rotation"] == angle {
                continue;
            }
            emit(
                format!("/board/pose~1{id}"),
                json!(format!("{x:.3}mm,{y:.3}mm,{angle}")),
            )?;
        }
    }
    for face in arr(&spec["faces"]) {
        ensure(*face == "top" || *face == "bottom", "PCB face")?;
        if existing_faces.is_null() {
            emit("/board/manufacture/faces".into(), json!({(id):face}))?
        } else {
            emit(format!("/board/manufacture/faces/{id}"), face.clone())?
        }
    }
    for other in arr(&spec["lower_profile"]) {
        let mpn = text(other)?;
        let comp = crate::knowledge::query(
            &json!({"op":"compare_parts","mpn":node.meta["mpn"],"other":mpn}),
        )?;
        ensure(
            comp["pins_verified_equal"] == true
                && comp["same_land"] == true
                && comp["class"] == "pin_and_land_match",
            "unproven compatibility",
        )?;
        let lib = parse(&read(
            &crate::catalog::root()?.join("mechanical/packages.a3lib"),
        )?)?;
        let bound = |m: &str| pos(&lib["models"][m]["dimensions"][2][2]);
        ensure(
            bound(mpn)? < bound(text(&node.meta["mpn"])?)?,
            "lower maximum height required",
        )?;
        emit(
            format!("/board/part~1{id}/device"),
            json!(format!("device(\"{mpn}\")")),
        )?;
    }
    Ok(proposals)
}
fn pcb_trial(a: &mut Scene, req: &Value, dest: &Path, name: &str, q: &Value) -> Res<Value> {
    let r = review::api(req)?;
    let mut trial = json!({"path":name,"accepted":false,"status":"rejected","order":req["eco"]["id"],"solver":r["solver"],"record":r["record"],"conflicts":r["conflicts"],"error":r["error"]});
    if r["accepted"] != true {
        return Ok(trial);
    }
    let mut d = a.design.clone();
    d["board"] = json!(Path::new(text(&req["out"])?).join("cam"));
    let mut b = Scene::build(&d, Some(a))?;
    ensure(
        a.source["mechanical"] == b.source["mechanical"],
        "library changed",
    )?;
    let mut published = d.clone();
    published["board"] = json!(dest.join(name).join("cam"));
    let revision = hash(&json!([published, b.source]));
    b.revision = revision.clone();
    for id in arr(&a.design["frozen"]) {
        let name = text(id)?;
        let mut seen = false;
        for n in a.nodes.iter().filter(|n| n.matches(name)) {
            seen = true;
            ensure(n.same(b.get(&n.id)?), "frozen assembly changed")?
        }
        ensure(
            seen || a
                .frames
                .get(name)
                .is_some_and(|f| b.frames.get(name) == Some(f)),
            "unknown or modified fixed frame",
        )?;
    }
    for n in a.nodes.iter().filter(|n| n.kind() == "component") {
        if let Ok(updated) = b.get(&n.id)
            && updated.meta["mpn"] != n.meta["mpn"]
        {
            let proof = crate::knowledge::query(
                &json!({"op":"compare_parts","mpn":n.meta["mpn"],"other":updated.meta["mpn"]}),
            )?;
            ensure(
                proof["same_land"] == true
                    && proof["pins_verified_equal"] == true
                    && proof["class"] == "pin_and_land_match",
                "part compatibility unproven",
            )?;
            trial["alternatives"][&n.id] = proof
        }
    }
    trial["delta"] = diff(a, &mut b, q)?;
    let report = b.check(&json!({"view":"full"}))?;
    let cold = Scene::build(&d, None)?.check(&json!({"view":"full"}))?;
    ensure(
        report["issues"] == cold["issues"] && report["motions"] == cold["motions"],
        "cold mismatch",
    )?;
    trial["cold_match"] = json!(true);
    trial["revision"] = json!(revision);
    trial["status"] = report["status"].clone();
    trial["accepted"] = json!(report["status"] == "pass");
    trial["metrics"] = metrics(&b, &report, arr(&r["actual_diff"]).len(), 0.);
    trial["design"] = published;
    trial["mechanical"] = report;
    Ok(trial)
}
