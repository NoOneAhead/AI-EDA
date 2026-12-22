//! Deterministic ranking. Timings are deliberately excluded from the
//! selection history so a cold run can match all package bytes.
use super::*;

type Rank = (u8, i64, usize, i64, usize);

fn evaluate(v: &Value, size: [i32; 2], index: usize, project: bool) -> Res<(Option<Rank>, Value)> {
    let review = &v["review"];
    let cand = &review["candidate"];
    let d = &v["design"];
    let area = i64::from(size[0]) * i64::from(size[1]);
    let mut row = json!({"size_um":size,"area_um2":area,"eligible":false,
        "status":v["status"],"holds":v["holds"],"open":v["open"]});
    if v["ok"] != true
        || (project && (review["ok"] != true || review["artifact"]["status"] != "ready"))
    {
        if let Some(x) = v["power"]["max_rise_k"].as_f64() {
            row["peak_rise_k"] = json!(x);
        }
        if let Some(cause) = v["earlier_attempts"]
            .as_array()
            .and_then(|a| a.iter().find_map(|t| t.get("error")))
        {
            row["error"] = cause.clone();
        }
        return Ok((None, row));
    }
    let board = if cand["board"].is_object() {
        cand
    } else if d["board"].is_object() {
        d
    } else {
        &d["solution"]
    };
    if project || board["board"]["size"].is_array() {
        require(
            board["board"]["size"] == json!(size),
            "E_SIZING solver changed the requested rectangle",
        )?;
    }
    let mut vias = 0;
    let mut length = 0;
    if board["routes"].is_array() {
        let runs: Vec<Run> = parse(&board["routes"])?;
        vias = runs.iter().map(|r| r.vias.len()).sum();
        length = runs.iter().map(Run::length).sum();
        row["vias"] = json!(vias);
        row["track_um"] = json!(length);
        row["key"] = board["key"].clone();
    }
    let probe = &d["thermal_sensitivity"];
    let mut band = 3;
    if let Some(limit) = probe["limit_k"].as_f64() {
        let peak = probe["rows"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|r| r["max_rise_k"].as_f64())
            .chain(probe["nominal_k"].as_f64())
            .chain(review["power"]["max_rise_k"].as_f64())
            .reduce(f64::max);
        row["mesh"] = probe["status"].clone();
        row["limit_k"] = json!(limit);
        row["peak_rise_k"] = json!(peak);
        if let Some(peak) = peak {
            if peak > limit || probe["status"] == "FAIL" {
                row["status"] = json!("thermal_mesh_limit_exceeded");
                return Ok((None, row));
            }
            if probe["status"] == "screened" {
                band = if peak <= 0.9 * limit {
                    0
                } else if peak <= 0.95 * limit {
                    1
                } else {
                    2
                };
            }
        }
    }
    row["thermal_band"] = json!(band);
    row["eligible"] = json!(true);
    Ok((Some((band, area, vias, length, index)), row))
}

/// Avoid trading a large increase in drilling for a negligible area saving.
/// Within the best thermal band, compare via counts and lengths for boards
/// up to ten percent larger than the smallest eligible rectangle.
fn choose(eligible: Vec<(Rank, Value)>) -> Option<(Rank, Value)> {
    let (band, area) = eligible.iter().map(|(r, _)| (r.0, r.1)).min()?;
    eligible
        .into_iter()
        .filter(|(r, _)| r.0 == band && 10 * r.1 <= 11 * area)
        .min_by_key(|(r, _)| (r.2, r.3, r.1, r.4))
}

