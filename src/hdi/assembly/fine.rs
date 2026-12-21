//! Select the closest available reference spacing before arranging a dense
//! bus. A laminate and nominal drill programme alone cannot qualify a lot.
use super::*;

// Match the order to the supplier file before a placement candidate is
// considered. The independent reader pins the actual reference snapshots.
fn offered(book: &Value, limits: rules::ArtworkInspection) -> bool {
    let Some((host, _)) = book["source"]
        .as_str()
        .and_then(|s| s.strip_prefix("https://"))
        .and_then(|u| u.split_once('/'))
    else {
        return false;
    };
    let supplier = &book["supplier"];
    let service = &book["service"];
    let roles = ["source", "quality_reference", "mask_reference"];
    let accepted = &book["screen"]["inspection_basis"]["acceptance"];
    let prefix = format!("https://{host}/");
    !host.is_empty()
        && supplier["class3_pth_um"] == limits.wall_min_um
        && supplier.get("approved_lot").is_some_and(Value::is_null)
        && book["screen"]
            .get("inspection_accepted")
            .is_some_and(Value::is_null)
        && service["board_spec"] == "IPC 6012 Class 3"
        && service["mask_class"] == "IPC-SM-840 H"
        && accepted["document"] == "IPC-6012F"
        && accepted["class"] == 3
        && accepted["agreement_below_pitch_um"] == 650
        && roles
            .iter()
            .filter_map(|k| service[*k].as_str())
            .collect::<Set<_>>()
            .len()
            == roles.len()
        && roles.into_iter().all(|k| {
            text(service, k).is_ok_and(|key| {
                let row = &book["sources"][key];
                row["sha256"]
                    .as_str()
                    .is_some_and(|s| s.len() == 64 && s.bytes().all(|c| c.is_ascii_hexdigit()))
                    && row["url"].as_str().is_some_and(|s| s.starts_with(&prefix))
                    && row["locator"]
                        .as_str()
                        .is_some_and(|s| !s.trim().is_empty())
            })
        })
}

/// Bind the selected performance service and *this* layer schedule to
/// the CAM. The layer recipe, acceptance limits and hole ledger are
/// independently recoverable from process.json, including before fill.
pub(in crate::hdi) fn order(b: &Board, table: &[Value]) -> V {
    let source =
        b.d.rules
            .artwork_source
            .as_ref()
            .ok_or("missing drawing source")?;
    let (book, sha) = super::heavy::read_book("fine", "FineThroughLaminateCandidates/1")?;
    require(source.sha256 == sha, "changed drawing source")?;
    let mut rows = book["choices"]
        .as_array()
        .ok_or("layer recipes")?
        .iter()
        .filter(|row| row["entry"] == source.entry);
    let row = rows.next().ok_or("unknown layer recipe")?;
    let service = &book["service"];
    let rules =
        b.d.rules
            .artwork_inspection
            .ok_or("missing drawing limits")?;
    let supplier = &book["supplier"];
    require(
        rows.next().is_none()
            && row["qualified"] == false
            && row["vendor"] == supplier["vendor"]
            && row["copper_um"] == json!(b.d.copper)
            && row["dielectric_um"] == json!(b.d.dielectric)
            && book["screen"]["artwork_inspection"] == json!(rules)
            && offered(&book, rules),
        "incompatible order",
    )?;
    let fixed = table.iter().filter(|v| v["hole"]["vip"] == true).count();
    let coverage = json!({
        "drill_table_sha256":hash(&serde_json::to_string(table).map_err(|e|e.to_string())?),
        "bore_count":table.len(), "before_cap":fixed, "before_tent":table.len()-fixed,
        "annulus_layer_sites":table.len()*b.n(), "mask_faces":[1,b.n()],
        "reject_missing_site":true, "include_all_test_contacts":true,
        "common_mask_shift_um":b.proc.registration,"copper_edge_um":b.proc.etch,
    });
    Ok(json!({"stock":source,"laminate":row,"service":service,"coverage":coverage}))
}

