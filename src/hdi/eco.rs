//! Stateless post-review ECO. Rebuild the baseline instead of trusting the
//! previous key, and only advance the returned revision on a verified branch.
use super::*;
pub(super) mod local;

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
pub(super) enum Edit {
    Move {
        id: String,
        at: Pt,
        rot: Option<i32>,
    },
}
#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum Action {
    Snapshot,
    Preview,
    Undo,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    action: Action,
    design: Value,
    previous: Value,
    fixture: Option<Value>,
    revision: Option<String>,
    base_revision: Option<String>,
    candidate: Option<Value>,
    #[serde(default)]
    edits: Vec<Edit>,
    #[serde(default)]
    budget: usize,
    #[serde(default)]
    detail: bool,
}

fn review(d: &Value, fixture: Option<&Value>, repair: bool) -> V {
    let mut q = json!({"op":"fabrication_review","design":d,"repair":repair,"detail":true});
    if let Some(f) = fixture {
        q["fixture"] = f.clone()
    }
    fabrication::run(&q, None)
}
fn changed_design(d: &Value, b: &Board, r: &[Run]) -> V {
    let mut d = d.clone();
    if d.get("key").is_some() {
        d["key"] = json!(b.key);
    }
    let routing = if d.get("solution").is_some() {
        d["solution"]["board"] = json!(b.d);
        &mut d["solution"]
    } else {
        d["board"] = json!(b.d);
        &mut d["result"]
    };
    routing["routes"] = json!(r);
    if routing.get("key").is_some() {
        routing["key"] = json!(b.key);
    }
    // Only the routing array is derived. An electrothermal object remains
    // subject to its original screens and must not be overwritten.
    if routing["coupled"].is_array() {
        routing["coupled"] = json!(pair::review(b, r)?);
    }
    Ok(d)
}
// Timing and solver internals do not participate. Only the independently
// recomputed review can supply the operative state, including the fixture.
fn check_witness(actual: &Value, witness: &Value) -> Res<()> {
    for field in [
        "key", "base_key", "board", "routes", "ok", "status", "nets", "fixture", "contacts",
        "open", "missing", "added",
    ] {
        require(
            actual.get(field).is_some() && actual[field] == witness[field],
            &format!("ECO stale witness {field}"),
        )?;
    }
    Ok(())
}
fn revision(context: &str, candidate: &Value) -> String {
    hash(
        &json!([
            context,
            session::digest(candidate),
            candidate["fixture"],
            candidate["contacts"]
        ])
        .to_string(),
    )
}
fn issue(r: &Request, stamp: &str, current: &Value, state: &str) -> Value {
    let mut out = json!({"ok":true,"status":state,"revision":stamp,"key":current["key"],"retained":current["routes"].as_array().map(Vec::len),"updated":false});
    if r.detail {
        out["current"] = current.clone();
    }
    out
}
fn evaluate(
    r: &Request,
    base: &str,
    original: &Value,
    next: &Board,
    runs: &[Run],
    delta: Value,
) -> V {
    let d = changed_design(&r.design, next, runs)?;
    let mut checked = review(&d, Some(&original["fixture"]), false)?;
    let candidate = checked["candidate"].take();
    checked.as_object_mut().unwrap().remove("candidate");
    require(
        candidate["key"] == next.key && candidate["routes"] == json!(runs),
        "unexpected review reroute",
    )?;
    let contacts = candidate["contacts"] == original["contacts"];
    let ok = checked["ok"] == true && contacts;
    let stamp = revision(base, &candidate);
    if matches!(r.action, Action::Undo) {
        require(
            ok && r.revision.as_ref() == Some(&stamp),
            "stale ECO candidate",
        )?;
        check_witness(&candidate, r.candidate.as_ref().unwrap())?;
        return Ok(issue(r, base, original, "restored"));
    }
    let mut ans = json!({
        "ok":ok,"status":if ok{"candidate"}else{"held"},"updated":ok,
        "revision":if ok{stamp.as_str()}else{base},
        "key":if ok{&candidate["key"]}else{&original["key"]},
        "change":delta,"contacts_preserved":contacts,
        "link_ok":candidate["verification"]["link"]["ok"],"holds":checked["holds"],
        "geometry_dft":candidate["status"],"artifact":checked["artifact"]["manifest_sha256"]
    });
    if r.detail {
        ans["review"] = checked;
        ans["candidate"] = candidate;
    } else {
        ans["change"].as_object_mut().unwrap().remove("details");
        if let Some(v) = ans["change"]["touched"].as_array_mut() {
            v.truncate(8)
        }
    }
    Ok(ans)
}