pub(in crate::hdi) fn explore(
    plan: Plan,
    deadline: Option<Instant>,
    project: bool,
    mut solve: impl FnMut([i32; 2]) -> V,
) -> V {
    let mut history = plan.record;
    let mut trials = vec![];
    let mut eligible = Vec::new();
    let mut failure = None;
    let mut expired = false;
    for (i, &size) in plan.sizes.iter().enumerate() {
        if deadline.is_some_and(|t| Instant::now() >= t) {
            expired = true;
            break;
        }
        let outcome = solve(size).and_then(|v| {
            let (rank, row) = evaluate(&v, size, i, project)?;
            Ok((v, rank, row))
        });
        match outcome {
            Err(e) => {
                trials.push(json!({"size_um":size,"eligible":false,"status":"rejected","error":e}))
            }
            Ok((v, rank, row)) => {
                if let Some(score) = rank {
                    eligible.push((score, v));
                } else if failure.is_none() {
                    failure = Some(v);
                }
                trials.push(row);
            }
        }
        if deadline.is_some_and(|t| Instant::now() >= t) {
            expired = true;
            break;
        }
    }
    history["trials"] = Value::Array(trials);
    let best = if expired { None } else { choose(eligible) };
    let mut full = if let Some((score, v)) = best {
        history["selected"] = json!(score.4);
        v
    } else {
        // Do not publish a partial winner when the joint budget expires.
        let mut v =
            failure.unwrap_or_else(|| json!({"earlier_attempts":[],"engine":"outline_search"}));
        v["ok"] = json!(false);
        v["status"] = json!(if expired {
            "time_budget"
        } else {
            "no_feasible_outline"
        });
        history["selected"] = Value::Null;
        v
    };
    full["sizing"] = history;
    Ok(full)
}

pub(in crate::hdi) fn report(full: &Value, detail: bool, out: &mut Value) {
    if let Some(record) = full.get("sizing") {
        let Some(trials) = record["trials"].as_array() else {
            return;
        };
        if detail {
            out["sizing"] = record.clone();
            return;
        }
        let mut brief = json!({"policy":record["policy"],"trials":trials.len(),
           "eligible":trials.iter().filter(|r|r["eligible"]==true).count()});
        if let Some(best) = record["selected"]
            .as_u64()
            .and_then(|i| trials.get(i as usize))
        {
            for k in [
                "size_um",
                "area_um2",
                "vias",
                "track_um",
                "peak_rise_k",
                "mesh",
            ] {
                if let Some(v) = best.get(k) {
                    brief[k] = v.clone();
                }
            }
            if full.get("execution").is_some() {
                brief["evidence"] = json!("sizing.json");
            }
        } else {
            brief["first"] = record["trials"][0].clone();
            brief["next"] = json!(
                "Inspect detail=true. Revisit edge banks, the allowed dimensions or the shared search budget."
            );
        }
        out["sizing"] = brief;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn cooler_candidates_first_then_area_window_and_hole_count() {
        let rows = [
            (3, 50, 1, 100, 0),
            (0, 110, 5, 250, 1),
            (0, 100, 8, 120, 2),
            (0, 111, 2, 120, 3),
            (1, 90, 1, 60, 4),
            (0, 110, 5, 180, 5),
            (0, 110, 5, 180, 6),
        ];
        let (winner, _) = choose(rows.into_iter().map(|r| (r, Value::Null)).collect()).unwrap();
        assert_eq!(winner.4, 5);
    }

    #[test]
    fn mesh_failure_overrules_nominal_artifact() {
        let v = json!({"ok":true,"review":{"ok":true,"artifact":{"status":"ready"},
          "candidate":{"board":{"size":[40000,30000]},"routes":[]}},
          "design":{"thermal_sensitivity":{"limit_k":30,"nominal_k":25,"status":"FAIL",
              "rows":[{"max_rise_k":24.2},{"max_rise_k":31.4}]}}});
        let (rank, row) = evaluate(&v, [40000, 30000], 0, true).unwrap();
        assert!(rank.is_none());
        assert_eq!(row["status"], "thermal_mesh_limit_exceeded");
        assert_eq!(row["peak_rise_k"], 31.4);
        assert!(evaluate(&v, [39000, 30000], 0, true).is_err());
    }
}
