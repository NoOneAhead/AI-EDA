//! Generate a package, schematic terminals and a PCB binding from the same
//! ordinal pin assignment. Missing pins are errors, not implicit NCs.
use super::*;
pub(super) mod fine;
pub(super) mod heavy;
pub(super) mod lands;
pub(super) mod power;
pub(super) mod stock;
#[derive(Deserialize)]
pub(super) struct Record {
    pub package: String,
    pub origin: String,
    pub source: String,
    pub functions: Vec<String>,
    roles: Vec<String>,
    #[serde(default)]
    pub pth_um: Vec<[i32; 3]>,
    #[serde(default)]
    pub overhang_um: Option<i32>,
    #[serde(default)]
    pub route_exclusion_um: Vec<[i32; 4]>,
    pub pads_um: Vec<[i32; 4]>,
    pub npth_um: Vec<[i32; 3]>,
    pub body_um: [i32; 2],
    pub height_um: i32,
    #[serde(alias = "mask_clearance_um")]
    mask_clearance_min_um: Option<i32>,
    mask_clearance_max_um: Option<i32>,
    ep: Option<Exposed>,
    #[serde(default)]
    composite: Map<String, Composite>,
    pub parameters: Value,
    pub limits: Value,
}
/// A single electrical site can have connected copper fingers and dissimilar
/// paste apertures. Offsets below are always relative to its main copper land.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Composite {
    extra_copper_um: Vec<[i32; 4]>,
    paste_windows_um: Vec<[i32; 4]>,
}
impl Composite {
    fn valid(&self) -> bool {
        self.extra_copper_um.len() <= 64
            && (1..=64).contains(&self.paste_windows_um.len())
            && self
                .extra_copper_um
                .iter()
                .chain(&self.paste_windows_um)
                .all(|&[x, y, w, h]| {
                    x.abs_diff(0) < 100000 && y.abs_diff(0) < 100000 && between(w) && between(h)
                })
    }
}
#[derive(Deserialize)]
struct Exposed {
    chamfer: Option<String>,
    chamfer_um: Option<i32>,
    #[serde(default)]
    vip_um: Vec<[i32; 5]>,
    pin: usize,
    mask_clearance_min_um: i32,
    paste_square_um: i32,
    paste_pitch_um: i32,
    paste_array: [usize; 2],
}
#[derive(Deserialize)]
pub(super) struct Book {
    schema: String,
    units: String,
    pub parts: Map<String, Record>,
    pub interfaces: Value,
}
impl Record {
    /// A catalog may prefix a passive package code with R or C. Require
    /// congruent geometry and function data before accepting the assembly card.
    pub(super) fn matches_device(&self, d: &Value) -> Res<bool> {
        let drill = self
            .pth_um
            .first()
            .filter(|b| {
                b[1] > 0
                    && self.pth_um.len() == self.pads_um.len()
                    && self.pth_um.iter().all(|x| x == *b)
            })
            .map_or(0, |b| b[1]);
        self.matches_lands(d, drill)
    }

    pub(super) fn matches_header(&self, d: &Value, bore: [i32; 3]) -> Res<bool> {
        let n = self.pads_um.len();
        Ok(bore[1] > 0
            && self.package == d["package"]
            && text(d, "geometry")?.starts_with("header(")
            && self.npth_um.is_empty()
            && self.pth_um.len() == n
            && self.pth_um.iter().all(|p| p == &bore)
            && self.roles.len() == n
            && self.roles.iter().all(|role| role == "passive")
            && self.functions.len() == n
            && self.matches_lands(d, bore[1])?)
    }

