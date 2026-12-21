use super::*;
mod fold;

// Project each extra terminal onto an existing trunk vertex or orthogonal
// stroke. Split the stroke at the tap so readback can recover the exact tree.
fn attach(b: &Board, c: &Pair, j: usize, r: &mut Run, assigned: &Set<usize>) -> Res<()> {
    let mut tails = vec![];
    for &index in &b.nets[&c.nets[j]] {
        let p = &b.pins[index];
        if assigned.contains(&index) || c.pins.iter().any(|end| end[j] == p.id) {
            continue;
        }
        let mut best = None;
        for (k, &(a, z, l)) in r.lines.iter().enumerate() {
            if l != p.l {
                continue;
            }
            let mut options = vec![a, z];
            if a.0 == z.0 || a.1 == z.1 {
                options.push(Pt(
                    p.at.0.clamp(a.0.min(z.0), a.0.max(z.0)),
                    p.at.1.clamp(a.1.min(z.1), a.1.max(z.1)),
                ));
            }
            for t in options {
                let d = p.at.minus(t);
                if d.0 == 0 || d.1 == 0 || d.0.abs() == d.1.abs() {
                    let pick = (p.at.d2(t), k, t);
                    if best.is_none_or(|v| pick < v) {
                        best = Some(pick)
                    }
                }
            }
        }
        let (_, k, tap) = best.ok_or("E_PAIR no same-face tap")?;
        let (a, z, l) = r.lines[k];
        if tap != a && tap != z {
            r.lines[k] = (a, tap, l);
            r.lines.insert(k + 1, (tap, z, l));
        }
        if tap != p.at {
            tails.push((tap, p.at, l));
        }
    }
    r.lines.extend(tails);
    Ok(())
}

