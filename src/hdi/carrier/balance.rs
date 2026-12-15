//! Resistive feed ordering on common planes. Preserve all bypass pads and
//! their direct paths. Consider only removable dead-end links to plane taps.
use super::*;
use physics::rail::envelope::differences;

type Order = Set<(String, String)>;

pub(super) fn orders(config: &Value, groups: &Value) -> Res<Order> {
    if groups.is_null() {
        return Ok(Set::new());
    }
    let pairs: Map<String, [String; 2]> = parse(&groups["pairs"])?;
    let ranges = config["pin_feed_range_v"]
        .as_object()
        .ok_or("E_ORDER voltage ranges")?;
    let mut order = Set::new();
    for (bank, pins) in &pairs {
        if let Some(reference) = ranges.get(bank).and_then(|row| row[0].as_str()) {
            let n = order.len();
            for (peer, lower) in &pairs {
                if peer == reference
                    || peer
                        .strip_prefix(reference)
                        .and_then(|x| x.strip_prefix('_'))
                        .is_some_and(|s| s.parse::<u32>().is_ok())
                {
                    require(pins[0] != lower[0], "self reference")?;
                    order.insert((pins[0].clone(), lower[0].clone()));
                }
            }
            require(order.len() > n, "unresolved ordering reference")?;
        }
    }
    Ok(order)
}

pub(super) fn taps(r: &Run, at: Pt) -> Vec<(usize, usize)> {
    r.lines
        .iter()
        .enumerate()
        .filter_map(|(i, &(a, z, l))| {
            let end = if a == at {
                z
            } else if z == at {
                a
            } else {
                return None;
            };
            let via = r
                .vias
                .iter()
                .position(|v| v.at == end && v.layers().contains(&l))?;
            if r.probe.is_some_and(|(p, _)| p == end)
                || r.lines
                    .iter()
                    .filter(|(p, q, _)| *p == end || *q == end)
                    .count()
                    != 1
            {
                return None;
            }
            Some((i, via))
        })
        .collect()
}

pub(super) fn remove(r: &Run, taps: &[(usize, usize)], mask: usize) -> Run {
    let (lines, vias): (Vec<_>, Vec<_>) = taps
        .iter()
        .enumerate()
        .filter_map(|(n, &pair)| (mask & (1 << n) != 0).then_some(pair))
        .unzip();
    let mut out = seams::replace(r, &lines, &[]);
    out.vias = r
        .vias
        .iter()
        .enumerate()
        .filter(|(i, _)| !vias.contains(i))
        .map(|(_, v)| v.clone())
        .collect();
    out
}
fn score(reports: &[Value]) -> Res<f64> {
    let mut min = f64::INFINITY;
    for r in reports {
        min = min.min(number(r, "minimum_uv")?);
    }
    require(min.is_finite(), "ordered voltage")?;
    Ok(min)
}

pub(super) fn search(
    b: &Board,
    runs: &mut [Run],
    bypass: &Value,
    evidence: &Value,
    cases: &[Value],
) -> V {
    let pairs = orders(
        &evidence["source"]["controller"],
        &evidence["supply_groups"],
    )?;
    if pairs.is_empty() {
        return Ok(Value::Null);
    }
    let pin = |key: &str| b.pins.iter().find(|p| p.id == key).ok_or("E_ORDER pin");
    let net = &pin(&pairs.first().unwrap().0)?.net;
    let index = runs
        .iter()
        .position(|r| r.net == *net)
        .ok_or("E_ORDER feed")?;
    let r = &runs[index];
    let evaluate = |candidate: &[Run]| {
        [500, 400]
            .into_iter()
            .map(|h| differences(b, candidate, net, &pairs, cases, h))
            .collect::<Res<Vec<_>>>()
    };
    let base = evaluate(runs)?;
    let mut best = score(&base)?;
    let mut record = json!({"before":base,"before_sha256":hash(&json!(runs).to_string()),"attempts":[],
        "scope":"Signed fixed-temperature DC port ordering for sampled excitation only. Transient, startup, arbitrary current splits, AC impedance and tolerances not guaranteed."});
    if best >= 0. {
        return Ok(record);
    }
    let rules: Vec<(String, String, i32, i32)> = parse(bypass)?;
    let mut chosen = None;
    let mut trials = vec![];
    for (_, lead) in &pairs {
        let mut eligible = vec![];
        for (cap, target, _, _) in &rules {
            if target == lead {
                let point = pin(cap)?;
                require(point.net == *net, "unrelated bypass feed")?;
                eligible.extend(taps(r, point.at));
            }
        }
        eligible.sort_unstable();
        eligible.dedup();
        if !(2..=5).contains(&eligible.len()) {
            continue;
        }
        for mask in 1..(1usize << eligible.len()) - 1 {
            if trials.len() >= 24 {
                break;
            }
            let mut alt = runs.to_vec();
            alt[index] = remove(r, &eligible, mask);
            let vias: Vec<_> = eligible
                .iter()
                .enumerate()
                .filter_map(|(i, &(_, v))| (mask & (1 << i) != 0).then_some(r.vias[v].at))
                .collect();
            let mut trial =
                json!({"lead":lead,"removed":vias,"route_sha256":hash(&json!(alt).to_string())});
            let result = check_links(b, &alt, bypass).and_then(|_| evaluate(&alt));
            match result {
                Err(e) => trial["error"] = json!(e),
                Ok(reports) => {
                    let min = score(&reports)?;
                    trial["after"] = json!(reports);
                    if min >= 0. && min > best {
                        best = min;
                        chosen = Some((trials.len(), alt.swap_remove(index)));
                    }
                }
            }
            trials.push(trial);
        }
    }
    if let Some((i, run)) = chosen {
        runs[index] = run;
        record["selected"] = json!(i);
    }
    record["attempts"] = json!(trials);
    Ok(record)
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn bank_matching_uses_exact_names_and_numbered_siblings() {
        let config = json!({"pin_feed_range_v":{"A":["B",3.6]}});
        let groups = json!({"pairs":{"A":["a","g"],"B_2":["b","g"],"B_5":["c","g"],"B_IO":["d","g"],"B2":["e","g"]}});
        assert_eq!(
            orders(&config, &groups).unwrap(),
            Set::from([("a".into(), "b".into()), ("a".into(), "c".into())])
        );
        assert!(orders(&config, &json!({"pairs":{"A":["a","g"]}})).is_err());
    }
}
