//! Keep a same-face bypass clear of redundant fanout barrels. A through
//! branch can move only along its unique orthogonal escape. This never
//! searches empty space or moves a component, pad, plane or matched signal.
use super::*;

fn offload(r: &mut Run, p: Pt, width: i32, gap: i32) -> Option<Value> {
    let k = r.vias.iter().position(|v| v.at == p)?;
    let hole = &r.vias[k];
    let hit = Shape::circle(p, hole.land);
    let mut face = vec![];
    let mut branch = None;
    for (i, &(a, z, l)) in r.lines.iter().enumerate() {
        if a != p && z != p {
            // An unsplit T may rely on the barrel for its connection.
            if hit.clearance(Shape::stroke(a, z, width)) <= 0. {
                return None;
            }
            continue;
        }
        if l == 1 {
            face.push(i);
        } else if branch.replace(i).is_some() {
            return None;
        }
    }
    if face.len() != 2 {
        return None;
    }
    let Some(i) = branch else {
        let removed = r.vias.remove(k);
        return Some(json!({"action":"remove_unused","at":p,"face":face,"index":k,"via":removed}));
    };
    let (a, z, l) = r.lines[i];
    let v = if a == p { z } else { a };
    let Pt(x, y) = v.minus(p);
    let distance = (hole.land + width + 1) / 2 + gap;
    if x != 0 && y != 0 || x.abs().max(y.abs()) <= distance {
        return None;
    }
    let t = p.plus(Pt(x.signum() * distance, y.signum() * distance));
    for &j in &face {
        let (a, z, _) = r.lines[j];
        if Shape::circle(t, hole.land).clearance(Shape::stroke(a, z, width)) < f64::from(gap) {
            return None;
        }
    }
    let before = json!(hole);
    r.vias[k].at = t;
    r.lines[i] = if a == p { (t, z, l) } else { (a, t, l) };
    r.lines.push((p, t, 1));
    Some(
        json!({"action":"move_branch","index":k,"via":before,"at":p,"to":t,"layer":l,"line":i,"face":face}),
    )
}

pub(super) fn run(b: &Board, m: &mut Meter, runs: &mut [Run]) -> Vec<Value> {
    let mut accepted = vec![];
    for i in 0..runs.len() {
        let r = &runs[i];
        let k = &r.net;
        let pins = &b.nets[k];
        if pins.len() < 3
            || r.vias.is_empty()
            || r.probe.is_some()
            || !r.width_um.is_empty()
            || b.plane(k).is_some()
            || b.d.locked.contains(k)
            || b.width(k) != b.d.line
            || b.d.pairs.iter().any(|(a, z, _)| a == k || z == k)
            || b.d.coupled.iter().any(|p| p.nets.contains(k))
            || r.vias.iter().any(|v| {
                v.vip
                    || v.first != 1
                    || v.last != b.n()
                    || !v.nfp.is_empty()
                    || v.filled
                    || v.capped
                    || v.backdrill.is_some()
            })
            || pins.iter().any(|&j| {
                b.pins[j].l != 1
                    || fixed(&b.pins[j])
                    || !matches!(b.pins[j].role.as_str(), "source" | "passive")
            })
            || pins.iter().filter(|&&j| b.pins[j].role == "source").count() != 1
        {
            continue;
        }
        let cost = r.vias.len();
        if cost > m.left(k) {
            continue;
        }
        m.spend(k, cost);
        let mut next = r.clone();
        let actions = r
            .vias
            .iter()
            .filter_map(|v| {
                if pins
                    .iter()
                    .any(|&j| b.pins[j].shape().clearance(Shape::circle(v.at, v.land)) <= 0.)
                {
                    return None;
                }
                offload(&mut next, v.at, b.d.line, b.spacing(k))
            })
            .collect::<Vec<_>>();
        if !actions.is_empty() && next.length() == r.length() {
            let old = std::mem::replace(&mut runs[i], next);
            if b.verify(runs).is_ok_and(|missing| missing.is_empty()) {
                accepted.push(json!({"net":old.net,"tried":cost,"changes":actions,"before":hash(&json!(old).to_string()),"after":hash(&json!(runs[i]).to_string())}));
            } else {
                runs[i] = old;
            }
        }
    }
    surface_power(b, m, runs, &mut accepted);
    accepted
}

