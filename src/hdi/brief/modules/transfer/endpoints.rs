//! Measured extremes at independent, initial R/C tolerance endpoints.
//! Optional interval screening also checks interior power and projects AC bounds.
use super::*;
use electric::corners::{Corners, Observations, sweep, witness};

fn span(
    trial: &Corners,
    column: usize,
    net: &str,
    metric: &str,
    bounds: [f64; 2],
) -> Res<([f64; 2], [usize; 2])> {
    let mut masks = [0, 0];
    let value = |i: usize| trial.rows[i][column];
    for i in 0..trial.rows.len() {
        valid(value(i).is_finite(), "nonfinite endpoint measurement")?;
        if value(i) < value(masks[0]) {
            masks[0] = i;
        }
        if value(i) > value(masks[1]) {
            masks[1] = i;
        }
    }
    let mut limits = [0.; 2];
    for (i, mask) in masks.into_iter().enumerate() {
        let x = value(mask);
        check(net, metric, x, bounds).map_err(|err| {
            let mut hint = String::new();
            let mut largest = 0.;
            for (j, a) in trial.axes.iter().enumerate() {
                let alternative = value(mask ^ (1 << j));
                let shift = (alternative - x).abs();
                if shift > largest {
                    largest = shift;
                    hint = format!(" flip={} alternate={alternative}", a.id);
                }
            }
            format!("{err} {}{hint}", witness(&trial.axes, mask))
        })?;
        limits[i] = display(x)?;
    }
    Ok((limits, masks))
}

fn interval(m: &Value, t: &Transfer, trial: &Corners, plan: &Observations, grouped: bool) -> V {
    let support = trial
        .coverage
        .as_ref()
        .ok_or("E_MODULE_UNRESOLVED missing interval data")?;
    let mut dissipation = json!({});
    for peak in support.peaks(&trial.axes)? {
        let watts = peak.voltage * peak.current;
        let id = &peak.axis.id;
        if !watts.is_finite() || (watts - peak.limit).abs() <= 1e-10 * peak.limit.abs() {
            return Err(format!(
                "E_MODULE_UNRESOLVED terminal={id} power margin below numerical screening resolution"
            ));
        }
        if watts > peak.limit {
            let point = trial
                .axes
                .iter()
                .enumerate()
                .filter(|(_, a)| !a.capacitor)
                .map(|(i, a)| {
                    let v = if id == &a.id {
                        peak.ohm
                    } else {
                        a.nominal
                            * (1.
                                + if peak.mask & (1 << i) == 0 {
                                    -a.tolerance
                                } else {
                                    a.tolerance
                                })
                    };
                    format!("{}:{v}", a.id)
                })
                .collect::<Vec<_>>()
                .join(",");
            return Err(format!(
                "E_MODULE_LIMIT terminal={id} power_w:{id}={watts} outside [0,{}] interior={point}{}",
                peak.limit,
                dissipation::basis(m, id)
            ));
        }
        dissipation[id] = json!({"peak_w":display(watts)?,"ohm":display(peak.ohm)?,
            "other_endpoints":peak.mask,"limit_w":display(peak.limit)?});
    }
    let mut ac = json!({});
    for ((net, target), columns) in t.outputs.iter().zip(&plan.ranges) {
        let mut bands = Vec::with_capacity(target.ac.len());
        for (j, band) in columns.clone().zip(&target.ac) {
            let Some((bound, db)) = support
                .bound(j)
                .and_then(|result| {
                    let db = [20. * result.lower.log10(), 20. * result.upper.log10()];
                    (db[0].is_finite() && db[1].is_finite()).then_some((result, db))
                })
                .filter(|(_, db)| db[0] > band.gain_db[0] + 1e-8 && db[1] < band.gain_db[1] - 1e-8)
            else {
                let limits = band.gain_db.map(|db| 10_f64.powf(db / 20.));
                valid(
                    limits[0] > 0. && limits[1].is_finite(),
                    "numerically invalid dB window",
                )?;
                let unknown = support.bound(j);
                let search_min = unknown.as_ref().is_none_or(|b| b.lower <= limits[0]);
                if let Some((y, point)) = electric::corners::coverage::counterexample(
                    electric::ir::Circuit::build(m)?,
                    &trial.axes,
                    net,
                    band.hz,
                    limits,
                    search_min,
                )? {
                    return Err(format!(
                        "E_MODULE_LIMIT net={} gain_v_per_v@{}Hz={y} outside [{},{}] {point}",
                        net, band.hz, limits[0], limits[1]
                    ));
                }
                return Err(format!(
                    "E_MODULE_UNRESOLVED net={} no continuous gain enclosure at {}Hz, all {} endpoints within limits",
                    net,
                    band.hz,
                    trial.rows.len()
                ));
            };
            let vector =
                |p: electric::matrix::Z| -> Res<[f64; 2]> { Ok([display(p.0)?, display(p.1)?]) };
            bands.push(json!({"hz":band.hz,"gain_db":[display(db[0]-1e-8)?,display(db[1]+1e-8)?],
            "numerator_axis":vector(bound.numerator)?,"denominator_axis":vector(bound.denominator)?}));
        }
        if grouped {
            ac[net] = json!(bands);
        } else {
            ac = json!(bands);
        }
    }
    Ok(json!({"dc_fixed_sign":true,"power":dissipation,"ac":ac,
        "guard_db":1e-8,"scope":"Continuous initial R/C ranges. Linear DC and per-frequency AC enclosures by determinant projection with floating-point screening. No frequency or temperature interpolation, certified roundoff, load spread or active-device variation."}))
}

