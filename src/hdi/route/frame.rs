//! Route a single, geometry-canonical orientation. Motion is rigid and in
//! plane. The physical board, its bindings and its layer order never change.
use super::*;

#[derive(Clone, Copy)]
struct Frame {
    turns: i32,
    size: Pt,
}

impl Frame {
    fn point(self, Pt(x, y): Pt) -> Pt {
        let Pt(w, h) = self.size;
        match self.turns {
            1 => Pt(h - y, x),
            2 => Pt(w - x, h - y),
            3 => Pt(y, w - x),
            _ => Pt(x, y),
        }
    }
    fn span(self, p: Pt) -> Pt {
        if self.turns % 2 == 1 { Pt(p.1, p.0) } else { p }
    }
    fn heading(self, deg: i32) -> i32 {
        (deg + 90 * self.turns) % 360
    }
    fn inverse(self) -> Self {
        Self {
            turns: (4 - self.turns) % 4,
            size: self.span(self.size),
        }
    }
    fn side(self, edge: &mut String) -> Res<()> {
        const SIDES: [&str; 4] = ["top", "right", "bottom", "left"];
        let i = SIDES
            .iter()
            .position(|s| s == edge)
            .ok_or("E_FRAME unknown edge")?;
        *edge = SIDES[(i + self.turns as usize) % 4].to_owned();
        Ok(())
    }
    fn deck(self, b: &Board) -> Res<Deck> {
        let mut d = b.d.clone();
        d.size = self.span(d.size);
        for p in &mut d.parts {
            p.at = self.point(p.at);
            p.rot = self.heading(p.rot);
        }
        // Mount offsets and land coordinates are package-local.
        for (pt, _) in &mut d.npth {
            *pt = self.point(*pt);
        }
        for (side, _) in d.overhang.values_mut() {
            self.side(side)?;
        }
        let rules = &mut d.rules;
        for (side, _, angle) in rules.edge.values_mut().flatten() {
            self.side(side)?;
            *angle = self.heading(*angle);
        }
        for angle in rules.rotation.values_mut().flatten() {
            *angle = self.heading(*angle);
        }
        for (lo, hi) in rules.window.values_mut() {
            // The original window may include unconstrained i32 endpoints.
            // Refuse unrepresentable rotations instead of altering the window.
            for &Pt(x, y) in [&*lo, &*hi] {
                require(
                    (!matches!(self.turns, 2 | 3) || self.size.0.checked_sub(x).is_some())
                        && (!matches!(self.turns, 1 | 2) || self.size.1.checked_sub(y).is_some()),
                    "frame window overflow",
                )?;
            }
            let a = self.point(*lo);
            let z = self.point(*hi);
            *lo = Pt(a.0.min(z.0), a.1.min(z.1));
            *hi = Pt(a.0.max(z.0), a.1.max(z.1));
        }
        for (_, pt, span) in &mut rules.exclusion {
            *pt = self.point(*pt);
            *span = self.span(*span);
        }
        for (_, pt, span, _) in &mut rules.no_body {
            *pt = self.point(*pt);
            *span = self.span(*span);
        }
        Ok(d)
    }
    fn map_run(self, run: &mut Run) {
        for (a, z, _) in &mut run.lines {
            *a = self.point(*a);
            *z = self.point(*z);
        }
        for v in &mut run.vias {
            v.at = self.point(v.at);
        }
    }
}

fn frame(b: &Board) -> Frame {
    (0..4)
        .map(|turns| Frame {
            turns,
            size: b.d.size,
        })
        .min_by_key(|f| {
            // Compare aspect first, then sorted terminal groups. Net labels
            // never steer the frame. Parts break exact geometric symmetries.
            let size = f.span(b.d.size);
            let mut groups = vec![];
            for ids in b.nets.values() {
                let mut row = ids
                    .iter()
                    .map(|&i| {
                        let p = &b.pins[i];
                        (
                            f.point(p.at),
                            p.l,
                            p.array,
                            f.span(p.land.as_ref().unwrap().size),
                        )
                    })
                    .collect::<Vec<_>>();
                row.sort_unstable();
                groups.push(row);
            }
            groups.sort_unstable();
            let mut holes = b
                .holes
                .iter()
                .map(|&(p, t)| (f.point(p), t))
                .collect::<Vec<_>>();
            holes.sort_unstable();
            let mut keepouts =
                b.d.rules
                    .exclusion
                    .iter()
                    .map(|&(l, p, t)| (l, f.point(p), f.span(t)))
                    .collect::<Vec<_>>();
            keepouts.sort_unstable();
            let mut parts =
                b.d.parts
                    .iter()
                    .map(|p| (f.point(p.at), &p.id, f.heading(p.rot)))
                    .collect::<Vec<_>>();
            parts.sort_unstable();
            (size.1, size.0, groups, holes, keepouts, parts)
        })
        .unwrap()
}

pub(super) fn solve(b: &Board, lib: &Value, q: &Value) -> Res<Solution> {
    let start = Instant::now();
    require(
        q.get("op").is_none_or(|v| v == "solve" || v == "compare")
            && b.d.locked.is_empty()
            && b.d.probes.is_empty()
            && b.d.pairs.is_empty()
            && b.d.coupled.is_empty()
            && b.pins.iter().any(|p| p.array),
        "frame requires fresh fixed array endpoints",
    )?;
    let limit = q
        .get("board_limit")
        .map(|v| {
            v.as_u64()
                .and_then(|u| usize::try_from(u).ok())
                .ok_or("E_FRAME budget")
        })
        .transpose()?;
    let f = frame(b);
    let transformed;
    let chosen = if f.turns == 0 {
        b
    } else {
        transformed = Board::compile(f.deck(b)?, lib)?;
        &transformed
    };
    let mut answer = endpoints::normalized(chosen, limit)?;
    for run in &mut answer.runs {
        f.inverse().map_run(run);
    }
    require(
        b.verify(&answer.runs)? == answer.open,
        "frame inverse verification",
    )?;
    answer.diagnostic["frame"] = json!({"degrees":90*f.turns,"verified":true,"solves":1});
    answer.us = start.elapsed().as_micros();
    Ok(answer)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rigid_frame_roundtrip() {
        let size = Pt(41359, 25653);
        for turns in 0..4 {
            let frame = Frame { turns, size };
            let back = frame.inverse();
            for p in [Pt(0, 0), size, Pt(511, 93), Pt(-37, 156)] {
                assert_eq!(p, back.point(frame.point(p)));
            }
            for edge in ["left", "top", "right", "bottom"] {
                let mut value = edge.to_string();
                frame.side(&mut value).unwrap();
                back.side(&mut value).unwrap();
                assert_eq!(edge, value);
            }
            assert_eq!(back.heading(frame.heading(270)), 270);
        }
    }
}
