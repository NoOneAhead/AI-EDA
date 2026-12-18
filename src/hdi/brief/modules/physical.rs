//! Physical projection of fully expanded hierarchy leaves. No placement or
//! device definitions are accepted from the caller.
use super::*;
use assembly::{Assembly, Assignment};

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
                .is_some_and(|b| (1..=128).contains(&b.len())),
        "populated module assembly without fixed holes",
    )?;
    for instance in instances.as_array().ok_or("E_MODULE instances")? {
        let ports = instance["bind"].as_object().ok_or("E_MODULE ports")?;
        let mut bound = Set::new();
        for (port, value) in ports {
            let net = value.as_str().ok_or("E_MODULE scalar binding")?;
            require(
                (port == "GND") == (net == "GND") && bound.insert(net),
                "distinct ports and explicit ground required",
            )?;
        }
    }
    let material = if layers == 2 {
        board::two_layer::selection()?.clone()
    } else {
        let (_, entry) = assembly::stock::stocks()?
            .into_iter()
            .next()
            .ok_or("E_PROJECT material")?;
        assembly::stock::stock(entry)?
    };
    Ok((
        json!({"op":"module_assembly","size_um":size,"layers":layers,
        "composition":{"instances":instances,"ir":ir},"material":material}),
        ir["hierarchy"].clone(),
        json!({"scope":"physical connectivity and manufacturing review"}),
    ))
}

// Prefer the sealed board envelope, then qualified geometry from the same device projection.
fn dimensions(device: &Value, models: &Value) -> Res<[i32; 3]> {
    let mpn = text(device, "mpn")?;
    if let Some(m) = models.get(mpn) {
        require(
            m["package"] == device["package"]
                && m["document_sha256"].as_str().is_some_and(|s| s.len() == 64),
            "module envelope identity",
        )?;
        return parse(&json!([
            m["dimensions"][0][2],
            m["dimensions"][1][2],
            m["dimensions"][2][2]
        ]));
    }
    crate::knowledge::body_um(mpn, text(device, "sha256")?)
        .map_err(|e| format!("{e} envelope {mpn}"))
}

type Link = (String, String, i32, i32);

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

