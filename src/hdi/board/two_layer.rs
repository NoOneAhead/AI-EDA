//! A two-face stock proposal. Isolate customer design margins from published rules.
use super::*;
use std::sync::OnceLock;

const STOCK: &str = include_str!("../../../library/laminate/two_layer.json");

const HEAVY: &str = include_str!("../../../library/laminate/two_layer_heavy.json");

fn select(raw: &str) -> V {
    let deck: Value = serde_json::from_str(raw).map_err(|e| format!("E_STOCK {e}"))?;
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
        "sha256":hash(raw)},"drill_design":design}),
    )
}

pub(in crate::hdi) fn selection() -> Res<&'static Value> {
    static POLICY: OnceLock<V> = OnceLock::new();
    POLICY
        .get_or_init(|| select(STOCK))
        .as_ref()
        .map_err(Clone::clone)
}

pub(in crate::hdi) fn with_copper(foil: Option<&Value>) -> Res<&'static Value> {
    let Some(foil) = foil else { return selection() };
    if *foil == selection()?["laminate"]["copper_um"] {
        return selection();
    }
    static PROFILE: OnceLock<V> = OnceLock::new();
    let next = PROFILE
        .get_or_init(|| select(HEAVY))
        .as_ref()
        .map_err(Clone::clone)?;
    require(
        *foil == next["laminate"]["copper_um"],
        "unsupported two-face copper schedule",
    )?;
    Ok(next)
}

pub(in crate::hdi) fn accepts(hole: Option<[i32; 3]>) -> bool {
    let Some(actual) = hole else {
        return false;
    };
    selection().is_ok_and(|profile| {
        parse::<[i32; 3]>(&profile["drill_design"]["through_um"]) == Ok(actual)
    })
}

pub(in crate::hdi) fn cavity_limit(d: &Deck) -> f64 {
    with_copper(Some(&json!(d.copper)))
        .ok()
        .and_then(|p| p["laminate"]["supplier"]["gap_min_um"].as_f64())
        .unwrap_or_default()
        .max(127.)
}

pub(super) fn stack_allowed(d: &Deck) -> bool {
    // The original coupon and stock remain readable with their own tool
    // tables. A heavier foil does not inherit the coupon's geometry.
    if d.copper == [35, 35] && d.dielectric == [1530] {
        return d.through_um == Some([340, 300, 600]) || accepts(d.through_um);
    }
    let Ok(profile) = with_copper(Some(&json!(d.copper))) else {
        return false;
    };
    let stock = &profile["laminate"];
    let rules = &stock["supplier"];
    let Some([tool, _, land]) = d.through_um else {
        return false;
    };
    json!(d.dielectric) == stock["dielectric_um"]
        && json!(d.through_um) == profile["drill_design"]["through_um"]
        && rules["line_min_um"]
            .as_i64()
            .is_some_and(|min| i64::from(d.line) >= min)
        && rules["gap_min_um"]
            .as_i64()
            .is_some_and(|min| i64::from(d.gap) >= min)
        && d.rules
            .through_opening_um
            .is_some_and(|v| (tool..=land).contains(&v))
        && rules["dam_min_um"]
            .as_i64()
            .is_some_and(|min| d.rules.mask_dam_um.is_some_and(|v| i64::from(v) >= min))
}

