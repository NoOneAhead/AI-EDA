//! Discrete two-channel 1:1 isolation and a vertical, all-SMT line port.
//! Preserve differential polarity through both windings. The pair assignment
//! crosses over at the PHY so its two banks can leave in order.
use super::*;

pub(super) fn attach(book: &mut Book, q: &Request) -> Res<()> {
    let dir = crate::catalog::root()?.join("ether");
    if !dir.join("isolated.json").exists() && !dir.join("isolated.sha256").exists() {
        return Ok(());
    }
    let (data, raw) = Book::section("ether", "isolated", "EthernetFrontEnd/1")?;
    let mut card = data.interfaces;
    require(
        card["topology"] == "isolated_10_100"
            && card["mapping"] == "crossover"
            && card["phy_transmit_to"] == json!([3, 6])
            && card["phy_receive_from"] == json!([1, 2])
            && card["jack_pins"] == json!([1, 2, 3, 6])
            && card["phy_pins"] == json!([21, 20, 23, 22])
            && card["design"].as_array().is_some_and(|v| !v.is_empty())
            && data.parts.len() == 4,
        "E_BOOK isolated Ethernet interface",
    )?;
    for (mpn, record) in data.parts {
        require(
            record.origin == "center"
                && record.npth_um.is_empty()
                && record.pth_um.is_empty()
                && record.overhang_um.is_none()
                && book.parts.insert(mpn, record).is_none(),
            "E_BOOK non-surface part or duplicate",
        )?;
    }
    for key in ["connector", "transformer", "capacitor"] {
        let part = book.get(text(&card, key)?)?;
        let [lo, hi] = parse::<[f64; 2]>(&part.limits["operating_c"])?;
        require(
            lo <= q.ambient_c[0] && q.ambient_c[1] + q.max_rise_k <= hi,
            "E_BOOK operating range",
        )?;
    }
    let jack = book.get(text(&card, "connector")?)?;
    let magnet = book.get(text(&card, "transformer")?)?;
    let r = book.get(text(&card, "termination")?)?;
    let c = book.get(text(&card, "capacitor")?)?;
    require(
        jack.parameters["contacts"] == 8
            && jack.parameters["entry"] == "vertical"
            && magnet.parameters["turns"] == json!([1, 1])
            && magnet.parameters["channels"] == 2
            && r.parameters["r_ohm"] == 75
            && number(&c.parameters, "c_f")? == 1e-9
            && number(&c.limits, "rated_v_dc")? >= 2000.,
        "E_BOOK line termination",
    )?;
    card["sha256"] = json!(hash(&raw));
    book.interfaces["isolated"] = card;
    Ok(())
}

pub(super) fn install(s: &mut System) -> Res<()> {
    let info = &s.i["isolated"];
    let connector = text(info, "connector")?;
    let transformer = text(info, "transformer")?;
    let resistor = text(info, "termination")?;
    let capacitor = text(info, "capacitor")?;
    s.add(
        "JETH",
        connector,
        &[
            "MT_P", "MT_N", "MR_P", "SP45", "SP45", "MR_N", "SP78", "SP78", "", "",
        ],
    )?;
    s.add(
        "TETH",
        transformer,
        &[
            "RX_P", "E33", "RX_N", "", "", "TX_P", "E33", "TX_N", "MR_N", "RCM", "MR_P", "", "",
            "MT_N", "TCM", "MT_P",
        ],
    )?;
    for (i, (node, anchor, common)) in [
        ("TCM", "TETH.15", "BCM"),
        ("RCM", "TETH.10", "BCM"),
        ("SP45", "JETH.4", "BSP"),
        ("SP78", "JETH.7", "BSP"),
    ]
    .into_iter()
    .enumerate()
    {
        let id = format!("RCB{}", i + 1);
        s.add(&id, resistor, &[node, common])?;
        s.group(
            anchor.split_once('.').unwrap().0,
            "termination",
            Some(anchor),
            &[id],
        );
    }
    for (i, net) in ["BCM", "BSP"].into_iter().enumerate() {
        let owner = format!("RCB{}", i * 2 + 1);
        let id = format!("CCB{}", i + 1);
        s.add(&id, capacitor, &[net, "CHASSIS"])?;
        s.group(&owner, "termination", Some(&format!("{owner}.2")), &[id]);
    }
    s.header("JCH", "two", &[("CHASSIS", "passive"); 2])
}

