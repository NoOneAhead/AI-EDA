//! End-to-end differential routing and post-route assessment. The terminals
//! identify the trunk. Any extra pin must have its own bounded copper witness.
use super::*;
mod audit;
pub(crate) mod tune;
pub(crate) fn validate(q: &Value, etch: i32, count: usize) -> Res<()> {
    audit::validate(q, etch, count)
}
mod search;
mod tap;
pub(crate) fn audit(b: &Board, runs: &[Run], q: &Value, open: &[String]) -> V {
    audit_sections(b, runs, q, open, &mut crate::physics::Cache::default())
}

// Reuse only material cross-sections within one search. Every board, ground
// return, trunk and route digest is still extracted from the supplied copper.
pub(in crate::hdi) fn audit_sections(
    b: &Board,
    runs: &[Run],
    q: &Value,
    open: &[String],
    cache: &mut crate::physics::Cache,
) -> V {
    if open
        .iter()
        .any(|k| k == &b.d.ground || b.d.coupled.iter().any(|c| c.nets.contains(k)))
    {
        return Ok(json!({"ok":false,"status":"open","qualified":false,"measured":false}));
    }
    let mut v = audit::audit(b, runs, &q["link"], cache)?;
    if !open.is_empty() {
        v["status"] = json!("partial");
        v["ok"] = json!(false);
        v["open_count"] = json!(open.len());
        v["warning"] = json!("Other nets are incomplete. Screening uses only routed copper.");
    }
    if q["detail"] != true {
        let obj = v.as_object_mut().ok_or("E_PAIR malformed report")?;
        obj.remove("conditions");
        obj.remove("pairs");
    }
    Ok(v)
}
pub(crate) use search::route;
type Node = (Pt, usize);
struct Rail {
    trunk: Run,
    stubs: Vec<Value>,
    stub_um: i64,
    stub_vias: Vec<Via>,
}

