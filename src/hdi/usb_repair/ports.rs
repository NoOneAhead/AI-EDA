//! Bind signal, source, return and protection ports using the same hash-checked
//! component data as the synthesizer. The independent checker reads originals.
use super::*;

pub(super) struct Ports {
    pub alternate: [String; 2],
    pub protection: [String; 2],
    pub source: [String; 2],
    pub sink: [String; 2],
    pub span: i32,
    pub report: Value,
}

fn pick<'a>(b: &'a Board, mpn: &Value) -> Res<&'a str> {
    let mut it = b.d.parts.iter().filter(|p| mpn == p.mpn.as_str());
    let id = &it.next().ok_or("E_USB_REPAIR missing device")?.id;
    require(it.next().is_none(), "ambiguous USB port instance")?;
    Ok(id)
}
fn differential(ids: &[String; 2], b: &Board) -> Res<i32> {
    let pts = ids
        .each_ref()
        .map(|k| b.pins.iter().find(|p| &p.id == k).map(|p| p.at));
    let [Some(p), Some(n)] = pts else {
        return Err("E_USB_REPAIR data pad".into());
    };
    require(p.0 == n.0 || p.1 == n.1, "endpoint axes")?;
    Ok((p.0 - n.0).abs() + (p.1 - n.1).abs())
}
pub(super) fn read(b: &Board, d: &Value) -> Res<Ports> {
    require(
        b.d.coupled.len() == 1 && b.n() == 4,
        "one four-layer differential interface",
    )?;
    let c = &b.d.coupled[0];
    let (book, raw) = assembly::Book::document("usb_parts", "UsbParts/1")?;
    let api = book.interfaces;
    let device = &d["electrical"];
    let panel = device
        .get("attachment")
        .map(|_| usb::panel::confirmed(device))
        .transpose()?;
    let sink = panel.as_ref().unwrap_or(&api["usbc_sink"]);
    if device.get("topology").is_some() || device.get("receptacle").is_some() {
        let digest = hash(&raw);
        require(
            device["book_sha256"] == digest && device["receptacle"]["book_sha256"] == digest,
            "USB book changed",
        )?;
    }
    let mut chips = api
        .as_object()
        .ok_or("E_USB_REPAIR interfaces")?
        .iter()
        .filter(|(k, x)| k.starts_with("usb_uart") && x["mpn"] == device["bridge"]);
    let (_, chip) = chips.next().ok_or("E_USB_REPAIR missing controller")?;
    require(chips.next().is_none(), "ambiguous bridge profile")?;
    let port = pick(b, &device["connector"])?;
    let bridge = pick(b, &chip["mpn"])?;
    require(
        device["data_protection"] == chip["data_protection"],
        "controller and data clamp mismatch",
    )?;
    let single = device["data_protection"] == "data_esd_single";
    let data = if single {
        &api["data_esd_single"]
    } else {
        &api["data_esd"]
    };
    let clamp = |card: &Value, io: usize, net: &str| -> Res<&str> {
        let tag = io.to_string();
        let gnd = parse::<usize>(&card["ground_pin"])?.to_string();
        let mut parts = b.d.parts.iter().filter(|p| {
            card["mpn"] == p.mpn.as_str()
                && p.bind.get(&tag).is_some_and(|k| k == net)
                && p.bind.get(&gnd) == Some(&b.d.ground)
        });
        let p = parts.next().ok_or("E_USB missing signal or return")?;
        require(parts.next().is_none(), "ambiguous clamp")?;
        Ok(p.id.as_str())
    };
    let header = pick(b, &api["uart_header"]["mpn"])?;
    let pin = |s: &str| {
        b.pins
            .iter()
            .find(|p| p.id == s)
            .ok_or_else(|| format!("E_USB_REPAIR unknown pin {s}"))
    };
    let expected = |owner: &str, i: usize, net: &str| -> Res<String> {
        let id = format!("{owner}.{i}");
        require(
            !net.is_empty() && pin(&id)?.net == net,
            "physical port binding",
        )?;
        Ok(id)
    };
    let mut alternate = [String::new(), String::new()];
    let mut protection = alternate.clone();
    let tvs_io: [usize; 2] = if single {
        [parse(&data["io_pin"])?; 2]
    } else {
        parse(&data["io_pins"])?
    };
    let mut owners = Set::new();
    for (j, key) in ["dp", "dm"].into_iter().enumerate() {
        let net = c.nets[j].as_str();
        let tag = format!("{key}_pin");
        let contacts = parse::<Vec<usize>>(&sink[format!("{tag}s")])?;
        let endpoints = if panel.is_some() { 1 } else { 2 };
        require(contacts.len() == endpoints, "USB board contact count")?;
        let mut first = false;
        for t in contacts {
            let id = expected(port, t, net)?;
            if id == c.pins[0][j] {
                first = true;
            } else {
                alternate[j] = id;
            }
        }
        if panel.is_some() && first {
            alternate[j].clone_from(&c.pins[0][j]);
        }
        let tvs = clamp(data, tvs_io[j], net)?;
        owners.insert(tvs);
        expected(tvs, parse(&data["ground_pin"])?, &b.d.ground)?;
        protection[j] = expected(tvs, tvs_io[j], net)?;
        let remote = expected(bridge, parse(&chip[&tag])?, net)?;
        require(
            first
                && !alternate[j].is_empty()
                && c.pins[1][j] == remote
                && b.nets[net].len() == endpoints + 2,
            "USB board contacts, protection and sink required",
        )?;
    }
    let gnd = &b.d.ground;
    let mut source = [String::new(), String::new()];
    let feed = format!("{bridge}.{}", parse::<usize>(&chip["vbus_pin"])?);
    let rail = pin(&feed)?.net.as_str();
    for (j, (list, net)) in [("vbus_pins", rail), ("ground_pins", gnd.as_str())]
        .into_iter()
        .enumerate()
    {
        for i in parse::<Vec<usize>>(&sink[list])? {
            let id = expected(port, i, net)?;
            if pin(&id)?.role == "source" {
                source[j] = id;
            }
        }
        require(!source[j].is_empty(), "USB supply pin role")?;
    }
    let mut ground = Vec::new();
    for k in parse::<Vec<usize>>(&chip["ground_pins"])? {
        let g = expected(bridge, k, gnd)?;
        let s = pin(&g)?
            .land
            .as_ref()
            .ok_or("E_USB_REPAIR ground pad")?
            .size;
        ground.push((i64::from(s.0) * i64::from(s.1), g));
    }
    ground.sort();
    let via = ground.last().ok_or("E_USB_REPAIR bridge return")?.1.clone();
    require(
        owners.len() == 1 + usize::from(single),
        "inconsistent data clamp count",
    )?;
    let supply_tvs = clamp(&api["vbus_esd"], parse(&api["vbus_esd"]["io_pin"])?, rail)?;
    require(!owners.contains(supply_tvs), "shared VBUS clamp")?;
    expected(supply_tvs, parse(&api["vbus_esd"]["io_pin"])?, rail)?;
    expected(supply_tvs, parse(&api["vbus_esd"]["ground_pin"])?, gnd)?;
    let cc = parse::<[usize; 2]>(&sink["cc_pins"])?.map(|i| format!("{port}.{i}"));
    let mut pull = vec![];
    if panel.is_some() {
        for key in &cc {
            require(
                pin(key)?.role == "nc" && pin(key)?.net.is_empty(),
                "duplicate CC termination",
            )?;
        }
    } else {
        for k in &cc {
            let n = pin(k)?.net.as_str();
            let others = b
                .nets
                .get(n)
                .filter(|v| v.len() == 2)
                .ok_or("E_USB_REPAIR CC load")?;
            let p = others
                .iter()
                .map(|&i| &b.pins[i])
                .find(|p| p.id != *k && p.role == "passive")
                .ok_or("E_USB_REPAIR CC resistor")?;
            let id = p.id.rsplit_once('.').ok_or("E_USB_REPAIR CC pin")?.0;
            let part =
                b.d.parts
                    .iter()
                    .find(|p| p.id == id)
                    .ok_or("E_USB_REPAIR CC owner")?;
            require(
                part.bind.len() == 2 && part.bind.values().any(|v| v == gnd),
                "CC return",
            )?;
            pull.push(id);
        }
        require(
            pull[0] != pull[1] && pin(&cc[0])?.net != pin(&cc[1])?.net,
            "independent CC pulls",
        )?;
    }
    let mut uart = Vec::new();
    for (k, n) in parse::<Vec<String>>(&api["uart_header"]["engineering_order"])?
        .iter()
        .enumerate()
    {
        uart.push(expected(header, k + 1, n)?);
    }
    for key in ["txd", "rxd"] {
        expected(
            bridge,
            parse(&chip[format!("{key}_pin")])?,
            &key.to_ascii_uppercase(),
        )?;
    }
    let span = differential(&c.pins[0], b)?.min(differential(&c.pins[1], b)?);
    let mut report = json!({"primary":c.pins[0],"reverse":alternate,"sink":c.pins[1],
        "data_protection":protection,"data_series":[],"cc":cc,"pull_down":pull,"rd_ohm":sink["cc_rd_ohm"],
        "uart":uart,"supply_tvs":supply_tvs,
        "scope":"Parallel data clamp pins must lie on both paths. VBUS clamp order and CC surge protection unverified. No series data components in this controller topology."});
    if let Some(attachment) = panel {
        report["rd_ohm"] = attachment["rd_ohm"].clone();
        report["cable"] = attachment;
        report["scope"] = json!(
            "Type-C contacts converge in the mandatory harness. Both receive the same PCB geometry check. Cable continuity, SI, CC rating, shielding and surge immunity unmeasured."
        );
    }
    Ok(Ports {
        report,
        alternate,
        protection,
        source,
        sink: [feed, via],
        span,
    })
}

