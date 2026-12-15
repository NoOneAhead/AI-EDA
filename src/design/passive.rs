//! Select only after placement, routing and artwork reconstruction. Keep failed
//! trials so a physical constraint cannot be confused with an electrical failure.
use super::*;
use crate::physics::copper::pulse;

#[derive(serde::Deserialize, Default)]
#[serde(deny_unknown_fields)]
struct Limits {
    max_vias: Option<u64>,
    max_length_um: Option<u64>,
}

type Winner = ((u64, u64, usize), usize, Snapshot);

pub(crate) fn run(q: &Value, out: Option<&Path>) -> Res<Value> {
    keys(
        q,
        "op width height layers source_peak_v source_ohm load_ohm pool targets max_parts budget keep pcb detail feedback",
        "passive_design",
    )?;
    let limits: Limits = serde_json::from_value(q.get("pcb").cloned().unwrap_or(json!({})))
        .map_err(|e| format!("E_PCB limits {e}"))?;
    let mut input = q.clone();
    input.as_object_mut().unwrap().remove("pcb");
    input.as_object_mut().unwrap().remove("feedback");
    input["op"] = json!("passive_synthesize");
    input["detail"] = json!(true);
    let mut circuits = pulse::run(&input)?;
    let mut trials = Vec::new();
    let mut best: Option<Winner> = None;
    let mut feasible = 0;
    for (i, c) in circuits["candidates"]
        .as_array()
        .ok_or("E_CIRCUIT candidates")?
        .iter()
        .enumerate()
    {
        let code = c["text"].as_str().ok_or("E_CIRCUIT text")?;
        let (header, body) = code.split_once('\n').ok_or("E_CIRCUIT header")?;
        for mode in ["graph", "automatic"] {
            let source = if mode == "graph" {
                format!("{header}\nrules placement=graph\n{body}")
            } else {
                code.to_owned()
            };
            let mut row = json!({"index":i,"placement":mode,"margin":c["margin_fraction"],"source_sha256":hash(&source),"ok":false});
            let candidate = Snapshot::build(source, None).and_then(|s| {
                let report = s.summary();
                if report["erc"] != "pass" || report["erc"] != c["erc"] {
                    return Err("E_ERC missing or inconsistent pin roles".into());
                }
                let vias = report["vias"].as_u64().ok_or("E_PCB vias")?;
                let length = report["length_um"].as_u64().ok_or("E_PCB length")?;
                row["vias"] = json!(vias);
                row["length_um"] = json!(length);
                if limits.max_vias.is_some_and(|max| vias > max) {
                    return Err(format!("E_LIMIT vias {vias}"));
                }
                if limits.max_length_um.is_some_and(|max| length > max) {
                    return Err(format!("E_LIMIT length_um {length}"));
                }
                if q.get("feedback").is_some() {
                    let mut circuit = c.clone();
                    circuit["pool"] = circuits["pool"].clone();
                    let evidence = physics::rc_feedback::evaluate(&s, &circuit, q)?;
                    let ok = evidence["ok"] == true;
                    row["feedback"] = evidence;
                    if !ok {
                        return Err(format!("E_PHYSICAL {}", row["feedback"]["failures"]));
                    }
                }
                // Checks every terminal against the films generated from this placement.
                fab::render(&s.d, &s.code, false)?;
                Ok(((vias, length, i), s))
            });
            match candidate {
                Ok((score, s)) => {
                    row["ok"] = json!(true);
                    feasible += 1;
                    if best.as_ref().is_none_or(|(v, _, _)| score < *v) {
                        best = Some((score, trials.len(), s))
                    }
                }
                Err(error) => row["error"] = json!(error),
            }
            trials.push(row);
        }
    }
    let mut answer = json!({"ok":best.is_some(),"qualified":false,"measured":false,
        "scope":"AC endpoint checks on ideal components; placement, routing and film readback. No fab approval.",
        "electrical":circuits["summary"],"attempts":trials.len(),"feasible":feasible,
        "priority":["via_count","length_um","electrical_rank"]});
    if let Some(((_, _, index), trial, s)) = best {
        if q.get("feedback").is_some() {
            answer["scope"] = json!(
                "RC with extracted copper R and port conditions on selected layouts. No fab approval."
            );
        }
        answer["erc"] = circuits["candidates"][index]["erc"].clone();
        answer["selected"] = trials[trial].clone();
        answer["selected"]["gain"] = circuits["candidates"][index]["gain"].clone();
        if let Some(points) = answer["selected"]["feedback"]["points"].as_array() {
            let loaded = points.iter().map(|p| p["gain"].clone()).collect::<Vec<_>>();
            answer["selected"]["ideal_gain"] = answer["selected"]["gain"].take();
            answer["selected"]["gain"] = json!(loaded);
            answer["selected"]["ideal_margin"] = answer["selected"]["margin"].take();
            answer["selected"]["margin"] =
                answer["selected"]["feedback"]["margin_fraction"].clone();
        }
        if let Some(dir) = out {
            answer["export"] = fab::export(&s.d, &s.code, dir, true)?;
        }
        if q["detail"] == true {
            let mut design = circuits["candidates"][index].take();
            design["text"] = json!(s.code);
            design["pcb"] = s.summary();
            answer["design"] = design;
            answer["pool"] = circuits["pool"].take();
            answer["profiles"] = circuits["profiles"].take();
        }
    } else {
        answer["reason"] = trials
            .first()
            .map(|x| x["error"].clone())
            .unwrap_or(json!("no electrical candidate in budget"));
    }
    if q["detail"] != true
        && let Some(feedback) = answer
            .get_mut("selected")
            .and_then(|s| s.get_mut("feedback"))
    {
        *feedback = json!({"ok":feedback["ok"],"level":feedback["level"],"margin_fraction":feedback["margin_fraction"],
                 "max_rating_fraction":feedback["max_rating_fraction"],"max_copper_loss_w":feedback["max_copper_loss_w"],
                 "max_ground_offset_v":feedback["max_ground_offset_v"],"solves":feedback["solves"],"residual_relative":feedback["residual_relative"],
                 "trace_sha256":hash(&feedback["trace"].to_string())});
    }
    if q["detail"] == true {
        answer["trials"] = Value::Array(trials);
    }
    Ok(answer)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn selection_and_rejection() {
        let mut q: Value =
            serde_json::from_str(include_str!("../../examples/acceptance/passive.json")).unwrap();
        q["detail"] = json!(true);
        let result = run(&q, None).unwrap();
        assert_eq!(result["ok"], true, "{result}");
        assert_eq!(result["erc"], "pass");
        let text = result["design"]["text"].as_str().unwrap();
        assert_eq!(hash(text), result["selected"]["source_sha256"]);
        let copy = Snapshot::build(text.to_string(), None).unwrap().summary();
        assert_eq!(copy["length_um"], result["selected"]["length_um"]);
        q["pcb"]["max_length_um"] = json!(1);
        let no = run(&q, None).unwrap();
        assert_eq!(no["ok"], false);
        assert_eq!(no["feasible"], 0);
        assert!(no["design"].is_null());
        q["pcb"]["max_via"] = json!(1);
        assert!(run(&q, None).is_err());
    }
}
