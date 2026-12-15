//! Immutable physical branches. Never rank a geometric estimate as routed copper.
use crate::{engine::Snapshot, model::*, route, space};
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, BTreeSet},
    rc::Rc,
    time::Instant,
};
fn names(q: &Value, k: &str) -> Res<Vec<String>> {
    let Some(v) = q.get(k) else { return Ok(vec![]) };
    serde_json::from_value(v.clone()).map_err(|_| format!("E_PCB expected list {k}"))
}
fn owner(pin: &str) -> &str {
    pin.split('.').next().unwrap()
}

fn report(d: &Design, q: &Value) -> Res<Value> {
    let b = &d.board;
    let mut m = space::metrics(d);
    let mut info = vec![];
    let mut analog = vec![];
    let mut hpwl = 0i64;
    let filter = names(q, "analog")?;
    for n in &filter {
        if !b.nets.contains_key(n) {
            return Err(format!("E_TARGET {n}"));
        }
    }
    for (n, r) in &d.routes {
        let (mut a, mut z) = (b.size, Pt(0, 0));
        for &i in &b.nets[n] {
            let p = b.pads[i].at;
            a = Pt(a.0.min(p.0), a.1.min(p.1));
            z = Pt(z.0.max(p.0), z.1.max(p.1));
        }
        let span = a.taxicab(z);
        hpwl += i64::from(span);
        let l = r.length();
        if filter.contains(n) || filter.is_empty() && n.split('_').any(|s| s.starts_with("ADC")) {
            analog.push((l, n));
        }
        info.push((l - span, r.vias.len(), n, l));
    }
    info.sort_unstable_by(|a, z| z.cmp(a));
    analog.sort_unstable();
    let worst = analog.last();
    let mut decouple = 0i32;
    for link in &b.electrical.links {
        decouple = decouple.max(
            (b.pad(&link.supply)?.at.d2(b.pad(&link.capacitor)?.at) as f64)
                .sqrt()
                .round() as i32,
        )
    }
    let mut margin = f64::INFINITY;
    let mut bodies = vec![];
    for p in &b.parts {
        let body = crate::footprint::geometry(p).1;
        for &(face, other) in &bodies {
            if overlaps(p.face, face) {
                margin = margin.min(body.clearance(other))
            }
        }
        bodies.push((p.face, body))
    }
    m["body_gap_um"] = json!(margin);
    m["hpwl_um"] = json!(hpwl);
    m["bypass_span_um"] = json!(decouple);
    m["analog_max_um"] = json!(worst.map(|x| x.0));
    m["analog_range_um"] = json!(worst.map(|x| x.0 - analog[0].0));
    m["worst_analog"] = json!(worst.map(|x| x.1));
    m["detour"] = json!(
        info.iter()
            .take(3)
            .map(|(excess, v, n, l)| json!({"net":n,"extra_um":excess,"vias":v,"length_um":l}))
            .collect::<Vec<_>>()
    );
    let mut bins = BTreeMap::<_, i64>::new();
    for (n, r) in &d.routes {
        for &(a, z, l) in &r.lines {
            let Pt(dx, dy) = z.minus(a);
            let k = dx.abs().max(dy.abs()) / b.rules.grid;
            let span = i64::from(b.width_on(n, l) + b.gap_on(n, l));
            for i in 0..k {
                let t = i * b.rules.grid;
                *bins
                    .entry((
                        l,
                        (a.0 + dx.signum() * t) / 5000,
                        (a.1 + dy.signum() * t) / 5000,
                    ))
                    .or_default() += span * i64::from(b.rules.grid)
            }
        }
    }
    if let Some(((l, x, y), used)) = bins.iter().max_by_key(|x| x.1) {
        m["projected_tracks_ppm"] = json!(used / 25);
        m["tile"] = json!([l, x * 5000, y * 5000, 5000]);
    }
    m["segments"] = json!(d.routes.values().map(|r| r.lines.len()).sum::<usize>());
    Ok(m)
}

