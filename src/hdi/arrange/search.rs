use super::*;
pub(super) mod groups;
mod pockets;
mod repetition;

type Ref = (usize, Option<usize>);
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
struct Seat {
    at: Pt,
    r: usize,
}
type State = Vec<Option<Seat>>;

struct Pose {
    rot: i32,
    face: usize,
    height: i32,
    wire_exit: Option<i32>,
    body: Shape,
    preferred: Shape,
    pins: Vec<Pin>,
    mounts: Vec<(Pt, i32)>,
    barrels: Vec<(Pt, i32, i32, String)>,
    envelope: Shape,
    reserve: i32,
}

struct Scene<'a> {
    d: &'a Deck,
    poses: Vec<Vec<Pose>>,
    near: Vec<(Ref, Ref, i32, i32)>,
    repeated: Vec<Set<repetition::Peer>>,
    wires: Vec<Vec<(usize, Ref, i64)>>,
    pairs: Vec<[[Ref; 2]; 2]>,
    stubs: Vec<Vec<(usize, usize, usize)>>,
    step: i32,
    corridor: i32,
    bridge: i32,
    hole_gap: i32,
}

fn pose(d: &Deck, p: &Part, r: i32, lib: &Value) -> Res<Pose> {
    let mut part = p.clone();
    part.at = Pt(0, 0);
    part.rot = r;
    let n = d.copper.len();
    let (body, mut pins) = part.map(lib, n, true)?;
    pins.retain(|x| x.land.is_some());
    let mut mounts = vec![];
    let gap = d.rules.npth_clearance();
    for (id, local, dia) in &d.mounts {
        if *id != p.id {
            continue;
        }
        require(bounded(*local) && between(*dia), "mount")?;
        let pt = project(&part, *local);
        for pin in &pins {
            require(
                !pin.shape().too_close(Shape::circle(pt, *dia), gap),
                &format!("mount-to-pad {} needs {gap}um", pin.id),
            )?;
        }
        mounts.push((pt, *dia));
    }
    let mut barrels = vec![];
    for pin in &pins {
        let a = pin.land.as_ref().unwrap();
        if let Some([tool, _, _]) = a.pth_um {
            barrels.push((pin.at, tool, a.size.0, pin.net.clone()));
        }
        for &[x, y, tool, _, dia] in &a.vip_um {
            barrels.push((pin.at.plus(Pt(x, y)), tool, dia, pin.net.clone()));
        }
    }
    let mut envelope = body;
    for pin in &pins {
        let a = pin.land.as_ref().unwrap();
        let Pt(x, y) = a.size;
        let dx = x.max(a.mask.0) / 2;
        let dy = y.max(a.mask.1) / 2;
        envelope.lo.0 = envelope.lo.0.min(pin.at.0 - dx);
        envelope.lo.1 = envelope.lo.1.min(pin.at.1 - dy);
        envelope.hi.0 = envelope.hi.0.max(pin.at.0 + dx);
        envelope.hi.1 = envelope.hi.1.max(pin.at.1 + dy);
    }
    let height = p.package.as_ref().map_or_else(
        || lib["entries"][&p.mpn]["height"].as_i64().unwrap_or(0) as i32,
        |v| v.height,
    );
    Ok(Pose {
        rot: r,
        face: if p.bottom { n } else { 1 },
        height,
        wire_exit: wire_exit(&part),
        body,
        preferred: body,
        pins,
        mounts,
        barrels,
        envelope,
        reserve: 0,
    })
}

fn spacing(d: &Deck, k: &str) -> i32 {
    d.rules.clearance.get(k).copied().unwrap_or(d.gap)
}
fn holes_clear(p: Pt, t: i32, other: &Pose, at: Pt, gap: i32) -> bool {
    let s = Shape::circle(p, t);
    !other.body.shifted(at).touches(s)
        && other
            .pins
            .iter()
            .all(|x| !x.shape().shifted(at).too_close(s, gap))
        && other
            .mounts
            .iter()
            .all(|&(pt, d)| !Shape::circle(pt.plus(at), d).too_close(s, 300))
}
fn center(p: Pt, z: Pt) -> Pt {
    Pt((p.0 + z.0) / 2, (p.1 + z.1) / 2)
}
fn endpoints(a: Ref, b: Ref, i: usize) -> Option<(Ref, Ref)> {
    if a.0 == i {
        Some((a, b))
    } else if b.0 == i {
        Some((b, a))
    } else {
        None
    }
}

