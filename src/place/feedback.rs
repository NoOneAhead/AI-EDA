//! Branch from routed copper. Trial placement strategies only suggest poses.
//! Every candidate is recompiled and routed with the original design rules.
use super::{Placement, validate_lock};
use crate::{edit, engine::Snapshot, fab, footprint::geometry, lang, model::*, pcb, space};
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, BTreeSet},
    rc::Rc,
};

type Poses = BTreeMap<String, (Pt, i32)>;

struct Policy {
    frozen: BTreeSet<String>,
    preserve: BTreeSet<String>,
    via: u64,
    budget: usize,
}

fn owner(pin: &str) -> &str {
    pin.split('.').next().unwrap()
}

impl Policy {
    fn new(s: &Snapshot, q: &Value) -> Res<Self> {
        for k in q.as_object().ok_or("E_QUERY feedback")?.keys() {
            match k.as_str() {
                "op" | "base" | "budget" | "via_cost_um" | "lock" | "preserve" | "manufacture"
                | "physics" => {}
                "detail" | "source" | "commit" if q[k].is_boolean() => {}
                _ => return Err(format!("E_QUERY feedback {k}")),
            }
        }
        let ids = |k: &str| -> Res<BTreeSet<String>> {
            if let Some(v) = q.get(k) {
                serde_json::from_value(v.clone()).map_err(|_| format!("E_QUERY {k} identifiers"))
            } else {
                Ok(BTreeSet::new())
            }
        };
        let b = &s.d.board;
        let mut frozen = ids("lock")?;
        let preserve = ids("preserve")?;
        for id in &frozen {
            if !b.poses.contains_key(id) {
                return Err(format!("E_TARGET {id}"));
            }
        }
        for n in &preserve {
            let pins = b.nets.get(n).ok_or_else(|| format!("E_TARGET {n}"))?;
            frozen.extend(pins.iter().map(|&i| owner(&b.pads[i].id).to_owned()));
        }
        for line in s.code.trim_start_matches('\u{feff}').lines() {
            if let Some((id, _)) = line
                .trim()
                .strip_prefix("pose ")
                .and_then(|s| s.split_once('='))
            {
                frozen.insert(id.trim().into());
            }
        }
        for (id, v) in &b.poses {
            if matches!(v, Placement::Fixed(_)) {
                frozen.insert(id.clone());
            }
        }
        let limit = |k: &str, a: u64, z: u64, default: u64| -> Res<u64> {
            let Some(v) = q.get(k) else {
                return Ok(default);
            };
            v.as_u64()
                .filter(|n| (a..=z).contains(n))
                .ok_or_else(|| format!("E_LIMIT {k} {a}..{z}"))
        };
        Ok(Self {
            frozen,
            preserve,
            via: limit("via_cost_um", 0, 1_000_000, 2000)?,
            budget: limit("budget", 1, 16, 4)? as usize,
        })
    }

    fn check(&self, original: &Design, trial: &Design) -> Res<()> {
        let a = &original.board;
        let b = &trial.board;
        let checks = |b: &Board| {
            let mut x = b.checks.clone();
            x.sort_unstable();
            x
        };
        if a.rules != b.rules
            || a.size != b.size
            || a.variant != b.variant
            || a.mech != b.mech
            || a.stack != b.stack
            || a.partitions != b.partitions
            || a.pour != b.pour
            || a.constraints != b.constraints
            || a.poses != b.poses
            || checks(a) != checks(b)
            || a.electrical != b.electrical
            || a.nets.len() != b.nets.len()
            || a.parts.len() != b.parts.len()
        {
            return Err("E_PCB changed design intent".into());
        }
        for (n, pins) in &a.nets {
            if b.nets.get(n).is_none_or(|ids| {
                pins.iter()
                    .map(|&i| &a.pads[i].id)
                    .ne(ids.iter().map(|&i| &b.pads[i].id))
            }) {
                return Err(format!("E_PCB terminal membership {n}"));
            }
        }
        let index: BTreeMap<_, _> = b.parts.iter().map(|p| (&p.id, p)).collect();
        for p in &a.parts {
            let z = index.get(&p.id).ok_or("E_PCB part missing")?;
            if p.kind != z.kind
                || p.value != z.value
                || p.face != z.face
                || p.pattern != z.pattern
                || (self.frozen.contains(&p.id) && p != *z)
            {
                return Err(format!("E_LOCK {}", p.id));
            }
        }
        for n in &self.preserve {
            if original.routes.get(n) != trial.routes.get(n)
                || original
                    .regions
                    .iter()
                    .filter(|v| v.spec.net == *n)
                    .ne(trial.regions.iter().filter(|v| v.spec.net == *n))
                || (a.pour.as_ref().is_some_and(|(id, _)| id == n) && original.fill != trial.fill)
            {
                return Err(format!("E_PRESERVE {n}"));
            }
        }
        Ok(())
    }

