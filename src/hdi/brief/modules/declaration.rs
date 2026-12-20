//! Attach actionable, declaration-local failures to the existing string error boundary.
//! Never propose a net or silently replace a part with a default.
use super::*;

fn failure(code: &str, row: &Value, field: &str, why: &str, expected: Value) -> String {
    let detail = json!({"id":row["id"], "module":row["module"],"field":field,
        "reason":why,"expected":expected});
    format!("{code} {detail}")
}

pub(super) fn parameters(row: &Value, def: &Value) -> Res<()> {
    let Some(raw) = row.get("params") else {
        return Ok(());
    };
    let known = || json!({"names":def["params"].as_object().map(|m|m.keys().collect::<Vec<_>>()).unwrap_or_default()});
    let values = raw.as_object().ok_or_else(|| {
        failure(
            "E_MODULE_PARAM",
            row,
            "params",
            "expected parameter map",
            known(),
        )
    })?;
    for (name, x) in values {
        let key = crate::lang::ident(name)?;
        let Some(rule) = def["params"].get(&key) else {
            return Err(failure(
                "E_MODULE_PARAM",
                row,
                name,
                "undeclared parameter",
                known(),
            ));
        };
        let reject = |why: &str| failure("E_MODULE_PARAM", row, name, why, rule.clone());
        // Strings are literal catalog choices only. Do not forward expressions
        // through the hierarchy evaluator at the public declaration boundary.
        if x.is_string()
            && (!rule["choices"]
                .as_array()
                .is_some_and(|opts| opts.contains(x))
                || x.as_str()
                    .is_some_and(|s| s.starts_with('$') || s.contains('{')))
        {
            return Err(reject("unknown module option"));
        }
        if !(x.is_number()
            || x.is_string()
            || x.is_boolean() && rule["default"].is_boolean()
            || (x["value"].is_number()
                && x["unit"].is_string()
                && x.as_object().is_some_and(|m| m.len() == 2)))
        {
            return Err(reject("expected a literal value or quantity"));
        }
        hierarchy::param(rule, x).map_err(|e| reject(e.trim_start_matches("E_SYSTEM ")))?;
    }
    Ok(())
}

pub(super) fn port(row: &Value, key: &str, why: &str, expected: Value) -> String {
    failure("E_MODULE_PORT", row, key, why, expected)
}

pub(super) fn bindings(rows: &[Value], defs: &Value) -> Res<()> {
    // Check expanded vectors and peripheral-supplied host ports together.
    for row in rows {
        let bound = row["bind"].as_object().ok_or("E_MODULE ports")?;
        let declared = defs[text(row, "module")?]["ports"]
            .as_object()
            .ok_or("E_MODULE ports")?;
        let missing: Vec<_> = declared
            .keys()
            .filter(|p| !bound.contains_key(*p))
            .collect();
        let extra: Vec<_> = bound
            .keys()
            .filter(|p| !declared.contains_key(*p))
            .collect();
        if let Some(name) = missing.first().or_else(|| extra.first()) {
            return Err(port(
                row,
                name,
                "port set differs from module",
                json!({"missing":missing,"extra":extra,"ports":declared}),
            ));
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn issue(rows: &Value) -> Value {
        crate::edit::error(&resolve(rows).unwrap_err())
    }

    #[test]
    fn names_the_parameter_and_only_exposes_the_library_domain() {
        let mut rows = json!([
            {"id":"io","module":"header","requires":"=1.0.0","bind":{"P":"X","Q":"Y","GND":"GND"}},
            {"id":"band","module":"rc","requires":"=1.0.0","bind":{"IN":"X","OUT":"Y","GND":"GND"}}
        ]);
        for choice in [
            json!("unknown"),
            json!("$i"),
            json!("R{i}"),
            json!({"op":"add","a":1,"b":2}),
            json!(3),
        ] {
            rows[1]["params"]["resistor"] = choice;
            let r = issue(&rows);
            assert_eq!(r["code"], "E_MODULE_PARAM");
            assert_eq!(r["location"], "band.resistor");
            assert_eq!(
                r["parameter"]["expected"],
                hierarchy::library("rc", "=1.0.0").unwrap()["params"]["resistor"]
            );
        }
        rows[1]["params"] = json!({"wrong":0});
        assert_eq!(
            issue(&rows)["parameter"]["expected"]["names"],
            json!(["resistor"])
        );
        rows[1].as_object_mut().unwrap().remove("params");
        rows[1]["bind"].as_object_mut().unwrap().remove("OUT");
        rows[1]["bind"]["EDGE"] = json!("Y");
        let r = issue(&rows);
        assert_eq!(r["location"], "band.OUT");
        assert_eq!(r["binding"]["expected"]["extra"], json!(["EDGE"]));
        assert_eq!(r["binding"]["expected"]["missing"], json!(["OUT"]));
    }

    #[test]
    fn quantities_and_vectors_use_the_selected_revision() {
        let mut rows = json!([
            {"id":"adc","module":"sar_pair","requires":"=1.0.0","params":{"rate_hz":{"unit":"V","value":20000}}},
            {"id":"io","module":"probe","requires":"=1.0.0","bind":{"P":"X"}}
        ]);
        let r = issue(&rows);
        assert_eq!(r["location"], "adc.rate_hz");
        assert_eq!(r["parameter"]["expected"]["unit"], "Hz");
        rows[0]["params"]["rate_hz"] = json!({"unit":"Hz","value":20000});
        for bad in [
            Value::Null,
            json!("X"),
            json!(["X"]),
            json!(["X", "Y", "Z"]),
        ] {
            rows[0]["bind"] = json!({"CS":bad});
            let r = issue(&rows);
            assert_eq!(r["code"], "E_MODULE_PORT");
            assert_eq!(r["location"], "adc.CS");
            assert_eq!(r["binding"]["expected"]["min"], 2);
            assert_eq!(r["binding"]["expected"]["max"], 2);
        }
    }
}
