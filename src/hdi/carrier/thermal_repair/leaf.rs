//! Re-anchor only an unloaded tied input. Degree, probes, vias, bypass and
//! signed source/sink terminals all stop the removable chain.
use super::*;

const MAX_DETOURS: usize = 60000;

fn owner(id: &str) -> Option<&str> {
    id.rsplit_once('.').map(|(s, _)| s)
}

pub(super) fn eligible(b: &Board, hot: &Pin, leaf: &Pin, protected: &Set<String>) -> bool {
    leaf.l == 1
        && leaf.net != hot.net
        && !protected.contains(&leaf.id)
        && owner(&leaf.id).is_some()
        && owner(&leaf.id) == owner(&hot.id)
        && leaf.role == "input"
        && unlocked(b, &leaf.net)
}

type Neighbours = Map<Pt, Vec<(usize, Pt)>>;

fn chain(edges: &Neighbours, ends: &Set<Pt>, start: Pt) -> Option<Vec<usize>> {
    if ends.contains(&start) || edges.get(&start)?.len() != 1 {
        return None;
    }
    let mut cut = vec![];
    let mut at = start;
    loop {
        let mut options = edges.get(&at)?.iter().filter(|(i, _)| !cut.contains(i));
        let Some(&(i, to)) = options.next() else {
            break;
        };
        if options.next().is_some() {
            break;
        }
        if cut.len() >= 32
            || ends
                .iter()
                .chain(edges.keys())
                .any(|&p| p != at && p != to && path::on(at, to, p))
        {
            return None;
        }
        cut.push(i);
        at = to;
        if ends.contains(&at) {
            break;
        }
    }
    (at != start && !cut.is_empty() && edges.get(&at)?.len() >= 2).then_some(cut)
}

pub(super) fn removable(b: &Board, r: &Run, leaf: &Pin) -> Option<Vec<usize>> {
    let mut ends: Set<_> = b
        .pins
        .iter()
        .filter(|p| p.net == leaf.net && p.id != leaf.id)
        .map(|p| p.at)
        .collect();
    ends.extend(r.vias.iter().map(|v| v.at));
    if let Some((at, _)) = r.probe {
        ends.insert(at);
    }
    let mut edges = Neighbours::new();
    for (i, &(a, z, l)) in r.lines.iter().enumerate() {
        if l == 1 {
            edges.entry(a).or_default().push((i, z));
            edges.entry(z).or_default().push((i, a));
        }
    }
    chain(&edges, &ends, leaf.at)
}

fn detours(a: Pt, z: Pt, step: i32, mut visit: impl FnMut(&[Pt]) -> bool) {
    let swap = (a.0 - z.0).abs() < (a.1 - z.1).abs();
    let turn = |Pt(x, y)| if swap { Pt(y, x) } else { Pt(x, y) };
    let Pt(x, y) = turn(a);
    let Pt(u, v) = turn(z);
    let (dx, dy) = ((u - x).abs(), (v - y).abs());
    let pos = |i, j| {
        turn(Pt(
            x + i * if u > x { 1 } else { -1 },
            y + j * if v > y { 1 } else { -1 },
        ))
    };
    let mut offer = |points: &[Pt]| {
        let mut path = [a; 5];
        let mut n = 1;
        for &next in points.iter().chain(std::iter::once(&z)) {
            if next != path[n - 1] {
                path[n] = next;
                n += 1;
            }
        }
        n > 1 && visit(&path[..n])
    };
    if (path::valid(a, z) && offer(&[])) || offer(&[pos(0, dy)]) || offer(&[pos(dx, 0)]) || dy == 0
    {
        return;
    }
    if offer(&[pos(dx - dy, 0)]) || offer(&[pos(dy, dy)]) {
        return;
    }
    for shift in (0..=(path::RADIUS / 3).min(dx / 2)).step_by(step as usize) {
        for sign in [-1, 1] {
            if shift == 0 && sign > 0 {
                continue;
            }
            let row = sign * shift;
            let left = dy - row;
            if left < 0 {
                continue;
            }
            let mut run = (dx - shift).min(left);
            while run >= 0 {
                if offer(&[pos(shift, row), pos(dx - run, row), pos(dx, row + run)]) {
                    return;
                }
                run -= step;
            }
        }
    }
}

