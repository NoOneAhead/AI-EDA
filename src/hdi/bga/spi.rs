//! Geometric evidence for subsequent SI review. Do not infer edge rates from
//! the clock divider or assign an impedance to unreferenced segments.
use super::*;
type Segment = (Pt, Pt, usize);
fn overlap((a, z, l): Segment, (p, q, k): Segment) -> Option<(f64, f64)> {
    if l != k {
        return None;
    }
    let d = z.minus(a);
    let x = d.0.signum();
    let y = d.1.signum();
    let v = q.minus(p);
    if x * v.1 != y * v.0 || x == 0 && y == 0 {
        return None;
    }
    let dot = |r: Pt| x * r.0 + y * r.1;
    let shared = dot(z).min(dot(p).max(dot(q))) - dot(a).max(dot(p).min(dot(q)));
    if shared <= 0 {
        return None;
    }
    let norm = f64::from(x * x + y * y).sqrt();
    let e = p.minus(a);
    Some((
        f64::from((x * e.1 - y * e.0).abs()) / norm,
        f64::from(shared) / norm,
    ))
}

pub(super) fn review(b: &Board, runs: &[Run]) -> V {
    let ground = &b.d.ground;
    let layer = b.plane(ground).ok_or("E_BGA reference")?;
    let returns = &runs
        .iter()
        .find(|r| r.net == *ground)
        .ok_or("E_BGA return")?
        .vias;
    let spi: Vec<_> = runs.iter().filter(|r| r.net.starts_with("SPI")).collect();
    require(spi.len() == 8, "SPI copper")?;
    let mut reports = vec![];
    let mut neighbors = vec![];
    let mut totals = [0; 4];
    for (i, r) in spi.iter().enumerate() {
        let mut distant = vec![];
        let mut cuts = vec![];
        let mut obscured = vec![];
        let mut changes = vec![];
        for &(a, z, l) in &r.lines {
            let stroke = Shape::stroke(a, z, b.d.line);
            if l.abs_diff(layer) > 1 {
                distant.push((a, z, l));
            }
            if (l.min(layer) + 1..l.max(layer)).any(|n| b.d.planes.contains_key(&n)) {
                obscured.push((a, z, l));
            }
            let voids: Vec<_> = runs
                .iter()
                .filter(|k| k.net != *ground)
                .flat_map(|k| &k.vias)
                .filter(|v| {
                    v.layers().contains(&layer) && stroke.touches(Shape::circle(v.at, v.anti))
                })
                .map(|v| v.at)
                .collect();
            if !voids.is_empty() {
                cuts.push(json!({"line":[a,z,l],"antipads":voids}));
            }
        }
        for via in &r.vias {
            let near = returns
                .iter()
                .filter(|g| g.first <= via.first && g.last >= via.last)
                .map(|g| g.at.d2(via.at))
                .min()
                .map(|d| (d as f64).sqrt());
            totals[3] += usize::from(near.is_none_or(|v| v > 1500.));
            changes.push(json!({"at":via.at,"nearest_ground_via_um":near}));
        }
        totals[0] += cuts.len();
        totals[1] += distant.len();
        totals[2] += obscured.len();
        reports.push(
            json!({"net":r.net,"xy_um":r.length(),"changes":changes,"nonadjacent":distant,
            "intervening_plane":obscured,"projection_interruptions":cuts}),
        );
        for other in spi.iter().skip(i + 1) {
            let mut closest: Option<(f64, f64, Segment, Segment)> = None;
            for &a in &r.lines {
                for &z in &other.lines {
                    if let Some((dt, len)) = overlap(a, z)
                        && closest
                            .as_ref()
                            .is_none_or(|(d, t, _, _)| dt < *d || dt == *d && len > *t)
                    {
                        closest = Some((dt, len, a, z));
                    }
                }
            }
            if let Some((d, t, a, z)) = closest {
                neighbors.push(
                    json!({"nets":[r.net,other.net],"edge_gap_um":d-f64::from(b.d.line),
                    "parallel_um":t,"lines":[a,z]}),
                );
            }
        }
    }
    Ok(
        json!({"level":0,"reference":layer,"edge_ns":null,"qualified":false,"reports":reports,"parallel":neighbors,
        "summary":{"projection_interruptions":totals[0],"nonadjacent_segments":totals[1],
         "intervening_plane_segments":totals[2],"returns_beyond_1500_um":totals[3]},
        "limits":"GND projection includes own antipads. Nearest parallel overlap for each same-layer SPI pair. Unknown drivers, loading, edge times and effective current return. No signal compliance claim."}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn nearest_diagonal_overlap() {
        let a = (Pt(0, 0), Pt(100, 100), 1);
        let z = (Pt(120, 160), Pt(20, 60), 1);
        let (d, t) = overlap(a, z).unwrap();
        assert!((d - 20. * 2f64.sqrt()).abs() < 1e-9 && (t - 60. * 2f64.sqrt()).abs() < 1e-9);
        assert!(overlap(a, (z.0, z.1, 2)).is_none());
        assert!(overlap(a, (Pt(5, 0), Pt(5, 100), 1)).is_none());
    }
}
