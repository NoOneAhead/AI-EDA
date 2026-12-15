//! Repack attached parts around dual-sided escape neighborhoods. Every
//! location is derived from the current lands, assigned terminals and stack.
use super::*;

/// Use an actual gap between populated rows. The outside terminal takes
/// the farther track to prevent a crossing in the turn. Both tails still
/// go through the ordinary router's skew and stub-length checks.
pub(super) fn side_exit(
    ab: [Pt; 2],
    target: Pt,
    remote: Pt,
    pins: impl Iterator<Item = Pt>,
    toward: bool,
) -> Res<(Pt, Pt)> {
    let axis = ab[1].minus(ab[0]);
    require(
        (axis.0 == 0) != (axis.1 == 0) && ab.contains(&target),
        "termination axis",
    )?;
    let horizontal = axis.1 == 0;
    let pitch = axis.0.abs() + axis.1.abs();
    let row = |p: Pt| if horizontal { p.1 } else { p.0 };
    let col = |p: Pt| if horizontal { p.0 } else { p.1 };
    let side = col(remote).signum() * if toward { 1 } else { -1 };
    require(side != 0, "ambiguous exit side")?;
    let column = ab
        .iter()
        .map(|&p| col(p) * side)
        .max()
        .ok_or("E_CLUSTER endpoints")?;
    let mut distances = pins.map(|p| row(p) - row(target)).filter(|v| *v != 0);
    let first = distances.next().ok_or("E_CLUSTER no array rows")?;
    let (mut lo, mut hi) = (i32::MIN, i32::MAX);
    for d in std::iter::once(first).chain(distances) {
        if d < 0 {
            lo = lo.max(d);
        } else {
            hi = hi.min(d);
        }
    }
    let gap = [lo, hi]
        .into_iter()
        .filter(|d| *d != i32::MAX && *d != i32::MIN && d.abs() >= 4 * pitch)
        .max_by_key(|d| d.abs())
        .ok_or("E_CLUSTER no open row adjacent to termination")?;
    let distant = col(target) * side != column;
    let row_offset = gap / 2 + gap.signum() * if distant { pitch } else { -pitch };
    let lead = if horizontal { Pt(side, 0) } else { Pt(0, side) };
    let normal = if horizontal {
        Pt(0, row_offset)
    } else {
        Pt(row_offset, 0)
    };
    Ok((target.plus(normal), lead))
}

fn owner(id: &str) -> &str {
    id.split_once('.').map_or(id, |x| x.0)
}

fn expanded(mut s: BoxAt, n: i32) -> BoxAt {
    s.lo = s.lo.minus(Pt(n, n));
    s.hi = s.hi.plus(Pt(n, n));
    s
}
fn intersects(a: BoxAt, b: BoxAt) -> bool {
    a.lo.0 <= b.hi.0 && a.lo.1 <= b.hi.1 && a.hi.0 >= b.lo.0 && a.hi.1 >= b.lo.1
}
fn inside(p: Pt, s: BoxAt) -> bool {
    p.0 > s.lo.0 && p.1 > s.lo.1 && p.0 < s.hi.0 && p.1 < s.hi.1
}

struct Array {
    area: BoxAt,
    step: i32,
    returns: Vec<Pt>,
}
fn arrays(b: &Board) -> Res<Map<String, Array>> {
    let mut map = Map::new();
    for p in &b.d.parts {
        let pins = b
            .pins
            .iter()
            .filter(|v| v.array && owner(&v.id) == p.id)
            .collect::<Vec<_>>();
        if pins.is_empty() {
            continue;
        }
        let mut body = p.package.as_ref().ok_or("E_CLUSTER array package")?.body;
        if p.rot % 180 != 0 {
            body = Pt(body.1, body.0);
        }
        let half = Pt(body.0 / 2, body.1 / 2);
        let area = BoxAt {
            face: if p.bottom { b.n() } else { 1 },
            lo: p.at.minus(half),
            hi: p.at.plus(half),
        };
        let mut xs = pins.iter().map(|v| v.at.0).collect::<Vec<_>>();
        xs.sort();
        xs.dedup();
        let step = xs
            .windows(2)
            .map(|s| s[1] - s[0])
            .min()
            .ok_or("E_CLUSTER ball pitch")?;
        require(step >= 2 && step % 2 == 0, "cluster pitch")?;
        let returns = pins
            .iter()
            .filter(|v| v.net == b.d.ground && matches!(v.name.as_str(), "VSS" | "VSSQ"))
            .map(|v| v.at)
            .collect();
        map.insert(
            p.id.clone(),
            Array {
                area,
                step,
                returns,
            },
        );
    }
    require(!map.is_empty(), "missing array anchors")?;
    Ok(map)
}