fn select(board: &Value, book: &Value, digest: &str, compact: bool) -> V {
    let sup = &book["supplier"];
    let sc = &book["screen"];
    let layers: Vec<i32> = parse(&board["copper"])?;
    let height: i32 = parse(&board["dielectric"][0])?;
    let [line, gap]: [i32; 2] = parse(&sc["line_gap_um"])?;
    let min = parse::<i32>(&board["min_finished_um"])?.max(parse(&sc["min_finished_via_um"])?);
    let wall: i32 = parse(&sup["plating_min_um"])?;
    let [low, high]: [i32; 2] = parse(&sc["nominal_wall_um"])?;
    let step: i32 = parse(&sc["preferred_tool_step_um"])?;
    let inspection: rules::ArtworkInspection = parse(&sc["artwork_inspection"])?;
    let ring: i32 = parse(&sup["nominal_via_ring_mil"])?;
    let bore_tol: i32 = parse(&sup["selected_pth_tolerance_um"])?;
    let aspect: i32 = parse(&sup["maximum_aspect"])?;
    let finished_ring: i32 = parse(&sup["medium_outer_ring_finished_mil"])?;
    require(
        offered(book, inspection)
            && (1..=30).contains(&finished_ring)
            && layers.len() >= 4
            && (1..=500).contains(&step)
            && (1..=5000).contains(&height)
            && (1..=30).contains(&ring)
            && (1..=20).contains(&aspect)
            && (0..=500).contains(&bore_tol)
            && (100..=5000).contains(&min)
            && (12..=80).contains(&wall)
            && parse::<i32>(&board["line"])? >= line
            && parse::<i32>(&board["gap"])? >= gap,
        "fine line or barrel window",
    )?;
    let mut options = vec![];
    for row in book["choices"]
        .as_array()
        .ok_or("missing laminate candidates")?
    {
        let cu: Vec<i32> = parse(&row["copper_um"])?;
        if cu.len() != layers.len() || cu.iter().zip(&layers).any(|(c, target)| c < target) {
            continue;
        }
        let stack: Vec<i32> = parse(&row["dielectric_um"])?;
        let exact: Vec<i32> = parse(&row["dielectric_x2_um"])?;
        let pressed: i32 = parse(&row["laminated_board_um"])?;
        let thick: i32 = parse(&row["finished_board_um"])?;
        let tolerance: i32 = parse(&row["finished_tolerance_um"])?;
        require(
            row["vendor"] == sup["vendor"]
                && cu.iter().all(|v| *v == 35)
                && row["source_outer_base_um"] == 17.5
                && row["qualified"] == false
                && row["layers"] == cu.len()
                && stack.len() + 1 == cu.len()
                && exact.len() == stack.len()
                && exact.iter().eq(exact.iter().rev())
                && exact
                    .iter()
                    .zip(&stack)
                    .all(|(&x, &n)| (2..=8000).contains(&x) && (x + 1) / 2 == n)
                && (100..=10000).contains(&thick)
                && (1..=1000).contains(&tolerance)
                && (exact.iter().sum::<i32>() + 70 * (cu.len() as i32 - 1) + 10) / 20 * 10
                    == pressed,
            "fine laminate schedule",
        )?;
        for via in sc["through_options_um"]
            .as_array()
            .ok_or("missing through candidates")?
        {
            let [tool, bore, land]: [i32; 3] = parse(via)?;
            require(
                0 < bore && bore < tool && tool < land && land <= 5000 && (tool - bore) % 2 == 0,
                "barrel dimensions",
            )?;
            if !inspection.fits([tool, bore, land], min)
                || inspection.wall_min_um < wall
                || inspection.finished_plus_minus_um != bore_tol
                || bore < min + bore_tol
                || (land - tool) * 10 < 508 * ring
                || (land - bore) * 10 <= 508 * finished_ring
                || !(low.max(wall)..=high).contains(&((tool - bore) / 2))
                || thick + tolerance > aspect * (bore - bore_tol)
            {
                continue;
            }
            let rank = (
                (exact[0] - 2 * height).abs(),
                !compact && tool % step != 0,
                land,
                tool % step != 0,
                tool,
            );
            options.push((rank, row, via));
        }
    }
    let count = options.len();
    let (_, row, through) = options
        .into_iter()
        .min_by_key(|t| t.0)
        .ok_or("no fine laminate candidate")?;
    Ok(
        json!({"laminate":row,"through_um":through,"reference_target_um":height,
        "compatible":count,"qualified":false,"stock_provenance":{"source":book["source"],
        "scope":book["scope"],"sha256":digest}}),
    )
}

