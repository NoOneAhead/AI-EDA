//! Local MCP over newline-delimited JSON-RPC. Build a complete candidate
//! before swapping in a new revision. The model only sees summaries by default.
use crate::{engine::Snapshot, explore, fab, lang, model::Res};
use serde_json::{Value, json};
use std::{
    collections::BTreeMap,
    io::{self, BufRead, Write},
    path::Path,
    rc::Rc,
};

#[derive(Default)]
pub struct Session {
    hdi: crate::hdi::Session,
    assembly: crate::assembly::Session,
    systems: crate::system::Session,
    designs: crate::design::Engine,
    lab: crate::electric::Lab,
    fields: crate::physics::Cache,
    manufacturing: crate::mfg::Cache,
    rev: u64,
    batch: Option<explore::Batch>,
    serial: u64,
    current: Option<Rc<Snapshot>>,
    previous: Option<Rc<Snapshot>>,
    saved: BTreeMap<String, Rc<Snapshot>>,
}
fn text<'a>(args: &'a Value, key: &str) -> Res<&'a str> {
    args[key]
        .as_str()
        .ok_or_else(|| format!("E_ARGUMENT expected {key} string"))
}
fn schema() -> Value {
    let string = json!({"type":"string"});
    let edits = json!({"type":"array","minItems":1,"maxItems":128,"items":{"type":"object","properties":{"id":string,"at_um":{"type":"array","items":{"type":"integer"},"minItems":2,"maxItems":2},"rot":{"enum":[0,90,180,270]},"value":string},"required":["id"],"additionalProperties":false}});
    let base = json!({"type":"integer","minimum":0});
    let tool = |name: &str, description: &str, properties: Value, required: &[&str]| {
        json!({
            "name":name,"description":description,
            "inputSchema":{"type":"object","properties":properties,"required":required,"additionalProperties":false}
        })
    };
    json!({"tools":[
        tool("erc","Check electrical roles, supplies, pull-ups and bypass requirements without placement or routing. Supply code, a patch at base, or inspect the current board. No state change.",
            json!({"base":base,"code":string,"patch":{"type":"object","additionalProperties":string}}),&[]),
        tool("explore","Rank 1..8 independent variants of the current revision or supplied code, no state change. Pick with eval batch + variant until the next edit or exploration. Lower via_cost_um favors short paths.",
            json!({"base":base,"code":string,"count":{"type":"integer","minimum":1,"maximum":8},"via_cost_um":{"type":"integer","minimum":0,"maximum":1000000}}),&[]),
        tool("eval","Use edits [{id,at_um:[x,y],rot,value}] with base for local changes. Optional preview, delta for compact output or branch for a named candidate. Compile a .board code string or patch (assignment name -> new RHS). Use batch + variant without code or patch to select a stored candidate, or variant to rebuild. After first eval pass current base revision. Invalid edits are atomic. Use optimize {objective,limit,trials,freeze} to apply only a verified improvement. Inspect topic=example for syntax.",
            json!({"design":{"type":"string"},"electrical":{"type":"object"},"optimize":{"type":"object"},"edits":edits,"preview":{"type":"boolean"},"delta":{"type":"boolean"},"branch":string,"batch":{"type":"integer","minimum":1},"variant":{"type":"integer","minimum":0,"maximum":7},"code":string,"patch":{"type":"object","additionalProperties":string},"base":base}),&[]),
        tool("inspect","PCB projects: topic=hdi query.op schema (optional target) for machine-readable contracts and capability envelopes, certified_catalog to list/verify certified library parts, import_local_part to validate and seal a user .kicad_mod/.kicad_sym/LibrePCB part into workspace AIEDA_PROVISIONAL_DIR, commercial_export to generate board-house Gerber+BOM+CPL, lossless KiCad 8 (+ live kicad-cli DRC), pad-aware silk/copper CAM and L4 electrical/thermal audit, module_catalog for local versions and hardware_project input, layout:true for connector banks, mating parts and layout constraints, guide:true for component search, electrical limits and changes, parts:[mpn,...] for assembly pin and bypass checks, modules:{id:version} for ports, choices and constraints, process:[{layers,size_mm,copper_um?}] for mixed capture stock and heat grids. hardware_project builds, omit brief.size_mm for free sizing or use brief.sizing:{min_mm?,max_mm?,trials?}. project_read retrieves receipt/artifacts. project_read and review_read accept revision, receipt_sha256 and select:{parts?,nets?,files?} (arrays, <=8 each) instead of file. review_open(package), review_move(step:{from,changes,keep_placement?,release_placement?} with optional 1..32 surviving part refs released when keeping placement), review_undo, review_read, review_close, review_replay for revisions. Physics query.op includes loss, curve, tree, stress, converter, supply, heat, electrothermal, converge, fem, section_matrix, stackup, path, emc, multiport, decouple, ibis, touchstone, sparam. Read current part/net by target, a board index, or topic=example/analog/mcu/catalog/expanded/source/work/constraints/congestion/footprint/stack/quality/space/physics/design/component/supply/manufacturing/review/assembly/experiment/system/family/design_job. Family query {op,design,base,edit} compile/derive/build/query/diff/impact/undo/checkpoint/resume/search/export/cluster/variant/migrate/compare. System query {op,product,view,out} create/decompose/inspect/synthesize/connect/allocate/budget/solve/verify/diagnose/optimize/repair/export. Experiment query {op,dut,...} plan/fixture/inspect/instrument/scpi/import/append/replay/spectrum/simulate/assess/compare/cohort/response/diagnose/next/calibrate/validate/mechanical/repair/recheck/report; offline only. Assembly query {op,design,...} open/check/objects/near/height/distance/clearance/probe/motion/section/update/diff/eco/repair/merge/pcb_eco/export in um. Review query {op, base, candidate, a, b, level, target, ...} for semantic_diff, geometry_diff, equivalence, impact, merge, eco, resolve, revalidate, review_report, record. Design job query {dir, op, input, base, state, ...} for create, run, pause, resume, inspect, compare, branch, verify, explain, export. Manufacturing query {op,profile,test,panel,detail,filter}. Supply query with pinned snapshot and as_of for procurement, bom_cost, supply_risk, stock_check, price_lookup. Component query op inspect, quantity, search, compare, alternatives, evidence, missing, qualify, verify, impact, curve, audit, get, catalog_search, validate_component, compare_parts, find_alternative, extract_pins, extract_package, explain_parameter. Design query {intent,level,budget,op} for synthesis, refine with change, rank, explain or generate_board. Commit via eval design ID and base. Physics query op is ir, materials, power, reduce, impedance, extract, pdn, signal, pair, coupling, thermal, coupled, return_path, annotate, physical_check, physical_optimize or batch. Electrical takes query {op, circuit, set, checks, commit, base, compare}, or {board:true,op} on current PCB. Electrical lab revision is lab_rev. PCB topic pcb accepts summary, compare, optimize, return_path, impedance, signal, power. Preview first, commit with query.commit and query.base. Space takes query {op: net|via|region|near|distance|impact|compare|hotspots|optimize|repair,...} in micrometres. Catalog takes mpn + optional field (pin.NAME); footprint takes geometry + rotation.",
             json!({"query":{"type":"object"},"target":string,"geometry":string,"rotation":{"enum":[0,90,180,270]},"mpn":string,"field":string,"topic":{"enum":["example","analog","mcu","catalog","expanded","source","work","congestion","constraints","footprint","stack","quality","space","pcb","electrical","physics","design","hdi","component","supply","manufacturing","review","assembly","experiment","system","family","design_job"]}}),&[]),
        tool("tx","checkpoint, undo, rollback, compare, checkout or drop a snapshot at base. Tag required except undo.",
            json!({"action":{"enum":["checkpoint","rollback","undo","compare","drop","checkout"]},"tag":string,"base":base}),&["action","base"]),
        tool("export","Write candidate CAM files in a new child directory of the server working directory. Optional SVG.",
            json!({"dir":string,"views":{"type":"boolean"},"base":base}),&["dir","base"])
    ]})
}
impl Session {
    fn snapshot(&self) -> Res<&Snapshot> {
        self.current
            .as_deref()
            .ok_or_else(|| "E_EMPTY eval code first".into())
    }
    fn guard(&self, args: &Value) -> Res<()> {
        if args["base"].as_u64() != Some(self.rev) {
            return Err(format!("E_STALE expected base={}", self.rev));
        }
        Ok(())
    }
    fn run(&mut self, tool: &str, args: &Value) -> Res<Value> {
        let allowed: &[&str] = match tool {
            "eval" => &[
                "code",
                "patch",
                "base",
                "variant",
                "batch",
                "optimize",
                "edits",
                "preview",
                "delta",
                "branch",
                "electrical",
                "design",
            ],
            "erc" => &["base", "code", "patch"],
            "explore" => &["code", "count", "via_cost_um", "base"],
            "inspect" => &[
                "query", "target", "topic", "mpn", "field", "geometry", "rotation",
            ],
            "tx" => &["action", "base", "tag"],
            "export" => &["dir", "views", "base"],
            _ => return Err("E_TOOL unknown tool".into()),
        };
        if let Some(obj) = args.as_object() {
            if let Some(k) = obj.keys().find(|k| !allowed.contains(&k.as_str())) {
                return Err(format!("E_ARGUMENT unexpected {k}"));
            }
        } else if !args.is_null() {
            return Err("E_ARGUMENT expected object".into());
        }
        let number = |key: &str, default: u64| {
            args.get(key).map_or(Ok(default), |v| {
                v.as_u64()
                    .ok_or_else(|| format!("E_ARGUMENT expected {key} unsigned integer"))
            })
        };
        let start_rev = self.rev;
        let mut result = match tool {
            "erc" => {
                if args.get("base").is_some() || args.get("patch").is_some() {
                    self.guard(args)?
                }
                match (args.get("code"), args.get("patch")) {
                    (Some(_), None) => lang::erc(text(args, "code")?)?,
                    (None, Some(changes)) => lang::erc(&self.snapshot()?.patch(changes)?)?,
                    (None, None) => {
                        let d = &self.snapshot()?.d;
                        d.board
                            .electrical
                            .report(&d.board, Some(&crate::erc::measure_design(d)?))
                    }
                    _ => return Err("E_ARGUMENT erc accepts code or patch".into()),
                }
            }
            "explore" => {
                if args.get("base").is_some() {
                    self.guard(args)?
                }
                let code = if args.get("code").is_some() {
                    text(args, "code")?
                } else {
                    &self.snapshot()?.code
                };
                let (mut report, batch) =
                    explore::search(code, number("count", 8)?, number("via_cost_um", 4000)?)?;
                self.serial += 1;
                self.batch = Some(batch);
                report["batch"] = json!(self.serial);
                report
            }
            "eval" => {
                if self.current.is_some() || args.get("base").is_some() {
                    self.guard(args)?
                }
                let mut resolved;
                let design = args.get("design");
                let args = if let Some(id) = design {
                    self.guard(args)?;
                    if ["patch", "edits", "code", "variant", "optimize", "batch"]
                        .iter()
                        .any(|k| args.get(*k).is_some())
                    {
                        return Err("E_ARGUMENT design is an isolated revision".into());
                    }
                    resolved = args.clone();
                    resolved["code"] = json!(self.designs.pick(id, self.current.as_deref())?);
                    &resolved
                } else {
                    args
                };
                let flag = |name: &str| {
                    args.get(name).map_or(Ok(false), |v| {
                        v.as_bool().ok_or("E_ARGUMENT boolean expected")
                    })
                };
                let preview = flag("preview")?;
                let compact = flag("delta")?;
                let branch = args
                    .get("branch")
                    .map(|_| text(args, "branch"))
                    .transpose()?;
                if let Some(tag) = branch
                    && (preview
                        || tag.is_empty()
                        || tag.len() > 64
                        || self.saved.contains_key(tag)
                        || self.saved.len() >= 16)
                {
                    return Err("E_TAG invalid branch name/slots or preview".into());
                }
                if let Some(o) = args.get("optimize") {
                    if !o.is_object()
                        || ["variant", "code", "patch", "edits", "batch"]
                            .iter()
                            .any(|&k| args.get(k).is_some())
                    {
                        return Err("E_ARGUMENT optimize requires only its own query".into());
                    }
                    let mut query = o.clone();
                    query["op"] = json!("optimize");
                    let result = crate::space::query(self.snapshot()?, &query)?;
                    if result["better"].is_null() {
                        return Ok(
                            json!({"status":"unchanged","rev":self.rev,"optimization":result}),
                        );
                    }
                    let mut next = args.clone();
                    next.as_object_mut().unwrap().remove("optimize");
                    next["edits"] = result["better"].clone();
                    let mut applied = self.run("eval", &next)?;
                    applied["optimization"] = result;
                    return Ok(applied);
                }
                let pick = args.get("variant").is_some();
                let by_batch = args.get("batch").is_some();
                if by_batch && (!pick || args.get("code").is_some() || args.get("patch").is_some())
                {
                    return Err("E_ARGUMENT batch requires variant without code or patch".into());
                }
                let semantic = args.get("edits");
                if semantic.is_some()
                    && (pick
                        || by_batch
                        || args.get("patch").is_some()
                        || args.get("code").is_some())
                {
                    return Err("E_EDIT edits cannot mix with code, patch, variant or batch".into());
                }
                let code = match (args.get("code"), args.get("patch")) {
                    (None, None) if semantic.is_some() => String::new(),
                    (None, None) if by_batch => {
                        let serial = number("batch", 0)?;
                        self.batch
                            .as_ref()
                            .filter(|_| self.serial == serial)
                            .ok_or("E_BATCH expired or unknown batch")?
                            .source
                            .clone()
                    }
                    (None, None) if pick => self.snapshot()?.code.clone(),
                    (Some(v), None) => v.as_str().ok_or("E_ARGUMENT code string")?.to_string(),
                    (None, Some(p)) => self.snapshot()?.patch(p)?,
                    _ => return Err("E_ARGUMENT provide code or patch".into()),
                };
                let variant = number("variant", 0)?;
                let cached = if pick {
                    self.batch
                        .as_ref()
                        .filter(|b| b.source == code)
                        .and_then(|b| b.get(variant))
                } else {
                    None
                };
                if by_batch && cached.is_none() {
                    return Err("E_BATCH variant unavailable".into());
                }
                let code = if pick {
                    explore::select(&code, variant)?
                } else {
                    code
                };
                if !pick
                    && semantic.is_none()
                    && branch.is_none()
                    && let Some(old) = self.current.as_ref()
                    && args.get("electrical").is_none()
                    && old.code == code
                {
                    return Ok(json!({"rev":self.rev,"status":"unchanged"}));
                }
                let hit = cached.is_some();
                let next = match cached {
                    Some(d) => {
                        for (mpn, model) in &d.board.electrical.models {
                            if crate::catalog::load(mpn, false)?.digest != model.digest {
                                return Err(format!("E_DIGEST changed model {mpn}, explore again"));
                            }
                        }
                        crate::check::design(&d)?;
                        crate::erc::measure_design(&d)?;
                        Snapshot { code, d }
                    }
                    None if semantic.is_some() => self.snapshot()?.edit(semantic.unwrap())?,
                    None => Snapshot::build(
                        code,
                        if pick || design.is_some() {
                            None
                        } else {
                            self.current.as_deref()
                        },
                    )?,
                };

                let mut report = next.summary();
                if compact {
                    report = json!({"status":"candidate","delta":next.diff(self.snapshot()?),"cost":next.cost(),"constraints":report["constraints"],"erc":next.d.board.electrical.status()});
                }
                if let Some(q) = args.get("electrical") {
                    if !matches!(q["op"].as_str(), Some("dc" | "tran" | "ac" | "measure"))
                        || q.get("set").is_some()
                        || q.get("synthesize").is_some()
                    {
                        return Err("E_QUERY use board edits for conditional commit".into());
                    }
                    let result = self.lab.board(&next, q)?;
                    if result["status"] != "pass" {
                        return Ok(json!({"status":"fail","committed":false,"electrical":result}));
                    }
                    report["electrical"] = result;
                }
                if hit {
                    report["from_explore"] = json!(true)
                }
                if !compact && let Some(prev) = self.current.as_ref() {
                    let edited: Vec<_> = next
                        .d
                        .board
                        .parts
                        .iter()
                        .filter(|p| !prev.d.board.parts.contains(*p))
                        .map(|p| &p.id)
                        .collect();
                    if !edited.is_empty() {
                        report["parts_delta"] = json!(edited.iter().take(12).collect::<Vec<_>>());
                        if edited.len() > 12 {
                            report["parts_delta_count"] = json!(edited.len());
                        }
                    }
                    let removed: Vec<_> = prev
                        .d
                        .board
                        .parts
                        .iter()
                        .filter(|p| !next.d.board.parts.iter().any(|q| q.id == p.id))
                        .map(|p| &p.id)
                        .collect();
                    if !removed.is_empty() {
                        report["deleted_parts"] = json!(removed);
                    }
                    let changed = next
                        .d
                        .routes
                        .iter()
                        .filter(|(n, r)| prev.d.routes.get(*n) != Some(*r))
                        .map(|(n, _)| n)
                        .collect::<Vec<_>>();
                    let deleted = prev
                        .d
                        .routes
                        .keys()
                        .filter(|n| !next.d.routes.contains_key(*n))
                        .collect::<Vec<_>>();
                    report["changed_routes"] = json!(changed.iter().take(12).collect::<Vec<_>>());
                    report["changed_count"] = json!(changed.len());
                    if !deleted.is_empty() {
                        report["deleted_nets"] = json!(deleted)
                    }
                }
                if preview {
                    report["preview"] = json!(true)
                } else if let Some(tag) = branch {
                    self.saved.insert(tag.into(), Rc::new(next));
                    report["branch"] = json!(tag);
                } else {
                    self.previous = self.current.replace(Rc::new(next));
                    self.rev += 1;
                }
                report
            }
            "inspect" => {
                if args.get("topic").is_some() {
                    if args.get("target").is_some() {
                        return Err("E_ARGUMENT topic or target".into());
                    }
                    match text(args, "topic")? {
                        "footprint" => crate::footprint::preview(
                            text(args, "geometry")?,
                            &number("rotation", 0)?.to_string(),
                        )?,
                        "family" => {
                            let mut q = args["query"].clone();
                            if !q.is_object() {
                                return Err("E_FAMILY object".into());
                            }
                            q["schema"] = json!("family/1");
                            return self.systems.run(&q);
                        }
                        "system" => self.systems.run(&args["query"])?,
                        "experiment" => crate::experiment::run(&args["query"])?,
                        "assembly" => self.assembly.run(&args["query"])?,
                        "review" => crate::job::review::api(&args["query"])?,
                        "design_job" => {
                            let q = &args["query"];
                            crate::job::api(Path::new(text(q, "dir")?), q)?
                        }
                        "manufacturing" => crate::mfg::request(
                            self.current.as_ref().ok_or("E_NO_BOARD")?,
                            &args["query"],
                            None,
                            &mut self.manufacturing,
                        )?,
                        "supply" => crate::supply::query(&args["query"])?,
                        "hdi" => self.hdi.request(&args["query"])?,
                        "component" => crate::knowledge::query(&args["query"])?,
                        "design" => self
                            .designs
                            .request(&args["query"], self.current.as_deref())
                            .unwrap_or_else(|e| crate::design::failure(&e)),
                        "physics" => self
                            .fields
                            .request(self.current.as_deref(), &args["query"])
                            .unwrap_or_else(|e| crate::electric::error(&e)),
                        "electrical" => {
                            let q = &args["query"];
                            let r = if q["op"] == "pcb" {
                                crate::electric::physical(self.snapshot()?, q)
                            } else if q["board"] == true {
                                self.lab
                                    .board(self.current.as_deref().ok_or("E_EMPTY eval first")?, q)
                            } else {
                                self.lab.request(q)
                            };
                            r.unwrap_or_else(|e| crate::electric::error(&e))
                        }
                        "stack" => self.snapshot()?.d.board.stack.report(),
                        "quality" => crate::quality::classified(&self.snapshot()?.d),
                        "pcb" => {
                            let q = &args["query"];
                            if q["commit"] == true {
                                self.guard(q)?;
                            }
                            let (mut r, pick) = crate::pcb::run(
                                self.current.as_ref().ok_or("E_EMPTY eval code first")?,
                                q,
                            )?;
                            if q["commit"] == true
                                && let Some(next) = pick
                            {
                                self.previous = self.current.replace(next);
                                self.rev += 1;
                                r["preview"] = json!(false);
                            }
                            r
                        }
                        "space" if args["query"]["op"] == "repair" => {
                            crate::space::repair(text(&args["query"], "code")?, &args["query"])?
                        }
                        "space" => crate::space::query(self.snapshot()?, &args["query"])?,
                        "work" => {
                            let s = self.snapshot()?;
                            json!({"cost":s.cost(),"attempted_nets":s.d.work.rerouted})
                        }
                        "congestion" => crate::constraints::congestion(&self.snapshot()?.d),
                        "constraints" => {
                            json!({"limits":self.snapshot()?.d.board.constraints.evaluate(&self.snapshot()?.d.routes)?.1})
                        }
                        "mcu" => json!({"code":lang::MCU}),
                        "catalog" => match args["mpn"].as_str() {
                            Some("list") => crate::catalog::list()?,
                            mpn => crate::catalog::query(
                                mpn.unwrap_or("ATtiny412-SSN"),
                                args["field"].as_str(),
                            )?,
                        },
                        "expanded" => {
                            json!({"code":crate::modules::expand(self.snapshot()?.code.trim_start_matches('\u{feff}'))?})
                        }
                        "analog" => json!({"code":lang::ANALOG}),
                        "example" => json!({"code":lang::SPEC}),
                        "source" => json!({"code":self.snapshot()?.code}),
                        _ => {
                            return Err(
                                "E_TOPIC example, analog, mcu, catalog, expanded or source".into(),
                            );
                        }
                    }
                } else {
                    self.snapshot()?.inspect(if args.get("target").is_some() {
                        Some(text(args, "target")?)
                    } else {
                        None
                    })?
                }
            }
            "tx" => {
                self.guard(args)?;
                match text(args, "action")? {
                    "checkpoint" => {
                        let tag = text(args, "tag")?;
                        if tag.is_empty()
                            || tag.len() > 64
                            || self.saved.len() >= 16
                            || self.saved.contains_key(tag)
                        {
                            return Err("E_TAG need a new tag (1..64 bytes, 16 slots)".into());
                        }
                        self.saved
                            .insert(tag.into(), self.current.clone().ok_or("E_EMPTY")?);
                    }
                    "compare" => {
                        let saved = self
                            .saved
                            .get(text(args, "tag")?)
                            .ok_or("E_TAG not found")?;
                        return Ok(
                            json!({"status":"ok","rev":self.rev,"delta":saved.diff(self.snapshot()?),"candidate":saved.summary()}),
                        );
                    }
                    "drop" => {
                        self.saved
                            .remove(text(args, "tag")?)
                            .ok_or("E_TAG not found")?;
                    }
                    "rollback" | "checkout" => {
                        let prev = self
                            .saved
                            .get(text(args, "tag")?)
                            .ok_or("E_TAG not found")?
                            .clone();
                        self.previous = self.current.replace(prev);
                        self.rev += 1;
                    }
                    "undo" => {
                        self.current =
                            Some(self.previous.take().ok_or("E_UNDO no previous revision")?);
                        self.rev += 1;
                    }
                    _ => return Err("E_ARGUMENT checkpoint, rollback or undo".into()),
                }
                json!({"status":"ok"})
            }
            "export" => {
                self.guard(args)?;
                let dir = text(args, "dir")?;
                if dir.is_empty()
                    || dir.len() > 80
                    || !dir
                        .bytes()
                        .all(|c| c.is_ascii_alphanumeric() || c == b'_' || c == b'-')
                {
                    return Err("E_DIR simple local name only".into());
                }
                let views = match args.get("views") {
                    None => false,
                    Some(v) => v.as_bool().ok_or("E_ARGUMENT views boolean")?,
                };
                let s = self.snapshot()?;
                fab::export(&s.d, &s.code, Path::new(dir), views)?
            }
            _ => unreachable!(),
        };
        if self.rev != start_rev {
            self.batch = None
        }
        if !result.is_object() {
            result = json!({"value":result});
        }
        result["rev"] = json!(self.rev);
        Ok(result)
    }

