//! Standalone buck supply on the ordinary HDI placement, route and DFT path.
//! No imported locations, paths or historical electrical screening results.
use super::*;
use assembly::{Assembly, Assignment, Book as Cards, power, stock, text, verify_ports};

/// Follow actual pin numbers from the local device book. Editable site
/// names and passive/driver labels cannot waive a power-port obligation.
pub(in crate::hdi) fn external_ports(b: &Board, posts: &Set<&str>) -> Res<Set<String>> {
    filtered_outputs(&b.d.parts, &b.d.ground, b.d.rules.power.is_some(), posts)
}

// The supported cells have exactly two passive edges at SW and at FB.
// A third edge, a parallel substitute or an unsigned endpoint is ambiguous.
fn neighbors<'a>(
    parts: &'a [Part],
    owner: &Part,
    net: &str,
    verified: &Set<&str>,
) -> Res<Map<&'a str, &'a String>> {
    let mut edges = Map::new();
    for p in parts {
        if p.id == owner.id || !p.bind.values().any(|v| v == net) {
            continue;
        }
        let other = p
            .bind
            .values()
            .find(|v| v.as_str() != net)
            .ok_or("E_BUCK short")?;
        require(
            p.bind.len() == 2
                && verified.contains(p.id.as_str())
                && p.package.as_ref().is_some_and(|pkg| pkg.sites.len() == 2)
                && edges.insert(other.as_str(), &p.mpn).is_none(),
            "unverified or parallel buck edge",
        )?;
    }
    require(edges.len() == 2, "incomplete or ambiguous buck cell")?;
    Ok(edges)
}

fn filtered_outputs(
    parts: &[Part],
    ground: &str,
    power: bool,
    posts: &Set<&str>,
) -> Res<Set<String>> {
    let mut rails = Set::new();
    // Keep ordinary through-hole boards independent of the power-device book.
    // A referenced power device must retain the identity it was imported with.
    let mut sources = Map::new();
    let mut verified = Set::new();
    for part in parts {
        let Some(reference) = part
            .package
            .as_ref()
            .and_then(|pkg| pkg.source["ref"].as_str())
            .filter(|r| r.starts_with("power/devices/"))
        else {
            continue;
        };
        if !sources.contains_key(part.mpn.as_str()) {
            sources.insert(part.mpn.as_str(), crate::catalog::load(&part.mpn, false)?);
        }
        require(
            reference
                == format!(
                    "power/devices/{}.json sha256={}",
                    part.mpn,
                    sources[part.mpn.as_str()].digest
                ),
            "power device source identity",
        )?;
        verified.insert(part.id.as_str());
    }
    if sources.is_empty() && !power {
        return Ok(rails);
    }
    let (index, _, _) = manifest("buck")?;
    if !parts.iter().any(|p| p.mpn == index.regulator) {
        return Ok(rails);
    }
    // Connector identity is independent of editable paste and drill features.
    // Do not infer the absence of external pins from a missing hole.
    for part in parts.iter().filter(|p| p.mpn == index.headers.power) {
        let pkg = part
            .package
            .as_ref()
            .ok_or("E_HDI missing power post geometry")?;
        require(
            pkg.sites.len() == 4
                && pkg.sites.iter().all(|s| {
                    pkg.lands
                        .get(&s.4)
                        .is_some_and(|l| l.pth_um.is_some() && l.paste == Pt(0, 0))
                }),
            "power header requires plated posts",
        )?;
    }
    let card = sources
        .get(index.regulator.as_str())
        .ok_or("E_BUCK regulator source")?;
    let pin = |name: &str| -> Res<String> {
        let pins = card.raw["pins"].as_array().ok_or("E_BUCK pins")?;
        let mut matches = pins.iter().filter(|p| p["name"] == name);
        let p = matches.next().ok_or("E_BUCK reference terminal")?;
        require(
            matches.next().is_none() && p["number"].is_u64(),
            "ambiguous reference terminal",
        )?;
        Ok(p["number"].to_string())
    };
    let mut distinct = Set::new();
    let mut cells = Vec::new();
    for u in parts.iter().filter(|p| p.mpn == index.regulator) {
        let node = |name: &str| -> Res<&str> {
            u.bind
                .get(&pin(name)?)
                .map(String::as_str)
                .ok_or_else(|| format!("E_BUCK missing {name}"))
        };
        let (sw, cb, fb, vin) = (node("SW")?, node("CB")?, node("FB")?, node("VIN")?);
        let mut taps = neighbors(parts, u, sw, &verified)?;
        let boot = taps.remove(cb).ok_or("E_BUCK bootstrap")?;
        let (out, coil) = taps.pop_first().ok_or("E_BUCK inductor")?;
        let feedback = neighbors(parts, u, fb, &verified)?;
        let upper = *feedback.get(out).ok_or("E_BUCK output feedback")?;
        let lower = *feedback.get(ground).ok_or("E_BUCK feedback return")?;
        require(
            verified.contains(u.id.as_str())
                && node("GND")? == ground
                && node("EN")? == vin
                && vin != ground
                && !posts.contains(sw)
                && !posts.contains(cb)
                && [sw, cb, fb, out]
                    .into_iter()
                    .all(|k| k != ground && k != vin && distinct.insert(k)),
            "unverified regulator or shorted buck cell",
        )?;
        let parameter = |mpn: &String, key: &str| {
            let values = &sources[mpn.as_str()].raw["parameters"];
            // The caller can submit a valid catalog record on the wrong edge.
            // Distinguish that structural mismatch from a bad numerical value.
            require(values.get(key).is_some(), "buck component on wrong edge")?;
            scalar(values, key)
        };
        let pair = [parameter(upper, "r_ohm")?, parameter(lower, "r_ohm")?];
        cells.push((coil, parameter(coil, "l_h")?, boot, upper, lower, pair));
        if posts.contains(out) {
            rails.insert(out.to_owned());
        }
    }
    // Match a complete signed book. Never pool individual recommendations.
    let fits = |book: &Book| {
        book.regulator == index.regulator
            && book.headers.power == index.headers.power
            && cells.iter().all(|&(coil, l_h, boot, upper, lower, pair)| {
                boot == &book.boot
                    && book.resistors.contains(upper)
                    && book.resistors.contains(lower)
                    && book.recommendations.iter().any(|r| {
                        coil == &r.inductor
                            && (l_h - r.l_h).abs() < 1e-15
                            && r.allowed_pairs_ohm.contains(&pair)
                    })
            })
    };
    if !fits(&index) {
        require(
            fits(&manifest("phase_control/buck")?.0),
            "inconsistent buck book",
        )?;
    }
    Ok(rails)
}

