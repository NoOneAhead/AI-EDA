//! Three independent phase-current paths and a shared hardware fault latch.
//! Offline circuit construction only. All geometric verification is separate.
use super::*;
use assembly::{Assembly, Assignment, Book, number, text};
mod controls;
mod hardware;
pub(super) use hardware::{geometry_spec, project};
mod screen;
mod supply;
#[cfg(test)]
mod tests;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    stage: String,
    size_mm: [f64; 2],
    layers: usize,
    vin_v: [f64; 2],
    phase_rms_a: f64,
    pwm_hz: u32,
    pwm_v: f64,
    pwm_inputs: usize,
    range_a: f64,
    error_a: f64,
    trip_a: f64,
    shutdown_us: f64,
    ambient_c: [f64; 2],
    max_rise_k: f64,
    policy: Option<String>,
    external_dead_ns: Option<f64>,
    duty_max: Option<f64>,
    #[serde(default)]
    delay_logic: bool,
    #[serde(default)]
    detail: bool,
}
impl Request {
    fn check(&self) -> Res<()> {
        let mut issues = vec![];
        if self.op != "phase_bridge"
            || !matches!(self.stage.as_str(), "netlist" | "place" | "route")
            || !matches!(self.policy.as_deref(), None | Some("initial" | "search"))
        {
            issues.push("offline phase options (stage=netlist|place|route, policy=initial|search)".into());
        }
        if self.layers != 6
            || !self.size_mm.iter().all(|v| {
                (40.0..=200.).contains(v) && (*v * 1000. - (*v * 1000.).round()).abs() < 1e-7
            })
        {
            issues.push(format!(
                "board or integer micrometre precision (layers={} expected 6; size_mm={:?} expected 40..=200)",
                self.layers, self.size_mm
            ));
        }
        if !(self.ambient_c[0] >= -30.
            && self.ambient_c[0] <= self.ambient_c[1]
            && self.max_rise_k > 0.
            && self.ambient_c[1] + self.max_rise_k <= 85.
            && self.vin_v[0] >= 15.
            && self.vin_v[0] <= self.vin_v[1]
            && self.vin_v[1] <= 32.)
        {
            issues.push(format!(
                "DC envelope (vin_v={:?} expected 15..=32V; ambient_c={:?} + max_rise_k={} expected <=85C)",
                self.vin_v, self.ambient_c, self.max_rise_k
            ));
        }
        if !(self.phase_rms_a > 0.
            && self.phase_rms_a <= 6.
            && self.range_a >= self.peak()
            && self.range_a < self.trip_a
            && self.trip_a <= 15.
            && self.error_a > 0.
            && self.error_a < self.range_a
            && self.shutdown_us > 0.
            && self.shutdown_us <= 10.)
        {
            issues.push(format!(
                "rating or sense target (phase_rms_a={} expected 0<I<=6A; range_a={} >= peak {:.2}A < trip_a={} <=15A; shutdown_us={} <=10)",
                self.phase_rms_a,
                self.range_a,
                self.peak(),
                self.trip_a,
                self.shutdown_us
            ));
        }
        if !(self.pwm_inputs == 6
            && self.pwm_v == 3.3
            && (5000..=50000).contains(&self.pwm_hz)
            && (0.05..=0.99).contains(&self.duty())
            && (0.0..=5000.).contains(&self.dead()))
        {
            issues.push(format!(
                "PWM envelope (pwm_inputs={} expected 6; pwm_v={} expected 3.3V; pwm_hz={} expected 5000..=50000)",
                self.pwm_inputs, self.pwm_v, self.pwm_hz
            ));
        }
        if issues.is_empty() {
            Ok(())
        } else {
            Err(format!("E_HDI {}", issues.join("; ")))
        }
    }
    fn peak(&self) -> f64 {
        self.phase_rms_a * std::f64::consts::SQRT_2
    }
    fn dead(&self) -> f64 {
        self.external_dead_ns.unwrap_or(1000.)
    }
    fn duty(&self) -> f64 {
        self.duty_max.unwrap_or(0.90)
    }
}
fn load() -> Res<Book> {
    let mut b = Book::read("phase", "PhaseParts/1")?;
    let c = Book::read("phase_control", "PhaseControl/1")?;
    for (k, v) in c.parts {
        require(b.parts.insert(k, v).is_none(), "duplicate control part")?
    }
    for (name, list) in c.interfaces["imports"]
        .as_object()
        .ok_or("E_PHASE imports")?
    {
        let schema = match name.as_str() {
            "bga" => "BgaParts/1",
            "ddr" => "DdrParts/1",
            "ether" => "EtherParts/1",
            _ => return Err("E_PHASE unknown import".into()),
        };
        let mut lib = Book::read(name, schema)?;
        for k in parse::<Vec<String>>(list)? {
            let p = lib
                .parts
                .remove(&k)
                .ok_or_else(|| format!("E_PHASE missing {k}"))?;
            require(b.parts.insert(k, p).is_none(), "phase duplicate")?;
        }
    }
    for (k, v) in c.interfaces["passives"]
        .as_object()
        .ok_or("E_PHASE passives")?
    {
        require(
            b.interfaces["passives"].get(k).is_none(),
            "duplicate passive key",
        )?;
        b.interfaces["passives"][k] = v.clone();
    }
    b.interfaces["control"] = c.interfaces;
    Ok(b)
}

