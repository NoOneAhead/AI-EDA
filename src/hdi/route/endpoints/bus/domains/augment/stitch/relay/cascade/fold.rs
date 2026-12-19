//! Shorten an extended escape into its first elbow. When that exposes
//! crossed chords, exchange their remote transition points on the same
//! layer and repair only the adjacent shoulders.
use super::*;

fn across(fix: &Repair, m: &mut Meter, runs: &mut [Run], tip: Move) -> Res<Option<Gap>> {
    let Repair { h, b, g, .. } = *fix;
    let v = b.via(tip.to, None);
    for (index, r) in runs.iter().enumerate() {
        if !ordinary(b, g, r) || index == tip.index {
            continue;
        }
        let sep = b.spacing(&r.net).max(b.spacing(&runs[tip.index].net));
        for (j, &(a, z, l)) in r.lines.iter().enumerate() {
            if !axial(z.minus(a))
                || !Shape::stroke(a, z, b.d.line).too_close(Shape::circle(v.at, v.pad(l)), sep)
            {
                continue;
            }
            for (end, far) in [(a, z), (z, a)] {
                if !hole(r, end)
                    || !allowed(b, m, l)
                    || end.taxicab(tip.to) + tip.to.taxicab(far) != a.taxicab(z)
                {
                    continue;
                }
                let dir = direction(far.minus(end));
                let site = tip.to.plus(scaled(dir, 2 * h));
                if dot(far.minus(site), dir) <= 0 {
                    continue;
                }
                charge(m, &r.net)?;
                let next = &mut runs[index];
                next.lines[j] = (far, site, l);
                let barrel = b.via(site, None);
                b.validate(&barrel)?;
                next.vias.push(barrel);
                return Ok(Some(Gap {
                    index,
                    a: site,
                    z: end,
                    layer: l,
                }));
            }
        }
    }
    Ok(None)
}

// Stop at a barrel. A two-layer transition may move, a tap may not.
fn move_tip(r: &mut Run, index: usize, old: Pt, new: Pt) -> Res<Gap> {
    let i = r
        .vias
        .iter()
        .position(|v| v.at == old)
        .ok_or("absent transition")?;
    let (j, z, layer) = edge(r, old, None).ok_or("branched transition")?;
    r.vias[i].at = new;
    r.lines.remove(j);
    let mut gap = Gap {
        index,
        a: new,
        z,
        layer,
    };
    if !hole(r, z) {
        extend(r, &mut gap)?;
    }
    Ok(gap)
}

fn cut(r: &mut Run, from: Pt, z: Pt, l: usize) -> Res<()> {
    let mut at = from;
    while at != z {
        let (j, q, _) = edge(r, at, Some(l)).ok_or("branched chord")?;
        r.lines.remove(j);
        require(!hole(r, q) || q == z, "middle barrel")?;
        at = q;
    }
    Ok(())
}

// A blocker on a matched net may slide to a tangent of the endpoint
// land. If necessary shift one shoulder as well. Both slides must keep
// the direction and length sum of the complete matched connection.
fn clear(fix: &Repair, m: &mut Meter, runs: &mut [Run], gap: Gap, log: &mut Value) -> Res<()> {
    let b = fix.b;
    let Gap {
        index,
        a,
        z,
        layer: l,
    } = gap;
    if simple_leg(&mut replay(b, runs)?, m, &mut runs[index], gap).is_ok() {
        return Ok(());
    }
    let plan = paths(a, z, l).into_iter().next().ok_or("empty shoulder")?;
    for (i, r) in runs.iter().enumerate() {
        if !delay::tunable(b, fix.g, r) {
            continue;
        }
        let sep = b.spacing(&r.net).max(b.spacing(&runs[index].net));
        for (j, &(x, y, layer)) in r.lines.iter().enumerate() {
            let dir = direction(y.minus(x));
            if l != layer
                || !axial(dir)
                || !plan.iter().any(|&(p, q, _)| {
                    Shape::stroke(p, q, b.d.line).too_close(Shape::stroke(x, y, b.d.line), sep)
                })
            {
                continue;
            }
            let guard = (b.via(a, None).pad(l) + b.d.line) / 2 + sep;
            for n in [dir.rotate(90), dir.rotate(270)] {
                let distance = [a, z]
                    .map(|p| dot(p.minus(x), n))
                    .into_iter()
                    .max()
                    .unwrap()
                    + guard;
                let Some(moved) = shove::slide(r, j, scaled(n, distance)) else {
                    continue;
                };
                let mut offers = vec![moved.clone()];
                for &p in &[moved.lines[j].0, moved.lines[j].1] {
                    for (k, _, level) in touches(&moved, p) {
                        if j == k || level != l {
                            continue;
                        }
                        for step in 1..=8 {
                            for sign in [-1, 1] {
                                if let Some(q) =
                                    shove::slide(&moved, k, scaled(dir, sign * step * fix.h / 8))
                                {
                                    offers.push(q);
                                }
                            }
                        }
                    }
                }
                for candidate in offers {
                    charge(m, &r.net)?;
                    if !delay::same(b, r, &candidate) {
                        continue;
                    }
                    let mut trial = runs.to_vec();
                    trial[i] = candidate;
                    if let Ok(mut w) = replay(b, &trial)
                        && simple_leg(&mut w, m, &mut trial[index], gap).is_ok()
                    {
                        log["tangent"] = json!([r.net, j, n, distance]);
                        runs.clone_from_slice(&trial);
                        return Ok(());
                    }
                }
            }
        }
    }
    Err("no length-neutral bypass".into())
}