fn slots(at: Pt, step: i32) -> [Pt; 4] {
    let h = step / 2;
    [Pt(-h, -h), Pt(h, -h), Pt(-h, h), Pt(h, h)].map(|a| a.plus(at))
}

// Bipartite cardinality, not a routed-net verdict. Plane sharing and
// simultaneous trace conflicts are left to the actual escape solver.
fn access(b: &Board, arrays: &Map<String, Array>) -> V {
    fn augment(
        i: usize,
        edges: &[Vec<usize>],
        taken: &mut [Option<usize>],
        seen: &mut [bool],
    ) -> bool {
        for &v in &edges[i] {
            if seen[v] {
                continue;
            }
            seen[v] = true;
            if taken[v].is_none_or(|k| augment(k, edges, taken, seen)) {
                taken[v] = Some(i);
                return true;
            }
        }
        false
    }
    let w = World::new(b)?;
    let mut result = Map::new();
    for (name, a) in arrays {
        let mut edges = vec![];
        let mut sites = Map::new();
        let mut blocked = vec![];
        for pin in b
            .pins
            .iter()
            .filter(|x| x.array && owner(&x.id) == name && !x.net.is_empty())
        {
            let mut available = vec![];
            for pos in slots(pin.at, a.step) {
                let v = b.via(pos, None);
                if w.drill(&pin.net, &v)
                    && w.clear(
                        &pin.net,
                        Shape::stroke(pin.at, pos, b.width(&pin.net)),
                        pin.l,
                    )
                {
                    let n = sites.len();
                    available.push(*sites.entry(pos).or_insert(n));
                }
            }
            if available.is_empty() {
                blocked.push(&pin.id);
            }
            edges.push(available);
        }
        let mut taken = vec![None; sites.len()];
        let matched = (0..edges.len())
            .filter(|&i| augment(i, &edges, &mut taken, &mut vec![false; sites.len()]))
            .count();
        result.insert(name,json!({"connected_balls":edges.len(),"legal_sites":sites.len(),"distinct_matches":matched,
          "blocked":blocked.len(),"no_direct_option":blocked,"pitch_um":a.step}));
    }
    Ok(json!(result))
}

struct Task {
    index: usize,
    terminal: String,
    target: Pt,
    limit: i32,
    inner: bool,
}
struct Plan<'a> {
    board: &'a Board,
    arrays: Map<String, Array>,
    obstacles: Vec<BoxAt>,
    corridor: Vec<BoxAt>,
    weight: Map<Pt, i64>,
    policy: &'a str,
    lib: &'a Value,
    retreat: i32,
}

