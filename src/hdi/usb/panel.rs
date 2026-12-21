//! Prewired USB-C receptacles. A cable joins the two contact sets to
//! one PCB pair. Its CC resistors must never be duplicated on the board.
use super::*;

pub(super) fn select(b: &mut Book, q: &Request) -> Res<Option<Value>> {
    let (mut options, raw) = Book::section("usb_parts", "cabled", "UsbCabledPorts/1")?;
    let list = options.interfaces["mounts"]
        .as_array()
        .ok_or("E_BOOK cable options")?;
    let mut choices = Vec::new();
    let rd: i32 = parse(&b.interfaces["usbc_sink"]["cc_rd_ohm"])?;
    for port in list {
        let name = text(port, "mpn")?;
        let card = options.get(name)?;
        validate(port, card, rd)?;
        if card.screen(150, 100, 250).is_err()
            || number(&card.limits, "connector_voltage_v")? < q.vbus_v[1]
            || 1000. * number(&card.limits, "vbus_collective_a")? < q.max_ma
            || card.body_um[0] + 800 > q.size_um[0]
            || card.body_um[1] + 800 > q.size_um[1]
        {
            continue;
        }
        let range = parse(&card.parameters["board_um"])?;
        let Ok(stock) = stock::compatible(range, q.line_um, 150) else {
            continue;
        };
        let length: u32 = parse(&port["length_mm"])?;
        choices.push(((length, name), port, stock));
    }
    choices.sort_by_key(|v| v.0);
    let Some(((_, name), port, stock)) = choices.into_iter().next() else {
        return Ok(None);
    };
    let record = options.parts.remove(name).ok_or("E_BOOK missing port")?;
    require(
        b.parts.insert(name.to_owned(), record).is_none(),
        "ambiguous mating part",
    )?;
    let mut selected = port.clone();
    selected["catalog_sha256"] = json!(hash(&raw));
    b.interfaces["attachment"] = selected;
    Ok(Some(stock))
}

fn validate(port: &Value, card: &Record, rd: i32) -> Res<()> {
    let positions: usize = parse(&card.parameters["positions"])?;
    let primary: [String; 3] = parse(&port["primary"])?;
    let reverse: [String; 3] = parse(&port["reverse"])?;
    require(
        port["kind"] == "usb2_type_c_sink"
            && port["origin"] == "panel"
            && port["accessory_count"] == 1
            && !text(port, "accessory")?.is_empty()
            && card.origin == "center"
            && card.parameters["entry"] == "side"
            && card.parameters["mouth_axis"] == json!([0, -1])
            && number(&card.parameters, "mating_width_um")? <= f64::from(card.body_um[0])
            && number(&card.parameters, "mated_depth_um")? >= f64::from(card.body_um[1])
            && card.npth_um.is_empty()
            && card.pth_um.is_empty()
            && primary == ["A6", "A7", "A5"]
            && reverse == ["B6", "B7", "B5"]
            && rd == 5100
            && port["rd_ohm"] == json!([rd, rd])
            && port["wire_order"]
                .as_array()
                .is_some_and(|a| a.len() == positions)
            && ["source_sha256", "drawing_sha256"].iter().all(|k| {
                port[*k]
                    .as_str()
                    .is_some_and(|v| v.len() == 64 && v.bytes().all(|x| x.is_ascii_hexdigit()))
            }),
        "cable contact or Rd evidence",
    )?;
    let mut pins = Set::new();
    for (key, roles) in [
        ("dp_pins", &["DP"][..]),
        ("dm_pins", &["DM"][..]),
        ("cc_pins", &["CC1", "CC2"][..]),
        ("ground_pins", &["GND"][..]),
        ("vbus_pins", &["VBUS"][..]),
    ] {
        let indices: Vec<usize> = parse(&port[key])?;
        require(
            indices.len() == roles.len()
                && indices.iter().zip(roles).all(|(&i, &role)| {
                    i > 0
                        && i <= positions
                        && pins.insert(i)
                        && card.functions.get(i - 1).is_some_and(|v| v == role)
                }),
            "cable pin map",
        )?;
    }
    let open: Vec<usize> = parse(&port["open_pins"])?;
    let expected: Vec<usize> = card
        .functions
        .iter()
        .enumerate()
        .filter_map(|(i, f)| matches!(f.as_str(), "CC1" | "CC2" | "HOLD").then_some(i + 1))
        .collect();
    require(
        pins.len() == positions && open == expected,
        "isolated cable contacts",
    )
}

