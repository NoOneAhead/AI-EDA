//! Offline metrology. A file hash identifies bytes, never the truth of their origin.
use crate::{assembly, electric, fab, job::review, model::Res};
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    path::Path,
};
mod compare;
mod diagnose;
mod fit;
mod instrument;
mod project;
#[cfg(test)]
mod tests;
pub(crate) mod wave;

fn check(ok: bool, msg: &str) -> Res<()> {
    if ok {
        Ok(())
    } else {
        Err(format!("E_LAB {msg}"))
    }
}
fn s(v: &Value) -> &str {
    v.as_str().unwrap_or("")
}
fn text(v: &Value) -> Res<&str> {
    check(!s(v).trim().is_empty(), "missing identifier")?;
    Ok(s(v))
}
fn num(v: &Value) -> Res<f64> {
    v.as_f64()
        .filter(|v| v.is_finite())
        .ok_or_else(|| format!("E_LAB finite number required: {v}"))
}
fn n(v: &Value, k: &str, d: f64) -> Res<f64> {
    v.get(k).map_or(Ok(d), num)
}
fn positive(v: &Value) -> Res<f64> {
    let x = num(v)?;
    check(x > 0., "positive number required")?;
    Ok(x)
}
fn list(v: &Value) -> &[Value] {
    v.as_array().map_or(&[], |a| a.as_slice())
}
fn entries(v: &Value) -> impl Iterator<Item = (&String, &Value)> {
    v.as_object().into_iter().flatten()
}
fn hash(v: &Value) -> String {
    fab::hash(&v.to_string())
}
fn err(e: impl std::fmt::Display) -> String {
    format!("E_LAB {e}")
}
fn parse(s: &str) -> Res<Value> {
    serde_json::from_str(s).map_err(err)
}
fn local(v: &Value) -> Res<&Path> {
    let p = text(v)?;
    let safe = p.split(['/', char::from(92)]).all(|name| {
        let stem = name
            .split('.')
            .next()
            .unwrap_or("")
            .trim()
            .to_ascii_uppercase();
        !matches!(stem.as_str(), "AUX" | "NUL" | "CON" | "PRN" | "CLOCK$")
            && !["COM", "LPT"].iter().any(|prefix| {
                stem.strip_prefix(prefix)
                    .is_some_and(|x| x.len() == 1 && x.as_bytes()[0].is_ascii_digit())
            })
    });
    check(safe && !p.contains("://"), "local regular files only")?;
    check(
        !p.starts_with(['/', '\\']) || (!p.starts_with("//") && !p.starts_with(r"\\")),
        "local file required",
    )?;
    Ok(Path::new(p))
}
fn read(p: &Path) -> Res<Value> {
    let m = fs::metadata(p).map_err(err)?;
    check(
        m.is_file() && m.len() <= 64 << 20,
        "expected local JSON under 64 MiB",
    )?;
    parse(&fs::read_to_string(p).map_err(err)?)
}
fn object(v: &Value) -> Res<Value> {
    let z = if v.is_string() {
        read(local(v)?)?
    } else {
        v.clone()
    };
    check(z.is_object(), "expected descriptor")?;
    Ok(z)
}
fn full(q: &Value) -> bool {
    q["view"] == "full"
}
fn record(p: &Path) -> Res<(String, Value)> {
    let path = p.join("record.json");
    check(
        fs::metadata(&path).map_err(err)?.len() <= 64 << 20,
        "record size",
    )?;
    let raw = fs::read_to_string(path).map_err(err)?;
    let digest = fab::hash(&raw);
    check(
        digest == fs::read_to_string(p.join("review.sha256")).map_err(err)?,
        "record digest",
    )?;
    let v = parse(&raw)?;
    check(v["schema"] == "experiment/1", "record schema")?;
    Ok((digest, v))
}
fn finish(tmp: &Path, dest: &Path, v: &mut Value) -> Res<String> {
    v["hardware_verified"] = json!(false);
    for (key, value) in [
        ("uncertainty", Value::Null),
        ("validation_scope", json!("offline software")),
        ("evidence_source", json!("analytic")),
    ] {
        if v.get(key).is_none() {
            v[key] = value
        }
    }
    v["schema"] = json!("experiment/1");
    v["engine"] = json!(env!("CARGO_PKG_VERSION"));
    review::finish3(tmp, dest, "record.json", v)?;
    Ok(hash(v))
}
fn save(q: &Value, r: &mut Value) -> Res<()> {
    if let Some(out) = q.get("out") {
        let dst = local(out)?;
        let tmp = review::stage3(dst)?;
        let key = finish(&tmp, dst, r)?;
        r["record"] = json!(key);
        r["out"] = out.clone();
    }
    Ok(())
}
fn compact(mut r: Value, q: &Value, omit: &[&str]) -> Value {
    if !full(q) {
        for k in omit {
            if let Some(o) = r.as_object_mut() {
                o.remove(*k);
            }
        }
    }
    r
}
pub(crate) fn run(q: &Value) -> Res<Value> {
    check(q.is_object(), "object required")?;
    check(
        q.get("mode")
            .is_none_or(|m| matches!(s(m), "offline" | "simulated" | "replay")),
        "live adapters disabled, including readonly",
    )?;
    for k in [
        "raw_command",
        "command",
        "device",
        "address",
        "connect",
        "authorize",
        "promote",
        "commit",
    ] {
        check(
            q.get(k).is_none(),
            "no raw control, live endpoints, promotion or commit",
        )?
    }
    let op = text(&q["op"])?;
    let mut r = match op {
        "assess" | "plan" | "fixture" | "simulate" | "mechanical" | "repair" | "recheck" => {
            project::run(q)?
        }
        "instrument" | "scpi" => instrument::run(q)?,
        "import" | "inspect" | "replay" | "spectrum" | "append" => wave::run(q)?,
        "compare" | "report" | "response" | "cohort" => compare::run(q)?,
        "diagnose" | "next" => diagnose::run(q)?,
        "calibrate" | "validate" => fit::run(q)?,
        _ => return Err("E_LAB unknown operation".into()),
    };
    check(r.is_object(), "response")?;
    for (k, v) in [
        ("status", json!("ok")),
        ("op", json!(op)),
        ("hardware_verified", json!(false)),
        ("evidence_source", json!("analytic")),
        ("validation_scope", json!("offline software")),
        ("uncertainty", Value::Null),
        ("provenance", json!({"request_sha256":hash(q)})),
    ] {
        if r.get(k).is_none() {
            r[k] = v
        }
    }
    Ok(r)
}
