//! Mixed-pitch surface/through connector pairs. The barrel pitch and rail
//! pitch are independent. Fan in both polarities before laying the trunks.
use super::*;
fn station(a: Pt, z: Pt) -> Pt {
    Pt((a.0 + z.0) / 2, (a.1 + z.1) / 2)
}
#[derive(Copy, Clone)]
struct Axis {
    u: Pt,
    v: Pt,
}
impl Axis {
    fn of(delta: Pt) -> Self {
        let u = if delta.0.abs() >= delta.1.abs() {
            Pt(delta.0.signum(), 0)
        } else {
            Pt(0, delta.1.signum())
        };
        Self { u, v: u.rotate(90) }
    }
    fn shift(self, p: Pt, x: i32, y: i32) -> Pt {
        Pt(
            p.0 + x * self.u.0 + y * self.v.0,
            p.1 + x * self.u.1 + y * self.v.1,
        )
    }
    fn view(self, p: Pt) -> Pt {
        Pt(
            self.u.0 * p.0 + self.u.1 * p.1,
            self.v.0 * p.0 + self.v.1 * p.1,
        )
    }
    fn at(self, x: i32, y: i32) -> Pt {
        self.shift(Pt(0, 0), x, y)
    }
    /// Offset a matched trunk as a pair. The two corners advance the
    /// inside rail by opposite amounts, preserving the centre distance
    /// on both the longitudinal and transverse straight sections.
    fn shifted_rail(
        self,
        pitch: i32,
        span: (Pt, Pt),
        sense: i32,
        guard: i32,
        compensation: i32,
    ) -> Res<Vec<Pt>> {
        let (a, z) = span;
        let Pt(x, y) = self.view(z.minus(a));
        let side = y.signum();
        let mid = x / 2 - side * sense * pitch / 2;
        let cut = guard;
        require(
            y.abs() > 2 * cut && mid.min(x - mid) > 4 * guard,
            "short shifted pair",
        )?;
        let pt = |u, v| self.shift(a, u, v);
        let mut path = vec![a];
        if compensation > 0 {
            let ctr = (mid - cut) / 2;
            for (u, v) in [
                (ctr - guard, 0),
                (ctr - guard, sense * compensation),
                (ctr + guard, sense * compensation),
                (ctr + guard, 0),
            ] {
                path.push(pt(u, v));
            }
        }
        path.extend([
            pt(mid - cut, 0),
            pt(mid, side * cut),
            pt(mid, y - side * cut),
            pt(mid + cut, y),
            z,
        ]);
        Ok(path)
    }
}
fn ticket(m: &mut Meter, k: &str) -> bool {
    if m.left(k) == 0 {
        return false;
    }
    m.spend(k, 1);
    true
}
fn arm(w: &World, k: &str, a: Pt, z: Pt, m: &mut Meter, avoid: &[(Pt, Pt, usize)]) -> Option<Run> {
    let d = z.minus(a);
    let n = d.0.abs().min(d.1.abs());
    let diag = Pt(n * d.0.signum(), n * d.1.signum());
    let mut path = Run {
        net: k.into(),
        ..Run::default()
    };
    let mid = station(a, z);
    let mut bends = vec![
        (a.plus(diag), z),
        (z.minus(diag), z),
        (Pt(a.0, z.1), z),
        (Pt(z.0, a.1), z),
        (Pt(a.0, mid.1), Pt(z.0, mid.1)),
        (Pt(mid.0, a.1), Pt(mid.0, z.1)),
    ];
    let step = w.b.d.line + w.b.spacing(k);
    let radius = w.b.via(a, None).anti / 2 + w.b.d.line / 2;
    for dy in [step, radius, 2 * step, 3 * step] {
        for sign in [1, -1] {
            let dx = dy * sign;
            bends.push((Pt(a.0, z.1 + dx), Pt(z.0, z.1 + dx)));
            bends.push((Pt(z.0 + dx, a.1), Pt(z.0 + dx, z.1)));
        }
    }
    for (p, q) in bends {
        if !ticket(m, k) {
            return None;
        }
        path.lines.clear();
        append(&mut path, a, p, 1);
        append(&mut path, p, q, 1);
        append(&mut path, q, z, 1);
        if path.lines.iter().enumerate().all(|(index, &(x, y, _))| {
            let segment = Shape::stroke(x, y, w.b.d.line);
            w.clear(k, segment, 1)
                && w.holes.iter().all(|(net, v)| {
                    net == k
                        || *net == w.b.d.ground
                        || !segment.touches(Shape::circle(v.at, v.anti))
                })
                && avoid.iter().all(|&(p, q, _)| {
                    if index == 0 && [p, q].contains(&x) {
                        let dest = if p == x { q } else { p };
                        direction(dest.minus(x)) != direction(y.minus(x))
                    } else {
                        !Shape::stroke(p, q, 0).touches(Shape::stroke(x, y, 0))
                    }
                })
                && path
                    .lines
                    .iter()
                    .take(index)
                    .enumerate()
                    .all(|(i, &(p, q, _))| {
                        if i + 1 == index {
                            direction(p.minus(q)) != direction(y.minus(x))
                        } else {
                            !Shape::stroke(p, q, 0).touches(Shape::stroke(x, y, 0))
                        }
                    })
        }) {
            return Some(path);
        }
    }
    None
}
#[derive(Clone)]
struct Port {
    leads: [Run; 2],
    tail: [Vec<(Pt, Pt, usize)>; 2],
    x: i32,
}
struct Search<'a> {
    b: &'a Board,
    c: &'a Pair,
    fixed: &'a [Run],
    ends: [[Pt; 2]; 2],
    branches: [[Option<Pt>; 2]; 2],
    axis: Axis,
    pitch: i32,
    outside: [i32; 2],
}
impl Search<'_> {
    fn connector(
        &self,
        side: usize,
        center: i32,
        phase: i32,
        along: i32,
        m: &mut Meter,
    ) -> Option<Port> {
        let mut w = replay(self.b, self.fixed).ok()?;
        let mut leads = [Run::default(), Run::default()];
        let mut tails = [vec![], vec![]];
        let pads = self.ends[side];
        for (j, r) in leads.iter_mut().enumerate() {
            let k = &self.c.nets[j];
            if !ticket(m, k) {
                return None;
            }
            let at = self.axis.at(
                along,
                center
                    + phase
                        * if j == 0 {
                            self.pitch / 2
                        } else {
                            -self.pitch / 2
                        },
            );
            let via = self.b.via(at, None);
            if !w.drill(k, &via) {
                return None;
            }
            r.net = k.clone();
            r.vias.push(via);
            w.insert(r).ok()?;
        }
        for j in [0, 1] {
            let r = &mut leads[j];
            let dst = r.vias[0].at;
            let wire = arm(&w, &r.net, pads[j], dst, m, &[])?;
            w.insert(&wire).ok()?;
            r.lines = wire.lines;
        }
        for j in [0, 1] {
            if let Some(pin) = self.branches[side][j] {
                let r = &mut leads[j];
                let mut taps = Set::new();
                for &(p, q, _) in &r.lines {
                    for at in [p, q, Pt(pin.0, p.1), Pt(p.0, pin.1)] {
                        if Shape::stroke(p, q, 0).touches(Shape::circle(at, 0)) {
                            taps.insert((at.d2(pin), at));
                        }
                    }
                }
                let mut done = false;
                for (_, end) in taps {
                    let mut path = r.lines.clone();
                    if let Some(k) = path.iter().position(|&(p, q, _)| {
                        p != end
                            && q != end
                            && Shape::stroke(p, q, 0).touches(Shape::circle(end, 0))
                    }) {
                        let (p, q, l) = path[k];
                        path[k] = (p, end, l);
                        path.insert(k + 1, (end, q, l));
                    }
                    if let Some(branch) = arm(&w, &r.net, end, pin, m, &path)
                        && branch.length() <= i64::from(self.c.max_stub_um.unwrap_or(0))
                    {
                        w.insert(&branch).ok()?;
                        tails[j] = branch.lines;
                        r.lines = path;
                        done = true;
                        break;
                    }
                }
                if !done {
                    return None;
                }
            }
        }
        Some(Port {
            leads,
            tail: tails,
            x: along,
        })
    }

    fn shifted(&self, mid: [i32; 2], outside: [i32; 2], m: &mut Meter) -> Option<Vec<Run>> {
        let pitch = self.pitch;
        if mid[0].abs_diff(mid[1]) <= 2 * pitch as u32 || self.c.pitch % 2 != 0 {
            return None;
        }
        let centers = |i: usize| {
            let out = if outside[i] == 0 { 1 } else { outside[i] };
            let mut lanes = vec![];
            for sign in [0, 2, 1, 3, -1, -2, 4, -3, -4] {
                lanes.push(mid[i] + out * sign * pitch / 2);
            }
            lanes
        };
        for phase in [1, -1] {
            let mut ports = [vec![], vec![]];
            for i in [0, 1] {
                let [a, z] = self.ends[i].map(|p| self.axis.view(p).0);
                let x = if i == 0 { a.max(z) } else { a.min(z) };
                for center in centers(i) {
                    for k in [2, 3, 4, 1, 5, 6] {
                        let along = x + k * pitch / 2 * if i == 0 { 1 } else { -1 };
                        if let Some(p) = self.connector(i, center, phase, along, m) {
                            ports[i].push((center, p));
                        }
                    }
                }
                if ports[i].is_empty() {
                    break;
                }
            }
            for (a, x) in &ports[0] {
                for (z, y) in &ports[1] {
                    if self.c.nets.iter().any(|k| !ticket(m, k)) {
                        return None;
                    }
                    if let Ok(all) = self.link([x, y], phase, [*a, *z], m) {
                        return Some(all);
                    }
                }
            }
        }
        None
    }

    fn link(
        &self,
        ends: [&Port; 2],
        phase: i32,
        centers: [i32; 2],
        m: &mut Meter,
    ) -> Res<Vec<Run>> {
        let b = self.b;
        let c = self.c;
        let guard = b.d.line + b.spacing(&c.nets[0]).max(b.spacing(&c.nets[1]));
        let mut rails = [Run::default(), Run::default()];
        let mut span = [(Pt(0, 0), Pt(0, 0)); 2];
        for (j, r) in rails.iter_mut().enumerate() {
            r.net = c.nets[j].clone();
            let sign = if j == 0 { phase } else { -phase };
            let mut tips = [Pt(0, 0); 2];
            for (i, end) in ends.iter().enumerate() {
                let leg = &end.leads[j];
                let via = &leg.vias[0];
                r.lines.extend_from_slice(&leg.lines);
                r.vias.push(via.clone());
                let id = if i == 0 { 1 } else { -1 };
                let gap = via.anti / 2 + b.d.line / 2;
                let p = self.axis.shift(via.at, id * gap, 0);
                let h = (self.pitch - c.pitch) / 2;
                let z = self.axis.shift(p, id * h, -sign * h);
                append(r, via.at, p, b.n());
                append(r, p, z, b.n());
                tips[i] = z;
            }
            span[j] = (tips[0], tips[1]);
        }
        let delta = rails[0].length() - rails[1].length();
        for (j, r) in rails.iter_mut().enumerate() {
            let (a, z) = span[j];
            require(self.axis.view(z.minus(a)).0 > 4 * guard, "short corridor")?;
            let h = if delta.abs() > i64::from(c.skew) && j == usize::from(delta > 0) {
                (((delta.abs() + 1) / 2) as i32).max(guard)
            } else {
                0
            };
            if centers[0] != centers[1] {
                let sense = if j == 0 { phase } else { -phase };
                let path = self.axis.shifted_rail(c.pitch, (a, z), sense, guard, h)?;
                for pair in path.windows(2) {
                    append(r, pair[0], pair[1], b.n());
                }
            } else if h > 0 {
                let mid = station(a, z);
                let p = self.axis.shift(mid, -guard, 0);
                let q = self.axis.shift(mid, guard, 0);
                let height = h * if j == 0 { phase } else { -phase };
                let path = [
                    a,
                    p,
                    self.axis.shift(p, 0, height),
                    self.axis.shift(q, 0, height),
                    q,
                    z,
                ];
                for seq in path.windows(2) {
                    append(r, seq[0], seq[1], b.n());
                }
            } else {
                append(r, a, z, b.n());
            }
            for end in ends {
                r.lines.extend_from_slice(&end.tail[j]);
            }
        }
        let mut all = self.fixed.to_vec();
        all.extend(rails);
        let mut w = replay(b, &all)?;
        for (end_id, end) in ends.into_iter().enumerate() {
            let out = self.outside[end_id];
            let a = end.leads[0].vias[0].at;
            let z = end.leads[1].vias[0].at;
            let within = |p: Pt| p.d2(a).max(p.d2(z)) <= i64::from(c.stitch).pow(2);
            if all[0].vias.iter().any(|v| within(v.at)) {
                continue;
            }
            let mut passed = false;
            // Promote the launch reserve before drilling. A nearby fixed
            // hole can clip a normal return, so also try tangential shifts.
            let v = b.via(a, None);
            let clearance = (v.anti + b.plane_web())
                .max(v.tool + b.proc.hole_gap + b.d.rules.drill_reserve_um.unwrap_or_default());
            let step = clearance - (v.anti + b.proc.min_line);
            for offset in [clearance, self.pitch, 2 * clearance] {
                let side = out * (offset + self.pitch / 2);
                let slides = if step > 0 && offset == clearance {
                    (self.pitch / 2 / step).min(4)
                } else {
                    0
                };
                let normal = std::iter::once((0, side))
                    .chain((1..=slides).flat_map(|i| [(i * step, side), (-i * step, side)]));
                for (x, y) in normal.chain([
                    (if end_id == 0 { offset } else { -offset }, 0),
                    (-offset, 0),
                    (offset, 0),
                    (0, -side),
                ]) {
                    if !ticket(m, &b.d.ground) {
                        return Err("E_MIXED return budget".into());
                    }
                    let v = b.via(self.axis.at(end.x + x, centers[end_id] + y), None);
                    if within(v.at) && w.drill(&b.d.ground, &v) {
                        w.insert(&Run {
                            net: b.d.ground.clone(),
                            vias: vec![v.clone()],
                            ..Run::default()
                        })?;
                        all[0].vias.push(v);
                        passed = true;
                        break;
                    }
                }
                if passed {
                    break;
                }
            }
            require(passed, "return clearance")?;
        }
        pair::review(b, &all)?;
        Ok(all)
    }
}
pub(super) fn search(
    b: &Board,
    base: &[Run],
    c: &Pair,
    m: &mut Meter,
) -> Res<(Option<Vec<Run>>, String)> {
    let mut reason = "mixed launch access".to_owned();
    let pins = b.pins.iter().map(|p| (&p.id, p)).collect::<Map<_, _>>();
    let bounds = c.pins.each_ref().map(|v| v.each_ref().map(|k| pins[k]));
    let all_top = bounds.iter().flatten().all(|p| p.l == 1);
    let ends = bounds.map(|a| a.map(|p| p.at));
    let mid = ends.map(|[a, z]| station(a, z));
    let axis = Axis::of(mid[1].minus(mid[0]));
    let mut branches = [[None; 2]; 2];
    let mut allowed = all_top && c.transitions == Some(2) && c.via_pitch_um.is_some();
    for j in [0, 1] {
        for &i in &b.nets[&c.nets[j]] {
            let pin = &b.pins[i];
            if c.pins.iter().any(|a| a[j] == pin.id) {
                continue;
            }
            let side = usize::from(pin.at.d2(mid[1]) < pin.at.d2(mid[0]));
            if branches[side][j].replace(pin.at).is_some() || pin.l != 1 {
                allowed = false;
            }
        }
    }
    if allowed {
        let pitch = c.via_pitch_um.unwrap();
        let outside = [0, 1].map(|side| {
            let owners = &c.pins[side][0].rsplit_once('.').unwrap().0;
            let mut choices = vec![];
            for neighbor in &b.d.coupled {
                if neighbor.nets == c.nets {
                    continue;
                }
                for ep in &neighbor.pins {
                    if ep[0].rsplit_once('.').unwrap().0 == *owners {
                        let loc = station(pins[&ep[0]].at, pins[&ep[1]].at);
                        choices.push((
                            loc.d2(mid[side]),
                            axis.view(mid[side].minus(loc)).1.signum(),
                        ));
                    }
                }
            }
            choices.into_iter().min().map_or(0, |a| a.1)
        });
        let stitch = [0, 1].map(|side| {
            if outside[side] != 0 {
                return outside[side];
            }
            let owner = c.pins[side][0].rsplit_once('.').unwrap().0;
            if !b.d.rules.edge.contains_key(owner) {
                return 1;
            }
            b.pins
                .iter()
                .filter(|v| {
                    !v.net.is_empty()
                        && v.net != b.d.ground
                        && !c.nets.contains(&v.net)
                        && v.id.rsplit_once('.').is_some_and(|(id, _)| id == owner)
                })
                .map(|v| {
                    (
                        mid[side].d2(v.at),
                        axis.view(mid[side].minus(v.at)).1.signum(),
                    )
                })
                .filter(|x| x.1 != 0)
                .min()
                .map_or(1, |a| a.1)
        });
        let search = Search {
            b,
            c,
            fixed: base,
            ends,
            branches,
            axis,
            pitch,
            outside: stitch,
        };
        let a = axis.view(mid[0]).1;
        let z = axis.view(mid[1]).1;
        let half = (a + z) / 2;
        let mut centers = vec![];
        if outside[0] != 0 {
            for k in [2, 3, 1, 4] {
                centers.push(a + outside[0] * k * pitch / 2);
            }
        }
        centers.extend([half, a, z]);
        for i in [1, -1, 2, -2, 3, -3, 4, -4, 6, -6, 8, -8] {
            centers.push(half + i * pitch / 2);
            centers.push(a + i * pitch / 2);
            centers.push(z + i * pitch / 2);
        }
        let mut known = Set::new();
        let mut stage = 0;
        let mut hits = Map::new();
        'probes: for center in centers {
            if !known.insert(center) {
                continue;
            }
            for phase in [-1, 1] {
                let mut ports = [vec![], vec![]];
                for i in [0, 1] {
                    if i == 1 && ports[0].is_empty() {
                        break;
                    }
                    let first = axis.view(ends[i][0]).0;
                    let second = axis.view(ends[i][1]).0;
                    let x = if i == 0 {
                        first.max(second)
                    } else {
                        first.min(second)
                    };
                    for offset in [
                        pitch,
                        3 * pitch / 2,
                        2 * pitch,
                        pitch / 2,
                        5 * pitch / 2,
                        3 * pitch,
                        4 * pitch,
                        5 * pitch,
                        6 * pitch,
                    ] {
                        let along = x + offset * if i == 0 { 1 } else { -1 };
                        if let Some(p) = search.connector(i, center, phase, along, m) {
                            ports[i].push(p);
                        }
                    }
                }
                if !ports[0].is_empty() {
                    stage = stage.max(1);
                }
                for a in &ports[0] {
                    for z in &ports[1] {
                        if c.nets.iter().any(|k| !ticket(m, k)) {
                            break 'probes;
                        }
                        stage = 2;
                        match search.link([a, z], phase, [center; 2], m) {
                            Ok(r) => return Ok((Some(r), "paired".into())),
                            Err(e) => {
                                *hits
                                    .entry(e.split(" Pt(").next().unwrap_or("geometry").to_owned())
                                    .or_insert(0) += 1
                            }
                        }
                    }
                }
                if c.nets.iter().any(|k| m.left(k) == 0) {
                    break 'probes;
                }
            }
        }
        if let Some(r) = search.shifted([a, z], outside, m) {
            return Ok((Some(r), "paired".into()));
        }
        if stage < 2 {
            reason = format!("mixed launch stage {stage}");
        } else {
            reason = format!("{hits:?}");
        }
    }
    let quota = m.left(&c.nets[0]);
    let (result, cost) = pair::link::route(b, c, base, quota);
    m.spend(&c.nets[0], cost);
    match result {
        Ok(r) => Ok((Some(r), "paired".into())),
        Err(e) => Ok((None, format!("{reason}; {e}"))),
    }
}

