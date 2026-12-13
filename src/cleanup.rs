//! Bounded topology-preserving cleanup and length compensation.
use crate::model::*;
use std::collections::BTreeMap;

fn contains(a: Pt, b: Pt, x: Pt) -> bool {
    Shape::stroke(a, b, 0).touches(Shape::circle(x, 0))
}
pub fn prune(b: &Board, n: &str, r: &mut Route) -> usize {
    let initial = r.lines.len();
    let pinned = |p: Pt| {
        r.vias.contains(&p)
            || b.nets[n]
                .iter()
                .any(|&i| b.pads[i].entry(b.rules.grid) == p)
    };
    // Never collapse a branch point, grid entry or bypass measurement node.
    for _ in 0..initial {
        let mut changed = false;
        'parts: for (i, &(a, z, l)) in r.lines.iter().enumerate() {
            for (p, tail) in [(a, z), (z, a)] {
                if pinned(p) {
                    continue;
                }
                let mut adj = r
                    .lines
                    .iter()
                    .enumerate()
                    .filter(|(j, (u, v, k))| i != *j && *k == l && contains(*u, *v, p));
                let Some((j, &(u, v, _))) = adj.next() else {
                    if r.lines.iter().enumerate().any(|(j, (x, y, k))| {
                        j != i
                            && *k == l
                            && [*x, *y].iter().any(|&t| t != tail && contains(a, z, t))
                    }) || b.nets[n].iter().any(|&j| {
                        let t = b.pads[j].entry(b.rules.grid);
                        t != tail && contains(a, z, t)
                    }) || r.vias.iter().any(|&t| t != tail && contains(a, z, t))
                    {
                        continue;
                    }
                    r.lines.remove(i);
                    changed = true;
                    break 'parts;
                };
                if adj.next().is_some() || !(u == p || v == p) {
                    continue;
                }
                let far = if u == p { v } else { u };
                if far == tail {
                    r.lines.remove(i);
                    changed = true;
                    break 'parts;
                }
                let Pt(x, y) = tail.minus(p);
                let Pt(s, t) = p.minus(far);
                if x.signum() == s.signum() && y.signum() == t.signum() {
                    r.lines[i] = (tail, far, l);
                    r.lines.remove(j);
                    changed = true;
                    break 'parts;
                }
            }
        }
        if !changed {
            break;
        }
    }
    initial - r.lines.len()
}
pub fn compensate(b: &Board, routes: &mut BTreeMap<String, Route>, work: &mut Work) {
    let g = b.rules.grid;
    for (names, limit, pair, weight) in b.constraints.groups() {
        let longest = names.iter().map(|n| routes[n].length()).max().unwrap();
        for n in names {
            let r = &routes[n];
            let extra = longest - r.length() - limit;
            if extra <= 0 || b.nets[n].len() != 2 || b.electrical.links.iter().any(|p| p.rail == *n)
            {
                continue;
            }
            let mut proposal = None;
            let h = ((extra + 2 * g - 1) / (2 * g)) * g;
            if h > 10000 {
                continue;
            }
            let mut runs = (0..r.lines.len()).collect::<Vec<_>>();
            runs.sort_by_key(|&i| std::cmp::Reverse(r.lines[i].0.taxicab(r.lines[i].1)));
            'find: for i in runs {
                let (a, z, l) = r.lines[i];
                let Pt(dx, dy) = z.minus(a);
                if dx != 0 && dy != 0 {
                    continue;
                }
                let w = b.width_on(n, l);
                let gap = b.gap_on(n, l);
                let pitch = (w + gap + g - 1) / g * g;
                let span = dx.abs() + dy.abs();
                if span < 3 * pitch {
                    continue;
                }
                let step = Pt(dx.signum(), dy.signum());
                let offset = |p: Pt, d| p.plus(Pt(step.0 * d, step.1 * d));
                for side in [-1, 1] {
                    'try_offset: for x in [pitch, ((span - pitch) / 2 / g) * g, span - 2 * pitch] {
                        let start = offset(a, x);
                        let end = offset(start, pitch);
                        let off = Pt(-step.1 * h * side, step.0 * h * side);
                        let pts = [a, start, start.plus(off), end.plus(off), end, z];
                        let lines = pts.windows(2).map(|v| (v[0], v[1], l)).collect::<Vec<_>>();
                        for &(p, q, _) in &lines[1..4] {
                            let shape = Shape::stroke(p, q, w);
                            if !shape.inside(b.size, b.rules.edge)
                                || b.constraints.blocked(shape, false)
                                || b.pads.iter().any(|t| {
                                    overlaps(l, t.layers())
                                        && shape.too_close(t.shape(), gap.max(b.gap_on(&t.net, l)))
                                })
                                || routes.iter().any(|(m, t)| {
                                    m != n
                                        && t.copper(b, m).any(|(s, k)| {
                                            overlaps(k, l)
                                                && shape.too_close(s, gap.max(b.gap_on(m, l)))
                                        })
                                })
                                || r.lines.iter().enumerate().any(|(j, &(u, v, k))| {
                                    j != i && k == l && shape.too_close(Shape::stroke(u, v, w), gap)
                                })
                                || r.vias
                                    .iter()
                                    .any(|&v| shape.too_close(Shape::circle(v, b.rules.via), gap))
                            {
                                continue 'try_offset;
                            }
                        }
                        let mut new = r.clone();
                        new.lines.splice(i..=i, lines);
                        if (new.length() - longest).abs() > limit {
                            continue;
                        }
                        if let Some(d) = pair {
                            let partner = &routes[names.iter().find(|m| *m != n).unwrap()];
                            if !crate::constraints::covered(&new, partner, d)
                                || !crate::constraints::covered(partner, &new, d)
                            {
                                continue;
                            }
                        }
                        proposal = Some(new);
                        break 'find;
                    }
                }
            }
            if let Some(new) = proposal {
                let prior = b.constraints.evaluate(routes);
                let old = routes.insert(n.clone(), new).unwrap();
                let valid = match (prior, b.constraints.evaluate(routes)) {
                    (Ok((cost, _)), Ok((next, _))) => next < cost,
                    (Err(_), _) => weight == 0,
                    _ => false,
                };
                if valid {
                    work.improved += 1;
                    work.rerouted.push(n.clone())
                } else {
                    routes.insert(n.clone(), old);
                }
            }
        }
    }
}
