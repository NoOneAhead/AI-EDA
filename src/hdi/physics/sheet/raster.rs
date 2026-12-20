//! Integer scan lines for the existing slice model. The nearest-micrometre
//! lattice, edge inclusion and order of the resistance sum are unchanged.
use super::*;

pub(super) struct Samples {
    offsets: Vec<i32>,
    full: u64,
    first: Vec<u8>,
    foil: f64,
    uniform: [[f64; 4]; 2],
}

impl Samples {
    pub(super) fn new(pitch: i32, n: usize, foil: f64) -> Res<Self> {
        require(
            matches!(n, 8 | 16 | 32 | 64) && pitch >= n as i32,
            "invalid slice samples",
        )?;
        let offsets: Vec<_> = (0..n)
            .map(|i| ((2 * i + 1) as i32 * pitch + n as i32) / (2 * n as i32))
            .collect();
        let first = (0..=pitch)
            .map(|x| offsets.partition_point(|&y| y < x) as u8)
            .collect();
        let uniform = [0, n as u8].map(|nmetal| {
            let counts = [nmetal; 64];
            resistance(foil, &counts[..n], &counts[..n])
        });
        Ok(Self {
            offsets,
            first,
            full: u64::MAX >> (64 - n),
            foil,
            uniform,
        })
    }

    fn mask(&self, x: i32, y: i32, s: Shape) -> u64 {
        let Some((a, b)) = span(s, i64::from(y)) else {
            return 0;
        };
        let index =
            |v: i64| self.first[(v - i64::from(x)).clamp(0, self.first.len() as i64 - 1) as usize];
        let before = |i: u8| u64::MAX.checked_shl(u32::from(i)).unwrap_or(0);
        before(index(a)) ^ before(index(b + 1))
    }

    pub(super) fn sample(
        &self,
        origin: Pt,
        plane: Option<Shape>,
        cuts: &[Shape],
        marks: &[Shape],
        holes: &[Shape],
    ) -> [f64; 4] {
        if plane.is_none() && marks.is_empty() {
            return self.uniform[0];
        }
        let n = self.offsets.len();
        let mut rows = [0_u8; 64];
        let mut cols = [0_u8; 64];
        let mut full_rows = 0;
        for (j, off) in self.offsets.iter().enumerate() {
            let y = origin.1 + off;
            let fill = |list: &[Shape]| {
                list.iter()
                    .fold(0, |bits, &s| bits | self.mask(origin.0, y, s))
            };
            let base = plane.map_or(0, |p| self.mask(origin.0, y, p) & !fill(cuts));
            let mut bits = (base | fill(marks)) & !fill(holes);
            if bits == self.full {
                rows[j] = n as u8;
                full_rows += 1;
            } else {
                rows[j] = bits.count_ones() as u8;
                while bits != 0 {
                    cols[bits.trailing_zeros() as usize] += 1;
                    bits &= bits - 1;
                }
            }
        }
        if full_rows == n as u8 {
            return self.uniform[1];
        }
        for x in &mut cols[..n] {
            *x += full_rows;
        }
        resistance(self.foil, &cols[..n], &rows[..n])
    }
}

// Inclusive interval on the line y. A 45 degree capsule is the union of
// its round ends and the strip whose projection lies on the centreline.
// All arithmetic for intersection, including the square root, is integer.
fn span(s: Shape, y: i64) -> Option<(i64, i64)> {
    let (left, right) = (i64::from(s.lo.0), i64::from(s.hi.0));
    let (bottom, top) = (i64::from(s.lo.1), i64::from(s.hi.1));
    let r = i64::from(s.radius);
    let dy = (bottom - y).max(y - top).max(0);
    if dy > r {
        return None;
    }
    if s.diagonal == 0 {
        let d = (r * r - dy * dy).isqrt();
        return Some((left - d, right + d));
    }
    let h = top - bottom;
    let t = y - bottom;
    let radius = (2 * r * r).isqrt();
    let mut a = (t - radius).max(-t);
    let mut b = (t + radius).min(2 * h - t);
    if a > b {
        a = i64::MAX;
        b = i64::MIN;
    }
    for u in [0, h] {
        let dy = t - u;
        if dy.abs() <= r {
            let d = (r * r - dy * dy).isqrt();
            a = a.min(u - d);
            b = b.max(u + d);
        }
    }
    debug_assert!(a <= b);
    Some(if s.diagonal > 0 {
        (left + a, left + b)
    } else {
        (right - b, right - a)
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn spans_match_the_integer_distance_oracle() {
        for r in [0, 1, 3, 17, 42, 102, 289] {
            let c = Pt(-87, 133);
            for d in [
                Pt(234, 0),
                Pt(0, 234),
                Pt(234, 234),
                Pt(-234, 234),
                Pt(0, 0),
            ] {
                let s = Shape::stroke(c, c.plus(d), 2 * r);
                for y in -180..680 {
                    let mid = span(s, y);
                    let (lo, hi) = mid.unwrap_or((i64::from(c.0), i64::from(c.0)));
                    for x in [lo - 1, lo, (lo + hi) / 2, hi, hi + 1] {
                        let hit = s.touches(Shape::circle(Pt(x as i32, y as i32), 0));
                        assert_eq!(
                            hit,
                            mid.is_some_and(|(a, b)| a <= x && x <= b),
                            "{s:?} x={x} y={y}"
                        );
                    }
                }
            }
        }
    }

    #[test]
    fn raster_matches_complete_scan_on_both_axes() {
        let shapes = [
            Shape::stroke(Pt(5, 22), Pt(313, 330), 158),
            Shape::stroke(Pt(449, 19), Pt(60, 408), 114),
            Shape::stroke(Pt(245, 445), Pt(245, 212), 62),
            Shape::circle(Pt(110, 22), 150),
            Shape::rect(Pt(210, 160), Pt(154, 212)),
        ];
        let voids = [
            Shape::circle(Pt(150, 110), 240),
            Shape::circle(Pt(412, 250), 450),
        ];
        let bore = [Shape::circle(Pt(265, 185), 148)];
        for n in [8, 16, 32, 64] {
            for h in [100, 156, 200, 250, 500, 1000] {
                let g = Samples::new(h, n, 70.).unwrap();
                for origin in [Pt(0, 0), Pt(131, 20), Pt(320, 142), Pt(-22, 60)] {
                    for plane in [None, Some(Shape::rect(Pt(260, 188), Pt(410, 430)))] {
                        let mut cols = vec![0; n];
                        let mut rows = vec![0; n];
                        for (i, col) in cols.iter_mut().enumerate() {
                            for (j, row) in rows.iter_mut().enumerate() {
                                let offset =
                                    |x| ((2 * x + 1) as i32 * h + n as i32) / (2 * n as i32);
                                let pt = Shape::circle(origin.plus(Pt(offset(i), offset(j))), 0);
                                let contains = |s: &Shape| s.touches(pt);
                                if (plane.as_ref().is_some_and(contains)
                                    && !voids.iter().any(contains)
                                    || shapes.iter().any(contains))
                                    && !bore.iter().any(contains)
                                {
                                    *col += 1;
                                    *row += 1;
                                }
                            }
                        }
                        assert_eq!(
                            g.sample(origin, plane, &voids, &shapes, &bore),
                            resistance(70., &cols, &rows)
                        );
                    }
                }
            }
        }
    }
}
