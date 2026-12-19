//! Resolve a pinched launch alongside a matched track. A pair of right
//! angles can move past a neighbouring barrel without changing the length
//! sum. Any extra transverse excursion is paid back in a real delay cell.
use super::*;

fn lines(points: &[Pt], l: usize) -> Vec<Line> {
    points
        .windows(2)
        .filter(|a| a[0] != a[1])
        .map(|a| (a[0], a[1], l))
        .collect()
}

// A second track can approach the outside of a bend when the bend
// itself hugs a land. Clip *inward*, keeping the same Manhattan length.
// The new corner must clear the land even along its diagonal.
fn corner(p: Pt, u: Pt, v: Pt, d: i32) -> [Pt; 3] {
    let a = p.minus(scaled(u, d));
    [a, a.plus(scaled(v, d)), p.plus(scaled(v, d))]
}

fn setback(h: i32, r: i32) -> i32 {
    let sq = (i64::from(r).pow(2) + 1) / 2;
    let floor = sq.isqrt();
    (h - (floor + i64::from(floor * floor < sq)) as i32).max(0)
}

fn drag(r: &Run, i: usize, offset: i32) -> Option<Run> {
    let (a, z, l) = r.lines[i];
    if offset <= 0 || axial(z.minus(a)) {
        return None;
    }
    for (from, to) in [(a, z), (z, a)] {
        if !hole(r, from) || hole(r, to) {
            continue;
        }
        let mut new = r.clone();
        new.lines.remove(i);
        let (j, q, _) = edge(&new, to, Some(l))?;
        let u = direction(q.minus(to));
        if !axial(u) || to.taxicab(q) <= offset {
            continue;
        }
        let d = scaled(u, offset);
        new.lines[j] = (to.plus(d), q, l);
        new.lines
            .extend([(from, from.plus(d), l), (from.plus(d), to.plus(d), l)]);
        return Some(new);
    }
    None
}

// Slide only ordinary fanouts that actually intersect the new bend
// or the first straight lane out of it. The timed run is already
// replaced, so a valid shift must fit the other new corners too.
fn make_room(
    fix: &Repair,
    m: &mut Meter,
    runs: &mut [Run],
    j: usize,
    reserve: Line,
    note: &mut Value,
) -> Res<()> {
    let b = fix.b;
    let mut slides = vec![];
    for i in 0..runs.len() {
        let trace = &runs[j];
        let r = &runs[i];
        if !ordinary(b, fix.g, r) || r.net == fix.pins[0].net {
            continue;
        }
        let sep = b.spacing(&r.net).max(b.spacing(&trace.net));
        let hit = |&(x, z, l): &Line| {
            l == reserve.2
                && trace.lines.iter().chain([&reserve]).any(|&(u, v, ll)| {
                    ll == l
                        && Shape::stroke(x, z, b.d.line)
                            .too_close(Shape::stroke(u, v, b.d.line), sep)
                })
        };
        if !r.lines.iter().any(hit) {
            continue;
        }
        let mut best = None;
        'search: for (n, seg) in r.lines.iter().enumerate() {
            if !hit(seg) {
                continue;
            }
            for step in [fix.h / 2, fix.h, 2 * fix.h] {
                let Some(next) = drag(r, n, step) else { break };
                charge(m, &r.net)?;
                if !next.lines.iter().any(hit) {
                    best = Some((next, n, step));
                    break 'search;
                }
            }
        }
        let (next, n, step) = best.ok_or_else(|| format!("fixed shoulder on {}", r.net))?;
        slides.push(json!([r.net, n, step]));
        runs[i] = next;
    }
    note["slides"] = json!(slides);
    Ok(())
}

// Find a downstream orthogonal jog. Advance its rising edge in whole
// pitches, leaving at least one pitch of the far arm. A shortened middle
// shoulder and a longer near shoulder cancel exactly.
fn advance(r: &Run, at: Pt, l: usize, u: Pt, n: Pt, h: i32, d: i32) -> Vec<Run> {
    let mut out = vec![];
    let mut track = r.clone();
    let mut pts = vec![at];
    for dir in [u, n, u] {
        let p = *pts.last().unwrap();
        let Some((j, q, _)) = edge(&track, p, Some(l)) else {
            return out;
        };
        if hole(r, p) || direction(q.minus(p)) != dir {
            return out;
        }
        track.lines.remove(j);
        pts.push(q);
    }
    let (a, b, z) = (pts[1], pts[2], pts[3]);
    let pitch = 2 * h;
    let steps = b.taxicab(z) / pitch;
    for i in (1..steps.min(9)).rev() {
        let high = b.plus(scaled(u, i * pitch));
        for depth in [h / 2, h, 0] {
            if depth + d >= a.taxicab(b) {
                continue;
            }
            let rise = a.plus(scaled(n, depth));
            let mut v = vec![at, a, rise, rise.plus(scaled(u, i * pitch))];
            v.extend(corner(high, n, u, d));
            v.push(z);
            let mut next = track.clone();
            next.lines.extend(lines(&v, l));
            out.push(next);
        }
    }
    out
}

struct Passage {
    index: usize,
    reserve: Line,
    runs: Vec<Run>,
}

