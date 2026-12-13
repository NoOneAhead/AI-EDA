use super::*;
#[derive(Clone, Debug)]
pub struct Unit {
    pub id: String,
    pub delta: Pt,
    pub angle: i32,
}
impl Unit {
    pub fn map(&self, x: Pt) -> Pt {
        x.rotate(self.angle).plus(self.delta)
    }
    pub fn transform(&self, x: &Mark) -> Mark {
        let mut y = x.clone();
        y.at = self.map(x.at);
        y.end = self.map(x.end);
        if self.angle % 180 != 0 {
            y.size = Pt(x.size.1, x.size.0)
        }
        if !self.id.is_empty() {
            y.id = format!("{}/{}", self.id, x.id);
            if !x.net.is_empty() {
                y.net = format!("{}/{}", self.id, x.net)
            }
            if x.role == "edge" && x.id == "outline/0" {
                y.file = "Unit_Outlines.gbr".into()
            }
        }
        y
    }
}
pub struct Layout {
    pub units: Vec<Unit>,
    pub extra: Vec<Mark>,
    pub info: Value,
    pub size: Pt,
}
pub fn plan(b: &Board, v: &Value, p: &Value, art: &[Mark], r: &mut Report) -> Res<Layout> {
    let q = &v["panel"];
    let qty = num(v, "quantity", 1)?;
    ensure(qty > 0, "quantity")?;
    let area = b.mech.area(b.size);
    if q.is_null() {
        return Ok(Layout {
            units: vec![Unit {
                id: String::new(),
                delta: Pt(0, 0),
                angle: 0,
            }],
            extra: vec![],
            size: b.size,
            info: json!({"method":"single","size":xy(b.size),"count":1,"panels":qty,"production":qty,"excess":0,"unit_um2":area,"utilization":area/(b.size.0 as f64*b.size.1 as f64)}),
        });
    }
    ensure(
        q.is_object() && q["mixed"].is_null(),
        "mixed panels unsupported",
    )?;
    let lim = &p["limits"];
    let bound = |k: &str, d| lim[k].as_i64().map_or(d, |v| v as i32);
    let method = q["method"].as_str().unwrap_or("route");
    ensure(
        matches!(method, "route" | "vcut"),
        "unknown depanel process",
    )?;
    let score = method == "vcut";
    ensure(!score || !b.mech.shape, "V-cut requires rectangular board")?;
    let gap = num(q, "gap", if score { 0 } else { 2000 })?;
    let rail = num(q, "rail", 8000)?;
    ensure(
        (if score {
            gap == 0
        } else {
            gap >= 500 && gap % 2 == 0
        }) && rail >= 5000,
        "corridor and rail geometry",
    )?;
    if let Some(options) = p["options"]["methods"].as_array() {
        ensure(
            options.iter().any(|x| x == method),
            "process excludes depanel method",
        )?
    } else {
        r.note("methods", "unknown", "process", "confirm depanel method")
    }
    let mut max = Pt(500000, 500000);
    for a in [&p["options"]["panel_max"], &q["max"], &q["smt_max"]] {
        if !a.is_null() {
            let z = pt(a)?;
            max = Pt(max.0.min(z.0), max.1.min(z.1))
        }
    }
    let cap = num(q, "max_count", 64)?.min(256);
    let mut best = None;
    for rot in [0, 90, 180, 270] {
        if q.get("rotation").is_some() && int(&q["rotation"])? != rot {
            continue;
        }
        let z = b.size.rotate(rot);
        let (w, h) = (z.0.abs(), z.1.abs());
        let margin = rail + gap;
        let length = |count: i32, width: i32| 2 * margin + count * width + (count - 1) * gap;
        for cols in 1..=cap {
            let width = length(cols, w);
            if width > max.0 {
                break;
            }
            if q.get("cols").is_some() && dim(q, "cols")? != cols {
                continue;
            }
            for rows in 1..=cap / cols {
                let height = length(rows, h);
                if height > max.1 {
                    break;
                }
                if q.get("rows").is_some() && dim(q, "rows")? != rows {
                    continue;
                }
                let count = cols * rows;
                let violation =
                    score && (width.min(height) < bound("vcut_min", 0) || b.stack.height() == 400);
                let rank = (
                    violation,
                    (qty + count - 1) / count,
                    ((qty + count - 1) / count) as i64 * width as i64 * height as i64,
                    -count,
                );
                if best.as_ref().is_none_or(|(k, _)| rank < *k) {
                    best = Some((rank, (rot, w, h, cols, rows, width, height)))
                }
            }
        }
    }
    let (_, (rot, w, h, cols, rows, width, height)) =
        best.ok_or("E_PANEL no feasible array within size limits")?;
    let count = cols * rows;
    let panels = (qty + count - 1) / count;
    ensure(
        (count as usize).saturating_mul(art.len()) <= 600000,
        "panel primitive budget",
    )?;
    let size = Pt(width, height);
    let mut extra = vec![];
    let m = rail + gap;
    let mut units = vec![];
    for j in 0..rows {
        for i in 0..cols {
            let k = j * cols + i;
            let angle =
                (rot + if k % 2 != 0 && flag(q, "alternate", false)? {
                    180
                } else {
                    0
                }) % 360;
            let off = b.size.rotate(angle);
            units.push(Unit {
                id: format!("U{}", k + 1),
                delta: Pt(
                    m + i * (w + gap) - off.0.min(0),
                    m + j * (h + gap) - off.1.min(0),
                ),
                angle,
            })
        }
    }
    let outline = [Pt(0, 0), Pt(width, 0), size, Pt(0, height), Pt(0, 0)];
    for e in outline.windows(2) {
        extra.push(Mark::draw(
            "Edge_Cuts.gbr",
            "rail",
            "",
            "edge",
            e[0],
            e[1],
            100,
        ))
    }
    let anchor = extra[0].clone();
    for (k, val) in [
        ("rail", rail),
        ("fid_edge", rail / 2),
        ("fid", 1000),
        ("tooling", 2500),
    ] {
        if let Some(required) = lim[k].as_i64() {
            r.limit(k, &anchor, "frame", i64::from(val), required)
        }
    }
    let f = rail / 2;
    ensure(width >= 32000 && height >= 24000, "frame alignment space")?;
    for (i, at) in [
        Pt(f, f),
        Pt(width - f, f),
        Pt(f, height - f),
        Pt(width - f, height - f),
    ]
    .iter()
    .enumerate()
    {
        extra.push(Mark::draw(
            "NPTH.drl",
            &format!("tool-{i}"),
            "",
            "tooling",
            *at,
            *at,
            2500,
        ));
    }
    for (i, at) in [
        Pt(f, f + 6000),
        Pt(width - f, f + 6000),
        Pt(f, height - f - 6000),
    ]
    .iter()
    .enumerate()
    {
        for l in [1, b.stack.count()] {
            let id = format!("panel-fid-{i}");
            extra.push(Mark::draw(
                &fab::copper_name(l, b.stack.count()),
                &id,
                "",
                "fiducial",
                *at,
                *at,
                1000,
            ));
            extra.push(Mark::draw(&mask_layer(l), &id, "", "mask", *at, *at, 2000));
        }
    }
    let mut cuts = 0i64;
    let mut bridge = 0;
    if score {
        r.limit(
            "vcut_min",
            &anchor,
            "frame",
            width.min(height).into(),
            lim["vcut_min"].as_i64().unwrap_or(0),
        );
        if b.stack.height() == 400 {
            r.note("vcut_thickness", "error", "board", "switch to routing")
        }
        for a in art.iter().filter(|x| x.file.ends_with("_Cu.gbr")) {
            r.limit(
                "vcut_edge",
                a,
                "score",
                b.mech.edge(a.geom(), b.size).floor() as i64,
                lim["vcut_edge"].as_i64().unwrap_or(0),
            )
        }
        for i in 0..=cols {
            let x = m + i * w;
            extra.push(Mark::draw(
                "VScore.gbr",
                "score",
                "",
                "score",
                Pt(x, 0),
                Pt(x, height),
                100,
            ));
            cuts += i64::from(height)
        }
        for i in 0..=rows {
            let y = m + i * h;
            extra.push(Mark::draw(
                "VScore.gbr",
                "score",
                "",
                "score",
                Pt(0, y),
                Pt(width, y),
                100,
            ));
            cuts += i64::from(width)
        }
    } else {
        r.limit(
            "route_gap",
            &anchor,
            "corridor",
            gap.into(),
            lim["route_gap"]
                .as_i64()
                .unwrap_or(0)
                .max(2 * lim["router_radius"].as_i64().unwrap_or(0)),
        );
        bridge = num(q, "bridge", 4000)?;
        ensure(
            bridge >= 2000 && bridge % 2 == 0 && w.min(h) > bridge + gap * 2,
            "bridge width",
        )?;
        if b.mech.shape {
            r.note(
                "contour_route",
                "unsupported",
                "panel",
                "rectangular blank only; inner unit finish pass and tab strategy required",
            )
        }
        if p["status"] == "public_subset" {
            r.note(
                "tabs",
                "unknown",
                "panel",
                "confirm tab dimensions, bit and release sequence",
            )
        }
        for axis in 0..2 {
            let (across, along, step, len) = if axis == 0 {
                (cols, rows, w, h)
            } else {
                (rows, cols, h, w)
            };
            for i in 0..=across {
                for j in 0..along {
                    let x = m - gap / 2 + i * (step + gap);
                    let start = m + j * (len + gap);
                    let mid = start + len / 2;
                    let half = (gap + bridge) / 2;
                    let map = |y| if axis == 0 { Pt(x, y) } else { Pt(y, x) };
                    for (lo, hi) in [
                        (start - gap / 2, mid - half),
                        (mid + half, start + len + gap / 2),
                    ] {
                        extra.push(Mark::draw(
                            "NPTH_Route.drl",
                            &format!("mill-{}", extra.len()),
                            "",
                            "mill",
                            map(lo),
                            map(hi),
                            gap,
                        ));
                        cuts += i64::from(hi - lo)
                    }
                    if let Some(bites) = q.get("mouse_bites") {
                        let dia = dim(bites, "diameter")?;
                        let pitch = dim(bites, "pitch")?;
                        ensure(
                            dia % 2 == 0 && dia < gap && pitch >= dia + bound("hole_hole", 200),
                            "mouse bite spacing",
                        )?;
                        let span = (bridge - dia - 400) / (2 * pitch);
                        ensure((1..=32).contains(&span), "bite count")?;
                        for k in -span..=span {
                            let z = map(mid + k * pitch);
                            extra.push(Mark::draw(
                                "NPTH.drl",
                                &format!("bite-{}", extra.len()),
                                "",
                                "bite",
                                z,
                                z,
                                dia,
                            ))
                        }
                    }
                }
            }
        }
    }
    let transforms: Vec<_> = units
        .iter()
        .map(|u| json!({"id":u.id,"rotation":u.angle,"delta":xy(u.delta)}))
        .collect();
    let panel_area = i64::from(width) * i64::from(height);
    Ok(Layout {
        units,
        extra,
        size,
        info: json!({"method":method,"rail":rail,"gap":gap,"bridge":bridge,"rows":rows,"cols":cols,"count":count,"panels":panels,"production":panels*count,"excess":panels*count-qty,"size":xy(size),"area_um2":panel_area,"unit_um2":area,"utilization":count as f64*area/panel_area as f64,"separation_um":cuts,"instances":transforms}),
    })
}
pub fn cost(b: &Board, v: &Value, p: &Value, layout: &Layout, points: &Value) -> Res<Value> {
    let produced = layout.info["production"].as_i64().unwrap();
    let panels = layout.info["panels"].as_i64().unwrap();
    let mut sides = BTreeSet::new();
    let mut smt = 0;
    let mut tht = 0;
    let mut items = vec![];
    let mut absent = vec![];
    for x in &b.parts {
        if x.kind == "TP" || dnp(v, &x.id) {
            continue;
        }
        if thru(x) {
            tht += 1
        } else {
            smt += 1;
            sides.insert(x.face);
        }
        if let Some(mpn) = b.electrical.devices.get(&x.id) {
            items.push(json!({"ref":x.id,"mpn":mpn}))
        } else {
            absent.push(&x.id)
        }
    }
    let supply = if let Some(query) = v.get("supply") {
        let mut q = query.clone();
        ensure(q.is_object(), "supply")?;
        q["items"] = json!(items);
        q["boards"] = json!(produced);
        crate::supply::query(&q).unwrap_or_else(|e| json!({"unavailable":e}))
    } else {
        Value::Null
    };
    let panel = p["panel_usd"]
        .as_str()
        .and_then(|s| s.parse::<i64>().ok())
        .filter(|n| *n > 0 && *n < 1000000);
    let rates = &v["rates"];
    let rate = |k: &str, d| num(rates, k, d).map(i64::from);
    let pcb = panel.map(|price| panels * price * 1000000);
    let assy = (rate("smt", 25000)? * smt + rate("tht", 100000)? * tht) * produced;
    let setup = rate("setup", 25)? * 1000000;
    let stencil = rate("stencil", 18)? * 1000000 * sides.len() as i64;
    let fixture = if points["mode"] == "bed" {
        rate("contact", 500000)?
            * points["summary"]["point_count"].as_i64().unwrap()
            * layout.units.len() as i64
    } else {
        0
    };
    let test = rate("test", 150000)? * produced;
    let total = pcb.map(|n| n + assy + setup + stencil + fixture + test);
    Ok(
        json!({"status":"scenario_only","production":produced,"panel_count":panels,"panel_usd":panel,"micro_usd":{"pcb":pcb,"placement":assy,"stencil":stencil,"engineering":setup,"fixture":fixture,"test":test,"conversion":total,"conversion_per_produced":total.map(|x|x/produced)},"exclusions":["tax/freight/duty not included in conversion","finish, tooling, drilling surcharges, scrap and yield unknown","purchase reported separately"],"no_mpn":absent,"supply":supply}),
    )
}
