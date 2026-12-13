use super::*;
#[derive(Default, Clone)]
pub struct Report {
    pub counts: BTreeMap<String, usize>,
    pub issues: Vec<Value>,
    pub margin: BTreeMap<String, i64>,
    pub tests: u64,
}
impl Report {
    #[allow(clippy::too_many_arguments)]
    pub fn issue(
        &mut self,
        k: &str,
        level: &str,
        x: Option<&Mark>,
        other: &str,
        actual: Value,
        required: Value,
        action: &str,
    ) {
        *self.counts.entry(level.into()).or_default() += 1;
        let slack = actual.as_i64().zip(required.as_i64()).map(|(a, b)| a - b);
        self.issues.push(json!({"rule":k,"severity":level,"object":x.map(|x|&x.id),"layer":x.map(|x|&x.file),"at_um":x.map(|x|xy(x.at)),"net":x.map(|x|&x.net),"impact":other,"actual":actual,"required":required,"margin":slack,"repair":action,"auto":matches!(k,"mask_bridge"|"mask_expand"|"paste_gap"|"paste_min"|"paste_overhang"|"route_gap"|"legend_missing"),"source":"profile.json#/source + rules-011"}))
    }
    pub fn note(&mut self, k: &str, level: &str, id: &str, msg: &str) {
        self.issue(k, level, None, id, Value::Null, Value::Null, msg)
    }
    pub fn limit(&mut self, k: &str, x: &Mark, y: &str, actual: i64, required: i64) {
        self.tests += 1;
        let delta = actual - required;
        self.margin
            .entry(k.into())
            .and_modify(|v| *v = (*v).min(delta))
            .or_insert(delta);
        if delta < 0 {
            self.issue(
                k,
                "error",
                Some(x),
                y,
                json!(actual),
                json!(required),
                match k {
                    "width" | "inner_width" => "widen and reroute",
                    "mask_bridge" | "mask_expand" => "rebalance mask web and registration",
                    "paste_min" | "paste_gap" | "paste_overhang" | "area_ratio_ppm" => {
                        "resize stencil or split windows"
                    }
                    "via_ring" | "pth_ring" => "increase land or review drill",
                    "edge" | "hole_edge" => "move inside contour",
                    "route_gap" => "increase routing corridor",
                    _ => "increase clearance or select a qualified process",
                },
            )
        }
    }
    pub fn errors(&self) -> usize {
        self.counts.get("error").copied().unwrap_or(0)
    }
    pub fn short(&self) -> Value {
        json!({"checks":self.tests,"counts":self.counts,"worst_um":self.margin.iter().filter(|(k,_)|!k.contains("ppm")&&!k.contains("x100")).min_by_key(|(_,m)|*m)})
    }
    pub fn full(&self, p: &Value) -> Value {
        json!({"profile":p["id"],"version":p["version"],"source":p["source"],"summary":self.short(),"min_margin":self.margin,"issues":self.issues})
    }
}
fn sweep<'a>(mut objects: Vec<&'a Mark>, bound: i64, mut f: impl FnMut(&'a Mark, &'a Mark, i64)) {
    objects.sort_by_key(|x| x.geom().lo.1 - x.geom().radius);
    for (i, &x) in objects.iter().enumerate() {
        let a = x.geom();
        for &y in &objects[i + 1..] {
            let b = y.geom();
            let r = bound + i64::from(a.radius + b.radius);
            if i64::from(b.lo.1 - a.hi.1) > r {
                break;
            }
            if i64::from((b.lo.0 - a.hi.0).max(a.lo.0 - b.hi.0)) <= r {
                f(x, y, a.clearance(b).floor() as i64)
            }
        }
    }
}
pub fn limits(p: &Value, n: usize) -> Value {
    let mut a = p["limits"].clone();
    if n >= 4 {
        for k in ["width", "gap", "pth_ring", "plated_slot"] {
            if let Some(v) = p["multilayer"].get(k) {
                a[k] = v.clone()
            }
        }
    }
    a
}
fn option(r: &mut Report, p: &Value, k: &str, x: Value) {
    if let Some(allowed) = p["options"][k].as_array() {
        r.tests += 1;
        if !allowed.contains(&x) {
            r.issue(
                k,
                "error",
                None,
                "stack/finish",
                x,
                json!(allowed),
                "change process",
            )
        }
    } else {
        r.note(k, "unknown", "stack", "confirm supported options")
    }
}
pub fn dfm(d: &Design, v: &Value, p: &Value, a: &[Mark]) -> Res<Report> {
    let b = &d.board;
    let n = b.stack.count();
    let mut r = Report::default();
    let rules = limits(p, n);
    let min = |k: &str| rules[k].as_i64().unwrap_or(0);
    let reference: Value =
        serde_json::from_str(include_str!("../../library/process/economy.json")).unwrap();
    for k in reference["limits"].as_object().unwrap().keys() {
        if rules[k].is_null() {
            r.note(k, "unknown", "profile", "obtain applicable process limit")
        }
    }
    let opt = &p["options"];
    option(&mut r, p, "layers", json!(n));
    option(&mut r, p, "thickness", json!(b.stack.height()));
    if !v["finish"].is_null() {
        option(&mut r, p, "finish", v["finish"].clone())
    } else {
        r.note("finish", "unknown", "board", "specify surface finish")
    }
    if v["impedance"] == true && opt["impedance"].is_null() {
        r.note("impedance", "unknown", "stack", "confirm tolerances")
    }
    if p["expires"].is_string()
        && v["as_of"].as_str().unwrap_or("2026-12-13") > p["expires"].as_str().unwrap()
    {
        r.note("stale", "error", "profile", "refresh supplier revision")
    }
    if p["status"] == "public_subset" {
        r.note(
            "scope",
            "unknown",
            "profile",
            "confirm solder colour, copper weight and SMT class",
        )
    }
    let anchor = &a[0];
    for (k, sign) in [("min_size", 1), ("max_size", -1)] {
        let mut range = &opt[k];
        if k == "max_size" && n >= 4 {
            let z = &p["multilayer"][if n == 4 {
                "max_size_4"
            } else {
                "max_size_6plus"
            }];
            if z.is_array() {
                range = z
            }
        }
        if let Some(pair) = range.as_array() {
            ensure(pair.len() == 2, "size range")?;
            for (i, len) in xy(b.size).iter().enumerate() {
                r.limit(
                    k,
                    anchor,
                    "board",
                    sign * i64::from(*len),
                    sign * i64::from(int(&pair[i])?),
                )
            }
        } else {
            r.note(k, "unknown", "profile", "specify panel capability")
        }
    }
    if !b.mech.rings.is_empty() {
        r.note(
            "tool_access",
            "unknown",
            "contour",
            "confirm concave corner radii and cutter compensation",
        )
    }
    for cut in array(&b.mech.spec, "cutouts")? {
        if cut.is_array() {
            for e in cut.as_array().unwrap().windows(2) {
                if e[0].is_array() && e[1].is_array() {
                    let dist = (pt(&e[0])?.d2(pt(&e[1])?) as f64).sqrt();
                    r.limit(
                        "router_diameter",
                        anchor,
                        "internal cutout",
                        dist as i64,
                        2 * min("router_radius"),
                    )
                }
            }
        }
    }
    r.note(
        "registration",
        "unknown",
        "etch, mask, holes",
        "obtain registration and supplier drill compensation; dimensions nominal",
    );
    r.note(
        "topology",
        "unknown",
        "planes",
        "review slivers, etched necks and isolated islands with union CAM",
    );
    let holes: Vec<_> = a.iter().filter(|x| x.file.ends_with(".drl")).collect();
    let bound = rules
        .as_object()
        .unwrap()
        .iter()
        .filter(|(k, _)| !k.contains("ppm") && !k.contains("x100") && !k.starts_with("vcut"))
        .filter_map(|(_, v)| v.as_i64())
        .max()
        .unwrap_or(500)
        .max(1);
    let plated = |x: &Mark| x.file.starts_with("PTH");
    for &x in &holes {
        let k = match (plated(x), x.kind) {
            (false, 'L') => "slot",
            (true, 'L') => "plated_slot",
            (false, _) => "npth",
            _ => "finished",
        };
        let dia = i64::from(x.size.0);
        if x.kind == 'L' && plated(x) && p["id"] == "jlc" {
            r.limit(
                "plated_slot_length",
                x,
                "overall length",
                dia + (x.at.d2(x.end) as f64).sqrt() as i64,
                2 * dia,
            )
        }
        r.limit(k, x, "", dia, min(k));
        if !plated(x) || !v["plating_um"].is_null() {
            r.limit(
                "drill",
                x,
                "",
                dia + if plated(x) {
                    2 * i64::from(dim(v, "plating_um")?)
                } else {
                    0
                },
                min("drill"),
            )
        }
        r.limit(
            "hole_edge",
            x,
            "",
            b.mech.edge(x.geom(), b.size).floor() as i64,
            min("hole_edge"),
        );
        if plated(x) && min("aspect_x100") > 0 {
            r.limit(
                "aspect_x100",
                x,
                "negative ratio",
                -((100 * i64::from(b.stack.height()) + dia - 1) / dia),
                -min("aspect_x100"),
            )
        }
    }
    sweep(holes.clone(), bound.max(min("hole_hole")), |x, y, gap| {
        let k = if x.role == "via_hole" && y.role == "via_hole" {
            "via_pitch"
        } else if plated(x) && plated(y) {
            "pth_pitch"
        } else {
            "hole_hole"
        };
        r.limit(k, x, &y.id, gap, min(k).max(min("hole_hole")).max(1))
    });
    for l in 1..=n {
        let file = fab::copper_name(l, n);
        let outer = l == 1 || l == n;
        let weight = b.stack.copper[l - 1].thickness;
        option(&mut r, p, "copper", json!(weight));
        let heavy = if n >= 4 && p["multilayer"]["copper70"].is_array() {
            &p["multilayer"]["copper70"]
        } else {
            &opt["copper70"]
        };
        let w = if outer { "width" } else { "inner_width" };
        let width = min(w).max(if weight == 70 {
            heavy[0].as_i64().unwrap_or(0)
        } else {
            0
        });
        let gap = min("gap").max(if weight == 70 {
            heavy[1].as_i64().unwrap_or(0)
        } else {
            0
        });
        let mut all: Vec<_> = a.iter().filter(|x| x.file == file).collect();
        let mut lands = BTreeMap::new();
        for &x in &all {
            r.limit(
                "edge",
                x,
                "",
                b.mech.edge(x.geom(), b.size).floor() as i64,
                min("edge"),
            );
            if matches!(x.role, "trace" | "fill") {
                r.limit(w, x, "", x.size.0.into(), width)
            }
            if matches!(x.role, "via" | "pad" | "mechanical_land") {
                lands.insert(&x.id, x);
            }
        }
        for &h in &holes {
            if plated(h) {
                let x = *lands.get(&h.id).ok_or("E_LAND missing")?;
                let k = if h.role == "via_hole" {
                    "via_ring"
                } else {
                    "pth_ring"
                };
                let required = if weight == 70 && k == "pth_ring" && p["id"] == "jlc" {
                    254
                } else {
                    min(k)
                };
                r.limit(
                    k,
                    x,
                    "radial",
                    i64::from(x.size.0.min(x.size.1) - h.size.0) / 2,
                    required,
                );
            }
        }
        all.extend(&holes);
        sweep(all, bound.max(gap), |x, y, g| {
            let (x, y) = if x.file == file { (x, y) } else { (y, x) };
            if x.file != file {
                return;
            }
            if x.id == y.id {
                return;
            }
            let same = !x.net.is_empty() && x.net == y.net;
            if y.file == file {
                if !same {
                    r.limit(
                        "gap",
                        x,
                        &y.id,
                        g,
                        gap.max(1).max(if x.role == "pad" && y.role == "pad" {
                            min("smd_gap")
                        } else {
                            0
                        }),
                    )
                } else if g <= 0
                    && ((x.role == "via" && y.role == "pad")
                        || (x.role == "pad" && y.role == "via"))
                {
                    r.issue(
                        "via_in_pad",
                        "unsupported",
                        Some(x),
                        &y.id,
                        json!(g),
                        Value::Null,
                        "require plugging or move via",
                    )
                }
            } else if !same {
                let k = if !plated(y) {
                    "hole_cu"
                } else {
                    match (outer, y.role == "via_hole") {
                        (true, true) => "hole_cu",
                        (true, false) => "pth_cu",
                        (false, true) => "inner_via",
                        _ => "inner_pth",
                    }
                };
                r.limit(k, y, &x.id, g, min(k).max(1))
            }
        });
    }
    Ok(r)
}