pub(super) fn run(q: &Value) -> V {
    let start = Instant::now();
    let r: Request = parse(q)?;
    require(
        r.op == "route_eco" && r.budget <= 100000,
        "local ECO request",
    )?;
    let undo = matches!(r.action, Action::Undo);
    let snapshot = matches!(r.action, Action::Snapshot);
    require(
        if snapshot {
            r.edits.is_empty() && r.revision.is_none() && r.budget == 0
        } else {
            !r.edits.is_empty() && r.revision.is_some()
        },
        "snapshot/edits",
    )?;
    require(
        r.candidate.is_some() == undo && r.base_revision.is_some() == undo,
        "undo witness",
    )?;
    let baseline = review(&r.design, r.fixture.as_ref(), true)?;
    let original = &baseline["candidate"];
    check_witness(original, &r.previous)?;
    require(original["ok"] == true, "baseline requires geometry and DFT")?;
    // Bind the exact input design as well as regenerated physical artwork.
    let context = hash(&r.design.to_string());
    let base = revision(&context, original);
    let mut m = local::Meter {
        cap: r.budget,
        ..Default::default()
    };
    let mut local_us = 0;
    let mut out = if snapshot {
        issue(&r, &base, original, "snapshot")
    } else {
        let supplied = if undo {
            r.base_revision.as_ref()
        } else {
            r.revision.as_ref()
        };
        require(supplied == Some(&base), "stale ECO baseline")?;
        let lib = library()?;
        let b = Board::compile(parse(&original["board"])?, &lib)?;
        let seed: Vec<Run> = parse(&original["routes"])?;
        let mark = Instant::now();
        let attempt = local::apply(&b, &seed, &r.edits, &mut m, &lib);
        local_us = mark.elapsed().as_micros();
        let attempted = attempt
            .and_then(|(board, runs, delta)| evaluate(&r, &base, original, &board, &runs, delta));
        match attempted {
            Ok(v) => v,
            Err(e) if !undo => {
                let mut ans = issue(&r, &base, original, "rejected");
                ans["ok"] = json!(false);
                ans["rejection"] = json!(e);
                ans["blocked"] = json!(m.blocked);
                ans["affected"] = json!(m.active);
                if !r.detail
                    && let Some(v) = ans["affected"].as_array_mut()
                {
                    v.truncate(8)
                }
                ans
            }
            Err(e) => return Err(e),
        }
    };
    out["baseline_ok"] = baseline["ok"].clone();
    out["baseline_holds"] = baseline["holds"].clone();
    out["base_revision"] = json!(base);
    out["budget"] = json!(r.budget);
    out["expanded"] = json!(m.work);
    out["local_us"] = json!(local_us);
    out["elapsed_us"] = json!(start.elapsed().as_micros());
    out["qualified"] = json!(false);
    out["measured"] = json!(false);
    out["release"] = json!(false);
    out["scope"] = json!(
        "Immutable SMD edit. Cold fabrication, existing contacts and declared screens only. Recheck placement-sensitive electrical behavior and independent CAM."
    );
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn revision_binds_fixture_copper_and_reference_design() {
        let mut state = json!({"key":"abc","routes":[{"net":"x","lines":[[0,0]]}],"contacts":[],"fixture":{"position_um":60}});
        let baseline = revision("A", &state);
        assert_ne!(revision("B", &state), baseline);
        state["routes"][0]["lines"] = json!([]);
        assert_ne!(revision("A", &state), baseline);
        state["routes"][0]["lines"] = json!([[0, 0]]);
        assert_eq!(revision("A", &state), baseline);
        state["fixture"]["position_um"] = json!(70);
        assert_ne!(revision("A", &state), baseline);
    }

    #[test]
    fn missing_or_stale_evidence_is_not_a_snapshot() {
        let z = json!({});
        assert!(check_witness(&z, &z).is_err());
        let a = json!({"key":"abc","base_key":"b","board":{},"routes":[],"ok":true,
            "status":"geometry_pass","nets":[],"fixture":{},"contacts":[],"open":[],"missing":[],"added":[]});
        assert!(check_witness(&a, &a).is_ok());
        let mut z = a.clone();
        z["contacts"] = json!(["edited"]);
        assert!(check_witness(&a, &z).is_err());
    }
}
