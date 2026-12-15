//! Local ECO placement for pin-bank trials. All copper must be routed afresh.
//! Input is a validated source and an in-process fit::propose result.
use super::*;
mod repair;

#[derive(Clone)]
struct Pose {
    at: Pt,
    rot: i32,
    body: Shape,
    pads: Map<String, (Pt, Shape, Shape)>,
}

impl Pose {
    fn read(part: &Part, lib: &Value, layers: usize) -> Res<Self> {
        let (body, pins) = part.map(lib, layers, true)?;
        let mut pads = Map::new();
        for p in pins {
            let l = p.land.ok_or("E_FIT missing land")?;
            require(
                l.rect && l.pth_um.is_none() && l.vip_um.is_empty() && l.extra_copper_um.is_empty(),
                "fit rectangular top lands only",
            )?;
            pads.insert(p.id, (p.at, l.shape(p.at, l.size), l.shape(p.at, l.mask)));
        }
        Ok(Self {
            at: part.at,
            rot: part.rot,
            body,
            pads,
        })
    }
    fn shifted(&self, by: Pt) -> Self {
        Self {
            at: self.at.plus(by),
            rot: self.rot,
            body: self.body.shifted(by),
            pads: self
                .pads
                .iter()
                .map(|(k, (p, c, m))| (k.clone(), (p.plus(by), c.shifted(by), m.shifted(by))))
                .collect(),
        }
    }
}

type Scene = Map<String, Pose>;
type Score = (i64, u8, bool);
struct Limits {
    size: Pt,
    grid: i32,
    edge: i32,
    gap: i32,
    bridge: i32,
    near: Vec<Near>,
    distance: Vec<(String, String, i32, i32)>,
    windows: Map<String, (Pt, Pt)>,
}

impl Limits {
    fn separate(&self, a: &Pose, b: &Pose) -> bool {
        !a.body.touches(b.body)
            && a.pads.values().all(|(_, c, m)| {
                b.pads
                    .values()
                    .all(|(_, x, y)| !c.too_close(*x, self.gap) && !m.too_close(*y, self.bridge))
            })
    }
    fn near(&self, q: &Pose, fixed: &Scene, reserve: i32) -> bool {
        self.near.iter().all(|(a, b, d)| {
            let (p, other) = if let Some(x) = q.pads.get(a) {
                (x.0, b)
            } else if let Some(x) = q.pads.get(b) {
                (x.0, a)
            } else {
                return true;
            };
            let Some(t) = fixed.get(id_of(other)) else {
                return true;
            };
            *d >= reserve
                && t.pads
                    .get(other)
                    .is_some_and(|z| p.d2(z.0) <= i64::from(d - reserve).pow(2))
        })
    }
    fn free(&self, q: &Pose, fixed: &Scene, reserve: i32) -> bool {
        q.body.inside(self.size, 300)
            && q.pads
                .values()
                .all(|(_, c, _)| c.inside(self.size, self.edge))
            && self.near(q, fixed, reserve)
            && fixed.values().all(|x| self.separate(q, x))
    }
    fn offsets(&self, cap: &str) -> Res<Vec<(i64, Pt)>> {
        let pin = format!("{cap}.1");
        let r = self
            .near
            .iter()
            .filter(|(a, b, _)| a == &pin || b == &pin)
            .map(|x| x.2)
            .min()
            .ok_or("E_FIT missing output radius")?;
        require((1..=4000).contains(&r), "fit output radius")?;
        let n = r / self.grid;
        let mut result = vec![];
        for i in -n..=n {
            for j in -n..=n {
                let p = Pt(i * self.grid, j * self.grid);
                let cost = p.d2(Pt(0, 0));
                if cost <= i64::from(r).pow(2) {
                    result.push((cost, p))
                }
            }
        }
        result.sort_unstable();
        Ok(result)
    }
}

struct Work {
    ceiling: usize,
    poses: usize,
    pairs: usize,
}
impl Work {
    fn charge(&mut self, pair: bool) -> Res<()> {
        if self.poses + self.pairs >= self.ceiling {
            return Err(format!(
                "E_FIT local placement budget {} (poses={}, pairs={})",
                self.ceiling, self.poses, self.pairs
            ));
        }
        if pair {
            self.pairs += 1
        } else {
            self.poses += 1
        }
        Ok(())
    }
}