// Grow a connected group on low fanout hyperedges. Shared supplies do not
// force every IC and every bypass capacitor into a single movable group.
fn expand(b: &Board, q: &Value) -> Res<Vec<String>> {
    let mut group = names(q, "parts")?;
    if let Some(id) = q["seed"].as_str() {
        group.push(id.into());
        let k = q["cluster"].as_u64().unwrap_or(1);
        if !(1..=32).contains(&k) {
            return Err("E_LIMIT cluster".into());
        }
        while group.len() < k as usize {
            let mut weight = BTreeMap::<&str, usize>::new();
            for (n, ids) in &b.nets {
                if ids.len() > 8 || b.through_plane(n).is_some() {
                    continue;
                }
                let hits = ids
                    .iter()
                    .filter(|&&i| group.iter().any(|p| p == owner(&b.pads[i].id)))
                    .count();
                if hits == 0 {
                    continue;
                }
                for &i in ids {
                    let p = owner(&b.pads[i].id);
                    if !group.iter().any(|s| s == p)
                        && matches!(b.poses[p], crate::place::Placement::Auto(..))
                    {
                        *weight.entry(p).or_default() += hits * 1024 / ids.len()
                    }
                }
            }
            let Some((&next, _)) = weight.iter().max_by_key(|v| *v.1) else {
                break;
            };
            group.push(next.into())
        }
    }
    if group.is_empty() || group.len() > 128 {
        return Err("E_PCB parts or seed".into());
    }
    Ok(group)
}

fn generate(b: &Board, q: &Value) -> Res<Vec<Value>> {
    let group = expand(b, q)?;
    let parts = group
        .iter()
        .map(|id| {
            b.parts
                .iter()
                .find(|p| p.id == *id)
                .ok_or_else(|| format!("E_TARGET {id}"))
        })
        .collect::<Res<Vec<_>>>()?;
    let g = b.rules.grid;
    let steps = q["steps"].as_i64().unwrap_or(4);
    if !(1..=64).contains(&steps) {
        return Err("E_LIMIT steps".into());
    }
    let mut shifts = BTreeSet::new();
    for k in [steps as i32, 1] {
        for (x, y) in [(-1, 0), (1, 0), (0, -1), (0, 1)] {
            shifts.insert((x * g * k, y * g * k, 0));
        }
    }
    if q["rotate"] == true {
        for a in [90, 180, 270] {
            shifts.insert((0, 0, a));
        }
    }
    let o = parts[0].center;
    let mut candidates = vec![];
    for (x, y, r) in shifts {
        let mut poses = BTreeMap::new();
        let mut edits = vec![];
        for &p in &parts {
            let d = p.center.minus(o).rotate(r);
            let at = o.plus(d).plus(Pt(x, y));
            poses.insert(p.id.as_str(), at.minus(p.center));
            edits.push(json!({"id":p.id,"at_um":[at.0,at.1],"rot":(p.rot+r)%360}))
        }
        let mut wire = 0i64;
        for (n, ids) in &b.nets {
            if b.through_plane(n).is_some() {
                continue;
            }
            let (mut lo, mut hi) = (b.size, Pt(0, 0));
            for &i in ids {
                let pin = &b.pads[i];
                let at = if poses.contains_key(owner(&pin.id)) {
                    o.plus(pin.at.minus(o).rotate(r)).plus(Pt(x, y))
                } else {
                    pin.at
                };
                lo = Pt(lo.0.min(at.0), lo.1.min(at.1));
                hi = Pt(hi.0.max(at.0), hi.1.max(at.1));
            }
            wire += i64::from(lo.taxicab(hi))
                * (1 + i64::from(b.stack.paths.get(n).map_or(0, |p| p.priority)));
        }
        candidates.push((wire, json!({"edits":edits})))
    }
    candidates.sort_by_key(|p| p.0);
    Ok(candidates.into_iter().map(|v| v.1).collect())
}

