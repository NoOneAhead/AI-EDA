//! Physical projection of fully expanded hierarchy leaves. No placement or
//! device definitions are accepted from the caller.
use super::*;
use assembly::{Assembly, Assignment};
mod edge;

// A standalone debug module does not own the MCU mux. Require both
// modules to describe the same target, including its voltage reference.
fn validate_debug_ports(ir: &Value) -> Res<()> {
    let hierarchy = &ir["hierarchy"]["instances"];
    for (path, instance) in hierarchy.as_object().ok_or("E_MODULE hierarchy")? {
        let Some(policy) = instance["constraints"].get("swd") else {
            continue;
        };
        let nets = &instance["nets"];
        let mux = &ir["mux"];
        let mut selected = mux["groups"]
            .as_array()
            .ok_or("E_SWD add a target MCU and a debug mux")?
            .iter()
            .filter(|r| r["kind"] == "debug");
        let group = selected
            .next()
            .ok_or("E_SWD select SWD on the target MCU")?;
        let bom = ir["bom"].as_object().ok_or("E_SWD parts")?;
        let mut targets = bom.iter().filter(|(_, p)| p["mpn"] == mux["mpn"]);
        let (cpu, _) = targets.next().ok_or("E_SWD target MCU")?;
        let target = &hierarchy[text(&ir["owner"], cpu)?]["nets"];
        let mut headers = bom
            .iter()
            .filter(|(id, _)| ir["owner"][id.as_str()] == *path);
        let (_, header) = headers.next().ok_or("E_SWD port")?;
        let code = text(policy, "mpn")?;
        let book = assembly::Book::read("connectors", "ConnectorParts/1")?;
        let part = book.get(code)?;
        require(
            selected.next().is_none()
                && targets.next().is_none()
                && headers.next().is_none()
                && group["unit"] == "SWD"
                && ["SWDIO", "SWCLK"]
                    .iter()
                    .all(|&n| nets[n] == group["bind"][n])
                && target["VCC"] == nets["VCC"]
                && target["GND"] == nets["GND"]
                && header["mpn"] == policy["mpn"]
                && book.interfaces[code]["rows"] == 1
                && part.pads_um.len() == 4
                && part.parameters["pitch_um"] == policy["pitch_um"]
                && part.pads_um.windows(2).all(|p| {
                    p[0][1] == p[1][1]
                        && policy["pitch_um"] == i64::from(p[1][0]) - i64::from(p[0][0])
                })
                && policy["reference"] == "sense_only"
                && policy["pins"] == json!(["VTREF", "GND", "SWDIO", "SWCLK"])
                && header["pins"].as_object().is_some_and(|pins| {
                    pins.len() == 4
                        && ["VCC", "GND", "SWDIO", "SWCLK"]
                            .iter()
                            .enumerate()
                            .all(|(i, &n)| {
                                nets[n].is_string()
                                    && pins
                                        .values()
                                        .any(|p| p["pad"] == i + 1 && p["net"] == nets[n])
                            })
                }),
            "E_SWD check MCU rail, ground, SWDIO and SWCLK against the target debug mux",
        )?;
    }
    Ok(())
}

pub(super) fn compile(
    instances: &Value,
    size: [u64; 2],
    layers: usize,
    ir: Value,
) -> Res<(Value, Value, Value)> {
    require(
        ir["holes"].as_array().is_some_and(Vec::is_empty)
            && ir["bom"]
                .as_object()
                .is_some_and(|b| (1..=512).contains(&b.len())),
        "populated module assembly without fixed holes",
    )?;
    validate_debug_ports(&ir)?;
    for instance in instances.as_array().ok_or("E_MODULE instances")? {
        if instance.get("mpn").is_some() {
            // Device pads can share a net, e.g. ground or negative feedback.
            // The assembled pad roles, shorts and sources are checked below.
            continue;
        }
        let ports = instance["bind"].as_object().ok_or("E_MODULE ports")?;
        let mut bound = Map::new();
        for (port, value) in ports {
            let net = value.as_str().ok_or("E_MODULE scalar binding")?;
            if (port == "GND") != (net == "GND") {
                return Err(declaration::port(
                    instance,
                    port,
                    "explicit ground required",
                    json!({"net":net,"ground_port":"GND","ground_net":"GND"}),
                ));
            }
            if let Some(other) = bound.insert(net, port) {
                return Err(declaration::port(
                    instance,
                    port,
                    "distinct ports required",
                    json!({"net":net,"ports":[other,port]}),
                ));
            }
        }
    }
    let material = match layers {
        2 => board::two_layer::selection()?.clone(),
        4 => {
            let (_, entry) = assembly::stock::stocks()?
                .into_iter()
                .next()
                .ok_or("E_PROJECT material")?;
            assembly::stock::stock(entry)?
        }
        6 => assembly::stock::six_layer()?,
        8 => assembly::stock::eight_layer()?,
        10 => assembly::stock::ten_layer_1270()?,
        _ => return Err(format!("E_MODULE_BOARD unsupported layer count {layers}")),
    };
    let mut spec = json!({"op":"module_assembly","size_um":size,"layers":layers,
        "composition":{"instances":instances,"ir":ir},"material":material});
    if layers >= 4 {
        spec["plane_policy"] = json!("bypass");
    }
    Ok((
        spec,
        ir["hierarchy"].clone(),
        json!({"scope":"physical connectivity and manufacturing review"}),
    ))
}

// Prefer the sealed board envelope, then qualified geometry from the same device projection.
// A discrete header can also be offered as a change of termination. Reuse
// the nominal body only when both catalog projections describe the same
// passive through-hole part. Keep existing carrier and timing seals intact.
fn header_bounds(device: &Value, through: &Value) -> Res<[i32; 3]> {
    let name = text(device, "mpn")?;
    let (book, raw) = assembly::Book::document("connectors", "ConnectorParts/1")?;
    let card = book.get(name)?;
    let params = &device["parameters"];
    let bore: [i32; 3] = parse(through)?;
    let port = &book.interfaces[name];
    require(
        params["connector_sha256"] == crate::fab::hash(&raw)
            && params["type"] == "connector"
            && params["pitch_um"] == card.parameters["pitch_um"]
            && params["hole_um"] == bore[1]
            && port["entry"] == "vertical"
            && port["unshrouded"] == true
            && port["nominal_board_um"].is_null()
            && card.matches_header(device, bore)?,
        "E_MODULE catalog header geometry or connector digest",
    )?;
    Ok([card.body_um[0], card.body_um[1], card.height_um])
}

fn dimensions(device: &Value, models: &Value, through: &Value) -> Res<Option<[i32; 3]>> {
    if device["parameters"].get("connector_sha256").is_some() {
        return header_bounds(device, through).map(Some);
    }
    let mpn = text(device, "mpn")?;
    if let Some(m) = models.get(mpn) {
        require(
            m["package"] == device["package"]
                && m["document_sha256"].as_str().is_some_and(|s| s.len() == 64),
            "module envelope identity",
        )?;
        if let Some(url) = m.get("manufacturer_url") {
            let local = format!("system/evidence/{mpn}.json");
            let raw = std::fs::read_to_string(crate::catalog::root()?.join(&local))
                .map_err(|_| "E_MODULE missing envelope evidence")?;
            let doc: Value =
                serde_json::from_str(&raw).map_err(|_| "E_MODULE envelope evidence")?;
            require(
                m["source"] == format!("library/{local}")
                    && m["document_sha256"] == crate::fab::hash(&raw)
                    && doc["mpn"] == mpn
                    && doc["units"] == "um"
                    && doc["url"] == *url
                    && doc["page"] == m["page"],
                "module envelope evidence identity",
            )?;
            let nominal: [i32; 3] = parse(&doc["nominal"])?;
            let spread: [i32; 3] = parse(&doc["plus_minus"])?;
            for (i, (x, t)) in nominal.into_iter().zip(spread).enumerate() {
                require(
                    (0..x).contains(&t)
                        && x <= 100000
                        && m["dimensions"][i] == json!([x - t, x, x + t]),
                    "module dimension tolerance",
                )?;
            }
        }
        return parse(&json!([
            m["dimensions"][0][2],
            m["dimensions"][1][2],
            m["dimensions"][2][2]
        ]))
        .map(Some);
    }
    crate::knowledge::body_um(mpn, text(device, "sha256")?)
        .map_err(|e| format!("{e} envelope {mpn}"))
}

type Link = (String, String, i32, i32);

fn propagate_actuation_axis(parameters: &Value, id: &str, mpn: &str, src: &mut Value) -> Res<()> {
    let Some(raw) = parameters.get("actuation_axis") else {
        return Ok(());
    };
    let axis = raw
        .as_str()
        .filter(|s| matches!(*s, "+z" | "-z" | "+x" | "-x" | "+y" | "-y"))
        .ok_or_else(|| {
            format!(
                "E_MODULE invalid actuation_axis {raw} on {id} ({mpn}): expected one of +z, -z, +x, -x, +y, -y"
            )
        })?;
    src["actuation_axis"] = json!(axis);
    Ok(())
}

fn ordinal(ir: &Value, pin: &str) -> Res<String> {
    let (id, label) = pin.split_once('.').ok_or("E_MODULE terminal")?;
    let pins = &ir["bom"][id]["pins"];
    let index = if let Ok(i) = label.parse::<usize>() {
        i
    } else {
        parse(&pins[label]["pad"])?
    };
    require(
        index > 0 && pins.as_object().is_some_and(|p| index <= p.len()),
        "missing module pad",
    )?;
    Ok(format!("{id}.{index}"))
}

struct DerivedRail {
    pin: String,
    net: String,
    mv: u32,
    inputs: Vec<String>,
}

// A sealed source role is a regulated output, not another external input.
// Only promote it once every input can be traced back to a supplied net.
// Input voltage windows are checked separately at their bypass contracts.
fn energize(sources: &mut Map<String, u32>, mut pending: Vec<DerivedRail>) -> Res<()> {
    while !pending.is_empty() {
        let Some(i) = pending
            .iter()
            .position(|p| p.inputs.iter().all(|net| sources.contains_key(net)))
        else {
            let first = &pending[0];
            let missing = first
                .inputs
                .iter()
                .find(|n| !sources.contains_key(*n))
                .unwrap();
            return Err(format!(
                "E_MODULE_POWER terminal={} net={} missing or cyclic upstream supply {missing}",
                first.pin, first.net
            ));
        };
        let p = pending.remove(i);
        if p.net == "GND" || sources.insert(p.net.clone(), p.mv).is_some() {
            return Err(format!(
                "E_MODULE_POWER terminal={} net={} conflicting sources",
                p.pin, p.net
            ));
        }
    }
    Ok(())
}

struct Cards {
    book: assembly::Book,
    analog: assembly::Book,
    models: Value,
    orders: crate::components::Envelopes,
    evidence: Map<String, Value>,
}

impl Cards {
    fn new() -> Res<Self> {
        Ok(Self {
            book: carrier::catalog_book()?,
            analog: assembly::Book::read("analog", "AnalogParts/1")?,
            models: crate::system::sealed("envelopes")?,
            orders: Default::default(),
            evidence: Map::new(),
        })
    }

    fn resolve(
        &mut self,
        id: &str,
        mpn: &str,
        digest: Option<&Value>,
    ) -> Res<std::sync::Arc<crate::catalog::Device>> {
        let Self {
            book,
            analog,
            models,
            orders,
            evidence,
        } = self;
        let device = crate::catalog::load(mpn, false)?;
        let mut d = device.raw.clone();
        d["sha256"] = json!(device.digest);
        require(
            digest.is_none_or(|h| d["sha256"] == *h),
            "stale module device",
        )?;
        if let Some(card) = analog.parts.remove(mpn) {
            if !card.matches_device(&d)? || book.parts.contains_key(mpn) {
                return Err(format!(
                    "E_MODULE {id} ambiguous or incompatible assembly card for {mpn}"
                ));
            }
            book.parts.insert(mpn.into(), card);
        }
        if book.interfaces["envelope_um"].get(mpn).is_none() && !book.parts.contains_key(mpn) {
            let size = if device.tier.has_inline_envelope() {
                let body: [i32; 2] = parse(&d["body_um"])?;
                let height: i32 = parse(&d["height_um"])?;
                [body[0], body[1], height]
            } else {
                match dimensions(&d, models, &book.interfaces["pth_um"])? {
                    Some(size) => size,
                    None => {
                        let (bounds, record) = orders.dimensions(&d)?;
                        evidence.insert(mpn.to_owned(), record);
                        bounds
                    }
                }
            };
            book.interfaces["envelope_um"][mpn] = json!(size);
        }
        carrier::catalog_part(book, &d)?;
        let card = book.get(mpn)?;
        card.screen(150, 100, 300)?;

        Ok(device)
    }

