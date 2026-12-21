//! Native modular Ethernet/USB/CAN/ADC controller. System constraints and
//! circuit synthesis precede any orientation, placement or wiring.
use super::*;
use assembly::{Assembly, Assignment, Book, number, text};
mod hardware;
pub(super) use hardware::{geometry_spec, project};
mod isolated;
mod modules;
mod mux;
pub(super) mod phy;
mod power;
mod review;
mod screen;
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
    min_balls: usize,
    ethernet_mbps: u32,
    usb_mbps: u32,
    can_bps: u32,
    channels: usize,
    input_v: [f64; 2],
    adc_bits: usize,
    sps: u32,
    adc_error: f64,
    swd: bool,
    ether_ohm: f64,
    usb_ohm: f64,
    tolerance: f64,
    ambient_c: [f64; 2],
    max_rise_k: f64,
    source_max_ohm: Option<f64>,
    placement_policy: Option<String>,
    usb_port: Option<String>,
    #[serde(default)]
    link_optimize: bool,
    #[serde(default)]
    detail: bool,
}
impl Request {
    fn check(&self) -> Res<()> {
        require(
            self.op == "ether_controller"
                && (!self.link_optimize || self.stage == "route")
                && matches!(self.stage.as_str(), "netlist" | "place" | "route")
                && matches!(
                    self.usb_port.as_deref(),
                    None | Some("micro_ab" | "micro_b")
                )
                && matches!(
                    self.placement_policy.as_deref(),
                    None | Some("initial" | "distributed" | "edge")
                ),
            "ether_controller stage or placement policy",
        )?;
        require(
            self.layers == 8
                && self.size_mm.iter().all(|x| {
                    (30.0..=240.0).contains(x) && (*x * 1000. - (*x * 1000.).round()).abs() < 1e-6
                })
                && self.min_balls > 0,
            "carrier limits",
        )?;
        require(
            self.vin_v[0] >= 6.
                && self.vin_v[1] <= 24.
                && self.vin_v[0] <= self.vin_v[1]
                && self.ambient_c[0] >= -30.
                && self.ambient_c[0] <= self.ambient_c[1]
                && self.max_rise_k > 0.
                && self.max_rise_k <= 100.
                && self.ambient_c[1] + self.max_rise_k <= 85.,
            "power envelope",
        )?;
        require(
            self.ethernet_mbps == 100
                && self.usb_mbps == 12
                && self.swd
                && self.can_bps > 0
                && self.can_bps <= 1000000
                && 2_000_000_u32.is_multiple_of(self.can_bps)
                && 2_000_000 / self.can_bps <= 1024,
            "interfaces or timing",
        )?;
        require(
            (1..=8).contains(&self.channels)
                && self.adc_bits == 12
                && self.input_v[0] == 0.
                && self.input_v[1] > 0.
                && self.input_v[1] <= 3.
                && self.sps > 0
                && self.adc_error > 0.
                && self.adc_error < 1.
                && self.source_max_ohm.is_none_or(|x| (0.0..=1e7).contains(&x)),
            "ADC requirements",
        )?;
        require(
            [self.ether_ohm, self.usb_ohm]
                .iter()
                .all(|x| (40.0..=200.0).contains(x))
                && self.tolerance > 0.
                && self.tolerance < 1.,
            "differential targets",
        )
    }
}

pub(super) fn load() -> Res<Book> {
    let mut book = Book::read("ether", "EtherParts/1")?;
    let imports = book.interfaces["imports"]
        .as_object()
        .ok_or("E_BOOK imports")?;
    for (name, list) in imports {
        let schema = match name.as_str() {
            "bga" => "BgaParts/1",
            "ddr" => "DdrParts/1",
            "can485" => "Can485Parts/1",
            "usb_parts" => "UsbParts/1",
            "analog" => "AnalogParts/1",
            _ => return Err(format!("E_BOOK unsupported import {name}")),
        };
        let mut old = Book::read(name, schema)?;
        for mpn in parse::<Vec<String>>(list)? {
            let rec = old
                .parts
                .remove(&mpn)
                .ok_or_else(|| format!("E_BOOK missing import {mpn}"))?;
            require(book.parts.insert(mpn, rec).is_none(), "duplicate import")?;
        }
    }
    Ok(book)
}