fn branch(old: &Snapshot, x: &Value) -> Res<Snapshot> {
    if x.as_object().is_none_or(|m| m.len() != 1) {
        return Err("E_PCB one change per branch".into());
    }
    if let Some(edits) = x.get("edits") {
        return old.edit(edits);
    }

    if let Some(disks) = x.get("avoid") {
        let mut b = old.d.board.clone();
        if !b.partitions.is_object() {
            return Err("E_PARTITION no reusable child".into());
        }
        let more = disks
            .as_array()
            .filter(|v| !v.is_empty())
            .ok_or("E_PARTITION avoidance disks")?;
        let mut prior = b.partitions["avoid"]
            .as_array()
            .cloned()
            .unwrap_or_default();
        prior.extend_from_slice(more);
        b.partitions["avoid"] = json!(prior);
        let (base, _) = old
            .code
            .rsplit_once("\npartition ")
            .ok_or("E_PARTITION source")?;
        if old
            .code
            .lines()
            .last()
            .is_none_or(|s| !s.starts_with("partition "))
        {
            return Err("E_PARTITION final declaration required".into());
        }
        let code = format!("{base}\npartition {}\n", b.partitions);
        let mut d = route::solve(b, None)?;
        d.reused = d
            .routes
            .iter()
            .filter(|(n, r)| old.d.routes[*n] == **r)
            .count();
        d.work.mode = "local";
        return Ok(Snapshot { d, code });
    }
    let nets = names(x, "reroute")?;
    if nets.is_empty() {
        return Err("E_PCB edits or reroute".into());
    }
    let b = &old.d.board;
    let mut kept = old.d.routes.clone();
    for n in nets {
        if !b.nets.contains_key(&n) {
            return Err(format!("E_TARGET {n}"));
        }
        kept.remove(&n);
        for t in b.constraints.related(&n) {
            kept.remove(t);
        }
    }
    let mut d = route::seeded(b.clone(), None, &mut Value::Null, kept)?;
    d.work.mode = "local";
    d.reused = d
        .routes
        .iter()
        .filter(|(n, r)| old.d.routes[*n] == **r)
        .count();
    Ok(Snapshot {
        d,
        code: old.code.clone(),
    })
}

pub(crate) fn evaluate(s: &Rc<Snapshot>, q: &Value) -> Res<Value> {
    let mut m = report(&s.d, q)?;
    crate::fab::audit(&s.d)?;
    let mut cfg = q
        .get("manufacture")
        .cloned()
        .unwrap_or(json!({"profile":"economy"}));
    if !cfg.is_object() {
        return Err("E_PCB manufacture".into());
    }
    cfg["op"] = json!("manufacturing_check");
    let check = crate::mfg::request(s, &cfg, None, &mut crate::mfg::Cache::default())?;
    m["manufacture"] = check["status"].clone();
    if !matches!(check["status"].as_str(), Some("review_required" | "pass")) {
        return Err(format!("E_MANUFACTURING {}", check["status"]));
    }
    let mut cache = crate::physics::Cache::default();
    if let Some(cases) = q.get("physics") {
        let mut traces = vec![];
        for (i, c) in cases
            .as_array()
            .filter(|v| v.len() <= 12)
            .ok_or("E_LIMIT physics")?
            .iter()
            .enumerate()
        {
            let r = cache.request(Some(s), c)?;
            if !matches!(r["status"].as_str(), Some("pass" | "computed")) {
                return Err(format!("E_PHYSICS case={i} {}", r["status"]));
            }
            for (k, v) in r["metrics"].as_object().ok_or("E_PCB expected metrics")? {
                if v.is_number() {
                    m[format!("{i}.{k}")] = v.clone()
                }
            }
            traces.push(
                json!({"op":r["op"],"level":r["level"],"trace":r["trace"],"status":r["status"]}),
            );
        }
        m["analysis"] = json!(traces)
    }
    m["copper"] = json!(crate::fab::hash(&crate::fab::routes(&s.d)));
    Ok(m)
}

