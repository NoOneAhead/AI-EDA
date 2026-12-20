//! Static screening only. A valid switch event, clock start and active
//! microcontroller load are not inferred from the steady state.
use super::*;

fn owner(pad: &str) -> Res<&str> {
    pad.split_once('.')
        .map(|p| p.0)
        .ok_or_else(|| "E_CARRIER owner".into())
}
fn ic(c: &Circuit) -> Res<&str> {
    let reg = c.a.nets["VCC"]
        .iter()
        .find(|pin| c.roles[*pin].starts_with("source"))
        .ok_or("E_CARRIER regulator")?;
    owner(reg)
}
fn range(r: &Value) -> Res<(f64, f64)> {
    let v = number(r, "rail_v")?;
    let tol = number(r, "output_tolerance")?;
    Ok((v * (1. - tol), v * (1. + tol)))
}
fn drift(r: &Value) -> Res<f64> {
    let [lo, hi]: [f64; 2] = parse(&r["ambient_c"])?;
    Ok((lo - 20.)
        .abs()
        .max((hi + number(r, "max_rise_c")? - 20.).abs())
        * 100e-6)
}

pub(super) fn screen(c: &Circuit, old: &Value) -> V {
    let r = &old["intent"];
    let m = &c.interface["mcu"];
    let (_, vmax) = range(r)?;
    let get = |k: &str| &c.interface["ratings"][k];
    let oscillator = |p: &str| -> Res<(&Value, &Value)> {
        let mut cap = None;
        let mut crystal = None;
        for t in &c.a.nets[p] {
            let d = get(owner(t)?);
            if d["parameters"]["frequency_hz"].is_number() {
                crystal = Some(d);
            }
            if d["parameters"]["c_f"].is_number() {
                cap = Some(d);
            }
        }
        Ok((
            cap.ok_or("E_CARRIER HSE capacitor")?,
            crystal.ok_or("E_CARRIER crystal")?,
        ))
    };
    let (cin, y) = oscillator("OSCIN")?;
    let (cout, other) = oscillator("OSCOUT")?;
    require(y == other && cin == cout, "symmetric HSE")?;
    let cap = &cin["parameters"];
    let a = &y["parameters"];
    let lim = &y["limits"];
    let f = number(a, "frequency_hz")?;
    require(
        f == number(r, "clock_hz")? && f == 8e6 && r["bus_hz"] == 400000,
        "unavailable oscillator or clock tree",
    )?;
    let tolerance = (number(a, "tolerance_ppm")?
        + number(a, "stability_ppm")?
        + number(a, "aging_first_year_ppm")?)
        * 1e-6;
    let c_pf = number(cap, "c_f")? * 1e12;
    let [lo, hi]: [f64; 2] = parse(&r["ambient_c"])?;
    let hi = hi + number(r, "max_rise_c")?;
    let dt = (hi - 25.).abs().max((lo - 25.).abs());
    let drift_cap = dt * number(cap, "tcr_ppm_per_k")? * 1e-6;
    let tol = number(cap, "tolerance_pct")? / 100.;
    let cmin = c_pf * (1. - tol) * (1. - drift_cap);
    let cmax = c_pf * (1. + tol) * (1. + drift_cap);
    let stray = number(m, "cl_stray_est_pf")?;
    let cl = c_pf / 2. + stray;
    let gm = |freq: f64, load: f64| -> Res<f64> {
        let gc = 4.
            * number(lim, "esr_max_ohm")?
            * (std::f64::consts::TAU * freq * 1e-12 * (load + number(lim, "c0_max_pf")?)).powi(2);
        Ok(1e-3 * number(m, "gm_min_ma_v")? / gc)
    };
    let corner = gm(f * (1. + tolerance), stray + cmax / 2.)?;
    let [low, high]: [f64; 2] = parse(&lim["ta_c"])?;
    let [min_c, max_c]: [f64; 2] = parse(&m["hse_c_pf"])?;
    let xtal = lo >= low
        && hi <= high
        && cmin >= min_c
        && cmax <= max_c
        && (number(a, "load_pf")? - cl).abs() < 1e-6
        && corner >= 5.;
    let pull = &old["pull"];
    let resistance = number(pull, "ohm")?;
    let tol = number(pull, "tolerance")?;
    let rise_r = resistance * (1. + tol) * (1. + drift(r)?);
    let sink_r = resistance * (1. - tol) * (1. - drift(r)?);
    let tr = (7f64 / 3.).ln() * number(r, "bus_pf")? * rise_r * 1e-3;
    let sink = (vmax - 0.4) / sink_r;
    let rate = f * 5. / 2. / (25. * 2.);
    let pull_ok = tr <= number(pull, "rise_limit_ns")? && sink <= 0.003;
    let ldo = get(ic(c)?);
    let static_ok = xtal && pull_ok && rate == number(r, "bus_hz")?;
    Ok(
        json!({"nominal_screen":static_ok,"status":"conditional","hse":{"ok":xtal,"mpn":y["mpn"],
        "hz":f,"board_c":[lo,hi],"ta_c":lim["ta_c"],"cap_pf":[cmin,cmax],"guidance_pf":[min_c,max_c],
        "stray_assumed_pf":stray,"load_nominal_pf":cl,"load_pf":[stray+cmin/2.,stray+cmax/2.],
        "gm_ratio_nominal":gm(f,cl)?,"gm_ratio_corner":corner,"gain_screen":5.0,
        "drive_limit_uw":lim["drive_max_uw"],"actual_drive_uw":null,"frequency_fraction":tolerance},
        "i2c":{"ok":pull_ok,"pull_ohm":resistance,"r_bounds_ohm":[sink_r,rise_r],
        "load_pf":r["bus_pf"],"rise_ns":tr,"rise_limit_ns":pull["rise_limit_ns"],"sink_a_at_0v4":sink,
        "hclk_hz":f*5.,"pclk1_hz":f*5./2.,"duty":[16,9],"ccr":2,"hz":rate,
        "first_year_sensitivity_hz":[rate*(1.-tolerance),rate*(1.+tolerance)],
        "frequency_upper_exceeds_nominal":rate*(1.+tolerance)>number(r,"bus_hz")?,
        "scope":"Nominal clock tree only. Total bus capacitance includes board and loads. No guaranteed timing, endpoint low voltage or crystal pulling."},
        "ldo":ldo,"mcu":m,
        "limits":["VCC accuracy is conditional at rated test point, line/load, stability and effective capacitor ESR unknown",
        "Core load assumption at 40 MHz is not a guaranteed current. HSE drive, parasitics and startup unmeasured",
        "B3U current at 10k below published 1 mA resistive range. NRST discharge and contact life unresolved",
        "Indicator brightness at actual LED current, hot assembly, fixture and production margins unverified"]}),
    )
}