// Complete a short, explicitly requested local power connection on the
// component face. Keep the routed supply tree intact. Proximity is not a
// substitute for the independent path and layer-transition check.
fn supplies(b: &Board) -> Vec<(&Pin, &Pin)> {
    let mut pairs = vec![];
    for (pin, peer, max) in &b.d.rules.near {
        let Some(src) = b
            .pins
            .iter()
            .find(|p| p.id == *pin && p.role == "power" && !p.array)
        else {
            continue;
        };
        let k = &src.net;
        if k.is_empty()
            || k == &b.d.ground
            || b.d.locked.contains(k)
            || b.plane(k).is_some()
            || b.width(k) != b.d.line
            || b.d.pairs.iter().any(|(a, z, _)| a == k || z == k)
            || b.d.coupled.iter().any(|p| p.nets.contains(k))
        {
            continue;
        }
        let mut pads = b.pins.iter().filter(|p| {
            p.id.split_once('.')
                .is_some_and(|(refdes, _)| refdes == peer)
        });
        let (Some(a), Some(c), None) = (pads.next(), pads.next(), pads.next()) else {
            continue;
        };
        let (supply, ret) = if a.net == b.d.ground { (c, a) } else { (a, c) };
        let (p, q, l) = (src.at, supply.at, src.l);
        if ret.net != b.d.ground
            || &supply.net != k
            || supply.role != "passive"
            || ret.role != "passive"
            || supply.l != l
            || ret.l != l
            || p == q
            || (p.0 != q.0 && p.1 != q.1)
            || p.d2(q) > i64::from(*max).pow(2)
            || fixed(src)
            || fixed(supply)
            || fixed(ret)
        {
            continue;
        }
        pairs.push((src, supply));
    }
    pairs
}

// Reserve a corridor during the trunk search. The temporary obstacle
// contributes no electrical connectivity. surface_power later commits a
// real trace with a separate work debit, full replay and revision proof.
pub(in crate::hdi::route::endpoints) fn protect(w: &mut World, m: &mut Meter) -> Res<()> {
    for (src, end) in supplies(w.b) {
        let k = &src.net;
        if m.left(k) == 0 {
            continue;
        }
        m.spend(k, 1);
        let line = Run {
            net: k.clone(),
            lines: vec![(src.at, end.at, src.l)],
            ..Run::default()
        };
        if w.clear(k, Shape::stroke(src.at, end.at, w.b.d.line), src.l) {
            w.insert(&line)?;
        }
    }
    Ok(())
}

fn surface_power(b: &Board, m: &mut Meter, runs: &mut [Run], proof: &mut Vec<Value>) {
    for (src, supply) in supplies(b) {
        let k = &src.net;
        let pin = &src.id;
        let (p, q, l) = (src.at, supply.at, src.l);
        let Some(r) = runs.iter().position(|r| &r.net == k) else {
            continue;
        };
        if m.left(k) == 0
            || runs[r].probe.is_some()
            || !runs[r].width_um.is_empty()
            || runs[r]
                .lines
                .iter()
                .any(|&(u, v, j)| j == l && overlaps_axis(u, v, p, q))
        {
            continue;
        }
        m.spend(k, 1);
        if !replay(b, runs).is_ok_and(|w| w.clear(k, Shape::stroke(p, q, b.d.line), l)) {
            continue;
        }
        let before = hash(&json!(runs[r]).to_string());
        runs[r].lines.push((p, q, l));
        if b.verify(runs).is_ok_and(|open| open.is_empty()) {
            proof.push(json!({"net":k,"tried":1,"changes":[{"action":"surface_supply","start":pin,"end":supply.id,"line":[p,q,l]}],"before":before,"after":hash(&json!(runs[r]).to_string())}));
        } else {
            runs[r].lines.pop();
        }
    }
}

// Only tested for a new horizontal/vertical stroke on the same copper layer.
// A shared point is a junction. Reprinting any positive length is forbidden.
fn overlaps_axis(u: Pt, v: Pt, p: Pt, q: Pt) -> bool {
    let overlaps = |a: i32, b: i32, x: i32, y: i32| a.min(b).max(x.min(y)) < a.max(b).min(x.max(y));
    (u.1 == v.1 && p.1 == q.1 && u.1 == p.1 && overlaps(u.0, v.0, p.0, q.0))
        || (u.0 == v.0 && p.0 == q.0 && u.0 == p.0 && overlaps(u.1, v.1, p.1, q.1))
}

