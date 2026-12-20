//! Fill remaining outer copper deficit between existing ground barrels.
//! A joined strap may overlap other return copper. A complete opening
//! survey, connectivity replay and power audit guard each addition.
use super::*;

const MAX_TRIALS: usize = 32;

struct Strap {
    link: Link,
    width: i32,
}

impl Strap {
    fn segments(&self) -> impl Iterator<Item = (Pt, Pt)> + '_ {
        self.link.points.windows(2).map(|e| (e[0], e[1]))
    }
    // Only rank paths by this coarse sample. Recompute the full union
    // on both faces before considering a change to the board.
    fn exposed(&self, world: &World<'_>, net: &str) -> i64 {
        let mut sum = 0;
        for (a, z) in self.segments() {
            let len = a.taxicab(z);
            let Pt(x, y) = z.minus(a);
            let step = self.width / 2;
            for t in (0..len).step_by(step as usize) {
                let span = step.min(len - t);
                let r = t + span / 2;
                let at = a.plus(Pt(x.signum() * r, y.signum() * r));
                let probe = Shape::circle(at, 0);
                if !world
                    .near(probe, world.b.n(), 0)
                    .any(|(_, m)| m.k == net && m.s.touches(probe))
                {
                    sum += i64::from(span) * i64::from(self.width);
                }
            }
        }
        sum
    }
}

pub(super) fn apply(b: &Board, runs: &mut Vec<Run>, allowance: usize) -> V {
    let net = &b.d.ground;
    let idx = runs
        .iter()
        .position(|r| r.net == *net)
        .ok_or("E_BRIDGE missing ground")?;
    let initial = route::replay(b, runs)?;
    let before = area::fills(&initial, 5, 0)?;
    let mut best = before;
    let mut pool = vec![];
    let mut generated = vec![];
    let mut widths = Set::new();
    let mut left = MAX_GENERATED;
    let mut lands: Vec<_> = runs[idx].vias.iter().map(|v| v.land).collect();
    lands.sort_unstable();
    let low = (*lands.get(1).ok_or("E_BRIDGE ground anchors")?).max(b.width(net));
    let high: i32 = parse(&b.d.rules.power.as_ref().unwrap()["spread_max_um"])?;
    for w in [high, (low + high) / 2, low] {
        let width = (w + 1) & !1;
        if width > high || !widths.insert(width) {
            continue;
        }
        let search = Search {
            w: &initial,
            layer: b.n(),
            ground: &runs[idx],
            width,
            margin: (b.d.gap + 50).max(200),
            inset: b.d.rules.copper_edge() + 100,
            pair_keepout: 0,
        };
        if left == 0 {
            break;
        }
        let (links, stats) = search.pool(500, 30000, Some(left));
        left -= stats.generated;
        generated.push(json!({"width_um":width,"stats":stats}));
        pool.extend(links.into_iter().map(|link| Strap { link, width }));
    }
    let mut tried = 0;
    let mut added = vec![];
    let mut blocked = 0;
    let mut trial = runs.clone();
    while tried < MAX_TRIALS && added.len() < allowance && best[0] > best[1] && !area::within(best)
    {
        let w = route::replay(b, &trial)?;
        let left = ((best[0] - best[1]) * f64::from(b.d.size.0) * f64::from(b.d.size.1)) as i64;
        let mut ranking: Vec<_> = pool
            .iter()
            .enumerate()
            .filter_map(|(i, c)| {
                let e = c.exposed(&w, net);
                (e > 0).then_some(((e - left).abs(), i))
            })
            .collect();
        ranking.sort_unstable();
        let mut accepted = false;
        for (_, id) in ranking {
            if tried >= MAX_TRIALS {
                break;
            }
            let candidate = &pool[id];
            let mut proposed = trial.clone();
            let r = &mut proposed[idx];
            for (a, z) in candidate.segments() {
                r.width_um.insert(r.lines.len(), candidate.width);
                r.lines.push((a, z, b.n()));
            }
            tried += 1;
            if r.lines.len() > 880 || check(b, &proposed, &|v| protected(net, runs, v)).is_err() {
                continue;
            }
            let fresh = route::replay(b, &proposed)?;
            if !slot_guard::survey(&fresh, net).is_ok_and(|v| v.clear()) {
                blocked += 1;
                continue;
            }
            let fill = area::fills(&fresh, 5, 0)?;
            if (fill[0] - fill[1]).abs() < (best[0] - best[1]).abs() {
                added.push(json!({"anchors":candidate.link.names,"points":candidate.link.points,"width_um":candidate.width,"after":area::metric(fill)}));
                best = fill;
                trial = proposed;
                accepted = true;
                break;
            }
        }
        if !accepted {
            break;
        }
    }
    let changed = !added.is_empty() && area::within(best);
    if changed {
        *runs = trial;
    }
    Ok(
        json!({"changed":changed,"before":area::metric(before),"candidate":area::metric(best),
       "search":generated,"tried":tried,"limit":MAX_TRIALS,"generation_limit":MAX_GENERATED,"extra_bridges_limit":allowance,"openings_rejected":blocked,"bridges":added,
       "final_sha256":hash(&json!(runs).to_string())}),
    )
}
