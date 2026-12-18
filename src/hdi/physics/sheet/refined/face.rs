//! Add only supported lateral copper to the dielectric-only stencil.
//! Vertical links, occupancy, source projection and XY partitions stay fixed.
use super::*;
pub(super) mod channel;
mod geometry;
use geometry::{Disk, Local, Primitive, Stats};

#[derive(Default)]
pub(super) struct Review {
    pub(super) search: Option<channel::Search>,
    geometry: Stats,
    apertures: Vec<Vec<usize>>,
    aperture_checks: usize,
    candidate_count: usize,
    lateral: usize,
    enhanced: usize,
    open: f64,
    supported: f64,
    active_sources: usize,
}

fn primitive(s: Shape) -> Primitive {
    Primitive {
        bounds: [s.lo.0, s.lo.1, s.hi.0, s.hi.1].map(f64::from),
        radius: f64::from(s.radius),
        slope: s.diagonal,
    }
}

impl Review {
    // A parent can expand by at most seven micrometres on either side.
    // Index every possible centre bin of a cell touching the drill or antipad.
    fn index_apertures(&mut self, world: &World<'_>, grid: &Layout) -> Res<()> {
        let h = grid.pitch;
        let [nx, ny] = grid.shape;
        self.apertures = vec![vec![]; nx * ny];
        let mut entries = 0;
        for (id, (_, v)) in world.holes.iter().enumerate() {
            let reach = (v.tool.max(v.anti) + 1) / 2 + (h + 1) / 2 + 7;
            let bins = |x: i32, n: usize| {
                ((x - reach).max(0) / h) as usize..=(((x + reach) / h) as usize).min(n - 1)
            };
            for j in bins(v.at.1, ny) {
                for i in bins(v.at.0, nx) {
                    entries += 1;
                    require(entries <= 2_000_000, "face aperture index budget")?;
                    self.apertures[j * nx + i].push(id);
                }
            }
        }
        Ok(())
    }

    pub(super) fn report(&self, wall_anchor: bool, explicit_grid: bool) -> Value {
        let s = &self.geometry;
        let mut report = json!({
            "model":"continuous_half_strips_v1","lateral_faces":self.lateral,
            "copper_faces":self.enhanced,"open_width_um":self.open,
            "copper_width_um":self.supported,"source_cells":self.active_sources,
            "disconnected_cells":s.disconnected,"discarded_strips":s.discarded,
            "no_wall_strip":s.no_wall_contact,"bands":s.bands,"checks":s.checks,
            "qualified":false,
            "limits":"Inscribed continuous strips, one component per layer/cell. Oblique and curved paths can be undercounted. Nominal geometry, no mesh error guarantee."
        });
        if explicit_grid {
            report["aperture_checks"] = json!(self.aperture_checks);
        }
        if wall_anchor {
            report["model"] = json!("continuous_half_strips_v1_wall");
            report["wall_anchor"] = json!({
                "candidate_arms":s.radial_arms,
                "retained_arms":s.radial_retained,
                "added_port_um":s.radial_width_um,
                "scope":"Open-face strips that reach the plated annulus before the bore. Port lengths are measured before opposite-face intersection. No added vertical transfer."
            });
        }
        report
    }