    fn matches_lands(&self, d: &Value, drill: i32) -> Res<bool> {
        let package = text(d, "package")?;
        let geometry = text(d, "geometry")?;
        if package != self.package {
            let body = crate::footprint::Pattern::parse(geometry)?.body;
            if !geometry.starts_with("chip(")
                || package.strip_prefix(['R', 'C']) != Some(&self.package)
                || self.package.len() != 4
                || !self.package.bytes().all(|x| x.is_ascii_digit())
                || self.roles != ["passive", "passive"]
                || self.body_um != [body.0, body.1]
                || !self.npth_um.is_empty()
                || !self.pth_um.is_empty()
                || self.ep.is_some()
                || !self.composite.is_empty()
            {
                return Ok(false);
            }
        }
        let lands = crate::footprint::preview(geometry, "0")?;
        Ok(self.origin == "center"
            && d["pins"]
                .as_array()
                .is_some_and(|p| p.len() == self.pads_um.len())
            && lands["pads"]
                .as_array()
                .is_some_and(|p| p.len() == self.pads_um.len())
            && self.pads_um.iter().enumerate().all(|(i, p)| {
                d["pins"][i]["name"] == self.functions[i]
                    && d["pins"][i]["role"] == self.roles[i]
                    && lands["pads"][i]["drill"] == drill
                    && lands["pads"][i]["copper"] == json!([p])
            }))
    }

    /// Upgrade a declared rectangular envelope to the drawing's local land.
    pub(super) fn trim_ep(&self, part: &mut Value) -> Res<()> {
        let ep = self.ep.as_ref().ok_or("E_BOOK missing exposed pad")?;
        let c = ep.chamfer_um.ok_or("E_BOOK missing chamfer dimension")?;
        require(between(c), "chamfer size")?;
        let signed = match ep.chamfer.as_deref() {
            Some("upper_left") => Pt(-c, c),
            Some("upper_right") => Pt(c, c),
            Some("lower_right") => Pt(c, -c),
            Some("lower_left") => Pt(-c, -c),
            _ => return Err("E_BOOK unsupported chamfer corner".into()),
        };
        let land = &mut part["package"]["lands"][ep.pin.to_string()];
        require(
            land["rect"] == true && land["paste_offsets"].is_array(),
            "EP missing land",
        )?;
        land["chamfer_um"] = json!(signed);
        Ok(())
    }
}
impl Exposed {
    // X columns, Y rows; coordinates are local to the pad, not the package.
    fn windows(&self, width: i32, height: i32) -> Res<Vec<Pt>> {
        let [cols, rows] = self.paste_array;
        let pitch = self.paste_pitch_um;
        let side = self.paste_square_um;
        require(
            (1..=8).contains(&cols)
                && (1..=8).contains(&rows)
                && between(pitch)
                && between(side)
                && (cols * rows == 1 || pitch - side >= 80),
            "stencil grid",
        )?;
        let span_x = (cols - 1) as i32 * pitch;
        let span_y = (rows - 1) as i32 * pitch;
        require(
            span_x + side <= width && span_y + side <= height,
            "stencil exceeds thermal pad",
        )?;
        let mut windows = Vec::with_capacity(cols * rows);
        for i in 0..cols {
            for j in 0..rows {
                windows.push(Pt(
                    i as i32 * pitch - span_x / 2,
                    j as i32 * pitch - span_y / 2,
                ));
            }
        }
        Ok(windows)
    }
}
impl Book {
    pub fn read(name: &str, schema: &str) -> Res<Self> {
        Self::document(name, schema).map(|(book, _)| book)
    }
    pub fn document(name: &str, schema: &str) -> Res<(Self, String)> {
        Self::section(name, "parts", schema)
    }
    pub fn section(name: &str, stem: &str, schema: &str) -> Res<(Self, String)> {
        let file = crate::catalog::root()?.join(name).join(stem);
        let s =
            fs::read_to_string(file.with_extension("json")).map_err(|e| format!("E_BOOK {e}"))?;
        require(
            fs::read_to_string(file.with_extension("sha256"))
                .unwrap_or_default()
                .trim()
                == hash(&s),
            "parts digest",
        )?;
        Ok((Self::decode(&s, schema)?, s))
    }
    pub fn decode(s: &str, schema: &str) -> Res<Self> {
        let b: Self = serde_json::from_str(s).map_err(|e| format!("E_BOOK {e}"))?;
        require(b.schema == schema && b.units == "um", "parts schema")?;
        for a in b.parts.values() {
            require(
                !a.pads_um.is_empty()
                    && a.pads_um.len() == a.roles.len()
                    && a.functions.len() == a.roles.len()
                    && a.pads_um.iter().all(|&[x, y, w, h]| {
                        x.abs_diff(0) < 100000 && y.abs_diff(0) < 100000 && between(w) && between(h)
                    })
                    && a.npth_um.iter().all(|&[x, y, d]| {
                        x.abs_diff(0) < 100000 && y.abs_diff(0) < 100000 && between(d)
                    })
                    && a.body_um.into_iter().all(body_dim)
                    && (0..=500).contains(&a.mask())
                    && a.mask_clearance_max_um.is_none_or(|max| a.mask() <= max)
                    && a.valid_composites()
                    && a.ep.as_ref().is_none_or(|ep| {
                        (1..=a.roles.len()).contains(&ep.pin)
                            && a.pads_um
                                .get(ep.pin - 1)
                                .is_some_and(|&[_, _, w, h]| ep.windows(w, h).is_ok())
                    }),
                "part shape or ordinal",
            )?;
        }
        Ok(b)
    }
    pub fn get(&self, mpn: &str) -> Res<&Record> {
        self.parts.get(mpn).ok_or_else(|| format!("E_BOOK {mpn}"))
    }
    pub fn passive(&self, key: &str, value: &Value, min_v: f64) -> Res<&str> {
        self.parts
            .iter()
            .filter(|(_, a)| {
                value.is_number()
                    && a.parameters[key] == *value
                    && a.limits["rated_v"].as_f64().is_some_and(|v| v >= min_v)
            })
            .min_by_key(|(_, a)| a.body_um[0] * a.body_um[1])
            .map(|(k, _)| k.as_str())
            .ok_or_else(|| format!("E_BOOK no {key} {value} for {min_v} V"))
    }
}
impl Record {
    fn valid_composites(&self) -> bool {
        self.composite.iter().all(|(key, spec)| {
            let Ok(pin) = key.parse::<usize>() else {
                return false;
            };
            pin.to_string() == *key
                && (1..=self.pads_um.len()).contains(&pin)
                && self.ep.as_ref().is_none_or(|e| e.pin != pin)
                && self.pth_um.get(pin - 1).is_none_or(|t| *t == [0; 3])
                && spec.valid()
        })
    }
    pub(super) fn has_exposed_pad(&self) -> bool {
        self.ep.is_some()
    }

