//! Fixed-endpoint escape. Reserve access for every terminal before laying
//! trunks. All destinations come from the actual pin assignment.
use super::*;
pub(super) mod bus;
mod exchange;
mod lattice;
mod perimeter;
pub(crate) mod power;

struct Meter {
    perimeter: perimeter::Counters,
    allow_exterior: bool,
    layers: Option<Set<usize>>,
    profile: Profile,
    channel: bool,
    mixed: bool,
    bin_um: Option<i32>,
    cluster: bool,
    flight: bool,
    array_radius: Map<String, i32>,
    held: Map<String, usize>,
    shared: Map<usize, Pt>,
    perimeter_fans: bool,
    protect_supplies: bool,
    cap: usize,
    work: usize,
    per_net: usize,
    spent: Map<String, usize>,
}
impl Meter {
    fn left(&self, k: &str) -> usize {
        (self.cap - self.work).min(
            self.per_net
                - self.spent.get(k).copied().unwrap_or(0)
                - self.held.get(k).copied().unwrap_or(0),
        )
    }
    fn spend(&mut self, k: &str, cost: usize) {
        debug_assert!(cost <= self.left(k));
        self.work += cost;
        *self.spent.entry(k.into()).or_default() += cost;
    }
}

fn append(path: &mut Run, a: Pt, z: Pt, l: usize) {
    if a == z {
        return;
    }
    if let Some((start, end, layer)) = path.lines.last_mut()
        && *layer == l
        && *end == a
        && direction(start.minus(a)) == direction(a.minus(z))
    {
        *end = z;
    } else {
        path.lines.push((a, z, l))
    }
}
fn direction(a: Pt) -> Pt {
    Pt(a.0.signum(), a.1.signum())
}
fn depth(b: &Board, p: &Pin, q: Pt) -> i32 {
    b.bodies
        .iter()
        .filter(|(s, l)| *l == p.l && s.touches(p.shape()))
        .map(|(s, _)| {
            (q.0 - s.lo.0)
                .min(s.hi.0 - q.0)
                .min(q.1 - s.lo.1)
                .min(s.hi.1 - q.1)
        })
        .max()
        .unwrap_or(0)
}
fn backtrack(parent: &HashMap<Pt, Pt>, mut at: Pt, l: usize, r: &mut Run) {
    while parent[&at] != at {
        let z = parent[&at];
        append(r, at, z, l);
        at = z;
    }
}
fn breakout(
    w: &World,
    p: &Pin,
    capture: Option<&Via>,
    remaining: &mut usize,
    local_plane: bool,
    internal_ok: bool,
) -> Option<Run> {
    let b = w.b;
    let l = if let Some(v) = capture {
        if v.drill == Drill::Through {
            return Some(Run {
                net: p.net.clone(),
                ..Default::default()
            });
        }
        if p.l == 1 { 2 } else { b.n() - 1 }
    } else {
        p.l
    };
    if b.d.planes.contains_key(&l) {
        return None;
    }
    let mut heap = BinaryHeap::new();
    let root = p.at;
    heap.push(Reverse((0, 0, root, root)));
    let mut parent = HashMap::new();
    let mut best = HashMap::new();
    let g = b.d.grid;
    // Project outer leads toward the package boundary before allocating
    // captured inner leads a second ring beyond the outline.
    let radius = if capture.is_some() { 550 } else { 0 };
    let desired = if capture.is_none() && p.array {
        b.bodies
            .iter()
            .find(|(s, f)| p.l == *f && s.touches(p.shape()))
            .map(|&(s, _)| {
                let mid = Pt((s.lo.0 + s.hi.0) / 2, (s.lo.1 + s.hi.1) / 2);
                let delta = p.at.minus(mid);
                let rad = delta.0.abs().max(delta.1.abs()).max(1);
                let side = s.hi.minus(mid);
                let r = side.0.min(side.1);
                mid.plus(Pt(
                    (i64::from(delta.0) * i64::from(r) / i64::from(rad)) as i32,
                    (i64::from(delta.1) * i64::from(r) / i64::from(rad)) as i32,
                ))
            })
    } else {
        None
    };
    // A rail can terminate at an interstitial barrel directly on its
    // plane. No signal-layer exit from the body is needed for this tap.
    let internal =
        p.array && capture.is_none() && (internal_ok || (local_plane && b.plane(&p.net).is_some()));
    while let Some(Reverse((_, cost, q, prev))) = heap.pop() {
        if parent.contains_key(&q) {
            continue;
        }
        *remaining = remaining.checked_sub(1)?;
        parent.insert(q, prev);
        let via = b.via(q, None);
        if (internal || depth(b, p, q) + radius <= 0)
            && b.validate(&via).is_ok()
            && w.drill(&p.net, &via)
        {
            let mut r = Run {
                net: p.net.clone(),
                vias: vec![via],
                ..Default::default()
            };
            backtrack(&parent, q, l, &mut r);
            return Some(r);
        }
        for (dx, dy) in [
            (1, 0),
            (-1, 0),
            (0, 1),
            (0, -1),
            (1, 1),
            (1, -1),
            (-1, 1),
            (-1, -1),
        ] {
            let z = q.plus(Pt(dx * g, dy * g));
            let c = cost
                + g * (if dx * dy == 0 { 10 } else { 14 })
                + if prev != q && z.minus(q) != q.minus(prev) {
                    g * 3
                } else {
                    0
                };
            if parent.contains_key(&z)
                || best.get(&z).is_some_and(|&v| v <= c)
                || !w.clear(&p.net, Shape::stroke(q, z, b.d.line), l)
            {
                continue;
            }
            best.insert(z, c);
            let h = desired.map_or_else(
                || 14 * (depth(b, p, z) + radius).max(0),
                |v| distance(z, v) * 2,
            );
            heap.push(Reverse((c + h, c, z, q)));
        }
    }
    None
}