pub(super) fn measure(
    m: &Value,
    t: &Transfer,
    tolerances: &BTreeMap<String, f64>,
    plan: &Observations,
    grouped: bool,
) -> V {
    let trial = sweep(
        m,
        tolerances,
        "@source",
        plan,
        t.tolerance == Tolerance::Interval,
        |e| rating_error(m, e),
    )
    .map_err(|e| match e.split_whitespace().next() {
        Some("E_MODULE_LIMIT" | "E_TIMEOUT" | "E_BUDGET" | "E_MODULE_UNRESOLVED") => e,
        _ => format!("E_MODULE_MODEL tolerance {e}"),
    })?;
    let mut axes = Vec::new();
    for a in &trial.axes {
        axes.push(json!({"id":a.id,"unit":if a.capacitor {"F"} else {"Ohm"},
                         "nominal":display(a.nominal)?,"tolerance":display(a.tolerance)?}));
    }
    let mut result = json!({
        "axes":axes,"vertices":trial.rows.len(),
        "dc_solves":trial.dc_solves, "ac_solves":trial.rows.len()*plan.frequencies(),
        "scope":"Independent initial R/C endpoint combinations at 25 C. Bit i selects the high value of axis i. Gain rows follow the requested frequencies. Interior extrema are not covered."
    });
    for (i, ((net, target), columns)) in t.outputs.iter().zip(&plan.ranges).enumerate() {
        let (dc, masks) = span(&trial, i, net, "dc_v", target.dc_v)?;
        let mut gains = Vec::new();
        let mut extremes = Vec::new();
        for (j, band) in columns.clone().zip(&target.ac) {
            let metric = format!("gain_db@{}Hz", band.hz);
            let (range, ids) = span(&trial, plan.ports.len() + j, net, &metric, band.gain_db)?;
            gains.push(range);
            extremes.push(ids);
        }
        let dst = if grouped {
            &mut result["outputs"][net]
        } else {
            &mut result
        };
        dst["dc_v"] = json!(dc);
        dst["gain_db"] = json!(gains);
        dst["masks"] = json!({"dc_v":masks,"gain_db":extremes});
    }
    if t.tolerance == Tolerance::Interval {
        result["interval"] = interval(m, t, &trial, plan, grouped)?;
        result["scope"] = json!(
            "Initial R/C endpoints at 25 C and additional continuous bounds. Bit i selects the high endpoint of axis i. Gain rows follow the requested frequencies."
        );
    }
    Ok(result)
}

pub(super) fn summary(c: &Value) -> Value {
    let mut data = json!({"vertices":c["vertices"]});
    fn ranges(dst: &mut Value, row: &Value, ac: &Value) {
        dst["dc_v"] = row["dc_v"].clone();
        dst["gain_db"] = row["gain_db"].clone();
        if let Some(bands) = ac.as_array() {
            dst["interval_gain_db"] =
                json!(bands.iter().map(|x| &x["gain_db"]).collect::<Vec<_>>());
        }
    }
    let ac = &c["interval"]["ac"];
    if let Some(outputs) = c["outputs"].as_object() {
        for (net, row) in outputs {
            ranges(&mut data["outputs"][net], row, &ac[net]);
        }
    } else {
        ranges(&mut data, c, ac);
    }
    if c.get("interval").is_some() {
        data["dc_interval"] = json!(true);
    }
    data
}