    fn mask(&self) -> i32 {
        self.ep
            .as_ref()
            .map(|e| e.mask_clearance_min_um)
            .or(self.mask_clearance_min_um)
            .unwrap_or(30)
    }
    /// Local process exclusions before placement, same rectangular envelope as CAM.
    pub fn screen(&self, gap: i32, web: i32, drill: i32) -> Res<()> {
        let mut pads = vec![];
        let m = 2 * self.mask();
        require(self.valid_composites(), "composite definition")?;
        for (i, &[x, y, w, h]) in self.pads_um.iter().enumerate() {
            let extra = self
                .composite
                .get(&(i + 1).to_string())
                .into_iter()
                .flat_map(|s| s.extra_copper_um.iter().copied());
            let previous = pads.len();
            for [dx, dy, w, h] in std::iter::once([0, 0, w, h]).chain(extra) {
                let at = Pt(x + dx, y + dy);
                let p = Shape::rect(at, Pt(w, h));
                let open = Shape::rect(at, Pt(w + m, h + m));
                for &(old, mask) in &pads[..previous] {
                    require(!p.too_close(old, gap), "copper gap")?;
                    require(!open.too_close(mask, web), "mask web")?;
                }
                for &[a, b, d] in &self.npth_um {
                    require(
                        !p.too_close(Shape::circle(Pt(a, b), d), drill),
                        "NPTH copper",
                    )?;
                }
                pads.push((p, open));
            }
        }
        Ok(())
    }
}
#[derive(Default)]
pub(super) struct Assignment(Map<usize, String>);
impl Assignment {
    pub fn pin(&mut self, i: usize, n: &str) -> Res<()> {
        require(
            i > 0 && self.0.insert(i, n.into()).is_none(),
            "zero or duplicate pin",
        )
    }
    pub fn group(&mut self, list: &[usize], n: &str) -> Res<()> {
        for &i in list {
            self.pin(i, n)?
        }
        Ok(())
    }
    pub fn ordered(list: &[&str]) -> Self {
        Self(
            list.iter()
                .enumerate()
                .map(|(i, n)| (i + 1, n.to_string()))
                .collect(),
        )
    }
}
#[derive(Default)]
pub(super) struct Assembly {
    pub parts: Vec<Value>,
    pub nets: Map<String, Vec<String>>,
    pub bom: Map<String, String>,
    pub nc: Vec<String>,
    pub mounts: Vec<Value>,
}
impl Assembly {
    pub fn add(&mut self, book: &Book, id: &str, mpn: &str, pins: Assignment) -> Res<()> {
        let a = book.get(mpn)?;
        require(
            !self.bom.contains_key(id) && a.roles.len() == pins.0.len() && a.valid_composites(),
            "duplicate part or incomplete mapping",
        )?;
        let mut sites = vec![];
        let mut lands = json!({});
        let mut bind = json!({});
        for (i, &[x, y, w, h]) in a.pads_um.iter().enumerate() {
            let net = pins.0.get(&(i + 1)).ok_or("E_BOOK missing pin")?;
            let label = (i + 1).to_string();
            let term = format!("{id}.{label}");
            let role = a.roles[i].as_str();
            let r = if net.is_empty() {
                self.nc.push(term);
                if role == "nc" { "nc" } else { "unused" }
            } else {
                require(role != "nc", "mandatory NC connected")?;
                self.nets.entry(net.clone()).or_default().push(term);
                bind[&label] = json!(net);
                match role {
                    "ground" => "source",
                    "ground_in" => "ground",
                    "io" => "signal",
                    "power_in" => "power",
                    s if s.starts_with("source(") => "source",
                    _ => role,
                }
            };
            let m = 2 * a.mask();
            let mut land = json!({"rect":true,"size":[w,h],"paste":[w,h],"mask":[w+m,h+m]});
            if let Some(&spec) = a.pth_um.get(i)
                && spec != [0, 0, 0]
            {
                require(a.ep.is_none() && w == h, "circular through land")?;
                land = json!({"rect":false,"size":[w,h],"paste":[0,0],"paste_offsets":[],"mask":[w+m,h+m],"pth_um":spec});
            }
            if let Some(ep) = a.ep.as_ref().filter(|e| e.pin == i + 1) {
                if !ep.vip_um.is_empty() {
                    land["vip_um"] = json!(ep.vip_um);
                }
                land["paste"] = json!([ep.paste_square_um, ep.paste_square_um]);
                land["paste_offsets"] = json!(ep.windows(w, h)?);
            }
            if let Some(spec) = a.composite.get(&label) {
                // The Board validator verifies copper connectivity and full
                // window containment, including windows across copper seams.
                land["extra_copper_um"] = json!(spec.extra_copper_um);
                land["paste_windows_um"] = json!(spec.paste_windows_um);
                land["paste"] = json!([0, 0]);
                land["paste_offsets"] = json!([]);
            }
            lands[&label] = land;
            sites.push(json!([label, a.functions[i], r, [x, y], label]));
        }
        let mut p = json!({"kind":a.package,"body":a.body_um,"height":a.height_um,"tolerance":50,"court":200,
            "source":{"ref":a.source},"sites":sites,"lands":lands});
        require(
            a.pth_um.is_empty() || a.pth_um.len() == a.pads_um.len(),
            "PTH spec count",
        )?;
        match a.origin.as_str() {
            "pcb_edge_center" => p["body_offset"] = json!([0, a.body_um[1] / 2]),
            "center" => (),
            _ => return Err("E_BOOK origin".into()),
        }
        for &[x, y, d] in &a.npth_um {
            self.mounts.push(json!([id, [x, y], d]));
        }
        self.bom.insert(id.into(), mpn.into());
        if !a.route_exclusion_um.is_empty() {
            p["route_exclusion_um"] = json!(a.route_exclusion_um);
        }
        if let Some(u) = a.overhang_um {
            require(
                a.origin == "pcb_edge_center" && (0..=5000).contains(&u),
                "body projection",
            )?;
            p["overhang_um"] = json!(u);
            p["body_offset"] = json!([0, a.body_um[1] / 2 - u]);
        }
        self.parts
            .push(json!({"id":id,"mpn":mpn,"bind":bind,"package":p}));
        Ok(())
    }
}