impl<'a> Scene<'a> {
    fn new(d: &'a Deck, lib: &Value, step: i32, corridor: i32, capacity: usize) -> Res<Self> {
        let mut process = Board::process(d, lib)?;
        // Match Board::mask_dam during candidate generation, including
        // the within-package check before spending the placement budget.
        if let Some(dam) = d.rules.mask_dam_um {
            require((process.mask_bridge..=5000).contains(&dam), "mask dam")?;
            process.mask_bridge = dam;
        }
        require(
            bounded(d.size)
                && d.rules.edge_valid(d.size)
                && d.size.0 >= 2000
                && d.size.1 >= 2000
                && d.stack_allowed()
                && between(d.line)
                && d.line <= 1000
                && (0..=1000).contains(&d.gap)
                && d.rules.heat.values().all(|v| *v <= 100000)
                && d.rules.row_weight.is_none_or(|w| (1..=100).contains(&w))
                && d.rules.repeat_weight.is_none_or(|w| (1..=100).contains(&w))
                && d.rules.attract.len() <= 2048
                && d.rules.attract.iter().all(|v| v.2 <= 10000)
                && d.coupled.len() <= 128
                && d.rules
                    .clearance
                    .values()
                    .all(|v| (d.gap..=2000).contains(v))
                && d.npth.len() + d.mounts.len() <= 500
                && d.npth.iter().all(|&(p, t)| hole_ok(p, t, d.size))
                && d.rules
                    .no_body
                    .iter()
                    .map(|a| (a.1, a.2))
                    .chain(d.rules.exclusion.iter().map(|a| (a.1, a.2)))
                    .all(|(p, size)| bounded(p) && body_dim(size.0) && body_dim(size.1)),
            "placement geometry",
        )?;
        let mut poses = vec![];
        let mut names = Map::new();
        let mut nets = Map::<String, Vec<Ref>>::new();
        let mut count = 0;
        for (i, p) in d.parts.iter().enumerate() {
            require(
                ident(&p.id)
                    && bounded(p.at)
                    && matches!(p.rot, 0 | 90 | 180 | 270)
                    && names.insert(p.id.clone(), (i, None)).is_none(),
                "part id or orientation",
            )?;
            let mut choices = vec![];
            for rot in [0, 90, 180, 270] {
                if d.rules.fixed.contains(&p.id) && p.rot != rot
                    || d.rules
                        .rotation
                        .get(&p.id)
                        .is_some_and(|r| !r.contains(&rot))
                    || d.rules
                        .edge
                        .get(&p.id)
                        .is_some_and(|list| list.iter().all(|x| x.2 != rot))
                {
                    continue;
                }
                choices.push(pose(d, p, rot, lib)?);
            }
            let u = choices
                .first()
                .ok_or_else(|| format!("E_HDI rotation {}", p.id))?;
            count += u.pins.len();
            require(count <= capacity, "arrange pin budget")?;
            for (k, pin) in u.pins.iter().enumerate() {
                // A failed in-package gap cannot be repaired by rotating or
                // moving the whole part. Report both contacts before search.
                let a = pin.land.as_ref().unwrap();
                for other in &u.pins[..k] {
                    let b = other.land.as_ref().unwrap();
                    if a.shape(pin.at, a.mask)
                        .too_close(b.shape(other.at, b.mask), process.mask_bridge)
                    {
                        return Err(format!(
                            "E_HDI mask bridge {} {} minimum={}um",
                            other.id, pin.id, process.mask_bridge
                        ));
                    }
                    if pin
                        .shape()
                        .too_close(other.shape(), d.gap.max(spacing(d, &other.net)))
                    {
                        return Err(format!("E_HDI pad gap {} {}", other.id, pin.id));
                    }
                }
                require(
                    names.insert(pin.id.clone(), (i, Some(k))).is_none(),
                    "duplicate pad id",
                )?;
                if !pin.net.is_empty() {
                    nets.entry(pin.net.clone()).or_default().push((i, Some(k)))
                }
            }
            poses.push(choices);
        }
        let lookup = |s: &str| {
            names
                .get(s)
                .copied()
                .ok_or_else(|| format!("E_HDI missing endpoint {s}"))
        };
        let mut near = vec![];
        for (u, v, m) in &d.rules.near {
            near.push((lookup(u)?, lookup(v)?, 0, *m))
        }
        for (u, v, m, n) in &d.rules.distance {
            require(m <= n && *m >= 0, "distance")?;
            near.push((lookup(u)?, lookup(v)?, *m, *n))
        }
        let mut wires = vec![vec![]; poses.len()];
        for (net, refs) in &nets {
            if d.planes.values().any(|n| n == net) || refs.len() > 24 {
                continue;
            }
            for &(i, k) in refs {
                for &other in refs {
                    if i != other.0 {
                        wires[i].push((k.unwrap(), other, 24 / refs.len() as i64))
                    }
                }
            }
        }
        let mut pairs = vec![];
        let mut stubs = vec![vec![]; poses.len()];
        for (k, c) in d.coupled.iter().enumerate() {
            let mut ends = [[(0, None); 2]; 2];
            for (j, side) in c.pins.iter().enumerate() {
                for (leg, id) in side.iter().enumerate() {
                    let pt = lookup(id)?;
                    require(
                        pt.1.is_some()
                            && nets
                                .get(&c.nets[leg])
                                .is_some_and(|pins| pins.contains(&pt)),
                        "pair endpoint polarity",
                    )?;
                    ends[j][leg] = pt;
                }
                require(
                    ends[j][0].0 == ends[j][1].0,
                    "split pair endpoint unsupported in arrange",
                )?;
            }
            for leg in 0..2 {
                for &(i, pad) in &nets[&c.nets[leg]] {
                    if i != ends[0][0].0 && i != ends[1][0].0 {
                        stubs[i].push((k, leg, pad.unwrap()));
                    }
                }
            }
            pairs.push(ends)
        }
        Ok(Self {
            d,
            repeated: repetition::match_ports(d, &poses, &nets, &near[..d.rules.near.len()]),
            poses,
            near,
            wires,
            pairs,
            stubs,
            step,
            corridor,
            bridge: process.mask_bridge,
            hole_gap: process.hole_gap,
        })
    }

    fn at(&self, s: &State, key: Ref) -> Option<Pt> {
        let seat = s[key.0]?;
        Some(
            seat.at.plus(
                key.1
                    .map_or(Pt(0, 0), |k| self.poses[key.0][seat.r].pins[k].at),
            ),
        )
    }

    fn rank(&self, s: &State, i: usize) -> (bool, bool, bool, bool, usize, usize, i64) {
        let p = &self.d.parts[i];
        let n = self
            .near
            .iter()
            .filter_map(|&(x, y, _, _)| endpoints(x, y, i))
            .filter(|(_, z)| s[z.0].is_some())
            .count();
        let b = self.poses[i][0].preferred;
        let area = i64::from(b.hi.0 - b.lo.0) * i64::from(b.hi.1 - b.lo.1);
        (
            self.d.rules.fixed.contains(&p.id),
            self.d.rules.edge.contains_key(&p.id),
            self.pairs
                .iter()
                .any(|pair| pair.iter().any(|end| end[0].0 == i)),
            !self.stubs[i].is_empty(),
            n,
            self.wires[i].len(),
            area,
        )
    }

