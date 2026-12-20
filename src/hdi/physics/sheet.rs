//! Optional subcell thermal reduction, independent of the routing grid.
//! Isothermal slices across the heat-flow direction, in series between
//! neighbouring cell centres. This is still a thin-sheet approximation.
use super::*;
mod raster;
pub(super) mod refined;

#[derive(Default, Deserialize, Serialize, Clone, Copy, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub(super) enum HeatModel {
    #[default]
    Point,
    Land,
    Slices,
    Refined,
}

// Signed integral from (0,0) to (x,y) inside a disk. Inclusion-exclusion
// gives the clipped area without depending on a polygon tessellation.
fn disk(x: f64, y: f64, r: f64) -> f64 {
    let sign = (x * y).signum();
    let x = x.abs().min(r);
    let y = y.abs().min(r);
    let primitive = |u: f64| 0.5 * (u * (r * r - u * u).max(0.).sqrt() + r * r * (u / r).asin());
    let a = (r * r - y * y).max(0.).sqrt().min(x);
    sign * (a * y + primitive(x) - primitive(a))
}

pub(super) fn spread(pad: Shape, pitch: i32, nx: usize, cells: &mut [f64], watts: f64) -> Res<()> {
    let radius = pad.radius;
    let min = pad.lo.minus(Pt(radius, radius));
    let max = pad.hi.plus(Pt(radius, radius));
    let whole = if radius > 0 {
        PI * f64::from(radius).powi(2)
    } else {
        f64::from(max.0 - min.0) * f64::from(max.1 - min.1)
    };
    require(
        whole > 0.
            && min.0 >= 0
            && min.1 >= 0
            && max.0 <= nx as i32 * pitch
            && max.1 <= (cells.len() / nx) as i32 * pitch,
        "unresolved land area",
    )?;
    let mut covered = 0.;
    for j in min.1 / pitch..=(max.1 - 1) / pitch {
        for i in min.0 / pitch..=(max.0 - 1) / pitch {
            let (x0, y0) = ((i * pitch).max(min.0), (j * pitch).max(min.1));
            let (x1, y1) = (((i + 1) * pitch).min(max.0), ((j + 1) * pitch).min(max.1));
            let area = if radius > 0 {
                let f = |x, y| {
                    disk(
                        f64::from(x - pad.lo.0),
                        f64::from(y - pad.lo.1),
                        f64::from(radius),
                    )
                };
                (f(x1, y1) - f(x0, y1) - f(x1, y0) + f(x0, y0)).max(0.)
            } else {
                f64::from(x1 - x0) * f64::from(y1 - y0)
            };
            covered += area;
            cells[j as usize * nx + i as usize] += watts * (area / whole);
        }
    }
    require((covered / whole - 1.).abs() < 1e-8, "land heat balance")
}

// Half-cell resistances in -X, +X, -Y, +Y. Sample union once per cell.
// A copper-free transverse slice interrupts the copper contribution.
const N: usize = 8;
const BASE: f64 = 0.3 * 100e-6;
fn halves(thickness: f64, metal: impl Fn(usize, usize) -> bool) -> [f64; 4] {
    let mut cols = [0; N];
    let mut rows = [0; N];
    for (y, row) in rows.iter_mut().enumerate() {
        for (x, col) in cols.iter_mut().enumerate() {
            if metal(x, y) {
                *col += 1;
                *row += 1;
            }
        }
    }
    resistance(thickness, &cols, &rows)
}

fn resistance(thickness: f64, cols: &[u8], rows: &[u8]) -> [f64; 4] {
    let n_samples = cols.len();
    let mut r = [0.; 4];
    for (axis, counts) in [cols, rows].iter().enumerate() {
        for (j, &n) in counts.iter().enumerate() {
            r[axis * 2 + j / (n_samples / 2)] +=
                1. / (n_samples as f64 * BASE + f64::from(n) * thickness * 390e-6);
        }
    }
    r
}

// Immutable source per layer. Only y membership survives a cell change.
// Include tangent boxes and keep input order, then use the exact old predicate.
pub(super) fn row_hits<T: Copy>(
    source: &[T],
    shape: impl Fn(T) -> Shape,
) -> impl FnMut(Shape, &mut Vec<T>) {
    let mut last = None;
    let mut active = Vec::<T>::new();
    move |cell: Shape, hits: &mut Vec<T>| {
        debug_assert_eq!(cell.radius, 0);
        let y = (cell.lo.1, cell.hi.1);
        if last != Some(y) {
            last = Some(y);
            active.clear();
            active.extend(source.iter().copied().filter(|&item| {
                let s = shape(item);
                let r = i64::from(s.radius);
                i64::from(s.lo.1) - r <= i64::from(y.1) && i64::from(s.hi.1) + r >= i64::from(y.0)
            }));
        }
        hits.clear();
        hits.extend(active.iter().copied().filter(|&item| {
            let s = shape(item);
            let r = i64::from(s.radius);
            i64::from(s.lo.0) - r <= i64::from(cell.hi.0)
                && i64::from(s.hi.0) + r >= i64::from(cell.lo.0)
                && s.touches(cell)
        }));
    }
}

