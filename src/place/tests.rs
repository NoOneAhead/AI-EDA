use super::*;
use crate::{engine::Snapshot, lang};

const TIGHT: &str = r#"board packed = rect(30mm,12mm) | layers(2)
rules strategy=balanced
X = part("TP") | at(2mm,6mm)
A = part("TP") | auto(6mm,2mm,24mm,10mm)
B = part("TP") | auto(6mm,2mm,8mm,10mm)
net wire = [X.1,A.1,B.1]
"#;

#[test]
fn recovery_protects_explicit_and_locked_poses() {
    // One movable part is drawn to the middle of a narrow opening.
    let src = TIGHT.replace("6mm,2mm,8mm,10mm", "6mm,5mm,8mm,7mm");
    assert!(lang::regional(&src).unwrap_err().contains("E_AUTO B"));
    let b = lang::parse(&src).unwrap();
    assert_eq!(b.pad("X.1").unwrap().at, Pt(2000, 6000));
    let a = b.pad("A.1").unwrap().at;
    let q = b.pad("B.1").unwrap().at;
    assert!(a.d2(q) >= 2500_i64.pow(2));
    let locked = format!("{src}pose A = 6.8mm,6mm,0\n");
    assert!(lang::parse(&locked).unwrap_err().contains("E_AUTO B"));
    let impossible = src.replace("6mm,2mm,24mm,10mm", "6mm,5mm,8mm,7mm");
    assert!(lang::parse(&impossible).unwrap_err().contains("E_AUTO B"));
    crate::fab::audit(&Snapshot::build(src, None).unwrap().d).unwrap();
}

#[test]
fn near_repair_preserves_distance_and_orientation() {
    let src = r#"board edge = rect(16mm,16mm) | layers(2)
rules strategy=balanced
X = part("TP") | at(8mm,8mm)
P = part("TP") | at(8mm,5mm)
Q = part("TP") | at(8mm,11mm)
R = part("TP") | at(11mm,8mm)
A = part("TP") | rotate(90) | near(X.1,max=6mm)
B = part("TP") | near(X.1,max=2.6mm)
net W = [X.1,A.1,B.1,P.1,Q.1,R.1]
"#;
    assert!(lang::regional(src).unwrap_err().contains("E_NEAR"));
    let b = lang::parse(src).unwrap();
    assert_eq!(b.checks.len(), 2);
    assert_eq!(b.parts.iter().find(|p| p.id == "A").unwrap().rot, 90);
    assert_eq!(b.pad("X.1").unwrap().at, Pt(8000, 8000));
    assert_eq!(b.pad("B.1").unwrap().at, Pt(5400, 8000));
    assert!(
        lang::parse(&format!("{src}pose A = 5.4mm,8mm,90\n"))
            .unwrap_err()
            .contains("E_NEAR")
    );
}

#[test]
fn graph_traversal_uses_constraints_and_is_repeatable() {
    let src = r#"board links = rect(40mm,20mm) | layers(2)
rules placement=graph
J = part("TP") | at(2mm,10mm)
K = part("TP") | at(38mm,10mm)
B = part("TP") | auto()
A = part("TP") | auto()
C = part("TP") | auto()
require distance(C.1,K.1) <= 4mm
net W = [A.1,J.1]
net V = [B.1,K.1,C.1]
"#;
    let b = lang::parse(src).unwrap();
    assert_eq!(b.parts[2].id, "C");
    assert!(b.pad("C.1").unwrap().at.d2(Pt(38000, 10000)) <= 4000_i64.pow(2));
    let a = "A = part(\"TP\") | auto()";
    let c = "C = part(\"TP\") | auto()";
    let shuffled = src.replace(&format!("{a}\n{c}"), &format!("{c}\n{a}"));
    assert_eq!(b, lang::parse(&shuffled).unwrap());
    let invalid = src.replacen("auto()", "auto(5mm,50mm,25mm,100mm)", 1);
    assert!(lang::parse(&invalid).unwrap_err().contains("E_AREA"));
    crate::fab::audit(&Snapshot::build(src.into(), None).unwrap().d).unwrap();
}

#[test]
fn graph_demand_distinguishes_parallel_traffic_and_resets() {
    let b = lang::parse(TIGHT).unwrap();
    let mut d = graph::Demand::new(&b, &[(Some("line".into()), vec!["X.1", "A.1"], 0)]);
    d.add(&b.pads);
    let (a, z) = (Pt(2000, 6000), Pt(8000, 6000));
    assert!(d.cost(a, z, 1) > d.cost(Pt(2000, 10000), Pt(8000, 10000), 1));
    d.rebuild(&[]);
    assert_eq!(d.cost(a, z, 1), a.d2(z));
}
