//! MCU interface carrier design. Extend the real mux groups before board emission.
//! No firmware, oscillator start-up guarantee, or hardware acceptance.
use super::*;
use crate::erc::Role;

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    mcu: String,
    board: Value,
    bits: u64,
    flash_kib: u64,
    sram_kib: u64,
    uart: usize,
    clock_hz: u64,
    bus_hz: u64,
    bus_pf: f64,
    rise_ns: f64,
    supply_v: f64,
    input_tolerance: f64,
    rail_v: f64,
    output_tolerance: f64,
    external_ma: f64,
    core_ma: f64,
    ambient_c: [f64; 2],
    max_rise_c: f64,
    max_drop_fraction: f64,
    #[serde(default)]
    detail: bool,
}

// SWD controllers can use a physical second boot strap or a device
// option. The board only exposes the inputs that actually exist.
pub(super) fn profile(id: &str) -> Res<Option<Value>> {
    let dir = "options/controllers";
    if !crate::catalog::root()?
        .join(dir)
        .join(format!("{id}.json"))
        .is_file()
    {
        return Ok(None);
    }
    let card = read(dir, id)?;
    let caps = read("mux_caps", id)?;
    if card["capability_sha256"] != caps["sha256"]
        || card["device_sha256"] != crate::catalog::load(id, false)?.digest
        || card["boot_inputs"] != caps["boot"]
        || card["boot_condition"].as_str().is_none_or(str::is_empty)
        || card["boot_source"].as_str().is_none_or(str::is_empty)
    {
        return Err("E_MODEL controller identity or boot conditions".into());
    }
    Ok(Some(card))
}
pub(super) fn straps(id: &str) -> Res<Vec<String>> {
    let Some(card) = profile(id)? else {
        return Ok(vec!["BOOT0".into(), "PB2".into()]);
    };
    let pins = strings(&card["boot_inputs"])?;
    if pins.first().is_none_or(|pin| pin != "BOOT0")
        || pins.len() > 2
        || pins.iter().collect::<BTreeSet<_>>().len() != pins.len()
    {
        return Err("E_MODEL controller boot inputs".into());
    }
    Ok(pins)
}
impl Request {
    fn validate(&self, p: &Part) -> Res<Value> {
        if self.op != "mcu_design"
            || self.clock_hz != 8_000_000
            || !(1..=8).contains(&self.uart)
            || self.bits == 0
            || self.flash_kib == 0
            || self.sram_kib == 0
            || self.bus_hz == 0
            || self.input_tolerance < 0.
            || self.input_tolerance >= 1.
            || self.output_tolerance <= 0.
            || self.output_tolerance >= 1.
            || self.supply_v <= self.rail_v
            || self.rail_v <= 2.
            || !(0.0..=1.).contains(&self.max_drop_fraction)
            || self.ambient_c[0] > self.ambient_c[1]
            || self.ambient_c[0] < -40.
            || self.ambient_c[1] > 85.
            || [
                self.external_ma,
                self.core_ma,
                self.bus_pf,
                self.rise_ns,
                self.max_rise_c,
            ]
            .iter()
            .any(|&n| n <= 0.)
        {
            return Err(
                "E_RANGE MCU carrier, 8 MHz external clock, positive loads and limits".into(),
            );
        }
        let caps = read("mux_caps", &self.mcu)?;
        if caps["manufacturer"] != p.dev.raw["manufacturer"]
            || caps["package"] != p.dev.package
            || caps["flash_kib"] != p.dev.raw["parameters"]["flash_kib"]
            || caps["boot"] != json!(straps(&self.mcu)?)
            || caps["sources"].as_array().is_none_or(Vec::is_empty)
        {
            return Err("E_MODEL mismatched device capabilities".into());
        }
        for (k, min) in [
            ("bits", self.bits),
            ("flash_kib", self.flash_kib),
            ("sram_kib", self.sram_kib),
            ("i2c_max_hz", self.bus_hz),
        ] {
            if caps[k].as_u64().is_none_or(|n| n < min) {
                return Err(format!("E_CONFLICT {k} requires {min} got {}", caps[k]));
            }
        }
        Ok(caps)
    }

