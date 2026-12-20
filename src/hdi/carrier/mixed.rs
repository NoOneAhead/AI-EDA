//! A single board with an independent reference, controller and local SPI.
//! Rebuild electrical terminals from the two compiler outputs, with no
//! inherited board coordinates, external SPI connector or second supply jack.
use super::*;
use assembly::{number, text};

pub(in crate::hdi) const REVIEW_GAPS: &[&str] = &[
    "host_levels_and_drive",
    "reference_bias_and_capacitance",
    "adc_kickback_and_noise",
    "timing_and_startup",
    "assembly_and_physical_tests",
];

mod attachment;
mod previous;
pub(in crate::hdi) use previous::{Layout, Previous};
mod can;

fn assign(c: &mut Circuit, old: &Value, option: &Value, q: &Value) -> V {
    let chip = text(&old["design"]["trace"]["mux"], "controller")?;
    let mut units = vec![option];
    let graph = &q["composition"];
    let count = parse::<usize>(&q["analog"]["channels"])?;
    let groups = spi::groups(q)?;
    if !groups.is_empty() {
        units.push(
            old["options"]
                .as_array()
                .and_then(|v| v.iter().find(|row| row["unit"] != option["unit"]))
                .ok_or("E_MUX need independent SPI receivers")?,
        );
    }
    let gpio = parse::<Vec<Value>>(&old["gpio"])?;
    let gp: Set<String> = gpio
        .iter()
        .map(|p| text(p, "unit").map(str::to_string))
        .collect::<Res<_>>()?;
    let spare = c.a.nc.iter().map(String::as_str).collect::<Set<_>>();
    let mut used = Set::new();
    let mut pins_used = vec![];
    let mut buses = vec![];
    let mut selected = Set::new();
    for (index, unit) in units.iter().enumerate() {
        let pins: [String; 4] = parse(&unit["pins"])?;
        for pin in [&pins[0], &pins[2], &pins[3]] {
            require(
                used.insert(pin.clone()) && spare.contains(c.ordinal(&format!("{chip}.{pin}"))?),
                "SPI pad is allocated",
            )?;
        }
        require(gp.contains(&pins[3]), "select pin not GPIO")?;
        let clock = analog::bank_id("SCLK", index);
        let data = analog::bank_id("SDATA", index);
        let select = if groups.is_empty() {
            1
        } else {
            let channels: Vec<_> = (1..=count).filter(|i| groups[i - 1] == index).collect();
            let head = (1..=count)
                .find(|i| {
                    channels
                        .iter()
                        .any(|j| graph["host"][format!("CS{i}")] == graph["bind"][format!("CS{j}")])
                })
                .ok_or("E_MUX missing select for receiver")?;
            buses.push(
                json!({"unit":unit["unit"],"config":unit["config"],"clock":clock,"data":data,
                "select":format!("CS{head}"),"channels":channels}),
            );
            head
        };
        require(selected.insert(select), "duplicate primary select")?;
        pins_used.extend([
            (clock, "output", pins[0].clone()),
            (data, "input", pins[2].clone()),
            (format!("CS{select}"), "output", pins[3].clone()),
        ]);
    }
    // Keep all alternative SPI banks available. Order remaining spare GPIOs
    // by pad-number distance to the first free SCK bank.
    let mut reserved = Set::new();
    let mut first = usize::MAX;
    for group in old["options"].as_array().ok_or("E_MUX SPI")? {
        let ids: [String; 4] = parse(&group["pins"])?;
        first = first.min(
            c.ordinal(&format!("{chip}.{}", ids[0]))?
                .split_once('.')
                .ok_or("E_MUX pad")?
                .1
                .parse::<usize>()
                .map_err(|_| "E_MUX pad")?,
        );
        reserved.extend(ids);
    }
    let mut peripheral = can::mux(q, old, |name| {
        !reserved.contains(name)
            && gp.contains(name)
            && c.ordinal(&format!("{chip}.{name}"))
                .is_ok_and(|id| spare.contains(id))
    })?;
    let extension = attachment::mux(q, old, &mut peripheral)?;
    for (_, _, pad) in &peripheral {
        require(
            gp.contains(pad)
                && c.ordinal(&format!("{chip}.{pad}"))
                    .is_ok_and(|pin| spare.contains(pin)),
            "peripheral pad occupied",
        )?;
        require(reserved.insert(pad.clone()), "peripheral pad collision")?;
    }
    let mut extra: Vec<_> = gp
        .iter()
        .filter(|n| !reserved.contains(*n))
        .filter_map(|n| {
            let pad = c.ordinal(&format!("{chip}.{n}")).ok()?;
            let k = pad.split_once('.')?.1.parse::<usize>().ok()?;
            spare
                .contains(pad)
                .then_some((k.abs_diff(first), std::cmp::Reverse(k), n))
        })
        .collect();
    extra.sort();
    require(
        (2..=8).contains(&count) && extra.len() + selected.len() >= count,
        "insufficient independent GPIO selects",
    )?;
    let mut roles = json!({});
    for (i, (_, _, pin)) in (1..=count).filter(|n| !selected.contains(n)).zip(extra) {
        pins_used.push((format!("CS{i}"), "output", pin.clone()));
    }
    pins_used.extend(
        peripheral
            .iter()
            .map(|(label, role, pad)| (label.clone(), *role, pad.clone())),
    );
    for (signal, role, pin) in pins_used {
        let name = q["composition"]["host"][&signal]
            .as_str()
            .unwrap_or(&signal);
        let terminal = c.ordinal(&format!("{chip}.{pin}"))?.to_owned();
        let pad = terminal.split_once('.').ok_or("E_MUX terminal")?.1;
        let m =
            c.a.parts
                .iter_mut()
                .find(|p| p["id"] == chip)
                .ok_or("E_MUX controller")?;
        let site = m["package"]["sites"]
            .as_array_mut()
            .and_then(|list| list.iter_mut().find(|s| s[0] == pad))
            .ok_or("E_MUX missing site")?;
        require(
            site[1] == pin && site[2] == "unused",
            "SPI pin already occupied",
        )?;
        site[2] = json!(role);
        m["bind"][pad] = json!(name);
        roles[&signal] = json!({"pin":pin,"terminal":terminal,"role":role});
        if q.get("composition").is_some() {
            roles[&signal]["net"] = json!(name);
        }
        c.a.nc.retain(|id| id != &terminal);
        c.roles.insert(terminal.clone(), role.to_string());
        require(
            c.a.nets.insert(name.into(), vec![terminal]).is_none(),
            "SPI net conflict",
        )?;
    }
    let mut port = json!({"unit":option["unit"],"config":option["config"],"roles":roles,"mosi":"unused","chip_select":"separate GPIO outputs"});
    if buses.len() > 1 {
        port["buses"] = json!(buses);
    }
    if let Some(pins) = extension {
        port["attachment"] = pins;
    }
    Ok(port)
}

