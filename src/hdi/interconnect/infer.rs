//! Generate each board once and discover logic ports from physical terminals.
//! Only the ordinary interconnect validator may accept the resulting mapping.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct BoardText {
    id: String,
    text: String,
    layers: usize,
    size_mm: [f64; 2],
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Bus {
    id: String,
    controller: String,
    device: String,
    protocol: String,
    rate_hz: u64,
    length_mm: u32,
    #[serde(default)]
    allow_prescaler: bool,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Inputs {
    op: String,
    boards: Vec<BoardText>,
    links: Vec<Bus>,
    budget: Option<usize>,
    generation_budget: Option<usize>,
    #[serde(default)]
    detail: bool,
    #[serde(default)]
    recover: bool,
    #[serde(default)]
    power_repair: bool,
}

pub(super) fn compile(q: &Value) -> V {
    let input: Inputs = parse(q)?;
    let cap = input.budget.unwrap_or(12000);
    require(
        input.op == "system_brief"
            && (2..=3).contains(&input.boards.len())
            && (1..=4).contains(&input.links.len())
            && (1..=100000).contains(&cap),
        "board, link or search limits",
    )?;
    let mut ids = Set::new();
    let mut boards = Vec::new();
    for item in &input.boards {
        require(id(&item.id) && ids.insert(&item.id), "board label")?;
        let mut v = brief::run(
            &json!({"op":"hardware_brief","text":item.text,"size_mm":item.size_mm,"layers":item.layers,"stage":"compile"}),
            None,
        )?;
        let mut spec = v["spec"].take();
        require(
            matches!(
                spec["op"].as_str(),
                Some("sensor_interface" | "can485_design" | "bga_controller")
            ),
            "board outside system scope",
        )?;
        let nominal = number(&spec, "supply_v")?;
        let tol = number(&spec, "input_tolerance")?;
        let range = [nominal * (1. - tol), nominal * (1. + tol)];
        let label = &item.id;
        let edges = input
            .links
            .iter()
            .filter(|x| &x.controller == label || &x.device == label)
            .collect::<Vec<_>>();
        require(!edges.is_empty(), "unconnected board")?;
        for link in &edges {
            if spec["op"] == "bga_controller" {
                require(&link.controller == label, "host direction")?;
                if link.protocol == "spi" && !link.allow_prescaler {
                    require(
                        parse::<u64>(&spec["spi_hz"])? == link.rate_hz,
                        "clock mismatch requires explicit prescaler",
                    )?;
                }
            } else {
                require(
                    &link.device == label && edges.len() == 1,
                    "single peripheral port required",
                )?;
                if spec["op"] == "sensor_interface" {
                    require(
                        link.protocol == "spi"
                            && spec
                                .get("sclk_hz")
                                .is_none_or(|f| f.as_u64() == Some(link.rate_hz)),
                        "incompatible sensor bus or clock",
                    )?;
                    spec["sclk_hz"] = json!(link.rate_hz);
                } else {
                    require(
                        link.protocol == "uart"
                            && number(&spec, "rs485_bps")? >= link.rate_hz as f64,
                        "incompatible transceiver bus or rate",
                    )?;
                }
            }
        }
        // Unresolved fields are filled only after actual component selection.
        boards.push(Card {
            id: item.id.clone(),
            design: spec,
            ports: vec![],
            supply: Supply {
                pins: Default::default(),
                source_v: range,
                accepted_v: range,
            },
            logic: Domain {
                pin: String::new(),
                range_v: Default::default(),
            },
        });
    }
    let mut labels = Set::new();
    let mut links = vec![];
    for l in &input.links {
        require(
            id(&l.id)
                && labels.insert(&l.id)
                && ids.contains(&l.controller)
                && ids.contains(&l.device)
                && l.controller != l.device
                && matches!(l.protocol.as_str(), "uart" | "spi")
                && (l.protocol == "spi" || !l.allow_prescaler)
                && (1..=50000000).contains(&l.rate_hz)
                && (1..=10000).contains(&l.length_mm),
            "link direction, protocol or units",
        )?;
        let end = |board: &String| End {
            board: board.clone(),
            ports: vec![],
        };
        links.push(Link {
            id: l.id.clone(),
            protocol: l.protocol.clone(),
            rate_hz: l.rate_hz,
            length_mm: l.length_mm,
            a: end(&l.controller),
            b: end(&l.device),
            fixed: vec![],
        });
    }
    let mut r = prepare(
        Input {
            op: "interconnect".into(),
            boards,
            links,
            budget: Some(cap),
            generation_budget: input.generation_budget,
            detail: input.detail,
            recover: input.recover,
            power_repair: input.power_repair,
        },
        cap,
        Some(&input),
    )?;
    r["source_sha256"] = json!(hash(&q.to_string()));
    Ok(r)
}

// Identify externally excited and regulated rails without connector IDs.
fn rails(card: &mut Card, inv: &Inventory) -> Res<()> {
    let b: Deck = parse(&card.design["solution"]["board"])?;
    let ldo = text(&inv.books["bga"].interfaces["power"], "ldo")?;
    let mut list = b.parts.iter().filter(|p| p.mpn == ldo);
    let source = list.next().ok_or("E_CABLE no LDO")?;
    require(list.next().is_none(), "ambiguous logic source")?;
    let input = source.bind.get("1").ok_or("E_CABLE no source binding")?;
    let mut power = vec![];
    for p in &b.parts {
        if p.bind.len() != 2 || !inv.record["headers"][&p.mpn].is_object() {
            continue;
        }
        let find = |n: &str| {
            p.bind
                .iter()
                .find(|(_, v)| *v == n)
                .map(|(k, _)| format!("{}.{k}", p.id))
        };
        if let (Some(feed), Some(gnd)) = (find(input), find(&b.ground)) {
            power.push([feed, gnd]);
        }
    }
    require(power.len() == 1, "ambiguous or missing input jack")?;
    card.supply.pins = power.remove(0);
    let reg = inv.books["bga"].get(ldo)?;
    let nominal = number(&reg.parameters, "output_v")?;
    let tol = number(&reg.limits, "output_tolerance")?;
    let drop = number(&card.design["recommended_conditions"], "max_drop_fraction")?;
    card.logic = Domain {
        pin: format!("{}.5", source.id),
        range_v: [nominal * (1. - tol - drop), nominal * (1. + tol)],
    };
    Ok(())
}

fn options(v: &View, inv: &Inventory, l: &Bus, host: bool) -> Res<Vec<Port>> {
    let (names, aux) = match l.protocol.as_str() {
        "uart" => (&["TX", "RX", "GND"][..], "DIR"),
        "spi" => (&["SCLK", "MOSI", "MISO", "CS_N", "GND"][..], "DRDY"),
        _ => return Err("E_CABLE unsupported protocol".into()),
    };
    let port = |id: String| Port {
        id,
        role: if host { "controller" } else { "device" }.into(),
        protocol: l.protocol.clone(),
        signals: Map::new(),
        allow_prescaler: host && l.allow_prescaler,
        rate_hz: [l.rate_hz, l.rate_hz],
    };
    let mut result = vec![];
    let mut controls = vec![];
    for p in &v.board.d.parts {
        if !inv.record["headers"][&p.mpn].is_object() {
            continue;
        }
        let mut group = port(format!("{}_{}", l.id, p.id));
        let mut gpio = vec![];
        for k in p.bind.keys() {
            let pin = format!("{}.{k}", p.id);
            for &name in names.iter().chain([&aux]) {
                if let Ok(endpoint) = v.endpoint(inv, &group, name, &pin) {
                    if host && name == aux {
                        if endpoint.group == "gpio" {
                            gpio.push(pin.clone());
                        }
                    } else {
                        group
                            .signals
                            .entry(name.to_string())
                            .or_default()
                            .push(pin.clone());
                    }
                }
            }
        }
        // A whole housing is reserved by any cable. For this scope one
        // eligible control per GPIO housing suffices; list the choice.
        if let Some(first) = gpio.first() {
            controls.push(first.clone());
        }
        if names.iter().all(|n| group.signals.contains_key(*n))
            && (host || group.signals.contains_key(aux))
        {
            result.push(group);
        }
    }
    if host {
        require(!controls.is_empty(), "missing spare GPIO")?;
        for p in &mut result {
            p.signals.insert(aux.into(), controls.clone());
        }
    }
    require(!result.is_empty(), "no complete peripheral connector")?;
    Ok(result)
}

pub(super) fn discover(x: &Inputs, r: &mut Input, lib: &Value, inv: &Inventory) -> V {
    let mut summary = vec![];
    for card in &mut r.boards {
        rails(card, inv)?;
        let v = View::bind(card, lib, true)?;
        let mut ports = vec![];
        for (link, l) in r.links.iter_mut().zip(&x.links) {
            let host = card.id == l.controller;
            if !host && card.id != l.device {
                continue;
            }
            let selected = options(&v, inv, l, host)?;
            let end = if host { &mut link.a } else { &mut link.b };
            end.ports = selected.iter().map(|a| a.id.clone()).collect();
            ports.extend(selected);
        }
        summary.push(json!({"board":card.id,"ports":ports.len(),"key":v.board.key}));
        card.ports = ports;
    }
    Ok(
        json!({"boards":summary,"scope":"Separate LDOs. One complete signal header per bus and first eligible control per GPIO housing. No power transfer."}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    fn spec() -> Value {
        serde_json::from_str(include_str!(
            "../../../examples/acceptance/system-brief.json"
        ))
        .unwrap()
    }
    #[test]
    fn malformed_links_fail_before_design() {
        for (k, x) in [
            ("device", json!("absent")),
            ("controller", json!("sample")),
            ("rate_hz", json!(0)),
            ("length_mm", json!(0)),
            ("allow_prescaler", json!(false)),
            ("protocol", json!("i2c")),
            ("fixed", json!([["JPWR.1", "JPWR.1"]])),
        ] {
            let mut q = spec();
            q["links"][1][k] = x;
            assert!(compile(&q).is_err(), "{k}");
        }
    }
    #[test]
    fn reject_ambiguous_sources_and_insufficient_budget() {
        let mut q = spec();
        q["generation_budget"] = json!(12);
        assert!(compile(&q).unwrap_err().contains("aggregate nested"));
        let mut q = spec();
        let s = q["boards"][2]["text"].as_str().unwrap();
        q["boards"][2]["text"] = json!(format!("{s}SPI时钟 2 MHz。"));
        assert!(compile(&q).unwrap_err().contains("sensor bus"));
        q["boards"][2]["id"] = q["boards"][0]["id"].clone();
        assert!(compile(&q).is_err());
        let mut q = spec();
        q["boards"][0]["op"] = json!("system_brief");
        assert!(compile(&q).is_err());
    }
}