    fn summary(&mut self, mpn: &str) -> V {
        let device = self.resolve(mpn, mpn, None)?;
        let d = &device.raw;
        let card = self.book.get(mpn)?;
        let pins = d["pins"].as_array().ok_or("E_MODULE pins")?;
        let mut v = json!({"available":true,"mpn":mpn,"package":d["package"],
            "land_pattern":card.package,"body_um":card.body_um,"height_um":card.height_um,
            "pins":pins.iter().take(16).map(|p|json!([p["number"],p["name"],p["role"]])).collect::<Vec<_>>(),
            "pins_omitted":pins.len().saturating_sub(16),"device_sha256":device.digest});
        for k in ["bypass", "tie"] {
            if let Some(rule) = d["constraints"].get(k) {
                v[k] = rule.clone()
            }
        }
        if let Some(p) = d["parameters"].get("value") {
            v["value"] = p.clone();
        }
        if let Some(info) = self.evidence.get(mpn) {
            v["indexed"] = json!({"revision":info["revision"],"layout":info["layout"],
                "manufacturing":info["manufacturing"]});
        }
        match device.tier {
            crate::catalog::LibraryTier::Provisional => {
                v["provisional"] = json!(true);
                v["library_tier"] = json!("provisional");
            }
            crate::catalog::LibraryTier::Verified => {
                v["library_tier"] = json!("verified");
                v["verification"] = d["verification"].clone();
            }
            crate::catalog::LibraryTier::ThirdPartyKicad => {
                v["library_tier"] = json!("third_party_kicad");
                v["license"] = d["license"].clone();
                v["attribution"] = d["attribution"].clone();
            }
            crate::catalog::LibraryTier::Core => {}
        }
        Ok(v)
    }
}

pub(super) fn part_catalog(parts: &[String]) -> V {
    let mut cards = Cards::new()?;
    Ok(json!(
        parts
            .iter()
            .map(|name| cards
                .summary(name)
                .unwrap_or_else(|error| json!({"mpn":name,"available":false,"error":error})))
            .collect::<Vec<_>>()
    ))
}

pub(super) fn assemble(spec: &Value) -> Res<(Assembly, Vec<Link>)> {
    let (mut a, links) = assemble_with_ports(spec, None)?;
    layout::terminate(spec, &mut a)?;
    Ok((a, links))
}

// A mixed carrier supplies VCC and the far ends of the explicitly bound nets.
// Catalog, NC, ordinal, bypass, ERC and package checks are shared with standalone projects.
pub(in crate::hdi) fn assemble_with_ports(
    spec: &Value,
    host: Option<(u32, &Map<String, Vec<String>>)>,
) -> Res<(Assembly, Vec<Link>)> {
    use crate::erc::Role;
    let mut a = Assembly::default();
    let ir = &spec["composition"]["ir"];
    let mut cards = Cards::new()?;
    if host.is_some() {
        // Shared order codes must use the same board book as the host. The
        // ordinal, body, pin functions and copper are still checked below.
        let parts = ir["bom"].as_object().ok_or("E_MODULE component list")?;
        let rules = crate::system::sealed("peripheral_loads")?;
        for (name, list) in rules["imports"]
            .as_object()
            .ok_or("E_MODULE peripheral imports")?
        {
            let ids: Vec<String> = parse(list)?;
            if !parts
                .values()
                .any(|row| ids.iter().any(|id| row["mpn"] == *id))
            {
                continue;
            }
            let schema = match name.as_str() {
                "usb_parts" => "UsbParts/1",
                _ => return Err("E_MODULE unknown peripheral import".into()),
            };
            let mut source = assembly::Book::read(name, schema)?;
            for id in ids {
                let card = source
                    .parts
                    .remove(&id)
                    .ok_or("E_MODULE missing peripheral land")?;
                require(
                    cards.analog.parts.insert(id, card).is_none(),
                    "peripheral land shadow",
                )?;
            }
        }
    }
    let mut roles = Map::new();
    for (key, role) in parse::<Vec<(String, String)>>(&ir["roles"])? {
        require(
            roles
                .insert(ordinal(ir, &key)?, Role::parse(&role)?)
                .is_none(),
            "duplicate terminal role",
        )?;
    }
    let mut sources = Map::new();
    if let Some((mv, _)) = host {
        sources.insert("VCC".to_string(), mv);
        sources.insert("GND".to_string(), 0);
        require(
            roles.is_empty(),
            "external pin roles on a supplied assembly",
        )?;
    }
    let mut outputs = Map::new();
    let mut drive = |net: &str, term: &str| -> Res<()> {
        if net == "GND" {
            return Err(format!("E_MODULE_NET terminal={term} output grounded"));
        }
        if let Some(other) = outputs.insert(net.to_owned(), term.to_owned()) {
            return Err(format!(
                "E_MODULE_NET terminal={term} net={net} also driven by {other}"
            ));
        }
        Ok(())
    };
    let mut derived = vec![];
    let mut consumers = Map::new();
    let mut bypass = Map::new();
    let mut capacitors = Map::new();
    let mut isolated_grounds = Set::new();
    let mut ground_in_terms = vec![];
    for (id, row) in ir["bom"].as_object().ok_or("E_MODULE component list")? {
        let mpn = text(row, "mpn")?;
        let device = cards.resolve(id, mpn, Some(&row["sha256"]))?;
        let d = &device.raw;
        let card = cards.book.get(mpn)?;
        let mut pins = Assignment::default();
        let mut nets = Set::new();
        let mut overrides = vec![];
        let mut power = Set::new();
        let mut supply_inputs = vec![];
        let mut regulators = vec![];
        let devices = d["pins"].as_array().ok_or("E_MODULE pins")?;
        for (i, p) in devices.iter().enumerate() {
            let label = text(p, "name")?;
            let pin = &row["pins"][label];
            require(
                pin["pad"] == i + 1 && card.functions.get(i).is_some_and(|f| f == label),
                "module ordinal",
            )?;
            let net = text(pin, "net")?;
            let term = format!("{id}.{}", i + 1);
            let role = device.pins[i].1;
            let gpio = role == Role::Gpio;
            if role == Role::Nc && net != "-" {
                return Err(format!("E_MODULE_NET terminal={term} {label} must be NC"));
            }
            if net == "-" {
                if !matches!(role, Role::Passive | Role::Gpio | Role::Io | Role::Nc) {
                    return Err(format!("E_MODULE_NET terminal={term} {label} cannot be NC"));
                }
                pins.pin(i + 1, "")?;
                continue;
            }
            if gpio {
                let declared = roles
                    .remove(&term)
                    .ok_or("E_MUX undeclared GPIO direction")?;
                require(net != "GND", "GPIO supply short")?;
                let mode = match declared {
                    Role::Output => {
                        drive(net, &term)?;
                        "output"
                    }
                    Role::Input => "input",
                    Role::Io => "signal",
                    _ => return Err("E_MUX GPIO direction".into()),
                };
                overrides.push((i, mode));
            } else if let Some(declared) = roles.remove(&term) {
                let ptype = d["parameters"]["type"].as_str();
                require(
                    role == Role::Passive
                        && (card.pth_um.get(i).is_some_and(|v| v[1] > 0)
                            || ptype == Some("connector")
                            || (matches!(declared, Role::Source(_))
                                && matches!(ptype, Some("inductor" | "resistor" | "diode" | "schottky")))),
                    "external supply terminal",
                )?;
                if declared == Role::Output {
                    drive(net, &term)?;
                    overrides.push((i, "output"));
                } else {
                    let mv = match declared {
                        Role::Ground if net == "GND" => 0,
                        Role::Source(mv) if net != "GND" && mv > 0 => mv,
                        _ => return Err("E_MODULE external pin role".into()),
                    };
                    if sources.insert(net.to_owned(), mv).is_some() {
                        return Err(format!(
                            "E_MODULE_POWER terminal={term} net={net} conflicting sources"
                        ));
                    }
                    overrides.push((i, "source"));
                }
            }
            match role {
                Role::PowerIn => {
                    let range: [u32; 2] = parse(&d["supply_mv"])?;
                    supply_inputs.push(net.to_owned());
                    consumers.insert(term, (net.to_owned(), range));
                    power.insert(label);
                }
                Role::Source(mv) => {
                    let declared_mv = d["parameters"]["vout_mv"] == mv
                        || d["parameters"]["vref_mv"] == mv
                        || d["library_tier"] == "verified";
                    if host.is_some() || !declared_mv || !card.matches_device(d)? {
                        return Err(format!(
                            "E_MODULE_POWER terminal={term} unsupported regulated source"
                        ));
                    }
                    regulators.push((term.clone(), net.to_owned(), mv));
                    consumers.insert(term, (net.to_owned(), [mv, mv]));
                    let has_out_bypass = d["constraints"]["bypass"]
                        .as_array()
                        .is_some_and(|rows| rows.iter().any(|r| r["pin"] == label));
                    if has_out_bypass {
                        power.insert(label);
                    }
                }
                Role::Ground => {
                    isolated_grounds.insert(net.to_owned());
                    sources.entry(net.to_owned()).or_insert(0);
                    overrides.push((i, "source"));
                }
                Role::GroundIn => {
                    ground_in_terms.push((term.clone(), net.to_owned()));
                }
                Role::Output => drive(net, &term)?,
                Role::Passive | Role::Input | Role::Io | Role::Gpio | Role::OpenDrain | Role::CapOut => (),
                _ => return Err(format!("E_MODULE unhandled role {id}.{label}")),
            }
            nets.insert(net);
            pins.pin(i + 1, net)?;
        }
        for (pin, net, mv) in regulators {
            if supply_inputs.is_empty() {
                return Err(format!(
                    "E_MODULE_POWER terminal={pin} missing regulated supply input"
                ));
            }
            derived.push(DerivedRail {
                pin,
                net,
                mv,
                inputs: supply_inputs.clone(),
            });
        }
        if nets.len() <= 1 {
            return Err(format!(
                "E_MODULE_NET terminal={id} shorted or fewer than two distinct nets"
            ));
        }
        if devices.len() == 2 && devices.iter().all(|p| p["role"] == "passive") {
            capacitors.insert(
                format!("{id}.1"),
                (
                    d["parameters"]["value"].clone(),
                    row["pins"][text(&devices[1], "name")?]["net"].clone(),
                ),
            );
        }
        for pair in d["constraints"]["tie"].as_array().into_iter().flatten() {
            let [a, b]: [String; 2] = parse(pair)?;
            let first = text(&row["pins"][&a], "net")?;
            let second = text(&row["pins"][&b], "net")?;
            if first == "-" || first != second {
                return Err(format!(
                    "E_MODULE_POWER terminal={id}.{b} net={second} tie={id}.{a} peer_net={first} supply tie mismatch"
                ));
            }
        }
        for rule in d["constraints"]["bypass"].as_array().into_iter().flatten() {
            let label = text(rule, "pin")?;
            let lead = ordinal(ir, &format!("{id}.{label}"))?;
            let ret_net = text(&row["pins"][text(rule, "return")?], "net")?.to_owned();
            require(
                consumers.contains_key(&lead)
                    && rule["value"].is_string()
                    && !ret_net.is_empty()
                    && ret_net != "-"
                    && bypass
                        .insert(
                            (lead, text(rule, "value")?.to_string()),
                            (rule.clone(), ret_net),
                        )
                        .is_none(),
                "invalid module bypass contract",
            )?;
            power.remove(label);
        }
        require(power.is_empty(), "power pin without bypass contract")?;
        a.add(&cards.book, id, mpn, pins)?;
        {
            let src = &mut a.parts.last_mut().ok_or("E_MODULE source part")?["package"]["source"];
            if d["parameters"]["type"] == "connector" && !card.pth_um.iter().any(|v| v[1] > 0) {
                src["connector"] = json!(true);
                if let Some(style) = d["parameters"].get("style").filter(|v| v.is_string()) {
                    src["connector_style"] = style.clone();
                }
            }
            propagate_actuation_axis(&d["parameters"], id, mpn, src)?;
        }
        if let Some(record) = cards.evidence.get(mpn) {
            a.parts.last_mut().ok_or("E_MODULE source part")?["package"]["source"]["component"] =
                record.clone();
        }
        for (i, role) in overrides {
            a.parts.last_mut().ok_or("E_MODULE source part")?["package"]["sites"][i][2] =
                json!(role);
        }
    }
    require(roles.is_empty(), "unknown terminal role")?;
    for (term, net) in ground_in_terms {
        if net != "GND" && !isolated_grounds.contains(&net) {
            return Err(format!(
                "E_MODULE_POWER terminal={term} net={net} expected GND"
            ));
        }
    }
    for (_, ret_net) in bypass.values() {
        require(
            ret_net == "GND" || isolated_grounds.contains(ret_net),
            "invalid module bypass contract",
        )?;
    }
    energize(&mut sources, derived)?;
    for (net, term) in outputs {
        if sources.contains_key(&net) {
            return Err(format!(
                "E_MODULE_NET terminal={term} net={net} output tied to supply"
            ));
        }
    }
    let mut links = vec![];
    for (cap, lead) in parse::<Vec<(String, String)>>(&ir["bypass"])? {
        let cap = ordinal(ir, &cap)?;
        let lead = ordinal(ir, &lead)?;
        let (value, ret) = capacitors.remove(&cap).ok_or("E_MODULE bypass capacitor")?;
        let (rule, expected_ret) = bypass
            .remove(&(
                lead.clone(),
                value.as_str().ok_or("E_MODULE capacitance")?.to_owned(),
            ))
            .ok_or_else(|| {
                format!("E_MODULE_BYPASS terminal={cap} no matching {value} requirement on {lead}")
            })?;
        let (net, [lo, hi]) = consumers.get(&lead).cloned().ok_or("E_MODULE power pin")?;
        if !sources.get(&net).is_some_and(|v| (lo..=hi).contains(v))
            || sources.get(&expected_ret) != Some(&0)
        {
            let mv = sources
                .get(&net)
                .map_or_else(|| "missing".to_string(), u32::to_string);
            return Err(format!(
                "E_MODULE_POWER terminal={lead} net={net} supply_mv={mv} expected {lo}..{hi} mV with {expected_ret} return"
            ));
        }
        if !a.nets[&net].contains(&cap) || ret != expected_ret || value != rule["value"] {
            return Err(format!(
                "E_MODULE_BYPASS terminal={cap} expected {net} to {expected_ret} for {lead}"
            ));
        }
        links.push((
            cap,
            lead,
            parse(&rule["center_um"])?,
            parse(&rule["trace_um"])?,
        ));
    }
    if let Some((lead, value)) = bypass.keys().next() {
        return Err(format!("E_MODULE_BYPASS terminal={lead} missing {value}"));
    }
    let mut nets: Map<String, Vec<String>> = parse(&ir["nets"])?;
    for members in nets.values_mut() {
        for pin in members {
            *pin = ordinal(ir, pin)?;
        }
    }
    for v in a.nets.values_mut().chain(nets.values_mut()) {
        v.sort();
    }
    let mut nc = parse::<Vec<String>>(&ir["nc"])?
        .iter()
        .map(|p| ordinal(ir, p))
        .collect::<Res<Vec<_>>>()?;
    nc.sort();
    a.nc.sort();
    for (net, terminals) in &a.nets {
        if terminals.len() < 2 && !host.is_some_and(|(_, p)| p.contains_key(net)) {
            return Err(format!(
                "E_MODULE_NET net={net} terminal={} needs another endpoint",
                terminals.join(",")
            ));
        }
    }
    require(
        a.nets.contains_key("GND") && a.nets == nets && a.nc == nc,
        "missing GND or mismatched module net",
    )?;
    for net in parse::<Vec<String>>(&ir["test"])? {
        require(
            a.nets.contains_key(&net) || host.is_some_and(|(_, p)| p.contains_key(&net)),
            "unknown test net",
        )?;
    }
    let lib = library()?;
    let versions = revision::automatic_revisions(&a, &lib)?;
    a.parts = revision::apply(&a, &lib, &versions)?;
    Ok((a, links))
}

