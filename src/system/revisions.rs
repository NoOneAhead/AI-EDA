//! Bounded immutable revisions. Only validated objects enter a cache. A checkpoint
//! stores the source and content lock, never serialized solver state or trust flags.
use super::*;
use crate::{engine::Snapshot, fab::hash, mfg};
use std::{path::Path, rc::Rc, time::Instant};
#[derive(Default)]
pub struct History {
    entries: std::collections::VecDeque<Entry>,
    head: String,
}
struct Entry {
    rev: String,
    parent: String,
    source: V,
    report: V,
    dag: V,
    snap: Rc<Snapshot>,
    bytes: usize,
}
pub fn edit(p: &mut V, changes: &V) -> Res<()> {
    let items = changes
        .as_object()
        .filter(|o| o.len() <= 128)
        .ok_or("E_EDIT object")?;
    for (path, x) in items {
        ensure(path.starts_with('/') && !path.is_empty(), "pointer")?;
        *p.pointer_mut(path)
            .ok_or_else(|| err(format!("no field {path}")))? = x.clone()
    }
    Ok(())
}
fn key(v: &V) -> String {
    hash(&v.to_string())
}
fn index(r: &V, design: &V) -> V {
    let mut dag = json!({});
    let n = &r["net"];
    let mut node = |id: &str, deps: &[&str], data: &V| {
        let inputs = deps.iter().map(|k| &dag[*k]["hash"]).collect::<Vec<_>>();
        let digest = key(&json!([inputs, data]));
        dag[id] = json!({"hash":digest,"depends":deps});
    };
    node("source", &[], design);
    node("modules", &[], &n["hierarchy"]["lock"]);
    node("instances", &["modules"], &n["hierarchy"]["instances"]);
    node(
        "devices",
        &[],
        &json!(
            n["bom"]
                .as_object()
                .unwrap()
                .iter()
                .map(|(k, v)| (k, &v["sha256"]))
                .collect::<Map<_, _>>()
        ),
    );
    node("topology", &[], &json!([n["nets"], n["nc"]]));
    node("firmware", &[], &r["fw"]);
    node(
        "electrical",
        &["devices", "topology", "firmware"],
        &r["analysis"],
    );
    node("constraints", &[], &n["source"]);
    node(
        "bom",
        &["devices"],
        &json!([n["bom"], design["manufacture"]["dnp"]]),
    );
    node(
        "placement",
        &["constraints", "devices", "topology"],
        &V::Null,
    );
    node("routing", &["placement"], &V::Null);
    node("copper", &["routing"], &V::Null);
    node("drc", &["copper", "topology"], &V::Null);
    node("pi", &["drc", "electrical"], &design["power"]);
    node("thermal", &["pi"], &design["thermal"]);
    node("manufacturing", &["drc", "bom"], &design["manufacture"]);
    node("assembly", &["manufacturing"], &design["case_um"]);
    node(
        "test",
        &["assembly", "firmware"],
        &json!([n["test"], design["probe_um"]]),
    );
    for (k, m) in n["hierarchy"]["instances"].as_object().unwrap() {
        let lock = &n["hierarchy"]["lock"][s(&m["module"])];
        dag[format!("instance/{k}")] = json!({"hash":key(&json!([lock,m])),"module":m["module"]});
    }
    dag
}
fn prepare(d: &V, trial: usize) -> Res<V> {
    if let Some(p) = d.get("product") {
        let mut r = super::run(&json!({"product":p,"op":"budget","trial":trial,"view":"full"}))?;
        ensure(
            r["status"] == "candidate",
            "product qualification or budget",
        )?;
        if d.get("definitions").is_some() || d.get("lock").is_some() {
            let mut selected = p.clone();
            selected["max_mm"] = r["architecture"]["selected"]["mm"].clone();
            let net = board::assemble(
                &selected,
                &r["fw"],
                num(&p["channels"]) as usize,
                s(&r["analysis"]["link"]["device"]),
                trial,
                d,
            )?;
            if net["bom"] != r["net"]["bom"]
                || net["nets"] != r["net"]["nets"]
                || net["source"] != r["net"]["source"]
            {
                r["analysis"] = json!({"status":"unknown","reason":"modified scanner requires electrical qualification"});
            }
            r["net"] = net;
        }
        Ok(r)
    } else {
        let n = family::elaborate(d)?;
        ensure(n["source"].is_string(), "size_mm is required for build")?;
        Ok(
            json!({"net":n,"fw":{"pins":d["mux"],"directions":d["directions"],"resources":d["firmware"]},"analysis":{"status":"unknown","scope":"ERC and resource mapping, no analog behavioral claim"}}),
        )
    }
}
fn geometry(snap: &Snapshot) -> String {
    use sha2::{Digest, Sha256};
    let mut h = Sha256::new();
    let b = &snap.d.board;
    h.update(format!(
        "{:?}{:?}{:?}{:?}",
        b.size, b.stack, b.rules, b.mech
    ));
    for p in &b.pads {
        h.update(format!("{p:?}"))
    }
    for (name, route) in &snap.d.routes {
        h.update(format!("{name}:{route:?}"))
    }
    for r in &snap.d.regions {
        h.update(format!("{:?}", r.rects))
    }
    format!("{:x}", h.finalize())
}
impl Entry {
    fn query(&self, q: &V) -> Res<V> {
        let r = &self.report;
        if let Some(path) = q["field"].as_str() {
            let value = r.pointer(path).ok_or("E_QUERY missing field")?;
            return Ok(json!({"rev": self.rev, "value":value}));
        }
        let n = &r["net"];
        let kind = q["kind"].as_str().unwrap_or("instance");
        let source = match kind {
            "instance" => &n["hierarchy"]["instances"],
            "part" => &n["bom"],
            "net" => &n["nets"],
            "stage" => &self.dag,
            "module" => &n["hierarchy"]["lock"],
            "pin" => &n["identity"],
            _ => return Err(err("object kind")),
        };
        let filter = s(&q["id"]);
        let cursor = q["cursor"].as_u64().unwrap_or(0) as usize;
        let limit = q["limit"].as_u64().unwrap_or(4).clamp(1, 128) as usize;
        let matches = source
            .as_object()
            .unwrap()
            .iter()
            .filter(|(id, _)| {
                filter.is_empty()
                    || filter == **id
                    || filter == s(&n["identity"][id.as_str()])
                    || (q["children"] == true && id.starts_with(filter))
            })
            .skip(cursor);
        let mut items = vec![];
        let mut next = None;
        for (id, value) in matches {
            if items.len() >= limit {
                next = Some(cursor + items.len());
                break;
            }
            let mut item = json!({"key":id});
            if kind == "part" || kind == "pin" {
                item["id"] = n["identity"][id].clone();
                item["owner"] = n["owner"][id].clone();
                item["mpn"] = n["bom"][id]["mpn"].clone();
                if kind == "pin" {
                    item["pins"] = n["bom"][id]["pins"].clone()
                }
            } else if kind == "net" {
                item["pins"] = json!(list(value).len());
                item["modules"] = json!(
                    list(value)
                        .iter()
                        .filter_map(|t| s(t).split_once('.'))
                        .map(|(p, _)| s(&n["owner"][p]))
                        .collect::<Set<_>>()
                );
            } else if kind == "instance" {
                item["module"] = value["module"].clone()
            }
            if q["detail"] == true || (!filter.is_empty() && kind == "stage") {
                item["value"] = value.clone()
            }
            items.push(item)
        }
        Ok(json!({"rev":self.rev,"kind":kind,"items":items,"next":next}))
    }
}
impl History {
    fn find(&self, k: &str) -> Res<&Entry> {
        self.entries
            .iter()
            .find(|e| e.rev == k)
            .ok_or("E_REVISION unknown or evicted".into())
    }
    pub fn run(&mut self, q: &V) -> Res<V> {
        let start = Instant::now();
        let op = s(&q["op"]);
        let base = q["base"].as_str().unwrap_or(&self.head).to_owned();
        match op {
            "undo" => {
                let prev = self.find(&base)?.parent.clone();
                self.find(&prev)?;
                self.head = prev;
                return Ok(json!({"status":"restored","rev":self.head}));
            }
            "query" => return self.find(&base)?.query(q),
            "impact" => {
                let wanted = s(&q["module"]);
                return Ok(
                    json!({"revisions":self.entries.iter().filter(|e|e.report["net"]["hierarchy"]["lock"].get(wanted).is_some()).map(|e|json!([e.rev,e.source["product"]["id"]])).collect::<Vec<_>>()}),
                );
            }
            "diff" => {
                let a = self.find(&base)?;
                let b = self.find(s(&q["other"]))?;
                return Ok(json!({"from":a.rev,"to":b.rev,"changed":delta(&a.dag,&b.dag)}));
            }
            "checkpoint" => {
                let e = self.find(&base)?;
                let path = Path::new(s(&q["file"]));
                let mut file = fs::File::create_new(path).map_err(err)?;
                serde_json::to_writer(
                    &mut file,
                    &json!({"design":e.source,"rev":base,"version":env!("CARGO_PKG_VERSION")}),
                )
                .map_err(err)?;
                file.sync_all().map_err(err)?;
                return Ok(json!({"status":"saved","rev":base}));
            }
            _ => {}
        }
        let saved: V = if op == "resume" {
            let f = Path::new(s(&q["file"]));
            ensure(
                fs::metadata(f).map_err(err)?.len() <= 4 << 20,
                "checkpoint size",
            )?;
            serde_json::from_slice(&fs::read(f).map_err(err)?).map_err(err)?
        } else {
            V::Null
        };
        let previous = if base.is_empty() {
            None
        } else {
            Some(self.find(&base)?)
        };
        let mut d = if op == "resume" {
            saved["design"].clone()
        } else if let Some(x) = q.get("design") {
            x.clone()
        } else {
            previous.ok_or("E_REVISION missing source")?.source.clone()
        };
        if let Some(patch) = q.get("edit") {
            edit(&mut d, patch)?
        }
        ensure(d.is_object(), "design object")?;
        let trial = d
            .get("trial")
            .map(|t| t.as_u64().filter(|&n| n < 32).ok_or("E_TRIAL out of range"))
            .transpose()?
            .unwrap_or(0) as usize;
        if d.get("product").is_some() {
            for k in d.as_object().unwrap().keys() {
                ensure(
                    matches!(
                        k.as_str(),
                        "product"
                            | "moves"
                            | "trial"
                            | "manufacture"
                            | "case_um"
                            | "probe_um"
                            | "power"
                            | "thermal"
                            | "definitions"
                            | "lock"
                    ),
                    "unknown scanner option",
                )?
            }
        }
        let mut r = prepare(&d, trial)?;
        if let Some(poses) = d["moves"].as_object() {
            use std::fmt::Write;
            let mut code = s(&r["net"]["source"]).to_string();
            for (id, pos) in poses {
                let [x, y, rot]: [i32; 3] = serde_json::from_value(pos.clone()).map_err(err)?;
                writeln!(
                    code,
                    "pose {} = {}mm,{}mm,{rot}",
                    crate::lang::ident(id)?,
                    crate::model::mm(x),
                    crate::model::mm(y)
                )
                .unwrap()
            }
            r["net"]["source"] = json!(code)
        }
        let n = &r["net"];
        r["ir"] = graph::build(&d["product"], &r["fw"], n, &r["analysis"]);
        graph::reconcile(&r["ir"], &r["net"])?;
        let dag = index(&r, &d);
        let rev = key(&json!([env!("CARGO_PKG_VERSION"), dag]));
        if op == "resume" {
            ensure(saved["rev"] == rev, "stale checkpoint")?
        }
        let mut changed = delta(previous.map_or(&V::Null, |e| &e.dag), &dag);
        let instance_changes = changed
            .iter()
            .filter(|k| k.starts_with("instance/"))
            .count();
        changed.retain(|k| !k.starts_with("instance/"));
        let mut hits = vec![];
        let mut executed = vec!["resolve", "elaborate", "hash", "pin audit"];
        let mut timing = json!({"prepare_us":start.elapsed().as_micros()});
        let cold = q["cold"] == true || op == "resume";
        let cached = |stage: &str| {
            self.entries
                .iter()
                .find(|e| !cold && e.dag[stage]["hash"] == dag[stage]["hash"])
        };
        let src = s(&r["net"]["source"]);
        // A legal alternate must never alias a canonical checkpoint.
        let legal = q["equivalence"] == "legal";
        ensure(
            q.get("equivalence").is_none() || legal || q["equivalence"] == "canonical",
            "unknown equivalence",
        )?;
        if legal {
            ensure(
                q["preview"] == true && op == "build" && !cold && previous.is_some(),
                "legal requires build preview and parent",
            )?;
        }
        let alternate = if legal {
            let old = previous.unwrap();
            let mut a = old.source.clone();
            let mut z = d.clone();
            a.as_object_mut().unwrap().remove("moves");
            z.as_object_mut().unwrap().remove("moves");
            ensure(
                a == z
                    && old.source["moves"]
                        .as_object()
                        .is_none_or(|m| m.keys().all(|k| d["moves"].get(k).is_some())),
                "legal preview requires pose-only delta",
            )?;
            let edits = d["moves"]
                .as_object()
                .ok_or("E_EDIT missing moves")?
                .iter()
                .filter(|(id, v)| old.source["moves"][*id] != **v)
                .map(|(id, p)| json!({"id":id,"at_um":[p[0],p[1]],"rot":p[2]}))
                .collect();
            match old.snap.edit(&V::Array(edits)) {
                Ok(mut fresh) => {
                    let mut lines = fresh.code.lines().collect::<Vec<_>>();
                    let mut target = src.lines().collect::<Vec<_>>();
                    lines.sort_unstable();
                    target.sort_unstable();
                    ensure(lines == target, "local source mismatch")?;
                    fresh.code = src.to_owned();
                    executed.extend(["pose_delta", "route_delta", "drc", "erc", "cam_readback"]);
                    timing["local"] =
                        json!({"cost":fresh.cost(),"diff":fresh.diff(&old.snap),"audit":true});
                    Some(Rc::new(fresh))
                }
                Err(e) => {
                    timing["local"] = json!({"error":e,"fallback":true});
                    None
                }
            }
        } else {
            None
        };
        let distinct = alternate.is_some();
        let snap = if let Some(alt) = alternate {
            alt
        } else if let Some(e) = cached("drc") {
            hits.extend(["placement", "routing", "copper", "drc", "erc"]);
            e.snap.clone()
        } else {
            let board = crate::lang::timed(src, false, &mut timing)?;
            executed.extend(["placement", "erc", "routing", "copper", "drc"]);
            // Same geometry with different component data can retain every
            // route. Geometry changes are cold by default for deterministic equality.
            let prior = previous.filter(|_| !cold).map(|e| &e.snap.d);
            // A moved pad can change the negotiated routing order even after every
            // retained net has been ripped up. Do not publish that alternate layout
            // under the canonical key. The explicit local experiment pays for both.
            if let Some(old) =
                prior.filter(|old| !legal && q["local"] == true && old.board.pads != board.pads)
            {
                let mut times = json!({});
                let candidate = crate::route::timed(board.clone(), Some(old), &mut times);
                let canonical = Rc::new(Snapshot {
                    code: src.into(),
                    d: crate::route::timed(board, None, &mut timing)?,
                });
                executed.extend(["local_attempt", "canonical_verification"]);
                match candidate {
                    Ok(d) => {
                        let attempt = Rc::new(Snapshot {
                            code: src.into(),
                            d,
                        });
                        let hash = geometry(&attempt);
                        let matched = hash == geometry(&canonical);
                        timing["local"] = json!({"geometry":hash,"reused":attempt.d.reused,"identical":matched,"timing":times});
                        if matched { attempt } else { canonical }
                    }
                    Err(reason) => {
                        timing["local"] = json!({"error":reason,"timing":times});
                        canonical
                    }
                }
            } else {
                let prior = prior.filter(|d| {
                    d.board.pads == board.pads
                        && d.board.variant == board.variant
                        && d.board.rules == board.rules
                        && d.board.constraints == board.constraints
                        && d.board.stack == board.stack
                        && d.board.size == board.size
                        && d.board.electrical.links == board.electrical.links
                        && d.board.mech == board.mech
                        && d.board.pour == board.pour
                        && d.board.partitions == board.partitions
                });
                let solved = crate::route::timed(board, prior, &mut timing)?;
                Rc::new(Snapshot {
                    code: src.into(),
                    d: solved,
                })
            }
        };
        let g = snap.summary();
        let digest = if let Some(e) = cached("drc").filter(|_| !distinct) {
            s(&e.report["geometry_hash"]).to_owned()
        } else {
            geometry(&snap)
        };
        let rev = if distinct {
            key(&json!([rev, digest]))
        } else {
            rev
        };
        ensure(snap.code == src, "geometry key mismatch")?;
        let mut cfg = d.get("manufacture").cloned().unwrap_or(json!({}));
        ensure(cfg.is_object(), "manufacturing options")?;
        cfg["op"] = json!("manufacturing_check");
        if cfg.get("profile").is_none() {
            cfg["profile"] = json!("economy")
        }
        // The manufacturing subsystem validates the selected process and its digest.
        let check = mfg::request(&snap, &cfg, None, &mut mfg::Cache::default())?;
        ensure(
            check["status"] == "review_required",
            "manufacturing hard failure",
        )?;
        executed.push("manufacturing_check");
        r["manufacturing"] = check;
        r["geometry_hash"] = json!(digest);
        r["geometry"] = g.clone();
        r["status"] = json!("review_required");
        r["hardware_verified"] = json!(false);
        r["production_release"] = json!(false);
        if q["physical"] == true {
            if let Some(e) = cached("pi")
                .filter(|e| e.report.get("pi").is_some() && e.report["geometry_hash"] == digest)
            {
                hits.push("pi");
                r["pi"] = e.report["pi"].clone();
            } else {
                executed.push("pi");
                r["pi"] = if d["power"].is_object() {
                    crate::physics::Cache::default().request(Some(&snap), &d["power"])?
                } else {
                    ensure(r["analysis"]["pass"] == true, "no qualified rail model")?;
                    delivery::power(&snap, &r)?
                };
            }
        }
        if let Some(v) = d.get("thermal") {
            r["thermal"] = crate::physics::Cache::default().request(Some(&snap), v)?;
            executed.push("thermal")
        }
        if r["analysis"]["status"] == "unknown" && d.get("product").is_some() {
            r["status"] = json!("qualification_required");
            ensure(op != "export", "unqualified change, no production export")?;
        }
        let mut request = q.clone();
        request["manufacture"] = cfg;
        request["design"] = d.clone();
        if op == "export" {
            family::export(&request, &snap, &mut r)?;
            ensure(r["status"] != "blocked", "assembly or fixture blocked")?;
            executed.push("cam_export_replay");
        }
        let bytes = r.to_string().len()
            + snap.code.len()
            + d.to_string().len()
            + snap.d.board.pads.len() * 384
            + snap
                .d
                .regions
                .iter()
                .map(|z| z.rects.len() * 64)
                .sum::<usize>()
            + snap
                .d
                .routes
                .values()
                .map(|z| z.lines.len() * 32 + z.vias.len() * 8)
                .sum::<usize>();
        ensure(bytes <= 64 << 20, "revision cache budget")?;
        timing["total_us"] = json!(start.elapsed().as_micros());
        let reused = if hits.contains(&"routing") {
            g["nets"].clone()
        } else {
            g["reused_nets"].clone()
        };
        let answer = if q["view"] == "full" {
            json!({"rev":rev,"report":r,"dependencies":dag,"timing":timing})
        } else {
            json!({"rev":rev,"status":r["status"],"parts":g["parts"],"nets":g["nets"],"vias":g["vias"],"geometry":digest,"pi":r["pi"]["metrics"]["max_drop_v"],"changed":changed,"changed_instances":instance_changes,"executed":executed,"hits":hits,"reused":reused,"estimated_bytes":bytes,"local":timing["local"],"us":timing["total_us"],"hardware_verified":false})
        };
        if q["preview"] != true {
            let parent = if base == rev {
                previous.map(|e| e.parent.clone()).unwrap_or_default()
            } else {
                base
            };
            self.entries.retain(|e| e.rev != rev);
            self.head = rev.clone();
            self.entries.push_front(Entry {
                rev,
                parent,
                source: d,
                report: r,
                dag,
                snap,
                bytes,
            });
            while self.entries.len() > 24
                || self.entries.iter().map(|e| e.bytes).sum::<usize>() > 64 << 20
            {
                self.entries.pop_back();
            }
        }
        Ok(answer)
    }
}
fn delta(a: &V, b: &V) -> Vec<String> {
    a.as_object()
        .into_iter()
        .chain(b.as_object())
        .flat_map(|m| m.keys())
        .collect::<Set<_>>()
        .into_iter()
        .filter(|k| a[*k] != b[*k])
        .cloned()
        .collect()
}
