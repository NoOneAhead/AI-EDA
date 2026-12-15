//! Keep legacy profiles distinct from MCUs with a dedicated IO supply.
//! Data refer to the selected orderable device and ordinal pads.
use super::*;

pub(super) fn separate(ctrl: &Value) -> bool {
    ctrl["family"] == "separate_io"
}

pub(super) fn select(b: &mut Book, c: &Circuit, old: &Value) -> Res<()> {
    let mux = &old["design"]["trace"]["mux"];
    let mcu = text(mux, "controller")?;
    let mpn = text(mux, "mpn")?;
    require(
        c.a.bom.get(mcu).is_some_and(|m| m == mpn),
        "supply controller BOM mismatch",
    )?;
    if b.interfaces["controller"]["mpn"] == mpn {
        return Ok(());
    }
    let bank = Book::read("mcu_supply_f0", "MCUSupplyDomains/1")?;
    let ctrl = &bank.interfaces["controllers"][mpn];
    require(
        separate(ctrl) && ctrl["mpn"] == mpn,
        "unsupported controller supply profile",
    )?;
    let f = b.interfaces["contacts"]
        .as_object_mut()
        .ok_or("E_SUPPLY contacts")?;
    for k in [
        "nrst_ohm",
        "nrst_v",
        "boot_vil",
        "boot_vih",
        "boot_leak_ua",
        "st_locator",
    ] {
        f.remove(k);
    }
    for (k, v) in ctrl["contacts"].as_object().ok_or("E_SUPPLY thresholds")? {
        require(
            f.insert(k.clone(), v.clone()).is_none(),
            "controller contact override",
        )?;
    }
    let choices: Vec<String> = parse(&b.interfaces["contacts"]["divider_option"]["choices"])?;
    require(
        !choices.is_empty() && choices.len() <= 32,
        "divider inventory size",
    )?;
    let mut components = Book::read("analog", "AnalogParts/1")?;
    for key in choices {
        let part = components
            .parts
            .remove(&key)
            .ok_or("E_SUPPLY divider import")?;
        require(
            part.functions == ["A", "B"]
                && number(&part.limits, "rated_v")? >= 3.6
                && number(&part.parameters, "r_ohm")? > 0.,
            "divider limits",
        )?;
        require(
            b.parts.insert(key, part).is_none(),
            "divider import conflict",
        )?;
    }
    b.interfaces["controller"] = ctrl.clone();
    for (name, part) in bank.parts {
        require(
            b.parts.insert(name, part).is_none(),
            "divider component shadow",
        )?;
    }
    Ok(())
}

// Use only the unique high-frequency bypass at the actual analog terminal.
pub(super) fn analog(c: &Circuit, cfg: &Value, mcu: &str) -> Res<String> {
    let pin = c.ordinal(&format!("{mcu}.VDDA"))?;
    let mut ids = c.bypass.iter().filter_map(|(p, t, _, _)| {
        let id = p.split_once('.')?.0;
        (t == pin && cfg["rail_uf"][c.a.bom.get(id)?].as_f64() == Some(0.01)).then_some(id)
    });
    let id = ids.next().ok_or("E_SUPPLY missing analog bypass")?;
    require(ids.next().is_none(), "multiple analog bypass candidates")?;
    Ok(id.to_owned())
}

pub(super) fn bypass(c: &Circuit, ctrl: &Value, mcu: &str, hints: &[Value]) -> Res<bool> {
    let mut matched = 0;
    let rows = ctrl["bypass_nf"]
        .as_object()
        .ok_or("E_SUPPLY profile bypass")?;
    require(rows.len() == 4, "incomplete bypass policy")?;
    for (name, values) in rows {
        let pin = c.ordinal(&format!("{mcu}.{name}"))?;
        let mut expected: Vec<f64> = parse(values)?;
        let mut got = hints
            .iter()
            .filter(|v| v["supply"] == pin)
            .map(|v| number(v, "nominal_uf").map(|t| t * 1e3))
            .collect::<Res<Vec<_>>>()?;
        expected.sort_by(f64::total_cmp);
        got.sort_by(f64::total_cmp);
        if expected.is_empty()
            || got.len() != expected.len()
            || got.iter().zip(expected).any(|(a, b)| (a - b).abs() > 1e-6)
        {
            return Ok(false);
        }
        matched += got.len();
    }
    let prefix = format!("{mcu}.");
    Ok(matched
        == hints
            .iter()
            .filter(|v| v["supply"].as_str().is_some_and(|p| p.starts_with(&prefix)))
            .count())
}

