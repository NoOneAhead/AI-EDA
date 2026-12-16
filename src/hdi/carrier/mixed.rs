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

fn assign(c: &mut Circuit, old: &Value, option: &Value) -> V {
    let chip = text(&old["design"]["trace"]["mux"], "controller")?;
    let pins: [String; 4] = parse(&option["pins"])?;
    let gpio = parse::<Vec<Value>>(&old["gpio"])?;
    let gp: Set<String> = gpio
        .iter()
        .map(|p| text(p, "unit").map(str::to_string))
        .collect::<Res<_>>()?;
    let spare = c.a.nc.iter().map(String::as_str).collect::<Set<_>>();
    let mut used = Set::new();
    for pin in [&pins[0], &pins[2], &pins[3]] {
        require(
            used.insert(pin.clone()) && spare.contains(c.ordinal(&format!("{chip}.{pin}"))?),
            "SPI pad is allocated",
        )?;
    }
    require(gp.contains(&pins[3]), "select pin not GPIO")?;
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
    let extra = gp
        .iter()
        .filter(|n| !reserved.contains(*n))
        .filter_map(|n| {
            let pad = c.ordinal(&format!("{chip}.{n}")).ok()?;
            let k = pad.split_once('.')?.1.parse::<usize>().ok()?;
            spare
                .contains(pad)
                .then_some((k.abs_diff(first), std::cmp::Reverse(k), n))
        })
        .min()
        .ok_or("E_MUX need a second independent GPIO select")?
        .2
        .clone();
    let mut roles = json!({});
    for (name, role, pin) in [
        ("SCLK", "output", &pins[0]),
        ("SDATA", "input", &pins[2]),
        ("CS1", "output", &pins[3]),
        ("CS2", "output", &extra),
    ] {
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
            site[1] == *pin && site[2] == "unused",
            "SPI pin already occupied",
        )?;
        site[2] = json!(role);
        m["bind"][pad] = json!(name);
        roles[name] = json!({"pin":pin,"terminal":terminal,"role":role});
        c.a.nc.retain(|id| id != &terminal);
        c.roles.insert(terminal.clone(), role.to_string());
        require(
            c.a.nets.insert(name.into(), vec![terminal]).is_none(),
            "SPI net conflict",
        )?;
    }
    Ok(
        json!({"unit":option["unit"],"config":option["config"],"roles":roles,"mosi":"unused","chip_select":"separate GPIO outputs"}),
    )
}