// A trapped outer terminal can have no remaining cells even when budget
// is ample. Release only nearby peripheral escapes and try the blocked
// terminal first. Keep every other route, including interstitial barrels.
fn exchange_outer<'a>(
    b: &'a Board,
    meter: &mut Meter,
    fans: &mut Map<usize, Run>,
    outer: &Set<usize>,
    index: usize,
) -> Res<Option<World<'a>>> {
    let p = &b.pins[index];
    let mut local = outer
        .iter()
        .copied()
        .filter(|&i| {
            let old = &b.pins[i];
            old.l == p.l
                && old.net != p.net
                && old.id.rsplit_once('.').map(|x| x.0) == p.id.rsplit_once('.').map(|x| x.0)
        })
        .collect::<Vec<_>>();
    local.sort_by_key(|&i| (p.at.d2(b.pins[i].at), i));
    local.truncate(4);
    let mut trials = local.iter().map(|&i| vec![i]).collect::<Vec<_>>();
    for i in 0..local.len() {
        for j in i + 1..local.len() {
            trials.push(vec![local[i], local[j]]);
        }
    }
    'trial: for victim in trials {
        if meter.left(&p.net) == 0 {
            break;
        }
        let mut w = replay(b, &[])?;
        for (pin, path) in fans.iter() {
            if !victim.contains(pin) {
                w.insert(path)?;
            }
        }
        let mut new = Vec::new();
        for i in std::iter::once(index).chain(victim) {
            let pin = &b.pins[i];
            let cap = meter.left(&pin.net).min(800);
            if cap == 0 {
                continue 'trial;
            }
            let mut fuel = cap;
            let alt = breakout(&w, pin, None, &mut fuel, false, true);
            meter.spend(&pin.net, cap - fuel);
            let Some(path) = alt else { continue 'trial };
            w.insert(&path)?;
            new.push((i, path));
        }
        fans.extend(new);
        return Ok(Some(w));
    }
    Ok(None)
}

