//! Read-only bounded queries over a verified snapshot. Trial edits share the
//! same commit gates as eval and are never installed by an inspection.
use crate::{engine::Snapshot, model::*, place::Placement};
use serde_json::{Value, json};
use std::collections::BTreeSet;
fn string<'a>(q: &'a Value, key: &str) -> Res<&'a str> {
    q[key]
        .as_str()
        .ok_or_else(|| format!("E_QUERY expected {key}"))
}
fn bounded(q: &Value, key: &str, default: usize, max: usize) -> Res<usize> {
    q.get(key).map_or(Ok(default), |v| {
        v.as_u64()
            .filter(|n| *n > 0 && *n <= max as u64)
            .map(|n| n as usize)
            .ok_or_else(|| format!("E_QUERY {key} 1..{max}"))
    })
}
fn coords(q: &Value, n: usize) -> Res<Vec<i32>> {
    q.as_array()
        .filter(|a| a.len() == n)
        .ok_or("E_QUERY coordinate array")?
        .iter()
        .map(|x| {
            x.as_i64()
                .filter(|n| (0..=200000).contains(n))
                .map(|v| v as i32)
                .ok_or("E_QUERY integer micrometres".into())
        })
        .collect()
}
fn geometry(d: &Design) -> Vec<(&str, Shape, Layer)> {
    let b = &d.board;
    let mut shapes = vec![];
    for p in &b.pads {
        shapes.push((p.net.as_str(), p.shape(), p.layers()))
    }
    for (n, r) in &d.routes {
        shapes.extend(r.copper(b, n).map(|(s, l)| (n.as_str(), s, l)))
    }
    for region in &d.regions {
        shapes.extend(
            region
                .rects
                .iter()
                .map(|s| (region.spec.net.as_str(), *s, region.spec.layer)),
        )
    }
    if let Some((n, l)) = &b.pour {
        shapes.extend(
            d.fill
                .iter()
                .map(|&(a, z)| (n.as_str(), Shape::stroke(a, z, b.rules.width), *l)),
        )
    }
    shapes
}
fn space(d: &Design, q: &Value, op: &str) -> Res<Value> {
    let b = &d.board;
    let l = bounded(q, "layer", 1, b.stack.count())?;
    let net = string(q, "net")?;
    let r = d.routes.get(net).ok_or("E_TARGET unknown net")?;
    if op == "net" {
        let layers = r
            .lines
            .iter()
            .map(|p| p.2)
            .chain(
                d.regions
                    .iter()
                    .filter(|v| v.spec.net == net)
                    .map(|v| v.spec.layer),
            )
            .chain(b.pour.iter().filter(|(n, _)| n == net).map(|(_, l)| *l))
            .collect::<BTreeSet<_>>();
        return Ok(
            json!({"net":net,"layers":layers,"plated_layers":if !r.vias.is_empty()||b.nets[net].iter().any(|&i|b.pads[i].drill!=0){Some([1,b.stack.count()])}else{None},"vias":r.vias.len(),"length_um":r.length(),"return":crate::quality::references(b,&d.routes,&d.regions)?["nets"][net]}),
        );
    }
    let objects = geometry(d);
    if op == "distance" {
        let other = string(q, "other")?;
        if other == net || !b.nets.contains_key(other) {
            return Err("E_TARGET expected another network".into());
        }
        let mut closest = 300001;
        let mut level = None;
        for &(_, s, k) in objects.iter().filter(|v| v.0 == net) {
            for &(_, t, m) in objects.iter().filter(|v| v.0 == other && overlaps(v.2, k)) {
                if !s.too_close(t, closest) {
                    continue;
                }
                let mut low = 0;
                while closest - low > 1 {
                    let mid = (low + closest) / 2;
                    if s.too_close(t, mid) {
                        closest = mid
                    } else {
                        low = mid
                    }
                }
                level = Some(k.max(m).max(1));
            }
        }
        return Ok(
            json!({"net":net,"other":other,"layer":level,"minimum_floor_um":level.map(|_|closest-1)}),
        );
    }
    if op == "via" {
        let v = coords(&q["at_um"], 2)?;
        let at = Pt(v[0], v[1]);
        let shape = Shape::circle(at, b.rules.via);
        let mut blockers = BTreeSet::new();
        if !shape.inside(b.size, b.rules.edge) {
            blockers.insert("edge");
        }
        if b.constraints.blocked(shape, false) {
            blockers.insert("keepout");
        }
        if at.snap(b.rules.grid) != at {
            blockers.insert("grid");
        }
        if !b.rules.vias
            || b.constraints.top.contains(net)
            || b.stack
                .paths
                .get(net)
                .and_then(|p| p.max_vias)
                .is_some_and(|v| r.vias.len() >= v)
        {
            blockers.insert("via_rule");
        }
        for p in &b.pads {
            if shape.too_close(p.shape(), b.gap_on(net, ALL).max(b.gap_on(&p.net, ALL))) {
                blockers.insert(&p.id);
            }
        }
        for (n, s, k) in objects {
            if (n != net || k == ALL) && shape.too_close(s, b.gap_on(net, k).max(b.gap_on(n, k))) {
                blockers.insert(n);
            }
        }
        return Ok(
            json!({"clear":blockers.is_empty(),"blockers":blockers,"scope":"existing copper, requires connection and recheck after repour"}),
        );
    }
    let area = coords(&q["box_um"], 4)?;
    let (a, z) = (Pt(area[0], area[1]), Pt(area[2], area[3]));
    if a.0 >= z.0 || a.1 >= z.1 || z.0 > b.size.0 || z.1 > b.size.1 {
        return Err("E_QUERY invalid region".into());
    }
    let pitch = bounded(q, "pitch_um", b.rules.grid as usize, 10000)? as i32;
    let cells = (1 + (z.0 - a.0) / pitch) as i64 * i64::from(1 + (z.1 - a.1) / pitch);
    if cells > 50000 {
        return Err("E_QUERY increase pitch_um or reduce box".into());
    }
    let prism = Shape {
        lo: a,
        hi: z,
        ..Shape::circle(a, 0)
    };
    let mut neighbors = BTreeSet::new();
    let width = b.width_on(net, l);
    let candidates = objects
        .into_iter()
        .filter(|&(n, s, k)| {
            if n == net || !overlaps(k, l) {
                return false;
            }
            if s.touches(prism) {
                neighbors.insert(n);
            }
            s.too_close(prism, width / 2 + b.gap_on(net, l).max(b.gap_on(n, l)))
        })
        .map(|(n, s, _)| (s, b.gap_on(net, l).max(b.gap_on(n, l))))
        .collect::<Vec<_>>();
    let mut free = 0;
    let mut best = (0, Pt(0, 0), Pt(0, 0));
    let allowed = b.allowed(net, l);
    let clear = |s: Shape| {
        allowed
            && s.inside(b.size, b.rules.edge)
            && !b.constraints.blocked(s, false)
            && !candidates
                .iter()
                .any(|&(other, gap)| s.too_close(other, gap))
    };
    for y in (a.1..=z.1).step_by(pitch as usize) {
        let mut start = None;
        for x in (a.0..=z.0).step_by(pitch as usize) {
            let at = Pt(x, y);
            if clear(Shape::circle(at, width)) {
                free += 1;
                if start.is_some() && !clear(Shape::stroke(Pt(x - pitch, y), at, width)) {
                    start = None
                }
                let from = *start.get_or_insert(at);
                if x - from.0 > best.0 {
                    best = (x - from.0, from, at)
                }
            } else {
                start = None
            }
        }
    }
    Ok(
        json!({"layer":l,"net":net,"samples":cells,"free":free,"free_ratio":free as f64/cells as f64,"pitch_um":pitch,"obstacles":neighbors,"longest_horizontal_um":[best.1.0,best.1.1,best.2.0,best.2.1],"scope":"sampled legal trace centers, exact horizontal edges, fixed copper"}),
    )
}
pub fn metrics(d: &Design) -> Value {
    let b = &d.board;
    let (soft, items) = b.constraints.evaluate(&d.routes).unwrap();
    let skew = items
        .iter()
        .filter(|i| i["kind"] == "diff")
        .map(|i| i["measured_um"].as_i64().unwrap())
        .max()
        .unwrap_or(0);
    let critical = d
        .routes
        .iter()
        .filter(|(n, _)| {
            b.constraints.top.contains(*n) || b.stack.paths.get(*n).is_some_and(|p| p.priority != 0)
        })
        .map(|(_, r)| r.length())
        .sum::<i32>();
    let congestion = crate::constraints::congestion(d);
    let peak = congestion["hotspots"][0]["nets"]
        .as_array()
        .map_or(0, Vec::len);
    let cuts = crate::quality::references(b, &d.routes, &d.regions).unwrap()["interrupted"].clone();
    json!({"vias":d.routes.values().map(|r|r.vias.len()).sum::<usize>(),"length_um":d.routes.values().map(Route::length).sum::<i32>(),"penalty_um":soft,"max_tile_nets":peak,"critical_um":critical,"diff_um":skew,"interruptions":cuts,"nodes":d.work.expanded,"ripped":d.work.ripped,"changed_nets":d.routes.len()-d.reused})
}
pub fn front(values: &[Value]) -> Vec<usize> {
    let axes = [
        "vias",
        "length_um",
        "penalty_um",
        "max_tile_nets",
        "critical_um",
        "diff_um",
        "interruptions",
        "nodes",
        "changed_nets",
        "us",
    ];
    values
        .iter()
        .enumerate()
        .filter_map(|(i, a)| {
            (!values.iter().any(|b| {
                axes.iter().all(|&k| b[k].as_i64() <= a[k].as_i64())
                    && axes.iter().any(|&k| b[k].as_i64() < a[k].as_i64())
            }))
            .then_some(i)
        })
        .collect()
}
fn fixes(b: &Board, focus: &BTreeSet<String>, locations: &[Pt], q: &Value) -> Res<Vec<Value>> {
    if let Some(items) = q.get("freeze")
        && !items
            .as_array()
            .is_some_and(|ids| ids.iter().all(|id| b.parts.iter().any(|p| *id == p.id)))
    {
        return Err("E_QUERY freeze requires existing part ids".into());
    }
    let mut parts = b
        .parts
        .iter()
        .filter(|p| {
            matches!(b.poses[&p.id], Placement::Auto(..))
                && !p.kind.starts_with("HDR")
                && !p.pattern.as_ref().is_some_and(|k| k.drilled())
                && !q["freeze"]
                    .as_array()
                    .is_some_and(|x| x.iter().any(|id| *id == p.id))
        })
        .collect::<Vec<_>>();
    parts.sort_by_key(|p| {
        let pins = b
            .pads
            .iter()
            .filter(|pad| pad.id.split_once('.').unwrap().0 == p.id)
            .collect::<Vec<_>>();
        (
            !pins.iter().any(|p| focus.contains(&p.net)),
            locations.iter().map(|v| v.d2(p.center)).min().unwrap_or(0),
            pins.len(),
            p.id.clone(),
        )
    });
    let mut proposals = vec![];
    for (i, p) in parts.iter().enumerate() {
        let Pt(x, y) = p.center;
        let a = b.rules.grid * 4;
        for (dx, dy) in [(a, 0), (-a, 0), (0, a), (0, -a)] {
            proposals.push(json!([{"id":p.id,"at_um":[x+dx,y+dy]}]))
        }
        proposals.push(json!([{"id":p.id,"rot":(p.rot+90)%360}]));
        if let Some(z) = parts[i + 1..].iter().find(|t| t.kind == p.kind) {
            proposals.push(
                json!([{"id":p.id,"at_um":[z.center.0,z.center.1]},{"id":z.id,"at_um":[x,y]}]),
            )
        }
    }
    Ok(proposals)
}
fn objective(m: &Value, k: &str) -> (i64, i64, i64) {
    (
        m[k].as_i64().unwrap_or(0),
        m["penalty_um"].as_i64().unwrap(),
        m["length_um"].as_i64().unwrap() + m["vias"].as_i64().unwrap() * 4000,
    )
}
pub fn query(s: &Snapshot, q: &Value) -> Res<Value> {
    let d = &s.d;
    let b = &d.board;
    let op = string(q, "op")?;
    match op {
        "net" | "via" | "region" | "distance" => space(d, q, op),
        "alternatives" => {
            let part = string(q, "part")?;
            let requested = coords(&q["at_um"], 2)?;
            let target = Pt(requested[0], requested[1]);
            if !b.poses.contains_key(part) {
                return Err("E_TARGET unknown part".into());
            }
            let trials = bounded(q, "trials", 12, 48)?;
            let limit = bounded(q, "limit", 3, 8)?;
            let mut found = vec![];
            let mut failures = vec![];
            let mut options = vec![target.snap(b.rules.grid)];
            for z in [1, 2, 4, 8, 16, 32] {
                let r = b.rules.grid * z;
                for (x, y) in [
                    (r, 0),
                    (-r, 0),
                    (0, r),
                    (0, -r),
                    (r, r),
                    (-r, r),
                    (r, -r),
                    (-r, -r),
                ] {
                    options.push(target.snap(b.rules.grid).plus(Pt(x, y)));
                }
            }
            let original = b
                .parts
                .iter()
                .find(|p| p.id == part)
                .ok_or("E_TARGET unknown part")?
                .center;
            for p in options.into_iter().filter(|p| *p != original).take(trials) {
                let change = json!([{"id":part,"at_um":[p.0,p.1]}]);
                match s.edit(&change){
                    Ok(t)=>found.push(json!({"edits":change,"distance_um":(target.d2(p) as f64).sqrt(),"delta":t.diff(s),"cost":t.cost()})),
                    Err(e)=>failures.push(json!({"at_um":[p.0,p.1],"reason":e}))
                }
                if found.len() >= limit {
                    break;
                }
            }
            Ok(
                json!({"status":if found.is_empty(){"no_candidate"}else{"candidate"},"candidates":found,"failures":failures,"commit":false}),
            )
        }
        "impact" => {
            let t = s.edit(&q["edits"])?;
            Ok(json!({"delta":t.diff(s),"cost":t.cost(),"constraints":t.summary()["constraints"]}))
        }
        "near" => {
            let name = string(q, "part")?;
            let p = b
                .parts
                .iter()
                .find(|p| p.id == name)
                .ok_or("E_TARGET unknown part")?;
            let radius = bounded(q, "radius_um", 3000, 200000)? as i32;
            let body = crate::footprint::geometry(p).1;
            let parts = b
                .parts
                .iter()
                .filter(|a| a.id != name && crate::footprint::geometry(a).1.too_close(body, radius))
                .map(|p| &p.id)
                .collect::<Vec<_>>();
            let nets = geometry(d)
                .into_iter()
                .filter_map(|(n, s, _)| s.too_close(body, radius).then_some(n))
                .collect::<BTreeSet<_>>();
            Ok(json!({"parts":parts,"nets":nets}))
        }
        "compare" => {
            let now = std::time::Instant::now();
            let next = Snapshot::build(string(q, "code")?.into(), None);
            let alt = match next {
                Ok(v) => v.summary(),
                Err(e) => crate::edit::error(&e),
            };
            Ok(
                json!({"current":s.summary(),"alternative":alt,"alternative_us":now.elapsed().as_micros()}),
            )
        }
        "optimize" | "hotspots" => {
            let count = bounded(q, "limit", 3, 5)?;
            let tries = bounded(q, "trials", 6, 64)?;
            let name = q["objective"].as_str().unwrap_or("vias");
            if !matches!(
                name,
                "vias"
                    | "length_um"
                    | "penalty_um"
                    | "max_tile_nets"
                    | "critical_um"
                    | "diff_um"
                    | "interruptions"
                    | "nodes"
                    | "us"
                    | "changed_nets"
            ) {
                return Err("E_QUERY objective".into());
            }
            let mut h = crate::constraints::congestion(d)["hotspots"].take();
            h.as_array_mut().unwrap().truncate(count);
            let focus = h
                .as_array()
                .unwrap()
                .iter()
                .flat_map(|v| v["nets"].as_array().unwrap())
                .map(|v| v.as_str().unwrap().to_string())
                .collect();
            let mut locations = vec![];
            for spot in h.as_array_mut().unwrap() {
                let coord = |i: usize| spot["xy"][i].as_i64().unwrap() as i32 * 5000 + 2500;
                let center = Pt(coord(0), coord(1));
                locations.push(center);
                let tile = Shape::rect(center, Pt(5000, 5000));
                spot["parts"] = json!(
                    b.parts
                        .iter()
                        .filter(|p| crate::footprint::geometry(p).1.touches(tile))
                        .map(|p| &p.id)
                        .collect::<Vec<_>>()
                );
            }
            let options = fixes(b, &focus, &locations, q)?;
            let mut results = vec![];
            let mut failures = vec![];
            for edits in options.into_iter().take(tries) {
                let start = std::time::Instant::now();
                match s.edit(&edits) {
                    Ok(t)
                        if b.parts.iter().any(|p| {
                            !edits.as_array().unwrap().iter().any(|e| e["id"] == p.id)
                                && !t.d.board.parts.contains(p)
                        }) =>
                    {
                        failures.push(json!({"code":"E_UNREQUESTED_MOVE","edits":edits}))
                    }
                    Ok(t) => {
                        let mut m = metrics(&t.d);
                        m["us"] = json!(start.elapsed().as_micros());
                        m["edits"] = edits;
                        results.push(m)
                    }
                    Err(e) => {
                        failures.push(json!({"code":crate::edit::error(&e)["code"],"edits":edits}))
                    }
                }
            }
            let mut current = metrics(d);
            current["us"] = json!(0);
            current["changed_nets"] = json!(0);
            current["nodes"] = json!(0);
            results.sort_by_key(|v| objective(v, name));
            let ids = front(&results);
            let best = results
                .first()
                .filter(|m| objective(m, name) < objective(&current, name))
                .map(|m| m["edits"].clone());
            let pareto = ids
                .iter()
                .map(|&i| results[i]["edits"].clone())
                .collect::<Vec<_>>();
            results.truncate(count);
            Ok(
                json!({"current":current,"objective":name,"hotspots":h,"candidates":results,"pareto":pareto,"better":best,"failures":failures,"commit":false}),
            )
        }
        _ => Err("E_QUERY op=net|via|region|near|distance|impact|compare|optimize|hotspots".into()),
    }
}

