//! Rebind the actual multiplexer's logical pin references to ordinal HDI pads.
//! No inferred pin aliases from net names. Both domains use x right, y up.
use super::*;

pub(in crate::hdi) fn book() -> Res<Book> {
    let mut b = Book::read("mcu_carrier", "MCUCarrierParts/1")?;
    for (key, ids) in b.interfaces["imports"]
        .as_object()
        .ok_or("E_CARRIER imports")?
    {
        let schema = match key.as_str() {
            "can485" => "Can485Parts/1",
            "analog" => "AnalogParts/1",
            "bga" => "BgaParts/1",
            _ => return Err("E_CARRIER unknown source".into()),
        };
        let mut old = Book::read(key, schema)?;
        for k in parse::<Vec<String>>(ids)? {
            let part = old.parts.remove(&k).ok_or("E_CARRIER absent import")?;
            require(b.parts.insert(k, part).is_none(), "carrier part shadow")?;
        }
    }
    Ok(b)
}

// The original checked parameterization supplies the copper and pin order.
// Only additional reviewed mechanical dimensions are taken from the carrier book.
pub(in crate::hdi) fn adapt(b: &mut Book, d: &Value) -> Res<()> {
    let id = text(d, "mpn")?;
    if b.parts.contains_key(id) {
        return Ok(());
    }
    let [w, h, z]: [i32; 3] = parse(&b.interfaces["envelope_um"][id])
        .map_err(|_| format!("E_CARRIER missing envelope {id}"))?;
    let parsed = crate::footprint::preview(text(d, "geometry")?, "0")?;
    let mut functions = vec![];
    let mut roles = vec![];
    let mut pads = vec![];
    let mut drills = vec![];
    let physical = parsed["pads"].as_array().ok_or("E_CARRIER missing pads")?;
    let pins = d["pins"]
        .as_array()
        .ok_or("E_CARRIER missing device pins")?;
    require(physical.len() == pins.len(), "pin map size")?;
    for (p, t) in physical.iter().zip(pins) {
        require(
            p["number"] == t["number"] && p["copper"].as_array().is_some_and(|v| v.len() == 1),
            "pad ordinal",
        )?;
        functions.push(text(t, "name")?);
        roles.push(match text(t, "role")? {
            "gpio" | "open_drain" | "cap_out" => "io",
            s => s,
        });
        pads.push(&p["copper"][0]);
        let drill: i32 = parse(&p["drill"])?;
        let inline_tier = d["provisional"] == true
            || matches!(
                d["library_tier"].as_str(),
                Some("verified" | "third_party_kicad")
            );
        let hole = if drill > 0 {
            let v: [i32; 3] = parse(&b.interfaces["pth_um"])?;
            if v[1] == drill && v[0] - 2 * v[2] == drill {
                v
            } else if inline_tier && (400..=3200).contains(&drill) && drill % 2 == 0 {
                [drill + 100, drill, 50]
            } else {
                return Err("header drill revision".into());
            }
        } else {
            [0; 3]
        };
        drills.push(hole);
    }
    let mut value = json!({"package":d["package"],"origin":"center","functions":functions,
        "roles":roles,"source":format!("catalog:{} SHA256 {}",id,text(d,"sha256")?),
        "body_um":[w,h],"height_um":z,"pads_um":pads,"npth_um":[],"pth_um":drills,
        "mask_clearance_min_um":50,"parameters":d["parameters"],"limits":{}});
    let inline_ep = d["provisional"] == true
        || matches!(
            d["library_tier"].as_str(),
            Some("verified" | "third_party_kicad")
        );
    if inline_ep
        && let Some(last) = pads.last().and_then(|v| v.as_array())
        && last.len() == 4
        && let (Some(0), Some(0), Some(pw), Some(ph)) = (
            last[0].as_i64(),
            last[1].as_i64(),
            last[2].as_i64(),
            last[3].as_i64(),
        )
        && pw >= 1400
        && ph >= 1400
        && pw == ph
    {
        let (pw, pin) = (pw as i32, pads.len());
        let ep = if pw >= 3600 {
            let sq = ((pw * 3 / 10) / 2) * 2;
            let pitch = ((pw * 45 / 100) / 2) * 2;
            json!({
                "pin": pin,
                "mask_clearance_min_um": 50,
                "paste_square_um": sq,
                "paste_pitch_um": pitch,
                "paste_array": [2, 2],
                "vip_um": [
                    [-1000, -1000, 320, 280, 500],
                    [1000, -1000, 320, 280, 500],
                    [-1000, 1000, 320, 280, 500],
                    [1000, 1000, 320, 280, 500]
                ]
            })
        } else {
            let sq = ((pw * 7 / 10) / 2) * 2;
            json!({
                "pin": pin,
                "mask_clearance_min_um": 50,
                "paste_square_um": sq,
                "paste_pitch_um": pw,
                "paste_array": [1, 1],
                "vip_um": [[0, 0, 320, 280, 500]]
            })
        };
        value["ep"] = ep;
    }
    b.parts.insert(id.into(), parse(&value)?);
    Ok(())
}

