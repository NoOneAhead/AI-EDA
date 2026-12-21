//! Synchronous orthogonal ribbon search. Coordinates are line centres, in um.
use super::*;
pub(crate) mod link;
#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Pair {
    pub nets: [String; 2],
    pub pins: [[String; 2]; 2],
    pub pitch: i32,
    pub skew: i32,
    pub free: i32,
    pub reference: usize,
    pub stitch: i32,
    #[serde(default)]
    pub group: Option<(String, i32)>,
    #[serde(default)]
    pub min_length: i32,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub transitions: Option<usize>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub max_stub_um: Option<i32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub stub_skew_um: Option<i32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub via_pitch_um: Option<i32>,
    /// Opt-in search clearance on alternating launch escapes. The ordinary
    /// DRC and the caller's complete spacing checks still apply.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub fold_reserve_um: Option<i32>,
    /// Keep a straight segment through each shunt until its far land edge.
    /// The ordinary reserved escape turns on the pad centre.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub fold_exit_at_edge: Option<bool>,
}
impl Pair {
    fn ends<'a>(&self, b: &'a Board) -> Res<[[&'a Pin; 2]; 2]> {
        let pin = |i: usize, j: usize| {
            b.pins
                .iter()
                .find(|p| p.id == self.pins[i][j] && p.net == self.nets[j])
                .ok_or_else(|| "E_PAIR polarity".to_string())
        };
        Ok([[pin(0, 0)?, pin(0, 1)?], [pin(1, 0)?, pin(1, 1)?]])
    }
}
// Generated boards retain their own pin assignment and pair geometry.
// Only a tighter common-return radius can be supplied by the brief.
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct ReturnLimit {
    nets: [String; 2],
    stitch: i32,
}

pub(super) fn check_limits(limits: &[ReturnLimit]) -> Res<()> {
    let mut seen = Set::new();
    require(
        !limits.is_empty()
            && limits.iter().all(|r| {
                (1..=10000).contains(&r.stitch) && r.nets.iter().all(|k| ident(k) && seen.insert(k))
            }),
        "unique differential nets and positive stitch radius required",
    )
}

pub(super) fn tighten(rows: &Value, limits: &[ReturnLimit]) -> V {
    check_limits(limits)?;
    let mut adjusted = rows.clone();
    let pairs = adjusted
        .as_array_mut()
        .ok_or("E_PAIR missing coupled rules")?;
    for limit in limits {
        let [a, b] = &limit.nets;
        let row = pairs
            .iter_mut()
            .find(|r| {
                let n = &r["nets"];
                (n[0] == *a && n[1] == *b) || (n[0] == *b && n[1] == *a)
            })
            .ok_or("E_PAIR unknown differential pair")?;
        require(
            limit.stitch <= parse::<i32>(&row["stitch"])?,
            "pair return relaxation",
        )?;
        row["stitch"] = json!(limit.stitch);
    }
    Ok(adjusted)
}

#[test]
fn return_limits_preserve_polarity_and_reject_partial_application() {
    let source = json!([
        {"nets":["P","N"],"stitch":1500,"pitch":260},
        {"nets":["T","B"],"stitch":1200,"pitch":280}
    ]);
    let apply = |v: Value| -> V { tighten(&source, &parse::<Vec<ReturnLimit>>(&v)?) };
    let one = json!({"nets":["N","P"],"stitch":1300});
    let mut target = source.clone();
    target[0]["stitch"] = json!(1300);
    assert_eq!(apply(json!([one])).unwrap(), target);
    target[1]["stitch"] = json!(1100);
    assert_eq!(
        apply(json!([one,{"nets":["T","B"],"stitch":1100}])).unwrap(),
        target
    );
    for bad in [
        json!([]),
        json!([one, one]),
        json!([one,{"nets":["P","N"],"stitch":1200}]),
        json!([one,{"nets":["T","Z"],"stitch":1100}]),
        json!([one,{"nets":["T","B"],"stitch":1201}]),
        json!([{"nets":["P","N"],"stitch":0}]),
        json!([{"nets":["P","P"],"stitch":1000}]),
        json!([{"nets":["P","N"],"stitch":1100,"pitch":200}]),
    ] {
        assert!(apply(bad).is_err());
        assert_eq!(source[0]["stitch"], 1500);
    }
}

impl Pair {
    pub(super) fn inline_shunts(&self) -> bool {
        self.transitions == Some(0) && self.max_stub_um == Some(0) && self.stub_skew_um == Some(0)
    }
}