fn geometry(q: &Request) -> Pt {
    let [w, h] = q.size_mm.map(|v| (1000. * v).round() as i32);
    Pt(w, h)
}

/// Projection for carrier::project::check_rules only. The source spec stays intact.
pub(in crate::hdi) fn geometry_spec(spec: &Value) -> V {
    let q: Request = parse(spec)?;
    q.check()?;
    Ok(json!({"size_um":geometry(&q),"layers":4}))
}

fn header(b: &mut Cards, d: &Value) -> Res<String> {
    let mpn = text(&d["interfaces"]["headers"], "power")?;
    let part = crate::catalog::query(mpn, None)?;
    require(
        part["sha256"] == d["sha256"][mpn]
            && part["parameters"]["pitch_um"] == 2540
            && !b.parts.contains_key(mpn),
        "unverified or shadowed power header",
    )?;
    carrier::catalog_part(b, &part)?;
    Ok(mpn.into())
}

fn header_design(b: &Cards, mpn: &str) -> V {
    let card = b.get(mpn)?;
    let [tool, bore, wall]: [i32; 3] = parse(&b.interfaces["pth_um"])?;
    let pads: [[i32; 4]; 4] = card
        .pads_um
        .as_slice()
        .try_into()
        .map_err(|_| "E_BUCK 2x2 connector")?;
    let land = pads[0][2];
    require(
        tool == bore + 2 * wall
            && wall > 0
            && card.pth_um == [[tool, bore, wall]; 4]
            && pads.iter().all(|p| p[2..] == [land, land])
            && pads.iter().enumerate().all(|(i, p)| {
                p[0] == pads[0][0] + 2540 * (i as i32 / 2)
                    && p[1] == pads[0][1] - 2540 * (i as i32 % 2)
            }),
        "power header pitch or ordinal",
    )?;
    let drill = carrier::project::drill::plan(&json!({"through_um":[tool,bore,land]}), 15)?;
    require(
        drill["through_um"][2] == land,
        "insufficient fixed header annular ring",
    )?;
    Ok(
        json!({"mpn":mpn,"positive":[1,3],"return":[2,4],"annulus":drill,
        "pth_um":[tool,bore,wall],"fit_verified":false,
        "scope":"Artwork pressure only; pin fit, simultaneous loading and mating remain open"}),
    )
}