fn rail(b: &Board, c: &Pair, r: &Run, j: usize) -> Res<Rail> {
    let ends = c.ends(b)?;
    let start = (ends[0][j].at, ends[0][j].l);
    let finish = (ends[1][j].at, ends[1][j].l);
    require(
        r.net == c.nets[j] && r.probe.is_none() && r.lines.len() <= 512,
        "link path or complexity",
    )?;
    let mut edges = Map::<Node, Vec<(Node, usize)>>::new();
    let mut join = |a: Node, z: Node, k: usize| {
        edges.entry(a).or_default().push((z, k));
        edges.entry(z).or_default().push((a, k));
    };
    for (k, &(a, z, l)) in r.lines.iter().enumerate() {
        for &(x, y, m) in &r.lines[..k] {
            if m != l {
                continue;
            }
            let adjacent = [x, y].contains(&a) || [x, y].contains(&z);
            if adjacent {
                let p = if [x, y].contains(&a) { a } else { z };
                let dir = |q: Pt| Pt((q.0 - p.0).signum(), (q.1 - p.1).signum());
                require(
                    dir(if p == a { z } else { a }) != dir(if p == x { y } else { x }),
                    "overlapping link strokes",
                )?;
            } else {
                require(
                    !Shape::stroke(x, y, 0).touches(Shape::stroke(a, z, 0)),
                    "unresolved link crossing",
                )?;
            }
        }
        join((a, l), (z, l), k);
    }
    for (k, v) in r.vias.iter().enumerate() {
        join((v.at, v.first), (v.at, v.last), k + r.lines.len());
    }
    let count = r.lines.len() + r.vias.len();
    require(edges.len() == count + 1, "link must be a tree")?;
    let mut parent = Map::new();
    let mut todo = vec![start];
    while let Some(from) = todo.pop() {
        for &(to, k) in edges.get(&from).ok_or("E_PAIR terminal center")? {
            if to != start && !parent.contains_key(&to) {
                parent.insert(to, (from, k));
                todo.push(to);
            }
        }
    }
    require(parent.len() == count, "disconnected link or loop")?;
    let mut trunk = Run {
        net: r.net.clone(),
        ..Run::default()
    };
    let mut core = Set::from([finish]);
    let mut used = Set::new();
    let mut node = finish;
    while node != start {
        let &(from, k) = parent.get(&node).ok_or("E_PAIR missing remote terminal")?;
        used.insert(k);
        core.insert(from);
        if k < r.lines.len() {
            trunk.lines.push((from.0, node.0, node.1));
        } else {
            trunk.vias.push(r.vias[k - r.lines.len()].clone());
        }
        node = from;
    }
    trunk.lines.reverse();
    trunk.vias.reverse();
    let mut stubs = vec![];
    let mut stub_vias = vec![];
    let mut stub_um = 0;
    for &i in &b.nets[&r.net] {
        let p = &b.pins[i];
        if p.id == c.pins[0][j] || p.id == c.pins[1][j] {
            continue;
        }
        let mut at = (p.at, p.l);
        let mut length = 0;
        while !core.contains(&at) {
            let &(from, k) = parent.get(&at).ok_or("E_PAIR missing tap")?;
            require(used.insert(k), "shared stub")?;
            if k < r.lines.len() {
                length += (from.0.d2(at.0) as f64).sqrt().round() as i64;
            } else {
                let v = &r.vias[k - r.lines.len()];
                length += i64::from(b.depth(v));
                stub_vias.push(v.clone());
            }
            at = from;
        }
        stub_um += length;
        stubs.push(json!({"pin":p.id,"at_um":p.at,"tap_um":at.0,"layer":at.1,"length_um":length}));
    }
    require(used.len() == count, "unaccounted link stroke")?;
    if stub_um > i64::from(c.max_stub_um.unwrap_or(0)) {
        return Err(format!("E_PAIR {} stub {stub_um} um exceeds budget", r.net));
    }
    Ok(Rail {
        trunk,
        stubs,
        stub_um,
        stub_vias,
    })
}
pub(super) fn check_stubs(b: &Board, c: &Pair, r: [&Run; 2], all: &[Run]) -> V {
    let p = rail(b, c, r[0], 0)?;
    let n = rail(b, c, r[1], 1)?;
    let mut row = check(b, c, [&p.trunk, &n.trunk], all)?;
    for run in r {
        for &(a, z, l) in &run.lines {
            let shape = Shape::stroke(a, z, b.width(&run.net));
            require(
                (l == 1 || l == b.n())
                    && !b.npth_voids().any(|cut| shape.touches(cut))
                    && b.barrels(all)
                        .filter(|(k, _)| *k != run.net && *k != b.d.ground)
                        .map(|(_, v)| v)
                        .all(|v| {
                            !v.layers()
                                .contains(&b.reference(&b.d.ground, l).unwrap_or(c.reference))
                                || !shape.touches(Shape::circle(v.at, v.anti))
                        }),
                "stub reference",
            )?;
        }
    }
    if let Some(max) = c.stub_skew_um {
        let delta = p.stub_um.abs_diff(n.stub_um);
        require(
            p.stubs.len() == 1 && n.stubs.len() == 1 && delta <= max as u64,
            "pair tail skew",
        )?;
        row["stub_skew_um"] = json!(delta);
    }
    row["stub_returns"] = json!(tap::returns(b, c, all, [&p, &n])?);
    row["stub_um"] = json!([p.stub_um, n.stub_um]);
    row["stubs"] = json!([p.stubs, n.stubs]);
    Ok(row)
}