pub(in crate::hdi) fn unplaced(spec: &Value) -> Res<Deck> {
    let (a, links) = assemble(spec)?;
    carrier::compose::source(&plan(spec, &a, &links)?)
}

fn plan(spec: &Value, a: &Assembly, links: &[Link]) -> V {
    let size: Pt = parse(&spec["size_um"])?;
    let mut edges = json!({});
    let mut sides = if size.0 >= size.1 {
        ["left", "right", "top", "bottom"]
    } else {
        ["top", "bottom", "left", "right"]
    };
    let connectors: Vec<_> = a
        .parts
        .iter()
        .filter(|p| {
            p["package"]["source"]["connector"] == true
                || p["package"]["lands"]
                    .as_object()
                    .is_some_and(|lands| lands.values().any(|land| land.get("pth_um").is_some()))
        })
        .collect();
    access::orient(spec, size, &mut sides, connectors.len())?;
    for (p, side) in connectors.into_iter().zip(sides.iter().cycle()) {
        // Distribute external connectors across opposing edges. This keeps
        // room for fixture access even where route length alone favours a cluster.
        edges[text(p, "id")?] = analog::edge_options(size, side);
    }
    let layers: usize = parse(&spec["layers"])?;
    let place_budget = 1_200_000usize.max(a.parts.len() * 45_000).min(5_000_000);
    let net_budget = if layers >= 6 || a.parts.len() > 24 {
        100_000
    } else {
        30_000
    };
    let min_finished_um = spec["material"]["drill_design"]["through_um"][1]
        .as_i64()
        .map(|v| (v as i32).min(250))
        .unwrap_or(250);
    let mut q = json!({"op":"arrange","board":{"size":size,"process":"ML23","grid":100,"line":150,"gap":150,
        "min_finished_um":min_finished_um,"ground":"GND","planes":{},"parts":a.parts,"strategy":"center","budget":net_budget,
        "rules":{"edge_um":400,"probe_opening_um":600,
        "drill_reserve_um":carrier::project::drill::pair_reserve(&spec["material"]["drill_design"])?}},
        "placement":{"step":300,"budget":place_budget,"beam":4,"edge":edges}});
    if links.len() > 1 {
        for (net, pins) in &a.nets {
            if links.iter().any(|(_, lead, _, _)| pins.contains(lead)) {
                q["board"]["rules"]["priority"][net] = json!(1);
            }
        }
    }
    q["placement"]["near"] = json!(
        links
            .iter()
            .map(|(x, y, r, _)| (x, y, r))
            .collect::<Vec<_>>()
    );
    if links.len() > 1 && layers == 4 && spec.get("plane_policy").is_none() {
        q["board"]["planes"] = json!({"2":"GND"});
    } else if !links.is_empty() && spec["plane_policy"] == "bypass" {
        // Allocate the internal planes to the return and the rail serving
        // the most local bypass requirements, then prefer greater fanout.
        let (_, _, _, rail) = a
            .nets
            .iter()
            .map(|(net, pins)| {
                let loads = links
                    .iter()
                    .filter(|(_, lead, _, _)| pins.contains(lead))
                    .count();
                (loads, pins.len(), std::cmp::Reverse(net), net)
            })
            .filter(|(loads, ..)| *loads > 0)
            .max()
            .ok_or("E_MODULE_POWER missing bypass rail")?;
        q["board"]["planes"] = match layers {
            6 => json!({"2":"GND","3":rail,"5":"GND"}),
            8 => json!({"2":"GND","4":rail,"5":"GND","7":"GND"}),
            _ => json!({"2":"GND","3":rail}),
        };
    } else if spec["plane_policy"] == "bypass" {
        q["board"]["planes"] = match layers {
            6 => json!({"2":"GND","5":"GND"}),
            8 => json!({"2":"GND","5":"GND","7":"GND"}),
            _ => json!({"2":"GND","3":"GND"}),
        };
    }
    if layers == 2 {
        board::two_layer::apply(&mut q, &spec["material"])?;
    } else {
        if layers == 4 && spec["material"].get("line_gap_um").is_some() {
            assembly::heavy::install(&mut q["board"], &spec["material"])?;
        } else {
            assembly::stock::apply(&mut q["board"], &spec["material"])?;
            if let Some(pair) = spec["material"].get("line_gap_um") {
                let [line, gap]: [i32; 2] = parse(pair)?;
                q["board"]["line"] = json!(line);
                q["board"]["gap"] = json!(gap);
            } else if (layers >= 8
                || (layers == 4 && spec["material"]["laminate"]["entry"] == 4160))
                && let Some(req_mm) = spec
                    .get("common")
                    .and_then(|c| c.get("minimum_trace_gap_mm"))
                && let Ok([lw, gw]) = parse::<[f64; 2]>(req_mm)
                && lw.is_finite()
                && gw.is_finite()
            {
                let snap = |mm: f64| {
                    let um = (mm * 1000.0).ceil() as i32;
                    ((um.clamp(100, 150) + 1) / 2) * 2
                };
                q["board"]["line"] = json!(snap(lw));
                q["board"]["gap"] = json!(snap(gw));
            }
        }
        if spec["plane_policy"] == "bypass" {
            q["board"]["rules"]["mask_dam_um"] = json!(100);
        }
    }
    if let Some(common) = spec.get("common") {
        carrier::project::check_rules(common, spec, &q["board"])?;
    }
    layout::constrain(spec, &mut q)?;
    Ok(q)
}

fn logic(a: &Assembly) -> Value {
    json!({"bom":a.bom,"nets":a.nets,"nc":a.nc})
}

fn gaps_for(has_provisional: bool) -> Value {
    if has_provisional {
        json!([
            "application_function",
            "source_and_load",
            "power_and_temperature",
            "component_ratings",
            "provisional_device_unqualified"
        ])
    } else {
        json!([
            "application_function",
            "source_and_load",
            "power_and_temperature",
            "component_ratings"
        ])
    }
}

pub(in crate::hdi) struct TierSummary {
    pub provisional: Map<String, Value>,
    pub verified: Map<String, Value>,
    pub kicad: Map<String, Value>,
}

pub(in crate::hdi) fn tier_parts(spec: &Value) -> Res<TierSummary> {
    let mut provisional = Map::new();
    let mut verified = Map::new();
    let mut kicad = Map::new();
    let Some(bom) = spec["composition"]["ir"]["bom"].as_object() else {
        return Ok(TierSummary {
            provisional,
            verified,
            kicad,
        });
    };
    let mut seen = Set::new();
    for row in bom.values() {
        let mpn = text(row, "mpn")?;
        if !seen.insert(mpn.to_owned()) {
            continue;
        }
        let dev = crate::catalog::load(mpn, false)?;
        match dev.tier {
            crate::catalog::LibraryTier::Provisional => {
                provisional.insert(
                    mpn.to_owned(),
                    json!({
                        "sha256": dev.digest,
                        "revision": dev.raw["revision"],
                        "manufacturer": dev.raw["manufacturer"],
                        "package": dev.package,
                        "sources": dev.raw["sources"]
                    }),
                );
            }
            crate::catalog::LibraryTier::Verified => {
                verified.insert(
                    mpn.to_owned(),
                    json!({
                        "sha256": dev.digest,
                        "revision": dev.raw["revision"],
                        "manufacturer": dev.raw["manufacturer"],
                        "package": dev.package,
                        "verification": dev.raw["verification"],
                        "sources": dev.raw["sources"]
                    }),
                );
            }
            crate::catalog::LibraryTier::ThirdPartyKicad => {
                kicad.insert(
                    mpn.to_owned(),
                    json!({
                        "sha256": dev.digest,
                        "revision": dev.raw["revision"],
                        "manufacturer": dev.raw["manufacturer"],
                        "package": dev.package,
                        "license": dev.raw["license"],
                        "attribution": dev.raw["attribution"],
                        "sources": dev.raw["sources"]
                    }),
                );
            }
            crate::catalog::LibraryTier::Core => {}
        }
    }
    Ok(TierSummary {
        provisional,
        verified,
        kicad,
    })
}