fn assemble(spec: &Value) -> Res<(Assembly, Vec<Link>)> {
    use crate::erc::Role;
    let mut a = Assembly::default();
    let ir = &spec["composition"]["ir"];
    let mut book = carrier::catalog_book()?;
    let mut analog = assembly::Book::read("analog", "AnalogParts/1")?;
    let models = crate::system::sealed("envelopes")?;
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
    let mut outputs = Set::new();
    let mut consumers = Map::new();
    let mut bypass = Map::new();
    let mut capacitors = Map::new();
    for (id, row) in ir["bom"].as_object().ok_or("E_MODULE component list")? {
        let mpn = text(row, "mpn")?;
        let d = crate::catalog::query(mpn, None)?;
        require(d["sha256"] == row["sha256"], "stale module device")?;
        if let Some(card) = analog.parts.remove(mpn) {
            require(
                card.package == d["package"]
                    && card.origin == "center"
                    && !book.parts.contains_key(mpn),
                "ambiguous or incompatible assembly card",
            )?;
            book.parts.insert(mpn.into(), card);
        }
        if book.interfaces["envelope_um"].get(mpn).is_none() && !book.parts.contains_key(mpn) {
            book.interfaces["envelope_um"][mpn] = json!(dimensions(&d, &models)?);
        }
        carrier::catalog_part(&mut book, &d)?;
        let card = book.get(mpn)?;
        card.screen(150, 100, 300)?;
        let mut pins = Assignment::default();
        let mut nets = Set::new();
        let mut overrides = vec![];
        let mut power = Set::new();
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
            let role = Role::parse(text(p, "role")?)?;
            if net == "-" {
                require(role == Role::Passive, "active NC unsupported")?;
                pins.pin(i + 1, "")?;
                continue;
            }
            if let Some(declared) = roles.remove(&term) {
                require(
                    role == Role::Passive && card.pth_um.get(i).is_some_and(|v| v[1] > 0),
                    "external supply terminal",
                )?;
                if declared == Role::Output {
                    require(
                        net != "GND" && outputs.insert(net.to_owned()),
                        "external driver conflict",
                    )?;
                    overrides.push((i, "output"));
                } else {
                    let mv = match declared {
                        Role::Ground if net == "GND" => 0,
                        Role::Source(mv) if net != "GND" && mv > 0 => mv,
                        _ => return Err("E_MODULE external pin role".into()),
                    };
                    require(
                        sources.insert(net.to_owned(), mv).is_none(),
                        "conflicting module source",
                    )?;
                    overrides.push((i, "source"));
                }
            }
            match role {
                Role::PowerIn => {
                    let range: [u32; 2] = parse(&d["supply_mv"])?;
                    consumers.insert(term, (net.to_owned(), range));
                    power.insert(label);
                }
                Role::GroundIn => require(net == "GND", "missing common return")?,
                Role::Output => require(
                    net != "GND" && outputs.insert(net.to_owned()),
                    "output conflict or grounded output",
                )?,
                Role::Passive | Role::Input | Role::Io => (),
                _ => return Err(format!("E_MODULE unhandled role {id}.{label}")),
            }
            nets.insert(net);
            pins.pin(i + 1, net)?;
        }
        require(nets.len() > 1, "shorted component")?;
        if devices.len() == 2 && devices.iter().all(|p| p["role"] == "passive") {
            capacitors.insert(
                format!("{id}.1"),
                (
                    d["parameters"]["value"].clone(),
                    row["pins"][text(&devices[1], "name")?]["net"].clone(),
                ),
            );
        }
        for rule in d["constraints"]["bypass"].as_array().into_iter().flatten() {
            let label = text(rule, "pin")?;
            let lead = ordinal(ir, &format!("{id}.{label}"))?;
            require(
                power.remove(label)
                    && rule["value"].is_string()
                    && row["pins"][text(rule, "return")?]["net"] == "GND"
                    && bypass.insert(lead, rule.clone()).is_none(),
                "invalid module bypass contract",
            )?;
        }
        require(power.is_empty(), "power pin without bypass contract")?;
        a.add(&book, id, mpn, pins)?;
        for (i, role) in overrides {
            a.parts.last_mut().ok_or("E_MODULE source part")?["package"]["sites"][i][2] =
                json!(role);
        }
    }
    require(
        roles.is_empty() && outputs.iter().all(|net| !sources.contains_key(net)),
        "unknown role or output tied to supply",
    )?;
    let mut links = vec![];
    for (cap, lead) in parse::<Vec<(String, String)>>(&ir["bypass"])? {
        let cap = ordinal(ir, &cap)?;
        let lead = ordinal(ir, &lead)?;
        let rule = bypass.remove(&lead).ok_or("E_MODULE bypass target")?;
        let (net, [lo, hi]) = consumers.remove(&lead).ok_or("E_MODULE power pin")?;
        let (value, ret) = capacitors.remove(&cap).ok_or("E_MODULE bypass capacitor")?;
        require(
            sources.get(&net).is_some_and(|v| (lo..=hi).contains(v))
                && sources.get("GND") == Some(&0)
                && a.nets[&net].contains(&cap)
                && ret == "GND"
                && value == rule["value"],
            "supply voltage, bypass value or return",
        )?;
        links.push((
            cap,
            lead,
            parse(&rule["center_um"])?,
            parse(&rule["trace_um"])?,
        ));
    }
    require(
        consumers.is_empty() && bypass.is_empty(),
        "unbound module power pin",
    )?;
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
    require(
        a.nets.contains_key("GND")
            && a.nets.values().all(|v| v.len() >= 2)
            && a.nets == nets
            && a.nc == nc,
        "open or mismatched module net",
    )?;
    for net in parse::<Vec<String>>(&ir["test"])? {
        require(a.nets.contains_key(&net), "unknown test net")?;
    }
    let lib = library()?;
    let versions = revision::automatic_revisions(&a, &lib)?;
    a.parts = revision::apply(&a, &lib, &versions)?;
    Ok((a, links))
}

