//! Hard limits are gates. Preferences contribute weighted excess in micrometres.
use crate::{
    lang::{dimension, ident},
    model::*,
};
use serde_json::{Value, json};
use std::collections::BTreeMap;

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Class {
    pub name: String,
    pub power: bool,
    pub width: i32,
    pub gap: i32,
}
#[derive(Clone, Debug, Eq, PartialEq)]
struct Limit {
    names: Vec<String>,
    max: i32,
    pair: Option<i32>,
    weight: u32,
}
#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub struct Set {
    classes: BTreeMap<String, Class>,
    limits: Vec<Limit>,
    pub top: std::collections::BTreeSet<String>,
    pub keep: Vec<(bool, Shape)>,
}
impl Set {
    pub fn class(&self, n: &str) -> Option<&Class> {
        self.classes.get(n)
    }
    pub fn blocked(&self, shape: Shape, place: bool) -> bool {
        self.keep
            .iter()
            .any(|(p, s)| *p == place && s.touches(shape))
    }
    pub fn parse_line(&mut self, s: &str) -> Res<bool> {
        let fields: Vec<_> = s.split_whitespace().collect();
        let nets = |v: &str| -> Res<Vec<String>> { v.split(',').map(ident).collect() };
        let key = |k: &str, v: &str| {
            dimension(
                v.strip_prefix(k)
                    .ok_or_else(|| format!("E_CLASS expected {k}"))?,
            )
        };
        match fields.as_slice() {
            ["hard", "top", ns] => {
                self.top.extend(nets(ns)?);
            }
            ["class", id, kind, w, g, "=", ns] => {
                let class = Class {
                    name: ident(id)?,
                    power: match *kind {
                        "power" => true,
                        "signal" => false,
                        _ => return Err("E_CLASS power|signal".into()),
                    },
                    width: key("width=", w)?,
                    gap: key("gap=", g)?,
                };
                if !(100..=2000).contains(&class.width)
                    || class.width % 2 != 0
                    || !(100..=10000).contains(&class.gap)
                {
                    return Err("E_CLASS invalid width/gap".into());
                }
                for n in nets(ns)? {
                    if self.classes.insert(n.clone(), class.clone()).is_some() {
                        return Err(format!("E_CLASS duplicate net {n}"));
                    }
                }
            }
            ["keepout", what, area] => {
                let p = area
                    .split(',')
                    .map(|s| crate::lang::measure(s, 500))
                    .collect::<Res<Vec<_>>>()?;
                let &[a, b, x, y] = p.as_slice() else {
                    return Err("E_KEEP expected x0,y0,x1,y1".into());
                };
                if a >= x || b >= y || (x - a) % 2 != 0 || (y - b) % 2 != 0 {
                    return Err("E_KEEP invalid extent or odd micrometres".into());
                }
                self.keep.push((
                    match *what {
                        "place" => true,
                        "route" => false,
                        _ => return Err("E_KEEP place|route".into()),
                    },
                    Shape::rect(Pt((a + x) / 2, (b + y) / 2), Pt(x - a, y - b)),
                ));
            }
            [how, rule, ns, limit, tail @ ..] if *how == "hard" || how.starts_with("soft=") => {
                let weight = if *how == "hard" {
                    0
                } else {
                    how[5..]
                        .parse::<u32>()
                        .ok()
                        .filter(|w| (1..=10000).contains(w))
                        .ok_or("E_LIMIT priority 1..10000")?
                };
                let names = nets(ns)?;
                let pair=match (*rule,names.len(),tail){
                    ("length",1,[]) | ("match",2..,[])=>None,
                    ("diff",2,[d])=>Some(key("spacing=",d)?),
                    _=>return Err("E_LIMIT length N max=... | match A,B max=... | diff P,N max=... spacing=...".into())
                };
                self.limits.push(Limit {
                    names,
                    max: key("max=", limit)?,
                    pair,
                    weight,
                });
            }
            ["class" | "keepout" | "hard", ..] => return Err("E_RULE malformed constraint".into()),
            _ => return Ok(false),
        }
        Ok(true)
    }
    pub fn validate(&self, b: &Board) -> Res<()> {
        for n in self
            .classes
            .keys()
            .chain(self.top.iter())
            .chain(self.limits.iter().flat_map(|r| &r.names))
        {
            if !b.nets.contains_key(n) {
                return Err(format!("E_RULE unknown net {n}"));
            }
        }
        if self.keep.iter().any(|(_, s)| !s.inside(b.size, 0)) {
            return Err("E_KEEP region outside board".into());
        }
        for r in &self.limits {
            let mut ids = r.names.clone();
            ids.sort();
            ids.dedup();
            if ids.len() != r.names.len() {
                return Err("E_RULE repeated net".into());
            }
            if let Some(d) = r.pair {
                let [a, z] = [&r.names[0], &r.names[1]];
                if b.nets[a].len() != 2
                    || b.nets[z].len() != 2
                    || b.width(a) != b.width(z)
                    || d < b.width(a) + b.gap(a).max(b.gap(z))
                {
                    return Err(
                        "E_DIFF need two two-pin nets of equal width and feasible center spacing"
                            .into(),
                    );
                }
            }
        }
        Ok(())
    }
    pub fn related(&self, n: &str) -> impl Iterator<Item = &String> {
        self.limits
            .iter()
            .filter(move |r| r.names.iter().any(|s| s == n))
            .flat_map(|r| &r.names)
    }
    pub fn groups(&self) -> impl Iterator<Item = (&[String], i32, Option<i32>, u32)> {
        self.limits
            .iter()
            .filter(|r| r.names.len() > 1)
            .map(|r| (r.names.as_slice(), r.max, r.pair, r.weight))
    }
    pub fn partner(&self, net: &str) -> Option<(&str, i32)> {
        self.groups().find_map(|(ns, _, pair, weight)| {
            let d = pair?;
            if weight != 0 {
                return None;
            }
            if ns[0] == net {
                Some((ns[1].as_str(), d))
            } else if ns[1] == net {
                Some((ns[0].as_str(), d))
            } else {
                None
            }
        })
    }
    pub fn evaluate(&self, routes: &BTreeMap<String, Route>) -> Res<(u64, Vec<Value>)> {
        for name in &self.top {
            let route = &routes[name];
            if !route.vias.is_empty() || route.lines.iter().any(|v| v.2 != 1) {
                return Err(format!("E_CONSTRAINT top net={name}"));
            }
        }
        let mut score = 0;
        let mut out = vec![];
        for r in &self.limits {
            let mut lengths = r
                .names
                .iter()
                .map(|n| routes[n].length())
                .collect::<Vec<_>>();
            lengths.sort();
            let actual = if lengths.len() == 1 {
                lengths[0]
            } else {
                lengths.last().unwrap() - lengths[0]
            };
            let mut excess = (actual - r.max).max(0);
            let mut kind = if lengths.len() == 1 {
                "length"
            } else {
                "match"
            };
            if let Some(d) = r.pair {
                kind = "diff";
                let (a, z) = (&routes[&r.names[0]], &routes[&r.names[1]]);
                if !via_pairs(a, z, d) || !covered(a, z, d) || !covered(z, a, d) {
                    excess = excess.max(d)
                }
            }
            if excess > 0 && r.weight == 0 {
                return Err(format!(
                    "E_CONSTRAINT {kind} nets={} length_or_skew_um={actual} max_um={} spacing_um={:?}",
                    r.names.join(","),
                    r.max,
                    r.pair
                ));
            }
            score += excess as u64 * r.weight as u64;
            out.push(json!({"kind":kind,"nets":r.names,"measured_um":actual,"max_um":r.max,"spacing_um":r.pair,"priority":r.weight,"ok":excess==0}));
        }
        Ok((score, out))
    }
}

