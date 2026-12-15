//! Constraint-first placement for connected blocks. The owner supplies a local
//! coordinate frame and a preferred electrical contact, never an absolute seat.
use super::*;
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Group {
    owner: String,
    kind: String,
    members: Vec<String>,
    pin: Option<String>,
}
#[derive(Clone, Copy)]
struct Bias {
    owner: Ref,
    pad: Option<usize>,
    weight: i64,
}
fn compile(scene: &Scene, groups: &[Group]) -> Res<Vec<Option<Bias>>> {
    let d = scene.d;
    require(
        !groups.is_empty() && groups.len() <= d.parts.len() * 2,
        "group count",
    )?;
    let ids = d
        .parts
        .iter()
        .enumerate()
        .map(|(i, p)| (&p.id, i))
        .collect::<Map<_, _>>();
    let mut out = vec![None; d.parts.len()];
    let mut allocated = Map::new();
    for g in groups {
        let weight = match g.kind.as_str() {
            "bypass" | "clock" => 100,
            "termination" => 150,
            "analog" | "switching" => 70,
            "edge" => 25,
            _ => return Err("E_GROUP kind".into()),
        };
        let &root = ids.get(&g.owner).ok_or("E_GROUP owner")?;
        let pins = &scene.poses[root][0].pins;
        let target = g
            .pin
            .as_ref()
            .map(|id| {
                pins.iter()
                    .position(|p| p.id == *id)
                    .ok_or("E_GROUP anchor pin")
            })
            .transpose()?;
        require(!g.members.is_empty(), "empty group")?;
        for member in &g.members {
            let &i = ids.get(member).ok_or("E_GROUP member")?;
            require(
                root != i && out[i].is_none(),
                "group has shared or recursive member",
            )?;
            let mut contact = None;
            for (k, p) in pins.iter().enumerate() {
                if target.is_some_and(|v| v != k) || p.net.is_empty() || p.net == d.ground {
                    continue;
                }
                for (j, x) in scene.poses[i][0].pins.iter().enumerate() {
                    if x.net != p.net {
                        continue;
                    }
                    let count = allocated.get(&(root, k)).copied().unwrap_or(0usize);
                    let item = (d.planes.values().any(|n| n == &p.net), count, k, j);
                    if contact.is_none_or(|v| v > item) {
                        contact = Some(item);
                    }
                }
            }
            if let Some((_, _, k, _)) = contact {
                *allocated.entry((root, k)).or_default() += 1;
            }
            out[i] = Some(Bias {
                owner: (root, target.or_else(|| contact.map(|v| v.2))),
                pad: contact.map(|v| v.3),
                weight,
            });
        }
    }
    for (mut i, _) in out.iter().enumerate() {
        for _ in 0..out.len() {
            if let Some(b) = out[i] {
                i = b.owner.0;
            } else {
                break;
            }
        }
        require(out[i].is_none(), "group cycle")?;
    }
    Ok(out)
}

