//! Native synthesis from controller, BGA and PMIC views. Diagnostic coupons
//! are explicit projections. They never inherit a product-level verdict.
use super::*;
use assembly::{Assembly, Assignment, Book, number, port, text, verify_ports};
mod bus;
mod clock;
pub(super) mod explore;
mod hardware;
pub(super) use hardware::project;
mod place;
mod review;
mod support;
#[cfg(test)]
mod tests;
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    size_um: Pt,
    layers: usize,
    supply_v: f64,
    input_tolerance: f64,
    bus_bits: usize,
    minimum_mib: usize,
    mtps: u32,
    ck_ohm: f64,
    se_ohm: f64,
    impedance_tolerance: f64,
    max_byte_skew_ps: f64,
    debug: String,
    boot: String,
    stage: String,
    #[serde(default)]
    coupled: Vec<pair::ReturnLimit>,
    #[serde(default)]
    detail: bool,
    #[serde(default)]
    coupon: Option<String>,
    #[serde(default)]
    candidate: usize,
    #[serde(default)]
    trim_um: i32,
    #[serde(default)]
    separation_um: Option<i32>,
    #[serde(default)]
    stack: Option<String>,
    #[serde(default)]
    aligned_termination: bool,
    #[serde(default)]
    termination_exit: Option<String>,
    #[serde(default)]
    bypass_retreat_um: i32,
    #[serde(default)]
    power_tree: Option<String>,
    #[serde(default)]
    zq: Option<String>,
    #[serde(default)]
    placement_policy: Option<String>,
}
impl Request {
    fn complete(&self) -> bool {
        self.coupon.is_none()
    }
    fn terminated(&self) -> bool {
        self.complete()
            || self
                .coupon
                .as_ref()
                .is_some_and(|s| s.starts_with("terminated"))
    }
    fn stack(&self) -> &str {
        self.stack.as_deref().unwrap_or("dual_ground")
    }
    fn buffered(&self) -> bool {
        self.power_tree.as_deref() == Some("buffered")
    }
    fn strict(&self) -> bool {
        !self
            .coupon
            .as_ref()
            .is_some_and(|s| s.ends_with("_geometry"))
    }
}
fn book() -> Res<Book> {
    let mut b = Book::read("ddr", "DdrParts/1")?;
    clock::orders(&mut b)?;
    let mut bga = Book::read("bga", "BgaParts/1")?;
    for k in parse::<Vec<String>>(&b.interfaces["imports"]["bga"])? {
        let part = bga
            .parts
            .remove(&k)
            .ok_or("E_BOOK unknown imported component")?;
        require(b.parts.insert(k, part).is_none(), "duplicate import")?;
    }
    b.interfaces["headers"] = bga.interfaces["headers"].take();
    Ok(b)
}
fn requirements(r: &Request, b: &Book) -> V {
    let c = &b.interfaces;
    let d = &c["ddr"]["limits"];
    let m = &c["mpu"]["limits"];
    let p = &c["pmic"];
    clock::Clock::selected(b)?;
    let v = [
        r.supply_v * (1. - r.input_tolerance),
        r.supply_v * (1. + r.input_tolerance),
    ];
    require(
        r.op == "ddr_controller"
            && matches!(r.stage.as_str(), "place" | "netlist")
            && (-400..=400).contains(&r.trim_um)
            && r.trim_um % 100 == 0
            && (r.stage == "place" || r.trim_um == 0)
            && r.layers == 8
            && r.debug == "jtag"
            && r.boot == "uart0"
            && matches!(r.stack(), "initial" | "dual_ground" | "symmetric")
            && (!r.aligned_termination || r.terminated())
            && r.termination_exit.as_deref().is_none_or(|s| {
                r.aligned_termination
                    && r.placement_policy.is_some()
                    && matches!(s, "near" | "far" | "gap_in" | "gap_out")
            })
            && (0..=2400).contains(&r.bypass_retreat_um)
            && r.bypass_retreat_um % 400 == 0
            && (r.bypass_retreat_um == 0
                || r.placement_policy.as_deref().is_some_and(|p| p != "escape"))
            && r.placement_policy.as_deref().is_none_or(|p| {
                r.stage == "place"
                    && r.complete()
                    && matches!(p, "escape" | "distributed" | "balanced" | "fanout")
            })
            && r.zq
                .as_deref()
                .is_none_or(|z| r.complete() && matches!(z, "base" | "precision"))
            && r.power_tree
                .as_deref()
                .is_none_or(|s| r.complete() && matches!(s, "direct" | "buffered"))
            && (r.stage != "netlist"
                || (r.candidate == 0 && r.separation_um.is_none() && !r.aligned_termination))
            && (50000..=200000).contains(&r.size_um.0)
            && (50000..=200000).contains(&r.size_um.1)
            && r.separation_um
                .is_none_or(|t| (2000..=9000).contains(&t) && t % 100 == 0)
            && r.coupon.as_deref().is_none_or(|s| {
                matches!(
                    s,
                    "lane"
                        | "bus"
                        | "power"
                        | "terminated"
                        | "lane_geometry"
                        | "bus_geometry"
                        | "power_geometry"
                        | "terminated_geometry"
                )
            }),
        "DDR board or coupon",
    )?;
    require(
        r.bus_bits == 16
            && m["ddr_width"] == r.bus_bits
            && d["width"] == r.bus_bits
            && r.minimum_mib > 0
            && r.minimum_mib <= parse::<usize>(&d["capacity_mib"])?
            && r.mtps == 800
            && m["ddr_mtps"] == r.mtps
            && number(d, "rated_mtps")? >= number(m, "ddr_speed_grade_min_mtps")?,
        "DDR organization or speed grade",
    )?;
    require(
        r.supply_v == 5.
            && (0.0..=0.05).contains(&r.input_tolerance)
            && d["nominal_v"] == p["rails_v"]["DCDC1"],
        "power or clock selection",
    )?;
    require(
        r.se_ohm == 50.
            && r.ck_ohm == 2. * r.se_ohm
            && (0.0001..=0.1).contains(&r.impedance_tolerance)
            && (0.001..=25.).contains(&r.max_byte_skew_ps),
        "DDR target outside supported stack",
    )?;
    Ok(
        json!({"supply_v":v,"controller":c["mpu"]["mpn"],"memory":c["ddr"]["mpn"],"capacity_mib":d["capacity_mib"],"width":r.bus_bits,"mtps":r.mtps,"grade_mtps":d["rated_mtps"],"clock_hz":m["ddr_clock_hz"],"ck_ohm":r.ck_ohm,"se_ohm":r.se_ohm,"impedance_tolerance":r.impedance_tolerance,"max_byte_skew_ps":r.max_byte_skew_ps}),
    )
}
// Independent hard constraints and physical hints. Bounds stay visible even
// if placement cannot achieve the recommended capacitor distance.
#[derive(Default)]
struct Design {
    a: Assembly,
    interfaces: Map<String, String>,
    anchors: Map<String, String>,
    local: Vec<Value>,
    windows: Map<String, Pt>,
}
impl Design {
    fn component(&mut self, b: &Book, id: &str, mpn: &str, nets: &[&str], near: &str) -> Res<()> {
        b.get(mpn)?.screen(104, 80, 250)?;
        self.a.add(b, id, mpn, Assignment::ordered(nets))?;
        if !near.is_empty() {
            self.anchors.insert(id.into(), near.into());
        }
        Ok(())
    }
    fn passive(&mut self, b: &Book, id: &str, kind: &str, nets: [&str; 2], near: &str) -> Res<()> {
        self.component(b, id, text(&b.interfaces["passives"], kind)?, &nets, near)
    }
    fn connector(&mut self, b: &Book, id: &str, pins: &[(&str, &str)]) -> Res<()> {
        let key = match pins.len() {
            2 => "two",
            3 => "three",
            5 => "five",
            9 => "nine",
            _ => return Err("E_DDR port width".into()),
        };
        port(
            &mut self.a,
            b,
            id,
            text(&b.interfaces["headers"], key)?,
            pins,
        )
    }
    fn endpoint(&self, part: &str, name: &str) -> Res<&str> {
        self.interfaces
            .get(&format!("{part}.{name}"))
            .map(String::as_str)
            .ok_or_else(|| format!("E_DDR missing {part}.{name}"))
    }
}
pub(super) fn run(q: &Value) -> V {
    assemble(q, false)
}

