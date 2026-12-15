//! Candidate feed trees. The sensitive port receives power first, then
//! a common connection descends to the rest of the supply plane.
use super::*;
use physics::rail::envelope::differences;
type PairSet = Set<(String, String)>;

fn split(rows: &[Value], source: &str, targets: &Set<String>) -> V {
    let mut details = Vec::new();
    let cuts: Vec<_> = rows.iter().map(|g| g["cut"].clone()).collect();
    let mut fraction = 1.0f64;
    let mut margin = f64::INFINITY;
    for grid in rows {
        let m = number(grid, "minimum_uv")?;
        margin = margin.min(m);
        for r in grid["transfer"].as_array().ok_or("no transfer")? {
            let v: Map<String, f64> = parse(&r["volts_per_amp"])?;
            let origin = *v.get(source).ok_or("unmodelled source")?;
            let mut low = f64::INFINITY;
            let mut rest = f64::INFINITY;
            require(targets.iter().all(|x| v.contains_key(x)), "missing bank")?;
            for (p, val) in &v {
                let uv_ma = 1000.0 * (origin - val);
                if targets.contains(p) {
                    low = low.min(uv_ma);
                } else if p != source {
                    rest = rest.min(uv_ma);
                }
            }
            require(low.is_finite() && rest.is_finite(), "no partition")?;
            // Negative values indicate infeasible even for all current
            // restricted to the required downstream ports.
            let allowed = if low < 0.0 {
                -1.0
            } else if rest >= 0.0 {
                1.0
            } else {
                low / (low - rest)
            };
            fraction = fraction.min(allowed);
            details.push(
                json!({"higher":r["higher"],"lower":r["lower"],"pitch_um":grid["pitch_um"],
                "required_uv_per_ma":low,"other_uv_per_ma":rest,"other_fraction":allowed}),
            );
        }
    }
    require(!details.is_empty(), "no voltage comparison")?;
    Ok(json!({"rows":details,"cuts":cuts,"minimum_uv":margin,"other_fraction":fraction}))
}

fn wire(
    b: &Board,
    runs: &[Run],
    start: &Pin,
    end: &Pin,
    remaining: &mut usize,
    common_land: bool,
) -> Res<Run> {
    let mut world = World::new(b)?;
    for r in runs {
        world.insert(r)?;
    }
    // Other same-net branches are obstacles. Keep the two endpoint
    // lands and the direct bypass connection of each available.
    for m in &mut world.marks {
        if m.l == 1
            && m.k == start.net
            && ![start, end].iter().any(|p| {
                // Two launch traces may overlap a shared land without
                // covering its centre. Treat them as one endpoint
                // only on that land, never on a via or another pad.
                m.s.touches(Shape::circle(p.at, 2))
                    || (common_land
                        && m.via.is_none()
                        && m.pin.is_none()
                        && p.land.is_some()
                        && m.s.touches(p.shape()))
            })
        {
            m.k.clear();
        }
    }
    // Launch from the manufacturing grid, preserving an explicit link to
    // the true pad centre. A translated per-pad grid can lose a narrow channel.
    let step = b.d.grid;
    let round = |x: i32| (x + step / 2) / step * step;
    let mut starts = vec![Pt(round(start.at.0), round(start.at.1)), start.at];
    starts.dedup();
    let width = b.width(&start.net);
    let clear = |x, z| x == z || world.clear(&start.net, Shape::stroke(x, z, width), 1);
    for (j, &p) in starts.iter().enumerate() {
        let choices = [Pt(p.0, start.at.1), Pt(start.at.0, p.1)];
        let Some(&mid) = choices
            .iter()
            .find(|&&mid| clear(start.at, mid) && clear(mid, p))
        else {
            continue;
        };
        let mut anchor = start.clone();
        anchor.at = p;
        let limit = *remaining / (starts.len() - j);
        let mut left = limit;
        let result = fanout::path(&world, &anchor, Some(end), true, &mut left);
        *remaining -= limit - left;
        if let Some(mut r) = result {
            for (a, z) in [(p, mid), (mid, start.at)] {
                if a != z {
                    r.lines.push((a, z, 1));
                }
            }
            return Ok(r);
        }
    }
    Err("no entry path".to_string())
}

fn grid(b: &Board, runs: &[Run], net: &str, pairs: &PairSet, cases: &[Value]) -> Res<Vec<Value>> {
    [500, 400]
        .into_iter()
        .map(|h| differences(b, runs, net, pairs, cases, h))
        .collect()
}

fn proved(v: &Value) -> bool {
    v["cuts"]
        .as_array()
        .is_some_and(|cuts| cuts.len() == 2 && cuts.iter().all(|c| c["proved"] == true))
}

pub(super) struct Domain {
    pairs: PairSet,
    net: String,
    targets: Set<String>,
    source: String,
    pub(super) no_taps: Set<String>,
}

