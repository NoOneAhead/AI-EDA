//! Bounded, transactional displacement. Only automatic parts intersecting a
//! sampled landing site may move. The normal exact placer validates each trial.
use super::*;
use std::collections::BTreeSet;

impl Layout<'_> {
    fn retry(&mut self, p: Part, pose: Placement, wiring: &[Wire<'_>]) -> Res<()> {
        // The normal near scan does not use the auto lattice. Charge its whole
        // bounding square on retries so displacement cannot reset the budget.
        if let Placement::Near(_, d) = &pose {
            let span = 2 * (d / self.board.rules.grid + 1) + 1;
            let cost = (span as usize).pow(2);
            self.budget = self
                .budget
                .checked_sub(cost)
                .ok_or("E_BUDGET near placement repair")?;
            for _ in 0..cost.div_ceil(1024) {
                crate::job::checkpoint()?
            }
        }
        self.place(p, pose, wiring)
    }

    fn obstructions(
        &mut self,
        p: &Part,
        pose: &Placement,
        frozen: &BTreeSet<String>,
    ) -> Res<BTreeSet<(usize, Vec<usize>)>> {
        let mut groups = BTreeSet::new();
        let b = &self.board;
        let (lo, hi, free, near) = match pose {
            Placement::Fixed(_) => return Ok(groups),
            Placement::Auto(area, free) => {
                let (lo, hi) = area.unwrap_or((Pt(0, 0), b.size));
                (lo, hi, *free, None)
            }
            Placement::Near(pin, d) => {
                let (pads, body) = geometry(p);
                let target = b.pad(pin)?.at.minus(pads[0].at);
                let delta = Pt(*d, *d);
                (
                    target.minus(delta).plus(body.lo),
                    target.plus(delta).plus(body.hi),
                    false,
                    Some((target, i64::from(*d).pow(2))),
                )
            }
        };
        // A referenced anchor cannot disappear while its children depend on it.
        let anchors: BTreeSet<_> = b
            .poses
            .values()
            .filter_map(|pose| match pose {
                Placement::Near(pin, _) => Some(pin.split_once('.')?.0),
                _ => None,
            })
            .collect();
        let g = b.rules.grid;
        let bounds = Shape {
            lo,
            hi,
            radius: 0,
            diagonal: 0,
        };
        let possible = self
            .bodies
            .iter()
            .enumerate()
            .filter_map(|(i, (s, id))| {
                let movable = !frozen.contains(id)
                    && !anchors.contains(id.as_str())
                    && !matches!(b.poses[id], Placement::Fixed(..));
                s.too_close(bounds, b.mech.margin.max(900))
                    .then_some((i, movable))
            })
            .collect::<Vec<_>>();
        if !possible.iter().any(|x| x.1) {
            return Ok(groups);
        }
        let mut probe = p.clone();
        for rot in [0, 90, 180, 270] {
            if !free && rot != p.rot {
                continue;
            }
            probe.rot = rot;
            let (pads, body) = geometry(&probe);
            let grid = |x: i32, z: i32| {
                let (a, b) = ((x + g - 1).div_euclid(g), z.div_euclid(g));
                let step = ((b - a) / 16).max(1) as usize;
                (a..=b).step_by(step).chain((a <= b).then_some(b))
            };
            for x in grid(lo.0 - body.lo.0, hi.0 - body.hi.0) {
                for y in grid(lo.1 - body.lo.1, hi.1 - body.hi.1) {
                    if self.budget == 0 {
                        return Err("E_BUDGET auto placement repair".into());
                    }
                    self.budget -= 1;
                    if self.budget & 1023 == 0 {
                        crate::job::checkpoint()?
                    }
                    let at = Pt(x * g, y * g);
                    if near.is_some_and(|(target, d)| at.d2(target) > d) {
                        continue;
                    }
                    let s = body.shifted(at);
                    let mut hit = vec![];
                    for &(i, movable) in &possible {
                        if self.body_conflict(pads[0].layers(), s, i) {
                            if !movable || hit.len() >= 4 {
                                hit.clear();
                                break;
                            }
                            hit.push(i);
                        }
                    }
                    if !hit.is_empty() {
                        groups.insert((hit.len(), hit));
                    }
                }
            }
        }
        Ok(groups)
    }

    pub(super) fn repair(
        &mut self,
        p: &Part,
        pose: &Placement,
        wiring: &[Wire<'_>],
        frozen: &BTreeSet<String>,
    ) -> Res<bool> {
        self.nearby = None;
        for (_, ids) in self.obstructions(p, pose, frozen)?.into_iter().take(12) {
            // At this stage bind() has not assigned any persistent pad indices.
            // Remove in reverse order so rollback can restore the exact slices.
            let mut removed = vec![];
            for i in ids.into_iter().rev() {
                let part = self.board.parts.remove(i);
                let (body, _) = self.bodies.remove(i);
                let pins = &mut self.board.pads;
                let owns = |pad: &Pad| {
                    pad.id
                        .split_once('.')
                        .is_some_and(|(name, _)| name == part.id)
                };
                let j = pins.iter().position(owns).unwrap();
                let n = pins[j..].iter().take_while(|x| owns(x)).count();
                removed.push((i, part, body, j, pins.drain(j..j + n).collect::<Vec<_>>()));
            }
            if let Some(d) = &mut self.demand {
                d.rebuild(&self.board.pads);
            }
            let base = (
                self.bodies.len(),
                self.board.pads.len(),
                self.diversify,
                self.board.checks.len(),
            );
            let attempt = self.retry(p.clone(), pose.clone(), wiring).and_then(|_| {
                for (_, old, _, _, _) in removed.iter().rev() {
                    let mut moved = old.clone();
                    moved.center = Pt(0, 0);
                    let checks = self.board.checks.len();
                    self.retry(moved, self.board.poses[&old.id].clone(), wiring)?;
                    // Prior near checks refer to pins, not positions. Keep them once.
                    self.board.checks.truncate(checks);
                }
                Ok(())
            });
            let Err(err) = attempt else { return Ok(true) };
            self.nearby = None;
            self.board.parts.truncate(base.0);
            self.bodies.truncate(base.0);
            self.board.pads.truncate(base.1);
            self.diversify = base.2;
            self.board.checks.truncate(base.3);
            for (i, part, body, j, pads) in removed.into_iter().rev() {
                self.bodies.insert(i, (body, part.id.clone()));
                self.board.parts.insert(i, part);
                self.board.pads.splice(j..j, pads);
            }
            if let Some(d) = &mut self.demand {
                d.rebuild(&self.board.pads);
            }
            if !(err.starts_with("E_AUTO ") || err.starts_with("E_NEAR ")) {
                return Err(err);
            }
        }
        Ok(false)
    }
}