    fn legal(&self, s: &State, i: usize, seat: Seat) -> bool {
        let d = self.d;
        let p = &d.parts[i];
        let u = &self.poses[i][seat.r];
        let body = u.body.shifted(seat.at);
        let occupied = access_area(body, u.wire_exit, d.size);
        let gap = d.rules.npth_clearance();
        if !body_inside(d, &p.id, body)
            || d.rules.window.get(&p.id).is_some_and(|&(lo, hi)| {
                body.lo.0 < lo.0 || body.lo.1 < lo.1 || body.hi.0 > hi.0 || body.hi.1 > hi.1
            })
            || d.rules.no_body.iter().any(|&(l, pos, sz, h)| {
                l == u.face && u.height > h && body.touches(Shape::rect(pos, sz))
            })
            || d.npth
                .iter()
                .any(|&(a, dia)| !holes_clear(a, dia, u, seat.at, gap))
        {
            return false;
        }
        for &(p, t) in &u.mounts {
            if !hole_ok(seat.at.plus(p), t, d.size) {
                return false;
            }
        }
        for x in &u.pins {
            let shape = x.shape().shifted(seat.at);
            if !shape.inside(d.size, d.rules.copper_edge())
                || d.rules
                    .exclusion
                    .iter()
                    .any(|&(l, a, sz)| l == x.l && shape.touches(Shape::rect(a, sz)))
            {
                return false;
            }
        }
        for (j, v) in s.iter().enumerate() {
            let Some(z) = v else { continue };
            if i == j {
                continue;
            }
            let other = &self.poses[j][z.r];
            if u.face == other.face
                && occupied.touches(access_area(
                    other.body.shifted(z.at),
                    other.wire_exit,
                    d.size,
                ))
            {
                return false;
            }
            if d.rules.guard_mounts {
                let a = mounting_zone(p, body, u.wire_exit, d.size);
                let b = mounting_zone(
                    &d.parts[j],
                    other.body.shifted(z.at),
                    other.wire_exit,
                    d.size,
                );
                if (a.touches(other.envelope.shifted(z.at))
                    && other.pins.iter().any(|pin| covers(a, u.face, pin, z.at)))
                    || (b.touches(u.envelope.shifted(seat.at))
                        && u.pins.iter().any(|pin| covers(b, other.face, pin, seat.at)))
                {
                    return false;
                }
            }
            if !u
                .mounts
                .iter()
                .all(|&(a, t)| holes_clear(a.plus(seat.at), t, other, z.at, gap))
                || !other
                    .mounts
                    .iter()
                    .all(|&(a, t)| holes_clear(a.plus(z.at), t, u, seat.at, gap))
            {
                return false;
            }
            if (!u.barrels.is_empty() || !other.barrels.is_empty())
                && u.envelope
                    .shifted(seat.at)
                    .too_close(other.envelope.shifted(z.at), 2000.max(self.bridge).max(self.hole_gap))
            {
                let clear = |src: &Pose, sat: Pt, dst: &Pose, dat: Pt| -> bool {
                    for (bp, tool, land, net) in &src.barrels {
                        let at = bp.plus(sat);
                        let pad = Shape::circle(at, *land);
                        let bore = Shape::circle(at, *tool);
                        for pin in &dst.pins {
                            let pl = pin.land.as_ref().unwrap();
                            if pad.too_close(
                                pin.shape().shifted(dat),
                                spacing(d, net).max(spacing(d, &pin.net)),
                            ) || pad.too_close(
                                pl.shape(pin.at.plus(dat), pl.mask),
                                self.bridge,
                            ) {
                                return false;
                            }
                        }
                        for (obp, otool, oland, onet) in &dst.barrels {
                            let oat = obp.plus(dat);
                            if bore.too_close(Shape::circle(oat, *otool), self.hole_gap)
                                || pad.too_close(
                                    Shape::circle(oat, *oland),
                                    spacing(d, net).max(spacing(d, onet)),
                                )
                            {
                                return false;
                            }
                        }
                    }
                    true
                };
                if !clear(u, seat.at, other, z.at) || !clear(other, z.at, u, seat.at) {
                    return false;
                }
            }
            // Temporary placement-only allowance around pad envelopes.
            // The router still verifies every clearance on final copper.
            let reserve = u.reserve.max(other.reserve);
            if reserve > 0
                && u.face == other.face
                && u.envelope
                    .shifted(seat.at)
                    .too_close(other.envelope.shifted(z.at), reserve)
            {
                return false;
            }
            if u.face != other.face
                || !u
                    .envelope
                    .shifted(seat.at)
                    .too_close(other.envelope.shifted(z.at), 2000.max(self.bridge))
            {
                continue;
            }
            for a in &u.pins {
                let aa = a.land.as_ref().unwrap();
                for b in &other.pins {
                    let bb = b.land.as_ref().unwrap();
                    if a.shape().shifted(seat.at).too_close(
                        b.shape().shifted(z.at),
                        spacing(d, &a.net).max(spacing(d, &b.net)),
                    ) || aa
                        .shape(a.at.plus(seat.at), aa.mask)
                        .too_close(bb.shape(b.at.plus(z.at), bb.mask), self.bridge)
                    {
                        return false;
                    }
                }
            }
        }
        true
    }
}