struct Frame<'a> {
    b: &'a Board,
    c: &'a Pair,
    path: Ribbon,
    lead: [i32; 2],
    change: usize,
}
impl Frame<'_> {
    // Synchronous offsets. A diagonal advances staggered projected distances,
    // preserving the centre clearance normal to its 45-degree direction.
    fn lanes(
        &self,
        moves: &[(i32, i32)],
        diagonal: bool,
        widen: bool,
        extra: i32,
        phase: i32,
    ) -> Option<[Run; 2]> {
        let Self { b, c, path: f, .. } = self;
        let mut runs = [Run::default(), Run::default()];
        let guard = (c.pitch as f64 * (2.0_f64.sqrt() - 1.) / 2.).ceil() as i32;
        for (j, r) in runs.iter_mut().enumerate() {
            let sign = if j == 0 { 1 } else { -1 };
            let offset = if j == 0 {
                (c.pitch + 1) / 2
            } else {
                -c.pitch / 2
            };
            r.net = c.nets[j].clone();
            let a = f.flank[0] * sign;
            let z = f.flank[1] * sign;
            let front = self.lead[0] + extra;
            let back = f.span - self.lead[1] - extra;
            let mut line = vec![(0, a), (front, a), (front + (a - offset).abs(), offset)];
            let mut lane = offset;
            for &(center, raw) in moves {
                let dy = if widen { sign * raw } else { raw };
                if dy == 0 {
                    continue;
                }
                let run = if diagonal { dy.abs() } else { 0 };
                let offset = if widen {
                    0
                } else if diagonal {
                    guard
                } else {
                    c.pitch / 2
                };
                let x = center - dy.signum() * sign * offset - run / 2;
                if x <= line.last()?.0 {
                    return None;
                }
                line.push((x, lane));
                lane += dy;
                line.push((x + run, lane));
            }
            let leave = back - (z - offset).abs();
            if lane != f.shift + offset || leave <= line.last()?.0 {
                return None;
            }
            line.extend([(leave, lane), (back, f.shift + z), (f.span, f.shift + z)]);
            let mut face = f.face[0];
            let pad = b.via(f.start, None);
            let via_pitch = c.via_pitch_um.unwrap_or(c.pitch);
            let shift = (via_pitch - c.pitch) / 2;
            let straight = if shift > 0 {
                pad.anti / 2 + b.d.line / 2
            } else {
                0
            };
            let zone = shift + straight;
            let via_gap = (2 * zone + via_pitch + b.d.gap * 2).max(pad.land + b.d.gap * 2);
            let transitions: Vec<i32> = (0..self.change as i32)
                .map(|k| f.span * phase / 8 + (k * 2 + 1 - self.change as i32) * via_gap / 2)
                .collect();
            for segment in line.windows(2) {
                let [(x, y), (u, v)] = [segment[0], segment[1]];
                if (x, y) == (u, v) {
                    continue;
                }
                let mut here = f.point(x, y);
                if y == v {
                    for &vx in &transitions {
                        if vx <= x + b.d.line + zone || vx >= u - b.d.line - zone {
                            continue;
                        }
                        let yv = y + sign * shift;
                        if shift > 0 {
                            let a = f.point(vx - zone, y);
                            let t = f.point(vx - straight, yv);
                            r.lines.extend([(here, a, face), (a, t, face)]);
                            here = t;
                        }
                        let p = f.point(vx, yv);
                        r.lines.push((here, p, face));
                        r.vias.push(b.via(p, None));
                        face = b.n() + 1 - face;
                        here = p;
                        if shift > 0 {
                            let t = f.point(vx + straight, yv);
                            let z = f.point(vx + zone, y);
                            r.lines.extend([(p, t, face), (t, z, face)]);
                            here = z;
                        }
                    }
                }
                r.lines.push((here, f.point(u, v), face));
            }
            if face != f.face[1] || r.vias.len() != self.change {
                return None;
            }
        }
        Some(runs)
    }

    fn candidates(&self) -> Vec<Vec<(i32, i32)>> {
        let f = &self.path;
        let mut choices = vec![];
        if f.shift == 0 {
            choices.push(vec![]);
        } else {
            for ratio in [4, 3, 5, 2, 6] {
                choices.push(vec![(f.span * ratio / 8, f.shift)]);
            }
        }
        // Derive bypass heights and bend stations from swept obstacle bounds.
        let mut obstacles = vec![];
        for &(p, d) in &self.b.holes {
            obstacles.push((p, self.b.d.rules.npth_antipad(d) / 2))
        }
        for pin in &self.b.pins {
            if !self.c.nets.contains(&pin.net) {
                let s = pin.shape();
                obstacles.push((pin.at, (s.hi.0 - s.lo.0).max(s.hi.1 - s.lo.1) / 2));
            }
        }
        for &(_, p, size) in &self.b.d.rules.exclusion {
            obstacles.push((p, size.0.max(size.1) / 2))
        }
        let clearance = self.c.pitch / 2 + self.b.d.line / 2 + self.b.d.gap + self.b.d.grid;
        let mut detours = Set::new();
        for (p, radius) in obstacles {
            let v = p.minus(f.start);
            let x = proj(v, f.u);
            let y = proj(v, f.n);
            let reach = radius + clearance;
            if !(0..f.span).contains(&x) || y - reach > f.shift.max(0) || y + reach < f.shift.min(0)
            {
                continue;
            }
            for h in [y + reach, y - reach] {
                let start = x - reach - self.c.pitch;
                let end = x + reach + self.c.pitch;
                if start > 0 && end < f.span {
                    detours.insert((h.abs() + (h - f.shift).abs(), start, end, h));
                }
            }
        }
        for (_, a, z, h) in detours.into_iter().take(128) {
            choices.push(vec![(a, h), (z, f.shift - h)]);
        }
        let height =
            ((i64::from(self.c.min_length) - i64::from(f.span)).clamp(0, 100000) as i32) / 2;
        for d in [
            0,
            self.b.d.grid * 2,
            self.c.pitch,
            self.c.pitch * 2,
            self.c.pitch * 4,
        ] {
            for side in [-1, 1] {
                let h = side * (height + 2 * clearance + d);
                choices.push(vec![(f.span / 3, h), (f.span * 2 / 3, f.shift - h)]);
            }
        }
        choices
    }

    fn verify(&self, mut runs: [Run; 2], base: &[Run], side: i32) -> Res<Vec<Run>> {
        let b = self.b;
        let c = self.c;
        let mut all = base.to_vec();
        let assigned = tap::bridge(b, c, &self.path, &mut runs, &mut all)?;
        for (j, r) in runs.iter_mut().enumerate() {
            attach(b, c, j, r, &assigned)?;
        }
        for (a, z) in runs[0].vias.iter().zip(&runs[1].vias).take(self.change) {
            let center = Pt((a.at.0 + z.at.0) / 2, (a.at.1 + z.at.1) / 2);
            let margin = ((a.land + a.anti) / 2 + b.proc.min_line).max(a.land + b.d.gap);
            let shift = c.via_pitch_um.unwrap_or(c.pitch) / 2 + margin + b.proc.etch * 2;
            let direction = if side.abs() == 1 {
                self.path.n
            } else {
                self.path.u
            };
            let v = b.via(center.plus(times(direction, side.signum() * shift)), None);
            let ground = all
                .iter_mut()
                .find(|r| r.net == b.d.ground)
                .ok_or("E_PAIR no routed ground")?;
            if !ground.vias.iter().any(|r| {
                r.at.d2(a.at).max(r.at.d2(z.at)) <= i64::from(c.stitch).pow(2)
                    && r.first <= a.first
                    && r.last >= a.last
            }) {
                ground.vias.push(v);
            }
        }
        for (j, r) in runs.iter().enumerate() {
            rail(b, c, r, j)?;
        }
        all.extend(runs);
        review(b, &all)?;
        route::replay(b, &all)?;
        Ok(all)
    }
}