fn append(c: &mut Circuit, a: &Value, plan: &mut Value, q: &Value) -> Res<()> {
    let [width, height]: [i32; 2] = parse(&plan["board"]["size"])?;
    let split = width * 2 / 5;
    let count = parse::<i32>(&q["analog"]["channels"])?;
    let wires = &q["composition"]["bind"];
    let rename = |s: &str| wires[s].as_str().unwrap_or(s).to_string();
    let rules = &mut plan["board"]["rules"];
    let win = &mut rules["window"];
    for rect in win
        .as_object_mut()
        .ok_or("E_ZONE MCU regions")?
        .values_mut()
    {
        for p in rect.as_array_mut().ok_or("E_ZONE rectangle")? {
            let x = parse::<i32>(&p[0])?;
            p[0] =
                json!(split + (i64::from(x) * i64::from(width - split) / i64::from(width)) as i32);
        }
    }
    let members = a["members"].as_array().ok_or("E_MIXED ADC members")?;
    let original = &a["schematic"];
    let terminals = parse::<Map<String, Vec<String>>>(&original["nets"])?;
    for m in members {
        let id = text(m, "id")?;
        let new = format!("A{id}");
        let mut item = m.clone();
        item["id"] = json!(new);
        for net in item["bind"]
            .as_object_mut()
            .ok_or("E_MODULE part pins")?
            .values_mut()
        {
            *net = json!(rename(net.as_str().ok_or("E_MODULE net")?));
        }
        require(
            item["mpn"] == original["bom"][id]
                && c.a
                    .bom
                    .insert(new.clone(), text(m, "mpn")?.into())
                    .is_none(),
            "BOM collision",
        )?;
        c.a.parts.push(item);
        win[&new] = if let Some(i) = id.strip_prefix('J').and_then(|s| s.parse::<i32>().ok()) {
            require((1..=count).contains(&i), "channel region")?;
            json!([
                [0, height * (i - 1) / count],
                [split / 3, height * i / count]
            ])
        } else {
            json!([[0, 0], [split, height]])
        };
    }
    let mut unique = Set::new();
    for (local, terms) in terminals {
        let net = rename(&local);
        let shared = matches!(local.as_str(), "SCLK" | "SDATA" | "GND" | "VIN")
            || local.starts_with("CS")
            || (q["composition"].get("spi_groups").is_some()
                && matches!(local.as_str(), "SCLK2" | "SDATA2"));
        require(
            unique.insert(net.clone()) && c.a.nets.contains_key(&net) == shared,
            "module net collision or open port",
        )?;
        let list = c.a.nets.entry(net).or_default();
        list.extend(terms.into_iter().map(|t| format!("A{t}")));
        list.sort();
        require(list.len() >= 2, "one-ended internal signal")?;
    }
    for pin in parse::<Vec<String>>(&original["nc"])? {
        c.a.nc.push(format!("A{pin}"))
    }
    c.a.nc.sort();
    for pin in ["VREF", "VIN", "VCC", "GND"] {
        require(c.a.nets.contains_key(pin), "missing distinct rail")?;
    }
    if let Some(graph) = q.get("composition")
        && graph["ir"].get("attachment_mux").is_none()
        && graph.get("rail_shunts").is_none()
    {
        connect_passives(c, &graph["ir"])?;
    }
    rules["width_um"]["VREF"] = json!(250);
    let paths = rules["power"]["paths"]
        .as_array_mut()
        .ok_or("E_MIXED supply paths")?;
    paths.push(json!({"net":"VREF","vias":1}));
    for path in paths {
        let name = text(path, "net")?;
        path["terminals"] = json!(c.a.nets.get(name).ok_or("E_MIXED missing rail")?);
    }
    plan["board"]["parts"] = json!(c.a.parts);
    for item in a["near"].as_array().ok_or("E_ZONE analog near")? {
        let (u, v, n): (String, String, i32) = parse(item)?;
        plan["placement"]["near"]
            .as_array_mut()
            .ok_or("E_ZONE near")?
            .push(json!([format!("A{u}"), format!("A{v}"), n]));
    }
    Ok(())
}
// Local connector pins are mapped by catalog ordinal, never by drawing position.
fn connect_passives(c: &mut Circuit, ir: &Value) -> Res<()> {
    let mut book = bind::book()?;
    for (id, part) in ir["bom"].as_object().ok_or("E_MODULE component list")? {
        let mpn = text(part, "mpn")?;
        let d = crate::catalog::query(mpn, None)?;
        require(part["sha256"] == d["sha256"], "module device digest")?;
        bind::adapt(&mut book, &d)?;
        let device = book.get(mpn)?;
        device.screen(150, 80, 250)?;
        let mut pins = Assignment::default();
        for pin in part["pins"].as_object().ok_or("E_MODULE pin map")?.values() {
            let net = text(pin, "net")?;
            require(
                c.a.nets.contains_key(net),
                "connector references unknown net",
            )?;
            pins.pin(parse(&pin["pad"])?, net)?;
        }
        c.a.add(&book, id, mpn, pins)?;
    }
    for net in parse::<Vec<String>>(&ir["test"])? {
        require(c.a.nets.contains_key(&net), "unknown test net")?;
    }
    Ok(())
}

