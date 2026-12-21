//! AF assignment, decoupling and unconstrained origin placement for BGA boards.
use super::*;
use assembly::{Assembly, Assignment, Book, number, port, text, verify_ports};
mod io;
mod power;
mod spi;
mod stock;

// Existing fixture stress, in micrometres. Also reserve centre separation
// for independent, open mechanical holes. These are not factory limits.
const SHIFT_EACH: i64 = 50;
const TOOL_PLUS: i64 = 75;
#[cfg(test)]
mod tests;
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    size_um: Pt,
    layers: usize,
    supply_v: f64,
    input_tolerance: f64,
    min_balls: usize,
    max_pitch_um: i32,
    min_flash_kib: usize,
    gpio: usize,
    spi: usize,
    spi_hz: u64,
    uart: usize,
    swd: bool,
    max_drop_fraction: f64,
    stage: Option<String>,
    portfolio: Option<Value>,
    #[serde(default)]
    detail: bool,
    #[serde(default)]
    bottom_bypass: bool,
    #[serde(default)]
    package_revisions: Map<String, String>,
}
fn requirements(r: &Request, b: &Book) -> V {
    let m = &b.interfaces["mcu"];
    let c = &b.interfaces["clock"];
    let hz = |k| number(c, k);
    let input = hz("source_hz")? / hz("m")?;
    let vco = input * hz("n")?;
    let sys = vco / hz("p")? / hz("ahb")?;
    let f = [
        sys / hz("apb2")? / hz("spi1_div")?,
        sys / hz("apb1")? / hz("spi2_div")?,
    ];
    let Pt(w, h) = r.size_um;
    require(
        r.op == "bga_controller"
            && r.layers == 8
            && (30000..=200000).contains(&w)
            && (30000..=200000).contains(&h)
            && r.gpio == 16
            && r.spi == 2
            && r.uart == 2
            && r.swd
            && (0.00001..=0.02).contains(&r.max_drop_fraction),
        "controller interfaces",
    )?;
    require(
        (1..=parse::<usize>(&m["ball_count"])?).contains(&r.min_balls)
            && (1..=parse::<usize>(&m["flash_kib"])?).contains(&r.min_flash_kib)
            && r.max_pitch_um >= parse::<i32>(&m["pitch_um"])?,
        "BGA selection",
    )?;
    let limits = &b.get(text(&b.interfaces["power"], "ldo")?)?.limits;
    let [lo, hi]: [f64; 2] = parse(&limits["input_v"])?;
    let [vmin, vmax]: [f64; 2] = parse(&m["limits"]["operating_v_for_screen"])?;
    let tolerance = number(limits, "output_tolerance")?;
    let out = [
        3.3 * (1. - tolerance - r.max_drop_fraction),
        3.3 * (1. + tolerance),
    ];
    let vin = [
        r.supply_v * (1. - r.input_tolerance),
        r.supply_v * (1. + r.input_tolerance),
    ];
    require(
        (0.0..=0.2).contains(&r.input_tolerance)
            && vin[0] - r.supply_v * r.max_drop_fraction >= lo
            && vin[1] <= hi
            && vin[0] - r.supply_v * r.max_drop_fraction
                >= out[1] + number(limits, "dropout_max_v")?
            && (0.0..1.0).contains(&tolerance)
            && out[0] > vmin
            && out[1] < vmax,
        "power input",
    )?;
    require(
        (0.95e6..=2.1e6).contains(&input)
            && (1e8..=432e6).contains(&vco)
            && sys <= number(&m["limits"], "max_cpu_hz")?
            && f.iter().all(|v| *v == r.spi_hz as f64),
        "SPI clock",
    )?;
    let spread = hz("hsi_characterized_pct")? / 100.;
    require((0.0..1.).contains(&spread), "clock sensitivity")?;
    for (n, k) in ["SPI1", "SPI2"].into_iter().enumerate() {
        require(
            f[n] * (1. + spread) <= number(&b.interfaces["spi"]["max_hz_by_controller"], k)?,
            "SPI timing",
        )?;
    }
    Ok(
        json!({"mpn":m["mpn"],"flash_kib":m["flash_kib"],"balls":m["ball_count"],"pitch_um":m["pitch_um"],
   "input_v":vin,"mcu_v_if_budget_met":out,"nominal_hz":sys,"spi_hz":f,"spi_sensitivity_hz":[f[0]*(1.-spread),f[0]*(1.+spread)],
   "clock":c,"limits":"Nominal divider plan only. HSI sensitivity, actual edge rates, loading, timing and return continuity require independent review."}),
    )
}

