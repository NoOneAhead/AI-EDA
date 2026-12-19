//! Preserve the length of an existing rectangular tuning loop while
//! changing its location. Try the old timing copper first.
use super::*;

// Translate a complete rectangular length-tuning loop along its own
// baseline without changing width, depth, endpoint or conductor length.
struct Slide {
    index: usize,
    first: usize,
    lines: [Line; 5],
    lane: Line,
}
fn slides(runs: &[Run], g: &Goals, b: &Board, peer: Gap, h: i32) -> Vec<Slide> {
    let mut out = vec![];
    let l = peer.layer;
    let rail = b.d.line + b.d.gap;
    for (index, r) in runs.iter().enumerate() {
        if !g.protected.contains(&r.net)
            || !r.width_um.is_empty()
            || b.d.rules.width_um.contains_key(&r.net)
            || b.d.coupled.iter().any(|spec| spec.nets.contains(&r.net))
        {
            continue;
        }
        for (first, lines) in r.lines.windows(5).enumerate() {
            if !lines.iter().all(|s| s.2 == l) || !lines.windows(2).all(|w| w[0].1 == w[1].0) {
                continue;
            }
            let [(a, u, _), (_, v, _), (_, w, _), (_, x, _), (_, z, _)]: [Line; 5] =
                lines.try_into().unwrap();
            let along = |p: Pt| if a.1 == u.1 { p } else { Pt(p.1, p.0) };
            let [a, u, v, w, x, z, t, o] = [a, u, v, w, x, z, peer.a, peer.z].map(along);
            let dir = (u.0 - a.0).signum();
            let side = (v.1 - u.1).signum();
            if a.1 != u.1
                || u.0 != v.0
                || v.1 != w.1
                || w.0 != x.0
                || x.1 != u.1
                || z.1 != x.1
                || (w.0 - v.0).signum() != dir
                || (z.0 - x.0).signum() != dir
                || side == 0
                || dir == 0
                || (v.1 - t.1).abs() > 2 * h
                || (v.1 - o.1).abs() > 2 * h
            {
                continue;
            }
            // Move away from the nearer endpoint first. Both axial
            // leads must remain positive after the translation.
            let sign = if (u.0 - t.0).abs() > (u.0 - o.0).abs() {
                (t.0 - o.0).signum()
            } else {
                (o.0 - t.0).signum()
            };
            for dx in [sign * 4 * h, sign * 2 * h, -sign * 2 * h, -sign * 4 * h] {
                let start = u.0 + dx;
                let stop = x.0 + dx;
                if (start - a.0).signum() != dir || (z.0 - stop).signum() != dir {
                    continue;
                }
                let snap = |x: i32| t.0 + (x - t.0 + h / 2).div_euclid(h) * h;
                let left = snap(start.min(stop) - h);
                let right = snap(start.max(stop) + h);
                if left <= t.0.min(o.0) || right >= t.0.max(o.0) {
                    continue;
                }
                // Seed the outer lane two centre clearances from the
                // loop peak. Allow half a grid interval for rounding.
                let offset = (b.d.grid / 2).max(1);
                let edge = v.1 + side * (2 * rail + offset);
                let y = t.1 + (edge - t.1 + offset / 2).div_euclid(offset) * offset;
                let [p, q, r, s, d, e] = [
                    a,
                    Pt(start, u.1),
                    Pt(start, v.1),
                    Pt(stop, w.1),
                    Pt(stop, x.1),
                    z,
                ]
                .map(along);
                let (f, g) = if t.0 < o.0 {
                    (left, right)
                } else {
                    (right, left)
                };
                out.push(Slide {
                    index,
                    first,
                    lines: [(p, q, l), (q, r, l), (r, s, l), (s, d, l), (d, e, l)],
                    lane: (along(Pt(f, y)), along(Pt(g, y)), l),
                });
            }
        }
    }
    out
}
impl Slide {
    fn attempt(
        &self,
        b: &Board,
        m: &mut Meter,
        runs: &mut [Run],
        peer: Gap,
        target: Gap,
    ) -> Res<()> {
        let wire = &mut runs[self.index];
        let length = b.flight_length(wire)?;
        charge(m, &wire.net)?;
        wire.lines[self.first..self.first + 5].copy_from_slice(&self.lines);
        require(
            (b.flight_length(wire)? - length).abs() < 1e-8,
            "timing mismatch",
        )?;
        runs[peer.index].lines.push(self.lane);
        let mut w = replay(b, runs)?;
        link(
            &mut w,
            m,
            runs,
            Gap {
                z: self.lane.0,
                ..peer
            },
        )?;
        link(
            &mut w,
            m,
            runs,
            Gap {
                a: self.lane.1,
                ..peer
            },
        )?;

        link(&mut w, m, runs, target)?;
        b.flight_length(&runs[peer.index])?;
        Ok(())
    }
}
pub(super) fn route_pair(
    b: &Board,
    m: &mut Meter,
    runs: &mut [Run],
    g: &Goals,
    [peer, target]: [Gap; 2],
    h: i32,
    event: &mut Value,
) -> Res<()> {
    // First attempt both interior routes on the unmodified timing geometry.
    let mut unshifted = runs.to_vec();
    let mut w = replay(b, &unshifted)?;
    let before = m.work;
    let cap = m.cap;
    m.cap = cap.min(before.saturating_add(1200));
    let direct = link(&mut w, m, &mut unshifted, peer)
        .and_then(|()| link(&mut w, m, &mut unshifted, target))
        .and_then(|()| b.flight_length(&unshifted[peer.index]));
    m.cap = cap;
    event["direct"] = json!({"cost":m.work-before,"issue":direct.as_ref().err()});
    if direct.is_ok() {
        runs.clone_from_slice(&unshifted);
        return Ok(());
    }

    let mut trials = vec![];
    for slide in slides(runs, g, b, peer, h).into_iter().take(6) {
        if m.left(&runs[target.index].net) == 0 || m.left(&runs[peer.index].net) == 0 {
            break;
        }
        let mut alt = runs.to_vec();
        let prior = m.work;
        let result = slide.attempt(b, m, &mut alt, peer, target);
        trials.push(json!({"net":alt[slide.index].net,"index":slide.first,"lane":slide.lane,"issue":result.as_ref().err(),"cost":m.work-prior}));
        if result.is_ok() {
            event["slides"] = json!(trials);
            runs.clone_from_slice(&alt);
            return Ok(());
        }
    }
    event["slides"] = json!(trials);
    Err("paired passage".into())
}
