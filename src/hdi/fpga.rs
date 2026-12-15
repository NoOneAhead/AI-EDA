//! Bounded bank allocation, single-rail schematic and physical carrier search.
mod banks;
mod topology;
use super::*;
use assembly::{Assembly, Book, number, verify_ports};
use topology::Circuit;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    size_um: Pt,
    layers: usize,
    supply_v: f64,
    input_tolerance: f64,
    clock_hz: u64,
    jtag_hz: u64,
    ports: Vec<banks::Port>,
    high_load: bool,
    stage: String,
    #[serde(default)]
    detail: bool,
    budget: Option<usize>,
    attempts: Option<usize>,
    clock_pin: Option<usize>,
}
fn validate(r: &Request, l: &Value) -> V {
    require(
        r.op == "fpga_carrier"
            && r.layers == 4
            && matches!(r.stage.as_str(), "design" | "schematic")
            && (30000..=150000).contains(&r.size_um.0)
            && (30000..=150000).contains(&r.size_um.1)
            && (1..=8).contains(&r.attempts.unwrap_or(3))
            && r.clock_hz > 0
            && r.jtag_hz > 0,
        "FPGA carrier size, stage, frequency or attempts",
    )?;
    let lo = r.supply_v * (1. - r.input_tolerance);
    let hi = r.supply_v * (1. + r.input_tolerance);
    let head = lo - number(l, "minimum_v")?;
    let foot = number(l, "maximum_v")? - hi;
    require(
        r.supply_v == number(l, "nominal_v")?
            && (0.0..1.0).contains(&r.input_tolerance)
            && head >= -1e-12
            && foot >= -1e-12,
        "supply violates shared VCC or VCCIO envelope",
    )?;
    let half = 5e8 / r.jtag_hz as f64;
    let t = half - number(l, "tck_low_min_ns")?.max(number(l, "tck_high_min_ns")?);
    require(
        r.jtag_hz as f64 <= number(l, "jtag_max_hz")? && t >= 0.,
        "TCK rate or pulse width",
    )?;
    Ok(
        json!({"source_v":[lo,hi],"available_drop_v":head.max(0.),"available_overshoot_v":foot.max(0.),
      "tck_50_percent_margin_ns":t,"clock_hz":r.clock_hz,"tck_hz":r.jtag_hz,
      "tj_c":l["tj_c"],"monotonic_ramp_v_per_ms":l["ramp_v_per_ms"]}),
    )
}

// The edge normal follows the centroid of the actual signal terminals.
// Choose header orientation by the sign of package-to-header covariance.
fn orient(c: &Circuit, book: &Book, deg: i32, edge: &mut Value) -> Res<()> {
    for (id, mpn) in c.a.bom.iter().filter(|(id, _)| id.starts_with('J')) {
        let mut joins = vec![];
        let at = |name: &str, part: &str| -> Res<Pt> {
            let i = name
                .split_once('.')
                .ok_or("E_PAD id")?
                .1
                .parse::<usize>()
                .map_err(|_| "E_PAD number")?;
            let [x, y, _, _] = book.get(part)?.pads_um[i - 1];
            Ok(Pt(x, y))
        };
        let prefix = format!("{id}.");
        for (net, pads) in &c.a.nets {
            if net == "V33" || net == "GND" {
                continue;
            }
            if let Some(p) = pads.iter().find(|s| s.starts_with(&prefix))
                && let Some(u) = pads.iter().find(|s| s.starts_with("U1."))
            {
                joins.push((at(u, &c.a.bom["U1"])?.rotate(deg), at(p, mpn)?));
            }
        }
        if joins.is_empty() {
            continue;
        }
        let x = joins.iter().map(|p| p.0.0).sum::<i32>();
        let y = joins.iter().map(|p| p.0.1).sum::<i32>();
        let vertical = x.abs() > y.abs();
        let side = match (vertical, x >= 0, y >= 0) {
            (true, true, _) => "right",
            (true, false, _) => "left",
            (false, _, true) => "bottom",
            _ => "top",
        };
        let axis = |p: Pt| i64::from(if vertical { p.1 } else { p.0 });
        let mut angle = if vertical { 90 } else { 0 };
        let mut score = 0;
        for &(u, p) in &joins {
            for &(v, q) in &joins {
                score += (axis(u) - axis(v)) * (axis(p.rotate(angle)) - axis(q.rotate(angle)));
            }
        }
        if score < 0 {
            angle += 180;
        }
        edge[id] = json!([[side, 4300, angle]]);
    }
    Ok(())
}