fn append(c: &mut Circuit, a: &Value, plan: &mut Value) -> Res<()> {
    let [width, height]: [i32; 2] = parse(&plan["board"]["size"])?;
    let split = width * 2 / 5;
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
    let removed = |id: &str| matches!(id, "JPWR" | "JSPI");
    let mut stripped = 0;
    for m in members {
        let id = text(m, "id")?;
        if removed(id) {
            stripped += 1;
            continue;
        }
        let new = format!("A{id}");
        let mut item = m.clone();
        item["id"] = json!(new);
        require(
            item["mpn"] == original["bom"][id]
                && c.a
                    .bom
                    .insert(new.clone(), text(m, "mpn")?.into())
                    .is_none(),
            "BOM collision",
        )?;
        c.a.parts.push(item);
        win[&new] = match id {
            "J1" => json!([[0, 0], [split / 3, height / 2]]),
            "J2" => json!([[0, height / 2], [split / 3, height]]),
            _ => json!([[0, 0], [split, height]]),
        };
    }
    require(stripped == 2, "ADC internalization ports")?;
    for (net, terms) in terminals {
        if !matches!(
            net.as_str(),
            "SCLK" | "SDATA" | "CS1" | "CS2" | "GND" | "VIN"
        ) {
            require(!c.a.nets.contains_key(&net), "module net collision")?;
        }
        let list = c.a.nets.entry(net).or_default();
        for t in terms {
            if !removed(t.split_once('.').ok_or("E_ADC pin")?.0) {
                list.push(format!("A{t}"));
            }
        }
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
    rules["width_um"]["VREF"] = json!(250);
    rules["power"]["paths"] = json!(
        ["VIN", "GND", "VCC", "VREF"].map(|k| json!({"net":k,"terminals":c.a.nets[k],"vias":1}))
    );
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
fn converters(analog: &Value, e: &Value, port: &mut Value) -> V {
    let source = match port["unit"].as_str() {
        Some("SPI1") => number(&e["i2c"], "hclk_hz")?,
        Some("SPI2") => number(&e["i2c"], "pclk1_hz")?,
        _ => return Err("E_MUX unmodeled source clock".into()),
    };
    let drift = number(&e["hse"], "frequency_fraction")?;
    let mut search = vec![];
    let mut ret = None;
    let mut minimum = f64::INFINITY;
    for divisor in [2, 4, 8, 16, 32, 64, 128, 256] {
        let mut spec = analog.clone();
        let clock = source / f64::from(divisor);
        spec["sclk_hz"] = json!(clock);
        let a = analog::module(&spec)?;
        search.push(json!({"divisor":divisor,"hz":clock,"selection":a["selection"]}));
        if a["ok"] != true {
            continue;
        }
        let mut timing = vec![];
        for hz in [clock * (1. - drift), clock * (1. + drift)] {
            spec["adc_choice"] = a["adc_mpn"].clone();
            spec["sclk_hz"] = json!(hz);
            if let Ok(v) = analog::module(&spec)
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
    let mut c = bind::bind(t, lib)?;
    let mut plan = physical::plan(t, &c, &old["intent"])?;
    require(
        q["size_um"] == plan["board"]["size"],
        "shared board dimensions",
    )?;
    let digital = electrical::screen(&c, old)?;
    let mut port = assign(&mut c, old, option)?;
    let a = converters(&q["analog"], &digital, &mut port)?;
    append(&mut c, &a, &mut plan)?;
    let mut result = json!({"ok":true,"status":"netlist","qualified":false,"production":false,"measured":false,
       "request":plan,"source":q,"port":port,"analog":a["electrical"],"adc":a["adc_mpn"],"pin_map":a["pin_map"],"electrical":digital,
       "schematic":{"bom":c.a.bom,"nets":c.a.nets,"nc":c.a.nc},"mux":t["mux"],"bypass":c.bypass,
       "parts":c.a.parts.len(),"nets":c.a.nets.len(),"holds":REVIEW_GAPS});
    result["spi_screen"] = spi::assess(&result, old, &q["analog"])?;
    Ok((c, result))
}

mod binding;
mod spi;
pub(in crate::hdi) use binding::verify;
pub(in crate::hdi) mod power;
fn screen(d: &mut Value, c: &Circuit, old: &Value) -> Res<()> {
    let mut cases = vec![];
    for corner in 0..2 {
        for channel in 1..=2 {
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
    d["mixed_cases"] = json!({"limits":limits,"cases":cases});
    Ok(())
}

pub(in crate::hdi) fn run(q: &Value) -> V {
    let old = crate::design::mcu_brief::module(&q["digital"])?;
    if old["ok"] != true {
        return Ok(old);
    }
    let lib = library()?;
    let mut variants = vec![];
    let mut selected = None;
    for option in old["options"].as_array().ok_or("E_MUX SPI options")? {
        let (c, mut d) = match compile(q, &old, option, &lib) {
            Ok(v) => v,
            Err(e) => {
                variants.push(json!({"ok":false,"unit":option["unit"],"error":e}));
                continue;
            }
        };
        screen(&mut d, &c, &old)?;
        let result = compose::layout(&d["request"], &c.bypass, &lib, true);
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
    let mut d = selected.unwrap_or_else(|| json!({"ok":false,"status":"no_candidate"}));
    d["variants"] = json!(variants);
    Ok(d)
}
