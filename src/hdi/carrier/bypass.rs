//! Close a local bypass on an already routed power trunk. Retain every
//! old endpoint, line index, width and hole. Never cut a shared fanout.
use super::*;

#[cfg(test)]
pub(super) mod tests;

// Project straight segments onto the direction from the first pad to the
// second. Partial overlaps and through-running segments would require
// splitting old copper to give check_bypass an explicit junction.
fn gaps(run: &Run, start: Pt, end: Pt) -> Res<Vec<(Pt, Pt)>> {
    let Pt(dx, dy) = end.minus(start);
    let len = dx.abs().max(dy.abs());
    require(
        len > 0 && (dx == 0 || dy == 0 || dx.abs() == dy.abs()),
        "unaligned bypass",
    )?;
    let point = |t: i32| start.plus(Pt(t * dx.signum(), t * dy.signum()));
    let project = |p: Pt| {
        let v = p.minus(start);
        let t = if dx == 0 {
            v.1 * dy.signum()
        } else {
            v.0 * dx.signum()
        };
        (p == point(t)).then_some(t)
    };
    let mut spans = vec![];
    for &(a, z, layer) in &run.lines {
        if layer == 1
            && let (Some(u), Some(v)) = (project(a), project(z))
        {
            let (lo, hi) = (u.min(v), u.max(v));
            if hi > 0 && lo < len {
                spans.push((lo, hi));
            }
        }
    }
    spans.sort_unstable();
    let mut left = 0;
    let mut add = vec![];
    for (lo, hi) in spans {
        require(lo >= left && hi <= len, "ambiguous bypass overlap")?;
        if lo > left {
            add.push((point(left), point(lo)));
        }
        left = hi;
    }
    if left < len {
        add.push((point(left), end));
    }
    Ok(add)
}

/// A deterministic post-route operation with no path search or extra budget.
/// A failed transaction leaves the supplied copper byte-for-byte unchanged.
pub(in crate::hdi) fn append(b: &Board, runs: &mut [Run], rules: &Value) -> V {
    let rows: Vec<(String, String, i32, i32)> = parse(rules)?;
    require(
        !rows.is_empty() && b.d.rules.power.is_some(),
        "missing power bypass rules",
    )?;
    // verify also runs the independent trunk audit on a complete board.
    require(b.verify(runs)?.is_empty(), "open bypass input")?;
    let mut next = runs.to_vec();
    let mut edits = vec![];
    let pin = |id: &str| {
        b.pins
            .iter()
            .find(|p| p.id == id)
            .ok_or_else(|| format!("E_BYPASS missing {id}"))
    };
    for row @ (source, target, radius, limit) in &rows {
        let (a, z) = (pin(source)?, pin(target)?);
        let net = &a.net;
        require(
            !net.is_empty()
                && net == &z.net
                && a.at != z.at
                && a.l == 1
                && z.l == 1
                && (a.at.d2(z.at) as f64).sqrt() <= f64::from((*radius).min(*limit)),
            "bypass terminals or limits",
        )?;
        if fanout::check_bypass(b, &next, &json!([row])).is_ok() {
            continue;
        }
        let width = b.d.line;
        require(
            b.d.rules.width_um.contains_key(net)
                && b.width(net) > width
                && !b.d.locked.contains(net)
                && !b.d.pairs.iter().any(|(p, q, _)| p == net || q == net)
                && !b.d.coupled.iter().any(|pair| pair.nets.contains(net)),
            "protected or unclassified bypass net",
        )?;
        let r = next
            .iter_mut()
            .find(|r| &r.net == net)
            .ok_or("E_BYPASS missing copper")?;
        for (from, to) in gaps(r, a.at, z.at)? {
            let index = r.lines.len();
            r.lines.push((from, to, 1));
            r.width_um.insert(index, width);
            edits.push(
                json!({"source":source,"target":target,"net":net,"index":index,
                "layer":1,"from":from,"to":to,"width_um":width}),
            );
        }
    }
    // Rebuild all clearances and connectivity, including unrelated nets.
    if !edits.is_empty() {
        require(b.verify(&next)?.is_empty(), "open bypass output")?;
    }
    let bypass = fanout::check_bypass(b, &next, rules)?;
    let trunks = route::power_audit(b, &next)?;
    require(trunks["ok"] == true, "power paths after bypass")?;
    let result = json!({"before_sha256":hash(&json!(runs).to_string()),
        "after_sha256":hash(&json!(&next).to_string()),"edits":edits,"bypass":bypass,"trunks":trunks});
    runs.swap_with_slice(&mut next);
    Ok(result)
}
