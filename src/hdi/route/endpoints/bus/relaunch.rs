//! A trunk with two fixed launches can use most of its work retrying the
//! same blocked entry. Keep part of that net's allowance to reselect both
//! terminals on the actual copper after exchanges. Do not borrow board work.
use super::*;

pub(super) fn reserve(m: &mut Meter, open: &[String]) {
    for k in open {
        if m.array_radius.contains_key(k)
            && m.spent.get(k).copied().unwrap_or_default() >= m.per_net.div_ceil(2)
        {
            let keep = m.left(k).min(m.per_net / 3);
            if keep > 0 {
                m.held.insert(k.clone(), keep);
            }
        }
    }
}

// Place both surface legs in a scratch world. Neither a shared marker nor
// a partial leg becomes real copper when a search or a board check fails.
fn attempt(
    w: &mut World,
    m: &mut Meter,
    k: &str,
    layer: usize,
    reach: i32,
    log: &mut Vec<Value>,
) -> Option<Run> {
    let b = w.b;
    let mut route = Run {
        net: k.into(),
        ..Default::default()
    };
    for &i in &b.nets[k] {
        let pin = &b.pins[i];
        let limit = m.left(k).min(1400);
        let mut free = limit;
        let leg = breakout(w, pin, None, &mut free, false, true);
        m.spend(k, limit - free);
        log.push(json!({"pin":pin.id,"work":limit-free,"at":leg.as_ref().and_then(|r|r.vias.first()).map(|v|v.at)}));
        let leg = leg?;
        w.insert(&leg).ok()?;
        route.lines.extend(leg.lines);
        route.vias.extend(leg.vias);
    }
    let [a, z] = route.vias.as_slice() else {
        return None;
    };
    let path = cluster::search_grid(
        w,
        k,
        [a.at, z.at],
        &[layer],
        m,
        Some((layer, layer)),
        Some(cluster::Grid::Detour(reach)),
    )?;
    if !path.vias.is_empty() {
        return None;
    }
    route.lines.extend(path.lines);
    Some(route)
}

pub(super) fn run(
    b: &Board,
    m: &mut Meter,
    runs: &mut Vec<Run>,
    open: &mut Vec<String>,
    layer: usize,
    history: &mut Vec<Value>,
) -> Res<()> {
    let held = std::mem::take(&mut m.held);
    let start = m.work;
    let mut events = vec![];
    for k in held.keys() {
        if m.left(k) == 0 || !open.contains(k) || runs.iter().any(|r| r.net == *k) {
            continue;
        }
        let mut w = replay(b, runs)?;
        let before = m.work;
        let prior = m.spent[k];
        let (probes, sites) = guard_shared(&mut w, open, k, m);
        let mut legs = vec![];
        let reach = m.array_radius[k].saturating_mul(2);
        let candidate = attempt(&mut w, m, k, layer, reach, &mut legs);
        let mut accepted = None;
        if let Some(r) = candidate
            && let Ok(length) = b.flight_length(&r)
        {
            runs.push(r);
            if let Ok(left) = b.verify(runs)
                && !left.contains(k)
                && left.iter().all(|n| open.contains(n))
            {
                *open = left;
                accepted = Some(length);
            } else {
                runs.pop();
            }
        }
        events.push(json!({"net":k,"prior":prior,"shared_probes":probes,"shared_sites":sites,"legs":legs,"reach_um":reach,"work":m.work-before,"length_um":accepted,"accepted":accepted.is_some()}));
    }
    history.push(
        json!({"relaunch":events,"held":held,"layer":layer,"expanded":m.work,"cost":m.work-start}),
    );
    Ok(())
}

// Only this scratch world sees these barrels. Protect contested drill
// sites while rerouting. No fanout or actual access is assumed.
pub(super) fn guard_shared(
    w: &mut World,
    open: &[String],
    k: &str,
    m: &mut Meter,
) -> (usize, Vec<Pt>) {
    let b = w.b;
    let half =
        b.d.coupled
            .iter()
            .find_map(|v| v.via_pitch_um)
            .unwrap_or(4 * b.d.grid)
            / 2;
    let mut sites = Map::<Pt, Set<&str>>::new();
    for n in open.iter().filter(|n| m.array_radius.contains_key(*n)) {
        for i in &b.nets[n] {
            let at = b.pins[*i].at;
            for dx in [-3, -1, 1, 3] {
                for dy in [-3, -1, 1, 3] {
                    sites
                        .entry(at.plus(Pt(dx * half, dy * half)))
                        .or_default()
                        .insert(n);
                }
            }
        }
    }
    let mut targets = sites
        .into_iter()
        .filter(|(_, ns)| ns.len() > 1)
        .collect::<Vec<_>>();
    targets.sort_by_key(|(_, owners)| Reverse(owners.len()));
    let mut kept = vec![];
    let before = m.work;
    for (at, owners) in targets {
        if m.left(k) == 0 {
            break;
        }
        m.spend(k, 1);
        let v = b.via(at, None);
        if b.validate(&v).is_err() {
            continue;
        }
        let net = owners
            .into_iter()
            // The marker must obstruct the entrant even when it shares this site.
            .filter(|&n| n != k)
            .max_by_key(|n| b.spacing(n))
            .unwrap()
            .to_owned();
        let marker = Run {
            net,
            vias: vec![v],
            ..Run::default()
        };
        if w.insert(&marker).is_ok() {
            kept.push(at);
        }
    }
    (m.work - before, kept)
}

#[test]
fn relaunch_holds_only_used_array_allowances() {
    let mut m = meter(42, 15);
    let keys: Vec<_> = ["late", "early", "outside", "full"]
        .map(str::to_owned)
        .into();
    for k in ["late", "early", "full"] {
        m.array_radius.insert(k.into(), 1000);
    }
    for (k, spent) in keys.iter().zip([8, 7, 8, 15]) {
        m.spend(k, spent);
    }
    reserve(&mut m, &keys);
    // A hold limits one net. It never adds to the four remaining board units.
    assert_eq!(m.held, Map::from([("late".into(), 4)]));
    assert_eq!(m.work, 38);
    assert_eq!(m.left("late"), 3);
    assert_eq!(m.left("early"), 4);
    assert_eq!(m.left("outside"), 4);
    m.spend("late", 3);
    assert_eq!(m.left("late"), 0);
    m.held.clear();
    assert_eq!(m.left("late"), 1);
    m.spend("late", 1);
    assert_eq!(m.work, 42);
    assert_eq!(m.spent["late"], 12);
    assert!(keys.iter().all(|k| m.left(k) == 0));
}