fn centers(b: &Board) -> Map<String, Pt> {
    b.pins.iter().map(|pin| (pin.id.clone(), pin.at)).collect()
}
impl Plan<'_> {
    fn tasks(&mut self, targets: &[Value], local: &[Value], limits: &Value) -> Res<Vec<Task>> {
        let b = self.board;
        let pins = centers(b);
        let anchors = targets
            .iter()
            .map(|t| {
                Ok((
                    t["part"].as_str().ok_or("E_CLUSTER part")?,
                    t["target"].as_str().ok_or("E_CLUSTER terminal")?,
                ))
            })
            .collect::<Res<Map<_, _>>>()?;
        let mut high = Map::new();
        let mut eligible = vec![];
        for cap in local {
            if cap["kind"] != "c100n" || cap["rail"] != "VDDR" {
                continue;
            }
            let target = cap["source"].as_str().ok_or("E_CLUSTER capacitor")?;
            let name = cap["part"].as_str().ok_or("E_CLUSTER capacitor")?;
            let mpu = cap["supply"] == "VDDS_DDR";
            let limit = (parse::<f64>(
                &limits[if mpu {
                    "hs_mpu_max_mil"
                } else {
                    "hs_memory_max_mil"
                }],
            )? * 25.4)
                .round() as i32;
            require(limit > 0 && limit <= 30000, "invalid cluster radius")?;
            high.insert(name, limit);
            if mpu {
                let at = *pins.get(target).ok_or("E_CLUSTER missing ball")?;
                let part =
                    b.d.parts
                        .iter()
                        .find(|p| p.id == owner(target))
                        .ok_or("E_CLUSTER missing chip")?;
                eligible.push((at.d2(part.at), name));
            }
        }
        eligible.sort();
        let count = parse::<usize>(&limits["hs_mpu_underside_recommended"])?;
        require(count <= eligible.len(), "underside capacitor count")?;
        let inner = eligible
            .into_iter()
            .take(count)
            .map(|x| x.1)
            .collect::<Set<_>>();
        let protected = b.d.coupled.iter().flat_map(|c| &c.nets).collect::<Set<_>>();
        let mut part_tasks = vec![];
        let mut frontier = Set::new();
        for (index, p) in b.d.parts.iter().enumerate() {
            let target = anchors.get(p.id.as_str()).copied();
            let fixed = b.d.rules.fixed.contains(&p.id)
                || p.bind
                    .values()
                    .any(|n| protected.contains(n) || b.d.locked.contains(n));
            if let Some(t) = target
                && (p.bind.len() == 2
                    || self.policy != "escape" && !self.arrays.contains_key(owner(t)))
                && !fixed
                && (p.bottom || self.arrays.contains_key(owner(t)) || self.policy != "escape")
            {
                part_tasks.push(Task {
                    index,
                    terminal: t.into(),
                    target: *pins.get(t).ok_or("E_CLUSTER unknown terminal")?,
                    limit: high.get(p.id.as_str()).copied().unwrap_or(0),
                    inner: inner.contains(p.id.as_str()),
                });
                frontier.insert(p.id.as_str());
            } else {
                let area = envelope(p, self.lib)?.0;
                self.obstacles.push(area);
                if b.d.rules.routing_keepout.contains_key(&p.id) {
                    self.obstacles.push(BoxAt {
                        face: b.n() + 1 - area.face,
                        ..area
                    });
                }
                if self.policy != "escape"
                    && !self.arrays.contains_key(&p.id)
                    && b.pins.iter().filter(|v| owner(&v.id) == p.id).count() >= 16
                {
                    // Keep a fan-out band by the fine-pitch lead row, also
                    // reserving the reverse face for through-via landings.
                    let margin = b.via(p.at, None).land * 4;
                    for face in [1, b.n()] {
                        self.obstacles
                            .push(expanded(BoxAt { face, ..area }, margin));
                    }
                }
            }
        }
        part_tasks.sort_by_key(|t| {
            let related = frontier.contains(owner(&t.terminal));
            let array = self.arrays.contains_key(owner(&t.terminal));
            let nearest = self.arrays.get(owner(&t.terminal)).map_or(0, |x| {
                ((x.area.hi.0 - t.target.0).min(t.target.0 - x.area.lo.0))
                    .min((x.area.hi.1 - t.target.1).min(t.target.1 - x.area.lo.1))
            });
            (
                related,
                !b.d.rules
                    .routing_keepout
                    .contains_key(&b.d.parts[t.index].id),
                b.d.parts[t.index].bind.len() <= 2,
                !t.inner,
                t.limit == 0,
                t.limit,
                !array,
                std::cmp::Reverse(nearest),
            )
        });
        Ok(part_tasks)
    }

    fn install(&self, p: &mut Part, t: &Task) -> Res<BoxAt> {
        let b = self.board;
        let owner = self.arrays.get(owner(&t.terminal));
        let mut placements = vec![];
        let both = b.d.rules.routing_keepout.contains_key(&p.id);
        p.at = Pt(0, 0);
        for bottom in [false, true] {
            if bottom && (both || p.bind.len() > 2) {
                continue;
            }
            if t.inner && owner.is_some_and(|a| bottom == (a.area.face == b.n())) {
                continue;
            }
            p.bottom = bottom;
            for rot in [0, 90, 180, 270] {
                p.rot = rot;
                let (shape, pins) = envelope(p, self.lib)?;
                let pin = pins.first().ok_or("E_CLUSTER missing pad")?.at;
                placements.push((bottom, rot, shape, pin))
            }
        }
        let grid = 4 * b.d.grid;
        let step = if t.inner && self.policy == "fanout" {
            b.d.grid
        } else {
            grid
        };
        let mut best = None;
        let mut best_cost = i64::MAX;
        let line = b.d.line;
        let spread = match self.policy {
            "distributed" => 4 * line,
            "balanced" => 2 * line,
            _ => line,
        };
        let halo = if self.policy == "escape" {
            2 * line
        } else {
            4 * line
        };
        let penalty = if owner.is_some() {
            if self.policy == "escape" {
                8 * grid
            } else {
                2 * grid
            }
        } else {
            grid
        };
        let mut max_ring = b.d.size.0.max(b.d.size.1) / step;
        if t.limit > 0 {
            max_ring = max_ring.min(t.limit / step);
        }
        for k in 0..=max_ring {
            if i64::from(k * step).pow(2) >= best_cost {
                break;
            }
            for x in -k..=k {
                let side = x.abs() == k;
                let n = if side { 2 * k + 1 } else { 2 };
                for j in 0..n {
                    let y = if side {
                        j - k
                    } else if j == 0 {
                        k
                    } else {
                        -k
                    };
                    let at = t.target.plus(Pt(step * x, step * y));
                    let distance = at.d2(t.target);
                    if distance >= best_cost {
                        continue;
                    }
                    if let Some(a) = owner {
                        let under = inside(at, a.area);
                        if t.inner && !under {
                            continue;
                        }
                        if t.limit > 0 {
                            let d2 = i64::from(t.limit).pow(2);
                            if distance > d2 || !a.returns.iter().any(|u| at.d2(*u) <= d2) {
                                continue;
                            }
                        }
                    }
                    for &(bottom, rot, shape, pin) in &placements {
                        let mut cost = distance + at.plus(pin).d2(t.target) / 4;
                        if bottom && !t.inner {
                            cost += i64::from(penalty).pow(2)
                        }
                        if cost >= best_cost {
                            continue;
                        }
                        let occ = shape.at(at);
                        let mut reverse = false;
                        let mut blocked = false;
                        for a in self.arrays.values() {
                            if intersects(occ, expanded(a.area, halo)) {
                                if t.limit > 0
                                    && occ.face != a.area.face
                                    && owner.is_some_and(|main| std::ptr::eq(a, main))
                                {
                                    reverse = true;
                                } else {
                                    blocked = true;
                                    break;
                                }
                            }
                        }
                        if blocked {
                            continue;
                        }
                        if reverse && !t.inner {
                            cost += i64::from(24 * grid).pow(2);
                        }
                        if self.corridor.iter().any(|s| {
                            intersects(occ, expanded(*s, if t.inner { self.retreat } else { 0 }))
                        }) {
                            if self.policy != "escape" && bottom {
                                if t.limit == 0 {
                                    continue;
                                }
                                cost += i64::from(64 * grid).pow(2);
                            } else {
                                cost += i64::from(10 * grid).pow(2);
                            }
                        }
                        if cost >= best_cost
                            || !expanded(occ, spread).legal(b.d.size, &self.obstacles)
                            || both
                                && !expanded(BoxAt { face: b.n(), ..occ }, spread)
                                    .legal(b.d.size, &self.obstacles)
                        {
                            continue;
                        }
                        if reverse {
                            let ring = expanded(occ, b.d.gap + b.via(at, None).land / 2);
                            for (pos, w) in &self.weight {
                                if inside(*pos, ring) {
                                    let scale = if self.policy == "fanout" { 16 } else { 1 };
                                    cost += w * i64::from(grid * scale).pow(2);
                                }
                                if cost >= best_cost {
                                    break;
                                }
                            }
                        }
                        if cost < best_cost {
                            best = Some((at, bottom, rot, occ));
                            best_cost = cost;
                        }
                    }
                }
            }
        }
        let (at, bottom, rot, occ) =
            best.ok_or_else(|| format!("E_CLUSTER no legal neighborhood {}", p.id))?;
        p.at = at;
        p.bottom = bottom;
        p.rot = rot;
        Ok(occ)
    }
}