impl Scene<'_> {
    fn pair_points(&self, s: &State, end: [Ref; 2]) -> Option<(Pt, Pt)> {
        Some((self.at(s, end[0])?, self.at(s, end[1])?))
    }
    // Separate two-terminal shunts can straddle a differential axis.
    // Anchor their signal contacts at the same longitudinal station
    // with both return pads facing outwards. No absolute board coordinates.
    fn opposed_shunt(&self, s: &State, i: usize, u: &Pose) -> Option<Pt> {
        let &[(k, leg, pad)] = self.stubs[i].as_slice() else {
            return None;
        };
        let pair = &self.d.coupled[k];
        if !pair.inline_shunts() {
            pair.fold_reserve_um?;
        }
        if u.pins.len() != 2 || u.pins[1 - pad].net != self.d.ground {
            return None;
        }
        let (a, b) = self.pair_points(s, self.pairs[k][0])?;
        let (c, z) = self.pair_points(s, self.pairs[k][1])?;
        let x = center(a, b);
        let y = center(c, z);
        let primary = self.pairs[k][0][leg];
        let distance = self
            .near
            .iter()
            .filter_map(|&(p, q, lo, _)| {
                let (here, there) = endpoints(p, q, i)?;
                (here.1 == Some(pad) && there == primary).then_some(lo)
            })
            .max()?;
        let side = if leg == 0 { a } else { b }.minus(x);
        let sign = |p: Pt| Pt(p.0.signum(), p.1.signum());
        let side = sign(side);
        let axis = sign(y.minus(x));
        if side != sign(u.pins[1 - pad].at.minus(u.pins[pad].at))
            || side.0.abs() + side.1.abs() != 1
            || axis.0.abs() + axis.1.abs() != 1
            || axis.0 * side.0 + axis.1 * side.1 != 0
            || distance <= 0
            || distance > self.corridor
        {
            return None;
        }
        let grid = (self.d.grid / 4).max(1);
        let offset = if pair.inline_shunts() {
            a.taxicab(x)
        } else {
            let r = (pair.via_pitch_um? + self.bridge) / 2;
            ((r + grid - 1) / grid) * grid
        };
        Some(
            x.plus(Pt(
                side.0 * offset + axis.0 * distance,
                side.1 * offset + axis.1 * distance,
            ))
            .minus(u.pins[pad].at),
        )
    }
    // Check the unoccupied span for each remaining connector on this
    // edge. An individual free interval must be large enough for the
    // longest unplaced body. This only filters the automatic grouped lanes.
    fn bank_room(&self, state: &State, i: usize) -> bool {
        let choices = &self.d.rules.edge;
        let Some(options) = choices.get(&self.d.parts[i].id) else {
            return true;
        };
        let edge = &options[0].0;
        let along_y = matches!(edge.as_str(), "left" | "right");
        let span = |s: Shape| {
            if along_y {
                (s.lo.1, s.hi.1)
            } else {
                (s.lo.0, s.hi.0)
            }
        };
        let mut occupied = vec![];
        let mut remaining = 0;
        let mut widest = 0;
        for (j, p) in self.d.parts.iter().enumerate() {
            if p.bottom != self.d.parts[i].bottom {
                continue;
            }
            let Some(rows) = choices.get(&p.id).filter(|v| v[0].0 == *edge) else {
                continue;
            };
            if let Some(seat) = state[j] {
                occupied.push(span(self.poses[j][seat.r].body.shifted(seat.at)));
            } else {
                let shortest = self.poses[j]
                    .iter()
                    .filter(|pose| rows.iter().any(|r| r.2 == pose.rot))
                    .map(|p| {
                        let (a, b) = span(p.body);
                        b - a
                    })
                    .min()
                    .unwrap_or(0);
                remaining += shortest;
                widest = widest.max(shortest);
            }
        }
        if remaining == 0 {
            return true;
        }
        occupied.sort_unstable();
        let mut cursor = BODY_EDGE_UM;
        let mut total = 0;
        let mut largest = 0;
        let end = if along_y {
            self.d.size.1
        } else {
            self.d.size.0
        };
        for (lo, hi) in occupied.into_iter().chain([(end - BODY_EDGE_UM, end)]) {
            let room = (lo - cursor).max(0);
            total += room;
            largest = largest.max(room);
            cursor = cursor.max(hi);
        }
        widest <= largest && remaining <= total
    }

    fn seats(&self, s: &State, i: usize, r: usize) -> Set<Pt> {
        let d = self.d;
        let p = &d.parts[i];
        let u = &self.poses[i][r];
        if d.rules.fixed.contains(&p.id) {
            return Set::from([p.at]);
        }
        let mid = center(Pt(0, 0), d.size);
        let mut anchors = Set::new();
        let mut exact = Set::new();
        exact.extend(self.opposed_shunt(s, i, u));
        exact.extend(
            self.repeats(s, i)
                .filter_map(|(at, angle)| (angle == u.rot).then_some(at)),
        );
        anchors.insert(mid);
        if let Some(&(lo, hi)) = d.rules.window.get(&p.id)
            && bounded(lo)
            && bounded(hi)
        {
            anchors.insert(center(lo, hi).minus(center(u.body.lo, u.body.hi)));
        }
        let local = |k: Option<usize>| k.map_or(Pt(0, 0), |j| u.pins[j].at);
        for &(a, b, _, _) in &self.near {
            if let Some((key, other)) = endpoints(a, b, i)
                && let Some(pt) = self.at(s, other)
            {
                anchors.insert(pt.minus(local(key.1)));
            }
        }
        for &(pad, target, _) in &self.wires[i] {
            if let Some(pt) = self.at(s, target) {
                anchors.insert(pt.minus(u.pins[pad].at));
                if anchors.len() > 10 {
                    break;
                }
            }
        }
        for pair in &self.pairs {
            for k in 0..2 {
                let end = pair[k];
                if end[0].0 != i {
                    continue;
                }
                let Some((a, b)) = self.pair_points(s, pair[1 - k]) else {
                    continue;
                };
                let offset = center(local(end[0].1), local(end[1].1));
                let origin = center(a, b).minus(offset);
                let dir = if a.0 == b.0 { Pt(1, 0) } else { Pt(0, 1) };
                for n in [
                    self.corridor,
                    self.corridor + 1000,
                    self.corridor + 2500,
                    self.corridor + 5000,
                ] {
                    let v = Pt(dir.0 * n, dir.1 * n);
                    exact.insert(origin.plus(v));
                    exact.insert(origin.minus(v));
                }
                anchors.insert(origin);
            }
        }
        for &(k, _, pad) in &self.stubs[i] {
            let pair = &self.pairs[k];
            if let (Some((a, b)), Some((c, z))) =
                (self.pair_points(s, pair[0]), self.pair_points(s, pair[1]))
            {
                let x = center(a, b);
                let y = center(c, z);
                let other = self.stubs[i]
                    .iter()
                    .find(|&&(key, _, j)| key == k && j != pad)
                    .map(|v| v.2)
                    .unwrap_or(pad);
                let offset = center(u.pins[pad].at, u.pins[other].at);
                for t in [
                    center(x, y),
                    center(x, center(x, y)),
                    center(y, center(x, y)),
                ] {
                    anchors.insert(t.minus(offset));
                }
            }
        }
        let mut out = exact;
        if d.rules.row_weight.is_some() && !d.rules.edge.contains_key(&p.id) {
            // Add only four legal-to-test aligned seats per placed sibling.
            // These share the original placement counter and legality checks.
            let gap = self.step.max(200);
            for (j, slot) in s.iter().enumerate() {
                let Some(z) = slot else { continue };
                let other = &self.poses[j][z.r];
                if u.face == other.face
                    && u.pins.len() == other.pins.len()
                    && other.rot % 180 == u.rot % 180
                {
                    let a = u.preferred;
                    let b = other.preferred.shifted(z.at);
                    out.extend([
                        Pt(b.lo.0 - a.hi.0 - gap, z.at.1),
                        Pt(b.hi.0 - a.lo.0 + gap, z.at.1),
                        Pt(z.at.0, b.lo.1 - a.hi.1 - gap),
                        Pt(z.at.0, b.hi.1 - a.lo.1 + gap),
                    ]);
                }
            }
        }
        let step = self.step;
        for pt in anchors {
            let mut xs = Set::from([pt.0]);
            let mut ys = Set::from([pt.1]);
            for (j, v) in s.iter().enumerate() {
                if let Some(z) = v {
                    let b = self.poses[j][z.r].preferred.shifted(z.at);
                    if b.too_close(u.preferred.shifted(pt), 3 * step + 3500) {
                        let dist = step.max(200);
                        xs.extend([
                            b.lo.0 - u.preferred.hi.0 - dist,
                            b.hi.0 - u.preferred.lo.0 + dist,
                        ]);
                        ys.extend([
                            b.lo.1 - u.preferred.hi.1 - dist,
                            b.hi.1 - u.preferred.lo.1 + dist,
                        ]);
                    }
                }
            }
            for n in [-4, -1, 1, 4] {
                xs.insert(pt.0 + n * step);
                ys.insert(pt.1 + n * step);
            }
            for &x in &xs {
                for &y in &ys {
                    out.insert(Pt(x, y));
                }
            }
            for delta in [2000, 3500, 5000, 7500, 10000] {
                for x in [-delta, 0, delta] {
                    for y in [-delta, 0, delta] {
                        out.insert(pt.plus(Pt(x, y)));
                    }
                }
            }
        }
        if let Some(edges) = d.rules.edge.get(&p.id) {
            let mut set = Set::new();
            for (side, dist, rot) in edges {
                if *rot != u.rot || d.overhang.get(&p.id).is_some_and(|x| &x.0 != side) {
                    continue;
                }
                let xside = matches!(side.as_str(), "left" | "right");
                let dim = if xside { d.size.1 } else { d.size.0 };
                let project = |v| match side.as_str() {
                    "left" => Pt(*dist, v),
                    "right" => Pt(d.size.0 - dist, v),
                    "top" => Pt(v, *dist),
                    _ => Pt(v, d.size.1 - dist),
                };
                for v in (0..=dim).step_by(step as usize) {
                    set.insert(project(v));
                }
                for p in &out {
                    set.insert(project(if xside { p.1 } else { p.0 }));
                }
            }
            return set;
        }
        out
    }

    // A seat blocked only by the larger envelope is still a valid fallback.
    fn crowded(&self, s: &State, i: usize, seat: Seat) -> bool {
        let p = &self.poses[i][seat.r];
        let footprint = p.preferred.shifted(seat.at);
        s.iter().enumerate().any(|(j, pos)| {
            let Some(other) = pos else { return false };
            let q = &self.poses[j][other.r];
            i != j
                && p.face == q.face
                && (p.preferred != p.body || q.preferred != q.body)
                && footprint.touches(q.preferred.shifted(other.at))
        })
    }

    // Optional retry cost. Leave room around a placed endpoint for its
    // still unplaced neighbour. This affects ranking, never legality.
    fn room(&self, s: &State, i: usize, seat: Seat) -> i64 {
        let own = &self.poses[i][seat.r];
        let mut pressure = 0;
        for &(a, z, _, limit) in &self.near {
            for (known, unplaced) in [(a, z), (z, a)] {
                if s[unplaced.0].is_some() {
                    continue;
                }
                let Some(center) = self.at(s, known) else {
                    continue;
                };
                let first = &self.poses[unplaced.0][0];
                let span = first.body.hi.minus(first.body.lo);
                let reserve = limit.min(span.0.max(span.1));
                let probe = Shape::circle(center, 0);
                let distance = |j: usize, other: Seat| {
                    let pose = &self.poses[j][other.r];
                    if pose.face != first.face || j == known.0 {
                        return reserve;
                    }
                    probe.clearance(pose.body.shifted(other.at)).floor() as i32
                };
                let free = if known.0 == i {
                    let Pt(x, y) = center;
                    let Pt(w, h) = self.d.size;
                    s.iter()
                        .enumerate()
                        .filter_map(|(j, p)| p.map(|other| distance(j, other)))
                        .min()
                        .unwrap_or(reserve)
                        .min(x)
                        .min(y)
                        .min(w - x)
                        .min(h - y)
                } else if own.face == first.face {
                    distance(i, seat)
                } else {
                    reserve
                };
                pressure += i64::from((reserve - free).max(0));
            }
        }
        pressure * 40
    }
    fn inferred_anchor(&self, s: &State, j: usize) -> Option<Pt> {
        if let Some(seat) = s[j] {
            return Some(seat.at);
        }
        let d = self.d;
        let id = &d.parts[j].id;
        if let Some(&(lo, hi)) = d.rules.window.get(id) {
            return Some(center(lo, hi));
        }
        if let Some(edges) = d.rules.edge.get(id)
            && !edges.is_empty()
        {
            let first_side = edges[0].0.as_str();
            if edges.iter().all(|(side, _, _)| side == first_side) {
                let dist = edges[0].1;
                return Some(match first_side {
                    "left" => Pt(dist, d.size.1 / 2),
                    "right" => Pt(d.size.0 - dist, d.size.1 / 2),
                    "top" => Pt(d.size.0 / 2, dist),
                    _ => Pt(d.size.0 / 2, d.size.1 - dist),
                });
            }
        }
        // One-hop lookahead through unplaced passive intermediaries (e.g. series resistors
        // or RC filters sitting between a multi-pin MCU and an edge connector/zoned block).
        let (mut sx, mut sy, mut n) = (0i64, 0i64, 0i64);
        for &(_, other, _) in &self.wires[j] {
            if other.0 == j {
                continue;
            }
            let oid = &d.parts[other.0].id;
            let pt = if let Some(seat) = s[other.0] {
                Some(seat.at)
            } else if let Some(&(lo, hi)) = d.rules.window.get(oid) {
                Some(center(lo, hi))
            } else if let Some(edges) = d.rules.edge.get(oid)
                && !edges.is_empty()
                && edges.iter().all(|(side, _, _)| side == &edges[0].0)
            {
                let dist = edges[0].1;
                Some(match edges[0].0.as_str() {
                    "left" => Pt(dist, d.size.1 / 2),
                    "right" => Pt(d.size.0 - dist, d.size.1 / 2),
                    "top" => Pt(d.size.0 / 2, dist),
                    _ => Pt(d.size.0 / 2, d.size.1 - dist),
                })
            } else {
                None
            };
            if let Some(p) = pt {
                sx += i64::from(p.0);
                sy += i64::from(p.1);
                n += 1;
            }
        }
        if n > 0 {
            Some(Pt((sx / n) as i32, (sy / n) as i32))
        } else {
            None
        }
    }

    fn score(&self, s: &State, i: usize) -> Option<i64> {
        let seat = s[i]?;
        let u = &self.poses[i][seat.r];
        let d = self.d;
        let name = &d.parts[i].id;
        let mut score = i64::from(seat.at.taxicab(center(Pt(0, 0), d.size)));
        score += self.repeat_cost(s, i, seat, u);
        let weight = i64::from(d.rules.row_weight.unwrap_or(0));
        let mut axes = [0, 0];
        if weight > 0
            && u.pins.len() > 3
            && !d.rules.edge.contains_key(name)
            && let Some(&(lo, hi)) = d.rules.window.get(name)
        {
            // Prefer the center of the assigned functional region over an
            // arbitrary board center, with a larger weight for high fan-out.
            score +=
                weight * i64::from(seat.at.taxicab(center(lo, hi))) * u.pins.len().min(24) as i64
                    / 60;
        }
        for &(x, y, lo, hi) in &self.near {
            if (x.0 == i || y.0 == i)
                && let (Some(a), Some(b)) = (self.at(s, x), self.at(s, y))
            {
                if !(i64::from(lo).pow(2)..=i64::from(hi).pow(2)).contains(&a.d2(b)) {
                    return None;
                }
                score += i64::from(a.taxicab(b)) * 30;
            }
        }
        for &(pad, key, w) in &self.wires[i] {
            if let Some(anchor) = self.at(s, key) {
                score += w * i64::from(u.pins[pad].at.plus(seat.at).taxicab(anchor));
            } else if u.pins.len() >= 20
                && d.rules.guard_mounts
                && (d.copper.len() >= 4 || !d.rules.window.is_empty())
                && !d.rules.edge.contains_key(name)
                && let Some(approx) = self.inferred_anchor(s, key.0)
            {
                // Pure pin-facing rotational alignment for modern declared layouts (`guard_mounts`):
                // rewards rotations whose pins face the neighbor's known zone/edge without
                // disturbing legacy unguarded acceptance boards.
                let base_d = i64::from(seat.at.taxicab(approx));
                let pin_d = i64::from(u.pins[pad].at.plus(seat.at).taxicab(approx));
                score += w * (pin_d - base_d) / 2;
            }
        }
        for (j, opt) in s.iter().enumerate() {
            let Some(other) = opt else { continue };
            if i == j {
                continue;
            }
            let k = &d.parts[j].id;
            let dist = i64::from(seat.at.taxicab(other.at));
            if weight > 0 && dist <= 12500 {
                let v = &self.poses[j][other.r];
                if v.face == u.face && u.pins.len() == v.pins.len() {
                    // One neighbor per axis. Never trade a hard clearance
                    // or proximity rule for a row of like packages.
                    let delta = seat.at.minus(other.at);
                    let parallel = if v.rot % 180 == u.rot % 180 { 2 } else { 1 };
                    for (best, off) in axes.iter_mut().zip([delta.0, delta.1]) {
                        let gain = (800 - i64::from(off).abs()).max(0) * (12500 - dist) * parallel;
                        *best = (*best).max(gain);
                    }
                }
            }
            if let (Some(&a), Some(&b)) = (d.rules.heat.get(name), d.rules.heat.get(k)) {
                score += i64::from(a) * i64::from(b) * 1000 / (1000 + dist);
            }
            for (a, b, w) in &d.rules.attract {
                if (a == name && b == k) || (b == name && a == k) {
                    score += i64::from(*w) * dist;
                }
            }
        }
        score -= weight * (axes[0] + axes[1]) / 25000;
        for (k, pair) in self.pairs.iter().enumerate() {
            let (Some((a, b)), Some((c, z))) =
                (self.pair_points(s, pair[0]), self.pair_points(s, pair[1]))
            else {
                continue;
            };
            let x = center(a, b);
            let y = center(c, z);
            let horizontal = a.0 == b.0;
            let transverse = |pt: Pt| if horizontal { pt.1 } else { pt.0 };
            let along = |pt: Pt| if horizontal { pt.0 } else { pt.1 };
            if [pair[0][0].0, pair[1][0].0].contains(&i) {
                let same = along(a) == along(b)
                    && along(c) == along(z)
                    && (transverse(b) - transverse(a)).signum()
                        == (transverse(z) - transverse(c)).signum();
                let len = (along(x) - along(y)).abs();
                let off = (transverse(x) - transverse(y)).abs();
                // A constrained two-row fold cannot translate the trunk.
                // Discard poses that the link solver must reject before
                // they consume the placement beam.
                if (d.coupled[k].fold_reserve_um.is_some() || d.coupled[k].inline_shunts())
                    && (!same || off != 0)
                {
                    return None;
                }
                if !same {
                    score += 1_000_000_000;
                }
                score += i64::from(off) * 4000
                    + i64::from((self.corridor - len).max(0)) * 2000
                    + i64::from(len) * 10;
                let other = if pair[0][0].0 == i { x } else { y };
                let behind = if pair[0][0].0 == i { y } else { x };
                let body_mid = center(u.body.lo, u.body.hi).plus(seat.at);
                if (along(other) - along(behind)).signum()
                    != (along(body_mid) - along(behind)).signum()
                    || (along(other) - along(body_mid)).signum()
                        == (along(other) - along(behind)).signum()
                {
                    score += 100_000_000;
                }
                continue;
            }
            let mut taps = [None, None];
            for &(key, leg, pad) in &self.stubs[i] {
                if key != k {
                    continue;
                }
                let v = u.pins[pad].at.plus(seat.at);
                taps[leg] = Some(v);
                let mid = transverse(x);
                let sign = if leg == 0 { -1 } else { 1 };
                let direction = (transverse(b) - transverse(a)).signum();
                let lateral = sign * direction * (transverse(v) - mid);
                let longitudinal =
                    along(v) - along(v).clamp(along(x).min(along(y)), along(x).max(along(y)));
                score += i64::from(lateral.abs()) * 60 + i64::from(longitudinal.abs()) * 2000;
                let size = u.pins[pad].land.as_ref().unwrap().size;
                let needed = transverse(size) / 2 + d.line / 2 + d.gap - d.coupled[k].pitch / 2;
                if lateral < needed.max(1) {
                    score += 20_000_000
                }
                let axial = along(v).abs_diff(along(x)).min(along(v).abs_diff(along(y))) as i32;
                score += i64::from((1800 + along(size) / 2 - axial).max(0)) * 125;
            }
            if taps.iter().any(Option::is_some) {
                // A tap pair straddling the centreline leaves symmetric
                // escapes. Let the router test a centred obstacle for a
                // symmetric bypass, rather than swapping the tap polarity.
                if let [Some(left), Some(right)] = taps {
                    let offset = transverse(center(left, right)) - transverse(x);
                    score += i64::from(offset.abs()) * 8000
                        + i64::from((along(left) - along(right)).abs()) * 8000;
                }
                let pitch = d.coupled[k].pitch;
                if !between(pitch) || pitch > 5000 {
                    return None;
                }
                for delta in [-pitch / 2, pitch / 2] {
                    let shift = if horizontal {
                        Pt(0, delta)
                    } else {
                        Pt(delta, 0)
                    };
                    let end = if horizontal {
                        Pt(y.0, x.1)
                    } else {
                        Pt(x.0, y.1)
                    };
                    let track = Shape::stroke(x.plus(shift), end.plus(shift), d.line);
                    if u.pins.iter().any(|pin| {
                        !d.coupled[k].nets.contains(&pin.net)
                            && pin.shape().shifted(seat.at).too_close(track, d.gap)
                    }) {
                        score += 100_000
                    }
                }
            } else {
                let cross = Shape::stroke(
                    x,
                    if horizontal {
                        Pt(y.0, x.1)
                    } else {
                        Pt(x.0, y.1)
                    },
                    2000,
                );
                if u.envelope.shifted(seat.at).touches(cross) {
                    score += 5_000_000
                }
            }
        }
        Some(score)
    }
}