pub(in crate::hdi::route::endpoints) fn short_tap(
    w: &World,
    p: &Pin,
    remaining: &mut usize,
) -> Option<Run> {
    let land = p.land.as_ref()?;
    let b = w.b;
    let base = b.via(p.at, None);
    let radius = base.land / 2 + b.proc.mask_bridge;
    let clear = base.land / 2 + b.spacing(&p.net);
    let width = (land.mask.0 / 2 + radius).max(land.size.0 / 2 + clear);
    let height = (land.mask.1 / 2 + radius).max(land.size.1 / 2 + clear);
    let rel = b
        .bodies
        .iter()
        .filter(|(a, l)| *l == p.l && a.touches(p.shape()))
        .map(|(a, _)| p.at.minus(station(a.lo, a.hi)))
        .next()
        .unwrap_or(Pt(0, 0));
    let mut options = vec![];
    for step in [0, 2, 5, 9] {
        let d = step * b.d.grid;
        for sign in [-1, 1] {
            options.extend([Pt(sign * (width + d), 0), Pt(0, sign * (height + d))]);
        }
    }
    options.sort_by_key(|d| {
        let toward = i64::from(d.0) * i64::from(rel.0) + i64::from(d.1) * i64::from(rel.1);
        (toward <= 0, d.taxicab(Pt(0, 0)))
    });
    for delta in options {
        *remaining = remaining.checked_sub(1)?;
        let at = p.at.plus(delta);
        let v = b.via(at, None);
        if w.drill(&p.net, &v) && w.clear(&p.net, Shape::stroke(at, p.at, b.d.line), p.l) {
            return Some(Run {
                width_um: Map::new(),
                net: p.net.clone(),
                vias: vec![v],
                lines: vec![(p.at, at, p.l)],
                probe: None,
            });
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn staggered_pair_keeps_gap_length_and_landings_under_rotation() {
        for direction in [Pt(1, 0), Pt(-1, 0), Pt(0, 1), Pt(0, -1)] {
            let frame = Axis::of(direction);
            for shift in [-2500, 3600] {
                let leg = |s, offset| {
                    let start = frame.at(0, s * 150);
                    let finish = frame.at(8000, s * 150 + shift);
                    let path = frame
                        .shifted_rail(300, (start, finish), s, 214, offset)
                        .unwrap();
                    assert_eq!((path[0], *path.last().unwrap()), (start, finish));
                    let mut result = Run::default();
                    for span in path.windows(2) {
                        append(&mut result, span[0], span[1], 8);
                    }
                    result
                };
                let a = leg(1, 0);
                let b = leg(-1, 0);
                assert_eq!(a.length(), b.length());
                assert_eq!(leg(-1, 400).length(), b.length() + 800);
                for &(p, q, _) in &a.lines {
                    for &(x, y, _) in &b.lines {
                        assert!(
                            Shape::stroke(p, q, 110).clearance(Shape::stroke(x, y, 110)) >= 104.
                        );
                    }
                }
            }
            for end in [frame.at(8000, 428), frame.at(1900, 4500)] {
                assert!(frame.shifted_rail(300, (Pt(0, 0), end), 1, 214, 0).is_err());
            }
        }
    }
}