pub(super) fn condition(c: &Circuit, old: &Value, index: usize, tight: bool, core_ma: f64) -> V {
    let r = &old["intent"];
    let x = &old["power"]["endpoints"][index]["request"];
    let controller = text(&old["design"]["trace"]["mux"], "controller")?;
    let reg = ic(c)?;
    let inp = &x["rails"][0];
    let rail = &x["rails"][1];
    let supply = number(inp, "volts")?;
    let vmin = number(rail, "volts")?;
    let v = number(r, "rail_v")?;
    let limits = &c.interface["ratings"][reg]["limits"];
    let vmax = v * (1. + number(limits, "output_tolerance")?);
    let (_, upper) = range(r)?;
    let mapping =
        |row: &Value, key: &str| -> Res<String> { Ok(c.ordinal(text(row, key)?)?.to_string()) };
    let mut loads = vec![];
    let mut watts = Map::new();
    let mut bias = Map::new();
    let mut total = 0.;
    let n = number(r, "core_ma")?;
    let dt = drift(r)?;
    let values = rail["loads"].as_array().ok_or("E_CARRIER loads")?;
    for a in values {
        let p = mapping(a, "pin")?;
        let id = owner(&p)?;
        let mut amps = number(a, "amps")?;
        if id == controller {
            amps *= core_ma / n;
            watts.insert(p.clone(), amps * vmax);
        } else if x["watts"].get(id).is_some() {
            if tight {
                require(
                    c.a.bom[id].starts_with("CRCW0805"),
                    "resistor tolerance evidence",
                )?;
                amps *= upper / vmax / (1. - dt);
            }
            watts.insert(p.clone(), amps * if tight { upper } else { vmax });
        }
        total += amps;
        require(c.symbol_net(text(a, "pin")?)? == "VCC", "load rail")?;
        loads.push(
            json!({"source":[mapping(rail,"source")?,mapping(rail,"return")?],
            "sink":[p,mapping(a,"return")?],"amps":amps,"voltage_v":vmin}),
        );
    }
    // Extra module loads draw from the same regulator as the MCU.
    // Account for both the additional VIN current and regulator loss.
    if let Some(extra) = c.interface.get("module_loads") {
        for item in extra.as_array().ok_or("E_CARRIER module loads")? {
            let amps = number(item, "amps")?;
            if let Some(elements) = item["network"].as_array() {
                for part in elements {
                    let ends: [String; 2] = parse(&part["pads"])?;
                    let heat = number(part, "max_power_w")? / 2.;
                    for pad in ends {
                        require(
                            heat > 0. && watts.insert(pad, heat).is_none(),
                            "duplicate network heat terminal",
                        )?;
                    }
                }
                for node in item["junctions"]
                    .as_object()
                    .ok_or("E_CARRIER network junctions")?
                    .values()
                {
                    for (pin, current) in node.as_object().ok_or("E_CARRIER network pads")? {
                        let value = parse::<f64>(current)?;
                        if value != 0. {
                            require(
                                bias.insert(pin.clone(), value).is_none(),
                                "duplicate junction current",
                            )?;
                        }
                    }
                }
                let mut delivered = 0.;
                for port in item["loads"].as_array().ok_or("E_CARRIER network loads")? {
                    let current = number(port, "amps")?;
                    let sink: [String; 2] = parse(&port["sink"])?;
                    require(
                        current > 0.
                            && c.a.nets["VCC"].contains(&sink[0])
                            && c.a.nets["GND"].contains(&sink[1]),
                        "network feed and return pads",
                    )?;
                    delivered += current;
                    loads.push(
                        json!({"source":[mapping(rail,"source")?,mapping(rail,"return")?],
                                      "sink":sink,"amps":current,"voltage_v":vmin}),
                    );
                }
                require(
                    delivered > 0. && (delivered - amps).abs() < 1e-11,
                    "rail network demand",
                )?;
                total += delivered;
                continue;
            }
            let sink: [String; 2] = parse(&item["sink"])?;
            require(
                amps > 0.
                    && c.a.nets["VCC"].contains(&sink[0])
                    && c.a.nets["GND"].contains(&sink[1]),
                "module load terminals",
            )?;
            total += amps;
            if let Some(parts) = item["series"].as_array() {
                // Deliver the full branch current to every intermediate
                // conductor as balanced signed injections. Each element
                // receives its own worst-case power split across both lands.
                for (j, part) in parts.iter().enumerate() {
                    let [a, z]: [String; 2] = parse(&part["pads"])?;
                    let power = number(part, "max_power_w")? / 2.;
                    require(
                        power > 0.
                            && watts.insert(a.clone(), power).is_none()
                            && watts.insert(z.clone(), power).is_none(),
                        "duplicate series heat terminals",
                    )?;
                    if j > 0 {
                        bias.insert(a, -amps);
                    }
                    if j + 1 < parts.len() {
                        bias.insert(z, amps);
                    }
                }
            } else {
                // Same connected-lead sensitivity as the interface and SAR
                // modules. Keep all die power on the board, excluding NC pads.
                let component = owner(&sink[0])?;
                let leads =
                    c.a.parts
                        .iter()
                        .find(|p| p["id"] == component)
                        .and_then(|p| p["bind"].as_object())
                        .ok_or("E_CARRIER module contacts")?;
                require(!leads.is_empty(), "module heat distribution")?;
                for lead in leads.keys() {
                    *watts.entry(format!("{component}.{lead}")).or_default() +=
                        upper * amps / leads.len() as f64;
                }
            }
            loads.push(
                json!({"source":[mapping(rail,"source")?,mapping(rail,"return")?],
                "sink":sink,"voltage_v":vmin,"amps":amps}),
            );
        }
    }
    let iq = if tight {
        number(limits, "idle_ground_max_ua")? * 1e-6
    } else {
        number(&inp["loads"][0], "amps")? - number(&old["power"], "load_a")?
    };
    let reg_heat = (supply - vmin) * total + iq * supply;
    for pin in [
        mapping(&inp["loads"][0], "pin")?,
        mapping(rail, "return")?,
        mapping(rail, "source")?,
    ] {
        watts.insert(pin, reg_heat / 3.);
    }
    loads.insert(0,json!({"source":[mapping(inp,"source")?,mapping(inp,"return")?],
        "sink":[mapping(&inp["loads"][0],"pin")?,mapping(&inp["loads"][0],"return")?],"amps":total+iq,"voltage_v":supply}));
    let mut result = json!({"basis":format!("{} core {core_ma}mA, VIN {supply}V, split IC heat on supply contacts. DC low VCC and high power envelopes, not one energy-balanced operating point",
        if tight{"100 ppm/K pulls and indicator, idle IQ upper sensitivity"}else{"original declared corner"}),
        "loads":loads,"ambient_c":x["ambient_c"],"h_w_m2k":x["h_w_m2k"],"watts":watts,
        "max_rise_c":r["max_rise_c"],"max_drop_fraction":r["max_drop_fraction"],
        "heat_model":"slices","pitch_um":500,"plane_refinement":4});
    if !bias.is_empty() {
        result["bias_injections_a"] = json!(bias);
    }
    Ok(result)
}

