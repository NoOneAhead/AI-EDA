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
    accepted
}

#[cfg(test)]
mod tests {
    use super::*;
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
}