// The 35 um stock predates PTH fields. Preserve its pinned raw bytes.
// Both ENIG rule sheets classify >450 um as compensated component bores.
// Require both the file diameter and the internal tool estimate in range.
fn check_lands(b: &Value, rules: &Value) -> Res<bool> {
    let [min, max] = rules
        .get("pth_tool_um")
        .map(parse::<[i32; 2]>)
        .transpose()?
        .unwrap_or([500, 5600]);
    let ring = rules
        .get("pth_annulus_min_um")
        .map(parse::<i32>)
        .transpose()?
        .unwrap_or(200);
    let smd: i32 = parse(&rules["smd_min_um"])?;
    let mut leads = false;
    for part in b["parts"].as_array().ok_or("E_MODULE parts")? {
        let id = part["id"].as_str().ok_or("E_MODULE part id")?;
        for (name, land) in part["package"]["lands"]
            .as_object()
            .ok_or("E_MODULE lands")?
        {
            let [x, y]: [i32; 2] = parse(&land["size"])?;
            if let Some(hole) = land.get("pth_um") {
                let [tool, finished, plate]: [i32; 3] = parse(hole)?;
                if !(min..=max).contains(&finished)
                    || !(min..=max).contains(&tool)
                    || !(12..=80).contains(&plate)
                    || finished + 2 * plate != tool
                    || x.min(y) < tool + 2 * ring
                {
                    return Err(format!(
                        "E_MODULE_BOARD terminal={id}.{name} PTH drill={tool} finished={finished} pad={} ring_min={ring} um",
                        x.min(y)
                    ));
                }
                leads = true;
            } else if x.min(y) < smd {
                return Err(format!(
                    "E_MODULE_BOARD terminal={id}.{name} SMD pad below {smd} um"
                ));
            }
        }
    }
    Ok(leads)
}

// Plan and placement use exactly the same rounded process minima.
pub(in crate::hdi) fn line_gap(profile: &Value, mut values: [i32; 2]) -> Res<[i32; 2]> {
    let rules = &profile["laminate"]["supplier"];
    for (v, field) in values.iter_mut().zip(["line_min_um", "gap_min_um"]) {
        let min: i32 = parse(&rules[field])?;
        if *v < min {
            *v = 10 * ((min + 9) / 10);
        }
    }
    Ok(values)
}

pub(in crate::hdi) fn apply(plan: &mut Value, profile: &Value) -> Res<()> {
    let b = &mut plan["board"];
    let stock = &profile["laminate"];
    let rules = &stock["supplier"];
    let size: Pt = parse(&b["size"])?;
    let [line, gap] = line_gap(profile, [parse(&b["line"])?, parse(&b["gap"])?])?;
    b["line"] = json!(line);
    b["gap"] = json!(gap);
    if check_lands(b, rules)? {
        b["rules"]["pth_file_diameter"] = json!("finished_leads");
    }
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
    // Neither AISLER stock supports tented vias. Size the aperture for
    // the declared tool plus our independent registration stress: tool
    // +75 and 50/15 um per axis for the drill and mask respectively.
    let [tool, _, land]: [i32; 3] = parse(&b["through_um"])?;
    let window = ((tool + 75 + 2 * 92 + 9) / 10) * 10;
    require(window + 2 * 22 <= land, "through opening outside via land")?;
    b["rules"]["through_opening_um"] = json!(window);
    let min: i32 = parse(&rules["dam_min_um"])?;
    let dam = b["rules"]["mask_dam_um"].as_i64().unwrap_or(0);
    b["rules"]["mask_dam_um"] = json!(dam.max(i64::from(min)));
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn part(hole: [i32; 3], width: i32) -> Value {
        json!({"parts":[{"id":"J","package":{"lands":{"A":{"size":[width,width],"pth_um":hole}}}}]})
    }

    #[test]
    fn finished_component_holes_are_screened_before_routing() {
        for (foil, ring) in [(35, 200), (70, 300)] {
            let p = with_copper(Some(&json!([foil, foil]))).unwrap();
            let s = &p["laminate"]["supplier"];
            let diameter = 540 + 2 * ring;
            assert!(check_lands(&part([540, 500, 20], diameter), s).unwrap());
            for bad in [
                part([538, 498, 20], diameter),
                part([540, 500, 20], diameter - 2),
                part([540, 500, 19], diameter),
                part([5602, 5562, 20], 7000),
            ] {
                assert!(check_lands(&bad, s).unwrap_err().contains("terminal=J.A"));
            }
        }
        assert!(with_copper(Some(&json!([35, 70]))).is_err());
        assert!(with_copper(Some(&json!([105, 105]))).is_err());
    }
}