// The distance-to-segment sublevel set is convex. If both ends are in the
// same capsule, the entire interval is covered. Otherwise bisect, conservatively
// rejecting a sub-micrometre handoff that cannot be proved by the endpoint test.
fn via_pairs(a: &Route, b: &Route, d: i32) -> bool {
    if a.vias.len() != b.vias.len() {
        return false;
    }
    let mut free = b.vias.clone();
    for &x in &a.vias {
        let Some((i, &y)) = free.iter().enumerate().min_by_key(|(_, y)| x.d2(**y)) else {
            return false;
        };
        if x.d2(y) > i64::from(d).pow(2) {
            return false;
        }
        let sides = |r: &Route, p: Pt| {
            r.lines
                .iter()
                .filter(|(s, t, _)| p == *s || p == *t)
                .map(|v| v.2)
                .collect::<std::collections::BTreeSet<_>>()
        };
        if sides(a, x) != sides(b, y) {
            return false;
        }
        free.swap_remove(i);
    }
    true
}
pub fn covered(a: &Route, b: &Route, d: i32) -> bool {
    fn interval(x: Pt, y: Pt, targets: &[Shape], d: i32) -> bool {
        let close = |s: Shape, p| s.touches(Shape::circle(p, 2 * d));
        if targets.iter().any(|&s| close(s, x) && close(s, y)) {
            return true;
        }
        if !targets.iter().any(|&s| close(s, x)) || !targets.iter().any(|&s| close(s, y)) {
            return false;
        }
        let Pt(dx, dy) = y.minus(x);
        let m = x.plus(Pt(dx / 2, dy / 2));
        m != x && interval(x, m, targets, d) && interval(m, y, targets, d)
    }
    a.lines.iter().all(|&(x, y, l)| {
        let targets = b
            .lines
            .iter()
            .filter(|s| s.2 == l)
            .map(|&(p, q, _)| Shape::stroke(p, q, 0))
            .collect::<Vec<_>>();
        interval(x, y, &targets, d)
    })
}
pub fn congestion(d: &Design) -> Value {
    let mut bins = BTreeMap::new();
    for (net, r) in &d.routes {
        for &(a, z, l) in &r.lines {
            let Pt(dx, dy) = z.minus(a);
            let steps = dx.abs().max(dy.abs()) / d.board.rules.grid;
            for i in 0..steps {
                let step = d.board.rules.grid * i;
                bins.entry((
                    l,
                    (a.0 + dx.signum() * step) / 5000,
                    (a.1 + dy.signum() * step) / 5000,
                ))
                .or_insert_with(std::collections::BTreeSet::new)
                .insert(net);
            }
        }
    }
    let mut rank = bins.into_iter().collect::<Vec<_>>();
    rank.sort_by_key(|(_, ns)| std::cmp::Reverse(ns.len()));
    json!({"tile_um":5000,"hotspots":rank.iter().take(5).map(|((l,x,y),ns)|json!({"layer":l,"xy":[x,y],"nets":ns})).collect::<Vec<_>>()})
}
