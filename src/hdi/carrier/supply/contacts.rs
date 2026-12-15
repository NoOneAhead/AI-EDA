//! Generate current-limited switch legs from the control nets. The
//! candidate retains the original jumper polarity and reset capacitor.
use super::*;

fn component(c: &Circuit, net: &str, mpn: &str) -> Res<(String, String)> {
    let mut matching =
        c.a.nets
            .get(net)
            .ok_or("E_CONTACT net")?
            .iter()
            .filter_map(|p| {
                let (id, pin) = p.split_once('.')?;
                (c.a.bom.get(id)? == mpn).then(|| (id.to_owned(), pin.to_owned()))
            });
    let x = matching.next().ok_or("E_CONTACT missing device")?;
    require(matching.next().is_none(), "ambiguous contact")?;
    Ok(x)
}

pub(super) fn build(c: &Circuit, old: &Value, b: &Book) -> Res<Circuit> {
    let mut d = copy(c);
    let (_, mcu) = owners(c, old)?;
    let f = &b.interfaces["contacts"];
    let mut links = vec![];
    for (net, rail, other) in [("NRST", "GND", "VCC"), ("BOOT0", "VCC", "GND")] {
        let (sw, pin) = component(c, net, text(f, "mpn")?)?;
        let (id, bias_pin) = component(c, net, text(f, "previous")?)?;
        let reverse = |s: &str| match s {
            "1" => Ok("2"),
            "2" => Ok("1"),
            _ => Err("E_CONTACT pin"),
        };
        let common = format!("{sw}.{}", reverse(&pin)?);
        let end = format!("{id}.{}", reverse(&bias_pin)?);
        require(
            c.symbol_net(&common)? == rail
                && c.symbol_net(&end)? == other
                && c.symbol_net(&format!("{mcu}.{net}"))? == net,
            "incompatible switch circuit",
        )?;
        let nodes = if bias_pin == "1" {
            [net, other]
        } else {
            [other, net]
        };
        install(&mut d, b, &id, text(f, "bias")?, &nodes)?;
        let leg = format!("{net}_SW");
        let contact = format!("{sw}.{pin}");
        let series = (1..=128)
            .map(|n| format!("R{n}"))
            .find(|n| !d.a.bom.contains_key(n))
            .ok_or("E_CONTACT reference")?;
        let sp =
            d.a.parts
                .iter_mut()
                .find(|p| p["id"] == sw)
                .ok_or("E_CONTACT reference")?;
        require(
            sp["bind"][&pin] == net && !d.a.nets.contains_key(&leg),
            "switch branch",
        )?;
        sp["bind"][&pin] = json!(leg);
        d.a.nets
            .get_mut(net)
            .ok_or("E_CONTACT control")?
            .retain(|k| k != &contact);
        d.a.nets.insert(leg.clone(), vec![contact.clone()]);
        install(&mut d, b, &series, text(f, "series")?, &[&leg, net])?;
        d.moves.push(
            json!({"id":sw,"pin":contact,"from":net,"to":leg,"purpose":"contact current limit"}),
        );
        links.push(json!({"net":net,"switch":sw,"contact":contact,"common":common,"leg":leg,"series":series,"bias":id,"rail_pin":end}));
    }
    d.interface["contact_legs"] = json!(links);
    Ok(d)
}

pub(super) fn part(b: &Book, mpn: &str, dt: f64) -> Res<[f64; 2]> {
    let r = &b.get(mpn)?.parameters;
    let nominal = number(r, "r_ohm")?;
    let tol = number(r, "tolerance_pct")? / 100.;
    let change = number(r, "tcr_ppm_per_k")? * dt * 1e-6;
    let (x, y) = bounds::resistance(nominal, tol, change)?;
    Ok([x, y])
}

