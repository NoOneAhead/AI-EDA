//! Replace the remote leaf of a non-plane supply by a short, top-side
//! connection. Use explicit stroke ends only and verify all copper again.
use super::*;

fn trim(r: &mut Run, mut p: Pt, end: Pt, width: i32) -> bool {
    let mut layer = 1;
    let mut crossed = false;
    let mut changed = false;
    loop {
        if p == end {
            return changed;
        }
        if let Some(i) = r.vias.iter().position(|v| v.at == p) {
            // Stop at the next via, which still carries the trunk.
            if crossed {
                return true;
            }
            if r.vias[i].drill != Drill::Through || r.vias[i].vip {
                return false;
            }
            let mut layers = r
                .lines
                .iter()
                .filter(|&&(x, y, _)| x == p || y == p)
                .map(|v| v.2);
            let Some(l) = layers.next() else { return false };
            // A same-side fanout can leave a through drill with neither a
            // layer transition nor another branch. Reject implicit contacts.
            let pad = Shape::circle(p, r.vias[i].land);
            if layers.next().is_some()
                || r.lines
                    .iter()
                    .any(|&(x, y, _)| x != p && y != p && pad.touches(Shape::stroke(x, y, width)))
            {
                return false;
            }
            r.vias.remove(i);
            layer = l;
            crossed = true;
        }
        let mut adjacent = r
            .lines
            .iter()
            .enumerate()
            .filter(|&(_, &(x, y, l))| l == layer && (x == p || y == p));
        let Some((j, &(x, y, _))) = adjacent.next() else {
            return false;
        };
        if adjacent.next().is_some() {
            return changed;
        }
        r.lines.remove(j);
        p = if x == p { y } else { x };
        changed = true;
    }
}

// Keep branch points as explicit nodes and emit each collinear interval once.
fn fill(r: &mut Run, p: Pt, z: Pt) {
    let horizontal = p.1 == z.1;
    let along = |a: Pt| if horizontal { a.0 } else { a.1 };
    let aligned = |a: Pt| if horizontal { a.1 == p.1 } else { a.0 == p.0 };
    let mut knots = vec![p, z];
    let mut spans = vec![];
    let (lo, hi) = (along(p).min(along(z)), along(p).max(along(z)));
    r.lines.retain(|&(x, y, l)| {
        if l != 1 {
            return true;
        }
        for a in [x, y] {
            if aligned(a) && (lo..=hi).contains(&along(a)) {
                knots.push(a)
            }
        }
        if aligned(x) && aligned(y) && along(x).min(along(y)) < hi && along(x).max(along(y)) > lo {
            knots.extend([x, y]);
            spans.push((along(x).min(along(y)), along(x).max(along(y))));
            false
        } else {
            true
        }
    });
    knots.sort_by_key(|a| along(*a));
    knots.dedup();
    spans.push((lo, hi));
    for endpoints in knots.windows(2) {
        let (a, b) = (endpoints[0], endpoints[1]);
        if spans
            .iter()
            .any(|&(left, right)| left <= along(a) && right >= along(b))
        {
            r.lines.push((a, b, 1));
        }
    }
}
pub(super) fn shorten(b: &Board, solution: &mut Value, driver: &str, cap: &str) -> V {
    let find = |id: &str| {
        b.pins
            .iter()
            .find(|p| p.id == id)
            .ok_or("E_BYPASS missing terminal")
    };
    let u = find(driver)?;
    let c = find(cap)?;
    require(
        c.net == u.net && b.plane(&u.net).is_none(),
        "local supply identity",
    )?;
    let mut runs: Vec<Run> = parse(&solution["routes"])?;
    let r = runs
        .iter_mut()
        .find(|r| r.net == u.net)
        .ok_or("E_BYPASS missing copper")?;
    let (p, z) = (u.at, c.at);
    let mut report = json!({"ends":[driver,cap],"manhattan_um":p.taxicab(z),"direct":false,
        "vias_before":r.vias.len(),"vias_after":r.vias.len(),"state":"no_clear_straight_segment"});
    if p.0 != z.0 && p.1 != z.1 || p == z || p.taxicab(z) > 3000 {
        return Ok(report);
    }
    if !trim(r, z, p, b.width(&u.net)) {
        return Ok(report);
    }
    let span = Shape::stroke(p, z, b.width(&u.net));
    if r.vias
        .iter()
        .any(|v| span.touches(Shape::circle(v.at, v.land)))
    {
        return Ok(report);
    }
    fill(r, p, z);
    let n = r.vias.len();
    match b.verify(&runs) {
        Ok(missing) if missing.is_empty() => {
            report["direct"] = json!(true);
            report["state"] = json!("direct_top");
            report["vias_after"] = json!(n);
            solution["routes"] = json!(runs);
        }
        Ok(missing) => report["open"] = json!(missing),
        Err(e) => report["conflict"] = json!(e),
    }
    Ok(report)
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn shared_prefix_is_a_single_branch() {
        let mut r = Run {
            lines: vec![
                (Pt(3, 0), Pt(0, 0), 1),
                (Pt(3, 0), Pt(4, 1), 1),
                (Pt(2, 0), Pt(4, 0), 2),
            ],
            ..Default::default()
        };
        fill(&mut r, Pt(7, 0), Pt(0, 0));
        assert_eq!(r.lines.len(), 4);
        assert!(r.lines.contains(&(Pt(0, 0), Pt(3, 0), 1)));
        assert!(r.lines.contains(&(Pt(3, 0), Pt(7, 0), 1)));
        assert!(r.lines.contains(&(Pt(2, 0), Pt(4, 0), 2)));
    }
    #[test]
    fn preserve_other_leaf() {
        let mut r = Run {
            lines: vec![
                (Pt(0, 0), Pt(2, 0), 1),
                (Pt(2, 0), Pt(4, 0), 1),
                (Pt(2, 0), Pt(2, 5), 1),
            ],
            ..Default::default()
        };
        assert!(trim(&mut r, Pt(0, 0), Pt(4, 0), 1));
        assert_eq!(r.lines.len(), 2);
        assert!(r.lines.iter().all(|t| t.0 == Pt(2, 0)));
    }
}