pub(super) fn evaluate(c: &Circuit, r: &Value, conditions: Value, solved: Value) -> V {
    check_rail(
        r,
        &c.interface["ratings"][ic(c)?]["limits"],
        conditions,
        solved,
    )
}

pub(in crate::hdi) fn check_rail(r: &Value, lim: &Value, conditions: Value, solved: Value) -> V {
    let (minimum, maximum) = range(r)?;
    let [lo, hi]: [f64; 2] = parse(&lim["input_v"])?;
    let maximum_source = number(r, "rail_v")? * (1. + number(lim, "output_tolerance")?);
    let mut valid = solved["ok"] == true;
    let mut margin = f64::INFINITY;
    let mut headroom = f64::INFINITY;
    let mut total = 0.;
    let loads = conditions["loads"].as_array().ok_or("E_CARRIER loads")?;
    require(
        loads.len() >= 2
            && minimum > 0.
            && maximum >= minimum
            && hi > lo
            && number(lim, "rated_ma")? > 0.
            && number(lim, "dropout_max_v")? >= 0.
            && (0.0..1.0).contains(&number(lim, "output_tolerance")?),
        "invalid rail limits",
    )?;
    let mut input_returns = Set::new();
    let mut output_returns = Set::new();
    for (i, d) in loads.iter().enumerate() {
        let row = &solved["terminals"][i];
        require(
            row["source"] == d["source"] && row["sink"] == d["sink"],
            "port mismatch",
        )?;
        let v = number(row, "actual_v")?;
        if d["source"] == loads[0]["source"] {
            let pair: [String; 2] = parse(&d["sink"])?;
            require(
                input_returns.insert(pair[1].clone()) && d["voltage_v"] == loads[0]["voltage_v"],
                "duplicate regulator input or inconsistent VIN",
            )?;
            headroom = headroom.min(v - maximum_source - number(lim, "dropout_max_v")?);
            valid &= (lo..=hi).contains(&v) && headroom >= 0.;
        } else {
            let pair: [String; 2] = parse(&d["source"])?;
            output_returns.insert(pair[1].clone());
            total += number(d, "amps")?;
            let high = maximum_source + v - number(d, "voltage_v")?;
            margin = margin.min(v - minimum).min(maximum - high);
        }
    }
    // Identical regulators with separate output nets. Comparing the sum
    // to one device rating deliberately keeps a conservative upper bound.
    require(
        !output_returns.is_empty() && (input_returns.len() == 1 || input_returns == output_returns),
        "unpaired regulator domains",
    )?;
    valid &= margin >= 0. && total * 1000. <= number(lim, "rated_ma")?;
    Ok(
        json!({"ok":valid,"load_a":total,"dropout_margin_v":headroom,"rail_margin_v":margin,
        "scope":"High VCC translated with fixed currents and same copper temperature. Loaded regulation, dropout curve, thermal qualification and mesh convergence unknown",
        "conditions":conditions,"result":solved}),
    )
}