pub(super) fn screen(c: &Circuit, old: &Value, b: &Book) -> V {
    let f = &b.interfaces["contacts"];
    let request = &old["intent"];
    let [tmin, tmax]: [f64; 2] = parse(&request["ambient_c"])?;
    let dt = (tmin - 20.)
        .abs()
        .max((tmax + number(request, "max_rise_c")? - 20.).abs());
    let v = number(request, "rail_v")?;
    let err = number(request, "output_tolerance")?;
    let (lo, hi) = (v * (1. - err), v * (1. + err));
    let [pull_min, pull_max] = part(b, text(f, "bias")?, dt)?;
    let [rs_min, rs_max] = part(b, text(f, "series")?, dt)?;
    let [inner, _]: [f64; 2] = parse(&f["nrst_ohm"])?;
    let (threshold, high, offset) = if profile::separate(&b.interfaces["controller"]) {
        let [a, b]: [f64; 2] = parse(&f["nrst_low"])?;
        let [c, d]: [f64; 2] = parse(&f["nrst_high"])?;
        (a * lo + b, c * hi + d, 0.)
    } else {
        let [low, high]: [f64; 2] = parse(&f["nrst_v"])?;
        (low, high, 2.)
    };
    let [boot_a, boot_b]: [f64; 2] = parse(&f["boot_vih"])?;
    let [low_a, low_b]: [f64; 2] = parse(&f["boot_vil"])?;
    let [imin, imax]: [f64; 2] = parse(&f["rated_ma"])?;
    let [vmin, vmax]: [f64; 2] = parse(&f["rated_v"])?;
    let [amin, amax]: [f64; 2] = parse(&f["rated_ambient_c"])?;
    let leak = number(f, "boot_leak_ua")? * 1e-6;
    let leg = rs_max + number(f, "r_initial_max_ohm")?;
    // One ohm series screen for the trace and 50 mV reference error.
    // These are verification thresholds, not extracted copper properties.
    let path = leg + 1.;
    let ref_error = 0.05;
    let vmax_path = hi + ref_error;
    let min_ma = 1000. * ((lo - ref_error) / (pull_max + path) - leak);
    let r_eq = 1. / (1. / pull_min + 1. / inner);
    let boot_ma = 1000. * (vmax_path / (pull_min + rs_min) + leak);
    let nrst_ma = 1000. * (vmax_path / (r_eq + rs_min) + leak);
    let max_ma = 1000. * vmax_path / rs_min;
    let low_v = ref_error + hi * path / (path + r_eq) + leak * path;
    // Translating both ends of the divider by -ref_error translates its
    // result by the same amount. The historic formula only shifted VCC.
    let boot_min = lo - ref_error - lo * path / (path + pull_min) - leak * path;
    let prior = lo - ref_error - (lo - ref_error) * path / (path + pull_min) - leak * path;
    let require_boot = boot_a * (hi - offset) + boot_b;
    let max_boot_low = low_a * (lo - offset) + low_b;
    let divided = c.interface["boot_divider"].is_object();
    let ok = lo >= vmin
        && hi <= vmax
        && amin <= tmin
        && tmax <= amax
        && min_ma >= imin
        && nrst_ma <= imax
        && (divided || boot_ma <= imax)
        && max_ma <= imax
        && low_v < threshold
        && lo - ref_error - leak * pull_max > high
        && (divided || (boot_min > require_boot && ref_error + leak * pull_max < max_boot_low));
    let legs = &c.interface["contact_legs"];
    require(
        legs.as_array().is_some_and(|rows| rows.len() == 2),
        "missing contact legs",
    )?;
    let mut result = json!({"legs":legs,"conditions":f,"resistive_screen":ok,"qualified":false,
 "bias_range_ohm":[pull_min,pull_max],"series_range_ohm":[rs_min,rs_max],"min_closed_ma":min_ma,
 "reset_closed_max_ma":nrst_ma,"boot_closed_max_ma":boot_ma,"initial_ma":max_ma,
 "series_peak_mw":max_ma*vmax_path,"nominal_cap_energy_uj":0.05*vmax_path*vmax_path,
 "reset_low_v":low_v,"reset_high_v":lo-ref_error-leak*pull_max,"boot_high_v":boot_min,
 "boot_threshold_high_v":require_boot,"boot_low_v":ref_error+leak*pull_max,"boot_threshold_low_v":max_boot_low,
 "reference_allowance_mv":50,"signal_allowance_ohm":1,"extra_assumed_leak_ua":1,
 "capacity_ma":(2.*vmax_path/pull_min+vmax_path/inner+2.*leak)*1000.,
 "scope":"Static DC, both switches held; 100 nF nominal reset capacitor starts at most at the upper rail plus the reference allowance. Series resistance limits ideal RC discharge. No initial current limit established for switch-side parasitic capacitance, external drivers or faults. Confirm actual contact temperature, bounce, reset pulse length and strap setup. SWD must not drive high. Internal pull model at VSS and assumed NRST leakage require independent confirmation."});
    result["boot_reference"] = json!({"model":"translated_ends","previous_high_v":prior,
        "correction_mv":(boot_min-prior)*1e3,"idle_min_v":-ref_error-leak*pull_max,
        "input_floor_verified":false,
        "scope":"Common reference translation of both ends. Open strap leakage and ground offset can produce negative local voltage. A low logic level alone cannot establish the input range."});
    if divided {
        divider::evaluate(c, b, dt, [lo, hi], result)
    } else {
        Ok(result)
    }
}

