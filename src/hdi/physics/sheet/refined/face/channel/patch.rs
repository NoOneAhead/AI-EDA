//! A single drill-free candidate uses the native optional knots, ports
//! and face distances, never an extra contact across a gap. Full-board
//! rebuilding recomputes all strata, including bores in the other tiles.
use super::*;

fn cost(a: grid::Rect, p: &Contacts, b: grid::Rect, q: &Contacts, axis: usize) -> Option<f64> {
    let width = p.width(q, axis);
    if width <= 0. {
        return None;
    }
    Some(0.5 * f64::from(a[axis + 2] - a[axis] + b[axis + 2] - b[axis]) / width)
}
fn link(a: (usize, grid::Rect, &Contacts), b: (usize, grid::Rect, &Contacts), layer: &mut Layer) {
    let (i, x, p) = a;
    let (j, y, q) = b;
    for d in 0..2 {
        if x[d + 2] == y[d] {
            if let Some(r) = cost(x, p, y, q, d) {
                layer.edge(i, j, r);
            }
        } else if y[d + 2] == x[d]
            && let Some(r) = cost(y, q, x, p, d)
        {
            layer.edge(j, i, r);
        }
    }
}

impl Context<'_, '_> {
    pub(super) fn trial(
        &self,
        layer: &mut Layer,
        row: &Segment,
        ends: [usize; 2],
        tile: usize,
        budget: (&mut Stats, &mut usize, &mut usize),
    ) -> Res<Option<f64>> {
        let (stats, remaining, work) = budget;
        let [x, y, u, v] = self.grid.cells[tile].rect;
        let pitch = self.grid.pitch;
        let ext = Shape {
            lo: Pt(x, y),
            hi: Pt(u, v),
            radius: 0,
            diagonal: 0,
        };
        let marks = self
            .world
            .near(ext, self.level, 0)
            .filter(|(_, m)| m.s.touches(ext))
            .map(|(_, m)| primitive(m.s))
            .collect::<Vec<_>>();
        let shape = Local {
            marks: &marks,
            plane: self.plane,
            clearances: &[],
            bores: &[],
            wall: None,
        };
        let xx = grid::axis(x, pitch, 0, &[], true, self.grid.child_pitch)?;
        let yy = grid::axis(y, pitch, 1, &[], true, self.grid.child_pitch)?;
        let nx = xx.len() - 1;
        let count = nx * (yy.len() - 1);
        let cost = count.saturating_mul(1 + marks.len() + layer.sides[tile].len());
        if cost > *work {
            *work = 0;
            return Ok(None);
        }
        *work -= cost;
        let mut children = Vec::with_capacity(count);
        let n = layer.count();
        let mut terminal = ends;
        for b in yy.windows(2) {
            for a in xx.windows(2) {
                let r = [a[0], b[0], a[1], b[1]];
                let port = shape.contacts(r, stats)?;
                for (k, end) in terminal.iter_mut().enumerate() {
                    if *end == tile && contains(r, row.ends[k]) {
                        if !port.unambiguous() {
                            return Ok(None);
                        }
                        *end = n + children.len();
                    }
                }
                children.push((r, port));
            }
        }
        let side = layer.sides[tile].clone();
        layer.extend(children.len());
        for (index, (rect, ports)) in children.iter().enumerate() {
            let here = (n + index, *rect, ports);
            if index % nx != 0 {
                let p = &children[index - 1];
                link((n + index - 1, p.0, &p.1), here, layer);
            }
            if index >= nx {
                let p = &children[index - nx];
                link((n + index - nx, p.0, &p.1), here, layer);
            }
            if rect[0] == x || rect[1] == y || rect[2] == u || rect[3] == v {
                for &j in &side {
                    link(here, (j, self.grid.cells[j].rect, &self.ports[j]), layer);
                }
            }
        }
        let [a, z] = terminal;
        let score = layer.series(tile, a, z, remaining);
        layer.restore();
        Ok(score)
    }
}
