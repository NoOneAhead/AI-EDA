//! Intent compiler. Staged, bounded search over isolated candidates.
mod board;
pub(crate) mod bridge;
pub(crate) mod brief;
pub(crate) mod passive;
pub(crate) use session::frozen;
mod session;
#[cfg(test)]
mod tests;
pub use session::{Engine, cli};
mod check;
mod evidence;
mod stress;
pub use evidence::{save, verify};
pub(crate) mod intent;
mod library;
pub(crate) mod mcu_brief;
pub(crate) mod mcu_extensions;
mod mux;
pub(crate) use library::read as table;
pub(crate) use mux::modes as pin_modes;
mod search;
use crate::{
    electric,
    engine::Snapshot,
    fab::{self, hash},
    model::Res,
    physics,
};
use board::*;
use intent::{Intent, count, keys, strings};
use library::*;
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    path::Path,
    time::Instant,
};
fn io(e: std::io::Error) -> String {
    format!("E_IO {e}")
}
fn number(v: &Value) -> Res<f64> {
    v.as_f64()
        .filter(|x| x.is_finite())
        .ok_or_else(|| format!("E_MISSING numeric metric {v}"))
}
struct Budget {
    start: Instant,
    ms: usize,
    params: usize,
    tried: usize,
    beam: usize,
    dedup: bool,
    prune: bool,
    unique: usize,
    truncated: bool,
    graph_us: u64,
    sim: usize,
    pcb: usize,
    fields: usize,
    max_sim: usize,
    max_pcb: usize,
    max_fields: usize,
    limit: usize,
    level: String,
    variants: usize,
}
impl Budget {
    fn new(q: &Value) -> Res<Self> {
        let b = &q["budget"];
        if !b.is_null() {
            keys(
                b,
                "ms parameters beam candidates simulations pcb physics variants memory_mib",
                "budget",
            )?
        }
        let level = q["level"].as_str().unwrap_or("E").to_owned();
        if !matches!(level.as_str(), "A" | "B" | "C" | "D" | "E") {
            return Err("E_ARGUMENT level A..E".into());
        }
        if b.get("memory_mib").is_some() {
            return Err("E_UNSUPPORTED enforce RSS with process supervisor".into());
        }
        Ok(Self {
            start: Instant::now(),
            ms: count(&b["ms"], 60000, 600000)?,
            params: count(&b["parameters"], 300000, 10000000)?,
            tried: 0,
            beam: count(&b["beam"], 3, 32)?,
            dedup: q["dedup"] != false,
            prune: q["prune"] != false,
            unique: 0,
            truncated: false,
            graph_us: 0,
            sim: 0,
            pcb: 0,
            fields: 0,
            max_sim: count(&b["simulations"], 500, 100000)?,
            max_pcb: count(&b["pcb"], 6, 128)?,
            max_fields: count(&b["physics"], 24, 512)?,
            limit: count(&b["candidates"], 2, 32)?,
            level,
            variants: count(&b["variants"], 3, 8)?,
        })
    }
    fn expired(&self) -> bool {
        self.start.elapsed().as_millis() >= self.ms as u128
    }
    fn check(&self) -> Res<()> {
        if self.expired() {
            Err("E_BUDGET time".into())
        } else {
            Ok(())
        }
    }
    fn simulate(&mut self, r: &Value, q: Value) -> Res<Value> {
        self.check()?;
        if self.sim >= self.max_sim {
            return Err("E_BUDGET simulations".into());
        }
        self.sim += 1;
        let v = electric::run(r, &q)?;
        if v["status"] != "pass" {
            return Err(format!("E_ELECTRICAL {} {}", v["op"], v["checks"]));
        }
        Ok(v)
    }
}

