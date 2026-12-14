use super::*;
fn board() -> Snapshot {
    Snapshot::build(
        include_str!("../../examples/distribution.board").into(),
        None,
    )
    .unwrap()
}
fn supply() -> Value {
    json!({"op":"power","plating_um":20,"rails":[{"source":"J1.1","return":"J1.2","volts":1.65,"loads":[{"pin":"R1.1","return":"R1.2","amps":0.05}]}]})
}
#[test]
fn reject_bad_systems_and_stale_factors() {
    let mut a = Grid::new(3);
    a.edge(0, 1, 1.);
    a.fix(0, 1.).unwrap();
    assert!(a.solve(None, 1e-10, 30).is_err());
    assert!(a.fix(0, 0.).is_err());
    a.edge(1, 2, 1.);
    a.shunt[2] = 1.;
    let factors = a.cache().unwrap();
    let v = a.cached(&factors, None, 1e-10, 10).unwrap();
    assert!((v.x[2] - 1. / 3.).abs() < 1e-12);
    a.edges[0].g = 2.;
    assert!(a.cached(&factors, None, 1e-10, 10).is_err());
    a.edges[0].g = f64::NAN;
    assert!(a.cache().is_err());
}
#[test]
fn mesh_controls_and_reciprocity() {
    let mut c = Cache::default();
    let mut q =
        json!({"op":"sheet","width_mm":8,"height_mm":7,"thickness_um":35,"amps":1,"nx":51,"ny":41});
    let fast = c.request(None, &q).unwrap();
    assert_eq!(fast["algorithm"], "multigrid");
    q["algorithm"] = json!("ic0");
    let full = c.request(None, &q).unwrap();
    let r = |v: &Value| num(&v["metrics"], "resistance_ohm").unwrap();
    assert!((r(&fast) - r(&full)).abs() < 1e-9);
    q["iterations"] = json!(1);
    assert!(c.request(None, &q).is_err());
    q["iterations"] = json!(1000);
    q["slots"] = json!([[10, 0, 15, 30]]);
    q["source"] = json!([3, 8]);
    q["sink"] = json!([28, 30]);
    let f = c.request(None, &q).unwrap();
    q["source"] = json!([28, 30]);
    q["sink"] = json!([3, 8]);
    assert!((r(&f) - r(&c.request(None, &q).unwrap())).abs() < 1e-9);
}
#[test]
fn coupled_sections_and_limits() {
    let mut c = Cache::default();
    let mut q = json!({"op":"impedance","er":4.2,"height_um":200,"width_um":400,"gap_um":200,"copper_um":40});
    let a = c.request(None, &q).unwrap();
    assert_eq!(a["hit"], false);
    assert_eq!(c.request(None, &q).unwrap()["hit"], true);
    let m = &a["metrics"];
    assert!(pos(m, "even_ohm").unwrap() > pos(m, "odd_ohm").unwrap());
    assert!((pos(m, "diff_ohm").unwrap() - 79.63).abs() < 2.);
    q["upper_um"] = json!(300);
    q["limits"] = json!({"diff_ohm":{"min":500}});
    let b = c.request(None, &q).unwrap();
    assert_eq!(b["hit"], false);
    assert_eq!(b["status"], "fail");
    q["coplanar_um"] = json!(160);
    q["limits"] = json!({"not_defined":{"max":3}});
    assert_eq!(c.request(None, &q).unwrap()["status"], "unknown");
    q["level"] = json!(4);
    assert!(c.request(None, &q).is_err());
}
#[test]
fn cold_checks_survive_load_temperature_copper_and_failure() {
    let s = board();
    let mut c = Cache::default();
    let mut q = supply();
    let base = c.request(Some(&s), &q).unwrap();
    q["rails"][0]["loads"][0]["amps"] = json!(0.1);
    let b = c.request(Some(&s), &q).unwrap();
    assert_eq!(b["reuse"]["factors"], 2);
    assert!(num(&b, "cold_max_delta_a").unwrap() < 1e-7);
    let drop = |x: &Value| pos(&x["metrics"], "max_drop_v").unwrap();
    assert!((drop(&b) / drop(&base) - 2.).abs() < 1e-6);
    q["temp_c"] = json!(70.);
    let hot = c.request(Some(&s), &q).unwrap();
    assert_eq!(hot["reuse"]["factors"], 0);
    assert!(drop(&hot) > drop(&b));
    let other = Snapshot::build(s.code.replace("width=0.25mm", "width=0.5mm"), None).unwrap();
    let edited = c.request(Some(&other), &q).unwrap();
    assert!(
        num(&edited["reuse"], "rebuilt").unwrap() > 0.
            && num(&edited["reuse"], "layers").unwrap() > 0.
    );
    q["rails"][0]["loads"][0]["return"] = json!("R1.1");
    assert!(c.request(Some(&s), &q).is_err());
    let back = c.request(Some(&s), &supply()).unwrap();
    assert!((drop(&back) - drop(&base)).abs() < 1e-10);
}
#[test]
fn package_and_electrothermal_gates() {
    let s = board();
    let mut c = Cache::default();
    let mut q = supply();
    q["op"] = json!("coupled");
    q["watts"] = json!({"R1":0.05});
    q["ambient_c"] = json!(25);
    q["h_w_m2k"] = json!(10);
    q["rounds"] = json!(1);
    assert!(
        c.request(Some(&s), &q)
            .unwrap_err()
            .starts_with("E_CONVERGE")
    );
    q["rounds"] = json!(15);
    let r = c.request(Some(&s), &q).unwrap();
    assert!(r["feedback"]["coupled"] == true && r["cold_delta"]["k"].is_number());
    assert!(r["parts"]["R1"].get("estimated_junction_c").is_none());
    assert!(num(&r, "balance_w").unwrap() < 1e-8);
    q["op"] = json!("thermal");
    q["package"] = json!({"R1":{"junction_board_k_w":10}});
    assert!(c.request(Some(&s), &q).is_err());
    q["package"]["R1"]["basis"] = json!("synthetic test");
    q["fixed"] = json!([{"pin":"J1.1","c":25}]);
    let r = c.request(Some(&s), &q).unwrap();
    let p = &r["parts"]["R1"];
    assert!(
        (num(p, "estimated_junction_c").unwrap() - num(p, "board_c").unwrap() - 0.5).abs() < 1e-9
    )
}
#[test]
fn candidate_isolation_and_hard_targets() {
    let s = board();
    let mut c = Cache::default();
    let before = crate::fab::routes(&s.d);
    let mut check = supply();
    check["limits"] = json!({"max_drop_v":{"max":1e-14}});
    let q = json!({"op":"physical_optimize","analysis":check,"freeze_nets":["BUS"],"class":"rail","widths_um":[500],"objectives":["max_drop_v"],"detail":true});
    let r = c.request(Some(&s), &q).unwrap();
    assert_eq!(r["status"], "fail");
    assert!(r["best"].is_null());
    assert_eq!(r["trials"][1]["status"], "rejected");
    assert_eq!(before, crate::fab::routes(&s.d));
}
#[test]
fn temperature_tables_do_not_extrapolate() {
    let mut m = ir::Material::load(&json!({})).unwrap();
    assert!(m.at("air", "rho", &json!({})).is_err());
    m.data["materials"]["fr4"]["er"] =
        json!({"axis":"frequency_hz","table":[[1000,4.5],[3000,4.1]]});
    assert_eq!(
        m.at("fr4", "er", &json!({"frequency_hz":2000})).unwrap(),
        4.3
    );
    assert!(m.at("fr4", "er", &json!({"frequency_hz":5000})).is_err());
}
#[test]
fn joint_escape_requires_two_real_lanes() {
    let src = "board lanes = rect(20mm, 16mm) | layers(2)\nrules grid=0.25mm width=0.2mm gap=0.2mm angles=45\nA = part(\"TP\") | at(2mm, 4mm)\nB = part(\"TP\") | at(17mm, 5mm)\nC = part(\"TP\") | at(2mm, 8mm)\nD = part(\"TP\") | at(17mm, 7mm)\nnet P = [A.1,B.1]\nnet N = [C.1,D.1]\nhard diff P,N max=0.5mm spacing=4mm\npath P,N escape=sync layers=L1\n";
    let s = Snapshot::build(src.into(), None).unwrap();
    assert!(s.d.routes["P"].vias.is_empty() && s.d.routes["N"].vias.is_empty());
    assert!(Snapshot::build(src.replace("path P,N", "path P"), None).is_err());
}