fn distance(s: Shape, other: Shape, lower: i32, upper: i32) -> i32 {
    let (mut lo, mut hi) = (lower, upper);
    while lo + 1 < hi {
        let m = lo + (hi - lo) / 2;
        if s.too_close(other, m) {
            hi = m;
        } else {
            lo = m;
        }
    }
    lo
}
/// Integer lower bound from the actual variable-width copper. Includes
/// alien pads, traces, probes, and through lands on this board.
pub(super) fn margin(b: &Board, runs: &[Run]) -> Res<i32> {
    let mut worst = 2000;
    for k in &b.d.coupled[0].nets {
        let r = runs
            .iter()
            .find(|t| t.net == *k)
            .ok_or("E_USB_REPAIR missing rail")?;
        for (i, &(a, z, l)) in r.lines.iter().enumerate() {
            let shape = Shape::stroke(a, z, b.trace_width(r, i));
            let mut test = |m: &str, target: Shape| {
                if m != k {
                    let gap = b.spacing(k).max(b.spacing(m));
                    let d = distance(shape, target, gap, gap + worst + 1);
                    worst = worst.min(d - gap);
                }
            };
            for p in &b.pins {
                if p.l == l {
                    test(&p.net, p.shape());
                }
            }
            for (n, v) in b.barrels(runs) {
                if v.layers().contains(&l) {
                    test(n, Shape::circle(v.at, v.land));
                }
            }
            for t in runs {
                for (j, &(u, v, d)) in t.lines.iter().enumerate() {
                    if d == l {
                        test(&t.net, Shape::stroke(u, v, b.trace_width(t, j)));
                    }
                }
                if let Some((at, m)) = t.probe
                    && m == l
                {
                    test(&t.net, Shape::circle(at, 500));
                }
            }
        }
    }
    Ok(worst)
}
