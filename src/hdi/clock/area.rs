//! Integrate vertical sections through the top copper union and L2 plane.
//! Circular endcaps are kept analytic. Integrating at two resolutions is
//! a sensitivity check, not a rigorous error bound on this plate model.
use super::*;

type Span = (f64, f64);

enum Shape2 {
    Rect(Pt, Pt),
    Disc(Pt, f64),
    Strip(Pt, Pt, f64),
}

impl Shape2 {
    fn span(&self, x: f64) -> Option<Span> {
        let (p, w) = match *self {
            Self::Rect(p, w) => (p, w),
            Self::Disc(p, r) => {
                let a = r * r - (x - p.0 as f64).powi(2);
                return (a > 0.).then(|| (p.1 as f64 - a.sqrt(), p.1 as f64 + a.sqrt()));
            }
            Self::Strip(a, z, r) => {
                // Intersect a vertical line with the segment's normal offset
                // strip AND the two perpendicular lines at the endpoints.
                let (dx, dy) = ((z.0 - a.0) as f64, (z.1 - a.1) as f64);
                let l2 = dx * dx + dy * dy;
                let u = x - a.0 as f64;
                let mut lo = f64::NEG_INFINITY;
                let mut hi = f64::INFINITY;
                for (k, c, min, max) in [
                    (dx, -u * dy, -r * l2.sqrt(), r * l2.sqrt()),
                    (dy, u * dx, 0., l2),
                ] {
                    if k == 0. {
                        if c < min || c > max {
                            return None;
                        }
                    } else {
                        let (i, j) = ((min - c) / k, (max - c) / k);
                        lo = lo.max(i.min(j));
                        hi = hi.min(i.max(j));
                    }
                }
                return (hi > lo).then_some((lo + a.1 as f64, hi + a.1 as f64));
            }
        };
        ((x - p.0 as f64).abs() < w.0 as f64 * 0.5)
            .then_some(((p.1 - w.1 / 2) as f64, (p.1 + w.1 / 2) as f64))
    }
    fn bounds(&self) -> (i32, i32) {
        match *self {
            Self::Rect(p, w) => (p.0 - w.0 / 2, p.0 + w.0 / 2),
            Self::Disc(p, r) => (p.0 - r.ceil() as i32, p.0 + r.ceil() as i32),
            Self::Strip(a, b, r) => (
                a.0.min(b.0) - r.ceil() as i32,
                a.0.max(b.0) + r.ceil() as i32,
            ),
        }
    }
}

fn spans(shapes: &[Shape2], x: f64, dst: &mut Vec<Span>) {
    dst.clear();
    dst.extend(shapes.iter().filter_map(|s| s.span(x)));
    dst.sort_unstable_by(|a, b| a.0.total_cmp(&b.0));
    let mut n = 0;
    for j in 0..dst.len() {
        if n > 0 && dst[j].0 <= dst[n - 1].1 {
            dst[n - 1].1 = dst[n - 1].1.max(dst[j].1);
        } else {
            dst[n] = dst[j];
            n += 1;
        }
    }
    dst.truncate(n);
}

fn integral(art: &[Shape2], holes: &[Shape2], size: Pt, e: i32) -> Res<[f64; 3]> {
    let (lo, hi) = art
        .iter()
        .map(Shape2::bounds)
        .reduce(|a, b| (a.0.min(b.0), a.1.max(b.1)))
        .ok_or("E_HSE no copper")?;
    require(
        hi > lo && (hi - lo) as usize * (art.len() + holes.len()) <= 6_000_000,
        "HSE section budget",
    )?;
    let (mut copper, mut void) = (Vec::new(), Vec::new());
    let (mut coarse, mut fine, mut total) = (0., 0., 0.);
    let mut slice = |x: f64| {
        spans(art, x, &mut copper);
        let full: f64 = copper.iter().map(|(a, b)| b - a).sum();
        if x < (e as f64) || x > (size.0 - e) as f64 {
            return (full, 0.);
        }
        spans(holes, x, &mut void);
        let mut covered = 0.;
        for &(a, b) in &copper {
            let l = a.max(e as f64);
            let h = b.min((size.1 - e) as f64);
            if h > l {
                covered += h - l;
                for &(s, t) in &void {
                    covered -= (t.min(h) - s.max(l)).max(0.);
                }
            }
        }
        (full, covered)
    };
    for x in lo..hi {
        let (a, b) = slice(x as f64 + 0.5);
        let (c, d) = slice(x as f64 + 0.25);
        let (g, h) = slice(x as f64 + 0.75);
        coarse += b;
        fine += 0.5 * (d + h);
        total += 0.5 * (c + g);
        debug_assert!(a >= 0.);
    }
    require(fine > 0. && total + 1e-6 >= fine, "HSE reference coverage")?;
    Ok([total, fine, (fine - coarse).abs()])
}

pub(super) fn measure(b: &Board, runs: &[Run], net: &str) -> Res<[f64; 3]> {
    let mut art = vec![];
    for p in b.pins.iter().filter(|p| p.net == net) {
        let l = p.land.as_ref().ok_or("E_HSE no land")?;
        require(
            p.l == 1
                && l.rect
                && l.pth_um.is_none()
                && l.extra_copper_um.is_empty()
                && l.vip_um.is_empty(),
            "HSE simple top pads",
        )?;
        art.push(Shape2::Rect(p.at, l.size));
    }
    for run in runs.iter().filter(|r| r.net == net) {
        require(
            run.vias.is_empty() && run.probe.is_none() && !run.lines.is_empty(),
            "HSE no stubs/vias/probes",
        )?;
        for (i, &(a, c, l)) in run.lines.iter().enumerate() {
            require(a != c && l == 1, "HSE top path")?;
            let r = b.trace_width(run, i) as f64 * 0.5;
            art.extend([
                Shape2::Disc(a, r),
                Shape2::Disc(c, r),
                Shape2::Strip(a, c, r),
            ]);
        }
    }
    let mut holes = vec![];
    for (n, v) in b.barrels(runs) {
        if n != b.d.ground && v.layers().contains(&2) {
            holes.push(Shape2::Disc(v.at, 0.5 * v.anti as f64));
        }
    }
    for &(p, d) in &b.holes {
        holes.push(Shape2::Disc(p, 0.5 * f64::from(b.d.rules.npth_antipad(d))));
    }
    integral(&art, &holes, b.d.size, b.d.rules.copper_edge())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn diagonal_union_and_cutout() {
        let p = Pt(1000, 1000);
        let q = Pt(2000, 2000);
        let mut art = vec![
            Shape2::Disc(p, 100.),
            Shape2::Disc(q, 100.),
            Shape2::Strip(p, q, 100.),
        ];
        art.push(Shape2::Strip(q, p, 100.));
        let [all, area, _] = integral(&art, &[Shape2::Disc(p, 50.)], Pt(4000, 4000), 100).unwrap();
        let expected = 200. * (2e6f64).sqrt() + 10000. * std::f64::consts::PI;
        assert!((all - expected).abs() < 4.);
        assert!((all - area - 2500. * std::f64::consts::PI).abs() < 4.);
    }
}
