//! Shorten a completed shunt branch. Split on the component side of
//! the barrel only after signal routing. Charge even on collision.
use super::*;

fn simple(r: &Run, origin: &Pin) -> bool {
    let [hole] = r.vias.as_slice() else {
        return false;
    };
    let &[(p, z, l)] = r.lines.as_slice() else {
        return false;
    };
    r.probe.is_none()
        && r.width_um.is_empty()
        && hole.first == 1
        && !hole.vip
        && hole.nfp.is_empty()
        && hole.drill == Drill::Through
        && p == origin.at
        && z == hole.at
        && l == origin.l
        && (p.0 == z.0 || p.1 == z.1)
}

// Stay away from the other barrels on this very net. World::clear allows
// same-net contact, which is appropriate for trunks but not this bypass.
fn fork(p: Pt, tip: Pt, q: Pt, d: i32) -> Option<(Pt, Pt)> {
    let (u, v) = if p.1 == tip.1 {
        (Pt(tip.0 - (tip.0 - p.0).signum() * d, p.1), true)
    } else {
        (Pt(p.0, tip.1 - (tip.1 - p.1).signum() * d), false)
    };
    let elbow = if v { Pt(u.0, q.1) } else { Pt(q.0, u.1) };
    if p.taxicab(tip) <= d || p == u || u == elbow || p.taxicab(q) != p.taxicab(u) + u.taxicab(q) {
        return None;
    }
    Some((u, elbow))
}

// The leaf fan has one barrel. Follow its sole continuation back to the
// source tap, refusing branches, loops, layer hops and other intervening holes.
fn trim(run: &Run, stem: &Run, leaf: &Run) -> Option<Run> {
    let mut next = run.clone();
    let root = stem.vias[0].at;
    let mut here = leaf.vias[0].at;
    if !next.lines.contains(&stem.lines[0]) || !next.vias.iter().any(|v| v == &stem.vias[0]) {
        return None;
    }
    let id = next.vias.iter().position(|v| v == &leaf.vias[0])?;
    next.vias.remove(id);
    let id = next.lines.iter().position(|line| *line == leaf.lines[0])?;
    next.lines.remove(id);
    let mut layer = None;
    while here != root {
        if next.vias.iter().any(|v| v.at == here) {
            return None;
        }
        let mut adjacent = next
            .lines
            .iter()
            .enumerate()
            .filter(|(_, (a, z, _))| *a == here || *z == here);
        let (Some((id, &(a, z, l))), None) = (adjacent.next(), adjacent.next()) else {
            return None;
        };
        if l == leaf.lines[0].2 || layer.replace(l).is_some_and(|old| old != l) {
            return None;
        }
        next.lines.remove(id);
        here = if here == a { z } else { a };
    }
    let id = next.lines.iter().position(|line| *line == stem.lines[0])?;
    next.lines.remove(id);
    Some(next)
}

fn branches(b: &Board, fans: &Map<usize, Run>) -> Vec<(i64, usize, usize)> {
    let mut candidates = vec![];
    for (host, peer, limit) in &b.d.rules.near {
        let mut pads = b
            .pins
            .iter()
            .enumerate()
            .filter(|(_, p)| p.id.split_once('.').is_some_and(|(k, _)| k == peer));
        let (Some(a), Some(z), None) = (pads.next(), pads.next(), pads.next()) else {
            continue;
        };
        let ((j, end), (_, ret)) = if a.1.net == b.d.ground {
            (z, a)
        } else {
            (a, z)
        };
        let k = &end.net;
        if ret.net != b.d.ground
            || end.role != "passive"
            || ret.role != "passive"
            || end.l != ret.l
            || fixed(end)
            || fixed(ret)
            || k.is_empty()
            || b.plane(k).is_some()
            || k == &b.d.ground
            || b.d.locked.contains(k)
            || b.width(k) != b.d.line
            || !fans.contains_key(&j)
            || b.d.pairs.iter().any(|(a, z, _)| a == k || z == k)
            || b.d.coupled.iter().any(|p| p.nets.contains(k))
        {
            continue;
        }
        let ids = &b.nets[k];
        let mut sources = ids.iter().copied().filter(|&i| b.pins[i].role == "source");
        let (Some(i), None) = (sources.next(), sources.next()) else {
            continue;
        };
        let src = &b.pins[i];
        if src.array
            || fixed(src)
            || src.l != end.l
            || !fans.contains_key(&i)
            || !src.id.split_once('.').is_some_and(|(id, _)| id == host)
            || !ids.iter().all(|&n| n == i || b.pins[n].role == "passive")
            || src.at.d2(end.at) > i64::from(*limit).pow(2)
        {
            continue;
        }
        candidates.push((src.at.d2(end.at), i, j));
    }
    candidates.sort_unstable();
    candidates
}