// A mask/land option belongs to a specific package drawing. Apply it
// before placement, preserving the source card, centres, thermal pad,
// embedded holes, solder paste pattern and all unrelated footprints.
// The component drawing fixes finished bores and centres. A thicker
// plated barrel must retain its annulus and fit inside the same thermal pad.
fn cap_size(pkg: &mut Value, data: &Value) -> Res<()> {
    let Some(cap) = data.get("capped_barrel") else {
        return Ok(());
    };
    let before: [i32; 3] = parse(&cap["from_um"])?;
    let [tool, bore, pad]: [i32; 3] = parse(&cap["to_um"])?;
    require(
        bore == before[1]
            && (100..=500).contains(&bore)
            && tool > before[0]
            && tool <= bore + 100
            && tool - bore >= 40
            && (tool - bore) % 2 == 0
            && pad >= before[2]
            && pad <= 1000
            && pad - tool >= before[2] - before[0]
            && pkg["source"].get("footprint_revision").is_none(),
        "capped barrel limits",
    )?;
    let mut changed = 0;
    for item in pkg["lands"]
        .as_object_mut()
        .ok_or("capped pad")?
        .values_mut()
    {
        let [w, h]: [i32; 2] = parse(&item["size"])?;
        if let Some(rows) = item.get_mut("vip_um").and_then(Value::as_array_mut) {
            for row in rows {
                let [x, y, t, f, d]: [i32; 5] = parse(row)?;
                require(
                    [t, f, d] == before
                        && i64::from(x).abs() * 2 + i64::from(pad) <= i64::from(w)
                        && i64::from(y).abs() * 2 + i64::from(pad) <= i64::from(h),
                    "capped barrel envelope",
                )?;
                *row = json!([x, y, tool, bore, pad]);
                changed += 1;
            }
        }
    }
    require(
        changed > 0 && cap["count"] == changed,
        "missing thermal barrel",
    )
}

/// Bind a two-pad symbol to an approved pair of altered lands. Both
/// terminals must use the same drawing; arbitrary size differences remain
/// invalid, including a changed stencil or a different nominal MPN drawing.
pub(in crate::hdi) fn adjusted_passives(b: &Board) -> V {
    let Some(limits) = b.d.rules.artwork_inspection else {
        return Ok(json!({}));
    };
    let (book, _) = super::heavy::read_book("fine", "FineThroughLaminateCandidates/1")?;
    let sc = &book["screen"];
    require(
        sc["artwork_inspection"] == json!(limits),
        "passive process mismatch",
    )?;
    reductions(&json!(b.d.parts), &sc["passive_art"], true)
}

fn reductions(parts: &Value, options: &Value, inspect: bool) -> V {
    let mut result = json!({});
    for p in parts.as_array().ok_or("fine package list")? {
        let key = text(p, "mpn")?;
        let Some(option) = options.get(key) else {
            continue;
        };
        let pkg = &p["package"];
        let [x, y]: [i32; 2] = parse(&option["from_um"])?;
        let delta: i32 = parse(&option["shrink_um"])?;
        if inspect
            && pkg["lands"]
                .as_object()
                .is_some_and(|m| m.values().all(|v| v["size"] == json!([x, y])))
        {
            continue;
        }
        let shrink = if inspect { delta } else { 0 };
        let pitch: i32 = parse(&option["pitch_um"])?;
        require(
            (1..=40).contains(&delta)
                && (250..=2000).contains(&x)
                && (x..=3000).contains(&y)
                && (x..=5000).contains(&pitch)
                && pitch % 2 == 0
                && delta * 10 <= x
                && option["source"] == pkg["source"]["ref"]
                && pkg["source"].get("footprint_revision").is_none()
                && pkg["sites"].as_array().is_some_and(|a| a.len() == 2)
                && pkg["sites"][0][3] == json!([-pitch / 2, 0])
                && pkg["sites"][1][3] == json!([pitch / 2, 0])
                && pkg["lands"].as_object().is_some_and(|m| {
                    !m.is_empty()
                        && m.values().all(|v| {
                            v["size"] == json!([x - shrink, y - shrink])
                                && v["size"] == v["paste"]
                                && v["rect"] == true
                                && v["smd"] != true
                                && v["paste_offsets"].is_null()
                                && v["vip_um"].is_null()
                                && v["pth_um"].is_null()
                        })
                }),
            "passive drawing mismatch",
        )?;
        let dims = [pitch - x + delta, x - delta, y - delta];
        let ranges: [[i32; 2]; 3] = parse(&option["gap_length_width_um"])?;
        require(
            dims.into_iter()
                .zip(ranges)
                .all(|(d, [lo, hi])| lo <= d && d <= hi),
            "passive artwork limits",
        )?;
        result[key] = json!(delta);
    }
    Ok(result)
}

