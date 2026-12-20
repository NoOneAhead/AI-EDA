//! CPU-only physical analyses on verified board snapshots or standard specimens.
use crate::{engine::Snapshot, fab::hash, model::*};
use grid::{Grid, Link};
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};
use std::f64::consts::PI;
mod annotate;
pub(crate) mod copper;
mod dynamic;
mod emc;
mod energy;
mod fem;
mod grid;
pub(crate) mod rc_feedback;
pub(crate) fn layered_solve(
    rhs: Vec<f64>,
    shunt: Vec<f64>,
    edges: &[(usize, usize, f64)],
    ground: Option<usize>,
) -> Res<(Vec<f64>, Value)> {
    layered_solve_timed(rhs, shunt, edges, ground, None)
}
pub(crate) fn layered_solve_timed(
    rhs: Vec<f64>,
    shunt: Vec<f64>,
    edges: &[(usize, usize, f64)],
    ground: Option<usize>,
    iterations: Option<&mut std::time::Duration>,
) -> Res<(Vec<f64>, Value)> {
    let mut grid = Grid::new(rhs.len());
    grid.rhs = rhs;
    grid.shunt = shunt;
    for &(x, y, g) in edges {
        grid.edge(x, y, g)
    }
    if let Some(i) = ground {
        grid.fix(i, 0.)?
    }
    let s = grid.solve_timed(None, 1e-10, 4000, iterations)?;
    let stats = s.stats();
    Ok((s.x, stats))
}

/// Many unit-current excitations on the same grounded copper network.
pub(crate) struct RailOperator {
    grid: Grid,
    fixed: grid::Cached,
}
impl RailOperator {
    pub(crate) fn new(n: usize, edges: &[(usize, usize, f64)]) -> Res<Self> {
        let mut grid = Grid::new(n);
        for &(a, z, y) in edges {
            grid.edge(a, z, y);
        }
        grid.fix(0, 0.)?;
        let fixed = grid.cache()?;
        Ok(Self { grid, fixed })
    }
    pub(crate) fn response(&mut self, a: usize, z: usize) -> Res<(Vec<f64>, usize)> {
        if a == z || a >= self.grid.rhs.len() || z >= self.grid.rhs.len() {
            return Err("E_PORT invalid excitation".into());
        }
        self.grid.rhs.fill(0.);
        self.grid.rhs[a] = 1.;
        self.grid.rhs[z] = -1.;
        let field = self.grid.cached(&self.fixed, None, 1e-10, 4000)?;
        Ok((field.x, field.iter))
    }
}

pub(crate) use grid::separator::HeatPool;
enum HeatOperator {
    Iterative(Box<grid::Cached>),
    Sheet(std::sync::Arc<grid::separator::Sheet>),
}