fn assemble(q: &Value, corridor: bool) -> V {
    let mut r: Request = parse(q)?;
    require(
        q.get("coupled").is_none() || (r.stage == "place" && !r.coupled.is_empty()),
        "return limits need a placed board",
    )?;
    let mut b = book()?;
    if corridor && r.complete() {
        clock::select(&mut b)?;
    }
    let selected = requirements(&r, &b)?;
    let lib = library()?;
    let mut design = Design::default();
    let mut groups = Vec::new();
    bus::bind(&mut design, &r, &b)?;
    groups.push(("controller_and_memory", design.a.parts.len()));
    if r.complete() {
        support::power(&mut design, &b, r.buffered())?;
        groups.push(("power", design.a.parts.len()));
        if r.buffered() {
            support::buffers(&mut design, &b)?;
            groups.push(("analog_and_io_regulators", design.a.parts.len()));
        }
        support::control(&mut design, &b)?;
        groups.push(("clock_boot_debug", design.a.parts.len()));
        support::termination(&mut design, &b, r.zq.as_deref() == Some("precision"))?;
        groups.push(("terminations", design.a.parts.len()));
        support::bypass(&mut design, &b)?;
        groups.push(("local_bypass", design.a.parts.len()));
    } else {
        design.connector(&b, "JPWR", &[("VDDR", "source"), ("GND", "source")])?;
        groups.push(("coupon_rails", design.a.parts.len()));
        if r.terminated() {
            support::clock_term(&mut design, &b)?;
            groups.push(("clock_termination", design.a.parts.len()));
        }
    }
    let a = &mut design.a;
    // Only the autonomous project opts in. Retain legacy route requests and
    // coupons byte-for-byte. Apply one registered revision per MPN before
    // placement so mask, paste and courtyard all enter the same board key.
    let revisions = if corridor {
        revision::automatic_revisions(a, &lib)?
    } else {
        Map::new()
    };
    a.parts = revision::apply(a, &lib, &revisions)?;
    let mut modules = vec![];
    let mut first = 0;
    for (name, stop) in groups {
        let ids = a.parts[first..stop]
            .iter()
            .map(|p| p["id"].clone())
            .collect::<Vec<_>>();
        modules.push(json!({"name":name,"parts":ids}));
        first = stop;
    }
    let mut ans = json!({"ok":true,"stage":r.stage,"scope":r.coupon.as_deref().unwrap_or("controller_candidate"),"selected":selected,"parts":a.parts.len(),"nets":a.nets.len(),"strict_length_rules":r.strict(),"routed":false,"qualified":false,"acceptance":"unverified","measured":false});
    if r.detail {
        ans["schematic"] = json!({"nets":a.nets,"bom":a.bom,"nc":a.nc,"modules":modules});
        ans["bypass"] = json!(design.local);
        if r.complete() {
            ans["conditions"] = support::conditions(&b)?;
        }
    }
    if !revisions.is_empty() {
        ans["package_revisions"] = json!(revisions);
    }
    ans["generated"] = json!(true);
    if r.complete() {
        let screen = review::screen(&design, &b, &r)?;
        ans["zq"] = json!(r.zq.as_deref().unwrap_or("base"));
        ans["power_tree"] = json!(if r.buffered() { "buffered" } else { "direct" });
        ans["hard_failures"] = screen["hard_failures"].clone();
        ans["ok"] = json!(screen["hard_failures"] == json!([]));
        if ans["ok"] == false {
            ans["acceptance"] = json!("blocked");
        }
        if r.detail {
            ans["screen"] = screen;
        }
    }
    if r.stage == "netlist" {
        review::erc(&design, &lib)?;
        if r.detail {
            ans["footprints"] = json!(design.a.parts);
        }
        return Ok(ans);
    }
    let mut board = bus::board(&design, &r)?;
    let mut seed = json!({"dielectric":board["dielectric"],"copper":board["copper"]});
    if corridor && let Some(stock) = assembly::fine::install(&mut board, true)? {
        ans["fine_stock"] = stock;
    }
    // Keep the original component keepout even when a closer ground
    // return is requested. Bind the new limits before choosing route layers.
    let tightened = (!r.coupled.is_empty())
        .then(|| pair::tighten(&board["coupled"], &r.coupled))
        .transpose()?;
    let placement = place::arrange(
        &mut board,
        &design,
        &mut r,
        corridor,
        &lib,
        &b.interfaces["mpu"]["limits"],
    )?;
    if ans.get("fine_stock").is_some() {
        assembly::fine::finalize(&mut board, &ans["fine_stock"], &mut seed)?;
    }
    if let Some(pairs) = tightened {
        board["coupled"] = pairs;
    }
    let layers = corridor.then(|| hardware::assign(&mut board)).transpose()?;
    let compiled = Board::compile(parse(&board)?, &lib)?;
    verify_ports(&compiled, &design.a)?;
    if r.complete() {
        let hs = review::locality(&compiled, &design, &b)?;
        ans["hs_center_screen"] = hs["summary"].clone();
        if hs["summary"]["ok"] != true {
            ans["ok"] = json!(false);
            ans["acceptance"] = json!("blocked");
            ans["hard_failures"]
                .as_array_mut()
                .ok_or("E_DDR failures")?
                .push(json!("HS_CENTER_DISTANCE"));
        }
        if r.detail {
            ans["hs_evidence"] = hs;
        }
    }
    ans["candidate"] = json!(r.candidate);
    ans["stack"] = json!(r.stack());
    ans["layout"] = placement["summary"].clone();
    if r.detail {
        ans["placement"] = placement;
        ans["electrical_constraints"] = bus::constraints(&compiled, &r)?;
        ans["request"] =
            json!({"op":"solve","solver":"bus","board":board,"detail":true,"board_limit":1500000});
        if let Some((control, change)) = layers {
            hardware::routing(&compiled, &mut ans["request"], control)?;
            if ans["fine_stock"].is_object() {
                ans["request"]["bus_seed_stack"] = seed;
            }
            if let Some(plan) = change {
                ans["layer_assignment"] = plan;
            }
        }
    }
    Ok(ans)
}
