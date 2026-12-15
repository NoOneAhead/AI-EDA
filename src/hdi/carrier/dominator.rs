//! Search for a single plane exit on the far side of the required supply pad.
//! Geometry alone cannot prove a cut: the exported conductor graph must be
//! checked separately for a bypass around that pad.
use super::*;
use std::{cmp::Reverse, collections::BinaryHeap};

type Segment = (Pt, Pt, usize);
struct Exit {
    points: Vec<Pt>,
    via: Via,
    obstruction: Option<(usize, usize, usize)>,
    length: i64,
}

fn mutable(b: &Board, r: &Run) -> bool {
    let k = &r.net;
    r.probe.is_none()
        && r.vias.is_empty()
        && r.width_um.is_empty()
        && !r.lines.is_empty()
        && r.lines.iter().all(|x| x.2 == 1)
        && k != &b.d.ground
        && b.plane(k).is_none()
        && !b.d.locked.contains(k)
        && !b.d.rules.priority.contains_key(k)
        && !b.d.rules.width_um.contains_key(k)
        && !b.d.pairs.iter().any(|(a, z, _)| k == a || k == z)
        && !b.d.coupled.iter().any(|v| v.nets.contains(k))
        && !b
            .d
            .rules
            .power
            .as_ref()
            .and_then(|v| v["paths"].as_array())
            .is_some_and(|paths| paths.iter().any(|p| p["net"] == k.as_str()))
}

pub(super) fn leads(r: &Run, p: Pt) -> Option<Pt> {
    let mut dirs = Set::new();
    for &(a, z, layer) in &r.lines {
        if layer != 1 || (a != p && z != p) {
            continue;
        }
        let v = p.minus(if a == p { z } else { a });
        dirs.insert(Pt(v.0.signum(), v.1.signum()));
    }
    if dirs.len() != 1 {
        return None;
    }
    let axis = dirs.pop_first()?;
    (axis.0.abs() + axis.1.abs() == 1).then_some(axis)
}

fn detour_span(r: &Run, head: usize, tail: usize, b: &Board) -> Option<(usize, usize)> {
    // Replace a connected interval only. A component pin, probe or tree node
    // in the interior would lose its explicit terminal connection.
    let simple = |i: usize| {
        let at = r.lines[i].1;
        at == r.lines[i + 1].0
            && !b.pins.iter().any(|p| p.net == r.net && p.at == at)
            && r.lines.iter().filter(|e| e.0 == at || e.1 == at).count() == 2
    };
    if !(head..tail).all(simple) {
        return None;
    }
    let lo = if head > 0 && simple(head - 1) {
        head - 1
    } else {
        head
    };
    let hi = if tail + 1 < r.lines.len() && simple(tail) {
        tail + 1
    } else {
        tail
    };
    Some((lo, hi))
}

fn metric(a: Pt, z: Pt) -> i32 {
    let d = z.minus(a);
    let short = d.0.abs().min(d.1.abs());
    d.0.abs().max(d.1.abs()) + 414 * short / 1000
}

fn reconnect(
    w: &World,
    key: &str,
    a: Pt,
    z: Pt,
    left: &mut usize,
    extra: i32,
) -> Option<Vec<Segment>> {
    let b = w.b;
    let h = (b.d.grid / 5).max(1);
    let width = b.width(key) + 2 * extra;
    let clear = |x: Pt, y: Pt| x == y || w.clear(key, Shape::stroke(x, y, width), 1);
    let mut open = BinaryHeap::from([Reverse((metric(a, z), 0, a))]);
    let mut visited = Map::from([(a, (0, a))]);
    let max = (*left).min(4096);
    let stop = *left - max;
    while let Some(Reverse((_, distance, p))) = open.pop() {
        if visited[&p].0 != distance {
            continue;
        }
        if *left <= stop {
            break;
        }
        *left -= 1;
        let prev = visited[&p].1;
        if p.taxicab(z) <= h * 4 {
            let diff = z.minus(p);
            let m = diff.0.abs().min(diff.1.abs());
            let diag = Pt(m * diff.0.signum(), m * diff.1.signum());
            for corner in [p.plus(diag), z.minus(diag)] {
                if !clear(p, corner) || !clear(corner, z) {
                    continue;
                }
                let mut points = vec![z, corner, p];
                let mut at = p;
                while at != a {
                    at = visited[&at].1;
                    points.push(at);
                }
                points.reverse();
                points.dedup();
                let mut compressed: Vec<Segment> = Vec::new();
                for step in points.windows(2) {
                    let (u, v) = (step[0], step[1]);
                    if let Some((x, y, _)) = compressed.last_mut() {
                        let s = u.minus(*x);
                        let t = v.minus(u);
                        if (s.0.signum(), s.1.signum()) == (t.0.signum(), t.1.signum()) {
                            *y = v;
                            continue;
                        }
                    }
                    compressed.push((u, v, 1));
                }
                return (!compressed.is_empty()).then_some(compressed);
            }
        }
        for dx in [-h, 0, h] {
            for dy in [-h, 0, h] {
                if dx == 0 && dy == 0 {
                    continue;
                }
                let dir = Pt(dx, dy);
                let q = p.plus(dir);
                let bend = if p != prev && prev.plus(dir) != p {
                    h / 2
                } else {
                    0
                };
                let cost = distance + metric(p, q) + bend;
                if visited.get(&q).is_some_and(|entry| entry.0 <= cost) || !clear(p, q) {
                    continue;
                }
                visited.insert(q, (cost, p));
                open.push(Reverse((cost + metric(q, z), cost, q)));
            }
        }
    }
    None
}