pub(crate) fn run(old: &Rc<Snapshot>, q: &Value) -> Res<(Value, Option<Rc<Snapshot>>)> {
    let op = q["op"].as_str().unwrap_or("summary");
    let b = &old.d.board;
    match op {
        "summary" => return Ok((report(&old.d, q)?, None)),
        "feedback" => return crate::place::feedback::run(old, q),
        "region" | "impact" | "near" | "distance" | "hotspots" | "via" | "net" => {
            return Ok((space::query(old, q)?, None));
        }
        "power" | "return_path" | "impedance" | "pair" | "coupling" | "signal" | "pdn"
        | "thermal" | "coupled" | "fem" | "converge" | "path" | "emc" | "electrothermal" => {
            return Ok((
                crate::physics::Cache::default().request(Some(old), q)?,
                None,
            ));
        }
        "compare" | "optimize" => {}
        _ => return Err("E_PCB unsupported op".into()),
    }
    let changes = if op == "optimize" {
        generate(b, q)?
    } else {
        q["candidates"]
            .as_array()
            .filter(|v| !v.is_empty() && v.len() <= 24)
            .ok_or("E_LIMIT 1..24 candidates")?
            .clone()
    };
    let fixed = names(q, "lock")?;
    let frozen = names(q, "preserve")?;
    let reference = evaluate(old, q)?;
    let axes = if q.get("objectives").is_some() {
        names(q, "objectives")?
    } else {
        vec![
            "length_um".into(),
            "vias".into(),
            "interruptions".into(),
            "penalty_um".into(),
        ]
    };
    if axes.is_empty() || axes.iter().any(|k| !reference[k].is_number()) {
        return Err("E_PCB objectives require numeric measurements".into());
    }
    let mut rows = vec![json!({"id":0,"metrics":reference})];
    let mut fails = vec![];
    let mut winner = 0;
    let mut pick = None;
    let less = |m: &Value, n: &Value| {
        axes.iter()
            .map(|k| m[k].as_f64().unwrap().total_cmp(&n[k].as_f64().unwrap()))
            .find(|v| !v.is_eq())
            .is_some_and(|v| v.is_lt())
    };
    for (i, x) in changes.iter().enumerate() {
        let start = Instant::now();
        let attempt = || -> Res<_> {
            if x.get("source").is_some() {
                return Err("E_PCB use eval for changes to design intent".into());
            }
            let trial = Rc::new(branch(old, x)?);
            let t = &trial.d.board;
            if b.nets != t.nets
                || b.stack != t.stack
                || b.rules != t.rules
                || b.constraints != t.constraints
                || b.mech != t.mech
                || b.electrical != t.electrical
                || b.parts
                    .iter()
                    .zip(&t.parts)
                    .any(|(a, z)| a.value != z.value || a.id != z.id)
            {
                return Err("E_PCB changed design intent".into());
            }
            for id in &fixed {
                if !b.parts.iter().any(|p| p.id == *id && t.parts.contains(p)) {
                    return Err(format!("E_LOCK {id}"));
                }
            }
            for n in &frozen {
                if old
                    .d
                    .routes
                    .get(n)
                    .is_none_or(|r| trial.d.routes.get(n) != Some(r))
                {
                    return Err(format!("E_PRESERVE {n}"));
                }
            }
            let metrics = evaluate(&trial, q)?;
            if axes.iter().any(|k| !metrics[k].is_number()) {
                return Err("E_PCB missing objective".into());
            }
            Ok((trial, metrics))
        };
        let id = i + 1;
        match attempt() {
            Err(e) => {
                fails.push(json!({"id":id,"change":x,"error":e,"us":start.elapsed().as_micros()}))
            }
            Ok((trial, m)) => {
                let diff = trial.diff(old);
                let item = json!({"id":id,"change":x,"metrics":m,"delta":diff,"cost":trial.cost(),"us":start.elapsed().as_micros()});
                if less(&m, &rows[winner]["metrics"]) {
                    winner = rows.len();
                    pick = Some(trial)
                }
                rows.push(item);
            }
        }
    }
    let front = rows
        .iter()
        .filter(|a| {
            !rows.iter().any(|z| {
                axes.iter()
                    .all(|k| z["metrics"][k].as_f64() <= a["metrics"][k].as_f64())
                    && less(&z["metrics"], &a["metrics"])
            })
        })
        .map(|x| &x["id"])
        .collect::<Vec<_>>();
    let mut r = json!({"status":"review_required","preview":true,"selected":rows[winner]["id"],"front":front,"objectives_min":axes,"valid":rows.len()-1,"failed":fails.len(),"delta":rows[winner]["delta"],"change":rows[winner]["change"],"audit":"DRC ERC CAM manufacturing and requested physics","measured":false});
    for k in &axes {
        r["before_after"][k] = json!([reference[k], rows[winner]["metrics"][k]])
    }
    if q["detail"] == true {
        r["rows"] = json!(rows);
        r["rejected"] = json!(fails);
    } else if let Some(first) = fails.first() {
        r["first_error"] = first["error"].clone()
    }
    Ok((r, pick))
}

