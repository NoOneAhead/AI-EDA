//! Reuse one barrel, rotate the other one by a quarter turn, and
//! restore the original electrical lengths on the same layer.
use super::*;

pub(super) fn find(b: &Board, runs: &[Run], p: &Pin) -> Vec<Pivot> {
    let mut out = vec![];
    for spec in &b.d.coupled {
        let Some(pitch) = spec.via_pitch_um.filter(|x| *x > 0 && x % 2 == 0) else {
            continue;
        };
        let h = pitch / 2;
        let [Some(i), Some(j)] = spec.nets.each_ref().map(|k| {
            runs.iter().position(|r| {
                r.net == *k && r.width_um.is_empty() && !b.d.rules.width_um.contains_key(k)
            })
        }) else {
            continue;
        };
        for pair in [[i, j], [j, i]] {
            let [a, z] = pair.map(|i| &runs[i]);
            for (tip, (x, y)) in a.vias.iter().zip(&z.vias).enumerate() {
                let (from, corner) = (x.at, y.at);
                if !straight(from, p.at, h)
                    || corner.taxicab(from) != pitch
                    || !axial(corner.minus(from))
                    || *x != b.via(from, None)
                    || *y != b.via(corner, None)
                {
                    continue;
                }
                let (Some((_, pad, _)), Some((_, mate, _))) =
                    (edge(a, from, Some(p.l)), edge(z, corner, Some(p.l)))
                else {
                    continue;
                };
                if !straight(pad, from, h)
                    || !straight(pad, corner, h)
                    || !straight(mate, corner, h)
                {
                    continue;
                }
                for (_, end, layer) in touches(a, from) {
                    if layer == p.l
                        || !axial(end.minus(from))
                        || dot(direction(end.minus(from)), direction(corner.minus(from))) != 0
                    {
                        continue;
                    }
                    let forward = direction(end.minus(from));
                    let to = corner.plus(scaled(forward, pitch));
                    let Some((_, other, _)) = edge(z, corner, Some(layer)) else {
                        continue;
                    };
                    if direction(other.minus(corner)) == forward
                        && axial(other.minus(corner))
                        && other.taxicab(corner) > pitch
                        && straight(to, mate, h)
                        && touches(a, from).len() == 2
                        && touches(z, corner).len() == 2
                    {
                        out.push(Pivot {
                            pair,
                            tip,
                            from,
                            corner,
                            to,
                            layer,
                            h,
                        });
                    }
                }
            }
        }
    }
    out
}

// Back a corner up along its incoming leg, dragging the adjacent
// corner if necessary. Do not branch, move holes or change layers.
fn push(
    b: &Board,
    g: &Goals,
    m: &mut Meter,
    runs: &mut [Run],
    (block, l): (Shape, usize),
    depth: usize,
    h: i32,
) -> Res<()> {
    require(depth > 0, "crowded bend")?;
    let mut hits = vec![];
    for (i, r) in runs.iter().enumerate() {
        if !ordinary(b, g, r) {
            continue;
        }
        for (j, &(x, y, layer)) in r.lines.iter().enumerate() {
            if layer == l
                && (block.lo == block.hi
                    || dot(direction(y.minus(x)), direction(block.hi.minus(block.lo))) != 0)
                && block.too_close(Shape::stroke(x, y, b.d.line), b.spacing(&r.net))
            {
                hits.push((i, j, x, y));
            }
        }
    }
    let Some(&(i, j, x, y)) = hits.first() else {
        return Ok(());
    };
    require(
        m.layers.as_ref().is_none_or(|layers| layers.contains(&l)),
        "excluded relief layer",
    )?;
    let r = &mut runs[i];
    charge(m, &r.net)?;
    let mid = Pt((block.lo.0 + block.hi.0) / 2, (block.lo.1 + block.hi.1) / 2);
    let (a, z) = if x.d2(mid) < y.d2(mid) {
        (x, y)
    } else {
        (y, x)
    };
    require(axial(z.minus(a)) && !hole(r, a), "anchored bend")?;
    r.lines.remove(j);
    let (t, prev, _) = edge(r, a, Some(l)).ok_or("bend junction")?;
    let dir = direction(z.minus(a));
    let side = direction(prev.minus(a));
    require(
        axial(prev.minus(a)) && dot(dir, side) == 0 && prev.taxicab(a) > h,
        "short bend",
    )?;
    let span = [block.lo, block.hi]
        .map(|p| dot(p.minus(a), dir))
        .into_iter()
        .max()
        .unwrap()
        + h;
    require(span > 0 && span < a.taxicab(z), "span")?;
    let u = a.plus(scaled(side, h));
    let v = u.plus(scaled(dir, span));
    let w = a.plus(scaled(dir, span));
    r.lines.remove(t);
    r.lines.push((w, z, l));
    let shove = Shape::stroke(u, v, b.d.line);
    if runs.iter().enumerate().any(|(idx, r)| {
        idx != i
            && ordinary(b, g, r)
            && r.lines.iter().any(|&(x, y, layer)| {
                layer == l && shove.too_close(Shape::stroke(x, y, b.d.line), b.d.gap)
            })
    }) {
        push(b, g, m, runs, (shove, l), depth - 1, h)?;
    }
    runs[i].lines.extend([(prev, u, l), (u, v, l), (v, w, l)]);
    Ok(())
}

