//! Pre-route screens. Catalog limits, connected capacitance and clock corners
//! are evaluated separately from the DRC and post-route bus timing.
use super::*;
pub(super) fn erc(g: &Design, lib: &Value) -> Res<()> {
    let mut by_net = Map::<String, Vec<Pin>>::new();
    for p in &g.a.parts {
        let mut part = p.clone();
        part["at"] = json!([0, 0]);
        let (_, pins) = parse::<Part>(&part)?.map(lib, 8, true)?;
        for u in pins.into_iter().filter(|u| !u.net.is_empty()) {
            by_net.entry(u.net.clone()).or_default().push(u)
        }
    }
    require(by_net.len() == g.a.nets.len(), "DDR partial schematic")?;
    for (n, pins) in by_net {
        let count = |s: &str| pins.iter().filter(|p| p.role == s).count();
        let actual = pins.iter().map(|p| &p.id).collect::<Set<_>>();
        require(
            g.a.nets
                .get(&n)
                .is_some_and(|v| v.iter().collect::<Set<_>>() == actual)
                && pins.len() >= 2
                && count("source") <= 1
                && count("output") <= 1
                && (count("power") == 0 || (count("source") == 1 && n != "GND"))
                && (count("ground") == 0 || (count("source") == 1 && n == "GND")),
            &format!("DDR ERC {n}"),
        )?;
    }
    Ok(())
}
fn load_caps(g: &Design, b: &Book) -> Res<Map<String, [f64; 3]>> {
    let mut sums = Map::<String, [f64; 3]>::new();
    for component in &g.a.parts {
        let mpn = text(component, "mpn")?;
        let Some(part) = b.parts.get(mpn) else {
            continue;
        };
        let Some(cap) = part.parameters["c_f"].as_f64() else {
            continue;
        };
        let pins = &component["bind"];
        let net = match (text(pins, "1")?, text(pins, "2")?) {
            (k, "GND") | ("GND", k) => k,
            _ => continue,
        };
        let margin = number(&part.parameters, "tolerance_pct")? / 100.;
        require(cap > 0. && (0.0..1.).contains(&margin), "capacitance")?;
        let entry = sums.entry(net.to_owned()).or_default();
        for (v, f) in entry.iter_mut().zip([1. - margin, 1., 1. + margin]) {
            *v += cap * f * 1e6;
        }
    }
    Ok(sums)
}
pub(super) fn screen(g: &Design, b: &Book, r: &Request) -> V {
    let api = &b.interfaces;
    let p = &api["pmic"];
    let m = &api["mpu"]["limits"];
    let d = &api["ddr"]["limits"];
    let sums = load_caps(g, b)?;
    let mut gates = vec![];
    let mut issues = vec![];
    let mut regulator = |name: &str, rail: &str, range: [f64; 2]| -> Res<()> {
        let [lo, typ, hi] = *sums.get(rail).ok_or("E_DDR unbypassed output")?;
        let passed = lo >= range[0] && hi <= range[1];
        if !passed {
            issues.push(format!("COUT_{name}"));
        }
        gates.push(json!({"rail":rail,"name":name,"low_uf":lo,"nominal_uf":typ,"high_uf":hi,"required_uf":range,"ok":passed}));
        Ok(())
    };
    let win = parse::<[f64; 2]>(&p["ldo34_c_out_uf"])?;
    regulator("LDO3", if r.buffered() { "EN_A18" } else { "A18" }, win)?;
    regulator("LDO4", if r.buffered() { "EN_V33" } else { "V33" }, win)?;
    let mut buffered = vec![];
    if r.buffered() {
        for (index, rail, src) in [("v18", "A18", "LDO3"), ("v33", "V33", "LDO4")] {
            let mpn = text(&api["aux_ldo"], index)?;
            let limits = &b.get(mpn)?.limits;
            regulator(index, rail, parse(&limits["c_out_uf"])?)?;
            let max_a = number(limits, "rated_ma")? / 1000.;
            let v = number(&p["rails_v"], src)?;
            let high = r.supply_v * (1. + r.input_tolerance);
            let vdo = number(limits, "dropout_max_v")?;
            let required = v * (1. + number(limits, "output_tolerance")?) + vdo;
            let [min, max] = parse::<[f64; 2]>(&limits["input_v"])?;
            let min_sys = required.max(min);
            let enable_headroom = v - number(&api["aux_ldo"], "en_high_min_v")?;
            buffered.push(json!({"mpn":mpn,"rail":rail,"enable_from":src,
      "typical_startup_us":api["aux_ldo"]["startup_typ_us"],"guaranteed_startup_us":api["aux_ldo"]["startup_max_us"],
      "startup_conditions":api["aux_ldo"]["startup_conditions"],"nominal_enable_margin_v":enable_headroom,
      "required_sys_min_v":min_sys,"sys_max_v":max,"headroom_before_input_path_loss_v":r.supply_v*(1.-r.input_tolerance)-min_sys,
      "dissipation_w_at_rating_and_ideal_high_sys":max_a*(high-v),"minimum_charge_time_ms_at_rated_output_no_load":sums[rail][2]*1e-3*v/max_a,
      "unconfirmed":["power path drop","load envelope","thermal rise","power sequencing and PGOOD","enabled startup into full network"]}));
        }
    }
    for (i, k) in [("DCDC1", "VDDR"), ("DCDC2", "MPU"), ("DCDC3", "CORE")] {
        let cap = sums.get(k).ok_or("E_DDR output filter")?;
        if cap[0] < number(p, "dcdc_c_out_min_uf")? {
            issues.push(format!("COUT_{i}"));
        }
    }
    let f = number(m, "ddr_clock_hz")?;
    let osc = b.get(text(&api["clock"], "mpn")?)?;
    let drift = number(&osc.parameters, "stability_ppm")? * 1e-6;
    let fast = f * (1. + drift);
    let slow = f * (1. - drift);
    let [tmin, tmax] = parse::<[f64; 2]>(&d["tck_cl6_cwl5_ns"])?;
    let period = [1e9 / fast, 1e9 / slow];
    if fast > f {
        issues.push("MPU_FMAX_CORNER".into());
    }
    if period[0] < tmin || period[1] >= tmax {
        issues.push("DDR_CL6_CWL5_CORNER".into());
    }
    let mut timing = vec![];
    for k in ["trcd_min_ns", "trp_min_ns", "tras_min_ns", "trc_min_ns"] {
        let need = number(d, k)?;
        timing.push(json!({"limit":k,"ns":need,"cycles_at_nominal":(need*f/1e9).ceil(),"cycles_at_fast":(need*fast/1e9).ceil()}));
    }
    let zq_mpn = g.a.bom.get("RZQ").ok_or("E_DDR missing ZQ reference")?;
    let zq = b.get(zq_mpn)?;
    let tol = number(&zq.parameters, "tolerance_pct")?;
    let budget = number(d, "zq_tolerance_pct")?;
    require(
        number(&zq.parameters, "r_ohm")? == number(d, "zq_ohm")? && tol <= budget,
        "DDR ZQ resistor",
    )?;
    let worst_pct =
        tol + (1. + tol / 100.) * number(&zq.parameters, "tcr_ppm_per_k")? * 55. / 10000.;
    if worst_pct > budget {
        issues.push("ZQ_TEMPERATURE_BUDGET".into());
    }
    Ok(
        json!({"hard_failures":issues,"capacitors":gates,"rail_uf_min_typ_max":sums,
 "capacitor_basis":"Sum of two-terminal rail-to-ground parts, initial tolerance only. Bias, ESR, ageing, AC path, inrush and loop response untested.",
 "auxiliary_ldos":buffered,
 "clock":{"tck_ns":period,"fast_hz":fast,"slow_hz":slow,"max_hz":f,"required_ns":d["tck_cl6_cwl5_ns"],"timing":timing,"scope":"PLL tracks 24 MHz oscillator drift. No jitter, training or real waveform evidence."},
 "zq":{"mpn":zq_mpn,"allowed_pct":budget,"initial_pct":tol,"temperature_corner_pct":worst_pct,"assumption":"20 C reference, 75 C upper with 45 C ambient plus 30 K rise. No power and aging terms."},
 "stencil_um":{"mpu":api["mpu"]["stencil_um"],"ddr":api["ddr"]["stencil_um"],"pmic":p["stencil_um"],"reconciled":false}}),
    )
}
pub(super) fn locality(board: &Board, g: &Design, b: &Book) -> V {
    let m = &b.interfaces["mpu"]["limits"];
    let mut items = vec![];
    let mut passed = true;
    let mut inner = 0;
    for cap in &g.local {
        if cap["kind"] != "c100n" || cap["rail"] != "VDDR" {
            continue;
        }
        let part = text(cap, "part")?;
        let owner = text(cap, "source")?
            .split_once('.')
            .ok_or("E_DDR local pin")?
            .0;
        let mcu = owner == "U1";
        let limit = number(
            m,
            if mcu {
                "hs_mpu_max_mil"
            } else {
                "hs_memory_max_mil"
            },
        )? * 25.4;
        let placed = |id: &str| {
            board
                .d
                .parts
                .iter()
                .find(|p| p.id == id)
                .ok_or("E_DDR local component")
        };
        let cap = placed(part)?;
        let nearest = |net: &str| -> Res<f64> {
            let d2 = board
                .pins
                .iter()
                .filter(|p| {
                    p.id.split_once('.').is_some_and(|(u, _)| u == owner)
                        && p.net == net
                        && matches!(
                            p.name.as_str(),
                            "VDDS_DDR" | "VSS" | "VDD" | "VDDQ" | "VSSQ"
                        )
                })
                .map(|p| p.at.d2(cap.at))
                .min()
                .ok_or("E_DDR return pin")?;
            Ok((d2 as f64).sqrt())
        };
        let v = nearest("VDDR")?;
        let z = nearest("GND")?;
        let p = placed(owner)?;
        let body = p.package.as_ref().ok_or("E_DDR array body")?.body;
        let at = cap.at.minus(p.at).rotate((360 - p.rot) % 360);
        let under = cap.bottom != p.bottom && at.0.abs() * 2 <= body.0 && at.1.abs() * 2 <= body.1;
        if under && mcu {
            inner += 1;
        }
        if v > limit || z > limit {
            passed = false;
        }
        items.push(json!({"part":part,"owner":owner,"supply_distance_um":v,"ground_distance_um":z,"limit_um":limit,"opposite_under":under}));
    }
    Ok(
        json!({"summary":{"count":items.len(),"ok":passed,"mpu_under":inner,"via_lengths_verified":false},"caps":items}),
    )
}