fn build(book: &Book, wiring: &io::Wiring) -> Res<(Assembly, Vec<Value>, Vec<Value>)> {
    let mut a = Assembly::default();
    let c = &book.interfaces;
    let m = &c["mcu"];
    let power = &c["power"];
    let headers = &c["headers"];
    let mut near = vec![];
    let mut decoupling = vec![];
    let mpn = text(m, "mpn")?;
    a.parts
        .push(json!({"id":"U1","mpn":mpn,"bind":wiring.assignment,"package":wiring.pkg}));
    a.bom.insert("U1".into(), mpn.into());
    for (id, _, _, _, _) in &wiring.pkg.sites {
        let terminal = format!("U1.{id}");
        if let Some(k) = wiring.assignment.get(id) {
            a.nets.entry(k.into()).or_default().push(terminal);
        } else {
            a.nc.push(terminal);
        }
    }
    port(
        &mut a,
        book,
        "JPWR",
        text(headers, "two")?,
        &[("VIN", "source"), ("GND", "source")],
    )?;
    for p in &wiring.ports {
        let key = match p.pins.len() {
            3 => "three",
            5 => "five",
            9 => "nine",
            _ => return Err("E_MUX interface".into()),
        };
        let nets: Vec<_> = p.pins.iter().map(String::as_str).collect();
        a.add(book, &p.id, text(headers, key)?, Assignment::ordered(&nets))?;
    }
    a.add(
        book,
        "UR",
        text(power, "ldo")?,
        Assignment::ordered(&["VIN", "GND", "VIN", "", "V33"]),
    )?;
    for (id, k, mpn) in [
        ("CI", "VIN", text(power, "bulk_mpn")?),
        ("CO", "V33", text(power, "bulk_mpn")?),
        ("CB", "V33", text(power, "vdd_extra_mpn")?),
        ("CR", "NRST", text(&c["boot"], "reset_cap_mpn")?),
        ("RB0", "BOOT0", text(&c["boot"], "pulldown_mpn")?),
        ("RB1", "BOOT1", text(&c["boot"], "pulldown_mpn")?),
    ] {
        a.add(book, id, mpn, Assignment::ordered(&[k, "GND"]))?;
    }
    for n in 1..=2 {
        a.add(
            book,
            &format!("RP{n}"),
            text(&c["spi"], "pullup_mpn")?,
            Assignment::ordered(&["V33", &format!("SPI{n}_NSS")]),
        )?;
    }
    near.extend([
        json!(["CI.1", "UR.1", 5000]),
        json!(["CO.1", "UR.5", 5000]),
        json!(["CB.1", "U1", 16000]),
    ]);
    for (id, k) in &wiring.assignment {
        let name = text(&m["balls"][id], "name")?;
        if k == "NRST" {
            near.push(json!(["CR.1", format!("U1.{id}"), 7500]));
        }
        let Some(caps) = power["need_per_ball"][name].as_array() else {
            require(
                !matches!(m["balls"][id]["role"].as_str(), Some("power" | "source")),
                "missing bypass policy",
            )?;
            continue;
        };
        require(!caps.is_empty(), "empty bypass policy")?;
        for (i, part) in caps.iter().enumerate() {
            let label = format!("C{id}_{}", i + 1);
            let mpn = part.as_str().ok_or("E_BOOK bypass part")?;
            a.add(book, &label, mpn, Assignment::ordered(&[k, "GND"]))?;
            let limit = if k.starts_with("VCAP") {
                9200
            } else if name == "VDD" {
                11500
            } else {
                9500
            };
            near.push(json!([format!("{label}.1"), format!("U1.{id}"), limit]));
            decoupling.push(json!({"part":label,"ball":id,"supply":name,"net":k,"max_um":limit}));
        }
    }
    for mpn in a
        .bom
        .values()
        .filter(|&v| v != &a.bom["U1"])
        .collect::<Set<_>>()
    {
        book.get(mpn)?.screen(120, 80, 200)?;
    }
    Ok((a, near, decoupling))
}