#[cfg(test)]
pub(super) mod tests {
    use super::*;
    #[test]
    fn local_supply_skips_positive_collinear_overlap_only() {
        let p = Pt(100, 200);
        let q = Pt(300, 200);
        for (a, b, skip) in [
            (q, p, true),
            (Pt(0, 200), Pt(300, 200), true),
            (Pt(0, 200), Pt(299, 200), true),
            (Pt(0, 200), Pt(101, 200), true),
            (Pt(105, 200), Pt(200, 200), true),
            (Pt(0, 200), p, false),
            (q, Pt(400, 200), false),
            (Pt(0, 201), Pt(300, 201), false),
            (Pt(200, 100), Pt(200, 300), false),
            (Pt(200, 200), Pt(200, 300), false),
            (Pt(0, 0), Pt(300, 300), false),
        ] {
            for (u, v) in [(a, b), (b, a)] {
                for (x, y) in [(p, q), (q, p)] {
                    assert_eq!(overlaps_axis(u, v, x, y), skip);
                    let flip = |t: Pt| Pt(t.1, t.0);
                    assert_eq!(overlaps_axis(flip(u), flip(v), flip(x), flip(y)), skip);
                }
            }
        }
    }
    fn joint() -> Run {
        let p = Pt(1000, 1000);
        Run { net:"RAIL".into(),lines:vec![(Pt(100,1000),p,1),(p,Pt(2000,1000),1),(p,Pt(1000,100),3)],
        vias:parse(&json!([{"at":p,"tool":240,"finished":200,"first":1,"last":6,"plate":20,"land":400,"anti":650,"drill":"through"}])).unwrap(),..Run::default() }
    }
    #[test]
    fn only_single_branch_can_move_and_only_along_its_stem() {
        let mut r = joint();
        let old = r.clone();
        let p = r.vias[0].at;
        let log = offload(&mut r, p, 120, 100).unwrap();
        assert_eq!(log["via"], json!(old.vias[0]));
        assert_eq!(log["index"], 0);
        assert_eq!(r.vias[0].at, Pt(1000, 640));
        assert_eq!(r.length(), old.length());
        assert_eq!(r.lines[..2], old.lines[..2]);
        assert_eq!(r.lines[3], (p, r.vias[0].at, 1));
        for line in [(p, Pt(2000, 1000), 4), (Pt(900, 950), Pt(1100, 950), 5)] {
            let mut bad = joint();
            bad.lines.push(line);
            let before = bad.clone();
            assert!(offload(&mut bad, p, 120, 100).is_none());
            assert!(before == bad);
        }
    }
    #[test]
    fn no_vertical_incidence_removes_only_the_hole() {
        let mut r = joint();
        r.lines.pop();
        let original = r.lines.clone();
        let hole = json!(r.vias[0]);
        let log = offload(&mut r, Pt(1000, 1000), 120, 100).unwrap();
        assert_eq!(log["via"], hole);
        assert_eq!(log["index"], 0);
        assert_eq!(r.lines, original);
        assert!(r.vias.is_empty());
    }

    pub(in super::super) fn supply_fixture() -> (Board, Vec<Run>) {
        let package = |sites: Value| {
            json!({"source":{"scope":"synthetic"},
            "kind":"coupon","height":1000,"body":[1200,2800],"court":100,"tolerance":0,
            "lands":{"p":{"size":[500,600],"mask":[560,660],"paste":[500,600],"rect":true}},
            "sites":sites})
        };
        let deck = json!({"size":[20000,16000],"grid":100,"line":150,"gap":150,
        "process":"ML23","copper":[18,18,18,18],"dielectric":[80,1000,80],
        "ground":"GND","planes":{},"rules":{"near":[["U.1","C",4000]]},
        "parts":[
          {"id":"J","mpn":"testJ","at":[4000,6000],"bind":{"1":"SUP","2":"GND"},
            "package":package(json!([["1","A","source",[0,-1000],"p"],["2","R","source",[0,1000],"p"]]))},
          {"id":"U","mpn":"testU","at":[8000,5000],"bind":{"1":"SUP"},
            "package":package(json!([["1","A","power",[0,0],"p"]]))},
          {"id":"C","mpn":"testC","at":[11000,6000],"bind":{"1":"SUP","2":"GND"},
            "package":package(json!([["1","A","passive",[0,-1000],"p"],["2","R","passive",[0,1000],"p"]]))}
        ]});
        let b = Board::compile(parse(&deck).unwrap(), &library().unwrap()).unwrap();
        let rows: Vec<Run> = parse(&json!([
            {"net":"SUP","lines":[[[4000,5000],[8000,5000],1],[[8000,5000],[8000,3500],1],
                [[8000,3500],[11000,3500],1],[[11000,3500],[11000,5000],1]]},
            {"net":"GND","lines":[[[4000,7000],[11000,7000],1]]}
        ]))
        .unwrap();
        assert!(b.verify(&rows).unwrap().is_empty());
        (b, rows)
    }