// No valid route to reuse on a failed first build. Keep the exact placement
// of every other component pinned so changes can be replayed independently.
pub fn repair(code: &str, q: &Value) -> Res<Value> {
    let board = crate::lang::parse(code)?;
    let original = match crate::route::solve(board.clone(), None) {
        Ok(d) => return Ok(json!({"status":"already_routed","metrics":metrics(&d)})),
        Err(e) => e,
    };
    let focus = original
        .split(|c: char| !c.is_ascii_alphanumeric() && c != '_')
        .filter(|n| board.nets.contains_key(*n))
        .map(str::to_owned)
        .collect::<BTreeSet<_>>();
    let mut failed = vec![];
    let mut passed = vec![];
    let t = std::time::Instant::now();
    let locations = board
        .pads
        .iter()
        .filter(|p| original.split([' ', ',', '=']).any(|s| s == p.id))
        .map(|p| p.at)
        .collect::<Vec<_>>();
    for trial in fixes(&board, &focus, &locations, q)?
        .into_iter()
        .take(bounded(q, "trials", 6, 32)?)
    {
        let mut trial_board = board.clone();
        for item in trial.as_array().unwrap() {
            let part = trial_board
                .parts
                .iter_mut()
                .find(|p| p.id == item["id"])
                .unwrap();
            if let Some(a) = item["at_um"].as_array() {
                part.center = Pt(a[0].as_i64().unwrap() as i32, a[1].as_i64().unwrap() as i32)
            }
            if let Some(r) = item["rot"].as_i64() {
                part.rot = r as i32
            }
        }
        let source = crate::edit::replay(code, &trial_board)?;
        match Snapshot::build(source, None) {
            Ok(s) => {
                let mut m = metrics(&s.d);
                m["edits"] = trial;
                if q["source"] == true {
                    m["code"] = json!(s.code)
                }
                passed.push(m)
            }
            Err(e) => failed.push(json!({"edits":trial,"error":crate::edit::error(&e)})),
        }
    }
    passed.sort_by_key(|m| objective(m, "penalty_um"));
    Ok(
        json!({"status":if passed.is_empty(){"no_candidate"}else{"repaired"},"initial":crate::edit::error(&original),"nets":focus,"candidates":passed,"failures":failed,"us":t.elapsed().as_micros(),"commit":false}),
    )
}
