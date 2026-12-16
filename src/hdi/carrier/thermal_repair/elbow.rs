//! Make room for an existing plane connection by moving the middle of an
//! adjacent bypass trace. Retain the tied input's supply endpoint. Only a
//! simple surface leaf can exchange the order of its last two bends.
use super::*;

#[derive(Clone, Copy)]
struct Axes(bool);
impl Axes {
    fn from(a: Pt, z: Pt) -> Res<Self> {
        require(
            (a.0 == z.0) ^ (a.1 == z.1),
            "plane feed needs a straight axis",
        )?;
        Ok(Self(a.0 == z.0))
    }
    fn point(&self, p: Pt) -> Pt {
        if self.0 { Pt(p.1, p.0) } else { p }
    }
}

type Edge = (Pt, Pt, i32);

fn reverse_end(steps: &mut [Edge], axis: Axes, toward: i32, lead: i32) -> Res<()> {
    let n = steps.len();
    require(n >= 3 && toward.abs() == 1, "short or unoriented tail")?;
    let (a, z, w) = steps[n - 2];
    let (u, v, t) = steps[n - 1];
    let Pt(x, y) = axis.point(a);
    let Pt(s, k) = axis.point(z);
    let Pt(h, j) = axis.point(v);
    require(
        z == u
            && y == k
            && s != x
            && (j - k).abs() == (h - s).abs()
            && j != k
            && (s - x).signum() == toward
            && (h - s).signum() == toward,
        "unsupported tied-input corner",
    )?;
    let join = axis.point(Pt(x + toward * (j - y).abs(), j));
    steps[0].2 = lead;
    steps[n - 2] = (a, join, t);
    steps[n - 1] = (join, v, w);
    Ok(())
}

fn replace(r: &mut Run, edits: Map<usize, Vec<Edge>>) -> Res<()> {
    let old = std::mem::take(&mut r.lines);
    let widths = std::mem::take(&mut r.width_um);
    require(edits.keys().all(|i| *i < old.len()), "missing trace")?;
    for (i, e) in old.into_iter().enumerate() {
        if let Some(sequence) = edits.get(&i) {
            require(e.2 == 1, "must preserve buried traces")?;
            for &(p, q, width) in sequence {
                require(
                    path::valid(p, q) && p != q && width > 0 && width % 2 == 0,
                    "bad replacement",
                )?;
                r.width_um.insert(r.lines.len(), width);
                r.lines.push((p, q, 1));
            }
        } else {
            if let Some(&w) = widths.get(&i) {
                r.width_um.insert(r.lines.len(), w);
            }
            r.lines.push(e);
        }
    }
    Ok(())
}

fn hookup(r: &Run, p: Pt) -> Res<(usize, Pt)> {
    let vias: Set<_> = r.vias.iter().map(|v| v.at).collect();
    let mut options = r.lines.iter().enumerate().filter_map(|(i, &(a, z, l))| {
        let other = if a == p {
            z
        } else if z == p {
            a
        } else {
            return None;
        };
        (l == 1 && vias.contains(&other)).then_some((i, other))
    });
    let hook = options.next().ok_or("no adjacent plane via")?;
    require(options.next().is_none(), "ambiguous plane via")?;
    Ok(hook)
}

struct SetUp<'a> {
    center: &'a Pin,
    main: &'a Pin,
    tied: &'a Pin,
    cap: &'a Pin,
    axis: Axes,
    feed: usize,
    via: Pt,
}
fn identify<'a>(
    b: &'a Board,
    runs: &[Run],
    hot: Pt,
    watts: &Map<String, f64>,
    protected: &Set<String>,
) -> Res<SetUp<'a>> {
    let powered = |p: &Pin| watts.get(&p.id).is_some_and(|w| *w > 0.);
    let mut hits = b.pins.iter().filter(|p| {
        p.l == 1
            && p.land.is_some()
            && powered(p)
            && b.plane(&p.net).is_some()
            && p.shape().touches(Shape::circle(hot, 0))
    });
    let center = hits.next().ok_or("no heated plane land")?;
    require(
        hits.next().is_none() && unlocked(b, &center.net),
        "locked or ambiguous hot land",
    )?;
    let (feed, via) = hookup(&runs[index(runs, &center.net)?], center.at)?;
    let axis = Axes::from(center.at, via)?;
    let Pt(x, y) = axis.point(center.at);
    let owner = center.id.rsplit_once('.').ok_or("missing package")?.0;
    let row: Vec<_> = b
        .pins
        .iter()
        .filter(|p| {
            p.id.rsplit_once('.').is_some_and(|v| v.0 == owner)
                && p.l == 1
                && p.land.is_some()
                && p.net != center.net
                && axis.point(p.at).0 == x
        })
        .collect();
    let mut choices = vec![];
    for &main in row.iter().filter(|p| powered(p) && p.role == "power") {
        let Pt(_, sy) = axis.point(main.at);
        let mut ties = row.iter().copied().filter(|pin| {
            pin.net == main.net
                && (axis.point(pin.at).1 - y).signum() * (sy - y).signum() == -1
                && leaf::eligible(b, center, pin, protected)
        });
        let Some(tied) = ties.next() else { continue };
        if ties.next().is_some() {
            continue;
        }
        for (p, z, _) in &b.d.rules.near {
            let other = if p == &main.id {
                z
            } else if z == &main.id {
                p
            } else {
                continue;
            };
            if let Some(cap) = b.pins.iter().find(|f| {
                f.id == *other
                    && f.l == 1
                    && f.net == main.net
                    && f.id.rsplit_once('.').is_some_and(|v| v.0 != owner)
                    && axis.point(f.at).1 == sy
            }) {
                choices.push((main, tied, cap));
            }
        }
    }
    choices.sort_by(|a, z| {
        watts[&z.0.id]
            .total_cmp(&watts[&a.0.id])
            .then(a.0.id.cmp(&z.0.id))
            .then(a.2.id.cmp(&z.2.id))
    });
    let (main, tied, cap) = choices
        .into_iter()
        .next()
        .ok_or("no aligned bypass and tied input")?;
    Ok(SetUp {
        center,
        main,
        tied,
        cap,
        axis,
        feed,
        via,
    })
}

