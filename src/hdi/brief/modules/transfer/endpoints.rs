//! Measured extremes at independent, initial R/C tolerance endpoints.
//! Optional interval screening also checks interior power and projects AC bounds.
use super::*;
use electric::corners::{Corners, sweep, witness};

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

fn interval(m: &Value, t: &Transfer, trial: &Corners) -> V {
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
    let mut bands = vec![];
    for (j, band) in t.ac.iter().enumerate() {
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
                &t.output,
                band.hz,
                limits,
                search_min,
            )? {
                return Err(format!(
                    "E_MODULE_LIMIT net={} gain_v_per_v@{}Hz={y} outside [{},{}] {point}",
                    t.output, band.hz, limits[0], limits[1]
                ));
            }
            return Err(format!(
                "E_MODULE_UNRESOLVED net={} no continuous gain enclosure at {}Hz, all {} endpoints within limits",
                t.output,
                band.hz,
                trial.rows.len()
            ));
        };
        let vector =
            |p: electric::matrix::Z| -> Res<[f64; 2]> { Ok([display(p.0)?, display(p.1)?]) };
        bands.push(json!({"hz":band.hz,"gain_db":[display(db[0]-1e-8)?,display(db[1]+1e-8)?],
            "numerator_axis":vector(bound.numerator)?,"denominator_axis":vector(bound.denominator)?}));
    }
    Ok(json!({"dc_fixed_sign":true,"power":dissipation,"ac":bands,
        "guard_db":1e-8,"scope":"Continuous initial R/C ranges. Linear DC and per-frequency AC enclosures by determinant projection with floating-point screening. No frequency or temperature interpolation, certified roundoff, load spread or active-device variation."}))
}

pub(super) fn measure(
    m: &Value,
    t: &Transfer,
    tolerances: &std::collections::BTreeMap<String, f64>,
) -> V {
    let frequencies = t.ac.iter().map(|b| b.hz).collect::<Vec<_>>();
    let trial = sweep(
        m,
        tolerances,
        "@source",
        &t.output,
        &frequencies,
        t.tolerance == Tolerance::Interval,
        |e| rating_error(m, e),
    )
    .map_err(|e| match e.split_whitespace().next() {
        Some("E_MODULE_LIMIT" | "E_TIMEOUT" | "E_BUDGET" | "E_MODULE_UNRESOLVED") => e,
        _ => format!("E_MODULE_MODEL tolerance {e}"),
    })?;
    let (dc, masks) = span(&trial, 0, &t.output, "dc_v", t.dc_v)?;
    let mut gains = Vec::new();
    let mut extremes = Vec::new();
    for (j, band) in t.ac.iter().enumerate() {
        let metric = format!("gain_db@{}Hz", band.hz);
        let (range, ids) = span(&trial, j + 1, &t.output, &metric, band.gain_db)?;
        gains.push(range);
        extremes.push(ids);
    }
    let mut axes = Vec::new();
    for a in &trial.axes {
        axes.push(json!({"id":a.id,"unit":if a.capacitor {"F"} else {"Ohm"},
                         "nominal":display(a.nominal)?,"tolerance":display(a.tolerance)?}));
    }
    let mut result = json!({
        "axes":axes,"vertices":trial.rows.len(), "dc_v":dc, "gain_db":gains,
        "dc_solves":trial.dc_solves, "ac_solves":trial.rows.len()*frequencies.len(),
        "masks":{"dc_v":masks,"gain_db":extremes},
        "scope":"Independent initial R/C endpoint combinations at 25 C. Bit i selects the high value of axis i. Gain rows follow the requested frequencies. Interior extrema are not covered."
    });
    if t.tolerance == Tolerance::Interval {
        result["interval"] = interval(m, t, &trial)?;
        result["scope"] = json!(
            "Initial R/C endpoints at 25 C and additional continuous bounds. Bit i selects the high endpoint of axis i. Gain rows follow the requested frequencies."
        );
    }
    Ok(result)
}

pub(super) fn summary(c: &Value) -> Value {
    let mut data = json!({"vertices":c["vertices"],"dc_v":c["dc_v"],"gain_db":c["gain_db"]});
    if let Some(interval) = c.get("interval") {
        data["interval_gain_db"] = json!(
            interval["ac"]
                .as_array()
                .unwrap()
                .iter()
                .map(|x| &x["gain_db"])
                .collect::<Vec<_>>()
        );
        data["dc_interval"] = json!(true);
    }
    data
}