pub fn validate(b: &Board) -> Res<()> {
    let mut used = Set::new();
    for c in &b.d.coupled {
        require(
            c.nets.iter().all(|k| {
                used.insert(k)
                    && b.nets.get(k).is_some_and(|v| match c.max_stub_um {
                        Some(max) => (0..=50000).contains(&max) && (2..=10).contains(&v.len()),
                        None => v.len() == 2,
                    })
                    && !b.d.probes.contains(k)
                    && b.plane(k).is_none()
            }) && c.stub_skew_um.is_none_or(|max| {
                (0..=50000).contains(&max)
                    && c.max_stub_um.is_some()
                    && c.nets.iter().all(|k| b.nets[k].len() == 3)
            }) && c.pins[0][0] != c.pins[1][0]
                && c.pins[0][1] != c.pins[1][1]
                && between(c.pitch)
                && (c.fold_exit_at_edge.is_none() || c.fold_reserve_um.is_some())
                && c.fold_reserve_um.is_none_or(|v| {
                    (0..=40).contains(&v)
                        && c.transitions == Some(2)
                        && c.max_stub_um.is_some()
                        && c.via_pitch_um.is_some_and(|p| p > c.pitch)
                })
                && c.pitch >= b.width(&c.nets[0]) + b.d.gap
                && c.pitch <= 5000
                && c.via_pitch_um
                    .is_none_or(|v| v >= c.pitch && v <= 5000 && (v - c.pitch) % 2 == 0)
                && b.d.planes.get(&c.reference) == Some(&b.d.ground)
                && c.free >= 0
                && c.skew >= 0
                && (1..=10000).contains(&c.stitch)
                && c.min_length >= 0
                && c.group.as_ref().is_none_or(|(id, g)| ident(id) && *g >= 0),
            "pair constraints",
        )?;
        let ends = c.ends(b)?;
        require(ends.iter().all(|[x, y]| x.l == y.l), "pair endpoint face")?;
        if let Some(k) = c.transitions {
            require(
                k <= 6 && k % 2 == usize::from(ends[0][0].l != ends[1][0].l),
                "transition parity",
            )?
        }
    }
    Ok(())
}
fn times(p: Pt, r: i32) -> Pt {
    Pt(p.0 * r, p.1 * r)
}
fn proj(p: Pt, d: Pt) -> i32 {
    p.0 * d.0 + p.1 * d.1
}
fn eval_length(b: &Board, r: &Run) -> i64 {
    r.length() + r.vias.iter().map(|v| i64::from(b.depth(v))).sum::<i64>()
}
fn coupled(x: &Run, y: &Run, pitch: i32) -> i64 {
    let mut sum = 0;
    for &(a, z, l) in &x.lines {
        let u = if a.0 == z.0 {
            Pt(0, 1)
        } else if a.1 == z.1 {
            Pt(1, 0)
        } else {
            continue;
        };
        let n = u.rotate(90);
        let (lo, hi) = (proj(a, u).min(proj(z, u)), proj(a, u).max(proj(z, u)));
        let mut spans = vec![];
        for &(p, q, m) in &y.lines {
            if m == l && proj(p.minus(q), n) == 0 && proj(p.minus(a), n).abs() == pitch {
                spans.push((
                    proj(p, u).min(proj(q, u)).max(lo),
                    proj(p, u).max(proj(q, u)).min(hi),
                ))
            }
        }
        spans.sort();
        let mut prev = lo;
        for (left, right) in spans {
            sum += i64::from((right - left.max(prev)).max(0));
            prev = prev.max(right)
        }
    }
    sum
}
fn check(b: &Board, c: &Pair, r: [&Run; 2], all: &[Run]) -> V {
    let [p, n] = r;
    let [x, y] = r.map(|v| eval_length(b, v));
    let len = coupled(p, n, c.pitch).min(coupled(n, p, c.pitch));
    let detached = p.length().max(n.length()) - len;
    let ends = c.ends(b)?;
    require(
        x.abs_diff(y) <= c.skew as u64 && x.min(y) >= i64::from(c.min_length),
        "pair length",
    )?;
    require(
        len > 0 && detached <= i64::from(c.free),
        "pair spacing or decoupled",
    )?;
    let change = c
        .transitions
        .unwrap_or_else(|| usize::from(ends[0][0].l != ends[1][0].l));
    require(
        p.vias.len() == change && n.vias.len() == change,
        "pair transition count",
    )?;
    for (a, z) in p.vias.iter().zip(&n.vias) {
        require(
            a.first == z.first
                && a.last == z.last
                && a.tool == z.tool
                && a.land == z.land
                && a.at.d2(z.at) == i64::from(c.via_pitch_um.unwrap_or(c.pitch)).pow(2),
            "pair via symmetry",
        )?;
        require(
            all.iter()
                .filter(|r| r.net == b.d.ground)
                .flat_map(|r| &r.vias)
                .any(|v| {
                    v.first <= a.first
                        && v.last >= a.last
                        && v.at.d2(a.at).max(v.at.d2(z.at)) <= i64::from(c.stitch).pow(2)
                }),
            "pair return",
        )?
    }
    for v in r {
        for &(a, z, l) in &v.lines {
            require(
                if change >= 2 {
                    l == 1 || l == b.n()
                } else {
                    [ends[0][0].l, ends[1][0].l].contains(&l)
                },
                "pair layer",
            )?;
            let line = Shape::stroke(a, z, b.width(&v.net));
            require(
                !b.npth_voids().any(|cut| line.touches(cut))
                    && b.barrels(all)
                        .filter(|(k, _)| *k != v.net && *k != b.d.ground)
                        .map(|(_, v)| v)
                        .all(|u| {
                            !u.layers()
                                .contains(&b.reference(&b.d.ground, l).unwrap_or(c.reference))
                                || !line.touches(Shape::circle(u.at, u.anti))
                        }),
                "pair reference",
            )?
        }
    }
    Ok(
        json!({"nets":c.nets,"length_um":[x,y],"skew_um":x.abs_diff(y),"coupled_um":len,"uncoupled_max_um":detached,"pitch_um":c.pitch,"line_um":b.width(&c.nets[0]),"paired_transitions":change,"reference":c.reference,"protocol":false}),
    )
}
pub fn review(b: &Board, runs: &[Run]) -> Res<Vec<Value>> {
    let mut groups: Map<String, (i64, i64, i32)> = Map::new();
    let mut out = vec![];
    for c in &b.d.coupled {
        let [p, n] = c.nets.each_ref().map(|k| runs.iter().find(|r| r.net == *k));
        if let (Some(x), Some(y)) = (p, n) {
            let row = if c.max_stub_um.is_some() || c.via_pitch_um.is_some() {
                link::check_stubs(b, c, [x, y], runs)?
            } else {
                check(b, c, [x, y], runs)?
            };
            if let Some((name, limit)) = &c.group {
                let [left, right]: [i64; 2] = parse(&row["length_um"])?;
                let l = (left + right) / 2;
                let entry = groups.entry(name.clone()).or_insert((l, l, *limit));
                entry.0 = entry.0.min(l);
                entry.1 = entry.1.max(l);
                entry.2 = entry.2.min(*limit);
                require(entry.1 - entry.0 <= i64::from(entry.2), "pair group length")?
            }
            out.push(row)
        } else {
            require(p.is_none() && n.is_none(), "unpaired")?
        }
    }
    Ok(out)
}
struct Ribbon {
    start: Pt,
    u: Pt,
    n: Pt,
    span: i32,
    shift: i32,
    quarter: bool,
    flank: [i32; 2],
    face: [usize; 2],
}
impl Ribbon {
    fn from(c: &Pair, b: &Board) -> Res<Self> {
        let e = c.ends(b)?;
        let delta = e[0][0].at.minus(e[0][1].at);
        require(delta.0 == 0 || delta.1 == 0, "pair pad axes")?;
        let n = Pt(delta.0.signum(), delta.1.signum());
        let mid = e.map(|[x, y]| {
            let q = x.at.plus(y.at);
            Pt(q.0 / 2, q.1 / 2)
        });
        let v = mid[1].minus(mid[0]);
        let u = if proj(v, n.rotate(90)) >= 0 {
            n.rotate(90)
        } else {
            n.rotate(270)
        };
        let end = e[1][0].at.minus(e[1][1].at);
        let quarter = proj(end, n) == 0;
        let shift = proj(v, n);
        let normal = if quarter {
            times(u, -shift.signum())
        } else {
            n
        };
        let flank = [proj(delta, n) / 2, proj(end, normal) / 2];
        require(
            flank.iter().all(|&h| h >= c.pitch / 2)
                && end == times(normal, flank[1] * 2)
                && delta == times(n, flank[0] * 2),
            "pair pin ordering or pitch",
        )?;
        Ok(Self {
            start: mid[0],
            u,
            n,
            span: proj(v, u),
            shift,
            quarter,
            flank,
            face: e.map(|p| p[0].l),
        })
    }
    fn point(&self, x: i32, y: i32) -> Pt {
        self.start.plus(times(self.u, x)).plus(times(self.n, y))
    }
    fn path(&self, b: &Board, c: &Pair, hump: i32, via: i32, bend: i32) -> Option<[Run; 2]> {
        let mut runs = [Run::default(), Run::default()];
        let mut mid = vec![];
        let s = self.span;
        let h = c.pitch / 2;
        if self.quarter {
            if hump != 0 {
                return None;
            }
        } else if hump != 0 {
            mid.extend([(s * 4 / 10, hump), (s * 6 / 10, self.shift - hump)])
        } else if self.shift != 0 {
            mid.push((bend, self.shift))
        }
        for (j, r) in runs.iter_mut().enumerate() {
            let sign = if j == 0 { 1 } else { -1 };
            r.net = c.nets[j].clone();
            let a = self.flank[0];
            let z = self.flank[1];
            let mut line = vec![(0, a * sign), (1200, a * sign), (1200 + a - h, h * sign)];
            let changes = c
                .transitions
                .unwrap_or_else(|| usize::from(self.face[0] != self.face[1]));
            let spacing = (c.pitch + 600).max(1400);
            for n in 0..changes as i32 {
                let x = via + n * spacing;
                if x <= 1200 + a - h + 400 {
                    return None;
                }
                line.push((x, h * sign));
                r.vias.push(b.via(self.point(x, h * sign), None))
            }
            let exit_at = line.len() - 1;
            if self.quarter {
                let dir = self.shift.signum();
                let x = s - dir * sign * h;
                if x <= line.last()?.0 + 400 || self.shift.abs() < 2000 + z + h {
                    return None;
                }
                line.push((x, sign * h));
                // Inner rail loses two pitches through a right-angle elbow.
                if sign == dir && c.skew < 2 * c.pitch {
                    let k = (self.shift.abs() - c.pitch) / 2;
                    if k < 1500 + z - h || k <= h + 400 {
                        return None;
                    }
                    line.extend([
                        (x, dir * k),
                        (x - c.pitch, dir * k),
                        (x - c.pitch, dir * (k + c.pitch)),
                        (x, dir * (k + c.pitch)),
                    ]);
                }
                line.extend([
                    (x, self.shift - dir * (1200 + z - h)),
                    (s - dir * sign * z, self.shift - 1200 * dir),
                    (s - dir * sign * z, self.shift),
                ]);
            } else {
                let mut lane = 0;
                for &(x, dy) in &mid {
                    if dy == 0 {
                        continue;
                    }
                    if dy.abs() < 2 * h + b.d.line + b.d.gap {
                        return None;
                    }
                    let edge = x - dy.signum() * sign * h;
                    if edge <= line.last()?.0 + 400 {
                        return None;
                    }
                    line.push((edge, lane + h * sign));
                    lane += dy;
                    line.push((edge, lane + h * sign))
                }
                if s - 1200 - z + h <= line.last()?.0 + 400 {
                    return None;
                }
                line.extend([
                    (s - 1200 - z + h, lane + h * sign),
                    (s - 1200, lane + z * sign),
                    (s, lane + z * sign),
                ]);
            }
            for (i, t) in line.windows(2).enumerate() {
                if t[0] != t[1] {
                    r.lines.push((
                        self.point(t[0].0, t[0].1),
                        self.point(t[1].0, t[1].1),
                        if i.min(exit_at).saturating_sub(2) % 2 == 0 {
                            self.face[0]
                        } else {
                            b.n() + 1 - self.face[0]
                        },
                    ))
                }
            }
        }
        Some(runs)
    }
}