fn plan(r: &Request, w: &io::Wiring, a: &Assembly, near: &[Value], back: bool) -> Value {
    let Pt(width, height) = r.size_um;
    let mut parts = a.parts.clone();
    if back {
        for p in &mut parts {
            let k = p["id"].as_str().unwrap_or("");
            if k.starts_with("C") && k.contains('_') {
                p["bottom"] = json!(true);
            }
        }
    }
    let mut edge = json!({});
    let mut window = json!({"U1":[[width/3,height/3],[width-width/3,height-height/3]]});
    let mut sides: Map<&str, Vec<(i32, &str, usize)>> = Map::new();
    for p in &w.ports {
        sides
            .entry(p.side)
            .or_default()
            .push((p.axis, &p.id, p.pins.len()));
    }
    let supply = ["left", "right", "top", "bottom"]
        .into_iter()
        .min_by_key(|s| {
            sides
                .get(s)
                .map_or(0, |v| v.iter().map(|p| p.2).sum::<usize>())
        })
        .unwrap();
    sides.entry(supply).or_default().push((0, "JPWR", 2));
    for (side, mut list) in sides {
        list.sort();
        let xaxis = side == "top" || side == "bottom";
        let dim = if xaxis { width } else { height };
        let rot = if xaxis { 0 } else { 90 };
        let inset = 5000;
        let total: i32 = list.iter().map(|v| v.2 as i32 * 2540 + 800).sum();
        let free = (dim - total) / list.len() as i32;
        let mut lo = 0;
        for (_, name, n) in list {
            edge[name] = json!([[side, inset, rot], [side, inset, rot + 180]]);
            let hi = lo + free + n as i32 * 2540 + 800;
            window[name] = if xaxis {
                json!([[lo, 0], [hi, height]])
            } else {
                json!([[0, lo], [width, hi]])
            };
            lo = hi;
        }
    }
    json!({"op":"arrange","board":{"size":r.size_um,"process":"ML","line":120,"gap":120,"grid":100,
 "copper":vec![18;8],"dielectric":[80,240,240,240,240,240,80],"through_um":[240,200,400],"min_finished_um":200,
 "planes":{"2":"GND","7":"V33"},"ground":"GND","strategy":"center","budget":50000,"parts":parts,
 "rules":{"window":window,"rotation":{"U1":[0]},"attract":[["UR","JPWR",10],["UR","U1",6]]}},
 "placement":{"step":400,"beam":2,"budget":2000000,"edge":edge,"near":near}})
}