fn converters(q: &Value, e: &Value, port: &mut Value) -> V {
    let analog = &q["analog"];
    let limits = q
        .get("common")
        .map(|_| -> Res<[f64; 2]> {
            Ok([
                number(&q["digital"], "max_rise_c")?,
                number(&q["digital"], "max_drop_fraction")?,
            ])
        })
        .transpose()?;
    let source = spi::frequency(e, port)?;
    let groups = spi::groups(q)?;
    let banks = port["buses"].as_array().map_or(&[][..], Vec::as_slice);
    let clocks = banks
        .iter()
        .map(|lane| spi::frequency(e, lane))
        .collect::<Res<Vec<_>>>()?;
    let drift = number(&e["hse"], "frequency_fraction")?;
    let receiver = spi::receiver(q, &clocks, drift)?;
    let mut search = vec![];
    let mut ret = None;
    let mut minimum = f64::INFINITY;
    let divisors = [2, 4, 8, 16, 32, 64, 128, 256];
    for divisor in divisors {
        let mut spec = analog.clone();
        let clock = source / f64::from(divisor);
        // Only one CS is active globally. Every bus must meet the same
        // wire rate and oscillator corners with its own integer divider.
        let common: Option<Vec<_>> = clocks
            .iter()
            .map(|freq| {
                divisors
                    .into_iter()
                    .find(|&k| *freq / f64::from(k) == clock)
            })
            .collect();
        let Some(ratios) = common else {
            search.push(
                json!({"divisor":divisor,"hz":clock,"error":"incompatible peripheral clocks"}),
            );
            continue;
        };
        spec["sclk_hz"] = json!(clock);
        let a = analog::module(&spec, limits, &groups)?;
        search.push(json!({"divisor":divisor,"hz":clock,"selection":a["selection"]}));
        if a["ok"] != true
            || receiver
                .as_ref()
                .is_some_and(|mpn| a["adc_mpn"] != mpn.as_str())
        {
            continue;
        }
        let mut timing = vec![];
        for hz in [clock * (1. - drift), clock * (1. + drift)] {
            spec["adc_choice"] = a["adc_mpn"].clone();
            spec["sclk_hz"] = json!(hz);
            if let Ok(v) = analog::module(&spec, limits, &groups)
                && v["ok"] == true
            {
                timing.push(v["electrical"]["spi"].clone());
            }
        }
        let ma = number(&a["electrical"], "adc_ma")?;
        if timing.len() == 2 && ma < minimum {
            minimum = ma;
            port["divider"] = json!(divisor);
            port["hz"] = json!(clock);
            port["sensitivity"] = json!(timing);
            if let Some(units) = port.get_mut("buses").and_then(Value::as_array_mut) {
                for (row, ratio) in units.iter_mut().zip(ratios) {
                    row["divider"] = json!(ratio);
                    row["hz"] = json!(clock);
                }
            }
            ret = Some(a);
        }
    }
    port["search"] = json!(search);
    port["oscillator_screen"] = json!(
        "PCLK2 assumed equal to HCLK. Rank by lower data-sheet test current, then higher clock. No host phase or startup guarantee."
    );
    ret.ok_or("E_CLOCK no feasible converter and divider".into())
}
fn compile(q: &Value, old: &Value, option: &Value, lib: &Value) -> Res<(Circuit, Value)> {
    let t = &old["design"]["trace"];
    if let Some(graph) = q.get("composition") {
        let expected = brief::modules::transfer::shunt::loads(&graph["ir"], &q["digital"])?;
        let matches = graph.get("rail_shunts").map_or_else(
            || expected.as_object().is_some_and(|m| m.is_empty()),
            |m| m.as_object().is_some_and(|rows| !rows.is_empty()) && binding::same(m, &expected),
        );
        require(matches, "rail shunt model or load changed")?;
    }
    let mut c = bind::bind(t, lib)?;
    match q["composition"].get("external_rail").map(Value::as_str) {
        Some(Some("independent")) => {
            let start = c.a.parts.len();
            c = supply::external_output(&c, old)?;
            let mut extra = Assembly {
                parts: c.a.parts.split_off(start),
                ..Default::default()
            };
            for p in &extra.parts {
                extra
                    .bom
                    .insert(text(p, "id")?.into(), text(p, "mpn")?.into());
            }
            let versions = revision::automatic_revisions(&extra, lib)?;
            c.a.parts.extend(revision::apply(&extra, lib, &versions)?);
        }
        Some(Some("shared")) | None => (),
        _ => return Err("E_MIXED unknown external rail".into()),
    }
    let mut plan = supply::plan(t, &c, &old["intent"])?;
    require(
        q["size_um"] == plan["board"]["size"],
        "shared board dimensions",
    )?;
    let digital = electrical::screen(&c, old)?;
    let mut port = assign(&mut c, old, option, q)?;
    if let Some(split) = c.interface.get("split") {
        port["external_output"] = split.clone();
    }
    let a = converters(q, &digital, &mut port)?;
    let mut revisions = a["package_revisions"].clone();
    if q["composition"].get("can").is_some() {
        let (details, chosen) = can::attach(
            q,
            &mut c,
            &digital,
            &mut plan,
            lib,
            &port,
            text(old, "mcu")?,
        )?;
        port["can"] = details;
        for (mpn, v) in chosen {
            revisions[mpn] = json!(v);
        }
    }
    if port.get("attachment").is_some() || q["composition"].get("rail_shunts").is_some() {
        attachment::attach(q, &mut c, &mut plan, &mut port, &mut revisions, lib)?;
    }
    append(&mut c, &a, &mut plan, q)?;
    if let Some(ir) = q["composition"].get("ir") {
        brief::modules::physical::install_mounts(&mut plan["board"], ir, parse(&q["layers"])?)?;
    }
    if let Some(policy) = q.get("surface_policy") {
        plan["board"]["rules"]["power"]["spread_max_um"] = policy["spread_max_um"].clone();
    }
    if let Some(m) = q.get("material") {
        if q["layers"] == 2 {
            plan["board"]["planes"] = json!({});
            plan["board"]["rules"]["probe_opening_um"] = json!(600);
            board::two_layer::apply(&mut plan, m)?;
        } else if m.get("line_gap_um").is_some() {
            assembly::heavy::install(&mut plan["board"], m)?;
        } else {
            assembly::stock::apply(&mut plan["board"], m)?;
        }
        if let Some(common) = q.get("common") {
            carrier::project::check_rules(common, q, &plan["board"])?;
        }
    }
    let mut result = json!({"ok":true,"status":"netlist","qualified":false,"production":false,"measured":false,
       "request":plan,"source":q,"port":port,"analog":a["electrical"],"adc":a["adc_mpn"],"pin_map":a["pin_map"],"electrical":digital,
       "schematic":{"bom":c.a.bom,"nets":c.a.nets,"nc":c.a.nc},"mux":t["mux"],"bypass":c.bypass,
       "parts":c.a.parts.len(),"nets":c.a.nets.len(),"holds":REVIEW_GAPS});
    if let Some(m) = q.get("material") {
        result["package_revisions"] = revisions;
        result["selection"] = a["selection"].clone();
        result["adc_mpn"] = a["adc_mpn"].clone();
        for key in ["laminate", "drill_design", "stock_provenance"] {
            result[key] = m[key].clone()
        }
    }
    if let Some(ir) = q["composition"].get("ir") {
        if ir["test"].as_array().is_some_and(|a| !a.is_empty()) {
            result["required_access"] = ir["test"].clone();
        }
        let pins = &q["composition"]["bind"];
        result["analog"]["spi"]["schedule"] = json!(
            (1..=parse::<usize>(&q["analog"]["channels"])?)
                .map(|i| &pins[format!("CS{i}")])
                .collect::<Vec<_>>()
        );
    }
    if let Some(bus) = result["port"].get("can").cloned() {
        result["electrical"]["can"] = bus;
    }
    result["spi_screen"] = spi::assess(&result, old, &q["analog"])?;
    Ok((c, result))
}