pub(super) fn layer(
    w: &World,
    l: usize,
    h: i32,
    nx: usize,
    ny: usize,
    voids: &[Shape],
    samples: usize,
) -> Res<Vec<[f64; 4]>> {
    let b = w.b;
    let plane = b.d.planes.contains_key(&l);
    let thickness = f64::from(b.d.copper[l - 1]);
    let drills: Vec<_> = w
        .holes
        .iter()
        .filter(|(_, v)| v.layers().contains(&l))
        .map(|(_, v)| Shape::circle(v.at, v.finished))
        .collect();
    let mut result = Vec::with_capacity(nx * ny);
    let mut marks = Vec::new();
    let mut cuts = Vec::new();
    let mut bores = Vec::new();
    require(
        (drills.len() + voids.len()) * nx * ny <= 50_000_000,
        "thermal cut budget",
    )?;
    let mut cut_hits = row_hits(voids, |s| s);
    let mut bore_hits = row_hits(&drills, |s| s);
    let sampler = raster::Samples::new(h, samples, thickness)?;
    let e = b.d.rules.copper_edge();
    let fill = plane.then_some(Shape {
        lo: Pt(e, e),
        hi: b.d.size.minus(Pt(e, e)),
        radius: 0,
        diagonal: 0,
    });
    for i in 0..nx * ny {
        let corner = Pt((i % nx) as i32 * h, (i / nx) as i32 * h);
        let cell = Shape::rect(corner.plus(Pt(h / 2, h / 2)), Pt(h + 2, h + 2));
        marks.clear();
        marks.extend(
            w.near(cell, l, 0)
                .filter_map(|(_, m)| m.s.touches(cell).then_some(m.s)),
        );
        if plane {
            cut_hits(cell, &mut cuts);
        }
        bore_hits(cell, &mut bores);
        result.push(sampler.sample(corner, fill, &cuts, &marks, &bores));
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn row_hits_match_full_scan_in_original_order() {
        let points = [
            (Shape::circle(Pt(125, 185), 11), 7),
            (Shape::circle(Pt(-5, -5), 8), 3),
            (Shape::circle(Pt(125, 185), 11), 1),
            (Shape::circle(Pt(75, 60), 0), 2),
            (Shape::circle(Pt(133, 47), 56), 4),
        ];
        let mut scan = row_hits(&points, |(s, _)| s);
        let mut got = vec![];
        for h in [125, 80] {
            for k in [1, 3] {
                for y in [0, 1, 2, 0] {
                    for x in 0..4 {
                        let ctr = Pt(x * h + h / 2, y * h + h / 2);
                        let cell = Shape::rect(ctr, Pt(k * h + 2, k * h + 2));
                        scan(cell, &mut got);
                        let want: Vec<_> = points
                            .iter()
                            .copied()
                            .filter(|(s, _)| s.touches(cell))
                            .collect();
                        assert_eq!(got, want);
                    }
                }
            }
        }
    }

    #[test]
    fn row_hits_keep_tangencies_and_widen_before_arithmetic() {
        let lo = i32::MIN;
        let hi = i32::MAX;
        let circles = [
            Shape::circle(Pt(hi, hi), 10),
            Shape::circle(Pt(lo, lo), 10),
            Shape::circle(Pt(hi - 5, hi - 5), 10),
        ];
        let mut scan = row_hits(&circles, |s| s);
        let mut got = vec![];
        for (p, expected) in [
            (Pt(hi - 5, hi), vec![circles[0], circles[2]]),
            (Pt(hi, hi), vec![circles[0]]),
            (Pt(lo + 5, lo), vec![circles[1]]),
            (Pt(lo + 6, lo), vec![]),
            (Pt(lo, hi), vec![]),
        ] {
            scan(Shape::rect(p, Pt(0, 0)), &mut got);
            assert_eq!(got, expected);
        }
    }

    #[test]
    fn disk_quarters_and_offset_rectangles() {
        let mut cells = [0.; 4];
        spread(Shape::circle(Pt(500, 500), 840), 500, 2, &mut cells, 2.).unwrap();
        assert!(cells.iter().all(|x| (x - 0.5).abs() < 1e-12));
        spread(
            Shape::rect(Pt(450, 500), Pt(200, 800)),
            500,
            2,
            &mut cells,
            4.,
        )
        .unwrap();
        assert!(
            cells
                .iter()
                .zip([2., 1., 2., 1.])
                .all(|(x, y)| (x - y).abs() < 1e-12)
        );
        let mut other = [0.; 64];
        spread(Shape::circle(Pt(413, 451), 742), 125, 8, &mut other, 1.).unwrap();
        assert!((other.iter().sum::<f64>() - 1.).abs() < 1e-12);
    }
    #[test]
    fn parallel_and_transverse_sheet_resistance() {
        let r = halves(35., |_, y| y < 4);
        let full = BASE + 35. * 390e-6;
        assert!((1. / (r[0] + r[1]) - (BASE + full) * 0.5).abs() < 1e-14);
        assert!((r[2] + r[3] - 0.5 / full - 0.5 / BASE).abs() < 1e-8);
        let rotated = halves(35., |x, _| x < 4);
        assert_eq!(r, [rotated[2], rotated[3], rotated[0], rotated[1]]);
    }
}
