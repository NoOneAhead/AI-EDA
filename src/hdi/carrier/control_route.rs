//! Keep unaffected copper during a change of passive header topology.
//! Pruning is deliberately restricted to isolated surface branches feeding
//! a buried plane. Shared vias and probes cause rejection of this option.
use super::*;

#[derive(Clone, Copy, Eq, PartialEq)]
enum Island {
    Terminal,
    Retired,
    Test,
    Line(usize),
    Barrel(usize),
}

struct Piece(Island, Vec<(usize, Shape)>);

fn touch(u: &Piece, v: &Piece) -> bool {
    u.1.iter()
        .any(|(l, a)| v.1.iter().any(|(m, b)| l == m && a.touches(*b)))
}

// The positive lands conservatively include their bores. Do not use an
// electrical plane edge here: it is exactly the separator being retained.
fn detach(old: &Board, r: &Run, retired: &Set<String>) -> Res<(Run, Value)> {
    let k = &r.net;
    let plane = old.plane(k).ok_or("non-plane retirement")?;
    require(
        !retired.is_empty()
            && plane > 1
            && plane < old.n()
            && !old.d.locked.contains(k)
            && r.width_um.keys().all(|&i| i < r.lines.len()),
        "branch scope",
    )?;
    let mut parts = vec![];
    for &i in &old.nets[k] {
        let p = &old.pins[i];
        require(
            p.l == 1 && p.land.as_ref().is_some_and(|l| l.pth_um.is_none()),
            "branch needs surface pads",
        )?;
        let tag = if retired.contains(&p.id) {
            Island::Retired
        } else {
            Island::Terminal
        };
        parts.push(Piece(tag, vec![(p.l, p.shape())]));
    }
    if let Some((p, l)) = r.probe {
        parts.push(Piece(Island::Test, vec![(l, Shape::circle(p, 500))]));
    }
    for (i, &(a, z, l)) in r.lines.iter().enumerate() {
        require(l == 1 || l == old.n(), "buried branch")?;
        parts.push(Piece(
            Island::Line(i),
            vec![(l, Shape::stroke(a, z, old.trace_width(r, i)))],
        ));
    }
    for (i, v) in r.vias.iter().enumerate() {
        require(
            v.first == 1 && v.last == old.n() && v.nfp.is_empty(),
            "unsupported hole span",
        )?;
        parts.push(Piece(
            Island::Barrel(i),
            vec![
                (1, Shape::circle(v.at, v.pad(1))),
                (old.n(), Shape::circle(v.at, v.pad(old.n()))),
            ],
        ));
    }
    require(parts.len() <= 2048, "branch contact budget")?;
    let mut seen = Set::new();
    let mut holes = Set::new();
    let mut cuts = Set::new();
    let mut removed = 0;
    for (i, anchor) in parts.iter().enumerate() {
        if anchor.0 != Island::Retired || !seen.insert(i) {
            continue;
        }
        let mut pending = vec![i];
        let before = (cuts.len(), holes.len());
        while let Some(idx) = pending.pop() {
            match parts[idx].0 {
                Island::Terminal | Island::Test => return Err("shared copper or test point".into()),
                Island::Line(n) => {
                    cuts.insert(n);
                }
                Island::Barrel(n) => {
                    holes.insert(n);
                }
                Island::Retired => removed += 1,
            }
            for (j, item) in parts.iter().enumerate() {
                if !seen.contains(&j) && touch(&parts[idx], item) {
                    seen.insert(j);
                    pending.push(j);
                }
            }
        }
        require(
            cuts.len() > before.0 && holes.len() > before.1,
            "unproven plane attachment",
        )?;
    }
    require(
        removed == retired.len() && holes.len() < r.vias.len(),
        "retirement coverage",
    )?;
    let mut out = Run {
        net: k.clone(),
        probe: r.probe,
        ..Default::default()
    };
    for (i, &line) in r.lines.iter().enumerate() {
        if cuts.contains(&i) {
            continue;
        }
        let next = out.lines.len();
        if let Some(&w) = r.width_um.get(&i) {
            out.width_um.insert(next, w);
        }
        out.lines.push(line);
        require(
            old.trace_width(r, i) == old.trace_width(&out, next),
            "width remap",
        )?;
    }
    out.vias = r
        .vias
        .iter()
        .enumerate()
        .filter(|(i, _)| !holes.contains(i))
        .map(|(_, v)| v.clone())
        .collect();
    let report = json!({"net":k,"retired":retired,"removed_um":r.length()-out.length(),"lines":cuts,"vias":holes});
    Ok((out, report))
}

fn ends(b: &Board, net: &str) -> Set<String> {
    b.nets
        .get(net)
        .into_iter()
        .flatten()
        .map(|&i| b.pins[i].id.clone())
        .collect()
}