pub(super) fn apply(
    board: &mut Value,
    lib: &Value,
    targets: &mut [Value],
    local: &[Value],
    limits: &Value,
    policy: &str,
    retreat: i32,
) -> V {
    require(
        matches!(policy, "escape" | "distributed" | "balanced" | "fanout"),
        "unknown cluster strategy",
    )?;
    let base = Board::compile(parse(board)?, lib)?;
    let arrays = arrays(&base)?;
    let before = access(&base, &arrays)?;
    let mut corridor = vec![];
    let mut weight = Map::new();
    let pins = centers(&base);
    for c in &base.d.coupled {
        if policy != "escape" {
            let points = c.pins.iter().flatten().map(|s| pins[s]).collect::<Vec<_>>();
            let lo = Pt(
                points.iter().map(|p| p.0).min().unwrap(),
                points.iter().map(|p| p.1).min().unwrap(),
            );
            let hi = Pt(
                points.iter().map(|p| p.0).max().unwrap(),
                points.iter().map(|p| p.1).max().unwrap(),
            );
            corridor.push(expanded(
                BoxAt {
                    face: base.n(),
                    lo,
                    hi,
                },
                c.stitch,
            ));
            continue;
        }
        for (left, right) in c.pins[0].iter().zip(&c.pins[1]) {
            let a = pins[left];
            let z = pins[right];
            let (x, y) = (a.0.min(z.0), a.0.max(z.0));
            for v in [a.1, z.1] {
                corridor.push(expanded(
                    BoxAt {
                        face: 1,
                        lo: Pt(x, v),
                        hi: Pt(y, v),
                    },
                    c.pitch * 2,
                ));
            }
        }
    }
    let differential = base
        .d
        .coupled
        .iter()
        .flat_map(|c| &c.nets)
        .collect::<Set<_>>();
    let data = base.d.pairs.iter().map(|t| &t.0).collect::<Set<_>>();
    for p in &base.pins {
        if p.array && !p.net.is_empty() {
            let a = arrays.get(owner(&p.id)).ok_or("E_CLUSTER no footprint")?;
            let priority = if differential.contains(&p.net) {
                40
            } else if data.contains(&p.net) {
                10
            } else if base.plane(&p.net).is_none() {
                3
            } else {
                1
            };
            for site in slots(p.at, a.step) {
                *weight.entry(site).or_default() += priority;
            }
        }
    }
    let mut plan = Plan {
        board: &base,
        arrays,
        obstacles: vec![],
        corridor,
        weight,
        policy,
        lib,
        retreat,
    };
    let mut parts = base.d.parts.clone();
    let tasks = plan.tasks(targets, local, limits)?;
    let mut anchors = centers(&base);
    let mut changes = 0;
    for mut t in tasks {
        let p = &mut parts[t.index];
        t.target = anchors[&t.terminal];
        let old = (p.at, p.bottom, p.rot);
        let occ = plan.install(p, &t)?;
        plan.obstacles.push(occ);
        if base.d.rules.routing_keepout.contains_key(&p.id) {
            plan.obstacles.push(BoxAt {
                face: base.n(),
                ..occ
            });
        }
        if old != (p.at, p.bottom, p.rot) {
            changes += 1;
        }
        for pin in p.map(lib, base.n(), true)?.1 {
            anchors.insert(pin.id, pin.at);
        }
    }
    let mut revised = base.d.clone();
    revised.parts = parts;
    let cold = Board::compile(revised, lib)?;
    let after = access(&cold, &plan.arrays)?;
    let by_name = cold
        .d
        .parts
        .iter()
        .map(|p| (&p.id, p.at))
        .collect::<Map<_, _>>();
    for target in targets {
        let part = target["part"].as_str().ok_or("E_CLUSTER review name")?;
        let id = target["target"].as_str().ok_or("E_CLUSTER review pin")?;
        let at = by_name
            .get(&part.to_string())
            .ok_or("E_CLUSTER unresolved part")?;
        target["center_um"] = json!((at.d2(anchors[id]) as f64).sqrt());
    }
    board["parts"] = json!(cold.d.parts);
    Ok(
        json!({"strategy":policy,"bypass_retreat_um":retreat,"moved":changes,"bottom":cold.d.parts.iter().filter(|p|p.bottom).count(),
        "before":before,"after":after,"scope":"Single direct dogbones and distinct slots on empty copper, not a routing certificate",
        "geometry_drc":true,"routed":false,"qualified":false}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lane_exit_tracks_rotation_mirroring_and_filled_rows() {
        let ends = [Pt(300, 100), Pt(1100, 100)];
        let samples = [Pt(1100, -700), Pt(300, 3300), Pt(-300, 3300)];
        for angle in [0, 90, 180, 270] {
            let turn = |p: Pt| p.rotate(angle);
            let result = |positive: bool, index: usize| {
                side_exit(
                    ends.map(turn),
                    turn(ends[index]),
                    turn(Pt(100, 0)),
                    samples.into_iter().map(turn),
                    positive,
                )
                .unwrap()
            };
            assert_eq!(result(true, 0), (turn(Pt(300, 2500)), turn(Pt(1, 0))));
            assert_eq!(result(true, 1), (turn(Pt(1100, 900)), turn(Pt(1, 0))));
            assert_eq!(result(false, 0), (turn(Pt(300, 900)), turn(Pt(-1, 0))));
        }
        let occupied = samples.into_iter().chain([Pt(300, 900)]);
        assert!(side_exit(ends, ends[0], Pt(100, 0), occupied, true).is_err());
        assert!(side_exit(ends, ends[0], Pt(0, 1), samples.into_iter(), true).is_err());
    }

    fn spec() -> Value {
        serde_json::from_str(include_str!("../../../../examples/acceptance/ddr.json")).unwrap()
    }

    #[test]
    fn preserves_fixed_parts_anchors_and_critical_copper() {
        let initial = super::super::super::run(&spec()).unwrap();
        let mut board = initial["request"]["board"].clone();
        let target = initial["bypass"].as_array().unwrap().last().unwrap()["part"].clone();
        let parts = parse::<Vec<Part>>(&board["parts"]).unwrap();
        let frozen = parts.iter().position(|p| p.id == target).unwrap();
        board["rules"]["fixed"] = json!([target]);
        let old = board.clone();
        let lib = library().unwrap();
        let mut targets = parse::<Vec<Value>>(&initial["placement"]["targets"]).unwrap();
        let book = super::super::super::book().unwrap();
        let summary = apply(
            &mut board,
            &lib,
            &mut targets,
            initial["bypass"].as_array().unwrap(),
            &book.interfaces["mpu"]["limits"],
            "balanced",
            0,
        )
        .unwrap();
        for k in [
            "coupled", "pairs", "rules", "size", "budget", "grid", "line", "gap", "planes",
        ] {
            assert_eq!(board[k], old[k]);
        }
        assert_eq!(board["parts"][frozen], old["parts"][frozen]);
        for (a, b) in board["parts"]
            .as_array()
            .unwrap()
            .iter()
            .zip(old["parts"].as_array().unwrap())
        {
            assert_eq!(a["bind"], b["bind"]);
            assert_eq!(a["mpn"], b["mpn"]);
        }
        assert!(summary["moved"].as_u64().unwrap() > 0);
        assert_eq!(summary["qualified"], false);
        assert!(
            summary["after"]["U1"]["distinct_matches"].as_u64()
                > summary["before"]["U1"]["distinct_matches"].as_u64()
        );
    }

    #[test]
    fn policy_is_explicit_compact_and_not_an_acceptance_claim() {
        let mut q = spec();
        q["detail"] = json!(false);
        q["power_tree"] = json!("buffered");
        q["placement_policy"] = json!("fanout");
        let a = super::super::super::run(&q).unwrap();
        assert!(a.to_string().len() < 2048);
        assert_eq!(a["ok"], false);
        assert_eq!(a["hs_center_screen"]["ok"], true);
        assert_eq!(a["qualified"], false);
        assert!(a["layout"]["cluster"]["after"]["U1"]["no_direct_option"].is_null());
        q["coupon"] = json!("bus_geometry");
        assert!(super::super::super::run(&q).is_err());
    }
}