fn solve(b: &Board, c: &Pair, base: &[Run], budget: usize, spent: &mut usize) -> Res<Vec<Run>> {
    let path = Ribbon::from(c, b)?;
    let mut previous = None;
    if c.transitions == Some(2) && c.max_stub_um.is_some() && c.via_pitch_um.is_some() {
        match fold::solve(b, c, Ribbon::from(c, b)?, base, budget, spent) {
            Ok(routes) => return Ok(routes),
            Err(reason) if c.fold_reserve_um.is_some() => return Err(reason),
            Err(reason) if *spent >= budget => {
                return Err(format!("link budget {budget}: {reason}"));
            }
            Err(reason) if *spent > 0 => previous = Some((*spent, reason)),
            Err(_) => {}
        }
    }
    let explain = |total: usize, reason: &str| match &previous {
        Some((used, fold)) => format!("{fold} | fallback {}: {reason}", total - *used),
        None => reason.to_owned(),
    };
    let ends = c.ends(b)?;
    let change = c
        .transitions
        .unwrap_or(usize::from(path.face[0] != path.face[1]));
    let mut lead = ends.map(|pins| {
        pins.iter()
            .filter_map(|pin| pin.land.as_ref())
            .map(|pad| proj(pad.size, path.u).abs() / 2)
            .max()
            .unwrap_or(0)
            + b.d.line / 2
            + b.d.gap
    });
    // An aligned shunt is a mandatory through point. Keep the launch
    // straight through the land before tapering to the specified pitch.
    if c.inline_shunts() {
        for (j, net) in c.nets.iter().enumerate() {
            for &i in &b.nets[net] {
                let p = &b.pins[i];
                let v = p.at.minus(ends[0][j].at);
                let station = proj(v, path.u);
                if p.id != c.pins[1][j]
                    && p.l == path.face[0]
                    && station > 0
                    && station < path.span
                    && proj(v, path.n) == 0
                    && let Some(land) = &p.land
                {
                    let through = station + proj(land.size, path.u).abs() / 2 + b.d.line / 2;
                    lead[0] = lead[0].max(through);
                }
            }
        }
    }
    let frame = Frame {
        b,
        c,
        path,
        lead,
        change,
    };
    let phases: &[i32] = if change == 0 {
        &[4]
    } else {
        &[4, 3, 5, 2, 6, 1, 7]
    };
    let sides: &[i32] = if change == 0 { &[1] } else { &[1, -1, 2, -2] };
    let mut reason = "no geometric candidate".to_owned();
    for moves in frame.candidates() {
        if frame.path.quarter
            && !moves.is_empty()
            && moves != [(frame.path.span / 2, frame.path.shift)]
        {
            continue;
        }
        for (diagonal, widen) in [(false, false), (true, false), (false, true), (true, true)] {
            if widen && (frame.path.shift != 0 || moves.len() != 2 || moves[0].1 <= 0) {
                continue;
            }
            if diagonal && (moves.is_empty() || frame.path.quarter) {
                continue;
            }
            for extra in [0, b.d.grid * 2, b.d.grid * 5, b.d.grid * 10] {
                if frame.path.quarter && extra != 0 {
                    continue;
                }
                for &phase in phases {
                    for &side in sides {
                        if *spent >= budget {
                            return Err(format!(
                                "link budget {budget}: {}",
                                explain(*spent, &reason)
                            ));
                        }
                        *spent += 1;
                        let candidate = if frame.path.quarter {
                            frame.path.path(b, c, 0, frame.path.span * phase / 8, 0)
                        } else {
                            frame.lanes(&moves, diagonal, widen, extra, phase)
                        };
                        let Some(runs) = candidate else { break };
                        match frame.verify(runs, base, side) {
                            Ok(r) => return Ok(r),
                            Err(e) if e.contains("stub") => reason = e,
                            Err(e) if !reason.contains("stub") => reason = e,
                            Err(_) => (),
                        }
                    }
                }
            }
        }
    }
    Err(format!(
        "link search exhausted {spent}: {}",
        explain(*spent, &reason)
    ))
}

pub(crate) fn route(b: &Board, c: &Pair, base: &[Run], budget: usize) -> (Res<Vec<Run>>, usize) {
    let mut spent = 0;
    let result = if budget == 0 {
        Err("link budget 0".into())
    } else {
        solve(b, c, base, budget, &mut spent)
    };
    (result, spent)
}