struct Circuit<'a> {
    b: &'a Book,
    a: Assembly,
    groups: Vec<Value>,
    keepout: Value,
    paths: Vec<Value>,
    widths: Value,
    near: Vec<Value>,
}
impl<'a> Circuit<'a> {
    fn new(b: &'a Book) -> Self {
        Self {
            b,
            a: Assembly::default(),
            groups: vec![],
            keepout: json!({}),
            paths: vec![],
            widths: json!({}),
            near: vec![],
        }
    }
    fn add(&mut self, id: &str, mpn: &str, pins: &[&str]) -> Res<()> {
        self.a
            .add(self.b, id, mpn, Assignment::ordered(pins))
            .map_err(|e| format!("{e} {id}/{mpn}"))
    }
    fn smd(&mut self, id: &str, part: &str, p: &str, n: &str) -> Res<()> {
        self.add(id, text(&self.b.interfaces["passives"], part)?, &[p, n])
    }
    fn group(&mut self, owner: &str, kind: &str, members: &[impl AsRef<str>]) {
        self.groups.push(json!({"owner":owner,"kind":kind,"members":members.iter().map(AsRef::as_ref).collect::<Vec<_>>()}))
    }
    fn heavy(&mut self, net: &str, terms: Vec<String>, plane: bool) {
        self.paths
            .push(json!({"net":net,"terminals":terms,"vias":3}));
        self.widths[net] = json!(if plane { 1200 } else { 1000 });
    }
    fn leg(&mut self, x: &str, index: usize, c: &screen::Candidate, bulk: &str) -> Res<()> {
        let parts = &self.b.interfaces;
        let ph = &format!("PH{x}");
        let output = &format!("OUT{x}");
        let qh = &format!("QH{x}");
        let ql = &format!("QL{x}");
        let drv = &format!("UD{x}");
        let sense = &format!("AI{x}");
        let gate_h = &format!("GH{x}");
        let gate_l = &format!("GL{x}");
        let ho = &format!("HO{x}");
        let lo = &format!("LO{x}");
        let hb = &format!("HB{x}");
        let sw = text(&parts["switch"], "mpn")?;
        self.add(qh, sw, &[ph, ph, ph, gate_h, "BUS"])?;
        self.add(ql, sw, &["GND", "GND", "GND", gate_l, ph])?;
        let pwm = |p: &str| format!("{}{p}{x}", if c.fast { "SAFE" } else { "IN" });
        self.add(
            drv,
            text(&parts["driver"], "mpn")?,
            &[
                "VDRV",
                "",
                hb,
                ho,
                ph,
                "ARMED",
                &pwm("H"),
                &pwm("L"),
                "GND",
                lo,
                "GND",
            ],
        )?;
        let reference = &format!("REF{x}");
        let oc = &format!("VOC{x}");
        self.add(
            sense,
            text(&parts["sensor"], "mpn")?,
            &[
                ph,
                output,
                "GND",
                "GND",
                reference,
                &format!("I{x}"),
                "CLEAR_N",
                "V33",
                oc,
                "",
            ],
        )?;
        self.smd(&format!("RHI{x}"), &c.upper, reference, oc)?;
        self.smd(&format!("RLO{x}"), "r1k", oc, "GND")?;
        self.smd(&format!("CS{x}"), "c100n", "V33", "GND")?;
        self.group(
            sense,
            "analog",
            &[format!("RHI{x}"), format!("RLO{x}"), format!("CS{x}")],
        );
        for (tag, gate, drive, ret, owner) in [
            ("H", gate_h, ho, ph.as_str(), qh),
            ("L", gate_l, lo, "GND", ql),
        ] {
            let rg = format!("RG{tag}{x}");
            let rp = format!("RP{tag}{x}");
            self.smd(&rg, "r33", drive, gate)?;
            self.smd(&rp, "r100k", gate, ret)?;
            self.group(owner, "switching", &[rg, rp]);
        }
        let mut local = vec![];
        for (k, plus, minus, key) in [
            ("CB", hb.as_str(), ph.as_str(), "c100n"),
            ("CD", "VDRV", "GND", "c1u"),
            ("CFB", hb, ph, "c470p"),
            ("CFD", "VDRV", "GND", "c470p"),
        ] {
            let id = format!("{k}{x}");
            self.smd(&id, key, plus, minus)?;
            local.push(id);
        }
        self.group(drv, "bypass", &local);
        self.add(&format!("CIN{x}"), bulk, &["BUS", "GND"])?;
        self.group(
            qh,
            "switching",
            &[ql.as_str(), drv, sense, &format!("CIN{x}")],
        );
        self.heavy(
            ph,
            vec![
                format!("{qh}.1"),
                format!("{qh}.2"),
                format!("{qh}.3"),
                format!("{ql}.5"),
                format!("{sense}.1"),
            ],
            false,
        );
        self.heavy(
            output,
            vec![format!("{sense}.2"), format!("JM.{index}")],
            false,
        );
        Ok(())
    }
    fn build(&mut self, c: &screen::Candidate, d: &Value) -> Res<()> {
        let hdr = &self.b.interfaces["terminals"];
        assembly::port(
            &mut self.a,
            self.b,
            "JPWR",
            text(hdr, "two")?,
            &[("BUS", "source"), ("GND", "source")],
        )?;
        self.add("JM", text(hdr, "three")?, &["OUTU", "OUTV", "OUTW"])?;
        let mut bus = vec!["JPWR.1".to_string()];
        let mut gnd = vec!["JPWR.2".to_string()];
        for (i, x) in ["U", "V", "W"].iter().enumerate() {
            self.leg(x, i + 1, c, text(&d["interfaces"], "input_bulk")?)?;
            bus.push(format!("QH{x}.5"));
            for k in 1..=3 {
                gnd.push(format!("QL{x}.{k}"))
            }
        }
        self.heavy("BUS", bus, true);
        self.heavy("GND", gnd, true);
        controls::build(self, c)?;
        supply::build(self, d)
    }
    fn request(&self, q: &Request, lib: &Value) -> V {
        let parts = assembly::mapped_parts(&self.a, lib)?;
        let rules = json!({"width_um":self.widths,"power":{"paths":self.paths,"neck_max_um":1200},"routing_keepout":self.keepout});
        let board = json!({"size":q.size_mm.map(|x|(x*1000.).round() as i32),"copper":[70,70,70,70,70,70],"dielectric":[100,240,500,240,100],
            "process":"ML","line":150,"gap":150,"grid":100,"budget":30000,"ground":"GND","through_um":[340,300,600],"min_finished_um":250,"planes":{"2":"GND","5":"BUS"},"parts":parts,"pairs":[],"rules":rules});
        let placement = json!({"step":500,"budget":1_600_000,"beam":2,"npth":self.a.mounts,"near":self.near,
            "edge":{"JPWR":[["top",6500,0]],"JM":[["bottom",6500,180]]}});
        Ok(json!({"op":"arrange","board":board,"placement":placement,"groups":self.groups}))
    }
}

