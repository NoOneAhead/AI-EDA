//! Final opposite-face escape. Keep the old copper intact. A straight visible
//! interval is one search state, with a bounded number of tangent-axis crossings.
use super::*;
mod trade;
use std::collections::VecDeque;

// Supporting lines at x=r and y=r are connected by a 45 degree tangent
// x+y=ceil(sqrt(2)*r). The ordinary World predicate still checks every move.
fn bevel(at: Pt, dx: i32, dy: i32, r: i32) -> (Pt, Pt) {
    let s = (2 * i64::from(r).pow(2)).isqrt() as i32 + 1 - r;
    (at.plus(Pt(dx * r, dy * s)), at.plus(Pt(dx * s, dy * r)))
}

#[derive(Default)]
struct Lanes {
    xs: Vec<i32>,
    ys: Vec<i32>,
    corners: Map<Pt, Set<Pt>>,
}

impl Lanes {
    fn axes(&mut self) -> Option<()> {
        for axis in [&mut self.xs, &mut self.ys] {
            axis.sort_unstable();
            axis.dedup();
            if axis.len() > 256 {
                return None;
            }
        }
        Some(())
    }
    fn build(w: &World, a: Pt, end: &Pin, reach: i32) -> Option<Self> {
        let b = w.b;
        let z = end.at;
        let inside = |p: Pt| {
            (a.0.min(z.0) - reach..=a.0.max(z.0) + reach).contains(&p.0)
                && (a.1.min(z.1) - reach..=a.1.max(z.1) + reach).contains(&p.1)
        };
        let mut out = Self {
            xs: vec![a.0, z.0],
            ys: vec![a.1, z.1],
            ..Self::default()
        };
        for m in w
            .marks
            .iter()
            .filter(|m| m.l == end.l && m.k != end.net && (m.via.is_some() || m.pin.is_some()))
        {
            // Duplicate support coordinates cannot increase the final rank.
            // Avoid allocating the rest of an over-dense window.
            if out.xs.len() >= 512 || out.ys.len() >= 512 {
                out.axes()?;
            }
            let gap = b.spacing(&end.net).max(b.spacing(&m.k)) + b.d.line / 2;
            let r = gap + m.s.radius;
            for (x, dx) in [(m.s.lo.0, -1), (m.s.hi.0, 1)] {
                for (y, dy) in [(m.s.lo.1, -1), (m.s.hi.1, 1)] {
                    let p = Pt(x, y);
                    let q = p.plus(Pt(dx * r, dy * r));
                    if !inside(q) {
                        continue;
                    }
                    out.xs.push(q.0);
                    out.ys.push(q.1);
                    if m.s.radius == 0 {
                        let (u, v) = bevel(p, dx, dy, r);
                        if inside(u) && inside(v) {
                            out.xs.push(v.0);
                            out.ys.push(u.1);
                            out.corners.entry(u).or_default().insert(v);
                            out.corners.entry(v).or_default().insert(u);
                        }
                    }
                }
            }
        }
        out.axes()?;
        Some(out)
    }