/// Rebuild the installed two-terminal drawings for the ordinary sheet renderer.
pub(in crate::hdi) fn symbols(board: &Board, directory: &str) -> Res<Cards> {
    let (directory, embedded) = match directory {
        "buck" => (directory, false),
        "phase_control/buck" => (directory, true),
        "ether/buck" => ("buck", true),
        _ => return Err("E_BUCK unknown symbol book".into()),
    };
    let (index, _, digest) = manifest(directory)?;
    let mut b = Cards::read("mcu_carrier", "MCUCarrierParts/1")?;
    b.parts.clear();
    let mut a = Assembly::default();
    let mut record = json!({"book_sha256":digest,"parts":{},"sha256":{}});
    for p in &board.d.parts {
        if p.mpn == index.headers.power || p.mpn == index.regulator {
            continue;
        }
        let name = &p.mpn;
        let member = index.common().any(|m| m == name)
            || index.recommendations.iter().any(|r| r.inductor == *name);
        let reference = p.package.as_ref().and_then(|p| p.source["ref"].as_str());
        if embedded && !member && !reference.is_some_and(|s| s.starts_with("power/devices/")) {
            continue;
        }
        require(member, "passive outside buck index")?;
        let d = crate::catalog::load(name, false)?;
        if embedded {
            require(
                reference
                    .is_some_and(|s| s == format!("power/devices/{name}.json sha256={}", d.digest)),
                "embedded power symbol identity",
            )?;
        }
        record["parts"][name] = d.raw.clone();
        record["sha256"][name] = json!(d.digest);
        power::import(&mut b, &record, name)?;
        let nets = ["1", "2"].map(|k| p.bind.get(k).map(String::as_str).unwrap_or(""));
        require(!nets.contains(&""), "unbound buck passive")?;
        a.add(&b, &p.id, name, Assignment::ordered(&nets))?;
    }
    // The embedded supply uses the original catalog lands, not the
    // independent supply's revision overlay. Sheet validation checks each pad.
    if !embedded {
        assembly::lands::apply_imported("buck", &b, &mut a, &library()?, &record)?;
    }
    for p in &a.parts {
        let card = b.parts.get_mut(text(p, "mpn")?).ok_or("E_BUCK symbol")?;
        for (i, pad) in card.pads_um.iter_mut().enumerate() {
            let Pt(x, y): Pt = parse(&p["package"]["sites"][i][3])?;
            let Pt(w, h): Pt = parse(&p["package"]["lands"][(i + 1).to_string()]["size"])?;
            *pad = [x, y, w, h];
        }
        if card.parameters["cap_f"].is_number() {
            card.parameters["c_f"] = card.parameters["cap_f"].clone();
        }
    }
    Ok(b)
}

/// Both builders use the same synchronous cell with a high-frequency VIN bypass.
pub(in crate::hdi) fn input_bypass(branch: &Value, cap: &Value) -> Res<(String, String, i32, i32)> {
    let key = text(branch, "id")?;
    let reg = crate::catalog::load(text(branch, "regulator")?, false)?;
    let [limit] = reg.bypass.as_slice() else {
        return Err("E_BUCK VIN bypass rule".into());
    };
    require(
        limit.power == "VIN"
            && limit.ground == "GND"
            && limit.value == "100nF"
            && cap["cap_f"].as_f64() == Some(1e-7),
        "unresolved bypass value",
    )?;
    Ok((
        format!("C{key}.1"),
        format!("U{key}.3"),
        limit.center,
        limit.trace,
    ))
}

struct Prepared {
    a: Assembly,
    size: Pt,
    stock: Value,
    electrical: Value,
    lands: Value,
    connector: Value,
    bypass: Vec<(String, String, i32, i32)>,
    keepout: Value,
    variants: usize,
}