fn reserve(
    b: &Board,
    m: &mut Meter,
    failed: &mut Map<String, String>,
    fixed: &[Run],
    reserved: &Set<String>,
) -> Res<Map<usize, Run>> {
    reserve_seeded(b, m, failed, fixed, reserved, Map::new())
}
fn reserve_seeded(
    b: &Board,
    m: &mut Meter,
    failed: &mut Map<String, String>,
    fixed: &[Run],
    reserved: &Set<String>,
    seeds: Map<usize, Run>,
) -> Res<Map<usize, Run>> {
    let channel = m.allow_exterior && b.d.strategy == "channel";
    let cold = b.proc.buildup == 0
        && fixed.is_empty()
        && reserved.is_empty()
        && seeds.is_empty()
        && !m.channel
        && !m.mixed
        && b.d.locked.is_empty()
        && b.d.pairs.is_empty()
        && b.d.coupled.is_empty()
        && b.d.rules.power.is_none()
        && b.d.rules.width_um.is_empty()
        && b.d.rules.pair_width_um.is_empty()
        && b.barrels(&[]).next().is_none();
    let sharing = cold && !b.d.rules.plane_fanout.is_empty();
    // A covered via is still a physical annulus. Let the square-grid
    // geometry, not the presence of a mask opening, decide if it fits.
    let outside = if cold && b.pins.iter().any(|p| p.array) {
        lattice::reserve(b, m)?
    } else {
        None
    };
    let staggered = outside.is_some();
    let mut fans = if let Some(taps) = outside {
        taps
    } else if m.channel {
        bus::channel_taps(b, m, fixed, reserved)?
    } else {
        let mut pay = |net: &str, cost: usize| {
            if m.left(net) <= cost {
                return false;
            }
            m.spend(net, cost);
            true
        };
        fanout_around(
            b,
            true,
            fixed,
            reserved,
            if sharing { Some(&mut pay) } else { None },
        )?
    };
    let internal = m.profile == Profile::Balanced;
    let mut ids = (0..b.pins.len())
        .filter(|&i| {
            !b.pins[i].net.is_empty()
                && !reserved.contains(&b.pins[i].net)
                && !seeds.contains_key(&i)
        })
        .collect::<Vec<_>>();
    fans.extend(seeds);
    let mut dense = Map::new();
    if m.mixed {
        for pin in &b.pins {
            *dense
                .entry(pin.id.rsplit_once('.').map_or("", |v| v.0))
                .or_insert(0usize) += 1;
        }
    }
    ids.sort_by_key(|&i| {
        let p = &b.pins[i];
        (
            !p.array,
            m.mixed && dense[p.id.rsplit_once('.').map_or("", |v| v.0)] < 8,
            fans.contains_key(&i),
            Reverse(depth(b, p, p.at)),
            p.at,
        )
    });
    let mut w = replay(b, fixed)?;
    for f in fans.values() {
        w.insert(f)?;
    }
    let mut outer = Set::new();
    if staggered {
        m.perimeter_fans = true;
        ids.sort_by_key(|&i| {
            let p = &b.pins[i];
            (!p.array, b.plane(&p.net).is_some(), depth(b, p, p.at))
        });
    }
    for i in ids {
        // Each staggered phase has already paid for all its mechanical taps.
        if staggered && fans.contains_key(&i) {
            continue;
        }
        let p = &b.pins[i];
        let k = &p.net;
        if failed.contains_key(k) {
            continue;
        }
        if m.left(k) == 0 {
            failed.insert(k.clone(), "budget".into());
            continue;
        }
        m.spend(k, 1);
        // Only this cold, unseeded search can produce a line-only array fan.
        // Its physical barrel belongs to the other pin of the same rail.
        if sharing
            && b.d.rules.plane_fanout.contains(k)
            && fans
                .get(&i)
                .is_some_and(|f| f.vias.is_empty() && !f.lines.is_empty())
        {
            continue;
        }
        if m.mixed && bus::fixed(p) {
            fans.insert(
                i,
                Run {
                    net: k.clone(),
                    ..Run::default()
                },
            );
            continue;
        }
        let reserve = if m.mixed && b.plane(k).is_some() {
            1200
        } else {
            0
        };
        let quota = m
            .left(k)
            .min((m.per_net / (b.nets[k].len() * 2)).clamp(reserve, 6000));
        let mut remaining = quota;
        let mut share = remaining.min(36);
        if m.mixed && !fans.contains_key(&i) && b.plane(k).is_some() {
            let before = share;
            let saved = bus::share(&w, p, &mut share);
            let debt = before - share;
            remaining -= debt;
            if let Some(near) = saved
                && near.length() <= 2500
            {
                m.spend(k, debt);
                w.insert(&near)?;
                fans.insert(i, near);
                continue;
            }
        }
        let direct = if m.mixed && !p.array && !fans.contains_key(&i) {
            bus::mixed::short_tap(&w, p, &mut remaining)
        } else {
            None
        };
        let mut result = direct.or_else(|| {
            breakout(
                &w,
                p,
                fans.get(&i).and_then(|r| r.vias.last()),
                &mut remaining,
                channel,
                internal,
            )
        });
        if result.is_none()
            && p.array
            && !fans.contains_key(&i)
            && b.proc.buildup > 0
            && remaining > 0
        {
            let v = b.via(p.at, Some(p.l));
            if b.validate(&v).is_ok() && w.drill(k, &v) {
                let tip = Run {
                    net: k.clone(),
                    vias: vec![v],
                    ..Default::default()
                };
                w.insert(&tip)?;
                result = breakout(&w, p, tip.vias.first(), &mut remaining, channel, internal);
                fans.insert(i, tip);
            }
        }
        // A nearby existing stitching barrel can be the only legal exit
        // for a pad surrounded by a dense coupled launch.
        if result.is_none() && !fixed.is_empty() && b.plane(k).is_some() {
            result = bus::share(&w, p, &mut remaining);
        }
        m.spend(k, quota - remaining);
        let boundary = sharing && p.array && !fans.contains_key(&i) && b.plane(k).is_none();
        if result.is_none()
            && boundary
            && remaining > 0
            && let Some(recovered) = exchange_outer(b, m, &mut fans, &outer, i)?
        {
            w = recovered;
            outer.insert(i);
            continue;
        }
        let Some(r) = result else {
            let phase = if remaining == 0 {
                "access_budget"
            } else {
                "access_exhausted"
            };
            failed.insert(k.clone(), format!("{phase} {}", p.id));
            continue;
        };
        w.insert(&r)?;
        if boundary {
            outer.insert(i);
        }
        let path = fans.entry(i).or_insert_with(|| Run {
            net: k.clone(),
            ..Default::default()
        });
        path.lines.extend(r.lines);
        path.vias.extend(r.vias);
    }
    fans.retain(|_, r| !failed.contains_key(&r.net));
    Ok(fans)
}

// Hanan-style coordinates at the clearance envelopes of pads, vias,
// previously committed segments, no-route rectangles and unplated holes.
fn axes(w: &World, k: &str, x: Pt, y: Pt, l: usize, width: i32) -> (Vec<i32>, Vec<i32>) {
    let b = w.b;
    let mut xs = vec![x.0, y.0];
    let mut ys = vec![x.1, y.1];
    let mut add = |s: Shape, g: i32| {
        let d = s.radius + g + width / 2;
        xs.extend([s.lo.0 - d, s.hi.0 + d]);
        ys.extend([s.lo.1 - d, s.hi.1 + d]);
    };
    for m in w.marks.iter().filter(|m| m.l == l && m.k != k) {
        add(m.s, b.spacing(k).max(b.spacing(&m.k)));
    }
    for &(at, size) in &b.holes {
        add(Shape::circle(at, size), b.d.rules.npth_clearance());
    }
    for &(i, at, size) in &b.d.rules.exclusion {
        if i == l {
            add(Shape::rect(at, size), 1);
        }
    }
    xs.sort_unstable();
    xs.dedup();
    ys.sort_unstable();
    ys.dedup();
    (xs, ys)
}