pub(super) fn number(v: &Value, key: &str) -> Res<f64> {
    v[key]
        .as_f64()
        .ok_or_else(|| format!("E_MODEL missing {key}"))
}
pub(super) fn text<'a>(v: &'a Value, key: &str) -> Res<&'a str> {
    v[key]
        .as_str()
        .filter(|s| !s.is_empty())
        .ok_or_else(|| format!("E_MODEL missing {key}"))
}

pub(super) fn port(
    a: &mut Assembly,
    b: &Book,
    id: &str,
    mpn: &str,
    signals: &[(&str, &str)],
) -> Res<()> {
    let nets: Vec<_> = signals.iter().map(|x| x.0).collect();
    a.add(b, id, mpn, Assignment::ordered(&nets))?;
    let package = &mut a.parts.last_mut().ok_or("E_BOOK empty port")?["package"];
    for (i, &(_, role)) in signals.iter().enumerate() {
        let kind = &mut package["sites"][i][2];
        require(*kind == "passive", "connector must be passive")?;
        *kind = json!(role);
    }
    Ok(())
}

pub(super) fn pins(cfg: &Value, signals: &[(&str, &str)]) -> Res<Assignment> {
    let map = &cfg["pin_map"];
    let mut assign = Assignment::default();
    for &(function, net) in signals {
        assign.pin(parse(&map[function])?, net)?;
    }
    if let Some(unused) = map.get("mandatory_nc") {
        assign.group(&parse::<Vec<usize>>(unused)?, "")?;
    }
    Ok(assign)
}