    fn intent(&self) -> Res<Intent> {
        let mut x = Intent::parse(&json!({"version":1,"function":"mcu","mcu":self.mcu,
            "supply":self.supply_v,"rail":self.rail_v,"board":self.board,
            "interfaces":{"uart":self.uart,"i2c":1,"debug":"SWD","clock":"8MHz"}}))?;
        if x.raw["board"].get("locations").is_some() {
            return Ok(x);
        }
        // Partition opposite edge strips by interface count. All headers retain
        // both translation and rotation freedom within their assigned regions.
        let mut ports = vec!["supply".to_owned(), "debug".into(), "i2c1".into()];
        ports.extend((1..=self.uart).map(|i| format!("uart{i}")));
        let [w, h] = x.size;
        let half = ports.len().div_ceil(2);
        for (i, name) in ports.iter().enumerate() {
            let (j, n, y) = if i < half {
                (i, half, 0.)
            } else {
                (i - half, ports.len() - half, h * 0.75)
            };
            let span = w / n as f64;
            let bounds = [j as f64 * span, y, (j + 1) as f64 * span, y + h * 0.25];
            x.raw["board"]["locations"][name] = json!(bounds.map(|v| format!("{v:.3}mm")));
        }
        Ok(x)
    }

    fn pull<'a>(&self, stock: &'a Stock) -> Res<(&'a Part, Value)> {
        let vmax = self.rail_v * (1. + self.output_tolerance);
        let rise = self
            .rise_ns
            .min(if self.bus_hz > 100_000 { 300. } else { 1000. });
        let k = (7f64 / 3.).ln() * self.bus_pf * 1e-3;
        let lo = (vmax - 0.4) / 0.003;
        let hi = rise / k;
        if self.bus_pf > 400. || hi < lo {
            return Err(format!(
                "E_CONFLICT bus_pf={} pull range {lo}..{hi} ohm",
                self.bus_pf
            ));
        }
        let r = stock
            .all
            .iter()
            .filter(|p| {
                p.role == "R"
                    && p.value * (1. - p.tol) >= lo
                    && p.value * (1. + p.tol) <= hi
                    && p.model["parameters"]["rated_v"]
                        .as_f64()
                        .is_some_and(|v| v >= vmax)
                    && p.model["parameters"]["rated_w"]
                        .as_f64()
                        .is_some_and(|v| v >= vmax * vmax / (p.value * (1. - p.tol)))
            })
            .max_by(|p, q| p.value.total_cmp(&q.value))
            .ok_or_else(|| format!("E_MISSING pull resistor {lo}..{hi} ohm"))?;
        Ok((
            r,
            json!({"mpn":r.id(),"ohm":r.value,"range_ohm":[lo,hi],"tolerance":r.tol,
            "rise_ns_at_max_r":k*r.value*(1.+r.tol),"rise_limit_ns":rise,
            "sink_a_at_0v4":(vmax-0.4)/(r.value*(1.-r.tol)),"bus_pf":self.bus_pf,"bus_hz":self.bus_hz,
            "scope":"30-70% RC, total declared bus capacitance, resistor initial tolerance",
            "source":"https://www.ti.com/lit/an/slva689/slva689.pdf"}),
        ))
    }
}

