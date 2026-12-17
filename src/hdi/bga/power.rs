//! Port conditions for shared power and return extraction. A table rating,
//! sensitivity case and absolute ceiling have different meanings.
use super::*;

#[derive(Serialize)]
struct Domain {
    name: String,
    net: String,
    source: [String; 2],
    feed: Vec<String>,
    returns: Vec<String>,
    nominal_v: f64,
    current_a: f64,
    per_feed_max_a: Option<f64>,
    per_return_max_a: Option<f64>,
    basis: String,
}

pub(super) fn conditions(r: &Request, b: &Book, review: &Value, usb: bool, persist: bool) -> V {
    let c = &b.interfaces;
    let m = &c["mcu"];
    let lim = &m["limits"];
    let abs = &lim["absolute_max_ma"];
    let power = &c["power"];
    let ldo = &b.get(text(power, "ldo")?)?.limits;
    let mut groups: Map<String, Vec<String>> = Map::new();
    for ball in m["required"].as_object().ok_or("E_BOOK required")?.keys() {
        groups
            .entry(text(&m["balls"][ball], "name")?.to_owned())
            .or_default()
            .push(format!("U1.{ball}"));
    }
    let pads = |name: &str| {
        groups
            .get(name)
            .cloned()
            .ok_or_else(|| format!("E_BOOK missing {name}"))
    };
    let vss = pads("VSS")?;
    let limit = |k: &str| number(abs, k).map(|v| v * 1e-3);
    let iq = number(ldo, "idle_ground_max_ua")? * 1e-6;
    let max_in = review["input_v"][1].as_f64().ok_or("E_MODEL VIN")?;
    let tol = number(ldo, "output_tolerance")?;
    let min_v = 3.3 * (1. - tol);
    let pull = &b.get(text(&c["spi"], "pullup_mpn")?)?.parameters;
    let low_r = number(pull, "r_ohm")?
        * (1. - number(pull, "tolerance_pct")? / 100.)
        * (1. - 60. * number(pull, "tcr_ppm_per_k")? * 1e-6);
    let pull_a = 3.3 * (1. + tol) / low_r;
    require(
        pull_a <= limit("io_pin")? && 2. * pull_a <= limit("io_total")?,
        "NSS load",
    )?;
    let mut domains = vec![];
    let logic = number(lim, "external_pll_100mhz_3v6_art_off_85c_idd_ma")? * 1e-3;
    let analog = (number(lim, "vdda_adc_ma")? + number(lim, "vdda_pll_ma")?) * 1e-3;
    let ref_a = number(lim, "vref_adc_ma")? * 1e-3;
    let backup = number(lim, "vbat_backup_ua")? * 1e-6;
    let usb_a = if usb { limit("vddusb")? } else { 0. };
    for (name, amps, ret, why) in [
        (
            "VDD",
            logic,
            "VSS",
            "External PLL 100 MHz ART off 3.6 V 85 C table condition, not actual firmware load",
        ),
        (
            "VDDA",
            analog,
            "VSSA",
            "ADC plus PLL sensitivity from distinct table conditions",
        ),
        ("VREF+", ref_a, "VREF-", "ADC reference sensitivity"),
        (
            "VBAT",
            backup,
            "VSS",
            "Backup mode RTC and LSE sensitivity, not normal powered current",
        ),
        (
            "VDDUSB",
            usb_a,
            "VSS",
            if usb {
                "Absolute USB limit sensitivity only"
            } else {
                "VDDUSB also supplies PA11 and PA12 even when USB is unused. High impedance assumed. Quiescent and switching current unknown and omitted."
            },
        ),
    ] {
        domains.push(Domain {
            name: name.into(),
            net: "V33".into(),
            source: ["UR.5".into(), "UR.2".into()],
            feed: pads(name)?,
            returns: pads(ret)?,
            nominal_v: 3.3,
            current_a: amps,
            per_feed_max_a: match name {
                "VDD" => Some(limit("vdd_pin")?),
                "VDDUSB" => Some(limit("vddusb")?),
                _ => None,
            },
            per_return_max_a: if ret == "VSS" {
                Some(limit("vss_pin")?)
            } else {
                None
            },
            basis: why.into(),
        });
    }
    domains.push(Domain {
        name: "NSS".into(),
        net: "V33".into(),
        source: ["UR.5".into(), "UR.2".into()],
        feed: vec!["RP1.1".into(), "RP2.1".into()],
        returns: vss,
        nominal_v: 3.3,
        current_a: pull_a * 2.,
        per_feed_max_a: Some(pull_a),
        per_return_max_a: Some(limit("vss_pin")?),
        basis: "Two NSS outputs sinking simultaneously. External loads high impedance.".into(),
    });
    let i_out: f64 = domains.iter().map(|d| d.current_a).sum();
    require(
        i_out <= limit("vdd_total")?
            && i_out <= limit("vss_total")?
            && i_out <= number(ldo, "rated_ma")? * 1e-3,
        "supply limits",
    )?;
    domains.push(Domain {
        name: "VIN".into(),
        net: "VIN".into(),
        source: ["JPWR.1".into(), "JPWR.2".into()],
        feed: vec!["UR.1".into()],
        returns: vec!["UR.2".into()],
        nominal_v: r.supply_v,
        current_a: i_out + iq,
        per_feed_max_a: None,
        per_return_max_a: None,
        basis: "LDO output demand plus table idle ground current assumption".into(),
    });
    // Only computed port allocations cross the wire here. Supply voltages,
    // rated limits and domain totals remain the exact original inputs.
    let alloc = |x| {
        if persist && x != 0. {
            persisted_excitation(x)
        } else {
            Ok(x)
        }
    };
    let mut loads = vec![];
    for d in &domains {
        if d.current_a == 0. {
            continue;
        }
        // Uniform marginal currents. A sparse transport plan avoids a dense
        // feed x return product and still touches every supply and return.
        let n = d.feed.len();
        let k = d.returns.len();
        for (i, p) in d.feed.iter().enumerate() {
            for (j, g) in d.returns.iter().enumerate() {
                let units = ((i + 1) * k)
                    .min((j + 1) * n)
                    .saturating_sub((i * k).max(j * n));
                if units == 0 {
                    continue;
                }
                let amps = alloc(d.current_a * units as f64 / (k * n) as f64)?;
                loads.push(
                    json!({"source":d.source,"sink":[p,g],"voltage_v":d.nominal_v,"amps":amps}),
                );
            }
        }
    }
    let mut watts = Map::new();
    let ldo_w = (i_out + iq) * max_in - i_out * min_v;
    for pin in ["UR.1", "UR.2", "UR.3", "UR.5"] {
        watts.insert(pin.to_string(), alloc(ldo_w / 4.)?);
    }
    for d in &domains {
        if d.net == "VIN" {
            continue;
        }
        for p in &d.feed {
            watts.insert(
                p.to_owned(),
                alloc(d.current_a * min_v / d.feed.len() as f64)?,
            );
        }
    }
    require(
        (watts.values().sum::<f64>() - (i_out + iq) * max_in).abs() < 1e-9,
        "allocated power",
    )?;
    let basis = if usb {
        "VDDUSB includes PA11/PA12. The 25 mA absolute ceiling is a sensitivity, not an operating point."
    } else {
        "Heterogeneous table scenarios, equal marginal currents on each group. Inactive USB current unknown. Not a worst case."
    };
    Ok(
        json!({"domains":domains,"case":{"basis":basis,"ambient_c":45,"h_w_m2k":10,"pitch_um":500,"plane_refinement":4,
        "loads":loads,"watts":watts,"max_drop_fraction":r.max_drop_fraction,"max_rise_c":30},
        "scope":"Drop against nominal voltage. Static VCAP current not prescribed. PDR_ON and BYPASS_REG are strap inputs. High impedance external loads. Absolute maxima do not establish operation."}),
    )
}
