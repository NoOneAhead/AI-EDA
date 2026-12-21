//! Every retained segment must lie on a simple path between distinct barrels.
use super::*;
use std::{cmp::Reverse, collections::BinaryHeap};

type Graph = Map<Pt, Vec<Pt>>;

fn adjacent(lines: &[Edge]) -> Graph {
    let mut out = Graph::new();
    for &(a, z) in lines {
        out.entry(a).or_default().push(z);
        out.entry(z).or_default().push(a);
    }
    out
}

// Add a virtual hub. A stroke belongs to a return path iff it is in a
// vertex-biconnected block containing two hub edges. Degree pruning alone
// would incorrectly keep a loop dangling from a single articulation.
fn prune(lines: &mut Vec<Edge>, roots: &mut Set<Pt>) {
    let hub = Pt(-1, -1);
    let mut adj = Map::<Pt, Vec<(Pt, usize)>>::new();
    for (i, (a, z)) in lines
        .iter()
        .copied()
        .chain(roots.iter().map(|&p| (hub, p)))
        .enumerate()
    {
        adj.entry(a).or_default().push((z, i));
        adj.entry(z).or_default().push((a, i));
    }
    if roots.len() < 2 {
        lines.clear();
        roots.clear();
        return;
    }
    let mut depth = Map::from([(hub, 0usize)]);
    let mut low = depth.clone();
    let mut stack = vec![(hub, 0usize, usize::MAX)];
    let mut pending = vec![];
    let mut kept = Set::new();
    while let Some(&(u, k, incoming)) = stack.last() {
        if let Some(&(v, id)) = adj[&u].get(k) {
            stack.last_mut().unwrap().1 += 1;
            if id == incoming {
                continue;
            }
            if let Some(&d) = depth.get(&v) {
                if d < depth[&u] {
                    low.insert(u, low[&u].min(d));
                    pending.push(id);
                }
            } else {
                let t = depth.len();
                depth.insert(v, t);
                low.insert(v, t);
                pending.push(id);
                stack.push((v, 0, id));
            }
        } else {
            stack.pop();
            let Some(&(p, _, _)) = stack.last() else {
                break;
            };
            low.insert(p, low[&p].min(low[&u]));
            if low[&u] >= depth[&p] {
                let mut block = vec![];
                while let Some(i) = pending.pop() {
                    block.push(i);
                    if i == incoming {
                        break;
                    }
                }
                if p == hub && block.iter().filter(|&&i| i >= lines.len()).count() >= 2 {
                    kept.extend(block.into_iter().filter(|&i| i < lines.len()));
                }
            }
        }
    }
    *lines = kept.into_iter().map(|i| lines[i]).collect();
    let vertices = adjacent(lines);
    roots.retain(|p| vertices.contains_key(p));
}

pub(super) fn length((a, z): Edge) -> i64 {
    i64::from(a.0.abs_diff(z.0)) + i64::from(a.1.abs_diff(z.1))
}

// Along edge u-v the farthest point from a root can be strictly inside.
// Return twice this distance, exactly, even when the maximum is at half a µm.
fn distances(lines: &[Edge], roots: &Set<Pt>) -> Option<Vec<i64>> {
    let graph = adjacent(lines);
    let mut heap = BinaryHeap::new();
    let mut dist = Map::new();
    for &r in roots {
        heap.push(Reverse((0i64, r)));
    }
    while let Some(Reverse((cost, u))) = heap.pop() {
        if dist.contains_key(&u) {
            continue;
        }
        dist.insert(u, cost);
        for &v in graph.get(&u)? {
            if !dist.contains_key(&v) {
                heap.push(Reverse((cost + length((u, v)), v)));
            }
        }
    }
    lines
        .iter()
        .map(|&(u, v)| Some(*dist.get(&u)? + *dist.get(&v)? + length((u, v))))
        .collect()
}

