//! Commit only complete escapes. A failed flow or row replay consumes
//! search effort, but contributes no copper to the ordinary fallback.
use super::*;
use flow::perimeter::{fan, rows};

pub(super) fn reserve(b: &Board, m: &mut Meter) -> Res<Option<Map<usize, Run>>> {
    let mut ids = b
        .pins
        .iter()
        .filter(|p| p.array && !p.net.is_empty())
        .collect::<Vec<_>>();
    ids.sort_by_key(|p| p.at);
    let mut counts = Map::new();
    for p in &ids {
        *counts.entry(p.net.as_str()).or_insert(0usize) += 1;
    }
    let Some(quota) = counts.iter().map(|(k, n)| m.left(k) / n).min() else {
        return Ok(None);
    };
    let bound = quota.saturating_mul(ids.len()).min(m.cap - m.work);
    if bound == 0 {
        return Ok(None);
    }
    let Some((work, paths)) = fan(b, bound) else {
        return Ok(None);
    };
    // Charge in spatial order, independent of package table order.
    for (j, p) in ids.iter().enumerate() {
        m.spend(&p.net, work / ids.len() + usize::from(j < work % ids.len()));
    }
    if paths.len() != ids.len() {
        return Ok(None);
    }
    let mut sides = Set::new();
    for path in paths.values() {
        let Some(&(a, z, _)) = path.lines.last() else {
            return Ok(None);
        };
        sides.insert(direction(z.minus(a)));
    }
    if sides.len() > 4 {
        return Ok(None);
    }
    for phase in 0..1usize << sides.len() {
        if m.cap - m.work < ids.len() || counts.iter().any(|(k, &n)| m.left(k) < n) {
            break;
        }
        for (k, &n) in &counts {
            m.spend(k, n);
        }
        if let Some(taps) = rows(b, &paths, phase) {
            let mut check = World::new(b)?;
            if taps
                .values()
                .all(|r| r.vias.len() == 1 && check.insert(r).is_ok())
            {
                return Ok(Some(taps));
            }
        }
    }
    Ok(None)
}
