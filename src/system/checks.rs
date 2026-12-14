use super::*;
pub fn run(p: &V, fw: &V, x: &V, a: &V, power: &V, link: &V) -> Vec<V> {
    let l = &p["limits"];
    let c = &a["chain"];
    let b = &p["bus"];
    let mut r = vec![];
    let mut test = |pass: bool, code: &str, at: &str, why: &str, impact: &str| {
        if !pass {
            r.push(json!({"code":code,"location":at,"cause":why,"recheck":impact.split_whitespace().collect::<Vec<_>>()}))
        }
    };
    let unique = |v: &V| {
        let m = v.as_object().unwrap();
        m.values().map(V::to_string).collect::<Set<_>>().len() == m.len()
    };
    test(
        unique(&x["pins"]) && x["pins"] == fw["pins"],
        "pin",
        "U1",
        "duplicate or incompatible pad",
        "mux netlist pcb fixture firmware",
    );
    test(
        unique(&x["dma"]) && x["dma"] == fw["dma1"],
        "dma",
        "DMA1",
        "peripheral request overlap",
        "DMA throughput firmware",
    );
    test(
        x["firmware"] == x["pins"],
        "firmware",
        "U1",
        "pad assignment differs from contract",
        "firmware netlist ADC bus",
    );
    test(
        x["reference"] == "VDDA" && numeric(&x["vdda_v"], 2.4, 3.6),
        "reference",
        "U1.VDDA",
        "LQFP48 reference bond or voltage",
        "power ADC calibration",
    );
    test(
        list(&a["spec"]["sample_cycles"])
            .iter()
            .any(|z| num(z) == num(&x["cycles"]))
            && x["selection"]["qualified"] == true
            && num(&a["sample_us"]) >= num(&x["selection"]["minimum_us"])
            && num(&a["scan_us"]) * num(&p["sps"]) <= 1e6,
        "acquisition",
        "ADC1.SMPR",
        "illegal sample setting or scan overrun",
        "ADC DMA clock",
    );
    test(
        8_000_000 % p["sps"].as_u64().unwrap() == 0 && num(&p["sps"]) >= 123.,
        "clock",
        "TIM3",
        "period cannot be expressed with selected PSC=0",
        "ADC bus firmware",
    );
    test(
        num(&a["switch_lsb"]) + num(&x["hold_extra_v"]) / num(&a["lsb_v"]) <= num(&l["settle_lsb"]),
        "residue",
        "ADC1.SAR",
        "charge residue exceeds budget",
        "ADC order RC firmware",
    );
    test(
        num(&c["range_v"][0]) >= 0.1
            && num(&c["range_v"][1]) <= num(&x["vdda_v"]) - 0.1
            && list(&a["scan"])
                .iter()
                .all(|row| numeric(&row["goal_v"], 0.1, num(&x["vdda_v"]) - 0.1))
            && num(&p["input"]["bias_v"]) >= num(&p["input"]["peak_v"]),
        "range",
        "U1.AIN",
        "amplifier swing or ADC headroom",
        "input bias ADC",
    );
    test(
        num(&c["nominal_time_to_half_lsb_ms"]) <= num(&x["settle_available_ms"])
            && num(&a["rc"]["r_ohm"]) < 10000.,
        "drive",
        "AFE",
        "startup dwell or driver resistance",
        "driver RC ADC",
    );
    for (key, limit) in [
        ("gain", "gain"),
        ("dc_v", "bias_v"),
        ("cutoff_hz", "cutoff_hz"),
    ] {
        test(
            numeric(&c[key], num(&l[limit][0]), num(&l[limit][1])),
            limit,
            "AFE",
            "analog window",
            "bias feedback ADC",
        );
    }
    test(
        num(&a["error"]["absolute_mv"]) <= num(&l["total_mv"]),
        "error",
        "chain",
        "bounded scenario exceeds budget",
        "power bias ADC",
    );
    test(
        num(&c["nyquist_db"]) >= num(&l["nyquist_db"]) && num(&c["pass_db"]) <= num(&l["pass_db"]),
        "alias",
        "AFE.CF",
        "pass or stop attenuation",
        "filter ADC clock",
    );
    test(
        (num(&x["bias_ref_v"]) - 3.3).abs() <= 0.004,
        "drift",
        "V1.OUT_F",
        "common reference outside allocation",
        "all_channels calibration",
    );
    let m = &power["modes"]["peak"];
    test(
        num(&m["headroom_a"]) >= 0.
            && num(&m["input_w"]) <= num(&l["input_w"])
            && num(&power["dropout_available_v"]) >= num(&power["dropout_allowance_v"])
            && num(&power["vref_load_a"]) <= 0.01,
        "capacity",
        "U2.OUT",
        "peak current, power or dropout",
        "rails thermal ADC bus",
    );
    test(
        num(&m["rise_k"]) <= num(&l["rise_k"]),
        "temperature",
        "U2",
        "assumed thermal path",
        "rails assembly drift",
    );
    test(
        num(&link["fraction"]) <= num(&l["bus_fraction"])
            && num(&link["deviation"]) <= 0.01
            && num(&link["actual_baud"]) <= num(&link["max_baud"])
            && numeric(&link["brr"], 16., 65535.)
            && num(&b["turnaround_us"]) >= 22.,
        "throughput",
        "USART",
        "frame and guard exceed allocation",
        "DMA link clock",
    );
    test(
        x["direction"] == true,
        "direction",
        "U3.DE",
        "direction not driven",
        "bus firmware",
    );
    test(
        numeric(&x["level_v"], 3., 3.6),
        "level",
        "U3.VCC",
        "shared MCU and transceiver levels",
        "rails bus",
    );
    test(
        matches!(s(&b["role"]), "end" | "tap")
            && num(&b["external_terminations"]) + num(&x["termination"]) == 2.
            && (b["role"] == "end") == (x["termination"] == 1)
            && b["cable_ohm"] == 120
            && b["external_bias"] == "none",
        "termination",
        "J3",
        "end count, impedance or bias unknown",
        "cable bus pcb",
    );
    test(
        b["ground"] == "common",
        "ground",
        "J3",
        "no qualified return",
        "bus power",
    );
    for (k, id, at, why, impact) in [
        (
            "decoupling",
            "decoupling",
            "U1.VDD",
            "missing bypass",
            "power erc layout",
        ),
        (
            "return_path",
            "return_path",
            "L2",
            "reference break",
            "route SI",
        ),
        (
            "coupling_clear",
            "coupling",
            "SWCLK",
            "analog proximity",
            "layout route SI",
        ),
        (
            "probe_access",
            "probe",
            "fixture",
            "probe obstruction",
            "DFT assembly",
        ),
        (
            "case_clear",
            "enclosure",
            "J3",
            "plug interference",
            "layout assembly",
        ),
    ] {
        test(x[k] == true, id, at, why, impact)
    }
    test(
        x["stock"] != false,
        "stock",
        "BOM",
        "declared unavailable",
        "supply qualification assembly",
    );
    r
}
pub fn repair(p: &V, fw: &V, arch: &V, state: &V, base: &V, spec: &V, analysis: &V) -> Res<V> {
    let mut work = state.clone();
    let mut changes = vec![];
    // Only undo design deviations. Observations and requirements cannot be
    // rewritten to manufacture a pass. Re-evaluate coupled constraints.
    for (k, v) in base.as_object().unwrap() {
        if work[k] != *v
            && !matches!(
                k.as_str(),
                "stock"
                    | "hold_extra_v"
                    | "case_clear"
                    | "probe_access"
                    | "coupling_clear"
                    | "return_path"
                    | "bias_ref_v"
                    | "vdda_v"
                    | "theta_k_w"
            )
        {
            changes.push(json!({"field":k,"before":work[k],"after":v}));
            work[k] = v.clone();
        }
    }
    let mut result = analyze(p, fw, arch, &work, spec)?;
    for i in (0..changes.len()).rev() {
        let k = s(&changes[i]["field"]);
        work[k] = state[k].clone();
        let trial = analyze(p, fw, arch, &work, spec)?;
        if trial["pass"] == true {
            changes.remove(i);
            result = trial
        } else {
            work[k] = base[k].clone()
        }
    }
    let status = if analysis["pass"] == true {
        "clean"
    } else if result["pass"] == true {
        "model_rechecked"
    } else {
        "unresolved"
    };
    Ok(
        json!({"status":status,"cost_fields":changes.len(),"patch":changes,"branch_state":work,"remaining":result["violations"],"physical_rebuild_required":true,"scope":"inclusion-minimal revert under same requirements, observations immutable"}),
    )
}
