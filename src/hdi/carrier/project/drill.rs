//! Conservative drill size compensation before placement. The diameter
//! allowance and the two independent axis offsets act on different radii.
use super::*;

pub(in crate::hdi) fn plan(profile: &Value, edge_loss: i32) -> V {
    let [tool, bore, land]: [i32; 3] = parse(&profile["through_um"])?;
    require(
        tool > bore && bore > 0 && tool < land && (0..=100).contains(&edge_loss),
        "through land range",
    )?;
    let axis = 50_i32;
    let ring = 50_i32;
    let tool_over = 75;
    let finished_over = 76;
    let bound = i64::from(tool)
        .checked_add(tool_over)
        .ok_or("E_PROJECT tool bound")?
        .max(i64::from(bore) + finished_over);
    let radial = f64::from(axis) * 2.0_f64.sqrt();
    let raw = bound + 2 * i64::from(ring + edge_loss) + (2.0 * radial).ceil() as i64;
    let target = i32::try_from(((raw + 9) / 10) * 10)
        .map_err(|_| "E_PROJECT land overflow")?
        .max(land);
    let margin =
        |pad: i32| (f64::from(pad) - bound as f64) / 2. - radial - f64::from(ring + edge_loss);
    Ok(
        json!({"from_um":[tool,bore,land],"through_um":[tool,bore,target],
        "tool_plus_um":tool_over,"finished_plus_um":finished_over,"position_axis_um":axis,"ring_um":ring,
        "edge_loss_um":edge_loss,"minimum_um":raw,"before_margin_um":margin(land),"margin_um":margin(target),
        "basis":"Independent artwork envelope, not a manufacturer guarantee"}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn select_minimal_decimal_land_and_keep_larger() {
        let spec = json!({"through_um":[390,350,650]});
        for loss in [0, 15, 25] {
            let v = plan(&spec, loss).unwrap();
            let margin = v["margin_um"].as_f64().unwrap();
            assert!((0.0..5.0).contains(&margin));
            assert!(v["before_margin_um"].as_f64().unwrap() < 0.);
        }
        let large = json!({"through_um":[340,300,900]});
        assert_eq!(plan(&large, 0).unwrap()["through_um"], large["through_um"]);
        assert!(plan(&spec, -1).is_err());
        assert!(plan(&json!({"through_um":[200,300,900]}), 0).is_err());
    }
}
