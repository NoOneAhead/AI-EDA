use super::*;
use rusqlite::{params_from_iter, types::Value as Sql};
fn eq(a: &Value, b: &Value) -> Value {
    if a.is_null() || b.is_null() {
        Value::Null
    } else {
        json!(a == b)
    }
}
pub(super) fn diff(a: &Value, b: &Value) -> Value {
    let pins = eq(&a["pin_signature"], &b["pin_signature"]);
    let land = eq(&a["geometry"], &b["geometry"]);
    let func = eq(&a["category"], &b["category"]);
    let mut changes = json!({});
    for field in [
        "maker",
        "package",
        "family",
        "lifecycle",
        "pin_signature",
        "geometry",
        "dimensions",
        "summary",
        "contract",
        "supply",
        "models",
    ] {
        if a[field] != b[field] {
            changes[field] = json!([a[field], b[field]])
        }
    }
    let verdict = if func == false {
        "incompatible"
    } else if pins == false {
        "schematic_review"
    } else if land == false {
        "reroute_review"
    } else {
        "insufficient_evidence"
    };
    json!({"from":a["mpn"],"to":b["mpn"],"same_pin_roles":pins,"same_land_spec":land,"same_category":func,"electrical":null,"thermal":null,"mechanical":null,"direct_replace":false,"disposition":verdict,"changes":changes,"invalidate":["schematic","routing","operating point","thermal","assembly","cost","CAM"]})
}
fn filters(q: &Value, key: &str, n: usize) -> Res<Vec<Value>> {
    match q.get(key) {
        None => Ok(vec![]),
        Some(x) => x
            .as_array()
            .filter(|a| a.len() <= n)
            .cloned()
            .ok_or_else(|| format!("E_LIMIT {key}")),
    }
}
// The global JSON decoder is part of the archived board revision protocol.
// Only project indexed nominal resistances for search, from the digest-checked
// decimal tokens. Do not change catalog identities or other numeric fields.
fn candidate(c: &Connection, id: &str) -> V {
    use serde::Deserialize;
    use serde_json::value::RawValue;
    #[derive(Deserialize)]
    struct Nominal<'a> {
        #[serde(borrow)]
        r_ohm: &'a RawValue,
    }
    #[derive(Deserialize)]
    struct Attribute<'a> {
        #[serde(borrow)]
        value: Option<&'a RawValue>,
    }
    #[derive(Deserialize)]
    struct Values<'a> {
        #[serde(borrow)]
        parameters: Nominal<'a>,
        #[serde(borrow)]
        summary: Nominal<'a>,
        #[serde(borrow)]
        attributes: Vec<Attribute<'a>>,
    }
    fn restore(v: &mut Value, raw: &RawValue) -> Res<()> {
        if v.is_f64() {
            let n = raw.get().parse::<f64>().map_err(db_err)?;
            *v = json!(n);
        }
        Ok(())
    }
    let (mut p, source) = record(c, id)?;
    if p["dataset"] == "order_match"
        && p["parameters"]["r_ohm"].is_f64()
        && p["summary"]["r_ohm"].is_number()
    {
        let values: Values<'_> = serde_json::from_str(&source).map_err(db_err)?;
        restore(&mut p["parameters"]["r_ohm"], values.parameters.r_ohm)?;
        restore(&mut p["summary"]["r_ohm"], values.summary.r_ohm)?;
        let attrs = p["attributes"]
            .as_array_mut()
            .ok_or("E_SCHEMA attributes")?;
        for (attr, token) in attrs.iter_mut().zip(values.attributes) {
            if attr["key"] == "r_ohm"
                && attr["unit"] == "Ohm"
                && attr["kind"] == "nominal"
                && let Some(raw) = token.value
            {
                restore(&mut attr["value"], raw)?;
            }
        }
    }
    Ok(p)
}