fn plan(spec: &Value, a: &Assembly, links: &[Link]) -> V {
    let size: Pt = parse(&spec["size_um"])?;
    let mut edges = json!({});
    let sides = if size.0 >= size.1 {
        ["left", "right", "top", "bottom"]
    } else {
        ["top", "bottom", "left", "right"]
    };
    let mut side = sides.iter().cycle();
    for p in &a.parts {
        if p["package"]["lands"]
            .as_object()
            .is_some_and(|lands| lands.values().any(|land| land.get("pth_um").is_some()))
        {
            // Distribute external connectors across opposing edges. This keeps
            // room for fixture access even where route length alone favours a cluster.
            edges[text(p, "id")?] = analog::edge_options(size, side.next().unwrap());
        }
    }
    let mut q = json!({"op":"arrange","board":{"size":size,"process":"ML23","grid":100,"line":150,"gap":150,
        "min_finished_um":250,"ground":"GND","planes":{},"parts":a.parts,"strategy":"center","budget":30000,
        "rules":{"edge_um":400,"probe_opening_um":600,
        "drill_reserve_um":carrier::project::drill::pair_reserve(&spec["material"]["drill_design"])?}},
        "placement":{"step":300,"budget":1200000,"beam":4,"edge":edges}});
    q["placement"]["near"] = json!(
        links
            .iter()
            .map(|(x, y, r, _)| (x, y, r))
            .collect::<Vec<_>>()
    );
    if spec["layers"] == 2 {
        board::two_layer::apply(&mut q, &spec["material"])?;
    } else {
        assembly::stock::apply(&mut q["board"], &spec["material"])?;
    }
    if let Some(common) = spec.get("common") {
        carrier::project::check_rules(common, spec, &q["board"])?;
    }
    Ok(q)
}

fn logic(a: &Assembly) -> Value {
    json!({"bom":a.bom,"nets":a.nets,"nc":a.nc})
}

fn gaps() -> Value {
    json!([
        "application_function",
        "source_and_load",
        "power_and_temperature",
        "component_ratings"
    ])
}

pub(in crate::hdi) fn verify(d: &Value) -> Res<()> {
    let spec = &d["source"];
    require(
        rebuild(spec)? == *spec
            && d["qualified"] == false
            && d["production"] == false
            && d["measured"] == false
            && d["evidence_gaps"] == gaps(),
        "module source or evidence mismatch",
    )?;
    let (a, links) = assemble(spec)?;
    require(
        d.get("bypass").cloned() == (!links.is_empty()).then(|| json!(links)),
        "module bypass binding",
    )?;
    let mut expected = carrier::compose::source(&plan(spec, &a, &links)?)?;
    let actual: Deck = parse(&d["board"])?;
    for (part, placed) in expected.parts.iter_mut().zip(&actual.parts) {
        part.at = placed.at;
        part.rot = placed.rot;
    }
    expected.probes = actual.probes.clone();
    let tests = &spec["composition"]["ir"]["test"];
    require(
        json!(expected) == json!(actual)
            && d["schematic"] == logic(&a)
            && d.get("required_access")
                == tests.as_array().filter(|v| !v.is_empty()).map(|_| tests),
        "module binding, access or board mismatch",
    )?;
    for key in ["stock_provenance", "laminate", "drill_design"] {
        require(d[key] == spec["material"][key], "module material mismatch")?;
    }
    Ok(())
}

pub(in crate::hdi) fn run(spec: &Value) -> V {
    let (a, links) = assemble(spec)?;
    let q = plan(spec, &a, &links)?;
    let placed = arrange::arrange(&q)?;
    let lib = library()?;
    let b = Board::compile(parse(&placed["board"])?, &lib)?;
    assembly::verify_ports(&b, &a)?;
    let answer = route::execute(
        &json!({"op":"solve","solver":"quality","board_limit":350000,"detail":true}),
        b,
        &lib,
        None,
    )?;
    let (mut s, mut cleanup) = assembly::simplify(answer, &lib)?;
    if s["ok"] == true && spec["layers"] == 2 {
        let board = Board::compile(parse(&s["board"])?, &lib)?;
        let mut routes: Vec<Run> = parse(&s["routes"])?;
        let surface = carrier::fill::repair(&board, &mut routes)?;
        s["routes"] = json!(routes);
        cleanup = json!({"simplify":cleanup,"surface":surface});
    }
    let mut d = json!({"source":spec,"schematic":logic(&a),"ok":s["ok"],"key":s["key"],
        "status":if s["ok"]==true {"review_only"}else{"routing_failed"},
        "board":s["board"],"routes":s["routes"],"open":s["open"],"connected":s["connected"],
        "parts":a.parts.len(),"nets":a.nets.len(),"expanded":s["expanded"],"cleanup":cleanup,
        "qualified":false,"production":false,"measured":false,"evidence_gaps":gaps()});
    for key in ["stock_provenance", "laminate", "drill_design"] {
        d[key] = spec["material"][key].clone();
    }
    let tests = &spec["composition"]["ir"]["test"];
    if tests.as_array().is_some_and(|a| !a.is_empty()) {
        d["required_access"] = tests.clone();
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
}