pub(in crate::hdi) fn fitted(d: &Value) -> bool {
    d["candidates"]
        .as_array()
        .is_some_and(|rows| rows.iter().any(|r| r["edge_search"]["selected"] == true))
}

pub(in crate::hdi) fn verify(d: &Value) -> Res<()> {
    let spec = &d["source"];
    let tiers = tier_parts(spec)?;
    let tier_ok = if !tiers.provisional.is_empty() {
        d["library_tier"] == "provisional" && d["provisional_parts"] == json!(tiers.provisional)
    } else if !tiers.kicad.is_empty() {
        d.get("provisional_parts").is_none()
            && d["library_tier"] == "third_party_kicad"
            && d["third_party_kicad_parts"] == json!(tiers.kicad)
    } else if !tiers.verified.is_empty() {
        d.get("provisional_parts").is_none()
            && d["library_tier"] == "verified"
            && d["verified_parts"] == json!(tiers.verified)
    } else {
        d.get("provisional_parts").is_none()
            && d.get("verified_parts").is_none()
            && d.get("third_party_kicad_parts").is_none()
            && d.get("library_tier").is_none()
    };
    require(
        rebuild(spec)? == *spec
            && d["qualified"] == false
            && d["production"] == false
            && d["measured"] == false
            && d["evidence_gaps"] == gaps_for(!tiers.provisional.is_empty())
            && tier_ok,
        "module source or evidence mismatch",
    )?;
    let (a, links) = assemble(spec)?;
    require(
        d.get("bypass").cloned() == (!links.is_empty()).then(|| json!(links)),
        "module bypass binding",
    )?;
    let input = plan(spec, &a, &links)?;
    let mut expected = carrier::compose::source(&input)?;
    let actual: Deck = parse(&d["board"])?;
    let alternative = expected.rules.edge != actual.rules.edge;
    let presented = fitted(d);
    require(alternative == presented, "changed edge selection")?;
    if alternative {
        edge::verify(d, input, &mut expected)?;
    }
    for (part, placed) in expected.parts.iter_mut().zip(&actual.parts) {
        part.at = placed.at;
        part.rot = placed.rot;
    }
    if spec["plane_policy"] == "bypass"
        && spec["layers"] == 4
        && expected.rules.power.is_none()
        && actual.rules.power.is_some()
    {
        let bare = Board::compile(expected, &library()?)?;
        expected = carrier::copper_bridge::bridge_deck(&bare)?;
    }
    expected.probes = actual.probes.clone();
    if spec.get("access").is_some() {
        require(
            d["fixture"] == access::fixture(spec)?,
            "E_MODULE_ACCESS changed fixture",
        )?;
    }
    require(
        json!(expected) == json!(actual)
            && d["schematic"] == logic(&a)
            && d.get("required_access") == access::required(spec)?.as_ref(),
        "module binding, access or board mismatch",
    )?;
    for key in ["stock_provenance", "laminate", "drill_design"] {
        require(d[key] == spec["material"][key], "module material mismatch")?;
    }
    Ok(())
}

pub(super) const ROUTE_LIMIT: usize = 350000;

fn route_budget(a: &Assembly, layers: usize) -> usize {
    if a.parts.len() > 24 || layers >= 6 {
        ROUTE_LIMIT.max(a.nets.len() * 55_000).min(8_000_000)
    } else {
        ROUTE_LIMIT
    }
}

fn blocked_row(
    grid: usize,
    width: usize,
    error: &str,
    meter: &arrange::SearchBudget,
    spread: bool,
    positions: usize,
) -> Value {
    json!({"step_um":grid,"beam":width,"error":error,"blocked":meter.blocked,
           "tried":meter.tried,"spread":spread,"positions_remaining":positions})
}

// A placed candidate can trap the return around nearby supply traces. Search
// within one shared placement and routing budget. Keep the best partial board.
fn search(plan: Value, a: &Assembly, links: &[Link], lib: &Value) -> Res<(Value, Vec<Value>)> {
    resume(plan, a, links, lib, None, &[])
}

fn resume(
    mut plan: Value,
    a: &Assembly,
    links: &[Link],
    lib: &Value,
    prior: Option<&Value>,
    signals: &[Run],
) -> Res<(Value, Vec<Value>)> {
    let mut positions: usize = parse(&plan["placement"]["budget"])?;
    let original_positions = positions;
    let mut blocked = None;
    let mut guide = None;
    let layers = plan["board"]["copper"]
        .as_array()
        .map_or(4, Vec::len);
    let route_budget = route_budget(a, layers);
    let mut remaining = route_budget;
    let step: usize = parse(&plan["placement"]["step"])?;
    let beam: usize = parse(&plan["placement"]["beam"])?;
    let mut best = None;
    let mut score = usize::MAX;
    let mut log = vec![];
    let mut passes = vec![(step, beam), (2 * step / 3, beam), (step, beam / 2)];
    if let Some(d) = prior {
        log = d["candidates"]
            .as_array()
            .ok_or("E_MODULE_ACCESS missing attempts")?
            .clone();
        positions =
            parse(&log.last().ok_or("E_MODULE_ACCESS missing pose")?["positions_remaining"])?;
        remaining = remaining
            .checked_sub(parse(&d["expanded"])?)
            .ok_or("E_MODULE_ACCESS route charges")?;
        passes = vec![(step, beam / 2)];
    }
    let keep = plan["placement"].get("fixed").is_some();
    for (grid, width) in passes {
        if remaining == 0 || positions == 0 {
            break;
        }
        plan["placement"]["step"] = json!(grid);
        plan["placement"]["beam"] = json!(width);
        plan["placement"]["budget"] = json!(positions);
        let mut meter = arrange::SearchBudget::default();
        meter.guide = guide.clone();
        meter.perimeter = blocked.is_some() && width < beam;
        if !keep && meter.perimeter && best.is_none() && log.len() == 2 && prior.is_none() {
            meter.fitted = edge::profiles(&carrier::compose::source(&plan)?, lib, beam)?;
        }
        let attempt = arrange::measured(&plan, &mut meter, blocked.is_some());
        positions = positions
            .checked_sub(meter.tried)
            .ok_or("E_MODULE placement budget")?;
        let mut placed = match attempt {
            Ok(v) => v,
            Err(e) if meter.blocked.is_some() => {
                log.push(blocked_row(
                    grid,
                    width,
                    &e,
                    &meter,
                    blocked.is_some(),
                    positions,
                ));
                blocked = meter.blocked;
                continue;
            }
            Err(e) if best.is_some() => {
                log.push(json!({"step_um":grid,"beam":width,"error":e}));
                break;
            }
            Err(e) => return Err(e),
        };
        if keep {
            // The module plan was checked to have no permanent fixed parts.
            placed["board"]["rules"]["fixed"] = json!([]);
        }
        let mut b = Board::compile(parse(&placed["board"])?, lib)?;
        assembly::verify_ports(&b, a)?;
        if b.d.rules.power.is_some() {
            let mut req = json!({"op":"solve","solver":"power","board_limit":remaining,"detail":true});
            if !links.is_empty() {
                req["bypass"] = json!(links);
            }
            let initial = route::execute(&req, b, lib, None)?;
            return Ok((initial, log));
        }
        if signals.is_empty()
            && b.d.diff_pairs.is_empty()
            && (links.is_empty() || (links.len() == 1 && log.is_empty()))
        {
            // With a mandatory surface path we have two independent routing
            // strategies. Bound the general solver's head start, then allow
            // the bypass-first solver to use everything left, including any
            // unspent headroom. Plain boards have no second strategy here.
            let limit = if links.is_empty() {
                remaining
            } else {
                remaining / 2
            };
            let initial = route::execute(
                &json!({"op":"solve","solver":"quality","board_limit":limit,"detail":true}),
                b,
                lib,
                None,
            )?;
            if links.is_empty() {
                if let Some(fit) = placed.get("edge_search") {
                    log.push(json!({"key":initial["key"],"step_um":grid,"beam":width,
                        "edge_search":fit,"spread":true,"perimeter":placed["perimeter"],
                        "placement_tried":meter.tried,"positions_remaining":positions,
                        "solver":"quality","expanded":initial["expanded"],"open":initial["open"],
                        "bypass":true}));
                }
                return Ok((initial, log));
            }
            b = Board::compile(parse(&placed["board"])?, lib)?;
            // The generic shortest solution can connect both pads through
            // the far face. Keep it only if the direct bypass also passes.
            let runs: Vec<Run> = parse(&initial["routes"])?;
            let bypass = carrier::fanout::check_bypass(&b, &runs, &json!(links)).is_ok();
            let spent: usize = parse(&initial["expanded"])?;
            require(spent <= limit, "E_MODULE quality route budget")?;
            if initial["ok"] == true && bypass {
                return Ok((initial, log));
            }
            remaining -= spent;
            log.push(
                json!({"key":b.key,"expanded":spent,"solver":"quality","bypass":bypass,
                "limit":limit,"open":initial["open"],"positions_remaining":positions}),
            );
            if bypass {
                // Still useful to stitch or diagnose if later orders are worse.
                score = 2 * initial["open"]
                    .as_array()
                    .ok_or("E_MODULE open nets")?
                    .len()
                    + 1;
                best = Some(initial);
            }
        }
        // Keep the two deterministic endpoint orders. On a congested two-layer
        // board, preserve early escapes while growing multi-terminal trees
        // from their actual copper. Newly displaced nets join that priority
        // set without changing widths or spending a second search budget.
        let mut todo =
            std::collections::VecDeque::from([(true, Set::new(), 0u8), (false, Set::new(), 0u8)]);

        let mut prefix = None;
        let mut roots = Map::new();
        let mut grow_held = false;
        while let Some((narrow, mut first, growth)) = todo.pop_front() {
            if remaining == 0 {
                break;
            }
            let reused = prefix.is_some();
            let seed = (!reused || grow_held) && !signals.is_empty();
            grow_held = false;
            let mut v = carrier::fanout::budgeted(
                &b,
                links,
                layers >= 6,
                &Set::new(),
                &[],
                narrow,
                carrier::fanout::Trial {
                    limit: remaining,
                    first: &first,
                    grow: growth > 0,
                    prefix: Some(&mut prefix),
                    signals: if seed { signals } else { &[] },
                    roots: narrow.then_some(&roots),
                },
            )?;
            let initial: usize = parse(&v["expanded"])?;
            remaining = remaining
                .checked_sub(initial)
                .ok_or("E_MODULE fanout exceeded route budget")?;
            let start = remaining;
            let mut repairs = vec![];
            // Preserve ordinary tree growth while the remaining endpoint
            // orders and growth rounds look affordable. Revisit branches
            // earlier on a constrained pose, or when we risk running out.
            let future = 2 * todo.len() + usize::from(3 - growth) + usize::from(first.is_empty());
            let congested =
                blocked.is_some() || guide.is_some() || b.n() >= 4 || remaining < initial * future;
            let open_before = v["open"].as_array().ok_or("E_MODULE open nets")?.len();
            // Prefer growing a lone missing tree. A split final placement
            // has no later pose to try if reordering displaced a single peer.
            let displaced =
                !first.is_empty() && (open_before > 2 || (meter.perimeter && first.len() > 1));
            let early = growth == 0
                && remaining >= 2 * initial
                && (b.n() >= 4 || open_before == 2 || displaced);
            // When the final pass fitted the connectors, prefer growing
            // a large missing return as a tree before displacing signals.
            // Keep negotiation for the smaller nets displaced by that tree.
            let fitted = placed["edge_search"]["selected"] == true && b.n() == 2;
            let grow_return = fitted
                && !first.contains(&b.d.ground)
                && growth == 1
                && open_before == 1
                && v["open"][0] == b.d.ground;
            let displaced_one = fitted && growth >= 2 && open_before == 1;
            if (narrow || b.n() >= 6)
                && congested
                && !grow_return
                && !seed
                && (growth == 1 || early || displaced_one)
            {
                carrier::fanout::joint::modules(
                    &b,
                    &mut v,
                    &json!(links),
                    &mut remaining,
                    &mut repairs,
                    growth > 0 || b.n() >= 4,
                )?;
            }
            let open = v["open"].as_array().ok_or("E_MODULE open nets")?.len();
            let runs: Vec<Run> = parse(&v["routes"])?;
            // A passive-only assembly can enter fanout solely to preserve signals.
            // check_bypass requires a nonempty set of mandatory supply links.
            let bypass =
                links.is_empty() || carrier::fanout::check_bypass(&b, &runs, &json!(links)).is_ok();
            let pass = v["ok"] == true && bypass;
            let rank = 2 * open + usize::from(!bypass) + usize::from(!pass);
            let mut row = json!({"key":b.key,"narrow_first":narrow,"step_um":grid,"beam":width,
                "positions_remaining":positions,"expanded":v["expanded"],"open":v["open"],"first":first,"bypass":bypass});
            if seed {
                row["prior_signals_tried"] = json!(signals.len());
            }
            if narrow && !roots.is_empty() {
                row["spatial_roots"] = json!(
                    roots
                        .iter()
                        .map(|(net, &i)| (net, &b.pins[i].id))
                        .collect::<Map<_, _>>()
                );
            }
            if reused {
                let counted: Map<String, usize> = parse(&v["counts"])?;
                row["reused_expanded"] = json!(
                    counted
                        .values()
                        .sum::<usize>()
                        .checked_sub(initial)
                        .ok_or("E_MODULE reused prefix budget")?
                );
            }
            if let Some(fit) = placed.get("edge_search") {
                row["edge_search"] = fit.clone();
            }
            if blocked.is_some() {
                row["spread"] = json!(true);
                row["placement_tried"] = json!(meter.tried);
                if meter.perimeter {
                    row["perimeter"] = placed["perimeter"].clone();
                }
            }
            if !repairs.is_empty() {
                row["initial_expanded"] = v["expanded"].clone();
                row["expanded"] = json!(initial + start - remaining);
                row["negotiated"] = json!(repairs);
            }
            if growth > 0 {
                row["tree_round"] = json!(growth);
            }
            // Bypass links are solved before any signal priorities. A
            // failed mandatory link is invariant under every remaining
            // permutation of this placement. Save the first actual result
            // for diagnostics and give the unused work to the next pose.
            let blocked_link = v["bypass"]
                .as_array()
                .and_then(|links| links.iter().find(|a| a["ok"] == false));
            if let Some(pair) = &guide {
                row["guide"] = json!(pair);
            }
            if let Some(link) = blocked_link {
                guide = Some((parse(&link["from"])?, parse(&link["to"])?));
                row["blocked_bypass"] = link.clone();
                todo.clear();
            }
            let stalled = growth == 1
                && open == 1
                && log
                    .last()
                    .is_some_and(|last| last["key"] == row["key"] && last["open"] == row["open"]);
            log.push(row);
            if blocked_link.is_none() && open > 0 && remaining > 0 {
                if seed && growth == 0 && b.n() == 2 && remaining >= 4 * initial {
                    // Give the changed trees one chance to grow around retained
                    // copper before releasing the verified signal reservations.
                    grow_held = true;
                    todo.push_front((narrow, parse(&v["open"])?, 1));
                } else if seed {
                    // Retry without reservations, with exactly the unspent budget.
                    todo.push_front((narrow, Set::new(), 0));
                } else if first.is_empty() {
                    todo.push_front((narrow, parse(&v["open"])?, 0));
                } else if narrow && b.n() == 2 && growth < 3 {
                    // Only switch roots if ordinary growth failed to clear
                    // the same last tree. Preserve completed bypass work and
                    // charge retries to the remaining expansion budget.
                    if stalled
                        && roots.is_empty()
                        && let Some(alternate) = prefix
                            .as_ref()
                            .map(|v| v.central_roots())
                            .filter(|t| !t.is_empty())
                    {
                        roots = alternate;
                        todo.push_front((true, Set::new(), 0));
                    } else {
                        let size = first.len();
                        if growth > 0 {
                            first.extend(parse::<Vec<String>>(&v["open"])?);
                        }
                        if growth == 0 || first.len() > size {
                            todo.push_front((true, first, growth + 1));
                        }
                    }
                }
            }
            if rank < score {
                score = rank;
                v["ok"] = json!(pass);
                v["key"] = json!(b.key);
                v["board"] = json!(b.d);
                best = Some(v);
            }
            if pass {
                break;
            }
        }
        if score == 0 {
            break;
        }
    }
    let mut answer = best.ok_or_else(|| match blocked {
        Some(part) => format!(
            "E_AUTO terminal={part} tried={} attempts={} exhausted geometric candidates",
            original_positions - positions,
            log.len()
        ),
        None => "E_MODULE no placement".to_owned(),
    })?;
    answer["expanded"] = json!(route_budget.saturating_sub(remaining));
    Ok((answer, log))
}

