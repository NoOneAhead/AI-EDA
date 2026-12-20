//! Two-channel, time-interleaved acquisition using explicit RC selection,
//! external SPI scheduling and source-bound assembly geometry.
use super::*;
use assembly::{
    Assembly, Assignment, Book, mapped_parts, number, pins, port, simplify, text, verify_ports,
};
use revision::automatic_revisions;
mod converters;
pub(super) use converters::check_knowledge;
mod electrical;
pub(super) mod physical;
mod precision;
pub(super) use precision::{edit_basis, recover};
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
    channels: usize,
    input_v: [f64; 2],
    source_ohm: f64,
    min_bits: usize,
    rate_hz: f64,
    logic_v: f64,
    pass_hz: f64,
    max_loss_db: f64,
    stop_hz: f64,
    min_stop_db: f64,
    max_dc_fraction: f64,
    ambient_c: Option<[f64; 2]>,
    sclk_hz: Option<f64>,
    solver: Option<String>,
    adc_choice: Option<String>,
    stage: Option<String>,
    #[serde(default)]
    detail: bool,
    // An internal policy. A request cannot approve an embedded replacement.
    #[serde(skip)]
    project: Option<[f64; 2]>,
    // Only the internal module caller can supply shared rails and SPI.
    #[serde(skip)]
    embedded: bool,
    // Assigned by the checked controller graph, never from a stand-alone request.
    #[serde(skip)]
    spi_groups: Vec<usize>,
}

impl Request {
    fn fanout(&self) -> usize {
        if self.spi_groups.is_empty() {
            return self.channels;
        }
        let first = self.spi_groups.iter().filter(|&&n| n == 0).count();
        first.max(self.spi_groups.len() - first)
    }
}

pub(in crate::hdi) fn bank_id(prefix: &str, pair: usize) -> String {
    if pair == 0 {
        prefix.into()
    } else {
        format!("{prefix}{}", pair + 1)
    }
}

