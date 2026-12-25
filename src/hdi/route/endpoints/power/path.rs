//! Prefer direct motion on the component layer. A failed face join may
//! change layer only through a complete parallel bank at each SMT end.
use super::*;
#[derive(Clone, Copy)]
struct Tip<'a> {
    pin: &'a Pin,
    at: Pt,
    pth: bool,
}

fn escape<'a>(w: &World, p: &'a Pin, limit: i32, m: &mut Meter, r: &mut Run) -> Option<Tip<'a>> {
    let k = &p.net;
    let d = w.b.width(k);
    let pth = p.land.as_ref()?.pth_um.is_some();
    if !tick(m, k) {
        return None;
    }
    if w.clear(k, Shape::circle(p.at, d), p.l) {
        return Some(Tip {
            pin: p,
            at: p.at,
            pth,
        });
    }
    if pth {
        return None;
    }
    let step = w.b.d.grid.clamp(50, 200);
    for mul in 1..=(limit + step - 1) / step {
        let radius = (step * mul).min(limit);
        for dir in [Pt(radius, 0), Pt(radius, radius)] {
            for rot in [0, 90, 180, 270] {
                let at = p.at.plus(dir.rotate(rot));
                if !tick(m, k) {
                    return None;
                }
                if p.at.d2(at) > i64::from(limit).pow(2) || !w.clear(k, Shape::circle(at, d), p.l) {
                    continue;
                }
                // Keep the largest legal even neck, bounded below by half the trunk.
                let mut lo = ((d + 3) / 4).max(w.b.d.line / 2);
                let mut hi = d / 2;
                let mut legal = None;
                while lo <= hi {
                    if !tick(m, k) {
                        return None;
                    }
                    let half = (lo + hi) / 2;
                    if w.clear(k, Shape::stroke(p.at, at, 2 * half), p.l) {
                        legal = Some(2 * half);
                        lo = half + 1;
                    } else {
                        hi = half - 1;
                    }
                }
                if let Some(width) = legal {
                    r.width_um.insert(r.lines.len(), width);
                    r.lines.push((p.at, at, p.l));
                    return Some(Tip {
                        pin: p,
                        at,
                        pth: false,
                    });
                }
            }
        }
    }
    None
}
fn piece(k: &str) -> Run {
    Run {
        net: k.into(),
        ..Run::default()
    }
}
pub(in crate::hdi::route::endpoints) fn direct(
    w: &World,
    k: &str,
    a: Pt,
    z: Pt,
    l: usize,
    width: i32,
    m: &mut Meter,
) -> Option<Run> {
    let Pt(x, y) = z.minus(a);
    let h = x.abs().min(y.abs());
    let d = Pt(h * x.signum(), h * y.signum());
    for elbow in [a.plus(d), z.minus(d), Pt(a.0, z.1), Pt(z.0, a.1)] {
        if !tick(m, k) {
            break;
        }
        let mut r = piece(k);
        append(&mut r, a, elbow, l);
        append(&mut r, elbow, z, l);
        if r.lines
            .iter()
            .all(|&(p, q, l)| w.clear(k, Shape::stroke(p, q, width), l))
        {
            return Some(r);
        }
        if h == 0 || x.abs() == y.abs() {
            break;
        }
    }
    None
}
fn detour(
    w: &World,
    k: &str,
    a: Pt,
    z: Pt,
    rule: (usize, i32, usize),
    m: &mut Meter,
) -> Option<Run> {
    let (l, width, quota) = rule;
    let size = m.left(k).min(quota);
    if size == 0 {
        return None;
    }
    let mut remaining = size;
    let route = linked(
        w,
        k,
        a,
        z,
        (l, true, width),
        &mut remaining,
        &mut Map::new(),
    );
    m.spend(k, size - remaining);
    route
}
fn spaced(b: &Board, v: &Via, t: &Via) -> bool {
    v.at.d2(t.at) >= i64::from((v.anti + t.anti) / 2 + b.proc.min_line).pow(2) && b.compatible(v, t)
}
fn portal(
    w: &World,
    tips: &[Tip],
    p: &PathSpec,
    dest: Option<usize>,
    other: &[Via],
    m: &mut Meter,
) -> Option<(Run, Pt)> {
    let k = &p.net;
    let b = w.b;
    let line = b.width(k);
    if let Some(t) = tips.iter().find(|t| t.pth) {
        return Some((piece(k), t.at));
    }
    let mut candidates = vec![];
    let via = b.via(tips[0].at, None);
    let step = (via.anti + b.proc.min_line + 49) / 50 * 50;
    // Candidate rows outside the actual solder and land envelopes.
    for (i, t) in tips.iter().enumerate() {
        let land = t.pin.land.as_ref()?;
        let offset =
            |a: i32, z: i32| (a / 2 + b.proc.mask_bridge).max(z / 2 + b.d.gap) + via.land / 2;
        let x = offset(land.mask.0, land.size.0);
        let y = offset(land.mask.1, land.size.1);
        for add in [0, step / 2, step, step * 2, step * 3] {
            for sign in [-1, 1] {
                for mul in -3..=3 {
                    for delta in [
                        Pt((x + add) * sign, mul * step),
                        Pt(mul * step, (y + add) * sign),
                    ] {
                        let at = t.pin.at.plus(delta);
                        candidates.push((t.at.d2(at), i, at));
                    }
                }
            }
        }
    }
    candidates.sort_unstable();
    let mut result = piece(k);
    let mut root = None;
    for (_, i, at) in candidates {
        if !tick(m, k) {
            return None;
        }
        let t = tips[i];
        let v = b.via(at, None);
        if !result.vias.iter().chain(other).all(|u| spaced(b, &v, u))
            || b.validate(&v).is_err()
            || !w.drill(k, &v)
        {
            continue;
        }
        let Some(launch) = direct(w, k, t.at, at, t.pin.l, line, m) else {
            continue;
        };
        if let (Some(l), Some(center)) = (dest, root) {
            let Some(join) = direct(w, k, at, center, l, line, m) else {
                continue;
            };
            merge(&mut result, join);
        }
        root.get_or_insert(at);
        merge(&mut result, launch);
        result.vias.push(v);
        if result.vias.len() == p.vias {
            return Some((result, root?));
        }
    }
    None
}
fn join(w: &World, a: Tip, z: Tip, p: &PathSpec, m: &mut Meter) -> Option<Run> {
    let k = &p.net;
    let width = w.b.width(k);
    let mut layers = (1..=w.b.n())
        .filter(|i| !w.b.d.planes.contains_key(i))
        .collect::<Vec<_>>();
    layers.sort_by_key(|&l| (![a.pin.l, z.pin.l].contains(&l), l == w.b.n(), l));
    let available = |l: usize| (a.pth || a.pin.l == l) && (z.pth || z.pin.l == l);
    for &l in layers.iter().filter(|&&l| available(l)) {
        if let Some(r) = direct(w, k, a.at, z.at, l, width, m)
            .or_else(|| detour(w, k, a.at, z.at, (l, width, 1800), m))
        {
            return Some(r);
        }
    }
    for l in layers.into_iter().filter(|&l| !available(l)) {
        let access = |t: Tip, other: &[Via], m: &mut Meter| {
            if l == t.pin.l || t.pth {
                Some((piece(k), t.at))
            } else {
                portal(w, &[t], p, Some(l), other, m)
            }
        };
        let Some((mut a_run, src)) = access(a, &[], m) else {
            continue;
        };
        let Some((z_run, dst)) = access(z, &a_run.vias, m) else {
            continue;
        };
        if let Some(trunk) = direct(w, k, src, dst, l, width, m)
            .or_else(|| detour(w, k, src, dst, (l, width, 2000), m))
        {
            merge(&mut a_run, trunk);
            merge(&mut a_run, z_run);
            return Some(a_run);
        }
    }
    None
}
fn owner(p: &Pin) -> &str {
    p.id.rsplit_once('.').map_or(&p.id, |x| x.0)
}
pub(super) fn trunk(b: &Board, fixed: &[Run], p: &PathSpec, limit: i32, m: &mut Meter) -> Res<Run> {
    let k = &p.net;
    let mut w = replay(b, fixed)?;
    let mut route = piece(k);
    let mut tips = vec![];
    for pin in p.pins(b) {
        let t = escape(&w, pin, limit, m, &mut route)
            .ok_or_else(|| format!("power escape {} remaining {}", pin.id, m.left(k)))?;
        tips.push(t);
    }
    let plane = b.plane(k).is_some();
    while !tips.is_empty() {
        let mut tree = vec![tips.remove(0)];
        loop {
            let mut options = vec![];
            for (i, &t) in tree.iter().enumerate() {
                for (j, q) in tips.iter().enumerate() {
                    let same = owner(t.pin) == owner(q.pin);
                    if !plane || same {
                        options.push((!same, t.at.d2(q.at), i, j));
                    }
                }
            }
            if options.is_empty() {
                break;
            }
            options.sort_unstable();
            let mut step = None;
            for (_, _, i, j) in options {
                if let Some(r) = join(&w, tree[i], tips[j], p, m) {
                    step = Some((r, j));
                    break;
                }
                if m.left(k) == 0 {
                    break;
                }
            }
            let (r, j) = step.ok_or_else(|| {
                format!(
                    "power trunk from {} remaining {}",
                    tree[0].pin.id,
                    m.left(k)
                )
            })?;
            w.insert(&r)?;
            merge(&mut route, r);
            tree.push(tips.remove(j));
        }
        if plane {
            let (bank, _) = portal(&w, &tree, p, None, &[], m)
                .ok_or_else(|| format!("power bank {} remaining {}", tree[0].pin.id, m.left(k)))?;
            w.insert(&bank)?;
            merge(&mut route, bank);
        }
    }
    Ok(route)
}

