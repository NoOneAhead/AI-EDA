use super::*;
// Offline stimulus records carry both the hardware scan order and the
// transmitted channel identity. A single constant level cannot identify gain.
pub fn inspect(a: &V, p: &V, rows: &V) -> Res<V> {
    let n = list(&a["adc"]["scan"]).len();
    let mut findings = Set::new();
    let mut prev = None;
    let mut f = vec![vec![]; n];
    ensure(
        (2..=4096).contains(&list(rows).len()),
        "capture needs 2..4096 frames",
    )?;
    for row in list(rows) {
        let seq = row["seq"]
            .as_u64()
            .filter(|x| *x < 1 << 48)
            .ok_or("E_SYSTEM seq")?;
        let t = row["time_s"].as_f64().ok_or("E_SYSTEM time")?;
        if let Some((last, time)) = prev {
            ensure(seq > last && t > time, "sequence monotone")?;
            if seq > last + 1 {
                findings.insert("loss");
            }
            if ((t - time) * num(&p["sps"]) / (seq - last) as f64 - 1.).abs() > 0.01 {
                findings.insert("clock");
            }
        }
        prev = Some((seq, t));
        ensure(list(&row["samples"]).len() == n, "sample count")?;
        for (rank, y) in list(&row["samples"]).iter().enumerate() {
            let ch = y["channel"]
                .as_u64()
                .filter(|x| *x < n as u64)
                .ok_or("E_SYSTEM channel")? as usize;
            if y["pad"] != a["adc"]["scan"][rank]["pin"] {
                findings.insert("order");
            }
            if Some(ch as u64) != a["adc"]["scan"][rank]["channel"].as_u64() {
                findings.insert("swap");
                continue;
            }
            ensure(
                numeric(&y["vin"], 0., 3.3) && numeric(&y["code"], 0., 4095.),
                "capture range",
            )?;
            if let Some(first) = y.get("first_code") {
                ensure(numeric(first, 0., 4095.), "first code")?;
                if (num(first) - num(&y["code"])).abs() > 4. {
                    findings.insert("acquisition");
                }
            }
            f[ch].push((
                num(&y["vin"]) - 1.65,
                num(&y["code"]) * num(&a["adc"]["lsb_v"]),
            ));
        }
    }
    let mut fits = vec![];
    let mut shifts = vec![];
    for data in f {
        let count = data.len() as f64;
        let u = data.iter().map(|q| q.0).sum::<f64>() / count;
        let v = data.iter().map(|q| q.1).sum::<f64>() / count;
        let xx = data.iter().map(|q| (q.0 - u).powi(2)).sum::<f64>();
        if xx < 1e-6 {
            fits.push(V::Null);
            continue;
        }
        let gain = data.iter().map(|q| (q.0 - u) * (q.1 - v)).sum::<f64>() / xx;
        let shift = v - gain * u - num(&a["adc"]["chain"]["dc_v"]);
        if (gain - num(&a["adc"]["chain"]["gain"])).abs() > 0.03 {
            findings.insert("gain");
        }
        shifts.push(shift);
        fits.push(json!({"gain":gain,"offset_v":shift}));
    }
    if shifts.len() == n && (shifts.iter().all(|x| *x > 0.01) || shifts.iter().all(|x| *x < -0.01))
    {
        findings.insert("bias");
    }
    Ok(
        json!({"findings":findings,"calibration":fits,"missing_fit":n-shifts.len(),"evidence":"provided offline records, shared offset and gain symptoms are not unique causes","action":"check wiring and scan metadata before adjusting gain. Compare VREF to VDDA and repeat acquisition with longer tracking."}),
    )
}

pub fn schedule(r: &V, fixture: &V) -> Res<V> {
    let mut frames = vec![];
    let mut channels = vec![];
    let p = &r["product"];
    let d = &r["analysis"]["adc"];
    let scan = list(&d["scan"]);
    for row in scan {
        let i = row["channel"].as_u64().unwrap();
        channels.push(json!({"logical":i,"physical":r["fw"]["adc"][i as usize]["channel"],"dma_slot":row["rank"],"field":i,"input":fixture["access"][format!("IN{i}")],"sample":fixture["access"][format!("ADC{i}")],"adc":row["pin"],"rank":row["rank"],"expected_steady_v":d["chain"]["range_v"],"stimulus_ohm":p["input"]["source_ohm"]}))
    }
    for seq in 0..16 {
        let mut readings = vec![];
        for row in scan {
            let i = row["channel"].as_u64().ok_or("E_SYSTEM missing channel")? as usize;
            let vin = num(&p["input"]["bias_v"])
                + num(&p["input"]["peak_v"]) * (((seq + i) % 3) as f64 - 1.);
            let y = num(&d["chain"]["dc_v"])
                + num(&d["chain"]["gain"]) * (vin - num(&p["input"]["bias_v"]));
            readings.push(json!({"channel":i,"pad":row["pin"],"vin":vin,"code":(y/num(&d["lsb_v"])).round().clamp(0.,4095.) as u32}));
        }
        frames.push(json!({"seq":seq,"time_s":seq as f64/num(&p["sps"]),"samples":readings}))
    }
    let frames = V::Array(frames);
    let diagnosis = inspect(&r["analysis"], p, &frames)?;
    Ok(
        json!({"schema":"scanner-lab/1","evidence":"synthetic steady plateaus, each independently settled. Logical sample timestamps exclude dwell, no physical timing evidence.","channels":channels,"adc":r["fw"]["sampling"],"reference":["VREF","VCC","GND"],"precondition":"separate steady stimuli after bias and filter settle, synchronized scan and frame capture. Hardware execution blocked.","waveform_protocol":"experiment import / replay / spectrum","limits":p["limits"],"frames":frames,"diagnosis":diagnosis,"calibration_record":null,"hardware_verified":false}),
    )
}
