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
        tool("eval","Compile a .board code string or patch (assignment name -> new RHS). Use batch + variant without code or patch to select a stored candidate, or variant to rebuild. After first eval pass current base revision. Invalid edits are atomic. Inspect topic=example for syntax.",
            json!({"batch":{"type":"integer","minimum":1},"variant":{"type":"integer","minimum":0,"maximum":7},"code":string,"patch":{"type":"object","additionalProperties":string},"base":base}),&[]),
        tool("inspect","Read current part/net by target, a board index, or topic=example/analog/mcu/catalog/expanded/source. Analog shows auto, 45-degree routes and pours.",
             json!({"target":string,"topic":{"enum":["example","analog","mcu","catalog","expanded","source"]}}),&[]),
        tool("tx","Save/checkpoint, undo or restore/rollback at base revision. Provide tag except for undo.",
            json!({"action":{"enum":["checkpoint","rollback","undo"]},"tag":string,"base":base}),&["action","base"]),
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
            "eval" => &["code", "patch", "base", "variant", "batch"],
            "erc" => &["base", "code", "patch"],
            "explore" => &["code", "count", "via_cost_um", "base"],
            "inspect" => &["target", "topic"],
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
                let pick = args.get("variant").is_some();
                let by_batch = args.get("batch").is_some();
                if by_batch && (!pick || args.get("code").is_some() || args.get("patch").is_some())
                {
                    return Err("E_ARGUMENT batch requires variant without code or patch".into());
                }
                let code = match (args.get("code"), args.get("patch")) {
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
                    && let Some(old) = self.current.as_ref()
                    && old.code == code
                {
                    return Ok(json!({"rev":self.rev,"status":"unchanged"}));
                }
                let hit = cached.is_some();
                let next = match cached {
                    Some(d) => Snapshot { code, d },
                    None => {
                        Snapshot::build(code, if pick { None } else { self.current.as_deref() })?
                    }
                };
                let mut report = next.summary();
                if hit {
                    report["from_explore"] = json!(true)
                }
                if let Some(prev) = self.current.as_ref() {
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
                self.previous = self.current.replace(Rc::new(next));
                self.rev += 1;
                report
            }
            "inspect" => {
                if args.get("topic").is_some() {
                    if args.get("target").is_some() {
                        return Err("E_ARGUMENT topic or target".into());
                    }
                    match text(args, "topic")? {
                        "mcu" => json!({"code":lang::MCU}),
                        "catalog" => crate::catalog::describe(),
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
                    "rollback" => {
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
                let result = self.run(name, &params["arguments"]);
                let is_err =
                    result.is_err() || result.as_ref().is_ok_and(|v| v["status"] == "fail");
                let content =
                    result.unwrap_or_else(|e| json!({"status":"error","rev":self.rev,"error":e}));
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
        let reply = match serde_json::from_str::<Value>(&line) {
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
