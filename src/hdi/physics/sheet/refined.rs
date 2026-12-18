//! Optional HDI contact refinement. Only the rail path consumes this model.
//! Keep the electrical partition. Push cell heat and pull cell temperature
//! with the same weights. Every reported peak is taken from the fine field.
use super::*;
mod face;
mod grid;
use grid::{Hole, Layout};

pub(in crate::hdi::physics) struct Transfer {
    grid: Layout,
    face_report: Option<Value>,
    pub(in crate::hdi::physics) channels: Option<(Vec<usize>, Value)>,
    damped: Vec<f64>,
    max_nodes: usize,
}

fn hole(v: &Via, layers: usize) -> Res<Hole> {
    require(
        v.first == 1
            && v.last == layers
            && v.drill == Drill::Through
            && v.nfp.is_empty()
            && !v.filled
            && !v.capped
            && v.backdrill.is_none(),
        "refined needs continuous empty through barrels",
    )?;
    Ok(Hole {
        at: [v.at.0, v.at.1],
        tool: v.tool,
        bore: v.finished,
    })
}

fn sheet_halves(w: &World<'_>, level: usize, grid: &Layout) -> Res<Vec<[f64; 4]>> {
    let b = w.b;
    let plane = b.d.planes.get(&level);
    let t = f64::from(b.d.copper[level - 1]);
    let bores: Vec<_> = w
        .holes
        .iter()
        .map(|(_, v)| Shape::circle(v.at, v.finished))
        .collect();
    let voids: Vec<_> = w
        .holes
        .iter()
        .filter(|(k, _)| plane.is_some() && plane != Some(k))
        .map(|(_, v)| Shape::circle(v.at, v.anti))
        .collect();
    let mut cuts = Vec::new();
    let mut drills = Vec::new();
    let mut metal = Vec::new();
    let mut halves_grid = Vec::with_capacity(grid.cells.len());
    let mut budget = 0;
    for cell in &grid.cells {
        let [x, y, u, v] = cell.rect;
        let ext = Shape::rect(Pt((x + u) / 2, (y + v) / 2), Pt(u - x + 4, v - y + 4));
        cuts.clear();
        drills.clear();
        metal.clear();
        cuts.extend(voids.iter().copied().filter(|s| s.touches(ext)));
        drills.extend(bores.iter().copied().filter(|s| s.touches(ext)));
        metal.extend(
            w.near(ext, level, 0)
                .filter_map(|(_, m)| m.s.touches(ext).then_some(m.s)),
        );
        budget += cuts.len() + drills.len() + metal.len();
        require(budget <= 2_000_000, "refined copper work budget")?;
        let offset = |n: usize, len: i32| {
            (((2 * n + 1) as i32 * len + N as i32) / (2 * N as i32)).min(len - 1)
        };
        let copper = |i, j| {
            let p = Shape::circle(Pt(x + offset(i, u - x), y + offset(j, v - y)), 0);
            (plane.is_some()
                && p.inside(b.d.size, b.d.rules.copper_edge())
                && !cuts.iter().any(|s| s.touches(p))
                || metal.iter().any(|s| s.touches(p)))
                && !drills.iter().any(|s| s.touches(p))
        };
        halves_grid.push(halves(t, copper));
    }
    Ok(halves_grid)
}

pub(in crate::hdi::physics) struct Plan<'a> {
    pub matrices: bool,
    pub child_pitch_um: Option<i32>,
    pub extra: &'a [usize],
    pub face_copper: bool,
    pub wall_anchor: bool,
    pub channel_parents: usize,
    pub channel_detail: bool,
}