fn topology(book: &Book, review: &Value, r: &Request) -> Res<Assembly> {
    let channels = r.channels;
    let mut a = Assembly::default();
    let cfg = &book.interfaces;
    let header = text(&cfg["headers"], "two")?;
    let ref_cfg = &cfg["reference"];
    let buf = &cfg["buffer"];
    let adc = &cfg["adc"];
    let aa = &review["filter"]["selected"];
    // The embedded acquisition function has no external host or power jack.
    if !r.embedded {
        port(
            &mut a,
            book,
            "JPWR",
            header,
            &[("VIN", "source"), ("GND", "source")],
        )?;
        port(
            &mut a,
            book,
            "JSPI",
            text(&cfg["headers"], "six")?,
            &[
                ("GND", "passive"),
                ("SCLK", "output"),
                ("SDATA", "input"),
                ("CS1", "output"),
                ("CS2", "output"),
                ("VREF", "passive"),
            ],
        )?;
    }
    a.add(
        book,
        "UR",
        text(ref_cfg, "mpn")?,
        Assignment::ordered(&["GND", "GND", "VIN", "VIN", "VREF", "VREF"]),
    )?;
    for pair in 0..channels / 2 {
        let (x, y) = (2 * pair + 1, 2 * pair + 2);
        let (a1, a2, f1, f2) = (
            format!("ADC{x}"),
            format!("ADC{y}"),
            format!("F{x}"),
            format!("F{y}"),
        );
        a.add(
            book,
            &bank_id("UB", pair),
            text(buf, "mpn")?,
            Assignment::ordered(&[&a1, &a1, &f1, "GND", &f2, &a2, &a2, "VREF"]),
        )?;
        // Preserve the two-layer part order and its historical request hashes.
        if pair == 0 {
            for (id, mpn, power) in [
                ("CI", text(ref_cfg, "input_bypass_mpn")?, "VIN"),
                ("CO", text(ref_cfg, "output_bypass_mpn")?, "VREF"),
            ] {
                a.add(book, id, mpn, Assignment::ordered(&[power, "GND"]))?;
            }
        }
        a.add(
            book,
            &bank_id("CB", pair),
            text(buf, "bypass_mpn")?,
            Assignment::ordered(&["VREF", "GND"]),
        )?;
    }
    for n in 1..=channels {
        let raw = format!("IN{n}");
        let filter = format!("F{n}");
        let out = format!("ADC{n}");
        let cs = format!("CS{n}");
        port(
            &mut a,
            book,
            &format!("J{n}"),
            header,
            &[(&raw, "output"), ("GND", "passive")],
        )?;
        for (prefix, mpn, pair) in [
            ("R", text(aa, "resistor")?, [raw.as_str(), filter.as_str()]),
            ("C", text(aa, "capacitor")?, [filter.as_str(), "GND"]),
            (
                "RP",
                text(&cfg["spi"], "pullup_mpn")?,
                ["VREF", cs.as_str()],
            ),
            ("CD", text(adc, "bypass_mpn")?, ["VREF", "GND"]),
        ] {
            a.add(
                book,
                &format!("{prefix}{n}"),
                mpn,
                Assignment::ordered(&pair),
            )?;
        }
        let bus = r.spi_groups.get(n - 1).copied().unwrap_or(0);
        a.add(
            book,
            &format!("U{n}"),
            text(adc, "mpn")?,
            pins(
                adc,
                &[
                    ("vdd", "VREF"),
                    ("sdata", &bank_id("SDATA", bus)),
                    ("cs_n", &cs),
                    ("sclk", &bank_id("SCLK", bus)),
                    ("gnd", "GND"),
                    ("vin", &out),
                ],
            )?,
        )?;
    }
    for k in a.bom.values().collect::<Set<_>>() {
        let record = book.get(k)?;
        record
            .screen(150, 80, 250)
            .map_err(|e| format!("{e} {k}"))?;
        if let Some(rated) = record.limits["rated_v"].as_f64() {
            require(
                review["supply_v"][1].as_f64().is_some_and(|v| v <= rated),
                "part voltage",
            )?;
        }
    }
    Ok(a)
}

fn verify(b: &Board, a: &Assembly, adc: &Value) -> Res<()> {
    verify_ports(b, a)?;
    require(
        b.n() == 2
            && b.d.planes.is_empty()
            && a.nc.len() == 2 * parse::<Vec<usize>>(&adc["pin_map"]["mandatory_nc"])?.len(),
        "dual ADC assembly",
    )?;
    for (id, net, role) in [
        ("JPWR.1", "VIN", "source"),
        ("JPWR.2", "GND", "source"),
        ("UR.6", "VREF", "source"),
        ("UR.5", "VREF", "input"),
        ("JSPI.3", "SDATA", "input"),
        ("JSPI.2", "SCLK", "output"),
        ("JSPI.6", "VREF", "passive"),
        ("UB.1", "ADC1", "output"),
        ("UB.7", "ADC2", "output"),
    ] {
        require(
            b.pins
                .iter()
                .any(|p| p.id == id && p.net == net && p.role == role),
            &format!("ADC port {id}"),
        )?;
    }
    for n in 1..=2 {
        for (function, net, role) in [
            ("vdd", "VREF".to_owned(), "power"),
            ("gnd", "GND".to_owned(), "ground"),
            ("vin", format!("ADC{n}"), "input"),
            ("sclk", "SCLK".to_owned(), "input"),
            ("cs_n", format!("CS{n}"), "input"),
            ("sdata", "SDATA".to_owned(), "signal"),
        ] {
            let id = format!("U{n}.{}", parse::<usize>(&adc["pin_map"][function])?);
            require(
                b.pins
                    .iter()
                    .any(|p| p.id == id && p.net == net && p.role == role),
                &format!("ADC signal {id}"),
            )?;
        }
    }
    Ok(())
}

