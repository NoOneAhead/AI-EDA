//! Physical layer numbers are one based. Only the geometry iterator uses
//! ALL for a plated through barrel, never for a trace.
use crate::{
    lang::{dimension, ident},
    model::*,
};
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};

pub type Layer = usize;
impl ViaStack {
    pub fn layers(&self) -> std::ops::RangeInclusive<Layer> {
        self.first..=self.last
    }
}
impl Board {
    pub fn through(&self) -> ViaStack {
        ViaStack {
            first: 1,
            last: self.stack.count(),
            diameter: self.rules.via,
            drill: self.rules.drill,
        }
    }
}
pub const ALL: Layer = 0;
pub fn overlaps(a: Layer, b: Layer) -> bool {
    a == ALL || b == ALL || a == b
}
pub fn number(x: &str) -> Res<Layer> {
    x.strip_prefix('L')
        .unwrap_or(x)
        .parse::<usize>()
        .ok()
        .filter(|&l| l > 0)
        .ok_or_else(|| format!("E_LAYER {x}"))
}
#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub struct Copper {
    pub plane: Option<String>,
    pub ground: bool,
    pub thickness: i32,
    pub width: i32,
    pub gap: i32,
    pub direction: i8,
    pub cost: u32,
    pub reference: Option<Layer>,
}
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Dielectric {
    pub thickness: i32,
    pub er_milli: u32,
}
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct ViaStack {
    pub first: Layer,
    pub last: Layer,
    pub drill: i32,
    pub diameter: i32,
}
#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub struct Policy {
    pub layers: Vec<Layer>,
    pub max_vias: Option<usize>,
    pub priority: u32,
    pub reference: Option<Layer>,
    pub return_um: Option<i32>,
    pub sync: bool,
}
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Zone {
    pub net: String,
    pub layer: Layer,
    pub priority: u32,
    pub neck: i32,
    pub thermal: bool,
    pub points: Vec<Pt>,
}
impl Zone {
    fn plane(n: &str, l: Layer) -> Self {
        Self {
            net: n.into(),
            layer: l,
            priority: 0,
            neck: 200,
            thermal: false,
            points: vec![],
        }
    }
}
#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub struct Stack {
    pub copper: Vec<Copper>,
    pub dielectrics: Vec<Dielectric>,
    pub signals: Vec<Layer>,
    pub zones: Vec<Zone>,
    pub exclusions: Vec<(Layer, Shape)>,
    pub paths: BTreeMap<String, Policy>,
    pub stitches: Vec<(String, i32)>,
    pub via: Option<ViaStack>,
}
fn positive(v: &str) -> Res<u32> {
    v.parse()
        .ok()
        .filter(|&n| n > 0 && n <= 1_000_000)
        .ok_or("E_STACK expected positive integer".into())
}
fn kv(field: &str) -> Res<(&str, &str)> {
    field
        .split_once('=')
        .ok_or_else(|| format!("E_STACK expected key=value {field}"))
}
impl Stack {
    pub fn new(n: usize) -> Res<Self> {
        // Budget for the descriptions, distinct from the search-space budget.
        if n < 2 || !n.is_multiple_of(2) || n > 1_048_576 / std::mem::size_of::<Copper>() {
            return Err("E_LAYERS expected even count >=2 within stack memory budget".into());
        }
        let total = (1600 - 35 * n as i32).max(100 * (n as i32 - 1));
        Ok(Self {
            copper: vec![
                Copper {
                    thickness: 35,
                    ..Default::default()
                };
                n
            ],
            dielectrics: (0..n - 1)
                .map(|i| Dielectric {
                    thickness: total / (n as i32 - 1)
                        + i32::from((i as i32) < total % (n as i32 - 1)),
                    er_milli: 4200,
                })
                .collect(),
            ..Default::default()
        })
    }
    pub fn count(&self) -> usize {
        self.copper.len()
    }
    pub fn height(&self) -> i32 {
        self.copper.iter().map(|c| c.thickness).sum::<i32>()
            + self.dielectrics.iter().map(|d| d.thickness).sum::<i32>()
    }
    pub fn distance(&self, l: usize, k: usize) -> i32 {
        let (a, z) = (l.min(k) - 1, l.max(k) - 1);
        if a == z {
            return 0;
        }
        self.dielectrics[a..z]
            .iter()
            .map(|d| d.thickness)
            .sum::<i32>()
            + self.copper[a + 1..z]
                .iter()
                .map(|c| c.thickness)
                .sum::<i32>()
            + (self.copper[a].thickness + self.copper[z].thickness) / 2
    }
    pub fn parse(&mut self, stmt: &str, seen: &mut BTreeSet<(String, usize)>) -> Res<bool> {
        let f = stmt.split_whitespace().collect::<Vec<_>>();
        let layer = |s: &str| {
            number(s).and_then(|n| {
                if n <= self.count() {
                    Ok(n)
                } else {
                    Err(format!("E_LAYER {s} out of range"))
                }
            })
        };
        let fields = |opts: &[&str]| -> Res<()> {
            let mut found = BTreeSet::new();
            for t in opts {
                if !found.insert(kv(t)?.0) {
                    return Err("E_STACK repeated option".into());
                }
            }
            Ok(())
        };
        match f.as_slice() {
            ["layer", s, role, options @ ..] => {
                let l = layer(s)?;
                if !seen.insert(("layer".into(), l)) {
                    return Err("E_LAYER duplicate".into());
                }
                let mut c = self.copper[l - 1].clone();
                c.ground = *role == "ground";
                fields(options)?;
                for v in options {
                    let (k, x) = kv(v)?;
                    match k {
                        "net" => c.plane = Some(ident(x)?),
                        "copper" => c.thickness = dimension(x)?,
                        "width" => c.width = dimension(x)?,
                        "gap" => c.gap = dimension(x)?,
                        "ref" => c.reference = Some(layer(x)?),
                        "cost" => c.cost = positive(x)?,
                        "dir" => {
                            c.direction = match x {
                                "x" => 1,
                                "y" => -1,
                                "any" => 0,
                                _ => return Err("E_STACK dir=x|y|any".into()),
                            }
                        }
                        _ => return Err(format!("E_LAYER unknown {k}")),
                    }
                }
                if !matches!(*role, "ground" | "power" | "signal")
                    || (*role == "signal") == c.plane.is_some()
                    || !(1..=1000).contains(&c.thickness)
                    || c.width % 2 != 0
                    || c.width > 2000
                    || c.gap > 10000
                {
                    return Err("E_STACK invalid layer role, net or dimensions".into());
                }
                self.copper[l - 1] = c;
            }
            ["dielectric", s, opts @ ..] => {
                let l = layer(s)?;
                if !seen.insert(("dielectric".into(), l)) {
                    return Err("E_STACK duplicate dielectric".into());
                }
                let d = self
                    .dielectrics
                    .get_mut(l - 1)
                    .ok_or("E_STACK dielectric below bottom")?;
                fields(opts)?;
                for opt in opts {
                    let (k, x) = kv(opt)?;
                    match k {
                        "thickness" => d.thickness = dimension(x)?,
                        "er" => {
                            let v = x
                                .parse::<f64>()
                                .ok()
                                .filter(|v| (1.0..=30.0).contains(v))
                                .ok_or("E_STACK invalid er")?;
                            d.er_milli = (v * 1000.).round() as u32
                        }
                        _ => return Err(format!("E_STACK dielectric {k}")),
                    }
                }
                if !(1..=10000).contains(&d.thickness) {
                    return Err("E_STACK dielectric thickness".into());
                }
            }
            ["path", ns, opts @ ..] => {
                let mut p = Policy::default();
                fields(opts)?;
                for t in opts {
                    let (k, x) = kv(t)?;
                    match k {
                        "layers" => p.layers = x.split(',').map(layer).collect::<Res<_>>()?,
                        "priority" => p.priority = positive(x)?,
                        "max_vias" => p.max_vias = Some(x.parse().map_err(|_| "E_PATH max_vias")?),
                        "ref" => p.reference = Some(layer(x)?),
                        "escape" if x == "sync" => p.sync = true,
                        "return" => p.return_um = Some(dimension(x)?),
                        _ => return Err(format!("E_PATH unknown {k}")),
                    }
                }
                for n in ns.split(',') {
                    if self.paths.insert(ident(n)?, p.clone()).is_some() {
                        return Err("E_PATH repeated".into());
                    }
                }
            }
            ["zone", net, s, opts @ ..] => {
                let mut z = Zone::plane(&ident(net)?, layer(s)?);
                fields(opts)?;
                for f in opts {
                    let (k, x) = kv(f)?;
                    match k {
                        "priority" => z.priority = positive(x)?,
                        "neck" => z.neck = dimension(x)?,
                        "connect" => {
                            z.thermal = match x {
                                "direct" => false,
                                "thermal" => true,
                                _ => return Err("E_ZONE direct|thermal".into()),
                            }
                        }
                        "polygon" => {
                            for v in x.split(';') {
                                let (a, b) = v.split_once(',').ok_or("E_ZONE point x,y")?;
                                z.points.push(Pt(dimension(a)?, dimension(b)?))
                            }
                            if !(3..=128).contains(&z.points.len()) {
                                return Err("E_ZONE 3..128 points".into());
                            }
                        }
                        _ => return Err(format!("E_ZONE unknown {k}")),
                    }
                }
                if z.neck % 2 != 0 || !(100..=2000).contains(&z.neck) {
                    return Err("E_ZONE even neck 100..2000um".into());
                }
                self.zones.push(z)
            }
            ["keepout", "pour", s, coords] => {
                let l = layer(s)?;
                let a = coords.split(',').map(dimension).collect::<Res<Vec<_>>>()?;
                let &[x, y, u, v] = a.as_slice() else {
                    return Err("E_ZONE x0,y0,x1,y1".into());
                };
                if u <= x || v <= y || (u - x) % 2 != 0 || (v - y) % 2 != 0 {
                    return Err("E_ZONE invalid exclusion".into());
                }
                self.exclusions.push((
                    l,
                    Shape::rect(Pt((x + u) / 2, (y + v) / 2), Pt(u - x, v - y)),
                ))
            }
            ["stitch", net, step] => {
                let pitch = dimension(step)?;
                if pitch < 1000 {
                    return Err("E_STITCH pitch >=1mm".into());
                }
                self.stitches.push((ident(net)?, pitch))
            }
            ["via", "through"] => {}
            ["via", ..] => {
                return Err("E_VIA_UNSUPPORTED only plated through vias can be fabricated".into());
            }
            ["layer" | "dielectric" | "zone" | "stitch" | "path", ..] => {
                return Err("E_STACK invalid statement".into());
            }
            _ => return Ok(false),
        }
        Ok(true)
    }
    pub fn finish(&mut self, r: &Rules, size: Pt) -> Res<()> {
        let n = self.count();
        self.via = Some(ViaStack {
            first: 1,
            last: n,
            drill: r.drill,
            diameter: r.via,
        });
        let plane = |l: usize| self.copper[l - 1].plane.is_some();
        if plane(1) || plane(n) {
            return Err("E_LAYER outer layers must accept signals".into());
        }
        for (i, c) in self.copper.iter().enumerate() {
            if c.reference.is_some_and(|l| !plane(l) || l == i + 1) {
                return Err("E_REFERENCE requires a separate plane".into());
            }
            if let Some(net) = &c.plane {
                if !self.zones.iter().any(|z| z.net == *net && z.layer == i + 1) {
                    self.zones.push(Zone::plane(net, i + 1))
                }
            } else {
                self.signals.push(i + 1)
            }
        }
        for p in self.paths.values() {
            if p.layers.iter().any(|&l| plane(l))
                || p.reference.is_some_and(|l| !plane(l))
                || p.return_um.is_some() && p.reference.is_none()
            {
                return Err("E_PATH needs signal layers and a plane reference".into());
            }
        }
        if self
            .zones
            .iter()
            .any(|z| z.points.iter().any(|p| p.0 > size.0 || p.1 > size.1))
            || self.exclusions.iter().any(|(_, s)| !s.inside(size, 0))
        {
            return Err("E_ZONE outside board".into());
        }
        self.zones.sort_by_key(|z| std::cmp::Reverse(z.priority));
        if self.zones.len() > 128 || self.height() > 200_000 {
            return Err("E_STACK exceeds physical resource budget".into());
        }
        Ok(())
    }
    pub fn report(&self) -> Value {
        let v = self.via.as_ref().unwrap();
        json!({"unit":"um","height":self.height(),"via":{"kind":"through","first":v.first,"last":v.last,"drill":v.drill,"diameter":v.diameter,"barrel":self.height()},"layers":self.copper.iter().enumerate().map(|(i,c)|json!({"id":i+1,"z":self.distance(1,i+1),"copper":c.thickness,"role":if c.ground{"ground"}else if c.plane.is_some(){"power"}else{"signal"},"net":c.plane,"width_min":c.width,"gap_min":c.gap,"dir":match c.direction{1=>"x",-1=>"y",_=>"any"},"cost":c.cost,"ref":c.reference,"below":self.dielectrics.get(i).map(|d|json!({"thickness":d.thickness,"er":d.er_milli as f64/1000.}))})).collect::<Vec<_>>()})
    }
}
impl Board {
    pub fn width_on(&self, n: &str, l: Layer) -> i32 {
        self.width(n).max(self.stack.copper[l - 1].width)
    }
    pub fn gap_on(&self, n: &str, l: Layer) -> i32 {
        let min = if l == ALL {
            self.stack.copper.iter().map(|c| c.gap).max().unwrap_or(0)
        } else {
            self.stack.copper[l - 1].gap
        };
        self.gap(n).max(min)
    }
    pub fn through_plane(&self, n: &str) -> Option<Layer> {
        self.stack
            .copper
            .iter()
            .position(|c| c.plane.as_deref() == Some(n))
            .map(|i| i + 1)
    }
    pub fn allowed(&self, n: &str, l: Layer) -> bool {
        (l == 1 || !self.constraints.top.contains(n))
            && self.stack.signals.contains(&l)
            && self
                .stack
                .paths
                .get(n)
                .is_none_or(|p| p.layers.is_empty() || p.layers.contains(&l))
    }
}