fn loss(m: &Value, k: &str) -> f64 {
    let n = m[k].as_f64().unwrap_or(f64::INFINITY);
    if k == "margin" && n.is_finite() {
        -n
    } else {
        n
    }
}
fn sort(a: &Value, b: &Value, goals: &[String]) -> std::cmp::Ordering {
    goals
        .iter()
        .map(|k| loss(a, k).total_cmp(&loss(b, k)))
        .find(|v| !v.is_eq())
        .unwrap_or(std::cmp::Ordering::Equal)
}
fn dominates(a: &Value, b: &Value, goals: &[String]) -> bool {
    goals.iter().all(|k| loss(a, k) <= loss(b, k)) && goals.iter().any(|k| loss(a, k) < loss(b, k))
}
fn advice(error: &str) -> &'static str {
    match error.split_whitespace().next().unwrap_or("") {
        "E_CONFLICT" => "resolve conflicting bounds; keep other requirements",
        "E_TARGET" => "review failing metric; change binding or add a stage",
        "E_BUDGET" => "resume with a larger named budget",
        "E_MISSING" | "E_UNSUPPORTED" => "supply missing model, boundary or allowed role",
        "E_UNIT" => "supply SI number or dimensioned string",
        "E_PIN" => "review reserved pins or request another peripheral instance",
        "E_CONVERGE" | "E_RESIDUAL" => "check stimulus and conditioning",
        "E_FREEZE" => "preserve frozen objects or branch a different intent",
        _ => "inspect failed stage and try another legal binding or placement",
    }
}
pub fn failure(e: &str) -> Value {
    let status = match e.split_whitespace().next() {
        Some("E_CONFLICT") => "infeasible",
        Some("E_BUDGET") => "budget",
        Some("E_UNSUPPORTED") => "unsupported",
        Some("E_MISSING" | "E_PIN" | "E_DIGEST") => "unknown",
        Some("E_CONVERGE" | "E_RESIDUAL") => "unconverged",
        _ => "invalid",
    };
    json!({"status":status,"reason":e,"next":advice(e)})
}
fn variant(p: &Proposal, i: usize) -> Res<String> {
    if i == 0 {
        Ok(p.code.clone())
    } else {
        crate::explore::select(&p.code, i as u64)
    }
}
fn one(x: &Intent, p: &Proposal, b: &mut Budget, q: &Value, attempt: &mut Value) -> Res<Value> {
    b.check()?;
    let mut m = p.metrics.clone();
    check::constraints(x, &m, false)?;
    let mut row = json!({"source":p.code,"topology":p.rule,"trace":p.notes,"scope":b.level});
    if b.level != "B" {
        let t = Instant::now();
        attempt["stage"] = json!("C");
        let result = check::electric_test(x, p, b, &mut m);
        attempt["electric_us"] = json!(t.elapsed().as_micros());
        row["electrical"] = result?;
    }
    if matches!(b.level.as_str(), "D" | "E") {
        attempt["stage"] = json!("D");
        let mut log = vec![];
        let mut done = false;
        for i in 0..b.variants {
            b.check()?;
            if b.pcb >= b.max_pcb {
                return Err("E_BUDGET pcb".into());
            }
            let strategy = (i + q["seed"].as_u64().unwrap_or(0) as usize % 8) % 8;
            let mut code = variant(p, strategy)?;
            // Widen only the unconstrained power class, in response to measured IR drop.
            let widen = x.raw["board"].get("width").is_none()
                && log.iter().any(|v: &Value| {
                    v["reason"]
                        .as_str()
                        .is_some_and(|e| e.starts_with("E_TARGET drop "))
                });
            if widen {
                let w = (250 + 50 * i).min(600);
                code = code.replace(
                    "class rail power width=0.250mm",
                    &format!("class rail power width=0.{w}mm"),
                );
            }
            b.pcb += 1;
            let t = Instant::now();
            let mut metrics = m.clone();
            let built = (|| -> Res<Snapshot> {
                let s = Snapshot::build(code.clone(), None)?;
                let d = s.summary();
                if d["erc"] != "pass" {
                    return Err("E_ERC physical".into());
                }
                metrics["vias"] = d["vias"].clone();
                metrics["length"] = json!(number(&d["length_um"])? * 1e-6);
                check::constraints(x, &metrics, false)?;
                let cam = fab::render(&s.d, &s.code, false)?;
                row["cam"] = json!({"readback":"verified","manifest":hash(&cam["manifest.json"])});
                row["pcb"] = d;
                Ok(s)
            })();
            let mut trial = json!({"variant":strategy,"widened_rail":widen,"source":hash(&code),"pcb_us":t.elapsed().as_micros()});
            let tested = built.and_then(|s| {
                if b.level == "E" {
                    attempt["stage"] = json!("E");
                    let t = Instant::now();
                    let v = check::field(x, p, b, &s, &row["electrical"], &mut metrics);
                    trial["field_us"] = json!(t.elapsed().as_micros());
                    row["physical"] = v?;
                }
                check::constraints(x, &metrics, true)?;
                b.check()?;
                Ok(())
            });
            if let Err(e) = tested {
                trial["reason"] = json!(e);
                trial["next"] = json!(advice(&e));
                log.push(trial);
                attempt["trials"] = json!(log);
                if e.starts_with("E_BUDGET") || e.starts_with("E_MISSING") {
                    return Err(e);
                }
                continue;
            }
            row["source"] = json!(code);
            m = metrics;
            log.push(trial);
            attempt["trials"] = json!(log);
            done = true;
            break;
        }
        if !done {
            return Err(if b.variants == 0 {
                "E_BUDGET variants".into()
            } else {
                log.last().unwrap()["reason"].as_str().unwrap().into()
            });
        }
    }
    b.check()?;
    let complete = b.level == "E" && x.kind != "mcu";
    row["unmodeled"] = if x.kind == "mcu" {
        json!([
            "chip and firmware",
            "actual power and IO loading",
            "crystal startup",
            "EMC and bench"
        ])
    } else {
        json!([
            "capacitor bias and aging",
            "silicon spread and drift",
            "full-board SI/PI",
            "EMC and bench"
        ])
    };
    let mut hard_slack = json!({});
    for (k, t) in &x.limits {
        if let Some(v) = m[k].as_f64() {
            hard_slack[k] = json!(if k == "input_r" { v - t } else { t - v })
        }
    }
    row["hard_slack"] = hard_slack;

    row["status"] = json!(if x.kind == "mcu" {
        "unknown"
    } else if complete {
        "feasible"
    } else {
        "partial"
    });
    row["metrics"] = m;
    row["id"] =
        json!(hash(&json!([x.raw, row["source"], row["trace"]]).to_string())[..20].to_string());
    Ok(row)
}
fn run(
    x: &Intent,
    q: &Value,
    b: &mut Budget,
    prior: Option<&Value>,
    current: Option<&Snapshot>,
) -> Res<Value> {
    let t = Instant::now();
    let graph = x.graph();
    let graph_time = t.elapsed().as_micros();
    if b.level == "A" || q["op"] == "decompose" {
        return Ok(json!({"status":"decomposed","graph":graph,"graph_us":graph_time}));
    }
    let procurement = x
        .raw
        .get("sourcing")
        .map(crate::supply::Context::parse)
        .transpose()?;
    let mut stock = Stock::load(&x.raw["parts"])?;
    let mut goals = x.goals.clone();
    if let Some(ctx) = &procurement {
        if b.level != "E" || x.kind != "mcu" && x.raw["tolerance"] != "corners" {
            return Err("E_SUPPLY require full level E and strict analog corners".into());
        }
        let mut available = vec![];
        for p in stock.all {
            if ctx.eligible(p.id())? {
                available.push(p)
            } else {
                stock.rejects[p.id()] = json!("supply constraint");
            }
        }
        stock.all = available;
        let order = match x.raw["sourcing"]["policy"]["objective"]
            .as_str()
            .unwrap_or("cash")
        {
            "vendors" => "vendor_count",
            "risk" => "risk_score",
            "material" => "material_micro",
            "inventory" => "uncovered_units",
            "lead_time" => "supply_days",
            "surplus" => "surplus_units",
            "local" => "foreign_units",
            "approved" => "non_avl_units",
            _ => "purchase_micro",
        };
        goals.insert(0, order.into());
        if order != "purchase_micro" {
            goals.insert(1, "purchase_micro".into())
        }
    }
    let mut log = vec![];
    let search_time = Instant::now();
    let mut queue = if x.kind == "mcu" {
        mux::generate(x, &stock, b, &mut log)?
    } else {
        search::generate(x, &stock, b, &mut log)?
    };
    if let Some(ctx) = &procurement {
        let mut screened = Vec::new();
        let mut rejected = vec![];
        for mut p in queue {
            let result = ctx.design(&p.notes["parts"])?;
            let cost = &result["cost"];
            if cost.is_null() {
                rejected.push(json!({"topology":p.rule,"shortages":result["shortages"],"issues":result["issues"]}));
                continue;
            }
            for (name, field) in [
                ("purchase_micro", "cash"),
                ("material_micro", "material_cost"),
            ] {
                if let Some(s) = cost[field].as_str() {
                    let n = s
                        .replace('.', "")
                        .parse::<u64>()
                        .map_err(|_| "E_LIMIT money")?;
                    if n > 9_007_199_254_740_991 {
                        return Err("E_LIMIT sorted price".into());
                    }
                    p.metrics[name] = json!(n);
                }
            }
            for (name, field) in [
                ("vendor_count", "suppliers"),
                ("risk_score", "risk_score"),
                ("supply_days", "days"),
                ("surplus_units", "surplus_units"),
                ("foreign_units", "foreign_units"),
                ("non_avl_units", "non_avl_units"),
            ] {
                p.metrics[name] = cost[field].clone();
            }
            p.metrics["uncovered_units"] = json!(
                result["coverage"]["needed"].as_u64().unwrap()
                    - result["coverage"]["used"].as_u64().unwrap()
            );
            p.notes["sourcing"] = result;
            screened.push(p);
        }
        log.push(json!({"sourcing_rejected":rejected,"priced":screened.len()}));
        queue = screened;
    }
    let parameter_us = search_time.elapsed().as_micros();
    queue.sort_by(|a, c| sort(&a.metrics, &c.metrics, &goals));
    let mut attempts = vec![];
    let mut rows = vec![];
    let mut first = None;
    let mut hits = 0;
    // Reuse only analyses whose operating point, sources, models and analysis settings are identical.
    let old = prior.filter(|r| {
        !r.is_null()
            && r["summary"]["level"] == b.level
            && r["query"]["seed"] == q["seed"]
            && [
                "supply",
                "rail",
                "temp",
                "pass",
                "stop",
                "input",
                "output",
                "interfaces",
                "tolerance",
                "function",
                "parts",
            ]
            .iter()
            .all(|k| r["intent"][*k] == x.raw[*k])
    });

    for (i, p) in queue.iter().enumerate() {
        if rows.len() >= b.limit {
            if b.limit == 0 {
                b.truncated = true
            }
            break;
        }
        let mut attempt = json!({"index":i,"rule":p.rule,"source":hash(&p.code),"stage":"B"});
        let reusable = old
            .and_then(|r| r["candidates"].as_array())
            .and_then(|rows| {
                rows.iter()
                    .find(|r| r["source"] == p.code && r["trace"] == p.notes)
            });
        let result = (|| -> Res<Value> {
            let r = if let Some(r) = reusable {
                b.check()?;
                check::constraints(x, &r["metrics"], b.level == "E")?;
                let mut row = r.clone();
                row["hard_slack"] = json!({});
                for (k, t) in &x.limits {
                    if let Some(v) = row["metrics"][k].as_f64() {
                        row["hard_slack"][k] = json!(if k == "input_r" { v - t } else { t - v })
                    }
                }
                row["id"] = json!(
                    hash(&json!([x.raw, row["source"], row["trace"]]).to_string())[..20]
                        .to_string()
                );
                hits += 1;
                attempt["reuse"] = json!(r["id"]);
                row
            } else {
                one(x, p, b, q, &mut attempt)?
            };
            if let Some(spec) = q.get("freeze") {
                if r.get("pcb").is_none() {
                    return Err("E_FREEZE D or E required".into());
                }
                let s = Snapshot::build(r["source"].as_str().unwrap().to_string(), None)?;
                session::frozen(current.ok_or("E_FREEZE current")?, &s, spec)?;
            }
            Ok(r)
        })();
        match result {
            Ok(r) => {
                attempt["id"] = r["id"].clone();
                first.get_or_insert(b.start.elapsed().as_micros());
                rows.push(r)
            }
            Err(e) => {
                attempt["reason"] = json!(e);
                attempt["candidate_source"] = json!(p.code);
                attempt["next"] = json!(advice(&e));
                if e.starts_with("E_BUDGET") {
                    b.truncated = true;
                    attempts.push(attempt);
                    break;
                }
            }
        }
        attempts.push(attempt)
    }
    rows.sort_by(|a, c| sort(&a["metrics"], &c["metrics"], &goals));
    let mut pareto = vec![];
    for a in &rows {
        if a["status"] == "feasible"
            && goals.iter().all(|k| a["metrics"][k].is_number())
            && !rows
                .iter()
                .any(|c| dominates(&c["metrics"], &a["metrics"], &goals))
        {
            pareto.push(a["id"].clone())
        }
    }
    let complete = rows.iter().filter(|v| v["status"] == "feasible").count();
    let reason = attempts
        .iter()
        .filter_map(|v| v["reason"].as_str())
        .next()
        .or_else(|| {
            log.iter()
                .filter_map(|v| v["skip"].as_str())
                .find(|s| s.starts_with('E'))
        });
    if b.beam == 0 || b.limit == 0 || b.expired() {
        b.truncated = true
    }
    let lower_bound = !log.is_empty()
        && log.iter().all(|v| {
            v["skip"] == "equivalent"
                || v["skip"]
                    .as_str()
                    .is_some_and(|s| s.starts_with("E_TARGET parts lower bound"))
        });
    let status = if b.truncated {
        "budget"
    } else if lower_bound {
        "infeasible"
    } else if let Some(row) = rows.first() {
        row["status"].as_str().unwrap()
    } else {
        "unknown"
    };
    let mut summary = json!({"status":status,"level":b.level,"reused":hits,"feasible":complete,"retained":rows.len(),"topologies":b.unique,"combinations":b.tried,"calls":[b.sim,b.pcb,b.fields],"elapsed_us":b.start.elapsed().as_micros(),"scope":"model only; no hardware or certification"});
    if b.truncated {
        summary["incomplete"] = json!("search budget exhausted, retained rows individually scoped");
    }
    if let Some(row) = rows.first() {
        if procurement.is_some() {
            let v = &row["trace"]["sourcing"];
            summary["sourcing"] = json!({"status":v["status"],"currency":v["currency"],"cost":v["cost"],"snapshot":v["snapshot"],"optimality":v["optimality"],"scope":"procurement of selected BOM only"});
        }
        summary["best"] = row["id"].clone();
        summary["rule"] = row["topology"].clone();
        summary["metrics"] = row["metrics"].clone();
        summary["hard_slack"] = row["hard_slack"].clone();
        summary["alternatives"] = json!(
            rows.iter()
                .skip(1)
                .take(2)
                .map(|r| json!([r["id"], r["topology"], r["metrics"]["parts"]]))
                .collect::<Vec<_>>()
        );
        summary["models"] = json!(
            row["trace"]["parts"]
                .as_object()
                .unwrap()
                .iter()
                .filter(|(k, _)| k.starts_with('U'))
                .map(|(_, v)| &v["mpn"])
                .collect::<Vec<_>>()
        );
        if row["metrics"]["corner_misses"].as_u64().unwrap_or(0) > 0 {
            summary["warning"] = json!("nominal only: tolerance masks exceeded")
        }

        if x.kind == "mcu" {
            summary["missing"] =
                json!("internal behavior, firmware, pin configuration and actual load")
        }
    } else {
        let primary = log
            .iter()
            .flat_map(|v| v["rejected"].as_object().into_iter().flatten())
            .max_by_key(|(_, v)| v.as_u64().unwrap_or(0))
            .map(|(k, _)| format!("E_TARGET no screened parameters, dominant failure {k}"));
        let why = reason.or(primary.as_deref()).unwrap_or(if b.truncated {
            "E_BUDGET search"
        } else {
            "no verified candidate in search space"
        });
        summary["reason"] = json!(why.chars().take(240).collect::<String>());
        summary["next"] = json!(advice(why))
    }
    Ok(
        json!({"summary":summary,"graph":graph,"library":stock.digest,"excluded":stock.rejects,"intent":x.raw,"query":q,"search":log,"attempts":attempts,"candidates":rows,"pareto":pareto,"cost":{"graph_us":graph_time,"topology_us":b.graph_us,"parameter_us":parameter_us,"first_us":first,"queued":queue.len(),"untried":queue.len()-attempts.len(),"truncated":b.truncated}}),
    )
}
