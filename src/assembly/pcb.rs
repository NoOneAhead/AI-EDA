//! Map existing board, footprint and manufacturing IR to a single right-handed product frame.
use super::*;
use crate::{
    footprint, lang, mfg,
    model::{Board, Pt},
};
fn xy(p: Pt) -> V {
    V(p.0 as f64, p.1 as f64, 0.)
}
fn pair(p: &Value) -> Res<Pt> {
    let int = |v: &Value| {
        v.as_i64()
            .filter(|x| (-3000000..=3000000).contains(x))
            .map(|x| x as i32)
            .ok_or("E_3D point".to_owned())
    };
    Ok(Pt(int(&p[0])?, int(&p[1])?))
}
fn at(p: V) -> Frame {
    Frame {
        p,
        ..Frame::default()
    }
}
fn board(desc: &Value) -> Res<(Board, Value, Value, Value)> {
    let path = Path::new(string(desc));
    if !path.is_dir() || string(desc).is_empty() {
        let code = if desc.is_object() {
            text(&desc["code"])?.to_owned()
        } else {
            read(path)?
        };
        let b = lang::parse(&code)?;
        let opts = mfg::settings(&b, &json!({}))?;
        return Ok((
            b,
            opts,
            Value::Null,
            json!({"board":fab::hash(&code),"mode":"placed_board"}),
        ));
    }
    let lock = parse(&read(&path.join("manifest.json"))?)?;
    let mut input = Value::Null;
    let mut src = String::new();
    for (name, digest) in obj(&lock["sha256"]) {
        ensure(
            !name.contains([':', '/', '\\']) && name != "..",
            "invalid CAM entry",
        )?;
        let s = read(&path.join(name))?;
        ensure(fab::hash(&s) == *digest, "CAM digest")?;
        if name == "source.board" {
            src = s;
        } else if matches!(
            name.as_str(),
            "settings.json" | "ir.json" | "stack.json" | "routes.json" | "dft.json"
        ) {
            input[name] = parse(&s)?;
        }
    }
    let ir = &input["ir.json"];
    let opt = &input["settings.json"];
    ensure(
        ir["schema"] == "ManufacturingIR/1"
            && ir["unit"] == "um"
            && opt.is_object()
            && !src.is_empty()
            && input["routes.json"].is_object(),
        "CAM inputs",
    )?;
    let mut b = lang::compile(&src, true)?;
    ensure(
        arr(&ir["parts"]).len() == b.parts.len() && b.stack.report() == input["stack.json"],
        "stack or part count mismatch",
    )?;
    let rows: Map<_> = arr(&ir["parts"])
        .iter()
        .map(|v| (string(&v["id"]).to_owned(), v))
        .collect();
    let pads: Map<_> = obj(&ir["base"])
        .filter(|(k, _)| k.ends_with("_Cu.gbr"))
        .flat_map(|(_, r)| arr(r))
        .filter(|p| p[2] == "pad")
        .map(|v| (string(&v[0]).to_string(), v))
        .collect();
    let mut i = 0;
    for p in &mut b.parts {
        let x = rows.get(&p.id).ok_or("E_3D missing part")?;
        let rot = x["rotation"].as_i64().ok_or("E_3D rotation")?;
        ensure(
            matches!(rot, 0 | 90 | 180 | 270)
                && p.face == x["face"].as_u64().unwrap_or(0) as usize
                && p.kind == x["package"]
                && mfg::art::dnp(opt, &p.id) == x["dnp"]
                && json!(b.electrical.devices.get(&p.id)) == x["part"],
            "inconsistent board instance",
        )?;
        p.rot = rot as i32;
        p.center = pair(&x["at"])?;
        for z in footprint::geometry(p).0 {
            let t = &mut b.pads[i];
            let actual = pads
                .get(&z.id)
                .ok_or_else(|| format!("E_3D missing land {}", z.id))?;
            ensure(
                z.id == t.id && actual[4] == z.at.0 && actual[5] == z.at.1 && actual[1] == t.net,
                "land/pose mismatch",
            )?;
            t.size = z.size;
            t.at = z.at;
            i += 1
        }
    }
    Ok((
        b,
        opt.clone(),
        input,
        json!({"manifest":hash(&lock),"board":fab::hash(&src),"engine":lock["engine"],"mode":"CAM placement and land cross-check"}),
    ))
}
fn component_meta(role: &str, source: &Value) -> Value {
    json!({"role":role,"origin":"pcb","source":source})
}
fn blank(w: f64, h: f64) -> Vec<V> {
    vec![O, X * w, V(w, h, 0.), Y * h]
}
fn holes(b: &Board, cam: &Value) -> Res<Vec<Vec<V>>> {
    let mut r = vec![];
    for h in &b.mech.holes {
        r.push(capsule(xy(h.a), xy(h.z), h.dia as f64 * 0.5, 48))
    }
    for p in &b.pads {
        if p.drill > 0 {
            r.push(circle(xy(p.at), p.drill as f64 * 0.5, 32));
        }
    }
    for (_, route) in obj(&cam["routes.json"]["routes"]) {
        for via in arr(&route["vias"]) {
            r.push(circle(xy(pair(via)?), b.rules.drill as f64 * 0.5, 16));
        }
    }
    Ok(r)
}
fn supplied(model: &Value, index: usize, mode: &str) -> Res<f64> {
    let row = &model["dimensions"][index];
    let x = match mode {
        "max" => &row[2],
        "min" => &row[0],
        _ => &row[1],
    };
    [x, &row[1], &row[2], &row[0]]
        .into_iter()
        .find(|x| !x.is_null())
        .map(pos)
        .ok_or("E_3D missing dimension")?
}
pub fn project(s: &mut Scene, d: &Value, desc: &Value) -> Res<()> {
    let (b, settings, cam, source) = board(desc)?;
    let catalog = parse(&read(
        &crate::catalog::root()?.join("mechanical/packages.a3lib"),
    )?)?;
    ensure(
        catalog["unit"] == "um" && catalog["schema"] == 1,
        "mechanical library",
    )?;
    s.source = source;
    s.source["mechanical"] = json!(hash(&catalog));
    let w = b.size.0 as f64;
    let h = b.size.1 as f64;
    let thick = b.stack.height() as f64;
    let mut paths = vec![if b.mech.shape {
        b.mech.rings[0].iter().copied().map(xy).collect()
    } else {
        blank(w, h)
    }];
    for path in b.mech.rings.iter().skip(usize::from(b.mech.shape)) {
        paths.push(path.iter().copied().map(xy).collect())
    }
    let bores = holes(&b, &cam)?;
    let holes_count = bores.len();
    paths.extend(bores);
    let stack = b.stack.report();
    let mut z = 0.;
    let mut layers = vec![];
    for layer in arr(&stack["layers"]) {
        let copper = pos(&layer["copper"])?;
        layers.push(json!({"id":layer["id"],"z_um":z-copper*0.5,"copper_um":copper,"net":layer["net"],"role":layer["role"]}));
        z -= copper + layer["below"]["thickness"].as_f64().unwrap_or(0.);
    }
    ensure((z + thick).abs() < EPS, "stack closure")?;
    s.add("pcb".into(),at(-Z*(thick*0.5)),&rings(&paths,thick),json!({"role":"pcb","origin":"pcb","source":"board + nominal stack","layers":layers,"drill_count":holes_count,"chord_error_um":4}),0.)?;
    let mut coverage = vec![];
    let mut dnp = vec![];
    let mut headers = vec![];
    let mut targets = vec![];
    let mode = d["dimensions"].as_str().unwrap_or("max");
    ensure(matches!(mode, "max" | "min" | "nominal"), "dimensions mode")?;
    let mut pad_index = 0;
    let mut pad_count = 0;
    let mut missing = 0;
    for p in &b.parts {
        let id = &p.id;
        let m = b
            .electrical
            .devices
            .get(id)
            .map(String::as_str)
            .unwrap_or("");
        let t = mfg::art::dnp(&settings, id);
        if t {
            dnp.push(id.clone())
        }
        let fitted = !t && p.kind != "TP";
        let bottom = p.face > 1;
        let face = if bottom { -thick } else { 0. };
        let f = Frame::new(
            xy(p.center) + Z * face,
            Z * p.rot as f64,
            [bottom, false, bottom],
        );
        let model = d["packages"]
            .get(m)
            .or_else(|| d["packages"].get(&p.kind))
            .unwrap_or(&catalog["models"][m]);
        let known = model.is_object();
        if known {
            ensure(
                (model["package"] == p.kind || model["package"] == "*")
                    && model.get("unit").is_none_or(|x| x == "um")
                    && model["source"].is_string(),
                "model binding, source or unit",
            )?
        }
        if known {
            package::dimensions(model)?;
        }
        let family = string(&model["family"]);
        let mut local = p.clone();
        local.rot = 0;
        local.face = 1;
        local.center = Pt(0, 0);
        let (pads, court) = footprint::geometry(&local);
        let top = if known {
            supplied(model, 2, mode)?
        } else {
            number(d, "estimated_height", 2000.)?
        };
        let seating = d["seating"].get(id).or_else(|| d["seating"].get("default"));
        let solder = seating.map(num).transpose()?.unwrap_or(0.);
        let name = format!("part/{id}");
        let through = pads.iter().any(|v| v.drill != 0);
        let offset = if through { 0. } else { solder };
        ensure(offset >= 0., "standoff")?;
        let source = if known {
            model["source"].clone()
        } else {
            json!("footprint courtyard and estimated height")
        };
        let tol = number(d, "placement_tolerance", 0.)?;
        let mut pin1 = None;
        if fitted {
            let (x, y) = if known {
                (supplied(model, 0, mode)?, supplied(model, 1, mode)?)
            } else {
                (
                    (court.hi.0 - court.lo.0) as f64,
                    (court.hi.1 - court.lo.1) as f64,
                )
            };
            let mut meta = component_meta("component", &source);
            let complete = known
                && arr(&model["dimensions"]).len() == 3
                && arr(&model["dimensions"]).iter().all(|a| a[2].is_number())
                && (family != "header"
                    || ["post", "pin", "oal"]
                        .iter()
                        .all(|k| model[*k][2].is_number() && model[*k][0].is_number()))
                && (!through || family == "header");
            let quality = if !known || model["estimate"] == true {
                "estimate"
            } else if !complete || !through && seating.is_none() {
                "unknown"
            } else {
                "conditional"
            };
            if matches!(quality, "unknown" | "estimate") {
                missing += 1
            }
            let sid = d["identities"]
                .get(&name)
                .cloned()
                .unwrap_or_else(|| json!(&hash(&json!(["object", d["namespace"], name]))[..24]));
            meta["ref"] = json!(id);
            meta["stable_id"] = sid.clone();
            meta["mpn"] = json!(m);
            meta["package"] = json!(p.kind);
            meta["seating"] = f.data();
            meta["quality"] = json!(quality);
            meta["seat"] = json!(true);
            meta["envelope"] = json!(true);
            meta["level"] = json!(if known { "L1" } else { "L0" });
            meta["rotation"] = json!(p.rot);
            meta["face"] = json!(p.face);
            let body = if matches!(family, "electrolytic" | "can") {
                cylinder(x * 0.5, top)
            } else {
                cuboid(x, y, top)
            };
            s.add(
                name.clone(),
                f.then(at(Z * (offset + top * 0.5))),
                &body,
                meta,
                tol,
            )?;
            let mut c = json!({"ref":id,"id":sid,"mpn":m,"package":p.kind,"body_um":[x,y,top],"dimensions":model["dimensions"],"basis":mode,"source":source,"solder_um":seating,"quality":quality,"page":model["page"],"revision":model["revision"],"tip_above_surface_um":top+offset,"bounded_max":complete});
            if family == "header" {
                let post = pos(&model["post"][if mode == "max" {
                    2
                } else if mode == "min" {
                    0
                } else {
                    1
                }])?;
                let tail = pos(&model["oal"][1])? - pos(&model["post"][1])? - top;
                c["tail_below_pcb_um"] = json!(tail - thick);
                c["tip_above_surface_um"] = json!(top + post);
                let wh = f.vector(V(x, y, 0.)).abs();
                headers.push((id.clone(), p.center, wh.0, wh.1, top + post));
            }
            for (key, local, shape, mut meta) in package::features(model)? {
                meta["origin"] = json!("pcb");
                meta["ref"] = json!(id);
                meta["owner"] = json!(name);
                s.add(
                    format!("detail/{id}/{key}"),
                    f.then(local),
                    &shape,
                    meta,
                    tol,
                )?;
            }
            coverage.push(c)
        }
        for pad in pads {
            let land = &b.pads[pad_index];
            pad_index += 1;
            pad_count += 1;
            let pin = f.point(xy(pad.at));
            ensure(
                (pin - xy(land.at) - Z * face).norm() < EPS && land.id == pad.id,
                "Pin/land handedness",
            )?;
            if pin1.is_none() {
                pin1 = Some(pin.a())
            }
            let cu = b.stack.copper[p.face - 1].thickness as f64;
            let len = pad.size.0 as f64;
            let wid = pad.size.1 as f64;
            let pad_shape = if pad.drill > 0 {
                rings(
                    &[
                        circle(O, len * 0.5, 36),
                        circle(O, pad.drill as f64 * 0.5, 32),
                    ],
                    cu,
                )
            } else if pad.round {
                cylinder(len * 0.5, cu)
            } else {
                cuboid(len, wid, cu)
            };
            let meta = json!({"origin":"pcb","role":"pad","passive":true,"owner":name,"ref":id,"pin":pad.id,"net":land.net,"face":p.face,"at":pin.a(),"bore_um":pad.drill,"exposed":pad.window,"source":"footprint"});
            s.add(
                format!("pad/{}", pad.id),
                f.then(at(xy(pad.at) - Z * (cu * 0.5))),
                &pad_shape,
                meta,
                0.,
            )?;
            if p.kind == "TP" && !t {
                targets.push(
                    json!({"pin":pad.id,"at":[land.at.0,land.at.1],"net":land.net,"face":p.face}),
                )
            }
            if !fitted {
                continue;
            }
            let (def, center) = if family == "header" {
                let post = pos(&model["post"][if mode == "max" {
                    2
                } else if mode == "min" {
                    0
                } else {
                    1
                }])?;
                let tail = pos(&model["oal"][1])? - pos(&model["post"][1])? - top;
                let width = pos(&model["pin"][1])?;
                (
                    cuboid(width, width, tail + top + post),
                    xy(pad.at) + Z * ((top + post - tail) * 0.5),
                )
            } else if pad.drill > 0 {
                (
                    cylinder(pad.drill as f64 * 0.32, top + thick + 1000.),
                    xy(pad.at) + Z * ((top - thick - 1000.) * 0.5),
                )
            } else if family == "bga" {
                let r = len.min(wid) * 0.4;
                (json!({"kind":"sphere","radius":r}), xy(pad.at) + Z * r)
            } else {
                let dz = (offset + top * 0.35).max(1.);
                let width = model["lead_width"][2].as_f64().unwrap_or(wid * 0.8);
                let sx = if pad.window { len } else { len * 0.75 };
                (cuboid(sx, width.min(wid), dz), xy(pad.at) + Z * (dz * 0.5))
            };
            s.add(format!("pin/{}",pad.id),f.then(at(center)),&def,json!({"origin":"pcb","role":"pin","owner":name,"ref":id,"pin":pad.id,"net":land.net,"seat":true,"envelope":true,"land":pin.a(),"source":source,"geometry":if family=="header"{"square post REF"}else{"land-based envelope"}}),tol)?;
        }
        if fitted {
            let c = coverage.last_mut().unwrap();
            c["pin1_um"] = json!(pin1);
            c["frame"] = f.data();
        }
    }
    if let Some(rows) = cam["dft.json"]["points"].as_array() {
        targets = rows.clone()
    }
    let mut hardware = vec![];
    for hole in &b.mech.holes {
        hardware.push(json!({"id":hole.id,"from":[hole.a.0,hole.a.1],"to":[hole.z.0,hole.z.1],"diameter":hole.dia,"plated":hole.plated,"land":hole.land}));
    }
    s.board = json!({"summary":{"size_um":[w,h,thick],"placed":coverage.len(),"missing_or_partial":missing,"pads":pad_count,"mechanical_holes":hardware.len(),"dnp":dnp,"probe_targets":targets.len()},"coverage":coverage,"holes":hardware,"layers":layers,"targets":targets,"condition":"Nominal profile, package envelopes, no solder fillets or warpage"});
    if let Some(c) = d.get("case") {
        for (id, _) in obj(&c["posts"]) {
            ensure(
                c.get("fasteners").is_some()
                    && b.mech
                        .holes
                        .iter()
                        .any(|h| h.id == *id && !h.plated && h.a == h.z),
                "post has no mounting hole",
            )?
        }
        for (id, _) in obj(&c["openings"]) {
            ensure(
                c.get("plug").is_some() && headers.iter().any(|h| h.0 == *id),
                "opening has no matching connector",
            )?
        }
        enclosure(s, c, &b, &headers)?
    }
    if let Some(probe) = d.get("probe") {
        ensure(!targets.is_empty(), "no probe targets")?;
        probes(s, probe, &targets, thick)?
    }
    Ok(())
}

