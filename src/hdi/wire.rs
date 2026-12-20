//! Preserve numerical values on the wire of editable module assemblies.
//! The historical parser also projects sealed archive objects into their
//! revision hashes. Changing its rounding globally invalidates old snapshots.
use super::*;
use serde_json::value::RawValue;

fn needs_decimal(v: &Value) -> bool {
    match v {
        Value::Number(n) => n.is_f64(),
        Value::Array(a) => a.iter().any(needs_decimal),
        Value::Object(m) => m.values().any(needs_decimal),
        _ => false,
    }
}

fn invalid(msg: &str) -> serde_json::Error {
    serde::de::Error::custom(msg)
}

// Use serde_json for object keys (including escapes), number syntax, nesting
// and duplicate-key semantics. Only re-read floats, directly from their tokens.
fn restore(v: &mut Value, raw: &str) -> serde_json::Result<()> {
    match v {
        Value::Number(n) if n.is_f64() => {
            let x = raw
                .trim()
                .parse::<f64>()
                .map_err(|_| invalid("invalid hardware number"))?;
            *n = serde_json::Number::from_f64(x)
                .ok_or_else(|| invalid("nonfinite hardware number"))?;
        }
        Value::Object(values) => {
            let mut items: Map<String, &RawValue> = serde_json::from_str(raw)?;
            for (key, item) in values {
                if needs_decimal(item) {
                    let field = items
                        .remove(key)
                        .ok_or_else(|| invalid("missing hardware field"))?;
                    restore(item, field.get())?;
                }
            }
        }
        Value::Array(values) => {
            let items: Vec<&RawValue> = serde_json::from_str(raw)?;
            if items.len() != values.len() {
                return Err(invalid("hardware array size"));
            }
            for (item, raw) in values.iter_mut().zip(items) {
                if needs_decimal(item) {
                    restore(item, raw.get())?;
                }
            }
        }
        _ => {}
    }
    Ok(())
}

fn assembly(q: &Value) -> bool {
    match q["op"].as_str() {
        Some("hardware_project") => q["brief"].get("instances").is_some(),
        Some("hardware_brief") => q.get("instances").is_some(),
        Some("review_open" | "review_replay") => q["package"]["brief"].get("instances").is_some(),
        Some("review_move") => q["step"].get("changes").is_some(),
        Some("module_assembly") => true,
        Some("fabrication_review") => q["design"]["source"]["op"] == "module_assembly",
        _ => false,
    }
}

pub(crate) fn decode(s: &str, rpc: bool) -> serde_json::Result<Value> {
    let mut v: Value = serde_json::from_str(s)?;
    if !rpc {
        if assembly(&v) && needs_decimal(&v) {
            restore(&mut v, s)?;
        }
    } else if v["params"]["arguments"]["topic"] == "hdi"
        && let Some(q) = v.pointer_mut("/params/arguments/query")
        && assembly(q)
        && needs_decimal(q)
    {
        let mut raw = s;
        for key in ["params", "arguments", "query"] {
            let fields: Map<String, &RawValue> = serde_json::from_str(raw)?;
            raw = fields
                .get(key)
                .ok_or_else(|| invalid("missing MCP field"))?
                .get();
        }
        restore(q, raw)?;
    }
    Ok(v)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn decimal_tokens_keep_escaped_keys_arrays_exponents_and_signed_zero() {
        let raw = r#"{"op":"review_move","step":{"changes":[{"op":"constrain","electr\u0069cal":{"bias_v":10892101332186005e-15,"dc_v":[-0.0, 10.892101332186005]}}]}}"#;
        for request in [
            raw.to_string(),
            format!(
                r#"{{"method":"tools/call","params":{{"arguments":{{"topic":"hdi","query":{raw}}}}}}}"#
            ),
        ] {
            let rpc = request != raw;
            let d = decode(&request, rpc).unwrap();
            let q = if rpc {
                &d["params"]["arguments"]["query"]
            } else {
                &d
            };
            let e = &q["step"]["changes"][0]["electrical"];
            assert_eq!(e["bias_v"], 10.892101332186005_f64);
            assert_eq!(e["bias_v"], e["dc_v"][1]);
            assert!(e["dc_v"][0].as_f64().unwrap().is_sign_negative());
        }
    }
}
