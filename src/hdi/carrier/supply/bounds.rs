//! Continuous static interval checks separate from sampled DC/thermal runs.
use super::*;

fn capacity(c: &Circuit, cfg: &Value, spec: &Value, reg: &str, mcu: &str) -> V {
    let table = &cfg["rail_uf"];
    let limits = &cfg["ceramic"];
    let lower = (1. - number(limits, "tolerance")?) * (1. - number(limits, "temp_fraction")?);
    let upper = (1. + number(limits, "tolerance")?) * (1. + number(limits, "temp_fraction")?);
    let mut caps = Map::new();
    let mut hints = vec![];
    for (pad, lead, _, _) in &c.bypass {
        let id = pad.split_once('.').ok_or("E_SUPPLY capacitor")?.0;
        let m = c.a.bom.get(id).ok_or("E_SUPPLY capacitor owner")?;
        let uf = number(table, m)?;
        let net = c.symbol_net(pad)?;
        require(
            c.symbol_net(lead)? == net
                && matches!(net, "VIN" | "VCC" | "VEXT")
                && c.symbol_net(&format!("{id}.2"))? == "GND"
                && uf > 0.
                && caps.insert(id, (net, uf)).is_none(),
            "bypass on rail",
        )?;
        hints.push(json!({"id":id,"pad":pad,"supply":lead,"nominal_uf":uf,"mpn":m}));
    }
    for rail in ["VIN", "VCC"] {
        for t in c.a.nets.get(rail).ok_or("E_SUPPLY rail")? {
            let id = t.split_once('.').ok_or("E_SUPPLY terminal")?.0;
            if c.a.bom[id].starts_with('C') && !c.a.bom[id].starts_with("CRCW") {
                require(caps.contains_key(id), "unidentified rail capacitor")?;
            }
        }
    }
    let at = |pin: &str, target: f64| -> bool {
        hints
            .iter()
            .any(|x| x["supply"] == pin && x["nominal_uf"].as_f64() == Some(target))
    };
    let local = |name: &str| -> Res<f64> {
        let pin = c.ordinal(&format!("{reg}.{name}"))?;
        let h = hints
            .iter()
            .find(|x| x["supply"] == pin)
            .ok_or("E_SUPPLY local capacitor")?;
        number(h, "nominal_uf")
    };
    let ctrl = &cfg["controller"];
    let separate = profile::separate(ctrl);
    let vdda = c.ordinal(&format!("{mcu}.VDDA"))?;
    let analog = at(vdda, 0.01) && at(vdda, 1.);
    let (bulk, hf, st) = if separate {
        let core = c.ordinal(&format!("{mcu}.VDD_2"))?;
        let extra = c.ordinal(&format!("{mcu}.VDDIO2"))?;
        let bulk = at(core, 4.7);
        let hf = at(core, 0.1) && at(extra, 0.1) && at(c.ordinal(&format!("{mcu}.VDD_1"))?, 0.1);
        (bulk, hf, profile::bypass(c, ctrl, mcu, &hints)?)
    } else {
        let vdd3 = c.ordinal(&format!("{mcu}.VDD_3"))?;
        require(
            vdd3 == format!("{mcu}.{}", ctrl["vdd3_pin"])
                && vdda == format!("{mcu}.{}", ctrl["vdda_pin"]),
            "ST supply map",
        )?;
        let bulk = at(vdd3, 4.7);
        let hf = ["VDD_1", "VDD_2", "VDD_3"].iter().all(|name| {
            c.ordinal(&format!("{mcu}.{name}"))
                .is_ok_and(|t| at(t, 0.1))
        });
        (bulk, hf, analog && bulk && hf)
    };
    let cin = local("IN")?;
    let cout = local("OUT")?;
    let total: f64 = caps.values().filter(|p| p.0 == "VCC").map(|p| p.1).sum();
    let threshold = number(spec, "effective_min_uf")?;
    let [lo, hi]: [f64; 2] = parse(&c.interface["ratings"][reg]["limits"]["c_out_uf"])?;
    let local_low = cout * lower;
    let mut ext = Value::Null;
    if let Some(id) = c.interface["split"]["reg"].as_str() {
        require(
            at(&format!("{id}.1"), 4.7) && at(&format!("{id}.5"), 4.7),
            "external bypass",
        )?;
        ext = json!({"cin_uf":4.7,"cout_uf":4.7,"effective_uf":null,"room_uf":hi-4.7*upper});
    }
    let nominal = cin >= 1. && cout >= lo && total * upper <= hi && local_low >= threshold;
    let mut result = json!({"nominal_screen":nominal,"external":ext,"bypass":hints,"st_nominal":st,"vdda_pair":analog,"digital_hf":hf,
 "cin_uf":cin,"cout_uf":cout,"total_rail_uf":total,"min_local_temperature_tolerance_uf":local_low,
 "effective_min_uf":threshold,"required_retention_fraction":threshold/local_low,"half_retention_uf":0.5*local_low,
 "board_upper_temperature_tolerance_uf":total*upper,"external_room_before_bias_uf":hi-total*upper,
 "effective_actual_uf":null,"esr_actual_mohm":null,"stability":"unknown",
 "scope":"Direct board capacitance only. Initial tolerance × temperature class excludes bias, aging and wiring. 50% retention is a sensitivity, not a lower bound. ESR and off-board capacitors unmeasured."});
    if separate {
        let io = c.ordinal(&format!("{mcu}.VDDIO2"))?;
        result["vdd2_bulk"] = json!(bulk);
        result["vddio2_pair"] = json!(at(io, 0.1) && at(io, 4.7));
    } else {
        result["vdd3_bulk"] = json!(bulk);
    }
    Ok(result)
}

