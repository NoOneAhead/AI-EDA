//! Search after impedance repair. Each trial starts again at the schematic.
//! Regenerate the copper and check the edited clearances under the same load.
use super::*;
use crate::hdi::usb::cooling::Cooling;

const CHOICES: [Cooling; 3] = [
    Cooling {
        outer_copper_um: 35,
        inner_copper_um: 35,
        vip_grid: 3,
        antipad_reserve: true,
    },
    Cooling {
        outer_copper_um: 35,
        inner_copper_um: 70,
        vip_grid: 3,
        antipad_reserve: true,
    },
    Cooling {
        outer_copper_um: 18,
        inner_copper_um: 70,
        vip_grid: 3,
        antipad_reserve: true,
    },
];
pub(super) const EXTRA: u64 = CHOICES.len() as u64;

fn proposal(
    b: &Board,
    p: &ports::Ports,
    opt: &Options,
    v: &Value,
    c: Cooling,
    row: &mut Value,
) -> V {
    let prior = &v["source"];
    let axes = Options {
        width_um: Some(vec![parse(&prior["line_um"])?]),
        pitch_um: Some(vec![parse(&prior["pitch_um"])?]),
        outer_um: opt.outer_um.clone(),
        ..Default::default()
    };
    let (plans, calls) = planning::with_foil(b, p, &prior["link"], &axes, c.outer_copper_um)?;
    let plan = plans.first().ok_or("E_USB no feasible thermal stack")?;
    let mut q = plan.request(prior, parse(&prior["launch"]["fold_reserve_um"])?);
    q["launch"]["thermal"] = json!(c);
    row["field_calls"] = json!(calls);
    row["estimate_ohm"] = json!(plan.estimate);
    row["outer_um"] = json!(plan.outer);
    row["source"] = q.clone();
    let t = Instant::now();
    let result = usb::generate(&q, None, opt.review_outer);
    row["route_us"] = json!(t.elapsed().as_micros());
    let mut d = result?;
    row["trials"] = d["trials"].clone();
    row["key"] = d["result"]["key"].clone();
    row["failures"] = d["failures"].clone();
    row["open"] = d["result"]["open"].clone();
    row["revision"] = d["result"]["revision"].clone();
    let mut next = explore(&mut d, p, &v["design"], row, opt)?;
    next["source"] = q;
    next["design"] = d;
    row["access_key"] = next["access"]["key"].clone();
    row["screen"] = "power".into();
    // A screening solve is allowed to discard a candidate but never to
    // qualify one. The original assessment and an additional fine grid
    // are both mandatory for acceptance.
    let coarse = assess(p, &next["access"], &next, 500, 1, true)?;
    row["prescreen"] = coarse;
    require(
        row["prescreen"][0]["screened"] == true,
        "coarse stress screen failed",
    )?;
    row["screen"] = "full".into();
    let power = heat(p, &next["access"], &next)?;
    row["operating_points"] = power.clone();
    require(
        power
            .as_array()
            .is_some_and(|a| a.len() == 2 && a.iter().all(|x| x["screened"] == true)),
        "full operating points failed",
    )?;
    // Halve the thermal cell size while retaining the original 125 um
    // plane discretization. The difference is not an absolute error bound.
    let fine = assess(p, &next["access"], &next, 250, 2, true)?;
    row["fine_stress"] = fine[0].clone();
    require(fine[0]["screened"] == true, "fine stress failed")?;
    let a: f64 = parse(&power[1]["audit"]["max_rise_k"])?;
    let z: f64 = parse(&fine[0]["audit"]["max_rise_k"])?;
    row["grid_change_k"] = json!((a - z).abs());
    row["worst_rise_k"] = json!(a.max(z));
    require((a - z).abs() <= 3., "thermal grids differ by more than 3 K")?;
    row["screen"] = "conditional".into();
    next["power"] = power;
    next["fine_stress"] = fine[0].clone();
    Ok(next)
}

pub(super) fn recover(
    b: &Board,
    p: &ports::Ports,
    opt: &Options,
    v: &mut Value,
    out: &mut Value,
) -> Res<()> {
    if out["ok"] == true {
        out["thermal"] = json!({"status":"not_needed","trials":0});
        return Ok(());
    }
    let prior = json!({"source":v["source"],"status":out["status"],"key":v["access"]["key"],"rise_k":out["rise_k"],
        "selected":out["selected"],"power":v["power"],"reason":out["reason"]});
    let mut history = vec![];
    let mut status = "no_cooler_candidate";
    for cooling in CHOICES {
        let mut row = json!({"profile":cooling,"screen":"geometry","ok":false});
        let t = Instant::now();
        let result = proposal(b, p, opt, v, cooling, &mut row);
        row["elapsed_us"] = json!(t.elapsed().as_micros());
        match result {
            Ok(candidate) => {
                *v = candidate;
                status = "conditional";
                row["ok"] = json!(true);
                out["ok"] = json!(true);
                out["status"] = json!("conditional_screen");
                out["rise_k"] = row["worst_rise_k"].clone();
                for k in ["outer_um", "trace_reserve_um", "min_margin_ohm"] {
                    out["selected"][k] = row[k].clone();
                }
                out["selected"]["thermal"] = json!(cooling);
                if let Some(o) = out.as_object_mut() {
                    o.remove("reason");
                }
            }
            Err(reason) => row["reason"] = json!(reason),
        }
        history.push(row);
        if out["ok"] == true {
            break;
        }
    }
    let count = history.len();
    out["thermal"] = json!({"status":status,"trials":count,"prior":prior,"history":history,
      "basis":"Original VBUS and full current, all input power dissipated in copper and bridge. Thermal grids 500 and 250 um, plane pitch 125 um on both. Equal face convection. Grid agreement <=3 K is an offline consistency check, not an absolute error limit or a junction temperature.",
      "unknown":["Fabricator approval at the specified copper/etch, dielectric and 800 um stack","Filled, capped and planar VIP under the original paste windows","Local field near transitions and registration","Maximum device current, connector losses and board-specific boundary conditions"]});
    Ok(())
}

#[test]
fn budget_includes_layout_retries() {
    for (budget, launch) in [
        (62501, json!({})),
        (30000, json!({"thermal":{"vip_grid":2}})),
    ] {
        let d = json!({"op":"usb_uart","stage":"route","launch":launch,
            "link":{"corners":[{}],"full_trunk":true},"budget":budget});
        let v =
            super::run(&json!({"op":"usb_repair","design":d,"options":{"thermal_repair":true}}))
                .unwrap_err();
        assert!(v.contains("thermal search needs"));
    }
}
