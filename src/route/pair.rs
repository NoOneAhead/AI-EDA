//! Synchronous two-lane surface escape. Each frontier state carries *both*
//! paths. No lane is fixed before the other. Only monotone point-to-point
//! escapes are attempted and the normal final DRC and skew gates still apply.
use super::*;
#[derive(Clone)]
struct State {
    head: [Pt; 2],
    dir: [Pt; 2],
    length: [i32; 2],
    bends: i32,
    paths: [Vec<usize>; 2],
    strokes: [Vec<Shape>; 2],
}
pub(super) fn run(
    b: &Board,
    done: &mut BTreeMap<String, Route>,
    name: &str,
    budget: &mut usize,
    search: &Search,
) -> Res<String> {
    let (mate, d) = b
        .constraints
        .partner(name)
        .ok_or("E_PAIR requires hard diff")?;
    let skew = b
        .constraints
        .groups()
        .find(|(ns, _, pair, w)| pair.is_some() && *w == 0 && ns.iter().any(|n| n == name))
        .unwrap()
        .1;
    let nets = [name, mate];
    if nets.iter().any(|&n| {
        b.nets[n].len() != 2 || !b.allowed(n, 1) || !b.stack.paths.get(n).is_some_and(|p| p.sync)
    }) {
        return Err("E_PAIR need both two-pad nets enabled on L1".into());
    }
    let step = b.rules.grid;
    let endpoint = |j: usize| nets.map(|n| b.pads[b.nets[n][j]].entry(step));
    let mut start = endpoint(0);
    let mut end = endpoint(1);
    if start[0].d2(start[1]) + end[0].d2(end[1]) > start[0].d2(end[1]) + start[1].d2(end[0]) {
        std::mem::swap(&mut start[1], &mut end[1])
    }
    let d2 = i64::from(d).pow(2);
    if start[0].d2(start[1]).max(end[0].d2(end[1])) > d2 {
        return Err("E_PAIR endpoints".into());
    }
    done.remove(name);
    done.remove(mate);
    let mut grids = nets.map(|n| Grid::new(b, done, n));
    let width = nets.map(|n| b.width_on(n, 1));
    let gap = b.gap_on(name, 1).max(b.gap_on(mate, 1));
    let dist = |p: Pt, z: Pt| {
        let Pt(x, y) = p.minus(z);
        if b.rules.diagonal {
            x.abs().max(y.abs())
        } else {
            x.abs() + y.abs()
        }
    };
    let mut beam = vec![State {
        head: start,
        dir: [Pt(0, 0); 2],
        length: [0; 2],
        bends: 0,
        paths: [0, 1].map(|i| vec![grids[i].key(start[i], 0)]),
        strokes: Default::default(),
    }];
    let depth = dist(start[0], end[0]).max(dist(start[1], end[1])) / step;
    for round in 0..depth.min(1024) {
        if search
            .deadline
            .is_some_and(|v| std::time::Instant::now() >= v)
        {
            return Err("E_TIMEOUT pair".into());
        }
        let mut next = vec![];
        for (index, s) in beam.iter().enumerate() {
            let choices = [0, 1].map(|i| {
                let p = s.head[i];
                let mut moves = vec![];
                for dx in -1i32..=1 {
                    for dy in -1i32..=1 {
                        if dx == 0 && dy == 0 && p != end[i] || !b.rules.diagonal && dx * dy != 0 {
                            continue;
                        }
                        let dir = Pt(step * dx, step * dy);
                        let at = p.plus(dir);
                        if dist(at, end[i]) > (depth - round - 1) * step
                            || dist(at, end[i]) > dist(p, end[i])
                            || p == end[i] && p != at
                        {
                            continue;
                        }
                        let shape = Shape::stroke(p, at, width[i]);
                        if !grids[i].valid(shape, 1)
                            || s.strokes[1 - i].iter().any(|&v| v.too_close(shape, gap))
                        {
                            continue;
                        }
                        let length = s.length[i] + (p.d2(at) as f64).sqrt().round() as i32;
                        moves.push((at, dir, shape, length));
                    }
                }
                moves
            });
            for &a in &choices[0] {
                for &z in &choices[1] {
                    *budget = budget.checked_sub(1).ok_or("E_BUDGET pair")?;
                    if a.0.d2(z.0) > d2 || a.2.too_close(z.2, gap) {
                        continue;
                    }
                    let bends = s.bends + i32::from(s.dir[0] != a.1) + i32::from(s.dir[1] != z.1);
                    let bias = (a.3 - z.3).abs();
                    let cost =
                        a.3 + z.3 + step * bends + 2 * (bias - skew).max(0) + a.0.taxicab(z.0) / 4;
                    next.push((cost, index, [a, z], bends))
                }
            }
        }
        next.sort_by_key(|v| v.0);
        let mut seen = BTreeSet::new();
        beam = next
            .into_iter()
            .filter_map(|(_, j, moves, bends)| {
                if !seen.insert((moves[0].0, moves[1].0, moves[0].3 - moves[1].3)) {
                    return None;
                }
                let mut s = beam[j].clone();
                s.bends = bends;
                for (i, (at, dir, shape, len)) in moves.into_iter().enumerate() {
                    if at != s.head[i] {
                        s.paths[i].push(grids[i].key(at, 0));
                        s.strokes[i].push(shape);
                        s.head[i] = at;
                        s.dir[i] = dir;
                        s.length[i] = len;
                    }
                }
                Some(s)
            })
            .take(24)
            .collect();
        if beam.is_empty() {
            break;
        }
    }
    for s in beam {
        if s.head != end {
            continue;
        }
        let paths = [0, 1].map(|i| {
            let mut path = Route::default();
            grids[i].append(&mut path, &s.paths[i]);
            path
        });
        if (paths[0].length() - paths[1].length()).abs() <= skew {
            for (n, r) in nets.into_iter().zip(paths) {
                done.insert(n.into(), r);
            }
            return Ok(mate.into());
        }
    }
    Err(format!(
        "E_PAIR no synchronized monotone escape {name},{mate}"
    ))
}
