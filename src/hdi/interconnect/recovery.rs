//! Receiver-side repair of already bound point-to-point cables. Do not
//! reinterpret a repaired threshold as a validated system transition.
use super::*;
use assembly::{Assembly, Assignment};
mod dc;
mod layout;

struct Catalog {
    book: Book,
    chip: String,
    cap: String,
    bias: String,
}
impl Catalog {
    fn load() -> Res<Self> {
        let mut book = Book::read("logic_ports", "LogicPorts/1")?;
        let bias = text(&book.interfaces, "bias")?.to_owned();
        let mut import = |name: &str, schema: &str| -> Res<String> {
            let one: [String; 1] = parse(&book.interfaces["imports"][name])?;
            let [mpn] = one;
            let mut src = Book::read(name, schema)?;
            let record = src.parts.remove(&mpn).ok_or("E_PORT import")?;
            require(
                book.parts.insert(mpn.clone(), record).is_none(),
                "duplicate logic definition",
            )?;
            Ok(mpn)
        };
        let chip = import("phase_control", "PhaseControl/1")?;
        let cap = import("ddr", "DdrParts/1")?;
        let and = book.get(&chip)?;
        require(
            and.functions
                == [
                    "A1", "B1", "Y1", "A2", "B2", "Y2", "GND", "Y3", "A3", "B3", "Y4", "A4", "B4",
                    "VCC",
                ]
                && and.parameters["logic"] == "AND"
                && number(&book.get(&cap)?.parameters, "c_f")? == 1e-7,
            "receiver pinout/bypass",
        )?;
        Ok(Self {
            book,
            chip,
            cap,
            bias,
        })
    }
}

#[derive(Serialize)]
struct Gate {
    link: String,
    signal: String,
    pin: String,
    net: String,
    external_net: String,
    gate: String,
    index: usize,
    chip: String,
    active: Vec<String>,
    bias: String,
    pullup: bool,
    output_bias: Option<String>,
    #[serde(skip)]
    rx: Value,
    #[serde(skip)]
    tx: Value,
    #[serde(skip)]
    ohm: f64,
    #[serde(skip)]
    source: [f64; 2],
}
const MAP: [[usize; 3]; 4] = [[1, 2, 3], [4, 5, 6], [9, 10, 8], [12, 13, 11]];
fn rows(v: &Value) -> Res<&[Value]> {
    v.as_array()
        .map(Vec::as_slice)
        .ok_or_else(|| "E_PORT missing connections".into())
}

fn chips(boards: &Map<String, View>, cables: &Value) -> Res<Map<String, Vec<Gate>>> {
    let mut map: Map<String, Vec<Gate>> = Map::new();
    for link in rows(cables)? {
        for w in rows(&link["wires"])? {
            let signal = text(w, "signal")?;
            if signal == "GND" {
                continue;
            }
            let (rx, tx) = if w["a"]["role"] == "input" {
                (&w["a"], &w["b"])
            } else {
                (&w["b"], &w["a"])
            };
            require(
                tx["role"] == "output" && rx["role"] == "input",
                "receiver direction",
            )?;
            let id = text(rx, "board")?;
            let source = boards[text(tx, "board")?].card.logic.range_v;
            let gates = map.entry(id.to_owned()).or_default();
            let i = gates.len();
            require(i < 8, "receiver channel budget")?;
            let bias = rows(&rx["passives"])?.iter().find(|x| x["bias"] == true);
            let local = rows(&rx["passives"])?.iter().any(|x| x["bias"] == false);
            let mut name = format!("RBI{}", i + 1);
            let pullup = matches!(signal, "TX" | "RX" | "DRDY" | "CS_N");
            let mut output_bias = None;
            if let Some(r) = bias {
                require(
                    r["pullup"] == pullup && r["ohm"] == 4700.,
                    "unexpected bias",
                )?;
                let part = text(r, "part")?.to_owned();
                if local {
                    output_bias = Some(part)
                } else {
                    name = part
                }
            }
            gates.push(Gate {
                link: text(link, "id")?.to_owned(),
                signal: signal.into(),
                pin: text(rx, "pin")?.into(),
                net: text(rx, "net")?.into(),
                external_net: format!("INBUF{}", i + 1),
                gate: format!("UBUF{}", i / 4 + 1),
                index: i % 4 + 1,
                chip: text(rx, "active_mpn")?.into(),
                active: parse(&rx["active"])?,
                bias: name,
                pullup,
                output_bias,
                rx: rx.clone(),
                tx: tx.clone(),
                ohm: number(link, "one_wire_nominal_ohm")?,
                source,
            });
        }
    }
    require(
        map.len() == boards.len(),
        "unidirectional board unsupported",
    )?;
    Ok(map)
}

