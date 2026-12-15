//! Optional escape prefilter. Apply once before committing the deck to fanout.
//! No tracks, clock, routes or hole allocations are consumed or produced here.
use super::*;
const SPAN: i32 = 8;
type Rank = (usize, i32, i32); // blocked contacts, longest octile lower estimate, -available launches
struct Link {
    pin: String,
    net: String,
    target: Pt,
    limit: i32,
    width: i32,
}
fn links(w: &Walk, scene: &Scene, src: &Value, t: &Value, bank: &Value) -> Res<Vec<Link>> {
    let mut ends = Set::new();
    for port in ["input", "output"] {
        for pin in parse::<Vec<String>>(&bank["ports"][port])? {
            require(
                id_of(&pin) == text(bank, "id")? && ends.insert(pin),
                "fit repeated bank port",
            )?;
        }
    }
    let mut result = vec![];
    let widths = &t["rules"]["width_um"];
    for cap in t["bypass_banks"].as_array().ok_or("E_FIT bypass")? {
        for pin in parse::<Vec<String>>(&cap["supply_contacts"])? {
            if !ends.remove(&pin) {
                continue;
            }
            let target = text(cap, "capacitor")?;
            let net = |k: &str| {
                k.split_once('.')
                    .and_then(|(id, pin)| w.parts.get(id)?.bind.get(pin))
                    .ok_or("E_FIT net")
            };
            let key = net(&pin)?;
            require(
                key == net(target)? && id_of(target) != id_of(&pin),
                "fit bypass net",
            )?;
            let width = parse(widths.get(key).unwrap_or(&src["board"]["line"]))?;
            let limit = parse(&cap["max_route_um"])?;
            require(
                width > 0 && width % 2 == 0 && limit > 0,
                "fit escape width or length",
            )?;
            result.push(Link {
                pin,
                net: key.clone(),
                target: scene
                    .get(id_of(target))
                    .and_then(|p| p.pads.get(target))
                    .ok_or("E_FIT bypass target")?
                    .0,
                limit,
                width,
            });
        }
    }
    require(
        ends.is_empty() && !result.is_empty(),
        "fit port without bypass",
    )?;
    Ok(result)
}
fn metric(a: Pt, b: Pt) -> i32 {
    let Pt(x, y) = b.minus(a);
    x.abs().max(y.abs()) + 414 * x.abs().min(y.abs()) / 1000
}
fn corners(p: Pt, q: Pt) -> [Pt; 4] {
    let Pt(x, y) = q.minus(p);
    let d = x.abs().min(y.abs());
    let m = Pt(x.signum() * d, y.signum() * d);
    [q.minus(m), p.plus(m), Pt(p.0, q.1), Pt(q.0, p.1)]
}
fn rank(w: &Walk, pose: &Pose, fixed: &Scene, links: &[Link]) -> Res<Rank> {
    let q = w.limits;
    let mut score = (0, 0, 0);
    let pads = fixed
        .values()
        .chain(std::iter::once(pose))
        .flat_map(|p| &p.pads)
        .map(|(k, (_, c, _))| {
            let key = k
                .split_once('.')
                .and_then(|(id, pin)| w.parts.get(id)?.bind.get(pin));
            (key, *c)
        })
        .collect::<Vec<_>>();
    for link in links {
        let from = pose.pads.get(&link.pin).ok_or("E_FIT bypass launch")?.0;
        let to = link.target;
        let clear = |a: Pt, b: Pt| {
            if a == b {
                return true;
            }
            let s = Shape::stroke(a, b, link.width);
            s.inside(q.size, q.edge)
                && pads
                    .iter()
                    .all(|(net, c)| *net == Some(&link.net) || !s.too_close(*c, q.gap))
        };
        let mut count = 0;
        for x in -1..=1 {
            for y in -1..=1 {
                let ticks = if x == 0 && y == 0 { 0..=0 } else { 1..=SPAN };
                for step in ticks {
                    let r = from.plus(Pt(x * step * q.grid, y * step * q.grid));
                    if !clear(from, r) {
                        break;
                    }
                    if corners(r, to).into_iter().any(|p| {
                        metric(from, r) + metric(r, p) + metric(p, to) <= link.limit
                            && clear(r, p)
                            && clear(p, to)
                    }) {
                        count += 1;
                        break;
                    }
                }
            }
        }
        score.0 += usize::from(count == 0);
        score.1 = score.1.max(metric(from, to));
        score.2 -= count;
    }
    Ok(score)
}
fn distance(q: &Limits, fixed: &Scene, id: &str, pose: &Pose) -> bool {
    q.distance.iter().all(|(a, b, min, max)| {
        let other = if a == id {
            b
        } else if b == id {
            a
        } else {
            return true;
        };
        fixed.get(other).is_some_and(|p| {
            (i64::from(*min).pow(2)..=i64::from(*max).pow(2)).contains(&p.at.d2(pose.at))
        })
    })
}
pub(super) fn screen(
    w: &Walk,
    src: &Value,
    t: &Value,
    scene: &mut Scene,
    stages: &mut [Value],
    work: &mut Work,
) -> Res<()> {
    let q = w.limits;
    for stage in stages {
        let bank = &t["power_banks"][text(stage, "rail")?];
        let id = text(bank, "id")?;
        let links = links(w, scene, src, t, bank)?;
        let base = scene.remove(id).ok_or("E_FIT regulator")?;
        let before = rank(w, &base, scene, &links)?;
        let mut best = (before, 0, Pt(0, 0));
        let mut chosen = base.clone();
        let mut trials = 0;
        let mut admissible = 0;
        let mut open = 0;
        let mut exhausted = false;
        if before.0 != 0 {
            'scan: for i in -SPAN..=SPAN {
                for j in -SPAN..=SPAN {
                    // Baseline pose already charged by stage().
                    if i == 0 && j == 0 {
                        continue;
                    }
                    if work.poses + work.pairs >= work.ceiling {
                        exhausted = true;
                        break 'scan;
                    }
                    work.charge(false)?;
                    trials += 1;
                    let delta = Pt(i * q.grid, j * q.grid);
                    let pose = base.shifted(delta);
                    if !q.free(&pose, scene, w.reserve) || !distance(q, scene, id, &pose) {
                        continue;
                    }
                    admissible += 1;
                    let rating = rank(w, &pose, scene, &links)?;
                    if rating.0 != 0 {
                        continue;
                    }
                    open += 1;
                    let candidate = (rating, i * i + j * j, delta);
                    if candidate < best {
                        best = candidate;
                        chosen = pose;
                    }
                }
            }
        }
        let entry = stage["changes"]
            .as_array_mut()
            .and_then(|r| r.iter_mut().find(|x| x["id"] == id))
            .ok_or("E_FIT missing change")?;
        entry["delta_um"] = json!(chosen.at.minus(w.parts[id].at));
        stage["escape_screen"] = json!({"new_poses":trials,"admissible":admissible,"fully_open":open,
            "rank_before":before,"rank_after":best.0,"exhausted":exhausted,
            "scope":"independent_pad_launch_only","grid_steps":SPAN,
            "prior_at":base.at,"delta_um":chosen.at.minus(base.at)});
        scene.insert(id.to_owned(), chosen);
    }
    Ok(())
}