fn link(w: &World<'_>, r: &Run, leaf: &Pin, stats: &mut Stats) -> Option<Vec<Pt>> {
    let b = w.b;
    let anchors: Set<_> = r
        .lines
        .iter()
        .filter(|e| e.2 == 1)
        .flat_map(|e| [e.0, e.1])
        .collect();
    let mut targets: Vec<_> = anchors.into_iter().collect();
    targets.sort_by_key(|p| (p.d2(leaf.at), *p));
    let width = b.width(&r.net);
    let mut cache = Map::new();
    let mut found = None;
    for target in targets {
        if target.d2(leaf.at) > i64::from(2 * path::RADIUS).pow(2) {
            break;
        }
        detours(leaf.at, target, (b.d.grid / 5).max(1), |pts| {
            if stats.detours >= MAX_DETOURS {
                stats.truncated = true;
                return true;
            }
            stats.detours += 1;
            if !pts.windows(2).all(|e| {
                let (a, z) = (e[0], e[1]);
                *cache.entry((a, z)).or_insert_with(|| {
                    path::valid(a, z)
                        && w.clear(&r.net, Shape::stroke(a, z, width), 1)
                        && path::free(b, r, 1, a, z, width)
                })
            }) {
                return false;
            }
            found = Some(pts.to_vec());
            true
        });
        if found.is_some() || stats.detours >= MAX_DETOURS {
            break;
        }
    }
    found
}

pub(super) fn search(
    b: &Board,
    runs: &[Run],
    pin: &Pin,
    protected: &Set<String>,
    bypass: &Value,
    stats: &mut Stats,
) -> Res<Option<(Vec<Run>, Value)>> {
    let hot = index(runs, &pin.net)?;
    let mut siblings: Vec<_> = b
        .pins
        .iter()
        .filter(|p| eligible(b, pin, p, protected))
        .collect();
    siblings.sort_by(|p, q| p.id.cmp(&q.id));
    for leaf in siblings {
        let idx = index(runs, &leaf.net)?;
        let Some(cut) = removable(b, &runs[idx], leaf) else {
            continue;
        };
        if stats.leaves >= 8 || stats.detours >= MAX_DETOURS {
            stats.truncated = true;
            break;
        }
        stats.leaves += 1;
        let mut trial = runs.to_vec();
        trial[idx] = seams::replace(&trial[idx], &cut, &[]);
        for tap in path::options(b, &trial, pin, stats)?.iter().take(30) {
            if stats.detours >= MAX_DETOURS {
                stats.truncated = true;
                break;
            }
            let Some(revised) = tap.build(b, &runs[hot]) else {
                stats.reject("parallel_or_duplicate");
                continue;
            };
            trial[hot] = revised;
            let Ok(world) = route::replay(b, &trial) else {
                stats.reject("via_replay");
                continue;
            };
            let Some(points) = link(&world, &trial[idx], leaf, stats) else {
                stats.reject("no_reconnection");
                continue;
            };
            let width = b.width(&leaf.net);
            let mut joined = trial.clone();
            let r = &mut joined[idx];
            for segment in points.windows(2) {
                r.width_um.insert(r.lines.len(), width);
                r.lines.push((segment[0], segment[1], 1));
            }
            if !candidate(b, &joined, bypass, stats) {
                continue;
            }
            let trace = json!({"pin":pin.id,"net":pin.net,"via":tap.record(),
                "transfer":{"leaf":leaf.id,"net":leaf.net,"removed":cut,"points":points,"width_um":width}});
            return Ok(Some((joined, trace)));
        }
    }
    Ok(None)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn degree_and_contacts_stop_cuts() {
        let (a, b, c, d, e) = (Pt(0, 0), Pt(20, 0), Pt(40, 0), Pt(40, 20), Pt(60, 0));
        let mut graph = Neighbours::new();
        for (i, (x, y)) in [(a, b), (b, c), (c, d), (c, e)].into_iter().enumerate() {
            graph.entry(x).or_default().push((i, y));
            graph.entry(y).or_default().push((i, x));
        }
        assert_eq!(chain(&graph, &Set::new(), a), Some(vec![0, 1]));
        assert_eq!(chain(&graph, &Set::from([b]), a), Some(vec![0]));
        assert_eq!(chain(&graph, &Set::from([Pt(8, 0)]), a), None);
        assert_eq!(chain(&graph, &Set::from([a]), a), None);
        assert_eq!(chain(&graph, &Set::new(), c), None);
    }
    #[test]
    fn detours_are_octilinear_and_bounded() {
        let a = Pt(330, 520);
        let z = Pt(250, 108);
        let mut count = 0;
        detours(a, z, 5, |p| {
            assert_eq!(p.first(), Some(&a));
            assert_eq!(p.last(), Some(&z));
            assert!(p.len() <= 5 && p.windows(2).all(|e| path::valid(e[0], e[1])));
            count += 1;
            count >= 8
        });
        assert_eq!(count, 8);
    }
}
