//! Offline immutable Component IR. No document decoder or executable model in the runtime.
mod envelopes;
pub(crate) use envelopes::Envelopes;
mod quantity;
mod search;
use crate::{catalog, fab::hash, model::Res};
use rusqlite::{Connection, OpenFlags, OptionalExtension};
use serde_json::{Value, json};
use std::{fs, path::PathBuf};
type V = Res<Value>;
fn text<'a>(q: &'a Value, k: &str) -> Res<&'a str> {
    q[k].as_str()
        .filter(|x| !x.trim().is_empty() && x.len() <= 4096)
        .ok_or_else(|| format!("E_FIELD {k}"))
}
fn path() -> Res<PathBuf> {
    if let Some(p) = std::env::var_os("AIEDA_COMPONENTS") {
        return Ok(p.into());
    }
    Ok(catalog::root()?.join("components/index.sqlite"))
}
fn db_err(e: impl std::fmt::Display) -> String {
    format!("E_INDEX {e}")
}
fn open() -> Res<Connection> {
    let c = Connection::open_with_flags(
        path()?,
        OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX,
    )
    .map_err(db_err)?;
    c.execute_batch("PRAGMA trusted_schema=OFF; PRAGMA query_only=ON; BEGIN;")
        .map_err(db_err)?;
    if c.query_row("PRAGMA user_version", [], |r| r.get::<_, i32>(0))
        .map_err(db_err)?
        != 21
    {
        return Err("E_INDEX incompatible data version".into());
    }
    Ok(c)
}
fn decoded((s, h): (String, String)) -> V {
    decode_checked(&s, &h)
}
fn decode_checked(s: &str, h: &str) -> V {
    if s.len() > 4194304 || hash(s) != h {
        return Err("E_DIGEST component".into());
    }
    serde_json::from_str(s).map_err(db_err)
}
fn get(c: &Connection, id: &str) -> V {
    record(c, id).map(|(value, _)| value)
}
fn record(c: &Connection, id: &str) -> Res<(Value, String)> {
    let (s, h): (String, String) = c
        .query_row(
            "SELECT body,sha FROM part WHERE mpn=?1 OR uid=?1",
            [id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()
        .map_err(db_err)?
        .ok_or_else(|| format!("E_MISSING {id}"))?;
    let p = decode_checked(&s, &h)?;
    if (p["mpn"] != id && p["uid"] != id) || p["format"] != 21 {
        return Err("E_IDENTITY component".into());
    }
    Ok((p, s))
}
fn usable(p: &Value, k: &str) -> bool {
    matches!(
        p["capabilities"][k]["status"].as_str(),
        Some("qualified" | "conditional")
    )
}
pub(crate) fn projection(mpn: &str, kind: &str) -> Res<Option<String>> {
    if !path()?.is_file() {
        return Ok(None);
    }
    let c = open()?;
    let s: Option<(String, String)> = c
        .query_row(
            "SELECT body,sha FROM projection WHERE mpn=? AND kind=?",
            [mpn, kind],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()
        .map_err(db_err)?;
    let Some((body, sha)) = s else {
        return Ok(None);
    };
    let p = get(&c, mpn)?;
    let k = if kind == "devices" {
        "layout"
    } else {
        "electrical"
    };
    if !usable(&p, k) || p["digests"][kind] != sha || body.len() > 131072 || hash(&body) != sha {
        return Err(format!("E_QUALIFICATION {mpn} {kind} changed or blocked"));
    }
    Ok(Some(body))
}
pub(crate) fn contract(mpn: &str, digest: &str) -> V {
    let p = get(&open()?, mpn)?;
    if p["digests"]["devices"] != digest
        || !usable(&p, "synthesis")
        || !usable(&p, "layout")
        || p["contract"]["verified"] != true
    {
        return Err(format!(
            "E_QUALIFICATION {mpn} synthesis contract or device revision"
        ));
    }
    Ok(p["contract"].clone())
}
fn sealed_digest(file: &std::path::Path) -> Res<String> {
    use sha2::{Digest, Sha256};
    let mut d = Sha256::new();
    std::io::copy(&mut fs::File::open(file).map_err(db_err)?, &mut d).map_err(db_err)?;
    let h = format!("{:x}", d.finalize());
    if h != fs::read_to_string(file.with_extension("sha256"))
        .map_err(db_err)?
        .trim()
    {
        return Err("E_DIGEST index".into());
    }
    Ok(h)
}
fn audit(c: &Connection) -> V {
    let file = path()?;
    let h = sealed_digest(&file)?;
    let check: String = c
        .query_row("PRAGMA integrity_check", [], |r| r.get(0))
        .map_err(db_err)?;
    if check != "ok" {
        return Err(db_err(check));
    }
    let n = |table: &str| {
        c.query_row(&format!("SELECT count(*) FROM {table}"), [], |r| {
            r.get::<_, i64>(0)
        })
        .map_err(db_err)
    };
    Ok(
        json!({"status":"ok","sha256":h,"parts":n("part")?,"attributes":n("attr")?,"curves":n("curve")?,"projections":n("projection")?}),
    )
}
fn series(c: &Connection, mpn: &str, id: &str) -> V {
    let v = decoded(
        c.query_row(
            "SELECT body,sha FROM curve WHERE mpn=? AND id=?",
            [mpn, id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .map_err(db_err)?,
    )?;
    if v["mpn"] != mpn || v["id"] != id {
        return Err("E_IDENTITY curve".into());
    }
    Ok(v)
}
fn interp(v: &Value, q: &Value) -> V {
    let x = quantity::number(&q["x"], text(v, "x_unit")?)?;
    if q["guaranteed"] == true || q.get("condition").is_some_and(|a| *a != v["condition"]) {
        return Err("E_SCOPE typical curve or condition mismatch".into());
    }
    let p = v["points"].as_array().ok_or("E_CURVE points")?;
    let map = |a: f64, i: usize| if v["scale"][i] == "log" { a.ln() } else { a };
    for pair in p.windows(2) {
        let point = |i: usize, j: usize| pair[i][j].as_f64().ok_or("E_CURVE coordinate");
        let (a, b) = (point(0, 0)?, point(1, 0)?);
        if x >= a && x <= b && b > a {
            let f = (map(x, 0) - map(a, 0)) / (map(b, 0) - map(a, 0));
            let y = map(point(0, 1)?, 1) * (1. - f) + map(point(1, 1)?, 1) * f;
            let y = if v["scale"][1] == "log" { y.exp() } else { y };
            if !y.is_finite() {
                return Err("E_CURVE logarithm".into());
            }
            return Ok(
                json!({"id":v["id"],"value":y,"unit":v["y_unit"],"x":x,"kind":"typical","guaranteed":false,"condition":v["condition"],"error":v["error"],"evidence":v["evidence"]}),
            );
        }
    }
    Err("E_RANGE extrapolation forbidden".into())
}
fn run(op: &str, q: &Value) -> V {
    if op == "quantity" {
        return quantity::parse(q);
    }
    let c = open()?;
    match op {
        "audit" | "validate" => return audit(&c),
        "search" => return search::run(&c, q, None),
        _ => {}
    }
    let p = get(&c, text(q, "mpn")?)?;
    let id = text(&p, "mpn")?;
    if q.get("revision").is_some_and(|r| *r != p["revision"]) {
        return Err("E_REVISION stale component".into());
    }
    let caps = p["capabilities"].as_object().ok_or("E_SCHEMA states")?;
    let field = q["field"].as_str();
    match op {
        "inspect" if q["detail"] == true => Ok(p),
        "inspect" if field.is_some() => p
            .get(field.unwrap_or_default())
            .cloned()
            .ok_or("E_FIELD unknown".into()),
        "inspect" => Ok(
            json!({"uid":p["uid"],"mpn":id,"maker":p["maker"],"category":p["category"],"package":p["package"],"family":p["family"],"revision":p["revision"],"lifecycle":p["lifecycle"],"capabilities":caps.iter().map(|(k,v)|(k.clone(),v["status"].clone())).collect::<serde_json::Map<_,_>>(),"summary":p["summary"],"curves":if p["curves"].as_array().is_some_and(|a|a.len()>4){json!({"count":p["curves"].as_array().unwrap().len(),"field":"curves"})}else{p["curves"].clone()}}),
        ),
        "qualify" => {
            if let Some(k) = field {
                caps.get(k).cloned().ok_or("E_FIELD capability".into())
            } else {
                Ok(p["capabilities"].clone())
            }
        }
        "missing" => Ok(Value::Object(
            caps.iter()
                .filter(|(_, v)| v["status"] != "qualified")
                .map(|(k, v)| (k.clone(), v["missing"].clone()))
                .collect(),
        )),
        "evidence" => {
            if let Some(k) = field {
                Ok(
                    json!({"observations":p["attributes"].as_array().into_iter().flatten().filter(|a|a["key"]==k).collect::<Vec<_>>(),"sources":p["sources"]}),
                )
            } else {
                Ok(p["sources"].clone())
            }
        }
        "verify" => {
            let mut checks = json!({});
            for kind in ["devices", "electrical"] {
                if let Some(h) = p["digests"][kind].as_str() {
                    let current = if kind == "devices" {
                        catalog::load(id, false)?.digest.clone()
                    } else {
                        crate::electric::board::model(id)?
                            .and_then(|v| v["sha256"].as_str().map(String::from))
                            .ok_or("E_MISSING electrical")?
                    };
                    if h != current {
                        return Err(format!("E_DIGEST {id} {kind}"));
                    }
                    checks[kind] = json!(current)
                }
            }
            Ok(
                json!({"mpn":id,"revision":p["revision"],"verified":"identity and available projection hashes only","digests":checks}),
            )
        }
        "impact" => {
            let mut s = c
                .prepare(
                    "SELECT path,owner FROM dependency WHERE mpn=? ORDER BY path,owner LIMIT 501",
                )
                .map_err(db_err)?;
            let mut rows = s
                .query_map([id], |r| {
                    Ok(json!([r.get::<_, String>(0)?, r.get::<_, String>(1)?]))
                })
                .map_err(db_err)?
                .collect::<Result<Vec<_>, _>>()
                .map_err(db_err)?;
            let more = rows.len() > 500;
            rows.truncate(500);
            Ok(
                json!({"mpn":id,"uses":rows,"truncated":more,"invalidate":["ERC","PCB","assembly","simulation","CAM","BOM"]}),
            )
        }
        "curve" => {
            let v = series(&c, id, text(q, "id")?)?;
            if q.get("x").is_some() {
                interp(&v, q)
            } else {
                Ok(v)
            }
        }
        "compare" => Ok(search::diff(&p, &get(&c, text(q, "other")?)?)),
        "alternatives" => search::run(&c, q, Some(&p)),
        _ => Err("E_QUERY component".into()),
    }
}
pub(crate) fn query(q: &Value) -> Option<V> {
    let op = q["op"].as_str()?;
    matches!(
        op,
        "audit"
            | "validate"
            | "inspect"
            | "quantity"
            | "search"
            | "qualify"
            | "verify"
            | "missing"
            | "evidence"
            | "impact"
            | "curve"
            | "compare"
            | "alternatives"
    )
    .then(|| run(op, q))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn brief_and_full_selection_agree() {
        let mut query = json!({"op":"search","category":"resistor","package":"R0805",
            "limit":2,"where":[{"key":"r_ohm","unit":"Ohm","min":2000,"max":5000}]});
        let full = run("search", &query).unwrap();
        query["brief"] = json!(true);
        let short = run("search", &query).unwrap();
        assert_eq!(short["truncated"], true);
        assert_eq!(short["scanned"], full["scanned"]);
        for i in 0..2 {
            let item = &short["results"][i];
            let detailed = &full["results"][i];
            for key in ["mpn", "maker", "package", "summary"] {
                assert_eq!(item[key], detailed[key])
            }
            assert!(item.get("revision").is_none());
            let card = run("inspect", &json!({"mpn":item["mpn"]})).unwrap();
            assert_eq!(card["revision"], detailed["revision"]);
            for key in ["electrical", "footprint", "layout", "manufacturing"] {
                assert_eq!(item["capabilities"][key], card["capabilities"][key]);
            }
        }
        query["detail"] = json!(true);
        assert!(run("search", &query).is_err());
        query["brief"] = json!(null);
        assert!(run("search", &query).is_err());
    }

    #[test]
    fn units_and_scope() {
        for (x, u, n) in [
            ("10 µF ±10%", "F", 1e-5),
            ("220 mΩ at 25°C", "Ohm", 0.22),
            ("2 A peak under 1 ms", "A", 2.),
            ("150 ppm/K", "1/K", 0.00015),
        ] {
            let a = quantity::parse(&json!({"text":x,"unit":u})).unwrap();
            assert!((a["value"].as_f64().unwrap() - n).abs() < 1e-12);
            assert_eq!(a["guaranteed"], false)
        }
        assert!(quantity::parse(&json!({"text":"1 V ±3 A"})).is_err());
        assert!(quantity::parse(&json!({"text":"[3 A,1 A)"})).is_err());
    }
    #[test]
    fn domain() {
        let v = json!({"x_unit":"Hz","points":[[1,0],[100,20]],"scale":["log","linear"]});
        assert_eq!(interp(&v, &json!({"x":10})).unwrap()["value"], 10.);
        for q in [
            json!({"x":10,"guaranteed":true}),
            json!({"x":101}),
            json!({"x":10,"condition":"25 C"}),
        ] {
            assert!(interp(&v, &q).is_err())
        }
    }
    #[test]
    fn extra_patterns() {
        for (spec, n) in [
            ("bga(5,6,0.8mm,0.4mm)", 30),
            ("dpak(2.28mm,5mm,2mm,1mm,6mm,6mm)", 3),
            ("dfn(8,0.5mm,3.4mm,0.7mm,0.26mm,1.6mm)", 9),
        ] {
            for a in ["0", "90", "180", "270"] {
                assert_eq!(
                    crate::footprint::preview(spec, a).unwrap()["pads"]
                        .as_array()
                        .unwrap()
                        .len(),
                    n
                )
            }
        }
    }
}
