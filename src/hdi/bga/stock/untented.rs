//! Optional ordinary-through stock. Enable it only for its linked
//! footprint revision, with a viable opening and a positive supply plane.
use super::*;

pub(super) fn prepare(
    board: &mut Value,
    chosen: &Value,
    lib: &Value,
    base: &str,
) -> Res<Option<Value>> {
    let dir = crate::catalog::root()?.join("bga-process");
    let file = dir.join("untented.json");
    let digest = dir.join("untented.sha256");
    if !file.try_exists().map_err(|e| e.to_string())?
        && !digest.try_exists().map_err(|e| e.to_string())?
    {
        return Ok(None);
    }
    let raw = std::fs::read_to_string(file).map_err(|e| format!("E_BOOK {e}"))?;
    let sha = hash(&raw);
    require(
        sha == std::fs::read_to_string(digest)
            .map_err(|e| format!("E_BOOK {e}"))?
            .trim(),
        "E_BOOK laminate digest",
    )?;
    let data: Value = serde_json::from_str(&raw).map_err(|e| format!("E_BOOK {e}"))?;
    let d = &data["design"];
    let s = &data["supplier"];
    require(
        data["schema"] == "UntentedLaminateCandidates/1"
            && data["units"] == "um"
            && data["qualified"] == false
            && data["sources"].is_object()
            && d["entry_mpn"].is_string(),
        "E_BOOK laminate format",
    )?;
    if d["entry_mpn"] != chosen["mpn"] {
        return Ok(None);
    }
    let [sx, sy]: [i64; 2] = parse(&board["size"])?;
    let high: i64 = parse(&s["size_max_um"])?;
    let low: i64 = parse(&s["size_gt_um"])?;
    if sx.min(sy) <= low || sx.max(sy) > high {
        return Ok(None);
    }
    let pitch: i64 = parse(&d["pitch_um"])?;
    let ball: i64 = parse(&d["ball_copper_um"])?;
    let mask: i64 = parse(&d["ball_mask_um"])?;
    let dam: i64 = parse(&s["actual_dam_min_um"])?;
    let via: i64 = parse(&d["via_opening_um"])?;
    let finish: i64 = parse(&d["nominal_plate_um"])?;
    let [min_tool, max_tool]: [i64; 2] = parse(&s["mechanical_drill_um"])?;
    let step: i64 = parse(&s["drill_step_um"])?;
    let drill_space: i64 = parse(&s["drill_spacing_um"])?;
    let web: i64 = parse(&d["plane_web_um"])?;
    let line: i64 = parse(&s["line_um"])?;
    let min_gap: i64 = parse(&s["gap_um"])?;
    let target: i64 = parse(&d["minimum_gap_um"])?;
    let terminal = text(d, "terminal_supply")?;
    let extra: i64 = parse(&s["via_opening_over_drill_um"])?;
    let proc = &lib["entries"]["ML23"];
    let hole_gap: i64 = parse(&proc["hole_gap"])?;
    require(
        d["base_sha256"] == hash(base)
            && d["pitch_um"] == chosen["pitch_um"]
            && d["max_shared_balls"] == 2
            && !text(d, "revision")?.is_empty()
            && !terminal.is_empty()
            && s["tent"] == false
            && s["via_tool_adjusted"] == false
            && (1..=5000).contains(&pitch)
            && (1..pitch).contains(&mask)
            && (1..mask).contains(&ball)
            && (1..=500).contains(&dam)
            && (1..=1000).contains(&web)
            && web >= line
            && (1..=5000).contains(&via)
            && via % 2 == 0
            && (0..=1000).contains(&extra)
            && (1..=1000).contains(&step)
            && (1..=80).contains(&finish)
            && min_tool > 0
            && max_tool <= 5000
            && min_tool <= max_tool
            && (1..=5000).contains(&drill_space)
            && (1..=1000).contains(&min_gap)
            && (min_gap..=1000).contains(&target)
            && (1..=1000).contains(&line)
            && parse::<i64>(&board["line"])? >= line
            && parse::<i64>(&s["edge_min_um"])? <= 400
            && mask - ball >= 100
            && pitch - mask >= dam
            && diagonal_fit(pitch, mask, via, dam),
        "E_BOOK invalid open via design",
    )?;
    for bits in data["through_screen_um"]
        .as_array()
        .ok_or("E_BOOK drill list")?
    {
        let [tool, bore, pad]: [i64; 3] = parse(bits)?;
        require(
            (min_tool..=max_tool).contains(&tool)
                && tool % step == 0
                && tool - 2 * finish == bore
                && tool + extra == via
                && via <= pad,
            "E_BOOK via finish or tool",
        )?;
    }
    let parts = board["parts"].as_array_mut().ok_or("missing board parts")?;
    let mut enabled = Set::new();
    for part in parts.iter_mut().filter(|p| p["mpn"] == chosen["mpn"]) {
        let pkg = &part["package"];
        require(
            pkg["kind"] == "BGA"
                && pkg["lands"]["ball"]["size"] == json!([ball, ball])
                && pkg["lands"]["ball"]["paste"] == json!([ball, ball])
                && pkg["source"].get("mask_revision").is_none(),
            "E_BOOK BGA revision conflict",
        )?;
        for pin in pkg["sites"].as_array().ok_or("missing BGA pins")? {
            if pin[1] == terminal {
                require(
                    pin[2] == "power" && pin[4] == "ball",
                    "E_BOOK non-supply sharing",
                )?;
                let net = text(&part["bind"], pin[0].as_str().ok_or("invalid supply pin")?)?;
                enabled.insert(net.to_owned());
            }
        }
        part["package"]["lands"]["ball"]["mask"] = json!([mask, mask]);
        part["package"]["source"]["mask_revision"] = d["revision"].clone();
        part["package"]["source"]["mask_card_sha256"] = json!(sha);
    }
    require(
        enabled.len() == 1
            && enabled.iter().all(|k| {
                board["ground"] != *k
                    && board["planes"]
                        .as_object()
                        .is_some_and(|m| m.values().any(|v| v == k))
            }),
        "E_BOOK shared pins need one positive plane",
    )?;
    let mut result = screen(board, chosen, lib, &data, &sha, Some(target))?;
    board["rules"]["through_opening_um"] = json!(via);
    board["rules"]["mask_dam_um"] = json!(dam);
    board["rules"]["plane_web_um"] = json!(web);
    board["rules"]["plane_fanout"] = json!(enabled);
    if drill_space > hole_gap {
        board["rules"]["drill_reserve_um"] = json!(drill_space - hole_gap);
    }
    result["drill_design"]["mask_dam_um"] = json!(dam);
    result["drill_design"]["via_opening_um"] = json!(via);
    result["stock_provenance"]["design"] = d.clone();
    Ok(Some(result))
}