// Physical pairs name local test ports, not internal shorts. The active IO
// rail follows the selected pad, independent of peripheral instance or AF.
pub(super) fn groups(c: &Circuit, old: &Value, ctrl: &Value) -> V {
    let trace = &old["design"]["trace"];
    let mux = &trace["mux"];
    let mcu = text(mux, "controller")?;
    let pad = |name: &str| c.ordinal(&format!("{mcu}.{name}"));
    let mut used = Set::new();
    for (k, n) in ctrl["pins"].as_object().ok_or("E_SUPPLY pin policy")? {
        let p = pad(k)?;
        let net = if k.starts_with("VSS") { "GND" } else { "VCC" };
        require(
            p == format!("{mcu}.{n}") && used.insert(p) && c.symbol_net(p)? == net,
            "invalid power bank",
        )?;
    }
    let mut pairs = Map::new();
    let mut returns = Set::new();
    for [a, b] in parse::<Vec<[String; 2]>>(&ctrl["pairs"])? {
        let (p, g) = (pad(&a)?, pad(&b)?);
        require(
            used.contains(p)
                && used.contains(g)
                && c.symbol_net(p)? == "VCC"
                && c.symbol_net(g)? == "GND"
                && returns.insert(g)
                && pairs.insert(a, [p, g]).is_none(),
            "duplicate or invalid supply pair",
        )?;
    }
    require(
        pairs.len() == 4
            && ["VDDA", "VDD_1", "VDD_2", "VDDIO2"]
                .iter()
                .all(|k| pairs.contains_key(*k))
            && used.contains(pad("VBAT")?),
        "incomplete supply profile",
    )?;
    let headers = trace["headers"].as_object().ok_or("E_SUPPLY headers")?;
    let io2: Set<usize> = parse(&ctrl["io2_pads"])?;
    let restricted: Set<usize> = parse(&ctrl["switch_pads"])?;
    let mut signals = vec![];
    let mut outputs = vec![];
    for item in mux["selected"].as_array().ok_or("E_SUPPLY mux")? {
        let id = text(item, "header")?;
        let pins = headers
            .values()
            .find(|h| h["id"] == id)
            .and_then(|h| h["pins"].as_array())
            .ok_or("E_SUPPLY unbound header")?;
        let ret = pins
            .iter()
            .position(|p| p == "GND")
            .ok_or("E_SUPPLY header return")?;
        let ground = format!("{id}.{}", ret + 1);
        require(c.symbol_net(&ground)? == "GND", "interface return")?;
        for (signal, a) in item["assignments"]
            .as_object()
            .ok_or("E_SUPPLY assignments")?
        {
            let n: usize = parse(&a["pad"])?;
            let pin = pad(text(a, "pin")?)?;
            let net = text(a, "net")?;
            let role = text(a, "role")?;
            let jack = format!("{id}.{}", a["header_pin"]);
            require(
                pin == format!("{mcu}.{n}")
                    && used.insert(pin)
                    && c.symbol_net(pin)? == net
                    && c.symbol_net(&jack)? == net
                    && c.roles.get(pin).is_some_and(|s| s == role)
                    && matches!(role, "input" | "output" | "io" | "open_drain"),
                "interface supply mismatch",
            )?;
            let bank = if io2.contains(&n) {
                "VDDIO2"
            } else if restricted.contains(&n) {
                "switch"
            } else {
                "VDD"
            };
            let active = matches!(role, "output" | "io");
            require(
                !active || bank != "switch",
                "uncharacterized sourcing from switch domain",
            )?;
            let feed = if bank == "VDDIO2" {
                pairs["VDDIO2"][0]
            } else {
                pairs["VDD_1"][0]
            };
            let record = json!({"unit":item["unit"],"signal":signal,"pin":pin,"net":net,"header":jack,
                "role":role,"bank":bank,"feed_sample":feed,"return":ground});
            if active {
                outputs.push(record.clone());
            }
            signals.push(record);
        }
    }
    require(!signals.is_empty(), "no interface assignments")?;
    let mut sinks = Map::new();
    for row in signals.iter().filter(|s| s["role"] == "open_drain") {
        let net = text(row, "net")?;
        let mut resistors =
            c.a.nets
                .get(net)
                .ok_or("E_SUPPLY pull net")?
                .iter()
                .filter_map(|term| {
                    let (id, n) = term.split_once('.')?;
                    (n == "2" && c.a.bom.get(id)?.starts_with("CRCW")).then_some(id)
                });
        let id = resistors.next().ok_or("E_SUPPLY missing pull")?;
        let feed = format!("{id}.1");
        let bank = if row["bank"] == "VDDIO2" {
            "VDDIO2"
        } else {
            "VDD_1"
        };
        let sample = json!({"pin":row["pin"],"net":net,"bank":row["bank"],"return":pairs[bank][1]});
        require(
            resistors.next().is_none()
                && c.symbol_net(&feed)? == "VCC"
                && sinks.insert(feed, sample).is_none(),
            "ambiguous pull",
        )?;
    }
    let e = &trace["extras"];
    let led = pad(text(e, "gpio")?)?;
    let pin: usize = led
        .split_once('.')
        .and_then(|(_, n)| n.parse().ok())
        .ok_or("E_SUPPLY indicator pin")?;
    let id = text(e, "series")?;
    let part = text(e, "led")?;
    let feed = format!("{id}.1");
    let net = c.symbol_net(led)?;
    let bank = if io2.contains(&pin) {
        "VDDIO2"
    } else if restricted.contains(&pin) {
        "switch"
    } else {
        "VDD"
    };
    let sample = if bank == "VDDIO2" { "VDDIO2" } else { "VDD_1" };
    require(
        used.insert(led)
            && c.roles.get(led).is_some_and(|r| r == "output")
            && c.symbol_net(&feed)? == "VCC"
            && c.symbol_net(&format!("{id}.2"))? == c.symbol_net(&format!("{part}.A"))?
            && net == c.symbol_net(&format!("{part}.K"))?
            && sinks
                .insert(
                    feed,
                    json!({"pin":led,"net":net,"bank":bank,"return":pairs[sample][1]}),
                )
                .is_none(),
        "indicator sample path",
    )?;
    Ok(
        json!({"controller":mcu,"pairs":pairs,"backup":pad("VBAT")?,"signals":signals,"outputs":outputs,"sink_samples":sinks,
        "actual_operating_upper_ma":null,
        "scope":"VDDIO2 supplies the named pads. Samples use VDD_1 for the common core bank and the corresponding header ground for source tests. Open-drain and indicator low-state samples return through VSS_2 for VDDIO2, otherwise VSS_1. These local choices do not establish actual current sharing or pin-level heat. The independent rail envelope retains every ground pin. VBAT has no assigned active current. IO switching currents, leakage, actual pad sharing and startup overlap unknown."}),
    )
}
