//! Optional full-controller placement and routing search. The original
//! controller verdict remains authoritative. No coupon or user-supplied board.
use super::*;
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Plan {
    placement_policy: String,
    aligned_termination: bool,
    termination_exit: Option<String>,
    #[serde(default)]
    bypass_retreat_um: u32,
    attempts: usize,
    bus_access: String,
    #[serde(default)]
    bus_recover: bool,
    link: Value,
}
pub(super) fn configure(v: &mut Value, options: &Value) -> Res<()> {
    let p: Plan = parse(options)?;
    require(
        matches!(
            p.placement_policy.as_str(),
            "balanced" | "distributed" | "fanout" | "escape"
        ) && (1..=16).contains(&p.attempts)
            && matches!(p.bus_access.as_str(), "cluster" | "cluster_match")
            && p.termination_exit.as_deref().is_none_or(|k| {
                p.aligned_termination && matches!(k, "near" | "far" | "gap_in" | "gap_out")
            })
            && (p.bypass_retreat_um == 0
                || (p.placement_policy != "escape"
                    && p.bypass_retreat_um <= 2400
                    && p.bypass_retreat_um.is_multiple_of(400)))
            && p.link["full_trunk"] == true,
        "DDR placement and access policy",
    )?;
    require(
        parse::<f64>(&p.link["min_ohm"])? < parse::<f64>(&p.link["max_ohm"])?,
        "reversed DDR impedance range",
    )?;
    let tol = parse::<f64>(&v["impedance_tolerance"])?;
    let target = parse::<f64>(&v["ck_ohm"])?;
    require(
        parse::<f64>(&p.link["min_ohm"])? >= target * (1. - tol) - 1e-9
            && parse::<f64>(&p.link["max_ohm"])? <= target * (1. + tol) + 1e-9,
        "DDR impedance relaxation",
    )?;
    for k in [
        "placement_policy",
        "aligned_termination",
        "termination_exit",
        "bypass_retreat_um",
    ] {
        if let Some(x) = options.get(k) {
            v[k] = x.clone();
        }
    }
    Ok(())
}
pub(super) fn explore(
    spec: &Value,
    options: &Value,
    d: &mut Value,
    summary: &mut Value,
    detail: bool,
) -> Res<()> {
    let p: Plan = parse(options)?;
    let request = json!({"op":"ddr_explore","design":spec,"attempts":p.attempts,"board_limit":1500000,
        "link":p.link,"bus_access":p.bus_access,"bus_recover":p.bus_recover,"detail":detail});
    let mut x = ddr::explore::run(&request)?;
    let best = &x["best"]["summary"];
    summary["branch"] = json!({"candidate":best["candidate"],"connected":best["connected"],"nets":best["nets"],
        "issues":best["issues"],"status":x["status"],"expanded":x["expanded"],"attempts":x["tried"],
        "key":best["key"],"adopted":false,"qualified":false});
    if detail {
        x["request"] = request;
        d["optimization"] = x;
    }
    Ok(())
}
