//! A two-face stock proposal. Isolate customer design margins from published rules.
use super::*;
use std::sync::OnceLock;

const STOCK: &str = include_str!("../../../library/laminate/two_layer.json");

fn select() -> V {
    let deck: Value = serde_json::from_str(STOCK).map_err(|e| format!("E_STOCK {e}"))?;
    let q = &deck["screen"];
    let u = &deck["supplier"];
    let [lo, hi]: [i32; 2] = parse(&u["via_tool_um"])?;
    let [a, b]: [i32; 2] = parse(&deck["copper_um"])?;
    let [core]: [i32; 1] = parse(&deck["dielectric_um"])?;
    let nominal = parse::<i32>(&deck["nominal_board_um"])?;
    let factor = 100 + parse::<i32>(&q["thickness_plus_pct"])?;
    let limit = parse::<i32>(&q["aspect_limit"])?;
    let wall = parse::<i32>(&q["nominal_plate_um"])?;
    let grid = parse::<i32>(&q["bore_grid_um"])?;
    let min = parse::<i32>(&q["minimum_finished_um"])?;
    let minus = parse::<i32>(&q["finished_minus_um"])?;
    let ring =
        parse::<i32>(&q["nominal_tool_ring_min_um"])?.max(parse::<i32>(&u["via_annulus_min_um"])?);
    require(
        deck["schema"] == "SurfaceLaminate/1"
            && nominal == a + b + core
            && nominal > 0
            && limit > 0
            && grid > 0
            && minus > 0
            && min >= 250
            && (12..=80).contains(&wall)
            && lo > 0
            && hi >= lo
            && factor >= 100,
        "two-face stock",
    )?;
    let low = min.max((nominal * factor + 100 * limit - 1) / (100 * limit));
    let floor = (low + minus).max(lo - 2 * wall);
    let bore = ((floor + grid - 1) / grid) * grid;
    let tool = bore + 2 * wall;
    require(
        (lo..=hi).contains(&tool) && between(tool) && between(bore),
        "two-face drill",
    )?;
    let land = (tool + 2 * ring + 9) / 10 * 10;
    let trial = json!({"through_um":[tool,bore,land]});
    let design = carrier::project::drill::plan(&trial, parse(&q["edge_loss_um"])?)?;
    require(
        design["finished_plus_um"] == minus,
        "two-face bore allowance",
    )?;
    Ok(
        json!({"laminate":deck,"stock_provenance":{"source":deck["source"],"scope":deck["scope"],
        "sha256":hash(STOCK)},"drill_design":design}),
    )
}

pub(in crate::hdi) fn selection() -> Res<&'static Value> {
    static POLICY: OnceLock<V> = OnceLock::new();
    POLICY.get_or_init(select).as_ref().map_err(Clone::clone)
}

pub(in crate::hdi) fn accepts(hole: Option<[i32; 3]>) -> bool {
    let Some(actual) = hole else {
        return false;
    };
    selection().is_ok_and(|profile| {
        parse::<[i32; 3]>(&profile["drill_design"]["through_um"]) == Ok(actual)
    })
}

pub(in crate::hdi) fn apply(plan: &mut Value, profile: &Value) -> Res<()> {
    let b = &mut plan["board"];
    let stock = &profile["laminate"];
    let rules = &stock["supplier"];
    let size: Pt = parse(&b["size"])?;
    require(
        size.0.min(size.1) > parse::<i32>(&rules["size_gt_um"])?
            && size.0.max(size.1) <= parse::<i32>(&rules["size_max_um"])?
            && parse::<i32>(&b["line"])? >= parse::<i32>(&rules["line_min_um"])?
            && parse::<i32>(&b["gap"])? >= parse::<i32>(&rules["gap_min_um"])?
            && b["min_finished_um"] == stock["screen"]["minimum_finished_um"]
            && b["parts"]
                .as_array()
                .is_some_and(|ps| ps.iter().all(|p| p["package"].is_object())),
        "two-face process and package scope",
    )?;
    b["copper"] = stock["copper_um"].clone();
    b["dielectric"] = stock["dielectric_um"].clone();
    b["through_um"] = profile["drill_design"]["through_um"].clone();
    Ok(())
}