fn prepare(spec: &Value, lib: &Value) -> Res<Prepared> {
    let q: Request = parse(spec)?;
    q.check()?;
    require(
        q.stage.is_none() && q.return_policy.is_none() && q.loss_profiles.is_none(),
        "standalone project accepts only compiled constraints",
    )?;
    let d = design(&q)?;
    let mut b = Cards::read("mcu_carrier", "MCUCarrierParts/1")?;
    b.parts.clear();
    let connector = header(&mut b, &d)?;
    let mut a = Assembly::default();
    // One logical driver on each input rail. The second contact is parallel
    // copper, not another independent supply or a promise of equal sharing.
    assembly::port(
        &mut a,
        &b,
        "J0",
        &connector,
        &[
            ("VIN", "source"),
            ("GND", "source"),
            ("VIN", "passive"),
            ("GND", "passive"),
        ],
    )?;
    let mut keepout = json!({});
    let mut bypass = Vec::new();
    for branch in d["branches"].as_array().ok_or("E_BUCK branches")? {
        for k in ["regulator", "inductor", "top", "bottom", "input_hf", "boot"] {
            power::import(&mut b, &d, text(branch, k)?)?;
        }
        for k in ["input_caps", "output_caps"] {
            for c in parse::<[String; 2]>(&branch[k])? {
                power::import(&mut b, &d, &c)?;
            }
        }
        let key = text(branch, "id")?;
        let rail = format!("OUT{key}");
        power::branch(&mut a, &b, branch, "VIN", "GND", &rail)?;
        a.add(
            &b,
            &format!("J{key}"),
            &connector,
            Assignment::ordered(&[&rail, "GND", &rail, "GND"]),
        )?;
        let l = text(branch, "inductor")?;
        keepout[format!("L{key}")] = d["parts"][l]["route_keepout_um"].clone();
        let cap = b.get(text(branch, "input_hf")?)?;
        bypass.push(input_bypass(branch, &cap.parameters)?);
    }
    let lands = assembly::lands::apply_imported("buck", &b, &mut a, lib, &d)?;
    let connector = header_design(&b, &connector)?;
    // Prefer the closest nominal thickness to the reference 1.6 mm process.
    let mut choices = Vec::new();
    for (_, entry) in stock::stocks()? {
        let choice = stock::stock(entry)?;
        let card = &choice["laminate"];
        let total: i32 = parse::<[i32; 4]>(&card["copper_um"])?
            .into_iter()
            .chain(parse::<[i32; 3]>(&card["dielectric_um"])?)
            .sum();
        choices.push((total.abs_diff(1600), entry, choice));
    }
    let (_, _, stock) = choices
        .into_iter()
        .min_by_key(|x| (x.0, x.1))
        .ok_or("E_BUCK no laminate")?;
    Ok(Prepared {
        a,
        size: geometry(&q),
        stock,
        electrical: d,
        lands,
        connector,
        bypass,
        keepout,
        variants: q.variants,
    })
}

impl Prepared {
    fn rows(&self) -> Res<&[Value]> {
        self.electrical["branches"]
            .as_array()
            .map(Vec::as_slice)
            .ok_or("E_BUCK missing branches".into())
    }

    /// The grid and facing vary inside the declared search budget. All
    /// arrangements have identical clearances, stack and branch constraints.
    fn plan(&self, i: usize) -> V {
        let Pt(w, h) = self.size;
        let horizontal = (w >= h) != (i & 1 != 0);
        let reverse = i & 2 != 0;
        let sweep = if self.rows()?.len() == 1 {
            i / 2
        } else {
            i / 4
        };
        let (length, span) = if horizontal { (w, h) } else { (h, w) };
        let edges = |input: bool| {
            let side = match (horizontal, input) {
                (true, true) => "left",
                (true, false) => "right",
                (false, true) => "top",
                (false, false) => "bottom",
            };
            let rot = if horizontal { 90 } else { 0 };
            let offset = (length / 8).clamp(4200, 5400) + 500 * (sweep / 4) as i32;
            json!([[side, offset, rot], [side, offset, rot + 180]])
        };
        let window = |lo, hi, left, right| {
            if horizontal {
                json!([[left, lo], [right, hi]])
            } else {
                json!([[lo, left], [hi, right]])
            }
        };
        let mut area = json!({});
        let mut edge = json!({"J0":edges(true)});
        let mut near = vec![];
        let mut attract = vec![];
        let mut priority = json!({});
        let mut rails = vec!["VIN".to_owned(), "GND".to_owned()];
        let rows = self.rows()?;
        for (j, branch) in rows.iter().enumerate() {
            let s = text(branch, "id")?;
            let n = rows.len() as i32;
            let k = if reverse { n - 1 - j as i32 } else { j as i32 };
            let (lo, hi) = (span * k / n, span * (k + 1) / n);
            let jack = format!("J{s}");
            let u = format!("U{s}");
            let l = format!("L{s}");
            let sw = format!("SW{s}");
            let out = format!("OUT{s}");
            edge[&jack] = edges(false);
            area[&jack] = window(lo, hi, 0, length);
            area[&u] = window(lo, hi, length / 4, 3 * length / 5);
            area[&l] = window(lo, hi, length / 4, 4 * length / 5);
            priority[&sw] = json!(180);
            priority[format!("FB{s}")] = json!(150);
            priority[format!("BOOT{s}")] = json!(170);
            rails.extend([sw, out]);
            let (ref c, ref lead, limit, _) = self.bypass[j];
            near.push(json!([c, lead, limit]));
            for (tag, tgt, limit) in [
                ("B.1", "U.6", 5000),
                ("B.2", "U.2", 6000),
                ("L.1", "U.2", 7000),
                ("I0.1", "U.3", 9000),
                ("I1.1", "U.3", 9000),
                ("O0.1", "L.2", 8000),
                ("O1.1", "L.2", 8000),
                ("T.2", "U.4", 6000),
                ("R.1", "U.4", 6000),
            ] {
                let local = |pin: &str| pin.replace('.', &format!("{s}."));
                near.push(json!([local(tag), local(tgt), limit]));
            }
            attract.extend([
                json!([format!("C{s}"), u, 36]),
                json!([format!("B{s}"), u, 20]),
                json!([l, jack, 8]),
            ]);
        }
        let mut widths = json!({});
        let mut paths = vec![];
        for name in rails {
            let ends = self
                .a
                .nets
                .get(&name)
                .ok_or("E_BUCK missing power terminals")?;
            widths[&name] = json!(500);
            paths.push(json!({"net":name,"terminals":ends,"vias":1}));
        }
        let mut plan = json!({"op":"arrange","board":{"size":self.size,"line":200,"gap":200,
            "grid":if sweep&2==0{125}else{200},"planes":{"2":"GND","3":"VIN"},"ground":"GND",
            "min_finished_um":250,"parts":self.a.parts,"process":"ML23","budget":35000,"strategy":"center",
            "rules":{"window":area,"attract":attract,"routing_keepout":self.keepout,
               "priority":priority,"width_um":widths,"power":{"paths":paths,"neck_max_um":0,"spread_max_um":1600}}},
            "placement":{"edge":edge,"near":near,"step":if sweep&1==0{400}else{500},"beam":4,"budget":1200000}});
        stock::apply(&mut plan["board"], &self.stock)?;
        Ok(plan)
    }

