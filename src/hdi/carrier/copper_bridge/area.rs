//! Vertical slices through the union of round strokes, round lands and
//! rectangular pads. Holes are removed once, independent of solder-mask area.
//! The perturbation model erodes each primitive separately, which can leave
//! less copper than erosion of the complete union at overlapping features.
use super::*;

fn slice(s: Shape, x: f64, offset: i32) -> Option<(f64, f64)> {
    let shrink = if s.radius == 0 { (-offset).max(0) } else { 0 };
    let r = f64::from(s.radius + offset + shrink);
    let lo = f64::from(s.lo.0 + shrink);
    let hi = f64::from(s.hi.0 - shrink);
    let u = f64::from(s.lo.1 + shrink);
    let v = f64::from(s.hi.1 - shrink);
    if lo > hi || u > v || r < 0. || x < lo - r || x >= hi + r {
        return None;
    }
    let arc = |t: f64| (r * r - (x - t).powi(2)).max(0.).sqrt();
    if s.diagonal == 0 {
        let dy = arc(x.clamp(lo, hi));
        return Some((u - dy, v + dy));
    }
    let sign = f64::from(s.diagonal);
    let y0 = if s.diagonal == 1 { u } else { v };
    let extreme = |dir: f64| {
        let t = (x + dir * sign * r / std::f64::consts::SQRT_2).clamp(lo, hi);
        y0 + sign * (t - lo) + dir * arc(t)
    };
    Some((extreme(-1.), extreme(1.)))
}

fn union_height(col: &mut [(f64, f64)]) -> f64 {
    col.sort_unstable_by(|a, b| a.0.total_cmp(&b.0));
    let mut end = f64::NEG_INFINITY;
    let mut height = 0.;
    for &(lo, hi) in col.iter() {
        height += (hi - lo.max(end)).max(0.);
        end = end.max(hi);
    }
    height
}

fn area(shape: &[Shape], width: i32, step: i32, offset: i32) -> Res<f64> {
    let n = (width + step - 1) / step;
    require(n > 0 && n <= 50000, "coverage width budget")?;
    let mut cols = vec![vec![]; n as usize];
    let mut count = 0;
    for &s in shape {
        let extent = s.radius + offset.max(0);
        let first = ((s.lo.0 - extent) / step).max(0);
        let last = ((s.hi.0 + extent) / step + 1).min(n);
        count += (last - first).max(0);
        require(count <= 2_000_000, "coverage slice budget")?;
        for j in first..last {
            let x = f64::from(j * step) + f64::from(step) * 0.5;
            if let Some(pair) = slice(s, x, offset) {
                cols[j as usize].push(pair);
            }
        }
    }
    Ok(cols.iter_mut().map(|col| union_height(col)).sum::<f64>() * f64::from(step))
}

pub(super) fn fills(w: &World<'_>, step: i32, delta: i32) -> Res<[f64; 2]> {
    let mut fill = [0.; 2];
    let mut cut = 0.;
    for (_, v) in &w.holes {
        require(
            v.first == 1
                && v.last == w.b.n()
                && v.nfp.is_empty()
                && v.backdrill.is_none()
                && v.land + 2 * delta >= v.tool - 2 * delta
                && v.tool > 2 * delta,
            "unsupported annulus or drill perturbation",
        )?;
        cut += std::f64::consts::PI * (0.5 * f64::from(v.tool) - f64::from(delta)).powi(2);
    }
    let Pt(width, height) = w.b.d.size;
    for (i, layer) in [1, w.b.n()].into_iter().enumerate() {
        let shapes: Vec<_> = w
            .marks
            .iter()
            .filter_map(|m| (m.l == layer).then_some(m.s))
            .collect();
        fill[i] =
            (area(&shapes, width, step, delta)? - cut) / (f64::from(width) * f64::from(height));
        require(fill[i] > 0. && fill[i] <= 1., "invalid outer area")?;
    }
    Ok(fill)
}

pub(super) fn metric([a, b]: [f64; 2]) -> Value {
    let d = (a - b).abs();
    json!({"fill":[a,b],"board_pp":100.*d,"denser_pct":100.*d/a.max(b),
        "lighter_pct":100.*d/a.min(b),"mean_pct":200.*d/(a+b),
        "all_within_15":within([a,b])})
}
pub(super) fn within([a, b]: [f64; 2]) -> bool {
    (a - b).abs() <= 0.15 * a.min(b)
}

pub(super) fn uncertainty(w: &World<'_>, fine: [f64; 2]) -> V {
    let coarse = fills(w, 10, 0)?;
    let mut cases = vec![];
    for delta in [5, 10, 15] {
        let low = fills(w, 5, -delta)?;
        let high = fills(w, 5, delta)?;
        let a = [low[0], high[1]];
        let z = [high[0], low[1]];
        let ratio = |pair: [f64; 2]| pair[0].max(pair[1]) / pair[0].min(pair[1]);
        let worst = if ratio(a) > ratio(z) { a } else { z };
        cases.push(json!({"edge_shift_um":delta,"worst":metric(worst)}));
    }
    Ok(
        json!({"coarse_um":10,"fine_um":5,"coarse":metric(coarse),"fine":metric(fine),
        "difference_pp":[100.*(fine[0]-coarse[0]),100.*(fine[1]-coarse[1])],"perturbation":cases,
        "scope":"Midpoint integration. Independent opposite primitive and hole edge shifts; erosion before union is conservative. Difference is not a certified error bound. No etch guarantee."}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn duplicate_rectangle_is_counted_once() {
        let r = Shape::rect(Pt(250, 100), Pt(100, 80));
        assert_eq!(area(&[r, r], 500, 5, 0).unwrap(), 8000.);
        assert_eq!(area(&[r, r], 500, 5, -5).unwrap(), 6300.);
    }
    #[test]
    fn round_and_diagonal_capsule_areas() {
        for end in [Pt(400, 400), Pt(800, 400), Pt(800, 800), Pt(800, 0)] {
            let at = Pt(400, 400);
            let s = Shape::stroke(at, end, 200);
            let result = area(&[s], 1200, 1, 0).unwrap();
            let exact = std::f64::consts::PI * 10000. + 200. * (at.d2(end) as f64).sqrt();
            assert!((result - exact).abs() / exact < 0.001);
        }
    }
    #[test]
    fn all_four_denominators_are_reported() {
        let r = metric([0.12, 0.10]);
        assert!(r["board_pp"].as_f64().unwrap() < 15.);
        assert!(r["lighter_pct"].as_f64().unwrap() > 15.);
        assert!(!within([0.12, 0.10]));
        assert!(within([0.110, 0.10]));
    }
}
