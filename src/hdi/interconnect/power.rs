//! Replay the transceiver supply substitution only for fully generated,
//! cold-validated systems. Connector cavities selected for the parent are
//! imposed as fixed pairs in the alternative. No recursion into recovery.
use super::*;

fn freeze(req: &mut Input, cables: &Value) -> Res<usize> {
    let list = cables.as_array().ok_or("E_SYSTEM cable allocation")?;
    require(list.len() == req.links.len(), "cable set changed")?;
    let mut count = 0;
    for link in &mut req.links {
        let prior = list
            .iter()
            .find(|c| c["id"] == link.id)
            .ok_or("E_SYSTEM old cable")?;
        let mut pairs = vec![];
        for wire in prior["wires"].as_array().ok_or("E_SYSTEM wire set")? {
            require(
                wire["a"]["board"] == link.a.board && wire["b"]["board"] == link.b.board,
                "board order",
            )?;
            pairs.push([
                text(&wire["a"], "pin")?.to_owned(),
                text(&wire["b"], "pin")?.to_owned(),
            ]);
        }
        require(
            !pairs.is_empty() && pairs.len() <= 8 && link.fixed.iter().all(|p| pairs.contains(p)),
            "original pair reservation",
        )?;
        count += pairs.len();
        link.fixed = pairs;
    }
    Ok(count)
}

fn convert(card: &mut Card, candidate: &Value, inv: &Inventory, auto: bool) -> V {
    let data = &candidate["design"];
    let buck = &inv.books["thermal_parts"].interfaces["buck"];
    let choke = text(buck, "inductor")?;
    let b: Deck = parse(&data["solution"]["board"])?;
    let mut origins = b.parts.iter().filter(|p| p.mpn == choke);
    let src = origins.next().ok_or("E_SYSTEM absent choke")?;
    require(
        origins.next().is_none()
            && data["conditional_screen"] == true
            && candidate["access"]["ok"] == true,
        "converter selection",
    )?;
    let [a, z]: [f64; 2] = parse(&buck["psm_initial_pct"])?;
    let v = number(buck, "output_v")?;
    let drop = number(&data["recommended_conditions"], "max_drop_fraction")?;
    let envelope = [v * (1. + a * 0.01 - drop), v * (1. + z * 0.01)];
    let prior = json!(card.logic);
    if auto {
        card.logic.range_v = envelope;
    } else {
        require(
            {
                // Same floating point guard as the cold domain validator.
                let [lo, hi] = card.logic.range_v;
                envelope[0] + 1e-12 >= lo && envelope[1] - 1e-12 <= hi
            },
            "converter outside declared logic domain",
        )?;
    }
    card.logic.pin = format!("{}.2", src.id);
    card.design = data.clone();
    Ok(
        json!({"id":card.id,"previous_logic":prior,"converter_logic":card.logic,"conditional_v":envelope,
       "input":card.supply,"inferred":auto,"physical_source_replaced":true}),
    )
}

fn assess(
    req: &Input,
    inv: &Inventory,
    original: &Value,
    auto: bool,
    conversion: &Value,
    id: &str,
    ans: &mut Value,
) -> Res<()> {
    let mut alt: Input = parse(&json!(req))?;
    alt.power_repair = false;
    alt.detail = true;
    let count = freeze(&mut alt, &original["cables"])?;
    let candidate = &conversion["candidate"];
    let target = alt
        .boards
        .iter_mut()
        .find(|x| x.id == id)
        .ok_or("E_SYSTEM target")?;
    ans["supply_change"] = convert(target, candidate, inv, auto)?;
    ans["fixed_conductors"] = json!(count);
    // Force exactly the same route, power, connector, level and occupancy
    // validation as for a separately submitted materialized design.
    let request: Input = parse(&json!(alt))?;
    let mut cable = prepare(request, req.budget.unwrap_or(12000), None)?;
    ans["wiring_ok"] = cable["wiring_ok"].clone();
    ans["geometry_ok"] = cable["recovery"]["geometry_ok"].clone();
    ans["conditional_dc"] = cable["recovery"]["conditional_dc"].clone();
    ans["pull_only_slew_risk_count"] = cable["recovery"]["pull_only_slew_risk_count"].clone();
    if req.detail {
        ans["materialized"] = json!(alt);
    }
    let audit = review(&cable, candidate, id);
    if req.detail {
        ans["interconnect"] = cable.take();
    }
    let (study, others) = audit?;
    let thermal = study["conditional_screen"] == true && others;
    ans["other_power_screens"] = json!(others);
    ans["power_screen"] = json!(thermal);
    ans["worst_conversion_k"] = study["worst_k"].clone();
    // The adverse case remains visible even without the field payload.
    if let Some(extra) = study["studies"]
        .as_array()
        .and_then(|cases| cases.iter().find(|c| c["outside_design_set"] == true))
    {
        ans["adverse_sensitivity"] = json!({"efficiency_assumed":extra["efficiency_assumed"],
          "max_rise_k":extra["audit"]["max_rise_k"],"ok":extra["ok"]});
    }
    let combined = thermal
        && ans["conditional_dc"] == true
        && ans["geometry_ok"] == true
        && ans["wiring_ok"] == true;
    ans["conditional_screen"] = json!(combined);
    ans["status"] = json!(if combined {
        "conditional_only"
    } else {
        "post_edit_failed"
    });
    if req.detail {
        ans["post_edit"] = study;
    }
    Ok(())
}

