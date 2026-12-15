use super::*;
struct Growth<'a> {
    w: World<'a>,
    left: usize,
    vias: usize,
    max_vias: usize,
    radius: i32,
}
impl Growth<'_> {
    fn pay(&mut self) -> bool {
        if self.left == 0 {
            return false;
        }
        self.left -= 1;
        true
    }
    fn ray(&mut self, k: &str, at: Pt, d: Pt, l: usize) -> Pt {
        let width = self.w.b.d.line;
        let (mut lo, mut hi) = (0, self.radius / width);
        while lo < hi && self.pay() {
            let steps = (lo + hi + 1) / 2;
            let tip = at.plus(Pt(d.0 * steps, d.1 * steps));
            if self.w.clear(k, Shape::stroke(at, tip, width), l) {
                lo = steps;
            } else {
                hi = steps - 1;
            }
        }
        at.plus(Pt(d.0 * lo, d.1 * lo))
    }
    fn add(&mut self, r: &mut Run, a: Pt, z: Pt, l: usize) -> Res<()> {
        if a == z || r.lines.len() >= 880 {
            return Ok(());
        }
        if r.lines
            .iter()
            .any(|&(x, y, i)| i == l && ((a == x && z == y) || (a == y && z == x)))
        {
            return Ok(());
        }
        let branch = Run {
            net: r.net.clone(),
            lines: vec![(a, z, l)],
            ..Run::default()
        };
        self.w.insert(&branch)?;
        r.lines.push((a, z, l));
        Ok(())
    }
    fn pad(&mut self, r: &mut Run, at: Pt, l: usize, vertical: bool) -> Res<()> {
        let d = self.w.b.d.line;
        let orient = |x, y| if vertical { Pt(y, x) } else { Pt(x, y) };
        let axis = orient(0, d);
        let low = self.ray(&r.net, at, orient(0, -d), l);
        let high = self.ray(&r.net, at, axis, l);
        self.add(r, low, high, l)?;
        if r.lines.len() >= 880 {
            return Ok(());
        }
        let bottom = low.taxicab(at) / d;
        let top = high.taxicab(at) / d;
        // All filling strokes have legal tool width and meet a continuous
        // spine. Thermal conductivity comes from the existing copper union.
        for y in 0..=top.max(bottom) {
            for u in [y, -y] {
                if u < -bottom || u > top || self.left == 0 || r.lines.len() >= 880 {
                    continue;
                }
                let mid = at.plus(orient(0, u * d));
                let x = self.ray(&r.net, mid, orient(-d, 0), l);
                let z = self.ray(&r.net, mid, orient(d, 0), l);
                self.add(r, x, z, l)?;
                if y == 0 {
                    break;
                }
            }
        }
        Ok(())
    }
    fn drill(&mut self, r: &mut Run, p: &Pin) -> Res<Option<Pt>> {
        let b = self.w.b;
        let k = r.net.clone();
        let land = p.land.as_ref().ok_or("E_HEAT pad")?;
        let v = b.via(p.at, None);
        let reach = |size: i32, mask: i32| {
            (size / 2 + b.spacing(&k)).max(mask / 2 + b.proc.mask_bridge) + v.land / 2
        };
        let x = reach(land.size.0, land.mask.0);
        let y = reach(land.size.1, land.mask.1);
        let mut points = r
            .vias
            .iter()
            .filter(|v| p.at.d2(v.at) <= i64::from(self.radius).pow(2))
            .map(|v| (false, v.at))
            .collect::<Vec<_>>();
        if self.vias < self.max_vias && r.vias.len() < 880 {
            for sign in [-1, 1] {
                for step in 0..=4 {
                    let d = b.d.line * step;
                    for offset in [Pt(sign * (x + d), 0), Pt(0, sign * (y + d))] {
                        if offset.taxicab(Pt(0, 0)) <= self.radius {
                            points.push((true, p.at.plus(offset)));
                        }
                    }
                }
            }
        }
        points.sort_by_key(|&(new, a)| (new, a.d2(p.at), a));
        for (new, a) in points {
            if !self.pay() || r.lines.len() >= 878 {
                break;
            }
            let v = b.via(a, None);
            if new && (b.validate(&v).is_err() || !self.w.drill(&k, &v)) {
                continue;
            }
            for elbow in [Pt(a.0, p.at.1), Pt(p.at.0, a.1)] {
                let strokes = [(p.at, elbow, p.l), (elbow, a, p.l)];
                if !strokes
                    .iter()
                    .all(|&(u, z, l)| u == z || self.w.clear(&k, Shape::stroke(u, z, b.d.line), l))
                {
                    continue;
                }
                if new {
                    let bore = Run {
                        net: k.clone(),
                        vias: vec![v.clone()],
                        ..Run::default()
                    };
                    self.w.insert(&bore)?;
                    r.vias.push(v);
                    self.vias += 1;
                }
                for (u, z, l) in strokes {
                    self.add(r, u, z, l)?;
                }
                return Ok(Some(a));
            }
        }
        Ok(None)
    }
}