#[test]
fn em_nonreciprocal_touchstone_and_no_extrapolation() {
    let mut q = json!({"op":"touchstone","text":"# GHz S RI R 50\n1 0 0 .8 0 .1 0 0 0\n2 0 0 .6 0 .2 0 0 0","ports":2,"hz":[1.5e9],"detail":true,"format":"MA","convert":true});
    let r = rf::run(&q).unwrap();
    assert!((r["s"][0][1][0][0].as_f64().unwrap() - 0.7).abs() < 1e-10);
    assert_eq!(r["passive_samples"], true);
    q["hz"] = json!([3e9]);
    assert!(rf::run(&q).is_err());
    q["hz"] = json!([1e9]);
    q["map"] = json!([1, 1]);
    assert!(rf::run(&q).is_err());
}
#[test]
fn em_nonpassive_and_singular_port() {
    let mut q =
        json!({"op":"touchstone","text":"# GHz S RI R 50\n1 1.5 0","ports":1,"detail":true});
    assert_eq!(rf::run(&q).unwrap()["passive_samples"], false);
    q["text"] = json!("# MHz S RI R 50\n1 1 0");
    q["convert"] = json!(true);
    assert!(rf::run(&q).is_err())
}
#[test]
fn em_prbs_and_network() {
    let q = json!({"op":"sparam","chain":[{"kind":"series","r_ohm":50}],"hz":(0..65).map(|i|1e8*i as f64).collect::<Vec<_>>(),"z0":50,"time":true,"rise_s":4e-10,"ui_s":1e-9});
    let r = rf::run(&q).unwrap();
    assert!((num(&r["time"], "dc_v").unwrap() - 1. / 3.).abs() < 1e-12);
    // Transmitter-referenced sampling. The filtered edge is centred at
    // 4*sigma=624 ps, later than 0.5 UI for 1 ns, earlier for 2 ns.
    assert!(num(&r["time"]["eye"], "center_opening_v").unwrap() < 0.);
    let mut slow = q;
    slow["ui_s"] = json!(2e-9);
    assert!(num(&rf::run(&slow).unwrap()["time"]["eye"], "center_opening_v").unwrap() > 0.2);
}
#[test]
fn em_maxwell_signs() {
    let mut q = json!({"width_um":400,"height_um":120,"er":3.8,"pitch_um":10,"detail":true,"traces":[{"x_um":100,"width_um":60},{"x_um":240,"width_um":60}]});
    let v = section::run(&q).unwrap();
    assert!(v["c_f_m"][0][1].as_f64().unwrap() < 0. && v["l_h_m"][0][1].as_f64().unwrap() > 0.);
    assert!(v["odd"]["z_ohm"].as_f64() < v["even"]["z_ohm"].as_f64());
    q["traces"][1]["x_um"] = json!(120);
    assert!(section::run(&q).is_err());
}
#[test]
fn em_reject_unphysical_ports() {
    let mut q = json!({"op":"multiport","r_ohm":[[1,2],[2,1]],"l_h":[[0,0],[0,0]],"hz":[10]});
    assert!(ports::run(&q).is_err());
    q["r_ohm"] = json!([[1, 0], [0, 1]]);
    q["valid_to_hz"] = json!(8);
    assert!(ports::run(&q).is_err())
}
#[test]
fn em_peak_at_boundary_is_censored() {
    let q = json!({"op":"multiport","r_ohm":[[0.01]],"l_h":[[1e-9]],"hz":[1e5,1e6,1e7],"valid_to_hz":1e7,"extend":true,"refine":3});
    let v = ports::run(&q).unwrap();
    assert_eq!(v["edge_limited"], true);
    assert_eq!(v["interior_peaks"], json!([]));
}
#[test]
fn em_fixed_contact_refinement_and_conservation() {
    let d = board();
    let mut q = supply();
    q["op"] = json!("converge");
    q["pitches_um"] = json!([1200, 800, 600]);
    q["detail"] = json!(true);
    let mut c = Cache::default();
    let r = c.request(Some(&d), &q).unwrap();
    assert_eq!(r["coarser"].as_array().unwrap().len(), 2);
    assert!(num(&r["numeric"], "balance_w").unwrap() < 1e-8);
    q["pitches_um"] = json!([1200, 800, 800]);
    assert!(c.request(Some(&d), &q).is_err());
    q["pitches_um"] = json!([900, 800, 700]);
    q["port_diameter_um"] = json!(9000);
    assert!(c.request(Some(&d), &q).is_err())
}
#[test]
fn em_reject_ibis_selector_or_missing_corner() {
    let q = json!({"component":"ABC","pin":"1","model":"other","corner":"min","text":"[IBIS Ver] 3.2\n[Component] ABC\n[Pin]\n1 X in\n[Model] other\nModel_type Input\nC_comp 1p 1p 1p\n[End]"});
    assert!(ibis::run(&q).is_err());
}
#[test]
fn em_ordered_series_path() {
    let d = Snapshot::build(include_str!("../../examples/f405.board").into(), None).unwrap();
    let mut q = json!({"op":"path","from":"U1.PA5","to":"J4.3","series":["R2"],"detail":true,"plating_um":20});
    let mut c = Cache::default();
    let r = c.request(Some(&d), &q).unwrap();
    assert!(
        r["path"]["pieces"]
            .as_array()
            .unwrap()
            .iter()
            .any(|v| v["part"] == "R2" && v["ohm"] == 33.)
    );
    q["series"] = json!(["R35"]);
    assert!(c.request(Some(&d), &q).is_err())
}