fn tap(w: &World, p: &Pin, m: &mut Meter) -> Option<Run> {
    let k = &p.net;
    if !tick(m, k) {
        return None;
    }
    if bus::fixed(p) {
        return Some(piece(k));
    }
    let share = m.left(k).min(36);
    let mut fuel = share;
    let near = bus::share(w, p, &mut fuel);
    m.spend(k, share - fuel);
    if near.as_ref().is_some_and(|r| r.length() <= 2500) {
        return near;
    }
    let size = m.left(k).min(1800);
    let mut fuel = size;
    let result = bus::mixed::short_tap(w, p, &mut fuel)
        .or_else(|| breakout(w, p, None, &mut fuel, true, false));
    m.spend(k, size - fuel);
    result.or(near)
}
fn auxiliary(w: &World, p: &Pin, route: &Run, spec: &PathSpec, m: &mut Meter) -> Option<Run> {
    let b = w.b;
    let k = &p.net;
    if b.plane(k).is_some() {
        return tap(w, p, m);
    }
    let mut ends = spec
        .pins(b)
        .into_iter()
        .filter(|t| t.l == p.l || bus::fixed(t))
        .map(|t| t.at)
        .chain(
            route
                .lines
                .iter()
                .filter(|s| s.2 == p.l)
                .flat_map(|s| [s.0, s.1]),
        )
        .collect::<Vec<_>>();
    ends.sort_by_key(|a| (p.at.d2(*a), *a));
    ends.dedup();
    for &z in ends.iter().take(15) {
        if let Some(r) = direct(w, k, p.at, z, p.l, b.d.line, m) {
            return Some(r);
        }
    }
    for &z in ends.iter().take(3) {
        if let Some(r) = detour(w, k, p.at, z, (p.l, b.d.line, 1000), m) {
            return Some(r);
        }
    }
    let mut r = tap(w, p, m)?;
    if r.vias.is_empty() {
        return Some(r);
    }
    let src = r.vias[0].at;
    for v in &route.vias {
        for l in (1..=b.n()).filter(|l| !b.d.planes.contains_key(l)) {
            if let Some(s) = direct(w, k, src, v.at, l, b.d.line, m) {
                merge(&mut r, s);
                return Some(r);
            }
        }
    }
    None
}
pub(super) fn branches(
    b: &Board,
    fixed: &mut [Run],
    cfg: &Spec,
    m: &mut Meter,
    failed: &mut Map<String, String>,
    seeds: &Map<usize, Run>,
) -> Res<()> {
    let mut w = replay(b, fixed)?;
    for r in seeds.values() {
        w.insert(r)?;
    }
    for r in fixed {
        let Some(spec) = cfg.paths.iter().find(|p| p.net == r.net) else {
            continue;
        };
        for &i in &b.nets[&r.net] {
            let pin = &b.pins[i];
            if spec.terminals.contains(&pin.id) {
                continue;
            }
            let Some(mut branch) = auxiliary(&w, pin, r, spec, m) else {
                failed.insert(
                    r.net.clone(),
                    format!("auxiliary {} remaining {}", pin.id, m.left(&r.net)),
                );
                break;
            };
            branch.width_um = (0..branch.lines.len()).map(|i| (i, b.d.line)).collect();
            w.insert(&branch)?;
            merge(r, branch);
        }
    }
    Ok(())
}
