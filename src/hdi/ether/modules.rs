//! Connection rules are module-local. The pin allocator supplies balls, not
//! coordinates. Each placement preference names an owner on the same circuit.
use super::*;

pub(super) fn build(s: &mut System, q: &Request, io: &mux::Bindings) -> Res<()> {
    decouple(s, io)?;
    clocks(s)?;
    ethernet(s)?;
    usb(s, q.usb_port.as_deref() == Some("micro_b"))?;
    can(s)?;
    inputs(s, q.channels, io)
}

fn decouple(s: &mut System, io: &mux::Bindings) -> Res<()> {
    let mut vdd = vec![];
    for (ball, net) in &io.nets {
        let name = text(&s.i["mcu"]["balls"][ball], "name")?;
        let keys = match name {
            "VDD" => {
                vdd.push(ball);
                continue;
            }
            "VBAT" | "VDDUSB" | "VDDDSI" | "NRST" => &["c100n"][..],
            "VDDA" | "VREF+" => &["c1u", "c100n", "c10n"],
            "VCAP1" | "VCAP2" => &["c2u2"],
            _ => continue,
        };
        for (i, key) in keys.iter().enumerate() {
            let id = format!("CU{ball}_{i}");
            s.smd(&id, key, net, "GND")?;
            s.group("U1", "bypass", Some(&format!("U1.{ball}")), &[id]);
        }
    }
    require(!vdd.is_empty(), "VDD lands")?;
    for (i, ball) in vdd.iter().cycle().take(vdd.len().max(20) + 1).enumerate() {
        let id = format!("CD{i}");
        s.smd(&id, if i == 0 { "c4u7" } else { "c100n" }, "V33", "GND")?;
        s.group("U1", "bypass", Some(&format!("U1.{ball}")), &[id]);
    }
    for (key, net) in [("RB0", "BOOT0"), ("RB1", "BOOT1")] {
        s.smd(key, "r4k7", net, "GND")?;
        s.group("U1", "bypass", Some(&io.pin(net)?), &[key]);
    }
    s.header(
        "JSWD",
        "five",
        &[
            ("GND", "ground"),
            ("SWDIO", "signal"),
            ("SWCLK", "output"),
            ("NRST", "signal"),
            ("V33", "input"),
        ],
    )
}

fn clocks(s: &mut System) -> Res<()> {
    for (id, k, out) in [("XH", "hse", "HSE_DRV"), ("XR", "rmii", "REF50_DRV")] {
        s.add(id, text(&s.i["clocks"], k)?, &["V33", "GND", out, "V33"])?;
        let c = format!("C{id}");
        s.smd(&c, "c100n", "V33", "GND")?;
        s.group(id, "bypass", Some(&format!("{id}.4")), &[c]);
    }
    for (r, src, dst) in [
        ("RH", "HSE_DRV", "HSE"),
        ("RMC", "REF50_DRV", "REF50"),
        ("RPH", "REF50_DRV", "REF50_PHY"),
    ] {
        s.smd(r, "r33", src, dst)?;
    }
    s.group("XH", "clock", Some("XH.3"), &["RH"]);
    s.group("XR", "clock", Some("XR.3"), &["RMC", "RPH"]);
    Ok(())
}

pub(super) fn ethernet(s: &mut System) -> Res<()> {
    let phy = text(&s.i["phy"], "mpn")?;
    s.add(
        "UPHY",
        phy,
        &[
            "E33",
            "",
            "",
            "",
            "REF50_PHY",
            "CORE12",
            "RXD1",
            "RXD0",
            "V33",
            "",
            "CRS_DV",
            "MDIO",
            "MDC",
            "PHY_INT",
            "PHY_RST",
            "TXEN",
            "TXD0",
            "TXD1",
            "E33",
            "TX_N",
            "TX_P",
            "RX_N",
            "RX_P",
            "RBIAS",
            "GND",
        ],
    )?;
    let discrete = s.i["isolated"].is_object();
    if !discrete {
        s.add(
            "JETH",
            text(&s.i["jack"], "mpn")?,
            &[
                "TX_P", "TX_N", "RX_P", "E33", "E33", "RX_N", "", "SHIELD", "SHIELD", "SHIELD",
            ],
        )?;
    }
    s.smd("FE", "fb", "V33", "E33")?;
    s.feed(2)?;
    for (id, k, n, anchor) in [
        ("CE1", "c10n", "E33", "UPHY.1"),
        ("CE2", "c10n", "E33", "UPHY.19"),
        ("CE3", "c10n", "V33", "UPHY.9"),
        ("CE4", "c1u", "CORE12", "UPHY.6"),
        ("CE5", "c470p", "CORE12", "UPHY.6"),
        ("CEF1", "c10u", "V33", "FE.1"),
        ("CEF2", "c10u", "E33", "FE.2"),
        (
            "CCT1",
            "c22n",
            "E33",
            if discrete { "TETH.7" } else { "JETH.4" },
        ),
        (
            "CCT2",
            "c22n",
            "E33",
            if discrete { "TETH.2" } else { "JETH.5" },
        ),
        ("RBIAS", "r12k1", "RBIAS", "UPHY.24"),
        ("RPR", "r10k", "PHY_RST", "UPHY.15"),
    ] {
        s.smd(id, k, n, "GND")?;
        s.group(
            anchor.split('.').next().unwrap(),
            "bypass",
            Some(anchor),
            &[id],
        );
    }
    for (i, n) in ["TX_P", "TX_N", "RX_P", "RX_N"].iter().enumerate() {
        let id = format!("RT{i}");
        s.smd(&id, "r49_9", n, "E33")?;
        s.group(
            "UPHY",
            "termination",
            Some(&format!("UPHY.{}", [21, 20, 23, 22][i])),
            &[id],
        );
    }
    for (i, n) in ["RXD0", "RXD1", "CRS_DV", "PHY_INT", "MDIO"]
        .iter()
        .enumerate()
    {
        let id = format!("RP{i}");
        s.smd(&id, if *n == "MDIO" { "r1k5" } else { "r10k" }, n, "V33")?;
        s.group(
            "UPHY",
            "termination",
            Some(&format!("UPHY.{}", [8, 7, 11, 14, 12][i])),
            &[id],
        );
    }
    Ok(())
}

