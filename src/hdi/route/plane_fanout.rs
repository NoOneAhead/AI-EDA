//! Optional constrained matching on an exact square mechanical array.
//! Keep a distinct radial trace per terminal even when two rail pins use
//! the same through barrel. Never enter this path for signal pairs.
use super::*;

pub(super) type Charge<'a> = dyn FnMut(&str, usize) -> bool + 'a;

fn cofeed(rails: &Set<String>, p: &Pin, q: &Pin) -> bool {
    // No diagonal pairs, groups of three, control inputs or return sharing.
    let adjacent = (p.at.0 == q.at.0) != (p.at.1 == q.at.1);
    adjacent
        && p.array
        && q.array
        && p.l == q.l
        && p.net == q.net
        && rails.contains(&p.net)
        && p.name == q.name
        && !p.name.is_empty()
        && p.role == q.role
        && p.role == "power"
        && p.id.rsplit_once('.').is_some_and(|(body, _)| {
            q.id.rsplit_once('.')
                .is_some_and(|(other, _)| body == other)
        })
}

fn conflict(b: &Board, p: &Pin, x: &Via, q: &Pin, y: &Via) -> bool {
    if x.at == y.at {
        return !cofeed(&b.d.rules.plane_fanout, p, q);
    }
    if !b.compatible(x, y)
        || b.d
            .planes
            .iter()
            .any(|(&l, net)| !b.web_clear(l, net, &p.net, x, &q.net, y))
    {
        return true;
    }
    if p.net == q.net {
        return false;
    }
    let shapes = |pin: &Pin, v: &Via| {
        [
            Shape::circle(v.at, v.land),
            Shape::stroke(pin.at, v.at, b.width(&pin.net)),
        ]
    };
    let gap = b.spacing(&p.net).max(b.spacing(&q.net));
    shapes(p, x)
        .iter()
        .any(|a| shapes(q, y).iter().any(|z| a.too_close(*z, gap)))
}

struct Row<'a> {
    index: usize,
    pin: &'a Pin,
    sites: &'a [Pt],
    // Each entry excludes some of another pin's (at most four) choices.
    // The last mask is the same coordinate and only applies if slots run out.
    bans: Vec<Vec<(usize, u8, u8)>>,
}

