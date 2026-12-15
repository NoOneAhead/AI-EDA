//! The two vendors use different bus names. Match signal functions before
//! assigning balls, never rank or pair by package coordinates.
use super::*;
fn signal(s: &str) -> Option<String> {
    if let Some(p) = s.strip_prefix("DDR_") {
        let n = match p {
            "DQM0" => "DM0",
            "DQM1" => "DM1",
            "DQSn0" => "DQS0_N",
            "DQSn1" => "DQS1_N",
            "CSn0" => "CS_N",
            "A14" | "A15" | "VREF" | "VTP" => return None,
            _ if p.starts_with('D') && p[1..].parse::<u8>().is_ok() => {
                return Some(format!("DQ{}", &p[1..]));
            }
            _ => return Some(p.replace('n', "_N")),
        };
        return Some(n.into());
    }
    None
}
fn memory(s: &str) -> Option<String> {
    match s {
        "VDD" | "VDDQ" => Some("VDDR".into()),
        "VSS" | "VSSQ" => Some("GND".into()),
        "VREFCA" | "VREFDQ" => Some("REF_DDR".into()),
        "ZQ" => Some("ZQ".into()),
        "NC" | "NF" | "RFU" => None,
        _ => Some(
            s.replace('#', "_N")
                .replace("LDQS", "DQS0")
                .replace("UDQS", "DQS1")
                .replace("LDM", "DM0")
                .replace("UDM", "DM1"),
        ),
    }
}
pub(super) fn rail(n: &str) -> Option<&'static str> {
    Some(match n {
        "VDDS_DDR" => "VDDR",
        "VDD_CORE" => "CORE",
        "VDD_MPU" | "VDD_MPU_MON" => "MPU",
        "VSS" | "VSSA_USB" | "VSS_RTC" | "VSS_OSC" | "VSSA_ADC" | "VDDA_ADC" => "GND",
        "VDDS_RTC" | "VDDS" => "V18",
        s if s.starts_with("VDDSHV") || s.starts_with("VDDA3P3V_USB") => "V33",
        "VDDS_SRAM_CORE_BG" | "VDDS_SRAM_MPU_BB" | "VDDS_PLL_DDR" | "VDDS_PLL_CORE_LCD"
        | "VDDS_PLL_MPU" | "VDDS_OSC" | "VDDA1P8V_USB0" | "VDDA1P8V_USB1" => "A18",
        _ => return None,
    })
}
fn processor(s: &str, role: &mut String) -> Option<String> {
    if let Some(n) = rail(s) {
        if s == "VDDA_ADC" {
            *role = "ground".into();
        }
        return Some(n.into());
    }
    if let Some(n) = signal(s) {
        return Some(n);
    }
    let (n, r) = match s {
        "DDR_VTP" => ("VTP", "input"),
        "DDR_VREF" => ("REF_DDR", "input"),
        "RTC_KALDO_ENn" | "VREFP" | "VREFN" => ("GND", "input"),
        "RTC_PWRONRSTn" => ("RTC_POR_N", "input"),
        "PWRONRSTn" => ("POR_N", "input"),
        "PMIC_POWER_EN" => ("PWR_EN", "output"),
        "EXT_WAKEUP" => ("WAKE_N", "input"),
        "EXTINTn" => ("INT_N", "input"),
        "WARMRSTn" => ("WARM_N", "signal"),
        "XTALIN" => ("OSC24", "input"),
        "I2C0_SCL" => ("SCL", "signal"),
        "I2C0_SDA" => ("SDA", "signal"),
        "TCK" | "TDI" | "TMS" | "UART0_RXD" => (s, "input"),
        "TDO" | "UART0_TXD" => (s, "output"),
        "TRSTn" => ("TRST_N", "input"),
        "EMU0" | "EMU1" => (s, "signal"),
        t if t.starts_with("CAP_V") => (t, "source"),
        t if t.starts_with("AIN") => ("GND", "input"),
        _ => {
            if let Some(i) = s.strip_prefix("LCD_DATA") {
                *role = "input".into();
                return Some(format!("BOOT{i}"));
            }
            return None;
        }
    };
    *role = r.into();
    Some(n.into())
}
pub(super) fn bind(g: &mut Design, r: &Request, b: &Book) -> Res<()> {
    let mut expected = Set::new();
    for (id, key) in [("U1", "mpu"), ("U2", "ddr")] {
        let chip = &b.interfaces[key];
        let mut p: Package = parse(&chip["package"])?;
        let mut bind = Map::new();
        let mut seen = Set::new();
        require(
            p.sites.len() == parse::<usize>(&chip["ball_count"])?,
            "incomplete ball list",
        )?;
        let mut bus = Set::new();
        for (ball, name, role, _, _) in &mut p.sites {
            let terminal = format!("{id}.{ball}");
            let e = &chip["balls"][&*ball];
            require(
                e["name"] == *name && e["role"] == *role,
                "inconsistent ball evidence",
            )?;
            let net = if id == "U1" {
                processor(name, role)
            } else if role != "nc" {
                memory(name)
            } else {
                None
            };
            let needed = chip["required"].get(&*ball);
            require(
                needed.is_none_or(|v| v == name && net.is_some()),
                &format!("unresolved ball {terminal}:{name}"),
            )?;
            let highspeed = if id == "U1" {
                signal(name).is_some()
            } else {
                net.as_ref()
                    .is_some_and(|n| !matches!(n.as_str(), "REF_DDR" | "ZQ" | "GND" | "VDDR"))
            };
            if let Some(n) = net {
                if highspeed {
                    require(bus.insert(n.clone()), "duplicate DDR function")?;
                }
                let lane = matches!(
                    n.as_str(),
                    "DQ0" | "DQ1" | "DQ2" | "DQ3" | "DQS0" | "DQS0_N"
                );
                let keep = r.complete()
                    || if matches!(n.as_str(), "GND" | "VDDR") {
                        let native =
                            matches!(name.as_str(), "VSS" | "VSSQ" | "VDDS_DDR" | "VDD" | "VDDQ");
                        native
                            && (r.coupon.as_ref().is_some_and(|f| {
                                f.starts_with("power") || f.starts_with("terminated")
                            }) || seen.insert(n.clone()))
                    } else {
                        highspeed
                            && (!r.coupon.as_ref().is_some_and(|f| f.starts_with("lane")) || lane)
                    };
                if keep {
                    if highspeed {
                        g.interfaces.insert(format!("{id}.{n}"), terminal.clone());
                    }
                    g.interfaces
                        .entry(format!("{id}.{name}"))
                        .or_insert_with(|| terminal.clone());
                    bind.insert(ball.clone(), n.clone());
                    g.a.nets.entry(n).or_default().push(terminal);
                    continue;
                }
            }
            g.a.nc.push(terminal);
            if role != "nc" {
                *role = "unused".into();
            }
        }
        if id == "U1" {
            expected = bus;
        } else {
            require(bus == expected && bus.len() == 48, "unmatched x16 bus")?;
        }
        let mpn = text(chip, "mpn")?;
        g.a.bom.insert(id.into(), mpn.into());
        g.a.parts
            .push(json!({"id":id,"mpn":mpn,"bind":bind,"package":p}));
    }
    Ok(())
}
fn lanes(i: usize) -> Vec<String> {
    let mut data = (8 * i..8 * i + 8)
        .map(|n| format!("DQ{n}"))
        .collect::<Vec<_>>();
    data.push(format!("DM{i}"));
    data
}
pub(super) fn board(g: &Design, r: &Request) -> V {
    let mut pairs = Vec::new();
    let mut diff = Vec::new();
    for p in ["CK", "DQS0", "DQS1"] {
        if !g.a.nets.contains_key(p) {
            continue;
        }
        let neg = format!("{p}_N");
        let mut v = json!({"nets":[p,neg],"pins":[[g.endpoint("U1",p)?,g.endpoint("U1",&neg)?],[g.endpoint("U2",p)?,g.endpoint("U2",&neg)?]],
    "pitch":300,"via_pitch_um":800,"transitions":2,"stitch":2400,"reference":2,"skew":127,"free":8000});
        if r.terminated() && p == "CK" {
            v["max_stub_um"] = json!(12700);
            v["stub_skew_um"] = json!(127);
        }
        diff.push(v);
    }
    if r.strict() {
        for i in 0..2 {
            let signals = lanes(i)
                .into_iter()
                .filter(|n| g.a.nets.contains_key(n))
                .collect::<Vec<_>>();
            for (j, n) in signals.iter().enumerate() {
                pairs.push(json!([n, format!("DQS{i}"), 635]));
                for peer in &signals[..j] {
                    pairs.push(json!([n, peer, 635]));
                }
            }
        }
    }
    let mut parts = g.a.parts.clone();
    for p in &mut parts {
        p["at"] = json!([0, 0]);
    }
    let dielectric = match r.stack() {
        "initial" => [65, 160, 180, 646, 180, 160, 65],
        "symmetric" => [65, 138, 138, 774, 138, 138, 65],
        _ => [65, 138, 138, 85, 880, 85, 65],
    };
    let mut planes = json!({"2":"GND","4":"VDDR","7":"GND"});
    if r.stack() == "symmetric" {
        planes["5"] = json!("GND");
    }
    Ok(
        json!({"size":r.size_um,"process":"ML","line":110,"gap":104,"grid":100,"copper":vec![18;8],"dielectric":dielectric,"ground":"GND","planes":planes,
  "budget":30000,"strategy":"center","through_um":[254,214,460],"min_finished_um":200,
  "parts":parts,"pairs":pairs,"coupled":diff}),
    )
}
pub(super) fn constraints(b: &Board, r: &Request) -> V {
    let mut length = Map::new();
    for (n, ps) in &b.nets {
        if ps.len() > 3 {
            continue;
        }
        let f = |id: &str| {
            ps.iter()
                .map(|&i| &b.pins[i])
                .find(|p| p.id.starts_with(id))
        };
        if let (Some(u), Some(v)) = (f("U1."), f("U2.")) {
            let Pt(dx, dy) = u.at.minus(v.at);
            if n != "RESET_N" && n != "GND" && n != "VDDR" && n != "REF_DDR" {
                length.insert(n.clone(), dx.abs() + dy.abs());
            }
        }
    }
    let mut addr = length.clone();
    let mut bytes = vec![];
    for i in 0..2 {
        let mut signals = lanes(i);
        signals.extend([format!("DQS{i}"), format!("DQS{i}_N")]);
        let Some(max) = signals.iter().filter_map(|k| addr.remove(k)).max() else {
            continue;
        };
        signals.retain(|s| length.contains_key(s));
        bytes.push(json!({"signals":signals,"longest_manhattan_um":max,"max_data_spread_um":635,"max_dqs_skew_um":127,"max_data_to_dqs_um":635,"max_data_to_dqs_ps":r.max_byte_skew_ps}));
    }
    Ok(
        json!({"status":"pending_route","basis":"SPRS717L Tables 7-68,7-69","manhattan_um":length,"byte_groups":bytes,
 "clock_address":{"signals":addr.keys().collect::<Vec<_>>(),"caclm_um":addr.values().max().map(|v|v+7620),"tolerance_um":1270,"branch_as_um":1778,"termination_at_um":12700,"max_ck_branch_skew_um":127},
 "center_spacing_widths":{"same_class_data":3,"other":4,"allow_min_length_um":31750},
 "must_review":["ground and VDDR continuity","class spacing and length envelopes","byte spread and both differential legs","ODT and external termination","stub topology","return transitions","coupled impedance and flight time"]}),
    )
}
