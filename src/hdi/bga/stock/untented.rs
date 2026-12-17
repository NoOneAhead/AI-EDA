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
    for (name, perimeter) in [("basic8", true), ("untented", false)] {
        if let Some((data, sha)) = read_card(&dir, name)?
            && let Some(result) = apply(board, chosen, lib, base, &data, &sha, perimeter)?
        {
            return Ok(Some(result));
        }
    }
    Ok(None)
}

fn read_card(dir: &std::path::Path, name: &str) -> Res<Option<(Value, String)>> {
    let file = dir.join(format!("{name}.json"));
    let digest = dir.join(format!("{name}.sha256"));
    if !file.try_exists().map_err(|e| e.to_string())?
        && !digest.try_exists().map_err(|e| e.to_string())?
    {
        return Ok(None);
    }
    let raw = std::fs::read_to_string(file).map_err(|e| format!("E_BOOK {e}"))?;
    let expected = std::fs::read_to_string(digest).map_err(|e| format!("E_BOOK {e}"))?;
    decode(&raw, &expected).map(Some)
}

fn decode(raw: &str, expected: &str) -> Res<(Value, String)> {
    let sha = hash(raw);
    require(sha == expected.trim(), "E_BOOK laminate digest")?;
    let data: Value = serde_json::from_str(raw).map_err(|e| format!("E_BOOK {e}"))?;
    Ok((data, sha))
}