fn arrange(c: &Circuit, r: &Request, turn: usize, book: &Book) -> V {
    let mut edge = json!({});
    let sides = ["top", "right", "bottom", "left"];
    for id in c.a.bom.keys().filter(|k| k.starts_with('J')) {
        let mut options = vec![];
        for i in 0..4 {
            let k = (i + turn) % 4;
            for rot in [0, 180] {
                options.push(json!([sides[k], 4300, rot + 90 * (k % 2)]));
            }
        }
        edge[id] = json!(options);
    }
    let mut plan = json!({"op":"arrange","placement":{"edge":edge,"near":c.near,"step":400,"beam":4,"budget":1600000},
        "board":{"size":r.size_um,"grid":100,"line":150,"gap":150,"process":"ML23",
        "through_um":[340,300,600],"min_finished_um":250,"copper":[35,35,35,35],
        "dielectric":[180,1100,180],"planes":{"2":"GND","3":"V33"},"ground":"GND",
        "parts":c.a.parts,"mounts":c.a.mounts,"budget":48000,"strategy":"center",
        "rules":{"attract":c.attract}}});
    if turn > 0 {
        let deg = (((turn - 1) % 4) * 90) as i32;
        orient(c, book, deg, &mut plan["placement"]["edge"])?;
        let Pt(w, h) = r.size_um;
        let mut distance = vec![];
        for p in plan["board"]["parts"]
            .as_array_mut()
            .ok_or("E_PLACEMENT parts")?
        {
            let id = p["id"].as_str().ok_or("E_ID")?.to_owned();
            if id.starts_with("CB") {
                distance.push(json!(["U1", id, 12200, w + h]));
            }
            if id.starts_with(['C', 'R']) {
                p["bottom"] = json!(true);
            }
        }
        plan["board"]["rules"]["distance"] = json!(distance);
        plan["board"]["rules"]["rotation"] = json!({"U1":[deg]});
        plan["board"]["rules"]["window"] = json!({"U1":[[w/5,h/5],[4*w/5,4*h/5]]});
        if turn.is_multiple_of(2) {
            for pair in plan["placement"]["near"]
                .as_array_mut()
                .ok_or("E_PLACEMENT near")?
            {
                if pair[0].as_str().is_some_and(|s| s.starts_with('C')) {
                    pair[2] = json!(2200);
                }
            }
        }
        if turn > 4 {
            plan["placement"]["step"] = json!(300);
        }
    }
    Ok(plan)
}