fn connect(
    w: &World,
    k: &str,
    a: Pt,
    z: Pt,
    l: usize,
    remaining: &mut usize,
    denied: &mut Map<String, usize>,
) -> Option<Run> {
    linked(w, k, a, z, (l, false, w.b.d.line), remaining, denied)
}
fn linked(
    w: &World,
    k: &str,
    a: Pt,
    z: Pt,
    (l, fast, width): (usize, bool, i32),
    remaining: &mut usize,
    denied: &mut Map<String, usize>,
) -> Option<Run> {
    let b = w.b;
    let (xs, ys) = axes(w, k, a, z, l, width);
    let mut heap = BinaryHeap::new();
    heap.push(Reverse((0, 0, a, a)));
    let mut parent = HashMap::new();
    let mut best = HashMap::new();
    while let Some(Reverse((_, cost, p, prev))) = heap.pop() {
        if parent.contains_key(&p) {
            continue;
        }
        *remaining = remaining.checked_sub(1)?;
        parent.insert(p, prev);
        if p == z {
            let mut r = Run {
                net: k.into(),
                ..Default::default()
            };
            backtrack(&parent, p, l, &mut r);
            return Some(r);
        }
        let i = xs.binary_search(&p.0).unwrap();
        let j = ys.binary_search(&p.1).unwrap();
        let leap = |list: &[i32], i: usize, goal: i32| -> Option<i32> {
            let k = list.binary_search(&goal).ok()?;
            let count = i.abs_diff(k);
            if count < 2 {
                return None;
            }
            let jump = count.min(24);
            Some(list[if i < k { i + jump } else { i - jump }])
        };
        for q in [
            if fast {
                leap(&xs, i, z.0).map(|v| Pt(v, p.1))
            } else {
                None
            },
            if fast {
                leap(&ys, j, z.1).map(|v| Pt(p.0, v))
            } else {
                None
            },
            xs.get(i + 1).map(|&v| Pt(v, p.1)),
            xs.get(i.wrapping_sub(1)).map(|&v| Pt(v, p.1)),
            ys.get(j + 1).map(|&v| Pt(p.0, v)),
            ys.get(j.wrapping_sub(1)).map(|&v| Pt(p.0, v)),
        ]
        .into_iter()
        .flatten()
        {
            let c = cost
                + i64::from(p.taxicab(q))
                + if p != prev && direction(q.minus(p)) != direction(p.minus(prev)) {
                    i64::from(width)
                } else {
                    0
                };
            if parent.contains_key(&q) || best.get(&q).is_some_and(|&v| v <= c) {
                continue;
            }
            let segment = Shape::stroke(p, q, width);
            if !w.clear(k, segment, l) {
                let gap = if b.d.rules.clearance.is_empty() {
                    b.d.gap
                } else {
                    2000
                };
                if let Some((_, mark)) = w.near(segment, l, gap).find(|(_, m)| {
                    m.k != k
                        && m.via.is_none()
                        && m.pin.is_none()
                        && segment.too_close(m.s, b.spacing(k).max(b.spacing(&m.k)))
                }) {
                    *denied.entry(mark.k.clone()).or_default() += 1;
                }
                continue;
            }
            best.insert(q, c);
            heap.push(Reverse((c + i64::from(q.taxicab(z)) * 3 / 2, c, q, p)));
        }
    }
    None
}