fn merge(lines: &[Edge], roots: &Set<Pt>) -> Option<Vec<Edge>> {
    let graph = adjacent(lines);
    let joint = |p: Pt| {
        let ends = &graph[&p];
        roots.contains(&p) || ends.len() != 2 || (ends[0].0 != ends[1].0 && ends[0].1 != ends[1].1)
    };
    let mut out = vec![];
    for (&u, neighbours) in &graph {
        if (neighbours.len() == 1) != roots.contains(&u) {
            return None;
        }
        if !joint(u) {
            continue;
        }
        for &first in neighbours {
            let (mut a, mut z) = (u, first);
            while !joint(z) {
                let ends = &graph[&z];
                (a, z) = (z, if ends[0] == a { ends[1] } else { ends[0] });
            }
            if u < z {
                out.push((u, z));
            }
        }
    }
    out.sort_unstable();
    Some(out)
}

// Merge only after checking all incidences, clearance and distances on the
// fully split graph. T and cross junctions still exist in the copper. Adjacent
// equal-width collinear capsules have exactly the same union as one capsule.
pub(super) fn strokes(lines: &[Edge]) -> Vec<Edge> {
    let mut sorted = lines.to_vec();
    let axis = |(a, z): Edge| {
        if a.0 == z.0 {
            (true, a.0)
        } else {
            (false, a.1)
        }
    };
    sorted.sort_unstable_by_key(|&e| (axis(e), e));
    let mut out: Vec<Edge> = Vec::new();
    for e in sorted {
        if let Some(last) = out.last_mut()
            && last.1 == e.0
            && axis(*last) == axis(e)
        {
            last.1 = e.1;
        } else {
            out.push(e);
        }
    }
    out.sort_unstable();
    out
}

pub(super) fn bound(mut lines: Vec<Edge>, mut roots: Set<Pt>) -> Option<Plan> {
    for _ in 0..16 {
        prune(&mut lines, &mut roots);
        if lines.is_empty() {
            return None;
        }
        let d = distances(&lines, &roots)?;
        let longest = *d.iter().max()?;
        if longest <= 2 * REACH {
            let compact = merge(&lines, &roots)?;
            let cost = |es: &[Edge]| es.iter().copied().map(length).sum::<i64>();
            if compact.len() > SEGMENTS
                || cost(&compact) != cost(&lines)
                || distances(&compact, &roots)?.into_iter().max()? != longest
            {
                return None;
            }
            return Some(Plan {
                lines: compact,
                roots,
                longest,
            });
        }
        // A removed edge can invalidate a previous shortest path or an
        // entire root, so always prune and recompute before admitting a plan.
        lines = lines
            .into_iter()
            .zip(d)
            .filter_map(|(e, d)| (d <= 2 * REACH).then_some(e))
            .collect();
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rejects_petal_and_ungrounded_branch() {
        let [a, b, c, d, e, f] = [Pt(0, 3), Pt(3, 3), Pt(6, 3), Pt(3, 6), Pt(5, 6), Pt(5, 3)];
        let mut roots = Set::from([a, c]);
        let mut v = vec![(a, b), (b, c), (b, d), (d, e), (e, f), (f, b)];
        prune(&mut v, &mut roots);
        assert_eq!(v, vec![(a, b), (b, c)]);
        let plan = bound(v.clone(), roots).unwrap();
        assert_eq!(plan.longest, 6);
        assert_eq!(plan.lines, vec![(a, c)]);
        assert!(bound(v, Set::from([a])).is_none());
    }
    #[test]
    fn off_node_peak_and_reach() {
        let (a, b) = (Pt(10, 0), Pt(17, 0));
        assert_eq!(bound(vec![(a, b)], Set::from([a, b])).unwrap().longest, 7);
        let c = Pt(10 + 2 * REACH as i32 + 1, 0);
        assert!(bound(vec![(a, c)], Set::from([a, c])).is_none());
    }
}
