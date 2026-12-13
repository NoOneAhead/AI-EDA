use super::*;
use std::{fmt::Write, fs, path::Path};
fn generate(src: &str, request: &str) -> Res<BTreeMap<&'static str, String>> {
    let mut q: Value = serde_json::from_str(request).map_err(|e| format!("E_QUERY {e}"))?;
    if !q.is_object() {
        return Err("E_QUERY object".into());
    }
    if matches!(q["op"].as_str(), Some("tran" | "ac")) {
        q["waveform"] = json!(true)
    }
    let mut r = cli(src, &q)?;
    let mut files = BTreeMap::from([
        ("source.txt", src.to_string()),
        ("request.json", request.to_string()),
    ]);
    if let Some(rows) = r["waveform"].as_array() {
        let ac = r["op"] == "ac";
        let mut csv = r["columns"]
            .as_array()
            .unwrap()
            .iter()
            .map(|k| k.as_str().unwrap())
            .collect::<Vec<_>>()
            .join(",")
            + "\n";
        let mut points = vec![];
        let mut lo = f64::INFINITY;
        let mut hi = f64::NEG_INFINITY;
        for row in rows {
            let x = num(&row[0], "")?;
            let y = row[1].as_f64().ok_or("E_NUMERIC waveform")?;
            points.push((if ac { x.log10() } else { x }, y));
            lo = lo.min(y);
            hi = hi.max(y);
            writeln!(
                csv,
                "{}",
                row.as_array()
                    .unwrap()
                    .iter()
                    .map(|v| if v.is_null() {
                        String::new()
                    } else {
                        v.to_string()
                    })
                    .collect::<Vec<_>>()
                    .join(",")
            )
            .unwrap()
        }
        let x0 = points[0].0;
        let xmax = points.last().unwrap().0;
        let title = if ac {
            "AC response"
        } else {
            "Transient response"
        };
        let xlab = if ac {
            "Frequency (Hz, log)"
        } else {
            "Time (s)"
        };
        let ylab = if !ac {
            "Voltage (V)"
        } else if q.get("in").is_some() {
            "Magnitude (V/V)"
        } else {
            "Magnitude (V)"
        };
        let mut svg = format!(
            r##"<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="500" viewBox="0 0 1000 500"><rect width="100%" height="100%" fill="#fff"/><g font-family="Segoe UI, sans-serif" fill="#133353" font-size="15"><text x="96" y="38" font-size="23" font-weight="600">{title}</text><text x="97" y="69">{ylab}</text><text x="515" y="480" text-anchor="middle">{xlab}</text>"##
        );
        let span = if hi == lo { 1. } else { hi - lo };
        for j in 0..=5 {
            let u = j as f64 / 5.;
            let y = 413. - 330. * u;
            let x = 100. + 840. * u;
            let xx = x0 + (xmax - x0) * u;
            let t = if ac { 10_f64.powf(xx) } else { xx };
            write!(svg,r##"<path stroke="#d5e0e8" fill="none" d="M100 {y}H940 M{x} 83V413"/><text x="89" y="{}" text-anchor="end">{:.4}</text><text x="{x}" y="441" text-anchor="middle">{t:.3e}</text>"##,y+4.,lo+span*u).unwrap()
        }
        svg.push_str(r##"<polyline fill="none" stroke="#007d77" stroke-width="2.3" points=""##);
        for (x, y) in points {
            write!(
                svg,
                "{:.3},{:.3} ",
                100. + 840. * (x - x0) / (xmax - x0).max(f64::MIN_POSITIVE),
                413. - 330. * (y - lo) / span
            )
            .unwrap()
        }
        svg.push_str("\"/></g></svg>\n");
        files.insert("wave.svg", svg);
        files.insert("wave.csv", csv);
        r.as_object_mut().unwrap().remove("waveform");
    }
    files.insert("result.json", r.to_string());
    let hashes = files
        .iter()
        .map(|(k, v)| (*k, hash(v)))
        .collect::<BTreeMap<_, _>>();
    files.insert("sha256.json", json!(hashes).to_string());
    Ok(files)
}
pub fn export(src: &str, request: &str, dir: &Path) -> Res<Value> {
    let files = generate(src, request)?;
    fs::create_dir(dir).map_err(|e| format!("E_IO new simulation directory {e}"))?;
    for (k, v) in &files {
        fs::write(dir.join(k), v).map_err(|e| format!("E_IO {e}"))?
    }
    verify(dir)
}
pub fn verify(dir: &Path) -> Res<Value> {
    let read = |k: &str| fs::read_to_string(dir.join(k)).map_err(|e| format!("E_IO {k} {e}"));
    let src = read("source.txt")?;
    let q = read("request.json")?;
    if src.len() > 131072 || q.len() > 131072 {
        return Err("E_LIMIT replay".into());
    }
    let files = generate(&src, &q)?;
    if fs::read_dir(dir).map_err(|e| format!("E_IO {e}"))?.count() != files.len() {
        return Err("E_DIGEST unexpected file count".into());
    }
    for (k, v) in &files {
        if read(k)? != *v {
            return Err(format!("E_DIGEST replay mismatch {k}"));
        }
    }
    let r: Value = serde_json::from_str(&files["result.json"]).map_err(|e| e.to_string())?;
    Ok(
        json!({"status":"pass","scope":"exact replay only","analysis_status":r["status"],"files":files.keys().collect::<Vec<_>>(),"digest":hash(&files["sha256.json"])}),
    )
}
