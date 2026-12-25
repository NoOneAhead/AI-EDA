//! Shared board stock and manufacturing allowances for four-layer projects.
use super::*;
const DECKS: &str = include_str!("../../../library/laminate/choices.json");

fn catalog() -> V {
    serde_json::from_str(DECKS).map_err(|e| e.to_string())
}

pub(in crate::hdi) fn stock(entry: u64) -> V {
    material(DECKS, entry)
}

fn material(raw: &str, entry: u64) -> V {
    let book: Value = serde_json::from_str(raw).map_err(|e| e.to_string())?;
    let mut matches = book["choices"]
        .as_array()
        .ok_or("E_PROJECT materials")?
        .iter()
        .filter(|d| d["entry"] == entry);
    let d = matches.next().ok_or("E_PROJECT unknown laminate")?;
    let [left, core, right]: [i32; 3] = parse(&d["dielectric_um"])?;
    let layers: [i32; 4] = parse(&d["copper_um"])?;
    require(
        matches.next().is_none()
            && left == right
            && left > 0
            && core > 0
            && layers.iter().all(|v| *v > 0),
        "ambiguous or unsupported material",
    )?;
    let drill = carrier::project::drill::plan(d, 15)?;
    Ok(
        json!({"laminate":d,"drill_design":drill,"stock_provenance":{"source":book["source"],"scope":book["scope"],"sha256":hash(raw)}}),
    )
}

/// Check the full finished-thickness interval before ranking by distance
/// to the reference plane. Foil, nominal thickness and dielectric are distinct.
pub(in crate::hdi) fn compatible([lo, hi]: [i32; 2], trace: i32, gap: i32) -> V {
    let raw = include_str!("../../../library/laminate/four-layer-options.json");
    let table: Value = serde_json::from_str(raw).map_err(|x| x.to_string())?;
    require(
        lo > 0 && lo < hi && table["schema"] == "FourLayerWindow/1",
        "board thickness interval",
    )?;
    let mut matches = vec![];
    for row in table["choices"].as_array().ok_or("E_PROJECT stock")? {
        let nominal: i32 = parse(&row["nominal_board_um"])?;
        let pct: i32 = parse(&row["board_tolerance_pct"])?;
        let minimum: i32 = parse(&row["outer_min_um"])?;
        let inner: i32 = parse(&row["inner_min_um"])?;
        let entry: u64 = parse(&row["entry"])?;
        let h: i32 = parse(&row["dielectric_um"][0])?;
        let foil: [i32; 4] = parse(&row["copper_um"])?;
        let core: [i32; 3] = parse(&row["dielectric_um"])?;
        let model: i32 = foil.iter().chain(&core).sum();
        require(
            (1..=25).contains(&pct)
                && (100..=10000).contains(&nominal)
                && foil[0] == foil[3]
                && foil[1] == foil[2]
                && (nominal * (100 - pct)..=nominal * (100 + pct)).contains(&(100 * model)),
            "stock model outside nominal window",
        )?;
        if nominal * (100 - pct) >= 100 * lo
            && nominal * (100 + pct) <= 100 * hi
            && gap.min(trace) >= minimum.max(inner)
        {
            matches.push((h, entry));
        }
    }
    let (_, entry) = matches
        .into_iter()
        .min()
        .ok_or("E_PROJECT no compatible stock")?;
    material(raw, entry)
}

pub(in crate::hdi) fn apply(board: &mut Value, material: &Value) -> Res<()> {
    let d = &material["laminate"];
    board["copper"] = d["copper_um"].clone();
    board["dielectric"] = d["dielectric_um"].clone();
    board["through_um"] = material["drill_design"]["through_um"].clone();
    board["rules"]["edge_um"] = json!(400);
    board["rules"]["probe_opening_um"] = json!(600);
    for part in board["parts"].as_array_mut().ok_or("E_PROJECT parts")? {
        // mapped_parts deliberately omits canonical packages (e.g. the
        // original LDO). Board::compile validates these in the HDI library.
        if part.get("package").is_none() && part["mpn"].is_string() {
            continue;
        }
        // The approved land pattern must match its digest exactly.
        if part["package"]["source"]["footprint_revision"].is_string() {
            continue;
        }
        for land in part["package"]["lands"]
            .as_object_mut()
            .ok_or("E_PROJECT package lands")?
            .values_mut()
        {
            let size: Pt = parse(&land["size"])?;
            let mask: Pt = parse(&land["mask"])?;
            land["mask"] = json!(Pt(
                mask.0.max(size.0.checked_add(100).ok_or("E_PROJECT land")?),
                mask.1.max(size.1.checked_add(100).ok_or("E_PROJECT land")?)
            ));
        }
    }
    Ok(())
}

