use super::*;
// The three switching channels remain two distinct nets on both sides of
// their actual inductors. A rail source here identifies the post-filter
// electrical boundary, not a claim that the inductor regulates the rail.
pub(super) fn power(g: &mut Design, b: &Book, buffered: bool) -> Res<()> {
    g.connector(b, "J0", &[("VIN", "source"), ("GND", "source")])?;
    let pm = text(&b.interfaces["pmic"], "mpn")?;
    let nets = [
        "LDO2",
        "SYS",
        "V18",
        "BAT_OPEN",
        "BAT_OPEN",
        "BAT_OPEN",
        "SYS",
        "SYS",
        "PWR_EN",
        "VIN",
        "",
        "",
        "WAKE_N",
        "GND",
        "",
        "",
        "",
        "V18",
        "VDDR",
        "SW1",
        "SYS",
        "SYS",
        "SW2",
        "MPU",
        "PB_N",
        "POR_N",
        "SDA",
        "SCL",
        "CORE",
        "GND",
        "SW3",
        "SYS",
        "",
        "",
        "",
        "",
        "",
        "",
        "SYS",
        if buffered { "EN_A18" } else { "A18" },
        "GND",
        "SYS",
        if buffered { "EN_V33" } else { "V33" },
        "PM_RST_N",
        "INT_N",
        "RTC_POR_N",
        "BYPASS",
        "INT_LDO",
        "GND",
    ];
    g.component(b, "UP", pm, &nets, "")?;
    for (i, (output, sw, vin, sense)) in [
        ("VDDR", 20, 21, 19),
        ("MPU", 23, 22, 24),
        ("CORE", 31, 32, 29),
    ]
    .into_iter()
    .enumerate()
    {
        require(
            nets[sw - 1] == format!("SW{}", i + 1)
                && nets[vin - 1] == "SYS"
                && nets[sense - 1] == output,
            "converter feedback",
        )?;
        g.passive(
            b,
            &format!("L{}", i + 1),
            "l2u2",
            [nets[sw - 1], output],
            &format!("UP.{sw}"),
        )?;
        g.a.parts.last_mut().ok_or("E_DDR channel")?["package"]["sites"][1][2] = json!("source");
        let coil = b.get(text(&b.interfaces["passives"], "l2u2")?)?;
        g.windows.insert(
            format!("L{}", i + 1),
            parse(&coil.parameters["route_keepout_um"])?,
        );
        for (prefix, k, net) in [("CIN", vin, "SYS"), ("COUT", sense, output)] {
            g.passive(
                b,
                &format!("{prefix}{}", i + 1),
                if prefix == "COUT" { "c22u" } else { "c10u" },
                [net, "GND"],
                &format!("UP.{k}"),
            )?;
        }
    }
    for (i, kind) in [
        (10, "c22u"),
        (7, "c22u"),
        (2, "c10u"),
        (48, "c100n"),
        (47, "c10u"),
        (1, "c2u2"),
        (3, "c2u2"),
        (40, "c10u"),
        (43, "c10u"),
        (39, "c4u7"),
        (42, "c4u7"),
    ] {
        g.passive(
            b,
            &format!("CP{i}"),
            kind,
            [nets[i - 1], "GND"],
            &format!("UP.{i}"),
        )?;
    }
    for (i, kind, rail) in [
        (25, "r100k", "SYS"),
        (44, "r100k", "SYS"),
        (45, "r10k", "V33"),
        (13, "r100k", "V18"),
        (27, "r4k7", "V33"),
        (28, "r4k7", "V33"),
    ] {
        g.passive(
            b,
            &format!("RP{i}"),
            kind,
            [nets[i - 1], rail],
            &format!("UP.{i}"),
        )?;
    }
    Ok(())
}
pub(super) fn buffers(g: &mut Design, b: &Book) -> Res<()> {
    for (id, v, enable, net, pin) in [
        ("A", "v18", "EN_A18", "A18", "UP.40"),
        ("D", "v33", "EN_V33", "V33", "UP.43"),
    ] {
        let mpn = text(&b.interfaces["aux_ldo"], v)?;
        g.component(
            b,
            &format!("U{id}"),
            mpn,
            &["SYS", "GND", enable, "", net],
            pin,
        )?;
        for (side, index, supply) in [("I", 1, "SYS"), ("O", 5, net)] {
            g.passive(
                b,
                &format!("C{side}{id}"),
                "c4u7",
                [supply, "GND"],
                &format!("U{id}.{index}"),
            )?;
        }
    }
    Ok(())
}
pub(super) fn control(g: &mut Design, b: &Book) -> Res<()> {
    g.connector(
        b,
        "JTAG",
        &[
            ("V33", "passive"),
            ("GND", "ground"),
            ("TCK", "signal"),
            ("TMS", "signal"),
            ("TDI", "signal"),
            ("TDO", "input"),
            ("TRST_N", "signal"),
            ("EMU0", "signal"),
            ("EMU1", "signal"),
        ],
    )?;
    g.connector(
        b,
        "JCON",
        &[
            ("GND", "ground"),
            ("UART0_TXD", "input"),
            ("UART0_RXD", "signal"),
        ],
    )?;
    g.connector(b, "JBOOT", &[("BOOT2", "passive"), ("GND", "ground")])?;
    g.connector(b, "JRESET", &[("WARM_N", "passive"), ("GND", "ground")])?;
    for (id, s, k, rail) in [
        ("RTRST", "TRST_N", "r4k7", "GND"),
        ("RTCK", "TCK", "r4k7", "GND"),
        ("RTMS", "TMS", "r4k7", "V33"),
        ("RTDI", "TDI", "r4k7", "V33"),
        ("RE0", "EMU0", "r4k7", "V33"),
        ("RE1", "EMU1", "r4k7", "V33"),
        ("RURX", "UART0_RXD", "r10k", "V33"),
        ("RWARM", "WARM_N", "r10k", "V33"),
    ] {
        let target =
            g.a.nets
                .get(s)
                .and_then(|p| p.first())
                .ok_or("E_DDR debug")?
                .clone();
        g.passive(b, id, k, [s, rail], &target)?;
    }
    // LCD_DATA[15:0] sampled by PWRONRSTn. Default MMC1/MMC0/UART0/USB0,
    // BOOT2 grounded switches to SPI0/MMC0/USB0/UART0.
    for i in 0..16 {
        let s = format!("BOOT{i}");
        let target = g.endpoint("U1", &format!("LCD_DATA{i}"))?.to_owned();
        let bias = if 0x401c & (1 << i) != 0 { "V33" } else { "GND" };
        g.passive(b, &format!("RB{i}"), "r4k7", [&s, bias], &target)?;
    }
    let target = g.endpoint("U1", "XTALIN")?.to_owned();
    g.component(
        b,
        "X1",
        text(&b.interfaces["clock"], "mpn")?,
        &["A18", "GND", "OSC24", "A18"],
        &target,
    )?;
    g.passive(b, "CX", "c100n", ["A18", "GND"], "X1.4")
}
pub(super) fn termination(g: &mut Design, b: &Book, precision: bool) -> Res<()> {
    for (id, kind, net, body, pin) in [
        ("RVTP", "r49_9", "VTP", "U1", "DDR_VTP"),
        (
            "RZQ",
            if precision { "r240_precision" } else { "r240" },
            "ZQ",
            "U2",
            "ZQ",
        ),
        ("CR0", "c100n", "REF_DDR", "U1", "DDR_VREF"),
        ("CR1", "c100n", "REF_DDR", "U2", "VREFCA"),
        ("CR2", "c100n", "REF_DDR", "U2", "VREFDQ"),
    ] {
        let target = g.endpoint(body, pin)?.to_owned();
        g.passive(b, id, kind, [net, "GND"], &target)?;
    }
    for (id, kind, a, z) in [
        ("RRH", "r1k", "VDDR", "REF_DDR"),
        ("RRL", "r1k", "REF_DDR", "GND"),
        ("CRH", "c100n", "VDDR", "REF_DDR"),
        ("CRL", "c100n", "REF_DDR", "GND"),
    ] {
        g.passive(b, id, kind, [a, z], "CR1.1")?;
    }
    clock_term(g, b)
}
pub(super) fn clock_term(g: &mut Design, b: &Book) -> Res<()> {
    for (r, n) in [("RCP", "CK"), ("RNC", "CK_N")] {
        let anchor = g.endpoint("U2", n)?.to_owned();
        g.passive(b, r, "r49_9", [n, "CK_TERM"], &anchor)?;
    }
    g.passive(b, "CCK", "c100n", ["CK_TERM", "VDDR"], "RCP.2")
}
// Select successive source pins of the same power rail from the ball
// database. Each capacitor retains its actual domain, pin and reference.
fn caps(g: &mut Design, b: &Book, chip: &str, supply: &str, kind: &str, count: usize) -> Res<()> {
    let mp = if chip == "U1" { "mpu" } else { "ddr" };
    let c = &b.interfaces[mp];
    let pins = c["balls"]
        .as_object()
        .ok_or("E_DDR ball catalog")?
        .iter()
        .filter(|(_, v)| v["name"] == supply)
        .map(|(k, _)| format!("{chip}.{k}"))
        .collect::<Vec<_>>();
    require(!pins.is_empty(), "missing supply pin")?;
    let k = if chip == "U2" {
        "VDDR"
    } else if let Some(r) = bus::rail(supply) {
        r
    } else {
        supply
    };
    for i in 0..count {
        let pin = &pins[i * pins.len() / count];
        let id = format!("CD{}", g.local.len() + 1);
        g.passive(b, &id, kind, [k, "GND"], pin)?;
        g.local
            .push(json!({"part":id,"rail":k,"source":pin,"supply":supply,"kind":kind}));
    }
    Ok(())
}
pub(super) fn bypass(g: &mut Design, b: &Book) -> Res<()> {
    // SPRS717L Tables 7-64, 7-65. Bulk uses 2 x 22 uF per side to
    // leave tolerance margin. DC bias and control loop still require review.
    for (chip, s, n) in [("U1", "VDDS_DDR", 20), ("U2", "VDD", 6), ("U2", "VDDQ", 6)] {
        caps(g, b, chip, s, "c100n", n)?;
        caps(g, b, chip, s, "c22u", if chip == "U1" { 2 } else { 1 })?;
    }
    for s in [
        "CAP_VDD_SRAM_CORE",
        "CAP_VDD_SRAM_MPU",
        "CAP_VDD_RTC",
        "CAP_VBB_MPU",
    ] {
        caps(g, b, "U1", s, "c1u", 1)?;
    }
    // SPRS717L Tables 5-13 to 5-15. Unused TSC_ADC is grounded per SPRABN2A.
    for (s, qty) in [
        ("VDD_CORE", 8),
        ("VDD_MPU", 5),
        ("VDDS", 4),
        ("VDDS_SRAM_CORE_BG", 1),
        ("VDDS_SRAM_MPU_BB", 1),
        ("VDDSHV1", 2),
        ("VDDSHV2", 2),
        ("VDDSHV3", 2),
        ("VDDSHV4", 2),
        ("VDDSHV5", 2),
        ("VDDSHV6", 6),
    ] {
        caps(g, b, "U1", s, "c10n", qty)?;
        caps(g, b, "U1", s, "c10u", 1)?;
    }
    for s in [
        "VDDA1P8V_USB0",
        "VDDA3P3V_USB0",
        "VDDA1P8V_USB1",
        "VDDA3P3V_USB1",
        "VDDS_OSC",
        "VDDS_PLL_DDR",
        "VDDS_PLL_MPU",
        "VDDS_PLL_CORE_LCD",
        "VDDS_RTC",
    ] {
        caps(g, b, "U1", s, "c10n", 1)?;
    }
    Ok(())
}
pub(super) fn conditions(b: &Book) -> V {
    let c = &b.interfaces;
    let osc = b.get(text(&c["clock"], "mpn")?)?;
    let d = &c["mpu"]["limits"];
    let ppm = number(&osc.parameters, "stability_ppm")?;
    let clk = clock::Clock::selected(b)?;
    let upper = clk.fast;
    let shortest = 1e9 / upper;
    let get = |k: &str| b.get(text(&c["passives"], k)?);
    let div = get("r1k")?;
    let err = number(&div.parameters, "tolerance_pct")? / 100.;
    let v = number(&c["pmic"]["rails_v"], "DCDC1")?;
    let r = number(&div.parameters, "r_ohm")?;
    let ref_budget = v * (0.01 - 0.5 * err);
    let mut profile = json!({"pmic":c["pmic"],"switch_outputs_after_filter":{"L1.2":"VDDR","L2.2":"MPU","L3.2":"CORE"},
 "power_on":{"case":"SLVSB64I no battery case 2","event":"AC rising","rtc_por":"UP.46","por":"UP.26",
 "pmic_i2c":"I2C0","boot_proven":false},
 "oscillator":{"mpn":c["clock"]["mpn"],"frequency_hz":osc.parameters["frequency_hz"],"stability_ppm":ppm,
 "startup_max_ms":osc.limits["startup_max_ms"],"jitter_pp_at_24mhz_ps":osc.limits["jitter_pp_24mhz_ps"],"out_load_pf":osc.parameters["cl_pf"],"rtc":"internal RC, no external timekeeping guarantee"},
 "boot":{"open":"401C","boot2_grounded":"4018","requested_loader":"UART0","fallback_only":true,
 "uart":"3.3 V logic, JCON.1=GND .2=TXD .3=RXD","reset":"JRESET active low input only","debug":"custom JTAG, JTAG.1 voltage sense, no external supply"},
 "ddr":{"topology":"one x16, address/control without VTT requires SI, data requires ODT","cl":6,"cwl":5,"nominal_tck_ns":1e9/number(d,"ddr_clock_hz")?,
 "clock_sensitivity":{"basis":"PLL follows source ppm at nominal ratio, no jitter","max_hz":upper,"min_tck_ns":shortest,
 "max_grade_exceeded":upper>number(d,"ddr_clock_hz")?,"cl6_window_met":clk.memory_ok},
 "ref_v":v/2.,"ref_thevenin_ohm":r/2.,"dc_margin_v_initial_tolerance_only":ref_budget,"load_budget_a_before_other_errors":ref_budget/(r*(1.+err)/2.)},
 "pending":["PLL and reset waveforms, JTAG bias, ROM fallback and electrical startup","PMIC NC options, SYS dropout, thermal loading, effective capacitance and soft start","ZQ tolerance over temperature, VREF noise/leakage and ODT","DDR timing, quality of return and DQS group spread, no SI approval","stencil process and impedance tolerances"]});
    if number(&osc.parameters, "frequency_hz")? != clk.reference {
        let h = &mut profile["ddr"]["clock_sensitivity"];
        h["reference_hz"] = json!(clk.reference);
        h["min_hz"] = json!(clk.slow);
        h["basis"] = json!(
            "Fixed nominal PLL ratio, programmed center and full oscillator tolerance, no jitter"
        );
        profile["pending"].as_array_mut().unwrap().push(json!(
            "Custom oscillator order, availability and lifetime drift"
        ));
    }
    Ok(profile)
}