pub(in crate::hdi::physics) fn build(
    b: &Board,
    runs: &[Run],
    pitch: i32,
    targets: &Map<String, f64>,
    film: f64,
    ambient: f64,
    plan: Plan<'_>,
) -> Res<(crate::physics::FixedHeat, Transfer)> {
    let Plan {
        matrices,
        child_pitch_um,
        extra,
        face_copper,
        wall_anchor,
        channel_parents,
        channel_detail,
    } = plan;
    require(
        b.holes.is_empty() && !b.d.planes.contains_key(&1) && !b.d.planes.contains_key(&b.n()),
        "refined needs full rectangle with unpoured faces",
    )?;
    let world = route::replay(b, runs)?;
    let barrels = world
        .holes
        .iter()
        .map(|(_, v)| hole(v, b.n()))
        .collect::<Res<Vec<_>>>()?;
    let mut sources = vec![];
    for (k, &watts) in targets {
        let p = b
            .pins
            .iter()
            .find(|p| p.id == *k)
            .ok_or("E_REFINED missing heat pin")?;
        let land = p.land.as_ref().ok_or("E_REFINED no land")?;
        require(
            p.l == 1
                && land.extra_copper_um.is_empty()
                && land.chamfer_um.is_none()
                && land.vip_um.is_empty()
                && land.pth_um.is_none(),
            "refined heat requires simple top lands",
        )?;
        let s = p.shape();
        let r = s.radius;
        require(
            land.rect || (s.lo == s.hi && r > 0 && land.size == Pt(2 * r, 2 * r)),
            "refined heat requires rectangular or circular lands",
        )?;
        // Face enhancement still requires every heated tile to be fully supported.
        require(
            !face_copper || land.rect || watts == 0.,
            "circular heat lands require slice conduction",
        )?;
        sources.push(grid::Source {
            bounds: [s.lo.0 - r, s.lo.1 - r, s.hi.0 + r, s.hi.1 + r],
            round: !land.rect,
            watts,
        });
    }
    let size = [b.d.size.0, b.d.size.1];
    let grid = Layout::mesh(
        size,
        pitch,
        b.n(),
        &sources,
        &barrels,
        extra,
        (child_pitch_um, face_copper),
    )?;
    require(!matrices || grid.nodes() <= 60_000, "refined export budget")?;
    require(
        face_copper || barrels.len() * grid.nodes() <= 32_000_000,
        "refined aperture work budget",
    )?;
    let mut edges = Vec::with_capacity(grid.nodes() * 3);
    let mut sink = vec![0.; grid.nodes()];
    let mut power = vec![0.; grid.nodes()];
    power[..grid.cells.len()].copy_from_slice(&grid.power);
    let mut faces = face_copper.then(face::Review::default);
    if channel_parents > 0 {
        let active = faces
            .as_mut()
            .ok_or("E_REFINED channels need face geometry")?;
        active.search = Some(face::channel::Search::new(
            b,
            runs,
            targets,
            channel_parents,
            !extra.is_empty(),
        )?);
    }
    for l in 1..=b.n() {
        let bridge = if l > 1 {
            f64::from(b.d.dielectric[l - 2])
        } else {
            0.
        };
        let height = if l > 1 {
            bridge + 0.5 * f64::from(b.d.copper[l - 2] + b.d.copper[l - 1])
        } else {
            0.
        };
        let halves = if face_copper {
            vec![[0.5 / BASE; 4]; grid.cells.len()]
        } else {
            sheet_halves(&world, l, &grid)?
        };
        let first = edges.len();
        grid.link(
            l - 1,
            &halves,
            film,
            [bridge, height],
            &mut sink,
            &mut edges,
        )?;
        if let Some(review) = &mut faces {
            review.apply(&world, l, &grid, &mut edges[first..], wall_anchor)?;
        }
    }
    let cache = crate::physics::FixedHeat::new(power, sink, &edges)?;
    let damped = vec![ambient; grid.nodes()];
    let max_nodes = if matrices { 60_000 } else { 300_000 };
    let max_nodes = if face_copper {
        max_nodes
    } else {
        max_nodes.min(32_000_000 / barrels.len().max(1))
    };
    let channels = faces
        .as_mut()
        .and_then(|r| r.search.take())
        .map(|s| s.report(&grid, max_nodes, channel_detail));
    Ok((
        cache,
        Transfer {
            grid,
            face_report: faces
                .as_ref()
                .map(|r| r.report(wall_anchor, child_pitch_um.is_some())),
            channels,
            damped,
            max_nodes,
        },
    ))
}

