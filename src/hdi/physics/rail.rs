//! Simultaneous two-terminal loads on a cold, verified HDI board.
//! Piecewise 1D trace and barrel resistors plus 2D finite volume planes.
//! The temperatures in the feedback pass are conductor cell estimates.
pub(in crate::hdi) mod contact;
use super::*;
mod adaptive;
pub(in crate::hdi) mod batch;
pub(in crate::hdi) mod envelope;
mod feedback;
mod flight;
mod polar;
pub(in crate::hdi) mod ports;
mod surface;
type Point = (Pt, usize);

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Load {
    source: [String; 2],
    sink: [String; 2],
    voltage_v: f64,
    amps: f64,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Case {
    plane_refinement: Option<usize>,
    child_pitch_um: Option<i32>,
    #[serde(default)]
    face_copper: bool,
    #[serde(default)]
    wall_anchor: bool,
    #[serde(default)]
    flux_parents: usize,
    #[serde(default)]
    channel_parents: usize,
    #[serde(default)]
    rebuild_channels: bool,
    #[serde(default)]
    heat_model: HeatModel,
    slice_samples: Option<usize>,
    basis: String,
    pitch_um: i32,
    ambient_c: f64,
    h_w_m2k: f64,
    loads: Vec<Load>,
    #[serde(default)]
    bias_injections_a: std::collections::BTreeMap<String, f64>,
    watts: Map<String, f64>,
    max_rise_c: f64,
    max_drop_fraction: f64,
    max_iterations: Option<usize>,
    damping: Option<f64>,
}
struct Mesh {
    refine: usize,
    pitch: i32,
    nx: usize,
    ny: usize,
}
impl Mesh {
    fn cell(&self, (Pt(x, y), l): Point) -> usize {
        let (x, y) = ((x / self.pitch) as usize, (y / self.pitch) as usize);
        (l - 1) * self.nx * self.ny + y.min(self.ny - 1) * self.nx + x.min(self.nx - 1)
    }
    fn center(&self, i: usize) -> Point {
        let (x, y) = (i % self.nx, i / self.nx % self.ny);
        (
            Pt(
                x as i32 * self.pitch + self.pitch / 2,
                y as i32 * self.pitch + self.pitch / 2,
            ),
            1 + i / (self.nx * self.ny),
        )
    }
}
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
enum Kind {
    Trace,
    Barrel,
    Sheet,
}
struct Branch {
    a: usize,
    z: usize,
    r20: f64,
    kind: Kind,
    cells: Vec<usize>,
}
#[derive(Default)]
struct Net {
    mesh_nodes: usize,
    plane: Option<Value>,
    // Node keys use half micrometres. Crossing +45 and -45 degree tracks
    // can have both coordinates at half an integer micrometre.
    node: Map<Point, usize>,
    ports: Map<String, usize>,
    branches: Vec<Branch>,
    rhs: Vec<f64>,
}
impl Net {
    fn edges(&self, temp: &[f64]) -> Res<Vec<(usize, usize, f64)>> {
        let mut edges = Vec::with_capacity(self.branches.len());
        for e in &self.branches {
            let t = e.cells.iter().map(|&k| temp[k]).sum::<f64>() / e.cells.len() as f64;
            let r = e.r20 * (1. + 0.00393 * (t - 20.));
            require(r > 0. && r.is_finite(), "resistance domain")?;
            edges.push((e.a, e.z, 1. / r));
        }
        Ok(edges)
    }

    fn id(&mut self, at: Point) -> usize {
        self.id2(double(at))
    }
    fn id2(&mut self, at: Point) -> usize {
        let len = self.node.len();
        *self.node.entry(at).or_insert(len)
    }
    fn link(&mut self, a: Point, z: Point, r20: f64, kind: Kind, cells: Vec<usize>) {
        self.link2(double(a), double(z), r20, kind, cells)
    }
    fn link2(&mut self, a: Point, z: Point, r20: f64, kind: Kind, cells: Vec<usize>) {
        let a = self.id2(a);
        let z = self.id2(z);
        self.branches.push(Branch {
            a,
            z,
            r20,
            kind,
            cells,
        })
    }
    fn assemble(b: &Board, runs: &[Run], net: &str, m: &Mesh) -> Res<Self> {
        Self::assemble_sheet(b, runs, net, m, false, false)
    }
    fn assemble_sheet(
        b: &Board,
        runs: &[Run],
        net: &str,
        m: &Mesh,
        circular: bool,
        polar: bool,
    ) -> Res<Self> {
        let r = runs
            .iter()
            .find(|r| r.net == net)
            .ok_or("E_RAIL absent copper")?;
        require(
            r.lines.len() <= 900 && r.vias.len() <= 900,
            "rail geometry budget",
        )?;
        let mut g = Self::default();
        for &pin in &b.nets[net] {
            let p = &b.pins[pin];
            let id = g.id((p.at, p.l));
            g.ports.insert(p.id.clone(), id);
        }
        // An exposed pad is a single equipotential contact at the component
        // face only. Explicit barrels then split the currents to all layers.
        for (i, v) in b.fixed_barrels() {
            let pad = &b.pins[*i];
            if pad.net == net && v.vip {
                let key = double((v.at, pad.l));
                let contact = g.ports[&pad.id];
                require(
                    g.node.insert(key, contact).is_none_or(|id| id == contact),
                    "VIP coincident terminal",
                )?;
            }
        }
        for (_, v) in b.barrels(runs).filter(|(k, _)| *k == net) {
            for l in v.first..v.last {
                let x = (v.at, l);
                let y = (v.at, l + 1);
                g.link(
                    x,
                    y,
                    resistance(v, center_span(b, l, l + 1)),
                    Kind::Barrel,
                    vec![m.cell(x), m.cell(y)],
                );
            }
        }
        for ((a, z), width) in g.split_widths(r, b.width(net))? {
            let len = (a.0.d2(z.0) as f64).sqrt() * 0.5;
            let r20 = 0.01724 * len / (f64::from(width) * f64::from(b.d.copper[a.1 - 1]));
            let n = (len / f64::from(m.pitch)).ceil().max(1.) as usize;
            let cells = (0..n)
                .map(|j| {
                    let t = (j as f64 + 0.5) / n as f64;
                    let along =
                        |x, y| ((f64::from(x) * (1. - t) + f64::from(y) * t) * 0.5).round() as i32;
                    m.cell((Pt(along(a.0.0, z.0.0), along(a.0.1, z.0.1)), a.1))
                })
                .collect();
            g.link2(a, z, r20, Kind::Trace, cells)
        }
        let mut sheets = vec![];
        for l in b.planes_for(net) {
            if m.refine > 1 {
                if polar {
                    polar::assemble(&mut g, b, runs, r, m, l)?;
                } else {
                    adaptive::assemble(&mut g, b, runs, r, m, l, circular)?;
                }
                sheets.push(g.plane.take().ok_or("E_RAIL missing sheet summary")?);
                require(g.mesh_nodes <= 360000, "rail adaptive node budget")?;
                continue;
            }
            let cuts: Vec<_> = b
                .barrels(runs)
                .filter(|(k, _)| *k != net)
                .map(|(_, v)| v)
                .filter(|v| v.layers().contains(&l))
                .map(|v| Shape::circle(v.at, v.anti))
                .chain(b.npth_voids())
                .collect();
            let count = m.nx * m.ny;
            require(count * cuts.len() <= 50_000_000, "plane obstacle budget")?;
            let base = (l - 1) * count;
            let active: Vec<_> = (base..base + count)
                .map(|i| {
                    let t = Shape::circle(m.center(i).0, 0);
                    t.inside(b.d.size, b.d.rules.copper_edge())
                        && !cuts.iter().any(|h| t.touches(*h))
                })
                .collect();
            let sheet = 0.01724 / f64::from(b.d.copper[l - 1]);
            // Ideal bond at via centre to the containing cell, no nearest-tap assignment.
            for (_, v) in b
                .barrels(runs)
                .filter(|(k, v)| *k == net && v.layers().contains(&l))
            {
                let i = m.cell((v.at, l));
                require(active[i - base], "unresolved plane contact, reduce pitch")?;
                let pt = double(m.center(i));
                let a = g.id((v.at, l));
                if let Some(&other) = g.node.get(&pt) {
                    require(a == other, "two plane contacts share a cell, reduce pitch")?;
                } else {
                    g.node.insert(pt, a);
                }
            }
            for i in 0..count {
                if !active[i] {
                    continue;
                }
                for j in [i + 1, i + m.nx] {
                    if j >= count || (j == i + 1 && j % m.nx == 0) || !active[j] {
                        continue;
                    }
                    let (x, y) = (i + base, j + base);
                    g.link(m.center(x), m.center(y), sheet, Kind::Sheet, vec![x, y]);
                }
            }
        }
        g.plane = match sheets.len() {
            0 => None,
            1 => sheets.pop(),
            _ => Some(json!({"sheets":sheets,"nodes_before_pruning":g.mesh_nodes})),
        };
        // Constrain only a single continuous resistor component. Do not fake
        // a bond between physical ports if grid cuts disconnect their taps.
        let size = g.node.len().max(g.mesh_nodes);
        let mut adjacent = vec![vec![]; size];
        for e in &g.branches {
            adjacent[e.a].push(e.z);
            adjacent[e.z].push(e.a);
        }
        let mut remap = vec![usize::MAX; size];
        let mut pending = vec![*g.ports.values().next().ok_or("E_RAIL empty")?];
        while let Some(i) = pending.pop() {
            if remap[i] == usize::MAX {
                remap[i] = g.rhs.len();
                g.rhs.push(0.);
                pending.extend_from_slice(&adjacent[i]);
            }
        }
        for id in g.ports.values_mut() {
            *id = remap[*id];
            require(*id != usize::MAX, "unresolved pad or power island")?;
        }
        g.branches.retain_mut(|e| {
            e.a = remap[e.a];
            e.z = remap[e.z];
            e.a != usize::MAX
        });
        require(!g.branches.is_empty(), "empty rail graph")?;
        g.node.clear();
        Ok(g)
    }
}
fn double((p, l): Point) -> Point {
    (p.plus(p), l)
}

impl Net {
    // A coordinate must lie on the centreline as well as inside the box.
    // A single undirected segment set removes reversed and partial overlaps.
    fn segments(&mut self, r: &Run) -> Res<Set<(Point, Point)>> {
        Ok(self.split_widths(r, 0)?.into_keys().collect())
    }
    // The same copper can be entered more than once as a reversed or
    // overlapping route. A collinear overlap has the wider cross section.
    fn split_widths(&mut self, r: &Run, default: i32) -> Res<Map<(Point, Point), i32>> {
        let mut lines = Vec::with_capacity(r.lines.len());
        for &(a, z, l) in &r.lines {
            let d = z.minus(a);
            require(
                d != Pt(0, 0) && (d.0 == 0 || d.1 == 0 || d.0.abs_diff(0) == d.1.abs_diff(0)),
                "DC rail must be octilinear",
            )?;
            self.id((a, l));
            self.id((z, l));
            let unit = Pt(d.0.signum(), d.1.signum());
            lines.push((a.plus(a), z.plus(z), unit, l));
        }
        let cross = |p: Pt, q: Pt| p.0 * q.1 - p.1 * q.0; // q is a unit direction
        let contains = |p: Pt, a: Pt, z: Pt| inside(p.0, a.0, z.0) && inside(p.1, a.1, z.1);
        for (i, &(x, y, u, l)) in lines.iter().enumerate() {
            for &(a, z, v, k) in &lines[..i] {
                let det = cross(u, v);
                if l != k || det == 0 {
                    continue;
                }
                // Coordinates are doubled, det is +/-1 or +/-2; division is exact.
                let t = cross(a.minus(x), v) / det;
                let p = x.plus(Pt(u.0 * t, u.1 * t));
                if contains(p, x, y) && contains(p, a, z) {
                    self.id2((p, l));
                }
            }
            require(self.node.len() <= 12000, "rail intersection budget")?;
        }
        let mut segments: Map<_, i32> = Map::new();
        for (i, (x, y, u, l)) in lines.into_iter().enumerate() {
            let width = r.width_um.get(&i).copied().unwrap_or(default);
            let mut last = None;
            for &(p, k) in self.node.keys() {
                if k == l && contains(p, x, y) && cross(p.minus(x), u) == 0 {
                    if let Some(start) = last {
                        segments
                            .entry((start, (p, k)))
                            .and_modify(|v| *v = (*v).max(width))
                            .or_insert(width);
                    }
                    last = Some((p, k));
                }
            }
        }
        Ok(segments)
    }
}

fn inside(v: i32, a: i32, b: i32) -> bool {
    (a.min(b)..=a.max(b)).contains(&v)
}

struct Step {
    volts: Map<String, f64>,
    heat: Vec<f64>,
    currents: Vec<f64>,
    reports: Vec<Value>,
    loss: f64,
}
impl Step {
    fn solve(
        &mut self,
        key: &str,
        g: &Net,
        rhs: &[f64],
        temp: &[f64],
        iterations: Option<&mut std::time::Duration>,
    ) -> Res<()> {
        let edges = g.edges(temp)?;
        let (v, stats) = crate::physics::layered_solve_timed(
            rhs.to_vec(),
            vec![0.; rhs.len()],
            &edges,
            Some(0),
            iterations,
        )?;
        let mut residual = rhs.to_vec();
        let mut diss = [0.; 3];
        let mut peak: f64 = 0.;
        for (e, &(a, z, y)) in g.branches.iter().zip(&edges) {
            let amps = (v[a] - v[z]) * y;
            self.currents.push(amps);
            peak = peak.max(amps.abs());
            residual[a] -= amps;
            residual[z] += amps;
            let watts = amps * amps / y;
            diss[e.kind as usize] += watts;
            for &k in &e.cells {
                self.heat[k] += watts / e.cells.len() as f64;
            }
        }
        let power = rhs.iter().zip(&v).map(|(i, u)| i * u).sum::<f64>();
        let err = (power - diss.iter().sum::<f64>()).abs();
        self.loss += power;
        let kcl = residual.into_iter().map(f64::abs).fold(0., f64::max);
        require(kcl < 1e-7 && err < 1e-8, "rail balance")?;
        for (pin, &i) in &g.ports {
            self.volts.insert(pin.clone(), v[i]);
        }
        let mut row = json!({"net":key,"solver":stats,"joule_w":{"trace":diss[0],"via":diss[1],"sheet":diss[2]},
        "peak_branch_a":peak,"kcl_a":kcl,"energy_error_w":err,"branches":g.branches.len()});
        if let Some(a) = &g.plane {
            row["adaptive_plane"] = a.clone();
        }
        self.reports.push(row);
        Ok(())
    }
}
pub(in crate::hdi) fn series_ohm(b: &Board, run: &Run, temp: f64) -> f64 {
    let mut squares = 0.;
    for (i, &(a, z, l)) in run.lines.iter().enumerate() {
        squares +=
            (a.d2(z) as f64).sqrt() / (b.trace_width(run, i) as f64 * b.d.copper[l - 1] as f64);
    }
    for via in &run.vias {
        let wall = std::f64::consts::PI
            * 0.25
            * ((via.tool as f64).powi(2) - (via.finished as f64).powi(2));
        squares += b.depth(via) as f64 / wall;
    }
    0.01724 * (1. + 0.00393 * (temp - 20.)) * squares
}

pub(in crate::hdi) fn run(q: &Value) -> V {
    require(
        q.as_object().is_some_and(|o| {
            o.keys().all(|k| {
                matches!(
                    k.as_str(),
                    "op" | "board"
                        | "routes"
                        | "conditions"
                        | "matrices"
                        | "electric_nets"
                        | "joule_map"
                        | "detail"
                        | "surface"
                        | "foil_sensitivity_um"
                        | "feedback"
                )
            })
        }) && ["detail", "matrices", "joule_map"]
            .iter()
            .all(|&k| q.get(k).is_none_or(Value::is_boolean)),
        "rail audit fields",
    )?;
    let b = Board::compile(parse(&q["board"])?, &library()?)?;
    let runs: Vec<Run> = parse(&q["routes"])?;
    require(b.verify(&runs)?.is_empty(), "PI needs complete board")?;
    if let Some(probe) = q.get("foil_sensitivity_um") {
        let gauges: Vec<i32> = parse(probe)?;
        require(
            b.n() == 2
                && q["conditions"]["heat_model"] == "slices"
                && [
                    "feedback",
                    "surface",
                    "matrices",
                    "electric_nets",
                    "joule_map",
                ]
                .iter()
                .all(|&k| q.get(k).is_none())
                && (1..=3).contains(&gauges.len())
                && gauges.windows(2).all(|p| p[0] < p[1])
                && gauges.iter().all(|&t| t > b.d.copper[0] && t <= 105),
            "two-face foil sensitivity scope",
        )?;
        return foil_sensitivity(b, &runs, q, &gauges);
    }
    audit(&b, &runs, q)
}

// First solve the verified input unchanged. Each hypothetical foil pair
// gets a cold solve and a separate identity. No modeled stack is exported
// or used in the nominal status, geometry checks or material selection.
fn foil_sensitivity(mut b: Board, runs: &[Run], q: &Value, gauges: &[i32]) -> V {
    let mut result = audit(&b, runs, q)?;
    let total = b.d.copper.iter().chain(&b.d.dielectric).sum::<i32>();
    let base = b.key.clone();
    let mut rows = vec![];
    for &t in gauges {
        b.d.copper.fill(t);
        b.d.dielectric[0] = total - 2 * t;
        b.key = hash(&json!(["foil_sensitivity", base, t]).to_string());
        let r = audit(
            &b,
            runs,
            &json!({"op":"rail_audit","conditions":q["conditions"]}),
        )?;
        rows.push(json!({"foil_um":t,"core_um":b.d.dielectric[0],"max_rise_k":r["max_rise_k"],
            "hotspot":r["hotspot"],"copper_w":r["copper_w"],"converged":r["converged"],"balance_w":r["balance_w"]}));
    }
    result["foil_sensitivity"] = json!({"rows":rows,"scope":"Model only. Same copper outlines, bores, wall plating, loads and nominal overall thickness. No stock, etching or fabrication approval.",
        "qualified":false,"measured":false,"manufacturing":"UNKNOWN"});
    Ok(result)
}
pub(in crate::hdi) fn audit(b: &Board, runs: &[Run], q: &Value) -> V {
    audit_with_ports(b, runs, q, None)
}
// One immutable copper revision per scope. No temperatures or solves are shared.
struct Driven {
    graph: std::sync::Arc<Net>,
    rhs: Vec<f64>,
}
struct Operators {
    mesh: (i32, usize),
    nets: Map<String, Driven>,
    // The uniform mesh solves for rise above ambient, so only the model
    // and boundary conductance remain variable in its left-hand side.
    heat: Option<((HeatModel, usize), f64, crate::physics::FixedHeat)>,
}

#[cfg(test)]
pub(in crate::hdi) fn case_auditor<'a>(
    b: &'a Board,
    runs: &'a [Run],
) -> impl FnMut(&Value) -> V + 'a {
    let mut graphs = None;
    move |conditions| {
        let q = json!({"conditions":conditions});
        evaluate(
            &batch::Scope::new(b, runs),
            &q,
            None,
            &mut graphs,
            &mut batch::Timing::default(),
        )
    }
}

