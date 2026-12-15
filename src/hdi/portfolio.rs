//! Explicit budget across fixed-endpoint attempts. A search heuristic may
//! change order or tap choices. Upstream design rules remain authoritative.
use super::*;

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
enum Strategy {
    Current,
    Channel,
    InnerChannel,
    Legacy,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Policy {
    strategies: Vec<Strategy>,
    total_limit: usize,
    trial_limit: usize,
    #[serde(default)]
    critical: Set<String>,
    #[serde(default)]
    prefer_return: bool,
    #[serde(default)]
    access: bool,
}
#[derive(Serialize, Clone)]
struct Trial {
    strategy: Strategy,
    limit: usize,
    spent: usize,
    critical_open: Vec<String>,
    open: Vec<String>,
    missing: Vec<String>,
    vias: usize,
    length_um: i64,
    risk: (usize, usize, i64),
    digest: String,
    lost: Vec<String>,
    gained: Vec<String>,
}
impl Trial {
    fn axes(&self, returns: bool) -> [u64; 8] {
        let mut x = [
            self.critical_open.len() as u64,
            self.open.len() as u64,
            self.missing.len() as u64,
            self.vias as u64,
            self.length_um as u64,
            self.risk.0 as u64,
            self.risk.1 as u64,
            self.risk.2 as u64,
        ];
        if returns {
            x[3..].rotate_left(2);
        }
        x
    }
}
fn dominates(x: [u64; 8], y: [u64; 8]) -> bool {
    x != y && x.iter().zip(&y).all(|(i, j)| i <= j)
}
fn prioritize(d: &mut Deck) -> Res<()> {
    require(
        d.rules.priority.is_empty(),
        "inner_channel preserves explicit priorities. Omit this strategy",
    )?;
    for p in &d.parts {
        let Some(pkg) = &p.package else { continue };
        if !matches!(pkg.kind.as_str(), "BGA" | "WLCSP" | "CSP" | "LGA") {
            continue;
        }
        for (id, _, _, pos, _) in &pkg.sites {
            if let Some(net) = p.bind.get(id)
                && !net.is_empty()
            {
                let depth = (pkg.body.0 / 2 - pos.0.abs()).min(pkg.body.1 / 2 - pos.1.abs());
                let value = d.rules.priority.entry(net.clone()).or_default();
                *value = (*value).max(depth);
            }
        }
    }
    require(
        !d.rules.priority.is_empty(),
        "inner_channel requires explicit array geometry",
    )
}

pub(super) fn search(base: &Board, lib: &Value, policy: &Value, detail: bool) -> V {
    let p: Policy = parse(policy)?;
    require(
        (1..=4).contains(&p.strategies.len())
            && p.strategies.iter().collect::<Set<_>>().len() == p.strategies.len()
            && (1..=50_000_000).contains(&p.total_limit)
            && (1..=p.total_limit).contains(&p.trial_limit)
            && p.critical.iter().all(|n| base.nets.contains_key(n)),
        "portfolio budget, strategies or critical nets",
    )?;
    require(
        base.d.pairs.is_empty()
            && base.d.coupled.is_empty()
            && base.d.probes.is_empty()
            && base.d.locked.is_empty()
            && base.pins.iter().any(|pin| pin.array),
        "portfolio needs unseeded fixed-endpoint array",
    )?;
    if p.strategies.contains(&Strategy::InnerChannel) {
        prioritize(&mut base.d.clone())?;
    }
    let mut trials: Vec<Trial> = vec![];
    let start = Instant::now();
    let mut used = 0;
    let mut winner = None;
    let mut best = [u64::MAX; 8];
    let mut selected = 0;
    for strategy in &p.strategies {
        let limit = (p.total_limit - used).min(p.trial_limit);
        if limit == 0 {
            break;
        }
        let mut d = base.d.clone();
        if matches!(strategy, Strategy::Channel | Strategy::InnerChannel) {
            d.strategy = "channel".into();
        }
        if *strategy == Strategy::InnerChannel {
            prioritize(&mut d)?;
        }
        let solver = if *strategy == Strategy::Legacy {
            "endpoints_v34"
        } else {
            "endpoints"
        };
        let board = Board::compile(d, lib)?;
        let mut candidate = route::execute(
            &json!({"op":"solve","detail":true,"board_limit":limit,"solver":solver}),
            board,
            lib,
            None,
        )?;
        let spent: usize = parse(&candidate["expanded"])?;
        require(spent <= limit, "portfolio overrun")?;
        used += spent;
        // Restore all caller priorities and search settings before a cold replay.
        let runs: Vec<Run> = parse(&candidate["routes"])?;
        let open = base.verify(&runs)?;
        require(json!(open) == candidate["open"], "portfolio cold replay")?;
        candidate["board"] = json!(base.d);
        candidate["key"] = json!(base.key);
        candidate.as_object_mut().unwrap().remove("reports");
        candidate["attempt_expanded"] = json!(spent);
        let mut missing = vec![];
        if p.access && open.is_empty() {
            let mut access = dft::run(
                &json!({"op":"power_access","board":base.d,"routes":runs,"repair":true,"detail":true}),
                None,
            )?;
            missing = parse(&access["missing"])?;
            candidate["board"] = access["board"].take();
            candidate["routes"] = access["routes"].take();
            candidate["dft"] = access;
        }
        let checked = Board::compile(parse(&candidate["board"])?, lib)?;
        let final_runs: Vec<Run> = parse(&candidate["routes"])?;
        require(
            checked.verify(&final_runs)? == open,
            "portfolio final replay",
        )?;
        let mut trial = Trial {
            strategy: *strategy,
            spent,
            limit,
            critical_open: open
                .iter()
                .filter(|s| p.critical.contains(*s))
                .cloned()
                .collect(),
            lost: vec![],
            gained: vec![],
            open,
            missing,
            vias: final_runs.iter().map(|r| r.vias.len()).sum(),
            length_um: final_runs.iter().map(Run::length).sum(),
            risk: physics::risk(&checked, &final_runs),
            digest: String::new(),
        };
        if let Some(first) = trials.first() {
            trial.lost = trial
                .open
                .iter()
                .filter(|k| !first.open.contains(k))
                .cloned()
                .collect();
            trial.gained = first
                .open
                .iter()
                .filter(|k| !trial.open.contains(k))
                .cloned()
                .collect();
        }
        candidate["key"] = json!(checked.key);
        trial.digest = session::digest(&candidate);
        let score = trial.axes(p.prefer_return);
        if score < best {
            selected = trials.len();
            best = score;
            candidate["ok"] = json!(trial.open.is_empty() && trial.missing.is_empty());
            candidate["length_um"] = json!(trial.length_um);
            candidate["via"] = json!(trial.vias);
            candidate["return_risk"] = json!(trial.risk);
            candidate["revision"] = json!(trial.digest);
            candidate["strategy"] = json!(checked.d.strategy);
            if p.access {
                let mut layer = vec![0i64; checked.n()];
                for r in &final_runs {
                    for &(a, z, l) in &r.lines {
                        layer[l - 1] += (a.d2(z) as f64).sqrt().round() as i64;
                    }
                }
                candidate["layer_um"] = json!(layer);
                candidate["physics"] = physics::report(&checked, &final_runs);
            }
            winner = Some(candidate);
        }
        trials.push(trial);
    }
    let mut w = winner.ok_or("E_PORTFOLIO empty")?;
    let frontier: Vec<_> = trials
        .iter()
        .enumerate()
        .filter(|(_, v)| {
            !trials
                .iter()
                .any(|x| dominates(x.axes(false), v.axes(false)))
        })
        .map(|(i, _)| i)
        .collect();
    let mut summary = json!({"selected":selected,"strategy":trials[selected].strategy,
        "attempts":trials.len(),"skipped":p.strategies.len()-trials.len(),"spent":used,"remaining":p.total_limit-used,
        "pareto":frontier,"lost":trials[selected].lost,"gained":trials[selected].gained,"missing":trials[selected].missing,
        "scope":"Fixed terminals, geometry and projection only. All attempted searches charged. No physical signoff."});
    if detail {
        summary["trials"] = json!(trials);
    }
    w["search_us"] = json!(start.elapsed().as_micros());
    w["portfolio"] = summary;
    w["expanded"] = json!(used);
    w["selected"] = json!(selected);
    if !detail {
        return Ok(
            json!({"ok":w["ok"],"key":w["key"],"revision":w["revision"],"expanded":used,"nets":w["nets"],
            "connected":w["connected"],"length_um":w["length_um"],"via":w["via"],"return_risk":w["return_risk"],
            "portfolio":w["portfolio"],"measured":false,"qualified":false}),
        );
    }
    Ok(w)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn pareto_is_strict_and_preserves_tradeoffs() {
        let mut a = [1; 8];
        let mut b = a;
        assert!(!dominates(a, b));
        b[5] = 2;
        assert!(dominates(a, b));
        a[4] = 3;
        assert!(!dominates(a, b) && !dominates(b, a));
    }
}