fn sides(vertical: bool) -> (&'static str, &'static str, &'static str) {
    if vertical {
        ("top", "bottom", "left")
    } else {
        ("left", "right", "top")
    }
}

pub(in crate::hdi) fn edge_options(Pt(w, h): Pt, edge: &str) -> Value {
    let horizontal = matches!(edge, "top" | "bottom");
    let inset = ((if horizontal { h } else { w }) / 8).clamp(4200, 5400);
    let rot = if horizontal { 0 } else { 90 };
    json!([[edge, inset, rot], [edge, inset, rot + 180]])
}

fn strip(Pt(w, h): Pt, vertical: bool, i: i32, n: i32) -> Value {
    if vertical {
        json!([[w * i / n, 0], [w * (i + 1) / n, h]])
    } else {
        json!([[0, h * i / n], [w, h * (i + 1) / n]])
    }
}

// Restrict only functional regions and relative distances. No seed placement,
// hand-routed path, pin nudging or prescribed component centre is supplied.
fn placement(a: &Assembly, r: &Request, vdd: usize, vertical: bool, separate: bool) -> Value {
    let (input, output, power) = sides(vertical);
    let opts = |edge: &str| edge_options(r.size_um, edge);
    let mut area = json!({});
    let mut near = vec![json!(["CI.1", "UR.4", 5000]), json!(["CO.1", "UR.6", 5000])];
    let mut attract = vec![json!(["UR", "JPWR", 12]), json!(["UR", "UB", 5])];
    for pair in 0..r.channels / 2 {
        near.push(json!([
            format!("{}.1", bank_id("CB", pair)),
            format!("{}.8", bank_id("UB", pair)),
            5000
        ]));
    }
    for i in 0..r.channels as i32 {
        let n = i + 1;
        let amp = bank_id("UB", i as usize / 2);
        let region = strip(r.size_um, vertical, i, r.channels as i32);
        area[format!("J{n}")] = region.clone();
        if separate {
            for prefix in ["R", "C", "U", "CD", "RP"] {
                area[format!("{prefix}{n}")] = region.clone();
            }
        }
        near.push(json!([format!("CD{n}.1"), format!("U{n}.{vdd}"), 5000]));
        near.push(json!([
            format!("C{n}.1"),
            format!("{amp}.{}", if n % 2 == 1 { 3 } else { 5 }),
            7800
        ]));
        attract.push(json!([format!("R{n}"), format!("C{n}"), 15]));
        attract.push(json!([format!("RP{n}"), format!("U{n}"), 5]));
        attract.push(json!([format!("U{n}"), amp, 8]));
    }
    json!({"op":"arrange","board":{"size":r.size_um,"process":"ML23","grid":100,"line":150,"gap":150,
        "through_um":[340,300,600],"min_finished_um":250,"copper":[35,35],"dielectric":[1530],
        "planes":{},"ground":"GND","strategy":"center","budget":30000,"parts":a.parts,
        "rules":{"window":area,"attract":attract}},
        "placement":{"step":300,"beam":4,"budget":1200000,
            "edge":{"JPWR":opts(power),"J1":opts(input),"J2":opts(input),"JSPI":opts(output)},"near":near}})
}

const ROUTE_LIMIT: usize = 350000;