impl Domain {
    pub(super) fn read(b: &Board, audit: &Value) -> Res<Self> {
        let pairs = balance::orders(&audit["source"]["controller"], &audit["supply_groups"])?;
        let (a, _) = pairs.first().ok_or("missing ordering")?;
        let pin = |id: &str| b.pins.iter().find(|p| p.id == id).ok_or("missing pin");
        let higher = pin(a)?;
        let key = &higher.net;
        let sources: Set<String> = audit["domains"]
            .as_array()
            .ok_or("domains")?
            .iter()
            .filter(|v| v["net"] == *key)
            .map(|v| parse(&v["source"][0]))
            .collect::<Res<_>>()?;
        require(sources.len() == 1, "require one source")?;
        let src = sources.first().unwrap();
        let targets: Set<String> = pairs.iter().map(|v| v.1.clone()).collect();
        require(
            pairs.iter().all(|(id, _)| id == a)
                && !b.d.locked.contains(key)
                && b.plane(key).is_some(),
            "need one adjustable ordered rail",
        )?;
        Ok(Self {
            net: key.clone(),
            source: src.clone(),
            targets,
            no_taps: Set::from([a.clone(), src.clone()]),
            pairs,
        })
    }
    pub(super) fn verify(&self, b: &Board, paths: &[Run], cases: &[Value]) -> V {
        let reports = grid(b, paths, &self.net, &self.pairs, cases)?;
        let bound = split(&reports, &self.source, &self.targets)?;
        require(
            proved(&bound) && number(&bound, "minimum_uv")? >= 0.,
            "final copper lacks nonnegative ordered split",
        )?;
        Ok(
            json!({"board":b.key,"route_sha256":hash(&json!(paths).to_string()),"after":reports,"bound":bound}),
        )
    }
    pub(super) fn search(
        &self,
        b: &Board,
        paths: &[Run],
        bypass: &Value,
        cases: &[Value],
    ) -> Res<(Vec<Run>, Value)> {
        self.explore(
            b,
            paths,
            bypass,
            |r| {
                split(
                    &grid(b, r, &self.net, &self.pairs, cases)?,
                    &self.source,
                    &self.targets,
                )
            },
            |v, _| {
                let margin = number(v, "minimum_uv")?;
                Ok((proved(v) && margin >= 0.).then_some(margin))
            },
        )
    }

    fn explore(
        &self,
        b: &Board,
        paths: &[Run],
        bypass: &Value,
        evaluate: impl Fn(&[Run]) -> V,
        rank: impl Fn(&Value, &Run) -> Res<Option<f64>>,
    ) -> Res<(Vec<Run>, Value)> {
        let pairs = &self.pairs;
        let (a, _) = pairs.first().ok_or("missing ordering")?;
        let pin = |id: &str| b.pins.iter().find(|p| p.id == id).ok_or("missing pin");
        let higher = pin(a)?;
        let key = &self.net;
        let src = &self.source;
        let rules: Vec<(String, String, i32, i32)> = parse(bypass)?;
        let caps = |id: &str| {
            rules
                .iter()
                .filter(|r| r.1 == id)
                .map(|r| r.0.clone())
                .collect::<Vec<_>>()
        };
        let i = paths
            .iter()
            .position(|r| r.net == *key)
            .ok_or("missing feed run")?;
        let original = &paths[i];
        let mut budget = b.d.budget;
        let mut log = vec![];
        let before = evaluate(paths)?;
        let mut best = f64::NEG_INFINITY;
        if proved(&before) {
            return Ok((
                vec![],
                json!({"before":before,"reason":"already separated"}),
            ));
        }
        let mut selected = None;
        let mut result = vec![];
        let mut entries = caps(a);
        require(
            entries.len() >= 2 && entries.len() <= 5,
            "entry bypass count",
        )?;
        for leader in caps(src) {
            let start = pin(&leader)?;
            entries.sort_by_key(|id| pin(id).map_or(i64::MAX, |p| p.at.d2(start.at)));
            for (j, dest) in entries.iter().enumerate() {
                let end = pin(dest)?;
                let taps = [
                    balance::taps(original, start.at),
                    balance::taps(original, end.at),
                ];
                if taps.iter().any(|v| v.len() != 1) || taps[0] == taps[1] {
                    continue;
                }
                let mut paths = paths.to_vec();
                let mut r = original.clone();
                for other in &entries {
                    if other == dest {
                        continue;
                    }
                    for (id, _) in balance::taps(original, pin(other)?.at) {
                        r.width_um.remove(&id);
                    }
                }
                paths[i] = balance::remove(&r, &[taps[0][0], taps[1][0]], 3);
                let limit = budget;
                let mut row = json!({"from":leader,"to":dest});
                let evaluation = (|| -> V {
                    let quota = budget / (entries.len() - j);
                    let mut left = quota;
                    let common_land = rules.iter().filter(|r| r.0 == leader).count() > 1;
                    let trial = wire(b, &paths, start, end, &mut left, common_land);
                    budget -= quota - left;
                    let added = trial?;
                    row["path"] = json!(added.lines);
                    paths[i].lines.extend(added.lines);
                    check_links(b, &paths, bypass)?;
                    {
                        let (cut, trace) =
                            dominator::search(b, &paths, higher, &entries, bypass, &mut budget)?;
                        row["exit"] = trace;
                        if let Some(next) = cut {
                            paths = next;
                            check_links(b, &paths, bypass)?;
                        }
                    }
                    let score = evaluate(&paths)?;
                    row["route_sha256"] = json!(hash(&json!(paths).to_string()));
                    if let Some(margin) = rank(&score, &paths[i])?
                        && margin > best
                    {
                        best = margin;
                        selected = Some(log.len());
                        result = paths;
                    }
                    Ok(score)
                })();
                row["expanded"] = json!(limit - budget);
                match evaluation {
                    Ok(v) => row["split"] = v,
                    Err(e) => row["error"] = json!(e),
                }
                log.push(row);
            }
        }
        Ok((
            result,
            json!({"before":before,"log":log,"selected":selected,"expanded":b.d.budget-budget,"qualified":false}),
        ))
    }
}

