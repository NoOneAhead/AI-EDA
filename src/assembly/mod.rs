//! Headless mechanical projection. Explicit dimensions in micrometres, rigid transforms in degrees.
use crate::{fab, model::Res};
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    path::Path,
    rc::Rc,
    time::Instant,
};
mod check;
mod decision;
pub(crate) use decision::board_change;
mod exchange;
mod geom;
mod index;
mod package;
mod pcb;
mod solid;
use geom::*;
use index::Tree;
use solid::*;
type Map<T> = BTreeMap<String, T>;
type Names = BTreeSet<String>;
fn ensure(ok: bool, msg: &str) -> Res<()> {
    if ok {
        Ok(())
    } else {
        Err(format!("E_3D {msg}"))
    }
}
fn text(v: &Value) -> Res<&str> {
    v.as_str()
        .filter(|s| !s.is_empty())
        .ok_or("E_3D nonempty string".into())
}
fn string(v: &Value) -> &str {
    v.as_str().unwrap_or("")
}
fn num(v: &Value) -> Res<f64> {
    v.as_f64()
        .filter(|t| t.is_finite() && t.abs() <= 1e8)
        .ok_or("E_3D numeric range".into())
}
fn pos(v: &Value) -> Res<f64> {
    let x = num(v)?;
    ensure(x > 0., "positive dimension")?;
    Ok(x)
}
fn number(v: &Value, k: &str, d: f64) -> Res<f64> {
    v.get(k).map(num).unwrap_or(Ok(d))
}
fn arr(v: &Value) -> &[Value] {
    v.as_array().map(Vec::as_slice).unwrap_or_default()
}
fn obj(v: &Value) -> impl Iterator<Item = (&String, &Value)> {
    v.as_object().into_iter().flatten()
}
fn hash(v: &Value) -> String {
    fab::hash(&v.to_string())
}
fn read(p: &Path) -> Res<String> {
    ensure(
        fs::symlink_metadata(p).is_ok_and(|s| s.is_file() && s.len() <= (64 << 20)),
        &format!("missing or invalid file {}", p.display()),
    )?;
    fs::read_to_string(p).map_err(|e| format!("E_IO {e}"))
}
fn parse(v: &str) -> Res<Value> {
    serde_json::from_str(v).map_err(|e| format!("E_3D JSON {e}"))
}
fn page(rows: impl Iterator<Item = Value>, q: &Value) -> Value {
    let off = q["offset"].as_u64().unwrap_or(0) as usize;
    let n = q["limit"].as_u64().unwrap_or(10).min(20000) as usize;
    let mut items = vec![];
    let mut total = 0;
    for x in rows {
        if total >= off && items.len() < n {
            items.push(x)
        }
        total += 1
    }
    json!({"total":total,"offset":off,"items":items})
}
#[derive(Clone)]
pub struct Node {
    id: String,
    frame: Frame,
    shape: Rc<Solid>,
    bounds: Bounds,
    tol: f64,
    meta: Rc<Value>,
}
impl Node {
    fn kind(&self) -> &str {
        self.meta["role"].as_str().unwrap_or("part")
    }
    fn owner(&self) -> &str {
        self.meta["owner"].as_str().unwrap_or(&self.id)
    }
    fn passive(&self) -> bool {
        self.meta["passive"] == true
    }
    fn uncertain(&self) -> bool {
        matches!(string(&self.meta["quality"]), "estimate" | "unknown")
    }
    fn envelope(&self) -> bool {
        self.meta["envelope"] == true
    }
    fn data(&self, full: bool) -> Value {
        let mut v = json!({"id":self.id,"frame":self.frame.data(),"bounds":self.bounds.data(),"tolerance":self.tol,"meta":*self.meta});
        if full {
            v["shape"] = self.shape.def.clone()
        }
        v
    }
    fn matches(&self, s: &str) -> bool {
        self.id == s || self.owner() == s || self.meta["ref"] == s || self.meta["net"] == s
    }
    fn same(&self, b: &Self) -> bool {
        self.frame == b.frame
            && self.tol == b.tol
            && self.meta == b.meta
            && (Rc::ptr_eq(&self.shape, &b.shape) || self.shape.def == b.shape.def)
    }
    fn shifted(&self, delta: V) -> Self {
        let mut b = self.clone();
        b.frame.p = b.frame.p + delta;
        b.bounds = b.bounds.shift(delta);
        b
    }
    fn gap(&self, b: &Self, sweep: V) -> Gap {
        let mut best = Gap {
            distance: f64::INFINITY,
            overlap: false,
            a: O,
            b: O,
            error: 0.,
            depth: 0.,
        };
        for x in &self.shape.cells {
            let a = Convex {
                part: x,
                frame: self.frame,
                sweep,
            };
            let bound = a.bounds();
            if !bound.grow(best.distance + EPS).hits(b.bounds) {
                continue;
            }
            for y in &b.shape.cells {
                let d = Convex::new(y, b.frame);
                if !bound.grow(best.distance + EPS).hits(d.bounds()) {
                    continue;
                }
                let g = gap(a, d);
                if g.overlap {
                    return g;
                }
                if g.distance < best.distance {
                    best = g
                }
            }
        }
        best
    }
}
#[derive(Default)]
pub struct Scene {
    nodes: Vec<Node>,
    ids: Map<usize>,
    shapes: Map<Rc<Solid>>,
    tree: Tree,
    design: Value,
    source: Value,
    board: Value,
    frames: Map<Frame>,
    motions: Value,
    pairs: BTreeMap<(String, String), Value>,
    reused: usize,
    compared: usize,
    revision: String,
    stats: Value,
}
impl Scene {
    fn shape(&mut self, def: &Value) -> Res<Rc<Solid>> {
        let k = def.to_string();
        if let Some(s) = self.shapes.get(&k) {
            return Ok(s.clone());
        }
        let s = Rc::new(Solid::build(def)?);
        self.shapes.insert(k, s.clone());
        Ok(s)
    }
    fn add(&mut self, id: String, f: Frame, def: &Value, meta: Value, tol: f64) -> Res<()> {
        ensure(
            !id.is_empty()
                && id.len() <= 200
                && tol >= 0.
                && self.nodes.len() < 60000
                && !self.frames.contains_key(&id),
            "id, tolerance or instance budget",
        )?;
        let shape = self.shape(def)?;
        let bounds = shape.bounds(f);
        self.ids.insert(id.clone(), self.nodes.len());
        self.frames.insert(id.clone(), f);
        self.nodes.push(Node {
            id,
            frame: f,
            shape,
            bounds,
            tol,
            meta: Rc::new(meta),
        });
        Ok(())
    }
    fn get(&self, id: &str) -> Res<&Node> {
        self.ids
            .get(id)
            .map(|i| &self.nodes[*i])
            .ok_or_else(|| format!("E_3D unknown object {id}"))
    }
    fn instantiate(&mut self, design: &Value, id: &str, stack: &mut Names) -> Res<()> {
        if self.frames.contains_key(id) {
            return Ok(());
        }
        let v = &design["objects"][id];
        ensure(
            v.is_object() && stack.len() < 64 && stack.insert(id.into()),
            "missing parent or cycle",
        )?;
        let parent = if let Some(p) = v.get("parent") {
            let k = text(p)?;
            self.instantiate(design, k, stack)?;
            self.frames[k]
        } else {
            Frame::default()
        };
        let f = parent.then(Frame::read(v)?);
        ensure(v.get("unit").is_none_or(|u| u == "um"), "unit must be um")?;
        let def = if let Some(k) = v.get("model") {
            ensure(
                v.get("shape").is_none(),
                "ambiguous shape on model instance",
            )?;
            &design["models"][text(k)?]
        } else {
            &v["shape"]
        };
        if v["role"] == "frame" {
            self.frames.insert(id.into(), f);
        } else {
            let mut meta = v.clone();
            for a in ["at", "rotation", "mirror", "shape", "tolerance"] {
                meta.as_object_mut().unwrap().remove(a);
            }
            self.add(id.to_owned(), f, def, meta, number(v, "tolerance", 0.)?)?;
        }
        stack.remove(id);
        Ok(())
    }
    fn build(design: &Value, old: Option<&Self>) -> Res<Self> {
        let start = Instant::now();
        ensure(
            design.is_object() && design.get("unit").is_none_or(|u| u == "um"),
            "design unit must be um",
        )?;
        for k in ["objects", "motions", "models", "relations", "constraints"] {
            ensure(
                design.get(k).is_none_or(Value::is_object),
                &format!("{k} must be a map"),
            )?
        }
        for k in ["sequence", "frozen"] {
            ensure(
                design.get(k).is_none_or(Value::is_array),
                "expected sequence or frozen list",
            )?;
        }
        let mut s = Self {
            motions: design.get("motions").cloned().unwrap_or(json!({})),
            ..Default::default()
        };
        if let Some(prev) = old {
            s.shapes = prev.shapes.clone()
        }
        if let Some(desc) = design.get("board") {
            pcb::project(&mut s, design, desc)?;
        }
        ensure(
            obj(&design["objects"]).all(|(id, _)| !s.frames.contains_key(id)),
            "cannot replace generated object",
        )?;
        for (id, _) in obj(&design["objects"]) {
            s.instantiate(design, id, &mut Names::new())?;
        }
        for entry in arr(&design["frozen"]) {
            let name = text(entry)?;
            ensure(
                s.frames.contains_key(name) || s.nodes.iter().any(|n| n.matches(name)),
                "unknown frozen object",
            )?;
        }
        ensure(!s.nodes.is_empty(), "empty assembly")?;
        s.revision = hash(&json!([design, s.source]));
        s.design = design.clone();
        s.stats = json!({"build_us":start.elapsed().as_micros()});
        let index = Instant::now();
        s.tree = Tree::build(&s.nodes);
        s.stats["index_us"] = json!(index.elapsed().as_micros());
        Ok(s)
    }
}
#[derive(Default)]
pub struct Session {
    current: Option<Scene>,
}
impl Session {
    pub fn run(&mut self, q: &Value) -> Res<Value> {
        let op = q["op"].as_str().unwrap_or("summary");
        if op == "step" {
            return Ok(
                json!({"status":"unsupported","reason":"no verified B-rep exchange subset"}),
            );
        }
        if op == "package" {
            return package::generate(&q["model"]);
        }
        if op == "transform" {
            let mut f = Frame::default();
            for t in arr(&q["frames"]) {
                f = f.then(Frame::read(t)?);
            }
            let p = V::parse(&q["point"])?;
            return Ok(
                json!({"frame":f.data(),"point":f.point(p).a(),"inverse":f.local(p).a(),"roundtrip":f.local(f.point(p)).a()}),
            );
        }
        if op == "convert" {
            let factor = |key: &Value| match string(key) {
                "um" => Ok(1.),
                "mm" => Ok(1000.),
                "m" => Ok(1e6),
                "inch" => Ok(25400.),
                "mil" => Ok(25.4),
                _ => Err("E_3D unit"),
            };
            return Ok(json!({"value":num(&q["value"])?*factor(&q["from"])?/factor(&q["to"])?}));
        }
        if matches!(
            op,
            "merge" | "eco" | "diff" | "repair" | "pcb_eco" | "compare"
        ) {
            return decision::run(q);
        }
        if op == "update" {
            let old = self.current.as_ref().ok_or("E_3D open a scene")?;
            ensure(q["revision"] == old.revision, "stale revision")?;
            let mut candidate = old.updated(q)?;
            let reply = candidate.check(q)?;
            if q["commit"] == true && reply["status"] == "pass" {
                self.current = Some(candidate);
            }
            return Ok(reply);
        }
        let mut own = None;
        if let Some(desc) = q.get("design") {
            let v = if let Some(p) = desc.as_str() {
                parse(&read(Path::new(p))?)?
            } else {
                desc.clone()
            };
            own = Some(Scene::build(&v, None)?)
        }
        if op == "open" {
            let mut s = own.take().ok_or("E_3D missing design")?;
            let result = s.check(q)?;
            self.current = Some(s);
            return Ok(result);
        }
        let s = own
            .as_mut()
            .or(self.current.as_mut())
            .ok_or("E_3D specify a design")?;
        if let Some(r) = q.get("revision") {
            ensure(*r == s.revision, "stale scene")?
        }
        match op {
            "export" => exchange::write(s, q),
            "check" => s.check(q),
            _ => s.query(op, q),
        }
    }
}