    fn measure(&self, s: &Rc<Snapshot>, q: &Value) -> Res<Value> {
        let d = &s.d;
        let mut m = if q.get("manufacture").is_some() || q.get("physics").is_some() {
            pcb::evaluate(s, q)?
        } else {
            fab::audit(d)?;
            let mut m = space::metrics(d);
            m["manufacture"] = json!("not_requested");
            m["copper"] = json!(fab::hash(&fab::routes(d)));
            m
        };
        m["erc"] = json!(d.board.electrical.status());
        let score = m["length_um"].as_u64().ok_or("E_PCB length")?
            + self.via * m["vias"].as_u64().ok_or("E_PCB vias")?
            + m["penalty_um"].as_u64().ok_or("E_PCB penalty")?;
        m["score_um"] = json!(score);
        Ok(m)
    }

    fn strategy(&self, s: &Snapshot, graph: bool) -> Res<Poses> {
        let mut code = String::new();
        let mut found = false;
        // This modified strategy has no authority to change the verified branch.
        for line in s.code.trim_start_matches('\u{feff}').lines() {
            if let Some(r) = line.trim().strip_prefix("rules ") {
                let mut fields: Vec<_> = r
                    .split('#')
                    .next()
                    .unwrap()
                    .split_whitespace()
                    .filter(|v| !v.starts_with("placement="))
                    .collect();
                if graph {
                    fields.push("placement=graph");
                }
                if !fields.is_empty() {
                    code.push_str(&format!("rules {}", fields.join(" ")))
                }
                found = true;
            } else {
                code.push_str(line)
            }
            code.push('\n');
        }
        if !found && graph {
            code.push_str("rules placement=graph\n");
        }
        let locks = poses(&s.d.board)
            .into_iter()
            .filter(|(id, _)| self.frozen.contains(id))
            .collect();
        Ok(poses(&lang::parse(&edit::override_source(&code, &locks)?)?))
    }
}

fn poses(b: &Board) -> Poses {
    b.parts
        .iter()
        .filter(|p| !matches!(b.poses[&p.id], Placement::Fixed(_)))
        .map(|p| (p.id.clone(), (p.center, p.rot)))
        .collect()
}

