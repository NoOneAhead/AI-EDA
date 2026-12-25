//! Layered HDI domain. All lengths in integer micrometres. A barrel never means ALL.
mod accuracy;
mod analog;
mod arrange;
mod assembly;
mod bga;
pub(crate) mod board;
mod brief;
mod buck;
mod bundle;
mod can485;
mod carrier;
mod clock;
mod commercial;
mod ddr;
mod dft;
mod eco;
mod ether;
mod fabrication;
mod flare;
mod fpga;
mod interconnect;
mod pair;
mod phase;
mod portfolio;
mod preview;
mod revision;
mod rules;
mod schema;
mod session;
mod sheet;
mod spread;
mod usb;
mod usb_repair;
pub(crate) mod wire;
pub use session::Session;
pub(crate) mod cam;
mod physics;
mod route;
pub(crate) mod stack;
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
// Resolve the computed excitation to a stable wire representation before
// solving. The compatibility parser may shift a decimal by one ULP. Keep
// measured inputs, operating points, limits and all residual tests intact.
fn persisted_excitation(value: f64) -> Res<f64> {
    require(
        value.is_finite() && value > 0.,
        "invalid computed excitation",
    )?;
    let bits = value.to_bits();
    for delta in 0..=4 {
        for b in [bits.saturating_add(delta), bits.saturating_sub(delta)] {
            let w = f64::from_bits(b);
            if w.is_finite()
                && w > 0.
                && serde_json::from_str::<f64>(&json!(w).to_string())
                    .is_ok_and(|saved| saved.to_bits() == b)
            {
                return Ok(w);
            }
        }
    }
    Err("E_HDI unstable computed excitation".into())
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
fn body_dim(n: i32) -> bool {
    (2..=120000).contains(&n) && n % 2 == 0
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
    let mut v: Value = serde_json::from_str(&s).map_err(|e| e.to_string())?;
    let extra = p.join("parts23.json");
    if extra.exists() || p.join("parts23.sha256").exists() {
        let raw = fs::read_to_string(extra).map_err(|e| e.to_string())?;
        require(
            hash(&raw)
                == fs::read_to_string(p.join("parts23.sha256"))
                    .unwrap_or_default()
                    .trim(),
            "extension digest",
        )?;
        let more: Map<String, Value> = serde_json::from_str(&raw).map_err(|e| e.to_string())?;
        for (k, data) in more {
            require(v["entries"][&k].is_null(), "duplicate entry")?;
            v["entries"][k] = data
        }
    }
    revision::load(&p, &mut v)?;
    Ok(v)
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
        &wire::decode(&s, false).map_err(|e| format!("E_ARGUMENT {e}"))?,
        out,
    )
}
pub fn query(q: &Value, out: Option<&Path>) -> V {
    if q.get("bus_domains").is_some() {
        require(
            q["op"] == "solve" && q["solver"] == "bus",
            "bus_domains needs op=solve and solver=bus",
        )?;
    }
    let op = q["op"].as_str().unwrap_or("solve");
    if op == "schema" {
        require(out.is_none(), "read-only schema")?;
        return schema::query(q);
    }
    if op == "certified_catalog" {
        require(out.is_none(), "read-only certified catalog")?;
        return commercial::certified_catalog(q);
    }
    if op == "commercial_export" {
        require(out.is_none(), "commercial_export writes inside package")?;
        return commercial::commercial_export(q);
    }
    if op == "import_local_part" {
        require(out.is_none(), "import_local_part writes to workspace_dir")?;
        return commercial::import_local_part(q);
    }
    if op == "module_catalog" {
        require(out.is_none(), "read-only module catalog")?;
        return brief::modules::catalog::query(q);
    }
    if op == "rmii_port" {
        require(out.is_none(), "use fabrication_review for RMII CAM")?;
        return ether::phy::run(q);
    }
    if op == "stack_search" {
        return bundle::lamination::run(q, out);
    }
    if op == "thermal_spread" {
        require(out.is_none(), "thermal candidate only")?;
        return carrier::thermal_repair::spread::run(q);
    }
    if op == "heat_branch" {
        require(out.is_none(), "thermal candidate only")?;
        return carrier::heat_branch::run(q);
    }
    if op == "mcu_supply_trials" {
        require(out.is_none(), "supply trials cannot write CAM")?;
        return carrier::supply::fit::request(q);
    }
    if op == "mcu_carrier" {
        return carrier::run(q, out);
    }
    if op == "review_replay" {
        return bundle::branch::replay(q, out);
    }
    if op == "route_eco" {
        require(out.is_none(), "ECO preview cannot write CAM")?;
        return eco::run(q);
    }
    if op == "link_optimize" {
        require(out.is_none(), "optimization cannot write CAM")?;
        return pair::link::tune::run(q);
    }
    if op == "phase_bridge" {
        require(out.is_none(), "offline circuit review only")?;
        return phase::run(q);
    }
    if op == "ether_controller" {
        require(
            out.is_none(),
            "requires independent route and electrical review",
        )?;
        return ether::run(q);
    }
    if op == "ddr_explore" {
        require(out.is_none(), "exploration cannot write CAM")?;
        return ddr::explore::run(q);
    }
    if op == "bus_audit" {
        require(out.is_none(), "bus audit has no CAM")?;
        return physics::bus::run(q);
    }
    if op == "buck_layout" {
        return buck::run(q, out);
    }
    if op == "interconnect" || op == "system_brief" {
        return interconnect::run(q, out);
    }
    if op == "schematic_review" {
        return sheet::run(q, out);
    }
    if op == "precision_review" {
        require(out.is_none(), "precision audit only")?;
        return accuracy::run(q);
    }
    if op == "copper_spread" {
        require(out.is_none(), "requires independent CAM review")?;
        return flare::run(q);
    }
    if op == "usb_repair" {
        require(out.is_none(), "USB repair candidate only")?;
        return usb_repair::run(q);
    }
    if op == "review_package" || op == "hardware_project" {
        return bundle::run(q, out);
    }
    if op == "hardware_brief" {
        return brief::run(q, out);
    }
    if op == "route_portfolio" {
        require(
            out.is_none()
                && q.as_object().is_some_and(|v| {
                    v.keys()
                        .all(|k| matches!(k.as_str(), "op" | "policy" | "board" | "detail"))
                })
                && q.get("detail").is_none_or(Value::is_boolean),
            "portfolio fields or direct CAM",
        )?;
        let lib = library()?;
        let board = Board::compile(parse(&q["board"])?, &lib)?;
        return portfolio::search(&board, &lib, &q["policy"], q["detail"] == true);
    }
    if op == "clock_margin" {
        require(out.is_none(), "use fabrication_review for CAM")?;
        return clock::run(q);
    }
    if op == "conductor_drop" {
        require(out.is_none(), "contact analysis has no CAM")?;
        return physics::rail::contact::run(q);
    }
    if op == "rail_envelope" {
        require(out.is_none(), "rail_envelope has no CAM")?;
        return physics::rail::envelope::run(q);
    }
    if op == "bga_controller" {
        return bga::run(q, out);
    }
    if op == "ddr_controller" {
        require(
            out.is_none(),
            "DDR controller requires cold route review before export",
        )?;
        return ddr::run(q);
    }
    if op == "heat_spread" {
        require(out.is_none(), "thermal exploration cannot write CAM")?;
        return spread::run(q);
    }
    if matches!(op, "analog_capture" | "sensor_interface") {
        return analog::run(q, out);
    }
    if op == "fabrication_review" {
        return fabrication::run(q, out);
    }
    if op == "control_header" {
        require(out.is_none(), "control header is a candidate search")?;
        return carrier::control_route::run(q);
    }
    if op == "power_access" {
        return dft::run(q, out);
    }
    if op == "fpga_carrier" {
        return fpga::run(q, out);
    }
    if op == "can485_design" {
        return can485::run(q, out);
    }
    if op == "rail_audit" {
        require(out.is_none(), "audit cannot write CAM")?;
        return physics::rail::run(q);
    }
    if op == "usb_uart" {
        return usb::run(q, out);
    }
    if q.get("link").is_some() || q["solver"] == "link" {
        require(matches!(op, "solve" | "check"), "link needs solve/check")?;
    }
    if op == "mcu_brief" {
        return crate::design::mcu_brief::run(q, out);
    }
    if op == "mcu_design" {
        return crate::design::mcu_extensions::run(q, out);
    }
    if op == "passive_brief" {
        return crate::design::brief::run(q, out);
    }
    if op == "passive_design" {
        return crate::design::passive::run(q, out);
    }
    if op == "repair" && q.get("board").is_some() && q.get("state").is_some() {
        return Err("E_CONFLICT repair requires either board or state".into());
    }
    if !(op == "repair" && q.get("board").is_some())
        && crate::physics::copper::pulse::handles(op, q)
    {
        if out.is_some() {
            return Err("E_OUTPUT use power_board for CAM".into());
        }
        return crate::physics::copper::pulse::run(q);
    }
    if matches!(
        op,
        "power_board" | "power_optimize" | "conductor" | "switching" | "power_model"
    ) {
        return crate::physics::copper::run(q, out);
    }
    if op == "patch" {
        let result = session::patch(q, &q["previous"], out)?;
        return Ok(if q["detail"] == true {
            result
        } else {
            session::compact(&result, false)
        });
    }
    require(
        out.is_none() || matches!(op, "solve" | "compare" | "repair" | "optimize"),
        "output only for routed boards",
    )?;
    if op == "arrange" {
        return arrange::arrange(q);
    }
    if op == "project" {
        return crate::bridge::project(q);
    }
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
        let layers: usize = q.get("layers").map(parse).transpose()?.unwrap_or(4);
        require(matches!(layers, 2 | 4 | 6 | 8 | 10 | 12), "map layers")?;
        return Ok(json!(part.map(&lib, layers, false)?.1));
    }
    let d: Deck = parse(&q["board"])?;
    let b = Board::compile(d, &lib)?;
    if q.get("link").is_some() || q["solver"] == "link" {
        require(
            matches!(op, "solve" | "check") && !b.d.coupled.is_empty(),
            "link needs solve/check and declared pairs",
        )?;
    }
    if matches!(op, "solve" | "compare" | "optimize" | "repair")
        && b.d
            .coupled
            .iter()
            .any(|c| c.max_stub_um.is_some() || c.via_pitch_um.is_some())
    {
        require(
            q["solver"] == "link"
                || (matches!(q["solver"].as_str(), Some("bus" | "mixed")) && op == "solve"),
            "stub or via spread routing needs solver=link or bus",
        )?;
    }
    if let Some(link) = q.get("link") {
        pair::link::validate(link, b.proc.etch, b.d.coupled.len())?;
    }
    if op == "check" {
        let r: Vec<Run> = parse(&q["routes"])?;
        let open = b.verify(&r)?;
        let mut result = json!({"ok":open.is_empty(),"open":open,"coupled":pair::review(&b,&r)?,"geometry_drc":true,"qualified":false});
        if b.d.rules.power.is_some() && b.d.rules.width_um.keys().all(|k| !open.contains(k)) {
            result["power_paths"] = route::power_audit(&b, &r)?;
        }
        if q.get("link").is_some() {
            result["link"] = pair::link::audit(&b, &r, q, &open)?;
            result["ok"] = result["link"]["ok"].clone();
        }
        return Ok(result);
    }
    if op == "section" {
        let mut section = q["section"].clone();
        let net = q["net"].as_str().ok_or("E_NET")?;
        let c =
            b.d.coupled
                .iter()
                .find(|p| p.nets.iter().any(|k| k == net))
                .ok_or("E_PAIR")?;
        let l = q["layer"].as_u64().ok_or("E_LAYER")? as usize;
        require(
            (l == 1 || l == b.n())
                && section.is_object()
                && section["er"].is_number()
                && q["basis"].as_str().is_some_and(|k| !k.is_empty()),
            "material and outer layer",
        )?;
        let reference = b.reference(&b.d.ground, l).unwrap_or(c.reference);
        let a = l.min(reference);
        let z = l.max(reference);
        require(
            (a + 1..z).all(|i| !b.d.planes.contains_key(&i)),
            "intervening plane",
        )?;
        section["height_um"] = json!(
            b.d.dielectric[a - 1..z - 1].iter().sum::<i32>()
                + b.d.copper[a..z - 1].iter().sum::<i32>()
        );
        section["copper_um"] = json!(b.d.copper[l - 1]);
        section["width_um"] = json!(b.width(net));
        section["gap_um"] = json!(c.pitch - b.width(net));
        section["min_width_um"] = json!(b.d.line);
        section["min_gap_um"] = json!(b.d.gap);
        let mut r = crate::bridge::section(section)?;
        r["scope"] =
            json!("uniform reference cross-section, no transitions or protocol qualification");
        r["basis"] = q["basis"].clone();
        return Ok(r);
    }
    if op == "process" {
        let v: Via = parse(&q["via"])?;
        b.validate(&v)?;
        return Ok(physics::barrel(&b, &v));
    }
    require(
        matches!(op, "solve" | "compare" | "repair" | "optimize"),
        "operation",
    )?;
    let mut v = route::execute(q, b, &lib, out)?;
    if q["detail"] == true {
        v["revision"] = json!(session::digest(&v))
    }
    Ok(v)
}

pub(crate) fn physical(q: &Value) -> Res<crate::engine::Snapshot> {
    require(
        q.get("reinforce").is_none(),
        "reinforce declared on board source only",
    )?;
    let lib = library()?;
    let board = Board::compile(parse(&q["board"])?, &lib)?;
    let r = route::execute(
        &json!({"op":"solve","solver":q["solver"],"detail":true}),
        Board::compile(board.d.clone(), &lib)?,
        &lib,
        None,
    )?;
    require(r["ok"] == true, "open HDI copper")?;
    let runs: Vec<Run> = parse(&r["routes"])?;
    crate::physics::copper::from_hdi(&board, &runs)
}

#[cfg(test)]
#[test]
fn repair_dispatch_requires_a_single_domain() {
    let a = json!({"op":"repair","state":{},"transaction":{"base":"outdated"}});
    assert_eq!(query(&a, None).unwrap_err(), "E_CONFLICT branch");
    let mut other = a;
    other["board"] = json!({});
    assert!(
        query(&other, None)
            .unwrap_err()
            .starts_with("E_CONFLICT repair")
    );
    other.as_object_mut().unwrap().remove("state");
    assert!(query(&other, None).unwrap_err().starts_with("E_HDI_INPUT"));
}