pub(super) fn extend(h: &mut Hardware, x: &Intent, s: &Stock, p: &Part, id: &str) -> Res<()> {
    let table = read("mux", p.id())?;
    let mut used: BTreeSet<String> = strings(&table["clock"])?.into_iter().collect();
    used.extend(straps(p.id())?);
    for a in h.notes["mux"]["selected"]
        .as_array()
        .ok_or("E_MODEL selected assignments")?
    {
        for v in a["assignments"]
            .as_object()
            .ok_or("E_MODEL mux map")?
            .values()
        {
            used.insert(v["pin"].as_str().ok_or("E_PIN assignment")?.into());
        }
    }
    let gpio = table["groups"]["gpio"]
        .as_array()
        .ok_or("E_MISSING gpio")?
        .iter()
        .filter_map(|a| a["pins"][0].as_str())
        .find(|&pin| {
            !used.contains(pin)
                && p.dev
                    .pins
                    .iter()
                    .any(|(name, r)| name == pin && *r == Role::Gpio)
        })
        .ok_or("E_PIN no free GPIO for indicator")?;
    let sw = h.add(
        s.find("other", |o| {
            o.dev.raw["parameters"]["contact"] == "normally open"
        })?,
        "S",
        "boot select",
    )?;
    h.wire(&sw, "A", "VCC");
    h.wire(&sw, "B", "BOOT0");
    h.record("indicator", template("indicator")?);
    let resistor = h.passive(
        s.exact("R", 1800., x.rail)?,
        "VCC",
        "LIGHT",
        "status indicator",
    )?;
    let led = h.add(s.find("led", |_| true)?, "D", "status indicator")?;
    h.wire(&led, "A", "LIGHT");
    h.wire(&led, "K", "STATUS_N");
    h.wire(id, gpio, "STATUS_N");
    h.role(id, gpio, "output");
    let supply = h.notes["headers"]["supply"]["id"]
        .as_str()
        .ok_or("E_PORT supply")?
        .to_owned();
    // Connector roles describe the external consumer, not a second source.
    h.role(&supply, "3", "power_in");
    h.role(&supply, "4", "ground_in");
    h.notes["extras"] = json!({"external":[format!("{supply}.3"),format!("{supply}.4")],
        "boot":sw,"gpio":gpio,"led":led,"series":resistor});
    for load in &mut h.loads {
        if let Some(power) = load["pin"]
            .as_str()
            .and_then(|pin| pin.split_once('.'))
            .map(|v| v.1)
            && let Some(pair) = p.dev.bypass.iter().find(|c| c.power == power)
        {
            load["return"] = json!(format!("{id}.{}", pair.ground));
        }
    }
    Ok(())
}