// The original order import multiplied an already rounded mantissa by
// 1000. Re-read the sealed decimal label, never widen an electrical limit.
fn nominal_ohms(part: &Value, stored: f64) -> f64 {
    if part["dataset"] != "order_match" || part["parameters"]["r_ohm"].as_f64() != Some(stored) {
        return stored;
    }
    let Some(mantissa) = part["parameters"]["value"]
        .as_str()
        .and_then(|s| s.strip_suffix('k'))
    else {
        return stored;
    };
    let (Ok(n), Ok(exact)) = (
        mantissa.parse::<f64>(),
        format!("{mantissa}e3").parse::<f64>(),
    ) else {
        return stored;
    };
    if n * 1000. == stored && (exact == stored.next_down() || exact == stored.next_up()) {
        exact
    } else {
        stored
    }
}

fn parameter(p: &Value, attr: &Value) -> Option<f64> {
    let v = attr["value"].as_f64()?;
    Some(
        if attr["kind"] == "nominal" && attr["key"] == "r_ohm" && attr["unit"] == "Ohm" {
            nominal_ohms(p, v)
        } else {
            v
        },
    )
}

// Only the immediate neighbours of a boundary can cross it. Correct them
// before ORDER BY/LIMIT, including strict inequalities and a one-row budget.
fn bound(
    c: &Connection,
    f: &Value,
    op: &str,
    n: f64,
    sql: &mut String,
    args: &mut Vec<Sql>,
) -> Res<()> {
    let mut overrides = vec![];
    if f["key"] == "r_ohm" && f["unit"] == "Ohm" && f.get("kind").is_none_or(|k| k == "nominal") {
        let mut near = c
            .prepare(
                "SELECT a.mpn,a.value FROM attr a JOIN part p ON a.mpn=p.mpn
           WHERE a.key='r_ohm' AND a.unit='Ohm' AND a.kind='nominal' AND p.dataset='order_match'
             AND a.value BETWEEN ?1 AND ?2",
            )
            .map_err(db_err)?;
        let rows = near
            .query_map([n.next_down(), n.next_up()], |r| {
                Ok((r.get::<_, String>(0)?, r.get::<_, f64>(1)?))
            })
            .map_err(db_err)?;
        for v in rows {
            let (name, stored) = v.map_err(db_err)?;
            let exact = nominal_ohms(&candidate(c, &name)?, stored);
            if exact != stored {
                overrides.push((name, stored, exact));
            }
        }
    }
    if overrides.is_empty() {
        sql.push_str(" AND value");
    } else {
        sql.push_str(" AND (CASE");
        for (name, stored, v) in overrides {
            sql.push_str(" WHEN kind='nominal' AND mpn=? AND value=? THEN ?");
            args.extend([Sql::Text(name), Sql::Real(stored), Sql::Real(v)]);
        }
        sql.push_str(" ELSE value END)");
    }
    sql.push_str(op);
    sql.push('?');
    args.push(Sql::Real(n));
    Ok(())
}