// Look for a track that separates the donor from the new exit. Move
// the crossing to the opposite side of the donor, one half-pitch away.
fn openings(fix: &Repair, runs: &[Run], gap: Gap, site: Pt) -> Vec<Passage> {
    let Repair { b, g, h, .. } = *fix;
    let start = gap.a;
    let n = direction(site.minus(start));
    let l = gap.layer;
    let mut list = vec![];
    if !axial(n) || site.taxicab(start) != 2 * h {
        return list;
    }
    for (index, r) in runs.iter().enumerate() {
        if !delay::tunable(b, g, r) {
            continue;
        }
        let sep = b.spacing(&r.net).max(b.spacing(&runs[gap.index].net));
        let radius = (b.via(start, None).pad(l) + b.d.line) / 2 + sep;
        let d = setback(h, radius);
        if d == 0 {
            continue;
        }
        for (j, &(a, z, layer)) in r.lines.iter().enumerate() {
            if layer != l || !axial(z.minus(a)) {
                continue;
            }
            for (far, bend) in [(a, z), (z, a)] {
                let u = direction(bend.minus(far));
                if dot(u, n) != 0
                    || bend != start.plus(scaled(u.plus(n), h))
                    || a.taxicab(z) <= 2 * h + d
                    || hole(r, bend)
                {
                    continue;
                }
                let mut rest = r.clone();
                rest.lines.remove(j);
                let Some((k, p, _)) = edge(&rest, bend, Some(l)) else {
                    continue;
                };
                if direction(p.minus(bend)) != n {
                    continue;
                }
                rest.lines.remove(k);
                let left = start.minus(scaled(u, h));
                let rear = start.minus(scaled(n, h));
                let mut leg = vec![far];
                leg.extend(corner(left.plus(scaled(n, h)), u, scaled(n, -1), d));
                leg.push(rear.minus(scaled(u, h)));
                leg.extend(corner(rear.plus(scaled(u, h)), u, n, d));
                leg.push(p);
                let mut trials = advance(&rest, p, l, u, n, h, d);
                trials.push(rest);
                for next in &mut trials {
                    next.lines.extend(lines(&leg, l));
                }
                let exit = site.minus(scaled(u, h));
                list.push(Passage {
                    index,
                    reserve: (exit, exit.plus(scaled(n, h)), l),
                    runs: trials,
                });
            }
        }
    }
    list
}

fn join(
    fix: &Repair,
    m: &mut Meter,
    runs: &mut [Run],
    ends: [Pt; 2],
    tails: &[(Gap, Pt)],
    l: usize,
) -> Res<()> {
    let b = fix.b;
    let index = runs.len() - 1;
    let mut w = replay(b, runs)?;
    let gap = Gap {
        index,
        a: ends[0],
        z: ends[1],
        layer: l,
    };
    let path = lay(&w, m, &runs[index].net, gap, m.per_net / 8, false)?;
    w.insert(&path)?;
    runs[index].lines.extend(path.lines);
    for &(tail, _) in tails {
        let r = &mut runs[tail.index];
        let short = lay(&w, m, &r.net, tail, m.per_net / 8, true)?;
        w.insert(&short)?;
        r.lines.extend(short.lines);
    }
    Ok(())
}

pub(super) fn open(
    fix: &Repair,
    m: &mut Meter,
    runs: &mut [Run],
    ends: [Pt; 2],
    gaps: &[(Gap, Pt)],
    transitions: &[feed::Transition],
    info: &mut Value,
) -> Res<()> {
    let b = fix.b;
    let mut issues = vec![];
    for l in 1..=b.n() {
        if !allowed(b, m, l) || gaps.first().is_some_and(|(gap, _)| gap.layer != l) {
            continue;
        }
        let mut trial = runs.to_vec();
        if join(fix, m, &mut trial, ends, gaps, l).is_ok() {
            info["layer"] = json!(l);
            runs.clone_from_slice(&trial);
            return Ok(());
        }
        for &(tail, site) in gaps {
            for pass in openings(fix, runs, tail, site) {
                let i = pass.index;
                for moved in pass.runs {
                    charge(m, &runs[i].net)?;
                    for new in delay::compensate(b, &moved, &runs[i], 0) {
                        charge(m, &runs[i].net)?;
                        if new
                            .lines
                            .iter()
                            .any(|e| !allowed(b, m, e.2) && !runs[i].lines.contains(e))
                            || runs[i]
                                .lines
                                .iter()
                                .any(|e| !allowed(b, m, e.2) && !new.lines.contains(e))
                        {
                            continue;
                        }
                        let mut next = runs.to_vec();
                        next[i] = new;
                        let mut note =
                            json!({"track":runs[i].net,"layer":l,"clearance":pass.reserve});
                        let result = make_room(fix, m, &mut next, i, pass.reserve, &mut note)
                            .and_then(|_| {
                                for t in transitions {
                                    t.clear(b, m, &mut next, i)?;
                                }
                                join(fix, m, &mut next, ends, gaps, l)
                            });
                        match result {
                            Ok(()) => {
                                runs.clone_from_slice(&next);
                                info["channel"] = note;
                                info["layer"] = json!(l);
                                return Ok(());
                            }
                            Err(e) => issues.push(e),
                        }
                    }
                }
            }
        }
    }
    info["attempts"] = json!(issues);
    Err("blocked through corridor".into())
}

#[cfg(test)]
#[test]
fn stepped_bend_preserves_length_and_selects_the_last_clear_position() {
    let h = 300;
    let min = 284;
    let d = setback(h, min);
    let u = Pt(1, 0);
    let v = Pt(0, -1);
    let p = Pt(500, 700);
    let [a, z, b] = corner(p, u, v, d);
    let center = p.plus(scaled(v.minus(u), h));
    assert_eq!(a.taxicab(z) + z.taxicab(b), 2 * d);
    assert!(z.d2(center) >= i64::from(min).pow(2));
    assert!(corner(p, u, v, d + 1)[1].d2(center) < i64::from(min).pow(2));
}