fn motion(s: &mut Scene, id: String, v: Value) -> Res<()> {
    ensure(s.motions.get(&id).is_none(), "duplicate motion")?;
    s.motions[id] = v;
    Ok(())
}
fn enclosure(
    s: &mut Scene,
    c: &Value,
    b: &Board,
    headers: &[(String, Pt, f64, f64, f64)],
) -> Res<()> {
    let w = b.size.0 as f64;
    let h = b.size.1 as f64;
    let t = b.stack.height() as f64;
    let z = pos(&c["top"])?;
    let base = pos(&c["bottom"])?;
    let wall = pos(&c["wall"])?;
    let side = pos(&c["side"])?;
    let bottom = -t - base;
    let outx = w + 2. * (side + wall);
    let outy = h + 2. * (side + wall);
    let origin = V(-side - wall, -side - wall, 0.);
    let mut lid = vec![blank(outx, outy)];
    let info = |k: &str, owner: &str| json!({"origin":"case","owner":owner,"role":k,"source":"declared case parameters"});
    let mid = V(w * 0.5, h * 0.5, 0.);
    s.add(
        "case/base".into(),
        at(mid + Z * (bottom - wall * 0.5)),
        &cuboid(outx, outy, wall),
        info("base", "housing"),
        0.,
    )?;
    let cz = (z + bottom) * 0.5;
    for (k, p, x, y) in [
        ("left", V(-side - wall * 0.5, h * 0.5, cz), wall, outy),
        ("right", V(w + side + wall * 0.5, h * 0.5, cz), wall, outy),
        (
            "front",
            V(w * 0.5, -side - wall * 0.5, cz),
            w + 2. * side,
            wall,
        ),
        (
            "back",
            V(w * 0.5, h + side + wall * 0.5, cz),
            w + 2. * side,
            wall,
        ),
    ] {
        s.add(
            format!("case/{k}"),
            at(p),
            &cuboid(x, y, z - bottom),
            info("wall", "housing"),
            0.,
        )?;
    }
    let mut openings = vec![];
    if let Some(plug) = c.get("plug") {
        let clearance = number(plug, "opening_gap", 300.)?;
        let travel = pos(&plug["travel"])?;
        for (id, p, x, y, tip) in headers {
            let center = xy(*p);
            let h = pos(&plug["height"])?;
            let width = x + 2. * pos(&plug["overhang"])?;
            let depth = y + 2. * pos(&plug["overhang"])?;
            let k = format!("plug/{id}");
            let off = c["openings"].get(id);
            if c["closed"] != true && off != Some(&Value::Bool(false)) {
                let loc = off.map(pair).transpose()?.map(xy).unwrap_or(center);
                let wh = V(width + 2. * clearance, depth + 2. * clearance, 0.);
                ensure(wh.0 > 0. && wh.1 > 0., "opening")?;
                lid.push(
                    blank(wh.0, wh.1)
                        .into_iter()
                        .map(|p| p + loc - origin - wh * 0.5)
                        .collect(),
                );
                openings.push(json!({"ref":id,"at":loc.a(),"size":wh.a()}));
            }
            let seated = number(plug, "engagement", 0.)?;
            ensure(
                seated >= 0. && seated <= *tip && seated <= h,
                "plug engagement",
            )?;
            s.add(k.clone(),at(center+Z*(tip-seated+h*0.5)),&cuboid(width,depth,h),json!({"origin":"case","role":"plug","source":"declared plug envelope","passive":true,"ref":id}),0.)?;
            for (label, from, to) in [("insert", travel, 0.), ("extract", 0., travel)] {
                motion(
                    s,
                    format!("{label}/{id}"),
                    json!({"object":k,"from":[0,0,from],"to":[0,0,to],"ignore":[format!("part/{id}")],"gap":number(plug,"gap",0.)?}),
                )?
            }
        }
    }
    if c["combine_openings"] == true {
        // Merge only with explicit permission. Each joint rectangular aperture is recorded.
        let mut boxes: Vec<(V, V)> = Vec::new();
        for r in lid.drain(1..) {
            let (mut lo, mut hi) = (r[0], r[2]);
            while let Some(i) = boxes
                .iter()
                .position(|(a, b)| lo.0 <= b.0 && lo.1 <= b.1 && hi.0 >= a.0 && hi.1 >= a.1)
            {
                let (a, b) = boxes.remove(i);
                lo = lo.min(a);
                hi = hi.max(b)
            }
            boxes.push((lo, hi))
        }
        for (lo, hi) in boxes {
            lid.push(
                blank(hi.0 - lo.0, hi.1 - lo.1)
                    .into_iter()
                    .map(|v| v + lo)
                    .collect(),
            )
        }
    }
    for r in lid.iter().skip(1) {
        ensure(
            r[0].0 > 0. && r[0].1 > 0. && r[2].0 < outx && r[2].1 < outy,
            "aperture outside cover",
        )?;
    }
    s.board["apertures"] = json!(
        lid.iter()
            .skip(1)
            .map(|r| [(r[0] + origin).a(), (r[2] + origin).a()])
            .collect::<Vec<_>>()
    );
    s.add(
        "case/lid".into(),
        at(origin + Z * (z + wall * 0.5)),
        &rings(&lid, wall),
        info("lid", "housing"),
        0.,
    )?;
    motion(
        s,
        "close".into(),
        json!({"object":"case/lid","from":[0,0,z+wall+10000.],"to":[0,0,0],"contact":["housing"],"install":true}),
    )?;
    let mut fit = vec![];
    if let Some(hw) = c.get("fasteners") {
        let stud = pos(&hw["post_diameter"])?;
        let bolt = pos(&hw["shaft"])?;
        let washer = pos(&hw["washer"])?;
        let head = pos(&hw["head"])?;
        let hh = pos(&hw["head_height"])?;
        let wt = pos(&hw["washer_height"])?;
        ensure(bolt < stud && bolt < washer, "fastener dimensions")?;
        for hole in &b.mech.holes {
            if hole.plated || hole.a != hole.z {
                continue;
            }
            let id = &hole.id;
            let center = xy(hole.a);
            let p = c["posts"]
                .get(id)
                .map(pair)
                .transpose()?
                .map(xy)
                .unwrap_or(center);
            let owner = format!("fix/{id}");
            let shank = format!("shaft/{id}");
            let head_id = format!("head/{id}");
            let screw_center = center;
            let ring = |d: f64, h: f64| {
                rings(
                    &[circle(O, d * 0.5, 48), circle(O, bolt * 0.5 + 10., 40)],
                    h,
                )
            };
            for (part, center, def) in [
                ("post", p - Z * (t + base * 0.5), ring(stud, base)),
                ("washer", screw_center + Z * (wt * 0.5), ring(washer, wt)),
                (
                    "shaft",
                    screw_center + Z * ((wt - t - base) * 0.5),
                    cylinder(bolt * 0.5, t + base + wt),
                ),
                (
                    "head",
                    screw_center + Z * (wt + hh * 0.5),
                    cylinder(head * 0.5, hh),
                ),
            ] {
                let mut meta = info(part, &owner);
                meta["seat"] = json!(true);
                s.add(format!("{part}/{id}"), at(center), &def, meta, 0.)?;
            }
            let driver = format!("driver/{id}");
            let len = pos(&hw["driver_length"])?;
            let mut m = info("driver", &owner);
            m["passive"] = json!(true);
            s.add(
                driver.clone(),
                at(center + Z * (wt + hh + len * 0.5)),
                &cylinder(pos(&hw["driver"])? * 0.5, len),
                m,
                0.,
            )?;
            motion(
                s,
                format!("drive/{id}"),
                json!({"object":driver,"from":[0,0,len],"to":[0,0,0],"ignore":["case/lid",owner]}),
            )?;
            motion(
                s,
                format!("screw/{id}"),
                json!({"object":head_id,"also":[shank],"from":[0,0,base+t+hh+wt+5000.],"to":[0,0,0],"ignore":["case/lid",owner],"contact":["case/base"]}),
            )?;
            fit.push(json!({"hole":id,"post":p.a(),"offset_um":(p-center).norm(),"radial_um":(hole.dia as f64-bolt)*0.5,"axis_allowance_um":number(hw,"axis_tolerance",0.)?}));
        }
    }
    if c["insert_board"] == true {
        let moving: Vec<_> = s
            .nodes
            .iter()
            .filter(|n| matches!(n.kind(), "component" | "pin") || n.id.starts_with("detail/"))
            .map(|n| &n.id)
            .collect();
        let ignore: Vec<_> = s
            .nodes
            .iter()
            .filter(|n| matches!(n.kind(), "lid" | "head" | "washer" | "shaft"))
            .map(|n| &n.id)
            .collect();
        let contact: Vec<_> = s
            .nodes
            .iter()
            .filter(|n| n.kind() == "post")
            .map(|n| &n.id)
            .collect();
        let v = json!({"object":"pcb","also":moving,"ignore":ignore,"contact":contact,"from":[0,0,z+t+wall+1000.],"to":[0,0,0]});
        motion(s, "place_board".into(), v)?;
    }
    s.board["fit"] = json!(fit);
    s.board["case"] = json!({"size":[outx,outy,z-bottom+2.*wall],"inner":[outx-2.*wall,outy-2.*wall,z-bottom],"openings":openings,"volume_mm3":outx*outy*(z-bottom+2.*wall)/1e9});
    Ok(())
}
fn probes(s: &mut Scene, p: &Value, targets: &[Value], t: f64) -> Res<()> {
    let len = pos(&p["length"])?;
    let radius = pos(&p["diameter"])? * 0.5;
    let travel = pos(&p["travel"])?;
    for point in targets {
        let bottom = point["face"] != 1;
        let dir = if bottom { -Z } else { Z };
        let z = if bottom { -t } else { 0. };
        let pin = text(&point["pin"])?;
        let name = format!("probe/{pin}");
        let hit = xy(pair(&point["at"])?) + Z * z;
        let pad = s.get(&format!("pad/{pin}"))?;
        ensure(
            pad.meta["net"] == point["net"]
                && pad.meta["face"] == point["face"]
                && (V::parse(&pad.meta["at"])? - hit).norm() < EPS,
            "fixture target differs from land",
        )?;
        let size = pad.bounds.size();
        ensure(
            radius * 2. <= size.0.min(size.1) + EPS
                && point["diameter"]
                    .as_f64()
                    .is_none_or(|d| radius * 2. <= d + EPS),
            "probe tip outside qualified contact",
        )?;
        let pad = s.get(&format!("pad/{pin}"))?;
        ensure(
            pad.meta["net"] == point["net"]
                && (pad.frame.p - hit).abs().0 < EPS
                && (pad.frame.p - hit).abs().1 < EPS,
            "probe target",
        )?;
        s.add(name.clone(),at(hit+dir*(len*0.5)),&cylinder(radius,len),json!({"origin":"pcb","passive":true,"role":"probe","net":point["net"],"source":"declared fixture","pin":pin}),0.)?;
        if let Some(body) = p.get("barrel") {
            let diameter = pos(&body["diameter"])?;
            let free = pos(&body["free"])?;
            ensure(diameter >= radius * 2. && free < len, "barrel geometry")?;
            let id = format!("barrel/{pin}");
            s.add(id.clone(),at(hit+dir*((len+free)*0.5)),&cylinder(diameter*0.5,len-free),json!({"origin":"pcb","passive":true,"role":"barrel","net":point["net"],"source":"declared fixture","pin":pin}),0.)?;
            motion(
                s,
                id.clone(),
                json!({"object":id,"from":(dir*travel).a(),"to":[0,0,0],"gap":number(p,"gap",0.)?,"ignore":p["before_cover"].as_bool().unwrap_or(false).then_some(["case/lid"])}),
            )?;
        }
        motion(
            s,
            name.clone(),
            json!({"object":name,"from":(dir*travel).a(),"to":[0,0,0],"gap":number(p,"gap",0.)?,"ignore":p["before_cover"].as_bool().unwrap_or(false).then_some(["case/lid"]),"contact":["pcb"],"target":point}),
        )?;
    }
    Ok(())
}
