//! Final fallback for an explicit assembly fixture. Start on real copper,
//! add at most one stock through barrel, and test the opposite face.
use super::*;

impl Search<'_> {
    pub(super) fn across(
        &mut self,
        b: &Board,
        runs: &[Run],
        net: &str,
        points: &[Point],
    ) -> Res<Option<(Board, Vec<Run>)>> {
        let i = runs
            .iter()
            .position(|r| r.net == net)
            .ok_or("missing access net")?;
        let line = &runs[i];
        if b.d.through_um.is_none()
            || !matches!(b.n(), 2 | 4)
            || b.d.locked.contains(net)
            || line.probe.is_some()
            || b.d.pairs.iter().any(|(a, z, _)| a == net || z == net)
            || b.d.coupled.iter().any(|p| p.nets.contains(&line.net))
            || !matches!(
                self.blocked.get(net).map(String::as_str),
                Some("no_anchor" | "surface_exhausted")
            )
        {
            return Ok(None);
        }
        let world = route::replay(b, runs)?;
        let all = Fixture {
            face: "both".into(),
            ..self.f.clone()
        };
        let origins: Vec<_> = anchors(b, line, &all)
            .into_iter()
            .filter(|(l, _)| self.f.allows(b.n() + 1 - *l, b.n()))
            .collect();
        if origins.is_empty() {
            return Ok(None);
        }
        let width = b.width(net);
        let offsets = offsets(false);
        let mut holes = Set::new();
        let mut reachable = false;
        for &(_, step) in &offsets {
            for &(side, seed) in &origins {
                if self.checks >= self.budget || self.rejected >= 128 {
                    self.blocked.insert(net.to_string(), "budget".into());
                    return Ok(None);
                }
                self.checks += 1;
                let at = seed.plus(step);
                let l = b.n() + 1 - side;
                let via = b.via(at, None);
                let origin = departure(line, side, seed, at);
                if holes.contains(&(side, at))
                    || (origin != at && !world.clear(net, Shape::stroke(origin, at, width), side))
                    || !world.drill(net, &via)
                {
                    continue;
                }
                holes.insert((side, at));
                let mut candidate = runs.to_vec();
                let changed = &mut candidate[i];
                if origin != at {
                    changed.lines.push((origin, at, side));
                }
                changed.vias.push(via);
                // Reject the new drill even if it would only dislodge a
                // previously accepted contact on a different net or face.
                if points.iter().any(|p| {
                    !via_clear(self.nominal, self.nominal, b, &candidate, p.at, p.layer)
                        || !self.nominal.drill_clear(b, &candidate, p.at, p.layer)
                }) {
                    self.drill_rejections += 1;
                    continue;
                }
                let Ok(next) = route::replay(b, &candidate) else {
                    continue;
                };
                if !carrier::slot_guard::survey(&next, net).is_ok_and(|s| s.clear()) {
                    continue;
                }
                reachable = true;
                for &(_, exit) in offsets.iter().skip(1) {
                    if self.checks >= self.budget || self.rejected >= 128 {
                        self.blocked.insert(net.to_string(), "budget".into());
                        return Ok(None);
                    }
                    self.checks += 1;
                    let p = at.plus(exit);
                    if origin.taxicab(at) + at.taxicab(p) > MAX_BEND_LENGTH
                        || !self.f.fits(b, p, l, points, None)
                        || !via_clear(self.f, self.nominal, b, &candidate, p, l)
                        || !next.terminal(net, p, l)
                        || !next.clear(net, Shape::stroke(at, p, width), l)
                    {
                        continue;
                    }
                    if let Some(mut trial) =
                        self.contact(&next, &candidate, i, l, &[at, p], true)?
                    {
                        trial.edit["entry"] = json!({"at":origin,"layer":side,"via":at});
                        trial.edit["added_um"] = json!(trial.runs[i].length() - line.length());
                        self.additions.push(trial.edit);
                        self.blocked.remove(net);
                        return Ok(Some((trial.board, trial.runs)));
                    }
                }
            }
        }
        self.blocked.insert(
            net.to_string(),
            if reachable {
                "via_exit_blocked"
            } else {
                "via_search_exhausted"
            }
            .into(),
        );
        Ok(None)
    }
}
