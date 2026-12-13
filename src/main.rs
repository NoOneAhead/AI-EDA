mod catalog;
mod check;
mod engine;
mod erc;
mod explore;
mod fab;
mod fill;
mod footprint;
mod lang;
mod mcp;
mod model;
mod modules;
mod place;
mod readback;
mod route;
mod view;

use engine::Snapshot;
use model::Res;
use serde_json::{Value, json};
use std::{
    env, fs,
    io::{self, Read},
    path::Path,
    process::ExitCode,
};

const USAGE: &str = "aieda spec [analog|mcu] | catalog | erc FILE | eval FILE | inspect FILE [part|net] | explore FILE [COUNT [VIA_COST_UM]] | export FILE --out NEW_DIR [--views] | verify DIR | mcp\nAppend --variant N to eval, inspect or export to replay a candidate.";
fn cli(args: &[String]) -> Res<Value> {
    let read = |file: &str| -> Res<String> {
        let mut text = String::new();
        let input: Box<dyn Read> = if file == "-" {
            Box::new(io::stdin())
        } else {
            Box::new(fs::File::open(file).map_err(|e| format!("E_IO {file} {e}"))?)
        };
        input
            .take(131073)
            .read_to_string(&mut text)
            .map_err(|e| format!("E_IO {file} {e}"))?;
        if text.len() > 131072 {
            return Err("E_LIMIT source exceeds 128 KiB".into());
        }
        Ok(text)
    };
    let mut params = args.to_vec();
    let mut id = None;
    if params
        .first()
        .is_some_and(|s| matches!(s.as_str(), "eval" | "inspect" | "export"))
        && let Some(i) = params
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
    match args {
        [cmd, file, rest @ ..] if cmd == "explore" && rest.len() <= 2 => {
            let number = |i: usize, default: u64| {
                rest.get(i).map_or(Ok(default), |s| {
                    s.parse::<u64>()
                        .map_err(|_| "E_ARGUMENT expected unsigned integer")
                })
            };
            explore::search(&read(file)?, number(0, 8)?, number(1, 4000)?).map(|(report, _)| report)
        }
        [cmd] if cmd == "catalog" => Ok(catalog::describe()),
        [cmd, file] if cmd == "erc" => lang::erc(&read(file)?),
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
                if v["status"] == "fail" {
                    return ExitCode::FAILURE;
                }
            }
            Err(e) => {
                println!("{}", json!({"status":"error","error":e}));
                return ExitCode::FAILURE;
            }
        },
    }
    ExitCode::SUCCESS
}