fn verify_ports(b: &crate::model::Board, notes: &Value, r: &Request, pull: &Part) -> Res<()> {
    if b.electrical.status() != "pass" {
        return Err(format!(
            "E_ERC MCU {}",
            b.electrical.report(b, None)["issues"]
        ));
    }
    let endpoint = |pin: &str, net: &str, role: Option<Role>| -> Res<()> {
        let key = b.electrical.resolve(pin);
        if b.pad(&key)?.net != net || role.is_some_and(|v| b.electrical.roles.get(&key) != Some(&v))
        {
            return Err(format!("E_PORT {pin} expected {net}"));
        }
        Ok(())
    };
    let ext = &notes["extras"];
    endpoint(
        ext["external"][0].as_str().ok_or("E_PORT load")?,
        "VCC",
        Some(Role::PowerIn),
    )?;
    endpoint(
        ext["external"][1].as_str().ok_or("E_PORT return")?,
        "GND",
        Some(Role::GroundIn),
    )?;
    let chip = notes["mux"]["controller"]
        .as_str()
        .ok_or("E_MODEL controller")?;
    let gpio = ext["gpio"].as_str().ok_or("E_PIN gpio")?;
    endpoint(&format!("{chip}.{gpio}"), "STATUS_N", Some(Role::Output))?;
    endpoint(&format!("{chip}.BOOT0"), "BOOT0", None)?;
    if let Some(pin) = straps(&r.mcu)?.get(1) {
        endpoint(&format!("{chip}.{pin}"), "BOOT1", Some(Role::Input))?;
    } else if b.nets.contains_key("BOOT1") {
        return Err("E_PORT unexpected BOOT1 strap".into());
    }
    endpoint(&format!("{chip}.NRST"), "NRST", None)?;
    let boot = ext["boot"].as_str().ok_or("E_PORT switch")?;
    endpoint(&format!("{boot}.A"), "VCC", None)?;
    endpoint(&format!("{boot}.B"), "BOOT0", None)?;
    let mut units = BTreeSet::new();
    let mut pins = BTreeSet::from([gpio]);
    for slot in notes["mux"]["selected"].as_array().ok_or("E_MISSING mux")? {
        let header = slot["header"].as_str().ok_or("E_PORT header")?;
        if !units.insert(slot["unit"].as_str().ok_or("E_MODEL unit")?) {
            return Err("E_PIN duplicate unit".into());
        }
        for v in slot["assignments"]
            .as_object()
            .ok_or("E_PORT assignment")?
            .values()
        {
            let pin = v["pin"].as_str().ok_or("E_PIN")?;
            let net = v["net"].as_str().ok_or("E_PORT")?;
            if !pins.insert(pin) {
                return Err(format!("E_PIN reused {pin}"));
            }
            let role = Role::parse(v["role"].as_str().ok_or("E_ROLE")?)?;
            endpoint(&format!("{chip}.{pin}"), net, Some(role))?;
            endpoint(&format!("{header}.{}", v["header_pin"]), net, None)?;
            if role == Role::OpenDrain {
                let pulls = b.nets[net]
                    .iter()
                    .filter_map(|&i| b.pads[i].id.split_once('.'))
                    .filter(|(id, _)| {
                        b.electrical
                            .devices
                            .get(*id)
                            .is_some_and(|v| v == pull.id())
                    })
                    .collect::<Vec<_>>();
                if pulls.len() != 1 {
                    return Err(format!("E_PORT pull {net}"));
                }
                endpoint(&format!("{}.1", pulls[0].0), "VCC", None)?;
            }
        }
    }
    if units.len() != r.uart + 2 {
        return Err("E_PORT incomplete interface set".into());
    }
    Ok(())
}