// A budget stop is distinct from proving that no matching exists.
// Never start a higher sharing tier after an incomplete search.
fn visit(
    rows: &[Row<'_>],
    domains: &[u8],
    selected: &mut [Option<Pt>],
    left: usize,
    fuel: &mut usize,
    charge: &mut Charge<'_>,
) -> Option<bool> {
    let Some(i) = (0..rows.len())
        .filter(|&i| selected[i].is_none())
        .min_by_key(|&i| {
            (
                domains[i].count_ones(),
                Reverse(rows[i].bans.iter().map(Vec::len).sum::<usize>()),
                &rows[i].pin.id,
            )
        })
    else {
        return Some(true);
    };
    let r = &rows[i];
    for (j, &at) in r.sites.iter().enumerate() {
        if domains[i] & (1 << j) == 0 {
            continue;
        }
        *fuel = fuel.checked_sub(1)?;
        charge(&r.pin.net, 1).then_some(())?;
        let used = selected.iter().filter(|&&p| p == Some(at)).count();
        if used > 1 || used > left {
            continue;
        }
        let mut next = domains.to_vec();
        let remaining = left - used;
        if r.bans[j].iter().any(|&(k, forbid, shared)| {
            if selected[k].is_some() {
                return false;
            }
            next[k] &= !(forbid | if remaining == 0 { shared } else { 0 });
            next[k] == 0
        }) {
            continue;
        }
        selected[i] = Some(at);
        if visit(rows, &next, selected, remaining, fuel, charge)? {
            return Some(true);
        }
        selected[i] = None;
    }
    Some(false)
}

pub(super) fn recover(
    b: &Board,
    choices: &Map<usize, Vec<Pt>>,
    half: i32,
    charge: &mut Charge<'_>,
) -> Option<Map<usize, Run>> {
    // Only the original lattice candidates already admitted by World are legal.
    if choices.len() > 64
        || half <= 0
        || choices.iter().any(|(&i, sites)| {
            let p = &b.pins[i];
            !(1..=4).contains(&sites.len())
                || sites.iter().any(|&a| {
                    let d = p.at.minus(a);
                    d.0.abs() != half || d.1.abs() != half
                })
        })
    {
        return None;
    }
    let mut rows = Vec::new();
    for (&i, sites) in choices {
        let p = &b.pins[i];
        let mut bans = Vec::new();
        for &at in sites {
            let v = b.via(at, None);
            let mut peers = Vec::new();
            for (j, (&k, other)) in choices.iter().enumerate() {
                if i == k {
                    continue;
                }
                // Count all directed checks before evaluating them.
                charge(&p.net, other.len()).then_some(())?;
                let (mut forbid, mut shared) = (0u8, 0u8);
                for (bit, &z) in other.iter().enumerate() {
                    if conflict(b, p, &v, &b.pins[k], &b.via(z, None)) {
                        forbid |= 1 << bit;
                    } else if at == z {
                        shared |= 1 << bit;
                    }
                }
                if forbid | shared != 0 {
                    peers.push((j, forbid, shared));
                }
            }
            bans.push(peers);
        }
        rows.push(Row {
            index: i,
            pin: p,
            sites,
            bans,
        });
    }
    let domains: Vec<u8> = rows.iter().map(|row| (1 << row.sites.len()) - 1).collect();
    let mut selected = vec![None; rows.len()];
    let mut fuel = 16_384;
    for limit in 0..=rows.len() / 2 {
        if !visit(&rows, &domains, &mut selected, limit, &mut fuel, charge)? {
            continue;
        }
        let mut drilled = Set::new();
        let mut plan = Map::new();
        for (row, &at) in rows.iter().zip(&selected) {
            let p = row.pin;
            let at = at?;
            let mut run = Run {
                net: p.net.clone(),
                lines: vec![(p.at, at, p.l)],
                ..Run::default()
            };
            if drilled.insert(at) {
                run.vias.push(b.via(at, None));
            }
            plan.insert(row.index, run);
        }
        return Some(plan);
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    fn pin(id: &str, x: i32, y: i32) -> Pin {
        Pin {
            id: id.into(),
            name: "rail".into(),
            role: "power".into(),
            net: "p".into(),
            at: Pt(x, y),
            l: 1,
            land: None,
            array: true,
        }
    }
    #[test]
    fn adjacent_supply_only() {
        let rails = Set::from(["p".to_string()]);
        let p = pin("Q.A", 0, 0);
        let q = pin("Q.B", 0, 800);
        assert!(cofeed(&rails, &p, &q));
        assert!(!cofeed(&Set::new(), &p, &q));
        for other in [
            pin("Q.C", 800, 800),
            pin("R.B", 0, 800),
            Pin {
                name: "other".into(),
                ..q.clone()
            },
            Pin { l: 8, ..q.clone() },
            Pin {
                net: "return".into(),
                ..q.clone()
            },
            Pin {
                array: false,
                ..q.clone()
            },
            Pin {
                role: "input".into(),
                ..q.clone()
            },
        ] {
            assert!(!cofeed(&rails, &p, &other));
        }
    }
    #[test]
    fn bounded_matching() {
        let (p, q) = (pin("X.A", 0, 0), pin("X.B", 0, 600));
        let a = Pt(300, 300);
        let mut rows = [
            Row {
                index: 0,
                pin: &p,
                sites: &[a],
                bans: vec![vec![(1, 0, 1)]],
            },
            Row {
                index: 1,
                pin: &q,
                sites: &[a],
                bans: vec![vec![(0, 0, 1)]],
            },
        ];
        let run = |rows: &[Row<'_>], slots, mut limit| {
            let mut chosen = [None, None];
            visit(
                rows,
                &[1, 1],
                &mut chosen,
                slots,
                &mut limit,
                &mut |_, _| true,
            )
        };
        assert_eq!(run(&rows, 0, 10), Some(false));
        assert_eq!(run(&rows, 1, 1), None);
        assert_eq!(run(&rows, 1, 2), Some(true));
        rows[0].bans[0] = vec![(1, 1, 0)];
        rows[1].bans[0] = vec![(0, 1, 0)];
        assert_eq!(run(&rows, 1, 10), Some(false));
    }
    #[test]
    fn old_rules_roundtrip_without_opt_in_keys() {
        let r = rules::Rules::default();
        let v = serde_json::to_value(&r).unwrap();
        assert!(r.empty() && v.get("plane_fanout").is_none() && v.get("plane_web_um").is_none());
        let enabled: rules::Rules =
            parse(&json!({"plane_fanout":["supply"],"plane_web_um":120})).unwrap();
        assert!(!enabled.empty() && enabled.plane_fanout.contains("supply"));
    }
    // A small rectangular lattice. Two live supplies at the centre have
    // four initially legal corners each. Bottom keep-outs either separate
    // their choices or force one common site. No predetermined fan data.
    fn fixture(only_one: bool) -> (Value, Value) {
        let mut lib: Value =
            serde_json::from_str(include_str!("../../../library/hdi/parts23.json")).unwrap();
        let mut sites = vec![];
        for (j, row) in ["A", "B", "C"].iter().enumerate() {
            for i in 1..=4 {
                let id = format!("{row}{i}");
                let (name, role) = match id.as_str() {
                    "B2" | "B3" => ("VDD", "power"),
                    "A1" | "C1" => ("DC", "source"),
                    "C4" => ("return", "ground"),
                    _ => ("nc", "unused"),
                };
                sites.push(json!([
                    id,
                    name,
                    role,
                    [i * 800 - 2000, j as i32 * 800 - 800],
                    "ball"
                ]));
            }
        }
        lib["lattice"] = json!({"kind":"BGA","body":[3200,2400],"height":900,"court":200,"tolerance":40,
            "source":{"type":"synthetic"},"sites":sites,"lands":{"ball":{"size":[400,400],"mask":[500,500],"paste":[400,400]}}});
        let mut exclusion = vec![];
        for x in [5200, 6000, 6800] {
            for y in [5600, 6400] {
                if if only_one {
                    (x, y) != (6000, 5600)
                } else {
                    x == 6000
                } {
                    exclusion.push(json!([8, [x, y], [100, 100]]));
                }
            }
        }
        let deck = json!({
            "size":[12000,12000],"line":120,"grid":100,"gap":140,"budget":2000,
            "copper":vec![35;8],"dielectric":[140,200,255,200,255,200,140],
            "through_um":[250,210,450],"min_finished_um":200,"process":"ML23",
            "planes":{"2":"ref","7":"p"},"ground":"ref",
            "parts":[{"id":"X","mpn":"lattice","at":[6000,6000],"bind":{"A1":"p","B2":"p","B3":"p","C1":"ref","C4":"ref"}}],
            "rules":{"plane_fanout":["p"],"plane_web_um":100,"exclusion":exclusion}
        });
        (deck, json!({"entries":lib}))
    }

    fn board(only_one: bool) -> Board {
        let (deck, lib) = fixture(only_one);
        Board::compile(parse(&deck).unwrap(), &lib).unwrap()
    }

    #[test]
    fn same_plane_shares_one_barrel_only_if_needed() {
        for congested in [false, true] {
            let b = board(congested);
            let baseline = fanout(&b, true).unwrap();
            let mut work = 0;
            let mut pay = |_: &str, n: usize| {
                work += n;
                true
            };
            let plan = fanout_around(&b, true, &[], &Set::new(), Some(&mut pay)).unwrap();
            assert_eq!(work > 0, congested);
            assert_eq!(plan.len(), 2);
            assert_eq!(plan.values().map(|r| r.lines.len()).sum::<usize>(), 2);
            assert_eq!(
                plan.values().map(|r| r.vias.len()).sum::<usize>(),
                if congested { 1 } else { 2 }
            );
            if !congested {
                assert!(plan == baseline);
                continue;
            }
            assert_eq!(baseline.len(), 1);
            let via = plan.values().find_map(|r| r.vias.first()).unwrap();
            assert_eq!(
                (via.tool, via.finished, via.land, via.anti),
                (250, 210, 450, 730)
            );
            assert!(
                plan.iter()
                    .all(|(&i, r)| r.lines == [(b.pins[i].at, via.at, 1)])
            );
            // A stopped search cannot leave an unconnected, line-only fan.
            let stopped =
                fanout_around(&b, true, &[], &Set::new(), Some(&mut |_, _| false)).unwrap();
            assert!(stopped == baseline);
            let solved = endpoints::solve(&b, &[], &Set::new(), Some(1000), false).unwrap();
            assert!(solved.stats.expanded <= 1000);
            assert!(b.verify(&solved.runs).unwrap().is_empty());
            let mut broken = solved.runs;
            let rail = broken.iter_mut().find(|r| r.net == "p").unwrap();
            assert_eq!(rail.vias.iter().filter(|v| v.at == via.at).count(), 1);
            rail.vias.retain(|v| v.at != via.at);
            assert!(b.verify(&broken).unwrap().iter().any(|name| name == "p"));
        }
    }

    #[test]
    fn a_plane_neck_conflict_is_reassigned_before_sharing() {
        let (mut input, lib) = fixture(false);
        input["rules"]["exclusion"] = json!([]);
        let b = Board::compile(parse(&input).unwrap(), &lib).unwrap();
        // The two closest distinct sites are 800 apart, leaving only 70
        // between 730 antipads. A different pair permits two legal barrels.
        assert_eq!(fanout(&b, true).unwrap().len(), 1);
        let plan = fanout_around(&b, true, &[], &Set::new(), Some(&mut |_, _| true)).unwrap();
        assert_eq!(plan.len(), 2);
        assert!(
            plan.values()
                .all(|r| r.vias.len() == 1 && r.lines.len() == 1)
        );
    }

    #[test]
    fn supply_policy_requires_a_real_plane_and_an_explicit_drill() {
        let (input, lib) = fixture(true);
        for (path, value) in [
            ("/rules/plane_fanout", json!(["ref"])),
            ("/rules/plane_fanout", json!(["absent"])),
            ("/rules/plane_web_um", json!(0)),
            ("/rules/plane_web_um", json!(85)),
            ("/rules/plane_web_um", json!(5001)),
            ("/through_um", Value::Null),
            ("/planes", json!({"2":"ref"})),
        ] {
            let mut q = input.clone();
            *q.pointer_mut(path).unwrap() = value;
            assert!(Board::compile(parse(&q).unwrap(), &lib).is_err(), "{path}");
        }
        let mut default = input;
        default["rules"]
            .as_object_mut()
            .unwrap()
            .remove("plane_fanout");
        let b = Board::compile(parse(&default).unwrap(), &lib).unwrap();
        let no_merge = fanout_around(&b, true, &[], &Set::new(), Some(&mut |_, _| true)).unwrap();
        assert!(fanout(&b, true).unwrap() == no_merge);
    }

    #[test]
    fn independent_drill_and_plane_boundaries() {
        let mut b = board(false);
        let a = b.via(Pt(2500, 2200), None);
        let hole = |x| b.via(Pt(2500 + x, 2200), None);
        let at_limit = hole(a.anti + 100);
        let short = hole(a.anti + 99);
        assert!(b.compatible(&a, &short));
        assert!(!b.web_clear(2, "ref", "p", &a, "p", &short));
        assert!(b.web_clear(2, "ref", "p", &a, "p", &at_limit));
        assert!(b.web_clear(2, "ref", "ref", &a, "p", &short));
        let mut w = World::new(&b).unwrap();
        w.insert(&Run {
            net: "p".to_string(),
            vias: vec![a.clone()],
            ..Run::default()
        })
        .unwrap();
        assert!(w.drill("p", &at_limit) && !w.drill("p", &short));
        // Anti-pad growth on a different, previously indexed hole must
        // not evade the broad phase when its copper pad is in another bin.
        let mut large = a.clone();
        large.anti += 2400;
        let mut wide = World::new(&b).unwrap();
        wide.insert(&Run {
            net: "p".to_string(),
            vias: vec![large],
            ..Run::default()
        })
        .unwrap();
        assert!(!wide.drill("p", &hole(a.anti + 100 + 1200 - 1)));
        b.d.rules.drill_reserve_um = Some(401);
        assert!(!b.compatible(&a, &at_limit));
        assert!(b.web_clear(2, "ref", "p", &a, "p", &at_limit));
    }
    fn tight_array() -> Board {
        let (mut input, lib) = fixture(false);
        input["rules"]["exclusion"] = json!([]);
        input["rules"]["through_opening_um"] = json!(500);
        input["rules"]["mask_dam_um"] = json!(100);
        input["through_um"] = json!([350, 250, 600]);
        Board::compile(parse(&input).unwrap(), &lib).unwrap()
    }

    #[test]
    fn expansion_replay_is_physical_and_limited() {
        use crate::hdi::route::flow::perimeter::{fan, rows};
        let b = tight_array();
        let count = b
            .pins
            .iter()
            .filter(|p| p.array && !p.net.is_empty())
            .count();
        for cap in [0, 1, 2] {
            if let Some((used, parts)) = fan(&b, cap) {
                assert!(used <= cap && parts.len() < count);
            }
        }
        let (used, ports) = fan(&b, b.d.budget).unwrap();
        assert!(used > 0 && used <= b.d.budget);
        assert_eq!(count, ports.len());
        let mut accepted = None;
        for phase in 0..16 {
            let Some(rows) = rows(&b, &ports, phase) else {
                continue;
            };
            let mut w = World::new(&b).unwrap();
            if rows.values().all(|r| w.insert(r).is_ok()) {
                accepted = Some(rows);
                break;
            }
        }
        let rows = accepted.expect("unobstructed lattice must have a phase");
        assert_eq!(rows.len(), count);
        let mut combined: Map<String, Run> = Map::new();
        for (i, r) in rows {
            assert_eq!(r.net, b.pins[i].net);
            assert_eq!(r.vias.len(), 1);
            assert_eq!(r.lines.first().unwrap().0, b.pins[i].at);
            assert!(r.lines.windows(2).all(|a| a[0].1 == a[1].0));
            assert_eq!(r.lines.last().unwrap().1, r.vias[0].at);
            let wire = combined.entry(r.net.clone()).or_insert_with(|| Run {
                net: r.net.clone(),
                ..Run::default()
            });
            wire.lines.extend(r.lines);
            wire.vias.extend(r.vias);
        }
        let mut runs = combined.into_values().collect::<Vec<_>>();
        assert!(b.verify(&runs).unwrap().is_empty());
        // A drill on a ball is not a valid alternate path. Preserve all other copper.
        runs[0].vias[0].at = runs[0].lines[0].0;
        assert!(b.verify(&runs).is_err());
    }

    #[test]
    fn cheap_copper_fit_and_irregular_points_skip_the_dense_array_solver() {
        use crate::hdi::route::flow::perimeter::fan;
        let ordinary = board(false);
        assert!(fan(&ordinary, ordinary.d.budget).is_none());
        let mut b = tight_array();
        let unused = b
            .pins
            .iter_mut()
            .find(|p| p.array && p.net.is_empty())
            .unwrap();
        unused.at.0 += 1;
        assert!(fan(&b, b.d.budget).is_none());
    }

    #[test]
    fn charged_first_phase_is_not_discarded_at_budget_boundary() {
        use crate::hdi::route::{
            endpoints,
            flow::perimeter::{fan, rows},
        };
        let b = tight_array();
        let (spent, taps) = fan(&b, b.d.budget).unwrap();
        let phase = (0..16)
            .find(|&p| {
                rows(&b, &taps, p).is_some_and(|r| {
                    let mut w = World::new(&b).unwrap();
                    r.values().all(|x| w.insert(x).is_ok())
                })
            })
            .unwrap();
        let cap = spent + (1 + phase) * taps.len();
        let result = endpoints::solve(&b, &[], &Set::new(), Some(cap), true).unwrap();
        assert!(b.verify(&result.runs).unwrap().is_empty());
        assert_eq!(result.stats.expanded, cap);
        assert_eq!(result.diagnostic["access"], json!(cap));
        let by_net = result.diagnostic["work"].as_object().unwrap();
        assert_eq!(
            by_net
                .values()
                .map(|n| n.as_u64().unwrap() as usize)
                .sum::<usize>(),
            cap
        );
    }
}
