//! Single-layer array evacuation when a mechanical annulus cannot fit
//! between the lands. Mid-edges carry one track. Two opposite corners
//! may both turn, but orthogonal straight crossings share a central slot.
use super::*;

type Pos = (i32, i32);
pub(in crate::hdi::route) fn fan(b: &Board, budget: usize) -> Option<(usize, Map<usize, Run>)> {
    let first = b.pins.iter().find(|p| p.array)?;
    let name = first.id.rsplit_once('.')?.0;
    let layer = first.l;
    let pad = first.shape().radius;
    let window = first.land.as_ref()?.mask;
    if window.0 != window.1 {
        return None;
    }
    let [_, _, land] = b.d.through_um?;
    let mut xs = Set::new();
    let mut ys = Set::new();
    let mut live = Map::new();
    let mut all = Set::new();
    for (i, p) in b.pins.iter().enumerate().filter(|(_, p)| p.array) {
        if p.l != layer
            || p.shape().radius != pad
            || p.land.as_ref()?.mask != window
            || pad <= 0
            || p.id.rsplit_once('.')?.0 != name
            || !all.insert(p.at)
        {
            return None;
        }
        xs.insert(p.at.0);
        ys.insert(p.at.1);
        if !p.net.is_empty() {
            if b.width(&p.net) != b.d.line || b.spacing(&p.net) != b.d.gap {
                return None;
            }
            live.insert(p.at, i);
        }
    }
    let x = *xs.first()?;
    let y = *ys.first()?;
    let pitch = *xs.iter().nth(1)? - x;
    let (n, m) = (xs.len() as i32, ys.len() as i32);
    let half = pitch / 2;
    let r = pad + b.d.gap + (b.d.line + 1) / 2;
    // Test the nearest four *foreign* lands at a cell centre. Copper,
    // via-land against mask, and opening against opening are independent.
    let mut required = (2 * pad + land + 2 * b.d.gap).max(window.0 + land + 2 * b.proc.mask_bridge);
    if let Some(open) = b.d.rules.through_opening_um {
        required = required.max(window.0 + open + 2 * b.mask_dam());
    }
    if live.is_empty()
        || m < 2
        || n < 2
        || xs.len() * ys.len() != all.len()
        || xs.last()? - x != pitch * (n - 1)
        || ys.last()? - y != pitch * (m - 1)
        || pitch % 2 != 0
        || r > half
        || 2 * i64::from(pitch).pow(2) >= i64::from(required).pow(2)
        || all
            .iter()
            .any(|p| (p.0 - x) % pitch != 0 || (p.1 - y) % pitch != 0)
    {
        return None;
    }
    let mut g = Graph::new(budget);
    let mut points = Map::new();
    let mut terminals = vec![];
    let mut units = Map::new();
    let edge = |(x, y): Pos| x == 0 || x == 2 * (n - 1) || y == 0 || y == 2 * (m - 1);
    for x in 0..=2 * (n - 1) {
        for y in 0..=2 * (m - 1) {
            if (x + y) % 2 == 0 {
                continue;
            }
            let a = g.node();
            let b = g.node();
            g.link(a, b);
            units.insert((x, y), (a, b));
            points.insert(a, (x, y));
            if edge((x, y)) {
                g.link(b, 1);
            }
        }
    }
    for (p, id) in live {
        let s = g.node();
        g.link(0, s);
        terminals.push((id, s));
        let a = g.node();
        g.link(s, a);
        let (i, j) = ((p.0 - x) / half, (p.1 - y) / half);
        points.insert(a, (i, j));
        if edge((i, j)) {
            g.link(a, 1);
            continue;
        }
        for z in [(i - 1, j), (i + 1, j), (i, j - 1), (i, j + 1)] {
            if let Some(&(b, _)) = units.get(&z) {
                g.link(a, b)
            }
        }
    }
    for x in 0..n - 1 {
        for y in 0..m - 1 {
            let (i, j) = (2 * x + 1, 2 * y + 1);
            let a = g.node();
            let b = g.node();
            g.link(a, b);
            let sides = [(i - 1, j), (i, j - 1), (i + 1, j), (i, j + 1)];
            for t in 0..4 {
                if let Some(&(enter, exit)) = units.get(&sides[t]) {
                    for z in [sides[(t + 1) % 4], sides[(t + 3) % 4]] {
                        if let Some(&(v, _)) = units.get(&z) {
                            g.link(exit, v)
                        }
                    }
                    g.link(exit, a);
                    g.link(b, enter);
                }
            }
        }
    }
    g.assign();

    let at = |(i, j): Pos| Pt(x + half * i, y + half * j);
    let cut = (2 * i64::from(half).pow(2)).isqrt() as i32 + 1 - half;
    let mut paths = Map::new();
    for (id, term) in terminals {
        let mut v = term;
        let mut raw = vec![];
        while let Some(next) = g.next(v) {
            if let Some(&p) = points.get(&next) {
                raw.push(p)
            }
            v = next;
        }
        if v != 1 {
            continue;
        }
        let mut chain = vec![];
        let mut append = |q: Pt| {
            let n = chain.len();
            if n > 1 && chain[n - 2] == q {
                chain.pop();
            } else if chain.last() != Some(&q) {
                chain.push(q);
            }
        };
        append(b.pins[id].at);
        for w in raw.windows(2) {
            let [(i, j), (u, v)] = [w[0], w[1]];
            let a = at((i, j));
            let z = at((u, v));
            let (dx, dy) = (u - i, v - j);
            if dx != 0 && dy != 0 {
                let (fx, fy) = (dx * cut, dy * cut);
                if i % 2 != 0 {
                    append(Pt(a.0, a.1 + fy));
                    append(Pt(z.0 - fx, z.1));
                } else {
                    append(Pt(a.0 + fx, a.1));
                    append(Pt(z.0, z.1 - fy));
                }
            }
            append(z);
        }
        let (i, j) = *raw.last()?;
        let (dx, dy) = if i == 0 {
            (-1, 0)
        } else if i == 2 * n - 2 {
            (1, 0)
        } else if j == 0 {
            (0, -1)
        } else {
            (0, 1)
        };
        append(at((i + dx, j + dy)));
        let mut run = Run {
            net: b.pins[id].net.clone(),
            ..Run::default()
        };
        for w in chain.windows(2) {
            line(&mut run, w[0], w[1], layer);
        }
        paths.insert(id, run);
    }
    Some((g.work, paths))
}

