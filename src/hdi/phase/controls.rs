//! Active-low wired fault bus, dominant hardware clear and edge-triggered arm.
use super::*;

pub(super) fn build(c: &mut Circuit, choice: &screen::Candidate) -> Res<()> {
    let ctrl = &c.b.interfaces["control"];
    let h = text(ctrl, "header9")?;
    assembly::port(
        &mut c.a,
        c.b,
        "JPWM",
        h,
        &[
            ("GND", "ground"),
            ("INHU", "output"),
            ("INLU", "output"),
            ("INHV", "output"),
            ("INLV", "output"),
            ("INHW", "output"),
            ("INLW", "output"),
            ("ARM", "output"),
            ("TRIPPED", "input"),
        ],
    )?;
    assembly::port(
        &mut c.a,
        c.b,
        "JMEAS",
        h,
        &[
            ("GND", "ground"),
            ("IU", "input"),
            ("REFU", "input"),
            ("IV", "input"),
            ("REFV", "input"),
            ("IW", "input"),
            ("REFW", "input"),
            ("V33", "input"),
            ("VDRV", "input"),
        ],
    )?;
    for net in ["INHU", "INLU", "INHV", "INLV", "INHW", "INLW", "ARM"] {
        c.smd(&format!("R{net}"), "r10k", net, "GND")?;
    }
    c.add(
        "FF",
        text(ctrl, "latch")?,
        &[
            "CLEAR_N", "V33", "ARM", "V33", "ARMED", "TRIPPED", "GND", "", "", "V33", "GND", "GND",
            "GND", "V33",
        ],
    )?;
    c.smd("CFF", "c100n", "V33", "GND")?;
    c.smd("RCLR", "r24k9", "V33", "CLEAR_N")?;
    c.group("FF", "bypass", &["CFF", "RCLR", "RARM"]);
    for (key, rail, r) in [
        ("BUS", "BUS", Some("r43k2")),
        ("DRV", "VDRV", Some("r24k9")),
        ("LOG", "V33", None),
    ] {
        let id = &format!("UM{key}");
        let mut local = vec![format!("CM{key}")];
        c.smd(&local[0], "c100n", "V33", "GND")?;
        let (device, sense) = if let Some(top) = r {
            let sense = format!("S{key}");
            let rt = format!("M{key}T");
            let rb = format!("M{key}B");
            c.smd(&rt, top, rail, &sense)?;
            c.smd(&rb, "r1k", &sense, "GND")?;
            local.extend([rt, rb]);
            ("uv", sense)
        } else {
            ("logic_uv", rail.to_owned())
        };
        let ct = if choice.delay_logic && device == "logic_uv" {
            c.smd("RTRIP", "r100k", "CTLOG", "V33")?;
            local.push("RTRIP".into());
            "CTLOG"
        } else {
            ""
        };
        c.add(
            id,
            text(ctrl, device)?,
            &["CLEAR_N", "GND", "V33", ct, &sense, "V33"],
        )?;
        c.group(id, "analog", &local);
    }
    if choice.fast {
        for p in ["H", "L"] {
            let id = &format!("UG{p}");
            let net = |phase: &str| format!("IN{p}{phase}");
            let safe = |phase: &str| format!("SAFE{p}{phase}");
            c.add(
                id,
                text(ctrl, "gate")?,
                &[
                    &net("U"),
                    "ARMED",
                    &safe("U"),
                    &net("V"),
                    "ARMED",
                    &safe("V"),
                    "GND",
                    &safe("W"),
                    &net("W"),
                    "ARMED",
                    "",
                    "GND",
                    "GND",
                    "V33",
                ],
            )?;
            let cap = format!("CG{p}");
            c.smd(&cap, "c100n", "V33", "GND")?;
            c.group(
                id,
                "bypass",
                &[
                    cap,
                    format!("RIN{p}U"),
                    format!("RIN{p}V"),
                    format!("RIN{p}W"),
                ],
            );
        }
    }
    Ok(())
}

pub(super) fn validate(
    c: &Circuit,
    req: &Value,
    lib: &Value,
    choice: &screen::Candidate,
) -> Res<()> {
    let mut nets = Map::<String, Vec<Pin>>::new();
    let mut isolated = Set::new();
    let mut ids = Set::new();
    for p in req["board"]["parts"].as_array().ok_or("E_PHASE parts")? {
        let mut v = p.clone();
        v["at"] = json!([0, 0]);
        let part: Part = parse(&v)?;
        require(
            ids.insert(part.id.clone()) && c.a.bom.get(&part.id) == Some(&part.mpn),
            "phase BOM identity",
        )?;
        let (_, pins) = part
            .map(lib, 6, true)
            .map_err(|e| format!("{e} {}", part.id))?;
        for pin in pins {
            if part.id.starts_with('Q') && pin.id.ends_with(".5") {
                require(
                    pin.land.as_ref().is_some_and(|l| {
                        l.extra_copper_um.len() == 4 && l.paste_windows_um.len() == 12
                    }),
                    "composite drain",
                )?;
            }
            if pin.net.is_empty() {
                isolated.insert(pin.id);
            } else {
                nets.entry(pin.net.clone()).or_default().push(pin);
            }
        }
    }
    require(
        nets.len() == c.a.nets.len()
            && ids.len() == c.a.bom.len()
            && isolated == c.a.nc.iter().cloned().collect(),
        "pin coverage",
    )?;
    for (name, terms) in &nets {
        let expected = c.a.nets.get(name).ok_or("E_PHASE additional net")?;
        let actual = terms.iter().map(|x| x.id.as_str()).collect::<Set<_>>();
        let n = |role: &str| terms.iter().filter(|p| p.role == role).count();
        require(
            terms.len() == expected.len()
                && terms.len() >= 2
                && expected.iter().all(|p| actual.contains(p.as_str()))
                && n("output") <= 1
                && n("source") <= 1
                && (n("ground") == 0 || name == "GND" && n("source") == 1)
                && (n("power") == 0 || name != "GND" && n("source") == 1),
            &format!("ERC or netlist mismatch {name}"),
        )?;
    }
    for (rail, pin) in [
        ("BUS", "JPWR.1"),
        ("GND", "JPWR.2"),
        ("V33", "LA.2"),
        ("VDRV", "LB.2"),
    ] {
        require(
            nets.get(rail)
                .is_some_and(|v| v.iter().any(|p| p.role == "source" && p.id == pin)),
            "rail source",
        )?;
    }
    let connected =
        |net: &str, pin: &str| nets.get(net).is_some_and(|v| v.iter().any(|p| p.id == pin));
    for term in [
        "FF.1", "UMBUS.1", "UMDRV.1", "UMLOG.1", "AIU.7", "AIV.7", "AIW.7", "RCLR.2",
    ] {
        require(connected("CLEAR_N", term), "shared trip")?;
    }
    for phase in ["U", "V", "W"] {
        require(connected("ARMED", &format!("UD{phase}.6")), "enable")?;
        for (polarity, pin) in [("H", 7), ("L", 8)] {
            let prefix = if choice.fast { "SAFE" } else { "IN" };
            require(
                connected(
                    &format!("{prefix}{polarity}{phase}"),
                    &format!("UD{phase}.{pin}"),
                ),
                "interlock",
            )?;
        }
    }
    Ok(())
}