pub(in crate::hdi) fn confirmed(e: &Value) -> V {
    let (book, raw) = Book::section("usb_parts", "cabled", "UsbCabledPorts/1")?;
    let mut attachment = e["attachment"].clone();
    let digest = attachment
        .as_object_mut()
        .and_then(|v| v.remove("catalog_sha256"));
    require(
        digest == Some(json!(hash(&raw)))
            && attachment["mpn"] == e["connector"]
            && book.interfaces["mounts"]
                .as_array()
                .is_some_and(|items| items.contains(&attachment)),
        "cable differs from source",
    )?;
    validate(&attachment, book.get(text(&attachment, "mpn")?)?, 5100)?;
    Ok(attachment)
}

/// A mated cable is a required BOM line, never a PCB placement. Preserve
/// both connector faces and the net attachment in the editable projection.
pub(in crate::hdi) fn kit(e: &Value, board: &Value) -> V {
    let mut w = confirmed(e)?;
    let mut parts = board["parts"]
        .as_array()
        .ok_or("E_USB parts")?
        .iter()
        .filter(|p| p["mpn"] == w["mpn"]);
    let part = parts.next().ok_or("E_USB missing cable header")?;
    require(parts.next().is_none(), "ambiguous cable header")?;
    w["catalog_sha256"] = e["attachment"]["catalog_sha256"].clone();
    w["mates"] = part["id"].clone();
    w["reference"] = json!("W1");
    let mut pins = json!({});
    for (group, net) in [
        ("ground_pins", "GND"),
        ("vbus_pins", "VBUS"),
        ("dp_pins", "DP"),
        ("dm_pins", "DM"),
    ] {
        for pin in parse::<Vec<usize>>(&w[group])? {
            pins[pin.to_string()] = json!(net);
        }
    }
    require(part["bind"] == pins, "cable pin assignment")?;
    w["connected"] = pins;
    Ok(w)
}

pub(in crate::hdi) fn validate_kit(d: &Value, board: &Value) -> Res<()> {
    let flagged = board["parts"]
        .as_array()
        .ok_or("E_USB parts")?
        .iter()
        .filter(|p| p["package"]["source"].get("accessory_catalog").is_some())
        .collect::<Vec<_>>();
    if flagged.is_empty() && d.get("required_cable").is_none() {
        // A panel sink can be identified after removing the catalog marker.
        // Do not silently reinterpret a catalogued harness as a bare header.
        for p in board["parts"].as_array().ok_or("E_USB parts")? {
            let Some(sites) = p["package"]["sites"].as_array() else {
                continue;
            };
            let isolated_cc = ["CC1", "CC2"]
                .iter()
                .all(|label| sites.iter().any(|s| s[1] == *label && s[2] == "nc"));
            if isolated_cc
                && ["DP", "DM"]
                    .iter()
                    .all(|label| sites.iter().any(|s| s[1] == *label))
            {
                let (book, _) = Book::section("usb_parts", "cabled", "UsbCabledPorts/1")?;
                if book.parts.contains_key(text(p, "mpn")?) {
                    return Err("E_USB cable missing".into());
                }
            }
        }
        return Ok(());
    }
    let mut w = d["required_cable"].clone();
    let m = w.as_object_mut().ok_or("E_USB cable missing")?;
    for k in ["mates", "reference", "connected"] {
        m.remove(k);
    }
    let e = json!({"connector":w["mpn"],"attachment":w});
    require(
        flagged.len() == 1
            && flagged[0]["package"]["source"]["accessory_catalog"] == w["catalog_sha256"]
            && d["required_cable"] == kit(&e, board)?,
        "invalid USB accessory",
    )
}

pub(in crate::hdi) fn bom(w: &Value) -> Res<String> {
    let name = text(w, "accessory")?;
    let mate = text(w, "mates")?;
    require(
        ident(mate)
            && name
                .as_bytes()
                .first()
                .is_some_and(u8::is_ascii_alphanumeric)
            && name
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b" ._-()".contains(&b))
            && w["reference"] == "W1"
            && w["accessory_count"] == 1,
        "accessory BOM fields",
    )?;
    Ok(format!("ref,part,quantity,mates\nW1,{name},1,{mate}\n"))
}
