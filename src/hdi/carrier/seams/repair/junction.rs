//! Geometry-only proposals for redundant paths in dense routing. Preserve
//! explicit branch points even where the original paths merely overlapped.
use super::*;

fn part(r: &Run, removed: Vec<usize>, added: Vec<Edge>) -> Plan {
    let prior: Vec<_> = removed.iter().map(|&i| r.lines[i]).collect();
    Plan {
        delta: length(&added) - length(&prior),
        removed,
        added,
        foot: true,
    }
}

// An axial crossing beside a diagonal creates a right isosceles triangle.
// Its free diameter is 2*inradius - trace width. The incenter must be
// uncovered. Do not infer a cavity just from overlapping centre lines.
pub(super) fn loops(v: &[Feature]) -> Set<(Pt, Pt, Pt)> {
    let mut result = Set::new();
    for &Feature(g, kind) in v {
        if !matches!(kind, Kind::Trace(_)) || g.diagonal == 0 {
            continue;
        }
        let (start, _) = g.ends();
        let mut xs = vec![];
        let mut ys = vec![];
        for &Feature(ax, k) in v {
            if !matches!(k, Kind::Trace(_)) || ax.diagonal != 0 || ax.radius != g.radius {
                continue;
            }
            let hit = if ax.lo.0 == ax.hi.0 {
                Pt(ax.lo.0, start.1 + (ax.lo.0 - start.0) * g.diagonal)
            } else {
                Pt(start.0 + (ax.lo.1 - start.1) * g.diagonal, ax.lo.1)
            };
            if hit.0 < g.lo.0 || hit.0 > g.hi.0 || hit < ax.lo || hit > ax.hi {
                continue;
            }
            if ax.lo.0 == ax.hi.0 {
                xs.push((hit, ax.lo.1..=ax.hi.1));
            } else {
                ys.push((hit, ax.lo.0..=ax.hi.0));
            }
        }
        for (x, height) in xs {
            for (y, span) in &ys {
                if !height.contains(&y.1) || !span.contains(&x.0) || x == *y {
                    continue;
                }
                let right = Pt(x.0, y.1);
                let inset = f64::from((x.0 - y.0).abs()) / (2. + std::f64::consts::SQRT_2);
                let free = 2. * (inset - f64::from(g.radius));
                if free <= 0. || free >= pocket::LIMIT {
                    continue;
                }
                let step = inset.round() as i32;
                let p = right.plus(Pt((y.0 - x.0).signum() * step, (x.1 - y.1).signum() * step));
                if v.iter().all(|f| !f.0.touches(Shape::circle(p, 0))) {
                    result.insert((x.min(*y), x.max(*y), right));
                }
            }
        }
    }
    result
}

// Remove only the hypotenuse. Split every surviving centreline through its
// two ends and the intersection. Every retained segment lies on prior copper.
pub(super) fn prune(r: &Run, l: usize, triangles: &Set<(Pt, Pt, Pt)>) -> Vec<Plan> {
    let mut proposals = vec![];
    for &(x, y, right) in triangles {
        let mut removed = vec![];
        let mut added = Set::new();
        for (i, &(a, z, k)) in r.lines.iter().enumerate() {
            if k != l {
                continue;
            }
            let g = Shape::stroke(a, z, 0);
            let mut points = Set::from([a, z]);
            for p in [x, y, right] {
                if g.touches(Shape::circle(p, 0)) {
                    points.insert(p);
                }
            }
            if points.len() == 2 && (a.min(z), a.max(z)) != (x, y) {
                continue;
            }
            removed.push(i);
            let ordered: Vec<_> = points.into_iter().collect();
            for pair in ordered.windows(2) {
                if (pair[0], pair[1]) != (x, y) {
                    added.insert((pair[0], pair[1], l));
                }
            }
        }
        if !removed.is_empty() && removed.len() <= 12 {
            proposals.push(part(r, removed, added.into_iter().collect()));
        }
    }
    proposals
}

// Where a barrel already touches another axial branch, replace the long
// parallel return by an explicit tee. Clearance and connection checks follow.
pub(super) fn tap(r: &Run, l: usize, seeds: &Set<usize>) -> Set<Plan> {
    let mut out = Set::new();
    for &i in seeds.iter().take(32) {
        let (a, z, _) = r.lines[i];
        for v in &r.vias {
            if v.at != a && v.at != z {
                continue;
            }
            for (j, &(p, q, k)) in r.lines.iter().enumerate() {
                if l != k || i == j || p.0 != q.0 && p.1 != q.1 {
                    continue;
                }
                let (lo, hi) = (p.min(q), p.max(q));
                let m = Pt(v.at.0.clamp(lo.0, hi.0), v.at.1.clamp(lo.1, hi.1));
                if m == p || m == q || v.at == m || v.at.d2(m) > i64::from(v.pad(l) / 2).pow(2) {
                    continue;
                }
                let trial = part(r, vec![i, j], vec![(p, m, l), (m, q, l), (m, v.at, l)]);
                if trial.delta < 0 {
                    out.insert(trial);
                }
                if out.len() >= CAP {
                    return out;
                }
            }
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn inspect(r: &Run) -> Vec<Feature> {
        r.lines
            .iter()
            .enumerate()
            .map(|(i, &(a, z, _))| Feature(Shape::stroke(a, z, 100), Kind::Trace(i)))
            .collect()
    }

    #[test]
    fn cross_is_joined_only_when_a_small_loop_is_redundant() {
        let a = Pt(2000, 2000);
        let p = Pt(2330, 2000);
        let q = Pt(2000, 2330);
        let x = Pt(1560, 2000);
        let y = Pt(2000, 1600);
        let r = Run {
            lines: vec![(x, p, 1), (y, q, 1), (p, q, 1)],
            ..Run::default()
        };
        let ports = Set::from([p, q, x, y]);
        let t = loops(&inspect(&r));
        assert_eq!(t.len(), 1);
        let plan = prune(&r, 1, &t).pop().unwrap();
        let alt = replace(&r, &plan.removed, &plan.added);
        assert!(plan.delta < 0);
        assert!(loops(&inspect(&alt)).is_empty());
        assert_eq!(
            topology(&r.lines, 1, &ports),
            topology(&alt.lines, 1, &ports)
        );
        assert!(alt.lines.iter().all(|&e| opposite(e, a).is_some()));
        let mut covered = inspect(&r);
        covered.push(Feature(Shape::circle(a, 400), Kind::Pin));
        assert!(loops(&covered).is_empty());
        let mut open = inspect(&r);
        open.pop();
        assert!(loops(&open).is_empty());
        let mut large = r.clone();
        for (p, q, _) in &mut large.lines {
            *p = p.plus(*p);
            *q = q.plus(*q);
        }
        assert!(loops(&inspect(&large)).is_empty());
    }

    #[test]
    fn disjoint_face_groups_keep_cross_component_slits() {
        let mut v: Vec<_> = (0..FACE_CAP)
            .map(|i| Feature(Shape::circle(Pt(i as i32 * 1000, 0), 200), Kind::Pin))
            .collect();
        v.push(Feature(
            Shape::stroke(Pt(0, 205), Pt(0, 420), 100),
            Kind::Trace(7),
        ));
        let sample = Survey::measure(&v, 100).unwrap();
        assert_eq!(sample.traces, Set::from([7]));
        assert!(!sample.slits.is_empty());
        assert!(Survey::measure(&vec![v[0]; FACE_CAP + 1], 100).is_err());
    }
}