#[derive(Default)]
struct Surface<'a> {
    retry_plane: bool,
    drill: Option<&'a Value>,
}
fn solve(
    plan: &Value,
    stage: &str,
    solver: &str,
    lib: &Value,
    a: &Assembly,
    mode: Surface<'_>,
    validate: impl Fn(&Board, &Assembly) -> Res<()>,
) -> V {
    let placed = arrange::arrange(plan)?;
    let mut b = Board::compile(parse(&placed["board"])?, lib)?;
    validate(&b, a)?;
    if mode.drill.is_some() {
        // Anchor the grid at the finer lead, so the last, off-grid hop
        // terminates on the wider receiving land. No physical edits.
        let widths: Vec<_> = b
            .pins
            .iter()
            .map(|p| {
                let shape = p.shape();
                (shape.hi.0 - shape.lo.0).min(shape.hi.1 - shape.lo.1)
            })
            .collect();
        for (key, ids) in &mut b.nets {
            if !b.d.planes.values().any(|v| v == key) {
                ids.sort_by_key(|&i| widths[i]);
            }
        }
    }
    if stage == "place" {
        return Ok(json!({"ok":true,"placement":placed,"board":placed["board"]}));
    }
    let mut candidate = route::execute(
        &json!({"op":"solve","solver":solver,"detail":true,"board_limit":ROUTE_LIMIT}),
        b,
        lib,
        None,
    )?;
    let mut repair = json!({});
    if mode.retry_plane && candidate["ok"] != true {
        route::stitch::finish(
            &mut candidate,
            lib,
            ROUTE_LIMIT,
            &mut repair,
            route::stitch::Join::Centre,
        )?;
    }
    let expanded = candidate["expanded"].clone();
    let (mut s, cleanup) = simplify(candidate, lib)?;
    let mut result = json!({"ok":false,"open":s["open"],"connected":s["connected"],"placement":placed,"cleanup":cleanup,
        "board":s["board"],"routes":s["routes"],"failure":s["failure"],"expanded":expanded});
    if repair.get("prior_open").is_some() {
        result["plane_retry"] = repair;
    }
    if s["ok"] == true {
        if s["board"]["copper"]
            .as_array()
            .is_some_and(|c| c.len() == 2)
            && board::two_layer::accepts(parse(&s["board"]["through_um"])?)
        {
            let board = Board::compile(parse(&s["board"])?, lib)?;
            let mut runs: Vec<Run> = parse(&s["routes"])?;
            result["surface"] = carrier::fill::repair(&board, &mut runs)?;
            s["routes"] = json!(runs);
        }
        let mut req = json!({"op":"power_access","repair":true,"detail":true});
        if let Some(drill) = mode.drill {
            let board = Board::compile(parse(&s["board"])?, lib)?;
            let mut routes: Vec<Run> = parse(&s["routes"])?;
            result["seams"] = carrier::seams::uncommitted(&board, &mut routes)?;
            let protected = board
                .pins
                .iter()
                .filter(|p| matches!(p.role.as_str(), "source" | "power"))
                .map(|p| p.net.clone())
                .collect();
            result["surface"] = carrier::fill::repair_outer(&board, &mut routes, &protected)?;
            let (balanced, proposed, trace) =
                carrier::copper_bridge::balance(&board, &routes, lib)?;
            if trace["changed"] == true {
                validate(&balanced, a)?;
                s["board"] = json!(balanced.d);
                routes = proposed;
            }
            result["ground_bridge"] = trace;
            s["routes"] = json!(routes);
            req["fixture"] = json!({"drill_pressure":{"xy_each_um":drill["position_axis_um"],"tool_plus_um":drill["tool_plus_um"]}});
        }
        req["board"] = s["board"].take();
        req["routes"] = s["routes"].take();
        let mut access = dft::run(&req, None)?;
        result["board"] = access["board"].take();
        result["routes"] = access["routes"].take();
        result["ok"] = access["ok"].clone();
        result["dft"] = access;
    }
    Ok(result)
}

pub(super) fn recheck_sensor(q: &Value, board: &Board, routes: &[Run]) -> V {
    precision::sensor::replay(q, board, routes)
}
pub(super) fn valid_groups(channels: usize, buses: &[usize]) -> bool {
    if buses.is_empty() {
        return matches!(channels, 2 | 4);
    }
    buses.len() == channels
        && buses.as_chunks::<2>().0.iter().all(|x| x[0] == x[1])
        && (0..2).all(|i| matches!(buses.iter().filter(|&&b| b == i).count(), 2 | 4))
        && buses.iter().all(|&b| b < 2)
}

