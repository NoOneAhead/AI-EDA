//! Physical interference, constraints and swept translation. No renderer in this path.
use super::*;
fn blind(v: &Value, n: &Node) -> bool {
    arr(v).iter().any(|x| n.matches(string(x)))
}
fn order(a: &str, b: &str) -> (String, String) {
    if a < b {
        (a.into(), b.into())
    } else {
        (b.into(), a.into())
    }
}
fn status(v: &[Value]) -> &'static str {
    for code in ["fail", "unsupported", "unknown"] {
        if v.iter().any(|x| x["status"] == code) {
            return code;
        }
    }
    "pass"
}
#[allow(clippy::too_many_arguments)] // A single record carries both witnesses, limits and cause.
fn finding(
    id: &str,
    a: &Node,
    b: Option<&Node>,
    p: V,
    gap: f64,
    min: f64,
    state: &str,
    why: &str,
) -> Value {
    let tol = a.tol + b.map_or(0., |x| x.tol);
    json!({"rule":id,"a":a.id,"b":b.map(|n|&n.id),"at_um":p.a(),"actual_um":gap,"required_um":min,"shortfall_um":(min-gap).max(0.),"tolerance_um":tol,"margin_um":gap-min-tol,"status":state,"severity":if state=="fail"{"error"}else{"review"},"cause":why,"source":[a.meta["source"],b.map(|n|&n.meta["source"])],"suggestion":match why{"missing_dimension"=>"bind measured limits and seating height","possible_interference"=>"increase margin or bound tolerance","axis"=>"restore the declared assembly frame","blocked_path"=>"move obstacle, resize opening or change sequence",_=>"increase local clearance or revise permitted pose"}})
}
fn test(a: &Node, b: &Node, gap_um: f64, policy: &str) -> Option<Value> {
    let g = a.gap(b, O);
    let tol = a.tol + b.tol;
    let (state, why) =
        if g.overlap || g.distance < gap_um - EPS || policy == "forbid" && g.distance <= EPS {
            if a.uncertain() || b.uncertain() || a.envelope() || b.envelope() {
                ("unknown", "envelope_overlap")
            } else if g.overlap {
                ("fail", "penetration")
            } else {
                ("fail", "insufficient_clearance")
            }
        } else if policy == "mate" && g.distance > gap_um + EPS {
            ("fail", "mate_separation")
        } else if g.error > EPS && g.distance - g.error <= gap_um + tol + EPS {
            ("unknown", "numerical_interval")
        } else if g.distance + EPS < gap_um + tol {
            ("unknown", "possible_interference")
        } else {
            return None;
        };
    let mut v = finding(
        if policy == "mate" {
            "A3.MATE"
        } else {
            "A3.SPACE"
        },
        a,
        Some(b),
        (g.a + g.b) * 0.5,
        g.distance,
        gap_um,
        state,
        why,
    );
    v["geometry"] = g.data();
    v["depth_lower_um"] = json!(g.depth);
    if g.overlap {
        v["shortfall_um"] = json!(gap_um + g.depth);
        v["margin_um"] = json!(-gap_um - tol - g.depth);
        v["shortfall_is_lower_bound"] = json!(true);
    }
    Some(v)
}
fn pair_default(a: &Node, b: &Node, min: f64) -> Option<Value> {
    if a.passive() || b.passive() || a.owner() == b.owner() {
        return None;
    }
    let board = a.kind() == "pcb" || b.kind() == "pcb";
    let seats = |x: &Node, y: &Node| {
        x.id == "case/base" && matches!(y.kind(), "post" | "shaft") && y.meta["origin"] == "case"
    };
    let fixed =
        board && (a.meta["seat"] == true || b.meta["seat"] == true) || seats(a, b) || seats(b, a);
    let at_seat = board && [a, b].iter().any(|n| n.meta["seat"] == true);
    if at_seat
        && ((a.bounds.hi.2 - b.bounds.lo.2).abs() < EPS
            || (b.bounds.hi.2 - a.bounds.lo.2).abs() < EPS)
    {
        return None;
    }
    let mut result = test(a, b, if fixed { 0. } else { min }, "clearance");
    if at_seat
        && result
            .as_ref()
            .is_some_and(|v| v["cause"] == "possible_interference")
    {
        result = None
    }
    result
}
impl Scene {
    pub(super) fn evaluate_pairs(&mut self, dirty: Option<&Names>) -> Res<()> {
        let start = Instant::now();
        let min = number(&self.design, "clearance", 0.)?;
        ensure(min >= 0., "negative clearance")?;
        let mut explicit = BTreeMap::new();
        for (id, v) in obj(&self.design["relations"]) {
            let a = self.get(text(&v["a"])?)?;
            let b = self.get(text(&v["b"])?)?;
            let k = order(&a.id, &b.id);
            let p = text(&v["policy"])?;
            ensure(
                a.id != b.id
                    && matches!(
                        p,
                        "allow_intersection" | "allow_contact" | "mate" | "clearance" | "forbid"
                    )
                    && explicit.insert(k, (id, v)).is_none(),
                "invalid or duplicate relation",
            )?;
        }
        let mut computed = 0;
        let mut set = std::mem::take(&mut self.pairs);
        if let Some(t) = dirty {
            set.retain(|(a, b), _| !t.contains(a) && !t.contains(b))
        } else {
            set.clear()
        }
        for (i, a) in self.nodes.iter().enumerate() {
            if a.passive() || dirty.is_some_and(|t| !t.contains(&a.id)) {
                continue;
            }
            for j in self.tree.query(a.bounds.grow(min + a.tol)) {
                let b = &self.nodes[j];
                if b.passive()
                    || i == j
                    || (j < i && dirty.is_none_or(|t| t.contains(&b.id)))
                    || a.owner() == b.owner()
                {
                    continue;
                }
                let k = order(&a.id, &b.id);
                if explicit.contains_key(&k) {
                    continue;
                }
                computed += 1;
                ensure(computed <= 500000, "narrow phase pair budget exceeded")?;
                if let Some(v) = if i < j {
                    pair_default(a, b, min)
                } else {
                    pair_default(b, a, min)
                } {
                    set.insert(k, v);
                }
            }
        }
        for (k, (id, v)) in explicit {
            if dirty.is_some_and(|t| !t.contains(&k.0) && !t.contains(&k.1)) {
                continue;
            }
            let policy = string(&v["policy"]);
            if policy == "allow_intersection" {
                continue;
            }
            let g = number(v, "gap", 0.)?;
            ensure(g >= 0., "clearance")?;
            computed += 1;
            if let Some(mut r) = test(self.get(&k.0)?, self.get(&k.1)?, g, policy) {
                r["relation"] = json!(id);
                set.insert(k, r);
            }
        }
        self.pairs = set;
        self.compared = computed;
        self.stats["pair_us"] = json!(start.elapsed().as_micros());
        self.stats["pairs"] = json!(computed);
        self.stats["reused_nodes"] = json!(self.reused);
        Ok(())
    }
    // A convex body translated along a line sweeps the Minkowski sum with that line segment.
    // Bisect prefixes of this swept volume, which are monotone even for a very thin obstacle.
    pub(super) fn motion(&self, v: &Value) -> Res<Value> {
        if v.get("rotate").is_some() || v.get("rotation").is_some() {
            return Ok(json!({"status":"unsupported","reason":"translation only"}));
        }
        let moving = text(&v["object"])?;
        let start = V::parse(&v["from"])?;
        let to = V::parse(&v["to"])?;
        let delta = to - start;
        let distance = delta.norm();
        let margin = number(v, "gap", 0.)?;
        ensure(distance > 0. && margin >= 0., "motion travel or gap")?;
        for k in ["also", "contact", "ignore", "after"] {
            if let Some(row) = v.get(k).filter(|r| !r.is_null()) {
                ensure(
                    row.is_array() && arr(row).iter().all(Value::is_string),
                    "motion lists must contain IDs",
                )?;
            }
        }
        for id in arr(&v["also"]) {
            ensure(
                self.nodes.iter().any(|n| n.matches(string(id))),
                "missing motion group member",
            )?;
        }
        let mut hit = None;
        let mut first = 1.;
        let mut checked = 0;
        let mut count = 0;
        let member = |n: &Node| {
            n.id == moving || blind(&v["also"], n) || v["group"] == true && n.owner() == moving
        };
        for original in self.nodes.iter().filter(|n| member(n)) {
            count += 1;
            let a = original.shifted(start);
            let box3 = a.bounds.join(a.bounds.shift(delta)).grow(margin + a.tol);
            for j in self.tree.query(box3) {
                let b = &self.nodes[j];
                if b.passive() || member(b) || blind(&v["ignore"], b) {
                    continue;
                }
                let touch = blind(&v["contact"], b);
                let goal = if touch { 0. } else { margin + a.tol + b.tol };
                let blocked = |f: f64| {
                    let g = a.gap(b, delta * f);
                    g.overlap || !touch && g.distance - g.error <= goal + EPS
                };
                checked += 1;
                if !blocked(first) {
                    continue;
                }
                let (mut lo, mut hi) = (0., first);
                if blocked(0.) {
                    hi = 0.
                } else {
                    for _ in 0..46 {
                        let mid = (lo + hi) * 0.5;
                        if blocked(mid) {
                            hi = mid
                        } else {
                            lo = mid
                        }
                        if (hi - lo) * distance < 1e-4 {
                            break;
                        }
                    }
                }
                if hit.is_some() && hi >= first {
                    continue;
                }
                first = hi;
                let g = a.shifted(delta * first).gap(b, O);
                let unknown = a.uncertain()
                    || b.uncertain()
                    || a.envelope()
                    || b.envelope()
                    || !touch && goal > margin + EPS
                    || g.error > EPS;
                let mut r = finding(
                    "A3.TRAVEL",
                    &a,
                    Some(b),
                    g.a,
                    g.distance,
                    margin,
                    if unknown { "unknown" } else { "fail" },
                    "blocked_path",
                );
                r["at_fraction"] = json!(hi);
                r["travel_um"] = json!(hi * distance);
                r["remaining_um"] = json!((1. - hi) * distance);
                r["safe_prefix_um"] = json!(lo * distance);
                r["offset"] = json!((start + delta * hi).a());
                r["geometry"] = g.data();
                hit = Some(r)
            }
        }
        ensure(count > 0, "motion object missing")?;
        let mut out = hit.unwrap_or_else(|| json!({"status":"pass","safe_prefix_um":distance}));
        out["checked"] = json!(checked);
        out["object"] = json!(moving);
        if let Some(target) = v.get("target") {
            out["target"] = target.clone();
        }
        out["scope"] = json!("declared shapes and tolerances");
        out["distance_um"] = json!(distance);
        Ok(out)
    }
    fn constraints(&self, issues: &mut Vec<Value>) -> Res<()> {
        for n in &self.nodes {
            if n.uncertain() && !n.passive() {
                issues.push(finding(
                    "A3.DATA",
                    n,
                    None,
                    n.frame.p,
                    0.,
                    0.,
                    "unknown",
                    "missing_dimension",
                ))
            }
        }
        for fit in arr(&self.board["fit"]) {
            let id = text(&fit["hole"])?;
            let a = self.get(&format!("post/{id}"))?;
            let clearance = num(&fit["radial_um"])?;
            let actual = num(&fit["offset_um"])?;
            let allowed = num(&fit["axis_allowance_um"])?;
            ensure(allowed >= 0., "negative axis tolerance")?;
            if actual > clearance.min(allowed) + EPS {
                issues.push(finding(
                    "A3.FIT",
                    a,
                    None,
                    a.frame.p,
                    clearance.min(allowed) - actual,
                    0.,
                    "fail",
                    "post_offset_or_diameter",
                ))
            }
        }
        for (id, v) in obj(&self.design["constraints"]) {
            let a = self.get(text(&v["object"])?)?;
            let b = v.get("datum").map(|d| self.get(text(d)?)).transpose()?;
            let origin = b.map_or(O, |x| x.frame.p);
            let tol = number(v, "allowance", 0.)?;
            ensure(tol >= 0., "allowance")?;
            let mut add = |actual: f64, limit: f64, why: &str| {
                let risk = a.tol + b.map_or(0., |x| x.tol);
                if actual < limit - EPS || actual + EPS < limit + risk && why != "axis" {
                    let mut r = finding(
                        "A3.LIMIT",
                        a,
                        b,
                        a.frame.p,
                        actual,
                        limit,
                        if actual < limit - EPS && !a.uncertain() {
                            "fail"
                        } else {
                            "unknown"
                        },
                        why,
                    );
                    r["constraint"] = json!(id);
                    issues.push(r)
                }
            };
            if let Some(c) = v.get("axis") {
                let d = V::parse(c)?;
                ensure(d.norm() > 0., "direction")?;
                let axis = match string(&v["local_axis"]) {
                    "x" => a.frame.x,
                    "y" => a.frame.y,
                    _ => a.frame.z,
                };
                add(tol, (axis - d.unit()).norm(), "axis")
            }
            if let Some(p) = v.get("at") {
                add(tol, (a.frame.p - origin - V::parse(p)?).norm(), "offset")
            }
            if let Some(p) = v.get("xy") {
                add(
                    tol,
                    V(
                        a.frame.p.0 - origin.0 - num(&p[0])?,
                        a.frame.p.1 - origin.1 - num(&p[1])?,
                        0.,
                    )
                    .norm(),
                    "alignment",
                )
            }
            if let Some(x) = v.get("max_z") {
                add(num(x)? + origin.2, a.bounds.hi.2, "height")
            }
            if let Some(x) = v.get("min_z") {
                add(a.bounds.lo.2, num(x)? + origin.2, "underside")
            }
            if let Some(x) = v.get("max_size") {
                let m = V::parse(x)?;
                for (s, l) in a.bounds.size().a().into_iter().zip(m.a()) {
                    add(l, s, "size")
                }
            }
            ensure(
                ["axis", "at", "xy", "max_z", "min_z", "max_size"]
                    .iter()
                    .any(|k| v.get(*k).is_some()),
                "empty constraint",
            )?;
        }
        Ok(())
    }
    pub(super) fn inspect(&mut self) -> Res<(Vec<Value>, Value)> {
        if self.stats.get("pairs").is_none() {
            self.evaluate_pairs(None)?
        }
        let mut issues = self.pairs.values().cloned().collect::<Vec<_>>();
        self.constraints(&mut issues)?;
        let mut motions = json!({});
        let mut done = Names::new();
        let sequence = arr(&self.design["sequence"]);
        let mut keys = sequence
            .iter()
            .map(|v| text(v).map(str::to_owned))
            .collect::<Res<Vec<_>>>()?;
        let listed: Names = keys.iter().cloned().collect();
        ensure(
            listed.len() == keys.len() && keys.iter().all(|k| self.motions.get(k).is_some()),
            "invalid sequence",
        )?;
        keys.extend(
            obj(&self.motions)
                .map(|(k, _)| k.clone())
                .filter(|k| !listed.contains(k)),
        );
        for id in keys {
            let v = &self.motions[&id];
            let mut action = v.clone();
            if listed.contains(&id) {
                let mut absent = arr(&v["ignore"]).to_vec();
                for other in listed.difference(&done) {
                    if *other != id && self.motions[other]["install"] == true {
                        absent.push(self.motions[other]["object"].clone());
                        absent.extend_from_slice(arr(&self.motions[other]["also"]));
                    }
                }
                action["ignore"] = json!(absent);
            }
            let mut r = self.motion(&action)?;

            for k in arr(&v["after"]) {
                ensure(
                    self.motions.get(text(k)?).is_some(),
                    "unknown sequence dependency",
                )?;
                if !done.contains(text(k)?) {
                    r["status"] = json!("fail");
                    r["cause"] = json!("order");
                    r["rule"] = json!("A3.ORDER");
                    r["requires"] = k.clone()
                }
            }
            if r["status"] != "pass" {
                let mut x = r.clone();
                x["motion"] = json!(id);
                issues.push(x)
            }
            motions[&id] = r;
            done.insert(id);
        }
        Ok((issues, motions))
    }
    pub(super) fn check(&mut self, q: &Value) -> Res<Value> {
        let (issues, motions) = self.inspect()?;
        let mut out = self.summary();
        out["status"] = json!(status(&issues));
        out["stats"] = self.stats.clone();
        out["counts"] = json!({"issues":issues.len(),"fail":issues.iter().filter(|x|x["status"]=="fail").count(),"unknown":issues.iter().filter(|x|x["status"]=="unknown").count(),"motions":obj(&motions).count()});
        out["first"] = issues.first().cloned().unwrap_or_default();
        if q["view"] == "full" {
            out["issues"] = json!(issues);
            out["motions"] = motions
        } else if q["view"] == "issues" {
            return Ok(page(issues.into_iter(), q));
        } else if q["view"] == "motions" {
            return Ok(motions);
        }
        Ok(out)
    }

