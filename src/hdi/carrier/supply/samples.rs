//! DC and thermal stress samples. No row represents a guaranteed operating
//! current, in particular a datasheet maximum is only used at its stated scope.
use super::*;

pub(super) struct Trial {
    pub tag: String,
    pub idx: usize,
    pub core_ma: f64,
    analog_ma: Option<f64>,
    output_ma: f64,
}
impl Trial {
    pub fn new(tag: &str, idx: usize, core_ma: f64) -> Self {
        Self {
            tag: tag.into(),
            idx,
            core_ma,
            analog_ma: None,
            output_ma: 0.,
        }
    }
}

pub(super) fn trials(ctrl: &Value, groups: &Value, core: f64) -> Res<Vec<Trial>> {
    let mut out = vec![
        Trial::new("declared_low", 0, core),
        Trial::new("declared_high", 1, core),
    ];
    let flash: Vec<f64> = parse(&ctrl["flash_ma"])?;
    if !profile::separate(ctrl) {
        require(flash.len() == 6, "legacy flash samples")?;
        out.push(Trial::new("flash_48_stress", 1, flash[4]));
        out.push(Trial::new("flash_72_stress", 1, flash[5]));
        return Ok(out);
    }
    let freq: Vec<u32> = parse(&ctrl["flash_hclk_mhz"])?;
    let analog: Vec<f64> = parse(&ctrl["analog_ua"])?;
    let target: u32 = parse(&ctrl["stress_hclk_mhz"])?;
    require(
        freq.len() == flash.len() && analog.len() == flash.len() && freq.contains(&target),
        "inconsistent flash samples",
    )?;
    let outputs = groups["outputs"]
        .as_array()
        .ok_or("E_SUPPLY IO groups")?
        .len();
    for ((f, idd), ua) in freq.into_iter().zip(flash).zip(analog) {
        let a = ua * 1e-3;
        require(f > 0 && idd > 0. && a > 0., "invalid characterization")?;
        let mut trial = Trial::new(&format!("bypass_{f}_stress"), 1, idd + a);
        trial.analog_ma = Some(a);
        out.push(trial);
        if f == target {
            let io = number(ctrl, "io_source_test_ma")?;
            let start = number(&ctrl["hse"], "startup_max_ma")?;
            require(io > 0. && start > 0., "pressure inputs")?;
            out.push(Trial {
                tag: format!("io_hse_{f}_stress"),
                idx: 1,
                core_ma: idd + a + start + outputs as f64 * io,
                analog_ma: Some(a),
                output_ma: io,
            });
        }
    }
    Ok(out)
}

// Rebuild only the MCU's loads. Header draws and pull resistors are kept.
// IDD includes VDDIO2. Only IDDA and the explicit source test are additive.
pub(super) fn assign(
    t: &Trial,
    g: &Value,
    q: &mut Value,
    loads: &mut Vec<Value>,
    vmax: f64,
) -> Res<()> {
    let prefix = format!("{}.", text(g, "controller")?);
    let pairs = &g["pairs"];
    let source = loads[1]["source"].clone();
    let voltage = number(&loads[1], "voltage_v")?;
    let sinks = g["sink_samples"]
        .as_object()
        .ok_or("E_SUPPLY sink returns")?;
    let mut visited = Set::new();
    for row in loads.iter_mut().skip(1) {
        let feed = row["sink"][0].as_str().ok_or("E_SUPPLY load pin")?;
        if let Some(sample) = sinks.get(feed) {
            require(
                row["source"] == source && visited.insert(feed.to_owned()),
                "invalid pull source",
            )?;
            row["sink"][1] = sample["return"].clone();
        }
    }
    require(visited.len() == sinks.len(), "missing low-state load")?;
    let mut prior = 0.;
    for row in loads.iter().skip(1) {
        if row["sink"][0]
            .as_str()
            .is_some_and(|p| p.starts_with(&prefix))
        {
            require(
                row["source"] == source && row["voltage_v"] == voltage,
                "MCU attached to different rail",
            )?;
            prior += number(row, "amps")? * 1e3;
        }
    }
    require(
        (prior - t.core_ma).abs() < 1e-7,
        "declared MCU pressure changed",
    )?;
    loads.retain(|row| {
        !row["sink"][0]
            .as_str()
            .is_some_and(|p| p.starts_with(&prefix))
    });
    let watts = q["watts"].as_object_mut().ok_or("E_SUPPLY thermal map")?;
    watts.retain(|pin, _| !pin.starts_with(&prefix));
    let mut sum = 0.;
    let mut add = |feed: &str, ret: &str, ma: f64| -> Res<()> {
        require(ma.is_finite() && ma > 0., "invalid bank pressure")?;
        let amps = ma * 1e-3;
        loads.push(json!({"source":source,"sink":[feed,ret],"amps":amps,"voltage_v":voltage}));
        let w = watts.get(feed).and_then(Value::as_f64).unwrap_or(0.);
        watts.insert(feed.to_owned(), json!(w + amps * vmax));
        sum += ma;
        Ok(())
    };
    let outputs = g["outputs"].as_array().ok_or("E_SUPPLY outputs")?;
    let analog = t.analog_ma.unwrap_or(t.core_ma / 4.);
    let digital = (t.core_ma - analog - outputs.len() as f64 * t.output_ma) / 3.;
    for bank in ["VDD_1", "VDD_2", "VDDIO2", "VDDA"] {
        let [p, r]: [String; 2] = parse(&pairs[bank])?;
        add(&p, &r, if bank == "VDDA" { analog } else { digital })?;
    }
    if t.output_ma > 0. {
        for row in outputs {
            add(text(row, "feed_sample")?, text(row, "return")?, t.output_ma)?;
        }
    }
    require((sum - t.core_ma).abs() < 1e-8, "MCU current accounting")
}

pub(super) fn basis(t: &Trial, ground_ua: f64) -> String {
    let assignment = if t.output_ma > 0. {
        "Mixed pressure: HSE-bypass flash IDD plus IDDA, crystal startup current added to digital bank and each push-pull source test returned via its own header. Not a concurrent specified state."
    } else if t.analog_ma.is_some() {
        "HSE-bypass flash IDD distributed over VDD_1, VDD_2 and VDDIO2, plus IDDA. Characterization only. Not a crystal workload."
    } else {
        "Equal shares over VDD_1, VDD_2, VDDIO2 and VDDA. No assumed active VBAT draw."
    };
    format!(
        "Pressure {}: MCU {}mA. {assignment} Ground {ground_ua}uA sensitivity. Low rail voltage and high source power envelopes are separate. Load heat assigned to supply pins, including external source tests. No guarantee of actual current, energy balance or transient behavior.",
        t.tag, t.core_ma
    )
}