pub(in crate::hdi) fn audit_with_ports(
    b: &Board,
    runs: &[Run],
    q: &Value,
    ports: Option<&ports::Profile<'_>>,
) -> V {
    evaluate(
        &batch::Scope::new(b, runs),
        q,
        ports,
        &mut None,
        &mut batch::Timing::default(),
    )
}

fn evaluate(
    scope: &batch::Scope<'_>,
    q: &Value,
    ports: Option<&ports::Profile<'_>>,
    graphs: &mut Option<Operators>,
    timing: &mut batch::Timing,
) -> V {
    use super::sheet::refined::{Plan, build};
    let (b, runs) = scope.design();
    let seed = graphs.take();
    let mut c: Case = parse(&q["conditions"])?;
    require(
        q["conditions"].get("slice_samples").is_none()
            || c.heat_model == HeatModel::Slices
                && matches!(c.slice_samples, Some(8 | 16 | 32 | 64)),
        "slice_samples needs slices and 8, 16, 32 or 64",
    )?;
    let heat_key = (c.heat_model, c.slice_samples.unwrap_or(8));
    require(
        q["conditions"].get("child_pitch_um").is_none()
            || (q["op"] == "rail_audit"
                && c.heat_model == HeatModel::Refined
                && ports.is_none()
                && c.child_pitch_um.is_some()),
        "child_pitch_um requires an integer and refined rail_audit",
    )?;
    let feedback = feedback::prepare(q, &c, ports.is_some())?;
    let export_joule = q["joule_map"] == true;
    require(
        !export_joule
            || (q["op"] == "rail_audit"
                && c.heat_model == HeatModel::Slices
                && feedback.is_none()
                && ports.is_none()),
        "joule_map requires fixed loads with slices",
    )?;
    require(
        !c.wall_anchor || c.face_copper,
        "wall_anchor requires face_copper",
    )?;
    require(
        !c.face_copper
            || (q["op"] == "rail_audit" && c.heat_model == HeatModel::Refined && ports.is_none()),
        "face_copper requires refined rail_audit",
    )?;
    require(
        c.flux_parents == 0
            || (c.flux_parents <= 300_000
                && c.heat_model == HeatModel::Refined
                && ports.is_none()
                && q["op"] == "rail_audit"),
        "flux_parents requires refined rail_audit, max 300000",
    )?;
    require(
        if c.channel_parents > 0 {
            c.channel_parents <= 300_000 && c.wall_anchor && c.flux_parents == 0
        } else {
            !c.rebuild_channels
        },
        "channel_parents 1..300000 requires wall_anchor, excludes flux_parents; rebuild requires a channel budget",
    )?;
    let h = c.pitch_um;
    let max = c.max_iterations.unwrap_or(15);
    let damping = c.damping.unwrap_or(0.8);
    require(
        (100..=1500).contains(&h)
            && b.d.size.0 % h == 0
            && b.d.size.1 % h == 0
            && (1..=40).contains(&max)
            && (0.1..=1.).contains(&damping)
            && (1..=64).contains(&c.loads.len())
            && !c.basis.trim().is_empty()
            && (-50.0..=120.).contains(&c.ambient_c)
            && (0.1..=500.).contains(&c.h_w_m2k)
            && c.max_rise_c > 0.
            && c.max_drop_fraction > 0.
            && c.max_drop_fraction < 1.,
        "PI grid, loads or limits",
    )?;
    let refine = c.plane_refinement.unwrap_or(1);
    require(
        matches!(refine, 1 | 2 | 4 | 5 | 8) && h % refine as i32 == 0 && h / refine as i32 >= 40,
        "plane refinement",
    )?;
    let m = Mesh {
        refine,
        pitch: h,
        nx: (b.d.size.0 / h) as usize,
        ny: (b.d.size.1 / h) as usize,
    };
    let size = m.nx * m.ny * b.n();
    require(size <= 300000 && m.nx > 1 && m.ny > 1, "PI mesh budget")?;
    require(
        c.heat_model != HeatModel::Refined || q.get("surface").is_none(),
        "refined surface statistics require a fine grid observer",
    )?;
    let surface = surface::prepare(b, &m, q)?;
    let (mut reusable, heat) = seed
        .filter(|s| s.mesh == (h, refine))
        .map(|s| (s.nets, s.heat))
        .unwrap_or_default();
    let fixed = heat
        .filter(|(model, htc, _)| *model == heat_key && *htc == c.h_w_m2k)
        .map(|(_, _, op)| op);
    let mut nets = Map::new();
    let mut drivers = Map::new();
    let pins: Map<_, _> = b.pins.iter().map(|p| (p.id.as_str(), p)).collect();
    let mut inject = |key: &String, pad: &str, amps: f64| -> Res<()> {
        if !nets.contains_key(key) {
            require(nets.len() < 16, "PI rail budget")?;
            let graph = if let Some(mut g) = reusable.remove(key) {
                g.rhs.fill(0.);
                g
            } else {
                // Never hold more than the original 16 graphs across both maps.
                reusable.clear();
                scope.drive(key, &m)?
            };
            nets.insert(key.clone(), graph);
        }
        let g = nets.get_mut(key).ok_or("E_RAIL graph")?;
        let node = *g.graph.ports.get(pad).ok_or("E_RAIL injection contact")?;
        g.rhs[node] += amps;
        Ok(())
    };
    for load in &c.loads {
        require(
            (0.0..=10.).contains(&load.amps)
                && load.amps > 0.
                && (0.01..=100.).contains(&load.voltage_v),
            "PI range",
        )?;
        for j in 0..2 {
            let a = &load.source[j];
            let z = &load.sink[j];
            let first = pins.get(a.as_str()).ok_or("E_RAIL source port")?;
            let last = pins.get(z.as_str()).ok_or("E_RAIL sink port")?;
            let key = &first.net;
            require(
                !key.is_empty()
                    && *key == last.net
                    && (*key == b.d.ground) == (j == 1)
                    && first.id != last.id
                    && (j == 1 || first.role == "source"),
                "PI port net or polarity",
            )?;
            if j == 0 {
                require(
                    drivers
                        .insert(key, (&load.source, load.voltage_v))
                        .is_none_or(|v| v == (&load.source, load.voltage_v)),
                    "multiple source references on rail",
                )?;
            }
            let i = if j == 0 { load.amps } else { -load.amps };
            inject(key, a, i)?;
            inject(key, z, -i)?;
        }
    }
    if !c.bias_injections_a.is_empty() {
        require(
            c.bias_injections_a.len() <= 256
                && feedback.is_none()
                && ports.is_none()
                && c.heat_model == HeatModel::Slices,
            "bias injections require fixed slice loads",
        )?;
        let mut balance = Map::new();
        for (pad, &amps) in &c.bias_injections_a {
            let pin = pins.get(pad.as_str()).ok_or("E_RAIL missing bias pad")?;
            let key = &pin.net;
            require(
                amps.abs() <= 10.
                    && !key.is_empty()
                    && key != "-"
                    && !drivers.contains_key(key)
                    && (*key == b.d.ground
                        || b.nets
                            .get(key)
                            .is_some_and(|ids| ids.iter().all(|&i| b.pins[i].role != "source"))),
                "bias injections require signal or ground pads, not a rail",
            )?;
            *balance.entry(key).or_insert(0.) += amps;
        }
        for (net, amps) in balance {
            if amps.abs() > 1e-10 {
                return Err(format!("E_RAIL net={net} unbalanced bias injections"));
            }
        }
        for (pad, &amps) in &c.bias_injections_a {
            inject(&pins[pad.as_str()].net, pad, amps)?;
        }
    }
    drop(drivers);
    drop(reusable);
    timing.mark("net_setup");
    let mut thermal = json!({"heat_model":c.heat_model,"pitch":h,"ambient_c":c.ambient_c,"basis":c.basis,"watts":c.watts,"loads":[],"h_w_m2k":c.h_w_m2k});
    if let Some(n) = c.slice_samples {
        thermal["slice_samples"] = json!(n);
    }
    let mut temperature = vec![c.ambient_c; size];
    let mut previous = vec![];
    let mut steps = vec![];
    let detail = q["detail"] == true;
    let matrices = q["matrices"] == true;
    // Select the output only. All rails still participate in the coupled
    // solution and the thermal grid is never exported through this view.
    let mut selected = Set::new();
    if let Some(names) = q.get("electric_nets") {
        let names = names.as_array().ok_or("E_RAIL electric_nets array")?;
        require(
            q["op"] == "rail_audit"
                && !matrices
                && ports.is_none()
                && (1..=8).contains(&names.len())
                && names.iter().all(|v| {
                    v.as_str()
                        .is_some_and(|n| nets.contains_key(n) && selected.insert(n))
                }),
            "electric_nets requires 1..8 distinct loaded nets without a full matrix request",
        )?;
    }
    let export = |name: &str| selected.is_empty() || selected.contains(name);
    let electrical =
        matrices || !selected.is_empty() || (ports.is_some() && q["electric_matrices"] == true);
    require(!electrical || detail, "conductor export needs detail")?;
    require(
        !matrices || detail && size <= 60000,
        "matrix export needs detail, max 60000 cells",
    )?;
    require(
        !electrical
            || nets
                .iter()
                .filter(|(name, _)| export(name))
                .map(|(_, g)| g.graph.branches.len())
                .sum::<usize>()
                <= 150000,
        "matrix edge budget",
    )?;
    let assemble = |extra: &[usize]| -> Res<_> {
        let (op, map) = build(
            b,
            runs,
            h,
            &c.watts,
            c.h_w_m2k,
            c.ambient_c,
            Plan {
                matrices,
                extra,
                child_pitch_um: c.child_pitch_um,
                face_copper: c.face_copper,
                wall_anchor: c.wall_anchor,
                channel_parents: c.channel_parents,
                channel_detail: detail,
            },
        )?;
        Ok((op, Some(map)))
    };
    let (mut cache, mut contact) = if c.heat_model == HeatModel::Refined {
        assemble(&[])?
    } else {
        let mut cache = fixed;
        super::thermal_step(b, runs, &thermal, Some(&mut cache), Some(&scope.heat))?;
        (cache.ok_or("E_RAIL missing heat matrix")?, None)
    };
    timing.mark("heat_setup");
    let mut before = None::<Value>;
    let mut it = 0;
    loop {
        timing.mark("update");
        it += 1;
        let mut step = Step {
            volts: Map::new(),
            heat: vec![0.; size],
            currents: vec![],
            reports: vec![],
            loss: 0.,
        };
        for (k, g) in &nets {
            step.solve(k, &g.graph, &g.rhs, &temperature, timing.iterations())?;
        }
        timing.mark("electrical");
        let flow = feedback
            .as_ref()
            .map(|f| f.deposit(b, &m, &mut step, &c.loads))
            .transpose()?;
        let mapped = contact.as_ref().map(|g| g.push(&step.heat)).transpose()?;
        timing.mark("feedback");
        let (rise, stats, err) = cache.solve(mapped.as_deref().unwrap_or(&step.heat))?;
        timing.mark("thermal");
        let (hot, peak) = rise
            .iter()
            .enumerate()
            .max_by(|a, b| a.1.total_cmp(b.1))
            .ok_or("E_RAIL empty")?;
        let (pt, l) = contact
            .as_ref()
            .map_or_else(|| m.center(hot), |g| g.point(hot));
        let thermal_node = json!([pt, l, c.ambient_c + peak]);
        let last = (electrical || ports.is_some()).then(|| temperature.clone());
        let dt = if let Some(grid) = &mut contact {
            grid.update(rise, c.ambient_c, damping, &mut temperature)?
        } else {
            let mut change: f64 = 0.;
            for (t, &u) in temperature.iter_mut().zip(rise) {
                let delta = c.ambient_c + u - *t;
                change = change.max(delta.abs());
                *t += damping * delta;
            }
            change
        };
        let di = if it == 1 {
            None
        } else {
            Some(
                step.currents
                    .iter()
                    .zip(&previous)
                    .map(|(x, y): (&f64, &f64)| (x - y).abs())
                    .fold(0., f64::max),
            )
        };
        previous = step.currents;
        timing.mark("update");
        let max_rise = rise.iter().copied().fold(0., f64::max);

        require(err.abs() < 1e-6 && dt.is_finite(), "rail heat balance")?;
        steps.push(json!({"i":it,"change_k":dt,"change_a":di,"copper_w":step.loss,"rise_k":max_rise,"heat_error_w":err,"iterations":stats["iterations"],"warm":stats["warm"]}));
        let mut converged = dt < 0.01 && di.is_some_and(|x| x < 1e-6);
        if let Some(f) = &flow {
            converged &= f.closed();
            if detail {
                steps.last_mut().unwrap()["feedback"] = f.summary();
            }
        }
        let divergent = max_rise + c.ambient_c > 200. || dt > 1000.;
        if it == max || divergent || converged {
            let mut ok = converged && !divergent && max_rise <= c.max_rise_c;
            let mut loads = vec![];
            for d in &c.loads {
                let feed = step.volts[&d.source[0]] - step.volts[&d.sink[0]];
                let ret = step.volts[&d.sink[1]] - step.volts[&d.source[1]];
                let total = feed + ret;
                let margin = d.voltage_v * c.max_drop_fraction - total.abs();
                ok &= margin >= 0.;
                loads.push(json!({"source":d.source,"sink":d.sink,"feed_mv":1000.*feed,"return_mv":1000.*ret,
                    "actual_v":d.voltage_v-total,"drop_margin_mv":margin*1000.}));
            }
            let mut out = json!({"ok":ok,"status":if divergent{"outside_thermal_domain"}else if !converged{"not_converged"}else if ok{"screened"}else{"limit_exceeded"},
                "converged":converged&&!divergent,"qualified":false,"measured":false,"iterations":it,"terminals":loads,
                "level":3,"basis":c.basis,"max_rise_k":max_rise,"thermal_margin_k":c.max_rise_c-max_rise,
                "hotspot":thermal_node,"copper_w":step.loss,"balance_w":err,"pitch_um":h,"board":b.key,
                "scope":"DC centre lines and ideal pad nodes, via walls and cell-centred sheets. Fixed loads and device heat, effective substrate, no contact, junction, dynamic or measurement model."});
            if !c.bias_injections_a.is_empty() {
                out["bias_port_offset_v"] = json!(
                    c.bias_injections_a
                        .keys()
                        .map(|pin| (pin, step.volts[pin]))
                        .collect::<std::collections::BTreeMap<_, _>>()
                );
                out["bias_reference"] = json!(
                    "Separate copper reference per net, for loss accounting. Not absolute signal voltage."
                );
            }
            if export_joule {
                // Only the electrical losses, before land heat. Let an independent
                // reader reconstruct the thermal network from delivered artwork.
                require(
                    step.heat.iter().all(|w| w.is_finite() && *w >= 0.)
                        && (step.heat.iter().sum::<f64>() - step.loss).abs() < 1e-8,
                    "copper heat map balance",
                )?;
                out["joule_map"] = json!({"shape":[b.n(),m.ny,m.nx],"watts":step.heat});
            }
            if let Some(f) = &flow {
                out["feedback"] = f.report();
                out["scope"] = json!(
                    "DC static load lines on verified copper, named heat pads, linear regulators with fixed output voltage. This conditional model excludes regulator dynamics, junctions, external contact losses and measurement."
                );
            }
            if let Some(grid) = &contact {
                out["refined"] = grid.describe(hot, matrices);
            }
            if let Some(probe) = &surface {
                out["surface"] = probe.report(&m, rise, c.ambient_c, converged && !divergent)?;
            }
            if refine > 1 {
                out["plane_refinement"] = json!(refine);
                out["mesh_qualified"] = json!(false);
            }
            if let Some(n) = c.slice_samples {
                out["slice_samples"] = json!(n);
            }
            if c.heat_model != HeatModel::Point {
                out["heat_model"] = json!(c.heat_model);
                out["mesh_qualified"] = json!(false);
            }
            if detail {
                out["port_volts"] = json!(step.volts);
                out["potential_reference"] = json!(
                    "Independent zero at node 0 of each net. Subtract ports only on the same net."
                );
                out["iteration_log"] = json!(steps);
                if let Some(profile) = ports
                    && converged
                    && !divergent
                {
                    out["port_matrix"] =
                        profile.reduce(&nets, last.as_ref().ok_or("E_RAIL no temperature")?)?;
                }
                if let Some(last) = last.filter(|_| electrical) {
                    for (name, row) in nets.keys().zip(&mut step.reports) {
                        if !export(name) {
                            continue;
                        }
                        let g = &nets[name];
                        row["conductance_s"] = json!(g.graph.edges(&last)?);
                        row["nodes"] = json!(g.graph.ports);
                        row["injection_a"] = json!(g.rhs);
                    }
                    if matrices {
                        out["rise_k"] = json!(rise);
                        out["heat_system"] = cache.export();
                    }
                }
                out["conductors"] = json!(step.reports);
                out["thermal"] = stats;
            }
            let channel = c.channel_parents > 0;
            if !channel && c.flux_parents == 0 {
                if ok && ports.is_none() && feedback.is_none() {
                    *graphs = Some(Operators {
                        mesh: (h, refine),
                        nets,
                        heat: (c.heat_model != HeatModel::Refined)
                            .then_some((heat_key, c.h_w_m2k, cache)),
                    });
                }
                return Ok(out);
            }
            let key = if channel {
                "channel_refinement"
            } else {
                "flux_refinement"
            };
            let refined = contact.as_ref().ok_or("E_REFINED no pilot grid")?;
            if channel && !c.rebuild_channels {
                let (_, mut info) = refined
                    .channels
                    .clone()
                    .ok_or("E_REFINED missing channel report")?;
                info["applied"] = json!(false);
                info["mode"] = json!("diagnostic");
                out[key] = info;
                return Ok(out);
            }
            if let Some(mut info) = before.take() {
                let initial = info["baseline"]["max_rise_k"]
                    .as_f64()
                    .ok_or("E_REFINED pilot peak")?;
                info["delta_k"] = json!(max_rise - initial);
                if channel {
                    let (_, post) = refined
                        .channels
                        .clone()
                        .ok_or("E_REFINED missing channel post check")?;
                    info["after"] = post;
                }
                out[key] = info;
                return Ok(out);
            }
            if !converged || divergent {
                out[key] = json!({"applied":false,"requested":c.flux_parents+c.channel_parents,"reason":"pilot did not converge within thermal domain"});
                if channel {
                    out[key]["pilot"] = refined
                        .channels
                        .as_ref()
                        .ok_or("E_REFINED missing diagnostics")?
                        .1
                        .clone();
                }
                return Ok(out);
            }
            let (ids, mut info) = if channel {
                refined
                    .channels
                    .clone()
                    .ok_or("E_REFINED missing channel pilot")?
            } else {
                refined.select(&cache, c.flux_parents, detail)?
            };
            // Keep baseline evidence independently, never borrow its
            // pass state for the new grid or vice versa.
            info["baseline"] = json!({
                "cells":out["refined"]["cells"],"active":out["refined"]["refined_xy_parents"],
                "ok":out["ok"],"status":out["status"],"iterations":it,
                "max_rise_k":max_rise,"thermal_margin_k":out["thermal_margin_k"],
                "hotspot":out["hotspot"],"terminals":out["terminals"],
                "copper_w":step.loss,"balance_w":err,
                "converged":true,"mesh_qualified":false
            });
            info["applied"] = json!(!ids.is_empty());
            if ids.is_empty() {
                info["reason"] = if channel {
                    json!("no eligible single-tile channel or insufficient node budget")
                } else {
                    json!("no eligible heat flux or insufficient node budget")
                };
                out[key] = info;
                out["status"] = json!("refinement_unavailable");
                out["ok"] = json!(false);
                return Ok(out);
            }
            // Retain the electrical topology only. Both matrix and
            // damped temperatures must be rebuilt for the new mesh.
            drop((out, cache, contact));
            before = Some(info);
            (cache, contact) = assemble(&ids)?;
            temperature.fill(c.ambient_c);
            previous.clear();
            steps.clear();
            it = 0;
        } else if let Some(f) = flow {
            f.advance(&mut c.loads, &mut nets)?;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn selected_conductors_only_change_the_export() {
        let part = |id: &str, x: i32, positive: &str, ground: &str| {
            json!({"id":id,"mpn":id,"at":[x,6000],"bind":{"1":"P","2":"G"},
                "package":{"kind":"SMD","body":[1200,3200],"height":900,"court":200,"tolerance":40,
                "source":{"type":"synthetic"},"sites":[["1","P",positive,[0,-1000],"pad"],["2","G",ground,[0,1000],"pad"]],
                "lands":{"pad":{"size":[500,500],"mask":[600,600],"paste":[500,500]}}}})
        };
        let trace =
            |net: &str, y: i32| json!({"net":net,"lines":[[[3000,y],[9000,y],1]],"vias":[]});
        let mut q = json!({"op":"rail_audit","board":{"size":[12000,12000],"line":180,"grid":100,"gap":180,
            "budget":2000,"copper":[35,35],"dielectric":[1530],"through_um":[390,350,740],"min_finished_um":250,
            "process":"ML23","planes":{},"ground":"G","parts":[part("SRC",3000,"source","source"),part("LOAD",9000,"power","ground")]},
            "routes":[trace("P",5000),trace("G",7000)],"detail":true,
            "conditions":{"basis":"test","ambient_c":25,"h_w_m2k":10,"max_rise_c":30,"max_drop_fraction":0.05,"pitch_um":500,
                "watts":{"LOAD.1":0.01},"loads":[{"source":["SRC.1","SRC.2"],"sink":["LOAD.1","LOAD.2"],"amps":0.01,"voltage_v":3.3}]}});
        let mut biased = q.clone();
        biased["conditions"]["heat_model"] = json!("slices");
        for invalid in [
            json!({"LOAD.2":0.001}),
            json!({"SRC.1":0.001,"LOAD.1":-0.001}),
            json!({"SRC.2":0.001,"ghost":-0.001}),
            json!({"SRC.2":11.,"LOAD.2":-11.}),
        ] {
            biased["conditions"]["bias_injections_a"] = invalid;
            assert!(run(&biased).is_err());
        }
        let baseline = run(&q).unwrap();
        assert!(baseline["conductors"][0].get("nodes").is_none());
        q["matrices"] = json!(true);
        let all = run(&q).unwrap();
        q["electric_nets"] = json!(["G"]);
        assert!(run(&q).is_err());
        q["matrices"] = json!(false);
        let view = run(&q).unwrap();
        assert!(view.get("heat_system").is_none());
        assert_eq!(view["conductors"][0]["net"], "G");
        assert_eq!(view["conductors"][0], all["conductors"][0]);
        assert!(view["conductors"][0]["conductance_s"].is_array());
        assert_eq!(view["conductors"][1], baseline["conductors"][1]);
        for k in ["max_rise_k", "port_volts", "terminals", "copper_w"] {
            assert_eq!(view[k], baseline[k]);
        }
        q["detail"] = json!(false);
        assert!(run(&q).is_err());
        q["detail"] = json!(true);
        for invalid in [
            json!("P"),
            json!([]),
            json!(["G", "G"]),
            json!(["P", "X"]),
            json!([1]),
        ] {
            q["electric_nets"] = invalid;
            assert!(run(&q).is_err());
        }
    }
    #[test]
    fn octilinear_half_pitch_and_partial_overlap() {
        let mut g = Net::default();
        let mut r = Run {
            lines: vec![
                (Pt(0, 0), Pt(1001, 1001), 1),
                (Pt(1001, 0), Pt(0, 1001), 1),
                (Pt(500, 500), Pt(100, 100), 1),
                (Pt(200, 801), Pt(0, 1001), 2),
            ],
            ..Default::default()
        };
        // A pad inside a segment bounding box but off its centreline cannot
        // silently become a junction of the diagonal segment.
        g.id((Pt(300, 301), 1));
        let spans = g.segments(&r).unwrap();
        let mid = (Pt(1001, 1001), 1);
        assert_eq!(
            spans.iter().filter(|(a, b)| *a == mid || *b == mid).count(),
            4
        );
        assert!(
            !spans
                .iter()
                .any(|(a, b)| a.0 == Pt(600, 602) || b.0 == Pt(600, 602))
        );
        let total = spans
            .iter()
            .filter(|(a, _)| a.1 == 1)
            .map(|(a, z)| (a.0.d2(z.0) as f64).sqrt() / 2.)
            .sum::<f64>();
        assert!((total - 2002. * 2f64.sqrt()).abs() < 1e-9);
        assert_eq!(spans.iter().filter(|(a, _)| a.1 == 2).count(), 1);
        r.lines.push((Pt(0, 0), Pt(1000, 900), 1));
        assert!(g.segments(&r).is_err());
    }
    #[test]
    fn octilinear_tee_and_layer_separation() {
        let r = Run {
            lines: vec![
                (Pt(0, 0), Pt(2000, 2000), 1),
                (Pt(0, 1000), Pt(2000, 1000), 1),
                (Pt(1100, 1100), Pt(1100, 1500), 1),
                (Pt(1300, 0), Pt(1300, 2000), 2),
                (Pt(500, 1000), Pt(0, 1000), 1),
            ],
            ..Default::default()
        };
        let mut g = Net::default();
        let spans = g.segments(&r).unwrap();
        assert_eq!(spans.len(), 8);
        assert!(!g.node.contains_key(&double((Pt(1300, 1300), 1))));
        assert!(!g.node.contains_key(&double((Pt(1300, 1000), 2))));
    }
    #[test]
    fn collinear_neck_is_not_double_counted() {
        let r = Run {
            lines: vec![(Pt(0, 0), Pt(5000, 0), 1), (Pt(6000, 0), Pt(4000, 0), 1)],
            width_um: Map::from([(1, 400)]),
            ..Default::default()
        };
        let spans = Net::default().split_widths(&r, 1200).unwrap();
        assert_eq!(spans.len(), 3);
        let squares = spans
            .iter()
            .map(|((a, b), &width)| (a.0.d2(b.0) as f64).sqrt() * 0.5 / f64::from(width))
            .sum::<f64>();
        assert!((squares - 5000. / 1200. - 1000. / 400.).abs() < 1e-12);
    }
    #[test]
    fn parallel_strips_and_temperature() {
        let mut g = Net::default();
        for r in [0.1, 0.3] {
            g.link((Pt(0, 0), 1), (Pt(1000, 0), 1), r, Kind::Trace, vec![0]);
        }
        g.rhs = vec![1., -1.];
        for t in [20., 80.] {
            let mut s = Step {
                volts: Map::new(),
                heat: vec![0.],
                currents: vec![],
                reports: vec![],
                loss: 0.,
            };
            s.solve("linear", &g, &g.rhs, &[t], None).unwrap();
            assert!((s.currents[0] - 0.75).abs() < 1e-9);
            assert!((s.heat[0] - 0.075 * (1. + 0.00393 * (t - 20.))).abs() < 1e-9);
            assert!((s.loss - s.heat[0]).abs() < 1e-10);
        }
    }
    #[test]
    fn warm_mesh_matches_cold_and_analytic() {
        let sink = vec![0., 0.5];
        let edges = [(0, 1, 2.)];
        let mut network =
            crate::physics::FixedHeat::new(vec![1., 0.], sink.clone(), &edges).unwrap();
        for watts in [0.25, 0., 1.] {
            let (v, stats, err) = network.solve(&[watts, 0.]).unwrap();
            let (cold, _) =
                crate::physics::layered_solve(vec![1. + watts, 0.], sink.clone(), &edges, None)
                    .unwrap();
            assert!((v[0] - cold[0]).abs() < 1e-9 && (v[0] - 2.5 * (1. + watts)).abs() < 1e-9);
            assert!(err.abs() < 1e-10);
            assert_eq!(stats["warm"], watts != 0.25);
        }
        assert!(network.solve(&[0.]).is_err());
    }
}