pub fn route(b: &Board, c: &Pair, base: &[Run], budget: usize) -> Res<(Vec<Run>, usize)> {
    let path = Ribbon::from(c, b)?;
    let mut tries = 0;
    let mut shapes = vec![];
    let delta = i64::from(c.min_length) - i64::from(path.span);
    let step = b.d.grid.max(100);
    let mut heights = vec![0];
    for i in 0..=16 {
        let height = (delta.max(0) / 2).min(50000) as i32 + c.pitch + b.d.line + b.d.gap + i * step;
        heights.extend([height, -height])
    }
    for h in heights {
        for bend in [5, 4, 6, 7, 3] {
            if (h != 0 || path.shift == 0) && bend != 5 {
                continue;
            }
            for v in [3, 2, 4, 5, 6] {
                if path.face[0] == path.face[1] && c.transitions.unwrap_or(0) == 0 && v != 3 {
                    continue;
                }
                if let Some(r) = path.path(b, c, h, path.span * v / 10, path.span * bend / 10) {
                    shapes.push((r.iter().map(Run::length).sum::<i64>(), r))
                }
            }
        }
    }
    shapes.sort_by_key(|a| a.0);
    for (_, runs) in shapes {
        for dir in [1, -1] {
            if tries >= budget {
                return Err("pair budget".into());
            }
            tries += 1;
            let mut candidate = base.to_vec();
            for (u, twin) in runs[0].vias.iter().zip(&runs[1].vias) {
                let v = twin.at;
                let mid = Pt((u.at.0 + v.0) / 2, (u.at.1 + v.1) / 2);
                let via = b.via(mid.plus(times(path.n, dir * (c.pitch / 2 + 800))), None);
                let rail = candidate
                    .iter_mut()
                    .find(|q| q.net == b.d.ground)
                    .ok_or("pair requires routed ground")?;
                rail.vias.push(via)
            }
            candidate.extend_from_slice(&runs);
            if review(b, &candidate).is_ok() && route::replay(b, &candidate).is_ok() {
                return Ok((candidate, tries));
            }
        }
    }
    Err(format!("pair search exhausted {tries}"))
}