#[cfg(test)]
mod tests {
    use super::*;
    fn solve(code: &str) -> Snapshot {
        Snapshot::build(code.into(), None).unwrap()
    }
    #[test]
    fn reserve_escape_before_routing() {
        let src = r#"board edge = rect(24mm,12mm) | layers(2)
rules placement=escape grid=0.2mm width=0.2mm gap=0.2mm
A = part("TP") | at(2mm,6mm)
B = part("TP") | auto(6mm,2mm,22mm,10mm)
keepout route 6mm,5mm,11mm,7mm
net LINK = [A.1,B.1]
"#;
        let s = solve(src);
        let b = &s.d.board;
        let pad = b.pad("B.1").unwrap();
        assert!(
            !b.constraints.keep[0]
                .1
                .too_close(pad.shape(), b.rules.width + b.rules.gap)
        );
        assert_eq!(b.pad("A.1").unwrap().at, Pt(2000, 6000));
        assert_eq!(pad.at, solve(src).d.board.pad("B.1").unwrap().at);
        crate::fab::audit(&s.d).unwrap();
    }
    #[test]
    fn synchronous_transition() {
        let src = include_str!("../examples/pcb18/pair.board");
        let s = solve(src);
        for n in ["P", "N"] {
            assert_eq!(s.d.routes[n].vias.len(), 2)
        }
        crate::fab::audit(&s.d).unwrap();
        assert!(Snapshot::build(src.replace("max_vias=2", "max_vias=1"), None).is_err());
    }
    #[test]
    fn legal_increment_preserves_and_rechecks() {
        let src = include_str!("../output/v0.17.0/4ch/system.board");
        let s = solve(src);
        for e in [
            json!({"id":"R5","at_um":[85000,61000]}),
            json!({"id":"R5","at_um":[84750,60750]}),
            json!({"id":"J1","at_um":[75750,13750]}),
            json!({"id":"D2","at_um":[88125,61250]}),
        ] {
            let a = s.edit(&json!([e])).unwrap();
            assert!(a.d.reused >= 40);
            assert_eq!(a.d.work.attempts, 1);
            let mut bad = a.d;
            bad.routes.get_mut("VCC").unwrap().lines.clear();
            assert!(crate::fab::audit(&bad).is_err());
        }
    }
    #[test]
    fn local_pareto_never_changes_base() {
        let old = Rc::new(solve(include_str!("../output/v0.17.0/4ch/system.board")));
        let q = json!({"op":"compare","lock":["R5"],"candidates":[{"edits":[{"id":"R5","at_um":[85000,61000]}]},{"reroute":["LED1"]}],"detail":true});
        let hash = crate::fab::hash(&crate::fab::routes(&old.d));
        let (r, _) = run(&old, &q).unwrap();
        assert_eq!(r["failed"], 1);
        assert_eq!(r["rejected"][0]["error"], "E_LOCK R5");
        assert_eq!(hash, crate::fab::hash(&crate::fab::routes(&old.d)));
    }
    #[test]
    fn covered_section_and_inverse() {
        let mut cache = crate::physics::Cache::default();
        let mut q =
            json!({"op":"impedance","er":4.2,"width_um":200,"height_um":110,"copper_um":18});
        let a = cache.request(None, &q).unwrap();
        q["cover_um"] = json!(30);
        assert!(cache.request(None, &q).is_err());
        q["cover_er"] = json!(3.8);
        let b = cache.request(None, &q).unwrap();
        assert_eq!(b["hit"], false);
        assert!(b["metrics"]["z_ohm"].as_f64() < a["metrics"]["z_ohm"].as_f64());
        assert_eq!(cache.request(None, &q).unwrap()["hit"], true);
        q["target_ohm"] = json!(50);
        q["widths_um"] = json!([170, 190, 210]);
        assert_eq!(
            cache.request(None, &q).unwrap()["selection"]["forward_verified"],
            true
        )
    }
    #[test]
    fn activation_of_unrouted_body_does_not_escape_full_drc() {
        let s = solve(include_str!("../examples/analog.board"));
        assert!(s.edit(&json!([{"id":"J1","at_um":[28000,13000]}])).is_err());
        crate::fab::audit(&s.d).unwrap()
    }
}