/// Immutable conductances and boundary conditions for one board and mesh.
/// Only the RHS changes during fixed-power electrothermal iterations.
pub(crate) struct FixedHeat {
    grid: Grid,
    operator: HeatOperator,
    device: Vec<f64>,
    warm: Option<Vec<f64>>,
}
impl FixedHeat {
    pub(crate) fn new(
        device: Vec<f64>,
        sink: Vec<f64>,
        edges: &[(usize, usize, f64)],
    ) -> Res<Self> {
        Self::assemble(device, sink, edges, None)
    }
    pub(crate) fn assemble(
        device: Vec<f64>,
        sink: Vec<f64>,
        edges: &[(usize, usize, f64)],
        sheet: Option<(&HeatPool, usize, usize)>,
    ) -> Res<Self> {
        if device.len() != sink.len() {
            return Err("E_THERMAL dimension".into());
        }
        let mut grid = Grid::new(sink.len());
        grid.shunt = sink;
        for &(a, z, g) in edges {
            grid.edge(a, z, g);
        }
        let direct = match sheet {
            Some((pool, nx, ny)) => pool.get(&grid, nx, ny)?,
            None => None,
        };
        let operator = match direct {
            Some(op) => HeatOperator::Sheet(op),
            None => HeatOperator::Iterative(Box::new(grid.cache()?)),
        };
        Ok(Self {
            grid,
            operator,
            device,
            warm: None,
        })
    }
    /// Keep only the fixed operator. A different device load always starts cold.
    pub(crate) fn reset_load(&mut self, device: Vec<f64>) -> Res<()> {
        if device.len() != self.device.len() {
            return Err("E_THERMAL dimension".into());
        }
        self.device = device;
        self.warm = None;
        self.grid.rhs.fill(0.0);
        Ok(())
    }
    pub(crate) fn solve(&mut self, heat: &[f64]) -> Res<(&[f64], Value, f64)> {
        if heat.len() != self.device.len() {
            return Err("E_THERMAL dimension".into());
        }
        for ((p, &u), &v) in self.grid.rhs.iter_mut().zip(&self.device).zip(heat) {
            *p = u + v
        }
        let warm = self.warm.as_deref();
        let field = match &self.operator {
            HeatOperator::Iterative(op) => self.grid.cached(op, warm, 1e-10, 4000)?,
            HeatOperator::Sheet(op) => op.solve(&self.grid, warm, 1e-10)?,
        };
        let mut stats = field.stats();
        if matches!(self.operator, HeatOperator::Sheet(_)) {
            stats["method"] = json!("nested_dissection_cholesky");
        }
        stats["warm"] = json!(self.warm.is_some());
        let balance = self.grid.rhs.iter().sum::<f64>()
            - self
                .grid
                .shunt
                .iter()
                .zip(&field.x)
                .map(|(s, t)| s * t)
                .sum::<f64>();
        Ok((self.warm.insert(field.x), stats, balance))
    }
    /// Signed transport on each link of the last solve. This is the
    /// undamped field corresponding to the reported hotspot and residual.
    pub(crate) fn link_power(&self) -> Res<impl Iterator<Item = (usize, usize, f64)> + '_> {
        let t = self.warm.as_ref().ok_or("E_THERMAL flux before solve")?;
        Ok(self
            .grid
            .edges
            .iter()
            .map(move |edge| (edge.a, edge.b, edge.g * (t[edge.a] - t[edge.b]))))
    }
    pub(crate) fn export(&self) -> Value {
        self.grid.export()
    }
}
mod heat;
mod ibis;
mod interconnect;
mod ir;
mod line;
mod mesh;
mod multigrid;
mod optimize;
mod ports;
mod power;
mod reduce;
mod returns;
mod rf;
mod section;
mod signal;
mod specimen;
mod stack_search;
mod supply;
mod thermal;
#[derive(Default)]
pub struct Cache {
    power: power::Store,
    lines: line::Lines,
    coupled: fem::Coupler,
}
type V = Res<Value>;
fn invalid(k: &str) -> String {
    format!("E_QUERY invalid or missing {k}")
}
fn string<'a>(q: &'a Value, k: &str) -> Res<&'a str> {
    q[k].as_str()
        .filter(|s| !s.is_empty())
        .ok_or_else(|| invalid(k))
}
fn num(q: &Value, k: &str) -> Res<f64> {
    q[k].as_f64()
        .filter(|v| v.is_finite() && v.abs() <= 1e30)
        .ok_or_else(|| invalid(k))
}
fn real(q: &Value, k: &str, d: f64) -> Res<f64> {
    if q.get(k).is_some() { num(q, k) } else { Ok(d) }
}
fn positive(x: f64, k: &str) -> Res<f64> {
    if x > 0. && x.is_finite() {
        Ok(x)
    } else {
        Err(invalid(k))
    }
}
fn pos(q: &Value, k: &str) -> Res<f64> {
    positive(num(q, k)?, k)
}
fn count(q: &Value, k: &str, d: usize, max: usize) -> Res<usize> {
    if q.get(k).is_none() {
        return Ok(d);
    }
    q[k].as_u64()
        .filter(|&v| v > 0 && v <= max as u64)
        .map(|v| v as usize)
        .ok_or_else(|| invalid(k))
}
fn list<'a>(q: &'a Value, k: &str, max: usize) -> Res<&'a Vec<Value>> {
    q[k].as_array()
        .filter(|v| !v.is_empty() && v.len() <= max)
        .ok_or_else(|| invalid(k))
}
fn point(p: Pt) -> [i32; 2] {
    [p.0, p.1]
}
fn region(q: &Value, b: &Board) -> Res<impl Fn(Pt, usize) -> bool> {
    let mut box_um = [0, 0, b.size.0, b.size.1];
    if let Some(v) = q.get("region_um") {
        for (i, t) in box_um.iter_mut().enumerate() {
            *t = v[i]
                .as_u64()
                .filter(|&a| a <= 1_000_000)
                .ok_or("E_QUERY region_um")? as i32
        }
        if box_um[0] >= box_um[2]
            || box_um[1] >= box_um[3]
            || box_um[2] > b.size.0
            || box_um[3] > b.size.1
        {
            return Err(invalid("region_um bounds"));
        }
    }
    let layer = count(q, "layer", 0, b.stack.count())?;
    Ok(move |p: Pt, k: usize| {
        (layer == 0 || k == layer)
            && p.0 >= box_um[0]
            && p.0 <= box_um[2]
            && p.1 >= box_um[1]
            && p.1 <= box_um[3]
    })
}
fn check(q: &Value, r: &mut Value) -> Res<()> {
    if let Some(targets) = q.get("limits") {
        let mut checks = json!({});
        let mut outcome = "pass";
        for (key, t) in targets
            .as_object()
            .filter(|o| !o.is_empty())
            .ok_or("E_QUERY limits")?
        {
            let lo = t.get("min").map(|_| num(t, "min")).transpose()?;
            let hi = t.get("max").map(|_| num(t, "max")).transpose()?;
            if lo.is_none() && hi.is_none() || lo.zip(hi).is_some_and(|(a, b)| a > b) {
                return Err(invalid(key));
            }
            if let Some(v) = r["metrics"][key].as_f64() {
                let m = lo
                    .map_or(f64::INFINITY, |a| v - a)
                    .min(hi.map_or(f64::INFINITY, |b| b - v));
                if m < 0. {
                    outcome = "fail"
                }
                checks[key] = json!({"margin":m,"status":if m<0.{"fail"}else{"pass"},"target":t});
            } else {
                checks[key] = json!({"status":"unknown","target":t});
                if outcome != "fail" {
                    outcome = "unknown"
                }
            }
        }
        r["checks"] = checks;
        r["constraints"] = json!(outcome);
        if outcome != "pass" && r["status"] != "unconverged" && r["status"] != "fail" {
            r["status"] = json!(outcome)
        }
    }
    Ok(())
}
impl Cache {
    pub fn request(&mut self, s: Option<&Snapshot>, q: &Value) -> V {
        crate::job::spend("physics")?;
        let start = std::time::Instant::now();
        let op = string(q, "op")?;
        if op == "batch" {
            let mut rows = vec![];
            for item in list(q, "cases", 32)? {
                if matches!(item["op"].as_str(), Some("batch" | "physical_optimize")) {
                    return Err(invalid("nested batch or optimization"));
                }
                rows.push(self.request(s, item)?);
            }
            return Ok(
                json!({"op":op,"status":if rows.iter().all(|v|matches!(v["status"].as_str(),Some("pass"|"computed"))){"computed"}else{"review"},"cases":rows,"compute_us":start.elapsed().as_micros()}),
            );
        }
        if let Some(net) = q.get("net")
            && let Some(s) = s
            && !s
                .d
                .board
                .nets
                .contains_key(net.as_str().ok_or("E_QUERY net")?)
        {
            return Err(invalid("unknown physical net"));
        }
        let m = ir::Material::load(q)?;
        let mut r = match op {
            "loss" | "curve" | "stress" | "tree" | "converter" => energy::run(q)?,
            "heat" => heat::run(q)?,
            "zth" => heat::impedance(q)?,
            "bode" => energy::bode(q)?,
            "supply" => supply::run(q)?,
            "touchstone" | "sparam" => rf::run(q)?,
            "section_matrix" => section::run(q)?,
            "multiport" | "decouple" => ports::run(q)?,
            "ibis" => ibis::run(q)?,
            "materials" => m.report(q)?,
            "impedance" => self.lines.query(s.map(|s| &s.d), q)?,
            "sheet" | "plate" | "barrel" | "bars" | "network" => specimen::run(q, &m)?,
            _ => {
                let snap = s.ok_or("E_MISSING load a board first")?;
                match op {
                    "electrothermal" => self.coupled.run(snap, q, &m)?,
                    "profile" => energy::profile(&snap.d, q)?,
                    "fem" | "converge" => fem::run(&snap.d, q, &m)?,
                    "thermal" | "coupled" => thermal::run(&snap.d, q, &m)?,
                    "pair" => signal::pair(&snap.d, q, &m, &mut self.lines)?,
                    "signal" | "extract" => signal::run(&snap.d, q, &m, &mut self.lines)?,
                    "coupling" => signal::adjacent(&snap.d, q, &mut self.lines)?,
                    "path" => interconnect::run(&snap.d, q, &m, &mut self.lines)?,
                    "emc" => emc::run(&snap.d, q, &m)?,
                    "stackup" => stack_search::run(&snap.d, q, &mut self.lines)?,
                    "return_path" => returns::run(&snap.d, q)?,
                    "pdn" => dynamic::pdn(&snap.d, q, &m)?,
                    "annotate" => annotate::run(snap, q, &m, &mut self.lines)?,
                    "physical_check" | "physical_optimize" => optimize::run(snap, q)?,
                    "reduce" => reduce::run(&snap.d, q, &m)?,
                    "power" => self.power.verified(&snap.d, q, &m)?,
                    "ir" => ir::describe(&snap.d, q, &m)?,
                    _ => return Err(format!("E_UNSUPPORTED physical op {op}")),
                }
            }
        };
        if let Some(l) = q.get("level")
            && *l != r["level"]
        {
            return Err("E_UNSUPPORTED physical fidelity level".into());
        }
        check(q, &mut r)?;
        if r.get("status").is_none() {
            r["status"] = json!("computed")
        }
        r["op"] = json!(op);
        r["model_error_bound"] = Value::Null;
        if r["constraints"] == "fail" || r["status"] == "fail" {
            r["action"] = json!(match op {
                "power" | "coupled" =>
                    "inspect port drops and limiting copper faces, refine pitch, test more copper",
                "impedance" => "scan manufacturable widths and gaps with process corners",
                "thermal" => "check heat assumptions, compare copper area and convection",
                "pdn" => "inspect resonance peaks, compare decouplers and parasitics",
                "signal" | "pair" => "compare edge and matched series termination trials",
                _ => "inspect failed constraints before accepting any candidate",
            })
        }
        r["trace"] = json!({"engine":env!("CARGO_PKG_VERSION"),"conditions":hash(&q.to_string()),"materials":m.digest,"design":s.map(|s|hash(&s.code)),"copper":s.map(|s|hash(&crate::fab::routes(&s.d)))});
        if q["detail"] == true {
            r["request"] = q.clone();
            if matches!(op, "ibis" | "touchstone") {
                r["request"]["text"] = json!({"digest":hash(string(q,"text")?)})
            }
        }
        r["compute_us"] = json!(start.elapsed().as_micros());
        Ok(r)
    }
}
pub fn cli(s: Option<&Snapshot>, arg: &str) -> V {
    let input;
    let arg = if arg == "-" {
        use std::io::Read;
        let mut s = String::new();
        std::io::stdin()
            .take(8_388_609)
            .read_to_string(&mut s)
            .map_err(|_| invalid("stdin"))?;
        if s.len() > 8_388_608 {
            return Err(invalid("input exceeds 8 MiB"));
        }
        input = s;
        &input
    } else {
        arg
    };
    let q = serde_json::from_str(arg).map_err(|e| format!("E_QUERY {e}"))?;
    Ok(Cache::default()
        .request(s, &q)
        .unwrap_or_else(|e| crate::electric::error(&e)))
}

#[cfg(test)]
mod tests;
