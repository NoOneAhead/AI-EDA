//! Preserve drilled endpoints while opening one obstructed corridor.
//! Work on a copy and require displaced chords to be no longer than before.
use super::*;

struct Chord {
    gap: Gap,
    before: f64,
}

fn arm(r: &mut Run, mut at: Pt, l: usize) -> Option<Vec<Line>> {
    let mut lines = vec![];
    while !hole(r, at) {
        let (i, p, _) = edge(r, at, Some(l))?;
        r.lines.remove(i);
        lines.push((at, p, l));
        at = p;
    }
    Some(lines)
}

fn length(edges: &[Line]) -> f64 {
    edges.iter().map(|&(a, z, _)| (a.d2(z) as f64).sqrt()).sum()
}

// Trace both ways to a via, rejecting forks. For a local obstruction
// keep the far side after the last crossing, including its original bends.
fn trim(
    r: &mut Run,
    i: usize,
    near: Pt,
    local: bool,
    hit: impl Fn(&Line) -> bool,
) -> Option<(Pt, Pt, f64)> {
    let line @ (x, y, l) = r.lines.remove(i);
    let mut left = arm(r, x, l)?;
    let mut right = arm(r, y, l)?;
    let mut a = left.last().map_or(x, |s| s.1);
    let mut z = right.last().map_or(y, |s| s.1);
    if z.d2(near) < a.d2(near) {
        std::mem::swap(&mut a, &mut z);
        std::mem::swap(&mut left, &mut right);
    }
    if local && let Some(j) = right.iter().rposition(hit) {
        z = right[j].1;
        r.lines.extend(right.drain(j + 1..));
    }
    (a != z).then(|| (a, z, length(&[line]) + length(&left) + length(&right)))
}

fn lift(
    plan: &Repair,
    m: &mut Meter,
    runs: &mut [Run],
    cross: [Pt; 2],
    l: usize,
    local: bool,
) -> Res<Chord> {
    let b = plan.b;
    let bridge = Shape::stroke(cross[0], cross[1], b.d.line);
    for (index, r) in runs.iter_mut().enumerate() {
        let k = &r.net;
        if plan.g.required.contains(k)
            || plan.g.protected.contains(k)
            || plan.g.source_only.contains(k)
            || *k == plan.pins[0].net
            || !simple(b, r)
            || l == 1
            || l == b.n()
        {
            continue;
        }
        let sep = b.spacing(k).max(b.spacing(&plan.pins[0].net));
        let hit =
            |&(x, y, lvl): &Line| lvl == l && bridge.too_close(Shape::stroke(x, y, b.d.line), sep);
        let Some(i) = r.lines.iter().position(hit) else {
            continue;
        };
        charge(m, k)?;
        let (a, z, before) =
            trim(r, i, cross[0], local, hit).ok_or("crossing has no simple chord")?;
        return Ok(Chord {
            gap: Gap {
                index,
                a,
                z,
                layer: l,
            },
            before,
        });
    }
    Err("no movable crossing".into())
}

fn fine(w: &World, m: &mut Meter, k: &str, ends: [Pt; 2], l: usize) -> Option<Run> {
    let budget = m.left(k);
    cluster::search_grid(
        w,
        k,
        ends,
        &[l],
        m,
        Some((l, l)),
        Some(cluster::Grid::Exterior(budget)),
    )
}

impl Chord {
    fn restore(self, w: &mut World, m: &mut Meter, runs: &mut [Run]) -> Res<Value> {
        let Gap {
            index,
            a,
            z,
            layer: l,
        } = self.gap;
        let r = &mut runs[index];
        let path = fine(w, m, &r.net, [a, z], l)
            .ok_or_else(|| format!("no recovery for {} on L{l}", r.net))?;
        let after = length(&path.lines);
        require(
            after <= self.before + 1e-6 && path.vias.is_empty(),
            "longer displaced chord",
        )?;
        w.insert(&path)?;
        r.lines.extend(path.lines);
        Ok(
            json!({"net":r.net,"ends":[a,z],"before_um":self.before.round() as i64,"after_um":after.round() as i64}),
        )
    }
}

pub(super) fn supply(
    plan: &Repair,
    m: &mut Meter,
    runs: &mut [Run],
    gap: Gap,
    site: Pt,
    trace: &mut Value,
) -> Res<()> {
    let Gap {
        index,
        a,
        z,
        layer: l,
    } = gap;
    let wire = |w: &World, m: &mut Meter, k: &str| {
        cluster::search_grid(w, k, [a, z], &[l], m, Some((l, l)), None)
    };
    let direct = wire(&replay(plan.b, runs)?, m, &runs[index].net);
    let path = if let Some(path) = direct {
        path
    } else {
        let chord = lift(plan, m, runs, [site, a], l, true)?;
        let mut w = replay(plan.b, runs)?;
        trace["shoulder"] = chord.restore(&mut w, m, runs)?;
        wire(&w, m, &runs[index].net).ok_or("supply rejoin failed")?
    };
    runs[index].lines.extend(path.lines);
    Ok(())
}

pub(super) fn open(
    plan: &Repair,
    m: &mut Meter,
    runs: &mut [Run],
    pair: &Pair,
    l: usize,
    trace: &mut Value,
) -> Res<Run> {
    let k = &plan.pins[0].net;
    let mut w = replay(plan.b, runs)?;
    if let Some(span) = fine(&w, m, k, pair.ends, l) {
        return Ok(span);
    }
    let chord = lift(plan, m, runs, [pair.ends[0], pair.transit], l, false)?;
    w = replay(plan.b, runs)?;
    let span =
        fine(&w, m, k, pair.ends, l).ok_or("no planar crossing through the opened corridor")?;
    w.insert(&span)?;
    trace["passage"] = chord.restore(&mut w, m, runs)?;
    Ok(span)
}

#[cfg(test)]
#[test]
fn a_fork_is_not_a_chord() {
    let (x, y, z) = (Pt(0, 1), Pt(1, 1), Pt(2, 1));
    let mut r = Run {
        lines: vec![(x, y, 3), (x, z, 3), (x, Pt(0, 5), 3)],
        ..Default::default()
    };
    assert!(trim(&mut r, 0, x, false, |_| true).is_none());
}
