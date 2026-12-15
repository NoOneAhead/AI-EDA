//! Extra screen for a proposed copper revision only. Never a CAM verdict.
use super::*;
mod bridge;
#[cfg(test)]
mod tests;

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