// Generate comparable seats for two-terminal parts sharing the same land
// pattern on this board. This only influences search order, offsets and cost.
// Legality, heights, edge windows and the final deck use the real package.
fn share_patterns(scene: &mut Scene) -> bool {
    let mut changed = false;
    let mut groups = Map::<Vec<u8>, Vec<usize>>::new();
    for (i, part) in scene.d.parts.iter().enumerate() {
        let Some(p) = &part.package else { continue };
        if p.sites.len() != 2
            || p.sites.iter().any(|s| s.2 != "passive")
            || p.body_offset.is_some()
            || p.overhang_um.is_some()
            || !p.route_exclusion_um.is_empty()
            || p.lands.values().any(|land| land.pth_um.is_some())
            || !scene.poses[i][0].mounts.is_empty()
        {
            continue;
        }
        let key = serde_json::to_vec(&(&p.kind, p.court, p.tolerance, &p.sites, &p.lands)).unwrap();
        groups.entry(key).or_default().push(i);
    }
    for group in groups.values().filter(|indices| indices.len() > 1) {
        let mut hi = Pt(0, 0);
        for &i in group {
            let u = &scene.poses[i][0];
            let Pt(x, y) = u.body.hi.rotate(u.rot);
            hi = Pt(hi.0.max(x.abs()), hi.1.max(y.abs()));
        }
        for &i in group {
            for u in &mut scene.poses[i] {
                let Pt(x, y) = hi.rotate(u.rot);
                u.preferred = Shape::rect(Pt(0, 0), Pt(x.abs() * 2, y.abs() * 2));
                changed |= u.preferred != u.body;
            }
        }
    }
    changed
}