    fn reach(
        &self,
        w: &World,
        start: Pt,
        end: &Pin,
        m: &mut Meter,
        tests: &mut usize,
    ) -> Option<Run> {
        let k = &end.net;
        let mut queue = VecDeque::from([start]);
        let mut pred = HashMap::from([(start, start)]);
        let mut seen = [Set::new(), Set::new()];
        'work: while let Some(p) = queue.pop_front() {
            if pred.contains_key(&end.at) {
                break;
            }
            let mut clear = |q| {
                *tests += 1;
                w.clear(k, Shape::stroke(p, q, w.b.d.line), end.l)
            };
            let mut offer = |q| {
                if let std::collections::hash_map::Entry::Vacant(e) = pred.entry(q) {
                    e.insert(p);
                    queue.push_back(q);
                }
            };
            for (axis, (values, at)) in [(&self.xs, p.0), (&self.ys, p.1)].into_iter().enumerate() {
                if !seen[axis].insert(p) {
                    continue;
                }
                if m.left(k) == 0 {
                    break 'work;
                }
                m.spend(k, 1);
                let i = values.binary_search(&at).ok()?;
                let point = |n| if axis == 0 { Pt(n, p.1) } else { Pt(p.0, n) };
                // The swept shape grows monotonically on each side. All
                // crossings of the interval can reuse its tested clearance.
                let lo = values[..i].partition_point(|&n| !clear(point(n)));
                let hi = i + 1 + values[i + 1..].partition_point(|&n| clear(point(n)));
                for &n in &values[lo..hi] {
                    let q = point(n);
                    seen[axis].insert(q);
                    offer(q);
                }
            }
            if let Some(next) = self.corners.get(&p) {
                for &q in next {
                    if m.left(k) == 0 {
                        break 'work;
                    }
                    m.spend(k, 1);
                    if clear(q) {
                        offer(q);
                    }
                }
            }
        }
        if !pred.contains_key(&end.at) {
            return None;
        }
        let mut path = Run {
            net: k.clone(),
            ..Run::default()
        };
        backtrack(&pred, end.at, end.l, &mut path);
        Some(path)
    }
}

fn step(b: &Board) -> i32 {
    (b.d.coupled
        .iter()
        .find_map(|c| c.via_pitch_um)
        .unwrap_or(4 * b.d.grid)
        / 2)
    .max(b.d.line + b.d.gap)
}

fn fill(
    w: &World,
    p: &Pin,
    q: &Pin,
    m: &mut Meter,
    tests: &mut usize,
    first: &mut Option<Pt>,
) -> Option<Run> {
    let b = w.b;
    let k = &p.net;
    let h = step(b);
    let mut choices = [-h, h]
        .into_iter()
        .flat_map(|dx| [-h, h].map(|dy| p.at.plus(Pt(dx, dy))))
        .collect::<Vec<_>>();
    choices.sort_by_key(|&x| (x.d2(q.at), x));
    for at in choices {
        if m.left(k) == 0 {
            break;
        }
        m.spend(k, 1);
        let v = b.via(at, None);
        if !w.clear(k, Shape::stroke(p.at, at, b.d.line), p.l)
            || b.validate(&v).is_err()
            || !w.drill(k, &v)
        {
            continue;
        }
        first.get_or_insert(at);
        if let Some(lanes) = Lanes::build(w, at, q, 12 * h)
            && let Some(mut r) = lanes.reach(w, at, q, m, tests)
        {
            r.vias.push(v);
            append(&mut r, at, p.at, p.l);
            return Some(r);
        }
    }
    None
}

pub(in crate::hdi::route::endpoints::bus) fn run(
    b: &Board,
    m: &mut Meter,
    runs: &mut Vec<Run>,
    open: &mut Vec<String>,
    goals: &Goals,
    history: &mut Vec<Value>,
) -> Res<()> {
    if !goals.transfer || !m.flight {
        return Ok(());
    }
    let mut todo = Vec::new();
    for k in open.iter() {
        let ids = &b.nets[k];
        if goals.protected.contains(k)
            || goals.required.contains(k)
            || ids.len() != 2
            || b.width(k) != b.d.line
            || m.left(k) == 0
            || runs.iter().any(|r| r.net == *k)
        {
            continue;
        }
        let (a, z) = (&b.pins[ids[0]], &b.pins[ids[1]]);
        let (p, q) = if a.array { (a, z) } else { (z, a) };
        if p.array
            && !q.array
            && !fixed(p)
            && !fixed(q)
            && p.l != q.l
            && [p.l, q.l].iter().all(|l| {
                !b.d.planes.contains_key(l)
                    && m.layers.as_ref().is_none_or(|layers| layers.contains(l))
            })
        {
            todo.push((p, q));
        }
    }
    todo.sort_by_key(|(p, q)| (p.at.taxicab(q.at), p.net.clone()));
    let mut pending = Vec::new();
    for (p, q) in todo {
        let k = &p.net;
        if m.left(k) == 0 {
            continue;
        }
        let before = m.work;
        let mut tests = 0;
        let w = replay(b, runs)?;
        let mut first = None;
        let rejection = if let Some(r) = fill(&w, p, q, m, &mut tests, &mut first) {
            let path = b.flight_length(&r);
            let mut proposed = runs.clone();
            proposed.push(r);
            match path.and_then(|_| b.verify(&proposed)) {
                Ok(left)
                    if left.len() + 1 == open.len()
                        && !left.contains(k)
                        && left.iter().all(|n| open.contains(n)) =>
                {
                    *runs = proposed;
                    *open = left;
                    None
                }
                Ok(_) => Some("no strict gain".into()),
                Err(why) => Some(why),
            }
        } else {
            if let Some(site) = first {
                pending.push((p, q, site));
            }
            Some("no clear face".into())
        };
        history.push(
            json!({"opposite_face":k,"cost":m.work-before,"expanded":m.work,
            "visibility_tests":tests, "accepted":rejection.is_none(),"rejection":rejection}),
        );
    }
    trade::run(b, m, runs, open, goals, history, pending);
    Ok(())
}