// Prefer shortening actual detours and via-heavy paths. Aggregate the votes
// of all incident low-fanout nets before proposing a one-component movement.
fn moves(d: &Design, policy: &Policy) -> Vec<(String, Pt)> {
    let b = &d.board;
    let mut votes = BTreeMap::<(&str, Pt), i128>::new();
    for (n, r) in &d.routes {
        let pins = &b.nets[n];
        if pins.len() > 8 || b.through_plane(n).is_some() {
            continue;
        }
        let pressure = i128::from(r.length()) + i128::from(policy.via) * r.vias.len() as i128;
        for &i in pins {
            let pin = &b.pads[i];
            let id = owner(&pin.id);
            if policy.frozen.contains(id) {
                continue;
            }
            let Some(t) = pins
                .iter()
                .map(|&j| &b.pads[j])
                .filter(|v| owner(&v.id) != id)
                .min_by_key(|v| v.at.d2(pin.at))
            else {
                continue;
            };
            for step in [1, 4] {
                let u = step * b.rules.grid;
                for delta in [Pt(-u, 0), Pt(u, 0), Pt(0, -u), Pt(0, u)] {
                    let gain = pin.at.d2(t.at) - pin.at.plus(delta).d2(t.at);
                    *votes.entry((id, delta)).or_default() += i128::from(gain) * pressure;
                }
            }
        }
    }
    let mut candidates: Vec<_> = votes.into_iter().filter(|v| v.1 > 0).collect();
    candidates.sort_unstable_by_key(|(k, v)| (-*v, *k));
    let shapes: Vec<_> = b.parts.iter().map(|p| geometry(p).1).collect();
    let mut out = vec![];
    for ((id, delta), _) in candidates.into_iter().take(256) {
        let i = b.parts.iter().position(|p| p.id == id).unwrap();
        let p = &b.parts[i];
        let at = p.center.plus(delta);
        let s = shapes[i].shifted(delta);
        if validate_lock(p, &b.poses[id], at, p.rot).is_err()
            || !s.inside(b.size, 0)
            || b.constraints.blocked(s, true)
            || !b.mech.clear(s, b.mech.margin, true)
            || shapes.iter().enumerate().any(|(j, z)| {
                j != i
                    && b.parts[j].face == p.face
                    && (z.touches(s)
                        || z.too_close(
                            s,
                            b.mech.margin.max(if b.rules.optimize { 900 } else { 0 }),
                        ))
            })
        {
            continue;
        }
        out.push((id.to_owned(), at));
        if out.len() == policy.budget {
            break;
        }
    }
    out
}