pub(super) fn resistance(r: f64, tol: f64, dt: f64) -> Res<(f64, f64)> {
    require(
        r.is_finite() && r > 0. && (0.0..0.2).contains(&tol) && (0.0..0.1).contains(&dt),
        "R parameters",
    )?;
    Ok((r * (1. - tol) * (1. - dt), r * (1. + tol) * (1. + dt)))
}

fn clocks(cfg: &Value) -> Res<Vec<f64>> {
    let multiple = number(cfg, "required_pclk1_multiple_mhz")?;
    let rates = parse::<Vec<f64>>(&cfg["flash_hclk_mhz"])?;
    require(multiple > 0. && rates.len() == 6, "clock data")?;
    Ok(rates
        .into_iter()
        .filter(|&f| {
            [1., 2., 4., 8., 16.].iter().any(|div| {
                let bus = f / div;
                (4.0..=36.).contains(&bus) && bus % multiple == 0.
            })
        })
        .collect())
}

pub(super) fn evaluate(
    c: &Circuit,
    old: &Value,
    cfg: &Value,
    spec: &Value,
    lim: &Value,
    reg: &str,
    mcu: &str,
) -> V {
    let r = &old["intent"];
    let v = number(r, "rail_v")?;
    let tol = number(r, "output_tolerance")?;
    let err = number(lim, "output_tolerance")?;
    let lo = v * (1. - tol);
    let hi = v * (1. + tol);
    let vin = number(r, "supply_v")?;
    let vin_tol = number(r, "input_tolerance")?;
    let input = [vin * (1. - vin_tol), vin * (1. + vin_tol)];
    let [min_t, max_t]: [f64; 2] = parse(&r["ambient_c"])?;
    let ht = max_t + number(r, "max_rise_c")?;
    let dt = (min_t - 20.).abs().max((ht - 20.).abs()) * 100e-6;
    let (rp, _) = resistance(
        number(&old["pull"], "ohm")?,
        number(&old["pull"], "tolerance")?,
        dt,
    )?;
    let (led, _) = resistance(1800., 0.01, dt)?;
    let (keys, _) = resistance(10000., 0.01, dt)?;
    let loads = 1000. * hi * (2. / rp + 1. / led);
    let key_ma = 2. * 1000. * hi / keys;
    let ext = number(r, "external_ma")?;
    require(
        v > 0.
            && vin > 0.
            && (0.0..1.0).contains(&tol)
            && (0.0..1.0).contains(&vin_tol)
            && ext > 0.
            && min_t <= max_t,
        "supply request",
    )?;
    let (preload_min, preload_max) = if let Some(id) = c.interface["preload_id"].as_str() {
        let p = &c.interface["ratings"][id];
        require(
            p["mpn"] == cfg["preload"]
                && c.a.bom[id] == cfg["preload"]
                && c.symbol_net(&format!("{id}.1"))? == "VCC"
                && c.symbol_net(&format!("{id}.2"))? == "GND",
            "preload binding",
        )?;
        let data = &p["parameters"];
        let (a, b) = resistance(
            number(data, "r_ohm")?,
            number(data, "tolerance_pct")? / 100.,
            dt,
        )?;
        require(number(data, "tcr_ppm_per_k")? == 100., "preload drift")?;
        (lo * 1000. / b, hi * 1000. / a)
    } else {
        (0., 0.)
    };
    let ctrl = &cfg["controller"];
    let hull = number(ctrl, "ivdd_absolute_ma")?;
    let rating = number(lim, "rated_ma")?;
    let count = if c.interface["split"].is_object() {
        2.
    } else {
        1.
    };
    let max_ma = ext + hull + loads + key_ma + preload_max * count;
    let [v0, v1]: [f64; 2] = parse(&spec["line_v"])?;
    let [i0, i1]: [f64; 2] = parse(&spec["load_ma"])?;
    let [t0, t1]: [f64; 2] = parse(&cfg["ceramic"]["temp_c"])?;
    let cap = capacity(c, cfg, spec, reg, mcu)?;
    let head = input[0] - v0;
    let margin = v * (tol - err);
    let line = head >= 0. && input[1] <= v1;
    let loaded = ext + preload_min >= i0 && max_ma <= i1 && max_ma <= rating;
    let idle = preload_min >= i0;
    let temp = min_t >= t0 && ht <= t1;
    let preferred = line
        && loaded
        && idle
        && margin >= 0.
        && temp
        && cap["st_nominal"] == true
        && cap["nominal_screen"] == true;
    let mut holds = vec![
        "No characterized simultaneous peripheral current at the selected HCLK, VBAT pin leakage and pin allocation unknown",
        "Loaded ground current has no guaranteed maximum. Actual junction and ripple unknown",
        "DC bias, ESR, external capacitance and load transients unknown",
        "VIN/IOUT table coverage alone does not qualify different test capacitance or EN conditions",
    ];
    if !line || !loaded {
        holds.push("Line or load range outside joint output accuracy table");
    }
    if !idle {
        holds.push("Minimum output current with external load absent is not established");
    }
    if cap["st_nominal"] != true {
        holds.push(if profile::separate(ctrl) {
            "Incomplete nominal VDDA, core or VDDIO2 bypass group"
        } else {
            "Required VDD3 or VDDA nominal decoupling missing"
        });
    }
    let clock = if profile::separate(ctrl) {
        holds.push("HSE-bypass characterization does not establish crystal steady current or simultaneous loaded IO. VDDIO2 sequence and VDDA >= VDD require separate terminal and ramp evidence.");
        Vec::new()
    } else {
        clocks(ctrl)?
    };
    Ok(
        json!({"status":"conditional","preferred_ratings":preferred,"holds":holds,"qualified":false,
 "preload":{"id":c.interface["preload_id"],"min_ma":preload_min,"max_ma":preload_max,"quantity":count,"max_mw":hi*preload_max,"total_max_mw":hi*preload_max*count,"scope":"Bounds require the requested voltage range at the physical preload pads."},
 "checks":{"line":line,"loaded":loaded,"unloaded":idle,"temperature_class":temp,"nominal_capacitance":cap["nominal_screen"],"required_st_bypass":cap["st_nominal"],
 "regulator_capacity":rating>=max_ma,"line_margin_before_input_copper_v":head,"output_budget_before_copper_v":margin,
 "line_drop_limit_fraction":head/input[0],"full_rating_accuracy":null,"actual_active_upper_ma":null},
 "current":{"external_ma":ext,"indicator_pulls_ma":loads,"boot_reset_extra_ma":key_ma,
 "absolute_hull_plus_external_ma":max_ma,"remaining_to_rated_ma":rating-max_ma,
 "scope":"Independent DC capacity screen for all MCU main-supply currents below the absolute stress limit, not a permitted operating point. External load separate. Both 10k button closures included in capacity only. Active VDD feeds backup internally. No allowance assumed proven for leakage or other external loads."},
 "characterized_hclk_for_bus_mhz":clock,"capacitors":cap,
 "output_spec_v":[lo,hi],"source_v":[v*(1.-err),v*(1.+err)],"input_connector_v":input}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn no_compatible_characterized_clock() {
        let k = json!({"required_pclk1_multiple_mhz":10,"flash_hclk_mhz":[8,16,24,36,48,72]});
        assert!(clocks(&k).unwrap().is_empty());
        let mut other = k;
        other["flash_hclk_mhz"][2] = json!(40);
        assert_eq!(clocks(&other).unwrap(), [40.]);
    }
    #[test]
    fn preload_corners() {
        let (a, b) = resistance(2200., 0.01, 55e-4).unwrap();
        assert!(3201. / b > 1. && 3399. / a < 1.57);
        assert!(resistance(0., 0.01, 55e-4).is_err());
        assert!(resistance(f64::NAN, 0.01, 55e-4).is_err());
    }
}