pub(super) fn bend(
    b: &Board,
    runs: &[Run],
    hot: Pt,
    watts: &Map<String, f64>,
    protected: &Set<String>,
) -> Res<(Vec<Run>, Value)> {
    let SetUp {
        center,
        main,
        tied,
        cap,
        axis,
        feed,
        via,
    } = identify(b, runs, hot, watts, protected)?;
    let width: i32 = parse(&b.d.rules.power.as_ref().ok_or("no spreading rule")?["spread_max_um"])?;
    require(
        width > 0 && width <= 10000 && width % 2 == 0,
        "unsupported spreading limit",
    )?;
    let grid = b.d.grid;
    let g = axis.point(center.at);
    let h = axis.point(main.at);
    let c = axis.point(cap.at);
    let toward = (h.0 - c.0).signum();
    let out = (h.1 - g.1).signum();
    let mut half = width / 2;
    let mut sep = width + b.d.gap;
    for p in [main, tied] {
        let s = p.shape();
        require(s.radius == 0, "aligned rectangular lands required")?;
        let d = (axis.point(p.at).1 - g.1).abs() - b.d.gap;
        half = half.min(d - (axis.point(s.hi).1 - axis.point(s.lo).1) / 2);
        sep = sep.min(d);
    }
    let lead = width.min(2 * (sep - half));
    let path_index = index(runs, &main.net)?;
    let plane_index = index(runs, &center.net)?;
    let up = &runs[path_index];
    let arm = &runs[plane_index];
    require(
        half * 2 >= b.trace_width(arm, feed) && lead >= b.width(&main.net),
        "no room to spread",
    )?;
    let limit = ((h.0 - c.0).abs() - 1) / (2 * grid);
    let turns = ((width - lead + 2 * grid - 1) / (2 * grid))
        .max(1)
        .min(limit);
    require(
        turns > 0 && turns <= 6 && toward != 0 && out != 0,
        "bypass excursion",
    )?;
    let offset = turns * grid;
    let middle = width.min(lead + 2 * offset);
    let a = axis.point(Pt(c.0 + toward * offset, c.1 + out * offset));
    let z = axis.point(Pt(h.0 - toward * offset, h.1 + out * offset));
    let straight = up
        .lines
        .iter()
        .position(|&(u, v, l)| {
            l == 1 && ((u == main.at && v == cap.at) || (u == cap.at && v == main.at))
        })
        .ok_or("bypass not straight")?;
    let branch = leaf::removable(b, up, tied).ok_or("shared input or protected vertex")?;
    require(!branch.contains(&straight), "input crosses bypass")?;
    let mut tail = vec![];
    let mut at = tied.at;
    for &i in &branch {
        let (u, v, _) = up.lines[i];
        let next = if u == at { v } else { u };
        tail.push((at, next, b.trace_width(up, i)));
        at = next;
    }
    require(at == main.at, "different leaf tap")?;
    reverse_end(&mut tail, axis, toward, lead)?;
    let mut edits = Map::from([
        (
            straight,
            vec![(cap.at, a, lead), (a, z, middle), (z, main.at, lead)],
        ),
        (branch[0], tail),
    ]);
    for &i in &branch[1..] {
        edits.insert(i, vec![]);
    }
    let mut next = runs.to_vec();
    replace(&mut next[path_index], edits)?;
    let shoulder = 2 * grid;
    let t = axis.point(via);
    require((g.0 - t.0).abs() > shoulder, "short via escape")?;
    let k = axis.point(Pt(t.0 + shoulder * (g.0 - t.0).signum(), t.1));
    let span = Shape::stroke(k, via, 0);
    let clearance = main
        .shape()
        .clearance(span)
        .min(tied.shape().clearance(span));
    let end = width.min(2 * (clearance.floor() as i32 - b.d.gap));
    require(end > 2 * half, "insufficient shoulder clearance")?;
    let arm = &mut next[plane_index];
    arm.lines[feed] = (center.at, k, 1);
    arm.width_um.insert(feed, 2 * half);
    arm.width_um.insert(arm.lines.len(), end);
    arm.lines.push((k, via, 1));
    Ok((
        next,
        json!({"operation":"exchange_corner","plane":center.id,"supply":main.id,"tied":tied.id,
        "bypass":cap.id,"excursion_um":offset,"plane_width_um":2*half,
        "lead_um":lead,"middle_um":middle,"shoulder_um":shoulder,"end_um":end}),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn bend_preserves_endpoints_and_widths_under_rotation() {
        for axis in [Axes(false), Axes(true)] {
            for sign in [1, -1] {
                let p = |x, y| axis.point(Pt(sign * x, y));
                let mut t = [
                    (p(-3, -3), p(0, 0), 250),
                    (p(0, 0), p(6, 0), 300),
                    (p(6, 0), p(10, 4), 400),
                ];
                reverse_end(&mut t, axis, sign, 500).unwrap();
                assert_eq!(
                    t,
                    [
                        (p(-3, -3), p(0, 0), 500),
                        (p(0, 0), p(4, 4), 400),
                        (p(4, 4), p(10, 4), 300)
                    ]
                );
                t[2].1 = p(10, 7);
                assert!(reverse_end(&mut t, axis, sign, 500).is_err());
            }
        }
    }
}
