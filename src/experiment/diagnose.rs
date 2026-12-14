//! Single-fault dictionary for a buffered inverting low-pass channel. Costs are not probabilities.
use super::*;
use std::f64::consts::TAU;
const FAULTS: [(&str, &str, &str, &str); 18] = [
    (
        "healthy",
        "control",
        "DUT",
        "repeat at independent conditions",
    ),
    (
        "wrong_r",
        "assembly",
        "R3/IN",
        "verify input resistance and BOM",
    ),
    (
        "wrong_c",
        "assembly",
        "C6/OUT",
        "verify feedback capacitance",
    ),
    ("missing", "assembly", "C6/OUT", "inspect open footprint"),
    (
        "wrong_part",
        "assembly",
        "R4/OUT",
        "verify feedback part marking",
    ),
    (
        "open",
        "assembly",
        "R3/IN",
        "check continuity to summing node",
    ),
    (
        "short",
        "assembly",
        "OUT/GND",
        "isolate output and review DRC",
    ),
    (
        "contact",
        "fixture",
        "IN",
        "repeat with independent contact",
    ),
    ("supply", "stimulus", "VIN", "verify source and ground"),
    (
        "reference",
        "manufacturing",
        "V1/VREF",
        "cross-check independent reference",
    ),
    ("offset", "model", "U2/OUT", "measure input-referred offset"),
    ("load", "stimulus", "J2/OUT", "verify termination"),
    (
        "parasitic",
        "design",
        "C6/OUT",
        "review feedback routing and probe load",
    ),
    ("attenuation", "measurement", "OUT", "check probe factor"),
    ("swap", "measurement", "IN/OUT", "confirm channel identity"),
    (
        "undersample",
        "measurement",
        "scope",
        "check rate and anti-alias filter",
    ),
    ("units", "measurement", "OUT", "verify SI scaling"),
    (
        "revision",
        "identity",
        "DUT",
        "rebind serial and CAM revision",
    ),
];
const AXES: [(&str, &str, &str, f64, f64); 19] = [
    ("bias", "OUT", "dmm", 0.002, 1.),
    ("gain", "OUT", "scope", 0.01, 2.),
    ("fc", "OUT", "scope", 1., 4.),
    ("vref", "VREF", "dmm", 0.002, 1.),
    ("vin", "VIN", "dmm", 0.01, 1.),
    ("vcc", "VCC", "dmm", 0.005, 1.),
    ("input", "IN", "dmm", 0.002, 1.),
    ("ref", "REF", "dmm", 0.002, 1.),
    ("slope", "OUT", "scope", 0.01, 3.),
    ("r_in", "IN", "lcr", 50., 6.),
    ("r_feedback", "OUT", "lcr", 100., 6.),
    ("c_feedback", "OUT", "lcr", 1e-10, 6.),
    ("continuity", "IN", "dmm", 0.02, 2.),
    ("load", "OUT", "dmm", 100., 3.),
    ("probe", "OUT", "scope", 0.02, 1.),
    ("rate", "OUT", "scope", 100., 1.),
    ("unit", "OUT", "metadata", 0.01, 0.5),
    ("identity", "DUT", "metadata", 0.01, 0.5),
    ("channel", "IN", "metadata", 0.01, 0.5),
];
type Signature = [f64; 19];
struct Circuit {
    ri: f64,
    rf: f64,
    c: f64,
    rs: f64,
    vin: f64,
    vcc: f64,
    reference: f64,
    input: f64,
    load: f64,
}
impl Circuit {
    fn from(v: &Value) -> Res<Self> {
        let get = |k: &str| positive(&v[k]);
        Ok(Self {
            ri: get("ri")?,
            rf: get("rf")?,
            c: get("c")?,
            rs: get("rs")?,
            vin: get("vin")?,
            vcc: get("vcc")?,
            reference: get("reference")?,
            input: get("input")?,
            load: get("load")?,
        })
    }
    fn predict(&self, id: &str, a: f64) -> Signature {
        let mut ri = self.ri;
        let mut rf = self.rf;
        let mut c = self.c;
        let mut extra = 0.;
        let mut contact = 0.;
        let mut vin = self.vin;
        let mut vref = self.reference;
        let mut load = self.load;
        let mut offset = 0.;
        match id {
            "wrong_r" => ri *= 1. + a,
            "wrong_c" => c *= 1. + a,
            "wrong_part" => rf *= 1. + a,
            "missing" => c = 0.,
            "open" => ri = 1e9,
            "contact" => contact = ri * a,
            "supply" => vin *= 1. - 0.4 * a,
            "reference" => vref *= 1. + 0.1 * a,
            "offset" => offset = 0.03 * a,
            "load" => load /= 1. + 10. * a,
            "parasitic" => extra = c * a,
            _ => (),
        }
        let reference = vref / 2.;
        let k = rf / (ri + self.rs + contact);
        let out = (reference + offset) * (1. + k) - self.input * k;
        // Nominal output impedance is absorbed by the design point, load is an independent observable.
        let gain = -k;
        let fc = 1. / (TAU * rf * (c + extra).max(1e-12));
        let mut v = [
            out, gain, fc, vref, vin, self.vcc, self.input, reference, gain, ri, rf, c, 1., load,
            1., 100000., 1., 1., 1.,
        ];
        match id {
            "short" => {
                v[0] = 0.;
                v[1] = 0.;
                v[8] = 0.;
                v[13] = 0.
            }
            "open" => v[12] = 0.,
            "contact" => v[12] = 1. / (1. + a),
            "attenuation" => {
                v[0] *= 0.1;
                v[1] *= 0.1;
                v[14] = 0.1
            }
            "swap" => {
                v.swap(0, 6);
                v[1] = 1. / gain;
                v[18] = 0.
            }
            "undersample" => v[15] = 200.,
            "units" => {
                v[0] *= 1000.;
                v[1] *= 1000.;
                v[16] = 1000.
            }
            "revision" => v[17] = 0.,
            _ => (),
        }
        v
    }
}
fn setup(q: &Value) -> Res<(Value, Value)> {
    if q.get("dut").is_none() {
        return Ok((
            object(&q["circuit"])?,
            json!({"declared":hash(&q["circuit"])}),
        ));
    }
    let d = project::bind(q)?;
    let value = |k: &str, u: &str| project::value(&d.ir, k, u);
    for (name, net, other) in [
        ("R3", "IN", "S0_n"),
        ("R4", "OUT", "S0_n"),
        ("C6", "OUT", "S0_n"),
        ("R1", "VREF", "MID"),
        ("R2", "MID", "GND"),
        ("U2/B", "OUT", "GND"),
    ] {
        let p = project::part(&d.ir, name)?;
        check(
            p["p"] == net && p["n"] == other,
            "unsupported feedback topology",
        )?
    }
    check(
        value("R1", "Ohm")? == value("R2", "Ohm")?,
        "unsupported divider",
    )?;
    Ok((
        json!({"ri":value("R3","Ohm")?,"rf":value("R4","Ohm")?,"c":value("C6","F")?,"rs":value("SourceR","Ohm")?,"vin":value("supply/VIN","V")?,"vcc":value("U1","V")?,"reference":value("V1","V")?,"input":value("Stimulus","V")?,"load":value("Load","Ohm")?}),
        d.origin(),
    ))
}
pub(super) fn run(q: &Value) -> Res<Value> {
    check(
        q.get("sigma").is_none_or(Value::is_object)
            && q.get("observations").is_none_or(Value::is_object),
        "measurement maps required",
    )?;
    if q["channels"].is_array() {
        return multi(q);
    }
    if let Some(capture) = q.get("capture") {
        let (id, r) = wave::open(local(capture)?)?;
        let d = project::bind(q)?;
        check(
            d.id == r["provenance"]["dut"] && q["observations"].is_null(),
            "DUT mismatch or mixed evidence",
        )?;
        let mut query = q.clone();
        query.as_object_mut().unwrap().remove("capture");
        let mut blocked = list(&q["blocked"]).to_vec();
        let mut fixture = json!({"op":"fixture","dut":q["dut"],"view":"full"});
        if let Some(v) = q.get("probe") {
            fixture["probe"] = v.clone()
        }
        let f = project::run(&fixture)?;
        for (net, x) in entries(&f["access"]) {
            if x["clear"] != true || f["status"] != "clear" {
                blocked.push(json!(net))
            }
        }
        query["blocked"] = json!(blocked);
        for (key, net) in [
            ("bias", "OUT"),
            ("vref", "VREF"),
            ("ref", "REF"),
            ("input", "IN"),
            ("vin", "VIN"),
            ("vcc", "VCC"),
        ] {
            if let Some(ch) = list(&r["channels"]).iter().find(|x| x["net"] == net) {
                let name = text(&ch["id"])?;
                let stats = &r["index"]["metrics"][name];
                check(
                    ch["unit"] == "V" && stats["clipped_samples"] == 0 && r["index"]["gaps"] == 0,
                    "channel unit, range or dropout",
                )?;
                query["observations"][key] = stats["mean"].clone();
                query["sigma"][key] = ch["sigma"].clone();
            }
        }
        check(query["observations"].is_object(), "no DC channels")?;
        query.as_object_mut().unwrap().remove("out");
        let mut result = run(&query)?;
        result["provenance"] = json!({"dut":d.id,"capture":id,"fixture":f["status"]});
        result["evidence_source"] = r["evidence_source"].clone();
        result["kind"] = json!("hypotheses");
        save(q, &mut result)?;
        return Ok(result);
    }
    let (circuit, origin) = setup(q)?;
    let c = Circuit::from(&circuit)?;
    let mut obs = [None; 19];
    let mut sig = [0.; 19];
    let mut observed = 0;
    for (i, (k, _, _, u, _)) in AXES.iter().enumerate() {
        sig[i] = n(&q["sigma"], k, *u)?;
        check(sig[i] > 0., "uncertainty")?;
        if let Some(v) = q["observations"].get(*k) {
            obs[i] = Some(num(v)?);
            observed += 1
        }
    }
    check(
        observed == entries(&q["observations"]).count(),
        "unknown observable",
    )?;
    let mut ranked = vec![];
    for (fault, kind, parts, fix) in FAULTS {
        let mut best = (f64::INFINITY, 0_f64, [0.; 19]);
        for j in 1..=40 {
            let a = j as f64 / 100.;
            let pred = c.predict(fault, a);
            let cost = obs
                .iter()
                .enumerate()
                .filter_map(|(i, v)| v.map(|y| ((pred[i] - y) / sig[i]).powi(2)))
                .sum::<f64>();
            // Flat likelihoods convey no severity information. Use the grid centre
            // for prospective measurements instead of assuming the weakest fault.
            if cost < best.0 || (cost == best.0 && (a - 0.205).abs() < (best.1 - 0.205_f64).abs()) {
                best = (cost, a, pred)
            }
        }
        check(best.0.is_finite(), "signature overflow")?;
        ranked.push((best.0, fault, kind, parts, fix, best.1, best.2))
    }
    ranked.sort_by(|a, b| a.0.total_cmp(&b.0).then(a.1.cmp(b.1)));
    let good = ranked[0].0 <= 9. * observed.max(1) as f64;
    let keep = ranked
        .iter()
        .take_while(|x| x.0 <= ranked[0].0 + 9.)
        .count();
    let undecided = keep > 1 || !good || observed == 0;
    let names = ranked.iter().take(keep).map(|x| x.1).collect::<Vec<_>>();
    let mut candidates = vec![];
    let mut choices = vec![];
    let budget = n(q, "budget", 1e6)?;
    for (i, (key, net, cap, _, cost)) in AXES.iter().enumerate() {
        if obs[i].is_some()
            || q.get("available").is_some() && !list(&q["available"]).contains(&json!(cap))
            || list(&q["blocked"]).contains(&json!(net))
        {
            continue;
        }
        let cost = n(&q["cost"], key, *cost)?;
        check(cost > 0., "test cost")?;
        if cost > budget {
            continue;
        }
        let mut count = 0;
        for a in 0..keep {
            for b in 0..a {
                if (ranked[a].6[i] - ranked[b].6[i]).abs() > 6. * sig[i] {
                    count += 1
                }
            }
        }
        if count > 0 {
            choices.push((count as f64/cost,json!({"test":key,"net":net,"instrument":cap,"pairs":count,"cost":cost,"sigma":sig[i],"criterion":"disjoint 3 sigma intervals per cost"})))
        }
    }
    choices.sort_by(|a, b| b.0.total_cmp(&a.0));
    let mut next = choices.first().map(|x| x.1.clone());
    if let Some(test) = &mut next {
        let axis = AXES
            .iter()
            .position(|a| test["test"] == a.0)
            .ok_or("E_LAB axis")?;
        test["predicted"] = json!(
            ranked
                .iter()
                .take(keep.min(3))
                .map(|r| (r.1, r.6[axis]))
                .collect::<Vec<_>>()
        );
    }
    if full(q) {
        for (score, id, category, affected, action, a, pred) in &ranked {
            let mut against = vec![];
            let mut support = vec![];
            let mut values = json!({});
            for (i, (k, ..)) in AXES.iter().enumerate() {
                values[*k] = json!(pred[i]);
                if let Some(v) = obs[i] {
                    let z = (pred[i] - v) / sig[i];
                    if z.abs() > 3. {
                        against.push(json!([k, z]))
                    } else {
                        support.push(json!([k, z]))
                    }
                }
            }
            candidates.push(json!({"id":id,"category":category,"object_net":affected,"action":action,"residual_sum_z2":score,"grid":a,"support":support,"against":against,"prediction":values,"next":next,"alternatives":names.iter().filter(|n|*n!=id).collect::<Vec<_>>()}))
        }
    }
    let mut r = json!({"status":if undecided{"unknown"}else{"hypothesis"},"alarm":!names.contains(&"healthy")||!good,"top":ranked.iter().take(3).map(|x|x.1).collect::<Vec<_>>(),"remaining":names,"best_sum_z2":ranked[0].0,"suggestion":ranked[0].4,"next":next,"provenance":origin,"circuit":circuit,"hypotheses":candidates,"validation_scope":"single-fault LP dictionary; abnormal signatures only, no probability or confirmation","uncertainty":"weighted residual and 3 sigma separation","observations":q["observations"]});
    if undecided {
        r["suggestion"] = json!("seek independent discriminating evidence")
    }
    if q.get("out").is_some() {
        r["kind"] = json!("hypotheses");
        save(q, &mut r)?
    }
    Ok(compact(
        r,
        q,
        &["circuit", "hypotheses", "observations", "provenance"],
    ))
}
fn multi(q: &Value) -> Res<Value> {
    let rows = list(&q["channels"]);
    check(rows.len() > 1, "multi-channel comparison")?;
    let mut errors = vec![];
    let mut ids = BTreeSet::new();
    let ref_delta = num(&q["reference"])? - num(&q["expected_reference"])?;
    let shared = ref_delta.abs() > 3. * positive(&q["reference_sigma"])?;
    for x in rows {
        let id = text(&x["id"])?;
        check(ids.insert(id), "duplicate channel")?;
        let dg = num(&x["gain"])? - num(&q["expected_gain"])?;
        let db = num(&x["bias"])? - num(&q["expected_bias"])? - ref_delta * num(&q["sensitivity"])?;
        if dg.abs() > 3. * positive(&q["gain_sigma"])?
            || db.abs() > 3. * positive(&q["bias_sigma"])?
        {
            errors.push(json!({"id":id,"gain_residual":dg,"bias_residual":db}))
        }
    }
    Ok(
        json!({"status":"hypothesis","shared_reference":shared,"local":errors,"channels":rows.len(),"reference_error":ref_delta}),
    )
}
