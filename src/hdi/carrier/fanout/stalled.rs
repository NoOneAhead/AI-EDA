//! Diagnostic on an archived open board. A path found with missing copper
//! is only a hypothesis. The complete copper must still pass Board::verify.
use super::*;

fn archived() -> (Board, Value, Value) {
    let file = "output/composition-modules/two-face/dual/blocked.json";
    let mut detail: Value = serde_json::from_slice(&std::fs::read(file).unwrap()).unwrap();
    let s = detail["design"]["solution"].take();
    let b = Board::compile(parse(&s["board"]).unwrap(), &library().unwrap()).unwrap();
    let mut links = detail["design"]["bypass"].take();
    links
        .as_array_mut()
        .unwrap()
        .extend_from_slice(s["analog_limits"].as_array().unwrap());
    (b, s, links)
}

#[test]
fn stalled_signal_is_not_repaired_by_omitting_a_rail() {
    let (b, s, _) = archived();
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

#[test]
fn joint_repair_preserves_unrelated_copper_and_rechecks_the_whole_board() {
    let (b, mut v, links) = archived();
    let previous: Vec<Run> = parse(&v["routes"]).unwrap();
    let mut history = vec![];
    let mut left = 1;
    joint::repair(&b, &mut v, &links, &mut history, &mut left).unwrap();
    assert_eq!(left, 0);
    assert_eq!(v["ok"], true, "{history:?}");
    assert_eq!(v["connected"], b.nets.len());
    let runs: Vec<Run> = parse(&v["routes"]).unwrap();
    assert!(b.verify(&runs).unwrap().is_empty());
    check_links(&b, &runs, &links).unwrap();
    let note = &history[0];
    let counts: Map<String, usize> = parse(&note["counts"]).unwrap();
    assert_eq!(counts.len(), 2);
    assert!(counts.values().all(|&n| 0 < n && n <= b.d.budget));
    assert_eq!(note["expanded"], counts.values().sum::<usize>());
    for old in previous {
        let new = runs.iter().find(|r| r.net == old.net).unwrap();
        if !counts.contains_key(&old.net) {
            assert!(new == &old);
        } else if old.net == b.d.ground {
            assert!(old.vias.iter().all(|v| new.vias.contains(v)));
            assert!(new.width_um.is_empty());
        }
    }
}

#[test]
fn joint_repair_rolls_back_on_locked_rail_insufficient_budget_and_failed_bypass() {
    let (mut b, original, mut links) = archived();
    let mut v = original.clone();
    let mut history = vec![];
    let mut left = 0;
    joint::repair(&b, &mut v, &links, &mut history, &mut left).unwrap();
    b.d.locked.insert(b.d.ground.clone());
    left = 2;
    joint::repair(&b, &mut v, &links, &mut history, &mut left).unwrap();
    assert_eq!(v, original);
    assert!(history.is_empty());
    assert_eq!(left, 2);
    b.d.locked.remove(&b.d.ground);
    let budget = b.d.budget;
    b.d.budget = 2;
    joint::repair(&b, &mut v, &links, &mut history, &mut left).unwrap();
    assert_eq!(v, original);
    assert_eq!(history[0]["accepted"], false);
    b.d.budget = budget;
    links[0][3] = json!(1);
    joint::repair(&b, &mut v, &links, &mut history, &mut left).unwrap();
    assert_eq!(left, 0);
    assert_eq!(v, original);
    assert_eq!(history[1]["accepted"], false);
    assert!(history[1]["counts"][&b.d.ground].as_u64().unwrap() > 0);
}