    /// A passive post by itself is insufficient evidence of the DC output.
    /// Check both posts and the inductor against the assembled pin map.
    fn targets(&self, b: &Board) -> Res<Set<String>> {
        verify_ports(b, &self.a)?;
        let pin = |term: &str| {
            b.pins
                .iter()
                .find(|p| p.id == term)
                .map(|p| p.net.as_str())
                .ok_or_else(|| format!("E_BUCK missing {term}"))
        };
        let mut nets = Set::from([b.d.ground.clone()]);
        let input = pin("J0.1")?;
        require(
            input == "VIN"
                && pin("J0.3")? == input
                && pin("J0.2")? == b.d.ground
                && pin("J0.4")? == b.d.ground
                && nets.insert(input.to_owned()),
            "input polarity",
        )?;
        for row in self.rows()? {
            let s = text(row, "id")?;
            let local = |tag: &str| pin(&tag.replace('.', &format!("{s}.")));
            let rail = local("L.2")?;
            require(
                rail == format!("OUT{s}")
                    && nets.insert(rail.into())
                    && local("J.1")? == rail
                    && local("J.3")? == rail
                    && local("T.1")? == rail
                    && local("J.2")? == b.d.ground
                    && local("J.4")? == b.d.ground
                    && local("L.1")? == local("U.2")?
                    && local("L.1")? != rail
                    && local("U.3")? == input
                    && local("U.5")? == input,
                "output inductor, divider or header polarity",
            )?;
        }
        Ok(nets)
    }