struct Eco {
    board: Deck,
    extra: Vec<Part>,
    original: Value,
    changed: Set<String>,
}
impl Eco {
    fn build(v: &View, cat: &Catalog, gates: &[Gate], lib: &Value) -> Res<Self> {
        let mut d = v.board.d.clone();
        let mut a = Assembly::default();
        let mut changed = Set::new();
        let ground = &d.ground;
        let logic = &v.voltage_net;
        for (k, quad) in gates.chunks(4).enumerate() {
            let mut p = Assignment::default();
            for (slot, [a, b, y]) in MAP.into_iter().enumerate() {
                if let Some(g) = quad.get(slot) {
                    require(
                        !v.board.nets.contains_key(&g.external_net)
                            && !d.locked.contains(&g.net)
                            && !d.probes.contains(&g.net)
                            && changed.insert(g.net.clone()),
                        "alias, probe or locked signal",
                    )?;
                    p.pin(a, &g.external_net)?;
                    p.pin(b, logic)?;
                    p.pin(y, &g.net)?;
                } else {
                    p.group(&[a, b], ground)?;
                    p.pin(y, "")?;
                }
            }
            p.pin(7, ground)?;
            p.pin(14, logic)?;
            a.add(&cat.book, &quad[0].gate, &cat.chip, p)?;
            a.add(
                &cat.book,
                &format!("CBUF{}", k + 1),
                &cat.cap,
                Assignment::ordered(&[logic, ground]),
            )?;
        }
        for g in gates {
            let (part, pin) = g.pin.split_once('.').ok_or("E_PORT missing jack")?;
            let wire = d.parts[v.parts[part]]
                .bind
                .get_mut(pin)
                .ok_or("E_PORT pin")?;
            require(*wire == g.net, "connector net")?;
            *wire = g.external_net.clone();
            if let Some(&i) = v.parts.get(&g.bias) {
                require(
                    rows(&g.rx["passives"])?
                        .iter()
                        .any(|r| r["bias"] == true && r["part"] == g.bias),
                    "new resistor name collides",
                )?;
                let mut found = false;
                for n in d.parts[i].bind.values_mut() {
                    if *n == g.net {
                        *n = g.external_net.clone();
                        found = true;
                    }
                }
                require(found, "cannot move bias")?;
            } else {
                a.add(
                    &cat.book,
                    &g.bias,
                    &cat.bias,
                    Assignment::ordered(&[&g.external_net, if g.pullup { logic } else { ground }]),
                )?;
            }
            if let Some(id) = &g.output_bias {
                let old = &mut d.parts[v.parts[id]];
                let mut other = Assembly::default();
                other.add(
                    &cat.book,
                    id,
                    &cat.bias,
                    Assignment::ordered(&[&old.bind["1"], &old.bind["2"]]),
                )?;
                let pkg: Package = parse(&other.parts[0]["package"])?;
                let before = old
                    .package
                    .as_ref()
                    .ok_or("E_PORT missing passive package")?;
                require(
                    json!(before.sites) == json!(pkg.sites)
                        && json!(before.lands) == json!(pkg.lands),
                    "output bias needs new footprint",
                )?;
                old.mpn.clone_from(&cat.bias);
                old.package = Some(pkg);
            }
        }
        let mut extra = vec![];
        for mut n in assembly::mapped_parts(&a, lib)? {
            n["at"] = json!([0, 0]);
            let p: Part = parse(&n)?;
            require(!v.parts.contains_key(&p.id), "new part name already used")?;
            extra.push(p);
        }
        Ok(Self {
            board: d,
            extra,
            original: v.card.design["schematic"].clone(),
            changed,
        })
    }
    fn schematic(&self, b: &Board) -> V {
        let mut s = self.original.clone();
        let mut nets: Map<&str, Vec<&str>> = Map::new();
        let mut unused = vec![];
        for p in &b.pins {
            if p.net.is_empty() {
                unused.push(&p.id)
            } else {
                nets.entry(&p.net).or_default().push(&p.id)
            }
        }
        for part in &b.d.parts {
            s["bom"][&part.id] = json!(part.mpn);
        }
        s["nets"] = json!(nets);
        s["nc"] = json!(unused);
        fabrication::terminals(&s, b)?;
        Ok(s)
    }
}