fn conflicts(
    b: &Board,
    runs: &[Run],
    movable: &[usize],
    key: &str,
    path: &[Shape],
    via: &Via,
) -> Res<Option<(usize, usize, usize)>> {
    let barrel = Shape::circle(via.at, via.pad(1));
    let mut hit = None;
    for &idx in movable {
        let r = &runs[idx];
        let gap = b.spacing(key).max(b.spacing(&r.net));
        let mut span = None;
        for (j, &(a, z, _)) in r.lines.iter().enumerate() {
            let s = Shape::stroke(a, z, b.width(&r.net));
            if barrel.too_close(s, gap) || path.iter().any(|line| line.too_close(s, gap)) {
                let (first, last) = span.get_or_insert((j, j));
                *first = (*first).min(j);
                *last = j;
            }
        }
        if let Some((first, last)) = span {
            require(hit.is_none(), "multiple signal nets")?;
            let (lo, hi) = detour_span(r, first, last, b).ok_or("protected signal junction")?;
            hit = Some((idx, lo, hi));
        }
    }
    Ok(hit)
}

fn exits(
    b: &Board,
    paths: &[Run],
    higher: &Pin,
    via: &Via,
    axis: Pt,
    left: &mut usize,
    stats: &mut Map<String, usize>,
) -> Res<Vec<Exit>> {
    let key = &higher.net;
    let p = higher.at;
    let step = b.d.grid;
    let size = higher.land.as_ref().ok_or("missing supply land")?.size;
    let reach = (if axis.0 == 0 { size.1 } else { size.0 }) / 2;
    let pt = |u: i32, v: i32| p.plus(Pt(axis.0 * u - axis.1 * v, axis.1 * u + axis.0 * v));
    let mut world = World::new(b)?;
    let mut movable = Vec::new();
    for (i, r) in paths.iter().enumerate() {
        if mutable(b, r) {
            movable.push(i);
        } else {
            world.insert(r)?;
        }
    }
    // Prevent another same-net junction on either side of the outgoing
    // segment. Only the terminal and its incoming strokes may touch it.
    let centre = Shape::circle(p, 2);
    for m in &mut world.marks {
        if m.k == *key && !m.s.touches(centre) {
            m.k.clear();
        }
    }
    let mut options = vec![];
    let mut visited = Set::new();
    let mut reject = |why: &str| {
        *stats.entry(why.to_owned()).or_default() += 1;
    };
    'scan: for n in 1..=18 {
        for x in [n * step, n * step - step / 5] {
            if x < reach {
                continue;
            }
            for k in -9i32..=9 {
                if *left == 0 {
                    break 'scan;
                }
                *left -= 1;
                let y = k * step;
                let mut target = via.clone();
                target.at = pt(x, y);
                if !world.drill(key, &target) {
                    reject("blocked hole");
                    continue;
                }
                let steps = if k == 0 { 0 } else { 1 };
                for turn in (steps..=k.abs()).rev() {
                    if *left == 0 {
                        break 'scan;
                    }
                    *left -= 1;
                    let offset = turn * step;
                    if x - offset < reach {
                        continue;
                    }
                    let mut points =
                        vec![p, pt(x - offset, 0), pt(x, k.signum() * offset), target.at];
                    points.dedup();
                    if !visited.insert(points.clone()) {
                        continue;
                    }
                    let shapes: Vec<_> = points
                        .windows(2)
                        .map(|uv| Shape::stroke(uv[0], uv[1], b.width(key)))
                        .collect();
                    if !shapes.iter().all(|s| world.clear(key, *s, 1)) {
                        reject("fixed copper");
                        continue;
                    }
                    let obstruction = match conflicts(b, paths, &movable, key, &shapes, &target) {
                        Ok(v) => v,
                        Err(e) => {
                            reject(&e);
                            continue;
                        }
                    };
                    let length = points
                        .windows(2)
                        .map(|q| (q[0].d2(q[1]) as f64).sqrt().round() as i64)
                        .sum();
                    options.push(Exit {
                        points,
                        via: target.clone(),
                        obstruction,
                        length,
                    });
                }
            }
        }
    }
    options.sort_by_key(|v| (v.obstruction.is_some(), v.length, v.points.len(), v.via.at));
    Ok(options)
}

