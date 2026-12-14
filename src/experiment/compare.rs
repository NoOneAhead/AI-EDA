//! Pair contracts are checked before scoring. No automatic time warp or outlier removal.
use super::*;
fn differences(a: &Value, b: &Value) -> Vec<String> {
    let mut bad = vec![];
    for k in [
        "revision", "job", "cam", "assembly", "serial", "lot", "variant", "dft", "source", "bom",
    ] {
        let x = &a["provenance"]["dut"][k];
        let y = &b["provenance"]["dut"][k];
        if x != y || x.is_null() && k != "job" {
            bad.push(format!("dut.{k}"))
        }
    }
    let ca = &a["conditions"];
    let cb = &b["conditions"];
    let mut keys = BTreeSet::from([
        "stimulus",
        "load_ohm",
        "reference",
        "temp_c",
        "probe_load",
        "window_s",
        "model_scope",
    ]);
    keys.extend(entries(ca).chain(entries(cb)).map(|(k, _)| k.as_str()));
    for k in keys {
        if ca[k] != cb[k] || ca[k].is_null() || ca[k] == "" {
            bad.push(format!("conditions.{k}"))
        }
    }
    bad
}
fn response(q: &Value) -> Res<Value> {
    let data = list(&q["points"]);
    check(data.len() >= 2, "two or more frequency rows")?;
    let mut last = None;
    let mut fc = None;
    let mut levels = vec![];
    let mut threshold = 0.;
    for row in data {
        let f = positive(&row["hz"])?;
        let x = positive(&row["input"])?;
        let y = num(&row["output"])?;
        let g = y / x;
        let sigma = (positive(&row["sigma_out"])? / x).hypot(g * positive(&row["sigma_in"])? / x);
        if let Some((prev, a)) = last {
            check(f > prev, "increasing frequency required")?;
            if fc.is_none() && a > threshold && g.abs() <= threshold {
                fc = Some(f64::exp(
                    f64::ln(prev) + f64::ln(f / prev) * (a - threshold) / (a - g.abs()),
                ))
            }
        } else {
            threshold = g.abs() / 2f64.sqrt()
        }
        last = Some((f, g.abs()));
        levels.push(json!({"hz":f,"gain":g,"sigma":sigma,"phase_deg":row["phase_deg"]}))
    }
    Ok(compact(
        json!({"cutoff_hz":fc,"low_gain":levels[0],"points":levels,"uncertainty":"independent amplitude RSS, log-frequency interpolated first -3dB crossing relative to first point"}),
        q,
        &["points"],
    ))
}
fn cohort(q: &Value) -> Res<Value> {
    let mut groups: BTreeMap<String, Vec<f64>> = BTreeMap::new();
    let mut ids = BTreeSet::new();
    let by = text(&q["by"])?;
    check(
        matches!(by, "serial" | "lot" | "variant" | "revision"),
        "group",
    )?;
    let mut baseline = None;
    for name in list(&q["records"]) {
        let (key, r) = wave::open(local(name)?)?;
        check(ids.insert(key), "duplicate capture")?;
        let channel = text(&q["channel"])?;
        let i = wave::channel(&r, channel)?;
        let signature = json!([
            r["conditions"],
            r["channels"][i],
            r["evidence_source"],
            r["provenance"]["dut"]["revision"]
        ]);
        check(
            baseline.get_or_insert(signature.clone()) == &signature,
            "incompatible cohort",
        )?;
        groups
            .entry(text(&r["provenance"]["dut"][by])?.to_owned())
            .or_default()
            .push(num(&r["index"]["metrics"][channel][text(&q["metric"])?])?)
    }
    check(!ids.is_empty(), "empty cohort")?;
    let mut rows = json!({});
    for (k, g) in groups {
        let mean = g.iter().sum::<f64>() / g.len() as f64;
        rows[k] = json!({"n":g.len(),"mean":mean,"population_std":(g.iter().map(|x|(x-mean).powi(2)).sum::<f64>()/g.len() as f64).sqrt()})
    }
    Ok(
        json!({"groups":rows,"provenance":ids,"validation_scope":"descriptive only; same design, conditions, origin and channel"}),
    )
}
fn html(points: &[Value], summary: &Value) -> Res<String> {
    let mut html = String::from(
        "<!doctype html><html lang=zh><meta charset=utf-8><title>AI-EDA · 实验审查</title><style>body{background:#101b29;color:#e9f1f9;max-width:1080px;margin:4rem auto;font:16px system-ui}svg{width:100%;background:#15273a}pre{white-space:pre-wrap;overflow-wrap:anywhere}small{color:#92e2d8}</style><h1>AI-EDA · 离线实验审查</h1><small>仅为输入数据与模型的比较，设备、校准和接触未经实物复验。</small>",
    );
    for (name, keys) in [
        ("叠加 · 青色预测 / 橙色观测", vec!["expected", "observed"]),
        ("残差 · 观测减预测", vec!["error"]),
    ] {
        let mut lo = f64::INFINITY;
        let mut hi = f64::NEG_INFINITY;
        for row in points {
            for &key in &keys {
                let y = num(&row[key])?;
                lo = lo.min(y);
                hi = hi.max(y)
            }
        }
        html.push_str(&format!("<h2>{name}</h2><p>{lo:.6} … {hi:.6} · {} 个原始比较点，横轴为序号</p><svg viewBox=\"0 0 1000 220\">",points.len()));
        for (k, color) in keys.into_iter().zip(["#54ded2", "#ffad6b"]) {
            html.push_str(&format!(
                "<polyline stroke=\"{color}\" stroke-width=\"2\" fill=\"none\" points=\""
            ));
            for (i, row) in points.iter().enumerate() {
                html.push_str(&format!(
                    "{:.3},{:.3} ",
                    10. + 980. * i as f64 / (points.len() - 1).max(1) as f64,
                    210. - 200. * (num(&row[k])? - lo) / (hi - lo).max(1e-30)
                ))
            }
            html.push_str("\"/>")
        }
        html.push_str("</svg>")
    }
    html.push_str("<pre>");
    html.push_str(
        &serde_json::to_string_pretty(summary)
            .map_err(err)?
            .replace('&', "&amp;")
            .replace('<', "&lt;")
            .replace('>', "&gt;"),
    );
    html.push_str("</pre></html>");
    Ok(html)
}

