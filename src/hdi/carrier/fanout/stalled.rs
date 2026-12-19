//! Diagnostic on an archived open board. A path found with missing copper
//! is only a hypothesis. The complete copper must still pass Board::verify.
use super::*;

#[test]
fn stalled_signal_is_not_repaired_by_omitting_a_rail() {
    let file = "output/composition-modules/two-face/dual/blocked.json";
    let detail: Value = serde_json::from_slice(&std::fs::read(file).unwrap()).unwrap();
    let s = &detail["design"]["solution"];
    let b = Board::compile(parse(&s["board"]).unwrap(), &library().unwrap()).unwrap();
    let routes: Vec<Run> = parse(&s["routes"]).unwrap();
    let open = b.verify(&routes).unwrap();
    assert_eq!(open, ["NRST"]);
    let net = &open[0];
    let pins = &b.nets[net];
    let per_leg = b.d.budget / (pins.len() - 1);
    let mut legs = Vec::new();
    let world = route::replay(&b, &routes).unwrap();
    for &i in pins {
        let a = &b.pins[i];
        let j = *pins
            .iter()
            .filter(|&&j| j != i)
            .min_by_key(|&&j| a.at.d2(b.pins[j].at))
            .unwrap();
        let mut left = per_leg;
        let found = path(&world, a, Some(&b.pins[j]), false, &mut left).is_some();
        println!(
            "{} -> {} found={found} expanded={}",
            a.id,
            b.pins[j].id,
            per_leg - left
        );
        legs.push((found, per_leg - left, i, j));
    }
    // Try the most constrained exits first. Stop a trial at the first miss.
    legs.sort();
    let mut freed = Vec::new();
    for skip in routes.iter().filter(|r| &r.net != net) {
        let keep: Vec<_> = routes
            .iter()
            .filter(|r| r.net != skip.net && &r.net != net)
            .cloned()
            .collect();
        let w = route::replay(&b, &keep).unwrap();
        if legs.iter().all(|&(_, _, i, j)| {
            let mut left = per_leg;
            path(&w, &b.pins[i], Some(&b.pins[j]), false, &mut left).is_some()
        }) {
            freed.push(skip.net.clone());
        }
    }
    println!("independent exits with one omitted net: {freed:?}");
    assert_eq!(freed, ["GND"]);
    let rail = &freed[0];
    let mut keep: Vec<_> = routes
        .iter()
        .filter(|r| &r.net != rail && &r.net != net)
        .cloned()
        .collect();
    let mut w = route::replay(&b, &keep).unwrap();
    let mut trial = Run {
        net: net.clone(),
        ..Run::default()
    };
    let mut left = b.d.budget;
    let mut used = Set::new();
    for (_, _, i, j) in legs {
        if used.insert((i.min(j), i.max(j))) {
            let branch = path(&w, &b.pins[i], Some(&b.pins[j]), false, &mut left).unwrap();
            w.insert(&branch).unwrap();
            trial.lines.extend(branch.lines);
            trial.vias.extend(branch.vias);
        }
    }
    let original = routes.iter().find(|r| &r.net == rail).unwrap();
    let hits: Vec<_> = original
        .lines
        .iter()
        .enumerate()
        .filter(|&(i, &(x, y, l))| {
            !w.clear(rail, Shape::stroke(x, y, b.trace_width(original, i)), l)
        })
        .map(|(i, _)| i)
        .collect();
    let holes = original.vias.iter().filter(|v| !w.drill(rail, v)).count();
    println!(
        "combined tree expanded={} blocked lines={hits:?} blocked vias={holes}",
        b.d.budget - left
    );
    keep.push(trial);
    keep.push(Run {
        net: rail.clone(),
        ..Run::default()
    });
    assert_eq!(b.verify(&keep).unwrap(), freed);
    *keep.last_mut().unwrap() = original.clone();
    let conflict = b.verify(&keep).unwrap_err();
    println!("restored: {conflict}");
    assert!(conflict.contains("spacing") || conflict.contains("via conflict"));
}