fn plan(old: &Board, b: &Board, runs: &[Run]) -> Res<(Vec<Run>, Vec<String>, Value)> {
    require(
        old.d.probes == b.d.probes
            && old.d.locked == b.d.locked
            && old.n() == b.n()
            && old.d.planes == b.d.planes
            && old.d.pairs.is_empty()
            && old.d.coupled.is_empty(),
        "unsupported layout delta",
    )?;
    let mut kept = vec![];
    let mut change = vec![];
    let mut removed = vec![];
    let mut untouched = vec![];
    let mut redo = b.nets.keys().cloned().collect::<Set<_>>();
    let mut seen = Set::new();
    for r in runs {
        let k = &r.net;
        require(
            seen.insert(k) && old.nets.contains_key(k),
            "repeated or invalid route",
        )?;
        let from = ends(old, k);
        let to = ends(b, k);
        if from == to {
            kept.push(r.clone());
            untouched.push(k);
            redo.remove(k);
        } else if old.plane(k).is_some() {
            require(
                !to.is_empty() && to.is_subset(&from),
                "plane also gained contacts",
            )?;
            let gone = from.difference(&to).cloned().collect::<Set<_>>();
            let (run, proof) = detach(old, r, &gone)?;
            kept.push(run);
            change.push(proof);
            redo.remove(k);
        } else {
            require(
                !old.d.locked.contains(k)
                    && r.probe.is_none()
                    && !old.d.rules.width_um.contains_key(k),
                "protected contact",
            )?;
            if to.is_empty() {
                removed.push(k);
            }
        }
    }
    require(
        seen.len() == old.nets.len() && !redo.is_empty() && redo.len() <= 8,
        "incomplete net set or regeneration budget",
    )?;
    let proof = json!({"retained":untouched,"pruned":change,"retired":removed,"reroute":redo});
    Ok((kept, redo.into_iter().collect(), proof))
}

pub(super) fn explore(src: &Value, variant: &Value) -> V {
    let lib = crate::hdi::library()?;
    let old = Board::compile(parse(&src["board"])?, &lib)?;
    let b = Board::compile(parse(&variant["board"])?, &lib)?;
    let runs: Vec<Run> = parse(&src["routes"])?;
    require(
        old.key == src["key"] && old.verify(&runs)?.is_empty(),
        "source contacts or key",
    )?;
    fabrication::terminals(&src["schematic"], &old)?;
    fabrication::terminals(&variant["schematic"], &b)?;
    let (kept, dirty, proof) = plan(&old, &b, &runs)?;
    let toggles = dirty
        .iter()
        .filter(|k| b.nets[k.as_str()].len() == 2)
        .collect::<Vec<_>>();
    require(toggles.len() <= 4, "orientation budget")?;
    let mut trials = vec![];
    let mut proposals = vec![];
    let mut witnesses = vec![];
    let mut visited = Set::new();
    for mask in 0..(1usize << toggles.len()) {
        let flip = toggles
            .iter()
            .enumerate()
            .filter(|(i, _)| mask & (1 << i) != 0)
            .map(|(_, k)| *k)
            .collect::<Vec<_>>();
        let q = json!({"board":b.d,"schematic":variant["schematic"],"order":dirty,"reverse":flip,
            "keep":kept,"fixture":src["fixture"],"bypass":src["bypass"]});
        match retain_topology(&q) {
            Ok(reply) if reply["ok"] == true => {
                let access = &reply["access"];
                require(access["contacts"] == src["contacts"], "probe displacement")?;
                let new_runs: Vec<Run> = parse(&access["routes"])?;
                let seams = seams::count(&b, &new_runs)?;
                let vias = new_runs.iter().map(|r| r.vias.len()).sum::<usize>();
                let length = new_runs.iter().map(Run::length).sum::<i64>();
                let digest = hash(&access["routes"].to_string());
                let duplicate = !visited.insert(digest.clone());
                // Keep only the rerouted nets for each orientation. The common
                // copper is reconstructed from the original board and cut set.
                let delta = new_runs
                    .iter()
                    .filter(|run| dirty.contains(&run.net))
                    .collect::<Vec<_>>();
                witnesses.push(
                    json!({"reverse":flip,"counts":reply["search"]["counts"],"routes":delta}),
                );
                trials.push(json!({"reverse":flip,"expanded":reply["search"]["expanded"],"digest":digest,
                    "openings":seams,"length_um":length,"vias":vias,"duplicate":duplicate,"connected":true}));
                if !duplicate {
                    proposals.push(((seams, vias, length, digest), reply));
                }
            }
            Ok(mut r) => {
                r.as_object_mut().unwrap().remove("routes");
                trials.push(
                    json!({"reverse":flip,"connected":false,"expanded":r["expanded"],"failure":r}),
                );
            }
            Err(e) => trials.push(json!({"reverse":flip,"connected":false,"error":e})),
        }
    }
    proposals.sort_by(|x, z| x.0.cmp(&z.0));
    let winner = proposals.into_iter().next();
    Ok(
        json!({"changes":proof,"attempts":trials,"witnesses":witnesses,"source":old.key,"key":b.key,
      "connected":winner.is_some(),"best":winner.map(|(_,r)|r),"qualified":false,"adopted":false,
      "scope":"Geometry candidate only. Recompute device loads, supply, heat, timing and CAM before use."}),
    )
}
fn retain_topology(q: &Value) -> V {
    let lib = crate::hdi::library()?;
    let b = Board::compile(parse(&q["board"])?, &lib)?;
    let map = fabrication::terminals(&q["schematic"], &b)?;
    let keep: Vec<Run> = parse(&q["keep"])?;
    let order: Vec<String> = parse(&q["order"])?;
    let reverse: Set<String> = parse(&q["reverse"])?;
    let mut report = fanout::subset(&b, &keep, &order, &reverse)?;
    if report["ok"] != true {
        return Ok(report);
    }
    let routes: Vec<Run> = parse(&report["routes"])?;
    require(
        keep.iter().all(|r| routes.contains(r)),
        "frozen route changed",
    )?;
    let access = dft::run(
        &json!({"op":"power_access","board":b.d,"routes":routes,
        "nets":b.d.probes,"fixture":q["fixture"],"repair":false,"detail":true}),
        None,
    )?;
    require(
        access["ok"] == true
            && access["key"] == b.key
            && access["routes"] == json!(routes)
            && access["fixture"] == q["fixture"]
            && b.verify(&routes)?.is_empty(),
        "incremental access",
    )?;
    let links = check_links(&b, &routes, &q["bypass"])?;
    let power = route::power_audit(&b, &routes)?;
    require(power["ok"] == true, "power recheck")?;
    report.as_object_mut().unwrap().remove("routes");
    Ok(
        json!({"ok":true,"after":map,"access":access,"links":links,"power":power,
        "search":report,"adopted":false,"qualified":false}),
    )
}