fn angles(p: &Part, lib: &Value, layers: usize) -> Res<Vec<Pose>> {
    let mut s = p.clone();
    [0, 90, 180, 270]
        .into_iter()
        .map(|rot| {
            s.rot = rot;
            Pose::read(&s, lib, layers)
        })
        .collect()
}

struct Walk<'a> {
    limits: &'a Limits,
    parts: &'a Map<String, Part>,
    lib: &'a Value,
    layers: usize,
    reserve: i32,
}
impl Walk<'_> {
    fn stage(&self, scene: &mut Scene, ids: [&str; 3], work: &mut Work, rail: &str) -> V {
        let [reg, cap, pre] = ids;
        let offsets = self.limits.offsets(cap)?;
        for id in ids {
            scene
                .remove(id)
                .ok_or("E_FIT repeated or absent local owner")?;
        }
        let orientations = |id: &str| -> Res<Vec<Pose>> {
            let p = &self.parts[id];
            let mut options = angles(p, self.lib, self.layers)?;
            options.sort_by_key(|x| x.rot != p.rot);
            Ok(options)
        };
        let caps = orientations(cap)?;
        let resistors = orientations(pre)?;
        // Only pins in a rule between these moving footprints can still
        // distinguish equivalent anchor geometry after fixed checks.
        let coupled = self.limits.near.iter().any(|(a, b, _)| {
            let ends = (id_of(a), id_of(b));
            ends == (cap, pre) || ends == (pre, cap)
        });
        let mut best = None;
        let mut cost: Option<Score> = None;
        let mut rotations = 0;
        let start = work.pairs;
        for r in angles(&self.parts[reg], self.lib, self.layers)? {
            work.charge(false)?;
            if !self.limits.free(&r, scene, self.reserve) {
                continue;
            }
            rotations += 1;
            scene.insert(reg.to_owned(), r.clone());
            // The fixed set does not change between the two tiers.
            let mut cache = Vec::new();
            // Release the preload only after trying the existing pose.
            for release in [false, true] {
                let mut anchors = vec![];
                for &(delta, by) in &offsets {
                    if !release && delta != 0 || cost.is_some_and(|v| delta > v.0) {
                        break;
                    }
                    let mut seen = Set::new();
                    for p in &resistors {
                        if !release && p.rot != self.parts[pre].rot {
                            continue;
                        }
                        work.charge(false)?;
                        let q = p.shifted(by);
                        if self.limits.free(&q, scene, self.reserve)
                            && (coupled
                                || seen
                                    .insert((p.body, p.pads.values().copied().collect::<Set<_>>())))
                        {
                            anchors.push((delta, q))
                        }
                    }
                }
                if anchors.is_empty() {
                    continue;
                }
                let mut index = 0;
                for &(delta, by) in &offsets {
                    if cost.is_some_and(|v| delta > v.0) {
                        break;
                    }
                    for base in &caps {
                        if index == cache.len() {
                            work.charge(false)?;
                            let c = base.shifted(by);
                            cache.push(self.limits.free(&c, scene, self.reserve).then_some(c));
                        }
                        let entry = &cache[index];
                        index += 1;
                        let Some(c) = entry else { continue };
                        for (bias_cost, bias) in &anchors {
                            let travel = delta + bias_cost;
                            if cost.is_some_and(|v| travel > v.0) {
                                break;
                            }
                            work.charge(true)?;
                            if !self.limits.separate(c, bias) {
                                continue;
                            }
                            if coupled {
                                scene.insert(pre.to_owned(), bias.clone());
                                let ok = self.limits.near(c, scene, self.reserve);
                                scene.remove(pre);
                                if !ok {
                                    continue;
                                }
                            }
                            let score = (
                                travel,
                                u8::from(c.rot != self.parts[cap].rot)
                                    + u8::from(bias.rot != self.parts[pre].rot),
                                r.rot != self.parts[reg].rot,
                            );
                            if cost.is_none_or(|v| score < v) {
                                cost = Some(score);
                                best = Some([r.clone(), c.clone(), bias.clone()])
                            }
                        }
                    }
                }
                if best.is_some() {
                    break;
                }
            }
            scene.remove(reg);
        }
        let stage = best.ok_or_else(|| {
            format!(
                "E_FIT NO_LOCAL_FIT {rail} reserve={} pairs={}",
                self.reserve,
                work.pairs - start
            )
        })?;
        let mut changes = vec![];
        for (id, p) in ids.into_iter().zip(stage) {
            changes.push(json!({"id":id,"delta_um":p.at.minus(self.parts[id].at),"rot":p.rot}));
            scene.insert(id.to_owned(), p);
        }
        Ok(
            json!({"rail":rail,"rotations":rotations,"pair_trials":work.pairs-start,"changes":changes}),
        )
    }

    fn attempt(&self, src: &Value, t: &Value, work: &mut Work) -> V {
        let mut scene = Scene::new();
        for (id, p) in self.parts {
            scene.insert(id.clone(), Pose::read(p, self.lib, self.layers)?);
        }
        let mut moved = Set::new();
        let mut stages = vec![];
        let audit = &src["supply_audit"];
        let banks = t["power_banks"].as_object().ok_or("E_FIT banks")?;
        require(!banks.is_empty(), "fit no banks")?;
        let mut rails = banks.keys().collect::<Vec<_>>();
        rails.sort_unstable();
        for rail in rails {
            let bank = &banks[rail];
            let id = text(bank, "id")?;
            let pre = if audit["split"]["reg"] == id {
                text(&audit["split"], "preload")?
            } else {
                require(audit["regulator_id"] == id, "fit bank regulator")?;
                text(&audit["preload"], "id")?
            };
            let ids = [id, text(bank, "cout")?, pre];
            for x in ids {
                require(
                    moved.insert(x) && !self.limits.windows.contains_key(x),
                    "fit shared owner or window",
                )?;
            }
            stages.push(self.stage(&mut scene, ids, work, rail)?)
        }
        repair::screen(self, src, t, &mut scene, &mut stages, work)?;
        let q = self.limits;
        let lookup = |k: &str| scene.get(k).ok_or("E_FIT missing part");
        for (k, (lo, hi)) in &q.windows {
            let Pt(x, y) = lookup(k)?.at;
            require(
                (lo.0..=hi.0).contains(&x) && (lo.1..=hi.1).contains(&y),
                "fit window",
            )?;
        }
        for (a, b, lo, hi) in &q.distance {
            let d = lookup(a)?.at.d2(lookup(b)?.at);
            require(
                *lo >= 0
                    && *hi >= *lo
                    && (i64::from(*lo).pow(2)..=i64::from(*hi).pow(2)).contains(&d),
                "fit distance",
            )?;
        }
        let pad = |k: &str| {
            lookup(id_of(k))?
                .pads
                .get(k)
                .map(|v| v.0)
                .ok_or("E_FIT missing near pad")
        };
        let mut closest = None;
        let mut local = None;
        for (a, b, d) in &q.near {
            let m = f64::from(*d) - (pad(a)?.d2(pad(b)?) as f64).sqrt();
            require(m >= 0., "fit near")?;
            if closest.is_none_or(|(v, _, _)| m < v) {
                closest = Some((m, a, b));
            }
            if moved.contains(id_of(a)) || moved.contains(id_of(b)) {
                let row = (m, a, b);
                if local.is_none_or(|old| row < old) {
                    local = Some(row)
                }
            }
        }
        let (margin, a, b) = closest.ok_or("E_FIT missing near")?;
        let mut copper = f64::INFINITY;
        let mut mask = f64::INFINITY;
        let mut pairs = 0;
        for (i, (k, x)) in scene.iter().enumerate() {
            for (l, y) in scene.iter().skip(i + 1) {
                if !moved.contains(k.as_str()) && !moved.contains(l.as_str()) {
                    continue;
                }
                require(q.separate(x, y), "fit final clearance")?;
                for (_, c, m) in x.pads.values() {
                    for (_, a, b) in y.pads.values() {
                        copper = copper.min(c.clearance(*a));
                        mask = mask.min(m.clearance(*b));
                        pairs += 1;
                    }
                }
            }
        }
        let mut board = src["board"].clone();
        let mut placed = t["parts"].clone();
        for row in placed.as_array_mut().ok_or("E_FIT parts")? {
            let pose = lookup(text(row, "id")?)?;
            row["at"] = json!(pose.at);
            row["rot"] = json!(pose.rot);
        }
        board["parts"] = placed;
        board["rules"] = t["rules"].clone();
        Ok(
            json!({"status":"LOCAL_GEOMETRY_ONLY","board":board,"uses_old_routes":false,"accepted":false,
            "changes":stages,"all_near_um_min_margin":margin,"closest_overall_terminals":[a,b],
            "affected_near_minimum":local,"local_search_reserve_um":self.reserve,
            "min_copper_um":copper,"min_mask_web_um":mask,"pairs":pairs}),
        )
    }
}

