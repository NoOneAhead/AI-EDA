//! Pin and source binding for the second generation of the I2C peripheral.
//! Keep the shared crystal, RC and geometry inputs, never import the F1 CCR.
use super::*;

const F072: &str = "STM32F072C8T6";

fn read(root: &Path, name: &str, expected: Option<&Value>) -> Res<(Value, String)> {
    let file = root.join(name);
    let body = fs::read_to_string(&file).map_err(|e| format!("E_TIMING {e}"))?;
    let digest = hash(&body);
    require(
        fs::read_to_string(file.with_extension("sha256"))
            .unwrap_or_default()
            .trim()
            == digest
            && expected.is_none_or(|x| x == digest.as_str()),
        "timing card digest",
    )?;
    Ok((
        serde_json::from_str(&body).map_err(|e| format!("E_TIMING {e}"))?,
        digest,
    ))
}

pub(super) fn prepare(b: &Board, book: &mut Book, base: &mut Book) -> Res<bool> {
    if !b.d.parts.iter().any(|p| p.mpn == F072) {
        return Ok(false);
    }
    let chip = part(b, F072)?;
    let root = crate::catalog::root()?;
    let (meta, digest) = read(&root, &format!("timing/{F072}.json"), None)?;
    let load = |folder: &str| {
        let path = format!("{folder}{F072}.json");
        let base = if folder == "mux/" {
            root.join("options")
        } else {
            root.clone()
        };
        read(&base, &path, Some(&meta["files"][&path]))
    };
    let device = crate::catalog::load(F072, false)?;
    let part = &device.raw;
    let card = &device.digest;
    require(
        meta["files"][format!("{F072}.json")] == card.as_str(),
        "F0 catalog identity",
    )?;
    let (mux, _) = load("mux/")?;
    let (caps, _) = load("mux_caps/")?;
    let pkg = chip.package.as_ref().ok_or("E_TIMING MCU package")?;
    let pins = part["pins"].as_array().ok_or("E_TIMING MCU pads")?;
    require(
        meta["schema"] == "TimingDevice/1"
            && meta["id"] == F072
            && caps["id"] == F072
            && mux["id"] == F072
            && part["mpn"] == F072
            && pkg.source["ref"] == format!("catalog:{F072} SHA256 {card}")
            && pkg.sites.len() == 48
            && pins.len() == 48
            && pins.iter().all(|pin| {
                pkg.sites.iter().any(|s| {
                    s.0.parse::<u64>()
                        .ok()
                        .is_some_and(|v| Some(v) == pin["number"].as_u64())
                        && pin["name"] == s.1.as_str()
                })
            })
            && mux["clock"] == json!(["PF0", "PF1"])
            && caps["boot"] == json!(["BOOT0"])
            && meta["supply_pins"]["VDDIO2"] == json!([36])
            && meta["digital_sync_ticks"] == json!([2, 3])
            && meta["analog_filter_ns"] == json!([50, 260])
            && meta["clocks"]["I2C2"] == "PCLK"
            && meta["min_fast_recv_mhz"] == 10
            && meta["pll"]["absolute_period_error_max_ps"].is_null()
            && meta["hse"]["gm_min_ma_v"] == 10
            && caps["i2c_max_hz"] == 400000,
        "F0 pinout, source or clock domain",
    )?;
    let vdd = net(chip, "24")?;
    for n in ["1", "9", "36", "48"] {
        require(
            net(chip, n)? == vdd,
            "F0 clock profile requires common logic rail",
        )?;
    }
    for n in ["8", "23", "35", "47"] {
        require(net(chip, n)? == &b.d.ground, "F0 ground")?;
    }
    let mut extra = Vec::new();
    for name in parse::<Vec<String>>(&book.interfaces["contract"]["extra_caps"])? {
        let pf = number(&book.get(&name)?.parameters, "c_f")? * 1e12;
        if (5.0..=20.0).contains(&pf) {
            extra.push(name);
        }
    }
    let f = &mut book.interfaces;
    require(
        !b.d.parts
            .iter()
            .any(|p| f["controller"]["mpn"] == p.mpn.as_str()),
        "ambiguous clock controller",
    )?;
    f["controller"] = json!({"mpn":F072,"osc_pins":["5","6"],"supply":"24",
        "i2c_pair_options":[["42","43"],["45","46"],["21","22"],["26","27"]]});
    f["synchronized"] = json!({"timing_sha256":digest,"groups":mux["groups"]["i2c"]});
    for (key, tag) in [
        ("device", "f0"),
        ("errata", "ef"),
        ("rcc", "rmf0"),
        ("timing", "an"),
    ] {
        let src = &meta["sources"][tag];
        require(
            text(src, "url")?.starts_with("https://www.st.com/")
                && text(src, "sha256")?.len() == 64,
            "timing provenance",
        )?;
        f["source"][key] = src.clone();
    }
    let hse = &meta["hse"];
    base.interfaces["mcu"] = json!({"mpn":F072,"hse_mhz":[hse["min_mhz"],hse["max_mhz"]],
        "gm_min_ma_v":hse["gm_min_ma_v"],"hse_c_pf":[5,20]});
    let max = meta["clocks"]["fmax_mhz"].clone();
    let k = &mut f["contract"];
    for key in ["max_apb1_mhz", "max_apb2_mhz", "max_hclk_mhz"] {
        k[key] = max.clone();
    }
    k["pll_in_mhz"] = meta["pll"]["input_mhz"].clone();
    k["pll_out_mhz"] = meta["pll"]["output_mhz"].clone();
    k["ft_leak_test_v"] = Value::Null;
    k["scope"] = json!(
        "RM0091 timing counters after internal level detection. No inference of fitted frequency, phase, boot state, duty or edge response."
    );
    k["extra_caps"] = json!(extra);
    let profiles = f["bus"]["profiles"]
        .as_array_mut()
        .ok_or("E_TIMING profiles")?;
    for p in profiles {
        p["pre"] = json!(1);
        p["pll_x"] = json!(4);
        p["hpre"] = json!(1);
        p["ppre1"] = json!(1);
        let obj = p.as_object_mut().ok_or("E_TIMING pullup")?;
        obj.remove("duty");
        obj.remove("ccr");
    }
    Ok(true)
}

pub(super) fn bus(f: &Value, pins: [&str; 2]) -> V {
    let names = match pins {
        ["21", "22"] => ["PB10", "PB11"],
        ["26", "27"] => ["PB13", "PB14"],
        ["42", "43"] => ["PB6", "PB7"],
        ["45", "46"] => ["PB8", "PB9"],
        _ => return Err("E_TIMING I2C pins".into()),
    };
    let sets = f["synchronized"]["groups"]
        .as_array()
        .ok_or("E_TIMING pin group")?;
    let af = one(
        sets.iter().filter(|v| v["pins"] == json!(names)),
        "F0 alternate function",
    )?;
    let unit = text(af, "unit")?;
    require(matches!(unit, "I2C1" | "I2C2"), "F0 peripheral")?;
    Ok(
        json!({"mux":af,"kernel":if unit=="I2C1"{"SYSCLK"}else{"PCLK"},
        "timing_sha256":f["synchronized"]["timing_sha256"]}),
    )
}
