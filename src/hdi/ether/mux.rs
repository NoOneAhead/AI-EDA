//! Assign simultaneous digital functions before reserving analog inputs.
//! Search balls, not pin names in a known floorplan. Keep boot and debug pads.
use super::*;
mod cut;

pub(super) struct Bindings {
    pub mux: Value,
    pub nets: Map<String, String>,
}
impl Bindings {
    pub fn pin(&self, net: &str) -> Res<String> {
        self.nets
            .iter()
            .find(|(_, n)| n.as_str() == net)
            .map(|(k, _)| format!("U1.{k}"))
            .ok_or_else(|| format!("E_MUX missing {net}"))
    }
}
struct Choice {
    net: &'static str,
    function: &'static str,
    balls: Vec<String>,
}

type Ranked = ((i64, i64), Map<String, String>);

fn pick(
    choices: &[Choice],
    active: &mut Map<String, String>,
    pos: &Map<String, Pt>,
    edge: &Map<String, i64>,
    best: &mut Option<Ranked>,
    budget: &mut usize,
) -> Res<()> {
    *budget = budget.checked_sub(1).ok_or("E_MUX combination budget")?;
    if let Some((head, tail)) = choices.split_first() {
        for b in &head.balls {
            if !active.contains_key(b) {
                active.insert(b.clone(), head.net.into());
                pick(tail, active, pos, edge, best, budget)?;
                active.remove(b);
            }
        }
    } else {
        let mut cost = 0;
        for signals in [
            &[
                "REF50", "MDIO", "MDC", "CRS_DV", "RXD0", "RXD1", "TXEN", "TXD0", "TXD1",
            ][..],
            &["CT", "CR"],
            &["DP", "DM"],
            &["SWDIO", "SWCLK"],
        ] {
            let balls = active
                .iter()
                .filter(|(_, n)| signals.contains(&n.as_str()))
                .map(|(b, _)| pos[b])
                .collect::<Vec<_>>();
            for (i, p) in balls.iter().enumerate() {
                for &q in &balls[..i] {
                    cost += p.d2(q)
                }
            }
        }
        let exits = active
            .iter()
            .filter(|(_, net)| {
                matches!(
                    net.as_str(),
                    "REF50"
                        | "MDIO"
                        | "MDC"
                        | "CRS_DV"
                        | "RXD0"
                        | "RXD1"
                        | "TXEN"
                        | "TXD0"
                        | "TXD1"
                )
            })
            .map(|(p, _)| edge.get(p).copied().unwrap_or(0))
            .sum::<i64>();
        let rank = (exits, cost);
        if best.as_ref().is_none_or(|(old, _)| rank < *old) {
            *best = Some((rank, active.clone()))
        }
    }
    Ok(())
}

