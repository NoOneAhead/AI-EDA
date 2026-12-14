//! Revision-bound transactions. The retained board is published only after
//! replay of all nets against the new pads, barrel spans and hard constraints.
use super::*;
#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
enum Edit {
    Move {
        id: String,
        at: Pt,
        rot: Option<i32>,
    },
    Bind {
        id: String,
        pin: String,
        net: String,
    },
    Insert {
        part: Part,
    },
    Replace {
        part: Part,
    },
    Lock {
        nets: Set<String>,
        parts: Set<String>,
    },
    Repair {
        nets: Set<String>,
    },
    Region {
        layer: usize,
        center: Pt,
        size: Pt,
    },
    Coupled {
        pairs: Vec<pair::Pair>,
    },
    Exclusion {
        blocks: Vec<(usize, Pt, Pt)>,
    },
}
#[derive(Default)]
pub struct Session {
    head: Option<Value>,
    undo: Option<Value>,
    power: crate::physics::copper::Live,
    pulse: crate::physics::copper::pulse::Live,
}
pub(super) fn digest(v: &Value) -> String {
    hash(&json!([v["key"], v["routes"]]).to_string())
}
pub(super) fn compact(mut v: Value, detail: bool) -> Value {
    if !detail {
        for k in [
            "board",
            "diagnostic",
            "pins",
            "reports",
            "routes",
            "physics",
            "errors",
        ] {
            v.as_object_mut().unwrap().remove(k);
        }
        if let Some(a) = v["open"].as_array_mut() {
            a.truncate(8)
        }
        if let Some(a) = v["change"]["nets"].as_array_mut() {
            a.truncate(8)
        }
    }
    v
}
fn hit(r: &Run, l: usize, s: Shape, w: i32) -> bool {
    r.lines
        .iter()
        .any(|&(a, z, k)| k == l && s.touches(Shape::stroke(a, z, w)))
        || r.vias
            .iter()
            .any(|v| v.layers().contains(&l) && s.touches(Shape::circle(v.at, v.land)))
        || r.probe
            .is_some_and(|(x, k)| k == l && s.touches(Shape::circle(x, 560)))
}
pub(super) fn patch(q: &Value, old: &Value, out: Option<&Path>) -> V {
    let lib = library()?;
    let b = Board::compile(parse(&old["board"])?, &lib)?;
    require(
        old["key"] == b.key && q["revision"] == digest(old),
        "revision",
    )?;
    let seed: Vec<Run> = parse(&old["routes"])?;
    b.verify(&seed)?;
    let mut d = b.d.clone();
    let edits: Vec<Edit> = parse(&q["edits"])?;
    require(!edits.is_empty() && edits.len() <= 256, "edit count")?;
    let mut dirty = Set::new();
    for edit in edits {
        match edit {
            Edit::Move { id, at, rot } => {
                require(!d.rules.fixed.contains(&id), "fixed")?;
                let a = d
                    .parts
                    .iter_mut()
                    .find(|p| p.id == id)
                    .ok_or("unknown id")?;
                dirty.extend(a.bind.values().cloned());
                a.at = at;
                if let Some(x) = rot {
                    a.rot = x
                }
            }
            Edit::Bind { id, pin, net } => {
                let a = d
                    .parts
                    .iter_mut()
                    .find(|p| p.id == id)
                    .ok_or("unknown id")?;
                if let Some(k) = a.bind.insert(pin, net.clone()) {
                    dirty.insert(k);
                }
                dirty.insert(net);
            }
            Edit::Insert { part } => {
                dirty.extend(part.bind.values().cloned());
                d.parts.push(part)
            }
            Edit::Replace { part } => {
                require(!d.rules.fixed.contains(&part.id), "fixed")?;
                let a = d
                    .parts
                    .iter_mut()
                    .find(|p| p.id == part.id)
                    .ok_or("unknown id")?;
                dirty.extend(a.bind.values().chain(part.bind.values()).cloned());
                *a = part
            }
            Edit::Lock { nets, parts } => {
                d.locked.extend(nets);
                d.rules.fixed.extend(parts)
            }
            Edit::Repair { nets } => {
                require(nets.iter().all(|k| b.nets.contains_key(k)), "repair net")?;
                dirty.extend(nets)
            }
            Edit::Region {
                layer,
                center,
                size,
            } => {
                require(
                    (1..=b.n()).contains(&layer)
                        && between(size.0)
                        && between(size.1)
                        && center.0 >= 0
                        && center.0 <= d.size.0
                        && center.1 >= 0
                        && center.1 <= d.size.1,
                    "region",
                )?;
                dirty.extend(
                    seed.iter()
                        .filter(|r| hit(r, layer, Shape::rect(center, size), d.line))
                        .map(|r| r.net.clone()),
                )
            }
            Edit::Coupled { pairs } => {
                dirty.extend(d.coupled.iter().chain(&pairs).flat_map(|c| c.nets.clone()));
                d.coupled = pairs
            }
            Edit::Exclusion { blocks } => {
                d.rules.exclusion = blocks;
            }
        }
    }
    let next = Board::compile(d, &lib)?;
    let mut w = World::new(&next)?;
    let mut keep = vec![];
    for r in &seed {
        if dirty.contains(&r.net) {
            continue;
        }
        if w.insert(r).is_err() {
            dirty.insert(r.net.clone());
            w = route::replay(&next, &keep)?
        } else {
            keep.push(r.clone())
        }
    }
    if next
        .d
        .coupled
        .iter()
        .chain(&b.d.coupled)
        .any(|c| c.nets.iter().any(|k| dirty.contains(k)))
        || dirty.contains(&b.d.ground) && !next.d.coupled.is_empty()
    {
        dirty.extend(next.d.coupled.iter().flat_map(|p| p.nets.clone()));
        dirty.insert(b.d.ground.clone());
    }
    require(dirty.is_disjoint(&next.d.locked), "locked invalidation")?;
    dirty.retain(|k| next.nets.contains_key(k));
    let mut cmd = json!({"op":"repair","dirty":dirty,"previous":{"routes":seed},"detail":true});
    for k in ["solver", "conditions", "board_limit"] {
        cmd[k] = q[k].clone()
    }
    let mut v = route::execute(&cmd, next, &lib, out)?;
    let runs: Vec<Run> = parse(&v["routes"])?;
    let changed: Vec<_> = seed
        .iter()
        .filter(|r| !runs.contains(r))
        .chain(runs.iter().filter(|r| !seed.contains(r)))
        .collect();
    let nets = changed.iter().map(|r| &r.net).collect::<Set<_>>();
    let layers = changed
        .iter()
        .flat_map(|r| {
            r.lines
                .iter()
                .map(|t| t.2)
                .chain(r.vias.iter().flat_map(Via::layers))
        })
        .collect::<Set<_>>();
    v["change"] = json!({"nets":nets,"count":nets.len(),"layers":layers,"barrels_old_new":changed.iter().map(|r|r.vias.len()).sum::<usize>(),"invalidate":["cam","assembly","field"],"dirty":dirty.len()});
    v["revision"] = json!(digest(&v));
    Ok(v)
}
impl Session {
    pub fn request(&mut self, q: &Value) -> V {
        let detail = q["detail"] == true;
        let mut candidate = match q["op"].as_str() {
            Some("pulse_read" | "pulse_open" | "study_open") => return self.pulse.request(q),
            Some("power_open" | "power_query") => return self.power.request(q),
            Some("begin") => {
                let mut x = q.clone();
                x["op"] = json!("solve");
                x["detail"] = json!(true);
                query(&x, None)?
            }
            Some("patch") => patch(q, self.head.as_ref().ok_or("no board")?, None)?,
            Some("undo") => {
                let v = self.head.as_ref().ok_or("no board")?;
                require(q["revision"] == v["revision"], "revision")?;
                self.head = Some(self.undo.take().ok_or("no undo")?);
                return Ok(compact(self.head.clone().unwrap(), detail));
            }
            Some("peek") => {
                let v = self.head.as_ref().ok_or("no board")?;
                if let Some(k) = q["net"].as_str() {
                    return Ok(
                        json!({"revision":v["revision"],"net":k,"evidence":v["diagnostic"]["net"][k],"route":if detail{v["routes"].as_array().and_then(|r|r.iter().find(|m|m["net"]==k))}else{None}}),
                    );
                }
                return Ok(compact(v.clone(), detail));
            }
            _ => return query(q, None),
        };
        candidate["revision"] = json!(digest(&candidate));
        let commit = q["preview"] != true && (candidate["ok"] == true || q["op"] == "begin");
        candidate["committed"] = json!(commit);
        let result = compact(candidate.clone(), detail);
        if commit {
            self.undo = self.head.replace(candidate)
        }
        Ok(result)
    }
}