pub(super) fn run(input: &Value) -> V {
    synthesize(input, false)
}

fn synthesize(input: &Value, project: bool) -> V {
    schema::check_fields(
        input,
        "phase_bridge",
        &[
            "op",
            "stage",
            "size_mm",
            "layers",
            "vin_v",
            "phase_rms_a",
            "pwm_hz",
            "pwm_v",
            "pwm_inputs",
            "range_a",
            "error_a",
            "trip_a",
            "shutdown_us",
            "ambient_c",
            "max_rise_k",
        ],
        &[
            "op",
            "stage",
            "size_mm",
            "layers",
            "vin_v",
            "phase_rms_a",
            "pwm_hz",
            "pwm_v",
            "pwm_inputs",
            "range_a",
            "error_a",
            "trip_a",
            "shutdown_us",
            "ambient_c",
            "max_rise_k",
            "policy",
            "external_dead_ns",
            "duty_max",
            "delay_logic",
            "detail",
        ],
    )?;
    let q: Request = parse(input)?;
    q.check()?;
    let mut b = load()?;
    let d = supply::select(&q, &mut b)?;
    let (choice, report) = screen::search(&q, &b, &d)?;
    let mut c = Circuit::new(&b);
    c.build(&choice, &d)?;
    let lib = library()?;
    let mut req = c.request(&q, &lib)?;
    let stock = if project {
        Some(assembly::heavy::apply(&mut req["board"])?)
    } else {
        None
    };
    let stencil = if project {
        Some(board::stencil::adapt(&mut req["board"]["parts"])?)
    } else {
        None
    };
    controls::validate(&c, &req, &lib, &choice)?;
    let mut result = json!({"ok":true,"status":"netlist_only","placed":false,"routed":false,"qualified":false,"measured":false,"release":false,"offline_only":true,"revision":hash(&req.to_string()),
        "parts":c.a.bom.len(),"nets":c.a.nets.len(),"nc":c.a.nc.len(),"selected":report["selected"],"evidence":"Circuit and sensitivity only. Unvalidated switching, sensing transients, SOA, delays, UV response, isolation, thermal and release. No controls or hardware operations."});
    if q.stage != "netlist" {
        match arrange::arrange(&req) {
            Ok(v) => {
                require(v["ok"] == true, "placement result")?;
                let pcb = Board::compile(parse(&v["board"])?, &lib)?;
                assembly::verify_ports(&pcb, &c.a)?;
                result["status"] = json!("placement_only");
                result["placed"] = json!(true);
                if q.stage == "route" {
                    let r = json!({"op":"solve","solver":"power","detail":true,"board":v["board"]});
                    let sol = query(&r, None)?;
                    let check = query(
                        &json!({"op":"check","board":sol["board"],"routes":sol["routes"]}),
                        None,
                    )?;
                    require(
                        check["open"] == sol["open"] && check["ok"] == sol["ok"],
                        "cold phase replay",
                    )?;
                    result["routed"] = sol["ok"].clone();
                    result["copper"] = json!({"connected":sol["connected"],"nets":sol["nets"],"work":sol["expanded"],"via":sol["via"],
                        "length_um":sol["length_um"],"power_paths":check["power_paths"]["ok"]});
                    result["status"] = json!("review_blocked");
                    result["ok"] = json!(false);
                    let mut holds = vec![];
                    if sol["ok"] != true {
                        holds.push("routing");
                    }
                    if result["selected"]["full_range_below_trip"] != true {
                        holds.push("measurement_trip_overlap");
                    }
                    if result["selected"]["functional_step_screen"] != true {
                        holds.push("step_screen");
                    }
                    if result["selected"]["error_margin_a"]
                        .as_f64()
                        .is_none_or(|n| n < 0.)
                    {
                        holds.push("current_error");
                    }
                    holds.extend([
                        "dynamic_faults_and_startup",
                        "power_thermal_and_emc",
                        "independent_review_required",
                    ]);
                    result["holds"] = json!(holds);
                    if q.detail {
                        result["route_request"] = r;
                        result["solution"] = sol;
                        result["audit"] = check;
                    }
                }
                if q.detail {
                    result["placement"] = v;
                }
            }
            Err(e) => {
                result["ok"] = json!(false);
                result["status"] = json!("placement_failed");
                result["error"] = json!(e);
            }
        }
    }
    if q.detail {
        if let Some(stock) = stock {
            result["stock"] = stock;
        }
        if let Some(log) = stencil {
            result["stencil"] = log;
        }
        result["request"] = req;
        result["schematic"] = json!({"bom":c.a.bom,"nets":c.a.nets,"nc":c.a.nc});
        result["review"] = report;
        result["supply"] = json!({"branches":d["branches"],"sources":d["sha256"],"book_sha256":d["book_sha256"],"scope":"SLUSEF6C table 9-1, no startup or compensation sign-off"});
    }
    Ok(result)
}