pub(super) fn assign(m: &Value, q: &Request) -> Res<Bindings> {
    assign_with_rules(m, q, None)
}
pub(super) fn assign_with_rules(
    m: &Value,
    q: &Request,
    rules: Option<(i32, i32)>,
) -> Res<Bindings> {
    choose(m, q, rules, false)
}
pub(super) fn choose(
    m: &Value,
    q: &Request,
    rules: Option<(i32, i32)>,
    outer: bool,
) -> Res<Bindings> {
    let pkg: Package = parse(&m["package"])?;
    let ball = m["balls"].as_object().ok_or("E_MUX balls")?;
    let pos: Map<_, _> = pkg.sites.iter().map(|x| (x.0.clone(), x.3)).collect();
    require(
        pos.len() == pkg.sites.len()
            && pos.len() == ball.len()
            && pos.len() >= q.min_balls
            && pos.len() == parse::<usize>(&m["ball_count"])?
            && ball.keys().all(|b| pos.contains_key(b)),
        "BGA ball count or duplicate",
    )?;
    let mut fixed: Map<String, String> = parse(&m["required"])?;
    let mut available = Set::new();
    for (b, c) in ball {
        let name = text(c, "name")?;
        if name.contains("BOOT1") {
            require(
                fixed.insert(b.clone(), "BOOT1".into()).is_none(),
                "BOOT1 reserved",
            )?
        }
        if c["gpio"] == true
            && !fixed.contains_key(b)
            && !matches!(
                name.split(['-', '/']).next(),
                Some("PB3" | "PB4" | "PA15" | "PC13" | "PC14" | "PC15")
            )
        {
            available.insert(b.clone());
        }
    }
    require(
        fixed.keys().all(|b| pos.contains_key(b)) && fixed.values().any(|s| s == "BOOT1"),
        "boot or required ball",
    )?;
    let mut choices = vec![];
    for (net, function) in [
        ("REF50", "ETH_REF_CLK"),
        ("MDIO", "ETH_MDIO"),
        ("MDC", "ETH_MDC"),
        ("CRS_DV", "ETH_CRS_DV"),
        ("RXD0", "ETH_RXD0"),
        ("RXD1", "ETH_RXD1"),
        ("TXEN", "ETH_TX_EN"),
        ("TXD0", "ETH_TXD0"),
        ("TXD1", "ETH_TXD1"),
        ("DP", "USB_OTG_FS_DP"),
        ("DM", "USB_OTG_FS_DM"),
        ("VBUS_S", "USB_OTG_FS_VBUS"),
        ("CT", "CAN1_TX"),
        ("CR", "CAN1_RX"),
        ("SWDIO", "SYS_JTMS-SWDIO"),
        ("SWCLK", "SYS_JTCK-SWCLK"),
        ("HSE", "RCC_OSC_IN"),
    ] {
        let balls = available
            .iter()
            .filter(|b| {
                let c = &ball[*b];
                c["functions"]
                    .as_array()
                    .is_some_and(|fs| fs.iter().any(|s| s == function))
                    && (!function.starts_with("ETH_") && !function.starts_with("CAN1_")
                        || c["af"][function].is_u64())
            })
            .cloned()
            .collect::<Vec<_>>();
        require(!balls.is_empty(), &format!("missing AF {function}"))?;
        choices.push(Choice {
            net,
            function,
            balls,
        });
    }
    choices.sort_by_key(|x| x.balls.len());
    let mut best = None;
    let mut budget = 8192;
    // When escaping a separate line interface, minimize the total depth
    // of the RMII terminals before minimizing within-group distance.
    let mut edge = Map::new();
    if outer {
        let depth = |v: i32, axis: fn(&Pt) -> i32| {
            let lo = pos.values().map(axis).min().unwrap();
            let hi = pos.values().map(axis).max().unwrap();
            i64::from((v - lo).min(hi - v))
        };
        for (key, pt) in &pos {
            edge.insert(key.clone(), depth(pt.0, |p| p.0).min(depth(pt.1, |p| p.1)));
        }
    }
    pick(&choices, &mut fixed, &pos, &edge, &mut best, &mut budget)?;
    let ((exits, cost), mut nets) = best.ok_or("E_MUX shared balls")?;
    let mut mux = json!({"spatial_cost_um2":cost,"search_nodes":8192-budget});
    if outer {
        mux["bus_depth_um"] = json!(exits);
    }
    for ch in &choices {
        let b = ch
            .balls
            .iter()
            .find(|b| nets.get(*b).is_some_and(|n| n == ch.net))
            .ok_or("E_MUX selection")?;
        mux["assigned"][ch.net] = json!({"ball":b,"pad":ball[b]["name"],"function":ch.function,"af":ball[b]["af"][ch.function]});
    }
    // The dedicated pad is used in plain GPIO mode. FS and HS sensing
    // blocks are forbidden to avoid bias current and preserve PB13 for RMII.
    mux["assigned"]["VBUS_S"]["operating_mode"] = json!("GPIO_input_no_pull");
    mux["assigned"]["VBUS_S"]["otg_hardware_vbus_enabled"] = json!(false);
    let mut analog = vec![];
    for b in available.iter().filter(|b| !nets.contains_key(*b)) {
        let c = &ball[b];
        let name = text(c, "name")?;
        for f in parse::<Vec<String>>(&c["functions"])? {
            if let Some(ch) = f.strip_prefix("ADC3_IN").and_then(|v| v.parse::<u8>().ok()) {
                analog.push((
                    !name.starts_with("PF"),
                    pos[b].d2(pos[text(&mux["assigned"]["MDC"], "ball")?]),
                    ch,
                    b.clone(),
                    f,
                ))
            }
        }
    }
    let mut alternatives = Map::new();
    if rules.is_some() {
        // This MCU profile has no package-level analog aliases. Do not
        // infer a second legal ball by vacating the first one in a swap.
        let mut seen = Set::new();
        for (_, _, ch, b, _) in &analog {
            require(
                ball[b]["role"] == "signal"
                    && *ch < 16
                    && seen.insert(*ch)
                    && alternatives.insert(b.clone(), *ch).is_none(),
                "E_MUX conflicting ADC role",
            )?;
        }
    }
    analog.sort();
    let mut channels = Set::new();
    for (_, _, ch, b, f) in analog {
        if channels.len() == q.channels {
            break;
        }
        if nets.contains_key(&b) || !channels.insert(ch) {
            continue;
        }
        let net = format!("ADC{}", channels.len());
        mux["assigned"][&net] = json!({"ball":b,"pad":ball[&b]["name"],"function":f,"channel":ch});
        nets.insert(b, net);
    }
    require(channels.len() == q.channels, "ADC channels")?;
    let mdio = text(&mux["assigned"]["MDIO"], "ball")?;
    let outputs: Set<_> = available
        .iter()
        .filter(|b| {
            !nets.contains_key(*b)
                && text(&ball[*b], "name")
                    .is_ok_and(|s| !s.contains('/') && !s.contains('-') && s.starts_with('P'))
                && !ball[*b]["functions"].as_array().is_some_and(|f| {
                    f.iter().any(|n| {
                        n.as_str().is_some_and(|s| {
                            s.starts_with("RCC_") || s.starts_with("SYS_") || s.starts_with("ADC")
                        })
                    })
                })
        })
        .cloned()
        .collect();
    let reset = outputs
        .iter()
        .min_by_key(|b| pos[*b].d2(pos[mdio]))
        .ok_or("E_MUX reset")?;
    nets.insert(reset.clone(), "PHY_RST".into());
    mux["assigned"]["PHY_RST"] = json!({"ball":reset,"pad":ball[reset]["name"],"function":"GPIO_push_pull","startup":"hold low then release after supply and REF50 valid"});
    let mut io = Bindings { mux, nets };
    if let Some(limits) = rules {
        cut::refine(&mut io, &pkg, &pos, ball, &outputs, &alternatives, limits)?;
    }
    Ok(io)
}

