use super::*;
fn close(x: &Value, y: f64, tol: f64) {
    assert!((x.as_f64().unwrap() - y).abs() <= tol, "{x} vs {y}")
}
fn result(p: Value) -> Value {
    run(&json!({"parts":p}), &json!({"detail":true})).unwrap()["metrics"].clone()
}
#[test]
fn units() {
    for (s, v) in [
        ("2.2kΩ", 2200.),
        ("2MOhm", 2e6),
        ("30m", 0.03),
        ("1e-3", 0.001),
    ] {
        assert!((num(&json!(s), "Ohm").unwrap() - v).abs() < 1e-9)
    }
    assert!(num(&json!("2mA"), "V").is_err());
    assert!(num(&json!("1e99"), "V").is_err());
}
#[test]
fn dc_bridge() {
    let m = result(json!([
        ["V", "V", "p", "0", 12],
        ["a", "R", "p", "l", "1k"],
        ["b", "R", "l", "0", "1k"],
        ["c", "R", "p", "r", "2k"],
        ["d", "R", "r", "0", "2k"],
        ["e", "R", "l", "r", 100]
    ]));
    close(&m["v:l"], 6., 1e-12);
    close(&m["i:e"], 0., 1e-12);
    close(&m["i:V"], -0.009, 1e-12)
}
#[test]
fn dc_models() {
    let m = result(
        json!([["V","V","p","0",5],["D","ldo","a","0",3.3,{"cp":"p","iq":"50uA","dropout":0.2}],["L","load","a","0",0.01],["S","S","p","z",1],["I","I","z","0",0.001],["X","S","p","a",0]]),
    );
    close(&m["supply_a:V"], 0.01105, 1e-12);
    close(&m["w:D"], 0.01725, 1e-12);
    close(&m["v:z"], 5., 1e-12);
    let m = result(
        json!([["v","out","a","0",3.3,{"rout":100}],["p","in","a","0",1000],["e","E","b","0",2,{"cp":"a","cn":"0"}],["g","G","x","0",0.001,{"cp":"b","cn":"0"}],["r","R","x","0",100],["A","amp","o","0",1e4,{"cp":"a","cn":"o"}]]),
    );
    close(&m["v:b"], 6., 1e-12);
    close(&m["v:x"], -0.6, 1e-12);
    close(&m["v:o"], 3e4 / 10001., 1e-12)
}
#[test]
fn dc_reject() {
    for (p, e) in [
        (json!([["a", "R", "p", "q", 1]]), "E_GROUND"),
        (json!([["c", "C", "a", "0", 1]]), "E_SINGULAR"),
        (
            json!([["a", "V", "p", "0", 1], ["b", "V", "p", "0", 2]]),
            "E_CONFLICT",
        ),
        (
            json!([["v", "V", "0", "0", 1], ["x", "R", "y", "0", 1]]),
            "E_SHORT",
        ),
        (json!([["r", "R", "a", "0", 0]]), "E_RANGE"),
        (json!([["r", "R", "a", "0", "1e-45"]]), "E_UNIT"),
    ] {
        let msg = run(&json!({"parts":p}), &Value::Null).unwrap_err();
        assert!(msg.starts_with(e), "{msg}")
    }
}
#[test]
fn junctions() {
    for (kind, n) in [("D", 1.), ("LED", 2.)] {
        let p = json!({"parts":[["v","V","a","0",3.3],["r","R","a","b",330],["d",kind,"b","0",1e-14,{"n_factor":n}]]});
        let m = run(&p, &Value::Null).unwrap();
        let v = m["metrics"]["v:b"].as_f64().unwrap();
        assert!(
            ((3.3 - v) / 330. - 1e-14 * ((v / (n * 8.617333262145e-5 * 298.15)).exp() - 1.)).abs()
                < 1e-12
        );
        assert!(
            run(&p, &json!({"iterations":1}))
                .unwrap_err()
                .contains("E_CONVERGE")
        );
    }
}

