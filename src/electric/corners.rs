//! Deterministic endpoint experiments on an already expanded linear circuit.
//! Build the matrix topology once. Independent capacitor variations change
//! neither DC bias nor the DC rating checks in this restricted element set.
use super::*;
pub(crate) mod coverage;
mod observations;
use coverage::Coverage;
pub(crate) use observations::Observations;
use std::f64::consts::TAU;

pub(crate) struct Axis {
    pub id: String,
    pub nominal: f64,
    pub tolerance: f64,
    pub capacitor: bool,
    index: usize,
}

pub(crate) struct Corners {
    pub axes: Vec<Axis>,
    pub dc_solves: usize,
    pub rows: Vec<Vec<f64>>,
    pub coverage: Option<Coverage>,
}

fn axes(c: &Circuit, tolerances: &BTreeMap<String, f64>) -> Res<Vec<Axis>> {
    let mut axes = Vec::new();
    for (index, p) in c.parts.iter().enumerate() {
        if !matches!(
            p.kind,
            Kind::V | Kind::Load | Kind::Ldo | Kind::Amp | Kind::R | Kind::C
        ) {
            return Err(format!("E_MODEL unsupported linear branch {}", p.id));
        }
        if let Some(&tol) = tolerances.get(&p.id) {
            if !matches!(p.kind, Kind::R | Kind::C)
                || !(tol > 0. && tol < 1.)
                || p.v * (1. - tol) <= 0.
                || !(p.v * (1. + tol)).is_finite()
            {
                return Err(format!("E_MODEL invalid passive tolerance {}", p.id));
            }
            axes.push(Axis {
                id: p.id.clone(),
                nominal: p.v,
                tolerance: tol,
                capacitor: p.kind == Kind::C,
                index,
            });
        }
    }
    if axes.len() != tolerances.len() || axes.is_empty() || axes.len() > 12 {
        return Err(format!(
            "E_MODEL {} tolerance axes, require 1..12 distinct passives (up to 4096 vertices)",
            tolerances.len()
        ));
    }
    // Within each resistor assignment, visit every capacitance before
    // changing the DC matrix. Axis order and tie resolution are deterministic.
    axes.sort_by(|a, b| (!a.capacitor, &a.id).cmp(&(!b.capacitor, &b.id)));
    Ok(axes)
}

pub(crate) fn witness(axes: &[Axis], mask: usize) -> String {
    let values = |upper: bool| {
        axes.iter()
            .enumerate()
            .filter(|(i, _)| (mask & (1 << i) != 0) == upper)
            .map(|(_, a)| a.id.as_str())
            .collect::<Vec<_>>()
            .join(",")
    };
    format!("corner={mask} low={} high={}", values(false), values(true))
}