fn periphery(parts: &mut Value, options: &Value) -> Res<()> {
    for part in parts.as_array_mut().ok_or("fine package list")? {
        let Some(opt) = options.get(text(part, "mpn")?) else {
            continue;
        };
        let pkg = &mut part["package"];
        let [a, b]: [i32; 2] = parse(&opt["nominal_um"])?;
        let [x, y]: [i32; 2] = parse(&opt["art_um"])?;
        let opening: i32 = parse(&opt["mask_um"])?;
        let count: usize = parse(&opt["count"])?;
        require(
            opt["source"] == pkg["source"]["ref"]
                && opt["qualified"] == false
                && (100..=a).contains(&x)
                && (a..=b).contains(&y)
                && a < b
                && b <= 5000
                && 10 * x >= 9 * a
                && 10 * y >= 9 * b
                && (1..=100).contains(&opening)
                && count >= 4,
            "unverified land source",
        )?;
        let mut changed = 0;
        for land in pkg["lands"]
            .as_object_mut()
            .ok_or("missing peripheral lands")?
            .values_mut()
        {
            let dim: [i32; 2] = parse(&land["size"])?;
            let target = if dim == [a, b] {
                [x, y]
            } else if dim == [b, a] {
                [y, x]
            } else {
                continue;
            };
            require(
                land["rect"] == true
                    && land["size"] == land["paste"]
                    && land["paste_offsets"].is_null()
                    && land["vip_um"].is_null()
                    && land["pth_um"].is_null()
                    && land["smd"] != true,
                "unsupported peripheral land",
            )?;
            land["size"] = json!(target);
            land["paste"] = json!(target);
            land["mask"] = json!(target.map(|v| v + 2 * opening));
            changed += 1;
        }
        require(changed == count, "peripheral land count")?;
        cap_size(pkg, opt)?;
    }
    Ok(())
}

// Use one minimum artwork expansion on all rectangular NSMD lands,
// including thermal islands. Never override a signed package revision.
fn mask_floor(parts: &mut Value, floor: i32) -> Res<()> {
    require((1..=100).contains(&floor), "fine opening")?;
    for part in parts.as_array_mut().ok_or("fine package list")? {
        let pkg = &mut part["package"];
        if pkg.is_null() {
            continue;
        }
        let locked = pkg["source"].get("footprint_revision").is_some();
        for land in pkg["lands"]
            .as_object_mut()
            .ok_or("missing lands")?
            .values_mut()
        {
            if land["rect"] != true || land["smd"] == true {
                continue;
            }
            let [x, y]: [i32; 2] = parse(&land["size"])?;
            let [u, v]: [i32; 2] = parse(&land["mask"])?;
            require(
                (1..=100000).contains(&x)
                    && (1..=100000).contains(&y)
                    && u >= x
                    && v >= y
                    && u - x == v - y,
                "nonuniform opening",
            )?;
            if u - x < 2 * floor {
                require(!locked, "locked mask expansion")?;
                land["mask"] = json!([x + 2 * floor, y + 2 * floor]);
            }
        }
    }
    Ok(())
}