fn field(physical: Option<&Snapshot>, stock: &Stock, p: &mut Proposal, r: &Request) -> Res<Value> {
    let z = &mut p.notes;
    let ld = z["source"][0]
        .as_str()
        .and_then(|id| id.split_once('.'))
        .ok_or("E_PORT LDO")?
        .0
        .to_owned();
    let reg = stock.get(z["parts"][&ld]["mpn"].as_str().ok_or("E_MODEL LDO")?)?;
    let m = &reg.model["parameters"];
    let tol = number(&m["tolerance"])?;
    let vin = [
        r.supply_v * (1. - r.input_tolerance),
        r.supply_v * (1. + r.input_tolerance),
    ];
    let rail = [r.rail_v * (1. - tol), r.rail_v * (1. + tol)];
    let voltage = reg.dev.range_mv.ok_or("E_MODEL LDO range")?;
    let dropout = number(&reg.model["branches"][0]["dropout"])?;
    if tol > r.output_tolerance
        || vin[0] * 1000. < voltage.0 as f64
        || vin[1] * 1000. > voltage.1 as f64
        || vin[0] - rail[1] < dropout
    {
        return Err("E_CONFLICT LDO range, tolerance or dropout".into());
    }
    let mut loads = z["loads"].as_array().ok_or("E_PORT MCU load")?.clone();
    let core = r.core_ma / 1000.;
    let external = r.external_ma / 1000.;
    let n = loads.len();
    let reference = loads.first().ok_or("E_PORT return")?["return"].clone();
    for row in &mut loads {
        row["amps"] = json!(core / n as f64);
    }
    z["loads"] = json!(loads);
    z["load_assumption"] = json!(
        "Declared MCU current spread equally over supply pins. External and pull loads in field request."
    );
    loads.push(json!({"pin":z["extras"]["external"][0],"return":z["extras"]["external"][1],"amps":external}));
    let mut amps = core + external;
    let mut watts = json!({});
    let controller = z["mux"]["controller"]
        .as_str()
        .ok_or("E_MODEL controller")?;
    watts[controller] = json!(rail[1] * core);
    for (id, part) in z["parts"].as_object().ok_or("E_MODEL parts")? {
        if part["why"] != "i2c1" && z["extras"]["series"] != *id {
            continue;
        }
        let part = stock.get(part["mpn"].as_str().ok_or("E_MODEL resistor")?)?;
        if part.role != "R" {
            continue;
        }
        let a = rail[1] / (part.value * (1. - part.tol));
        amps += a;
        watts[id] = json!(a * rail[1]);
        loads.push(json!({"pin":format!("{id}.1"),"return":reference,"amps":a}));
    }
    let rated = number(&m["rated_a"])?;
    if amps > rated {
        return Err(format!("E_CONFLICT load {amps} A > {rated} A"));
    }
    let iq = number(&m["iq_a"]["nominal"])?;
    let supply = z["headers"]["supply"]["id"]
        .as_str()
        .ok_or("E_PORT input")?;
    let mut rows = vec![];
    for i in 0..2 {
        watts[&ld] = json!((vin[i] - rail[0]) * amps + iq * vin[i]);
        let q = json!({"op":"coupled","plating_um":20,"ambient_c":r.ambient_c[i],"h_w_m2k":10.,
            "watts":watts,"rails":[
                {"source":format!("{supply}.1"),"return":format!("{supply}.2"),"volts":vin[i],
                 "loads":[{"pin":format!("{ld}.IN"),"return":z["source"][1],"amps":amps+iq}]},
                {"source":z["source"][0],"return":z["source"][1],"volts":rail[0],"loads":loads}]});
        let Some(s) = physical else {
            rows.push(json!({"request":q,"vin_v":vin[i],"ambient_c":r.ambient_c[i]}));
            continue;
        };
        let a = physics::Cache::default().request(Some(s), &q)?;
        if !matches!(a["status"].as_str(), Some("computed" | "pass"))
            || a["feedback"]["coupled"] != true
        {
            return Err(format!(
                "E_PHYSICS incomplete electrothermal solve {}",
                a["status"]
            ));
        }
        let x = &a["metrics"];
        let drop = number(&x["max_drop_v"])?;
        let rise = number(&x["rise_k"])?;
        if drop > r.max_drop_fraction * r.rail_v
            || rise > r.max_rise_c
            || rail[0] - drop < r.rail_v * (1. - r.output_tolerance)
            || vin[i] - drop < rail[1] + dropout
            || (vin[i] - drop) * 1000. < voltage.0 as f64
        {
            return Err(format!("E_CONFLICT corner={i} drop_v={drop} rise_k={rise}"));
        }
        let mut row = json!({"ambient_c":r.ambient_c[i],"vin_v":vin[i],"rise_k":rise,
            "drop_v":drop,"vcc_lower_v":rail[0]-drop,"external_a":external});
        if r.detail {
            row["request"] = q;
            row["metrics"] = x.clone();
            row["numeric"] = a["numeric"].clone();
            row["feedback"] = a["feedback"].clone();
        }
        rows.push(row);
    }
    Ok(
        json!({"endpoints":rows,"ldo":reg.id(),"rated_a":rated,"load_a":amps,"rail_v":rail,
        "assumptions":"Static LDO tolerance, typical zero-load IQ, declared core current, both pull lines low and LED current bounded by series resistance. 20 um barrel, h=10 W/m2K. No transient or package temperature validation."}),
    )
}