pub(super) fn grow(
    b: &Board,
    runs: &mut [Run],
    cases: &[Value],
    budget: usize,
    via_limit: usize,
    radius: i32,
) -> V {
    let mut watts = Map::new();
    let mut supply = Set::new();
    for c in cases {
        for load in c["loads"].as_array().ok_or("E_HEAT load")? {
            for key in ["source", "sink"] {
                for id in load[key].as_array().ok_or("E_HEAT terminal")? {
                    let pin = b.pins.iter().find(|p| id == &p.id).ok_or("E_HEAT port")?;
                    supply.insert(&pin.net);
                }
            }
        }
        for (id, v) in c["watts"].as_object().ok_or("E_HEAT heat")? {
            let v = v.as_f64().ok_or("E_HEAT watts")?;
            let x = watts.entry(id.clone()).or_insert(0_f64);
            *x = x.max(v);
        }
    }
    let mut active = vec![];
    let mut omitted = vec![];
    for p in &b.pins {
        let Some(&heat) = watts.get(&p.id) else {
            continue;
        };
        if heat <= 0. {
            continue;
        }
        if p.net.is_empty()
            || !supply.contains(&p.net)
            || b.d.locked.contains(&p.net)
            || b.d.coupled.iter().any(|pair| pair.nets.contains(&p.net))
            || b.d.pairs.iter().any(|(a, z, _)| p.net == *a || p.net == *z)
        {
            omitted.push(p.id.clone());
        } else {
            active.push((p, heat));
        }
    }
    active.sort_by(|(p, x), (q, y)| y.total_cmp(x).then(p.id.cmp(&q.id)));
    let mut g = Growth {
        w: route::replay(b, runs)?,
        left: budget,
        vias: 0,
        max_vias: via_limit,
        radius,
    };
    let mut log = vec![];
    let mut lines = 0;
    let mut deferred = vec![];
    for (pin, _) in active {
        if g.left == 0 {
            deferred.push(pin.id.clone());
            continue;
        }
        let r = runs
            .iter_mut()
            .find(|r| r.net == pin.net)
            .ok_or("E_HEAT net")?;
        let count = r.lines.len();
        let cost = g.left;
        let nv = g.vias;
        let tip = g.drill(r, pin)?;
        let land = pin.land.as_ref().ok_or("E_HEAT source missing")?;
        let orientation = land.size.1 > land.size.0;
        g.pad(r, pin.at, pin.l, orientation)?;
        if let Some(q) = tip
            && b.plane(&pin.net).is_none()
        {
            g.pad(r, q, if pin.l == 1 { b.n() } else { 1 }, !orientation)?;
        }
        lines += r.lines.len() - count;
        log.push(json!({"pin":pin.id,"net":pin.net,"added_vias":g.vias-nv,"segments":r.lines.len()-count,"spent":cost-g.left}));
    }
    Ok(
        json!({"expanded":budget-g.left,"budget":budget,"added_vias":g.vias,"added_segments":lines,"pins":log,"deferred":deferred,"unmodified_heated_pins":omitted,"radius_um":radius,"via_limit":via_limit}),
    )
}
