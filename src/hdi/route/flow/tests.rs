use super::*;

#[test]
fn compare_integral_flow_with_exhaustive_cuts() {
    // Include counterflow arcs, unreachable sinks and a path that requires
    // displacing an earlier path.
    let arcs = [
        (0, 2),
        (0, 3),
        (2, 4),
        (2, 5),
        (3, 4),
        (3, 5),
        (4, 1),
        (5, 1),
        (4, 2),
        (5, 3),
    ];
    let mut rerouted = false;
    for mask in 0..1 << arcs.len() {
        let mut g = Graph::new(10_000);
        for _ in 0..4 {
            g.node();
        }
        for (j, &(a, b)) in arcs.iter().enumerate() {
            if mask & (1 << j) != 0 {
                g.link(a, b);
            }
        }
        g.assign();
        let flow = g.edges[0].iter().filter(|e| !e.available).count();
        let cut = (0..16)
            .map(|v| {
                let left = |i: usize| ((v << 2) | 1) & (1 << i) != 0;
                arcs.iter()
                    .enumerate()
                    .filter(|&(j, &(a, b))| mask & (1 << j) != 0 && left(a) && !left(b))
                    .count()
            })
            .min()
            .unwrap();
        assert_eq!(flow, cut, "mask {mask}");
        assert!(g.work < g.limit);
        rerouted |= g.reroutes > 0;
    }
    assert!(rerouted);
}

#[test]
fn interruptions_are_transactional() {
    for limit in 0..80 {
        let mut g = Graph::new(limit);
        for _ in 0..4 {
            g.node();
        }
        for (a, z) in [(0, 2), (0, 3), (2, 4), (2, 5), (3, 4), (4, 1), (5, 1)] {
            g.link(a, z);
        }
        g.assign();
        assert!(g.work <= limit);
        for edges in &g.edges[2..] {
            let available = edges.iter().filter(|e| e.available).count();
            let outgoing = edges.iter().filter(|e| e.forward).count();
            assert_eq!(available, outgoing);
        }
    }
}

#[test]
#[ignore = "requires frozen decks from experiments/routing_029.py prepare"]
fn legacy_gate_ablation() {
    let lib = library().unwrap();
    let data = fs::read_to_string("build/s29/ablation-input.json").unwrap();
    let requests: Vec<Value> = serde_json::from_str(&data).unwrap();
    assert!(!requests.is_empty());
    let mut report = vec![];
    for q in requests {
        let b = Board::compile(parse(&q["board"]).unwrap(), &lib).unwrap();
        assert!(
            b.d.budget > 0
                && b.nets
                    .iter()
                    .all(|(k, p)| p.len() == 1 && b.d.probes.contains(k))
        );
        let cap = b.nets.len() * b.d.budget;
        let mut trials = vec![];
        for cutoff in [12, usize::MAX] {
            let r = legacy(&b, &[], &Set::new(), cutoff, cap).unwrap();
            assert_eq!(b.verify(&r.runs).unwrap(), r.open);
            assert!(r.stats.expanded <= cap);
            trials.push(
                json!({"gate":(cutoff!=usize::MAX).then_some(cutoff),"expanded":r.stats.expanded,
                "rip_wins":r.stats.ripped,"search_us":r.us,"open":r.open}),
            );
        }
        report.push(
            json!({"key":b.key,"budget":b.d.budget,"nets":b.nets.len(),"cap":cap,"trials":trials}),
        )
    }
    fs::write(
        "build/s29/ablation-result.json",
        serde_json::to_vec(&report).unwrap(),
    )
    .unwrap();
}