pub(super) fn add(a: &mut Assembly, m: &Value, io: &Bindings) -> Res<()> {
    let mut p: Package = parse(&m["package"])?;
    let mpn = text(m, "mpn")?;
    for (k, name, r, _, _) in &mut p.sites {
        require(m["balls"][k.as_str()]["name"] == *name, "MCU ball identity")?;
        let terminal = format!("U1.{k}");
        match io.nets.get(k) {
            Some(n) => {
                match n.as_str() {
                    "MDC" | "TXEN" | "TXD0" | "TXD1" | "CT" | "PHY_RST" => *r = "output".into(),
                    "REF50" | "CRS_DV" | "RXD0" | "RXD1" | "CR" | "VBUS_S" | "HSE" | "SWCLK"
                    | "BOOT1" => *r = "input".into(),
                    n if n.starts_with("ADC") => *r = "input".into(),
                    _ => (),
                }
                a.nets.entry(n.clone()).or_default().push(terminal);
            }
            None => {
                require(
                    matches!(r.as_str(), "signal" | "nc" | "unused" | "reserved"),
                    "unassigned mandatory MCU ball",
                )?;
                if r == "signal" {
                    *r = "unused".into()
                }
                a.nc.push(terminal);
            }
        }
    }
    a.bom.insert("U1".into(), mpn.into());
    a.parts
        .push(json!({"id":"U1","mpn":mpn,"package":p,"bind":io.nets}));
    Ok(())
}
