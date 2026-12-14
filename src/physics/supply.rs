//! Bounded topology synthesis from real, sealed parts. Output is editable board source.
use super::*;
use crate::catalog::load;
use std::fmt::Write;
fn parts(q: &Value, k: &str) -> Res<Vec<(String, Value)>> {
    list(q, k, 32)?
        .iter()
        .map(|v| {
            let name = v.as_str().ok_or_else(|| invalid(k))?;
            Ok((name.into(), load(name, false)?.raw["parameters"].clone()))
        })
        .collect()
}
fn select(q: &Value, key: &str, v: f64, c: f64) -> Res<String> {
    parts(q, key)?
        .into_iter()
        .find(|(_, p)| {
            p["rated_v"].as_f64().is_some_and(|u| u >= v)
                && p["cap_f"].as_f64().is_some_and(|x| x >= c)
        })
        .map(|x| x.0)
        .ok_or_else(|| format!("E_QUALIFICATION {key}"))
}
fn board(q: &Value, mpn: &str, items: &[String], ni: usize, no: usize) -> Res<String> {
    let buck = !items.is_empty();
    let w = pos(q, "width_mm")?;
    let h = pos(q, "height_mm")?;
    let cu = count(q, "copper_um", 35, 70)?;
    let width = count(q, "width_um", 400, 800)?;
    let variant = q
        .get("variant")
        .map_or(Some(0), Value::as_u64)
        .filter(|v| *v < 64)
        .ok_or_else(|| invalid("variant"))?;
    if !(36.0..=120.).contains(&w)
        || !(24.0..=100.).contains(&h)
        || !matches!(cu, 35 | 70)
        || width < 200
        || width % 2 != 0
    {
        return Err(invalid("power process"));
    }
    let cu = cu as f64 / 1000.;
    let nominal = pos(q, "vin_v")?;
    let mut s=format!("board supply = rect({w:.3}mm,{h:.3}mm) | layers(4)
layer L1 signal copper={cu:.3}mm ref=L2
layer L2 ground net=GND copper={cu:.3}mm
layer L3 power net=VOUT copper={cu:.3}mm
layer L4 signal copper={cu:.3}mm ref=L2
dielectric L1 thickness=0.18mm er=4.2
dielectric L2 thickness={:.3}mm er=4.2
dielectric L3 thickness=0.18mm er=4.2
rules cluster=bypass grid=0.125mm width=0.2mm gap=0.2mm edge=0.4mm via=0.6mm drill=0.3mm angles=45 strategy=balanced
variant = {variant}
class rail power width={:.3}mm gap=0.2mm = VIN,VOUT,GND{}\n",1.24-4.*cu,width as f64/1000.,if buck{",SW"}else{""});
    if buck {
        s.push_str("path SW priority=150 max_vias=2\npath FB priority=120 max_vias=2\n")
    }
    let zone = |x0: f64, y0: f64, x1: f64, y1: f64| {
        format!(
            "auto({:.3}mm,{:.3}mm,{:.3}mm,{:.3}mm)",
            w * x0 / 46.,
            h * y0 / 32.,
            w * x1 / 46.,
            h * y1 / 32.
        )
    };
    let mut place = |id: &str, part: &str, pose: &str| {
        writeln!(s, "{id} = device(\"{part}\") | {pose}").unwrap()
    };
    place("U1", mpn, &zone(13., 8., 23., 20.));
    let mut vin = vec!["J1.1".to_string(), "J1.3".into()];
    let mut gnd = vec!["J1.2".to_string(), "J1.4".into(), "U1.GND".into()];
    let mut vout = Vec::new();
    if buck {
        let [coil, ci, co, top, bottom] = items else {
            return Err(invalid("conversion BOM"));
        };
        place("C1", "GRM188R71H104KA93D", "auto()");
        vin.extend(["U1.VIN".into(), "U1.EN".into(), "C1.1".into()]);
        gnd.push("C1.2".into());
        for i in 2..ni + 2 {
            place(&format!("C{i}"), ci, &zone(7., 4., 18., 27.));
            vin.push(format!("C{i}.1"));
            gnd.push(format!("C{i}.2"));
        }
        place("CB", "GRM188R71E104KA01D", "near(U1.CB, max=6mm)");
        place("L1", coil, &zone(19., 4., 34., 26.));
        vout.extend(["L1.2".to_string(), "RT.1".into()]);
        gnd.push("RB.2".into());
        for i in 1..=no {
            place(&format!("CO{i}"), co, &zone(30., 4., 40., 25.));
            vout.push(format!("CO{i}.1"));
            gnd.push(format!("CO{i}.2"));
        }
        place("RT", top, "near(U1.FB, max=6mm)");
        place("RB", bottom, "near(U1.FB, max=6mm)");
    } else {
        for id in ["C1", "CO1"] {
            place(id, "C2012X7R1C225K085AB", "auto()")
        }
        vin.extend(["U1.IN".into(), "U1.EN".into(), "C1.1".into()]);
        gnd.extend(["C1.2".into(), "CO1.2".into()]);
        vout.extend(["U1.OUT".to_string(), "CO1.1".into()]);
    }
    place(
        "J1",
        "TSW-102-07-G-D",
        &format!("auto(0.8mm,3mm,7.6mm,{:.3}mm)", h - 3.),
    );
    place(
        "J2",
        "TSW-102-07-G-D",
        &format!(
            "auto({:.3}mm,3mm,{:.3}mm,{:.3}mm)",
            w - 7.6,
            w - 0.8,
            h - 3.
        ),
    );
    vout.extend(["J2.1".into(), "J2.3".into()]);
    gnd.extend(["J2.2".into(), "J2.4".into()]);
    if buck {
        s.push_str("bypass C1.1 = U1.VIN\nnet SW = [U1.SW,CB.2,L1.1]\nnet BOOT = [CB.1,U1.CB]\nnet FB = [U1.FB,RT.2,RB.1]\n")
    } else {
        s.push_str("bypass C1.1 = U1.IN\nbypass CO1.1 = U1.OUT\nnc = [U1.NC]\n")
    }
    writeln!(s,"pin J1.1 = source({nominal:.3}V)\npin J1.2 = ground\nnet VIN = [{}]\nnet GND = [{}]\nnet VOUT = [{}]",vin.join(","),gnd.join(","),vout.join(",")).unwrap();
    if q.get("stitch_mm").is_some() {
        writeln!(s, "stitch GND {:.3}mm", pos(q, "stitch_mm")?).unwrap();
    }
    Ok(s)
}

pub(super) fn run(q: &Value) -> V {
    let basis = string(q, "basis")?;
    let (min, vin, max) = (pos(q, "vin_min_v")?, pos(q, "vin_v")?, pos(q, "vin_max_v")?);
    let (low, i, peak) = (pos(q, "min_a")?, pos(q, "amps")?, pos(q, "peak_a")?);
    let goal = pos(q, "out_v")?;
    if !(min <= vin && vin <= max && low <= i && i <= peak && goal < min) {
        return Err(invalid("supply envelope"));
    }
    let mut tried = vec![];
    let mut choices = vec![];
    for (id, p) in parts(q, "allow")? {
        let linear = id == "TLV75533PDBVR";
        let ok = if linear {
            min >= 4. && max <= 5.5 && (goal - 3.3).abs() < 1e-9 && peak <= 0.5
        } else {
            id == "LMR51420XDDCR"
                && min >= 4.5
                && max <= 36.
                && peak <= 2.
                && (goal - 5.).abs() < 1e-9
                && min > goal + 1.
        };
        tried.push(json!({"mpn":id,"in_envelope":ok}));
        if ok {
            choices.push((id, p, linear))
        }
    }
    let (id, p, linear) = choices
        .first()
        .ok_or("E_QUALIFICATION no supported voltage/current envelope")?;
    let mut specs = vec![];
    let assumptions = &q["assumptions"];
    let (ni, no) = (count(q, "cin_count", 2, 4)?, count(q, "cout_count", 2, 4)?);
    let mut loads = vec![
        json!({"id":"load","rail":"U1","external":true,"pin":"J2.1","return":"J2.2","amps":i}),
    ];
    let mut stage = json!({"kind":"ldo","id":"U1","pin":"U1.IN","return":"U1.GND","out":"U1.OUT","out_v":goal,"iq_a":required_iq(assumptions)?,"dropout_v":0.5});
    let mut stress = json!({});
    if !linear {
        let resistors = parts(q, "resistors")?;
        let mut best = None;
        for (rt, a) in &resistors {
            for (rb, b) in &resistors {
                let (r, s) = (pos(a, "r_ohm")?, pos(b, "r_ohm")?);
                let u = pos(p, "vfb_v")? * (1. + r / s);
                let delta = (u - goal).abs() / goal;
                if best.as_ref().is_none_or(|&(x, _, _, _, _, _)| delta < x) {
                    best = Some((delta, rt, rb, r, s, u))
                }
            }
        }
        let (error, rt, rb, r, s, u) = best.ok_or_else(|| invalid("feedback"))?;
        let f = pos(p, "hz")?;
        if error > pos(q, "feedback_tolerance")?
            || num(q, "hz_min")? > pos(p, "hz_min")?
            || num(q, "hz_max")? < pos(p, "hz_max")?
        {
            return Err("E_QUALIFICATION feedback or frequency".into());
        }
        let (coil, ind) = parts(q, "inductors")?
            .into_iter()
            .find(|(name, _)| name == "74437349100")
            .ok_or("E_QUALIFICATION supported 10uH coil required")?;
        let ci = select(q, "input_caps", max, 9.4e-6 / ni as f64 - 1e-15)?;
        let co = select(q, "output_caps", u, 44e-6 / no as f64 - 1e-15)?;
        let c = pos(&load(&co, false)?.raw["parameters"], "cap_f")?;
        let derate = pos(assumptions, "cap_fraction")?;
        if derate > 1. {
            return Err(invalid("cap derating"));
        }
        let peak_a = peak
            + u * (1. - u / max)
                / (2. * pos(p, "hz_min")? * pos(&ind, "l_h")? * (1. - pos(&ind, "tolerance")?));
        stress = json!({"peak_upper_scenario_a":peak_a,"isat_typ_margin_a":pos(&ind,"isat_typ_a")?-peak_a,"vin_recommended_margin_v":36.-max,"absolute_margin_v":38.-max,"feedback_nominal_v":u,"max_feed_v":0.609*(1.+r*1.01/(s*0.99)),"min_feed_v":0.591*(1.+r*0.99/(s*1.01)),"vcap_out_margin_v":10.-u,"rated_continuous_margin_a":2.-i,"assembly_height":null});
        let a = real(assumptions, "dcr_ohm_alpha_k", 0.)?;
        let mut allocation = json!({"L1":["inductor"]});
        // ESR losses belong to the bank and are assigned to one pad location per bank.
        allocation["CO1"] = json!(["output_cap"]);
        allocation["C2"] = json!(["input_cap"]);
        stage = json!({"id":"U1","kind":"sync","pin":"U1.VIN","return":"U1.GND","out":"L1.2","out_v":u,"hz":f,"l_h":ind["l_h"],"high_ohm":p["high_ohm"],"low_ohm":p["low_ohm"],"dcr_ohm":pos(&ind,"dcr_ohm")?*(1.+5.*a),"dcr_ohm_alpha_k":a/(1.+5.*a),"c_f":c*no as f64*derate,"allocate":allocation,"iq_a":required_iq(assumptions)?});
        for k in [
            "high_ohm_alpha_k",
            "low_ohm_alpha_k",
            "edge_s",
            "esr_ohm",
            "cin_esr_ohm",
            "core_w",
        ] {
            if let Some(v) = assumptions.get(k) {
                stage[k] = v.clone()
            }
        }
        specs = vec![coil, ci, co, rt.to_string(), rb.to_string()];
        loads.push(json!({"id":"divider","rail":"U1","site":"RT","share":["RB",s/(r+s)],"amps":u/(r+s),"pin":"RT.1","return":"RB.2","through":[["RT.2","RB.1"]]}));
        for l in &mut loads {
            if l.get("through").is_none() {
                l["through"] = json!([])
            }
            l["through"]
                .as_array_mut()
                .unwrap()
                .push(json!(["U1.SW", "L1.1"]))
        }
    }
    let source = board(q, id, &specs, ni, no)?;
    let tree = json!({"op":"tree","vin_v":vin,"temp_c":real(q,"temp_c",25.)?,"source":"J1.1","return":"J1.2","stages":[stage],"loads":loads,"basis":basis,"detail":true});
    let result = energy::run(&tree)?;
    let mut metrics = result["metrics"].clone();
    let state = &result["items"]["U1"]["state"];
    if !linear {
        metrics["ripple_pp_v"] = state["metrics"]["ripple_pp_v"].clone()
    }
    let mut out = json!({"level":1,"topology":stage["kind"],"selected":id,"attempts":tried,"stress":stress,"metrics":metrics,"basis":basis,"design":hash(&source),"release":false,"scope":"preliminary electrical synthesis; run eval, PCB, physical and manufacturing checks on source","unknown":["reverse input","surge protection","isolation","stability","device dynamic losses","startup","bias and ageing","junction","EMC","supplier qualification","height and cost"]});
    if q["detail"] == true {
        out["board"] = json!(source);
        out["tree"] = tree;
        out["budget"] = result
    }
    Ok(out)
}
fn required_iq(q: &Value) -> Res<f64> {
    num(q, "iq_a")?;
    rf::nonnegative(q, "iq_a")
}
