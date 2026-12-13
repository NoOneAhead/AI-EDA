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