// Only rank alternatives after an observed mandatory connection failed.
// A clear L or 45-degree path is a preference, never electrical evidence.
struct Guide {
    a: Ref,
    z: Ref,
    net: String,
    layer: usize,
}
impl Scene<'_> {
    fn guide(&self, pair: &(String, String)) -> Res<Guide> {
        let resolve = |name: &str| {
            self.poses
                .iter()
                .enumerate()
                .find_map(|(i, poses)| {
                    poses[0]
                        .pins
                        .iter()
                        .enumerate()
                        .find(|(_, p)| p.id == name)
                        .map(|(k, p)| ((i, Some(k)), p))
                })
                .ok_or_else(|| format!("E_AUTO absent pin {name}"))
        };
        let (a, p) = resolve(&pair.0)?;
        let (z, q) = resolve(&pair.1)?;
        require(
            !p.net.is_empty() && p.net == q.net && p.l == q.l && a.0 != z.0,
            "distinct same-face connection",
        )?;
        Ok(Guide {
            a,
            z,
            net: p.net.clone(),
            layer: p.l,
        })
    }
    fn detour(&self, s: &State, i: usize, guide: &Guide) -> i64 {
        let (Some(a), Some(z)) = (self.at(s, guide.a), self.at(s, guide.z)) else {
            return 0;
        };
        let width = self
            .d
            .rules
            .width_um
            .get(&guide.net)
            .copied()
            .unwrap_or(self.d.line);
        let space = spacing(self.d, &guide.net);
        let placed = i == guide.a.0 || i == guide.z.0;
        let mut best = i64::MAX;
        for path in eco::local::paths(a, z, guide.layer) {
            let mut count = 0i64;
            for (j, seat) in s.iter().enumerate() {
                let Some(seat) = seat else { continue };
                // Once both ends are placed, score only a new obstacle.
                if !placed && j != i {
                    continue;
                }
                let pose = &self.poses[j][seat.r];
                for pin in &pose.pins {
                    if pin.net == guide.net
                        || (pin.l != guide.layer
                            && !pin.land.as_ref().is_some_and(|v| v.pth_um.is_some()))
                    {
                        continue;
                    }
                    let shape = pin.shape().shifted(seat.at);
                    let gap = space.max(spacing(self.d, &pin.net));
                    if path
                        .iter()
                        .any(|&(x, y, _)| shape.too_close(Shape::stroke(x, y, width), gap))
                    {
                        count += 1
                    }
                }
                if count >= best {
                    break;
                }
            }
            if count == 0 {
                return 0;
            }
            best = best.min(count);
        }
        best.min(4) * 500_000
    }
}