// When a single trunk layer does not suffice, allow a shared middle
// drill. Each half must independently reach that exact drill.
fn bridge(
    w: &World,
    k: &str,
    a: Pt,
    z: Pt,
    remaining: &mut usize,
    denied: &mut Map<String, usize>,
) -> Option<Run> {
    let b = w.b;
    let mid = Pt((a.0 + z.0) / 2, (a.1 + z.1) / 2).snap(b.d.grid);
    let step = (b.via(mid, None).anti + b.proc.min_line).max(4 * (b.d.line + b.d.gap));
    let mut pos = None;
    for n in 0_i32..=16 {
        for side in [-1, 1] {
            let offset = n * step * side;
            for along in [0, -step, step] {
                let q = mid.plus(if a.0.abs_diff(z.0) > a.1.abs_diff(z.1) {
                    Pt(along, offset)
                } else {
                    Pt(offset, along)
                });
                *remaining = remaining.checked_sub(1)?;
                let v = b.via(q, None);
                if b.validate(&v).is_ok() && w.drill(k, &v) {
                    pos = Some(v);
                    break;
                }
            }
            if pos.is_some() {
                break;
            }
        }
        if pos.is_some() {
            break;
        }
    }
    let v = pos?;
    let mut r = Run {
        net: k.to_owned(),
        vias: vec![v.clone()],
        ..Default::default()
    };
    for (i, t) in [a, z].into_iter().enumerate() {
        let mut layers = (1..=b.n())
            .filter(|l| !b.d.planes.contains_key(l))
            .collect::<Vec<_>>();
        layers.sort_by_key(|&l| (l == 1 || l == b.n(), Reverse(l)));
        let mut ok = false;
        for l in layers {
            let quota = (*remaining / (2 - i)).min(1500);
            if quota == 0 {
                break;
            }
            let mut rem = quota;
            let path = connect(w, k, t, v.at, l, &mut rem, denied);
            *remaining -= quota - rem;
            if let Some(part) = path {
                r.lines.extend(part.lines);
                ok = true;
                break;
            }
        }
        if !ok {
            return None;
        }
    }
    Some(r)
}
#[derive(Clone, Copy, Serialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
enum Profile {
    Standard,
    TwoSided,
    Balanced,
    Inward,
}
// If any opposing face or array has its own escape structure, retain
// the two-sided search. Otherwise estimate demand across the source array
// using the radial dot product and absolute tangential cross product.
fn classify(b: &Board) -> Profile {
    let mut radial = 0_i128;
    let mut lateral = 0_i128;
    for (k, ix) in &b.nets {
        if b.plane(k).is_some() || ix.len() != 2 {
            continue;
        }
        let a = &b.pins[ix[0]];
        let z = &b.pins[ix[1]];
        if !a.array && !z.array {
            continue;
        }
        if a.array && z.array || a.l != z.l {
            return Profile::TwoSided;
        }
        let (p, q) = if a.array { (a, z) } else { (z, a) };
        let Some((body, _)) = b
            .bodies
            .iter()
            .find(|(s, l)| *l == p.l && s.touches(p.shape()))
        else {
            continue;
        };
        let center = Pt((body.lo.0 + body.hi.0) / 2, (body.lo.1 + body.hi.1) / 2);
        let u = p.at.minus(center);
        let v = q.at.minus(center);
        let (x, y) = (i128::from(u.0), i128::from(u.1));
        let (a, c) = (i128::from(v.0), i128::from(v.1));
        radial += x * a + y * c;
        lateral += (x * c - y * a).abs();
    }
    if radial < -lateral {
        Profile::Inward
    } else {
        Profile::Balanced
    }
}
// The retry driver must use exactly the same terminal requirements as
// the builder. A verified tree can exist without individual fanouts.
fn trunk_tap(b: &Board, m: &Meter, fans: &Map<usize, Run>, k: &str, i: usize) -> bool {
    fans.get(&i).is_some_and(|f| {
        m.shared.contains_key(&i)
            || (m.mixed && bus::fixed(&b.pins[i]))
            || f.vias.last().is_some_and(|v| v.drill == Drill::Through)
            || (b.plane(k).is_some() && !f.lines.is_empty())
    })
}

/// An escape must end at its own barrel. Even though a same-net contact
/// is legal in the copper DRC, routing back along the escape or crossing
/// it before that barrel gives the ball two possible first barrels.
fn crosses_escape(escape: &Run, path: &Run) -> bool {
    let Some(via) = escape.vias.last() else {
        return false;
    };
    let exit = via.at;
    let direction = |p: Pt| {
        let d = p.minus(exit);
        (d.0.signum(), d.1.signum())
    };
    path.lines.iter().any(|&(a, z, l)| {
        escape.lines.iter().any(|&(p, q, m)| {
            if l != m {
                return false;
            }
            if [p, q].contains(&exit) && [a, z].contains(&exit) {
                return direction(if p == exit { q } else { p })
                    == direction(if a == exit { z } else { a });
            }
            Shape::stroke(p, q, 0).touches(Shape::stroke(a, z, 0))
        })
    })
}

