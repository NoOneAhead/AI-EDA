//! Fan small-pitch rows as a group before committing low-current branches.
//! A common single-pad exit can otherwise obstruct both of its neighbours.
use super::*;

fn compatible(b: &Board, a: &Run, z: &Run) -> bool {
    let av = &a.vias[0];
    let zv = &z.vias[0];
    if !b.compatible(av, zv)
        || av.at.d2(zv.at) < i64::from((av.anti + zv.anti) / 2 + b.proc.min_line).pow(2)
    {
        return false;
    }
    if a.net == z.net {
        return true;
    }
    let gap = b.spacing(&a.net).max(b.spacing(&z.net));
    for (u, v) in [(a, z), (z, a)] {
        let q = &v.vias[0];
        for &(x, y, l) in &u.lines {
            let seg = Shape::stroke(x, y, b.d.line);
            if seg.too_close(Shape::circle(q.at, q.land), gap)
                || v.lines
                    .iter()
                    .any(|&(r, s, h)| h == l && seg.too_close(Shape::stroke(r, s, b.d.line), gap))
            {
                return false;
            }
        }
    }
    true
}

fn choose<'a>(
    b: &Board,
    pool: &'a [(usize, Vec<Run>)],
    m: &mut Meter,
    chosen: &mut Vec<&'a Run>,
    fuel: &mut usize,
) -> bool {
    let Some((_, options)) = pool.get(chosen.len()) else {
        return true;
    };
    for r in options {
        if *fuel == 0 || !tick(m, &r.net) {
            return false;
        }
        *fuel -= 1;
        if !chosen.iter().all(|s| compatible(b, s, r)) {
            continue;
        }
        chosen.push(r);
        if choose(b, pool, m, chosen, fuel) {
            return true;
        }
        chosen.pop();
    }
    false
}

fn options(w: &World, p: &Pin, center: Pt, vertical: bool, m: &mut Meter) -> Vec<Run> {
    let b = w.b;
    let k = &p.net;
    let land = p.land.as_ref().unwrap();
    let v = b.via(p.at, None);
    let turn = |Pt(x, y)| if vertical { Pt(y, x) } else { Pt(x, y) };
    let Pt(dx, dy) = turn(p.at.minus(center));
    let Pt(sx, sy) = turn(land.size);
    let spacing = b.spacing(k);
    let lead = sy / 2 + spacing + v.land / 2;
    let step = (v.anti + b.proc.min_line + 49) / 50 * 50;
    let mut points = vec![];
    for sign in [-1, 1] {
        points.push((0, Pt(sign * (sx / 2 + spacing + v.land / 2), 0)));
    }
    for stripe in 0..=4 {
        for d in -4..=4 {
            let x = step * d / 4;
            let y = (lead + stripe * step / 2) * dy.signum();
            let cost = lead
                + stripe * step / 2
                + x.abs() / 2
                + if dx.signum() * d.signum() < 0 {
                    step
                } else {
                    0
                };
            points.push((cost, Pt(x, y)));
        }
    }
    points.sort_unstable();
    let mut list = vec![];
    for (_, q) in points {
        if !tick(m, k) {
            break;
        }
        let at = p.at.plus(turn(q));
        let via = b.via(at, None);
        if !w.drill(k, &via) || b.validate(&via).is_err() {
            continue;
        }
        let space = q.0.abs().min((q.1.abs() - sy / 2).max(0));
        let start = p.at.plus(turn(Pt(0, q.1 - q.1.signum() * space)));
        let end = start.plus(turn(Pt(q.0.signum() * space, q.1.signum() * space)));
        let mut route = Run {
            net: k.clone(),
            vias: vec![via],
            ..Run::default()
        };
        append(&mut route, p.at, start, p.l);
        append(&mut route, start, end, p.l);
        append(&mut route, end, at, p.l);
        if route
            .lines
            .iter()
            .all(|&(a, z, l)| w.clear(k, Shape::stroke(a, z, b.d.line), l))
        {
            list.push(route);
        }
    }
    list
}
pub(super) fn plan(
    b: &Board,
    fixed: &[Run],
    reserved: &Set<String>,
    m: &mut Meter,
) -> Res<Map<usize, Run>> {
    let mut w = replay(b, fixed)?;
    let mut fans = Map::new();
    let mut rows = Map::new();
    let owners =
        b.d.parts
            .iter()
            .map(|a| (a.id.as_str(), a.at))
            .collect::<Map<_, _>>();
    for (i, p) in b.pins.iter().enumerate() {
        let land = p.land.as_ref().unwrap();
        if p.array
            || p.net.is_empty()
            || reserved.contains(&p.net)
            || bus::fixed(p)
            || land.size.0 == land.size.1
        {
            continue;
        }
        let Some((owner, _)) = p.id.rsplit_once('.') else {
            continue;
        };
        let vertical = land.size.0 > land.size.1;
        let row = if vertical { p.at.0 } else { p.at.1 };
        rows.entry((owner, p.l, vertical, row))
            .or_insert_with(Vec::new)
            .push(i);
    }
    for ((id, _, vertical, _), ids) in rows {
        if !(2..=12).contains(&ids.len()) {
            continue;
        }
        let Some(&center) = owners.get(id) else {
            continue;
        };
        let via = b.via(center, None);
        if !ids.iter().enumerate().any(|(j, &i)| {
            ids[..j]
                .iter()
                .any(|&u| b.pins[i].at.taxicab(b.pins[u].at) < via.anti + b.proc.min_line)
        }) {
            continue;
        }
        let mut pool = ids
            .iter()
            .map(|&i| (i, options(&w, &b.pins[i], center, vertical, m)))
            .collect::<Vec<_>>();
        pool.sort_by_key(|(i, opts)| (opts.len(), Reverse(center.d2(b.pins[*i].at))));
        let mut chosen = vec![];
        if choose(b, &pool, m, &mut chosen, &mut 3200) {
            for ((i, _), r) in pool.iter().zip(chosen) {
                w.insert(r)?;
                fans.insert(*i, r.clone());
            }
        }
    }
    Ok(fans)
}