pub(super) fn run(q: &Value) -> Res<Value> {
    if q["op"] == "cohort" {
        return cohort(q);
    }
    if q["op"] == "response" {
        return response(q);
    }
    let (pk, p) = record(local(&q["prediction"])?)?;
    let path = local(&q["observation"])?;
    let (ok, o) = wave::open(path)?;
    check(p["kind"] == "prediction", "prediction required")?;
    let mut bad = differences(&p, &o);
    let axis = o["axis"].as_str().unwrap_or("time_s");
    let field = if axis == "frequency_hz" {
        "frequency_hz"
    } else {
        "window_s"
    };
    let endpoints = if axis == "frequency_hz" {
        ["start_hz", "end_hz"]
    } else {
        ["start_s", "end_s"]
    };
    for (i, key) in endpoints.iter().enumerate() {
        if o["conditions"][field][i]
            .as_f64()
            .zip(o["index"][*key].as_f64())
            .is_none_or(|(x, y)| (x - y).abs() > 1e-10 * x.abs().max(1.))
        {
            bad.push(format!("observed.{field}[{i}]"))
        }
    }
    if o["index"]["gaps"].as_u64().is_some_and(|n| n > 0) && axis == "time_s" {
        bad.push("missing_samples".into())
    }
    if o["conditions"]["load_ohm"].as_f64().is_none_or(|x| x <= 0.)
        || !o["conditions"]["temp_c"].is_number()
    {
        bad.push("invalid_load_or_temperature".into())
    }

    let mut rows = vec![];
    let mut offset = Value::Null;
    let unit = text(&q["unit"])?;
    let channel = |id: &str, bad: &mut Vec<String>| -> Res<f64> {
        let i = wave::channel(&o, id)?;
        let ch = &o["channels"][i];
        if ch["unit"] != unit {
            bad.push(format!("unit.{id}"))
        }
        if o["index"]["metrics"][id]["clipped_samples"] != 0 {
            bad.push(format!("range.{id}"))
        }
        positive(&ch["sigma"])
    };
    if let Some(k) = q.get("channel") {
        let id = text(k)?;
        let sigma = channel(id, &mut bad)?;
        let a = if let Some(pointer) = q.get("series") {
            p.pointer(text(pointer)?)
                .ok_or("E_LAB prediction pointer")?
        } else {
            &p["result"]["waveform"]
        };
        let samples = list(a);
        let len = o["index"]["samples"].as_u64().ok_or("E_LAB length")? as usize;
        if samples.len() != len {
            bad.push("length".into())
        } else {
            let data = wave::window(path, &o, 0, len)?;
            let ix = wave::channel(&o, id)? + 1;
            let col = q["column"].as_u64().unwrap_or(1) as usize;
            let delay = data[0][0] - num(&samples[0][0])?;
            offset = json!(delay);
            for (pair, row) in samples.iter().zip(data) {
                if (num(&pair[0])? - row[0]).abs() > 1e-10 * num(&pair[0])?.abs().max(1.) {
                    bad.push("time_or_frequency_axis".into());
                    break;
                }
                rows.push((id, num(&pair[col])?, row[ix], sigma))
            }
        }
    } else {
        for x in list(&q["pairs"]) {
            let id = text(&x["channel"])?;
            let sigma = channel(id, &mut bad)?;
            let key = text(&x["metric"])?;
            let ch = &o["channels"][wave::channel(&o, id)?];

            if !key.starts_with('/')
                && p["metrics"].get(key).is_some()
                && [
                    "VIN", "VCC", "IN", "OUT", "VREF", "REF", "GND", "V33", "bias",
                ]
                .contains(&key)
                && (unit != "V" || ch["net"] != if key == "bias" { "OUT" } else { key })
            {
                bad.push(format!("mapping.{id}"))
            }
            let expected = if key.starts_with('/') {
                p.pointer(key).ok_or("E_LAB metric pointer")?
            } else {
                &p["metrics"][key]
            };
            let metric = x["stat"].as_str().unwrap_or("mean");
            rows.push((
                id,
                num(expected)?,
                num(&o["index"]["metrics"][id][metric])?,
                sigma,
            ))
        }
    }

    if !bad.is_empty() {
        return Ok(
            json!({"status":"incomparable","reasons":bad,"time_or_frequency_offset":offset,"provenance":[pk,ok]}),
        );
    }
    check(!rows.is_empty(), "empty comparison")?;
    let floor = n(q, "relative_floor", 1e-12)?;
    let model = n(q, "model_sigma", 0.)?;
    check(floor >= 0. && model >= 0., "error floor")?;
    let mut points = vec![];
    let mut hist = [0; 5];
    let mut mae = 0.;
    let mut mse = 0.;
    let mut max = 0f64;
    let mut worst = 0f64;
    for (id, x, y, u) in rows {
        let e = if unit == "deg" {
            (y - x + 180.).rem_euclid(360.) - 180.
        } else {
            y - x
        };
        let sigma = u.hypot(model);
        let z = e / sigma;
        hist[[-3., -1., 1., 3.].partition_point(|x| *x <= z)] += 1;
        worst = worst.max(z.abs());
        max = max.max(e.abs());
        mae += e.abs();
        mse += e * e;
        points.push(json!({"channel":id,"expected":x,"observed":y,"error":e,"absolute":e.abs(),"relative":(unit!="deg"&&x.abs()>floor.max(sigma)).then(||e/x.abs()),"two_sigma":[e-2.*sigma,e+2.*sigma],"z":z}))
    }
    let len = points.len() as f64;
    let mut r = json!({"kind":"comparison","status":if worst>3.{"deviation"}else{"within_screen"},"unit":unit,"points":points,"count":points.len(),"mae":mae/len,"rmse":(mse/len).sqrt(),"max_abs":max,"worst_sigma":worst,"z_bins_at_minus3_minus1_1_3":hist,"axis_offset":offset,"provenance":{"prediction":pk,"observation":ok,"dut":o["provenance"]["dut"],"raw":o["raw_sha256"]},"evidence_source":o["evidence_source"],"conditions":o["conditions"],"uncertainty":"sensor and specified model sigma in quadrature, no correlation or averaging credit","validation_scope":"conditional three-sigma residual screen only"});
    if q["op"] == "report" || q.get("out").is_some() {
        let dst = local(&q["out"])?;
        let tmp = review::stage3(dst)?;
        let doc = html(&points, &compact(r.clone(), &json!({}), &["points"]))?;
        fs::write(tmp.join("review.html"), &doc).map_err(err)?;
        r["html_sha256"] = json!(fab::hash(&doc));
        r["record"] = json!(finish(&tmp, dst, &mut r)?);
    }
    Ok(compact(r, q, &["points", "conditions"]))
}
