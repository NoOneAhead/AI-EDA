//! Replace direct plane stubs by local sensing or reference connections.
//! Work on a candidate, preserve all other nets, verify the final graph.
use super::*;

fn cut_leaf(r: &mut Run, mut at: Pt, layer: usize) -> Res<Vec<Pt>> {
    let mut cut = vec![at];
    loop {
        let mut hits = r
            .lines
            .iter()
            .enumerate()
            .filter(|(_, (a, b, l))| (*a == at || *b == at) && *l == layer);
        let (i, &(a, b, _)) = hits.next().ok_or("E_LEAF missing track")?;
        require(hits.next().is_none(), "shared regulator fanout")?;
        at = if a == at { b } else { a };
        cut.push(at);
        r.lines.remove(i);
        if let Some(i) = r.vias.iter().position(|v| v.at == at) {
            require(
                !r.lines.iter().any(|(x, y, _)| x == &at || y == &at),
                "shared regulator via",
            )?;
            r.vias.remove(i);
            return Ok(cut);
        }
    }
}

pub(in crate::hdi) fn connect(board: &Board, all: &mut [Run], src: &str, dst: &str) -> V {
    let pin = |id: &str| {
        board
            .pins
            .iter()
            .find(|p| p.id == id)
            .ok_or("E_LEAF contact")
    };
    let (a, z) = (pin(src)?, pin(dst)?);
    require(
        a.net == z.net && a.l == z.l && !board.d.locked.contains(&a.net),
        "same-face local pickup",
    )?;
    let r = all
        .iter_mut()
        .find(|r| r.net == a.net)
        .ok_or("E_LEAF net")?;
    require(r.width_um.is_empty(), "unsupported tracking width")?;
    let old = cut_leaf(r, a.at, a.l)?;
    let mut candidates = vec![];
    for i in 0..old.len() {
        let anchor = old[i];
        let mut extend = |tail: &[Pt]| {
            let mut path = old[..=i].to_vec();
            path.extend_from_slice(tail);
            path.push(z.at);
            path.dedup();
            candidates.push(path);
        };
        let d = z.at.minus(anchor);
        let size = d.0.abs().min(d.1.abs());
        let diagonal = Pt(size * d.0.signum(), size * d.1.signum());
        extend(&[anchor.plus(diagonal)]);
        extend(&[z.at.minus(diagonal)]);
        extend(&[Pt(anchor.0, z.at.1)]);
        extend(&[Pt(z.at.0, anchor.1)]);
        for axis in [Pt(1, 0), Pt(0, 1)] {
            for k in -48..=48 {
                if k == 0 {
                    continue;
                }
                let step = k * board.d.grid;
                let p = anchor.plus(Pt(axis.0 * step, axis.1 * step));
                let v = z.at.minus(p);
                let n = v.0.abs().min(v.1.abs());
                let diag = Pt(n * v.0.signum(), n * v.1.signum());
                extend(&[p, p.plus(diag)]);
                extend(&[p, z.at.minus(diag)]);
                extend(&[p, Pt(p.0, z.at.1)]);
                extend(&[p, Pt(z.at.0, p.1)]);
            }
        }
    }
    let len = |v: &Vec<Pt>| {
        v.windows(2)
            .map(|x| (x[0].d2(x[1]) as f64).sqrt().round() as i64)
            .sum::<i64>()
    };
    candidates.sort_by_key(len);
    let start = all.iter().position(|r| r.net == a.net).unwrap();
    let board_width = board.width(&a.net);
    let mut world = World::new(board)?;
    for run in all.iter() {
        world.insert(run)?;
    }
    let mut attempts = 0;
    for pts in candidates {
        if pts.windows(3).any(|p| {
            let p0 = p[1].minus(p[0]);
            let p1 = p[2].minus(p[1]);
            i64::from(p0.0) * i64::from(p1.0) + i64::from(p0.1) * i64::from(p1.1) < 0
        }) {
            continue;
        }
        attempts += 1;
        if pts.windows(2).all(|p| {
            let u = p[0].minus(p[1]);
            let s = Shape::stroke(p[0], p[1], board_width);
            (u.0 == 0 || u.1 == 0 || u.0.abs() == u.1.abs())
                && world.clear(&a.net, s, a.l)
                && world.near(s, a.l, 0).all(|(_, m)| {
                    m.k != a.net
                        || !m.s.touches(s)
                        || m.pin
                            .is_some_and(|i| [src, dst].contains(&board.pins[i].id.as_str()))
                        || (m.pin.is_none() && m.s.touches(z.shape()))
                })
        }) {
            all[start]
                .lines
                .extend(pts.windows(2).map(|p| (p[0], p[1], a.l)));
            return Ok(
                json!({"source":src,"target":dst,"removed":old,"path":pts,"tried":attempts,"length_um":len(&pts)}),
            );
        }
    }
    Err(format!("E_LEAF local access {src} to {dst}"))
}

pub(super) fn local(sol: &Value, lib: &Value) -> V {
    let board = Board::compile(parse(&sol["board"])?, lib)?;
    let mut runs: Vec<Run> = parse(&sol["routes"])?;
    require(board.verify(&runs)?.is_empty(), "original pickup geometry")?;
    let mut branches = vec![];
    for (src, dst) in [
        ("UP.6", "COUT.1"),
        ("UP.1", "UP.9"),
        ("UP.4", "UP.9"),
        ("UP.5", "UP.9"),
    ] {
        branches.push(connect(&board, &mut runs, src, dst)?);
    }
    require(board.verify(&runs)?.is_empty(), "local pickup geometry")?;
    let mut replay = route::execute(
        &json!({"op":"repair","solver":"guided","detail":true,
        "previous":{"routes":runs},"dirty":[],"board_limit":350000}),
        board,
        lib,
        None,
    )?;
    require(
        replay["ok"] == true && replay["routes"] == json!(runs),
        "regulator repair replay",
    )?;
    replay["local_sense"] = json!({"branches":branches,"prior_um":sol["length_um"],"prior_vias":sol["via"],
        "scope":"Copper path only. No guarantee of Kelvin accuracy, dynamic stability or EMI."});
    Ok(replay)
}
