//! Extra screen for a proposed copper revision only. Never a CAM verdict.
use super::*;
mod bridge;
pub(super) use bridge::covered;
#[cfg(test)]
mod tests;

#[derive(Default, PartialEq, Eq, Serialize)]
pub(in crate::hdi) struct Openings {
    pub slits: Vec<(usize, Pt)>,
    pub cavities: Vec<(usize, Pt)>,
    #[serde(skip)]
    cells: Map<(usize, Pt), Vec<Pt>>,
}

impl Openings {
    pub fn clear(&self) -> bool {
        self.slits.is_empty() && self.cavities.is_empty()
    }
    // A wider stroke can bury a flood seed without filling the far end
    // of a void. Width changes only add copper. Require full coverage of
    // each disappearing region, including its uncertain boundary cells.
    pub fn fills_removed(&self, old: &Self, layer: usize, stroke: Shape) -> bool {
        // A tangent end cap can hide the slit from the nearest-point
        // check while leaving a crescent trapped between the land and bend.
        // Keep the same full-cell overlap required for a sealed region.
        old.slits
            .iter()
            .all(|&(l, p)| self.slits.contains(&(l, p)) || (layer == l && pocket::full(stroke, p)))
            && old.cavities.iter().all(|key| {
                self.cavities.contains(key)
                    || (layer == key.0
                        && old.cells.get(key).is_some_and(|cells| {
                            !cells.is_empty() && cells.iter().all(|&p| pocket::full(stroke, p))
                        }))
            })
    }
    pub fn improves(&self, old: &Self) -> bool {
        let count = |s: &Self| s.slits.len() + s.cavities.len();
        count(self) < count(old)
            && self.slits.iter().all(|x| old.slits.contains(x))
            && self.cavities.iter().all(|x| old.cavities.contains(x))
    }
}

/// Sample the same-net surface before access placement. Several seeds can
/// identify the same closed void. Their count is not the CAM defect count.
pub(super) fn exposed_pairs(shapes: &[Shape], gap: i32) -> Res<Vec<[usize; 2]>> {
    Ok(
        bridge::inspect(shapes, gap, &mut bridge::Budget::default())?
            .into_iter()
            .map(|h| h.pair)
            .collect(),
    )
}

pub(in crate::hdi) fn survey(world: &World<'_>, name: &str) -> Res<Openings> {
    let b = world.b;
    let mut budget = bridge::Budget::default();
    let mut pending = Openings::default();
    for layer in [1, b.n()] {
        let shapes: Vec<_> = world
            .marks
            .iter()
            .filter(|m| m.k == name && m.l == layer)
            .map(|m| m.s)
            .collect();
        if shapes.len() < 2 {
            continue;
        }
        for h in bridge::inspect(&shapes, b.d.gap, &mut budget)? {
            let [x, y] = h.chord[0];
            pending
                .slits
                .push((layer, Pt(x.round() as i32, y.round() as i32)));
        }
        for cells in pocket::diagonal::sealed(&shapes)? {
            if let Some(&pt) = cells.iter().min() {
                pending.cavities.push((layer, pt));
                pending.cells.entry((layer, pt)).or_default().extend(cells);
            }
        }
    }
    Ok(pending)
}

/// A contact beside a short bend can leave a narrow slot on each side.
/// Added copper can only cover old slots. Inspect joins involving at least
/// one new primitive, including stubs, and all copper that could cover them.
pub(in crate::hdi) fn contact_clear(world: &World<'_>, r: &Run, start: usize) -> bool {
    let Some((p, layer)) = r.probe else {
        return false;
    };
    let mut shapes = vec![Shape::circle(p, 500)];
    for (i, &(a, z, _)) in r.lines.iter().enumerate().skip(start) {
        shapes.push(Shape::stroke(a, z, world.b.trace_width(r, i)));
    }
    let added = shapes.len();
    let gap = world.b.d.gap;
    let mut ids = Set::new();
    for i in 0..added {
        for (id, m) in world.near(shapes[i], layer, gap) {
            if m.k == r.net && shapes[i].too_close(m.s, gap) && ids.insert(id) {
                shapes.push(m.s);
            }
        }
    }
    bridge::inspect(&shapes, gap, &mut bridge::Budget::default())
        .is_ok_and(|hits| hits.iter().all(|h| h.pair[0] >= added))
}

/// Derive changed nets from the two same-layout route sets. Check every pair
/// on either affected face, including previously occluded slots after removal.
/// The caller retains the baseline for both Err and admissible=false.
pub(super) fn screen(b: &Board, before: &[Run], runs: &[Run]) -> V {
    let old: Map<_, _> = before.iter().map(|r| (r.net.as_str(), r)).collect();
    let keys: Set<_> = runs.iter().map(|r| r.net.as_str()).collect();
    require(
        old.len() == before.len()
            && keys.len() == runs.len()
            && old.len() == runs.len()
            && keys.iter().all(|n| old.contains_key(n)),
        "slot net identity",
    )?;
    let changed: Set<_> = runs
        .iter()
        .filter_map(|r| (old.get(r.net.as_str()) != Some(&r)).then_some(r.net.as_str()))
        .collect();
    require(!changed.is_empty(), "slot unchanged proposal")?;
    require(
        b.n() > 1 && ![1, b.n()].iter().any(|k| b.d.planes.contains_key(k)),
        "slot unsupported outer pour",
    )?;
    let world = route::replay(b, runs)?;
    let mut budget = bridge::Budget::default();
    let mut issues = Vec::new();
    for &name in &changed {
        for layer in [1, b.n()] {
            let metal: Vec<_> = world
                .marks
                .iter()
                .filter(|m| m.l == layer && m.k == name)
                .map(|m| m.s)
                .collect();
            let hits = bridge::inspect(&metal, b.d.gap, &mut budget)
                .map_err(|err| format!("E_SLOT {err} on {name} L{layer}"))?;
            for hit in hits {
                let objects = hit.pair.map(|i| {
                    let c = metal[i];
                    json!({"index":i,"lo":c.lo,"hi":c.hi,"radius":c.radius,"diagonal":c.diagonal})
                });
                issues.push(
                    json!({"net":name,"layer":layer,"objects":objects,"gap_um":hit.gap_um,
                       "open_um":hit.open_um,"bridge_um":hit.chord}),
                );
            }
        }
    }
    Ok(
        json!({"admissible":issues.is_empty(),"qualified":false,"nets":changed,
        "gap_um":b.d.gap,"issues":issues,"pairs":budget.pairs,"primitive_clips":budget.clips,
        "scope":"Same-net surface shortest-join screen, pre-drill Shape geometry only. No closed cavity, etch, mask, CAM or ordering proof."}),
    )
}