fn rank(p: &Value, rule: &Value) -> Res<f64> {
    let key = text(rule, "key")?;
    let mut it = p["attributes"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|a| {
            a["key"] == key
                && ["unit", "condition", "kind", "guaranteed"]
                    .iter()
                    .all(|&k| rule.get(k).is_none_or(|v| a[k] == *v))
        });
    let v = it
        .next()
        .and_then(|a| parameter(p, a))
        .ok_or("unknown rank")?;
    if it.next().is_some() {
        return Err("ambiguous rank".into());
    }
    Ok(if rule["direction"] == "max" { -v } else { v })
}
pub(super) fn run(c: &Connection, q: &Value, original: Option<&Value>) -> V {
    if let Some(fields) = q.as_object() {
        for k in fields.keys() {
            if !matches!(
                k.as_str(),
                "op" | "maker"
                    | "category"
                    | "family"
                    | "package"
                    | "lifecycle"
                    | "mpn"
                    | "dataset"
                    | "alias"
                    | "terms"
                    | "function"
                    | "capability"
                    | "status"
                    | "where"
                    | "curve"
                    | "pareto"
                    | "detail"
                    | "brief"
                    | "limit"
                    | "revision"
            ) {
                return Err(format!("E_FIELD unsupported search {k}"));
            }
        }
    }
    let brief = match q.get("brief") {
        None | Some(Value::Bool(false)) => false,
        Some(Value::Bool(true)) if q["detail"] != true && original.is_none() => true,
        _ => return Err("E_FIELD brief requires a component search without detail".into()),
    };
    let mut sql = "SELECT mpn FROM part WHERE 1".to_string();
    let mut args = vec![];
    let limit = q
        .get("limit")
        .map_or(Some(5), Value::as_u64)
        .filter(|n| (1..=100).contains(n))
        .ok_or("E_LIMIT rows")? as usize;
    let rules = filters(q, "pareto", 6)?;
    for r in &rules {
        text(r, "key")?;
        text(r, "unit")?;
        if !matches!(r["direction"].as_str(), Some("min" | "max")) {
            return Err("E_FIELD direction".into());
        }
    }
    let budget = if rules.is_empty() && q.get("curve").is_none() {
        limit
    } else {
        1000
    };
    for key in [
        "maker",
        "category",
        "family",
        "package",
        "lifecycle",
        "mpn",
        "dataset",
    ] {
        if q.get(key).is_some() && !(key == "mpn" && original.is_some()) {
            sql.push_str(&format!(" AND {key}=?"));
            args.push(Sql::Text(text(q, key)?.to_string()));
        }
    }
    if let Some(a) = original {
        sql.push_str(" AND category=? AND mpn<>?");
        args.push(Sql::Text(text(a, "category")?.into()));
        args.push(Sql::Text(text(a, "mpn")?.into()))
    }
    for (key, statement) in [
        ("alias", " AND mpn IN (SELECT mpn FROM alias WHERE name=?)"),
        (
            "terms",
            " AND mpn IN (SELECT mpn FROM terms WHERE terms MATCH ?)",
        ),
        (
            "function",
            " AND mpn IN (SELECT mpn FROM function WHERE name=?)",
        ),
        (
            "capability",
            " AND mpn IN (SELECT mpn FROM capability WHERE name=? AND status=?)",
        ),
    ] {
        if q.get(key).is_some() {
            sql.push_str(statement);
            args.push(Sql::Text(text(q, key)?.into()));
            if key == "capability" {
                args.push(Sql::Text(
                    q["status"].as_str().unwrap_or("qualified").into(),
                ))
            }
        }
    }
    let conditions = filters(q, "where", 16)?;
    for f in &conditions {
        let unit = text(f, "unit")?;
        sql.push_str(" AND mpn IN (SELECT mpn FROM attr WHERE key=? AND unit=?");
        args.push(Sql::Text(text(f, "key")?.into()));
        args.push(Sql::Text(unit.into()));
        for (k, op) in [
            ("min", ">="),
            ("max", "<="),
            ("gt", ">"),
            ("lt", "<"),
            ("eq", "="),
        ] {
            if let Some(a) = f.get(k) {
                bound(c, f, op, quantity::number(a, unit)?, &mut sql, &mut args)?;
            }
        }
        for k in ["condition", "kind", "guaranteed"] {
            if let Some(a) = f.get(k) {
                sql.push_str(&format!(" AND {k}=?"));
                args.push(if k == "guaranteed" {
                    Sql::Integer(i64::from(a.as_bool().ok_or("E_FIELD guaranteed")?))
                } else {
                    Sql::Text(text(f, k)?.into())
                })
            }
        }
        if f.as_object().is_none_or(|obj| {
            obj.keys().any(|k| {
                !matches!(
                    k.as_str(),
                    "key"
                        | "unit"
                        | "min"
                        | "max"
                        | "gt"
                        | "lt"
                        | "eq"
                        | "kind"
                        | "guaranteed"
                        | "condition"
                )
            })
        }) {
            return Err("E_FIELD filter".into());
        }
        sql.push(')');
    }
    sql.push_str(" ORDER BY mpn LIMIT ?");
    args.push(Sql::Integer((budget + 1) as i64));
    let mut s = c.prepare(&sql).map_err(db_err)?;
    let ids = s
        .query_map(params_from_iter(args), |r| r.get::<_, String>(0))
        .map_err(db_err)?
        .collect::<Result<Vec<_>, _>>()
        .map_err(db_err)?;
    let mut rejected = vec![];
    let mut front: Vec<(Vec<f64>, Value)> = vec![];
    let dominates = |a: &[f64], b: &[f64]| a != b && a.iter().zip(b).all(|(x, y)| x <= y);
    for id in ids.iter().take(budget) {
        let p = candidate(c, id)?;
        // Candidate indices accelerate retrieval. A stale positive must never grant a capability.
        for f in &conditions {
            let vals = p["attributes"].as_array().ok_or("E_SCHEMA attributes")?;
            if !vals.iter().any(|a| {
                let Some(v) = parameter(&p, a) else {
                    return false;
                };
                let Some(unit) = a["unit"].as_str() else {
                    return false;
                };
                ["key", "unit", "condition", "kind", "guaranteed"]
                    .iter()
                    .all(|k| f.get(*k).is_none_or(|x| *x == a[*k]))
                    && ["min", "max", "eq", "gt", "lt"].iter().all(|k| {
                        f.get(*k).is_none_or(|x| {
                            quantity::number(x, unit).is_ok_and(|w| match *k {
                                "min" => v >= w,
                                "max" => v <= w,
                                "gt" => v > w,
                                "lt" => v < w,
                                _ => v == w,
                            })
                        })
                    })
            }) {
                return Err("E_DIGEST inconsistent parameter index".into());
            }
        }
        if let Some(k) = q["capability"].as_str()
            && p["capabilities"][k]["status"] != q["status"].as_str().unwrap_or("qualified")
        {
            return Err("E_DIGEST inconsistent capability index".into());
        }
        let mut item =
            json!({"mpn":id,"maker":p["maker"],"package":p["package"],"summary":p["summary"]});
        if let Some(v) = p["summary"]["r_ohm"].as_f64() {
            let exact = nominal_ohms(&p, v);
            if exact != v {
                item["summary"]["r_ohm"] = json!(exact);
            }
        }
        if brief {
            for scope in ["electrical", "footprint", "layout", "manufacturing"] {
                item["capabilities"][scope] = json!(
                    p["capabilities"][scope]["status"]
                        .as_str()
                        .unwrap_or("unknown")
                );
            }
        } else {
            item["revision"] = p["revision"].clone();
        }
        if let Some(f) = q.get("curve") {
            let key = text(f, "name")?;
            let z = p["curves"].as_array().into_iter().flatten().find(|v| {
                v["name"] == key && f.get("condition").is_none_or(|x| *x == v["condition"])
            });
            let Some(z) = z else {
                rejected.push(json!([id, "curve unavailable"]));
                continue;
            };
            let v = series(c, id, text(z, "id")?)?;
            match interp(&v, f) {
                Ok(value) => {
                    let unit = text(&value, "unit")?;
                    let y = value["value"].as_f64().ok_or("E_CURVE")?;
                    if f.get("min")
                        .map(|x| quantity::number(x, unit))
                        .transpose()?
                        .is_some_and(|a| y < a)
                        || f.get("max")
                            .map(|x| quantity::number(x, unit))
                            .transpose()?
                            .is_some_and(|a| y > a)
                    {
                        rejected.push(json!([id, "curve range"]));
                        continue;
                    }
                    item["curve"] = value
                }
                Err(e) => {
                    rejected.push(json!([id, e]));
                    continue;
                }
            }
        }
        let score = rules.iter().map(|r| rank(&p, r)).collect::<Res<Vec<_>>>();
        let score = match score {
            Ok(v) => v,
            Err(e) => {
                rejected.push(json!([id, e]));
                continue;
            }
        };
        if front.iter().any(|(a, _)| dominates(a, &score)) {
            continue;
        }
        front.retain(|(a, _)| !dominates(&score, a));
        if !score.is_empty() {
            item["minimized"] = json!(score)
        }
        if let Some(a) = original {
            let mut delta = diff(a, &p);
            if q["detail"] != true {
                delta["changes"] = Value::Null
            }
            item["compatibility"] = delta
        }
        front.push((score, item))
    }
    Ok(
        json!({"results":front.iter().take(limit).map(|x|&x.1).collect::<Vec<_>>(),"scanned":ids.len().min(budget),"truncated":ids.len()>budget||front.len()>limit,"rejected":rejected.iter().take(limit).collect::<Vec<_>>(),"rejections":rejected.len(),"scope":if brief {"Scanned matches only. Check truncated. Use inspect with mpn for revision and evidence. Component status does not qualify a board."} else {"indexed matches; Pareto over scanned matches only"}}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn exact_nominal_lookup_and_strict_limits_agree_with_decimal_labels() {
        let db = open().unwrap();
        for (mpn, nominal, text) in [
            ("CRCW06034K02FKEA", 4020., "4.02kΩ"),
            ("CRCW08054K02FKEA", 4020., "4.02e0 kOhm"),
            ("CRCW12064K02FKEA", 4020., "0.00402MOhm"),
            ("CRCW08058K06FKEA", 8060., "8.06kOhm"),
            ("CRCW12068K06FKEA", 8060., "8.06 kΩ"),
            ("CRCW080564K9FKEA", 64900., "64.9 kOhm"),
        ] {
            let part = candidate(&db, mpn).unwrap();
            let indexed: f64 = db
                .query_row(
                    "SELECT value FROM attr WHERE mpn=?1 AND key='r_ohm' AND kind='nominal'",
                    [mpn],
                    |row| row.get(0),
                )
                .unwrap();
            assert_eq!(part["parameters"]["r_ohm"].as_f64(), Some(indexed));
            let stored = part["parameters"]["r_ohm"].as_f64().unwrap();
            let normalized = nominal_ohms(&part, stored);
            assert_eq!(normalized, nominal, "{mpn}");
            assert_eq!(quantity::number(&json!(text), "Ohm").unwrap(), nominal);
            for (filter, matched) in [
                (json!({"eq":text}), true),
                (json!({"eq":nominal}), true),
                (json!({"min":nominal,"max":nominal}), true),
                (json!({"lt":nominal}), false),
                (json!({"gt":nominal}), false),
                (
                    json!({"gt":normalized.next_down(),"lt":normalized.next_up()}),
                    true,
                ),
                (json!({"eq":normalized.next_up()}), false),
                (json!({"eq":normalized.next_down()}), false),
            ] {
                let mut f = filter;
                f["key"] = json!("r_ohm");
                f["unit"] = json!("Ohm");
                let q = json!({"op":"search","mpn":mpn,"limit":1,"where":[f]});
                let v = run(&db, &q, None).unwrap();
                assert_eq!(v["scanned"], usize::from(matched), "{q}");
                if matched {
                    assert_eq!(v["results"][0]["summary"]["r_ohm"], nominal);
                }
            }
        }
        let q = json!({"op":"search","limit":1,"where":[{"key":"r_ohm","unit":"Ohm","eq":4020}]});
        let v = run(&db, &q, None).unwrap();
        assert_eq!(v["truncated"], true);
        assert_eq!(v["results"][0]["mpn"], "CRCW06034K02FKEA");
    }
}