    fn reply(&mut self, msg: &Value) -> Option<Value> {
        let id = msg.get("id")?;
        let err = |code: i32, message: &str| json!({"jsonrpc":"2.0","id":id,"error":{"code":code,"message":message}});
        if msg["jsonrpc"] != "2.0" {
            return Some(err(-32600, "Invalid request"));
        }
        let params = &msg["params"];
        let result = match msg["method"].as_str()? {
            "initialize" => {
                let v = params["protocolVersion"]
                    .as_str()
                    .filter(|v| matches!(*v, "2024-11-05" | "2025-03-26" | "2025-06-18"))
                    .unwrap_or("2025-11-25");
                json!({"protocolVersion":v,"capabilities":{"tools":{}},"serverInfo":{"name":"aieda","version":env!("CARGO_PKG_VERSION")}})
            }
            "ping" => json!({}),
            "tools/list" => schema(),
            "tools/call" => {
                let Some(name) = params["name"].as_str() else {
                    return Some(err(-32602, "Missing tool name"));
                };
                let start = std::time::Instant::now();
                let result = self.run(name, &params["arguments"]);
                let is_err =
                    result.is_err() || result.as_ref().is_ok_and(|v| v["status"] == "fail");
                let mut content = result.unwrap_or_else(|e| crate::edit::error(&e));
                if !content.is_object() {
                    content = json!({"value":content});
                }
                if content.get("status").is_none() {
                    content["status"] = json!("ok")
                }
                if content.get("rev").is_some()
                    && matches!(
                        params["arguments"]["topic"].as_str(),
                        Some("review" | "family")
                    )
                {
                    content["session_rev"] = json!(self.rev)
                } else {
                    content["rev"] = json!(self.rev);
                }
                content["us"] = json!(start.elapsed().as_micros());
                json!({"content":[{"type":"text","text":content.to_string()}],"isError":is_err})
            }
            _ => return Some(err(-32601, "Unknown method")),
        };
        Some(json!({"jsonrpc":"2.0","result":result,"id":id}))
    }
}
pub fn serve() {
    let mut session = Session::default();
    let mut out = io::stdout().lock();
    for line in io::stdin().lock().lines().map_while(Result::ok) {
        let reply = match crate::hdi::wire::decode(&line, true) {
            Ok(msg) => session.reply(&msg),
            Err(_) => Some(
                json!({"jsonrpc":"2.0","id":null,"error":{"code":-32700,"message":"Parse error"}}),
            ),
        };
        if let Some(msg) = reply
            && (writeln!(out, "{msg}").is_err() || out.flush().is_err())
        {
            break;
        }
    }
}