pub(crate) fn run(q: &Value, out: Option<&Path>) -> Res<Value> {
    synthesize(q, out, false)
}
pub(super) fn module(q: &Value) -> Res<Value> {
    synthesize(q, None, true)
}
fn synthesize(q: &Value, out: Option<&Path>, logic_only: bool) -> Res<Value> {
    let r: Request =
        serde_json::from_value(q.clone()).map_err(|e| format!("E_QUERY mcu_design {e}"))?;
    let mut items = Vec::new();
    if let Some(record) = profile(&r.mcu)? {
        items.push(r.mcu.clone());
        items.extend(strings(&record["inventory"])?);
    }
    let pool = Stock::with_devices(&Value::Null, &items)?;
    let caps = r.validate(pool.get(&r.mcu)?)?;
    let (pull, bus) = r.pull(&pool)?;
    let intent = r.intent()?;
    let mut budget = Budget::new(&json!({"budget":{"beam":2}}))?;
    let mut log = vec![];
    let mut candidates =
        mux::generate_with_options(&intent, &pool, &mut budget, &mut log, Some(pull.value))?;
    let mut trials = vec![];
    if logic_only {
        for (i, p) in candidates.iter_mut().enumerate() {
            let check = crate::lang::compile(&p.code, true)
                .and_then(|board| verify_ports(&board, &p.notes, &r, pull))
                .and_then(|_| field(None, &pool, p, &r));
            match check {
                Ok(power) => {
                    return Ok(
                        json!({"ok":true,"status":"logic_only","qualified":false,"measured":false,
                    "mcu":r.mcu,"caps":caps["sha256"],"pull":bus,"power":power,"assignment":i,
                    "trials":trials,"mux":log,"sha256":hash(&p.code),
                    "design":{"trace":p.notes,"caps":caps,"text":p.code}}),
                    );
                }
                Err(error) => trials.push(json!({"assignment":i,"error":error})),
            }
        }
        return Ok(json!({"ok":false,"status":"logic_failed","trials":trials,"mux":log}));
    }
    let mut routed = vec![];
    for (i, p) in candidates.iter().enumerate() {
        for strategy in [
            "placement=graph",
            "cluster=bypass placement=graph",
            "cluster=bypass",
        ] {
            let code = p.code.replacen("rules ", &format!("rules {strategy} "), 1);
            let attempt = Snapshot::build(code, None).and_then(|s| {
                verify_ports(&s.d.board, &p.notes, &r, pull)?;
                fab::audit(&s.d)?;
                Ok(s)
            });
            let mut row = json!({"assignment":i,"strategy":strategy});
            match attempt {
                Ok(s) => {
                    let summary = s.summary();
                    let vias = summary["vias"].as_u64().ok_or("E_PCB vias")?;
                    let length = summary["length_um"].as_u64().ok_or("E_PCB length")?;
                    row["length_um"] = json!(length);
                    row["vias"] = json!(vias);
                    routed.push(((vias, length), i, trials.len(), s));
                }
                Err(e) => row["error"] = json!(e),
            }
            trials.push(row);
        }
    }
    // Test the lowest-cost layout first. A failed thermal or electrical
    // constraint rejects this layout only, never the entire assignment.
    routed.sort_by_key(|x| x.0);
    let mut best = None;
    for (_, i, k, s) in routed {
        let p = &mut candidates[i];
        let pi = match field(Some(&s), &pool, p, &r) {
            Ok(v) => v,
            Err(reason) => {
                trials[k]["error"] = json!(reason);
                continue;
            }
        };
        let electric = electric::cli(
            &s.code,
            &json!({"op":"review","detail":r.detail,
            "conditions":{"bus_f":r.bus_pf*1e-12,"rise_max_s":r.rise_ns*1e-9,"reset_fraction":0.7,"loads":{"VCC":pi["load_a"]}}}),
        )?;
        if electric["status"] == "fail" {
            trials[k]["error"] = json!(format!("E_ELECTRICAL {}", electric["failures"]));
            continue;
        }
        trials[k]["corners"] = json!(2);
        best = Some((i, k, s, pi, electric));
        break;
    }
    let Some((i, k, s, pi, electric)) = best else {
        return Ok(
            json!({"ok":false,"qualified":false,"measured":false,"status":"no_candidate","mux":log,"trials":trials}),
        );
    };
    let p = &candidates[i];
    let mut answer = json!({"ok":true,"status":"review_required","qualified":false,"measured":false,
        "scope":"MCU interface carrier, nominal electrical review and two load corners. Not end-to-end acceptance.",
        "missing":["crystal startup/drive","effective biased capacitance","silicon current and timing","process stackup and assembly approval"],
        "review":electric["status"],"mcu":r.mcu,"caps":caps["sha256"],"pull":bus,"power":pi,
        "selected":trials[k],"attempts":trials.len(),"erc":s.d.board.electrical.status(),"nets":s.d.board.nets.len(),
        "parts":s.d.board.parts.len(),"external":p.notes["extras"]["external"],"sha256":hash(&s.code)});
    if let Some(dir) = out {
        answer["export"] = fab::export(&s.d, &s.code, dir, true)?;
    }
    if r.detail {
        answer["design"] = json!({"text":s.code,"summary":s.summary(),"trace":p.notes,"caps":caps,"electrical":electric});
        answer["trials"] = Value::Array(trials);
        answer["mux"] = json!(log);
    }
    Ok(answer)
}