pub(crate) fn run(old: &Rc<Snapshot>, q: &Value) -> Res<(Value, Option<Rc<Snapshot>>)> {
    let policy = Policy::new(old, q)?;
    let before = policy.measure(old, q)?;
    let mut after = before.clone();
    let mut best = old.clone();
    let mut selected = 0;
    let mut rows = vec![];
    let b = &old.d.board;
    let mut strategies = Vec::new();
    if b.rules.graph || b.rules.escape {
        strategies.push(false);
    }
    if !b.rules.graph {
        strategies.push(true);
    }
    let mut seen = BTreeSet::new();
    let key = |poses: &Poses| fab::hash(&serde_json::to_string(poses).unwrap());
    seen.insert(key(&poses(b)));
    let mut failed = 0;
    let mut total_nodes = 0u64;
    for id in 1..=policy.budget {
        crate::job::checkpoint()?;
        let mut row = json!({"id":id,"from":selected});
        let branch = if let Some(&graph) = strategies.get(id - 1) {
            row["from"] = json!(0);
            row["strategy"] = json!(if graph { "graph" } else { "default" });
            policy.strategy(old, graph)
        } else {
            let mut x = poses(&best.d.board);
            let Some((name, at)) = moves(&best.d, &policy).into_iter().find(|(name, at)| {
                let p = x.get_mut(name).unwrap();
                let save = p.0;
                p.0 = *at;
                let fresh = !seen.contains(&key(&x));
                x.get_mut(name).unwrap().0 = save;
                fresh
            }) else {
                break;
            };
            row["strategy"] = json!("local");
            row["change"] = json!({"id":name,"at_um":at});
            x.get_mut(&name).unwrap().0 = at;
            Ok(x)
        };
        let attempt = branch.and_then(|poses| {
            if !seen.insert(key(&poses)) {
                return Err("E_DUPLICATE identical placement".into());
            }
            let code = edit::override_source(&old.code, &poses)?;
            let trial = Rc::new(Snapshot::build(code, None)?);
            total_nodes += trial.d.work.expanded as u64;
            policy.check(&old.d, &trial.d)?;
            let metrics = policy.measure(&trial, q)?;
            Ok((trial, metrics))
        });
        match attempt {
            Ok((trial, metrics)) => {
                row["metrics"] = metrics.clone();
                if metrics["score_um"].as_u64() < after["score_um"].as_u64() {
                    selected = id;
                    best = trial;
                    after = metrics;
                }
            }
            Err(e) => {
                if e.starts_with("E_BUDGET work") || e.starts_with("E_BUDGET ms") {
                    return Err(e);
                }
                failed += 1;
                row["error"] = json!(e);
            }
        }
        rows.push(row);
    }
    let mut result = json!({
        "status":if selected!=0{"review_required"}else{"no_improvement"},
        "preview":true,"selected":selected,"attempted":rows.len(),"rejected":failed,
        "via_cost_um":policy.via,"completed_route_nodes":total_nodes,
        "before":before,"after":after,"audit":"original rules, connectivity, DRC, copper readback",
        "measured":false
    });
    if q["detail"] == true {
        result["rows"] = json!(rows);
        result["delta"] = best.diff(old);
    } else if let Some(f) = rows.iter().find(|r| r.get("error").is_some()) {
        result["first_error"] = f["error"].clone();
    }
    if q["source"] == true {
        result["source"] = json!(best.code)
    }
    Ok((result, (selected != 0).then_some(best)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn actual_copper_and_replay() {
        let base = Rc::new(Snapshot::build(lang::ANALOG.into(), None).unwrap());
        let q = json!({"op":"feedback","budget":5,"via_cost_um":1200,"detail":true,"source":true});
        let (r, pick) = run(&base, &q).unwrap();
        assert_eq!(r["rows"][0]["strategy"], "graph");
        let best = r["rows"]
            .as_array()
            .unwrap()
            .iter()
            .filter_map(|v| v["metrics"]["score_um"].as_u64())
            .chain(r["before"]["score_um"].as_u64())
            .min()
            .unwrap();
        assert_eq!(r["after"]["score_um"], best);
        assert_eq!(
            pick.is_some(),
            best < r["before"]["score_um"].as_u64().unwrap()
        );
        let replay = Snapshot::build(r["source"].as_str().unwrap().into(), None).unwrap();
        let expected = pick.as_ref().unwrap_or(&base);
        assert_eq!(expected.d.routes, replay.d.routes);
        assert_eq!(replay.d.board.rules, base.d.board.rules);
        assert_eq!(replay.d.board.constraints, base.d.board.constraints);
        assert_eq!(base.code, lang::ANALOG);
        fab::audit(&replay.d).unwrap();
    }

    #[test]
    fn frozen_parts_nets_and_keepouts_are_not_scores() {
        let src = r#"board edge = rect(40mm,16mm) | layers(2)
rules strategy=balanced
X = part("TP") | at(2mm,8mm)
A = part("TP") | auto(7mm,6mm,12mm,11mm)
B = part("TP") | auto()
C = part("TP") | auto()
pose B = 32mm,8mm,0
keepout place 15mm,4mm,25mm,12mm
net X1 = [X.1,A.1]
net X2 = [B.1,C.1]
"#;
        let base = Rc::new(Snapshot::build(src.into(), None).unwrap());
        let q = json!({"op":"feedback","lock":["C"],"preserve":["X1"],"detail":true});
        let policy = Policy::new(&base, &q).unwrap();
        let (r, pick) = run(&base, &q).unwrap();
        assert_eq!(r["status"], "no_improvement");
        assert!(pick.is_none());
        for id in ["X", "A", "B", "C"] {
            let mut d = base.d.clone();
            d.board
                .parts
                .iter_mut()
                .find(|p| p.id == id)
                .unwrap()
                .center
                .0 += 200;
            assert!(policy.check(&base.d, &d).unwrap_err().contains("E_LOCK"));
        }
        let mut d = base.d.clone();
        d.routes.remove("X1");
        assert!(
            policy
                .check(&base.d, &d)
                .unwrap_err()
                .contains("E_PRESERVE")
        );
        let mut d = base.d.clone();
        d.board.constraints.keep.clear();
        assert!(policy.check(&base.d, &d).is_err());
        for bad in [
            json!({"budget":0}),
            json!({"budget":17}),
            json!({"lock":["missing"]}),
            json!({"preserve":["missing"]}),
            json!({"unsafe":true}),
        ] {
            assert!(Policy::new(&base, &bad).is_err());
        }
    }
}