pub(in crate::hdi) fn install(board: &mut Value, transfer: bool) -> Res<Option<Value>> {
    let dir = crate::catalog::root()?.join("laminate");
    if !dir.join("fine.json").exists() && !dir.join("fine.sha256").exists() {
        return Ok(None);
    }
    let (book, digest) = super::heavy::read_book("fine", "FineThroughLaminateCandidates/1")?;
    let mut material = select(board, &book, &digest, transfer)?;
    let guide = if transfer {
        let first = select(board, &book, &digest, false)?;
        let floor: i32 = parse(&book["screen"]["rectangular_mask_floor_um"])?;
        let shrink = reductions(&board["parts"], &book["screen"]["passive_art"], false)?;
        material["fanout"] =
            json!({"through_um":first["through_um"],"floor_um":floor,"shrink_um":shrink});
        first["through_um"].clone()
    } else {
        material["through_um"].clone()
    };
    let sc = &book["screen"];
    periphery(&mut board["parts"], &sc["periphery"])?;
    if !transfer {
        mask_floor(
            &mut board["parts"],
            parse(&sc["rectangular_mask_floor_um"])?,
        )?;
    }
    board["copper"] = material["laminate"]["copper_um"].clone();
    board["dielectric"] = material["laminate"]["dielectric_um"].clone();
    board["through_um"] = guide;
    board["rules"]["artwork_inspection"] = sc["artwork_inspection"].clone();
    board["rules"]["artwork_source"] = json!({"entry":material["laminate"]["entry"],
         "sha256":material["stock_provenance"]["sha256"]});
    board["rules"]["probe_opening_um"] = sc["probe_opening_um"].clone();
    board["rules"]["ground_fill_width_um"] = sc["ground_fill_width_um"].clone();
    board["rules"]["ground_pour_pitch_um"] = sc["ground_pour_pitch_um"].clone();
    let embedded = board["parts"]
        .as_array()
        .ok_or("fine parts")?
        .iter()
        .filter_map(|p| p["package"]["lands"].as_object())
        .flat_map(|lands| lands.values())
        .any(|v| v["vip_um"].as_array().is_some_and(|rows| !rows.is_empty()));
    board["rules"]["pth_file_diameter"] = json!(if embedded {
        "plated_before_fill"
    } else {
        "finished"
    });
    Ok(Some(material))
}

