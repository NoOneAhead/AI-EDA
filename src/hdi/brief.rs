//! Controlled Chinese engineering briefs. Compile into existing domain requests,
//! preserve unknowns and route all optional artwork through the common gate.
use super::*;
mod clauses;
mod logic;
mod memory;
mod mixed;
pub(in crate::hdi) mod modules;
mod power;
mod rmii;
mod sensor;
pub(in crate::hdi) mod sizing;
#[cfg(test)]
mod tests;
mod thermal;
mod units;

const POLICY: &str = include_str!("../../library/brief/screen.json");
// Keep the original four-layer schedule, and allow a symmetric pair
// only when the two-face product can be checked against its own rules.
#[derive(Deserialize, serde::Serialize)]
#[serde(try_from = "Vec<u16>")]
pub(in crate::hdi) struct CopperSchedule(Vec<u16>);
impl TryFrom<Vec<u16>> for CopperSchedule {
    type Error = &'static str;
    fn try_from(layers: Vec<u16>) -> Result<Self, Self::Error> {
        match layers.as_slice() {
            [a, b] if a == b => Ok(Self(layers)),
            [_, _, _, _] => Ok(Self(layers)),
            [a, b, c, d, e, f, g, h] if a == h && b == g && c == f && d == e => Ok(Self(layers)),
            _ => Err("expected a symmetric pair, four, or symmetric eight copper thicknesses in um"),
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Brief {
    op: String,
    #[serde(default)]
    text: String,
    instances: Option<Value>,
    layout: Option<Value>,
    electrical: Option<Value>,
    access: Option<Value>,
    #[serde(default)]
    coupled: Vec<pair::ReturnLimit>,
    copper_um: Option<CopperSchedule>,
    laminate_entry: Option<u64>,
    size_mm: [f64; 2],
    layers: usize,
    #[serde(default)]
    detail: bool,
    stage: Option<String>,
    core_ma: Option<f64>,
    baud: Option<u32>,
    can_ma: Option<f64>,
    rs485_ma: Option<f64>,
    portfolio: Option<Value>,
    #[serde(default)]
    package_revisions: Map<String, String>,
    #[serde(default)]
    link_optimize: bool,
    #[serde(default)]
    recover: bool,
    #[serde(default)]
    precision_conditions: Map<String, Value>,
    signal_policy: Option<String>,
}

fn fields(v: &Value, required: &str, flags: &str) -> Res<()> {
    let expected = required
        .split_ascii_whitespace()
        .chain(flags.split_ascii_whitespace())
        .collect::<Set<_>>();
    for k in v.as_object().unwrap().keys() {
        if !expected.contains(k.as_str()) {
            return Err(format!("E_UNSUPPORTED combined requirement {k}"));
        }
    }
    let missing = expected
        .into_iter()
        .filter(|k| v.get(k).is_none())
        .collect::<Vec<_>>();
    if !missing.is_empty() {
        return Err(format!("E_MISSING {}", missing.join(" ")));
    }
    Ok(())
}

fn compile(r: &Brief) -> Res<(Value, Value, Value)> {
    if r.op != "hardware_brief"
        || (r.text.trim().is_empty() && r.instances.is_none())
        || r.text.len() > 8192
        || !(2..=32).contains(&r.layers)
    {
        return Err("E_RANGE op, text (1..8192 bytes) or layers (2..32)".into());
    }
    if [r.core_ma, r.can_ma, r.rs485_ma]
        .into_iter()
        .flatten()
        .any(|ma| ma <= 0. || ma > 100_000.)
        || r.baud == Some(0)
        || r.portfolio.as_ref().is_some_and(|v| !v.is_object())
    {
        return Err("E_RANGE operating assumptions or portfolio".into());
    }
    let [w, h] = r.size_mm;
    let size = [
        units::exact(w * 1e3, "board width um")?,
        units::exact(h * 1e3, "board height um")?,
    ];
    if *size.iter().max().unwrap() > 1_000_000 {
        return Err("E_RANGE board size".into());
    }
    let p: Value = serde_json::from_str(POLICY).map_err(|e| e.to_string())?;
    if let Some(instances) = &r.instances {
        return modules::compile(instances, size, r.layers, &p);
    }
    if r.text.trim_start().starts_with("同板采集") {
        return mixed::compile_pair(r, size);
    }
    if r.text.contains("传感器") {
        return sensor::compile(r, size);
    }
    if r.text.contains("RMII") {
        return rmii::compile(r);
    }
    if r.text.contains("FPGA") {
        return logic::compile(r, size);
    }
    if r.text.contains("降压") {
        return power::compile(r, &p);
    }
    if r.text.contains("MCU") && !r.text.contains('球') {
        if r.baud.is_some() || r.can_ma.is_some() || r.rs485_ma.is_some() || r.portfolio.is_some() {
            return Err("E_CONFLICT MCU options".into());
        }
        // Reuse the carrier grammar. Also reject accidental concatenation of two numbers.
        units::normalize(&r.text)?;
        let mut params = p["mcu"].clone();
        params["ambient_c"] = p["ambient_c"].clone();
        if let Some(ma) = r.core_ma {
            params["core_ma"] = json!(ma)
        }
        let mut v = params.clone();
        v["op"] = json!("mcu_brief");
        v["text"] = json!(r.text);
        v["board"]["size"] = json!([format!("{w}mm"), format!("{h}mm")]);
        v["board"]["layers"] = json!(r.layers);
        let terms = crate::design::mcu_brief::compile(&v)?;
        return Ok((v, json!({"carrier":terms}), params));
    }
    let (facts, source) = clauses::parse_all(&r.text)?;
    if facts.get("phase_bridge").is_some() {
        let keys = "vin_v phase_rms_a pwm_hz pwm_inputs pwm_v range_a error_a trip_a shutdown_us";
        fields(
            &facts,
            keys,
            "phase_bridge interlock uvlo latched_fault reset offline_only",
        )?;
        if r.layers != 6
            || r.core_ma.is_some()
            || r.can_ma.is_some()
            || r.rs485_ma.is_some()
            || r.baud.is_some()
            || r.portfolio.is_some()
        {
            return Err("E_UNSUPPORTED drive options or layers".into());
        }
        let mut v = p["phase"].clone();
        v["ambient_c"] = p["ambient_c"].clone();
        let policy = v.clone();
        for key in keys.split_ascii_whitespace() {
            v[key] = facts[key].clone();
        }
        v["op"] = json!("phase_bridge");
        v["stage"] = json!("route");
        v["layers"] = json!(r.layers);
        v["size_mm"] = json!(r.size_mm);
        return Ok((v, json!({"facts":facts,"clauses":source}), policy));
    }
    if facts.get("magnetics").is_some() {
        let keys = "min_balls ethernet_mbps can_bps channels input_v adc_bits sps adc_error swd ether_ohm usb_ohm";
        fields(
            &facts,
            keys,
            "supply_v input_tolerance bga_mcu magnetics usb_device_fs common_tolerance",
        )?;
        if r.layers != 8
            || r.core_ma.is_some()
            || r.can_ma.is_some()
            || r.rs485_ma.is_some()
            || r.baud.is_some()
            || r.portfolio.is_some()
        {
            return Err("E_UNSUPPORTED Ethernet carrier options or layers".into());
        }
        let supply = parse::<f64>(&facts["supply_v"])?;
        let tolerance = parse::<f64>(&facts["input_tolerance"])?;
        let delta = supply * tolerance;
        let mut v = p["ether"].clone();
        v["ambient_c"] = p["ambient_c"].clone();
        let policy = v.clone();
        for key in keys.split_ascii_whitespace() {
            v[key] = facts[key].clone();
        }
        v["op"] = json!("ether_controller");
        v["stage"] = json!("route");
        v["usb_mbps"] = json!(12);
        v["size_mm"] = json!(r.size_mm);
        v["layers"] = json!(r.layers);
        v["tolerance"] = facts["common_tolerance"].clone();
        v["vin_v"] = json!([supply - delta, supply + delta]);
        return Ok((v, json!({"facts":facts,"clauses":source}), policy));
    }
    let mut v = json!({"size_um":size,"layers":r.layers});
    let mut params = json!({});
    let (op, keys, flags) = if facts.get("ddr3l").is_some() || facts.get("mpu_emif").is_some() {
        (
            "ddr_controller",
            "supply_v input_tolerance bus_bits minimum_mib mtps ck_ohm se_ohm max_byte_skew_ps",
            "ck_tol se_tol mpu_emif ddr3l debug_interface boot_select clock_reset_power",
        )
    } else if facts.get("usb_fs_c").is_some() || facts.get("vbus_v").is_some() {
        (
            "usb_uart",
            "vbus_v max_ma logic_v ohm ohm_tol max_skew_ps",
            "usb_fs_c reversible esd",
        )
    } else if facts.get("can_bps").is_some() || facts.get("rs485_bps").is_some() {
        (
            "can485_design",
            "supply_v input_tolerance logic_v can_bps rs485_bps termination_ohm termination_tolerance",
            "separate direction rx_default independent",
        )
    } else if facts.get("min_balls").is_some() || facts.get("gpio").is_some() {
        (
            "bga_controller",
            "supply_v input_tolerance min_balls max_pitch_um min_flash_kib gpio spi spi_hz uart swd max_drop_fraction",
            "decoupling mcu",
        )
    } else if facts.get("max_input_error_mv").is_some()
        || facts.get("max_reference_pp_mv").is_some()
    {
        (
            "analog_capture",
            "supply_v input_tolerance channels input_v source_ohm min_bits rate_hz logic_v max_input_error_mv max_reference_pp_mv",
            "source_limit spi_out",
        )
    } else {
        (
            "analog_capture",
            "supply_v input_tolerance channels input_v source_ohm min_bits rate_hz logic_v pass_hz max_loss_db stop_hz min_stop_db max_dc_fraction",
            "single_ended anti_alias spi_out",
        )
    };
    fields(&facts, keys, flags)?;
    if r.core_ma.is_some()
        || (op != "usb_uart" && r.baud.is_some())
        || (op != "can485_design" && (r.can_ma.is_some() || r.rs485_ma.is_some()))
        || (!matches!(
            op,
            "ddr_controller" | "bga_controller" | "can485_design" | "analog_capture"
        ) && r.portfolio.is_some())
    {
        return Err("E_CONFLICT inapplicable options".into());
    }
    for k in keys.split_ascii_whitespace() {
        v[k] = facts[k].clone()
    }
    match op {
        "ddr_controller" => {
            if r.layers != 8 || facts["ck_tol"] != facts["se_tol"] {
                return Err(
                    "E_UNSUPPORTED DDR3L needs eight layers and common impedance tolerance".into(),
                );
            }
            params = p["memory"].clone();
            for (k, value) in params.as_object().ok_or("E_POLICY memory")? {
                v[k] = value.clone();
            }
            v["impedance_tolerance"] = facts["ck_tol"].clone();
            v["stage"] = json!("place");
        }
        "usb_uart" => {
            if r.layers != 4 {
                return Err("E_UNSUPPORTED USB needs four layers".into());
            }
            params = p["usb"].clone();
            if let Some(baud) = r.baud {
                params["baud"] = json!(baud)
            }
            v = params.clone();
            for k in ["size_um", "logic_v", "vbus_v", "max_ma"] {
                v[k] = if k == "size_um" {
                    json!(size)
                } else {
                    facts[k].clone()
                }
            }
            let z = facts["ohm"].as_f64().unwrap();
            let delta = z * facts["ohm_tol"].as_f64().unwrap();
            v["link"]["min_ohm"] = json!(z - delta);
            v["link"]["max_ohm"] = json!(z + delta);
            v["link"]["max_skew_ps"] = facts["max_skew_ps"].clone();
            v["stage"] = json!("route");
        }
        "can485_design" => {
            params = p["bus"].clone();
            if let Some(ma) = r.can_ma {
                params["can_ma"] = json!(ma)
            }
            if let Some(ma) = r.rs485_ma {
                params["rs485_ma"] = json!(ma)
            }
            v["screening"] = params.clone();
        }
        "analog_capture" => {
            params["ambient_c"] = p["ambient_c"].clone();
            v["ambient_c"] = params["ambient_c"].clone();
        }
        _ => {
            if let Some(policy) = &r.portfolio {
                v["portfolio"] = policy.clone()
            }
        }
    }
    if let Some(x) = &r.portfolio
        && op != "bga_controller"
    {
        if op == "ddr_controller" {
            memory::configure(&mut v, x)?;
        } else {
            thermal::compile(op, x, &mut v)?;
        }
        params["portfolio"] = x.clone();
    }
    v["op"] = json!(op);
    Ok((v, json!({"facts":facts,"clauses":source}), params))
}

pub(super) fn run(q: &Value, out: Option<&Path>) -> V {
    if !sizing::requested(q) {
        return execute(q, out, None, None, None);
    }
    let start = Instant::now();
    let plan = sizing::plan(q, None)?;
    let stage = q["stage"].as_str().unwrap_or("design");
    require(
        matches!(stage, "compile" | "review" | "design") && (out.is_none() || stage == "review"),
        "stage, --out requires review",
    )?;
    let mut answer = if stage == "compile" {
        let mut a = execute(&sizing::fixed(q, plan.sizes[0]), None, None, None, None)?;
        a["sizing"] = plan.record;
        a["sizing"]["provisional"] = json!(true);
        a
    } else {
        let detail = q["detail"] == true;
        let full = sizing::explore(plan, None, false, |size| {
            let mut input = sizing::fixed(q, size);
            input["detail"] = json!(true);
            execute(&input, None, None, None, None)
        })?;
        let mut summary = json!({});
        sizing::report(&full, detail, &mut summary);
        let mut a = if full["ok"] == true && out.is_some() {
            let i: usize = parse(&full["sizing"]["selected"])?;
            let size = parse(&full["sizing"]["candidates_um"][i])?;
            execute(&sizing::fixed(q, size), out, None, None, None)?
        } else {
            full
        };
        if !detail {
            for k in ["design", "review", "spec", "interpretation", "screen"] {
                a.as_object_mut().unwrap().remove(k);
            }
        }
        a["sizing"] = summary["sizing"].take();
        a
    };
    answer["source_sha256"] = json!(hash(&q.to_string()));
    answer["elapsed_us"] = json!(start.elapsed().as_micros());
    Ok(answer)
}

/// Project builds use the approved assembly revisions. Historic brief and package
/// requests remain reproducible with their original library views.
pub(super) fn project(
    q: &Value,
    common: &Value,
    deadline: Option<Instant>,
    previous: Option<&mut carrier::mixed::Previous<'_>>,
) -> V {
    execute(q, None, Some(common), deadline, previous)
}

fn execute(
    q: &Value,
    out: Option<&Path>,
    common: Option<&Value>,
    cutoff: Option<Instant>,
    previous: Option<&mut carrier::mixed::Previous<'_>>,
) -> V {
    let limits = common
        .map(|c| -> Res<[f64; 2]> {
            Ok([
                parse(&c["max_temperature_rise_c"])?,
                parse(&c["dc_path_drop_fraction_max"])?,
            ])
        })
        .transpose()?;
    if q.get("instances").is_some() {
        require(
            q["instances"].is_array()
                && q.as_object().is_some_and(|o| {
                    o.keys().all(|k| {
                        matches!(
                            k.as_str(),
                            "op" | "instances"
                                | "layout"
                                | "electrical"
                                | "access"
                                | "stage"
                                | "size_mm"
                                | "layers"
                                | "detail"
                                | "copper_um"
                                | "laminate_entry"
                        )
                    })
                }),
            "module intent only",
        )?;
    }
    let start = Instant::now();
    let req: Brief = parse(q)?;
    let stage = req.stage.as_deref().unwrap_or("design");
    require(
        matches!(stage, "compile" | "design" | "review") && (out.is_none() || stage == "review"),
        "stage, --out requires review",
    )?;
    let (mut spec, terms, policy) = compile(&req)?;
    if q.get("layout").is_some() {
        modules::layout::declare(
            &mut spec,
            req.layout.as_ref().ok_or("E_LAYOUT expected object")?,
        )?;
    }
    if q.get("electrical").is_some() {
        let t = req
            .electrical
            .as_ref()
            .ok_or("E_MODULE_MODEL expected fixture")?;
        modules::transfer::apply(&mut spec, t)?;
    }
    if q.get("coupled").is_some() {
        require(
            spec["op"] == "ddr_controller",
            "unsupported pair return limits",
        )?;
        pair::check_limits(&req.coupled)?;
        spec["coupled"] = json!(req.coupled);
    }
    if q.get("copper_um").is_some() || q.get("laminate_entry").is_some() {
        require(
            (common.is_some() || stage == "compile")
                && req.instances.is_some()
                && matches!(
                    spec["op"].as_str(),
                    Some("module_assembly" | "mixed_capture")
                ),
            "copper schedule requires a structured project",
        )?;
        let four_standard = req.layers == 4
            && spec["op"] == "module_assembly"
            && req.laminate_entry == Some(4160)
            && req
                .copper_um
                .as_ref()
                .is_none_or(|x| x.0 == [35, 18, 18, 35]);
        let eight_standard = req.layers == 8
            && spec["op"] == "module_assembly"
            && req.laminate_entry == Some(8160)
            && req
                .copper_um
                .as_ref()
                .is_none_or(|x| x.0 == [35, 18, 18, 18, 18, 18, 18, 35]);
        if !four_standard
            && !eight_standard
            && (req
                .copper_um
                .as_ref()
                .is_none_or(|x| x.0.len() != req.layers)
                || (req.layers == 4
                    && spec["op"] == "module_assembly"
                    && spec["plane_policy"] != "bypass"))
        {
            return Err(
                "E_MODULE_BOARD copper_um must match two faces, four layers with a bypass plane or laminate_entry 4160, or eight-layer laminate_entry 8160"
                    .into(),
            );
        }
        if req.copper_um.is_some() {
            spec["copper_um"] = json!(req.copper_um);
        }
        if q.get("laminate_entry").is_some() {
            spec["laminate_entry"] = json!(req.laminate_entry.ok_or("E_PROJECT laminate entry")?);
        }
        if stage == "compile" {
            spec["material"] = modules::material(&spec)?;
        }
    }
    if let Some(c) = common
        && matches!(
            spec["op"].as_str(),
            Some("mixed_capture" | "module_assembly")
        )
    {
        modules::constrain(&mut spec, c)?;
    }
    if q.get("access").is_some() {
        modules::access::apply(
            &mut spec,
            req.access
                .as_ref()
                .ok_or("E_MODULE_ACCESS expected an access object")?,
        )?;
    }
    if !req.precision_conditions.is_empty() {
        require(
            req.recover
                && spec["op"] == "analog_capture"
                && spec["max_input_error_mv"].is_number()
                && req
                    .precision_conditions
                    .keys()
                    .all(|k| matches!(k.as_str(), "extra_leak_na" | "extra_ref_ppm" | "pulse")),
            "precision_conditions require a precision recovery with explicit perturbations",
        )?;
        accuracy::validate(&json!(req.precision_conditions))?;
    }
    if req.recover {
        require(
            stage == "review"
                && (spec["op"] == "can485_design"
                    || spec["op"] == "mcu_brief"
                    || (spec["op"] == "analog_capture" && spec["max_input_error_mv"].is_number()))
                && req.portfolio.is_none()
                && req.package_revisions.is_empty()
                && out.is_none(),
            "recover requires an MCU, dual-bus or precision ADC review without other branch options or --out",
        )?;
    }
    if let Some(policy) = &req.signal_policy {
        require(
            spec["op"] == "fpga_carrier" && matches!(policy.as_str(), "guided" | "bridge"),
            "signal_policy requires FPGA carrier and guided or bridge",
        )?;
        spec["signal_policy"] = json!(policy);
    }
    if !req.package_revisions.is_empty() {
        require(
            spec["op"] == "bga_controller" && req.package_revisions.len() <= 16,
            "package revisions require a BGA controller",
        )?;
        let lib = library()?;
        for (mpn, name) in &req.package_revisions {
            revision::info(&lib, mpn, name)?;
        }
        spec["package_revisions"] = json!(req.package_revisions);
    }
    if stage == "design"
        && matches!(
            spec["op"].as_str(),
            Some("can485_design" | "analog_capture")
        )
    {
        require(
            !req.portfolio
                .as_ref()
                .is_some_and(|p| p["spread"].is_object()),
            "copper exploration needs review stage",
        )?;
    }
    if req.link_optimize {
        require(
            out.is_none() && matches!(spec["op"].as_str(), Some("usb_uart" | "ether_controller")),
            "link_optimize requires a differential review without --out",
        )?;
        if spec["op"] == "ether_controller" {
            spec["link_optimize"] = json!(true);
        }
    }
    let mut ans = json!({"ok":true,"stage":stage,"engine":spec["op"],"source_sha256":hash(&q.to_string()),
        "policy_sha256":hash(POLICY),"spec_sha256":hash(&spec.to_string()),"acceptance":"unknown",
        "qualified":false,"measured":false,"production":false,
        "scope":"Controlled clauses. Load, process and ambient screens are assumptions. Requires independent review."});
    if let Some(t) = spec.get("transfer") {
        ans["transfer"] = modules::transfer::summary(t);
    }
    if req.detail || stage == "compile" {
        ans["spec"] = spec.clone();
        ans["interpretation"] = terms;
        ans["screen"] = policy;
    }
    if stage != "compile" {
        spec["detail"] = json!(true);
        let mut d = match spec["op"].as_str() {
            Some("mcu_brief") => crate::design::mcu_brief::run(&spec, out),
            Some("buck_layout") => buck::run(&spec, out),
            Some("phase_bridge") => phase::run(&spec),
            Some("ether_controller") => ether::run(&spec),
            Some("rmii_port") => ether::phy::run(&spec),
            Some("module_assembly") => modules::physical::run(&spec, previous),
            Some("mixed_capture") => carrier::mixed::run(&spec, previous, cutoff),
            Some("ddr_controller") => ddr::run(&spec),
            Some("fpga_carrier") => fpga::run(&spec, None),
            Some("usb_uart") => usb::run(&spec, None),
            Some("can485_design") => can485::run(&spec, None),
            Some("bga_controller") if limits.is_some() => bga::project(&spec),
            Some("bga_controller") => bga::run(&spec, None),
            Some("analog_capture") if limits.is_some() => {
                require(
                    spec["max_dc_fraction"].is_number()
                        || (spec["max_input_error_mv"].is_number()
                            && spec["max_reference_pp_mv"].is_number()),
                    "unsupported acquisition model",
                )?;
                analog::project(&spec, limits.ok_or("E_PROJECT thermal envelope")?)
            }
            Some("analog_capture" | "sensor_interface") => analog::run(&spec, None),
            _ => Err("E_UNSUPPORTED target".into()),
        }?;
        ans["ok"] = json!(d["ok"] == true);
        if let Some(revisions) = d.get("package_revisions") {
            ans["package_revisions"] = revisions.clone();
        }
        if req.link_optimize && spec["op"] == "usb_uart" && d["routed"] == true {
            d["optimization"] =
                pair::link::tune::run(&json!({"op":"link_optimize","detail":req.detail,
                "board":d["board"],"routes":d["result"]["routes"],"link":d["link"]}))?;
        }
        for k in [
            "status",
            "geometry_ok",
            "nets",
            "connected",
            "vias",
            "length_um",
            "parts",
            "power_status",
            "error_status",
            "open",
            "key",
        ] {
            if let Some(v) = d.get(k)
                && !v.is_object()
                && (k == "open" || !v.is_array())
            {
                ans[k] = v.clone()
            }
        }
        if let Some(mpn) = d.get("adc_mpn") {
            ans["adc_mpn"] = mpn.clone();
            let ph = &d["physical"];
            ans["thermal_k"] = json!(
                ph["single_pin_rise_k"]
                    .as_f64()
                    .zip(ph["spread_rise_k"].as_f64())
                    .map(|(x, y)| x.max(y))
            );
            if limits.is_some() {
                ans["evidence_gaps"] = json!([
                    "adc_operating_current_bound",
                    "host_timing_and_loading",
                    "buffer_settling",
                    "package_thermal_contact"
                ]);
            }
        }
        if let Some(converter) = d.get("conversion") {
            ans["conversion"] = converter.clone();
            ans["local_pickup"] = json!(d["local_sense"]["branches"].is_array());
            ans["conditional_screen"] = d["conditional_screen"].clone();
        }
        if spec["op"] == "mixed_capture" {
            ans["adc_mpn"] = d["adc"].clone();
            let p = &d["port"];
            ans["port"] = json!({"unit":p["unit"],"divider":p["divider"],"hz":p["hz"],"adc":d["adc"],"timing":d["spi_screen"]["status"],"setup_before_pcb_ns":d["spi_screen"]["min_setup_before_pcb_ns"]});
            ans["evidence_gaps"] = d["holds"].clone();
            if let Some(bus) = p.get("can") {
                ans["evidence_gaps"]
                    .as_array_mut()
                    .ok_or("E_CAN safeguards")?
                    .push(json!("can_external_termination_timing_and_emc"));
                ans["port"]["can"] = bus["timing"].clone();
            }
            if p.get("rail_shunts").is_some() {
                ans["evidence_gaps"]
                    .as_array_mut()
                    .ok_or("E_MODULE evidence gaps")?
                    .push(json!("rail_shunt_film_temperature_drift_and_pulses"));
                modules::transfer::shunt::summarize(p, &mut ans["port"]);
            }
            if let Some(extra) = p.get("attachment") {
                ans["evidence_gaps"]
                    .as_array_mut()
                    .ok_or("E_MODULE evidence gaps")?
                    .push(json!("peripheral_loaded_current_termination_and_emc"));
                ans["port"]["conditional_loads"] = extra["loads"].clone();
            }
            if !d["solution"]["board"].is_object() {
                if req.detail {
                    ans["design"] = d;
                }
                ans["elapsed_us"] = json!(start.elapsed().as_micros());
                return Ok(ans);
            }
        }
        if spec["op"] == "module_assembly" {
            ans["evidence_gaps"] = d["evidence_gaps"].clone();
        }
        if spec["op"] == "rmii_port" {
            ans["electrical"] = d["electrical"].clone();
            ans["evidence_gaps"] = d["unknown"].clone();
            ans["section"] = d["selected"].clone();
        }
        if spec["op"] == "sensor_interface" {
            ans["input_error"] = d["input_error"].clone();
            ans["safety"] = d["safety"].clone();
            if let Some(v) = d.get("problems") {
                ans["problems"] = v.clone();
            }
            if let Some(z) = d.get("board_screen") {
                ans["board_screen"] = json!({"ok":z["ok"],"worst_fraction":z["worst_fraction"],"error_margin_fraction":z["error_margin_fraction"],"max_rise_k":z["max_rise_k"],"reason":z["reason"]});
            }
        }
        if spec["op"] == "fpga_carrier" {
            if let Some(policy) = d.get("signal_policy") {
                ans["signal_policy"] = policy.clone();
            }
            ans["evidence_gaps"] = d["holds"].clone();
            ans["limits"] = d["margins"].clone();
            ans["nets"] = d["net_count"].clone();
        }
        if spec["op"] == "phase_bridge" {
            ans["ok"] = json!(false);
            ans["artifact"] = json!({"status":"blocked"});
            ans["holds"] = if d["placed"] == true {
                d["holds"].clone()
            } else {
                json!(["placement"])
            };
            ans["access"] = json!({"status":"unverified"});
            ans["copper"] = d["copper"].clone();
            ans["screen"] = d["selected"].clone();
            ans["offline_only"] = json!(true);
        } else if spec["op"] == "ether_controller" {
            ans["ok"] = json!(false);
            ans["artifact"] = json!({"status":"blocked"});
            ans["holds"] = d["holds"].clone();
            ans["copper"] = d["selected"].clone();
            ans["access"] = json!({"status":"unverified"});
            ans["placed"] = d["placed"].clone();
            ans["adc"] = d["adc"].clone();
        } else if spec["op"] == "ddr_controller" {
            if let Some(options) = &req.portfolio {
                memory::explore(&spec, options, &mut d, &mut ans, req.detail)?;
            }
            ans["generated"] = d["generated"].clone();
            ans["hard_failures"] = d["hard_failures"].clone();
            ans["ok"] = json!(false);
            ans["artifact"] = json!({"status":"blocked"});
            ans["holds"] = json!(["memory_screen", "complete_routing_and_si_required"]);
            ans["access"] = json!({"status":"unverified"});
        } else if spec["op"] == "buck_layout" {
            let pass = d["ok"] == true && d["screening_ok"] == true;
            ans["ok"] = json!(pass);
            ans["metrics"] = d["metrics"].clone();
            ans["power"] = d["audit"]["summary"].clone();
            ans["revision"] = d["revision"].clone();
            if stage == "review" {
                ans["artifact"] = json!({"status":if !pass {"blocked"}else if d["review_cam"]==true {"review_export"}else{"ready"},"format":"copper","revision":d["revision"]});
                ans["holds"] = if pass {
                    json!([])
                } else {
                    json!(["conditional_power_screen"])
                };
                ans["access"] = json!({"status":"connector_only"});
            }
        } else if stage == "review" && spec["op"] == "sensor_interface" && d["ok"] != true {
            ans["holds"] = json!([d["status"]]);
            ans["artifact"] = json!({"status":"blocked"});
        } else if stage == "review"
            && (d["status"] == "no_candidate" || d["status"] == "no_eligible_converter")
        {
            ans["holds"] = json!(["no_candidate"]);
            ans["artifact"] = json!({"status":"blocked"});
        } else if spec["op"] == "rmii_port" && d["ok"] != true {
            ans["electrical"] = d["electrical"].clone();
            ans["holds"] = json!([d["status"]]);
            ans["artifact"] = json!({"status":"blocked"});
        } else if stage == "review" && spec["op"] == "mcu_brief" {
            // This carrier uses the original board DSL. Its exporter has its
            // own ERC/DRC gate and does not implement HDI fixture access.
            ans["artifact"] = json!({"status":if d["ok"]!=true {"blocked"}else if out.is_some(){"review_export"}else{"not_requested"},"format":"board","source":d["sha256"]});
            ans["access"] = json!({"status":"unsupported"});
            ans["electrical"] = d["review"].clone();
            ans["missing"] = d["missing"].clone();
        } else if stage == "review" {
            let spread = req
                .portfolio
                .as_ref()
                .filter(|_| {
                    matches!(
                        spec["op"].as_str(),
                        Some("can485_design" | "analog_capture")
                    )
                })
                .and_then(|p| p.get("spread").filter(|x| !x.is_null()));
            let mut review = fabrication::run(
                &json!({"op":"fabrication_review","repair":spec["op"]!="sensor_interface","design":d,"detail":req.detail||spread.is_some()}),
                out,
            )?;
            if common.is_some()
                && req.detail
                && out.is_none()
                && spec["op"] == "module_assembly"
                && spec.get("access").is_some()
            {
                modules::access::retry(&mut d, &mut review)?;
                ans["key"] = d["key"].clone();
            }
            if let Some(common) = common
                && spec["op"] == "mixed_capture"
                && spec.get("composition").is_some()
                && d["ok"] == true
                && let Some(deadline) = start.checked_add(std::time::Duration::from_secs(parse(
                    &common["budget"]["time_s"],
                )?))
            {
                use carrier::thermal_repair::mixed;
                let deadline = cutoff.map_or(deadline, |end| end.min(deadline));
                if review["holds"] == json!(["power_or_thermal"])
                    && let Err(reason) = mixed::recover(&mut d, &mut review, deadline, None)
                {
                    d["thermal_search"] = json!({"adopted":false,"error":reason});
                }
                let split = d["port"]["external_output"].is_object();
                if review["ok"] == true
                    && (split
                        || spec["layers"] == 2
                        || spec.get("copper_um").is_some()
                        || d["thermal_search"]["adopted"] == true)
                {
                    let mut probe = if let Some(checked) = d.get_mut("thermal_sensitivity") {
                        checked.take()
                    } else {
                        mixed::sensitivity(&d, &review, deadline).unwrap_or_else(
                            |e| json!({"status":"UNKNOWN","mesh_qualified":false,"error":e}),
                        )
                    };
                    mixed::retry_probe(&mut d, &mut review, deadline, &mut probe);
                    let gaps = ans["evidence_gaps"]
                        .as_array_mut()
                        .ok_or("E_HEAT safeguards")?;
                    if split {
                        gaps.push(json!("independent_output_line_load_and_startup"));
                    }
                    gaps.push(json!(match probe["status"].as_str() {
                        Some("FAIL") => "thermal_mesh_limit_exceeded",
                        Some("screened") => "thermal_mesh_convergence_unverified",
                        _ => "thermal_mesh_sensitivity_unknown",
                    }));
                    d["thermal_sensitivity"] = probe;
                }
            }
            ans["ok"] = json!(review["ok"] == true);
            for k in ["holds", "artifact", "access"] {
                ans[k] = review[k].clone()
            }
            ans["power"] = json!({"status":review["power"]["status"],"max_rise_k":review["power"]["max_rise_k"]});
            if let Some(rows) = review["power"]["cases"].as_array() {
                let peak = rows
                    .iter()
                    .filter_map(|r| r["rise_k"].as_f64())
                    .reduce(f64::max);
                ans["power"] =
                    json!({"ok":review["power"]["ok"],"max_rise_k":peak,"cases":rows.len()});
            }
            if let Some(screen) = review["power"].get("rail_screen") {
                ans["power"]["rail_screen"] = screen.clone();
                ans["rail_screen"] = screen.clone();
            }
            if limits.is_some() && spec["op"] == "bga_controller" {
                ans["thermal_k"] = ans["power"]["max_rise_k"].clone();
                ans["evidence_gaps"] = json!([
                    "through_hole_tolerances",
                    "pressed_stack",
                    "return_path_and_host_loading",
                    "power_and_temperature"
                ]);
            }
            if limits.is_some() && spec["max_input_error_mv"].is_number() {
                ans["adc_mpn"] = d["electrical"]["converter"]["mpn"].clone();
                ans["thermal_k"] = ans["power"]["max_rise_k"].clone();
                ans["evidence_gaps"] = json!([
                    "full_temperature_input_error",
                    "reference_ripple",
                    "host_loading",
                    "thermal_contact"
                ]);
            }
            if let Some(search) = spread {
                ans["exploration"] = thermal::explore(search, &d, &review, req.detail)
                    .unwrap_or_else(|e| json!({"ok":false,"adopted":false,"error":e}));
            }
            if req.detail {
                ans["review"] = review
            }
        }
        if req.link_optimize {
            let opt = &d["optimization"];
            ans["branch"] = json!({"ok":opt["ok"]==true,"source_ok":opt["source_ok"],
                "checked":opt["evaluated"],"plan":opt["selected"]["plan"],"adopted":false});
            if opt["source_ok"] != true {
                ans["ok"] = json!(false);
                if !ans["holds"].is_array() {
                    ans["holds"] = json!([]);
                }
                ans["holds"]
                    .as_array_mut()
                    .unwrap()
                    .push(json!("link_margin_or_missing_path"));
                ans["artifact"] = json!({"status":"blocked"});
            }
        }
        if req.recover {
            ans["recovery"] = if spec["op"] == "analog_capture" {
                analog::recover(&spec, &d, req.detail, &json!(req.precision_conditions))
            } else if spec["op"] == "mcu_brief" {
                carrier::recover(&spec, &d, req.detail)
            } else {
                can485::recover(&spec, &d, req.detail)
            }
            .unwrap_or_else(|e| json!({"status":"incomplete","accepted":false,"error":e}));
            if spec["op"] == "analog_capture" {
                ans["baseline_review_ok"] = ans["ok"].clone();
                if ans["recovery"]["baseline_conditional"] != true {
                    ans["ok"] = json!(false);
                    if !ans["holds"].is_array() {
                        ans["holds"] = json!([]);
                    }
                    ans["holds"]
                        .as_array_mut()
                        .unwrap()
                        .push(json!("precision_condition"));
                    ans["artifact"] = json!({"status":"blocked"});
                }
            }
        }
        if req.detail {
            ans["design"] = d
        }
    }
    ans["elapsed_us"] = json!(start.elapsed().as_micros());
    Ok(ans)
}
