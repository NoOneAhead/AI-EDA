#[cfg(test)]
mod acceptance;
mod assembly;
mod bridge;
mod catalog;
mod check;
mod cleanup;
mod components;
mod constraints;
mod design;
mod edit;
mod electric;
mod engine;
mod erc;
mod experiment;
mod explore;
mod fab;
mod fill;
mod footprint;
mod hdi;
mod job;
mod knowledge;
mod lang;
mod mcp;
mod mfg;
mod model;
mod modules;
mod pcb;
mod physics;
mod place;
mod quality;
mod readback;
mod route;
mod space;
mod stack;
mod supply;
mod system;
mod view;
mod zones;

use engine::Snapshot;
use model::Res;
use serde_json::{Value, json};
use std::{
    env, fs,
    io::{self, Read},
    path::Path,
    process::ExitCode,
};

const USAGE: &str = "aieda hdi FILE|JSON|- [--out NEW_DIR] | family [OP] JSON | system [OP] JSON | experiment [OP] JSON | assembly JSON | review JSON | design_job DIR JSON | manufacture FILE JSON [--out DIR] | manufacturing_verify DIR | supply JSON_OR_FILE_OR_STDIN | component JSON | design FILE.intent [JSON] | generate FILE.intent [JSON] --out NEW_DIR | designcheck DIR | field JSON | physics FILE JSON | sim FILE [JSON] | simout FILE JSON NEW_DIR | simcheck DIR | synthesize JSON | spec [analog|mcu] | catalog [list|seal MPN|MPN [FIELD]] | footprint SPEC [ROT] | erc FILE | place FILE | eval FILE | profile FILE | stack FILE | quality FILE | pcb FILE JSON | space FILE JSON | repair FILE | analyze FILE | edit FILE JSON | inspect FILE [part|net] | explore FILE [COUNT [VIA_COST_UM]] | export FILE --out NEW_DIR [--views] | verify DIR | mcp\nAppend --variant N to place, eval, inspect, physics or export to replay a candidate.";
fn cli(args: &[String]) -> Res<Value> {
    let read = |file: &str| -> Res<String> {
        let limit = if args.first().is_some_and(|v| {
            matches!(
                v.as_str(),
                "design_job" | "review" | "assembly" | "experiment" | "family" | "system"
            )
        }) {
            4 * 1024 * 1024
        } else {
            crate::lang::SOURCE_BYTES
        };
        let mut text = String::new();
        let input: Box<dyn Read> = if file == "-" {
            Box::new(io::stdin())
        } else {
            Box::new(fs::File::open(file).map_err(|e| format!("E_IO {file} {e}"))?)
        };
        input
            .take(limit as u64 + 1)
            .read_to_string(&mut text)
            .map_err(|e| format!("E_IO {file} {e}"))?;
        if text.len() > limit {
            return Err(format!("E_LIMIT input exceeds {} KiB", limit / 1024));
        }
        Ok(text)
    };
    let mut params = args.to_vec();
    let mut id = None;
    if params.first().is_some_and(|s| {
        matches!(
            s.as_str(),
            "eval" | "inspect" | "export" | "place" | "physics"
        )
    }) && let Some(i) = params
        .iter()
        .enumerate()
        .skip(2)
        .find_map(|(i, s)| (s == "--variant").then_some(i))
    {
        id = Some(
            params
                .get(i + 1)
                .and_then(|s| s.parse::<u64>().ok())
                .ok_or("E_VARIANT expected 0..7")?,
        );
        params.drain(i..i + 2);
    }
    let args = params.as_slice();
    let load = |file: &str| -> Res<Snapshot> {
        let code = read(file)?;
        let code = if let Some(n) = id {
            explore::select(&code, n)?
        } else {
            code
        };
        Snapshot::build(code, None)
    };
    let make = |file: &str, query: &str, out: Option<&str>| -> Res<Value> {
        let raw = if query.trim_start().starts_with('{') {
            query.to_owned()
        } else {
            read(query)?
        };
        let q = serde_json::from_str(&raw).map_err(|e| format!("E_QUERY {e}"))?;
        mfg::request(
            &std::rc::Rc::new(load(file)?),
            &q,
            out.map(Path::new),
            &mut mfg::Cache::default(),
        )
    };
    match args {
        [cmd, rest @ ..]
            if matches!(cmd.as_str(), "experiment" | "family" | "system")
                && (1..=2).contains(&rest.len()) =>
        {
            let arg = &rest[rest.len() - 1];
            let raw = if arg.trim_start().starts_with('{') {
                arg.clone()
            } else {
                read(arg)?
            };
            let mut q: serde_json::Value =
                serde_json::from_str(&raw).map_err(|e| format!("E_JSON {e}"))?;
            if rest.len() == 2 {
                if !q.is_object() || q.get("op").is_some_and(|v| v != &rest[0]) {
                    return Err("E_QUERY operation mismatch".into());
                }
                q["op"] = json!(rest[0]);
            }
            if cmd == "family" {
                if !q.is_object() {
                    return Err("E_FAMILY object".into());
                }
                q["schema"] = json!("family/1");
                system::run(&q)
            } else if cmd == "system" {
                if q["schema"] == "product/1" {
                    let op = q.as_object_mut().unwrap().remove("op").unwrap_or_default();
                    q = json!({"product":q,"op":op});
                }
                system::run(&q)
            } else {
                experiment::run(&q)
            }
        }
        [cmd, arg] if cmd == "assembly" => {
            let raw = if arg.trim_start().starts_with('{') {
                arg.clone()
            } else {
                read(arg)?
            };
            assembly::Session::default()
                .run(&serde_json::from_str(&raw).map_err(|e| format!("E_3D {e}"))?)
        }
        [cmd, arg] if cmd == "review" => {
            let raw = if arg.trim_start().starts_with('{') {
                arg.clone()
            } else {
                read(arg)?
            };
            job::review::api(&serde_json::from_str(&raw).map_err(|e| format!("E_REVIEW {e}"))?)
        }
        [cmd, dir, arg] if cmd == "design_job" => {
            let text = if arg.trim_start().starts_with('{') {
                arg.clone()
            } else {
                read(arg)?
            };
            job::api(
                Path::new(dir),
                &serde_json::from_str(&text).map_err(|e| format!("E_JOB {e}"))?,
            )
        }
        [cmd, file, q] if cmd == "manufacture" => make(file, q, None),
        [cmd, file, q, arg, dir] if cmd == "manufacture" && arg == "--out" => {
            make(file, q, Some(dir))
        }
        [cmd, dir] if cmd == "manufacturing_verify" => mfg::verify(Path::new(dir)),
        [cmd, arg] if cmd == "supply" => {
            let mut raw = String::new();
            if arg.trim_start().starts_with('{') {
                raw = arg.clone()
            } else {
                let r: Box<dyn Read> = if arg == "-" {
                    Box::new(io::stdin())
                } else {
                    Box::new(fs::File::open(arg).map_err(|e| format!("E_IO {e}"))?)
                };
                r.take(33554433)
                    .read_to_string(&mut raw)
                    .map_err(|e| format!("E_IO {e}"))?;
            }
            if raw.len() > 33554432 {
                return Err("E_LIMIT supply request".into());
            }
            supply::query(&serde_json::from_str(&raw).map_err(|e| format!("E_ARGUMENT {e}"))?)
        }
        [cmd, arg] if cmd == "hdi" => hdi::cli(arg, None),
        [cmd, arg, opt, path] if cmd == "hdi" && opt == "--out" => {
            hdi::cli(arg, Some(Path::new(path)))
        }
        [cmd, arg] if cmd == "component" => {
            let stdin;
            let arg = if arg == "-" {
                stdin = read("-")?;
                &stdin
            } else {
                arg
            };
            knowledge::query(&serde_json::from_str(arg).map_err(|e| format!("E_ARGUMENT {e}"))?)
        }
        [cmd, file] if cmd == "design" => design::cli(&read(file)?, "{}"),
        [cmd, file, arg] if cmd == "design" && arg == "-" => design::cli(&read(file)?, &read("-")?),
        [cmd, file, arg] if cmd == "design" => design::cli(&read(file)?, arg),
        [cmd, file, out, dir] if cmd == "generate" && out == "--out" => {
            design::save(&read(file)?, "{}", Path::new(dir))
        }
        [cmd, file, q, out, dir] if cmd == "generate" && out == "--out" => {
            let query = if q == "-" { read("-")? } else { q.clone() };
            design::save(&read(file)?, &query, Path::new(dir))
        }
        [cmd, dir] if cmd == "designcheck" => design::verify(Path::new(dir)),
        [cmd, arg] if cmd == "field" => physics::cli(None, arg),
        [cmd, file, arg] if cmd == "physics" => physics::cli(Some(&load(file)?), arg),
        [cmd, dir] if cmd == "simcheck" => electric::verify(Path::new(dir)),
        [cmd, file, query, dir] if cmd == "simout" => {
            electric::export(&read(file)?, query, Path::new(dir))
        }
        [cmd, query] if matches!(cmd.as_str(), "synthesize" | "optimize") => {
            electric::inverse(query)
        }
        [cmd, file, rest @ ..] if matches!(cmd.as_str(), "sim" | "simulate") && rest.len() <= 1 => {
            let q = rest
                .first()
                .map(|s| serde_json::from_str(s))
                .transpose()
                .map_err(|e| format!("E_QUERY {e}"))?
                .unwrap_or(Value::Null);
            Ok(electric::cli(&read(file)?, &q).unwrap_or_else(|e| electric::error(&e)))
        }
        [cmd, file, rest @ ..] if cmd == "explore" && rest.len() <= 2 => {
            let number = |i: usize, default: u64| {
                rest.get(i).map_or(Ok(default), |s| {
                    s.parse::<u64>()
                        .map_err(|_| "E_ARGUMENT expected unsigned integer")
                })
            };
            explore::search(&read(file)?, number(0, 8)?, number(1, 4000)?).map(|(report, _)| report)
        }
        [cmd, spec, rest @ ..] if cmd == "footprint" && rest.len() < 2 => {
            footprint::preview(spec, rest.first().map_or("0", String::as_str))
        }
        [cmd] if cmd == "catalog" => catalog::query("ATtiny412-SSN", None),
        [cmd, ls] if cmd == "catalog" && ls == "list" => catalog::list(),
        [cmd, seal, mpn] if cmd == "catalog" && seal == "seal" => {
            let d = catalog::load(mpn, true)?;
            Ok(json!({"status":"sealed","mpn":mpn,"sha256":d.digest}))
        }
        [cmd, mpn, rest @ ..] if cmd == "catalog" && rest.len() <= 1 => {
            catalog::query(mpn, rest.first().map(String::as_str))
        }
        [cmd, file] if cmd == "erc" => lang::erc(&read(file)?),
        [cmd, file] if cmd == "profile" => {
            let code = read(file)?;
            let start = std::time::Instant::now();
            let mut t = json!({});
            let b = lang::timed(&code, false, &mut t)?;
            let s = Snapshot {
                code,
                d: route::timed(b, None, &mut t)?,
            };
            t["total_ns"] = json!(start.elapsed().as_nanos());
            let resource = t.as_object_mut().unwrap().remove("resource");
            let seeded = t.as_object_mut().unwrap().remove("seeded_nets");
            Ok(
                json!({"status":"pass","metrics":t,"resource":resource,"seeded_nets":seeded,"result":s.summary()}),
            )
        }
        [cmd, file] if cmd == "place" => {
            let source = read(file)?;
            let b = lang::parse(&if let Some(v) = id {
                explore::select(&source, v)?
            } else {
                source
            })?;
            Ok(
                json!({"status":"placed","parts":b.parts.iter().map(|p|(&p.id,[p.center.0,p.center.1,p.rot])).collect::<std::collections::BTreeMap<_,_>>(),"erc":b.electrical.status(),"pads":b.pads.len(),"nets":b.nets.len()}),
            )
        }
        [cmd, file, edits] if cmd == "edit" => {
            let old = load(file)?;
            let new =
                old.edit(&serde_json::from_str(edits).map_err(|_| "E_EDIT expected JSON array")?)?;
            let mut v = new.summary();
            v["delta"] = new.diff(&old);
            Ok(v)
        }
        [cmd, file, arg] if cmd == "pcb" => {
            let stdin;
            let q: Value = serde_json::from_str(if arg == "-" {
                stdin = read("-")?;
                &stdin
            } else {
                arg
            })
            .map_err(|e| format!("E_QUERY {e}"))?;
            if q["commit"] == true {
                return Err("E_PCB commit requires MCP base".into());
            }
            Ok(pcb::run(&std::rc::Rc::new(load(file)?), &q)?.0)
        }
        [cmd, file, q] if cmd == "space" => space::query(
            &load(file)?,
            &serde_json::from_str(q).map_err(|e| format!("E_QUERY {e}"))?,
        ),
        [cmd, file] if cmd == "repair" => space::repair(&read(file)?, &json!({})),
        [cmd, file] if cmd == "stack" => Ok(lang::parse(&read(file)?)?.stack.report()),
        [cmd, file] if cmd == "quality" => Ok(crate::quality::classified(&load(file)?.d)),
        [cmd, file] if cmd == "analyze" => {
            let s = load(file)?;
            Ok(
                json!({"status":"pass","constraints":s.d.board.constraints.evaluate(&s.d.routes)?.1,"congestion":constraints::congestion(&s.d),"cost":s.cost()}),
            )
        }
        [cmd, file] if cmd == "eval" => Ok(load(file)?.summary()),
        [cmd, file, rest @ ..] if cmd == "inspect" && rest.len() < 2 => {
            load(file)?.inspect(rest.first().map(String::as_str))
        }
        [cmd, file, flag, dir, rest @ ..]
            if (cmd == "eval" || cmd == "export")
                && flag == "--out"
                && (rest.is_empty() || rest == ["--views"]) =>
        {
            let s = load(file)?;
            fab::export(&s.d, &s.code, Path::new(dir), !rest.is_empty())
        }
        [cmd, dir] if cmd == "verify" => fab::verify_dir(Path::new(dir)),
        _ => Err(USAGE.into()),
    }
}
fn main() -> ExitCode {
    let args: Vec<String> = env::args().skip(1).collect();
    match args.first().map(String::as_str) {
        None | Some("-h" | "--help" | "help") => println!("{USAGE}"),
        Some("--version" | "-V") => println!("aieda {}", env!("CARGO_PKG_VERSION")),
        Some("spec") if args.len() == 1 => print!("{}", lang::SPEC),
        Some("spec") if args.get(1).is_some_and(|s| s == "analog") && args.len() == 2 => {
            print!("{}", lang::ANALOG)
        }
        Some("spec") if args.get(1).is_some_and(|s| s == "mcu") && args.len() == 2 => {
            print!("{}", lang::MCU)
        }
        Some("mcp") if args.len() == 1 => mcp::serve(),

        _ => match cli(&args) {
            Ok(v) => {
                println!("{v}");
                if v["status"] == "fail"
                    || matches!(args.first().map(String::as_str), Some("physics" | "field"))
                        && (v.get("error").is_some() || v["status"] == "unconverged")
                {
                    return ExitCode::FAILURE;
                }
            }
            Err(e) => {
                println!("{}", edit::error(&e));
                return ExitCode::FAILURE;
            }
        },
    }
    ExitCode::SUCCESS
}
