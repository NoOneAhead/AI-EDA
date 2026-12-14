//! Conservative overlap of the same copper elements and surface pad contacts used by the board.
use super::*;
type Point = [f64; 2];
type Weights = Vec<(usize, f64)>;
pub(super) fn axis(size: i32, n: usize, roi: Option<(f64, f64, usize)>) -> Vec<f64> {
    let d = size as f64 / n as f64;
    let mut x = vec![0.];
    for i in 0..n {
        let k = match roi {
            Some((c, r, f)) if ((i as f64 + 0.5) * d - c).abs() <= r + d * 0.5 => f,
            _ => 1,
        };
        x.extend((1..=k).map(|j| (i as f64 + j as f64 / k as f64) * d));
    }
    x
}
fn clip(a: &[Point], axis: usize, x: f64, low: bool) -> Vec<Point> {
    let mut y = Vec::with_capacity(a.len() + 2);
    if let Some(mut last) = a.last().copied() {
        let inside = |p: Point| if low { p[axis] >= x } else { p[axis] <= x };
        for &p in a {
            if inside(last) != inside(p) {
                let f = (x - last[axis]) / (p[axis] - last[axis]);
                y.push([
                    last[0] + (p[0] - last[0]) * f,
                    last[1] + (p[1] - last[1]) * f,
                ])
            }
            if inside(p) {
                y.push(p)
            }
            last = p
        }
    }
    y
}
fn measure(a: &[Point]) -> f64 {
    if a.len() < 3 {
        return 0.;
    }
    let [x, y] = a[0];
    a[1..]
        .windows(2)
        .map(|p| (p[0][0] - x) * (p[1][1] - y) - (p[1][0] - x) * (p[0][1] - y))
        .sum::<f64>()
        .abs()
        * 0.5
}
fn rect(pt: Pt, w: f64, h: f64) -> [Point; 4] {
    let (x, y) = (pt.0 as f64, pt.1 as f64);
    [
        [x - w, y - h],
        [x + w, y - h],
        [x + w, y + h],
        [x - w, y + h],
    ]
}
fn ring(pt: Pt, d: f64) -> Vec<Point> {
    (0..48)
        .map(|i| {
            let a = i as f64 * PI / 24.;
            [
                pt.0 as f64 + d * a.cos() / 2.,
                pt.1 as f64 + d * a.sin() / 2.,
            ]
        })
        .collect()
}
fn normalize(mut weights: Weights) -> Res<Weights> {
    let total = positive(weights.iter().map(|v| v.1).sum(), "zero contact area")?;
    for w in &mut weights {
        w.1 /= total
    }
    Ok(weights)
}
impl Stack {
    fn overlaps(&self, p: &[Point], l: usize) -> Weights {
        let bounds = |d: usize, axis: &[f64]| {
            let (a, b) = p
                .iter()
                .fold((f64::INFINITY, f64::NEG_INFINITY), |(a, b), v| {
                    (a.min(v[d]), b.max(v[d]))
                });
            let i = axis.partition_point(|&x| x <= a).saturating_sub(1);
            let j = axis.partition_point(|&x| x < b).min(axis.len() - 1);
            i..j
        };
        let xx = bounds(0, &self.x);
        let yy = bounds(1, &self.y);
        let mut out = vec![];
        for j in yy {
            for i in xx.clone() {
                let clipped = clip(
                    &clip(
                        &clip(&clip(p, 0, self.x[i], true), 0, self.x[i + 1], false),
                        1,
                        self.y[j],
                        true,
                    ),
                    1,
                    self.y[j + 1],
                    false,
                );
                let a = measure(&clipped);
                if a > 0. {
                    out.push((((l - 1) * self.ny + j) * self.nx + i, a))
                }
            }
        }
        out
    }
    pub(in crate::physics) fn triangle(&self, p: [Point; 3], l: usize) -> Res<Weights> {
        let w = self.overlaps(&p, l);
        let a = measure(&p);
        if (w.iter().map(|x| x.1).sum::<f64>() - a).abs() > 1e-6 * a.max(1.) {
            return Err("E_BALANCE clipped triangle".into());
        }
        normalize(w)
    }
    pub(in crate::physics) fn contact(&self, b: &Board, id: &str) -> Res<Weights> {
        let mut w = BTreeMap::<usize, f64>::new();
        for p in b
            .pads
            .iter()
            .filter(|p| p.id == id || p.id.split_once('.').is_some_and(|(a, _)| a == id))
        {
            let poly = if p.round {
                ring(p.at, p.size.0 as f64)
            } else {
                rect(p.at, p.size.0 as f64 / 2., p.size.1 as f64 / 2.).to_vec()
            };
            for (i, v) in self.overlaps(&poly, p.face.max(1)) {
                *w.entry(i).or_default() += v
            }
            if p.drill > 0 {
                for (i, v) in self.overlaps(&ring(p.at, p.drill as f64), p.face.max(1)) {
                    *w.entry(i).or_default() -= v
                }
            }
        }
        normalize(w.into_iter().filter(|v| v.1 > 0.).collect())
            .map_err(|_| format!("E_CONTACT {id}"))
    }
    pub(in crate::physics) fn readback(&self, b: &Board, id: &str, side: f64, temp: &[f64]) -> V {
        let avg = |w: Weights| self.amb + w.iter().map(|(i, v)| temp[*i] * v).sum::<f64>();
        let (pt, face) = if let Some(p) = b.parts.iter().find(|p| p.id == id) {
            (p.center, p.face.max(1))
        } else {
            let p = ir::port(b, id)?;
            (p.at, p.face.max(1))
        };
        let w = self.overlaps(&rect(pt, side / 2., side / 2.), face);
        if (w.iter().map(|x| x.1).sum::<f64>() - side * side).abs() > 1e-6 * side * side {
            return Err("E_CONTACT clipped observation".into());
        }
        Ok(
            json!({"site":id,"center_um":[pt.0,pt.1,face],"pad_c":avg(self.contact(b,id)?),"square_c":avg(normalize(w)?),"side_um":side,"body_c":null,"junction_c":null}),
        )
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn clipped_conservation() {
        let p = [[0., 0.], [2., 0.], [0., 2.]];
        assert_eq!(measure(&clip(&p, 0, 1., true)), 0.5);
        assert_eq!(measure(&clip(&p, 0, 1., false)), 1.5);
        assert_eq!(
            axis(40, 4, Some((15., 2., 2))),
            vec![0., 10., 15., 20., 30., 40.]
        );
    }
}