pub(super) fn mapped_parts(a: &Assembly, lib: &Value) -> Res<Vec<Value>> {
    let mut parts = a.parts.clone();
    for p in &mut parts {
        let key = text(p, "mpn")?;
        let known = &lib["entries"][key];
        if known.is_null() {
            continue;
        }
        let canonical: Package = parse(known)?;
        let assigned: Package = parse(&p["package"])?;
        require(
            canonical.sites.len() == assigned.sites.len()
                && canonical.body.0 + 2 * canonical.court
                    >= assigned.body.0 + 2 * (assigned.court + assigned.tolerance)
                && canonical.body.1 + 2 * canonical.court
                    >= assigned.body.1 + 2 * (assigned.court + assigned.tolerance),
            &format!("package envelope {key}"),
        )?;
        for (old, new) in canonical.sites.iter().zip(&assigned.sites) {
            let pad = canonical.lands.get(&old.4).ok_or("E_BOOK missing pad")?;
            let land = assigned.lands.get(&new.4).ok_or("E_BOOK unknown pad")?;
            require(
                old.0 == new.0
                    && old.3 == new.3
                    && pad.size == land.size
                    && pad.rect == land.rect
                    && pad.chamfer_um == land.chamfer_um
                    && pad.extra_copper_um == land.extra_copper_um
                    && pad.paste_windows_um == land.paste_windows_um
                    && (old.2 == new.2 || old.2 == "signal" && new.2 == "input"),
                "canonical pad and role",
            )?;
        }
        p.as_object_mut().ok_or("E_BOOK part")?.remove("package");
    }
    Ok(parts)
}