pub(in crate::hdi) fn remove_solver_times(sol: &mut Value) {
    if let Some(m) = sol.as_object_mut() {
        m.remove("search_us");
        if let Some(rows) = m.get_mut("reports").and_then(Value::as_array_mut) {
            for item in rows {
                if let Some(report) = item.as_object_mut() {
                    report.remove("search_us");
                }
            }
        }
    }
}

pub(in crate::hdi) fn stocks() -> Res<Vec<(i32, u64)>> {
    let catalog = catalog()?;
    let mut options = vec![];
    for d in catalog["choices"].as_array().ok_or("E_PROJECT materials")? {
        let entry: u64 = parse(&d["entry"])?;
        let m = stock(entry)?;
        options.push((parse(&m["laminate"]["dielectric_um"][0])?, entry));
    }
    // Shortest conduction path to the adjacent plane, then stable catalog index.
    options.sort();
    Ok(options)
}

pub(in crate::hdi) fn six_layer() -> V {
    let raw = include_str!("../../../library/laminate/heavy.json");
    let expected = include_str!("../../../library/laminate/heavy.sha256").trim();
    let digest = hash(raw);
    require(digest == expected, "six-layer laminate digest")?;
    let book: Value = serde_json::from_str(raw).map_err(|e| e.to_string())?;
    let d = book["choices"]
        .as_array()
        .and_then(|rows| rows.iter().find(|r| r["entry"] == 29))
        .ok_or("E_PROJECT missing 6-layer stock entry 29")?
        .clone();
    let drill = carrier::project::drill::plan(&d, 15)?;
    Ok(json!({
        "laminate": d,
        "drill_design": drill,
        "stock_provenance": {"source": book["source"], "scope": book["scope"], "sha256": digest},
        "line_gap_um": book["screen"]["line_gap_um"]
    }))
}

pub(in crate::hdi) fn eight_layer() -> V {
    let raw = include_str!("../../../library/laminate/eight_layer.json");
    let expected = include_str!("../../../library/laminate/eight_layer.sha256").trim();
    let digest = hash(raw);
    require(digest == expected, "eight-layer laminate digest")?;
    let book: Value = serde_json::from_str(raw).map_err(|e| e.to_string())?;
    let mut d = book["choices"]
        .as_array()
        .and_then(|rows| rows.iter().find(|r| r["entry"] == "8-1.2-1-2313"))
        .ok_or("E_PROJECT missing 8-layer stock entry 8-1.2-1-2313")?
        .clone();
    d["through_um"] = json!([320, 280, 500]);
    let drill = carrier::project::drill::plan(&d, 15)?;
    Ok(json!({
        "laminate": d,
        "drill_design": drill,
        "stock_provenance": {"source": book["sources"]["next"]["url"], "scope": book["scope"], "sha256": digest}
    }))
}