pub(super) fn module(q: &Value, project: Option<[f64; 2]>, buses: &[usize]) -> V {
    let mut r: Request = parse(q)?;
    require(
        valid_groups(r.channels, buses),
        "invalid paired ADC grouping",
    )?;
    r.spi_groups = buses.to_vec();
    r.project = project;
    r.embedded = true;
    require(
        r.op == "analog_capture"
            && matches!(r.layers, 2 | 4)
            && r.detail
            && r.stage.as_deref() == Some("netlist")
            && r.solver.is_none(),
        "acquisition module",
    )?;
    converters::select(&r, "netlist", "quality", None)
}

pub(super) fn run(q: &Value, out: Option<&Path>) -> V {
    execute(q, out, None)
}

pub(super) fn project(q: &Value, limits: [f64; 2]) -> V {
    execute(q, None, Some(limits))
}

fn execute(q: &Value, out: Option<&Path>, project: Option<[f64; 2]>) -> V {
    if q["op"] == "sensor_interface" {
        return precision::sensor::run(q, out);
    }
    if q.get("max_input_error_mv").is_some() || q.get("max_reference_pp_mv").is_some() {
        if let Some(limits) = project {
            return precision::project(q, limits);
        }
        return precision::run(q, out);
    }
    let mut r: Request = parse(q)?;
    r.project = project;
    let stage = r.stage.as_deref().unwrap_or("route");
    let solver = r.solver.as_deref().unwrap_or("quality");
    let Pt(w, h) = r.size_um;
    require(
        r.op == "analog_capture"
            && r.layers == 2
            && (12000..=200000).contains(&w)
            && (12000..=200000).contains(&h)
            && matches!(stage, "route" | "place" | "netlist")
            && matches!(solver, "quality" | "guided")
            && (out.is_none() || stage == "route"),
        "analog stage, size or layers",
    )?;
    converters::select(&r, stage, solver, out)
}