pub(super) struct Circuit {
    pub a: Assembly,
    pub map: Map<String, String>,
    pub roles: Map<String, String>,
    pub moves: Vec<Value>,
    pub bypass: Vec<(String, String, i32, i32)>,
    pub interface: Value,
}
impl Circuit {
    pub fn ordinal(&self, t: &str) -> Res<&str> {
        self.map
            .get(t)
            .map(String::as_str)
            .ok_or_else(|| format!("E_CARRIER logical terminal {t}"))
    }
    pub fn symbol_net(&self, t: &str) -> Res<&str> {
        let p = self.ordinal(t)?;
        self.a
            .nets
            .iter()
            .find(|(_, pins)| pins.iter().any(|id| id == p))
            .map(|(k, _)| k.as_str())
            .ok_or_else(|| format!("E_CARRIER terminal open {t}"))
    }
}

fn device(s: &Value) -> V {
    let mpn = text(s, "mpn")?;
    let d = crate::catalog::query(mpn, None)?;
    require(d["sha256"] == s["device"], "stale carrier part")?;
    Ok(d)
}

pub(super) fn bind(t: &Value, lib: &Value) -> Res<Circuit> {
    let mut b = book()?;
    let mux = &t["mux"];
    if let Some(card) = mux.get("controller_profile") {
        let id = text(mux, "mpn")?;
        require(
            card["id"] == id && card["device_sha256"] == crate::catalog::load(id, false)?.digest,
            "controller profile identity",
        )?;
        let shape: [i32; 3] = parse(&card["envelope_um"])?;
        require(shape.iter().all(|&n| n > 0), "controller dimensions")?;
        b.interfaces["envelope_um"][id] = json!(shape);
        // Bind capacitor lands from reviewed geometry, without substituting
        // another part with the same nominal capacitance.
        let mut extra = Book::read("ddr", "DdrParts/1")?;
        for mpn in parse::<Vec<String>>(&card["inventory"])? {
            if b.parts.contains_key(&mpn) {
                continue;
            }
            let row = extra
                .parts
                .remove(&mpn)
                .ok_or("E_CARRIER unknown layout model")?;
            b.parts.insert(mpn, row);
        }
    }
    let mut c = Circuit {
        a: Assembly::default(),
        map: Map::new(),
        roles: Map::new(),
        moves: vec![],
        bypass: vec![],
        interface: b.interfaces.clone(),
    };
    let mut devices = Map::new();
    let entries = t["parts"].as_object().ok_or("E_CARRIER parts")?;
    require((1..=128).contains(&entries.len()), "carrier part limit")?;
    for (id, v) in entries {
        let d = device(v)?;
        let old = text(&d, "mpn")?;
        let chosen = b.interfaces["alternatives"][old]
            .as_str()
            .unwrap_or(old)
            .to_owned();
        if chosen == old {
            adapt(&mut b, &d)?;
        }
        let pins = d["pins"].as_array().ok_or("E_CARRIER device pins")?;
        let chip = b.get(&chosen)?;
        c.interface["ratings"][id] = json!({"mpn":chosen,"parameters":chip.parameters,"limits":chip.limits,"source":chip.source});
        require(chip.functions.len() == pins.len(), "substitute pin count")?;
        chip.screen(150, 80, 250)
            .map_err(|e| format!("{e} {chosen}"))?;
        if old != chosen {
            c.moves.push(json!({"id":id,"old":old,"new":chosen}));
        }
        for p in pins {
            let pin = format!("{}.{}", id, p["number"]);
            c.map.insert(pin.clone(), pin.clone());
            require(
                c.map
                    .insert(format!("{}.{}", id, text(p, "name")?), pin.clone())
                    .is_none(),
                "pin alias",
            )?;
            c.roles.insert(pin, text(p, "role")?.to_owned());
        }
        devices.insert(id.clone(), (chosen, d));
    }
    let mut terminal = Map::new();
    for (name, terms) in t["nets"].as_object().ok_or("E_CARRIER nets")? {
        for term in parse::<Vec<String>>(terms)? {
            require(
                terminal
                    .insert(c.ordinal(&term)?.to_owned(), name.as_str())
                    .is_none(),
                "duplicate logical pin",
            )?;
        }
    }
    for (id, (mpn, d)) in &devices {
        let count = b.get(mpn)?.functions.len();
        let nets = (1..=count)
            .map(|i| terminal.get(&format!("{id}.{i}")).copied().unwrap_or(""))
            .collect::<Vec<_>>();
        c.a.add(&b, id, mpn, Assignment::ordered(&nets))?;
        if let Some(bypass) = d["constraints"]["bypass"].as_array() {
            let mut used = Set::new();
            for pair in bypass {
                let name = format!("{}.{}", id, text(pair, "pin")?);
                let cap = devices
                    .iter()
                    .find_map(|(cid, (_, original))| {
                        let reason = &t["placement"][cid][1];
                        (!used.contains(cid)
                            && reason == &format!("bypass {name}")
                            && original["parameters"]["value"] == pair["value"])
                            .then_some(cid)
                    })
                    .ok_or_else(|| format!("E_CARRIER missing bypass {name}"))?;
                used.insert(cap.clone());
                let supply = c.ordinal(&name)?.to_owned();
                let in_pin = c.ordinal(&format!("{cap}.1"))?.to_owned();
                require(
                    terminal.contains_key(&supply)
                        && terminal.get(&supply) == terminal.get(&in_pin),
                    "bypass binding",
                )?;
                c.bypass.push((
                    in_pin,
                    supply,
                    parse(&pair["center_um"])?,
                    parse(&pair["trace_um"])?,
                ));
            }
        }
    }
    let header = text(&t["headers"]["supply"], "id")?;
    let controller = text(&t["mux"], "controller")?;
    c.roles.insert(format!("{header}.1"), "source".into());
    c.roles.insert(format!("{header}.2"), "source".into());
    c.roles.insert(format!("{header}.3"), "power".into());
    c.roles.insert(format!("{header}.4"), "ground".into());
    let mut used = Set::new();
    let inputs = match mux.get("controller_profile") {
        Some(profile) => parse::<Vec<String>>(&profile["boot_inputs"])?,
        None => vec!["BOOT0".into(), "PB2".into()],
    };
    require(
        (1..=2).contains(&inputs.len()) && inputs[0] == "BOOT0",
        "boot source",
    )?;
    require(
        c.a.nets.contains_key("BOOT1") == (inputs.len() == 2),
        "unexpected boot strap",
    )?;
    for (index, input) in inputs.iter().enumerate() {
        let net = if index == 0 { "BOOT0" } else { "BOOT1" };
        let pin =
            c.a.nets
                .get(net)
                .and_then(|pins| {
                    pins.iter()
                        .find(|pin| pin.split_once('.').is_some_and(|x| x.0 == controller))
                })
                .ok_or("E_CARRIER boot mode pin")?;
        require(
            pin == c.ordinal(&format!("{controller}.{input}"))? && used.insert(pin.clone()),
            "boot conflict",
        )?;
        c.roles.insert(pin.clone(), "input".into());
    }
    for item in t["mux"]["selected"].as_array().ok_or("E_CARRIER mux")? {
        let owner = text(item, "header")?;
        for a in item["assignments"]
            .as_object()
            .ok_or("E_CARRIER functions")?
            .values()
        {
            let signal = text(a, "net")?;
            let pad = c
                .ordinal(&format!("{controller}.{}", text(a, "pin")?))?
                .to_owned();
            let jack = c
                .ordinal(&format!("{owner}.{}", a["header_pin"]))?
                .to_owned();
            require(
                pad == format!("{controller}.{}", a["pad"])
                    && used.insert(pad.clone())
                    && terminal.get(&pad) == Some(&signal)
                    && terminal.get(&jack) == Some(&signal),
                "mux pad or interface conflict",
            )?;
            let role = text(a, "role")?;
            c.roles.insert(pad, role.into());
            c.roles.insert(
                jack,
                match role {
                    "input" => "output",
                    "output" => "input",
                    _ => "signal",
                }
                .into(),
            );
        }
    }
    let led = c
        .ordinal(&format!("{controller}.{}", text(&t["extras"], "gpio")?))?
        .to_owned();
    require(used.insert(led.clone()), "LED conflict")?;
    c.roles.insert(led, "output".into());
    let mut revisions = Map::new();
    for p in &mut c.a.parts {
        let id = text(p, "id")?.to_owned();
        let mpn = text(p, "mpn")?;
        if let Some(version) = b.interfaces["package_revisions"][mpn].as_str() {
            revisions.insert(mpn.to_owned(), version.to_owned());
        }
        for site in p["package"]["sites"]
            .as_array_mut()
            .ok_or("E_CARRIER sites")?
        {
            let t = format!("{id}.{}", site[0].as_str().ok_or("E_CARRIER pad")?);
            if !terminal.contains_key(&t) {
                continue;
            }
            match c.roles.get(&t).map(String::as_str) {
                Some("output" | "input" | "power" | "ground" | "source") => {
                    site[2] = json!(c.roles[&t])
                }
                Some("open_drain" | "io" | "cap_out") => site[2] = json!("signal"),
                _ => {}
            }
        }
    }
    c.a.parts = revision::apply(&c.a, lib, &revisions)?;
    Ok(c)
}