pub(super) fn solve(
    d: Deck,
    lib: &Value,
    step: i32,
    beam: usize,
    meter: &mut SearchBudget,
    corridor: i32,
    escapes: &Map<String, i32>,
) -> Res<Value> {
    let profiles = std::mem::take(&mut meter.fitted);
    if profiles.is_empty() {
        return place(d, lib, step, beam, meter, corridor, escapes);
    }
    // Exhaust the original centre and perimeter beams first. Expand only
    // the edge policies needed for the current board, in deterministic
    // order. All positions are charged to the same final-pass counter.
    let initial = place(d.clone(), lib, step, beam, meter, corridor, escapes);
    if meter.blocked.is_none() {
        return initial;
    }
    let standard = meter.tried;
    let mut rows = vec![];
    let mut result = initial;
    let mut furthest = (meter.depth, meter.blocked.clone());
    for (index, policy) in profiles.into_iter().enumerate() {
        let start = meter.tried;
        let mut adjusted = d.clone();
        adjusted.rules.edge = policy.edges;
        let mut sub = SearchBudget {
            limit: meter.limit,
            tried: start,
            spread: policy.spread,
            pack: true,
            ..SearchBudget::default()
        };
        result = place(
            adjusted,
            lib,
            step,
            policy.beam,
            &mut sub,
            corridor,
            escapes,
        );
        meter.tried = sub.tried;
        let mut row = json!({"rule":policy.name,"beam":policy.beam,"tried":meter.tried-start});
        if sub.pocket_tried > 0 {
            row["pocket_tried"] = json!(sub.pocket_tried);
        }
        if let Some(ref id) = sub.blocked {
            row["blocked"] = json!(id);
            if sub.depth > furthest.0 {
                furthest = (sub.depth, sub.blocked.clone());
            }
        }
        rows.push(row);
        if let Ok(placed) = &mut result {
            placed["edge_search"] =
                json!({"selected":true,"choice":index,"standard":standard,"alternatives":rows});
            placed["perimeter"] = json!(false);
        }
        if sub.blocked.is_none() {
            meter.blocked = None;
            return result;
        }
    }
    meter.blocked = furthest.1;
    result
}

