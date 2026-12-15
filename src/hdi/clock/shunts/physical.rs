//! Pierce small-signal *sensitivity*, not a fitted startup guarantee.
//! Values are pF, mS, Hz and ohm. All material uncertainties outside
//! the declared box remain unknown.
use std::f64::consts::TAU;

#[derive(Clone, Copy)]
pub(super) struct Domain {
    pub plate: [[f64; 2]; 2],
    pub skew: f64,
    pub anchor: f64,
    pub target: f64,
    pub hz: [f64; 2],
    pub gm: [f64; 2],
    pub rf_min: f64,
    pub cm_max: f64,
    pub c0_max: f64,
    pub loss: f64,
}

#[derive(Debug, Clone, Copy)]
pub(super) struct Score {
    pub load: [f64; 2],
    pub error: f64,
    pub gain: f64,
}
impl Score {
    pub fn dominates(self, other: Self) -> bool {
        self.error <= other.error
            && self.gain >= other.gain
            && (self.error < other.error || self.gain > other.gain)
    }
}

fn ordered([a, b]: [f64; 2]) -> bool {
    a.is_finite() && b.is_finite() && a > 0. && a <= b
}

// For a requested ratio r the inequality N-rD>=0 is quadratic in
// normalized mutual allocation t. Check the vertex and endpoints. Use
// a relative guard to leave numerical near-equalities on the low side.
fn lower(points: [[f64; 2]; 3], limit: f64) -> f64 {
    let feasible = |ratio: f64| {
        let [l, m, h] = points.map(|[n, d]| n - ratio * d);
        let a = 2. * (h + l - 2. * m);
        let b = h - l - a;
        let mut slack = l.min(h);
        if a > 0. && b < 0. && b > -2. * a {
            slack = slack.min(l - b * b / (4. * a));
        }
        let scale = points
            .iter()
            .map(|[n, d]| n.abs() + ratio.abs() * d)
            .fold(0_f64, f64::max);
        slack > scale * 1e-11
    };
    if limit.is_finite() && feasible(limit) {
        return limit;
    }
    let mut lo = points.iter().map(|[n, d]| n / d).fold(limit, f64::min);
    let mut hi = lo;
    if lo <= 0. || !feasible(0.) {
        return 0.;
    }
    lo = 0.;
    for _ in 0..45 {
        let mid = (lo + hi) * 0.5;
        if feasible(mid) {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    lo
}

impl Domain {
    fn valid(self) -> bool {
        ordered(self.gm)
            && ordered(self.hz)
            && self.c0_max > 0.
            && self.c0_max.is_finite()
            && self.target > 0.
            && self.target.is_finite()
            && self.loss > 0.
            && self.loss.is_finite()
            && self.anchor.is_finite()
            && self.cm_max >= 0.
            && self.cm_max <= self.anchor
            && self.rf_min > 0.
            && self.rf_min.is_finite()
            && self.skew >= 0.
            && self
                .plate
                .iter()
                .all(|[lo, hi]| lo.is_finite() && hi.is_finite() && *lo >= self.skew && lo <= hi)
    }

    pub fn solve(self, x: [f64; 2], y: [f64; 2]) -> Option<Score> {
        if !self.valid() || !ordered(x) || !ordered(y) {
            return None;
        }
        let [a, b] = self.plate;
        let left = [
            a[0] + x[0] + 2. * self.anchor,
            a[1] + x[1] + 2. * self.anchor,
        ];
        let right = [
            b[0] + y[0] + 2. * self.anchor,
            b[1] + y[1] + 2. * self.anchor,
        ];
        // The CL envelope covers all allocations up to the full anchor,
        // not just the narrower conditional mutual range of the gain model.
        // It decreases in m and is concave in skew u.
        let load = |m: f64, l: f64, r: f64, u: f64| {
            let a = l + u - 2. * m;
            let b = r - u - 2. * m;
            m + a * b / (a + b)
        };
        let half = (right[1] - left[1]) * 0.5;
        let high = load(0., left[1], right[1], half.clamp(-self.skew, self.skew));
        let low = [-self.skew, self.skew]
            .map(|u| load(self.anchor, left[0], right[0], u))
            .into_iter()
            .fold(f64::INFINITY, f64::min);
        if !ordered([low, high]) {
            return None;
        }
        let error = (low - self.target).abs().max((high - self.target).abs());
        let mut gain = f64::INFINITY;
        // With T=AB, U=A+B, S=w(C0+m), k=1/Rf, the terminal impedance
        // is (-g-jU)/(T-k g+SU-j(kU+Sg)). For nonnegative ratio r,
        // N-rD is separately concave in each capacitance, gm, k, w^2
        // and T at fixed U. Thus check cap vertices and extreme products
        // over the skew interval. S only hurts, use maximum C0.
        for a in left {
            for b in right {
                let center = ((b - a) * 0.5).clamp(-self.skew, self.skew);
                for u in [-self.skew, self.skew, center] {
                    for hz in self.hz {
                        let w = TAU * hz * 1e-9;
                        for g in self.gm {
                            for k in [0., 1e3 / self.rf_min] {
                                // T+S*U is affine in m (m^2 cancels).
                                let points = [0., 0.5, 1.].map(|t| {
                                    let m = t * self.cm_max;
                                    let l = w * (a + u - 2. * m);
                                    let r = w * (b - u - 2. * m);
                                    let p = l * r;
                                    let sum = l + r;
                                    let s = w * (self.c0_max + m);
                                    let n = 1e3 * (g * p - k * (g * g + sum * sum));
                                    let d = self.loss
                                        * ((p - k * g + s * sum).powi(2)
                                            + (k * sum + s * g).powi(2));
                                    [n, d]
                                });
                                if points
                                    .iter()
                                    .any(|[n, d]| !n.is_finite() || !d.is_finite() || *d <= 0.)
                                {
                                    return None;
                                }
                                gain = lower(points, gain);
                            }
                        }
                    }
                }
            }
        }
        // Zero means no positive lower ratio established.
        Some(Score {
            load: [low, high],
            error,
            gain: (gain * 1e6).floor() * 1e-6,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn fixture() -> Domain {
        Domain {
            plate: [[1.35, 1.58], [1.41, 1.66]],
            skew: 1.,
            anchor: 10.,
            target: 18.,
            hz: [7_999_500., 8_000_500.],
            gm: [10., 15.],
            rf_min: 200000.,
            cm_max: 3.,
            c0_max: 7.,
            loss: 100.15,
        }
    }

    #[test]
    fn interior_mutual_vertex() {
        // Same denominator, N=(2t-0.5)^2+1. Its minimum is at t=1/4.
        let bound = lower([[1.25, 1.], [1.25, 1.], [3.25, 1.]], f64::INFINITY);
        assert!(bound <= 1. && bound > 0.999999);
        assert_eq!(lower([[0.15, 1.], [0.15, 1.], [2.15, 1.]], 5.), 0.);
    }

    #[test]
    fn reciprocal_and_joint_goals() {
        let d = fixture();
        let x = [12.8, 13.2];
        let y = [15.8, 16.2];
        let a = d.solve(x, y).unwrap();
        let b = Domain {
            plate: [d.plate[1], d.plate[0]],
            ..d
        }
        .solve(y, x)
        .unwrap();
        assert!((a.error - b.error).abs() < 1e-10 && (a.gain - b.gain).abs() < 1e-6);
        let base = d.solve([14.8, 15.2], [14.8, 15.2]).unwrap();
        assert!(!a.dominates(base) && !base.dominates(a));
        let lax = d.solve([12.5, 13.5], [15.4, 16.6]).unwrap();
        assert!(a.dominates(lax));
        assert!(!a.dominates(a));
    }

    #[test]
    fn independent_admittance_grid() {
        let d = fixture();
        let s = d.solve([13., 13.5], [15., 16.]).unwrap();
        assert!(s.gain > 0.);
        for x in [13., 13.2, 13.5] {
            for y in [15., 15.5, 16.] {
                for i in 0..=60 {
                    let m = 0.05 * i as f64;
                    for u in [-1., 0., 0.3, 1.] {
                        let a = x + 1.48 + 2. * (d.anchor - m) + u;
                        let b = y + 1.6 + 2. * (d.anchor - m) - u;
                        let cl = m + (a.recip() + b.recip()).recip();
                        assert!(s.load[0] <= cl && cl <= s.load[1]);
                        for hz in [7_999_500., 8_000_000., 8_000_500.] {
                            let w = TAU * hz;
                            for gm in [0.010, 0.012, 0.015] {
                                let re = -gm * 1e24 / (w * w * a * b);
                                let im = -(a.recip() + b.recip()) * 1e12 / w;
                                let g = re / (re * re + im * im) + 1. / 260000.;
                                let h = -im / (re * re + im * im) + w * (m + d.c0_max) * 1e-12;
                                assert!(-g / (g * g + h * h) / d.loss >= s.gain);
                            }
                        }
                    }
                }
            }
        }
    }

    #[test]
    fn unsupported_is_not_zero() {
        let d = fixture();
        let x = [14., 16.];
        assert!(d.solve([0., 1.], x).is_none());
        for q in [
            Domain { skew: 3., ..d },
            Domain { cm_max: 11., ..d },
            Domain { rf_min: 0., ..d },
            Domain { gm: [10., 9.], ..d },
            Domain {
                target: f64::NAN,
                ..d
            },
        ] {
            assert!(q.solve(x, x).is_none());
        }
    }
}