fn candidate(r: &Request, stage: &str, solver: &str, lib: &Value, book: &Book, keep: bool) -> V {
    let review = electrical::screen(r, book)?;
    let adc = &book.interfaces["adc"];
    let vdd = parse::<usize>(&adc["pin_map"]["vdd"])?;
    let mut a = topology(book, &review, r)?;
    let revisions = if r.project.is_some() {
        automatic_revisions(&a, lib)?
    } else {
        Map::new()
    };
    a.parts = revision::apply(&a, lib, &revisions)?;
    let mut answer = json!({"ok":stage=="netlist","status":if stage=="netlist"{"netlist"}else{"no_candidate"},
         "parts":a.parts.len(),"nets":a.nets.len(),"filter":review["filter"]["selected"],"dc":review["dc"],
         "rate_hz":r.rate_hz,"stage":stage,"qualified":false,"measured":false,"acceptance":"unknown",
         "limits":"Conditional model. Shared tri-state SDATA requires external scheduling. No guarantee for loading, kickback or 3.3 V offset."});
    let profile = (r.project.is_some() && !r.embedded)
        .then(board::two_layer::selection)
        .transpose()?;
    if let Some(policy) = profile {
        answer["dc_budget"] = json!({"conditional_v":review["dc"]["conditional_v"],"limit_v":review["dc"]["limit_v"]});
        for field in ["laminate", "stock_provenance", "drill_design"] {
            answer[field] = policy[field].clone();
        }
    }
    let planned = |vertical, separate| -> V {
        let mut plan = placement(&a, r, vdd, vertical, separate);
        if let Some(policy) = profile {
            board::two_layer::apply(&mut plan, policy)?;
        }
        Ok(plan)
    };
    if !revisions.is_empty() {
        answer["package_revisions"] = json!(revisions);
    }
    if r.detail {
        answer["schematic"] = json!({"nets":a.nets,"nc":a.nc,"bom":a.bom});
        answer["electrical"] = review.clone();
    }
    if stage == "netlist" {
        if r.detail {
            if r.embedded {
                answer["members"] = json!(a.parts);
                answer["near"] = placement(&a, r, vdd, false, true)["placement"]["near"].take();
                answer["pin_map"] = adc["pin_map"].clone();
            } else {
                answer["request"] = planned(false, true)?;
            }
        }
        return Ok(answer);
    }
    let mut logs = vec![];
    let mut best = None;
    let mut count = 0;
    // The v0.35 request retains its four original attempts. With explicit
    // selection, only a spent search may retry on one manufacturing pitch.
    let mut spent = false;
    'grid: for coarse in [false, true] {
        if coarse && (r.adc_choice.is_none() || !spent) {
            break;
        }
        for (vertical, separate) in [(false, true), (false, false), (true, true), (true, false)] {
            let mut plan = planned(vertical, separate)?;
            if coarse {
                let b = &mut plan["board"];
                b["grid"] = json!(parse::<i32>(&b["line"])? + parse::<i32>(&b["gap"])?);
            }
            let mut row = json!({"vertical":vertical,"separate":separate});
            if r.adc_choice.is_some() {
                row["grid_um"] = plan["board"]["grid"].clone();
            }
            match solve(
                &plan,
                stage,
                solver,
                lib,
                &a,
                Surface::default(),
                |board, a| verify(board, a, adc),
            ) {
                Err(e) => row["error"] = json!(e),
                Ok(candidate) => {
                    for k in ["ok", "open", "connected", "failure", "expanded"] {
                        row[k] = candidate[k].clone();
                    }
                    row["missing"] = candidate["dft"]["missing"].clone();
                    let score = candidate["connected"].as_u64().unwrap_or(0);
                    let done = candidate["ok"] == true;
                    spent |= candidate["expanded"]
                        .as_u64()
                        .is_some_and(|n| n >= ROUTE_LIMIT as u64);
                    if best.is_none() || score > count || done {
                        best = Some((plan, candidate));
                        count = score;
                    }
                    if done {
                        logs.push(row);
                        break 'grid;
                    }
                }
            }
            logs.push(row);
        }
    }
    if let Some((plan, solution)) = best {
        let b = Board::compile(parse(&solution["board"])?, lib)?;
        verify(&b, &a, adc)?;
        answer["ok"] = solution["ok"].clone();
        answer["key"] = json!(b.key);
        answer["status"] = json!(if solution["ok"] != true {
            "partial"
        } else {
            "review_required"
        });
        if stage == "route" {
            let runs: Vec<Run> = parse(&solution["routes"])?;
            let open = b.verify(&runs)?;
            answer["open"] = json!(open);
            answer["dft_missing"] = solution["dft"]["missing"].clone();
            answer["length_um"] = json!(runs.iter().map(Run::length).sum::<i64>());
            answer["vias"] = json!(runs.iter().map(|x| x.vias.len()).sum::<usize>());
            if answer["ok"] == true {
                require(open.is_empty(), "analog cold opens")?;
                answer["physical"] = physical::audit(
                    &b,
                    &runs,
                    &review,
                    r.detail,
                    &adc["pin_map"],
                    r.project.unwrap_or([30.0, 0.03]),
                )?;
                answer["geometry_ok"] = json!(true);
                answer["status"] = json!(if answer["physical"]["all_screens_met"] == true {
                    "review_required"
                } else {
                    "geometry_only_screen_failed"
                });
                answer["ok"] = answer["physical"]["all_screens_met"].clone();
            }
        }
        if r.detail {
            answer["request"] = plan;
        }
        if r.detail || keep {
            answer["solution"] = solution;
        }
    }
    answer["attempts"] = json!(logs.len());
    if r.detail {
        answer["trials"] = json!(logs);
    }
    Ok(answer)
}