fn driven(r: Value, e: Value) -> Value {
    json!({"parts":[["v","V","i","0",0,{"wave":{"type":"step","high":1},"ac":1}],r,e]})
}
#[test]
fn rc_and_rl() {
    let c = driven(
        json!(["r", "R", "i", "o", 1000]),
        json!(["c", "C", "o", "0", 1e-6]),
    );
    let q = json!({"op":"tran","out":"o","step":"10us","stop":"1ms","current":"v","method":"trap"});
    let r = run(&c, &q).unwrap();
    close(&r["metrics"]["end_v"], 1. - (-1_f64).exp(), 2e-5);
    let mut b = q.clone();
    b["method"] = json!("be");
    let err = |q: &Value| {
        (run(&c, q).unwrap()["metrics"]["end_v"].as_f64().unwrap() - 1. + (-1_f64).exp()).abs()
    };
    let coarse = err(&b);
    b["step"] = json!("1us");
    assert!(err(&b) < coarse / 9.);
    b["lte"] = json!(1e-8);
    assert!(err(&b) < coarse / 20.);
    let rl = driven(
        json!(["l", "L", "i", "o", "100mH"]),
        json!(["r", "R", "o", "0", 100]),
    );
    close(
        &run(&rl, &q).unwrap()["metrics"]["end_v"],
        1. - (-1_f64).exp(),
        2e-5,
    );
}
#[test]
fn ac_filters() {
    for high in [false, true] {
        let mut c = driven(
            json!(["r", "R", "i", "o", 1000]),
            json!(["c", "C", "o", "0", 1e-6]),
        );
        if high {
            c["parts"][1] = json!(["c", "C", "i", "o", 1e-6]);
            c["parts"][2] = json!(["r", "R", "o", "0", 1000])
        }
        let m=run(&c,&json!({"op":"ac","out":"o","in":"i","start":0.01,"stop":1e7,"points":1001,"current":"v","zout":true})).unwrap();
        close(
            &m["metrics"][if high { "low_3db_hz" } else { "high_3db_hz" }],
            1000. / std::f64::consts::TAU,
            0.02,
        )
    }
}
#[test]
fn rlc_and_discharge() {
    let c = json!({"parts":[["v","V","i","0",0,{"wave":{"type":"step","high":1}}],["r","R","i","a",10],["l","L","a","o",0.001],["c","C","o","0",1e-6]]});
    let q = json!({"op":"tran","out":"o","step":"100ns","stop":"100us","method":"trap"});
    let w = (1e9_f64 - 25e6).sqrt();
    let x = w * 1e-4;
    close(
        &run(&c, &q).unwrap()["metrics"]["end_v"],
        1. - (-0.5_f64).exp() * (x.cos() + 5000. / w * x.sin()),
        1e-5,
    );
    let c = json!({"parts":[["c","C","o","0",1e-6,{"ic":1}],["r","R","o","0",100]]});
    close(
        &run(&c, &q).unwrap()["metrics"]["end_v"],
        (-1_f64).exp(),
        1e-6,
    );
}

#[test]
fn board_binding() {
    let src = include_str!("../../examples/conditioner.board");
    let q = json!({"op":"dc","select":["v:ADC"],"checks":[{"metric":"v:ADC","max":1.5}]});
    let r = cli(src, &q).unwrap();
    assert_eq!(r["status"], "fail");
    close(&r["metrics"]["v:ADC"], 1.65, 0.005);
    let m = include_str!("../../examples/stm32.board");
    let r = cli(
        m,
        &json!({"conditions":{"bus_f":"100pF","rise_max_s":"300ns","loads":{"V33":0.7}}}),
    )
    .unwrap();
    assert_eq!(r["status"], "fail");
    assert!(r["failures"].as_array().unwrap().len() >= 3);
    assert_eq!(cli(m, &Value::Null).unwrap()["status"], "unknown");
}
#[test]
fn hierarchy_and_scope() {
    let r = json!({"subcircuits":{"cell":{"ports":["a","b"],"parts":[["r","R","a","mid",100],["s","R","mid","b",100]]}},"parts":[["v","V","p","0",5],{"id":"X","use":"cell","ports":{"a":"p","b":"0"}}]});
    let m = cli(
        &r.to_string(),
        &json!({"op":"dc","scope":{"net":"X/mid","depth":2}}),
    )
    .unwrap();
    close(&m["metrics"]["v:X/mid"], 2.5, 1e-10);
}

