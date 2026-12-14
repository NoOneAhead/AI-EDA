//! Layered HDI domain. All lengths in integer micrometres. A barrel never means ALL.
mod board;
mod cam;
mod physics;
mod route;
mod stack;
use crate::{
    fab::hash,
    model::{Pt, Res, Shape},
};
use board::*;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use stack::*;
use std::{
    collections::{BTreeMap as Map, BTreeSet as Set},
    fs,
    path::Path,
    time::Instant,
};

type V = Res<Value>;
fn parse<T: serde::de::DeserializeOwned>(v: &Value) -> Res<T> {
    T::deserialize(v).map_err(|e| format!("E_HDI_INPUT {e}"))
}
fn require(ok: bool, msg: &str) -> Res<()> {
    if ok {
        Ok(())
    } else {
        Err(format!("E_HDI {msg}"))
    }
}
fn ident(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= 80
        && s.bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"_-+./".contains(&c))
}
fn between(n: i32) -> bool {
    (2..=30000).contains(&n) && n % 2 == 0
}
fn library() -> V {
    let p = crate::catalog::root()?.join("hdi");
    let s = fs::read_to_string(p.join("index.json")).map_err(|e| format!("E_HDI_LIB {e}"))?;
    require(
        fs::read_to_string(p.join("index.sha256"))
            .unwrap_or_default()
            .trim()
            == hash(&s),
        "digest",
    )?;
    serde_json::from_str(&s).map_err(|e| e.to_string())
}
pub fn cli(arg: &str, out: Option<&Path>) -> V {
    use std::io::Read;
    let s = if arg == "-" {
        let mut s = String::new();
        std::io::stdin()
            .take(33554433)
            .read_to_string(&mut s)
            .map_err(|e| e.to_string())?;
        s
    } else if arg.trim_start().starts_with('{') {
        arg.into()
    } else {
        fs::read_to_string(arg).map_err(|e| format!("E_IO {e}"))?
    };
    require(s.len() <= 33554432, "input limit")?;
    query(
        &serde_json::from_str(&s).map_err(|e| format!("E_ARGUMENT {e}"))?,
        out,
    )
}
pub fn query(q: &Value, out: Option<&Path>) -> V {
    let op = q["op"].as_str().unwrap_or("solve");
    require(
        out.is_none() || matches!(op, "solve" | "compare" | "repair"),
        "output only for routed boards",
    )?;
    if op == "capacity" {
        let [pitch, pad, w, g]: [i32; 4] = parse(&q["um"])?;
        require(
            [pitch, pad, w, g]
                .into_iter()
                .all(|i| (1..=30000).contains(&i)),
            "dimensions",
        )?;
        let space = pitch - pad;
        return Ok(
            json!({"gap_um":space,"lanes":(space-g).max(0)/(w+g),"margin_um":space-w-2*g,"local":space>=w+2*g,"global":"unknown","qualified":false}),
        );
    }
    let lib = library()?;
    if op == "inspect" {
        let k = q["id"].as_str().ok_or("E_ID")?;
        let v = &lib["entries"][k];
        require(v.is_object(), "unknown id")?;
        return Ok(v.clone());
    }
    if op == "map" {
        let part: Part = parse(&q["part"])?;
        return Ok(json!(part.map(&lib, 4, false)?.1));
    }
    let d: Deck = parse(&q["board"])?;
    let b = Board::compile(d, &lib)?;
    if op == "check" {
        let r: Vec<Run> = parse(&q["routes"])?;
        let open = b.verify(&r)?;
        return Ok(json!({"ok":open.is_empty(),"open":open,"geometry_drc":true,"qualified":false}));
    }
    if op == "process" {
        let v: Via = parse(&q["via"])?;
        b.validate(&v)?;
        return Ok(physics::barrel(&b, &v));
    }
    require(matches!(op, "solve" | "compare" | "repair"), "operation")?;
    route::execute(q, b, &lib, out)
}