    fn trial(&self, plan: &Value, lib: &Value) -> V {
        let placement = arrange::arrange(plan)?;
        let b = Board::compile(parse(&placement["board"])?, lib)?;
        let nets = self.targets(&b)?;
        let mut route = route::execute(
            &json!({"op":"solve","solver":"power","board_limit":350000,"power_tree":true,"detail":true}),
            b,
            lib,
            None,
        )?;
        let mut s = json!({"ok":false,"placement":placement,"board":route["board"].take(),
            "routes":route["routes"].take(),"expanded":route["expanded"],"connected":route["connected"],
            "failure":route["failure"],"diagnostic":route["diagnostic"].take(),
            "errors":route["errors"],"open":route["open"]});
        if route["ok"] != true {
            return Ok(s);
        }
        let board = Board::compile(parse(&s["board"])?, lib)?;
        let mut runs: Vec<Run> = parse(&s["routes"])?;
        let mut edits = vec![];
        for rule in &self.bypass {
            let target = json!([rule]);
            if carrier::fanout::check_bypass(&board, &runs, &target).is_ok() {
                continue;
            }
            let mut candidate = runs.clone();
            let repair = can485::local_connection(&board, &mut candidate, &rule.0, &rule.1)
                .and_then(|log| {
                    require(board.verify(&candidate)?.is_empty(), "branch repair open")?;
                    carrier::fanout::check_bypass(&board, &candidate, &target)?;
                    Ok(log)
                });
            match repair {
                Ok(log) => {
                    runs = candidate;
                    edits.push(log);
                }
                Err(e) => {
                    s["failure"] = json!(e);
                    s["blocked_bypass"] = target;
                    return Ok(s);
                }
            }
        }
        let original = runs.clone();
        s["surface"] = carrier::seams::signals(&board, &mut runs, &json!(self.bypass))?;
        s["before_surface"] = json!(
            original
                .into_iter()
                .zip(&runs)
                .filter_map(|(old, new)| (old != *new).then_some(old))
                .collect::<Vec<_>>()
        );
        s["ground_bridge"] =
            carrier::copper_bridge::balance_power(&board, &mut runs, &json!(self.bypass))?;
        let drill = &self.stock["drill_design"];
        let mut access = dft::run(
            &json!({"op":"power_access","repair":true,"detail":true,
            "nets":nets,"board":board.d,"routes":runs,
            "fixture":{"drill_pressure":{"xy_each_um":drill["position_axis_um"],"tool_plus_um":drill["tool_plus_um"]}}}),
            None,
        )?;
        if !edits.is_empty() {
            s["before_bypass_sha256"] = json!(hash(&s["routes"].to_string()));
            s["before_bypass_vin"] = s["routes"]
                .as_array()
                .and_then(|a| a.iter().find(|r| r["net"] == "VIN"))
                .ok_or("missing original bypass route")?
                .clone();
            s["bypass_edits"] = json!(edits);
        }
        s["board"] = access["board"].take();
        s["routes"] = access["routes"].take();
        let final_board = Board::compile(parse(&s["board"])?, lib)?;
        let r: Vec<Run> = parse(&s["routes"])?;
        require(
            self.targets(&final_board)? == nets
                && access["nets"] == json!(nets)
                && final_board.verify(&r)?.is_empty()
                && access["key"] == final_board.key,
            "buck delivery changed",
        )?;
        s["bypass"] = carrier::fanout::check_bypass(&final_board, &r, &json!(self.bypass))?;
        s["trunks"] = route::power_audit(&final_board, &r)?;
        s["ok"] = access["ok"].clone();
        if access["ok"] != true {
            s["failure"] = access["status"].clone();
        }
        s["dft"] = access;
        Ok(s)
    }
}

/// Both a failed placement and a disconnected search remain visible.
/// The first complete design stops this bounded feasibility portfolio.
pub(in crate::hdi) fn solve(spec: &Value) -> V {
    let lib = library()?;
    let p = prepare(spec, &lib)?;
    let mut trials = vec![];
    let mut best: Option<(u64, usize, Value, Value)> = None;
    for i in 0..p.variants {
        let plan = p.plan(i)?;
        let mut row = json!({"index":i,"ok":false,"plan_sha256":hash(&plan.to_string())});
        match p.trial(&plan, &lib) {
            Err(e) => row["error"] = json!(e),
            Ok(s) => {
                for k in [
                    "ok",
                    "open",
                    "connected",
                    "failure",
                    "expanded",
                    "blocked_bypass",
                ] {
                    if !s[k].is_null() {
                        row[k] = s[k].clone();
                    }
                }
                let n = s["connected"].as_u64().ok_or("E_BUCK coverage")?;
                if s["ok"] == true || best.as_ref().is_none_or(|(m, ..)| n > *m) {
                    best = Some((n, i, plan, s));
                }
            }
        }
        let done = row["ok"] == true;
        trials.push(row);
        if done {
            break;
        }
    }
    let mut v = json!({"ok":false,"geometry_ok":false,"mode":"standalone_buck",
        "holds":["external_audit_required"],"qualified":false,"measured":false,"release":false,
        "parts":p.a.parts.len(),"nets":p.a.nets.len(),
        "schematic":{"bom":p.a.bom,"nets":p.a.nets,"nc":p.a.nc},
        "electrical":p.electrical,"stock_provenance":p.stock["stock_provenance"],
        "laminate":p.stock["laminate"],"drill_design":p.stock["drill_design"],
        "header_design":p.connector,"book_lands":p.lands,"bypass":p.bypass,
        "status":"no_candidate","attempts":trials.len(),"trials":trials});
    if let Some((n, i, request, s)) = best {
        let b = Board::compile(parse(&s["board"])?, &lib)?;
        let runs: Vec<Run> = parse(&s["routes"])?;
        let open = b.verify(&runs)?;
        require(
            open.len() + n as usize == p.a.nets.len() && (s["ok"] != true || open.is_empty()),
            "buck cold coverage",
        )?;
        v["required_access"] = json!(p.targets(&b)?);
        v["key"] = json!(b.key);
        v["selected"] = json!(i);
        v["connected"] = json!(n);
        v["open"] = json!(open);
        v["ok"] = s["ok"].clone();
        v["geometry_ok"] = s["ok"].clone();
        v["status"] = json!(if s["ok"] == true {
            "geometry_only"
        } else {
            "incomplete"
        });
        v["fixture"] = s["dft"]["fixture"].clone();
        v["dft_missing"] = s["dft"]["missing"].clone();
        v["length_um"] = json!(runs.iter().map(Run::length).sum::<i64>());
        v["vias"] = json!(runs.iter().map(|r| r.vias.len()).sum::<usize>());
        v["request"] = request;
        v["solution"] = s;
    }
    Ok(v)
}