/// Split at shared endpoints before removing duplicate copper. Leave planes,
/// differential links and locked routes untouched. Every accepted change goes
/// back through the complete geometric connectivity check.
pub(super) fn compact_lines(r: &mut Run) {
    let mut seen = Set::new();
    let mut unique = vec![];
    for &(a, z, l) in &r.lines {
        if a.0 != z.0 && a.1 != z.1 {
            unique.push((a, z, l));
            continue;
        }
        let mut pts = Set::from([a, z]);
        for &(x, y, k) in &r.lines {
            if k != l {
                continue;
            }
            for p in [x, y] {
                if (a.0.min(z.0)..=a.0.max(z.0)).contains(&p.0)
                    && (a.1.min(z.1)..=a.1.max(z.1)).contains(&p.1)
                {
                    pts.insert(p);
                }
            }
        }
        let pts: Vec<_> = pts.into_iter().collect();
        for pair in pts.windows(2) {
            let edge = (pair[0], pair[1], l);
            if seen.insert(edge) {
                unique.push(edge);
            }
        }
    }
    r.lines = unique;
}
pub(super) fn simplify(s: Value, lib: &Value) -> Res<(Value, Value)> {
    if s["ok"] != true {
        return Ok((s, Value::Null));
    }
    let b = Board::compile(parse(&s["board"])?, lib)?;
    if b.d.rules.power.is_some() {
        return Ok((s, Value::Null));
    }
    let mut routes: Vec<Run> = parse(&s["routes"])?;
    let mut removed = vec![];
    let mut saved = 0;
    for i in 0..routes.len() {
        let net = &routes[i].net;
        if b.plane(net).is_some()
            || b.d.locked.contains(net)
            || b.d.pairs.iter().any(|(x, y, _)| x == net || y == net)
            || b.d.coupled.iter().any(|pair| pair.nets.contains(net))
        {
            continue;
        }
        let before = routes[i].length();
        compact_lines(&mut routes[i]);
        saved += before - routes[i].length();
        for j in (0..routes[i].vias.len()).rev() {
            let pt = routes[i].vias[j].at;
            let layers = routes[i]
                .lines
                .iter()
                .filter(|(a, z, _)| *a == pt || *z == pt)
                .map(|v| v.2)
                .collect::<Set<_>>();
            if layers.len() != 1 {
                continue;
            }
            let via = routes[i].vias.remove(j);
            if b.verify(&routes).is_ok_and(|open| open.is_empty()) {
                removed.push(json!({"net":routes[i].net,"at":pt}));
            } else {
                routes[i].vias.insert(j, via)
            }
        }
    }
    if saved == 0 && removed.is_empty() {
        return Ok((s, Value::Null));
    }
    require(b.verify(&routes)?.is_empty(), "cleanup connectivity")?;
    let mut replay = route::execute(
        &json!({"op":"repair","solver":"guided","detail":true,
        "previous":{"routes":routes},"dirty":[],"board_limit":350000}),
        b,
        lib,
        None,
    )?;
    if replay["ok"] != true
        || replay["length_um"].as_i64() != s["length_um"].as_i64().map(|v| v - saved)
        || replay["via"].as_u64() != s["via"].as_u64().map(|v| v - removed.len() as u64)
    {
        return Ok((
            s,
            json!({"accepted":false,"reason":"repair changed candidate"}),
        ));
    }
    let stats = json!({"accepted":true,"before_um":s["length_um"],"before_vias":s["via"],
         "removed_overlap_um":saved,"removed_vias":removed,"after_um":replay["length_um"],"after_vias":replay["via"]});
    replay["cleanup"] = stats.clone();
    Ok((replay, stats))
}

pub(super) fn verify_ports(b: &Board, a: &Assembly) -> Res<()> {
    require(
        b.nets.len() == a.nets.len() && b.d.parts.len() == a.parts.len(),
        "assembly count",
    )?;
    for (net, pins) in &a.nets {
        let actual = b
            .nets
            .get(net)
            .ok_or("E_NET missing")?
            .iter()
            .map(|&p| &b.pins[p].id)
            .collect::<Set<_>>();
        require(
            actual == pins.iter().collect(),
            &format!("schematic mismatch {net}"),
        )?;
    }
    Ok(())
}

#[cfg(test)]
mod stencil_tests {
    use super::*;