fn review(cable: &Value, candidate: &Value, id: &str) -> Res<(Value, bool)> {
    require(
        cable["wiring_ok"] == true && cable["recovery"]["geometry_ok"] == true,
        "receiver changes not routable",
    )?;
    let all = &cable["recovery"];
    let bs = all["boards"]
        .as_array()
        .ok_or("E_SYSTEM missing receiver boards")?;
    let target = bs
        .iter()
        .find(|b| b["id"] == id)
        .ok_or("E_SYSTEM missing switched receiver")?;
    let others = bs.iter().filter(|b| b["id"] != id).all(|b| {
        b["review"]["access"]["status"] == "geometry_pass" && b["review"]["power"]["ok"] == true
    });
    let updated = can485::receiver_stress(candidate, target, &all["receiver_ratings"])?;
    Ok((updated, others))
}

pub(super) fn run(
    req: &Input,
    generated: &Map<String, Value>,
    base: &Value,
    auto: bool,
    inv: &Inventory,
) -> V {
    let mut ans = json!({"ok":false,"accepted":false,"qualified":false,"measured":false,"production":false,
        "conditional_screen":false,"status":"not_triggered","preserves_original":true,
        "holds":["previous direct-wire holds and original thermal failure retained","actual efficiency and startup, powered-off behavior, transient loads, clamp and saturation unknown",
         "active static margins do not close high-impedance release, board ground offsets or cable timing",
         "EMI, connector, thermal boundary and manufacturing validation outstanding"]});
    if base["wiring_ok"] != true || generated.len() != req.boards.len() {
        ans["reason"] =
            json!("all original requests and a physical one-to-one wiring must be present");
        return Ok(ans);
    }
    let mut eligible = req.boards.iter().filter(|b| {
        b.design["status"] == "screen_failed"
            && generated
                .get(&b.id)
                .is_some_and(|g| g["op"] == "can485_design")
    });
    let Some(card) = eligible.next() else {
        return Ok(ans);
    };
    require(
        eligible.next().is_none(),
        "one switched domain per alternative",
    )?;
    let spec = &generated[&card.id]["request"];
    require(
        hash(&spec.to_string()) == generated[&card.id]["request_sha256"]
            && spec["op"] == "can485_design",
        "generation source digest",
    )?;
    let conversion = can485::recover(spec, &card.design, true)?;
    ans["id"] = json!(card.id);
    ans["converter_attempts"] = conversion["attempts"].clone();
    ans["converter_status"] = conversion["status"].clone();
    ans["status"] = json!("converter_unavailable");
    ans["budget"] = json!({"extra_conversion_profiles":2,"max_trials_per_profile":4,
      "extra_cable_budget":req.budget.unwrap_or(12000),"max_extra_patch_expansions_per_board":800000});
    if conversion["conditional_screen"] == true
        && let Err(e) = assess(req, inv, base, auto, &conversion, &card.id, &mut ans)
    {
        ans["status"] = json!("alternative_rejected");
        ans["reason"] = json!(e);
    }
    if req.detail {
        ans["conversion"] = conversion;
    } else {
        // Keep the conditional result, the thermal counterexample and the
        // release barriers in the small response. Replay with detail for costs.
        let mut compact = json!({"ok":false,"qualified":false,
         "holds":["efficiency_unknown","release_slew","board_drops","startup","not_measured"]});
        for k in [
            "status",
            "conditional_screen",
            "reason",
            "id",
            "fixed_conductors",
            "converter_attempts",
            "geometry_ok",
            "conditional_dc",
            "power_screen",
            "worst_conversion_k",
            "adverse_sensitivity",
        ] {
            if let Some(v) = ans.get(k) {
                compact[k] = v.clone();
            }
        }
        return Ok(compact);
    }
    Ok(ans)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn candidates_cannot_displace_pinned_conductors() -> Res<()> {
        let mut req: Input = parse(
            &json!({"op":"interconnect","boards":[],"links":[{"id":"c1","protocol":"uart","rate_hz":115200,"length_mm":50,
            "a":{"board":"head","ports":["uart"]},"b":{"board":"device","ports":["rx"]},"fixed":[["J1.2","J3.3"]]}]}),
        )?;
        let mut sample = json!([{"id":"c1","wires":[{"a":{"board":"head","pin":"J1.2"},"b":{"board":"device","pin":"J3.2"}}]}]);
        assert!(freeze(&mut req, &sample).is_err());
        sample[0]["wires"][0]["b"]["pin"] = json!("J3.3");
        assert_eq!(freeze(&mut req, &sample)?, 1);
        Ok(())
    }
}
