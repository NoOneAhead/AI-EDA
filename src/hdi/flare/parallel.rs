//! Add one parallel, two-sided path between a hot power terminal and
//! an existing barrel of its rail. No dead-end vias or floating islands.
use super::*;

pub(in crate::hdi) fn reinforce(b: &Board, runs: &mut [Run], cond: &Value) -> V {
    let powers: Map<String, f64> = parse(&cond["watts"])?;
    let w = route::replay(b, runs)?;
    let mut hot = b
        .pins
        .iter()
        .filter_map(|p| {
            let watts = *powers.get(&p.id)?;
            (watts > 0.
                && p.l == 1
                && p.land.as_ref()?.pth_um.is_none()
                && b.d.rules.width_um.contains_key(&p.net)
                && b.plane(&p.net).is_none()
                && !b.d.locked.contains(&p.net))
            .then_some((watts, p))
        })
        .collect::<Vec<_>>();
    hot.sort_by(|a, b| b.0.total_cmp(&a.0));
    for (watts, p) in hot.into_iter().take(12) {
        let Some(i) = runs.iter().position(|r| r.net == p.net) else {
            continue;
        };
        let r = &runs[i];
        let n = b.n();
        let width = b.width(&p.net);
        let mut targets = r
            .vias
            .iter()
            .filter(|v| v.layers().contains(&n) && !v.nfp.contains(&n))
            .map(|v| v.at)
            .filter(|at| p.at.d2(*at) <= 12_000_i64.pow(2))
            .collect::<Vec<_>>();
        targets.sort_by_key(|at| p.at.d2(*at));
        if targets.is_empty() {
            continue;
        }
        let mut best = None;
        for k in 1..=2200 / b.d.grid {
            for (dx, dy) in [
                (1, 0),
                (0, 1),
                (-1, 0),
                (0, -1),
                (1, 1),
                (1, -1),
                (-1, 1),
                (-1, -1),
            ] {
                let a = p.at.plus(Pt(k * dx * b.d.grid, k * dy * b.d.grid));
                let len = p.at.d2(a);
                let front = Shape::stroke(p.at, a, width);
                if len > 2200_i64.pow(2)
                    || !w.clear(&p.net, front, p.l)
                    || !w.drill(&p.net, &b.via(a, None))
                {
                    continue;
                }
                if r.lines.iter().any(|&(u, t, l)| {
                    l == p.l && {
                        let (s, z) = if t == p.at { (t, u) } else { (u, t) };
                        if s == p.at {
                            let d = z.minus(s);
                            (dx, dy) == (d.0.signum(), d.1.signum())
                        } else {
                            front.touches(Shape::stroke(s, z, width))
                        }
                    }
                }) {
                    continue;
                }
                for &z in targets.iter().take(4) {
                    let d = z.minus(a);
                    let m = d.0.abs().min(d.1.abs());
                    let corner = Pt(m * d.0.signum(), m * d.1.signum());
                    for t in [a.plus(corner), z.minus(corner), Pt(z.0, a.1), Pt(a.0, z.1)] {
                        let safe = |u: Pt, v: Pt| {
                            if u == v {
                                return true;
                            }
                            let s = Shape::stroke(u, v, width);
                            w.clear(&p.net, s, n)
                                && !r.lines.iter().any(|&(a, b, l)| {
                                    l == n
                                        && a != z
                                        && b != z
                                        && s.touches(Shape::stroke(a, b, width))
                                })
                        };
                        if safe(a, t) && safe(t, z) {
                            let cost = (len, a.taxicab(t) + t.taxicab(z), a, t, z);
                            if best.is_none_or(|old| cost < old) {
                                best = Some(cost);
                            }
                        }
                    }
                }
            }
        }
        let Some((_, _, a, t, z)) = best else {
            continue;
        };
        let mut proposal = r.clone();
        proposal.lines.push((p.at, a, p.l));
        proposal.vias.push(b.via(a, None));
        for (start, end) in [(a, t), (t, z)] {
            if start != end {
                let mut size = width;
                for s in [1000, 750, 500, 350] {
                    if s > width && w.clear(&p.net, Shape::stroke(start, end, s), n) {
                        size = s;
                        break;
                    }
                }
                if size != width {
                    proposal.width_um.insert(proposal.lines.len(), size);
                }
                proposal.lines.push((start, end, n));
            }
        }
        let before = std::mem::replace(&mut runs[i], proposal);
        if b.verify(runs).is_ok_and(|open| open.is_empty()) {
            return Ok(json!({"pin":p.id,"net":p.net,"via":a,"to":z,"corner":t,"watts":watts}));
        }
        runs[i] = before;
    }
    Err("E_SPREAD no clear parallel path".into())
}