fn tune(
    b: &Board,
    m: &mut Meter,
    runs: &mut [Run],
    index: usize,
    layer: usize,
    normal: Pt,
    h: i32,
) -> Res<()> {
    let world = replay(b, runs)?;
    let r = &mut runs[index];
    let pitch = b.d.line + b.d.gap;
    for (j, &(a, z, l)) in r.lines.iter().enumerate() {
        let d = direction(z.minus(a));
        if l != layer || !axial(z.minus(a)) || dot(normal, d) != 0 {
            continue;
        }
        for shift in (h..z.taxicab(a) - 2 * pitch - h).step_by((h / 2).max(1) as usize) {
            let u = a.plus(scaled(d, shift));
            let v = u.plus(scaled(d, 2 * pitch));
            let up = scaled(normal, h);
            let loop_ = [
                (a, u, l),
                (u, u.plus(up), l),
                (u.plus(up), v.plus(up), l),
                (v.plus(up), v, l),
                (v, z, l),
            ];
            charge(m, &r.net)?;
            if loop_
                .iter()
                .all(|&(x, y, l)| world.clear(&r.net, Shape::stroke(x, y, b.d.line), l))
            {
                r.lines.splice(j..j + 1, loop_);
                return Ok(());
            }
        }
    }
    Err("no compensation".into())
}

impl Pivot {
    pub(super) fn turn(
        self,
        b: &Board,
        g: &Goals,
        m: &mut Meter,
        runs: &mut [Run],
        row: &mut Value,
    ) -> Res<()> {
        let Self {
            pair: [i, j],
            tip,
            from,
            corner,
            to,
            h,
            layer,
            ..
        } = self;
        let before = [runs[i].length(), runs[j].length()];
        for (index, old, new) in [(i, from, corner), (j, corner, to)] {
            let r = &mut runs[index];
            charge(m, &r.net)?;
            r.vias[tip].at = new;
            for (a, z, _) in &mut r.lines {
                if *a == old {
                    *a = new;
                }
                if *z == old {
                    *z = new;
                }
            }
        }
        // Keep the original length by folding half the lateral offset
        // into the first corner and taking the other half off its long arm.
        let r = &mut runs[i];
        let (k, end, _) = edge(r, corner, Some(layer)).ok_or("turn")?;
        r.lines.remove(k);
        let (t, next, _) = edge(r, end, Some(layer)).ok_or("turn branch")?;
        let across = direction(corner.minus(from));
        require(
            direction(next.minus(end)) == across && axial(next.minus(end)) && next.taxicab(end) > h,
            "wrong turn",
        )?;
        let u = corner.minus(scaled(across, h));
        let v = end.plus(scaled(across, h));
        r.lines[t] = (v, next, layer);
        r.lines.extend([(corner, u, layer), (u, v, layer)]);
        let land = b.via(to, None);
        for l in land.layers() {
            push(b, g, m, runs, (Shape::circle(to, land.pad(l)), l), 3, h)?;
        }
        tune(b, m, runs, j, layer, direction(corner.minus(to)), h)?;
        let after = [runs[i].length(), runs[j].length()];
        require(before == after, "pair lengths")?;
        crate::hdi::pair::review(b, runs)?;
        row["matched_copper_um"] = json!(after);
        Ok(())
    }
}