#[test]
fn em_unequal_odd_legs_preserve_sample_passivity() {
    let d = Snapshot::build(include_str!("../../examples/f405.board").into(), None).unwrap();
    let q = json!({"op":"path","from":"U1.PA11","to":"J1.3","pair":{"from":"U1.PA12","to":"J1.4"},"plating_um":20,"hz":[0,1e8,1e9,2e9],"z0":50});
    let r = Cache::default().request(Some(&d), &q).unwrap();
    assert_eq!(r["four_port"]["passive_samples"], true);
    assert!(pos(&r["metrics"], "uncoupled_um").unwrap() > 0.);
    assert!(pos(&r["metrics"], "scd21_proxy").unwrap() > 0.);
}
#[test]
fn em_all_interruptions_survive_screening() {
    let d = Snapshot::build(include_str!("../../examples/f405.board").into(), None).unwrap();
    let mut c = Cache::default();
    let q = json!({"op":"emc","hz":[1e6,1e8],"ground":"GND","budget_ohm":0.5,"detail":true});
    let r = c.request(Some(&d), &q).unwrap();
    let rows = r["cuts"].as_array().unwrap();
    assert_eq!(
        rows.len(),
        r["metrics"]["all_interruptions"].as_u64().unwrap() as usize
    );
    for p in rows {
        if p["ac_model_available"] == true {
            assert!(p["peak_ohm"].is_number());
        } else {
            assert!(p["within_budget"].is_null())
        }
    }
}