    // The links for one layer are already present with bare substrate
    // conductance only. A face with no witness keeps exactly that value.
    pub(super) fn apply(
        &mut self,
        world: &World<'_>,
        level: usize,
        grid: &Layout,
        edges: &mut [grid::Edge],
        wall_anchor: bool,
    ) -> Res<()> {
        if self.apertures.is_empty() {
            self.index_apertures(world, grid)?;
        }
        let b = world.b;
        let net = b.d.planes.get(&level);
        let t = f64::from(b.d.copper[level - 1]);
        let edge = b.d.rules.copper_edge();
        let plane = net.map(|_| Primitive {
            bounds: [edge, edge, b.d.size.0 - edge, b.d.size.1 - edge].map(f64::from),
            radius: 0.,
            slope: 0,
        });
        let n = grid.cells.len();
        let start = (level - 1) * n;
        let mut ports = Vec::with_capacity(n);
        let mut bores = Vec::new();
        let mut clearances = Vec::new();
        let mut marks = Vec::new();
        for (i, c) in grid.cells.iter().enumerate() {
            let [x, y, u, v] = c.rect;
            let ext = Shape::rect(Pt((x + u) / 2, (y + v) / 2), Pt(u - x + 4, v - y + 4));
            marks.clear();
            bores.clear();
            clearances.clear();
            for (_, mark) in world.near(ext, level, 0) {
                if mark.s.touches(ext) {
                    marks.push(primitive(mark.s));
                }
            }
            let mut wall = None;
            let mut seat = None;
            let bucket = ((x + u) / 2 / grid.pitch) as usize
                + ((y + v) / 2 / grid.pitch) as usize * grid.shape[0];
            let nearby = &self.apertures[bucket];
            self.aperture_checks += nearby.len();
            require(
                self.aperture_checks <= 32_000_000,
                "refined aperture work budget",
            )?;
            for &id in nearby {
                let (k, h) = &world.holes[id];
                let at = [f64::from(h.at.0), f64::from(h.at.1)];
                let gap = (at[0] - at[0].clamp(f64::from(x), f64::from(u))).powi(2)
                    + (at[1] - at[1].clamp(f64::from(y), f64::from(v))).powi(2);
                let tool = 0.5 * f64::from(h.tool);
                let radius = 0.5 * f64::from(h.finished);
                if gap < tool * tool - 1e-8 {
                    require(wall.is_none(), "face mesh blends multiple barrels")?;
                    wall = Some(Disk { at, radius: tool });
                    if wall_anchor {
                        seat = Some(geometry::Seat {
                            land: f64::from(h.pad(level) / 2),
                            bore: radius,
                        });
                    }
                }
                if gap < radius * radius {
                    bores.push(Disk { at, radius });
                }
                let anti = 0.5 * f64::from(h.anti);
                if net.is_some() && net != Some(k) && gap < anti * anti {
                    clearances.push(Disk { at, radius: anti });
                }
            }
            self.candidate_count += marks.len() + bores.len() + clearances.len();
            require(self.candidate_count <= 2_000_000, "face copper work budget")?;
            require(c.wall <= 1e-7 || wall.is_some(), "face wall unsupported")?;
            let local = Local {
                marks: &marks,
                plane,
                clearances: &clearances,
                bores: &bores,
                wall,
            };
            let contact = if seat.is_some() {
                local.anchored(c.rect, &mut self.geometry, seat)?
            } else {
                local.contacts(c.rect, &mut self.geometry)?
            };
            if level == 1 && grid.power[i] > 0. {
                // Mandatory land cuts mean all positive-heat tiles must be
                // fully supported by a rectangular copper land.
                require(contact.full(c.rect), "face heat without supported copper")?;
                self.active_sources += 1;
            }
            ports.push(contact);
        }
        let mut layer = self
            .search
            .as_ref()
            .filter(|s| s.active(level))
            .map(|_| channel::Layer::new(n));
        for (u, v, g) in edges {
            if *u < start {
                continue;
            } // vertical from previous layer
            let (a, z) = (*u - start, *v - start);
            let p = grid.cells[a].rect;
            let q = grid.cells[z].rect;
            let axis = if p[2] == q[0] {
                0
            } else {
                require(p[3] == q[1], "face orientation")?;
                1
            };
            let length = f64::from(p[axis + 2] - p[axis] + q[axis + 2] - q[axis]) * 0.5;
            let open = *g * length / BASE;
            let band = ports[a].width(&ports[z], axis);
            require(
                open > 0. && band.is_finite() && band >= 0. && band <= open + 1e-6,
                "unsupported face width",
            )?;
            let width = band.min(open);
            if let Some(ref mut graph) = layer {
                graph.sides[a].push(z);
                graph.sides[z].push(a);
                if width > 0. {
                    graph.edge(a, z, length / width);
                }
            }
            self.open += open;
            self.supported += width;
            self.lateral += 1;
            if width > 0. {
                self.enhanced += 1;
                *g += 390e-6 * t * width / length;
            }
        }
        if let (Some(search), Some(graph)) = (&mut self.search, layer) {
            search.scan(world, level, grid, plane, &ports, graph)?;
        }
        Ok(())
    }
}
