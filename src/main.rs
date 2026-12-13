mod check;
mod engine;
mod fab;
mod lang;
mod mcp;
mod model;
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

const USAGE: &str = "aieda spec | eval FILE | inspect FILE [part|net] | export FILE --out NEW_DIR [--views] | verify DIR | mcp";
fn cli(args: &[String]) -> Res<Value> {
    let load = |file: &str| -> Res<Snapshot> {
        let code = if file == "-" {
            let mut text = String::new();
            io::stdin()
                .take(131073)
                .read_to_string(&mut text)
                .map_err(|e| e.to_string())?;
            text
        } else {
            fs::read_to_string(file).map_err(|e| format!("E_IO {file} {e}"))?
        };
        Snapshot::build(code, None)
    };
    match args {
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
        Some("spec") => print!("{}", lang::SPEC),
        Some("mcp") if args.len() == 1 => mcp::serve(),

        _ => match cli(&args) {
            Ok(v) => println!("{v}"),
            Err(e) => {
                println!("{}", json!({"status":"error","error":e}));
                return ExitCode::FAILURE;
            }
        },
    }
    ExitCode::SUCCESS
}