pub(super) fn bank_grid(b: &Board, runs: &[Run], audit: &Value, banks: &Value) -> V {
    let (domain, sources) = bank_domain(b, audit, banks)?;
    let cuts = [500, 400]
        .into_iter()
        .map(|pitch| {
            physics::rail::envelope::bank_cut(b, runs, &domain.net, &domain.pairs, &sources, pitch)
        })
        .collect::<Res<Vec<_>>>()?;
    Ok(json!({"cuts":cuts,"route_sha256":hash(&json!(runs).to_string())}))
}

fn bank_domain(b: &Board, audit: &Value, banks: &Value) -> Res<(Domain, Set<String>)> {
    let pairs = balance::orders(&audit["source"]["controller"], &audit["supply_groups"])?;
    let (a, _) = pairs.first().ok_or("bank ordering absent")?;
    let net = &b
        .pins
        .iter()
        .find(|p| p.id == *a)
        .ok_or("bank missing port")?
        .net;
    let sources: Set<String> = parse(&banks[net]["ports"]["output"])?;
    let anchor = sources.first().ok_or("bank source absent")?.clone();
    require(
        pairs.iter().all(|(x, _)| x == a) && !b.d.locked.contains(net) && b.plane(net).is_some(),
        "need one adjustable ordered bank",
    )?;
    let domain = Domain {
        net: net.clone(),
        source: anchor,
        targets: pairs.iter().map(|x| x.1.clone()).collect(),
        no_taps: sources.iter().chain([a]).cloned().collect(),
        pairs,
    };
    Ok((domain, sources))
}

pub(super) fn bank_search(
    b: &Board,
    paths: &[Run],
    bypass: &Value,
    audit: &Value,
    banks: &Value,
) -> Res<(Vec<Run>, Value)> {
    let (domain, sources) = bank_domain(b, audit, banks)?;
    // The representative port identifies a common physical bypass only.
    // All contacts participate independently in the structural check.
    let links: Vec<(String, String, i32, i32)> = parse(bypass)?;
    let mut capacitors = Set::new();
    for pin in &sources {
        let mut ids = links.iter().filter(|r| &r.1 == pin);
        let cap = ids.next().ok_or("unbypassed bank contact")?;
        require(ids.next().is_none(), "ambiguous bank bypass")?;
        capacitors.insert(&cap.0);
    }
    require(
        capacitors.len() == 1,
        "separate bypasses require multiple cuts",
    )?;
    domain.explore(
        b,
        paths,
        bypass,
        |r| bank_grid(b, r, audit, banks),
        |r, path| Ok(proved(r).then(|| -(path.length() as f64))),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn critical_fraction_is_signed_and_unknown_port_is_rejected() {
        let row = |a: f64, z: f64, pitch: i64| {
            json!({"pitch_um":pitch,"minimum_uv":2.0,
            "transfer":[{"higher":"h","lower":"d","volts_per_amp":{"s":0.,"d":a,"x":z}}],
            "cut":{"proved":false}})
        };
        let targets = Set::from(["d".to_owned()]);
        let v = split(
            &[row(-0.001, 0.003, 500), row(-0.001, 0.004, 400)],
            "s",
            &targets,
        )
        .unwrap();
        assert!((number(&v, "other_fraction").unwrap() - 0.2).abs() < 1e-12);
        assert!(!proved(&v));
        assert_eq!(
            split(&[row(0.001, 0., 500)], "s", &targets).unwrap()["other_fraction"],
            -1.
        );
        assert!(split(&[row(0., 0., 500)], "s", &Set::from(["absent".to_owned()])).is_err());
        assert!(split(&[], "s", &targets).is_err());
    }
    #[test]
    fn cut_must_hold_on_both_extractions() {
        assert!(!proved(&json!({"cuts":[{"proved":true}]})));
        assert!(!proved(&json!({"cuts":[{"proved":true},{"proved":false}]})));
        assert!(proved(&json!({"cuts":[{"proved":true},{"proved":true}]})));
    }
}