#[cfg(test)]
mod tests {
    use super::*;
    fn example() -> Value {
        serde_json::from_str(include_str!("../../../examples/acceptance/buck38.json")).unwrap()
    }

    // Exercise both installed catalogs without placement, routing or board fixtures.
    fn cells(directory: &str) -> Vec<Part> {
        let index = manifest(directory).unwrap().0;
        let outputs: Vec<_> = index
            .recommendations
            .iter()
            .map(|r| Output {
                voltage_v: r.v,
                rated_a: 0.2,
            })
            .collect();
        let d =
            electrical_with_book(directory, [16., 18.], [0., 45.], 30., 0.03, &outputs).unwrap();
        let mut b = Cards::read("mcu_carrier", "MCUCarrierParts/1").unwrap();
        b.parts.clear();
        for name in d["parts"].as_object().unwrap().keys() {
            if name != &index.headers.power {
                power::import(&mut b, &d, name).unwrap();
            }
        }
        let mut a = Assembly::default();
        for (i, row) in d["branches"].as_array().unwrap().iter().enumerate() {
            power::branch(&mut a, &b, row, "SUPPLY", "RETURN", &format!("RAIL{i}")).unwrap();
        }
        a.parts
            .into_iter()
            .map(|mut p| {
                p["at"] = json!(Pt(0, 0)); // Part requires a point even for a netlist-only check.
                parse(&p).unwrap()
            })
            .collect()
    }

    #[test]
    fn signed_books_use_physical_cells_and_report_only_exposed_outputs() {
        for directory in ["buck", "phase_control/buck"] {
            let mut parts = cells(directory);
            parts.reverse();
            for (i, p) in parts.iter_mut().enumerate() {
                p.id = format!("CELL{i}");
            }
            let check = |posts| filtered_outputs(&parts, "RETURN", true, &posts);
            assert!(check(Set::from(["SUPPLY"])).unwrap().is_empty());
            assert_eq!(
                check(Set::from(["RAIL1"])).unwrap(),
                Set::from(["RAIL1".to_owned()])
            );
            assert!(check(Set::from(["SWA"])).is_err());
        }
    }

    #[test]
    fn genuine_but_wrong_passive_is_a_topology_error() {
        for directory in ["buck", "phase_control/buck"] {
            let original = cells(directory);
            for (to, from) in [("LA", "RA"), ("RA", "LA"), ("TA", "LA")] {
                let mut parts = original.clone();
                let substitute = original.iter().find(|p| p.id == from).unwrap();
                let pos = parts.iter_mut().find(|p| p.id == to).unwrap();
                pos.mpn.clone_from(&substitute.mpn);
                pos.package
                    .as_mut()
                    .unwrap()
                    .source
                    .clone_from(&substitute.package.as_ref().unwrap().source);
                assert_eq!(
                    filtered_outputs(&parts, "RETURN", true, &Set::new()).unwrap_err(),
                    "E_HDI buck component on wrong edge"
                );
            }
        }
    }