fn divider() -> Value {
    json!({"parts":[["v","V","p","0",5],["a","R","p","x",1500],["b","R","x","0",1000]]})
}
#[test]
fn lab_transactions() {
    let mut lab = Lab::default();
    let r = lab
        .request(&json!({"circuit":divider(),"commit":true,"base":0}))
        .unwrap();
    assert_eq!(r["lab_rev"], 1);
    let r = lab.request(&json!({"set":{"v":4},"verify":true})).unwrap();
    assert_eq!(r["numeric"]["lu_hits"], 1);
    let r = lab
        .request(
            &json!({"set":{"a":2000},"checks":[{"metric":"v:x","min":1.9}],"commit":true,"base":1}),
        )
        .unwrap();
    assert_eq!(r["status"], "fail");
    assert_eq!(r["lab_rev"], 1);
    assert!(
        lab.request(&json!({"set":{"a.p":"x","b.n":"x"},"commit":true,"base":1}))
            .is_err()
    );
    let r = lab
        .request(&json!({"set":{"a":1000},"compare":true,"commit":true,"base":1}))
        .unwrap();
    close(&r["delta"]["v:x"], 0.5, 1e-12);
    lab.request(&json!({"op":"rollback","base":2})).unwrap();
    let r = lab.request(&json!({"verify":true})).unwrap();
    close(&r["metrics"]["v:x"], 2., 1e-12)
}
#[test]
fn experiments() {
    let mut q = json!({"op":"monte_carlo","vary":{"a":[1300,1600],"b":[800,1200]},"seed":99,"samples":28,"metric":"v:x","workers":3});
    let r = study::study(&divider(), &q).unwrap();
    q["workers"] = json!(1);
    assert_eq!(r, study::study(&divider(), &q).unwrap());
    q["op"] = json!("corner");
    assert_eq!(study::study(&divider(), &q).unwrap()["samples"], 4);
    q["op"] = json!("sensitivity");
    assert_eq!(
        study::study(&divider(), &q).unwrap()["influence"][0]["parameter"],
        "b"
    );
    q["op"] = json!("sweep");
    q["analysis"] = json!({"checks":[{"metric":"v:x","max":1.0}]});
    assert_eq!(study::study(&divider(), &q).unwrap()["failed"], 4);
}
#[test]
fn inverse() {
    for q in [
        json!({"goal":"divider","vin":5,"target":2,"max_a":0.001}),
        json!({"goal":"rc","target":1000,"capacitors":["10nF"],"series":"E24"}),
        json!({"goal":"i2c","vin":3.3,"bus_f":"100pF","rise_max_s":"300ns","vol_v":0.4,"iol_a":"3mA"}),
        json!({"goal":"ldo","candidates":["TLV75533PDBVR"],"vin_min":4.5,"vin_max":5.5,"load":0.05,"max_w":0.2,"target":3.3}),
    ] {
        assert_eq!(synth::synth(&q).unwrap()["status"], "pass", "{q}")
    }
    let mut lab = Lab::default();
    let r=lab.request(&json!({"circuit":divider(),"synthesize":{"goal":"divider","vin":5,"target":2,"resistors":[1000,1500]},"map":{"R1":"a","R2":"b"},"base":0,"commit":true})).unwrap();
    close(&r["metrics"]["v:x"], 2., 1e-10);
}

