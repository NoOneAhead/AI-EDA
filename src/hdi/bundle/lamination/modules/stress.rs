//! Additional hypothetical material and convection cases. These only screen
//! a routed proposal. They never replace the ordered laminate or CAM geometry.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Case {
    basis: String,
    h_w_m2k: f64,
    #[serde(default)]
    copper_delta_um: [i16; 4],
    #[serde(default)]
    dielectric_delta_um: [i16; 3],
}

pub(super) fn validate(cases: &[Case]) -> Res<()> {
    require(cases.len() <= 4, "at most four stack stress cases")?;
    let mut seen = Set::new();
    for c in cases {
        require(
            !c.basis.trim().is_empty()
                && c.basis.len() <= 512
                && (0.1..=500.).contains(&c.h_w_m2k)
                && seen.insert((
                    c.h_w_m2k.to_bits(),
                    c.copper_delta_um,
                    c.dielectric_delta_um,
                )),
            "duplicate or invalid cooling and stack case",
        )?;
    }
    Ok(())
}

fn sample(s: &Value, c: &Value, key: &str, i: usize) -> V {
    let margin = s["terminals"]
        .as_array()
        .ok_or("E_STACK missing rail margins")?
        .iter()
        .map(|v| number(v, "drop_margin_mv"))
        .collect::<Res<Vec<_>>>()?
        .into_iter()
        .reduce(f64::min)
        .ok_or("E_STACK no rail margins")?;
    let rise = number(s, "max_rise_k")?;
    require(
        s["board"] == key
            && s["basis"] == c["basis"]
            && s["pitch_um"] == c["pitch_um"]
            && s["plane_refinement"] == c["plane_refinement"]
            && s["heat_model"] == c["heat_model"]
            && s["converged"] == true
            && number(s, "balance_w")?.abs() < 1e-7
            && s["ok"] == (rise <= number(c, "max_rise_c")? && margin >= 0.),
        "invalid stress solution",
    )?;
    Ok(
        json!({"case":i,"pitch_um":s["pitch_um"],"plane_refinement":s["plane_refinement"],
        "max_rise_k":rise,"hotspot":s["hotspot"],"min_drop_margin_mv":margin,
        "balance_w":s["balance_w"],"copper_w":s["copper_w"],"converged":true,"ok":s["ok"]}),
    )
}