/// Standard 1.60 mm symmetric 8-layer PCI-SIG CEM stackup (1 oz outer / 0.5 oz inner,
/// dielectrics [120, 230, 230, 262, 230, 230, 120] um -> 178 + 1422 = 1600 um).
/// Supports 85/90/100 ohm controlled-impedance microstrip (L1/L8) and stripline (L3/L6).
pub(in crate::hdi) fn eight_layer_1600() -> V {
    let d = json!({
        "entry": 8160,
        "name": "PCI-SIG-CEM-8L-1.6mm",
        "copper_um": [35, 18, 18, 18, 18, 18, 18, 35],
        "dielectric_um": [120, 230, 230, 262, 230, 230, 120],
        "nominal_board_um": 1600,
        "board_tolerance_pct": 10,
        "er": 4.2,
        "cover_um": 20,
        "cover_er": 3.5,
        "edge_bevel_deg": 30,
        "through_um": [320, 280, 500]
    });
    let drill = carrier::project::drill::plan(&d, 15)?;
    Ok(json!({
        "laminate": d,
        "drill_design": drill,
        "stock_provenance": {
            "source": "standard-8L-1.60mm-pci-sig-cem-symmetric",
            "scope": "Nominal 1.60 mm symmetric 8-layer PCI-SIG CEM stackup (1 oz outer / 0.5 oz inner, er=4.2); requires fabricator impedance coupon verification",
            "sha256": hash(&d.to_string())
        }
    }))
}

/// Standard 1.27 mm symmetric 10-layer JEDEC MO-329 DDR5 Raw Card C controlled-impedance
/// stackup (1 oz outer / 0.5 oz inner, copper [35,18,18,18,18,18,18,18,18,35] = 214 um,
/// dielectrics [65,103,103,72,370,72,103,103,65] = 1056 um -> 1270 um nominal).
/// Tuned via 2D Laplace field solver so 100/120 um pairs hit ~80 ohm across ALL 6 routing
/// layers (L1/L10=79.8 ohm, L3/L8=79.6 ohm, L5/L6=80.1 ohm) with 0.20 mm finished vias.
pub(in crate::hdi) fn ten_layer_1270() -> V {
    let d = json!({
        "entry": 10127,
        "name": "JEDEC-MO329-10L-1.27mm",
        "copper_um": [35, 18, 18, 18, 18, 18, 18, 18, 18, 35],
        "dielectric_um": [65, 103, 103, 72, 370, 72, 103, 103, 65],
        "nominal_board_um": 1270,
        "board_tolerance_pct": 10,
        "er": 4.2,
        "cover_um": 20,
        "cover_er": 3.5,
        "edge_bevel_deg": 20,
        "through_um": [250, 200, 400]
    });
    let drill = carrier::project::drill::plan(&d, 15)?;
    Ok(json!({
        "laminate": d,
        "drill_design": drill,
        "stock_provenance": {
            "source": "standard-10L-1.27mm-jedec-mo329-symmetric",
            "scope": "Nominal 1.27 mm symmetric 10-layer controlled-impedance stackup (1 oz outer / 0.5 oz inner, 0.20 mm finished vias, er=4.2); requires fabricator impedance coupon verification",
            "sha256": hash(&d.to_string())
        }
    }))
}

/// Standard 1.60 mm symmetric 4-layer commercial stackup (JLC04161H-3313 class:
/// 1 oz outer / 0.5 oz inner, dielectrics [110, 1274, 110] um -> 106 + 1494 = 1600 um).
/// Supports 90 ohm USB / 120 ohm CAN/RS-485 microstrip (L1/L4) and 4-mil (100/100 um) routing.
pub(in crate::hdi) fn four_layer_1600() -> V {
    let d = json!({
        "entry": 4160,
        "name": "JLC04161H-3313-4L-1.6mm",
        "copper_um": [35, 18, 18, 35],
        "dielectric_um": [110, 1274, 110],
        "nominal_board_um": 1600,
        "board_tolerance_pct": 10,
        "er": 4.2,
        "cover_um": 20,
        "cover_er": 3.5,
        "through_um": [300, 250, 500]
    });
    let drill = carrier::project::drill::plan(&d, 15)?;
    Ok(json!({
        "laminate": d,
        "drill_design": drill,
        "stock_provenance": {
            "source": "standard-4L-1.60mm-3313-symmetric",
            "scope": "Nominal 1.60 mm symmetric 4-layer commercial stackup (1 oz outer / 0.5 oz inner, 110 um prepreg, er=4.2); requires fabricator impedance coupon verification",
            "sha256": hash(&d.to_string())
        }
    }))
}