// Placement uses the ordinary drill grid. Rebuild the final board before
// compiling it and keep just the variable, unsoldered search parameters.
pub(in crate::hdi) fn finalize(board: &mut Value, material: &Value, seed: &mut Value) -> Res<()> {
    let floor: i32 = parse(&material["fanout"]["floor_um"])?;
    let mut prior = Map::new();
    for p in board["parts"].as_array().ok_or("fine parts")? {
        let mpn = text(p, "mpn")?;
        let Some(lands) = p["package"]["lands"].as_object() else {
            continue;
        };
        for (key, land) in lands {
            if land["rect"] == true && land["smd"] != true {
                let [x, _]: [i32; 2] = parse(&land["size"])?;
                let [u, _]: [i32; 2] = parse(&land["mask"])?;
                if u - x < 2 * floor {
                    require(u - x >= 40 && (u - x) % 2 == 0, "unsafe guide opening")?;
                    prior
                        .entry(mpn.to_owned())
                        .or_insert_with(Map::new)
                        .insert(key.clone(), (u - x) / 2);
                }
            }
        }
    }
    seed["fanout"] = material["fanout"].clone();
    seed["fanout"]["prior"] = json!(prior);
    board["through_um"] = material["through_um"].clone();
    for part in board["parts"].as_array_mut().ok_or("fine parts")? {
        let Some(delta) = material["fanout"]["shrink_um"].get(text(part, "mpn")?) else {
            continue;
        };
        let d: i32 = parse(delta)?;
        for land in part["package"]["lands"]
            .as_object_mut()
            .ok_or("fine pads")?
            .values_mut()
        {
            let dim: [i32; 2] = parse(&land["size"])?;
            land["size"] = json!(dim.map(|n| n - d));
            land["paste"] = land["size"].clone();
        }
    }
    mask_floor(&mut board["parts"], floor)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cap_compensation_leaves_unplated_signal_lands_unchanged() {
        let pad = json!({"size":[2600,2600],"vip_um":[[0,1000,340,300,500]]});
        let lead = json!({"size":[300,810]});
        let original = json!({"lands":{"1":lead,"ep":pad},"source":{}});
        let mut item = original.clone();
        let a = json!({"capped_barrel":{"from_um":[340,300,500],"to_um":[350,300,520],"count":1}});
        cap_size(&mut item, &a).unwrap();
        assert_eq!(item["lands"]["1"], lead);
        assert_eq!(
            item["lands"]["ep"]["vip_um"][0],
            json!([0, 1000, 350, 300, 520])
        );
        for invalid in [
            [340, 300, 520],
            [350, 290, 520],
            [350, 300, 508],
            [350, 300, 602],
        ] {
            let mut q = a.clone();
            q["capped_barrel"]["to_um"] = json!(invalid);
            assert!(cap_size(&mut original.clone(), &q).is_err());
        }
        assert!(cap_size(&mut item, &a).is_err());
    }

    #[test]
    fn source_scope_and_bore_filter_come_before_routing() {
        let (book, sha) =
            super::super::heavy::read_book("fine", "FineThroughLaminateCandidates/1").unwrap();
        let mut req = json!({"line":114,"gap":110,"min_finished_um":200,
            "copper":vec![18;8],"dielectric":[73]});
        let pick = |b: &Value, req: &Value| select(req, b, &sha, false);
        let a = pick(&book, &req).unwrap();
        assert_eq!(a["laminate"]["dielectric_um"][0], 71);
        req["dielectric"][0] = json!(120);
        let b = pick(&book, &req).unwrap();
        assert_eq!(b["laminate"]["dielectric_um"][0], 120);
        for (field, alternate) in [
            ("board_spec", "IPC 6012 Class 2"),
            ("mask_class", "IPC-SM-840 T"),
            ("source", "missing"),
            ("quality_reference", "qorder"),
        ] {
            let mut wrong = book.clone();
            wrong["service"][field] = json!(alternate);
            assert!(pick(&wrong, &req).is_err());
        }
        let mut wrong = book.clone();
        let id = text(&wrong["service"], "source").unwrap().to_owned();
        wrong["sources"][&id]["url"] = json!("https://example.org/another-vendor");
        assert!(pick(&wrong, &req).is_err());
        // Change the minimum finished bore and add a second size from
        // the thermal-pad drawing as a synthetic candidate. No coordinate is involved.
        req["min_finished_um"] = json!(245);
        let mut options = book.clone();
        options["screen"]["through_options_um"] = json!([[300, 250, 460]]);
        assert!(pick(&options, &req).is_err());
        options["screen"]["through_options_um"] = json!([[300, 250, 460], [350, 300, 520]]);
        assert_eq!(
            pick(&options, &req).unwrap()["through_um"],
            json!([350, 300, 520])
        );
        req["gap"] = json!(100);
        assert!(pick(&options, &req).is_err());
    }

    #[test]
    fn same_grid_diameter_can_require_new_barrel_and_registration_rules() {
        let (book, _) =
            super::super::heavy::read_book("fine", "FineThroughLaminateCandidates/1").unwrap();
        let win: rules::ArtworkInspection = parse(&book["screen"]["artwork_inspection"]).unwrap();
        assert!(win.fits([300, 250, 460], 200));
        assert_eq!(win.plane_web(0), 102);
        assert_eq!(win.plane_web(1), 104);
        let mut exact = book["screen"]["artwork_inspection"].clone();
        exact["min_trace_gap_nm"][0] = json!(102000);
        assert_eq!(
            parse::<rules::ArtworkInspection>(&exact)
                .unwrap()
                .plane_web(2),
            106
        );
        exact["min_trace_gap_nm"][0] = json!(102001);
        assert_eq!(
            parse::<rules::ArtworkInspection>(&exact)
                .unwrap()
                .plane_web(2),
            107
        );
        for v in [
            [290, 250, 450],
            [300, 250, 458],
            [300, 248, 460],
            [350, 302, 520],
        ] {
            assert!(!win.fits(v, 200));
        }
        assert!(win.mask(Pt(400, 400), Pt(452, 452)));
        assert!(!win.mask(Pt(400, 400), Pt(452, 450)));
    }
}