#[cfg(test)]
mod tests {
    use super::*;
    fn scenario() -> Request {
        serde_json::from_value(json!({"op":"mcu_design","mcu":"STM32F103C8T6",
            "bits":32,"flash_kib":32,"sram_kib":8,"uart":1,"clock_hz":8000000,
            "bus_hz":400000,"bus_pf":100.,"rise_ns":300.,"supply_v":5.,"input_tolerance":0.05,
            "rail_v":3.3,"output_tolerance":0.03,"external_ma":50.,"core_ma":10.,
            "ambient_c":[0.,40.],"max_rise_c":30.,"max_drop_fraction":0.03,
            "board":{"size":["56mm","44mm"],"layers":4,"gap":"0.15mm","width":"0.15mm"}}))
        .unwrap()
    }

    #[test]
    fn pull_limits_and_mcu_resource_rejection() {
        let s = Stock::load(&Value::Null).unwrap();
        let mut r = scenario();
        let p = s.get(&r.mcu).unwrap();
        r.validate(p).unwrap();
        let (a, _) = r.pull(&s).unwrap();
        r.bus_pf *= 1.6;
        let (b, metrics) = r.pull(&s).unwrap();
        assert!(b.value < a.value);
        assert!(number(&metrics["rise_ns_at_max_r"]).unwrap() <= r.rise_ns);
        r.rise_ns = 1.;
        assert!(matches!(r.pull(&s),Err(e) if e.starts_with("E_CONFLICT")));
        r.sram_kib = 512;
        assert!(r.validate(p).unwrap_err().contains("sram_kib"));
    }

    #[test]
    fn mux_extension_does_not_change_legacy_intent() {
        let s = Stock::load(&Value::Null).unwrap();
        let r = scenario();
        let x = r.intent().unwrap();
        let (a, _) = r.pull(&s).unwrap();
        let mut b = Budget::new(&json!({"budget":{"beam":1}})).unwrap();
        let old = mux::generate(&x, &s, &mut b, &mut vec![]).unwrap();
        let new = mux::generate_with_options(&x, &s, &mut b, &mut vec![], Some(a.value)).unwrap();
        assert_eq!(old[0].notes["extras"], Value::Null);
        let board = crate::lang::compile(&new[0].code, true).unwrap();
        assert_eq!(board.electrical.status(), "pass");
        assert_eq!(board.electrical.roles["J1.3"], Role::PowerIn);
        assert_eq!(board.electrical.roles["J1.4"], Role::GroundIn);
        assert!(board.nets.contains_key("STATUS_N"));
        assert!(!new[0].code.contains("| at("));
        let mut blocked = scenario();
        blocked.uart = 3;
        let x = blocked.intent().unwrap();
        assert!(
            mux::generate_with_options(&x, &s, &mut b, &mut vec![], Some(a.value))
                .unwrap()
                .is_empty()
        );
    }
}
