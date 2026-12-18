//! Align internal thermal boundaries to nearby powered lands. The electrical
//! bins do not move. Reintegrate their overlap with the new solid cells.
use super::*;

pub(super) struct Parents {
    axes: [Vec<i32>; 2],
    pub(super) moves: Vec<[i32; 3]>,
}

impl Parents {
    pub fn new(size: Point, h: i32, lands: &[Source]) -> Self {
        let mut moves = vec![];
        let axes = std::array::from_fn(|d| {
            let mut cuts: Vec<i32> = (0..=size[d] / h).map(|i| i * h).collect();
            // Include every powered edge on this axis. Incompatible cuts
            // stay subject to the minimum interval check in axis().
            let fixed: BTreeSet<_> = lands
                .iter()
                .filter(|s| s.watts > 0.)
                .flat_map(|s| [s.bounds[d], s.bounds[d + 2]])
                .collect();
            for x in &mut cuts[1..(size[d] / h) as usize] {
                if let Some(&v) = fixed
                    .range(*x - 7..=*x + 7)
                    .min_by_key(|&&v| v.abs_diff(*x))
                    && v != *x
                {
                    moves.push([d as i32, *x, v]);
                    *x = v;
                }
            }
            cuts
        });
        Self { axes, moves }
    }

    pub fn bounds(&self, i: usize) -> Rect {
        let [x, y] = &self.axes;
        let (u, v) = (i % (x.len() - 1), i / (x.len() - 1));
        [x[u], y[v], x[u + 1], y[v + 1]]
    }

    pub fn indices(&self, q: Rect) -> impl Iterator<Item = usize> + use<> {
        let span = |d: usize| {
            let edges = &self.axes[d];
            edges.partition_point(|&x| x <= q[d]).saturating_sub(1)
                ..edges
                    .partition_point(|&x| x < q[d + 2])
                    .min(edges.len() - 1)
        };
        let nx = self.axes[0].len() - 1;
        let xs = span(0);
        span(1).flat_map(move |j| xs.clone().map(move |i| j * nx + i))
    }

    /// Only cells in the displaced rows and columns need a new projection.
    pub fn project(
        &self,
        layout: &mut Layout,
        i: usize,
        map: &Sources,
        holes: &[Hole],
        rings: &[Vec<(usize, f64)>],
    ) -> ResultOf<bool> {
        if self.moves.is_empty() {
            return Ok(false);
        }
        let h = layout.pitch;
        let x = (i % layout.shape[0]) as i32 * h;
        let y = (i / layout.shape[0]) as i32 * h;
        let bin = [x, y, x + h, y + h];
        if self.bounds(i) == bin {
            return Ok(false);
        }
        let start = layout.projection.len();
        let mut total = 0.;
        let mut owner = None;
        for k in self.indices(bin) {
            let via = map.holes.get(&k).map_or(&[][..], Vec::as_slice);
            for &id in via {
                let v = holes[id];
                if v.cut(bin, v.bore) >= area(bin) - EPS {
                    owner = Some(id);
                }
            }
            for node in layout.tiles[k].clone() {
                let cell = &layout.cells[node];
                let rect = intersection(cell.rect, bin);
                if area(rect) == 0. {
                    continue;
                }
                let w = if rect == cell.rect {
                    cell.solid()
                } else {
                    area(rect)
                        - via
                            .iter()
                            .map(|&id| holes[id].cut(rect, holes[id].bore))
                            .sum::<f64>()
                };
                require(w >= -EPS, "bin overlap")?;
                if w > EPS {
                    layout.projection.push((node, w));
                    total += w;
                }
            }
        }
        if total == 0. {
            let ring = &rings[owner.ok_or("E_REFINED no barrel for electrical bin")?];
            total = ring.iter().map(|p| p.1).sum();
            layout.projection.extend_from_slice(ring);
        }
        require(total > 0., "missing shifted coupling")?;
        for (_, w) in &mut layout.projection[start..] {
            *w /= total;
        }
        Ok(true)
    }
}

/// A rectangular parent can intersect two otherwise separate barrels.
/// Only subdivide when two tool discs overlap the same cell with positive area.
pub(super) fn blended(q: Rect, via: &[usize], holes: &[Hole]) -> bool {
    via.iter()
        .filter(|&&i| {
            let Hole {
                at: [x, y], tool, ..
            } = holes[i];
            let dx = i64::from(x - x.clamp(q[0], q[2]));
            let dy = i64::from(y - y.clamp(q[1], q[3]));
            4 * (dx * dx + dy * dy) < i64::from(tool).pow(2)
        })
        .nth(1)
        .is_some()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn source(bounds: Rect) -> Source {
        Source {
            bounds,
            round: false,
            watts: 0.3,
        }
    }

    #[test]
    fn shifted_heat_partition_keeps_original_joule_bins() {
        let pads = [source([505, 505, 900, 890])];
        let t = Layout::mesh([2500; 2], 500, 2, &pads, &[], &[], (Some(250), true)).unwrap();
        assert_eq!(t.shifts, [[0, 500, 505], [1, 500, 505]]);
        assert!(t.gap < 1e-12);
        for (j, c) in t.cells.iter().enumerate() {
            let [x, y, u, v] = c.rect;
            assert!(u - x >= 8 && v - y >= 8);
            if t.power[j] > 0. {
                assert_eq!(area(c.rect), area(intersection(c.rect, pads[0].bounds)));
            }
        }
        let mut bins = vec![0.; t.coarse * t.layers];
        bins[t.shape[0] + 1] = 1.;
        let fine = t.push(&bins).unwrap();
        for (j, c) in t.cells.iter().enumerate() {
            let exact = area(intersection(c.rect, [500, 500, 1000, 1000])) / 250000.;
            assert!((fine[j] - exact).abs() < 1e-14);
        }
        let field: Vec<_> = (0..t.nodes()).map(|i| i as f64).collect();
        t.pull(&field, &mut bins).unwrap();
        let work: f64 = field.iter().zip(fine).map(|(t, w)| t * w).sum();
        assert!((work - bins[t.shape[0] + 1]).abs() < 1e-10);
        // Moving a grid line cannot resolve a real 5 um gap between two lands.
        let pair = [source([200, 240, 400, 260]), source([405, 240, 720, 260])];
        assert!(Layout::mesh([2500; 2], 500, 2, &pair, &[], &[], (Some(250), true)).is_err());
        assert!(Layout::mesh([2500; 2], 500, 2, &pads, &[], &[], (Some(250), false)).is_err());
    }

    #[test]
    fn split_only_intersecting_drills_and_preserve_wall_area() {
        let holes = [150, 350].map(|x| Hole {
            at: [x, 125],
            bore: 80,
            tool: 100,
        });
        let pads = [source([1505, 1505, 1750, 1750])];
        let t = Layout::mesh([2500; 2], 500, 2, &pads, &holes, &[], (Some(250), true)).unwrap();
        assert_eq!(t.separated, 1);
        assert!(!blended([0, 0, 300, 500], &[0, 1], &holes));
        assert!(t.cells.iter().all(|c| !blended(c.rect, &[0, 1], &holes)));
        assert!(t.max_wall_error < 1e-10);
        for i in 0..t.coarse {
            assert!((1. - t.span(i).iter().map(|p| p.1).sum::<f64>()).abs() < 1e-12);
        }
    }
}
