//! Pure geometry pilot for loss of a local single-layer copper path.
//! No synthetic edges or manual parent choices in the reconstructed field.
use super::geometry::Contacts;
use super::*;
use std::collections::BTreeSet;
mod anchors;
mod graph;
mod patch;
pub(super) use graph::Layer;

const VISITS: usize = 4_000_000;
const TRIALS: usize = 1024;
const WORK: usize = 2_000_000;
#[derive(Clone)]
struct Segment {
    net: String,
    watts: f64,
    ends: [Pt; 2],
    anchored: bool,
    width: i32,
    layer: usize,
    index: usize,
}
struct Gain {
    line: usize,
    layer: usize,
    pair: [usize; 2],
    parent: usize,
    direct: f64,
    net_w: f64,
    series_k_w: f64,
}
fn contains(r: grid::Rect, p: Pt) -> bool {
    r[0] <= p.0 && p.0 < r[2] && r[1] <= p.1 && p.1 < r[3]
}
struct Context<'a, 'w> {
    world: &'a World<'w>,
    level: usize,
    grid: &'a Layout,
    plane: Option<Primitive>,
    ports: &'a [Contacts],
}

impl Context<'_, '_> {
    fn endpoint(&self, p: Pt, net: &str) -> Option<usize> {
        let h = self.grid.pitch;
        if p.0 < 0 || p.1 < 0 || p.0 >= self.world.b.d.size.0 || p.1 >= self.world.b.d.size.1 {
            return None;
        }
        let id = (p.0 / h) as usize + self.grid.shape[0] * (p.1 / h) as usize;
        let &(i, _) = self
            .grid
            .span(id)
            .iter()
            .find(|&&(j, _)| contains(self.grid.cells[j].rect, p))?;
        if !self.ports[i].unambiguous() {
            return None;
        }
        let [x, y, a, b] = self.grid.cells[i].rect;
        let tile = Shape {
            lo: Pt(x, y),
            hi: Pt(a, b),
            radius: 0,
            diagonal: 0,
        };
        // A cell spanning two nets is not a reliable endpoint witness.
        if self
            .world
            .b
            .d
            .planes
            .get(&self.level)
            .is_some_and(|k| k != net)
            || self.world.near(tile, self.level, 0).any(|(_, m)| {
                if m.k != net && m.s.touches(tile) {
                    return true;
                }
                m.via.is_some_and(|idx| {
                    let hole = &self.world.holes[idx].1;
                    4 * p.d2(hole.at) <= i64::from(hole.finished).pow(2)
                })
            })
        {
            return None;
        }
        Some(i)
    }
}

