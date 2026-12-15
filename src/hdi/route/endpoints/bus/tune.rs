//! Insert bounded rectangular delay cells on existing orthogonal spans.
//! Recheck both conductors together: neither a clipped U nor a short across
//! the inserted legs is allowed to count as additional length.
use super::*;
fn p(o: Pt, u: Pt, n: i32) -> Pt {
    o.plus(Pt(u.0 * n, u.1 * n))
}
fn shift(r: &Run, i: usize, c: Pt, radius: i32, direction: Pt, h: i32, guard: i32) -> Option<Run> {
    let (a, z, l) = r.lines[i];
    let u = super::direction(z.minus(a));
    let x = p(c, u, -radius);
    let y = p(c, u, radius);
    if a.taxicab(x) + z.taxicab(y) + 2 * radius != a.taxicab(z)
        || a.taxicab(x) < guard
        || z.taxicab(y) < guard
    {
        return None;
    }
    let v = p(x, direction, h);
    let w = p(y, direction, h);
    let mut changed = r.clone();
    changed.lines.splice(
        i..=i,
        [(a, x, l), (x, v, l), (v, w, l), (w, y, l), (y, z, l)],
    );
    Some(changed)
}
fn fits(w: &World, r: &Run, i: usize) -> bool {
    let b = w.b;
    let guard = b.spacing(&r.net);
    for &(a, z, l) in &r.lines[i + 1..i + 4] {
        let s = Shape::stroke(a, z, b.d.line);
        if !w.clear(&r.net, s, l)
            || r.lines.iter().enumerate().any(|(j, &(x, y, k))| {
                k == l
                    && !(i..i + 5).contains(&j)
                    && s.too_close(Shape::stroke(x, y, b.d.line), guard)
            })
            || r.vias
                .iter()
                .any(|v| s.too_close(Shape::circle(v.at, v.land), guard))
        {
            return false;
        }
    }
    true
}
fn spans(r: &Run, guard: i32) -> Vec<usize> {
    let mut list = (0..r.lines.len())
        .filter(|&i| {
            let (a, z, _) = r.lines[i];
            (a.0 == z.0 || a.1 == z.1) && a.taxicab(z) >= guard
        })
        .collect::<Vec<_>>();
    list.sort_by_key(|&i| Reverse(r.lines[i].0.taxicab(r.lines[i].1)));
    list
}
fn sites(a: Pt, z: Pt, step: i32) -> Vec<Pt> {
    let d = a.taxicab(z);
    let mut v = (1..d / step).map(|i| i * step).collect::<Vec<_>>();
    v.push(d / 2);
    v.sort_by_key(|&n| ((2 * n - d).abs(), n));
    v.dedup();
    v.into_iter()
        .map(|n| p(a, direction(z.minus(a)), n))
        .collect()
}
fn comb(r: &Run, i: usize, c: Pt, radius: i32, n: Pt, h: i32, spacing: [i32; 3]) -> Option<Run> {
    let [guard, count, period] = spacing;
    let (a, z, _) = r.lines[i];
    let u = direction(z.minus(a));
    let start = p(c, u, -(count - 1) * period / 2);
    let mut line = r.clone();
    for j in 0..count {
        line = shift(
            &line,
            i + j as usize * 4,
            p(start, u, j * period),
            radius,
            n,
            h,
            guard,
        )?;
    }
    Some(line)
}
pub(super) fn one(w: &World, r: &Run, m: &mut Meter, delta: i64, tol: i64) -> Option<Run> {
    let guard = w.b.spacing(&r.net) + w.b.d.line;
    for count in [1, 2, 3, 4, 6, 8, 12] {
        let period = 3 * guard;
        let mut heights = [delta, delta - tol, delta + tol]
            .map(|v| ((v + 1) / (2 * count as i64)).max(i64::from(guard)) as i32);
        heights.sort_by_key(|x| delta.abs_diff(2 * count as i64 * i64::from(*x)));
        for i in spans(r, 4 * guard + (count - 1) * period) {
            let (a, z, _) = r.lines[i];
            let u = direction(z.minus(a));
            for c in sites(a, z, guard) {
                for h in heights {
                    if delta.abs_diff(2 * count as i64 * i64::from(h)) > tol as u64 {
                        continue;
                    }
                    for sign in [-1, 1] {
                        if m.left(&r.net) == 0 {
                            return None;
                        }
                        m.spend(&r.net, 1);
                        let dir = u.rotate(if sign == 1 { 90 } else { 270 });
                        if let Some(new) = comb(r, i, c, guard, dir, h, [guard, count, period])
                            && (0..count).all(|j| fits(w, &new, i + 4 * j as usize))
                        {
                            return Some(new);
                        }
                    }
                }
            }
        }
    }
    None
}
fn tandem(
    b: &Board,
    runs: &[Run],
    ids: [usize; 2],
    fans: &Map<usize, Run>,
    m: &mut Meter,
    pitch: i32,
    delta: i64,
) -> Res<Option<[Run; 2]>> {
    let other = runs
        .iter()
        .enumerate()
        .filter(|(i, _)| !ids.contains(i))
        .map(|(_, r)| r.clone())
        .collect::<Vec<_>>();
    let w = build(b, &other, fans)?;
    let [r, s] = ids.map(|i| &runs[i]);
    let guard = b.d.line + b.spacing(&r.net).max(b.spacing(&s.net));
    for count in 1..=5 {
        let period = 3 * guard + 2 * pitch;
        let h = (delta / (2 * count as i64)) as i32;
        if h < 2 * guard {
            return Ok(None);
        }
        for i in spans(r, 4 * guard) {
            let (a, z, l) = r.lines[i];
            let u = direction(z.minus(a));
            let v = u.rotate(90);
            let dot = |x: Pt, y: Pt| x.0 * y.0 + x.1 * y.1;
            for j in spans(s, 4 * guard) {
                let (x, y, k) = s.lines[j];
                let d = dot(x.minus(a), v);
                if l != k || d.abs() != pitch || dot(x.minus(y), v) != 0 {
                    continue;
                }
                let lo = dot(x.minus(a), u).min(dot(y.minus(a), u)).max(0);
                let hi = dot(x.minus(a), u).max(dot(y.minus(a), u)).min(a.taxicab(z));
                if hi - lo < 4 * guard + (count - 1) * period {
                    continue;
                }
                for c in sites(p(a, u, lo), p(a, u, hi), guard) {
                    for sign in [-1, 1] {
                        if m.left(&r.net) == 0 || m.left(&s.net) == 0 || m.cap - m.work < 2 {
                            return Ok(None);
                        }
                        m.spend(&r.net, 1);
                        m.spend(&s.net, 1);
                        let n = Pt(sign * v.0, sign * v.1);
                        let Some(ra) = comb(
                            r,
                            i,
                            c,
                            guard + if sign == d.signum() { 0 } else { pitch },
                            n,
                            h,
                            [guard, count, period],
                        ) else {
                            continue;
                        };
                        let Some(sa) = comb(
                            s,
                            j,
                            p(c, v, d),
                            guard + if sign == d.signum() { pitch } else { 0 },
                            n,
                            h,
                            [guard, count, period],
                        ) else {
                            continue;
                        };
                        if (0..count).any(|k| {
                            !fits(&w, &ra, i + 4 * k as usize) || !fits(&w, &sa, j + 4 * k as usize)
                        }) {
                            continue;
                        }
                        let mut test = other.clone();
                        test.extend([ra.clone(), sa.clone()]);
                        let mut copper = test.clone();
                        copper.extend(
                            fans.values()
                                .filter(|r| !test.iter().any(|a| a.net == r.net))
                                .cloned(),
                        );
                        if pair::review(b, &copper).is_ok() && build(b, &test, fans).is_ok() {
                            return Ok(Some([ra, sa]));
                        }
                    }
                }
            }
        }
    }
    Ok(None)
}
pub(super) fn adjust(
    b: &Board,
    runs: &mut [Run],
    fans: &Map<usize, Run>,
    m: &mut Meter,
    history: &mut Vec<Value>,
) -> Res<()> {
    let index = runs
        .iter()
        .enumerate()
        .map(|(i, r)| (r.net.clone(), i))
        .collect::<Map<_, _>>();
    for c in &b.d.coupled {
        let [Some(&ix), Some(&iy)] = c.nets.each_ref().map(|n| index.get(n)) else {
            continue;
        };
        let data =
            b.d.pairs
                .iter()
                .filter_map(|(a, z, t)| {
                    let (k, refid) = if c.nets.contains(a) {
                        (z, a)
                    } else if c.nets.contains(z) {
                        (a, z)
                    } else {
                        return None;
                    };
                    if b.d.coupled.iter().any(|c| c.nets.contains(k)) {
                        return None;
                    }
                    Some((*index.get(k)?, index[refid], i64::from(*t)))
                })
                .collect::<Vec<_>>();
        if data.is_empty() {
            continue;
        }
        let current = length(b, &runs[ix])?;
        let base = data
            .iter()
            .map(|(i, _, _)| Ok((*i, length(b, &runs[*i])?)))
            .collect::<Res<Map<_, _>>>()?;
        let limit = data.iter().map(|(i, _, t)| base[i] - t + 2).max().unwrap();
        let max = data.iter().map(|(i, _, _)| base[i]).max().unwrap();
        let mut best = runs.to_vec();
        let mut closest = usize::MAX;
        let mut targets = vec![max, limit.max(current)];
        for j in 1..=10 {
            let value = max - 1600 * j;
            if value <= current {
                break;
            }
            targets.push(value);
        }
        targets.push(current);
        targets.dedup();
        for target in targets {
            let mut proposal = runs.to_vec();
            if target > current {
                let Some([x, y]) =
                    tandem(b, &proposal, [ix, iy], fans, m, c.pitch, target - current)?
                else {
                    continue;
                };
                proposal[ix] = x;
                proposal[iy] = y;
            }
            let mut order = data.clone();
            let upper_group = max
                .max(length(b, &proposal[ix])?)
                .max(length(b, &proposal[iy])?);
            let lower_group = upper_group - data.iter().map(|v| v.2).min().unwrap() + 4;
            if m.flight
                && (lower_group > length(b, &proposal[ix])?
                    || lower_group > length(b, &proposal[iy])?)
            {
                continue;
            }
            order.sort_by_key(|&(i, _, _)| base[&i]);
            for (i, k, t) in order {
                // Intersect the strobe limit with peer limits. Aim at the
                // longest data trace when possible, leaving room for rounding.
                let ref_um = length(b, &proposal[k])?;
                let mut lower = ref_um - t;
                let upper = ref_um + t;
                for (x, z, bound) in &b.d.pairs {
                    let peer = if *x == proposal[i].net {
                        z
                    } else if *z == proposal[i].net {
                        x
                    } else {
                        continue;
                    };
                    if let Some(&p) = index.get(peer)
                        && let Some(&peer_len) = base.get(&p)
                    {
                        lower = lower.max(peer_len - i64::from(*bound));
                    }
                }
                let start = length(b, &proposal[i])?;
                // Every data member receives the same strobe-relative
                // interval. Preserve the exact checks for nonuniform rules.
                let (upper, aim) = if m.flight {
                    let upper = upper.min(upper_group);
                    lower = lower.max(lower_group);
                    (upper, (lower + upper) / 2)
                } else {
                    (upper, max.max(ref_um).min(upper - 2).max(lower + 2))
                };
                let delta = aim - start;
                let tol = (upper - aim).min(aim - lower).saturating_sub(2).max(0);
                if start < lower + 1
                    && lower <= upper
                    && let Some(candidate) =
                        one(&build(b, &proposal, fans)?, &proposal[i], m, delta, tol)
                {
                    proposal[i] = candidate;
                }
            }
            let missing = b.verify(&proposal)?.len();
            history.push(
                json!({"pair":c.nets,"target_um":target,"remaining":missing,"expanded":m.work}),
            );
            if missing < closest {
                best = proposal;
                closest = missing;
            }
            if missing == 0
                || b.verify(&best)?.iter().all(|name| {
                    !data
                        .iter()
                        .any(|(i, j, _)| best[*i].net == *name || best[*j].net == *name)
                })
            {
                break;
            }
        }
        if closest < b.verify(runs)?.len() {
            runs.clone_from_slice(&best);
        }
    }
    Ok(())
}