#[test]
fn transient_guard_and_switch() {
    let p = json!({"parts":[["v","V","x","0",1],["s","switch","x","a",0,{"wave":{"type":"pulse","high":1,"width":"2ms","period":"5ms"}}],["r","R","a","0",1000,{"max_v":0.9}]]});
    let r = run(
        &p,
        &json!({"op":"tran","step":"10us","stop":"30ms","out":"a","waveform":true}),
    )
    .unwrap();
    assert_eq!(r["status"], "fail");
    assert_eq!(r["metrics"]["samples"], 3001);
    close(&r["waveform"][75][1], 1., 1e-12);
    close(&r["waveform"][300][1], 0., 1e-12);
}
#[test]
fn nonlinear_ac_and_parasitics() {
    let p =
        json!({"parts":[["I","I","0","a",0.001,{"ac":1}],["D","D","a","0",1e-14,{"n_factor":1}]]});
    let q = json!({"op":"ac","out":"a","start":100,"stop":100,"points":1});
    close(
        &run(&p, &q).unwrap()["metrics"]["peak"],
        8.617333262145e-5 * 298.15 / (0.001 + 1e-14),
        1e-7,
    );
    let p = json!({"parts":[["I","I","0","a",0,{"ac":1}],["r","R","a","0",1e6],["c","C","a","0",1e-6,{"esr":1,"esl":1e-9,"bias_factor":0.8}]]});
    let omega = 100. * std::f64::consts::TAU;
    let x = omega * 1e-9 - 1. / (omega * 8e-7);
    close(
        &run(&p, &q).unwrap()["metrics"]["peak"],
        (1. + x * x).sqrt() * 1e6 / (1000001_f64.powi(2) + x * x).sqrt(),
        1e-7,
    )
}
#[test]
fn copper_graph() {
    use crate::model::Pt;
    let code = include_str!("../../examples/coupon8.board");
    let mut d = crate::engine::Snapshot::build(code.into(), None).unwrap().d;
    let mut q = json!({"net":"H","from":"A1.1","loads":{"A2.1":0.1},"material":"Cu","rho20":1.724e-8,"temp_c":20,"alpha":0.00393});
    let straight = 1.724e-8 * 1e6 * 18000. / 200. / 35.;
    close(
        &pcb::extract(&d, &q).unwrap()["max_drop_v"],
        0.1 * straight,
        1e-12,
    );
    // Inject a second parallel path. One 18 mm and one 28 mm branch.
    let a = Pt(1000, 10000);
    let b = Pt(19000, 10000);
    let x = Pt(1000, 15000);
    let y = Pt(19000, 15000);
    d.routes
        .get_mut("H")
        .unwrap()
        .lines
        .extend([(a, x, 1), (x, y, 1), (y, b, 1)]);
    close(
        &pcb::extract(&d, &q).unwrap()["max_drop_v"],
        0.1 * straight * 28. / 46.,
        1e-12,
    );
    q["net"] = json!("V");
    q["from"] = json!("B1.1");
    q["loads"] = json!({"B2.1":0.1});
    assert!(pcb::extract(&d, &q).unwrap_err().contains("plating"));
    q["plating_um"] = json!(20);
    assert_eq!(pcb::extract(&d, &q).unwrap()["barrel_sections"], 2);
    q["net"] = json!("GND");
    assert!(
        pcb::extract(&d, &q)
            .unwrap_err()
            .starts_with("E_UNSUPPORTED")
    );
}
#[test]
fn reject_and_rebind() {
    let mut lab = Lab::default();
    let r = driven(
        json!(["r", "R", "i", "o", 1000]),
        json!(["c", "C", "o", "0", 1e-6]),
    );
    lab.request(&json!({"circuit":r,"commit":true,"base":0}))
        .unwrap();
    for patch in [
        json!({"c":2e-6}),
        json!({"v":3}),
        json!({"temp_c":65,"r.tc":0.001}),
        json!({"c.esr":1}),
        json!({"r":500}),
    ] {
        let report = lab.request(&json!({"set":patch,"verify":true})).unwrap();
        assert_eq!(report["cold_verified"], true)
    }
    let report = lab
        .request(&json!({"set":{"r.p":"0"},"verify":true}))
        .unwrap();
    assert_eq!(report["reuse"]["structure"], false);
    let err = run(&json!({"parts":[["x","D","x","0",1e-12]]}), &json!({})).unwrap_err();
    assert!(err.contains("E_MISSING"));
}

#[test]
fn operating_envelopes_follow_supply_edits() {
    let src = include_str!("../../examples/conditioner.board");
    let q = json!({"op":"dc","set":{"supply/VIN":6}});
    let r = cli(src, &q).unwrap();
    assert_eq!(r["status"], "fail");
    assert!(
        r["checks"]
            .as_array()
            .unwrap()
            .iter()
            .any(|c| c["metric"] == "drop_v:supply/VIN")
    );
    let r = study::study(
        &divider(),
        &json!({"op":"sweep","metric":"v:x","vary":{"v":[2,5,10]},"bounds":[1.9,2.1]}),
    )
    .unwrap();
    assert_eq!(r["failed"], 2);
    let p =
        json!({"parts":[["a","out","x","0",3.3,{"rout":25}],["b","out","x","0",0,{"rout":25}]]});
    assert_eq!(run(&p, &json!({})).unwrap()["status"], "fail")
}

#[test]
fn prepared_ir_is_shared_across_cold_and_incremental_paths() {
    let mut lab = Lab::default();
    let root = json!({"parts":[["v","V","s","0",1,{"ac":1}],["r","R","s","out",100],["c","C","out","0","1uF",{"esr":1,"esl":"5nH"}]]});
    let q = json!({"op":"ac","out":"out","start":10,"stop":10000,"points":21,"circuit":root});
    let r = lab.request(&q).unwrap();
    assert_eq!(r["reuse"]["branches"], 5);
    assert_eq!(r["metrics"], run(&root, &q).unwrap()["metrics"]);
    let mut next = q.clone();
    next["set"] = json!({"c.esr":2});
    let r = lab.request(&next).unwrap();
    assert_eq!(r["reuse"]["structure"], true);
    assert_eq!(r["cold_verified"], true);
    next["circuit"]["parts"][0][2] = Value::Null;
    assert!(lab.request(&next).is_err());
    assert_eq!(
        lab.request(&q).unwrap()["metrics"],
        run(&root, &q).unwrap()["metrics"]
    );
}