// Reuse a complete pre-probe route only if the new constraints and every
// physical / electrical pin agree. Recompile the board and replay the
// entire copper graph. Probe insertion still runs against the new revision.
fn in_place(
    keep: arrange::Retention<'_>,
    spec: &Value,
    a: &Assembly,
    links: &[Link],
    mut fresh: Deck,
    lib: &Value,
) -> Res<Option<Value>> {
    let Some(old) = keep.before_probes else {
        return Ok(None);
    };
    if spec["layers"] != 2
        || spec["electrical"].get("rail_screen").is_some()
        || old["source"]["material"] != spec["material"]
        || old.get("access_recovery").is_some()
        || old.get("contacts").is_some()
        || old.get("bypass").cloned() != (!links.is_empty()).then(|| json!(links))
        || old["board"]["parts"] != keep.parent["board"]["parts"]
    {
        return Ok(None);
    }
    let mut prior: Deck = parse(&old["board"])?;
    if !prior.probes.is_empty() || fresh.parts.len() != prior.parts.len() {
        return Ok(None);
    }
    for (next, was) in fresh.parts.iter_mut().zip(&mut prior.parts) {
        if next.id != was.id {
            return Ok(None);
        }
        next.at = was.at;
        next.rot = was.rot;
        if keep.released.contains(&was.id) {
            // A release without a replacement is an intentional re-layout.
            if was.mpn == next.mpn {
                return Ok(None);
            }
            let (Some(before), Some(after)) = (&mut was.package, &next.package) else {
                return Ok(None);
            };
            if crate::catalog::load(&was.mpn, false)?.package
                != crate::catalog::load(&next.mpn, false)?.package
            {
                return Ok(None);
            }
            // A package label or solder mask expansion may differ between
            // the assembly book and the device projection. Keep all new
            // mask openings. World::new and insert recheck clearance below.
            before.kind.clone_from(&after.kind);
            for (pad, land) in &mut before.lands {
                let Some(new) = after.lands.get(pad) else {
                    return Ok(None);
                };
                land.mask = new.mask;
            }
            was.mpn.clone_from(&next.mpn);
            before.source.clone_from(&after.source);
        }
    }
    // Copper, paste, pin names, assignments, drill and all process rules
    // must agree. Never replace the freshly computed deck with prior data.
    if json!(fresh) != json!(prior) {
        return Ok(None);
    }
    let Ok(b) = Board::compile(fresh, lib) else {
        return Ok(None);
    };
    assembly::verify_ports(&b, a)?;
    let paths: Vec<Run> = parse(&old["routes"])?;
    if !b.verify(&paths).is_ok_and(|open| open.is_empty())
        || (!links.is_empty() && carrier::fanout::check_bypass(&b, &paths, &json!(links)).is_err())
    {
        return Ok(None);
    }
    let built = json!({"key":b.key,"ok":true,"board":b.d,"routes":paths,
                    "open":[],"connected":b.nets.len(),"expanded":0});
    bind_solution(
        spec,
        a,
        links,
        built,
        json!({"copper_rechecked":true}),
        Vec::new(),
    )
    .map(Some)
}

/// A new pad can invalidate an unchanged terminal group, so these are
/// only hints. The router replays each one against the new board.
fn untouched(keep: arrange::Retention<'_>, spec: &Value, a: &Assembly) -> Res<Vec<Run>> {
    let parent = keep.parent;
    if spec["layers"] != 2
        || parent["source"]["material"] != spec["material"]
        || parent["board"]["size"] != spec["size_um"]
    {
        return Ok(Vec::new());
    }
    let nets = &parent["schematic"]["nets"];
    let routes: Vec<Run> = parse(&parent["routes"])?;
    Ok(routes
        .into_iter()
        .filter(|r| {
            r.probe.is_none()
                && a.nets.get(&r.net).is_some_and(|ends| {
                    nets[&r.net] == json!(ends)
                        && ends.iter().all(|terminal| {
                            terminal
                                .rsplit_once('.')
                                .is_some_and(|(id, _)| !keep.released.contains(id))
                        })
                })
        })
        .collect())
}

pub(in crate::hdi) fn run(spec: &Value, previous: Option<&mut carrier::mixed::Previous<'_>>) -> V {
    let (a, links) = assemble(spec)?;
    let lib = library()?;
    let mut q = plan(spec, &a, &links)?;
    let retained = previous.as_ref().and_then(|p| p.retained());
    if let Some(mut d) = previous.and_then(|p| p.module(spec, &lib, &q["placement"]["edge"])) {
        access::bind(&mut d, spec)?;
        return Ok(d);
    }
    let deck = carrier::compose::source(&q)?;
    edge::capacity(&deck, &lib)?;
    let result = if let Some(parent) = retained {
        parent.place(&mut q)?;
        if let Some(done) = in_place(parent, spec, &a, &links, deck, &lib)? {
            return Ok(done);
        }
        let signals = untouched(parent, spec, &a)?;
        resume(q, &a, &links, &lib, None, &signals)?
    } else {
        search(q, &a, &links, &lib)?
    };
    complete(spec, &a, &links, lib, result)
}

pub(super) fn reposition(spec: &Value, d: &Value, escape: &Map<String, i32>) -> V {
    let (a, links) = assemble(spec)?;
    let lib = library()?;
    let mut q = plan(spec, &a, &links)?;
    q["placement"]["escape_um"] = json!(escape);
    let result = resume(q, &a, &links, &lib, Some(d), &[])?;
    complete(spec, &a, &links, lib, result)
}