// Additional static stress; keep the original cases intact for replay.
// Treat both contacts closed and assign power to the real series parts.
pub(super) fn held(c: &Circuit, old: &Value, a: &Value, mut q: Value) -> V {
    let limit = &a["contacts"];
    let v = number(&old["intent"], "rail_v")? * (1. + number(&old["intent"], "output_tolerance")?);
    let v = v + number(limit, "reference_allowance_mv")? * 1e-3;
    let [bias, _]: [f64; 2] = parse(&limit["bias_range_ohm"])?;
    let [inner, _]: [f64; 2] = parse(&limit["conditions"]["nrst_ohm"])?;
    let [_, series]: [f64; 2] = parse(&limit["series_range_ohm"])?;
    let (_, mcu) = owners(c, old)?;
    let reg = text(a, "regulator_id")?;
    let supply = if a["supply_groups"].is_object() {
        "VDD_2"
    } else {
        "VDD_3"
    };
    let pins = [format!("{reg}.5"), format!("{reg}.2")];
    let vout = number(&q["conditions"]["loads"][2], "voltage_v")?;
    let vin = number(&q["conditions"]["loads"][0], "voltage_v")?;
    let mut extra = 0.;
    let divided = &limit["boot_divider"];
    let mut removed = 0.;
    for (j, x) in limit["legs"]
        .as_array()
        .ok_or("E_CONTACT legs")?
        .iter()
        .enumerate()
    {
        if j == 1 && divided.is_object() {
            removed = number(divided, "idle_ma")? * 1e-3;
            extra += divider::hold(divided, x, &mut q["conditions"])?;
            continue;
        }
        let id = text(x, "series")?;
        let j0 = text(x, "common")?;
        let j1 = text(x, "rail_pin")?;
        let (hi, lo) = if j == 0 { (j1, j0) } else { (j0, j1) };
        require(
            c.symbol_net(hi)? == "VCC" && c.symbol_net(lo)? == "GND",
            "button rails",
        )?;
        let mut items = vec![(hi.to_owned(), v / bias + 1e-6)];
        if j == 0 {
            items.push((c.ordinal(&format!("{mcu}.{supply}"))?.to_owned(), v / inner));
        }
        let amps = items.iter().map(|(_, amps)| amps).sum::<f64>();
        let mut reserve = amps.powi(2) * series;
        q["conditions"]["watts"][format!("{id}.1")] = json!(reserve);
        for (feed, amps) in items {
            q["conditions"]["loads"]
                .as_array_mut()
                .ok_or("E_CONTACT loads")?
                .push(json!({"source":pins,"sink":[feed,lo],"amps":amps,"voltage_v":vout}));
            extra += amps;
            let point = if feed == j0 { j1 } else { &feed };
            let old = q["conditions"]["watts"][point].as_f64().unwrap_or(0.);
            let local = v * amps - reserve;
            require(local > 0., "button heat")?;
            q["conditions"]["watts"][point] = json!(old + local);
            reserve = 0.;
        }
    }
    require(
        ((extra + removed) * 1000. - number(limit, "capacity_ma")?).abs() < 1e-8,
        "closure current",
    )?;
    let d = (vin - vout) * extra;
    for pin in [format!("{reg}.1"), format!("{reg}.2"), format!("{reg}.5")] {
        q["conditions"]["watts"][&pin] = json!(number(&q["conditions"]["watts"], &pin)? + d / 3.);
    }
    q["conditions"]["loads"][0]["amps"] =
        json!(number(&q["conditions"]["loads"][0], "amps")? + extra);
    for k in ["load_ma", "local_ma"] {
        q[k] = json!(number(&q, k)? + extra * 1000.);
    }
    for k in ["local_w", "regulator_w"] {
        q[k] = json!(number(&q, k)? + d);
    }
    q["id"] = json!("held_pressure");
    let name = if supply == "VDD_3" { "VDD3" } else { supply };
    q["conditions"]["basis"] = json!(format!(
        "Declared hot pressure plus both closed buttons; conservative continuous bias currents, internal pull assigned to {name}. Series heat estimated at prudent current, residual high-rail source power placed on resistor and chip. Does not imply MCU operation while NRST is held."
    ));
    if divided.is_object() {
        q["conditions"]["basis"] = json!(
            "Both buttons held. The switched BOOT0 divider replaces its idle current. NRST internal pull modeled at VDD_2. BOOT0 heat uses independent resistor extremes. No live operation or transient implied."
        );
    }
    Ok(q)
}