pub(super) fn constrain(board: &mut Value, placement: &mut Value, card: &Value) -> Res<()> {
    let pairs = board["coupled"]
        .as_array_mut()
        .ok_or("E_BOOK missing differential pairs")?;
    for (i, group, bridge, line) in [
        (
            1,
            ["MT_P", "MT_N"],
            ["TETH.6", "TETH.8"],
            ["TETH.16", "TETH.14"],
        ),
        (
            2,
            ["MR_P", "MR_N"],
            ["TETH.1", "TETH.3"],
            ["TETH.11", "TETH.9"],
        ),
    ] {
        let mut cable = pairs[i].clone();
        cable["nets"] = json!(group);
        cable["pins"][0] = json!(line);
        cable["transitions"] = json!(0);
        pairs[i]["pins"][1] = json!(bridge);
        pairs.push(cable);
    }
    let [low, high] = parse::<[i32; 2]>(&card["transformer_to_phy_um"])?;
    let [near, far] = parse::<[i32; 2]>(&card["transformer_to_jack_um"])?;
    require(
        (1..=high).contains(&low) && (1..=far).contains(&near),
        "E_BOOK transformer clearance",
    )?;
    board["rules"]["distance"] = json!([
        ["JETH", "TETH", near, far],
        ["TETH", "UPHY", low, high.min(50000)]
    ]);
    // Keep the parallel transmit bus together ahead of span sorting.
    // Use the PHY's actual input bindings so net names are immaterial.
    let phy = board["parts"]
        .as_array()
        .and_then(|parts| parts.iter().find(|p| p["id"] == "UPHY"))
        .ok_or("E_BOOK missing PHY")?;
    let mut priority = Map::new();
    for pad in phy["package"]["sites"]
        .as_array()
        .ok_or("E_BOOK PHY pins")?
    {
        if pad[2] == "input" && matches!(pad[1].as_str(), Some("TXEN" | "TXD0" | "TXD1")) {
            let key = pad[0].as_str().ok_or("E_BOOK PHY pin")?;
            priority.insert(text(&phy["bind"], key)?.to_owned(), 1);
        }
    }
    require(priority.len() == 3, "E_BOOK unbound RMII transmitter")?;
    board["rules"]["priority"] = json!(priority);
    board["rules"]["rotation"] = json!({"TETH":[180]});
    let jack = board["parts"]
        .as_array()
        .and_then(|p| p.iter().find(|x| x["id"] == "JETH"))
        .ok_or("E_BOOK missing socket")?;
    let lands = &jack["package"]["lands"];
    let mut depth = parse::<[i32; 2]>(&jack["package"]["body"])?[1] / 2;
    for site in jack["package"]["sites"]
        .as_array()
        .ok_or("E_BOOK socket pads")?
    {
        let y = parse::<[i32; 2]>(&site[3])?[1];
        let pad = site[4].as_str().ok_or("E_BOOK pin label")?;
        let half = parse::<[i32; 2]>(&lands[pad]["mask"])?[1] / 2;
        depth = depth.max(y.abs() + half);
    }
    // Leave at least one routing grid step for the edge clearance, then
    // snap the component envelope to the actual placement grid.
    let step = parse::<i32>(&placement["step"])?;
    require(step > 0, "E_BOOK edge step")?;
    let inset = ((depth + step - 1) / step + 1) * step;
    placement["edge"]["JETH"] = json!([["top", inset, 180]]);
    placement["edge"]["JCH"] = json!([["top", 5000, 0], ["left", 5000, 90]]);
    placement["near"]
        .as_array_mut()
        .ok_or("E_BOOK proximity")?
        .push(json!(["JETH", "JCH", 32000]));
    Ok(())
}