pub(super) fn search(src: &Value, trial: &Value) -> V {
    let b = &src["board"];
    let rules = &trial["rules"];
    let empty = |v: &Value| {
        v.is_null()
            || v.as_array().is_some_and(Vec::is_empty)
            || v.as_object().is_some_and(|m| m.is_empty())
    };
    require(
        ["locked", "npth", "mounts", "overhang", "coupled"]
            .iter()
            .all(|&k| empty(&b[k]))
            && [
                "fixed",
                "rotation",
                "no_body",
                "exclusion",
                "clearance",
                "attract",
            ]
            .iter()
            .all(|&k| empty(&rules[k])),
        "fit unsupported search constraints",
    )?;
    require(
        ["routes", "runs", "vias", "tracks"]
            .iter()
            .all(|&k| b.get(k).is_none()),
        "fit routed deck",
    )?;
    let lib = crate::hdi::library()?;
    let process = &lib["entries"][text(b, "process")?];
    let limits = Limits {
        size: parse(&b["size"])?,
        grid: parse(&b["grid"])?,
        gap: parse(&b["gap"])?,
        edge: parse(&rules["edge_um"])?,
        bridge: parse(&process["mask_bridge"])?,
        near: parse(&rules["near"])?,
        distance: parse(&rules["distance"])?,
        windows: parse(&rules["window"])?,
    };
    require(
        (100..=250).contains(&limits.grid)
            && limits.gap >= parse::<i32>(&process["min_gap"])?
            && limits.edge >= 0
            && limits.bridge > 0,
        "fit process or grid",
    )?;
    let layers = b["copper"].as_array().ok_or("E_FIT copper")?.len();
    let old: Vec<Part> = parse(&b["parts"])?;
    let mut parts = Map::new();
    for p in old {
        require(
            parts.insert(p.id.clone(), p).is_none(),
            "fit repeated old part",
        )?
    }
    let mut seen = Set::new();
    for row in trial["parts"].as_array().ok_or("E_FIT parts")? {
        let id = text(row, "id")?;
        require(
            seen.insert(id) && row.get("at").is_none() && row.get("rot").is_none(),
            "fit repeated or placed part",
        )?;
        let p = parts.get_mut(id).ok_or("E_FIT new owner")?;
        let mut value = row.clone();
        value["at"] = json!(p.at);
        value["rot"] = json!(p.rot);
        *p = parse(&value)?;
        require(
            !p.bottom
                && p.package
                    .as_ref()
                    .is_some_and(|pkg| pkg.body_offset.is_none() && pkg.overhang_um.is_none()),
            "fit unsupported face or offset",
        )?;
    }
    require(parts.len() == seen.len(), "fit omitted owner")?;
    let mut work = Work {
        ceiling: parse(&b["budget"])?,
        poses: 0,
        pairs: 0,
    };
    let mut walk = Walk {
        limits: &limits,
        parts: &parts,
        lib: &lib,
        layers,
        reserve: limits.grid,
    };
    let (mut report, retry) = match walk.attempt(src, trial, &mut work) {
        Ok(v) => (v, None),
        Err(e) if e.starts_with("E_FIT NO_LOCAL_FIT") => {
            walk.reserve = 0;
            (walk.attempt(src, trial, &mut work)?, Some(e))
        }
        Err(e) => return Err(e),
    };
    report["search_cost"] = json!({"poses":work.poses,"pairs":work.pairs,"ceiling":work.ceiling,"reserve_rejection":retry});
    Ok(report)
}