type Obstacles = Map<String, Map<String, usize>>;
fn trunks(
    b: &Board,
    m: &mut Meter,
    fans: &Map<usize, Run>,
    mut runs: Vec<Run>,
    priority: &[String],
    round: usize,
    focus: bool,
) -> Res<(Vec<Run>, Obstacles)> {
    let mut w = build(b, &runs, fans)?;
    if m.protect_supplies {
        bus::taps::protect(&mut w, m)?;
    }
    let mut obstacles = Obstacles::new();
    // Only terminals with complete, verified mechanical taps are routable.
    let mut order = b
        .nets
        .keys()
        .filter(|k| {
            (!focus || priority.contains(k) || b.plane(k).is_some())
                && b.nets[*k].iter().all(|&i| trunk_tap(b, m, fans, k, i))
        })
        .collect::<Vec<_>>();
    let shared = &m.shared.clone();
    let tap = |i: usize| {
        shared
            .get(&i)
            .copied()
            .unwrap_or_else(|| fans[&i].vias.last().map_or(b.pins[i].at, |v| v.at))
    };
    // Optional bins prefer long inter-module nets before a dense local mesh.
    let mut bins = Map::new();
    if let Some(width) = m.bin_um {
        for p in &b.d.parts {
            for net in p.bind.values() {
                let xy = bins.entry(net).or_insert([
                    p.at.0 + p.at.1,
                    p.at.0 - p.at.1,
                    p.at.0 + p.at.1,
                    p.at.0 - p.at.1,
                ]);
                xy[0] = xy[0].min(p.at.0 + p.at.1);
                xy[1] = xy[1].min(p.at.0 - p.at.1);
                xy[2] = xy[2].max(p.at.0 + p.at.1);
                xy[3] = xy[3].max(p.at.0 - p.at.1);
            }
        }
        for item in bins.values_mut() {
            item[0] = (item[2] - item[0]).max(item[3] - item[1]) / width;
        }
    }
    let mut incidence = Map::new();
    if m.mixed {
        for part in b.d.parts.iter().filter(|p| p.bind.len() >= 10) {
            for net in part.bind.values().collect::<Set<_>>() {
                *incidence.entry(net).or_insert(0usize) += 1;
            }
        }
    }
    order.sort_by_key(|&k| {
        let v = &b.nets[k];
        let span = v.iter().map(|&i| tap(i).taxicab(tap(v[0]))).max().unwrap();
        (
            b.plane(k).is_none(),
            !priority.contains(k),
            if focus && m.cluster && round > 0 {
                priority.iter().position(|n| n == k)
            } else {
                None
            },
            Reverse(b.d.rules.priority.get(k).copied().unwrap_or(0)),
            Reverse(m.array_radius.get(k).copied().unwrap_or(0)),
            Reverse(bins.get(k).map_or(0, |v| v[0])),
            Reverse(incidence.get(k).copied().unwrap_or(0) * (v.len() - 1)),
            Reverse(if m.profile == Profile::Inward {
                v.iter()
                    .map(|&i| depth(b, &b.pins[i], b.pins[i].at))
                    .max()
                    .unwrap()
            } else {
                0
            }),
            if focus { -span } else { span },
        )
    });
    let mut used = vec![0_i64; b.n() + 1];
    for r in &runs {
        for &(p, q, l) in &r.lines {
            used[l] += i64::from(p.taxicab(q));
        }
    }
    for k in order {
        if runs.iter().any(|r| &r.net == k) {
            continue;
        }
        let mut denied = Map::new();
        let v = &b.nets[k];
        let mut route = Run {
            net: k.clone(),
            ..Default::default()
        };
        for i in v {
            let r = &fans[i];
            route.vias.extend(r.vias.clone());
            route.lines.extend(&r.lines);
        }
        if b.plane(k).is_none() {
            let mut tree = vec![v[0]];
            let mut unvisited = v[1..].to_vec();
            let mut ok = true;
            while !unvisited.is_empty() {
                let mut pair = (i32::MAX, 0, 0);
                for &i in &tree {
                    for (j, &q) in unvisited.iter().enumerate() {
                        pair = pair.min((tap(i).taxicab(tap(q)), i, j));
                    }
                }
                let src = tap(pair.1);
                let dst = unvisited.remove(pair.2);
                if tap(dst) == src && (shared.contains_key(&dst) || shared.contains_key(&pair.1)) {
                    tree.push(dst);
                    continue;
                }
                let mut layers = (1..=b.n())
                    .filter(|i| {
                        !b.d.planes.contains_key(i)
                            && m.layers.as_ref().is_none_or(|allowed| allowed.contains(i))
                    })
                    .collect::<Vec<_>>();
                layers.sort_by_key(|&i| {
                    (
                        focus && i == b.n(),
                        focus && i == 1,
                        used[i],
                        focus
                            && b.reference(&b.d.ground, i)
                                .is_none_or(|g| g.abs_diff(i) > 1),
                        i == 1 || i == b.n(),
                    )
                });
                let valid = |candidate: &Run| {
                    if v.len() != 2 || b.d.pairs.is_empty() {
                        return true;
                    }
                    let mut trial = route.clone();
                    trial.lines.extend(&candidate.lines);
                    trial.vias.extend(candidate.vias.clone());
                    b.flight_length(&trial).is_ok()
                };
                let mut step = if m.cluster {
                    let path = bus::cluster::shortcut(&w, k, src, tap(dst), &layers, m)
                        .filter(valid)
                        .or_else(|| {
                            if !focus || round > 0 {
                                bus::cluster::weave(&w, k, src, tap(dst), &layers, m).filter(valid)
                            } else {
                                None
                            }
                        });
                    if let Some(r) = &path {
                        for &(u, z, l) in &r.lines {
                            used[l] += i64::from(u.taxicab(z));
                        }
                    }
                    path
                } else if b.d.rules.power.is_some() {
                    layers.iter().find_map(|&l| {
                        power::straight(&w, k, src, tap(dst), l, b.d.line, m)
                            .inspect(|run| used[l] += run.length())
                    })
                } else {
                    None
                };
                if step.is_none()
                    && round > 0
                    && v.len() == 2
                    && priority.contains(k)
                    && m.layers.is_none()
                    && (b.d.coupled.is_empty() || b.d.pairs.is_empty())
                {
                    step = perimeter::join(&w, k, src, tap(dst), m, true);
                    if let Some(run) = &step {
                        for &(u, v, l) in &run.lines {
                            used[l] += i64::from(u.taxicab(v));
                        }
                    }
                }
                // Leave headroom for future negotiation and try all signal layers before exhaustion.
                let reserve = if m.profile == Profile::Balanced && round < 6 {
                    m.left(k) / 2
                } else if round == 0 {
                    m.left(k) / 4
                } else {
                    0
                };
                let lanes = if m.profile == Profile::Balanced {
                    layers.len().max(2)
                } else {
                    2
                };
                let local = m.left(k) - reserve;
                let rank = m.channel && focus && v.len() == 2;
                let mut shortest = None;
                for &l in &layers {
                    if step.is_some() {
                        break;
                    }
                    let quota = (m.left(k) - reserve).min(local / lanes + 1);
                    if quota == 0 {
                        break;
                    }
                    let mut remaining = quota;
                    let (a, z) = if depth(b, &b.pins[dst], tap(dst))
                        > depth(b, &b.pins[pair.1], src).max(0)
                    {
                        (tap(dst), src)
                    } else {
                        (src, tap(dst))
                    };
                    let result = linked(
                        &w,
                        k,
                        a,
                        z,
                        (l, m.mixed, b.d.line),
                        &mut remaining,
                        &mut denied,
                    );
                    m.spend(k, quota - remaining);
                    if let Some(r) = result {
                        if m.perimeter_fans
                            && v.iter()
                                .any(|i| b.pins[*i].array && crosses_escape(&fans[i], &r))
                        {
                            continue;
                        }
                        if !b.d.coupled.is_empty() && !b.d.pairs.is_empty() && v.len() == 2 {
                            let mut trial = route.clone();
                            trial.lines.extend(&r.lines);
                            let Ok(distance) = b.flight_length(&trial) else {
                                continue;
                            };
                            if rank {
                                let key = (distance.round() as i64, used[l], l);
                                if shortest.as_ref().is_none_or(|(best, _)| key < *best) {
                                    shortest = Some((key, r));
                                }
                                continue;
                            }
                        }
                        used[l] += r.length();
                        step = Some(r);
                        break;
                    }
                }
                if let Some(((_, _, l), r)) = shortest {
                    used[l] += r.length();
                    step = Some(r);
                }
                if step.is_none() && m.mixed && !focus && m.layers.is_none() && m.left(k) > 1 {
                    let quota = (m.left(k) / 2).min(8000);
                    let mut fuel = quota;
                    step = bridge(&w, k, src, tap(dst), &mut fuel, &mut denied);
                    m.spend(k, quota - fuel);
                    if let Some(run) = &step {
                        for &(a, z, l) in &run.lines {
                            used[l] += i64::from(a.taxicab(z));
                        }
                    }
                }
                if step.is_none()
                    && m.cluster
                    && focus
                    && round == 0
                    && let Some(r) =
                        bus::cluster::weave(&w, k, src, tap(dst), &layers, m).filter(valid)
                {
                    for &(u, z, l) in &r.lines {
                        used[l] += i64::from(u.taxicab(z));
                    }
                    step = Some(r);
                }
                let Some(r) = step else {
                    ok = false;
                    break;
                };
                w.insert(&r)?;
                route.vias.extend(r.vias);
                route.lines.extend(r.lines);
                tree.push(dst);
            }
            if !ok {
                w = build(b, &runs, fans)?;
                obstacles.insert(k.clone(), denied);
                continue;
            }
        }
        runs.push(route);
        crate::hdi::preview::routing(b, &runs, false);
    }
    Ok((runs, obstacles))
}