mod binding;
mod spi;
pub(in crate::hdi) use binding::verify;
pub(in crate::hdi) use spi::summarize_buses;
pub(in crate::hdi) mod power;
fn screen(d: &mut Value, c: &Circuit, old: &Value) -> Res<()> {
    let mut cases = vec![];
    let count = parse::<usize>(&d["source"]["analog"]["channels"])?;
    for corner in 0..2 {
        for channel in 1..=count {
            cases.push(power::condition(c, old, d, corner, channel)?)
        }
    }
    let book = assembly::Book::read("analog", "AnalogParts/1")?;
    let reference = &book.interfaces["reference"];
    let record = book.get(text(reference, "mpn")?)?;
    let host = &old["intent"];
    let e = &d["analog"];
    let limits = json!({"host_load_count":cases[0]["host_load_count"],
  "rail_v":host["rail_v"],"output_tolerance":host["output_tolerance"],"limits":d["electrical"]["ldo"]["limits"],
  "reference_input_v":record.limits["voltage_v"],"reference_dropout_v":reference["dropout_max_v"],
  "reference_v":e["reference_v"],"reference_rated_ma":record.limits["rated_ma"],
  "limit_v":e["dc"]["limit_v"],"conditional_v":e["dc"]["conditional_v"]});
    let mut limits = limits;
    power::link_limits(&d["port"], &mut limits);
    if count != 2 {
        limits["channels"] = json!(count);
    }
    d["mixed_cases"] = json!({"limits":limits,"cases":cases});
    Ok(())
}