pub(super) fn run(q: &Value, out: Option<&Path>) -> V {
    let r: Request = parse(q)?;
    require(
        out.is_none() || r.stage == "design",
        "CAM requires design stage",
    )?;
    let book = topology::parts()?;
    let chip: topology::Device = parse(&book.interfaces["fpga"])?;
    let margins = validate(&r, &chip.limits)?;
    let pins = chip.resources(&book, &r)?;
    let search = banks::assign(&r.ports, &pins, r.budget.unwrap_or(40000))?;
    let lib = library()?;
    let mut answer = json!({"qualified":false,"measured":false,"status":"no_candidate","ok":false,
        "mpn":chip.mpn,"eligible":pins.len(),"trials":search.trials,"budget_limited":search.bounded,"margins":margins,
        "holds":["dynamic_load_and_rail_noise","clock_and_io_timing","power_sequence_and_ramp",
        "thermal_and_emc","effective_capacitance","land_pattern_review","no_external_backfeed"]});
    let mut logs = vec![];
    let mut best = None;
    let attempts = if r.stage == "design" {
        r.attempts.unwrap_or(3)
    } else {
        1
    };
    for i in 0..attempts {
        let (cost, alloc) = &search.plans[i % search.plans.len()];
        let clock = r.clock_pin.unwrap_or(chip.clock[i % chip.clock.len()]);
        let c = chip.assemble(&book, &r, alloc, clock)?;
        let mut row = json!({"allocation":alloc,"clock_pin":clock,"package_span_um":cost});
        let sol = if r.stage == "design" {
            let trial = (|| -> Res<(Value, usize)> {
                let plan = arrange(&c, &r, i, &book)?;
                let pos = arrange::arrange(&plan)?;
                let b = Board::compile(parse(&pos["board"])?, &lib)?;
                verify_ports(&b, &c.a)?;
                let mut sol = route::execute(
                    &json!({"op":"solve","solver":"guided","detail":true,"board_limit":550000}),
                    b,
                    &lib,
                    None,
                )?;
                if i > 0 && sol["ok"] != true {
                    let b = Board::compile(parse(&sol["board"])?, &lib)?;
                    let mut runs: Vec<Run> = parse(&sol["routes"])?;
                    let mut remaining = 550000usize
                        .checked_sub(parse(&sol["expanded"])?)
                        .ok_or("E_BUDGET initial route")?;
                    row["prior_open"] = sol["open"].clone();
                    row["prior_failure"] = sol["failure"].clone();
                    let before = remaining;
                    let open = route::stitch::recover(&b, &mut runs, &mut remaining, &mut row)?;
                    row["repair_work"] = json!(before - remaining);
                    sol["ok"] = json!(open.is_empty());
                    sol["failure"] = if open.is_empty() {
                        Value::Null
                    } else {
                        json!("remaining opens after plane and terminal recovery")
                    };
                    sol["expanded"] = json!(550000 - remaining);
                    sol["via"] = json!(runs.iter().map(|x| x.vias.len()).sum::<usize>());
                    sol["length_um"] = json!(runs.iter().map(Run::length).sum::<i64>());
                    sol["connected"] = json!(b.nets.len() - open.len());
                    sol["open"] = json!(open);
                    sol["routes"] = json!(runs);
                }
                let connected = parse(&sol["connected"])?;
                Ok((sol, connected))
            })();
            match trial {
                Ok((sol, n)) => {
                    for k in [
                        "connected",
                        "open",
                        "expanded",
                        "via",
                        "length_um",
                        "failure",
                    ] {
                        row[k] = sol[k].clone();
                    }
                    Some((sol, n))
                }
                Err(e) => {
                    row["error"] = json!(e);
                    None
                }
            }
        } else {
            None
        };
        logs.push(row);
        let n = sol.as_ref().map(|(_, n)| *n);
        let done = n == Some(c.a.nets.len());
        if best.is_none() || n > best.as_ref().and_then(|(x, _, _)| *x) {
            best = Some((n, i, (c.a, sol)));
        }
        if done {
            break;
        }
    }
    let (n, i, (a, sol)) = best.ok_or("E_FPGA no assignment")?;
    answer["attempts"] = json!(logs.len());
    answer["selected"] = json!(i);
    answer["clock_pin"] = logs[i]["clock_pin"].clone();
    answer["parts"] = json!(a.bom.len());
    answer["net_count"] = json!(a.nets.len());
    if let Some((sol, _)) = sol {
        let (sol, _) = assembly::simplify(sol, &lib)?;
        let b = Board::compile(parse(&sol["board"])?, &lib)?;
        verify_ports(&b, &a)?;
        let runs: Vec<Run> = parse(&sol["routes"])?;
        let open = b.verify(&runs)?;
        require(
            n == Some(a.nets.len() - open.len()) && sol["ok"] == open.is_empty(),
            "inconsistent route",
        )?;
        answer["open"] = json!(open);
        answer["connected"] = json!(n);
        answer["vias"] = json!(runs.iter().map(|r| r.vias.len()).sum::<usize>());
        answer["length_um"] = json!(runs.iter().map(Run::length).sum::<i64>());
        answer["ok"] = json!(open.is_empty());
        answer["status"] = json!(if open.is_empty() {
            "review_required"
        } else {
            "partial"
        });
        answer["key"] = json!(b.key);
        if open.is_empty()
            && let Some(path) = out
        {
            cam::emit(path, &b, &runs)?;
            answer["cam"] = json!("independent_check_required");
        }
        if r.detail {
            answer["board"] = sol["board"].clone();
            answer["routes"] = sol["routes"].clone();
            answer["check"] = json!({"open":open,"connected":n,"key":b.key});
        }
    } else if r.stage == "schematic" {
        answer["ok"] = json!(true);
        answer["status"] = json!("schematic_only");
    } else {
        answer["failure"] = logs[i]["error"].clone();
    }
    if r.detail {
        answer["allocation"] = logs[i]["allocation"].clone();
        answer["history"] = json!(logs);
        answer["bom"] = json!(a.bom);
        answer["nets"] = json!(a.nets);
        answer["nc"] = json!(a.nc);
    }
    Ok(answer)
}
#[cfg(test)]
mod tests {
    use super::*;
    fn sample() -> Value {
        let mut q: Value =
            serde_json::from_str(include_str!("../../examples/acceptance/fpga.json")).unwrap();
        q["stage"] = json!("schematic");
        q
    }
    #[test]
    fn rejects_voltage_clock_and_bank_conflicts() {
        for (key, value) in [
            ("clock_pin", json!(89)),
            ("supply_v", json!(2.5)),
            ("input_tolerance", json!(0.06)),
            ("ports", json!([{"name":"u","bits":8,"bank":"0"}])),
            ("jtag_hz", json!(25000001)),
            ("budget", json!(1)),
        ] {
            let mut q = sample();
            q[key] = value;
            assert!(run(&q, None).is_err(), "{key}");
        }
    }
    #[test]
    fn connector_split_preserves_pin_order() {
        let mut q = sample();
        q["ports"] = json!([{"name":"sensor","bits":15,"bank":"1"}]);
        q["high_load"] = json!(false);
        let v = run(&q, None).unwrap();
        assert!(v["nc"].as_array().unwrap().iter().any(|p| p == "U1.89"));
        for (i, term) in [(0, "J1.1"), (8, "J2.1"), (13, "J3.1"), (14, "J3.2")] {
            assert!(
                v["nets"][format!("IO_sensor_{i}")]
                    .as_array()
                    .unwrap()
                    .iter()
                    .any(|pin| pin == term)
            );
        }
        assert_eq!(
            v["bom"]
                .as_object()
                .unwrap()
                .keys()
                .filter(|k| k.starts_with("CB"))
                .count(),
            6
        );
        assert_eq!(v["qualified"], false);
    }
}