pub(super) fn solve(
    b: &Board,
    seed: &[Run],
    dirty: &Set<String>,
    limit: Option<usize>,
    allow_exterior: bool,
) -> Res<Solution> {
    engine(b, seed, dirty, limit, allow_exterior, Profile::Standard)
}
pub(super) fn normalized(b: &Board, limit: Option<usize>) -> Res<Solution> {
    engine(b, &[], &Set::new(), limit, true, classify(b))
}
fn engine(
    b: &Board,
    seed: &[Run],
    dirty: &Set<String>,
    limit: Option<usize>,
    allow_exterior: bool,
    profile: Profile,
) -> Res<Solution> {
    let start = Instant::now();
    if !seed.is_empty()
        || !b.d.locked.is_empty()
        || !b.d.probes.is_empty()
        || !b.d.pairs.is_empty()
        || !b.d.coupled.is_empty()
        || !b.pins.iter().any(|p| p.array)
    {
        return guided::solve(b, seed, dirty, "guided", limit).map(|mut s| {
            s.diagnostic["method"] = json!("guided_fallback");
            s
        });
    }

    let per_net = if b.d.budget == 0 { 20000 } else { b.d.budget };
    let mut m = Meter {
        perimeter: perimeter::Counters::default(),
        allow_exterior,
        layers: None,
        profile,
        cluster: false,
        flight: false,
        array_radius: Map::new(),
        held: Map::new(),
        shared: Map::new(),
        perimeter_fans: false,
        protect_supplies: false,
        channel: false,
        mixed: false,
        bin_um: None,
        cap: (b.nets.len() * per_net).min(limit.unwrap_or(usize::MAX)),
        work: 0,
        per_net,
        spent: Map::new(),
    };
    let mut failed = Map::new();
    let fans = reserve(b, &mut m, &mut failed, &[], &Set::new())?;
    let access = m.work;
    let (mut runs, mut denied) = trunks(b, &mut m, &fans, vec![], &[], 0, false)?;
    let mut open = b.verify(&runs)?;
    let mut rounds = vec![json!({"open":open,"expanded":m.work})];
    let mut wins = 0;
    let bridge_open = |runs: &mut Vec<Run>, denied: &mut Obstacles, m: &mut Meter| -> Res<()> {
        let open = b.verify(runs)?;
        if open.is_empty() {
            return Ok(());
        }
        let mut w = build(b, runs, &fans)?;
        for k in &open {
            let pins = &b.nets[k];
            if pins.len() != 2 {
                continue;
            }
            if failed.contains_key(k) || runs.iter().any(|r| r.net == *k) {
                continue;
            }
            let quota = if m.profile == Profile::Balanced {
                m.left(k) / 3
            } else {
                m.left(k)
            };
            let mut remaining = quota;
            let p = &fans[&pins[0]];
            let z = &fans[&pins[1]];
            let path = bridge(
                &w,
                k,
                p.vias.last().unwrap().at,
                z.vias.last().unwrap().at,
                &mut remaining,
                denied.entry(k.clone()).or_default(),
            );
            m.spend(k, quota - remaining);
            let path = path.or_else(|| {
                perimeter::join(
                    &w,
                    k,
                    p.vias.last().unwrap().at,
                    z.vias.last().unwrap().at,
                    m,
                    false,
                )
            });
            if let Some(mut run) = path {
                w.insert(&run)?;
                for f in [p, z] {
                    run.lines.extend(&f.lines);
                    run.vias.extend(f.vias.clone());
                }
                runs.push(run);
            }
        }

        Ok(())
    };
    if !open.is_empty() {
        bridge_open(&mut runs, &mut denied, &mut m)?;
        open = b.verify(&runs)?;
        rounds.push(json!({"bridge":true,"open":open,"expanded":m.work}));
    }
    for round in 1..=if m.profile == Profile::Balanced { 6 } else { 3 } {
        if open.is_empty() || m.work == m.cap {
            break;
        }
        let mut selected = Set::new();
        for k in &open {
            if m.left(k) == 0 {
                continue;
            }
            let Some(conflicts) = denied.get(k) else {
                continue;
            };
            let mut blocked = conflicts
                .iter()
                .filter(|(q, _)| {
                    b.plane(q).is_none() && m.left(q) > 0 && runs.iter().any(|r| r.net == **q)
                })
                .collect::<Vec<_>>();
            blocked.sort_by_key(|&(q, n)| (Reverse(n), q));
            let count = if m.profile == Profile::Balanced {
                round
            } else {
                1 << round
            };
            selected.extend(blocked.into_iter().take(count).map(|(q, _)| q.clone()));
        }
        if selected.is_empty() {
            break;
        }
        let keep = runs
            .iter()
            .filter(|r| !selected.contains(&r.net))
            .cloned()
            .collect();
        let (mut cand, mut reason) = trunks(b, &mut m, &fans, keep, &open, round, false)?;
        bridge_open(&mut cand, &mut reason, &mut m)?;
        let missing = b.verify(&cand)?;
        let improved = missing.len() < open.len();
        rounds.push(
            json!({"rerouted":selected,"open":missing,"expanded":m.work,"improved":improved}),
        );
        if improved {
            denied = reason;
            open = missing;
            runs = cand;
            wins += 1;
        }
    }
    if profile != Profile::Standard {
        let start = m.work;
        let before = open.len();
        if !open.is_empty() {
            wins += exchange::recover(b, &mut m, &fans, &mut runs, &mut open, &mut rounds)?;
        }
        let after = m.work;
        if !open.is_empty() {
            wins += exchange::repair(b, &mut m, &fans, &mut runs, &mut open, &denied, &mut rounds)?;
        }
        rounds.push(json!({"profile":profile,"projected_expanded":after-start,"exchange_expanded":m.work-after,"recovered":before-open.len(),"open":open,"expanded":m.work}));
    }
    denied.retain(|k, _| open.contains(k));
    let errors = open
        .iter()
        .map(|k| {
            (
                k.clone(),
                failed.remove(k).unwrap_or_else(|| {
                    if m.left(k) == 0 {
                        "budget"
                    } else {
                        "search_exhausted"
                    }
                    .into()
                }),
            )
        })
        .collect();
    Ok(Solution {
        runs,
        open,
        errors,
        us: start.elapsed().as_micros(),
        stats: Stats {
            expanded: m.work,
            ripped: wins,
            ..Default::default()
        },
        diagnostic: json!({"method":"fixed","perimeter":m.perimeter,"access":access,"remaining":m.cap-m.work,"work":m.spent,"rounds":rounds,"denied":denied}),
    })
}

#[cfg(test)]
mod escape_tests {
    use super::*;

    #[test]
    fn first_barrel_cannot_be_bypassed_or_retraced() {
        let p = Pt(1000, 2000);
        let z = Pt(2000, 2000);
        let escape = Run {
            lines: vec![(p, z, 1)],
            vias: parse(
                &json!([{"at":z,"tool":240,"finished":200,"first":1,"last":6,
                               "plate":20,"land":400,"anti":650,"drill":"through"}]),
            )
            .unwrap(),
            ..Run::default()
        };
        let blocked = |a, b, layer| {
            crosses_escape(
                &escape,
                &Run {
                    lines: vec![(a, b, layer)],
                    ..Run::default()
                },
            )
        };
        assert!(blocked(Pt(1500, 1700), Pt(1500, 2400), 1));
        assert!(blocked(Pt(1500, 2000), z, 1));
        assert!(blocked(z, p, 1));
        assert!(!blocked(z, Pt(2400, 2000), 1));
        assert!(!blocked(Pt(2000, 1300), z, 1));
        assert!(!blocked(Pt(1500, 1700), Pt(1500, 2400), 6));
    }
}
