//! Compare square-grid BGA dogbone space with candidate mechanical drills.
//! Nominal geometry only. Keep manufacturing tolerances as separate evidence.
use super::*;
const CARDS: &str = include_str!("../../../library/laminate/eight_layer.json");
const DIGEST: &str = include_str!("../../../library/laminate/eight_layer.sha256");

// At the centre of a square cell, the four neighbours are all pitch/sqrt(2)
// away. A compliant solder-mask bridge does not guarantee copper clearance.
fn diagonal_fit(pitch: i64, pad: i64, via: i64, clearance: i64) -> bool {
    (pad + via + 2 * clearance).pow(2) <= 2 * pitch * pitch
}

mod untented;

// One trace must fit with clearance on both sides. Maximize the
// smaller width/space surplus after reserving both etched edges.
fn balanced_slot(open: i32, width: i32, space: i32) -> Option<(i32, i32)> {
    (width..=open.min(1000))
        .filter(|w| w % 2 == 0)
        .map(|w| (w, (open - w) / 2))
        .filter(|&(_, g)| (space..=1000).contains(&g))
        .max_by_key(|&(w, g)| ((w - width).min(g - space), g))
}

// The through lot supplies both the finished copper class and the
// pressure-screened tool. Do not inherit an open-mask schedule from a
// previous vendor. Width and diagonal fit use actual package dimensions.
fn perimeter(board: &mut Value, chosen: &Value, mut stock: Value, rules: Value, etch: i32) -> V {
    let pitch: i32 = parse(&chosen["pitch_um"])?;
    let [min_line, min_gap]: [i32; 2] = parse(&stock["line_gap_um"])?;
    let [_, _, land]: [i32; 3] = parse(&stock["drill_design"]["through_um"])?;
    let step: i32 = parse(&rules["ball_mask_um_per_side"])?;
    let dam: i32 = parse(&rules["mask_dam_min_um"])?;
    let web: i32 = parse(&rules["plane_web_um"])?;
    let width: i32 = parse(&rules["signal_return_width_um"])?;
    let foreign: i32 = parse(&rules["mask_foreign_um"])?;
    require((0..=100).contains(&etch), "E_BOOK invalid edge loss")?;
    let floor = (min_line + 2 * etch).max(parse(&board["line"])?);
    let before: i32 = parse(&board["gap"])?;
    require(
        (50..=250).contains(&step)
            && (1..=500).contains(&dam)
            && (min_line..=500).contains(&web)
            && (floor..=1600).contains(&width)
            && (0..=500).contains(&foreign)
            && (1..=5000).contains(&pitch)
            && (1..=1000).contains(&floor)
            && rules["via_field"] == "perimeter"
            && rules["through_cover"] == "both_faces_no_fill_requirement"
            && rules["max_shared_balls"] == 1
            && !text(&rules, "mask_revision")?.is_empty(),
        "E_BOOK foil rules",
    )?;
    let mut corridor = None;
    for part in board["parts"]
        .as_array_mut()
        .ok_or("E_PROJECT parts")?
        .iter_mut()
        .filter(|p| p["mpn"] == chosen["mpn"])
    {
        let pkg = &mut part["package"];
        let [x, y]: [i32; 2] = parse(&pkg["lands"]["ball"]["size"])?;
        require(
            pkg["kind"] == "BGA"
                && x == y
                && (1..pitch).contains(&x)
                && pitch - x - 2 * step >= dam
                && pkg["lands"]["ball"]["paste"] == json!([x, y])
                && pkg["source"].get("mask_revision").is_none()
                && pkg["source"].get("footprint_revision").is_none(),
            "E_PROJECT perimeter mask or land conflict",
        )?;
        pkg["lands"]["ball"]["mask"] = json!([x + 2 * step, x + 2 * step]);
        pkg["source"]["mask_revision"] = rules["mask_revision"].clone();
        pkg["source"]["mask_card_sha256"] = stock["stock_provenance"]["sha256"].clone();
        let opening = pitch - x;
        corridor = Some(corridor.map_or(opening, |old: i32| old.min(opening)));
    }
    let (line, gap) = balanced_slot(
        corridor.ok_or("E_PROJECT missing ball array")?,
        floor,
        (min_gap + 2 * etch).max(before).max(step + foreign),
    )
    .ok_or("E_PROJECT insufficient foil escape")?;
    require(
        line <= width
            && board["rules"].get("through_opening_um").is_none()
            && board["rules"].get("pth_file_diameter").is_none(),
        "E_PROJECT insufficient foil escape",
    )?;
    let reserve = carrier::project::drill::pair_reserve(&stock["drill_design"])?;
    board["line"] = json!(line);
    board["rules"]["ground_fill_width_um"] = json!(width);
    board["rules"]["through_inspection"] = json!(parse::<crate::hdi::rules::ThroughInspection>(
        &rules["inspection"]
    )?);
    board["rules"]["drill_reserve_um"] = json!(reserve);
    board["rules"]["mask_dam_um"] = json!(dam);
    board["rules"]["plane_web_um"] = json!(web.max(line));
    board["rules"]["pth_file_diameter"] = json!("finished");
    stock["drill_design"]["via_field"] = rules["via_field"].clone();
    stock["drill_design"]["through_cover"] = rules["through_cover"].clone();
    stock["drill_design"]["pth_file_diameter"] = json!("finished");
    stock["drill_design"]["inside_grid_fit"] = json!(diagonal_fit(
        i64::from(pitch),
        i64::from(pitch - 2 * gap - line),
        i64::from(land),
        i64::from(gap)
    ));
    stock["escape_window"] = json!({"line_um":line,"minimum_gap_um":before,
        "adopted_gap_um":gap,"single_trace_max_gap_um":gap,"profile":"cnc_single"});
    Ok(stock)
}

