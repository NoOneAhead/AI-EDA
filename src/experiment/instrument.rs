//! Strictly local transcript evaluator. No bus, sockets, FFI or executable command strings.
use super::*;
fn catalog() -> Value {
    json!({"dmm":["voltage","current","resistance"],"scope":["voltage","time","trigger"],"supply":["set_voltage","limit_current","readback"],"load":["set_current","readback"],"generator":["amplitude","frequency","trigger"],"lcr":["inductance","capacitance","resistance"],"temperature":["temp_c"],"logic":["levels","time","trigger"]})
}
fn scpi(q: &Value) -> Res<Value> {
    if let Some(v) = q.get("request") {
        let line = text(v)?.trim();
        check(
            line.len() <= 256 && !line.contains(['\r', '\n', ';']),
            "single query only",
        )?;
        let (head, args) = line.split_once(' ').unwrap_or((line, ""));
        let root = head
            .strip_suffix('?')
            .ok_or("E_LAB read queries only")?
            .trim_start_matches(':');
        check(
            root.split(':').all(|a| {
                !a.is_empty() && a.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'*')
            }) && args
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b" (),.@-+:".contains(&b)),
            "SCPI header",
        )?;
        return Ok(json!({"query":root.to_ascii_uppercase(),"arguments":args,"executed":false}));
    }
    let bytes = if q["bytes"].is_array() {
        list(&q["bytes"])
            .iter()
            .map(|v| {
                v.as_u64()
                    .and_then(|i| u8::try_from(i).ok())
                    .ok_or("E_LAB byte")
            })
            .collect::<Result<Vec<_>, _>>()?
    } else {
        text(&q["response"])?.as_bytes().to_vec()
    };
    if bytes.first() == Some(&b'#') {
        let n = bytes
            .get(1)
            .filter(|b| matches!(**b, b'1'..=b'9'))
            .ok_or("E_LAB definite block required")?
            - b'0';
        let a = 2 + n as usize;
        let field = bytes.get(2..a).ok_or("E_LAB short length")?;
        check(field.iter().all(u8::is_ascii_digit), "SCPI block length")?;
        let len = std::str::from_utf8(field)
            .map_err(err)?
            .parse::<usize>()
            .map_err(err)?;
        check(
            bytes
                .get(a + len..)
                .is_some_and(|r| matches!(r, b"" | b"\n" | b"\r\n")),
            "SCPI block length mismatch",
        )?;
        return Ok(compact(
            json!({"length":len,"payload":bytes[a..a+len]}),
            q,
            &["payload"],
        ));
    }
    let line = std::str::from_utf8(&bytes).map_err(err)?.trim();
    check(
        !line.is_empty() && !line.contains(['\r', '\n']),
        "single response",
    )?;
    let mut data = vec![];
    let mut field = String::new();
    let mut quote = false;
    let mut chars = line.chars().peekable();
    while let Some(c) = chars.next() {
        match c {
            '"' if quote && chars.peek() == Some(&'"') => {
                field.push(c);
                chars.next();
            }
            '"' => quote = !quote,
            ',' if !quote => {
                data.push(field.trim().to_owned());
                field.clear()
            }
            _ => field.push(c),
        }
    }
    check(!quote, "unterminated quoted field")?;
    data.push(field.trim().to_owned());
    Ok(json!({"fields":data,"executed":false}))
}
fn session(q: &Value) -> Res<Value> {
    let kind = text(&q["class"])?;
    let cat = catalog();
    let cap = &cat[kind];
    check(cap.is_array(), "instrument class")?;
    let max_v = positive(&q["limits"]["volts"])?;
    let max_a = positive(&q["limits"]["amps"])?;
    let timeout = positive(&q["limits"]["timeout_ms"])?;
    let mut state = json!({"volts":0,"amps":0,"enabled":false,"halt":null});
    let mut log = vec![];
    for cmd in list(&q["actions"]) {
        check(state["halt"].is_null(), "latched stop")?;
        let action = text(&cmd["op"])?;
        let elapsed = n(cmd, "elapsed_ms", 0.)?;
        check(elapsed >= 0., "negative time")?;
        let mut result = Value::Null;
        if elapsed > timeout || matches!(action, "disconnect" | "abort" | "estop") {
            state["halt"] = json!(if elapsed > timeout { "timeout" } else { action });
        } else {
            match action {
                "set" => {
                    check(
                        matches!(kind, "supply" | "load" | "generator")
                            && q["allow_output"] == true,
                        "simulated outputs locked",
                    )?;
                    let volts = num(&cmd["volts"])?;
                    let amps = num(&cmd["amps"])?;
                    if !(0. ..=max_v).contains(&volts) || !(0. ..=max_a).contains(&amps) {
                        state["halt"] = json!("limit")
                    } else {
                        state["volts"] = json!(volts);
                        state["amps"] = json!(amps);
                        state["enabled"] = json!(true)
                    }
                }
                "off" => state["enabled"] = json!(false),
                "readback" => result = state.clone(),
                "measure" => {
                    let chan = &q["channels"][text(&cmd["channel"])?];
                    check(
                        list(cap).contains(&chan["quantity"]),
                        "capability or channel",
                    )?;
                    let y = num(&cmd["truth"])? * n(chan, "scale", 1.)? + n(chan, "offset", 0.)?;
                    check(y.is_finite(), "range overflow")?;
                    result = json!({"value":y,"unit":text(&chan["unit"])?,"overrange":y.abs()>positive(&chan["range"])?,"sigma":positive(&chan["sigma"])?,"net":text(&chan["net"])?})
                }
                _ => return Err(err("unknown action")),
            }
        }
        if !state["halt"].is_null() {
            state["enabled"] = json!(false)
        }
        log.push(json!({"action":cmd,"state":state,"result":result}));
    }
    Ok(
        json!({"kind":"transcript","status":if state["halt"].is_null(){"simulated"}else{"stopped"},"state":state,"log":log,"evidence_source":"synthetic","uncertainty":"declared by channel","validation_scope":"virtual state only","provenance":{"configuration":q}}),
    )
}
pub(super) fn run(q: &Value) -> Res<Value> {
    if q["op"] == "scpi" {
        return scpi(q);
    }
    if q["mode"] == "replay" {
        let (id, r) = record(local(&q["record"])?)?;
        check(r["kind"] == "transcript", "not a transcript")?;
        let mut replay = session(&r["provenance"]["configuration"])?;
        check(
            replay["log"] == r["log"] && replay["state"] == r["state"],
            "transcript mismatch",
        )?;
        replay["replayed"] = json!(id);
        return Ok(compact(replay, q, &["log", "provenance"]));
    }
    if q.get("actions").is_none() {
        return Ok(
            json!({"capabilities":catalog(),"formats":["csv","json","f64le","SCPI definite block"],"transports":["local","simulated","replay"],"disabled":["UART","USB CDC","TCP/IP","VISA","live_readonly","live_control"],"parameters":["channels","range","rate_hz","trigger","bandwidth_hz","limits","calibration"],"verified_devices":[]}),
        );
    }
    check(
        q["mode"] == "simulated" && q["actions"].is_array(),
        "explicit simulated mode required",
    )?;
    let mut spec = q.clone();
    spec.as_object_mut().unwrap().remove("out");
    let mut r = session(&spec)?;
    save(q, &mut r)?;
    Ok(compact(r, q, &["log", "provenance"]))
}