pub(in super::super) struct Search {
    lines: Vec<Segment>,
    requested: usize,
    post: bool,
    hits: Vec<Gain>,
    lost: Vec<usize>,
    unknown: Vec<usize>,
    visiting: usize,
    work: usize,
    attempted: usize,
    skipped_hole: usize,
    capped: bool,
    stats: Stats,
}
impl Search {
    pub(in super::super) fn new(
        b: &Board,
        runs: &[Run],
        targets: &Map<String, f64>,
        requested: usize,
        post: bool,
    ) -> Res<Self> {
        let mut watts = Map::<String, f64>::new();
        for pin in &b.pins {
            if let Some(&w) = targets.get(&pin.id)
                && w > 0.
            {
                *watts.entry(pin.net.clone()).or_default() += w;
            }
        }
        let mut lines = Vec::new();
        for run in runs {
            let Some(&w) = watts.get(&run.net) else {
                continue;
            };
            let via = run.vias.iter().map(|v| (v.at, v)).collect::<Map<_, _>>();
            for (i, &(a, z, l)) in run.lines.iter().enumerate() {
                require(lines.len() < 100_000, "channel segment budget")?;
                let width = b.trace_width(run, i);
                let points = [a, z].map(|p| [p.0, p.1]);
                let pads = [a, z].map(|p| via.get(&p).map(|v| [v.tool, v.pad(l)]));
                let adapted = anchors::adjust(points, pads);
                let ends = adapted.unwrap_or(points).map(|[x, y]| Pt(x, y));
                lines.push(Segment {
                    net: run.net.clone(),
                    watts: w,
                    ends,
                    anchored: adapted.is_some(),
                    width,
                    layer: l,
                    index: i,
                });
            }
        }
        Ok(Self {
            lines,
            requested,
            post,
            hits: vec![],
            lost: vec![],
            unknown: vec![],
            visiting: VISITS,
            work: WORK,
            attempted: 0,
            skipped_hole: 0,
            capped: false,
            stats: Stats::default(),
        })
    }
    pub(super) fn active(&self, l: usize) -> bool {
        self.lines.iter().any(|row| row.layer == l)
    }
    pub(super) fn scan(
        &mut self,
        world: &World<'_>,
        level: usize,
        grid: &Layout,
        plane: Option<Primitive>,
        ports: &[Contacts],
        mut graph: Layer,
    ) -> Res<()> {
        let ctx = Context {
            world,
            level,
            grid,
            plane,
            ports,
        };
        graph.finish(if level == 1 { &grid.power } else { &[] });
        let step = grid.pitch;
        let nx = grid.shape[0];
        for (line, row) in self
            .lines
            .iter()
            .enumerate()
            .filter(|(_, p)| p.layer == level)
        {
            if !row.anchored {
                self.unknown.push(line);
                continue;
            }
            let [Some(a), Some(z)] = row.ends.map(|p| ctx.endpoint(p, &row.net)) else {
                self.unknown.push(line);
                continue;
            };
            if a == z && !ports[a].full(grid.cells[a].rect) {
                self.unknown.push(line);
                continue;
            }
            let pair = graph.pair(a, z);
            if pair[0] == pair[1] {
                continue;
            }
            self.lost.push(line);
            if self.post || self.capped {
                continue;
            }
            let direct = graph.watts[pair[0]] + graph.watts[pair[1]];
            let s = Shape::stroke(row.ends[0], row.ends[1], row.width);
            let x0 = (s.lo.0 - s.radius).max(0) / step;
            let y0 = (s.lo.1 - s.radius).max(0) / step;
            let x1 = (s.hi.0 + s.radius).min(world.b.d.size.0 - 1) / step;
            let y1 = (s.hi.1 + s.radius).min(world.b.d.size.1 - 1) / step;
            'outer: for y in y0..=y1 {
                for x in x0..=x1 {
                    if self.work == 0 || self.visiting == 0 || self.attempted >= TRIALS {
                        self.capped = true;
                        break 'outer;
                    }
                    self.work -= 1;
                    let parent = x as usize + y as usize * nx;
                    let [(id, _)] = grid.span(parent) else {
                        continue;
                    };
                    let [i, j, u, v] = grid.cells[*id].rect;
                    if i != x * step || j != y * step || u - i != step || v - j != step {
                        continue;
                    }
                    let tile = Shape {
                        lo: Pt(i, j),
                        hi: Pt(u, v),
                        radius: 0,
                        diagonal: 0,
                    };
                    if s.clearance(tile) >= 0. {
                        continue;
                    }
                    if world.holes.len() > self.work {
                        self.capped = true;
                        break 'outer;
                    }
                    self.work -= world.holes.len();
                    if world.holes.iter().any(|(net, h)| {
                        let d = if world.b.d.planes.get(&level).is_some_and(|n| n != net) {
                            h.anti.max(h.tool)
                        } else {
                            h.tool
                        };
                        let dx = h.at.0 - h.at.0.clamp(i, u);
                        let dy = h.at.1 - h.at.1.clamp(j, v);
                        4 * (i64::from(dx).pow(2) + i64::from(dy).pow(2)) < i64::from(d).pow(2)
                    }) {
                        self.skipped_hole += 1;
                        continue;
                    }
                    self.attempted += 1;
                    if let Some(value) = ctx.trial(
                        &mut graph,
                        row,
                        [a, z],
                        *id,
                        (&mut self.stats, &mut self.visiting, &mut self.work),
                    )? {
                        let series_k_w = value / (390e-6 * f64::from(world.b.d.copper[level - 1]));
                        require(
                            series_k_w.is_finite() && series_k_w > 0.,
                            "invalid channel score",
                        )?;
                        self.hits.push(Gain {
                            line,
                            layer: level,
                            pair,
                            parent,
                            direct,
                            net_w: row.watts,
                            series_k_w,
                        });
                    }
                }
            }
        }
        Ok(())
    }

    pub(in super::super) fn report(
        mut self,
        grid: &Layout,
        max_nodes: usize,
        detail: bool,
    ) -> (Vec<usize>, Value) {
        self.hits.sort_by(|a, b| {
            b.direct
                .total_cmp(&a.direct)
                .then(b.net_w.total_cmp(&a.net_w))
                .then(a.series_k_w.total_cmp(&b.series_k_w))
                .then(a.parent.cmp(&b.parent))
                .then(a.line.cmp(&b.line))
        });
        let cost = (grid.pitch as usize).div_ceil(50).pow(2) * grid.layers;
        let available = max_nodes.saturating_sub(grid.nodes()) / cost;
        let mut picked = Vec::new();
        let mut covered = BTreeSet::new();
        for row in &self.hits {
            if picked.len() >= self.requested.min(available) {
                break;
            }
            if covered.insert((row.layer, row.pair)) && !picked.contains(&row.parent) {
                picked.push(row.parent)
            }
        }
        let describe = |line: usize| {
            let s = &self.lines[line];
            json!({"net":s.net,"segment":s.index,"layer":s.layer,"width_um":s.width,"anchors":s.ends})
        };
        let breaks = self
            .lost
            .iter()
            .take(12)
            .map(|&line| describe(line))
            .collect::<Vec<_>>();
        let best=self.hits.iter().take(12).map(|v|json!({"parent":v.parent,"stroke":describe(v.line),"source_side_w":v.direct,"source_net_w":v.net_w,"path_series_k_w":v.series_k_w})).collect::<Vec<_>>();
        let mut summary = json!({
            "scope":"On each layer, compare mapped endpoint cell components of routed segments on heat-pin nets. One omitted coarse tile replaced at a time. No substrate paths, no inter-layer links. Not electrical continuity or a temperature bound.",
            "score":"Source watts already reaching either component, then power on the net, then shortest single path series resistance, then row-major address. One choice per component pair. No fitted constants.",
            "requested":self.requested,"node_cap":max_nodes,"upper_cost_per_parent":cost,"available":available,
            "segments":self.lines.len(),"ambiguous_or_void":self.unknown.len(),"same_component":self.lines.len()-self.unknown.len()-self.lost.len(),"separated":self.lost.len(),"first_separations":breaks,
            "selection_performed":!self.post,"attempts":self.attempted,"skipped_drill_or_clearance":self.skipped_hole,"successful_trials":self.hits.len(),
            "search_truncated":self.capped||self.visiting==0||self.work==0,"visited":VISITS-self.visiting,"work":WORK-self.work,
            "ranked":best,"selected":picked.len(),"xy_indices":picked,"mesh_qualified":false
        });
        if detail {
            const LIMIT: usize = 4096;
            let indices = |list: &[usize]| {
                list.iter()
                    .take(LIMIT)
                    .map(|&id| {
                        let line = &self.lines[id];
                        (&line.net, line.layer, line.index)
                    })
                    .collect::<Vec<_>>()
            };
            summary["stroke_indices"] = json!({
                "order":["net","layer","segment"],"separated":indices(&self.lost),
                "ambiguous_or_void":indices(&self.unknown),
                "truncated":self.lost.len()>LIMIT||self.unknown.len()>LIMIT
            });
        }
        (picked, summary)
    }
}