    fn summary(&self) -> Value {
        let top = self
            .nodes
            .iter()
            .filter(|n| n.kind() == "component" || n.kind() == "pin")
            .max_by(|a, b| a.bounds.hi.2.total_cmp(&b.bounds.hi.2));
        let b = self.tree.bounds();
        json!({"revision":self.revision,"unit":"um","instances":self.nodes.len(),"shared_models":self.shapes.len(),"bounds":b.data(),"size":b.size().a(),"highest":top.map(|t|json!([t.id,t.bounds.hi.2])),"pcb":self.board["summary"],"scope":"geometry only","unknown_models":self.nodes.iter().filter(|x|!x.passive()&&x.uncertain()).count()})
    }
    pub(super) fn query(&self, op: &str, q: &Value) -> Res<Value> {
        let get = |k: &str| self.get(text(&q[k])?);
        match op {
            "summary" => Ok(self.summary()),
            "clearance" => {
                let a = get("id")?;
                let mut best = f64::INFINITY;
                let mut result = json!(null);
                for b in self.nodes.iter().filter(|n| {
                    n.owner() != a.owner()
                        && !n.passive()
                        && !blind(&q["ignore"], n)
                        && q.get("role").is_none_or(|v| v == n.kind())
                }) {
                    if !a.bounds.grow(best + a.tol + b.tol).hits(b.bounds) {
                        continue;
                    }
                    let g = a.gap(b, O);
                    let margin = g.distance - a.tol - b.tol;
                    if margin < best {
                        best = margin;
                        result = json!({"id":b.id,"margin_um":margin,"geometry":g.data(),"conservative":a.envelope()||b.envelope(),"unknown":a.uncertain()||b.uncertain()||g.error>EPS})
                    }
                }
                Ok(json!({"id":a.id,"nearest":result}))
            }
            "source" => Ok(json!({"pcb":self.board,"locks":self.source})),
            "object" => Ok(get("id")?.data(true)),
            "transform_point" => {
                let f = get("id")?.frame;
                let p = V::parse(&q["point"])?;
                Ok(json!({"world":f.point(p).a(),"local":f.local(p).a()}))
            }
            "objects" | "near" | "height" => {
                let b = if op == "height" {
                    let p = V::parse(&q["point"])?;
                    Bounds {
                        lo: p,
                        hi: V(p.0, p.1, 1e8),
                    }
                } else if op == "near" {
                    let r = number(q, "radius", 0.)?;
                    ensure(r >= 0., "radius")?;
                    get("id")?.bounds.grow(r)
                } else if let Some(v) = q.get("region") {
                    Bounds {
                        lo: V::parse(&v[0])?,
                        hi: V::parse(&v[1])?,
                    }
                } else {
                    self.tree.bounds()
                };
                let mut ids = self.tree.query(b);
                ids.sort_unstable();
                let ns = ids.iter().map(|i| &self.nodes[*i]).filter(|n| {
                    q.get("target").is_none_or(|x| n.matches(string(x)))
                        && q.get("role").is_none_or(|x| x == n.kind())
                });
                if op == "height" {
                    let mut nearest = None;
                    let mut best = 1e8;
                    let mut probe = self.nodes[0].clone();
                    probe.shape = Rc::new(Solid {
                        def: Value::Null,
                        cells: vec![Piece::Sphere(0.)],
                        surface: None,
                    });
                    probe.frame = Frame {
                        p: b.lo,
                        ..Frame::default()
                    };
                    probe.bounds = Bounds { lo: b.lo, hi: b.lo };
                    for n in ns.filter(|x| !x.passive() && !blind(&q["ignore"], x)) {
                        let mut hi = (n.bounds.hi.2 - b.lo.2 + 1.).max(0.);
                        if probe.gap(n, Z * hi).distance > EPS {
                            continue;
                        }
                        let mut lo = 0.;
                        for _ in 0..42 {
                            let t = (lo + hi) * 0.5;
                            if probe.gap(n, Z * t).distance <= EPS {
                                hi = t
                            } else {
                                lo = t
                            }
                        }
                        if hi < best {
                            best = hi;
                            nearest = Some(
                                json!({"object":n.id,"available_um":lo,"tolerance":n.tol,"quality":n.meta["quality"]}),
                            )
                        }
                    }
                    return Ok(nearest.unwrap_or(json!({"available_um":null,"status":"open"})));
                }
                if op == "near" {
                    let a = get("id")?;
                    let r = number(q, "radius", 0.)?;
                    return Ok(page(
                        ns.filter(|x| x.id != a.id).filter_map(|n| {
                            let g = a.gap(n, O);
                            (g.distance <= r + EPS)
                                .then(|| json!({"id":n.id,"distance_um":g.distance}))
                        }),
                        q,
                    ));
                }
                Ok(page(
                    ns.map(|x| {
                        if q["view"] == "full" {
                            x.data(true)
                        } else {
                            json!({"id":x.id,"role":x.kind(),"bounds":x.bounds.data()})
                        }
                    }),
                    q,
                ))
            }
            "distance" => {
                let (a, b) = (get("a")?, get("b")?);
                let mut v = a.gap(b, O).data();
                v["tolerance"] = json!(a.tol + b.tol);
                v["status"] = json!(if a.uncertain()
                    || b.uncertain()
                    || v["numeric_gap_um"].as_f64().is_some_and(|x| x > EPS)
                {
                    "unknown"
                } else {
                    "computed"
                });
                Ok(v)
            }
            "contains" => {
                let n = get("id")?;
                let p = V::parse(&q["point"])?;
                let x = Piece::Sphere(0.);
                let inside = n.shape.cells.iter().any(|a| {
                    gap(
                        Convex::new(a, n.frame),
                        Convex::new(
                            &x,
                            Frame {
                                p,
                                ..Frame::default()
                            },
                        ),
                    )
                    .distance
                        <= EPS
                });
                Ok(json!({"inside_or_on":inside,"local":n.frame.local(p).a()}))
            }
            "probe" => {
                let net = text(&q["net"])?;
                let mut rows = vec![];
                for (key, v) in obj(&self.motions).filter(|(_, m)| m["target"]["net"] == net) {
                    let mut r = self.motion(v)?;
                    r["target"] = v["target"].clone();
                    r["id"] = json!(key);
                    rows.push(r);
                }
                ensure(!rows.is_empty(), "no fixture target for net")?;
                Ok(page(rows.into_iter(), q))
            }
            "motion" => self.motion(if let Some(id) = q.get("id") {
                &self.motions[text(id)?]
            } else {
                &q["motion"]
            }),
            "section" => exchange::section(self, q),
            _ => Err("E_3D operation".into()),
        }
    }
    pub(super) fn updated(&self, q: &Value) -> Res<Self> {
        let edits = &q["changes"];
        ensure(
            edits.is_object() && obj(edits).next().is_some(),
            "changes required",
        )?;
        let begin = Instant::now();
        let mut s = Self {
            nodes: self.nodes.clone(),
            ids: self.ids.clone(),
            shapes: self.shapes.clone(),
            tree: self.tree.clone(),
            design: self.design.clone(),
            source: self.source.clone(),
            board: self.board.clone(),
            frames: self.frames.clone(),
            motions: self.motions.clone(),
            pairs: self.pairs.clone(),
            ..Default::default()
        };
        let mut dirty = Names::new();
        let mut todo = vec![];
        for (id, patch) in obj(edits) {
            ensure(
                s.design["objects"].get(id).is_some()
                    && patch.is_object()
                    && obj(patch).all(|(k, _)| {
                        matches!(
                            k.as_str(),
                            "at" | "rotation" | "mirror" | "tolerance" | "shape"
                        )
                    }),
                "only editable object pose, shape or tolerance",
            )?;
            for (k, v) in obj(patch) {
                s.design["objects"][id][k] = v.clone()
            }
            todo.push(id.clone());
        }
        while let Some(k) = todo.pop() {
            if !dirty.insert(k.clone()) {
                continue;
            }
            ensure(
                !arr(&s.design["frozen"])
                    .iter()
                    .any(|x| *x == k || self.get(&k).is_ok_and(|n| n.matches(string(x)))),
                "frozen object",
            )?;
            for (id, v) in obj(&s.design["objects"]) {
                if v["parent"] == k {
                    todo.push(id.clone())
                }
            }
            s.frames.remove(&k);
        }
        let old_count = s.nodes.len();
        for id in &dirty {
            let d = &s.design["objects"][id];
            if d["role"] == "frame" {
                ensure(d.get("shape").is_none(), "frame shape")?;
            }
        }
        let design = std::mem::take(&mut s.design);
        for id in &dirty {
            s.instantiate(&design, id, &mut Names::new())?;
        }
        while s.nodes.len() > old_count {
            let n = s.nodes.pop().unwrap();
            let i = self.ids[&n.id];
            s.tree.refit(i, &n);
            s.ids.insert(n.id.clone(), i);
            s.nodes[i] = n;
        }
        s.design = design;
        s.revision = hash(&json!([s.design, s.source]));
        s.reused = s.nodes.len() - dirty.iter().filter(|id| s.ids.contains_key(*id)).count();
        s.stats = json!({"refit_us":begin.elapsed().as_micros(),"dirty":dirty});
        let subset = self.stats.get("pairs").is_some().then_some(&dirty);
        s.evaluate_pairs(subset)?;
        Ok(s)
    }
}