fn usb(s: &mut System, b: bool) -> Res<()> {
    let u = &s.i[if b { "usb_b" } else { "usb" }];
    let mut pins = vec!["VBUS", "DM", "DP", "", "GND", "GND", "GND"];
    if b {
        // Isolated chassis hold-down lands inside the route exclusion.
        pins.extend(["", ""]);
    }
    pins.extend(["GND", "GND"]);
    s.add("JUSB", text(u, "mpn")?, &pins)?;
    if b {
        let connector = s.a.parts.last().ok_or("E_USB connector")?;
        require(
            connector["package"]["route_exclusion_um"]
                .as_array()
                .is_some_and(|v| !v.is_empty()),
            "USB B route exclusion",
        )?;
    }
    // The cable is an observed external source. Keep this rail isolated.
    s.feed(1)?;
    s.add("DU", text(u, "esd")?, &["DP", "DM", "GND"])?;
    s.add("DV", text(u, "vbus_esd")?, &["VBUS", "GND"])?;
    s.smd("RV1", "r4k7", "VBUS", "VBUS_S")?;
    s.smd("RV2", "r10k", "VBUS_S", "GND")?;
    s.smd("CV", "c1u", "VBUS", "GND")?;
    s.group("JUSB", "edge", None, &["DU", "DV", "CV", "RV1"]);
    s.group("RV1", "bypass", Some("RV1.2"), &["RV2"]);
    Ok(())
}

fn can(s: &mut System) -> Res<()> {
    let c = &s.i["can"];
    s.add(
        "UC",
        text(c, "mpn")?,
        &["CT", "GND", "V33", "CR", "", "CANL", "CANH", ""],
    )?;
    s.smd("CC", "c100n", "V33", "GND")?;
    s.smd("RC", "r4k7", "CT", "V33")?;
    s.add("DC", text(c, "esd")?, &["CANH", "CANL", "GND"])?;
    s.add("RT", text(c, "termination")?, &["CANH", "TERM"])?;
    s.header("JTERM", "two", &[("TERM", "passive"), ("CANL", "passive")])?;
    s.header(
        "JCAN",
        "three",
        &[("CANH", "signal"), ("CANL", "signal"), ("GND", "ground")],
    )?;
    s.group("UC", "bypass", None, &["CC", "RC"]);
    s.group("JCAN", "edge", None, &["DC", "RT", "JTERM"]);
    Ok(())
}

fn inputs(s: &mut System, channels: usize, io: &mux::Bindings) -> Res<()> {
    s.add(
        "UREF",
        text(&s.i["reference"], "mpn")?,
        &["GND", "GND", "V5", "V5", "VREF", "VREF"],
    )?;
    s.smd("CRI", "c1u", "V5", "GND")?;
    s.smd("CRH", "c100n", "V5", "GND")?;
    s.smd("CRO", "c4u7", "VREF", "GND")?;
    s.smd("CRD", "c100n", "VREF", "GND")?;
    s.group("UREF", "bypass", None, &["CRI", "CRO", "CRH", "CRD"]);
    let mut terms = vec!["GND".to_string()];
    for ch in 1..=channels {
        let x = format!("IN{ch}");
        let n = format!("ADC{ch}");
        let (r, d, c) = (format!("RI{ch}"), format!("RD{ch}"), format!("CI{ch}"));
        s.smd(&r, "r1k", &x, &n)?;
        s.smd(&d, "r49k9", &n, "GND")?;
        s.smd(&c, "c10n_c0g", &n, "GND")?;
        s.group("U1", "analog", Some(&io.pin(&n)?), &[r, d, c]);
        terms.push(x);
    }
    terms.resize(9, String::new());
    s.add(
        "JADC",
        text(&s.i["headers"], "nine")?,
        &terms.iter().map(String::as_str).collect::<Vec<_>>(),
    )?;
    let p = s.a.parts.last_mut().ok_or("E_BOOK JADC")?;
    for i in 0..=channels {
        let role = &mut p["package"]["sites"][i][2];
        require(*role == "passive", "analog header")?;
        *role = if i == 0 {
            json!("ground")
        } else {
            json!("output")
        };
    }
    Ok(())
}