fn controller(q: &Value) -> V {
    if q.get("composition").is_some() {
        crate::design::mcu_brief::hardware_module(&q["digital"])
    } else {
        crate::design::mcu_brief::module(&q["digital"])
    }
}

pub(in crate::hdi) fn run(q: &Value, mut previous: Option<&mut Previous<'_>>) -> V {
    let deadline = if let Some(common) = q.get("common") {
        Some(
            Instant::now()
                .checked_add(std::time::Duration::from_secs(parse(
                    &common["budget"]["time_s"],
                )?))
                .ok_or("E_PROJECT time limit")?,
        )
    } else {
        None
    };
    let old = controller(q)?;
    if old["ok"] != true {
        return Ok(json!({"ok":false,"status":"controller_selection","variants":[old]}));
    }
    let lib = library()?;
    let mut variants = vec![];
    let mut selected = None;
    for option in old["options"].as_array().ok_or("E_MUX SPI options")? {
        if deadline.is_some_and(|t| Instant::now() >= t) {
            break;
        }
        let (c, mut d) = match compile(q, &old, option, &lib) {
            Ok(v) => v,
            Err(e) => {
                variants.push(json!({"ok":false,"unit":option["unit"],"error":e}));
                continue;
            }
        };
        screen(&mut d, &c, &old)?;
        // Rebuild and screen the circuit first. Every placement and routing
        // input must match and only the first candidate can use the parent.
        let same = previous
            .take()
            .filter(|_| variants.is_empty() && deadline.is_some())
            .and_then(|p| p.candidate(&d["request"], &c.bypass, &lib));
        let result = match same {
            Some(v) => Ok(v),
            None => compose::layout(&d["request"], &c.bypass, &lib, deadline),
        };
        let solution = match result {
            Ok(v) => v,
            Err(err) => {
                variants.push(json!({"ok":false,"unit":option["unit"],"error":err}));
                continue;
            }
        };
        let mut row = json!({"unit":option["unit"],"ok":solution["ok"],"history":solution["history"],"open":solution["open"],"connected":solution["connected"]});
        let mut links = c.bypass.clone();
        if solution["board"].is_object() {
            let b = Board::compile(parse(&solution["board"])?, &lib)?;
            assembly::verify_ports(&b, &c.a)?;
            let runs: Vec<Run> = parse(&solution["routes"])?;
            let missing = b.verify(&runs)?;
            let ports = fabrication::terminals(&d["schematic"], &b)?;
            require(solution["open"] == json!(missing), "mixed opens")?;
            d["terminals"] = ports;
            d["key"] = json!(b.key);
            d["geometry_ok"] = json!(missing.is_empty());
            d["open"] = json!(missing);
            d["connected"] = solution["connected"].clone();
            if solution["ok"] == true {
                let analog: Vec<(String, String, i32, i32)> = parse(&solution["analog_limits"])?;
                require(
                    !analog.is_empty() && missing.is_empty(),
                    "mixed placement completeness",
                )?;
                links.extend(analog);
                d["bypass"] = json!(links);
                d["links"] = check_links(&b, &runs, &d["bypass"])?;
            }
            row["key"] = json!(b.key);
        }
        d["ok"] = json!(
            solution["ok"] == true
                && d["electrical"]["nominal_screen"] == true
                && d["spi_screen"]["ok"] == true
        );
        d["status"] = json!(if d["ok"] == true {
            "copper_ready"
        } else {
            "incomplete"
        });
        d["solution"] = solution;
        let success = d["ok"] == true;
        row["spi"] = d["spi_screen"]["status"].clone();
        row["ok"] = json!(success);
        variants.push(row);
        if success
            || selected
                .as_ref()
                .is_none_or(|old: &Value| old["connected"].as_u64() < d["connected"].as_u64())
        {
            selected = Some(d);
        }
        if success {
            break;
        }
    }
    if selected.is_none()
        && let Some(why) = variants.first().and_then(|v| v["error"].as_str())
        && why.starts_with("E_MODULE_")
        && variants.len() == old["options"].as_array().map_or(0, Vec::len)
        && variants.iter().all(|row| row["error"] == why)
    {
        return Err(why.into());
    }
    let mut d = selected.unwrap_or_else(|| json!({"ok":false,"status":"no_candidate"}));
    d["variants"] = json!(variants);
    Ok(d)
}