pub(super) fn run(
    boards: &Map<String, View>,
    inv: &Inventory,
    lib: &Value,
    cables: &Value,
    detail: bool,
) -> V {
    let cat = Catalog::load()?;
    let spec = chips(boards, cables)?;
    let ret = dc::returns(&cat, inv, boards, &spec)?;
    let mut variants = Vec::new();
    let mut wired = true;
    let mut risk = 0usize;
    let mut power = true;
    let mut logic = true;
    let mut count = 0;
    for (id, gates) in spec {
        let v = &boards[&id];
        let mut levels = dc::screen(&cat, inv, v, &gates, &ret.ground)?;
        risk += rows(&levels["pull_only_slew_risk"])?.len();
        let drivers = ret.outputs.get(&id).cloned().unwrap_or_default();
        levels["local_driver_stress_a"] = json!(drivers);
        logic &= levels["conditional_dc"] == true;
        let eco = Eco::build(v, &cat, &gates, lib)?;
        let mut draft = layout::apply(v, &eco, &gates, lib, true)?;
        if draft["geometry_ok"] == true {
            let review = review(v, inv, &gates, &mut draft["design"], &levels)
                .unwrap_or_else(|e| json!({"ok":false,"error":e}));
            power &= review["power"]["ok"] == true && review["access"]["status"] == "geometry_pass";
            if detail {
                draft["review"] = review;
            }
        } else {
            power = false;
        }
        wired &= draft["geometry_ok"] == true;
        count += gates.len();
        draft["id"] = json!(id);
        draft["source_key"] = json!(v.board.key);
        if detail {
            draft["gates"] = json!(gates);
            draft["electrical"] = levels;
        }
        variants.push(draft);
    }
    let mut out = json!({"ok":false,"status":if !logic{"dc_failed"}else if !wired{"route_incomplete"}else{"conditional_dc_only"},
      "qualified":false,"static_candidate":wired&&logic,"local_power_screen":power,"geometry_ok":wired,"conditional_dc":logic,"pull_only_slew_risk_count":risk,
      "power_transfer":false,"channels":count,"upstream_unchanged":true,"measured":false,"production":false,
      "holds":["upstream unresolved conditions retained","supply order, powered-off clamps, idle pulls and external drive enable",
      "shared rail does not preclude supply ceiling or ground floor excursions under copper IR",
      "common reference, intermediate leakage and simultaneous switching not bounded","clock phase, slew and loading may exceed characterization",
      "local power only for declared stress, failed or missing power cases retained","field, connector and manufacturing verification outstanding"]});
    if detail {
        out["boards"] = json!(variants);
        out["receiver_mpn"] = json!(cat.chip);
        out["receiver_ratings"] = cat.book.interfaces["logic"][&cat.chip].clone();
    }
    Ok(out)
}
// Preserve the parent case as stress, including its former bias loads.
// Place incremental power on the LDO and receiving package pins explicitly.
// This is an added screening envelope, not a measured switching current.
fn conditions(v: &View, inv: &Inventory, gates: &[Gate], elec: &Value) -> V {
    let mut c = v.card.design["recommended_conditions"].clone();
    let logic = &v.card.logic.pin;
    let reg = logic.split_once('.').ok_or("E_PORT regulator pin")?.0;
    let ldo = text(&inv.books["bga"].interfaces["power"], "ldo")?;
    if v.board.d.parts[v.parts[reg]].mpn != ldo {
        return Err("non-LDO conversion efficiency needs a separate scenario".into());
    }
    let vin = format!("{reg}.1");
    let gnd = format!("{reg}.2");
    let receivers = number(elec, "receiver_static_stress_ma")? * 1e-3;
    let drivers: Map<String, f64> = parse(&elec["local_driver_stress_a"])?;
    let added = receivers + drivers.values().sum::<f64>();
    let r = c["loads"].as_array_mut().ok_or("E_PORT no loads")?;
    let mut output_v = None;
    let mut input_v = None;
    let mut delivered = 0.;
    for m in r.iter_mut() {
        if m["source"][0] == *logic {
            require(m["source"][1] == gnd, "logic regulator return")?;
            delivered += number(m, "amps")?;
            output_v = Some(number(m, "voltage_v")?);
        }
        if m["sink"][0] == vin {
            require(
                input_v.is_none()
                    && m["sink"][1] == gnd
                    && m["source"] == json!(v.card.supply.pins),
                "ambiguous regulator input",
            )?;
            input_v = Some(number(m, "voltage_v")?);
            m["amps"] = json!(number(m, "amps")? + added);
        }
    }
    let (a, z) = (
        input_v.ok_or("E_PORT missing feed")?,
        output_v.ok_or("E_PORT missing logic output")?,
    );
    let [lo, hi] = v.card.supply.source_v;
    let [min, max] = v.card.logic.range_v;
    require(
        a >= lo && a <= hi && z >= min && z <= max && a > z && delivered > 0.,
        "case and rail differ",
    )?;
    let count = gates.len().div_ceil(4) as f64;
    let mut heat = vec![];
    for (id, delta) in drivers {
        let prefix = format!("{id}.");
        let on_chip = |p: &Value| p.as_str().is_some_and(|t| t.starts_with(&prefix));
        let mut contacts = Set::new();
        for m in r.iter() {
            if m["source"][0] == *logic && on_chip(&m["sink"][0]) && on_chip(&m["sink"][1]) {
                contacts.insert(parse::<[String; 2]>(&m["sink"])?);
            }
        }
        require(!contacts.is_empty(), "no driver supply pair")?;
        let amps = delta / contacts.len() as f64;
        for pair in contacts {
            r.push(json!({"source":[logic,gnd],"sink":pair,"amps":amps,"voltage_v":z}));
            heat.push((pair[0].clone(), z * amps));
        }
    }
    for q in gates.chunks(4) {
        let id = &q[0].gate;
        let supply = format!("{id}.14");
        let ground = format!("{id}.7");
        r.push(
            json!({"source":[logic,gnd],"sink":[supply,ground],"amps":receivers/count,"voltage_v":z}),
        );
        heat.push((supply, z * receivers / count));
    }
    heat.push((vin, (a - z) * added));
    let watts = c["watts"].as_object_mut().ok_or("E_PORT missing watts")?;
    for (port, value) in heat {
        let prior = watts
            .get(&port)
            .map(Value::as_f64)
            .unwrap_or(Some(0.))
            .ok_or("E_PORT watts value")?;
        watts.insert(port, json!(prior + value));
    }
    c["basis"] = json!(
        "Parent case plus receiver and local transmitter stress, equal shares on declared same-chip supply pairs and LDO. No credit for previous driver loads or bias. No dynamic power, cable transient or assembly guarantee."
    );
    Ok(c)
}

fn review(v: &View, inv: &Inventory, gates: &[Gate], d: &mut Value, levels: &Value) -> V {
    let mut issue = Value::Null;
    match conditions(v, inv, gates, levels) {
        Ok(c) => d["recommended_conditions"] = c,
        Err(e) => issue = json!(e),
    }
    let mut assessment = fabrication::run(
        &json!({"op":"fabrication_review","design":d,"repair":true,"detail":true}),
        None,
    )?;
    assessment["conditions_issue"] = issue;
    Ok(assessment)
}