#[cfg(test)]
mod physical_queries {
    use super::*;
    #[test]
    fn family_revision_survives_scalar_and_array_reads() {
        let mut session = Session::default();
        let mut call = |q: Value| {
            let answer=session.reply(&json!({"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"inspect","arguments":{"topic":"family","query":q}}})).unwrap();
            assert_eq!(answer["result"]["isError"], false, "{answer}");
            serde_json::from_str::<Value>(answer["result"]["content"][0]["text"].as_str().unwrap())
                .unwrap()
        };
        let q = serde_json::from_str(include_str!("../examples/family/gateway.json")).unwrap();
        let a = call(q);
        assert_eq!(a["session_rev"], 0);
        assert_eq!(a["rev"].as_str().unwrap().len(), 64);
        for path in ["/geometry_hash", "/net/nc", "/geometry_hash"] {
            let b = call(json!({"op":"query","base":a["rev"],"field":path}));
            if path == "/geometry_hash" {
                assert_eq!(b["value"], a["geometry"])
            } else {
                assert!(b["value"].is_array())
            }
        }
    }

    #[test]
    fn verified_auto_adjustment_is_atomic_and_protects_headers() {
        let mut s = Session::default();
        let code = r#"board tune = rect(32mm,20mm) | layers(4)
A = part("HDR2") | at(2mm,10mm)
R = part("R0805","1k") | auto()
Z = part("HDR2") | at(27mm,10mm)
net X = [A.1,R.1]
net Y = [R.2,Z.1]
net GND = [A.2,Z.2]
layer L2 ground net=GND
pose R = 14mm,14mm,0"#;
        s.run("eval", &json!({"code":code})).unwrap();
        let before = s.snapshot().unwrap().d.routes.clone();
        assert_eq!(
            s.run("inspect", &json!({"topic":"stack"})).unwrap()["layers"]
                .as_array()
                .unwrap()
                .len(),
            4
        );
        let frozen = s
            .run("eval", &json!({"base":1,"optimize":{"freeze":["R"]}}))
            .unwrap();
        assert_eq!(frozen["status"], "unchanged");
        let trial = s
            .run(
                "inspect",
                &json!({"topic":"space","query":{"op":"optimize","objective":"length_um"}}),
            )
            .unwrap();
        assert!(!trial["better"].is_null(), "{trial}");
        assert_eq!(s.rev, 1);
        s.run("tx", &json!({"base":1,"action":"checkpoint","tag":"orig"}))
            .unwrap();
        let selected = s
            .run(
                "eval",
                &json!({"base":1,"optimize":{"objective":"length_um"}}),
            )
            .unwrap();
        assert_eq!(selected["rev"], 2);
        assert!(selected["length_um"].as_i64() < trial["current"]["length_um"].as_i64());
        assert_eq!(
            s.run("inspect", &json!({"target":"A"})).unwrap()["center_um"],
            json!([2000, 10000])
        );
        assert!(s.run("eval", &json!({"base":1,"optimize":{}})).is_err());
        s.run("tx", &json!({"base":2,"action":"rollback","tag":"orig"}))
            .unwrap();
        assert_eq!(before, s.snapshot().unwrap().d.routes);
        assert_eq!(code, s.snapshot().unwrap().code);
    }
}

#[cfg(test)]
mod synthesis_queries {
    use super::*;
    #[test]
    fn conditional_design_commit_and_freeze() {
        let mut s = Session::default();
        let x: Value =
            serde_json::from_str(include_str!("../examples/intent/filter18.intent")).unwrap();
        let a = s
            .run(
                "inspect",
                &json!({"topic":"design","query":{"intent":x,"budget":{"candidates":1}}}),
            )
            .unwrap();
        assert_eq!(a["rev"], 0);
        let id = a["best"].clone();
        assert!(s.run("eval", &json!({"design":id,"base":1})).is_err());
        s.run("eval", &json!({"design":id,"base":0})).unwrap();
        assert_eq!(s.rev, 1);
        let src = s.snapshot().unwrap().code.clone();
        let bad=s.run("inspect",&json!({"topic":"design","query":{"op":"refine","change":{"stop":["5kHz","40dB"]},"freeze":{"parts":["R1"]},"budget":{"pcb":2}}})).unwrap();
        assert_eq!(bad["retained"], 0);
        assert_eq!(src, s.snapshot().unwrap().code);
        assert_eq!(s.rev, 1);
        let c=s.run("inspect",&json!({"topic":"design","query":{"op":"refine","change":{"stop":["5kHz","40dB"]},"budget":{"candidates":1}}})).unwrap();
        assert_ne!(c["best"], id);
        assert!(s.run("eval", &json!({"design":id,"base":1})).is_err());
        let r = s
            .run(
                "eval",
                &json!({"design":c["best"],"base":1,"branch":"stricter"}),
            )
            .unwrap();
        assert_eq!(r["rev"], 1);
        s.run(
            "tx",
            &json!({"action":"checkout","tag":"stricter","base":1}),
        )
        .unwrap();
        assert_ne!(src, s.snapshot().unwrap().code);
        s.run("tx", &json!({"action":"undo","base":2})).unwrap();
        assert_eq!(src, s.snapshot().unwrap().code);
    }
}