fn endpoint(sc: &Scene, i: usize) -> bool {
    sc.pairs.iter().any(|p| p.iter().any(|u| u[0].0 == i)) || !sc.stubs[i].is_empty()
}
fn bank(sc: &Scene, s: &State, i: usize, r: usize, t: Bias) -> Option<Pt> {
    let [(_, _, member)] = sc.stubs[i].as_slice() else {
        return None;
    };
    let root = t.owner.0;
    let seat = s[root]?;
    let owner = &sc.poses[root][seat.r];
    let at = sc.at(s, t.owner)?;
    let mid = center(owner.body.lo, owner.body.hi).plus(seat.at);
    let delta = at.minus(mid);
    let normal = if delta.0.abs() > delta.1.abs() {
        Pt(delta.0.signum(), 0)
    } else {
        Pt(0, delta.1.signum())
    };
    let axis = normal.rotate(90);
    let project = |p: Pt| p.0 * axis.0 + p.1 * axis.1;
    let mut refs = vec![];
    for pair in &sc.pairs {
        for end in pair {
            for pin in end.iter().filter(|p| p.0 == root) {
                let p = sc.at(s, *pin)?;
                if (p.0 - at.0) * normal.0 + (p.1 - at.1) * normal.1 == 0 {
                    refs.push(project(p));
                }
            }
        }
    }
    refs.sort();
    if refs.len() < 3 {
        return None;
    }
    let k = refs.iter().position(|x| *x == project(at))? as i32;
    let u = &sc.poses[i][r];
    let pad = u.pins[*member].at;
    let span = project(u.envelope.hi.minus(u.envelope.lo)).abs();
    let step = span + sc.step.max(sc.d.gap + sc.d.line);
    let offset =
        (refs[0] + refs[refs.len() - 1] + (2 * k + 1 - refs.len() as i32) * step) / 2 - project(at);
    let slide = |v: Pt| v.0 * normal.0 + v.1 * normal.1;
    if slide(pad) >= 0 {
        return None;
    }
    let radius = 4 * sc.step.max(500);
    Some(
        at.plus(Pt(
            normal.0 * radius + axis.0 * offset,
            normal.1 * radius + axis.1 * offset,
        ))
        .minus(pad),
    )
}
fn propose(sc: &Scene, s: &State, i: usize, r: usize, bias: Option<Bias>) -> Set<Pt> {
    let d = sc.d;
    let p = &d.parts[i];
    if d.rules.fixed.contains(&p.id) || d.rules.edge.contains_key(&p.id) || endpoint(sc, i) {
        let mut out = sc.seats(s, i, r);
        if !d.rules.fixed.contains(&p.id)
            && !d.rules.edge.contains_key(&p.id)
            && let Some(t) = bias
            && let Some(suggest) = bank(sc, s, i, r, t)
        {
            out.insert(suggest);
        }
        return out;
    }
    let u = &sc.poses[i][r];
    let mut seats = Set::new();
    let mut anchors = Set::new();
    if let Some(&(lo, hi)) = d.rules.window.get(&p.id) {
        anchors.insert(center(lo, hi).minus(center(u.body.lo, u.body.hi)));
    }
    let local = |k: Option<usize>| k.map_or(Pt(0, 0), |j| u.pins[j].at);
    for &(x, y, _, _) in &sc.near {
        if let Some((a, z)) = endpoints(x, y, i)
            && let Some(at) = sc.at(s, z)
        {
            anchors.insert(at.minus(local(a.1)));
        }
    }
    let mut origin = center(Pt(0, 0), d.size);
    if let Some(link) = bias
        && let Some(owner) = s[link.owner.0]
    {
        let root = &sc.poses[link.owner.0][owner.r];
        let envelope = root.envelope.shifted(owner.at);
        let anchor = sc.at(s, link.owner).unwrap().minus(local(link.pad));
        origin = anchor;
        let gap = sc.step.max(d.gap + d.line);
        // Grow outward from the four projected body edges. Using the actual
        // land/mask envelope also leaves an escape lane beside the owner.
        for depth in [1, 3, 6, 10, 15, 21, 28] {
            let pad = depth * gap;
            for j in [-24, -18, -12, -8, -4, -2, -1, 0, 1, 2, 4, 8, 12, 18, 24] {
                let z = j * gap;
                for x in [
                    envelope.lo.0 - u.envelope.hi.0 - pad,
                    envelope.hi.0 - u.envelope.lo.0 + pad,
                ] {
                    seats.insert(Pt(x, anchor.1 + z));
                }
                for y in [
                    envelope.lo.1 - u.envelope.hi.1 - pad,
                    envelope.hi.1 - u.envelope.lo.1 + pad,
                ] {
                    seats.insert(Pt(anchor.0 + z, y));
                }
            }
        }
        if root.face != u.face {
            anchors.insert(anchor);
        }
    }
    let mut targets = Vec::new();
    for &(k, t, _) in &sc.wires[i] {
        if let Some(a) = sc.at(s, t) {
            targets.push(a.minus(local(Some(k))));
        }
    }
    if !targets.is_empty() {
        let n = targets.len() / 2;
        let x = targets.select_nth_unstable_by_key(n, |p| p.0).1.0;
        let y = targets.select_nth_unstable_by_key(n, |p| p.1).1.1;
        anchors.insert(Pt(x, y));
    }
    if anchors.is_empty() {
        anchors.insert(origin);
    }
    for a in anchors.into_iter().take(8) {
        seats.insert(a);
        for radius in [1, 3, 6, 10, 16, 24, 36, 52] {
            let v = radius * sc.step;
            for (x, y) in [
                (-1, -1),
                (-1, 0),
                (-1, 1),
                (0, -1),
                (0, 1),
                (1, -1),
                (1, 0),
                (1, 1),
            ] {
                seats.insert(a.plus(Pt(x * v, y * v)));
            }
        }
    }
    seats
}
fn tap_risk(sc: &Scene, s: &State, proposed: Seat, pose: &Pose, root: usize) -> i64 {
    let Some(owner) = s[root] else { return 0 };
    let body = &sc.poses[root][owner.r];
    if body.face == pose.face || !body.pins.iter().any(|p| p.array) {
        return 0;
    }
    let Some([_, _, land]) = sc.d.through_um else {
        return 0;
    };
    let Some(pitch) = sc.d.coupled.iter().find_map(|p| p.via_pitch_um) else {
        return 0;
    };
    let h = pitch / 2;
    let blocked = |p: &Pose, at: Pt, via: Shape| {
        p.pins.iter().any(|pad| {
            let a = pad.land.as_ref().unwrap();
            let pt = pad.at.plus(at);
            a.shape(pt, a.mask).too_close(via, sc.bridge)
                || pad.shape().shifted(at).too_close(via, sc.d.gap)
        })
    };
    let mut score = 0;
    let envelope = pose.envelope.shifted(proposed.at);
    for pin in &body.pins {
        if pin.net.is_empty() || sc.d.planes.values().any(|k| k == &pin.net) {
            continue;
        }
        let pt = pin.at.plus(owner.at);
        if !envelope.too_close(Shape::circle(pt, land), pitch + sc.bridge + sc.d.gap) {
            continue;
        }
        let mut lost = 0;
        let mut free = 0;
        for delta in [Pt(h, h), Pt(h, -h), Pt(-h, h), Pt(-h, -h)] {
            let via = Shape::circle(pt.plus(delta), land);
            if blocked(pose, proposed.at, via) {
                lost += 1;
                continue;
            }
            if !s.iter().enumerate().any(|(i, seat)| {
                let Some(seat) = seat else {
                    return false;
                };
                let other = &sc.poses[i][seat.r];
                other.face == pose.face
                    && other
                        .envelope
                        .shifted(seat.at)
                        .too_close(via, sc.bridge.max(sc.d.gap))
                    && blocked(other, seat.at, via)
            }) {
                free += 1;
            }
        }
        if lost > 0 {
            score += match free {
                0 => 30_000_000,
                1 => 1_000_000,
                _ => 20_000 * lost,
            };
        }
    }
    score
}
fn cost(sc: &Scene, s: &State, i: usize, bias: Option<Bias>) -> Option<i64> {
    let mut value = sc.score(s, i)?;
    // A connector pressed against an edge has only one inward approach.
    // Rank an exposed launch ahead of matching polarity through a package.
    for pair in &sc.pairs {
        for end in 0..2 {
            let tail = pair[end];
            if tail[0].0 != i {
                continue;
            }
            let other = pair[1 - end];
            let (a, z) = sc.pair_points(s, tail)?;
            let Some((u, v)) = sc.pair_points(s, other) else {
                continue;
            };
            let here = center(a, z);
            let there = center(u, v);
            let idx = other[0].0;
            let owner = s[idx]?;
            if let Some(edges) = sc.d.rules.edge.get(&sc.d.parts[idx].id) {
                let pose = &sc.poses[idx][owner.r];
                let step = here.minus(there);
                let inward = edges.iter().any(|(name, _, rot)| {
                    if *rot != pose.rot {
                        return false;
                    }
                    match name.as_str() {
                        "top" => step.1 > step.0.abs() && a.1 == z.1,
                        "bottom" => -step.1 > step.0.abs() && a.1 == z.1,
                        "left" => step.0 > step.1.abs() && a.0 == z.0,
                        "right" => -step.0 > step.1.abs() && a.0 == z.0,
                        _ => false,
                    }
                });
                if !inward {
                    value += 4_000_000_000;
                }
            }
            let this = s[i]?;
            let proto = &sc.poses[i][this.r];
            let body = proto.body.shifted(this.at);
            let normal = here.minus(center(body.lo, body.hi));
            let dir = there.minus(here);
            let facing = if a.0 == z.0 {
                dir.0.signum() * normal.0
            } else {
                dir.1.signum() * normal.1
            };
            if facing <= 0 {
                value += 2_000_000_000;
            }
            value += i64::from(dir.0.abs().max(dir.1.abs())) * 150;
        }
    }
    if let Some(t) = bias
        && let Some(target) = sc.at(s, t.owner)
        && sc.stubs[i].len() == 1
    {
        let place = sc.at(s, (i, t.pad))?;
        let distance = (place.d2(target) as f64).sqrt() as i64;
        value += 500 * i64::from(place.taxicab(target));
        value += 50_000 * distance.saturating_sub(2750).max(0);
    }
    if let Some(t) = bias
        && let Some(center) = sc.at(s, t.owner)
    {
        value += t.weight * i64::from(center.taxicab(sc.at(s, (i, t.pad))?));
    }
    let proposed = s[i]?;
    for &(pair, j, k) in &sc.stubs[i] {
        if let Some(&(_, _, other)) = sc.stubs[i]
            .iter()
            .find(|&&(idx, leg, _)| idx == pair && leg != j)
            && let Some((x, y)) = sc.pair_points(s, sc.pairs[pair][0])
        {
            let u = &sc.poses[i][proposed.r];
            let projected = |p: Pt| if x.0 == y.0 { p.1 } else { p.0 };
            let a = u.pins[k].at.plus(proposed.at);
            let b = u.pins[other].at.plus(proposed.at);
            let direction = if j == 0 { 1 } else { -1 };
            if (projected(a) - projected(b)).signum()
                != direction * (projected(x) - projected(y)).signum()
            {
                value += 500_000_000;
            }
            value += i64::from((projected(center(a, b)) - projected(center(x, y))).abs()) * 100_000;
        }
    }
    if let Some(t) = bias
        && sc.stubs[i].len() == 1
    {
        let slots = (0..sc.poses[i].len()).any(|r| bank(sc, s, i, r, t).is_some());
        if slots {
            if let Some(a) = bank(sc, s, i, proposed.r, t) {
                value += i64::from(a.taxicab(proposed.at)) * 100_000;
            } else {
                value += 500_000_000;
            }
        }
    }
    let pose = &sc.poses[i][proposed.r];
    if let Some(t) = bias {
        value += tap_risk(sc, s, proposed, pose, t.owner.0);
    }
    let margin = (sc.d.line + sc.d.gap) * 2;
    for (j, seat) in s.iter().enumerate() {
        if i == j {
            continue;
        }
        if let Some(seat) = seat {
            let other = &sc.poses[j][seat.r];
            if other.face == pose.face
                && pose
                    .envelope
                    .shifted(proposed.at)
                    .too_close(other.envelope.shifted(seat.at), margin)
            {
                value += 400_000;
            }
            if pose.face == other.face
                && sc.stubs[i].is_empty()
                && other.pins.len() > 8
                && pose.pins.len() <= 4
                && !other.pins.iter().any(|p| p.array)
            {
                let span = sc.d.through_um.map_or(600, |x| x[2]);
                if pose
                    .envelope
                    .shifted(proposed.at)
                    .too_close(other.envelope.shifted(seat.at), 3 * span + margin)
                {
                    value += 2_000_000;
                }
            }
        }
    }
    Some(value)
}
pub(in crate::hdi::arrange) fn solve(
    d: Deck,
    lib: &Value,
    step: i32,
    beam: usize,
    budget: usize,
    corridor: i32,
    raw: &Value,
) -> Res<Value> {
    let sc = Scene::new(&d, lib, step, corridor, 4096)?;
    let groups: Vec<Group> = parse(raw)?;
    let links = compile(&sc, &groups)?;
    let count = d.parts.len();
    let mut order = vec![];
    let mut states = vec![(0i64, vec![None; count])];
    let mut tested = 0usize;
    let mut stages = Vec::new();
    for _ in 0..count {
        let first = &states[0].1;
        let i = (0..count)
            .filter(|&i| first[i].is_none() && links[i].is_none_or(|b| first[b.owner.0].is_some()))
            .max_by_key(|&i| {
                let (fixed, edge, pair, stub, near, wires, area) = sc.rank(first, i);
                (
                    fixed,
                    edge,
                    pair,
                    stub,
                    near,
                    sc.poses[i][0].pins.len() >= 8,
                    wires,
                    area,
                    std::cmp::Reverse(i),
                )
            })
            .ok_or("E_GROUP dependency")?;
        let id = &d.parts[i].id;
        order.push(id.clone());
        let before = tested;
        let mut next = vec![];
        for (total, mut state) in states {
            for r in 0..sc.poses[i].len() {
                for at in propose(&sc, &state, i, r, links[i]) {
                    if tested == budget {
                        return Err(format!(
                            "E_BUDGET groups {id} placed={} tested={tested}",
                            order.len() - 1
                        ));
                    }
                    tested += 1;
                    let seat = Seat { r, at };
                    if !sc.legal(&state, i, seat) {
                        continue;
                    }
                    state[i] = Some(seat);
                    if let Some(score) = cost(&sc, &state, i, links[i]) {
                        let value = score + total;
                        if next.len() < beam
                            || value
                                < next
                                    .last()
                                    .map(|row: &(i64, State)| row.0)
                                    .unwrap_or(i64::MAX)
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
        if next.is_empty() {
            return Err(format!(
                "E_GROUP {id} exhausted, placed={} tested={tested} local={}",
                order.len() - 1,
                tested - before
            ));
        }
        stages.push(tested - before);
        states = next;
    }
    let mut rejected = vec![];
    for (cost, state) in states {
        let mut board = d.clone();
        for (i, item) in state.iter().enumerate() {
            let seat = item.unwrap();
            board.parts[i].at = seat.at;
            board.parts[i].rot = sc.poses[i][seat.r].rot;
        }
        match Board::compile(board, lib) {
            Ok(b) => {
                let anchors=links.iter().enumerate().filter_map(|(i,t)|{
                    let link=(*t)?;
                    let pick=|r:Ref|r.1.map_or_else(||d.parts[r.0].id.clone(),|j|sc.poses[r.0][0].pins[j].id.clone());
                    let a=(i,link.pad);
                    Some(json!({"member":pick(a),"anchor":pick(link.owner),"distance_um":(sc.at(&state,a)?.d2(sc.at(&state,link.owner)?) as f64).sqrt()}))
                }).collect::<Vec<_>>();
                return Ok(
                    json!({"status":"placed","ok":true,"qualified":false,"routed":false,"board":b.d,"order":order,"tried":tested,"beam":beam,"step_um":step,"mounts":b.holes,"cost":cost,"rejected":rejected,"key":b.key,"groups":groups.len(),"anchors":anchors,"stages":stages}),
                );
            }
            Err(e) => rejected.push(e),
        }
    }
    Err(format!("E_GROUP board check {}", rejected.join(" | ")))
}