fn partners(fix: &Repair, runs: &[Run], gap: Gap) -> Vec<Gap> {
    let mut out = vec![];
    for (index, r) in runs.iter().enumerate() {
        if index == gap.index || !ordinary(fix.b, fix.g, r) {
            continue;
        }
        for via in &r.vias {
            let a = via.at;
            if a.taxicab(gap.a) > 4 * fix.h {
                continue;
            }
            for other in &r.vias {
                let z = other.at;
                if z == a
                    || z.taxicab(gap.z) > 4 * fix.h
                    || a.d2(gap.z) + gap.a.d2(z) >= a.d2(z) + gap.a.d2(gap.z)
                {
                    continue;
                }
                if cut(&mut r.clone(), a, z, gap.layer).is_ok() {
                    out.push(Gap {
                        index,
                        a,
                        z,
                        layer: gap.layer,
                    });
                }
            }
        }
    }
    out.sort_by_key(|p| p.a.d2(gap.z) + gap.a.d2(p.z));
    out
}

fn transpose(
    fix: &Repair,
    m: &mut Meter,
    runs: &mut [Run],
    a: Gap,
    z: Gap,
    log: &mut Value,
) -> Res<()> {
    let b = fix.b;
    charge(m, &runs[z.index].net)?;
    cut(&mut runs[z.index], z.a, z.z, z.layer)?;
    let tips = [
        move_tip(&mut runs[a.index], a.index, a.z, z.z)?,
        move_tip(&mut runs[z.index], z.index, z.z, a.z)?,
    ];
    for tip in tips {
        clear(fix, m, runs, tip, log)?;
    }
    let mut world = replay(b, runs)?;
    // The closest path around a new land can enclose it. Protect the
    // first half-pitch towards the donor before rebuilding the two chords.
    let signal = runs.last().ok_or("missing launch")?;
    let start = signal.vias.last().ok_or("missing barrel")?.at;
    let delta = a.a.minus(start);
    if axial(delta) && a.a.taxicab(start) == 2 * fix.h {
        let end = start.plus(scaled(direction(delta), fix.h));
        let lane = Run {
            net: signal.net.clone(),
            lines: vec![(start, end, a.layer)],
            ..Default::default()
        };
        charge(m, &signal.net)?;
        if world.clear(&signal.net, Shape::stroke(start, end, b.d.line), a.layer) {
            world.insert(&lane)?;
        }
    }
    for gap in [Gap { z: a.z, ..z }, Gap { z: z.z, ..a }] {
        let r = &mut runs[gap.index];
        let pass = lay(&world, m, &r.net, gap, m.per_net / 12, false)?;
        world.insert(&pass)?;
        r.lines.extend(pass.lines);
    }
    log["exchange"] =
        json!({"nets":[runs[a.index].net,runs[z.index].net],"vias":[a.z,z.z],"layer":a.layer});
    Ok(())
}

pub(super) fn close(
    fix: &Repair,
    m: &mut Meter,
    runs: &mut [Run],
    mv: Move,
    gaps: Vec<Gap>,
    log: &mut Value,
) -> Res<()> {
    let b = fix.b;
    let over = across(fix, m, runs, mv)?;
    let mut w = replay(b, runs)?;
    for gap in gaps.into_iter().rev() {
        let r = &mut runs[gap.index];
        if simple_leg(&mut w, m, r, gap).is_ok() {
            continue;
        }
        if let Ok(path) = lay(&w, m, &r.net, gap, m.per_net / 32, false) {
            w.insert(&path)?;
            r.lines.extend(path.lines);
            continue;
        }
        require(hole(r, gap.z), "blocked inner shoulder")?;
        let mut applied = false;
        let mut issue = "no adjacent crossing".to_string();
        for other in partners(fix, runs, gap) {
            let mut next = runs.to_vec();
            match transpose(fix, m, &mut next, gap, other, log) {
                Ok(()) => {
                    runs.clone_from_slice(&next);
                    applied = true;
                    break;
                }
                Err(s) => issue = s,
            }
        }
        require(applied, &issue)?;
        w = replay(b, runs)?;
    }
    if let Some(gap) = over {
        let wire = &mut runs[gap.index];
        for layer in 2..b.n() {
            if layer != gap.layer
                && allowed(b, m, layer)
                && let Ok(path) = lay(
                    &w,
                    m,
                    &wire.net,
                    Gap { layer, ..gap },
                    m.per_net / 32,
                    false,
                )
            {
                wire.lines.extend(path.lines);
                log["overpass"] = json!([wire.net, gap.a, gap.z, gap.layer, layer]);
                return Ok(());
            }
        }
        return Err("no alternative span between barrels".into());
    }
    Ok(())
}