    #[test]
    fn composite_screen_and_assignment() {
        let mut spec = json!({"package":"Q","origin":"center","source":"test","roles":["passive","passive"],
            "functions":["P","N"],"pads_um":[[0,0,600,600],[1000,0,200,200]],"npth_um":[],
            "body_um":[2800,1200],"height_um":500,"parameters":{},"limits":{},
            "composite":{"1":{"extra_copper_um":[[500,0,400,200]],"paste_windows_um":[[0,0,200,200],[400,0,400,100]]}}});
        let r: Record = parse(&spec).unwrap();
        r.screen(150, 100, 250).unwrap();
        assert!(r.screen(210, 100, 250).is_err());
        assert!(r.screen(150, 150, 250).is_err());
        let b = Book {
            schema: "test".into(),
            units: "um".into(),
            parts: Map::from([("Q".into(), r)]),
            interfaces: Value::Null,
        };
        let mut a = Assembly::default();
        a.add(&b, "U1", "Q", Assignment::ordered(&["P", "N"]))
            .unwrap();
        let lands = &a.parts[0]["package"]["lands"];
        assert_eq!(
            lands["1"]["extra_copper_um"],
            spec["composite"]["1"]["extra_copper_um"]
        );
        assert_eq!(
            lands["1"]["paste_windows_um"],
            spec["composite"]["1"]["paste_windows_um"]
        );
        assert_eq!(lands["1"]["paste"], json!([0, 0]));
        assert_eq!(lands["1"]["paste_offsets"], json!([]));
        assert_eq!(lands["2"]["paste"], json!([200, 200]));
        spec["npth_um"] = json!([[500, 200, 100]]);
        assert!(
            parse::<Record>(&spec)
                .unwrap()
                .screen(150, 100, 60)
                .is_err()
        );
        let ok = spec["composite"]["1"].clone();
        for pin in ["0", "01", "3", "-1", "999999999999999999999999999"] {
            spec["composite"] = json!({(pin):ok});
            assert!(!parse::<Record>(&spec).unwrap().valid_composites());
        }
        spec["composite"] = json!({"1":ok});
        spec["pth_um"] = json!([[340, 300, 20], [0, 0, 0]]);
        assert!(!parse::<Record>(&spec).unwrap().valid_composites());
        spec["pth_um"] = json!([]);
        spec["composite"]["1"]["paste_windows_um"] = json!([]);
        assert!(!parse::<Record>(&spec).unwrap().valid_composites());
    }

    fn exposed(n: [usize; 2], side: i32, pitch: i32) -> Exposed {
        Exposed {
            chamfer: None,
            chamfer_um: None,
            vip_um: vec![],
            pin: 1,
            mask_clearance_min_um: 50,
            paste_square_um: side,
            paste_pitch_um: pitch,
            paste_array: n,
        }
    }

    #[test]
    fn stencil_grid_centered_and_bounded() {
        let old = exposed([2, 2], 1000, 1200);
        assert_eq!(
            old.windows(2200, 2200).unwrap(),
            [Pt(-600, -600), Pt(-600, 600), Pt(600, -600), Pt(600, 600)]
        );
        let grid = exposed([3, 3], 1050, 1350);
        let p = grid.windows(4050, 4050).unwrap();
        assert_eq!(p.len(), 9);
        assert_eq!(p[0], Pt(-1350, -1350));
        assert_eq!(p[4], Pt(0, 0));
        assert_eq!(p[8], Pt(1350, 1350));
        assert!(grid.windows(3748, 4050).is_err());
        assert!(grid.windows(4050, 3748).is_err());
        let skinny = exposed([1, 3], 500, 580);
        assert_eq!(
            skinny.windows(500, 1660).unwrap(),
            [Pt(0, -580), Pt(0, 0), Pt(0, 580)]
        );
        for n in [[0, 1], [1, 0], [9, 8], [usize::MAX, 2]] {
            assert!(exposed(n, 500, 600).windows(4050, 4050).is_err());
        }
        for pitch in [577, 578, i32::MAX] {
            assert!(exposed([3, 3], 500, pitch).windows(4050, 4050).is_err());
        }
    }
}
