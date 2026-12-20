//! Product compiler and offline system checks. The generated DSL remains the PCB source.
use crate::{catalog, model::Res};
use serde_json::{Value as V, json};
use std::{
    collections::{BTreeMap as Map, BTreeSet as Set},
    fs,
};
mod board;
mod cluster;
mod family;
pub(crate) mod hierarchy;
mod resources;
mod revisions;
fn list(v: &V) -> &[V] {
    v.as_array().map(Vec::as_slice).unwrap_or(&[])
}
fn s(v: &V) -> &str {
    v.as_str().unwrap_or("")
}
fn num(v: &V) -> f64 {
    v.as_f64().unwrap_or(0.)
}
fn ensure(b: bool, why: &str) -> Res<()> {
    if b {
        Ok(())
    } else {
        Err(format!("E_SYSTEM {why}"))
    }
}
fn err(e: impl std::fmt::Display) -> String {
    format!("E_SYSTEM {e}")
}
mod adc;
pub(crate) mod budget;
mod checks;
mod delivery;
mod graph;
mod lab;
mod validate;

pub(crate) fn sealed(name: &str) -> Res<V> {
    sealed_record(name).map(|(record, _)| record)
}
pub(crate) fn sealed_record(name: &str) -> Res<(V, String)> {
    let path = catalog::root()?.join("system").join(format!("{name}.json"));
    let raw = fs::read_to_string(&path).map_err(err)?;
    let digest = crate::fab::hash(&raw);
    ensure(
        digest
            == fs::read_to_string(path.with_extension("sha256"))
                .map_err(err)?
                .trim(),
        "model digest",
    )?;
    Ok((serde_json::from_str(&raw).map_err(err)?, digest))
}
fn numeric(x: &V, low: f64, high: f64) -> bool {
    x.as_f64().is_some_and(|f| f >= low && f <= high)
}
fn validate(p: &V) -> Res<usize> {
    ensure(p["schema"] == "product/1", "product/1 required")?;
    let n = p["channels"]
        .as_u64()
        .filter(|n| (1..=8).contains(n))
        .ok_or("E_SYSTEM channels 1..8")? as usize;
    ensure(
        !s(&p["id"]).is_empty() && s(&p["id"]).len() <= 80,
        "product identity",
    )?;
    for field in p.as_object().unwrap().keys() {
        ensure(
            matches!(
                field.as_str(),
                "id" | "schema"
                    | "channels"
                    | "objective"
                    | "max_mm"
                    | "layers"
                    | "vin_v"
                    | "rail_v"
                    | "adc"
                    | "bits"
                    | "sps"
                    | "input"
                    | "limits"
                    | "required"
                    | "allow"
                    | "bus"
                    | "process"
                    | "reserve"
                    | "timing"
            ),
            "unexpected product field",
        )?
    }
    ensure(
        list(&p["max_mm"]).len() == 2 && list(&p["max_mm"]).iter().all(|x| numeric(x, 40., 150.)),
        "outline",
    )?;
    ensure(
        numeric(&p["sps"], 1., 1e6) && p["sps"].as_u64().is_some(),
        "sample rate",
    )?;
    ensure(
        matches!(s(&p["objective"]), "margin" | "economy"),
        "objective",
    )?;
    let b = &p["bus"];
    for k in [
        "scans",
        "payload_bytes",
        "header_bytes",
        "crc_bytes",
        "external_terminations",
    ] {
        ensure(b[k].as_u64().is_some_and(|x| x <= 4096), "frame count")?
    }
    ensure(
        num(&b["scans"]) > 0.
            && num(&b["payload_bytes"]) >= 2.
            && numeric(&b["turnaround_us"], 0., 1e6),
        "frame",
    )?;
    let a = &p["allow"];
    ensure(
        (1..=16).contains(&list(&a["baud"]).len())
            && list(&a["baud"]).iter().all(|x| numeric(x, 1000., 1e7))
            && list(&a["transceiver"]).len() <= 12,
        "baud or transceiver budget",
    )?;
    for k in ["gain", "cutoff_hz", "bias_v"] {
        let pair = list(&p["limits"][k]);
        ensure(
            pair.len() == 2 && pair.iter().all(V::is_number) && num(&pair[0]) < num(&pair[1]),
            "ordered analog limits",
        )?
    }
    for k in [
        "pass_hz",
        "pass_db",
        "nyquist_db",
        "settle_lsb",
        "total_mv",
        "bus_fraction",
        "input_w",
        "rise_k",
    ] {
        ensure(numeric(&p["limits"][k], 1e-9, 1e7), "positive budget")?
    }
    ensure(
        numeric(&p["limits"]["ambient_c"], -40., 85.) && num(&p["limits"]["bus_fraction"]) <= 1.,
        "ambient or fraction",
    )?;
    Ok(n)
}
fn eligibility(p: &V) -> Vec<String> {
    let mut v = vec![];
    let mut need = |ok: bool, k: &str| {
        if !ok {
            v.push(k.to_string())
        }
    };
    need(
        num(&p["vin_v"]) == 5. && num(&p["rail_v"]) == 3.3,
        "input conversion, transient, fault and thermal envelope",
    );
    need(
        p["adc"] == "internal"
            && p["bits"] == 12
            && list(&p["allow"]["mcu"]).contains(&json!("STM32F103C8T6")),
        "LQFP48 ADC profile",
    );
    need(
        list(&p["allow"]["clock"]).contains(&json!("HSI"))
            && list(&p["layers"]).contains(&json!(4)),
        "clock or stack",
    );
    need(
        list(&p["allow"]["transceiver"])
            .iter()
            .any(|x| matches!(s(x), "THVD1410DR" | "THVD1450DR")),
        "RS485 part unavailable",
    );
    need(
        p["process"]
            == json!({"width_mm":0.2,"gap_mm":0.2,"via_mm":0.6,"drill_mm":0.3,"mount_diameter_mm":3.2}),
        "unqualified process",
    );
    need(
        p["input"]["kind"] == "voltage"
            && numeric(&p["input"]["bias_v"], 0., 5.)
            && numeric(&p["input"]["peak_v"], 1e-6, 10.)
            && numeric(&p["input"]["source_ohm"], 0., 1e6),
        "front end ranges, current shunt, protection and compliance",
    );
    let required = "independent shared_bias protection anti_alias periodic_scan RS485 SWD reset clock power_led run_led mounts test case fixture";
    need(
        p["required"].is_array()
            && required
                .split_whitespace()
                .all(|x| list(&p["required"]).iter().any(|z| z == x)),
        "incomplete required functions",
    );
    for f in list(&p["required"]) {
        need(
            required.split_whitespace().any(|x| f == x),
            &format!("unqualified function {f}"),
        )
    }
    v
}
fn defaults(p: &V, n: usize, fw: &V) -> V {
    json!({"cycles":13.5,"driver_ohm":50.,"pin_pf":37.,"filter_nf":10.,"vdda_v":3.3,"bias_ref_v":3.3,"discard_first":false,"shared_drop_v":0.003,"capacity_a":0.5,"theta_k_w":150.,"level_v":3.3,"termination":if p["bus"]["role"]=="end"{1}else{0},"direction":true,"order":(0..n).collect::<Vec<_>>(),"reference":"VDDA","pins":fw["pins"],"dma":fw["dma1"],"decoupling":true,"return_path":true,"coupling_clear":true,"probe_access":true,"case_clear":true,"stock":null,"firmware":fw["pins"],"hold_extra_v":0.,"settle_available_ms":100.})
}
fn patch(base: &V, changes: &V, n: usize) -> Res<V> {
    let mut v = base.clone();
    if !changes.is_null() {
        for (k, x) in changes.as_object().ok_or("E_SYSTEM state object")? {
            let b = base.get(k);
            let ok = match k.as_str() {
                "stimuli" => list(x).len() == n && list(x).iter().all(|x| numeric(x, -20., 20.)),
                "order" => x.is_array(),
                "stock" => x.is_boolean() || x.is_null(),
                "pins" | "dma" | "firmware" => x.is_object() && x.as_object().unwrap().len() <= 80,
                "reference" => x.is_string(),
                "vdda_v" | "bias_ref_v" => numeric(x, 0.1, 10.),
                "pin_pf" | "filter_nf" | "cycles" => numeric(x, 0.001, 1e6),
                _ if b.is_some_and(V::is_boolean) => x.is_boolean(),
                _ => b.is_some_and(V::is_number) && numeric(x, 0., 1e7),
            };
            ensure(ok, &format!("invalid state.{k}"))?;
            v[k] = x.clone();
        }
    }
    Ok(v)
}
fn analyze(p: &V, fw: &V, arch: &V, state: &V, spec: &V) -> Res<V> {
    let adc = adc::calculate(p, state, spec, fw)?;
    let power = budget::power(p, state);
    let link = &arch["selected"]["link"];
    let findings = checks::run(p, fw, state, &adc, &power, link);
    Ok(
        json!({"adc":adc,"power":power,"link":link,"violations":findings,"pass":findings.is_empty()}),
    )
}
#[derive(Default)]
pub struct Session {
    prior: Option<std::rc::Rc<crate::engine::Snapshot>>,
    revisions: revisions::History,
}
pub fn run(q: &V) -> Res<V> {
    Session::default().run(q)
}
impl Session {
    pub fn run(&mut self, q: &V) -> Res<V> {
        if q["schema"] == "family/1" || q["op"] == "migrate" {
            return family::dispatch(q, self);
        }
        let p = if q["schema"] == "product/1" {
            q
        } else {
            &q["product"]
        };
        let op = if q["op"].is_null() {
            "inspect"
        } else {
            s(&q["op"])
        };
        ensure(
            matches!(
                op,
                "create"
                    | "decompose"
                    | "inspect"
                    | "synthesize"
                    | "connect"
                    | "allocate"
                    | "budget"
                    | "solve"
                    | "verify"
                    | "diagnose"
                    | "optimize"
                    | "repair"
                    | "export"
            ),
            "operation",
        )?;
        let start = std::time::Instant::now();
        let n = validate(p)?;
        if let Some(t) = p.get("timing") {
            ensure(
                t.is_object()
                    && t.get("min_track_us").is_none_or(|v| numeric(v, 0., 1000.))
                    && t.get("expected_v").is_none_or(V::is_array),
                "timing",
            )?
        }
        let id = crate::fab::hash(&p.to_string());
        let gaps = eligibility(p);
        if !gaps.is_empty() {
            return Ok(
                json!({"status":"blocked","product_hash":id,"gaps":gaps,"hardware_verified":false,"source":null}),
            );
        }
        let spec = sealed("f103")?;
        let arch = budget::architecture(p)?;
        let mut selected = p.clone();
        selected["max_mm"] = arch["selected"]["mm"].clone();
        let t = start.elapsed().as_micros() as u64;
        let mut fw = match resources::allocate(p, n) {
            Ok(x) => x,
            Err(e) => {
                return Ok(
                    json!({"status":"blocked","resource_conflict":e,"product_hash":id,"hardware_verified":false}),
                );
            }
        };
        let ta = start.elapsed().as_micros() as u64;
        let mut base = defaults(p, n, &fw);
        adc::schedule(p, &fw, &mut base, &spec)?;
        let state = patch(&base, &q["state"], n)?;
        let analysis = analyze(p, &fw, &arch, &state, &spec)?;
        let te = start.elapsed().as_micros() as u64;
        fw["clock"]["arr"] = json!((8e6 / num(&p["sps"])).round() - 1.);
        fw["sampling"] = json!({"cycles":state["cycles"],"order":state["order"],"discard_first":state["discard_first"],"sps":p["sps"],"scan_us":analysis["adc"]["scan_us"]});
        fw["communication"] = analysis["link"].clone();
        let trial = q
            .get("trial")
            .map(|v| v.as_u64().filter(|n| *n < 32).ok_or("E_SYSTEM trial"))
            .transpose()?
            .unwrap_or(0) as usize;
        let link = s(&analysis["link"]["device"]);
        let net = board::compose(&selected, &fw, n, link, trial)?;
        let ir = graph::build(p, &fw, &net, &analysis);
        graph::reconcile(&ir, &net)?;
        let tc = start.elapsed().as_micros() as u64;
        let mut report = json!({"schema":"system/1","version":env!("CARGO_PKG_VERSION"),"product":p,"product_hash":id,"architecture":arch,"fw":fw,"state":state,"analysis":analysis,"net":net,"ir":ir,"hardware_verified":false,"production_release":false,
 "status":if analysis["pass"]==true{"candidate"}else{"blocked"},
 "gaps":["analog noise, ADC performance at 4MHz","temperature and op amp driver assumptions","cable, EMC, surge and external nodes","loop, startup and thermal characterization","supply quotes and stock","firmware, fixture and hardware verification"]});
        if op == "repair" || op == "diagnose" {
            report["repair"] =
                checks::repair(p, &report["fw"], &arch, &state, &base, &spec, &analysis)?;
        }
        if let Some(rows) = q.get("capture") {
            report["lab"] = lab::inspect(&analysis, p, rows)?
        }
        if matches!(op, "solve" | "export" | "verify" | "optimize")
            && report["status"] == "candidate"
        {
            ensure(q["state"].is_null(), "scenario override is analysis-only")?;
            delivery::solve(q, &selected, &mut report, &mut self.prior)?;
        }
        report["time_us"] = json!({"architecture":t,"allocation":ta-t,"electrical":te-ta,"compose":tc-te,"total":start.elapsed().as_micros() as u64});
        if op == "export" && report["delivery"]["out"].is_string() {
            delivery::seal(std::path::Path::new(s(&q["out"])), &report)?
        }
        if op == "verify" && q["dir"].is_string() && report["status"] == "candidate" {
            let proof = delivery::verify(std::path::Path::new(s(&q["dir"])), &report)?;
            report["delivery"]["evidence"] = proof;
        }
        let field = s(&q["field"]);
        if !field.is_empty() {
            ensure(field.starts_with('/'), "JSON pointer")?;
            return report
                .pointer(field)
                .cloned()
                .ok_or_else(|| err("missing field"));
        }
        if q["view"] == "full" {
            return Ok(report);
        }
        let mut summary = json!({"status":report["status"],"product_hash":id,"parts":net["bom"].as_object().unwrap().len(),"nets":net["nets"].as_object().unwrap().len(),"channels":n,"area_mm":selected["max_mm"],"scan_us":analysis["adc"]["scan_us"],"sps":p["sps"],"max_error_mv":analysis["adc"]["error"]["absolute_mv"],"largest":analysis["adc"]["error"]["largest"],"peak_w":analysis["power"]["modes"]["peak"]["input_w"],"baud":analysis["link"]["baud"],"utilization":analysis["link"]["fraction"],"failures":list(&analysis["violations"]).iter().map(|x|&x["code"]).collect::<Vec<_>>(),"lab":report["lab"]["findings"],"repair":report["repair"]["status"],"delivery":report["delivery"],"hardware_verified":false,"production_release":false,"time_us":report["time_us"]});
        if let Some(old) = q.get("compare") {
            summary
                .as_object_mut()
                .unwrap()
                .retain(|k, v| k == "status" || k == "product_hash" || *v != old[k]);
        }
        Ok(summary)
    }
}
#[cfg(test)]
mod tests;