fn complete(
    spec: &Value,
    a: &Assembly,
    links: &[Link],
    lib: Value,
    result: (Value, Vec<Value>),
) -> V {
    let (mut answer, history) = result;
    let mut repair = json!({});
    if answer["stopped"] != "bypass"
        && answer["board"]["rules"].get("power").is_none()
        && answer["open"].as_array().is_some_and(|v| !v.is_empty())
    {
        let layers = answer["board"]["copper"]
            .as_array()
            .map_or(4, Vec::len);
        route::stitch::finish(
            &mut answer,
            &lib,
            route_budget(a, layers),
            &mut repair,
            route::stitch::Join::Centre,
        )?;
    }
    let (mut s, mut cleanup) = assembly::simplify(answer, &lib)?;
    if repair.get("prior_open").is_some() {
        cleanup = json!({"initial":cleanup,"recovery":repair});
    }
    if s["ok"] == true
        && s["board"]["rules"].get("power").is_none()
        && (spec["layers"] == 2 || (spec["layers"] == 4 && spec["plane_policy"] == "bypass"))
    {
        let board = Board::compile(parse(&s["board"])?, &lib)?;
        let mut routes: Vec<Run> = parse(&s["routes"])?;
        if !links.is_empty() {
            let mut trial = routes.clone();
            let seams = carrier::seams::uncommitted(&board, &mut trial)?;
            if carrier::fanout::check_bypass(&board, &trial, &json!(links)).is_ok() {
                cleanup = json!({"prior":cleanup,"seams":seams});
                routes = trial;
            }
        }
        let two = board.n() == 2;
        // The fast seam pass samples chords. A very short uncovered
        // interval can fall between samples, even on two-layer boards.
        // Inspect the continuous strip before filling or adding probes.
        let mut trial = routes.clone();
        let strip_only = two
            && cleanup["seams"]["held"]
                .as_array()
                .is_none_or(Vec::is_empty);
        let mut trim = carrier::seams::repair::assembly_outer(&board, &mut trial, strip_only)?;
        if links.is_empty() || carrier::fanout::check_bypass(&board, &trial, &json!(links)).is_ok()
        {
            trim["retained"] = json!(true);
            routes = trial;
        } else {
            trim["retained"] = json!(false);
        }
        let surface = if two {
            cleanup["trim"] = trim;
            carrier::fill::repair(&board, &mut routes)?
        } else {
            let fill = carrier::fill::repair_unconstrained_outer(&board, &mut routes, &Set::new())?;
            let (updated, balanced, bridge) =
                carrier::copper_bridge::adaptive(&board, &routes, &lib)?;
            let mut balanced = balanced;
            let mut ground = Value::Null;
            if !links.is_empty() {
                carrier::fanout::check_bypass(&updated, &balanced, &json!(links))?;
                if updated.d.rules.power.is_some() {
                    ground =
                        carrier::compose::process::ground(&updated, &mut balanced, &json!(links))?;
                }
            }
            let mut result = json!({"fill":fill,"bridge":bridge,"ground":ground,"trim":trim});
            if spec["electrical"]["rail_screen"]["spread"] == true {
                result["spread"] = carrier::thermal_repair::spread_pads(
                    &updated,
                    &mut balanced,
                    &json!(links),
                    &spec["transfer"]["rail_screen"]["watts"],
                )?;
            }
            s["board"] = json!(updated.d);
            s["key"] = json!(updated.key);
            routes = balanced;
            result
        };
        s["routes"] = json!(routes);
        cleanup = json!({"simplify":cleanup,"surface":surface});
    }
    if s["ok"] == true
        && s["board"]["rules"].get("power").is_none()
        && s["board"]["rules"].get("ground_fill_width_um").is_none()
        && (s["board"]["planes"]
            .as_object()
            .is_some_and(|m| !m.is_empty())
            || s["board"]["zones"]
                .as_array()
                .is_some_and(|v| !v.is_empty()))
    {
        let board = Board::compile(parse(&s["board"])?, &lib)?;
        if board.n() >= 4 {
            let mut routes: Vec<Run> = parse(&s["routes"])?;
            let widened = carrier::fanout::widen_power_rails(&board, &mut routes)?;
            if widened > 0 {
                require(
                    board.verify(&routes)?.is_empty(),
                    "E_MODULE post-widen verification failed",
                )?;
                s["routes"] = json!(routes);
            }
        }
    }
    let mut diff_audit = Value::Null;
    if s["ok"] == true
        && s["board"]["diff_pairs"]
            .as_array()
            .is_some_and(|rows| !rows.is_empty())
    {
        let board = Board::compile(parse(&s["board"])?, &lib)?;
        let mut routes: Vec<Run> = parse(&s["routes"])?;
        diff_audit = carrier::diff_match::equalize_and_audit(&board, &mut routes)?;
        require(
            board.verify(&routes)?.is_empty(),
            "E_DIFF post-meander verification failed",
        )?;
        s["routes"] = json!(routes);
    }
    let mut bound = bind_solution(spec, a, links, s, cleanup, history)?;
    if diff_audit.is_object() {
        bound["diff_pairs"] = diff_audit;
    }
    Ok(bound)
}

fn bind_solution(
    spec: &Value,
    a: &Assembly,
    links: &[Link],
    s: Value,
    cleanup: Value,
    history: Vec<Value>,
) -> V {
    let tiers = tier_parts(spec)?;
    let mut d = json!({"schematic":logic(a),"ok":s["ok"],"key":s["key"],
        "status":if s["ok"]==true {"review_only"}else{"routing_failed"},
        "board":s["board"],"routes":s["routes"],"open":s["open"],"connected":s["connected"],
        "parts":a.parts.len(),"nets":a.nets.len(),"expanded":s["expanded"],"cleanup":cleanup,
        "qualified":false,"production":false,"measured":false,"evidence_gaps":gaps_for(!tiers.provisional.is_empty())});
    if !tiers.verified.is_empty() {
        d["verified_parts"] = json!(tiers.verified);
    }
    if !tiers.kicad.is_empty() {
        d["third_party_kicad_parts"] = json!(tiers.kicad);
    }
    if !tiers.provisional.is_empty() {
        d["library_tier"] = json!("provisional");
        d["provisional_parts"] = json!(tiers.provisional);
    } else if !tiers.kicad.is_empty() {
        d["library_tier"] = json!("third_party_kicad");
    } else if !tiers.verified.is_empty() {
        d["library_tier"] = json!("verified");
    }
    for key in ["stock_provenance", "laminate", "drill_design"] {
        d[key] = spec["material"][key].clone();
    }
    access::bind(&mut d, spec)?;
    if !history.is_empty() {
        d["candidates"] = json!(history);
    }
    if !links.is_empty() {
        d["bypass"] = json!(links);
    }
    Ok(d)
}

#[cfg(test)]
mod tests {
    use super::*;
    fn spec(raw: &str) -> Value {
        let q: Value = serde_json::from_str(raw).unwrap();
        let i = &q["brief"]["instances"];
        compile(i, [40000, 28000], 2, resolve(i).unwrap())
            .unwrap()
            .0
    }

    #[test]
    fn capacity_counts_each_face_separately_and_gives_conservative_limits() {
        let s = spec(include_str!(
            "../../../../examples/composition/controller.json"
        ));
        let (a, links) = assemble(&s).unwrap();
        let q = plan(&s, &a, &links).unwrap();
        let mut d = carrier::compose::source(&q).unwrap();
        let lib = library().unwrap();
        edge::capacity(&d, &lib).unwrap();
        d.size = Pt(20_000, 18_000);
        let problem = crate::edit::error(&edge::capacity(&d, &lib).unwrap_err());
        let proof = &problem["placement"]["capacity"];
        assert_eq!(problem["code"], "E_AUTO");
        assert_eq!(proof["face"], "top");
        assert_eq!(proof["parts"], d.parts.len());
        assert_eq!(proof["available_um2"], 337560000);
        let area = proof["required_um2"].as_u64().unwrap();
        assert!(area > 337560000);
        for (key, cross) in [
            ("min_width_at_current_height_um", 17400),
            ("min_height_at_current_width_um", 19400),
        ] {
            let required = proof[key].as_u64().unwrap() - 600;
            assert!(required * cross >= area && (required - 1) * cross < area);
        }
        for p in &mut d.parts {
            p.rot = 90;
            p.bottom = true;
        }
        let other = crate::edit::error(&edge::capacity(&d, &lib).unwrap_err());
        assert_eq!(other["placement"]["capacity"]["face"], "bottom");
        assert_eq!(other["placement"]["capacity"]["required_um2"], area);
        d.parts
            .iter_mut()
            .max_by_key(|p| p.bind.len())
            .unwrap()
            .bottom = false;
        edge::capacity(&d, &lib).unwrap();
    }

    #[test]
    fn alternative_insets_keep_edge_and_orientation_and_need_actual_exhaustion() {
        let s = spec(include_str!(
            "../../../../examples/composition/controller.json"
        ));
        let (a, links) = assemble(&s).unwrap();
        let q = plan(&s, &a, &links).unwrap();
        let mut d = carrier::compose::source(&q).unwrap();
        let old = d.rules.edge.clone();
        let lib = library().unwrap();
        edge::fit(&mut d, &lib).unwrap();
        assert_ne!(old, d.rules.edge);
        for (key, rows) in &d.rules.edge {
            assert_eq!(rows.len(), old[key].len());
            for ((side, offset, rot), (prior, baseline, angle)) in rows.iter().zip(&old[key]) {
                assert_eq!((side, rot), (prior, angle));
                assert!(*offset > 0 && offset < baseline);
                assert_eq!(*offset % d.grid, 0);
            }
        }
        let forged = json!({"candidates":[{}, {}, {"edge_search":{"selected":true}}]});
        assert!(edge::verify(&forged, q, &mut d).is_err());
    }

    #[test]
    fn a_pair_bound_is_invariant_under_rotation_and_not_sufficient_for_packing() {
        let s = spec(include_str!(
            "../../../../examples/composition/controller.json"
        ));
        let (a, links) = assemble(&s).unwrap();
        let mut d = carrier::compose::source(&plan(&s, &a, &links).unwrap()).unwrap();
        let lib = library().unwrap();
        let extent = |p: &Part| {
            let (b, _) = p.map(&lib, 2, true).unwrap();
            let Pt(w, h) = b.hi.minus(b.lo);
            w.min(h)
        };
        d.parts.sort_by_key(|p| std::cmp::Reverse(extent(p)));
        d.parts.truncate(2);
        let floor = d.parts.iter().map(extent).sum::<i32>() + 2 * arrange::BODY_EDGE_UM;
        d.size = Pt(floor - 1, floor - 1);
        let conflict = crate::edit::error(&edge::capacity(&d, &lib).unwrap_err());
        assert_eq!(conflict["placement"]["pair"]["min_long_side_um"], floor);
        d.parts[0].rot = 90;
        assert!(edge::capacity(&d, &lib).is_err());
        d.size.1 += 1;
        edge::capacity(&d, &lib).unwrap();
        d.size.1 -= 1;
        d.parts[0].bottom = true;
        edge::capacity(&d, &lib).unwrap();
    }

    #[test]
    fn real_edge_search_replays_prior_failures_and_charges_each_beam_once() {
        let raw: Value = serde_json::from_str(include_str!(
            "../../../../examples/composition/powered-filter.json"
        ))
        .unwrap();
        let items = &raw["brief"]["instances"];
        let (spec, _, _) = compile(items, [20_000, 18_000], 4, resolve(items).unwrap()).unwrap();
        let (a, links) = assemble(&spec).unwrap();
        let plan = plan(&spec, &a, &links).unwrap();
        let lib = library().unwrap();
        let (placed, history) = search(plan.clone(), &a, &links, &lib).unwrap();
        let last = &history[2];
        let info = &last["edge_search"];
        assert_eq!(info["selected"], true);
        let lanes = info["alternatives"].as_array().unwrap();
        assert_eq!(lanes.len(), info["choice"].as_u64().unwrap() as usize + 1);
        let total = info["standard"].as_u64().unwrap()
            + lanes
                .iter()
                .map(|r| r["tried"].as_u64().unwrap())
                .sum::<u64>();
        assert_eq!(last["placement_tried"], total);
        assert_eq!(
            last["positions_remaining"].as_u64().unwrap() + total,
            history[1]["positions_remaining"]
        );
        let check = |r: &Value| {
            let mut d = carrier::compose::source(&plan).unwrap();
            edge::verify(r, plan.clone(), &mut d)?;
            require(
                json!(d.rules.edge) == placed["board"]["rules"]["edge"],
                "edge projection",
            )
        };
        let actual = json!({"candidates":history});
        check(&actual).unwrap();
        for pointer in [
            "/candidates/0/tried",
            "/candidates/2/key",
            "/candidates/2/edge_search/choice",
        ] {
            let mut fake = actual.clone();
            *fake.pointer_mut(pointer).unwrap() = json!(-1);
            assert!(check(&fake).is_err());
        }
    }