struct System<'a> {
    a: Assembly,
    book: &'a Book,
    i: &'a Value,
    groups: Vec<Value>,
    near: Vec<Value>,
    keepout: Value,
}
impl System<'_> {
    fn add(&mut self, id: &str, mpn: &str, nets: &[&str]) -> Res<()> {
        self.a
            .add(self.book, id, mpn, Assignment::ordered(nets))
            .map_err(|e| format!("{e} {id}/{mpn}"))
    }
    fn header(&mut self, id: &str, n: &str, pins: &[(&str, &str)]) -> Res<()> {
        assembly::port(
            &mut self.a,
            self.book,
            id,
            text(&self.i["headers"], n)?,
            pins,
        )
    }
    fn smd(&mut self, id: &str, key: &str, a: &str, b: &str) -> Res<()> {
        self.add(id, text(&self.i["passives"], key)?, &[a, b])
    }
    fn feed(&mut self, i: usize) -> Res<()> {
        let p = self.a.parts.last_mut().ok_or("E_BOOK missing feed")?;
        let role = &mut p["package"]["sites"][i - 1][2];
        require(*role == "passive", "feed must use passive terminal")?;
        *role = json!("source");
        Ok(())
    }
    fn group(&mut self, owner: &str, kind: &str, pin: Option<&str>, members: &[impl AsRef<str>]) {
        self.groups.push(json!({"owner":owner,"kind":kind,"pin":pin,"members":members.iter().map(|x|x.as_ref()).collect::<Vec<_>>() }));
    }
    fn distribute(&mut self, io: &mux::Bindings, edge: bool) -> Res<()> {
        for g in &self.groups {
            if g["owner"] != "U1" || g["kind"] != "bypass" {
                continue;
            }
            for member in parse::<Vec<String>>(&g["members"])? {
                if member.starts_with('C') {
                    let p = self
                        .a
                        .parts
                        .iter_mut()
                        .find(|p| p["id"] == member)
                        .ok_or("E_GROUP bypass identity")?;
                    p["bottom"] = json!(true);
                    self.near.push(json!([g["pin"], member, 8000]));
                }
            }
        }
        for (member, net, kind, limit) in [
            ("XH", "HSE", "clock", 10000),
            ("UREF", "VREF", "analog", 14000),
        ] {
            let pin = io.pin(net)?;
            self.group("U1", kind, Some(&pin), &[member]);
            self.near.push(json!([pin, member, limit]));
        }
        for id in ["A", "B"] {
            let u = format!("U{id}");
            let g = self
                .groups
                .iter_mut()
                .find(|g| g["owner"] == u)
                .ok_or("E_GROUP regulator")?;
            let l = format!("L{id}");
            let output = [format!("O0{id}"), format!("O1{id}")];
            g["members"]
                .as_array_mut()
                .ok_or("E_GROUP regulator members")?
                .retain(|m| !output.iter().any(|c| m == c));
            self.group(&l, "switching", Some(&format!("{l}.2")), &output);
            self.near.extend([
                json!([format!("{l}.1"), format!("{u}.2"), 7000]),
                json!([format!("B{id}.1"), format!("{u}.6"), 5000]),
            ]);
        }
        if edge {
            for id in ["XH", "XR"] {
                self.near
                    .push(json!([format!("{id}.4"), format!("C{id}"), 4500]))
            }
            for i in 1..=5 {
                self.near.push(json!(["UPHY", format!("CE{i}"), 7500]))
            }
            for i in 0..4 {
                self.near.push(json!(["UPHY", format!("RT{i}"), 8000]))
            }
        }
        Ok(())
    }
    fn payload(
        &self,
        q: &Request,
        io: &mux::Bindings,
        lib: &Value,
        revisions: &Map<String, String>,
    ) -> V {
        let parts = revision::apply(&self.a, lib, revisions)?;
        let pair = |nets: [&str; 2], pins: [[&str; 2]; 2], pitch: i32, free: i32| json!({"nets":nets,"pins":pins,"pitch":pitch,"skew":500,"free":free,"reference":2,"stitch":2400,"max_stub_um":4000,"via_pitch_um":800,"transitions":2});
        let dp = io.pin("DP")?;
        let dm = io.pin("DM")?;
        let coupled = vec![
            pair(["DP", "DM"], [["JUSB.3", "JUSB.2"], [&dp, &dm]], 234, 8000),
            pair(
                ["TX_P", "TX_N"],
                [["UPHY.21", "UPHY.20"], ["JETH.1", "JETH.2"]],
                300,
                10000,
            ),
            pair(
                ["RX_P", "RX_N"],
                [["UPHY.23", "UPHY.22"], ["JETH.3", "JETH.6"]],
                300,
                10000,
            ),
        ];
        let discrete = self.i["isolated"].is_object();
        let mut overhang = json!({});
        for (id, side) in [("JETH", "top"), ("JUSB", "right")] {
            if discrete && id == "JETH" {
                continue;
            }
            let pkg = &self
                .a
                .parts
                .iter()
                .find(|p| p["id"] == id)
                .ok_or("E_BOOK connector")?["package"];
            let extension = pkg["body"][1].as_i64().ok_or("E_BOOK connector depth")? / 2
                - pkg["body_offset"][1].as_i64().ok_or("E_BOOK edge datum")?;
            require((0..=4500).contains(&extension), "connector overhang")?;
            overhang[id] = json!([
                side,
                extension
                    + parse::<i32>(&pkg["court"])? as i64
                    + parse::<i32>(&pkg["tolerance"])? as i64
            ]);
        }
        let mut board = json!({"size":q.size_mm.map(|v|(1000.*v).round() as i32),"process":"ML","line":BASE_LINE,"gap":BASE_GAP,"grid":100,
            "copper":[18,18,18,18,18,18,18,18],"dielectric":[65,138,138,85,880,85,65],"planes":{"2":"GND","4":"V33","7":"GND"},"ground":"GND","through_um":[254,214,460],"min_finished_um":200,"budget":30000,"strategy":"center","overhang":overhang,"parts":parts,"pairs":[],"coupled":coupled,"rules":{"routing_keepout":self.keepout}});
        let mut placement = json!({"step":500,"beam":2,"budget":1600000,"corridor":8500,
            "npth":self.a.mounts,"edge":{"JETH":[["top",0,0]],"JUSB":[["right",0,90]]},"near":self.near});
        if q.placement_policy.as_deref() == Some("edge") {
            for id in ["JPWR", "JADC", "JSWD", "JCAN"] {
                placement["edge"][id] = json!([["bottom", 5000, 0], ["left", 5000, 90]])
            }
        }
        if discrete {
            isolated::constrain(&mut board, &mut placement, &self.i["isolated"])?;
        }
        Ok(json!({"op":"arrange","board":board,"placement":placement,"groups":self.groups}))
    }
}