mod radial;
use radial::{Limits, stagger};

pub(in crate::hdi::route) fn rows(
    b: &Board,
    paths: &Map<usize, Run>,
    phase: usize,
) -> Option<Map<usize, Run>> {
    type Port = (i32, i32, usize); // tangent, normal, pin
    let mut groups: Map<Pos, Vec<Port>> = Map::new();
    for (&i, r) in paths {
        let &(a, p, _) = r.lines.last()?;
        let (nx, ny) = ((p.0 - a.0).signum(), (p.1 - a.1).signum());
        if nx.abs() + ny.abs() != 1 {
            return None;
        }
        let (t, u) = if nx == 0 { (p.0, p.1) } else { (p.1, p.0) };
        groups.entry((nx, ny)).or_default().push((t, u, i));
    }
    let mut proposal = paths.clone();
    let g = b.d.gap;
    let via = b.via(Pt(0, 0), None);
    for (index, ((nx, ny), mut list)) in groups.into_iter().enumerate() {
        list.sort_unstable();
        let ports = list.iter().map(|v| v.0).collect::<Vec<_>>();
        let u = list[0].1;
        let exterior = list
            .iter()
            .map(|&(_, _, i)| {
                let pin = &b.pins[i];
                let p = paths[&i].lines.last().unwrap().1;
                b.bodies
                    .iter()
                    .filter(|(s, l)| *l == pin.l && s.touches(pin.shape()))
                    .map(|(s, _)| match (nx, ny) {
                        (-1, 0) => p.0 - s.lo.0,
                        (1, 0) => s.hi.0 - p.0,
                        (0, -1) => p.1 - s.lo.1,
                        _ => s.hi.1 - p.1,
                    })
                    .max()
                    .unwrap_or(0)
            })
            .max()?
            .max(0);
        let limits = Limits {
            line_line: b.d.line + g,
            via_line: (via.land + b.d.line + 1) / 2 + g,
            via_via: (via.anti + b.plane_web())
                .max(via.land + g)
                .max(via.tool + b.proc.hole_gap + b.d.rules.drill_reserve_um.unwrap_or(0)),
            grid: b.d.grid,
            minimum_depth: exterior,
        };
        let lanes = stagger(&ports, limits, phase & (1 << index) != 0, 0)?;
        for ((_, s, i), lane) in list.into_iter().zip(lanes) {
            if s != u {
                return None;
            }
            let r = proposal.get_mut(&i)?;
            let ps = lane.vertices().map(|(t, d)| {
                if nx == 0 {
                    Pt(t, u + d * ny)
                } else {
                    Pt(u + d * nx, t)
                }
            });
            let pin = &b.pins[i];
            if r.lines.last()?.1 != ps[0] {
                return None;
            }
            for v in ps.windows(2) {
                line(r, v[0], v[1], pin.l);
            }
            r.vias.push(b.via(ps[2], None));
        }
    }
    Some(proposal)
}

#[cfg(test)]
mod radial_cases;