impl Transfer {
    pub fn select(
        &self,
        cache: &crate::physics::FixedHeat,
        limit: usize,
        detail: bool,
    ) -> Res<(Vec<usize>, Value)> {
        let chosen = self
            .grid
            .select_flux(cache.link_power()?, limit, self.max_nodes)?;
        let ids = chosen.iter().map(|p| p.0).collect::<Vec<_>>();
        let mut info = json!({
            "requested":limit,"selected":ids.len(),"node_cap":self.max_nodes,
            "top_xy_index_and_w":&chosen[..chosen.len().min(8)],
            "score":"Half sum of absolute incident link heat flows across all layers. Coarse XY row-major. Ignore below 1 ppm of summed eligible flux. Per-pass iteration budget. Independent screens, no mesh qualification."
        });
        if detail {
            info["xy_indices"] = json!(ids);
        }
        Ok((ids, info))
    }
    pub fn push(&self, coarse: &[f64]) -> Res<Vec<f64>> {
        self.grid.push(coarse)
    }
    pub fn point(&self, index: usize) -> (Pt, usize) {
        let ([x, y], layer) = self.grid.centre(index);
        (Pt(x, y), layer)
    }
    pub fn update(
        &mut self,
        rise: &[f64],
        ambient: f64,
        damping: f64,
        coarse: &mut [f64],
    ) -> Res<f64> {
        require(self.damped.len() == rise.len(), "refined update size")?;
        let mut dt = 0_f64;
        for (t, &r) in self.damped.iter_mut().zip(rise) {
            let diff = ambient + r - *t;
            require(diff.is_finite(), "refined nonfinite field")?;
            dt = dt.max(diff.abs());
            *t += damping * diff;
        }
        self.grid.pull(&self.damped, coarse)?;
        Ok(dt)
    }
    pub fn describe(&self, index: usize, export: bool) -> Value {
        let grid = &self.grid;
        let m = grid.cells.len();
        let [x, y, z, t] = grid.cells[index % m].rect;
        let mut report = json!({"coarse_shape":grid.shape,"coarse_pitch_um":grid.pitch,"cells":grid.nodes(),
            "refined_xy_parents":grid.active,"void_xy_parents":grid.empty,"hotspot_fine_index":index,
            "hotspot_region_um":[x,y,z,t],"hotspot_xy_um":[f64::from(x+z)*0.5,f64::from(y+t)*0.5],
            "heat_mapping_error_w":grid.gap,"max_wall_relative_error":grid.max_wall_error,
            "scope":"Rectangular heat lands clipped on all layers, effective lateral slices, active cells and one-cell halo. Wall and dielectric areas disjoint. Joule bins interpolate over solid area; erased bins use the same barrel. No package, measured accuracy or mesh certification."});
        if let Some(face) = &self.face_report {
            report["scope"] = json!(
                "Rectangular heat lands and effective substrate. Lateral copper only on supported face strips. No package, measured accuracy or mesh certification."
            );
            report["face_copper"] = face.clone();
        }
        if !grid.shifts.is_empty() || grid.separated > 0 {
            report["partition"] = json!({"thermal_edges_um":grid.shifts,"separated_parents":grid.separated,
                "scope":"[axis, original, adjusted] interior thermal edges. Electrical bins retain their original boundaries."});
        }
        if grid.round_sources > 0 {
            report["round_sources"] = json!(grid.round_sources);
            report["scope"] = json!(
                "Top land heat by exact disk or rectangle area in each child. Effective lateral slices and a one-cell halo. No package, measured accuracy or mesh certification."
            );
        }
        if grid.report_pitch {
            report["child_pitch_um"] = json!(grid.child_pitch);
        }
        if export {
            report["xy_rectangles_um"] =
                json!(grid.cells.iter().map(|c| c.rect).collect::<Vec<_>>());
            report["parent_to_fine_xy"] =
                json!((0..grid.coarse).map(|i| grid.span(i)).collect::<Vec<_>>());
            report["stride_per_layer"] = json!(m);
        }
        report
    }
}