#[test]
fn tangent_corner_remains_clear() {
    let land = Shape::rect(Pt(0, 0), Pt(500, 400));
    let (a, b) = bevel(land.hi, 1, 1, 159);
    assert!(!Shape::stroke(a, b, 110).too_close(land, 104));
    assert!(Shape::stroke(a, b, 110).too_close(land, 105));
}

#[test]
fn bound_distinct_axes_only() {
    let mut r = Lanes::default();
    r.xs.extend((0..256).cycle().take(513));
    r.ys.extend([0; 513]);
    assert!(r.axes().is_some());
    assert_eq!((r.xs.len(), r.ys.len()), (256, 1));
    r.xs.push(256);
    assert!(r.axes().is_none());
}

#[test]
fn last_visible_interval_respects_both_budgets() {
    let q = json!({"size":[18000,16000],"grid":100,"line":150,"gap":150,
        "process":"ML23","copper":[18,18,18,18],"dielectric":[80,1000,80],"ground":"GND","planes":{},
        "parts":[{"id":"P","mpn":"test","at":[9000,8000],"bind":{"1":"A","2":"A"},
        "package":{"source":{"scope":"test coupon"},"kind":"coupon","height":1000,
        "body":[5400,4000],"court":100,"tolerance":0,
        "lands":{"p":{"size":[500,600],"mask":[560,660],"paste":[500,600],"rect":true}},
        "sites":[["1","A","passive",[-1000,0],"p"],["2","A","passive",[1000,0],"p"]]}}]});
    let b = Board::compile(parse(&q).unwrap(), &library().unwrap()).unwrap();
    let world = World::new(&b).unwrap();
    let start = b.pins[0].at;
    let end = &b.pins[1];
    let lanes = Lanes::build(&world, start, end, 2000).unwrap();
    for (cap, per_net, want, cost) in [
        (0, 1, false, 0),
        (1, 0, false, 0),
        (1, 10, true, 1),
        (10, 1, true, 1),
        (10, 10, true, 2),
    ] {
        let mut m = Meter {
            perimeter: Default::default(),
            allow_exterior: true,
            layers: None,
            profile: Profile::Balanced,
            channel: true,
            mixed: true,
            bin_um: None,
            cluster: true,
            flight: true,
            array_radius: Map::new(),
            shared: Map::new(),
            cap,
            work: 0,
            per_net,
            spent: Map::new(),
        };
        let mut tests = 0;
        let path = lanes.reach(&world, start, end, &mut m, &mut tests);
        assert_eq!(path.is_some(), want);
        assert_eq!(m.work, cost);
        assert_eq!(m.spent.get("A").copied().unwrap_or(0), cost);
        if let Some(r) = path {
            assert_eq!(r.lines, vec![(end.at, start, end.l)]);
            assert!(b.verify(&[r]).unwrap().is_empty());
        }
    }
}