pub(super) fn select(board: &mut Value, chosen: &Value, lib: &Value, base: &str) -> V {
    if let Some((choice, rules)) = assembly::heavy::foil(board)? {
        let etch: i32 = parse(&lib["entries"][text(board, "process")?]["etch"])?;
        return perimeter(board, chosen, choice, rules, etch);
    }
    if let Some(open) = untented::prepare(board, chosen, lib, base)? {
        return Ok(open);
    }
    require(hash(CARDS) == DIGEST.trim(), "E_PROJECT stock digest")?;
    let book: Value = serde_json::from_str(CARDS).map_err(|e| e.to_string())?;
    screen(board, chosen, lib, &book, DIGEST.trim(), None, false)
}

fn screen(
    board: &Value,
    chosen: &Value,
    lib: &Value,
    book: &Value,
    digest: &str,
    minimum: Option<i64>,
    perimeter: bool,
) -> V {
    let process = &lib["entries"]["ML23"];
    let dam: i64 = parse(&process["mask_bridge"])?;
    let pitch: i64 = parse(&chosen["pitch_um"])?;
    let pkg = &board["parts"]
        .as_array()
        .ok_or("missing assembly")?
        .iter()
        .find(|p| p["mpn"] == chosen["mpn"])
        .ok_or("missing controller")?["package"];
    let mask: [i64; 2] = parse(&pkg["lands"]["ball"]["mask"])?;
    require(
        pkg["kind"] == "BGA"
            && mask[0] == mask[1]
            && mask[0] > 0
            && mask[0] < pitch
            && pitch <= 5000
            && (1..=500).contains(&dam),
        "unsupported ball layout",
    )?;
    let rules = &book["supplier"];
    // A single trace centred between adjacent NSMD pads maximizes the
    // worst clearance to either opening. Do not relax a stricter board rule.
    let pad: [i64; 2] = parse(&pkg["lands"]["ball"]["size"])?;
    let line: i64 = parse(&board["line"])?;
    let gap: i64 = parse(&board["gap"])?;
    require(
        pad[0] == pad[1]
            && (1..=mask[0]).contains(&pad[0])
            && (1..=1000).contains(&line)
            && (1..=1000).contains(&gap),
        "unsupported NSMD escape",
    )?;
    let corridor = (pitch - pad[0] - line) / 2;
    let clearance = if let Some(minimum) = minimum {
        let requested = gap.max(minimum);
        require(
            requested <= corridor,
            "E_PROJECT insufficient escape window",
        )?;
        requested
    } else {
        let edge = number(rules, "mask_registration_um")?;
        let width = number(rules, "trace_width_tolerance_pct")?;
        require(
            (0.0..=500.0).contains(&edge) && (0.0..100.0).contains(&width),
            "invalid process corner",
        )?;
        let target = (mask[0] - pad[0]) as f64 / 2.0 + edge + line as f64 * width / 200.0;
        if (gap as f64) < target {
            gap.max(corridor.min(1000))
        } else {
            gap
        }
    };
    let tolerance: i64 = parse(&rules["board_tolerance_pct"])?;
    let mut choices = Vec::new();
    for d in book["choices"].as_array().ok_or("missing stock")? {
        let layers: [i64; 8] = parse(&d["copper_um"])?;
        let dielectric: [i64; 7] = parse(&d["dielectric_um"])?;
        let t: i64 = parse(&d["nominal_board_um"])?;
        require(
            (100..=5000).contains(&t)
                && (0..=20).contains(&tolerance)
                && layers
                    .iter()
                    .chain(&dielectric)
                    .all(|v| (1..=3000).contains(v))
                && dielectric.iter().eq(dielectric.iter().rev())
                && layers.iter().eq(layers.iter().rev()),
            "invalid stock geometry",
        )?;
        let total = layers.iter().chain(&dielectric).sum::<i64>();
        let remaining = t * (100 + tolerance) / 100 - total;
        if remaining >= 0 && total * 100 >= t * (100 - tolerance) {
            choices.push((remaining, d));
        }
    }
    let (room, d) = choices
        .into_iter()
        .max_by_key(|e| e.0)
        .ok_or("E_PROJECT no stock")?;
    // Copper-to-mask and copper-to-copper diagonal checks below are
    // measurements of a square cell even when a caller requests an outer
    // array escape. A perimeter candidate still needs physical routing.
    let supplier_ring = number(rules, "one_oz_annulus_min_um")?.ceil() as i64;
    let ring = supplier_ring.max(parse(&process["ring"])?);
    let min_finished: i64 = parse(&board["min_finished_um"])?;
    let aspect = if perimeter {
        let limit: i64 = parse(&rules["max_tool_aspect"])?;
        require(
            (1..=100).contains(&limit) && (1..=2500).contains(&supplier_ring),
            "E_BOOK through process limits",
        )?;
        Some((
            limit,
            parse::<i64>(&d["nominal_board_um"])? * (100 + tolerance),
        ))
    } else {
        None
    };
    let mut checked = Vec::new();
    let mut candidates = Vec::new();
    for bits in book["through_screen_um"]
        .as_array()
        .ok_or("missing drill candidates")?
    {
        let [tool, bore, land]: [i64; 3] = parse(bits)?;
        require(
            bore > 0 && tool > bore && land > tool && land <= 5000,
            "invalid via",
        )?;
        // Four diagonal ball neighbours, all nets. Twice the centre distance is sqrt(2)*pitch.
        let ring_ok = land - tool >= 2 * ring;
        let dam_ok = diagonal_fit(pitch, mask[0], land, dam);
        let copper_ok = diagonal_fit(pitch, pad[0], land, clearance);
        let bore_ok = bore >= min_finished;
        checked
            .push(json!({"through_um":bits,"annulus":ring_ok,"opening":dam_ok,"foreign_copper":copper_ok,"finished":bore_ok}));
        let location_ok = match aspect {
            Some((limit, thick)) => thick <= tool * limit * 100,
            None => dam_ok && copper_ok,
        };
        if ring_ok && bore_ok && location_ok {
            candidates.push(((bore, land - tool), bits));
        }
    }
    let (_, bits) = candidates
        .into_iter()
        .max_by_key(|e| e.0)
        .ok_or(if perimeter {
            "E_PROJECT no perimeter drill"
        } else {
            "E_PROJECT no square-grid drill"
        })?;
    Ok(
        json!({"laminate":d,"drill_design":{"through_um":bits,"considered":checked,
        "pitch_um":pitch,"opening_um":mask[0],"dam_um":dam,"minimum_ring_um":ring,
        "tolerance_status":"unverified","nominal_headroom_um":room},
        "escape_window":{"line_um":line,"minimum_gap_um":gap,"adopted_gap_um":clearance,
            "single_trace_max_gap_um":corridor,"profile":"cnc_single"},
        "stock_provenance":{"sha256":digest,"sources":book["sources"],"scope":book["scope"]}}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn etch_reserve_uses_both_spaces_and_rejects_tight_slots() {
        assert_eq!(balanced_slot(390, 130, 130), Some((130, 130)));
        assert_eq!(balanced_slot(389, 130, 130), None);
        assert_eq!(balanced_slot(400, 130, 130), Some((134, 133)));
        assert_eq!(balanced_slot(460, 140, 130), Some((160, 150)));
    }

    #[test]
    fn mask_fit_can_still_fail_foreign_ball_clearance() {
        assert!(diagonal_fit(800, 500, 450, 80));
        assert!(!diagonal_fit(800, 400, 450, 145));
        assert!(diagonal_fit(800, 400, 420, 145));
        // 400 + 450 + 2 * gap is limited by sqrt(2) * 800.
        assert!(diagonal_fit(800, 400, 450, 140));
        assert!(!diagonal_fit(800, 400, 450, 141));
    }
}
