//! Cell-centred rectangular V-cycle. Restriction is the transpose of
//! interpolation because the RHS holds integrated cell currents (or watts).
use super::*;
struct Axis(Vec<[(usize, f64); 2]>);
impl Axis {
    fn new(n: usize, m: usize, ground: bool) -> Self {
        Self(
            (0..n)
                .map(|i| {
                    let x = (i as f64 + 0.5) * m as f64 / n as f64 - 0.5;
                    let j = x.floor() as isize;
                    let t = x - j as f64;
                    [
                        (j.max(0) as usize, 1. - t),
                        (
                            ((j + 1) as usize).min(m - 1),
                            if ground && j + 1 == m as isize { -t } else { t },
                        ),
                    ]
                })
                .collect(),
        )
    }
}
struct Patch {
    nx: usize,
    ny: usize,
    gx: f64,
    gy: f64,
    h: f64,
    next: Option<(Axis, Axis, Box<Patch>)>,
}
impl Patch {
    fn new(nx: usize, ny: usize, gx: f64, gy: f64, h: f64) -> Self {
        let next = if nx.max(ny) > 8 {
            let (x, y) = (nx.div_ceil(2), ny.div_ceil(2));
            let (a, b) = (nx as f64 / x as f64, ny as f64 / y as f64);
            Some((
                Axis::new(nx, x, true),
                Axis::new(ny, y, false),
                Box::new(Self::new(x, y, gx * b / a, gy * a / b, h * a * b)),
            ))
        } else {
            None
        };
        Self {
            nx,
            ny,
            gx,
            gy,
            h,
            next,
        }
    }
    #[inline(always)]
    fn defect(&self, v: &[f64], b: &[f64], x: usize, y: usize) -> (f64, f64) {
        let i = y * self.nx + x;
        let mut d = self.h;
        let mut rhs = b[i];
        if x > 0 {
            rhs += self.gx * v[i - 1];
            d += self.gx
        }
        if x + 1 < self.nx {
            rhs += self.gx * v[i + 1];
            d += self.gx
        } else {
            d += 2. * self.gx
        }
        if y > 0 {
            rhs += self.gy * v[i - self.nx];
            d += self.gy
        }
        if y + 1 < self.ny {
            rhs += self.gy * v[i + self.nx];
            d += self.gy
        }
        (rhs - d * v[i], d)
    }
    fn smooth(&self, v: &mut [f64], b: &[f64], pairs: usize) {
        for c in 0..pairs * 2 {
            for y in 0..self.ny {
                for x in ((y ^ c) & 1..self.nx).step_by(2) {
                    let (r, d) = self.defect(v, b, x, y);
                    v[y * self.nx + x] += r / d;
                }
            }
        }
    }
    fn cycle(&self, v: &mut [f64], b: &[f64]) {
        let Some((ax, ay, m)) = &self.next else {
            return self.smooth(v, b, 50);
        };
        self.smooth(v, b, 2);
        let mut rhs = vec![0.; m.nx * m.ny];
        for (y, cy) in ay.0.iter().enumerate() {
            for (x, cx) in ax.0.iter().enumerate() {
                let r = self.defect(v, b, x, y).0;
                for (j, s) in *cy {
                    for (i, t) in *cx {
                        rhs[j * m.nx + i] += s * t * r
                    }
                }
            }
        }
        let mut correction = vec![0.; rhs.len()];
        m.cycle(&mut correction, &rhs);
        for (y, cy) in ay.0.iter().enumerate() {
            for (x, cx) in ax.0.iter().enumerate() {
                let mut w = 0.;
                for (j, s) in *cy {
                    for (i, t) in *cx {
                        w += s * t * correction[j * m.nx + i]
                    }
                }
                v[y * self.nx + x] += w;
            }
        }
        self.smooth(v, b, 2)
    }
}
pub(super) fn solve(
    a: &Grid,
    dims: [usize; 2],
    g: [f64; 3],
    tol: f64,
    limit: usize,
) -> Res<grid::Solution> {
    let m = Patch::new(dims[0], dims[1], g[0], g[1], g[2]);
    let n = a.rhs.len();
    let mut x = vec![0.; n];
    let mut res = vec![0.; n];
    let initial = a.rhs.iter().copied().fold(0., f64::max);
    for iter in 1..=limit.min(128) {
        m.cycle(&mut x, &a.rhs);
        // Test against the original assembled operator, independent of the stencil.
        for (i, r) in res.iter_mut().enumerate() {
            *r = a.rhs[i] - x[i] * a.shunt[i]
        }
        for e in &a.edges {
            let f = e.g * (x[e.a] - x[e.b]);
            res[e.a] -= f;
            res[e.b] += f;
        }
        let error = res.iter().fold(0f64, |e, v| {
            if v.is_finite() {
                e.max(v.abs())
            } else {
                f64::INFINITY
            }
        });
        if error <= tol {
            return Ok(grid::Solution {
                x,
                error,
                iter,
                nz: n + 2 * a.edges.len(),
                initial,
            });
        }
        if error > 1e4 * initial {
            break;
        }
    }
    Err("E_CONVERGE rectangular V-cycle".into())
}