pub(super) fn run(q: &Value, out: Option<&Path>) -> V {
    design(q, out, false)
}
pub(super) fn project(q: &Value) -> V {
    design(q, None, true)
}
fn design(q: &Value, out: Option<&Path>, project: bool) -> V {
    let mut r: Request = parse(q)?;
    let stage = r.stage.as_deref().unwrap_or("route");
    require(
        matches!(stage, "netlist" | "place" | "route") && out.is_none(),
        "BGA stage or direct export. Review power and geometry separately on the detailed routed design.",
    )?;
    let (b, base) = Book::document("bga", "BgaParts/1")?;
    let lib = library()?;
    let review = requirements(&r, &b)?;
    let normal = power::conditions(&r, &b, &review, false, project)?;
    let high = power::conditions(&r, &b, &review, true, project)?;
    let w = io::compile(&b)?;
    let (mut a, near, caps) = build(&b, &w)?;
    if project {
        require(
            r.portfolio.is_none() && r.package_revisions.is_empty() && stage == "route" && r.detail,
            "autonomous project requires unmodified intent",
        )?;
        for mpn in a.bom.values() {
            if let Some(revs) = lib["package_revisions"][mpn].as_object() {
                let mut names = revs.keys();
                let id = names.next().ok_or("empty footprint revision index")?;
                require(names.next().is_none(), "ambiguous footprint revisions")?;
                r.package_revisions.insert(mpn.clone(), id.clone());
            }
        }
    }
    a.parts = revision::apply(&a, &lib, &r.package_revisions)?;
    let mut ans = json!({"ok":stage=="netlist","stage":stage,"parts":a.parts.len(),"nets":a.nets.len(),"selected":review,
 "qualified":false,"measured":false,"acceptance":"unknown"});
    if !r.package_revisions.is_empty() {
        ans["package_revisions"] = json!(r.package_revisions);
    }
    if r.detail {
        ans["schematic"] = json!({"nets":a.nets,"bom":a.bom,"nc":a.nc});
        ans["mux"] = json!(w.evidence);
        ans["decoupling"] = json!(caps);
        ans["recommended_conditions"] = normal["case"].clone();
        ans["power_domains"] = normal["domains"].clone();
        ans["sensitivity_conditions"] = high["case"].clone();
        ans["sensitivity_domains"] = high["domains"].clone();
        ans["power_scope"] = normal["scope"].clone();
    }
    let mut input = plan(&r, &w, &a, &near, r.bottom_bypass);
    if project {
        let board = &mut input["board"];
        board["process"] = json!("ML23");
        let recommended: i64 = parse(&b.interfaces["mcu"]["pad_trace_recommended_um"])?;
        let minimum: i64 = parse(&board["line"])?;
        board["line"] = json!(recommended.max(minimum));
        let m = stock::select(board, &review, &lib, &base)?;
        board["gap"] = m["escape_window"]["adopted_gap_um"].clone();
        assembly::stock::apply(board, &m)?;
        if m["drill_design"]["via_field"] == "perimeter" {
            // Leave room for two staggered rows. At each row preserve
            // the antipad plus the minimum web; keep an outer copper gap.
            let gap: i64 = parse(&board["gap"])?;
            let [_, _, land]: [i64; 3] = parse(&board["through_um"])?;
            let web: i64 = parse(&board["rules"]["plane_web_um"])?;
            let room = 2 * (land + 2 * gap + web) + gap;
            let mut escape = Map::new();
            for part in board["parts"].as_array().ok_or("missing assembly")? {
                if part["package"]["kind"] == "BGA" && part["mpn"] == review["mpn"] {
                    escape.insert(text(part, "id")?.to_owned(), room);
                }
            }
            require(!escape.is_empty(), "E_PROJECT missing array clearance")?;
            // When the pre-press stock imposes wider tracks, quantize one
            // routing corridor to the placement grid. Preserve the trial cap.
            let stride = if board["rules"]["ground_fill_width_um"].is_number() {
                let grid: i64 = parse(&board["grid"])?;
                let line: i64 = parse(&board["line"])?;
                require(grid > 0, "E_PROJECT placement grid")?;
                Some((line + gap + grid - 1) / grid * grid)
            } else {
                None
            };
            if let Some(step) = stride {
                input["placement"]["step"] = json!(step);
            }
            input["placement"]["escape_um"] = json!(escape);
        }
        for key in [
            "laminate",
            "stock_provenance",
            "drill_design",
            "escape_window",
        ] {
            ans[key] = m[key].clone();
        }
        ans["fixture"] =
            json!({"drill_pressure":{"xy_each_um":SHIFT_EACH,"tool_plus_um":TOOL_PLUS}});
    }
    if r.detail {
        ans["request"] = input.clone();
    }
    if stage == "netlist" {
        return Ok(ans);
    }
    let placed = arrange::arrange(&input)?;
    let board = Board::compile(parse(&placed["board"])?, &lib)?;
    verify_ports(&board, &a)?;
    ans["key"] = json!(board.key);
    if r.detail {
        ans["placement"] = placed.clone();
    }
    if stage == "place" {
        ans["ok"] = json!(true);
        if r.detail {
            ans["solution"] = json!({"board":placed["board"]});
        }
        return Ok(ans);
    }
    let mut result = if let Some(policy) = &r.portfolio {
        require(
            policy.get("access").is_none_or(|x| x == true),
            "BGA requires power access",
        )?;
        let mut policy = policy.clone();
        require(policy.is_object(), "portfolio must be an object")?;
        policy["access"] = json!(true);
        let v = portfolio::search(&board, &lib, &policy, true)?;
        let mut summary = v["portfolio"].clone();
        if !r.detail {
            summary.as_object_mut().unwrap().remove("trials");
        }
        ans["portfolio"] = summary;
        v
    } else {
        route::execute(
            &json!({"op":"solve","solver":"endpoints","board_limit":1500000,"detail":true}),
            board,
            &lib,
            None,
        )?
    };
    ans["connected"] = result["connected"].clone();
    ans["open"] = result["open"].clone();
    ans["ok"] = result["ok"].clone();
    if result["ok"] == true {
        if project {
            // A private trial, before DFT. Validate the whole route set again and
            // derive physics, probe positions and artwork from the resulting copper.
            let actual = Board::compile(parse(&result["board"])?, &lib)?;
            let mut paths: Vec<Run> = parse(&result["routes"])?;
            result["seams"] = carrier::seams::uncommitted(&actual, &mut paths)?;
            // Store only replaced runs. The independent replay reconstructs
            // pre-probe copper by removing the actual access stubs.
            let mut original = result["routes"].take();
            let routed = json!(paths);
            result["before_surface"] = json!(
                original
                    .as_array_mut()
                    .ok_or("missing original runs")?
                    .iter_mut()
                    .zip(routed.as_array().ok_or("missing updated runs")?)
                    .filter_map(|(a, b)| if *a != *b { Some(a.take()) } else { None })
                    .collect::<Vec<_>>()
            );
            if actual.d.rules.ground_fill_width_um.is_some() {
                result["balance"] =
                    carrier::copper_bridge::sparse::on_carrier(&actual, &mut paths)?;
                let report = carrier::inner_mesh::extend_ground(&actual, &mut paths)?;
                require(
                    report["status"] == "geometry_only",
                    &format!("incomplete inner ground {}", report["reason"]),
                )?;
                result["inner_mesh"] = report;
                result["routes"] = json!(paths);
            } else {
                result["routes"] = routed;
            }
        }
        let access = if r.portfolio.is_some() {
            result["dft"].take()
        } else {
            let mut check = json!({"op":"power_access","board":result["board"],"routes":result["routes"],"repair":true,"detail":true});
            if project {
                check["allow_bend"] = json!(true);
                check["fixture"] = ans["fixture"].clone();
            }
            let mut access = dft::run(&check, None)?;
            result["board"] = access["board"].take();
            result["routes"] = access["routes"].take();
            access
        };
        let updated = Board::compile(parse(&result["board"])?, &lib)?;
        let runs: Vec<Run> = parse(&result["routes"])?;
        verify_ports(&updated, &a)?;
        require(updated.verify(&runs)?.is_empty(), "cold route")?;
        result["key"] = json!(updated.key);
        ans["key"] = result["key"].clone();
        result["length_um"] = json!(runs.iter().map(Run::length).sum::<i64>());
        let mut layer = vec![0i64; updated.n()];
        for r in &runs {
            for &(a, z, l) in &r.lines {
                layer[l - 1] += (a.d2(z) as f64).sqrt().round() as i64;
            }
        }
        let mut baseline = json!({});
        for key in [
            "diagnostic",
            "reports",
            "revision",
            "selected",
            "minimum_feasible_in_set",
        ] {
            if let Some(old) = result.as_object_mut().and_then(|o| o.remove(key)) {
                baseline[key] = old;
            }
        }
        result["before_dft"] = baseline;
        result["layer_um"] = json!(layer);
        result["physics"] = physics::report(&updated, &runs);
        result["return_risk"] = json!(physics::risk(&updated, &runs));
        let signals = spi::review(&updated, &runs)?;
        ans["spi_risk"] = signals["summary"].clone();
        if r.detail {
            ans["spi_geometry"] = signals;
        }
        ans["length_um"] = result["length_um"].clone();
        ans["vias"] = result["via"].clone();
        ans["ok"] = access["ok"].clone();
        ans["missing"] = access["missing"].clone();
        result["dft"] = access;
    }
    ans["status"] = json!(if ans["ok"] == true {
        "geometry_review_only"
    } else {
        "partial"
    });
    ans["geometry_ok"] = ans["ok"].clone();
    ans["power_status"] = json!("external_audit_required");
    ans["limits"] = json!([
        "No external supply or injection at VCAP. Open probe stubs add unverified parasitics.",
        "Require high impedance host pins during reset. SWD only. NRST open-drain.",
        "Unknown loading and SPI edges. Static worst case, thermal and fabrication review pending."
    ]);
    if project {
        assembly::stock::remove_solver_times(&mut result);
        if let Some(before) = result.get_mut("before_dft") {
            assembly::stock::remove_solver_times(before);
        }
        if ans["geometry_ok"] == true {
            ans["status"] = json!("structure_only");
            ans["ok"] = json!(false);
            ans["holds"] = json!(["upstream"]);
        }
    }
    if r.detail {
        ans["solution"] = result;
    }
    Ok(ans)
}
