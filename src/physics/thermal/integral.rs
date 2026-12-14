//! Signed polygon integration. Each edge contributes the area to its left,
//! split exactly at grid crossings. Shared faces use line/polygon intersections.
use super::super::fem::{IP, SCALE};
use super::*;
fn span(axis: &[f64], a: f64, b: f64) -> std::ops::Range<usize> {
    let i = axis.partition_point(|&x| x <= a.min(b)).saturating_sub(1);
    let k = axis.partition_point(|&x| x < a.max(b)).min(axis.len() - 1);
    i..k
}
fn overlap(edge: &[f64], cuts: &mut [Vec<f64>], a: f64, b: f64, u: f64, v: f64) {
    if a == b {
        return;
    }
    let start = edge.partition_point(|&x| x < a.min(b));
    let end = edge.partition_point(|&x| x < a.max(b));
    for i in start..end.min(cuts.len()) {
        cuts[i].push(u + (edge[i] - a) * (v - u) / (b - a));
    }
}
fn face(
    lines: Vec<Vec<f64>>,
    axis: &[f64],
    index: impl Fn(usize, usize) -> usize,
    out: &mut [[f64; 2]],
    k: usize,
) -> Res<()> {
    for (i, mut z) in lines.into_iter().enumerate() {
        z.sort_by(f64::total_cmp);
        if z.len() % 2 != 0 {
            return Err(invalid("unclosed face"));
        }
        for pair in z.as_chunks::<2>().0 {
            for j in span(axis, pair[0], pair[1]) {
                out[index(i, j)][k] +=
                    (axis[j + 1].min(pair[1]) - axis[j].max(pair[0])) / (axis[j + 1] - axis[j]);
            }
        }
    }
    Ok(())
}
pub(super) fn integrate(t: &Stack, rings: &[Vec<IP>]) -> Res<(Vec<f64>, Vec<[f64; 2]>)> {
    let nx = t.nx;
    let ny = t.ny;
    let mut area = vec![0.; nx * ny];
    let mut before = vec![0.; nx * ny];
    let mut xcuts = vec![Vec::new(); nx];
    let mut ycuts = vec![Vec::new(); ny];
    let mut total = 0.;
    for ring in rings {
        for (p, q) in ring.iter().zip(ring.iter().cycle().skip(1)) {
            let [x, y, u, v] = [p.x, p.y, q.x, q.y].map(|n| f64::from(n) / SCALE);
            overlap(&t.x, &mut xcuts, x, u, y, v);
            overlap(&t.y, &mut ycuts, y, v, x, u);
            if y == v {
                continue;
            }
            total += 0.5 * (x + u) * (v - y);
            for j in span(&t.y, y, v) {
                let a = t.y[j].max(y.min(v));
                let b = t.y[j + 1].min(y.max(v));
                let at = |r: f64| x + (u - x) * (r - y) / (v - y);
                let c = at(a);
                let d = at(b);
                let dy = (b - a) * (v - y).signum();
                let first =
                    t.x.partition_point(|&z| z <= c.min(d))
                        .saturating_sub(1)
                        .min(nx - 1);
                if first > 0 {
                    before[j * nx + first - 1] += dy
                }
                let last = t.x.partition_point(|&z| z < c.max(d)).min(nx);
                for i in first..last {
                    let w = t.x[i + 1] - t.x[i];
                    let a = c.min(d) - t.x[i];
                    let b = c.max(d) - t.x[i];
                    let integral = |z: f64| {
                        if z > w {
                            w * (z - w * 0.5)
                        } else {
                            z.max(0.).powi(2) * 0.5
                        }
                    };
                    let avg = if b - a < 1e-8 {
                        ((a + b) * 0.5).clamp(0., w)
                    } else {
                        (integral(b) - integral(a)) / (b - a)
                    };
                    area[j * nx + i] += avg * dy;
                }
            }
        }
    }
    let mut sum = 0.;
    for j in 0..ny {
        let mut s = 0.;
        for i in (0..nx).rev() {
            let id = j * nx + i;
            let w = t.x[i + 1] - t.x[i];
            s += before[id];
            let a = (area[id] + s * w).abs();
            let f = a / (w * (t.y[j + 1] - t.y[j]));
            if f > 1.000001 {
                return Err("E_BALANCE duplicate copper".into());
            }
            sum += a;
            area[id] = f.min(1.);
        }
    }
    if (sum - total.abs()).abs() > 1e-7 * sum.max(1.) {
        return Err(format!("E_BALANCE polygon {sum} {total}"));
    }
    let mut f = vec![[0.; 2]; nx * ny];
    face(xcuts, &t.y, |x, y| y * nx + x, &mut f, 0)?;
    face(ycuts, &t.x, |y, x| y * nx + x, &mut f, 1)?;
    Ok((area, f))
}