fn p20(q: Value) -> V {
    Cache::default().request(None, &q)
}
#[test]
fn energy_limited_curves_and_unit_mismatch() {
    let mut z = json!({"op":"loss","kind":"shunt","amps":2,"r_ohm":{"unit":"ohm","axes":[[25,75]],"x":["temp_c"],"values":[0.01,0.02],"basis":"two point"},"temp_c":50,"basis":"test"});
    assert!(
        (p20(z.clone()).unwrap()["metrics"]["loss_w"]
            .as_f64()
            .unwrap()
            - 0.06)
            .abs()
            < 1e-12
    );
    z["temp_c"] = json!(80);
    assert!(p20(z.clone()).is_err());
    z["temp_c"] = json!(26);
    z["r_ohm"]["unit"] = json!("mV");
    assert!(p20(z).is_err());
}
#[test]
fn release_order_nonreciprocal() {
    let mut z = json!({"op":"touchstone","ports":2,"text":"# Hz S RI R 50\n1 0 0 0.3 0 0.6 0 0 0","order":"12_21","detail":true});
    let a = p20(z.clone()).unwrap();
    assert_eq!(a["s"][0][0][1][0], 0.3);
    z["order"] = json!("21_12");
    assert_eq!(p20(z.clone()).unwrap()["s"][0][0][1][0], 0.6);
    z["order"] = json!("guess");
    assert!(p20(z).is_err())
}
#[test]
fn energy_double_count_and_test_corner() {
    let mut z = json!({"op":"loss","kind":"fet","r_ohm":0.002,"amps":2,"vds_v":12,"edge_a":2,"hz":500000,"event_j":1e-6,"test":{"temp_c":25,"edge_a":2,"vds_v":12},"temp_c":25,"basis":"test"});
    assert_eq!(p20(z.clone()).unwrap()["metrics"]["loss_w"], 0.508);
    z["temp_c"] = json!(50);
    assert!(p20(z.clone()).is_err());
    z["temp_c"] = json!(25);
    z["qrr_c"] = json!(2e-9);
    assert!(p20(z).is_err())
}
#[test]
fn energy_miswired_stages() {
    let mut z = json!({"op":"tree","vin_v":12,"stages":[{"id":"l","kind":"ldo","parent":"l","out_v":5,"iq_a":0.0}],"loads":[{"id":"x","rail":"l","amps":1}],"basis":"test"});
    assert!(p20(z.clone()).is_err());
    z["stages"][0]["parent"] = json!("input");
    z["loads"][0]["id"] = json!("l");
    assert!(p20(z).is_err())
}
#[test]
fn energy_cycle_gate() {
    let mut z = json!({"op":"heat","ambient_c":20,"basis":"test","boundary_w_k":[0.1],"capacity_j_k":[1],"watts":[1],"schedule":[{"seconds":1,"scale":1},{"seconds":1,"scale":0}],"cycle_tol_k":0.001});
    assert_eq!(p20(z.clone()).unwrap()["status"], "unconverged");
    z["cycles"] = json!(100);
    let r = p20(z).unwrap();
    assert_eq!(r["status"], "computed");
    assert!(r["metrics"]["balance_j"].as_f64().unwrap() < 1e-7);
}
#[test]
fn foster_fixed_reference_only() {
    let mut z = json!({"op":"zth","model":"foster","boundary":"fixed_case","boundary_c":25,"basis":"fixture","poles":[{"k_w":10,"tau_s":2}],"schedule":[{"seconds":2,"watts":1}]});
    let ans = p20(z.clone()).unwrap()["metrics"]["end_c"]
        .as_f64()
        .unwrap();
    assert!((ans - 35. + 10. / std::f64::consts::E).abs() < 1e-10);
    z["boundary"] = json!("theta_ja");
    assert!(p20(z).is_err());
}
#[test]
fn power_ccm_dcm_and_storage() {
    let mut z = json!({"op":"converter","vin_v":24,"out_v":5,"kind":"sync","hz":500000,"l_h":1e-5,"c_f":4e-5,"basis":"test","amps":0.01});
    assert_eq!(p20(z.clone()).unwrap()["mode"], "DCM");
    z["amps"] = json!(1.);
    z["forced"] = json!(true);
    z["sequence"] = json!([{"cycles":120,"amps":0.5}]);
    assert!(
        p20(z).unwrap()["transient"]["balance_j"]
            .as_f64()
            .unwrap()
            .abs()
            < 1e-12
    )
}
#[test]
fn power_domain_and_loop_authority() {
    let mut z: Value =
        serde_json::from_str(include_str!("../../examples/power20/industrial.json")).unwrap();
    let r = p20(z.clone()).unwrap();
    assert_eq!(r["selected"], "LMR51420XDDCR");
    assert_eq!(r["release"], false);
    z["vin_max_v"] = json!(39);
    assert!(p20(z).is_err());
    assert!(p20(json!({"op":"bode","model":"commercial"})).is_err());
}
fn coupling() -> Value {
    json!({"op":"electrothermal","basis":"test","h_um":2000,"port_diameter_um":200,"seed_um":300,"thermal_um":2000,"raster_um":200,"plating_um":20,"h_w_m2k":10,"ambient_c":25,"watts":{"R1":0.1},"flows":[{"from":"J1.1","to":"R1.1","amps":0.4,"contact_ohm":0.01},{"from":"R1.2","to":"J1.2","amps":0.4}],"detail":true})
}
#[test]
fn coupled_conserves_and_invalidates() {
    let s = board();
    let mut c = Cache::default();
    let mut z = coupling();
    let solve = |c: &mut Cache, z: &Value| c.request(Some(&s), z).unwrap();
    let r = solve(&mut c, &z);
    assert_eq!(r["status"], "computed");
    assert!(r["numeric"]["mapping_w"].as_f64().unwrap() < 1e-10);
    z["flows"][0]["amps"] = json!(0.6);
    let r = solve(&mut c, &z);
    assert_eq!(r["history"][0]["reused"], 2);
    let mut cold = Cache::default();
    let a = solve(&mut cold, &z);
    assert!(
        (a["metrics"]["max_c"].as_f64().unwrap() - r["metrics"]["max_c"].as_f64().unwrap()).abs()
            < 1e-6
    );
    z["h_um"] = json!(1500);
    assert_eq!(solve(&mut c, &z)["history"][0]["reused"], 0);
    z["flows"][0]["to"] = json!("J1.2");
    assert!(c.request(Some(&s), &z).is_err());
}
#[test]
fn coupled_limits_and_forged_map() {
    let s = board();
    let mut c = Cache::default();
    let mut z = coupling();
    z["rounds"] = json!(1);
    assert_eq!(c.request(Some(&s), &z).unwrap()["status"], "unconverged");
    z["mission"] = json!([{"map":"stale","seconds":10,"heat_w":1,"deposits":[[2,1.]]}]);
    assert!(c.request(Some(&s), &z).is_err())
}