pub(super) fn run(input: &Value) -> V {
    run_mode(input, false)
}

const BASE_LINE: i32 = 110;
const BASE_GAP: i32 = 104;
fn run_mode(input: &Value, project: bool) -> V {
    let q: Request = parse(input)?;
    q.check()?;
    if q.stage == "route" {
        return screen::search(input, &q, project);
    }
    let mut book = load()?;
    if project {
        isolated::attach(&mut book, &q)?;
    }
    assemble(q, project, book)
}

fn assemble(q: Request, project: bool, mut book: Book) -> V {
    let p = power::load(&mut book, &q)?;
    let mut s = System {
        book: &book,
        a: Assembly::default(),
        i: &book.interfaces,
        near: vec![],
        groups: vec![],
        keepout: json!({}),
    };
    let m = &book.interfaces["mcu"];
    // Netlist-only calls have no placement search and keep the logical
    // assignment. Apply escape pressure only when solving a placement.
    let io = if project && q.stage == "place" {
        mux::choose(
            m,
            &q,
            Some((BASE_LINE, BASE_GAP)),
            s.i["isolated"].is_object(),
        )?
    } else {
        mux::assign(m, &q)?
    };
    mux::add(&mut s.a, m, &io)?;
    power::build(&mut s, &p)?;
    modules::build(&mut s, &q, &io)?;
    if s.i["isolated"].is_object() {
        isolated::install(&mut s)?;
    }
    let placement_policy = q.placement_policy.as_deref().unwrap_or("initial");
    if placement_policy != "initial" {
        s.distribute(&io, placement_policy == "edge")?
    }
    let lib = library()?;
    let revisions = if project {
        revision::automatic_revisions(&s.a, &lib)?
    } else {
        Map::new()
    };
    let mut req = s.payload(&q, &io, &lib, &revisions)?;
    let mut material = None;
    if project {
        if let Some(stock) = assembly::fine::install(&mut req["board"], false)? {
            // Route the MAC reference clock ahead of the parallel bus.
            // The actual net is selected by the active pin multiplexer.
            for (net, binding) in io.mux["assigned"].as_object().ok_or("pin assignment")? {
                if binding["function"] == "ETH_REF_CLK" {
                    req["board"]["rules"]["priority"][net] = json!(2);
                }
            }
            let width = screen::size_pairs(&q, &mut req["board"])?;
            material = Some((stock, width));
        }
        let rules: rules::Rules = parse(&req["board"]["rules"])?;
        req["board"]["rules"]["plane_web_um"] = json!(BASE_GAP);
        // Treat drilled mounting holes as routed edges on this assembly.
        // This is a design reserve; the factory stack still needs evidence.
        if !s.a.mounts.is_empty() {
            req["board"]["rules"]["npth_clearance_um"] =
                json!(rules.copper_edge().max(rules.npth_clearance()));
        }
    }
    let report = review::run(&q, &s, &req, &lib, &p)?;
    let mut result = json!({"ok":true,"status":"netlist_only","parts":s.a.parts.len(),"nets":s.a.nets.len(),"nc":s.a.nc.len(),"mcu":m["mpn"],"ball_count":m["ball_count"],"revision":hash(&req.to_string()),"adc":report["adc"]["summary"],"qualified":false,"measured":false,"release":false,"placed":false,"routed":false,"limits":"Netlist and declared sensitivity only. No board loss, SI, EMC, fabrication, regulator stability, analog accuracy or interoperability sign-off."});
    if let Some((stock, width)) = material {
        result["fine_stock"] = stock;
        result["initial_widths"] = width;
    }
    result["placement_policy"] = json!(placement_policy);
    result["usb_port"] = json!(q.usb_port.as_deref().unwrap_or("micro_ab"));
    if q.stage == "place" {
        match arrange::arrange(&req) {
            Ok(v) => {
                require(v["ok"] == true, "arrange status")?;
                let b = Board::compile(parse(&v["board"])?, &lib)?;
                assembly::verify_ports(&b, &s.a)?;
                result["status"] = json!("placement_only");
                result["placed"] = json!(true);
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
        result["request"] = req;
        result["schematic"] = json!({"bom":s.a.bom,"nets":s.a.nets,"nc":s.a.nc,"mux":io.mux});
        result["review"] = report;
        if project {
            let data = Book::read("can485", "Can485Parts/1")?;
            let term = &data.interfaces["termination"];
            require(
                s.a.bom.get("RT").is_some_and(|r| term["resistor"] == *r)
                    && s.a.bom.get("JTERM").is_some_and(|j| term["jumper"] == *j),
                "incompatible termination accessory",
            )?;
            result["schematic"]["accessory"] = json!(text(term, "accessory")?);
            result["schematic"]["accessory_count"] = json!(1);
            result["package_revisions"] = json!(revisions);
        }
    }
    Ok(result)
}