pub(crate) fn sweep(
    root: &Value,
    tolerances: &BTreeMap<String, f64>,
    source: &str,
    plan: &Observations,
    continuous: bool,
    rating_error: impl Fn(&Value) -> String,
) -> Res<Corners> {
    let mut c = Circuit::build(root)?;
    let ports = plan.bind(&c, source)?;
    let axes = axes(&c, tolerances)?;
    let mut coverage = continuous
        .then(|| Coverage::new(&c, &axes, plan.count))
        .transpose()?;
    let stride = 1usize << axes.iter().take_while(|a| a.capacitor).count();
    let mut solver = Solver::default();
    let mut rows = Vec::with_capacity(1 << axes.len());
    let mut bias = None;
    let mut dc_solves = 0;
    let q = json!({"select":[]});
    for mask in 0usize..(1 << axes.len()) {
        for (i, axis) in axes.iter().enumerate() {
            let delta = if mask & (1 << i) == 0 {
                -axis.tolerance
            } else {
                axis.tolerance
            };
            c.parts[axis.index].v = axis.nominal * (1. + delta);
        }
        let mut sample = || -> Res<Vec<f64>> {
            if mask.is_multiple_of(stride) {
                crate::job::spend("simulations")?;
                let state = solver.run(&c, Mode::Dc, None, 100)?;
                let mut checks = Vec::new();
                dc(&c, &state, &q, &mut checks)?;
                for rating in &checks {
                    if rating["status"] != "pass" {
                        return Err(rating_error(rating));
                    }
                }
                if let Some(report) = &mut coverage {
                    report.dc(&c, &solver, &state)?;
                }
                dc_solves += 1;
                bias = Some(state);
            }
            let state = bias.as_ref().ok_or("E_MODEL missing corner bias")?;
            let mut row = Vec::with_capacity(ports.nodes.len() + plan.count);
            row.extend(ports.nodes.iter().map(|&output| at(&state.x, output).0));
            row.extend(
                ports
                    .ac(&c, state, &mut solver, coverage.as_mut())?
                    .into_iter()
                    .map(|(gain, _)| gain),
            );
            Ok(row)
        };
        rows.push(sample().map_err(|e| format!("{e} {}", witness(&axes, mask)))?);
    }
    Ok(Corners {
        axes,
        dc_solves,
        rows,
        coverage,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn amplifier_in_a_private_feed_can_source_or_sink() {
        let mut root = json!({"ground":"0","parts":[
            ["VIN","V","vin","0",5.],
            ["IN","V","in","0",1.,{"ac":1.}],
            ["PULL","V","up","0",2.],
            ["FEED","R","vin","pre",33.],
            {"id":"U","type":"ldo","p":"out","n":"0","cp":"pre","value":3.3,"dropout":0.25,"rated_a":0.5,"iq":0.000025,"amp_loads":["A"],"input_range_mv":[4000,5500]},
            ["I","load","out","0",0.01],
            {"id":"A","type":"amp","p":"signal","n":"0","cp":"in","cn":"0","value":1.0},
            ["R1","R","up","signal",1000.],
            ["R2","R","signal","0",1000.]
        ]});
        let axes = BTreeMap::from([("R2".into(), 0.1)]);
        let mut plan = Observations::default();
        plan.add("signal", std::iter::empty());
        let error = sweep(&root, &axes, "in", &plan, true, |c| c.to_string())
            .err()
            .unwrap();
        assert!(
            error.contains("sourcing changes") && error.contains("corner=1"),
            "{error}"
        );
        let endpoints = sweep(&root, &axes, "in", &plan, false, |c| c.to_string()).unwrap();
        assert_eq!(endpoints.dc_solves, 2);
        for (r, extra) in [(500., 0.001), (2000., 0.)] {
            root["parts"][8][4] = json!(r);
            let row = run(
                &root,
                &json!({"op":"dc","select":["v:pre","i:FEED","amp_draw_a:U","loss_w:U"]}),
            )
            .unwrap();
            let m = &row["metrics"];
            let a = 0.010025 + extra;
            let vin = 5. - 33. * a;
            for (k, expected) in [
                ("i:FEED", a),
                ("v:pre", vin),
                ("amp_draw_a:U", extra),
                ("loss_w:U", vin * a - 3.3 * (0.01 + extra)),
            ] {
                assert!((m[k].as_f64().unwrap() - expected).abs() < 1e-11, "{row}");
            }
        }
    }
    #[test]
    fn reuse_matches_independent_full_analyses() {
        let root = json!({"ground":"0","parts":[
            ["V","V","in","0",1.25,{"ac":2.}],
            ["R1","R","in","p",1000.],
            ["C2","C","out","0",3e-8],
            ["C1","C","p","0",1e-8],
            ["R2","R","p","out",1800.],
            ["R3","R","out","0",10000.]
        ]});
        let axes = BTreeMap::from([
            ("C1".into(), 0.05),
            ("R1".into(), 0.01),
            ("C2".into(), 0.10),
            ("R3".into(), 0.02),
        ]);
        let frequencies = [100., 1000., 20000.];
        let mut plan = Observations::default();
        plan.add("out", frequencies.into_iter());
        let trial = sweep(&root, &axes, "in", &plan, true, |_| panic!("rating")).unwrap();
        assert_eq!(trial.dc_solves, 4);
        assert_eq!(trial.rows.len(), 16);
        assert_eq!(witness(&trial.axes, 9), "corner=9 low=C2,R1 high=C1,R3");
        for (mask, row) in trial.rows.iter().enumerate() {
            let mut deck = root.clone();
            for (bit, i, v, t) in [
                (2, 1usize, 1000., 0.01),
                (1, 2, 3e-8, 0.1),
                (0, 3, 1e-8, 0.05),
                (3, 5, 10000., 0.02),
            ] {
                deck["parts"][i][4] = json!(
                    v * if mask & (1 << bit) != 0 {
                        1. + t
                    } else {
                        1. - t
                    }
                );
            }
            let dc = run(&deck, &json!({"op":"dc","select":["v:out"]})).unwrap();
            assert_eq!(row[0], dc["metrics"]["v:out"].as_f64().unwrap());
            for (j, f) in frequencies.iter().enumerate() {
                let ac = run(
                    &deck,
                    &json!({"op":"ac","in":"in","out":"out","start":f,"stop":f,"points":1}),
                )
                .unwrap();
                assert_eq!(row[1 + j], ac["metrics"]["peak_db"].as_f64().unwrap());
            }
        }
    }

    #[test]
    fn rejects_unknown_axes_and_unbounded_products() {
        let mut root = json!({"ground":"0","parts":[["V","V","a","0",1.,{"ac":1}]]});
        let mut tol = BTreeMap::new();
        for i in 0..13 {
            let id = format!("R{i}");
            root["parts"]
                .as_array_mut()
                .unwrap()
                .push(json!([id, "R", "a", "0", 1000.]));
            tol.insert(id, 0.01);
        }
        let c = Circuit::build(&root).unwrap();
        assert!(axes(&c, &tol).is_err());
        tol.remove("R12");
        assert!(axes(&c, &tol).is_ok());
        for (id, f) in [
            ("V", 0.1),
            ("missing", 0.1),
            ("R2", 0.),
            ("R1", 1.),
            ("R3", f64::NAN),
        ] {
            assert!(axes(&c, &BTreeMap::from([(id.into(), f)])).is_err());
        }
    }
}