// Only surviving proposals pay for the explicitly requested contact grids.
// All loads and limits come from the routed project, including on stressed decks.
pub(super) fn contacts(
    board: &Board,
    runs: &[Run],
    cases: &[Value],
    policy: &Options,
    trial: &mut Value,
    deadline: Instant,
) -> Res<bool> {
    if policy.contact_grids_um.is_empty() {
        return Ok(true);
    }
    let limit = number(&policy.package["common"], "max_temperature_rise_c")?;
    let base = number(trial, "peak_k")?;
    let mut peak = 0_f64;
    trial["contacts"] = json!([]);
    let scope = physics::rail::batch::Scope::new(board, runs);
    let film = trial.get("h_w_m2k").cloned();
    let indices: Vec<_> = (0..cases.len()).collect();
    for &[h, step] in &policy.contact_grids_um {
        let solve = |i: usize| -> Res<_> {
            let case = &cases[i];
            require(Instant::now() < deadline, "contact time budget")?;
            let mut c = case["conditions"].clone();
            c["pitch_um"] = json!(h);
            c["plane_refinement"] = json!(2);
            c["heat_model"] = json!("refined");
            c["child_pitch_um"] = json!(step);
            c["face_copper"] = json!(true);
            c["wall_anchor"] = json!(true);
            if let Some(film) = &film {
                c["h_w_m2k"] = film.clone();
            }
            let q = json!({"op":"rail_audit","conditions":c});
            Ok((c, scope.audit(&q)))
        };
        let complete = physics::rail::batch::ordered(
            &policy.package["common"]["budget"],
            true,
            &indices,
            solve,
            |i, result| {
                let (c, answer) = result?;
                require(Instant::now() < deadline, "contact time budget")?;
                let answer = match answer {
                    Ok(value) => value,
                    Err(e) => {
                        trial["reason"] = json!("incomplete_contact");
                        trial["error"] = json!(e);
                        trial["contact_stop"] = json!({"case":i,"grid_um":[h,step]});
                        return Ok(false);
                    }
                };
                let mut v = sample(&answer, &c, &board.key, i)?;
                let g = &answer["refined"];
                require(
                    g["child_pitch_um"] == step
                        && g["face_copper"]["wall_anchor"].is_object()
                        && answer["mesh_qualified"] == false
                        && number(g, "max_wall_relative_error")? < 1e-8,
                    "inconsistent contact grid",
                )?;
                v["child_pitch_um"] = json!(step);
                v["cells"] = g["cells"].clone();
                v["hotspot_region_um"] = g["hotspot_region_um"].clone();
                let margin = number(&v, "min_drop_margin_mv")?;
                peak = peak.max(number(&v, "max_rise_k")?);
                trial["contacts"].as_array_mut().unwrap().push(v);
                trial["contact_peak_k"] = json!(peak);
                trial["peak_k"] = json!(base.max(peak));
                if trial.get("rise_margin_k").is_some() {
                    trial["rise_margin_k"] = json!(limit - base.max(peak));
                }
                let reason = if peak > limit {
                    "contact_rise_limit"
                } else if margin < 0. {
                    "contact_dc_drop"
                } else if limit - peak < policy.min_rise_margin_k {
                    "contact_rise_margin"
                } else {
                    return Ok(true);
                };
                trial["status"] = json!("FAIL");
                trial["reason"] = json!(reason);
                Ok(false)
            },
        )?;
        if !complete {
            return Ok(false);
        }
    }
    Ok(true)
}

