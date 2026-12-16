//! Optional balancing on a power board before DFT and inner signal-layer fill.
//! The net's own default width is the ceiling. No width policy is introduced.
use super::*;

// Limit the distance along a bridge to the nearer ground barrel to 22.5 mm.
// This is an exploration bound only. The length/direct ratio in Search is retained.
const PASSES: [(i32, i32); 2] = [(3000, 40000), (2000, 45000)];

fn leg_guard(path: &[Pt], w: i32, margin: i32, radius: i32) -> bool {
    let minimum = w.max(w / 2 + radius + margin);
    (2..=4).contains(&path.len())
        && path.windows(2).all(|p| {
            let (a, b) = (p[0], p[1]);
            ((a.0 == b.0) != (a.1 == b.1)) && a.taxicab(b) >= minimum
        })
        && path
            .windows(3)
            .all(|p| (p[0].0 == p[1].0) != (p[1].0 == p[2].0))
        && (path.len() < 4
            || !Shape::stroke(path[0], path[1], w)
                .too_close(Shape::stroke(path[2], path[3], w), margin))
}

fn propose(
    b: &Board,
    original: &[Run],
    idx: usize,
    domain: &impl Fn(&[Run]) -> Res<()>,
    history: &mut Vec<Value>,
) -> Res<(Run, Value)> {
    let k = &b.d.ground;
    let width = b.width(k);
    let layer = b.n();
    require(
        b.d.rules.power.is_some()
            && b.d.rules.width_um.contains_key(k)
            && b.proc.buildup == 0
            && b.d.pairs.is_empty()
            && b.d.coupled.is_empty()
            && !b.d.locked.contains(k)
            && b.d.rules.clearance.is_empty()
            && b.d.probes.is_empty()
            && original.iter().all(|r| r.probe.is_none())
            && b.d.planes.values().any(|n| n == k)
            && !b.d.planes.contains_key(&layer)
            && !b.d.planes.contains_key(&1)
            && b.barrels(original).all(|(_, v)| {
                v.first == 1
                    && v.last == layer
                    && v.drill == Drill::Through
                    && !v.filled
                    && !v.vip
                    && !v.capped
                    && v.nfp.is_empty()
                    && v.backdrill.is_none()
            }),
        "unsupported return bridge scope",
    )?;
    let world = route::replay(b, original)?;
    let fill = area::fills(&world, 5, 0)?;
    require(
        fill[0] > fill[1] && !area::within(fill),
        "no back-side deficit",
    )?;
    let board_area = f64::from(b.d.size.0) * f64::from(b.d.size.1);
    let target = (fill[0] - fill[1]) * board_area;
    let search = Search {
        pair_keepout: 0, // This variant rejects all coupled decks above.
        w: &world,
        layer,
        ground: &original[idx],
        width,
        margin: (b.d.gap + 50).max(200),
        inset: b.d.rules.copper_edge() + 100,
    };
    let mut best = None;
    let mut error = target;
    for (step, max_path) in PASSES {
        let (mut pool, stats) = search.generate(step, max_path);
        pool.retain(|c| {
            let radius = c
                .pair
                .iter()
                .map(|&i| original[idx].vias[i].land / 2)
                .max()
                .unwrap_or(0);
            leg_guard(&c.points, width, search.margin, radius)
        });
        let kept = pool.len();
        let paths = search.select(pool, target);
        let mut trial = original.to_vec();
        let mut details = vec![];
        for link in paths {
            details
                .push(json!({"anchors":link.names,"length_um":link.length,"points":link.points}));
            trial[idx]
                .lines
                .extend(link.points.windows(2).map(|p| (p[0], p[1], layer)));
        }
        let mut note = json!({"step_um":step,"max_path_um":max_path,"search":stats,
                   "retained":kept,"bridges":details.len()});
        if details.is_empty() {
            note["reason"] = json!("no clear bridge");
        } else if let Err(e) = check(b, &trial, domain) {
            note["reason"] = json!(e);
        } else {
            let after = area::fills(&route::replay(b, &trial)?, 5, 0)?;
            let mismatch = (after[0] - after[1]).abs() * board_area;
            note["after"] = area::metric(after);
            if mismatch < error {
                error = mismatch;
                best = Some((trial.swap_remove(idx), details, after, step, max_path));
            }
        }
        history.push(note);
    }
    let (route, details, after, step, max_path) = best.ok_or("no reduction in imbalance")?;
    let start = original[idx].lines.len();
    let added = &route.lines[start..];
    let log = json!({"start":start,"count":added.len(),"step_um":step,"max_path_um":max_path,
        "margin_um":search.margin,"inset_um":search.inset,"width_um":width,"net":k,"layer":layer,
        "bridges":details,"before":area::metric(fill),"after":area::metric(after),
        "added_area_mm2":(after[1]-fill[1])*board_area/1e6,"target_mm2":target/1e6,
        "append_sha256":hash(&json!(added).to_string())});
    Ok((route, log))
}

pub(in crate::hdi) fn add(b: &Board, runs: &mut [Run], rules: &Value) -> V {
    let domain = |paths: &[Run]| fanout::check_bypass(b, paths, rules).map(|_| ());
    check(b, runs, &domain)?;
    let idx = runs
        .iter()
        .position(|r| r.net == b.d.ground)
        .ok_or("missing ground")?;
    let before = hash(&json!(runs).to_string());
    let mut history = vec![];
    let mut log = match propose(b, runs, idx, &domain, &mut history) {
        Ok((route, mut report)) => {
            runs[idx] = route;
            report["status"] = json!("candidate_requires_cold_audit");
            report
        }
        Err(reason) => json!({"status":"baseline_retained","reason":reason,"bridges":[]}),
    };
    log["search"] = json!(history);
    log["before_sha256"] = json!(before);
    log["after_sha256"] = json!(hash(&json!(runs).to_string()));
    log["qualified"] = json!(false);
    log["scope"] = json!(
        "Pre-access nominal outer area only. Recheck DFT, full CAM, electrical, thermal and EMC."
    );
    Ok(log)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_isolated_orthogonal_bridges() {
        let p = Pt(0, 0);
        assert!(leg_guard(
            &[p, Pt(0, 1200), Pt(1800, 1200), Pt(1800, 0)],
            1000,
            180,
            300
        ));
        assert!(!leg_guard(&[p, Pt(1000, 0), Pt(0, 0)], 1000, 180, 300));
        assert!(!leg_guard(&[p, Pt(700, 0), Pt(700, 1800)], 1000, 180, 300));
        assert!(!leg_guard(
            &[p, Pt(0, 1200), Pt(1179, 1200), Pt(1179, 0)],
            1000,
            180,
            300
        ));
        assert!(!leg_guard(&[p, Pt(1200, 1200)], 1000, 180, 300));
        assert!(!leg_guard(&[p, Pt(1000, 0)], 1000, 180, 400));
    }
}

#[cfg(test)]
mod extra;