    #[test]
    fn signed_books_reject_mixed_cells_and_rewired_feedback() {
        let embedded = cells("phase_control/buck");
        let check = |parts: &[Part]| filtered_outputs(parts, "RETURN", true, &Set::new());
        let mut mixed = cells("buck");
        mixed.retain(|p| p.id.ends_with('A'));
        mixed.extend(embedded.iter().filter(|p| p.id.ends_with('B')).cloned());
        assert!(
            check(&mixed)
                .unwrap_err()
                .contains("inconsistent buck book")
        );
        let find = |id: &str| embedded.iter().position(|p| p.id == id).unwrap();
        for (a, b) in [("LA", "LB"), ("RA", "RB"), ("TA", "TB")] {
            // Move an intact, hash-matching part to the other cell.
            let mut wrong = embedded.clone();
            wrong[find(a)].bind = embedded[find(b)].bind.clone();
            wrong[find(b)].bind = embedded[find(a)].bind.clone();
            assert!(check(&wrong).is_err());
        }
        let mut bad = embedded.clone();
        bad[find("TA")].bind.insert("1".into(), "RAIL1".into());
        assert!(check(&bad).unwrap_err().contains("output feedback"));
        let mut bad = embedded.clone();
        bad[find("LB")].bind.insert("1".into(), "SWA".into());
        assert!(check(&bad).is_err());
        let mut bad = embedded.clone();
        bad[find("RB")].package.as_mut().unwrap().source["ref"] = json!("power/devices/stale");
        assert!(check(&bad).unwrap_err().contains("source identity"));
        let mut bad = embedded.clone();
        bad[find("TA")].package.as_mut().unwrap().source = json!({});
        assert!(check(&bad).is_err());
    }
    #[test]
    fn derives_two_synchronous_branches_and_independent_drawings() {
        let lib = library().unwrap();
        let p = prepare(&example(), &lib).unwrap();
        assert_eq!((p.a.parts.len(), p.a.nets.len()), (23, 10));
        assert_eq!(p.a.nets.values().map(Vec::len).sum::<usize>(), 60);
        assert!(p.a.nc.is_empty());
        assert_eq!(p.lands["versions"].as_object().unwrap().len(), 4);
        assert!(p.connector["annulus"]["margin_um"].as_f64().unwrap() > 196.);
        for s in ["A", "B"] {
            let net = &p.a.nets[&format!("OUT{s}")];
            for tag in ["L.2", "J.1", "J.3", "T.1"] {
                assert!(net.contains(&tag.replace('.', &format!("{s}."))));
            }
            assert!(!net.contains(&format!("U{s}.2")));
        }
        let plan = p.plan(0).unwrap();
        assert_eq!(plan["board"]["rules"]["width_um"]["OUTB"], 500);
        assert!(
            plan["board"]["parts"]
                .as_array()
                .unwrap()
                .iter()
                .all(|x| x.get("at").is_none())
        );
        assert!(plan.get("routes").is_none());
        let mut spec = example();
        spec["outputs"].as_array_mut().unwrap().reverse();
        spec["outputs"].as_array_mut().unwrap().pop();
        let single = prepare(&spec, &lib).unwrap();
        assert_eq!((single.a.parts.len(), single.a.nets.len()), (12, 6));
        assert_eq!(single.a.bom["LA"], p.a.bom["LB"]);
        assert_ne!(single.a.bom["LA"], p.a.bom["LA"]);
        assert_eq!(single.a.nets.values().map(Vec::len).sum::<usize>(), 32);
    }
    #[test]
    fn recovered_ports_do_not_depend_on_annotations_or_other_instances() {
        let lib = library().unwrap();
        let mut spec = example();
        spec["outputs"][1] = spec["outputs"][0].clone();
        let p = prepare(&spec, &lib).unwrap();
        let placed = arrange::arrange(&p.plan(1).unwrap()).unwrap();
        let mut b = Board::compile(parse(&placed["board"]).unwrap(), &lib).unwrap();
        let actual = dft::switched_ports(&b).unwrap();
        assert_eq!(actual, Set::from(["OUTA".to_string(), "OUTB".to_string()]));
        assert_eq!(p.a.bom["LA"], p.a.bom["LB"]);
        for part in &mut b.d.parts {
            if part.mpn == p.a.bom["UA"] {
                for site in &mut part.package.as_mut().unwrap().sites {
                    site.1.clear();
                }
            }
        }
        assert_eq!(dft::switched_ports(&b).unwrap(), actual);
        let la = b.d.parts.iter_mut().find(|p| p.id == "LA").unwrap();
        la.package.as_mut().unwrap().source = json!({});
        assert!(dft::switched_ports(&b).is_err());
    }
    #[test]
    fn rejects_unknown_design_wrong_pinout_and_edited_geometry() {
        let lib = library().unwrap();
        let mut spec = example();
        spec["outputs"][0]["voltage_v"] = json!(4.567);
        assert!(prepare(&spec, &lib).is_err());
        spec = example();
        spec["outputs"][0]["rated_a"] = json!(2.01);
        assert!(prepare(&spec, &lib).is_err());
        spec = example();
        spec["variants"] = json!(17);
        assert!(prepare(&spec, &lib).is_err());
        let p = prepare(&example(), &lib).unwrap();
        let d = &p.electrical;
        let mut b = Cards::read("mcu_carrier", "MCUCarrierParts/1").unwrap();
        b.parts.clear();
        let name = text(&d["branches"][0], "input_hf").unwrap();
        power::import(&mut b, d, name).unwrap();
        let mut a = Assembly::default();
        a.add(&b, "C", name, Assignment::ordered(&["V", "GND"]))
            .unwrap();
        let mut stale = d.clone();
        stale["sha256"][name] = json!("changed");
        assert!(assembly::lands::apply_imported("buck", &b, &mut a, &lib, &stale).is_err());
        assert!(assembly::lands::apply_imported("buck", &b, &mut a, &lib, d).is_ok());
        let jack = header(&mut b, d).unwrap();
        b.parts.get_mut(&jack).unwrap().pads_um.swap(0, 1);
        assert!(header_design(&b, &jack).is_err());
    }
}