fn attempt(
    b: &Board,
    base: &[Run],
    power: usize,
    exit: &Exit,
    bypass: &Value,
    left: &mut usize,
    trial: &mut Value,
) -> Res<Vec<Run>> {
    let mut paths = base.to_vec();
    let r = &mut paths[power];
    r.vias.push(exit.via.clone());
    r.lines
        .extend(exit.points.windows(2).map(|v| (v[0], v[1], 1)));
    if let Some((idx, lo, hi)) = exit.obstruction {
        let old = &base[idx];
        let key = &old.net;
        let a = old.lines[lo].0;
        let z = old.lines[hi].1;
        let removed: Vec<_> = (lo..=hi).collect();
        paths[idx] = seams::replace(old, &removed, &[]);
        trial["detour"] = json!({"net":key,"start":lo,"end":hi});
        let mut w = World::new(b)?;
        for run in &paths {
            w.insert(run)?;
        }
        // Spend at most half of this reconnection budget on an extra
        // one-step guard. Both trials debit the same global search budget.
        let guard = (b.d.grid / 5).max(1);
        let quota = (*left).min(4096) / 2;
        let mut head = quota;
        let buffered = reconnect(&w, key, a, z, &mut head, guard);
        let spent = quota - head;
        *left -= spent;
        trial["detour"]["clearance_search_expanded"] = json!(spent);
        trial["detour"]["extra_gap_um"] = json!(if buffered.is_some() { guard } else { 0 });
        let added = if let Some(path) = buffered {
            path
        } else {
            let tail = (*left).min(4096 - spent);
            let mut budget = tail;
            let path = reconnect(&w, key, a, z, &mut budget, 0);
            *left -= tail - budget;
            path.ok_or("local reconnection unavailable")?
        };
        paths[idx] = seams::replace(old, &removed, &added);
        trial["detour"]["path"] = json!(added);
        trial["detour"]["delta_um"] = json!(paths[idx].length() - old.length());
    }
    require(b.verify(&paths)?.is_empty(), "incomplete candidate")?;
    check_links(b, &paths, bypass)?;
    Ok(paths)
}

pub(super) fn search(
    b: &Board,
    runs: &[Run],
    higher: &Pin,
    entries: &[String],
    bypass: &Value,
    remaining: &mut usize,
) -> Res<(Option<Vec<Run>>, Value)> {
    let keep = |why: &str| Ok((None, json!({"retained":why,"expanded":0,"qualified":false})));
    let key = &higher.net;
    if higher.l != 1 || b.plane(key).is_none() || b.d.locked.contains(key) {
        return keep("not a mutable top supply");
    }
    let power = runs
        .iter()
        .position(|r| r.net == *key)
        .ok_or("missing supply run")?;
    let original = &runs[power];
    let Some(axis) = leads(original, higher.at) else {
        return keep("no unique axial arrival");
    };
    let mut taps = vec![];
    for cap in entries {
        let pin = b
            .pins
            .iter()
            .find(|pin| &pin.id == cap && pin.net == *key)
            .ok_or("invalid supply bypass")?;
        taps.extend(balance::taps(original, pin.at));
    }
    if taps.len() != 1 {
        return keep("need one free plane exit");
    }
    let via = &original.vias[taps[0].1];
    if via.vip || via.first != 1 || via.last != b.n() || via.backdrill.is_some() {
        return keep("not a movable through via");
    }
    let mut base = runs.to_vec();
    base[power] = balance::remove(original, &taps, 1);
    let start = *remaining;
    let mut stats = Map::new();
    let choices = exits(b, &base, higher, via, axis, remaining, &mut stats)?;
    let mut picked = None;
    let mut log = vec![];
    for exit in choices.iter().take(16) {
        if *remaining == 0 {
            break;
        }
        let before = *remaining;
        *remaining -= 1;
        let mut trial = json!({"path":exit.points,"via_from":via.at,"via_to":exit.via.at});
        match attempt(b, &base, power, exit, bypass, remaining, &mut trial) {
            Ok(paths) => {
                trial["power_delta_um"] = json!(paths[power].length() - original.length());
                trial["route_sha256"] = json!(hash(&json!(paths).to_string()));
                picked = Some(paths);
            }
            Err(e) => trial["reason"] = json!(e),
        }
        trial["expanded"] = json!(before - *remaining);
        log.push(trial);
        if picked.is_some() {
            break;
        }
    }
    let reason = if picked.is_some() {
        None
    } else if *remaining == 0 {
        Some("budget exhausted")
    } else if choices.is_empty() {
        Some("no eligible exit")
    } else {
        Some("no verified local reconnection in searched exits")
    };
    let evidence = json!({"higher":higher.id,"entry_axis":axis,"retained":reason,"eligible":choices.len(),
        "rejections":stats,"attempts":log,"expanded":start-*remaining,"qualified":false,
        "scope":"Top-layer proposals only. Confirm the mandatory pad in the extracted graph. Verify PI, thermal, timing and manufacture independently."});
    Ok((picked, evidence))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn arrival_direction_and_duplicate_edges() {
        let p = Pt(50, 10);
        let mut r = Run::default();
        r.lines.push((Pt(10, 10), p, 1));
        r.lines.push((p, Pt(20, 10), 1));
        assert_eq!(leads(&r, p), Some(Pt(1, 0)));
        r.lines.push((p, Pt(50, 30), 4));
        assert_eq!(leads(&r, p), Some(Pt(1, 0)));
        r.lines.push((p, Pt(50, 30), 1));
        assert_eq!(leads(&r, p), None);
    }
}