// Give low-inductance shunts first access to the mounting face. The
// original source tap remains a real through via. One branch may share
// that tap only through a split upstream of the barrel, with all other
// fanouts and captured pairs already present as obstacles.
pub(super) fn reserve(
    b: &Board,
    m: &mut Meter,
    fans: &mut Map<usize, Run>,
    fixed_runs: &[Run],
) -> Res<Vec<Value>> {
    let mut proof = vec![];
    let mut taken = Set::new();
    for (_, i, j) in branches(b, fans) {
        let (source, end) = (&b.pins[i], &b.pins[j]);
        let k = &source.net;
        if b.nets[k].len() < 3
            || fixed_runs.iter().any(|r| &r.net == k)
            || taken.contains(k)
            || m.shared.contains_key(&i)
            || m.shared.contains_key(&j)
            || m.left(k) == 0
            || !simple(&fans[&i], source)
            || !simple(&fans[&j], end)
        {
            continue;
        }
        let h = &fans[&i].vias[0];
        let (p, tip, q, l) = (source.at, h.at, end.at, source.l);
        let gap = b.spacing(k);
        let radius = (h.land + b.d.line + 1) / 2 + gap;
        let Some((join, elbow)) = fork(p, tip, q, radius) else {
            continue;
        };
        m.spend(k, 1);
        let mut branch = Run {
            net: k.clone(),
            ..Default::default()
        };
        append(&mut branch, q, elbow, l);
        append(&mut branch, elbow, join, l);
        let w = build(b, fixed_runs, fans)?;
        if branch.lines.iter().any(|&(a, z, side)| {
            let span = Shape::stroke(a, z, b.d.line);
            !w.clear(k, span, side)
                || w.holes.iter().any(|(name, via)| {
                    name == k
                        && via.at != fans[&j].vias[0].at
                        && Shape::circle(via.at, via.land).clearance(span) < f64::from(gap)
                })
        }) {
            continue;
        }
        fans.get_mut(&i).unwrap().lines = vec![(p, join, l), (join, tip, l)];
        fans.insert(j, branch);
        m.shared.insert(j, tip);
        taken.insert(k.clone());
        proof.push(json!({"net":k,"start":source.id,"end":end.id,"tap":tip,"join":join,"corner":elbow,"layer":l}));
    }
    Ok(proof)
}

pub(super) fn tighten(
    b: &Board,
    m: &mut Meter,
    fans: &Map<usize, Run>,
    runs: &mut [Run],
) -> Vec<Value> {
    let candidates = branches(b, fans);
    let mut proof = vec![];
    let mut taken = Set::new();
    for (_, i, j) in candidates {
        let (src, end) = (&b.pins[i], &b.pins[j]);
        let k = &src.net;
        if m.left(k) == 0
            || !runs
                .iter()
                .any(|r| &r.net == k && r.probe.is_none() && r.width_um.is_empty())
            || taken.contains(k)
            || m.shared.contains_key(&i)
            || m.shared.contains_key(&j)
            || !simple(&fans[&i], src)
            || !simple(&fans[&j], end)
        {
            continue;
        }
        let h = &fans[&i].vias[0];
        let tip = h.at;
        let distance = (h.land + b.d.line + 1) / 2 + b.spacing(k);
        let (p, q, l) = (src.at, end.at, src.l);
        let Some((s, c)) = fork(p, tip, q, distance) else {
            continue;
        };
        m.spend(k, 1);
        let slot = runs.iter().position(|r| &r.net == k).unwrap();
        let Some(mut next) = trim(&runs[slot], &fans[&i], &fans[&j]) else {
            continue;
        };
        let mut branch = Run {
            net: k.clone(),
            ..Default::default()
        };
        append(&mut branch, p, s, l);
        append(&mut branch, s, c, l);
        append(&mut branch, c, q, l);
        if next.vias.iter().any(|v| {
            branch.lines.iter().any(|&(x, y, _)| {
                Shape::circle(v.at, v.land).clearance(Shape::stroke(x, y, b.d.line))
                    < f64::from(b.spacing(k))
            })
        }) {
            continue;
        }
        next.lines.extend(branch.lines);
        next.lines.push((s, tip, l));
        // One through barrel is gone. Even ignoring all copper thickness,
        // the sum of drawn centre lines plus drilled height must decrease.
        // This is a length bound, not a claim about high-frequency loss.
        let extra = next.length() - runs[slot].length();
        let height: i64 = b.d.dielectric.iter().copied().map(i64::from).sum();
        if next.vias.len() + 1 != runs[slot].vias.len()
            || fans[&j].vias[0].last != b.n()
            || extra >= height
        {
            continue;
        }
        let old = std::mem::replace(&mut runs[slot], next);
        if !b.verify(runs).is_ok_and(|q| q.is_empty()) {
            runs[slot] = old;
            continue;
        }
        taken.insert(k.clone());
        proof.push(
            json!({"net":k,"start":src.id,"end":end.id,"join":s,"corner":c,"tap":tip,"layer":l,
                "prior":old,"added_planar_um":extra,"removed_height_min_um":height}),
        );
    }
    proof
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn split_stays_between_source_and_via() {
        let p = Pt(0, 0);
        assert_eq!(
            fork(p, Pt(900, 0), Pt(1200, 500), 350),
            Some((Pt(550, 0), Pt(550, 500)))
        );
        assert_eq!(
            fork(p, Pt(0, -900), Pt(600, -1200), 350),
            Some((Pt(0, -550), Pt(600, -550)))
        );
        assert_eq!(fork(p, Pt(300, 0), Pt(400, 300), 300), None);
        assert_eq!(fork(p, Pt(900, 0), Pt(-400, 100), 300), None);
        assert_eq!(fork(p, Pt(900, 0), Pt(1500, 0), 300), None);
    }
}