// Immutable copper and drilling results are reused only for an identical revision and profile.
// Openings are regenerated, including comparisons against adjacent traces and exposed vias.
pub fn films(b: &Board, v: &Value, p: &Value, a: &[Mark], mut r: Report) -> Res<Report> {
    let n = b.stack.count();
    let rules = limits(p, n);
    let min = |k: &str| rules[k].as_i64().unwrap_or(0);
    let bound = min("mask_bridge").max(min("paste_gap")).max(1);
    for l in [1, n] {
        let file = fab::copper_name(l, n);
        let mut all: Vec<_> = a.iter().filter(|x| x.file == file).collect();
        let lands: BTreeMap<_, _> = all.iter().map(|&x| (&x.id, x)).collect();
        {
            let mask = mask_layer(l);
            for y in a.iter().filter(|x| x.file == mask) {
                if let Some(x) = lands.get(&y.id)
                    && x.role == "pad"
                {
                    let e = |d: i32, c: i32, offset: i32| (d - c) / 2 - offset.abs();
                    r.limit(
                        "mask_expand",
                        y,
                        &x.id,
                        i64::from(e(y.size.0, x.size.0, y.at.0 - x.at.0).min(e(
                            y.size.1,
                            x.size.1,
                            y.at.1 - x.at.1,
                        ))),
                        min("mask_expand"),
                    );
                    r.limit(
                        "opening_edge",
                        y,
                        "",
                        b.mech.edge(y.geom(), b.size).floor() as i64,
                        0,
                    )
                }
                all.push(y)
            }
        }
        sweep(all, bound, |x, y, g| {
            let (x, y) = if x.role == "mask" { (y, x) } else { (x, y) };
            if y.role != "mask" || x.id == y.id {
                return;
            }
            if x.role == "mask" {
                r.limit("mask_bridge", x, &y.id, g, min("mask_bridge").max(1))
            } else if g < 0 && (x.net.is_empty() || x.net != y.net || x.role == "via") {
                r.limit("mask_exposure", y, &x.id, g, 0)
            }
        });
    }
    let thick = num(v, "stencil_um", min("stencil") as i32)?;
    for l in [1, n] {
        let file = format!("{}_Paste.gbr", face(l));
        let paste: Vec<_> = a.iter().filter(|x| x.file == file).collect();
        for &x in &paste {
            let p = b.pad(&x.id)?;
            let ext = p.at.minus(x.at);
            let slack = ((p.size.0 - x.size.0) / 2 - ext.0.abs())
                .min((p.size.1 - x.size.1) / 2 - ext.1.abs());
            r.limit("paste_overhang", x, "", slack.into(), 0);
            r.limit(
                "paste_min",
                x,
                "",
                x.size.0.min(x.size.1).into(),
                min("paste_min"),
            );
            if thick > 0 {
                let (w, h) = (i64::from(x.size.0), i64::from(x.size.1));
                r.limit(
                    "area_ratio_ppm",
                    x,
                    "",
                    w * h * 500000 / ((w + h) * i64::from(thick)),
                    min("area_ratio_ppm"),
                )
            }
        }
        sweep(paste, bound, |x, y, g| {
            r.limit("paste_gap", x, &y.id, g, min("paste_gap").max(1))
        });
    }
    Ok(r)
}