// A perimeter contact can already provide plane access for a nearby exposed
// pad. The caller passes only terminals actually visited in this plane walk.
pub(crate) fn share_plane(
    w: &World,
    p: &Pin,
    done: &[usize],
    mut charge: impl FnMut(Pt) -> bool,
) -> Option<Run> {
    let owner = p.id.rsplit_once('.')?.0;
    let mut neighbors: Vec<_> = done
        .iter()
        .map(|&i| &w.b.pins[i])
        .filter(|pin| {
            pin.l == p.l
                && pin.net == p.net
                && pin.id.rsplit_once('.').is_some_and(|(id, _)| id == owner)
        })
        .collect();
    neighbors.sort_by_key(|pin| pin.at.d2(p.at));
    for pin in neighbors {
        for elbow in [Pt(pin.at.0, p.at.1), Pt(p.at.0, pin.at.1)] {
            if !charge(elbow) {
                return None;
            }
            let lines: Vec<_> = [(p.at, elbow, p.l), (elbow, pin.at, p.l)]
                .into_iter()
                .filter(|(a, z, _)| a != z)
                .collect();
            if !lines.is_empty()
                && lines
                    .iter()
                    .all(|&(a, z, l)| w.clear(&p.net, Shape::stroke(a, z, w.b.d.line), l))
            {
                return Some(Run {
                    net: p.net.clone(),
                    lines,
                    ..Run::default()
                });
            }
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    fn public_board() -> Board {
        let v: Value =
            serde_json::from_str(include_str!("../../../examples/route23/D.json")).unwrap();
        Board::compile(parse(&v["board"]).unwrap(), &crate::hdi::library().unwrap()).unwrap()
    }
    #[test]
    fn denied_trials_consume_their_declared_budget() {
        let b = public_board();
        let c = &b.d.coupled[0];
        for limit in [0, 1, 3] {
            // Both terminals are on opposite faces. An empty base has no ground
            // rail to stitch, so every proposal must fail and be charged.
            let (result, spent) = route(&b, c, &[], limit);
            assert!(result.is_err());
            assert_eq!(spent, limit);
        }
    }
    #[test]
    fn section_reuse_never_reuses_a_verdict_or_old_route() {
        let mut b = public_board();
        b.d.coupled.truncate(1);
        let ground = Run {
            net: b.d.ground.clone(),
            ..Run::default()
        };
        let runs = route(&b, &b.d.coupled[0], &[ground], 500).0.unwrap();
        let mut q = json!({"detail":true,"link":{"basis":"section cache control",
            "corners":[{"er":4.1,"dielectric_scale":1.0,"etch_um":0}],
            "min_ohm":1.0,"max_ohm":1000.0,"max_delay_ps":10000,"max_skew_ps":100}});
        let mut cache = crate::physics::Cache::default();
        let first = audit_sections(&b, &runs, &q, &[], &mut cache).unwrap();
        assert_eq!(first["ok"], true);
        assert_eq!(
            audit_sections(&b, &runs, &q, &[], &mut cache).unwrap(),
            first
        );
        q["link"]["max_delay_ps"] = json!(1);
        let held = audit_sections(&b, &runs, &q, &[], &mut cache).unwrap();
        assert_eq!(held["ok"], false);
        q["link"]["corners"][0]["er"] = json!(4.5);
        let warm = audit_sections(&b, &runs, &q, &[], &mut cache).unwrap();
        assert_eq!(warm, audit(&b, &runs, &q, &[]).unwrap());
        assert_ne!(warm["metrics"], held["metrics"]);
        assert!(audit_sections(&b, &runs[1..], &q, &[], &mut cache).is_err());
    }
    #[test]
    fn branch_or_missing_return_fails_readback() {
        let b = public_board();
        let c = &b.d.coupled[0];
        let ground = Run {
            net: b.d.ground.clone(),
            ..Run::default()
        };
        let runs = route(&b, c, &[ground], 500).0.unwrap();
        let legs = [&runs[1], &runs[2]];
        let mut altered = legs[0].clone();
        let &(a, z, l) = altered.lines.first().unwrap();
        altered.lines.push((z, a, l));
        assert!(rail(&b, c, &altered, 0).is_err());
        assert!(check(&b, c, legs, &runs[1..]).is_err());
    }
}