impl Case {
    pub(super) fn evaluate(
        &self,
        origin: &Board,
        runs: &[Run],
        cases: &[Value],
        policy: &Options,
        trial: &mut Value,
        deadline: Instant,
    ) -> Res<()> {
        let mut deck = origin.d.clone();
        require(
            deck.copper.len() == 4 && deck.dielectric.len() == 3,
            "stress requires four layers",
        )?;
        for (t, d) in deck
            .copper
            .iter_mut()
            .zip(self.copper_delta_um)
            .chain(deck.dielectric.iter_mut().zip(self.dielectric_delta_um))
        {
            *t += i32::from(d);
        }
        trial["copper_um"] = json!(deck.copper);
        trial["dielectric_um"] = json!(deck.dielectric);
        trial["h_w_m2k"] = json!(self.h_w_m2k);
        let b = Board::compile(deck, &library()?)?;
        require(
            b.verify(runs)?.is_empty(),
            "incompatible geometry under stack stress",
        )?;
        trial["board"] = json!(b.key);
        let common = &policy.package["common"];
        let limit = number(common, "max_temperature_rise_c")?;
        let base = &cases[0]["conditions"];
        let pitch = parse(&base["pitch_um"])?;
        let fine = carrier::thermal_repair::mixed::pitches(b.d.size, b.n(), pitch);
        require(fine.len() == 2, "stress needs two finer pitches")?;
        // Try the finer grids first. Finish a whole set of independent
        // channel/corner jobs in declaration order before checking its limit.
        let mut peak = 0_f64;
        let mut margin = f64::INFINITY;
        for (h, refine) in [
            (fine[0], 2),
            (fine[1], 2),
            (pitch, parse(&base["plane_refinement"])?),
        ] {
            require(Instant::now() < deadline, "stress time budget")?;
            let mut batch = Vec::new();
            for case in cases {
                let mut c = case["conditions"].clone();
                require(
                    c["pitch_um"] == pitch
                        && c["plane_refinement"] == base["plane_refinement"]
                        && c["heat_model"] == "slices"
                        && number(&c, "max_rise_c")? == limit,
                    "inconsistent stress grids or limits",
                )?;
                c["pitch_um"] = json!(h);
                c["plane_refinement"] = json!(refine);
                c["h_w_m2k"] = json!(self.h_w_m2k);
                batch.push(json!({"conditions":c}));
            }
            let (_, answers) =
                physics::rail::batch::schedule(&b, runs, &batch, &common["budget"], false, false)?;
            for (i, (answer, _)) in answers.enumerate() {
                let row = sample(&answer?, &batch[i]["conditions"], &b.key, i)?;
                peak = peak.max(number(&row, "max_rise_k")?);
                margin = margin.min(number(&row, "min_drop_margin_mv")?);
                trial["samples"].as_array_mut().unwrap().push(row);
                trial["peak_k"] = json!(peak);
                require(Instant::now() < deadline, "stress time budget")?;
            }
            let reason = if peak > limit {
                Some("stress_rise_limit")
            } else if margin < 0. {
                Some("stress_dc_drop")
            } else if limit - peak < policy.min_rise_margin_k {
                Some("stress_rise_margin")
            } else {
                None
            };
            if let Some(reason) = reason {
                trial["status"] = json!("FAIL");
                trial["reason"] = json!(reason);
                return Ok(());
            }
        }
        require(
            trial["samples"].as_array().unwrap().len() == 3 * cases.len(),
            "incomplete stress sweep",
        )?;
        if !contacts(&b, runs, cases, policy, trial, deadline)? {
            return Ok(());
        }
        trial["status"] = json!("screened");
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn explicit_finite_and_distinct() {
        let good = json!({"basis":"illustrative","h_w_m2k":8,"copper_delta_um":[-5,-5,-5,-5]});
        let valid = |v: &Value| parse::<Vec<Case>>(v).is_ok_and(|cases| validate(&cases).is_ok());
        assert!(valid(&json!([good])));
        let mut other = good.clone();
        other["basis"] = json!("renamed");
        assert!(!valid(&json!([good, other])));
        other["h_w_m2k"] = json!(6);
        assert!(valid(&json!([good, other])));
        for (k, v) in [
            ("basis", json!(" ")),
            ("h_w_m2k", json!(0)),
            ("copper_delta_um", json!([1, 2, 3])),
            ("dielectric_delta_um", json!([1.5, 2, 3])),
            ("max_rise_c", json!(99)),
            ("routes", json!([])),
        ] {
            let mut bad = good.clone();
            bad[k] = v;
            assert!(!valid(&json!([bad])));
        }
        assert!(!valid(&json!(
            (1..=5)
                .map(|h| json!({"basis":"pressure","h_w_m2k":h}))
                .collect::<Vec<_>>()
        )));
    }

    #[test]
    fn require_matching_solved_case_and_both_limits() {
        let c = json!({"basis":"bound","pitch_um":300,"plane_refinement":2,"max_rise_c":30,"heat_model":"slices"});
        let mut s = json!({"board":"key","basis":"bound","pitch_um":300,"plane_refinement":2,
            "converged":true,"balance_w":0.,"heat_model":"slices","max_rise_k":29.,
            "ok":true,"terminals":[{"drop_margin_mv":2.},{"drop_margin_mv":-0.5}]});
        assert!(sample(&s, &c, "key", 0).is_err());
        s["ok"] = json!(false);
        assert_eq!(
            sample(&s, &c, "key", 1).unwrap()["min_drop_margin_mv"],
            -0.5
        );
        assert!(sample(&s, &c, "stale", 0).is_err());
        s["terminals"][1]["drop_margin_mv"] = json!(0.5);
        s["max_rise_k"] = json!(30.01);
        assert!(sample(&s, &c, "key", 1).is_ok());
        for (k, v) in [
            ("pitch_um", json!(500)),
            ("converged", json!(false)),
            ("balance_w", json!(1e-5)),
            ("basis", json!("old")),
        ] {
            let mut bad = s.clone();
            bad[k] = v;
            assert!(sample(&bad, &c, "key", 1).is_err());
        }
    }
}