    #[test]
    fn supplier_mask_is_enforced_during_placement() {
        let source = spec(include_str!(
            "../../../../examples/composition/regulated.json"
        ));
        let (a, links) = assemble(&source).unwrap();
        let mut q = plan(&source, &a, &links).unwrap();
        let lib = library().unwrap();
        let placed = arrange::arrange(&q).unwrap();
        let deck: Deck = parse(&placed["board"]).unwrap();
        let process = Board::process(&deck, &lib).unwrap();
        let generic: Process = parse(&lib["entries"][&deck.process]).unwrap();
        assert!(process.mask_bridge > generic.mask_bridge);
        q["board"]["rules"]["mask_dam_um"] = json!(process.mask_bridge - 1);
        let mut meter = arrange::SearchBudget::default();
        let err = arrange::measured(&q, &mut meter, false).unwrap_err();
        assert!(err.contains("mask dam"), "{err}");
        assert_eq!(meter.tried, 0);
    }

    #[test]
    fn prefix_retains_net_cost_and_never_crosses_a_board_or_link_change() {
        use carrier::fanout::{Prefix, Trial, budgeted};
        let source = spec(include_str!(
            "../../../../examples/composition/regulated.json"
        ));
        let (a, links) = assemble(&source).unwrap();
        let lib = library().unwrap();
        let placed = arrange::arrange(&plan(&source, &a, &links).unwrap()).unwrap();
        let board = || Board::compile(parse(&placed["board"]).unwrap(), &lib).unwrap();
        let b = board();
        let other = board();
        let mut changed = links.clone();
        changed[0].3 = 0;
        fn try_it<'a>(board: &'a Board, links: &'a [Link], slot: &mut Option<Prefix<'a>>) -> V {
            budgeted(
                board,
                links,
                false,
                &Set::new(),
                &[],
                true,
                Trial {
                    limit: ROUTE_LIMIT,
                    first: &Set::new(),
                    grow: false,
                    prefix: Some(slot),
                    signals: &[],
                    roots: None,
                },
            )
        }
        let mut slot = None;
        let first = try_it(&b, &links, &mut slot).unwrap();
        assert!(slot.is_some());
        let second = try_it(&b, &links, &mut slot).unwrap();
        assert_eq!(first["routes"], second["routes"]);
        assert_eq!(first["counts"], second["counts"]);
        assert!(first["expanded"].as_u64().unwrap() > second["expanded"].as_u64().unwrap());
        assert!(try_it(&other, &links, &mut slot).is_err());
        assert!(try_it(&b, &changed, &mut slot).is_err());
        let mut empty = None;
        let rejected = try_it(&b, &changed, &mut empty).unwrap();
        assert!(empty.is_none());
        assert_eq!(rejected["stopped"], "bypass");
        assert_eq!(rejected["bypass"][0]["ok"], false);
        let runs: Vec<Run> = parse(&rejected["routes"]).unwrap();
        assert_eq!(json!(b.verify(&runs).unwrap()), rejected["open"]);
    }

    #[test]
    fn negotiated_signal_only_uses_unreserved_work_and_copper() {
        let raw: Value = serde_json::from_str(include_str!(
            "../../../../examples/composition/controller.json"
        ))
        .unwrap();
        let parts = &raw["brief"]["instances"];
        let (spec, _, _) = compile(parts, [28000, 28000], 4, resolve(parts).unwrap()).unwrap();
        let (a, links) = assemble(&spec).unwrap();
        let lib = library().unwrap();
        let (answer, history) = search(plan(&spec, &a, &links).unwrap(), &a, &links, &lib).unwrap();
        let last = history.last().unwrap();
        let repairs = last["negotiated"].as_array().unwrap();
        assert_eq!(repairs.last().unwrap()["accepted"], true);
        let used: usize = repairs
            .iter()
            .map(|v| parse::<usize>(&v["expanded"]).unwrap())
            .sum();
        assert_eq!(
            last["expanded"],
            parse::<usize>(&last["initial_expanded"]).unwrap() + used
        );
        let b = Board::compile(parse(&answer["board"]).unwrap(), &lib).unwrap();
        let runs: Vec<Run> = parse(&answer["routes"]).unwrap();
        assert!(b.verify(&runs).unwrap().is_empty());
        // Use the original, narrow-first order for a one-node negative control.
        let mut prefix = None;
        let initial = carrier::fanout::budgeted(
            &b,
            &links,
            false,
            &Set::new(),
            &[],
            true,
            carrier::fanout::Trial {
                limit: ROUTE_LIMIT,
                first: &Set::new(),
                grow: false,
                prefix: Some(&mut prefix),
                signals: &[],
                roots: None,
            },
        )
        .unwrap();
        let top: Vec<Run> = parse(&initial["routes"]).unwrap();
        for r in &runs {
            if b.plane(&r.net).is_some() {
                assert_eq!(
                    json!(r),
                    json!(top.iter().find(|c| c.net == r.net).unwrap())
                );
            }
        }
        assert_eq!(initial["ok"], false);
        let mut seed = initial.clone();
        let mut left = 1;
        let mut log = vec![];
        carrier::fanout::joint::modules(&b, &mut seed, &json!(links), &mut left, &mut log, true)
            .unwrap();
        assert_eq!(left, 0);
        assert_eq!(seed, initial);
        assert_eq!(log[0]["accepted"], false);
    }

    #[test]
    fn four_layers_follow_connected_rails_and_preserve_legacy_policy() {
        let raw: Value = serde_json::from_str(include_str!(
            "../../../../examples/composition/regulated.json"
        ))
        .unwrap();
        let mut parts = raw["brief"]["instances"].clone();
        for item in parts.as_array_mut().unwrap() {
            for net in item["bind"].as_object_mut().unwrap().values_mut() {
                if *net == "VIN" {
                    *net = json!("FEED");
                }
            }
        }
        let (mut spec, _, _) =
            compile(&parts, [52000, 38000], 4, resolve(&parts).unwrap()).unwrap();
        let (a, links) = assemble(&spec).unwrap();
        let q = plan(&spec, &a, &links).unwrap();
        assert_eq!(q["board"]["planes"], json!({"2":"GND","3":"FEED"}));
        assert_eq!(q["board"]["rules"]["mask_dam_um"], 100);
        spec.as_object_mut().unwrap().remove("plane_policy");
        let legacy = rebuild(&spec).unwrap();
        assert!(legacy.get("plane_policy").is_none());
        let old = plan(&legacy, &a, &links).unwrap();
        assert_eq!(old["board"]["planes"], json!({"2":"GND"}));
        assert!(old["board"]["rules"].get("mask_dam_um").is_none());
    }

    #[test]
    fn placement_retries_charge_all_failed_seats_and_reject_bad_constraints() {
        let raw: Value = serde_json::from_str(include_str!(
            "../../../../examples/composition/regulated.json"
        ))
        .unwrap();
        let parts = &raw["brief"]["instances"];
        let (spec, _, _) = compile(parts, [20000, 18000], 4, resolve(parts).unwrap()).unwrap();
        let (a, links) = assemble(&spec).unwrap();
        let lib = library().unwrap();
        let mut q = plan(&spec, &a, &links).unwrap();
        let (result, history) = search(q.clone(), &a, &links, &lib).unwrap();
        assert_eq!(result["ok"], true);
        let spent = history[0]["tried"].as_u64().unwrap();
        assert!(spent > 0 && history[0]["blocked"].is_string());
        assert_eq!(history[1]["spread"], true);
        assert_eq!(
            history[1]["positions_remaining"].as_u64().unwrap()
                + spent
                + history[1]["placement_tried"].as_u64().unwrap(),
            1200000
        );
        q["placement"]["budget"] = json!(spent + 1);
        let error = search(q.clone(), &a, &links, &lib).unwrap_err();
        assert!(error.contains("E_BUDGET"), "{error}");
        q["placement"]["beam"] = json!(0);
        assert!(
            search(q, &a, &links, &lib)
                .unwrap_err()
                .contains("placement limits")
        );
    }

    #[test]
    fn regulated_sources_must_be_rooted_and_unique() {
        let feed = |name: &str, from: &str| DerivedRail {
            pin: format!("{name}.1"),
            net: name.to_owned(),
            mv: 3300,
            inputs: vec![from.to_owned()],
        };
        let root = Map::from([("VIN".to_owned(), 5000)]);
        let mut ok = root.clone();
        energize(&mut ok, vec![feed("B", "A"), feed("A", "VIN")]).unwrap();
        assert_eq!(ok["B"], 3300);
        for bad in [
            vec![feed("A", "X")],
            vec![feed("A", "B"), feed("B", "A")],
            vec![feed("A", "A")],
            vec![feed("VIN", "VIN")],
            vec![feed("A", "VIN"), feed("A", "VIN")],
        ] {
            assert!(energize(&mut root.clone(), bad).is_err());
        }
    }

    #[test]
    fn passive_alias_requires_matching_body_pads_and_roles() {
        let b = assembly::Book::read("analog", "AnalogParts/1").unwrap();
        let id = "CRCW08054K70FKEA";
        let record = b.get(id).unwrap();
        let d = crate::catalog::query(id, None).unwrap();
        assert_ne!(record.package, d["package"]);
        assert!(record.matches_device(&d).unwrap());
        for (pointer, replacement) in [
            ("/package", json!("R0603")),
            ("/pins/0/name", json!("B")),
            ("/pins/1/role", json!("input")),
            (
                "/geometry",
                json!("chip(1.95mm,0.95mm,1.45mm,2.10mm,1.40mm)"),
            ),
            (
                "/geometry",
                json!("chip(1.95mm,0.90mm,1.45mm,2.20mm,1.40mm)"),
            ),
        ] {
            let mut bad = d.clone();
            *bad.pointer_mut(pointer).unwrap() = replacement;
            assert!(!record.matches_device(&bad).unwrap(), "{pointer}");
        }
    }

    #[test]
    fn catalog_leaves_bind_names_numbers_roles_and_bypass() {
        let raw = include_str!("../../../../examples/composition/cascade.json");
        let good = spec(raw);
        let (a, links) = assemble(&good).unwrap();
        assert_eq!(links, vec![("C1.1".into(), "U1.8".into(), 3500, 4500)]);
        assert_eq!(a.nets["BUFFER"], ["R1.1", "U1.1", "U1.2"]);
        assert_eq!(good["composition"]["ir"]["identity"]["U1"], "root/U1");
        let mut q: Value = serde_json::from_str(raw).unwrap();
        let items = &mut q["brief"]["instances"];
        items[2]["bypass"] = json!("U1.8");
        items[3]["bind"] = json!({"A":"BUFFER","B":"FILTERED"});
        let alt = assemble(&spec(&q.to_string())).unwrap();
        assert_eq!((a.bom, a.nets, links), (alt.0.bom, alt.0.nets, alt.1));
        for (key, value) in [
            ("/0/roles/P1", json!("source(9V)")),
            ("/0/roles/P2", json!("output")),
            ("/1/bind/OUTA", json!("-")),
            ("/1/bind/OUTA", json!("V5")),
            ("/1/bind/OUTA", json!("OUT")),
            ("/1/bind/VSS", json!("V5")),
            ("/2/bypass", json!("U1.OUTA")),
            ("/2/mpn", json!("CRCW080510K0FKEA")),
            ("/3/bind/A", json!("OPEN")),
            ("/3/bind/A", json!("FILTERED")),
        ] {
            let mut bad = q.clone();
            *bad["brief"]["instances"].pointer_mut(key).unwrap() = value;
            assert!(assemble(&spec(&bad.to_string())).is_err(), "{key}");
        }
    }

    #[test]
    fn no_missing_aliased_or_inline_device_data() {
        let raw = include_str!("../../../../examples/composition/ladder.json");
        let v: Value = serde_json::from_str(raw).unwrap();
        let items = &v["brief"]["instances"];
        let (a, _) = assemble(&spec(raw)).unwrap();
        assert_eq!(a.nets["MID"], ["C1.1", "R1.2", "R2.1"]);
        for (key, value) in [
            ("id", json!("io")),
            ("id", json!("io_J")),
            ("module", json!("rc")),
            ("at", json!([0, 0])),
            ("roles", json!({"1":"output"})),
            ("mux", json!([])),
            ("params", json!({})),
            ("geometry", json!("foreign")),
            ("bind", json!({"1":"IN"})),
            ("bind", json!({"1":"IN","02":"OUT"})),
            ("bind", json!({"1":"IN","A":"IN","B":"OUT"})),
            ("bind", json!({"1":"IN","2":"$expr"})),
            ("mpn", json!("$part")),
        ] {
            let mut bad = items.clone();
            bad[1][key] = value;
            assert!(resolve(&bad).is_err(), "{key}");
        }
    }

    #[test]
    fn check_sealed_roles_supply_and_bypass_before_placement() {
        let raw = include_str!("../../../../examples/composition/buffer.json");
        let good = spec(raw);
        let (a, links) = assemble(&good).unwrap();
        assert_eq!(
            links,
            vec![("amp_C1.1".into(), "amp_U1.8".into(), 3500, 4500)]
        );
        assert_eq!(a.nc, vec!["power_J1.3"]);
        assert!(!a.nets["GND"].contains(&"amp_U1.7".into()));
        assert!(assemble(&spec(&raw.replace("=1.0.1", "=1.0.0"))).is_err());
        for (key, v) in [
            ("/bypass", json!([])),
            ("/roles/0/1", json!("source(9V)")),
            ("/bom/amp_C1/pins/A/net", json!("IN")),
            ("/bom/amp_U1/sha256", json!("unbound")),
        ] {
            let mut bad = good.clone();
            *bad["composition"]["ir"].pointer_mut(key).unwrap() = v;
            assert!(assemble(&bad).is_err(), "{key}");
        }
    }

    #[test]
    fn root_controller_resolves_only_declared_gpio_connections() {
        let mut q: Value = serde_json::from_str(include_str!(
            "../../../../examples/composition/controller.json"
        ))
        .unwrap();
        let rows = q["brief"]["instances"].as_array_mut().unwrap();
        let m = hierarchy::library("mcu", "=1.0.0").unwrap();
        let chip = &m["parts"][0];
        let mut pads = json!({});
        for (i, net) in chip["pins"].as_array().unwrap().iter().enumerate() {
            let pin = net.as_str().unwrap();
            pads[(i + 1).to_string()] = rows[1]["bind"].get(pin).unwrap_or(net).clone();
        }
        rows[1] = json!({"id":"U1","mpn":chip["mpn"],"bind":pads,"mux":rows[1]["mux"]});
        let ir = resolve(&json!(rows)).unwrap();
        assert_eq!(ir["bom"]["U1"]["pins"]["PA9"]["net"], "TX");
        assert_eq!(ir["bom"]["U1"]["pins"]["PA8"]["net"], "DIR");
        rows[1]["bind"]["30"] = json!("GND");
        assert!(resolve(&json!(rows)).is_err());
        rows[1]["bind"]["30"] = json!("-");
        rows[1]["mux"][0]["bind"]["TX"] = json!("ABSENT");
        assert!(resolve(&json!(rows)).is_err());
    }

    #[test]
    fn a_failed_first_route_leaves_work_for_bypass_first_routing() {
        let raw =
            std::fs::read("output/composition-modules/active-filter/requests/stageB.json").unwrap();
        let mut q: Value = serde_json::from_slice(&raw).unwrap();
        q["brief"]["stage"] = json!("compile");
        let compiled = crate::hdi::brief::project(&q["brief"], &q["common"], None, None).unwrap();
        let s = &compiled["spec"];
        let (a, links) = assemble(s).unwrap();
        assert_eq!(links.len(), 1);
        let lib = library().unwrap();
        let (answer, history) = search(plan(s, &a, &links).unwrap(), &a, &links, &lib).unwrap();
        assert_eq!(history[0]["solver"], "quality");
        assert!(!history[0]["open"].as_array().unwrap().is_empty());
        assert!(history[0]["expanded"].as_u64().unwrap() < ROUTE_LIMIT as u64);
        let spent = history
            .iter()
            .filter_map(|v| v["expanded"].as_u64())
            .sum::<u64>();
        assert!(spent <= ROUTE_LIMIT as u64 && answer["expanded"] == spent);
        assert_eq!(answer["ok"], true, "{history:?}");
        let b = Board::compile(parse(&answer["board"]).unwrap(), &lib).unwrap();
        let runs: Vec<Run> = parse(&answer["routes"]).unwrap();
        assert!(b.verify(&runs).unwrap().is_empty());
        carrier::fanout::check_bypass(&b, &runs, &json!(links)).unwrap();
    }

    #[test]
    fn last_displaced_signal_can_be_reserved_within_the_original_board_budget() {
        let raw = std::fs::read("output/atlas-link/requests/service.json").unwrap();
        let mut project: Value = serde_json::from_slice(&raw).unwrap();
        project["brief"]["copper_um"] = json!([70, 70]);
        project["brief"]["stage"] = json!("compile");
        let compiled =
            crate::hdi::brief::project(&project["brief"], &project["common"], None, None).unwrap();
        let s = &compiled["spec"];
        let (a, links) = assemble(s).unwrap();
        let lib = library().unwrap();
        let (answer, history) = search(plan(s, &a, &links).unwrap(), &a, &links, &lib).unwrap();
        let used: usize = history
            .iter()
            .filter_map(|row| row["expanded"].as_u64())
            .sum::<u64>() as usize;
        assert!(used <= ROUTE_LIMIT && answer["expanded"] == used);
        assert_eq!(answer["ok"], true);
        let row = history.last().unwrap();
        let trials = row["negotiated"].as_array().unwrap();
        let retry = trials.last().unwrap();
        assert_eq!(retry["retry_after_displacement"], true);
        assert_eq!(retry["accepted"], true);
        let prior = trials[trials.len() - 2]["open"].as_array().unwrap();
        assert_eq!(prior.len(), 1);
        assert!(retry["protected"].as_array().unwrap().contains(&prior[0]));
        let b = Board::compile(parse(&answer["board"]).unwrap(), &lib).unwrap();
        let runs: Vec<Run> = parse(&answer["routes"]).unwrap();
        assert!(b.verify(&runs).unwrap().is_empty());
        carrier::fanout::check_bypass(&b, &runs, &json!(links)).unwrap();
    }

    #[test]
    fn recover_congested_multidrop_within_the_original_search_budget() {
        let raw = std::fs::read("output/composition-modules/bands/pins/PA1_60/input.json").unwrap();
        let q: Value = serde_json::from_slice(&raw).unwrap();
        let size = parse::<[u64; 2]>(&q["brief"]["size_mm"])
            .unwrap()
            .map(|x| 1000 * x);
        let parts = &q["brief"]["instances"];
        let (spec, _, _) = compile(parts, size, 2, resolve(parts).unwrap()).unwrap();
        let (a, links) = assemble(&spec).unwrap();
        let lib = library().unwrap();
        let (answer, history) = search(plan(&spec, &a, &links).unwrap(), &a, &links, &lib).unwrap();
        let spent: usize = history
            .iter()
            .map(|v| parse::<usize>(&v["expanded"]).unwrap())
            .sum();
        assert!(spent <= ROUTE_LIMIT && answer["expanded"] == spent);
        assert!(history.iter().any(|v| v.get("tree_round").is_some()));
        assert_eq!(answer["ok"], true, "{history:?}");
        let b = Board::compile(parse(&answer["board"]).unwrap(), &lib).unwrap();
        let runs: Vec<Run> = parse(&answer["routes"]).unwrap();
        assert!(b.verify(&runs).unwrap().is_empty());
        carrier::fanout::check_bypass(&b, &runs, &json!(links)).unwrap();
    }

    #[test]
    fn controller_groups_and_independent_supply_links() {
        let raw = include_str!("../../../../examples/composition/controller.json");
        let good = spec(raw);
        let (a, links) = assemble(&good).unwrap();
        assert_eq!(a.nets["TX"], ["cpu_U1.30", "phy_U3.4"]);
        assert_eq!(a.nets["RX"], ["cpu_U1.31", "phy_U3.1"]);
        assert_eq!(links.len(), 8);
        let caps: Vec<_> = links.iter().filter(|l| l.1 == "cpu_U1.24").collect();
        assert_eq!(caps.len(), 2);
        let mut damaged = good;
        damaged["composition"]["ir"]["bypass"]
            .as_array_mut()
            .unwrap()
            .remove(6);
        assert!(assemble(&damaged).is_err());
        let mut q: Value = serde_json::from_str(raw).unwrap();
        let original = &mut q["brief"]["instances"];
        for (key, v) in [
            ("/1/mux/0/unit", json!("absent")),
            ("/1/mux/0/config", json!("remap unknown")),
            ("/1/mux/1/unit", json!("PA9")),
            ("/1/mux/1/bind/IO", json!("unknown_net")),
            ("/1/mux/3/unit", json!("PA3")),
            ("/0/params/supply", json!("source(4V)")),
        ] {
            let mut broken = original.clone();
            *broken.pointer_mut(key).unwrap() = v;
            assert!(resolve(&broken).is_err(), "{key}");
        }
        let mut bad_role = original.clone();
        bad_role[1]["mux"][2]["role"] = json!("output");
        assert!(resolve(&bad_role).is_err());
        original[0]["params"]["supply"] = json!("source(5V)");
        assert!(assemble(&spec(&q.to_string())).is_err());
    }

    #[test]
    fn distinct_ports_and_no_silent_device_substitution() {
        let raw = include_str!("../../../../examples/composition/passive.json");
        let mut q: Value = serde_json::from_str(raw).unwrap();
        let i = &mut q["brief"]["instances"];
        let base = assemble(&spec(raw)).unwrap().0;
        i[1]["params"] = json!({"resistor":"CRCW08051K00FKEA"});
        let variant = assemble(&spec(&q.to_string())).unwrap().0;
        assert_ne!(base.bom["fa_R1"], variant.bom["fa_R1"]);
        assert_eq!(base.nets, variant.nets);
        let i = &mut q["brief"]["instances"];
        i[1]["params"]["resistor"] = json!("$resistor");
        assert!(resolve(i).is_err());
        i[1]["params"] = json!({});
        i[0]["bind"]["P"] = json!("BIN");
        assert!(compile(i, [40000, 28000], 2, resolve(i).unwrap()).is_err());
    }

    #[test]
    fn actuation_axis_propagates_valid_axes_into_design_package_source() {
        let raw = include_str!("../../../../examples/composition/cascade.json");
        let good = spec(raw);
        let (mut a, links) = assemble(&good).unwrap();
        let part_src = &mut a.parts[0]["package"]["source"];
        propagate_actuation_axis(&json!({}), "SW_NONE", "DEMO", part_src).unwrap();
        assert!(part_src.get("actuation_axis").is_none());
        for axis in ["+z", "-z", "+x", "-x", "+y", "-y"] {
            propagate_actuation_axis(
                &json!({"actuation_axis": axis}),
                "SW_TEST",
                "DEMO",
                part_src,
            )
            .unwrap();
            assert_eq!(part_src["actuation_axis"], json!(axis));
        }
        propagate_actuation_axis(
            &json!({"actuation_axis": "-x"}),
            "SW_PWR",
            "PWR-BTN-TACT-SW",
            part_src,
        )
        .unwrap();
        let design = carrier::compose::source(&plan(&good, &a, &links).unwrap()).unwrap();
        let exported = json!(design);
        let part_id = a.parts[0]["id"].as_str().unwrap();
        let out_part = exported["parts"]
            .as_array()
            .unwrap()
            .iter()
            .find(|p| p["id"] == part_id)
            .unwrap();
        assert_eq!(out_part["package"]["source"]["actuation_axis"], json!("-x"));
    }

    #[test]
    fn actuation_axis_rejects_invalid_values() {
        for bad in [
            json!("diagonal"),
            json!("+Z"),
            json!("-X"),
            json!(""),
            json!("x"),
            json!(0),
            json!(true),
            json!(null),
        ] {
            let mut src = json!({});
            let err = propagate_actuation_axis(
                &json!({"actuation_axis": bad}),
                "SW_BAD",
                "BAD-SW",
                &mut src,
            )
            .unwrap_err();
            assert!(
                err.contains("E_MODULE invalid actuation_axis"),
                "unexpected error for {bad}: {err}"
            );
            assert!(src.get("actuation_axis").is_none());
        }
    }
}