    #[test]
    fn surface_supply_is_charged_once_and_replays_idempotently() {
        let (b, rows) = supply_fixture();
        for (cap, per_net) in [(0, 1), (1, 0), (1, 1), (2, 2)] {
            let mut m = meter(cap, per_net);
            let mut next = rows.clone();
            let edits = run(&b, &mut m, &mut next);
            let cost = usize::from(cap.min(per_net) > 0);
            assert_eq!(m.work, cost);
            assert_eq!(m.spent.get("SUP").copied().unwrap_or_default(), cost);
            assert_eq!(edits.len(), cost);
            let mut expected = rows.clone();
            if cost != 0 {
                let line = (Pt(8000, 5000), Pt(11000, 5000), 1usize);
                expected[0].lines.push(line);
                assert_eq!(
                    edits[0],
                    json!({"net":"SUP","tried":1,"changes":[
                    {"action":"surface_supply","start":"U.1","end":"C.1","line":line}
                ],"before":hash(&json!(rows[0]).to_string()),"after":hash(&json!(expected[0]).to_string())})
                );
            }
            assert!(next == expected);
            assert!(b.verify(&next).unwrap().is_empty());
            assert!(run(&b, &mut m, &mut next).is_empty());
            assert!(next == expected);
            assert_eq!(m.work, cost);
        }
    }

    #[test]
    fn surface_supply_refuses_ineligible_returns_and_occupied_segments() {
        for case in [
            "fixed_return",
            "nonpassive",
            "partial",
            "split",
            "locked",
            "matched",
            "array",
            "wide",
        ] {
            let (mut b, mut rows) = supply_fixture();
            // Guard-level fault injection, not a claim of physical coupon validity.
            match case {
                "fixed_return" => {
                    b.pins
                        .iter_mut()
                        .find(|p| p.id == "C.2")
                        .unwrap()
                        .land
                        .as_mut()
                        .unwrap()
                        .pth_um = Some([400, 360, 20])
                }
                "nonpassive" => {
                    b.pins.iter_mut().find(|p| p.id == "C.2").unwrap().role = "ground".into()
                }
                "partial" => rows[0].lines.push((Pt(8000, 5000), Pt(8001, 5000), 1)),
                "split" => rows[0].lines.extend([
                    (Pt(8000, 5000), Pt(9250, 5000), 1),
                    (Pt(11000, 5000), Pt(9250, 5000), 1),
                ]),
                "locked" => {
                    b.d.locked.insert("SUP".to_owned());
                }
                "matched" => b.d.pairs.push(("SUP".into(), "GND".into(), 10000)),
                "array" => b.pins.iter_mut().find(|p| p.id == "U.1").unwrap().array = true,
                "wide" => {
                    b.d.rules.width_um.insert("SUP".into(), 300);
                }
                _ => unreachable!(),
            }
            let old = rows.clone();
            let mut m = meter(4, 4);
            assert!(run(&b, &mut m, &mut rows).is_empty(), "{case}");
            assert!(rows == old, "{case}");
            assert_eq!(m.work, 0, "{case}");
        }
    }

    #[test]
    fn surface_supply_failed_clearance_or_final_recheck_costs_one_and_rolls_back() {
        for blocked in [true, false] {
            let (b, mut rows) = supply_fixture();
            if blocked {
                rows[1].lines.push((Pt(9500, 7000), Pt(9500, 4900), 1));
                assert!(b.verify(&rows).unwrap().is_empty());
            } else {
                // A disconnected island outside the edit box must fail global review.
                rows[1].lines.push((Pt(15000, 12000), Pt(16000, 12000), 1));
                assert!(!b.verify(&rows).unwrap().is_empty());
            }
            let old = rows.clone();
            let mut m = meter(2, 1);
            assert!(run(&b, &mut m, &mut rows).is_empty());
            assert_eq!(m.work, 1);
            assert_eq!(m.left("SUP"), 0);
            assert!(run(&b, &mut m, &mut rows).is_empty());
            assert_eq!(m.work, 1);
            assert!(rows == old);
        }
    }
}
