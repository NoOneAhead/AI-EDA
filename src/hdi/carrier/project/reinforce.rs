//! Rebuild feed, cooling and surface copper as a transaction. A cut or
//! thermal response for an earlier route never authorizes the final route.
use super::*;

fn key(routes: &[Run]) -> String {
    hash(&json!(routes).to_string())
}

fn stress(c: &Value) -> V {
    let mut s = c.clone();
    // Same weak-exposure sensitivity condition as the retained heat replay.
    s["h_w_m2k"] = json!(number(c, "h_w_m2k")?.min(7.0));
    s["heat_model"] = json!("slices");
    s["pitch_um"] = json!(200);
    s["plane_refinement"] = json!(1);
    Ok(s)
}

fn thermal(d: &Value, b: &Board, runs: &[Run], conditions: &Value, log: &mut Vec<Value>) -> V {
    let report = check(d, b, runs, conditions)?;
    let result = &report["result"];
    require(
        result["converged"] == true
            && number(result, "balance_w")?.abs() < 1e-7
            && result["board"] == b.key,
        "stress convergence or energy balance",
    )?;
    log.push(json!({"board":b.key,"route_sha256":key(runs),"rise_k":result["max_rise_k"],
        "balance_w":result["balance_w"],"rail_margin_v":report["rail_margin_v"],
        "hotspot":result["hotspot"],"ok":report["ok"],"thermal_margin_k":result["thermal_margin_k"]}));
    Ok(report)
}

pub(super) fn try_repair(
    d: &Value,
    b: &Board,
    original: &[Run],
    evidence: &Value,
    log: &mut Value,
) -> Res<(Option<Board>, Vec<Run>)> {
    let domain = feed::Domain::read(b, evidence)?;
    let bypass = &d["bypass"];
    let cases = d["physical"]["cases"].as_array().ok_or("supply cases")?;
    let (mut runs, tree) = domain.search(b, original, bypass, cases)?;
    log["tree"] = tree;
    require(!runs.is_empty(), "no improved feed tree")?;
    let mut before_move = None;
    let relocated = match clearance::isolate(b, &runs, bypass, &d["timing"]) {
        Ok(Some((new_board, new_runs, trace))) => {
            fabrication::terminals(&d["schematic"], &new_board)?;
            log["isolation"] = trace;
            before_move = Some(runs);
            runs = new_runs;
            Some(new_board)
        }
        Ok(None) => None,
        Err(e) => {
            log["isolation"] = json!({"skipped":e});
            None
        }
    };
    let b = relocated.as_ref().unwrap_or(b);
    let before = key(&runs);
    let mut surface = pocket::repair(b, &mut runs, bypass)?;
    surface["before_sha256"] = json!(before);
    surface["route_sha256"] = json!(key(&runs));
    log["pockets"] = surface;
    require(log["pockets"]["resolved"] == true, "unresolved pocket")?;
    let c = stress(&worst_case(d)?["conditions"])?;
    log["stress"] = c.clone();
    log["thermal"] = json!([]);
    log["stages"] = json!([]);
    for transfer in [false, true] {
        let solved = thermal(d, b, &runs, &c, log["thermal"].as_array_mut().unwrap())?;
        if solved["ok"] == true {
            // Search reserve, not an acceptance tolerance. Reuse the existing
            // cold pre-balance solve, including its original route digest.
            let prior = number(&solved["result"], "thermal_margin_k")?;
            if prior < 0.10 * number(&c, "max_rise_c")? {
                let mut active = solved["result"].clone();
                active["route_sha256"] =
                    log["thermal"].as_array().unwrap().last().unwrap()["route_sha256"].clone();
                let mut phase = json!({"accepted":false,"thermal":[]});
                let branch = (|| -> Res<Vec<Run>> {
                    let (trial, trace) = thermal_repair::flare::propose(
                        b,
                        &runs,
                        bypass,
                        &c,
                        &active,
                        &domain.no_taps,
                    )?;
                    phase["proposal"] = trace;
                    require(trial != runs, "no supported improvement")?;
                    let joint = domain.verify(b, &trial, cases)?;
                    phase["bound"] = joint["bound"].clone();
                    let next = thermal(d, b, &trial, &c, phase["thermal"].as_array_mut().unwrap())?;
                    require(
                        next["ok"] == true
                            && number(&next["result"], "thermal_margin_k")? > prior + 1e-6,
                        "no thermal gain or rail failure",
                    )?;
                    phase["restore"] = json!(
                        runs.iter()
                            .zip(&trial)
                            .filter_map(|(x, y)| (x != y).then_some(x))
                            .collect::<Vec<_>>()
                    );
                    Ok(trial)
                })();
                match branch {
                    Ok(trial) => {
                        runs = trial;
                        phase["accepted"] = json!(true);
                    }
                    Err(why) => phase["rejected"] = json!(why),
                }
                log["flare"] = phase;
            }
            break;
        }
        require(
            number(&solved["result"], "thermal_margin_k")? < 0.,
            "nonthermal failure",
        )?;
        let (next, trace) = thermal_repair::propose_with_envelope(
            b,
            &runs,
            bypass,
            std::slice::from_ref(&c),
            std::slice::from_ref(&solved["result"]),
            transfer,
            &d["physical"]["cases"],
            &domain.no_taps,
        )?;
        let mut step = json!({"proposal":trace});
        if next != runs {
            match domain.verify(b, &next, cases) {
                Ok(v) => {
                    step["bound"] = v["bound"].clone();
                    runs = next;
                }
                Err(e) => step["rejected"] = json!(e),
            }
        }
        log["stages"].as_array_mut().unwrap().push(step);
    }
    let (bridged, trace) = copper_bridge::explore(b, &runs, bypass, true)?;
    log["balance"] = trace;
    if log["flare"]["accepted"] == true {
        log["flare"]["before_balance"] = json!(
            runs.iter()
                .zip(&bridged)
                .filter_map(|(x, y)| (x != y).then_some(x))
                .collect::<Vec<_>>()
        );
    }
    if let Some(before) = before_move {
        require(
            before
                .iter()
                .map(|r| &r.net)
                .eq(bridged.iter().map(|r| &r.net)),
            "changed run order",
        )?;
        log["isolation"]["restore"] = json!(
            before
                .iter()
                .zip(&bridged)
                .filter_map(|(a, z)| (a != z).then_some(a))
                .collect::<Vec<_>>()
        );
    }
    require(
        b.verify(&bridged)?.is_empty() && route::power_audit(b, &bridged)?["ok"] == true,
        "surface balance breaks connectivity or power paths",
    )?;
    check_links(b, &bridged, bypass)?;
    log["final"] = domain.verify(b, &bridged, cases)?;
    let result = thermal(d, b, &bridged, &c, log["thermal"].as_array_mut().unwrap())?;
    require(
        result["ok"] == true,
        "final weak exposure or voltage failure",
    )?;
    Ok((relocated, bridged))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn stress_cannot_relax_poor_convection_or_mutate_declared_load() {
        for h in [4.0_f64, 7., 10.] {
            let c = json!({"h_w_m2k":h,"watts":{"part.pin":0.07},"max_rise_c":30.});
            let s = stress(&c).unwrap();
            assert_eq!(s["h_w_m2k"], h.min(7.0));
            assert_eq!(s["watts"], c["watts"]);
            assert_eq!(c["h_w_m2k"], h);
            assert_eq!(s["max_rise_c"], 30.);
        }
        assert!(stress(&json!({})).is_err());
    }
}