/// Candidate-only repair for a pair of passive controls on a spare contact.
/// A topology and a manufacturing search are not an operating certificate.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    source: Value,
    #[serde(default)]
    detail: bool,
}

pub(in crate::hdi) fn run(q: &Value) -> V {
    let req: Request = parse(q)?;
    require(req.op == "control_header", "control header operation")?;
    evaluate(&req.source, req.detail)
}

// A design with unresolved switch application evidence may have spare
// contacts. Limit exploration to the verified geometry, returning a compact
// alternative ledger outside the immutable source and its receipt.
pub(in crate::hdi) fn automatic(src: &Value) -> Option<Value> {
    let c = &src["supply_audit"]["contacts"];
    if !c["legs"].is_array()
        || c["qualified"] == true
        || !src["header_design"].is_object()
        || !src["headers"]["debug"].is_object()
    {
        return None;
    }
    let summary = match evaluate(src, false) {
        Ok(r) => r,
        Err(reason) => json!({"ok":false,"status":"unsupported","error":reason,"adopted":false,
                           "source_key":src["key"]}),
    };
    Some(summary)
}

fn evaluate(src: &Value, detail: bool) -> V {
    let mut generated = strap::alternatives(src)?;
    let mut solved = 0;
    let mut attempts = 0;
    let mut work = 0;
    let mut unmetered = 0;
    for candidate in generated["candidates"]
        .as_array_mut()
        .ok_or("no candidates")?
    {
        let mut result = match explore(src, candidate) {
            Ok(r) => r,
            Err(why) => json!({"connected":false,"error":why}),
        };
        let mut metrics = Value::Null;
        // Anchor every trial (including losses) in the cold response. Use
        // integral fields and digests so independent readers can canonicalize.
        let evidence = hash(
            &json!({"attempts":result["attempts"],"witnesses":result["witnesses"]}).to_string(),
        );
        if let Some(rows) = result["attempts"].as_array() {
            attempts += rows.len();
            unmetered += rows
                .iter()
                .filter(|r| r["expanded"].as_u64().is_none())
                .count();
            work += rows
                .iter()
                .filter_map(|r| r["expanded"].as_u64())
                .sum::<u64>();
            if result["connected"] == true {
                solved += 1;
                let id = hash(&result["best"]["access"]["routes"].to_string());
                metrics = rows
                    .iter()
                    .find(|r| r["digest"] == id)
                    .ok_or("missing routed candidate")?
                    .clone();
            }
        }
        if result.get("attempts").is_none() {
            unmetered += 1;
        }
        if detail {
            result["attempts_sha256"] = json!(evidence);
            result["selected"] = metrics;
            candidate["routing"] = result;
        } else {
            *candidate = json!({"limited":candidate["limited"],"exposed":candidate["exposed"],
                "reset":candidate["reset"],"drop":candidate["drop"],"key":result["key"],
                "connected":result["connected"],"error":result["error"],"selected":metrics,"attempts_sha256":evidence});
        }
    }
    generated["ok"] = json!(solved > 0);
    generated["qualified"] = json!(false);
    generated["measured"] = json!(false);
    generated["production"] = json!(false);
    generated["search"] = json!({"connected_candidates":solved,"trials":attempts,"reported_expansions":work,"unmetered":unmetered});
    generated["requires"] = json!([
        "external_preset_harness",
        "fresh_load_bounds",
        "clock_and_signals",
        "thermal",
        "assembly",
        "CAM_and_fixture_readback"
    ]);
    Ok(generated)
}