// A perimeter file is optional, but a damaged or incomplete pair is not
// evidence for falling through to the older, shared-barrel process.
fn apply(
    board: &mut Value,
    chosen: &Value,
    lib: &Value,
    base: &str,
    data: &Value,
    sha: &str,
    perimeter: bool,
) -> Res<Option<Value>> {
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
    if perimeter {
        require(
            d["max_shared_balls"] == 1
                && d["via_field"] == "perimeter"
                && d["pth_file_diameter"] == "finished"
                && s["via_tool_adjusted"] == true
                && s["blind"] == false
                && s["buried"] == false
                && s["microvia"] == false,
            "E_BOOK perimeter through policy",
        )?;
    }
    if d["entry_mpn"] != chosen["mpn"] {
        return Ok(None);
    }
    let [sx, sy]: [i64; 2] = parse(&board["size"])?;
    let high: i64 = parse(&s["size_max_um"])?;
    let low: i64 = parse(&s["size_gt_um"])?;
    if perimeter {
        require(low >= 0 && high > low, "E_BOOK invalid board range")?;
    }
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
    let extra: i64 = parse(
        &s[if perimeter {
            "via_opening_over_finished_um"
        } else {
            "via_opening_over_drill_um"
        }],
    )?;
    let proc = &lib["entries"]["ML23"];
    let hole_gap: i64 = parse(&proc["hole_gap"])?;
    require(
        d["base_sha256"] == hash(base)
            && d["pitch_um"] == chosen["pitch_um"]
            && (perimeter || d["max_shared_balls"] == 2)
            && !text(d, "revision")?.is_empty()
            && !terminal.is_empty()
            && s["tent"] == false
            && (perimeter || s["via_tool_adjusted"] == false)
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
            && (perimeter || diagonal_fit(pitch, mask, via, dam)),
        "E_BOOK invalid open via design",
    )?;
    let coverage = if perimeter {
        let expansion: i64 = parse(&s["solder_mask_min_clearance_um"])?;
        let cover: i64 = parse(&s["solder_mask_coverage_um"])?;
        let web_min: i64 = parse(&s["solder_mask_min_web_um"])?;
        let outer: i64 = parse(&s["outer_min_gap_um"])?;
        let inner: i64 = parse(&s["inner_min_gap_um"])?;
        require(
            (1..=dam).contains(&web_min)
                && (0..=1000).contains(&cover)
                && (0..=1000).contains(&expansion)
                && mask - ball >= 2 * expansion
                && (1..=target).contains(&outer)
                && (1..=target).contains(&inner)
                && s["tool_step_um"] == step
                && (12..=80).contains(&finish)
                && parse::<i64>(&proc["mask_bridge"])? <= dam
                && board["rules"]
                    .get("plane_fanout")
                    .is_none_or(|v| v.as_array().is_some_and(Vec::is_empty))
                && board["rules"]
                    .get("pth_file_diameter")
                    .is_none_or(|v| v == "finished"),
            "E_BOOK incompatible perimeter rules",
        )?;
        cover
    } else {
        0
    };
    for bits in data["through_screen_um"]
        .as_array()
        .ok_or("E_BOOK drill list")?
    {
        let [tool, bore, pad]: [i64; 3] = parse(bits)?;
        require(
            (min_tool..=max_tool).contains(&tool)
                && tool % step == 0
                && tool - 2 * finish == bore
                && (if perimeter { bore } else { tool }) + extra == via
                && (!perimeter || (tool % 2 == 0 && pad % 2 == 0 && tool <= via))
                && via + 2 * coverage <= pad,
            "E_BOOK via finish or tool",
        )?;
    }
    // Publish mask and drilling policy together only after screening.
    let mut staged = board.clone();
    let parts = staged["parts"]
        .as_array_mut()
        .ok_or("missing board parts")?;
    let mut enabled = Set::new();
    for part in parts.iter_mut().filter(|p| p["mpn"] == chosen["mpn"]) {
        let pkg = &part["package"];
        require(
            pkg["kind"] == "BGA"
                && pkg["lands"]["ball"]["size"] == json!([ball, ball])
                && pkg["lands"]["ball"]["paste"] == json!([ball, ball])
                && pkg["source"].get("mask_revision").is_none()
                && (!perimeter || pkg["source"].get("mask_card_sha256").is_none()),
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
    let mut result = screen(&staged, chosen, lib, data, sha, Some(target), perimeter)?;
    let drill_space = if perimeter {
        let [tool, bore, _]: [i64; 3] = parse(&result["drill_design"]["through_um"])?;
        let same: i64 = parse(&s["finished_spacing_same_um"])?;
        let different: i64 = parse(&s["finished_spacing_different_um"])?;
        let plus: i64 = parse(&s["finished_upper_deviation_um"])?;
        require((0..=1000).contains(&plus), "E_BOOK finished tolerance")?;
        require(
            (1..=5000).contains(&same) && (1..=5000).contains(&different),
            "E_BOOK finished hole spacing",
        )?;
        // Convert required finished-edge separation to tool edges. A
        // net-independent layout floor protects the stricter class. The
        // displacement box applies twice, and each radius rounds outward.
        let square = 8 * SHIFT_EACH.pow(2);
        let radial = square.isqrt();
        let offset = radial + i64::from(radial * radial < square);
        let tool_delta = 2 * ((TOOL_PLUS + 1) / 2);
        let bore_delta = plus.max(tool_delta);
        (drill_space + tool_delta).max(same.max(different) + bore + bore_delta - tool) + offset
    } else {
        drill_space
    };
    *board = staged;
    board["rules"]["through_opening_um"] = json!(via);
    board["rules"]["mask_dam_um"] = json!(dam);
    board["rules"]["plane_web_um"] = json!(web);
    if perimeter {
        if let Some(rules) = board["rules"].as_object_mut() {
            rules.remove("plane_fanout");
        }
        board["rules"]["pth_file_diameter"] = d["pth_file_diameter"].clone();
        result["drill_design"]["via_field"] = d["via_field"].clone();
        result["drill_design"]["pth_file_diameter"] = d["pth_file_diameter"].clone();
    } else {
        board["rules"]["plane_fanout"] = json!(enabled);
    }
    if drill_space > hole_gap {
        board["rules"]["drill_reserve_um"] = json!(drill_space - hole_gap);
    }
    result["drill_design"]["mask_dam_um"] = json!(dam);
    result["drill_design"]["via_opening_um"] = json!(via);
    result["stock_provenance"]["design"] = d.clone();
    Ok(Some(result))
}
#[cfg(test)]
mod tests {
    use super::*;

    // Deliberately synthetic cards and a minimal carrier, independent of
    // which optional production files are present at test time.
    fn sample() -> (Value, Value) {
        let board = json!({"size":[50000,40000],"line":120,"gap":140,"min_finished_um":200,
            "ground":"g","planes":{"2":"g","7":"p"},"rules":{},
            "parts":[{"mpn":"IC","bind":{"A1":"p"},"package":{"kind":"BGA","source":{},
                "lands":{"ball":{"size":[400,400],"mask":[550,550],"paste":[400,400]}},
                "sites":[["A1","supply","power",[0,0],"ball"]]}}]});
        let card = json!({"schema":"UntentedLaminateCandidates/1","units":"um","qualified":false,
            "sources":{"test":"synthetic"},"scope":"nominal",
            "choices":[{"nominal_board_um":1650,"copper_um":vec![35;8],
                "dielectric_um":[220,150,220,150,220,150,220]}],
            "through_screen_um":[[350,250,600]],
            "supplier":{"size_gt_um":0,"size_max_um":50000,"actual_dam_min_um":100,
                "mechanical_drill_um":[350,350],"drill_step_um":50,"tool_step_um":50,
                "finished_spacing_same_um":300,"finished_spacing_different_um":500,
                "finished_upper_deviation_um":100,
                "drill_spacing_um":300,"line_um":100,"gap_um":120,"edge_min_um":230,
                "via_opening_over_finished_um":250,"tent":false,"via_tool_adjusted":true,
                "blind":false,"buried":false,"microvia":false,"board_tolerance_pct":10,
                "one_oz_annulus_min_um":125,"max_tool_aspect":8,"solder_mask_coverage_um":50,
                "solder_mask_min_clearance_um":50,"solder_mask_min_web_um":70,
                "outer_min_gap_um":120,"inner_min_gap_um":120},
            "design":{"entry_mpn":"IC","base_sha256":hash("base"),"revision":"test",
                "pitch_um":800,"ball_copper_um":400,"ball_mask_um":500,"via_opening_um":500,
                "plane_web_um":100,"minimum_gap_um":140,"nominal_plate_um":50,
                "terminal_supply":"supply","max_shared_balls":1,"via_field":"perimeter",
                "pth_file_diameter":"finished"}});
        (board, card)
    }

    fn attempt(board: &mut Value, data: &Value, perimeter: bool) -> Res<Option<Value>> {
        let chosen = json!({"mpn":"IC","pitch_um":800});
        let lib = json!({"entries":{"ML23":{"mask_bridge":80,"ring":50,"hole_gap":180}}});
        apply(
            board,
            &chosen,
            &lib,
            "base",
            data,
            &hash(&data.to_string()),
            perimeter,
        )
    }

    #[test]
    fn perimeter_does_not_claim_interstitial_clearance() {
        let (mut board, data) = sample();
        let result = attempt(&mut board, &data, true).unwrap().unwrap();
        let d = &result["drill_design"];
        assert_eq!(d["through_um"], json!([350, 250, 600]));
        assert_eq!(d["considered"][0]["opening"], false);
        assert_eq!(d["considered"][0]["foreign_copper"], false);
        assert_eq!(d["via_field"], "perimeter");
        assert_eq!(d["pth_file_diameter"], "finished");
        assert_eq!(board["rules"]["pth_file_diameter"], "finished");
        assert_eq!(board["rules"]["drill_reserve_um"], 462);
        let mut stronger = data.clone();
        stronger["supplier"]["finished_spacing_same_um"] = json!(550);
        let mut fresh = sample().0;
        attempt(&mut fresh, &stronger, true).unwrap().unwrap();
        assert_eq!(fresh["rules"]["drill_reserve_um"], 512);
        let mut narrow = data.clone();
        narrow["supplier"]["finished_upper_deviation_um"] = json!(50);
        let mut fresh = sample().0;
        attempt(&mut fresh, &narrow, true).unwrap().unwrap();
        assert_eq!(fresh["rules"]["drill_reserve_um"], 438);
        assert!(board["rules"].get("plane_fanout").is_none());
        assert_eq!(
            board["parts"][0]["package"]["source"]["mask_card_sha256"],
            result["stock_provenance"]["sha256"]
        );
    }

    #[test]
    fn signed_but_incompatible_rules_fail_closed() {
        let (original, data) = sample();
        let raw = data.to_string();
        assert!(decode(&raw, &hash("changed")).is_err());
        assert!(decode(&raw, &hash(&raw)).is_ok());
        for (key, value) in [
            ("/design/max_shared_balls", json!(2)),
            ("/supplier/finished_spacing_same_um", json!(-1)),
            ("/supplier/finished_upper_deviation_um", json!(-1)),
            ("/design/pth_file_diameter", json!("tool")),
            ("/supplier/via_tool_adjusted", json!(false)),
            ("/supplier/max_tool_aspect", json!(3)),
            ("/supplier/solder_mask_coverage_um", json!(51)),
            ("/through_screen_um/0/1", json!(240)),
            ("/design/base_sha256", json!("mismatch")),
        ] {
            let mut bad = data.clone();
            *bad.pointer_mut(key).unwrap() = value;
            let mut board = original.clone();
            assert!(attempt(&mut board, &bad, true).is_err(), "{key}");
            assert_eq!(original, board);
        }
        let mut other = original;
        other["size"][0] = json!(50001);
        assert!(attempt(&mut other, &data, true).unwrap().is_none());
    }

    #[test]
    fn prior_tool_based_shared_grid_keeps_its_contract() {
        let (mut board, mut data) = sample();
        data["design"] = json!({"entry_mpn":"IC","base_sha256":hash("base"),
            "revision":"grid","terminal_supply":"supply","pitch_um":800,
            "ball_copper_um":400,"ball_mask_um":500,"via_opening_um":350,
            "minimum_gap_um":140,"nominal_plate_um":20,"plane_web_um":100,"max_shared_balls":2});
        data["supplier"]["mechanical_drill_um"] = json!([250, 250]);
        data["supplier"]["via_tool_adjusted"] = json!(false);
        data["supplier"]["via_opening_over_drill_um"] = json!(100);
        data["supplier"]["one_oz_annulus_min_um"] = json!(100);
        data["through_screen_um"] = json!([[250, 210, 450]]);
        let report = attempt(&mut board, &data, false).unwrap().unwrap();
        assert_eq!(
            report["drill_design"]["considered"][0]["foreign_copper"],
            true
        );
        assert!(report["drill_design"].get("via_field").is_none());
        assert!(board["rules"].get("pth_file_diameter").is_none());
        assert_eq!(board["rules"]["plane_fanout"], json!(["p"]));
    }
}