fn place(
    d: Deck,
    lib: &Value,
    step: i32,
    beam: usize,
    meter: &mut SearchBudget,
    corridor: i32,
    escapes: &Map<String, i32>,
) -> Res<Value> {
    let mut scene = Scene::new(&d, lib, step, corridor, 2048)?;
    let shared = share_patterns(&mut scene);
    let guide = meter.guide.as_ref().map(|p| scene.guide(p)).transpose()?;
    for (poses, p) in scene.poses.iter_mut().zip(&d.parts) {
        if let Some(&reserve) = escapes.get(&p.id) {
            for pose in poses {
                pose.reserve = reserve;
            }
        }
    }
    let n = d.parts.len();
    let mut order = vec![];
    // Prefer aligned shunt stations before comparing placement cost.
    // Keep fallback seats if an ideal landing is mechanically blocked.
    type Cost = (usize, usize, i64);
    // The last split beam keeps its centred candidates alongside
    // seats that release space in the middle. Both debit the same meter.
    let lanes = 1 + usize::from(meter.perimeter);
    let mut states = vec![vec![(Cost::default(), vec![None; n])]; lanes];
    for depth in 0..n {
        let first = &states.iter().flatten().next().unwrap().1;
        let i = (0..n)
            .filter(|&i| first[i].is_none())
            .max_by_key(|&i| (scene.rank(first, i), std::cmp::Reverse(i)))
            .unwrap();
        let id = &d.parts[i].id;
        order.push(id.clone());
        // Separate opposing headers towards the corners. Leave an
        // unopposed connector free to follow its signal destinations.
        let separate = meter.perimeter
            && d.rules.edge.get(id).is_some_and(|options| {
                options.iter().any(|(side, _, _)| {
                    let opposite = match side.as_str() {
                        "left" => "right",
                        "right" => "left",
                        "top" => "bottom",
                        _ => "top",
                    };
                    d.rules.edge.iter().any(|(other, edges)| {
                        other != id && edges.iter().any(|(s, _, _)| s == opposite)
                    })
                })
            });
        let reserve = meter.pack.then(|| first.clone());
        for (lane, pool) in states.iter_mut().enumerate() {
            let mut next = vec![];
            for (cost, mut state) in pool.drain(..) {
                for r in 0..scene.poses[i].len() {
                    for at in scene.seats(&state, i, r) {
                        if meter.tried == meter.limit {
                            return Err(format!("E_BUDGET arrange {id} tested={}", meter.tried));
                        }
                        meter.tried += 1;
                        let seat = Seat { r, at };
                        if !scene.legal(&state, i, seat) {
                            continue;
                        }
                        state[i] = Some(seat);
                        if meter.pack && !scene.bank_room(&state, i) {
                            state[i] = None;
                            continue;
                        }
                        if let Some(score) = scene.score(&state, i) {
                            let aligned =
                                scene.opposed_shunt(&state, i, &scene.poses[i][r]) == Some(at);
                            let crowded = shared && scene.crowded(&state, i, seat);
                            let value = (
                                cost.0 + usize::from(!aligned),
                                cost.1 + usize::from(crowded),
                                cost.2 + score
                                    - if lane > 0 && separate {
                                        120 * i64::from(at.taxicab(center(Pt(0, 0), d.size)))
                                    } else {
                                        0
                                    }
                                    + guide.as_ref().map_or(0, |g| scene.detour(&state, i, g))
                                    + if meter.spread {
                                        scene.room(&state, i, seat)
                                    } else {
                                        0
                                    },
                            );
                            if next.len() < beam
                                || value
                                    < next.last().map(|row: &(Cost, State)| row.0).unwrap_or((
                                        usize::MAX,
                                        usize::MAX,
                                        i64::MAX,
                                    ))
                            {
                                next.push((value, state.clone()));
                                next.sort();
                                next.truncate(beam);
                            }
                        }
                        state[i] = None;
                    }
                }
            }
            *pool = next;
        }
        if let Some((_, state)) = states.iter().flatten().next() {
            crate::hdi::preview::candidate("placing", depth == 0, || {
                let mut deck = d.clone();
                deck.parts = d
                    .parts
                    .iter()
                    .enumerate()
                    .filter_map(|(i, part)| {
                        let seat = state[i]?;
                        let mut p = part.clone();
                        p.at = seat.at;
                        p.rot = scene.poses[i][seat.r].rot;
                        Some(p)
                    })
                    .collect();
                json!({"board":deck,"routes":[]})
            });
        }
        if states.iter().all(Vec::is_empty) {
            if let Some(s) = reserve {
                let start = meter.tried;
                let result = scene.fill(s, beam * beam, meter)?;
                meter.pocket_tried += meter.tried - start;
                if let Some((cost, full, free)) = result {
                    order.retain(|id| !free.iter().any(|&k| id == &d.parts[k].id));
                    order.extend(free.into_iter().map(|k| d.parts[k].id.clone()));
                    states[0].push(((0, 0, cost), full));
                    break;
                }
            }

            meter.depth = depth;
            meter.blocked = Some(id.to_owned());
            return Err(format!(
                "E_AUTO {id} exhausted geometric candidates after {} trials",
                meter.tried
            ));
        }
    }
    let mut chosen = None;
    let mut rejected = vec![];
    for (lane, (cost, state)) in states
        .into_iter()
        .enumerate()
        .flat_map(|(i, rows)| rows.into_iter().map(move |r| (i, r)))
    {
        let mut copy = d.clone();
        for (i, seat) in state.into_iter().enumerate() {
            let s = seat.unwrap();
            copy.parts[i].at = s.at;
            copy.parts[i].rot = scene.poses[i][s.r].rot;
        }
        match Board::compile(copy, lib) {
            Ok(b) => {
                chosen = Some((cost.2, b, lane));
                break;
            }
            Err(e) => rejected.push(e),
        }
    }
    let Some((cost, b, lane)) = chosen else {
        return Err(format!("E_AUTO board check {}", rejected.join(" | ")));
    };
    let mut output = json!({"status":"placed","ok":true,"qualified":false,"routed":false,
        "board":b.d,"order":order,"tried":meter.tried,"beam":beam,"step_um":step,
        "mounts":b.holes,"cost":cost,"rejected":rejected,"key":b.key});
    if meter.perimeter {
        output["perimeter"] = json!(lane > 0);
    }
    Ok(output)
}
