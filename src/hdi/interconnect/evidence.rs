//! Validate schematic, device binding and each jack from PCB contacts in
//! board coordinates. Signal identity comes from active pins, not wire color.
use super::*;

impl<'a> View<'a> {
    pub(super) fn new(card: &'a Card, lib: &Value) -> Res<Self> {
        Self::bind(card, lib, false)
    }
    pub(super) fn bind(card: &'a Card, lib: &Value, discover: bool) -> Res<Self> {
        let src = &card.design;
        let sol = &src["solution"];
        let board = Board::compile(parse(&sol["board"])?, lib)?;
        let runs: Vec<Run> = parse(&sol["routes"])?;
        require(
            id(&card.id)
                && src["ok"].is_boolean()
                && sol["ok"] == true
                && src["key"] == board.key
                && board.verify(&runs)?.is_empty(),
            "board key or cold DRC",
        )?;
        let mut parts = Map::new();
        let s = &src["schematic"];
        let bom: Map<String, String> = parse(&s["bom"])?;
        require(
            bom.len() == board.d.parts.len()
                && board.d.parts.iter().enumerate().all(|(i, x)| {
                    id(&x.id)
                        && bom.get(&x.id) == Some(&x.mpn)
                        && parts.insert(x.id.clone(), i).is_none()
                }),
            "assembly identity",
        )?;
        let mut binding = Map::new();
        for (net, pins) in parse::<Map<String, Vec<String>>>(&s["nets"])? {
            require(
                !net.is_empty()
                    && !pins.is_empty()
                    && pins
                        .into_iter()
                        .all(|p| binding.insert(p, net.clone()).is_none()),
                "schematic net",
            )?;
        }
        for p in parse::<Vec<String>>(&s["nc"])? {
            require(binding.insert(p, String::new()).is_none(), "schematic NC")?;
        }
        let mut pins = Map::new();
        require(
            binding.len() == board.pins.len()
                && board.pins.iter().enumerate().all(|(i, p)| {
                    binding.get(&p.id) == Some(&p.net) && pins.insert(p.id.clone(), i).is_none()
                }),
            "schematic mismatch",
        )?;
        let mut ports = Map::new();
        require(
            (discover && card.ports.is_empty())
                || (1..=12).contains(&card.ports.len())
                    && card.ports.iter().enumerate().all(|(i, p)| {
                        id(&p.id)
                            && matches!(p.role.as_str(), "controller" | "device")
                            && p.rate_hz[0] > 0
                            && p.rate_hz[0] <= p.rate_hz[1]
                            && p.rate_hz[1] <= 50000000
                            && (1..=8).contains(&p.signals.len())
                            && p.signals
                                .values()
                                .all(|opts| (1..=12).contains(&opts.len()))
                            && ports.insert(p.id.clone(), i).is_none()
                    }),
            "invalid board ports",
        )?;
        let mut v = Self {
            card,
            board,
            ports,
            pins,
            parts,
            voltage_net: String::new(),
        };
        let s = &card.supply;
        let supply = v.pin(&s.pins[0])?;
        let ground = v.pin(&s.pins[1])?;
        let logic = v.pin(&card.logic.pin)?;
        let jack = v.part(&supply.id)?;
        let chip = v.part(&logic.id)?;
        require(
            v.part(&ground.id)?.id == jack.id
                && ground.net == v.board.d.ground
                && supply.net != ground.net
                && logic.net != ground.net
                && logic.net != supply.net
                && [logic, ground, supply].iter().all(|p| p.role == "source")
                && chip.id != jack.id
                && spans(s.accepted_v, s.source_v)
                && spans([2.7, 3.6], card.logic.range_v)
                && card.logic.range_v[0] <= 3.3
                && card.logic.range_v[1] >= 3.3,
            "external input polarity, independent logic source or voltage range",
        )?;
        // When a board already specifies its input, never expand its domain.
        let mut bound = false;
        for known in [
            &src["selected"]["input_v"],
            &src["electrical"]["supply_v"],
            &src["schematic"]["ratings"]["vin_v"],
        ] {
            if known.is_array() {
                bound = true;
                require(
                    spans(parse(known)?, s.accepted_v),
                    "claimed input outside board range",
                )?;
            }
        }
        require(bound, "no source-voltage evidence")?;
        v.voltage_net = logic.net.clone();
        Ok(v)
    }
    fn pin(&self, x: &str) -> Res<&Pin> {
        Ok(&self.board.pins[*self
            .pins
            .get(x)
            .ok_or_else(|| format!("E_CABLE unknown pin {x}"))?])
    }
    fn part(&self, x: &str) -> Res<&Part> {
        let (id, _) = x.split_once('.').ok_or("E_CABLE pin id")?;
        Ok(&self.board.d.parts[*self.parts.get(id).ok_or("E_CABLE no member")?])
    }
    fn jack(&self, inv: &Inventory, id: &str) -> V {
        let pad = self.pin(id)?;
        let part = self.part(id)?;
        let mpn = &part.mpn;
        let header = &inv.record["headers"][mpn];
        let book = text(header, "book")?;
        let rec = inv
            .books
            .get(book)
            .ok_or("E_CABLE unknown connector")?
            .get(mpn)?;
        let n: usize = parse(&header["pins"])?;
        let [lo, hi]: [u64; 2] = parse(&inv.record["housing"]["post_length_um"])?;
        let height: u64 = parse(&header["post_height_um"])?;
        let pkg = part
            .package
            .as_ref()
            .ok_or("E_CABLE header needs an explicit pin map")?;
        let post = number(header, "post_square_in")? * 25400.;
        let target = number(&inv.record["contact"], "mate_square_um")?;
        require(
            (2..=64).contains(&n)
                && rec.pads_um.len() == n
                && pkg.sites.len() == n
                && (lo..=hi).contains(&height)
                && rec.parameters["post_height_um"] == height
                && post > 0.
                && target > 0.
                && rec.parameters["pitch_um"] == header["pitch_um"]
                && header["pitch_um"] == inv.record["housing"]["pitch_um"],
            "connector envelope",
        )?;
        for (i, &[x, y, w, h]) in rec.pads_um.iter().enumerate() {
            let label = (i + 1).to_string();
            let p = pkg
                .sites
                .iter()
                .find(|p| p.0 == label)
                .ok_or("E_CABLE missing contact")?;
            require(
                p.1 == rec.functions[i]
                    && p.3 == Pt(x, y)
                    && pkg
                        .lands
                        .get(&p.4)
                        .is_some_and(|a| a.size == Pt(w, h) && a.rect),
                "header contact mismatch",
            )?;
        }
        let number: usize = id
            .split_once('.')
            .and_then(|(_, n)| n.parse().ok())
            .ok_or("E_CABLE pin number")?;
        Ok(
            json!({"board":self.card.id,"jack":part.id,"pin":id,"contact":number,"mpn":mpn,"net":pad.net,
            "housing":header["housing"],"positions":n,"post_minus_nominal_um":post-target,
            "pad_um":pad.at,"pin1_pad_um":self.pin(&format!("{}.1",part.id))?.at,
            "bottom":part.bottom,"rotation":part.rot}),
        )
    }
    pub(super) fn power_contact(&self, inv: &Inventory) -> Res<()> {
        for id in &self.card.supply.pins {
            self.jack(inv, id)?;
        }
        Ok(())
    }
    pub(super) fn domain(&self, inv: &Inventory) -> V {
        let card = self.card;
        let src = self.part(&card.logic.pin)?;
        let input = self.pin(&card.supply.pins[0])?;
        let g = &self.board.d.ground;
        let feed = &input.net;
        let rail = &self.voltage_net;
        let board = &card.design;
        let limit = number(&board["recommended_conditions"], "max_drop_fraction")?;
        require((0.0..=0.1).contains(&limit), "logic IR budget")?;
        let ldo = text(&inv.books["bga"].interfaces["power"], "ldo")?;
        let buck = &inv.books["thermal_parts"].interfaces["buck"];
        let (range, regulator) = if src.mpn == ldo {
            let part = inv.books["bga"].get(ldo)?;
            require(
                [("1", feed), ("2", g), ("3", feed), ("5", rail)]
                    .iter()
                    .all(|(k, v)| src.bind.get(*k) == Some(v))
                    && spans(parse(&part.limits["input_v"])?, card.supply.source_v),
                "regulator VIN, EN, ground or output",
            )?;
            let v = number(&part.parameters, "output_v")?;
            let tol = number(&part.limits, "output_tolerance")?;
            let high = v * (1. + tol);
            require(
                card.supply.source_v[0] * (1. - limit)
                    >= high + number(&part.limits, "dropout_max_v")?,
                "LDO headroom",
            )?;
            ([v * (1. - tol - limit), high], src.mpn.as_str())
        } else {
            let mpn = text(buck, "mpn")?;
            let reg = self
                .board
                .d
                .parts
                .iter()
                .find(|p| p.mpn == mpn)
                .ok_or("E_CABLE regulator unavailable")?;
            let switch = src.bind.get("1").ok_or("E_CABLE no inductor feed")?;
            require(
                src.mpn == text(buck, "inductor")?
                    && src.bind.get("2") == Some(rail)
                    && [
                        ("1", g),
                        ("2", feed),
                        ("3", feed),
                        ("4", g),
                        ("5", g),
                        ("6", rail),
                        ("7", switch),
                        ("9", g),
                    ]
                    .iter()
                    .all(|(k, v)| reg.bind.get(*k) == Some(v))
                    && spans(parse(&buck["input_v"])?, card.supply.source_v),
                "buck input, ground, switch or feedback",
            )?;
            let [lo, hi]: [f64; 2] = parse(&buck["psm_initial_pct"])?;
            let v = number(buck, "output_v")?;
            ([v * (1. + lo * 0.01 - limit), v * (1. + hi * 0.01)], mpn)
        };
        let [lo, hi] = card.logic.range_v;
        require(
            range[0] + 1e-12 >= lo && range[1] - 1e-12 <= hi,
            "declared logic omits regulator corners",
        )?;
        Ok(json!({"source":regulator,"conditional_v":range,"max_drop_fraction":limit}))
    }
    fn rail(&self, net: &str) -> bool {
        net == self.board.d.ground
            || self.board.nets.get(net).is_some_and(|ix| {
                ix.iter().any(|&i| {
                    matches!(
                        self.board.pins[i].role.as_str(),
                        "source" | "ground" | "power"
                    )
                })
            })
    }

    // Walk a direct connection or one known series resistor. Account for
    // bias resistors on either side. Unknown loads and branches are rejected.
    pub(super) fn endpoint(
        &self,
        inv: &Inventory,
        port: &Port,
        signal: &str,
        pin: &str,
    ) -> Res<Terminal> {
        let mut summary = self.jack(inv, pin)?;
        let pad = self.pin(pin)?;
        let jack = self.part(pin)?.id.clone();
        let net = pad.net.clone();
        summary["port"] = json!(port.id);
        let mut t = Terminal {
            jack,
            net: net.clone(),
            role: "ground".into(),
            group: String::new(),
            chip: String::new(),
            mpn: String::new(),
            series: 0.,
            bias_a: 0.,
            inputs: 0,
            summary,
        };
        if signal == "GND" {
            require(
                net == self.board.d.ground && pad.role == "passive",
                "return polarity or pin",
            )?;
            t.summary["role"] = json!("ground");
            return Ok(t);
        }
        require(
            !net.is_empty() && !self.rail(&net),
            "refuse power, NC or ground on a signal",
        )?;
        let sends = matches!(signal, "TX" | "DIR" | "CS_N" | "SCLK" | "MOSI")
            == (port.role == "controller");
        t.role = if sends { "output" } else { "input" }.into();
        require(
            pad.role == "passive" || pad.role == if sends { "input" } else { "output" },
            "jack direction",
        )?;
        let mut extras = vec![];
        let mut active = vec![];
        let mut walk = vec![net.clone()];
        let mut visited = Set::new();
        while let Some(k) = walk.pop() {
            require(!self.rail(&k), "signal bridges a power domain")?;
            for &i in self.board.nets.get(&k).ok_or("E_CABLE empty signal")? {
                let p = &self.board.pins[i];
                if p.id == pin {
                    continue;
                }
                let component = self.part(&p.id)?;
                require(
                    inv.record["headers"][&component.mpn].is_null(),
                    "multiple header taps",
                )?;
                if p.role == "passive" {
                    if !visited.insert(&component.id) {
                        continue;
                    }
                    let other = component
                        .bind
                        .values()
                        .find(|&n| n != &k)
                        .ok_or("E_CABLE shunted passive")?;
                    let rec = inv
                        .books
                        .values()
                        .find_map(|b| b.parts.get(&component.mpn))
                        .ok_or("E_CABLE uncharacterized load")?;
                    let ohm = number(&rec.parameters, "r_ohm")?;
                    let tol = number(&rec.parameters, "tolerance_pct")? * 0.01;
                    require(
                        component.bind.len() == 2 && ohm > 0. && (0.0..0.1).contains(&tol),
                        "passive limits",
                    )?;
                    let bias = other == &self.board.d.ground || other == &self.voltage_net;
                    if bias {
                        t.bias_a += self.card.logic.range_v[1] / (ohm * (1. - tol));
                    } else {
                        require(
                            t.series == 0. && k == net && other != &net && ohm <= 100.,
                            "unmodelled passive path",
                        )?;
                        t.series = ohm * (1. + tol);
                        walk.push(other.clone());
                    }
                    extras.push(
                        json!({"part":component.id,"mpn":component.mpn,"ohm":ohm,"bias":bias,
                        "pullup":other==&self.voltage_net}),
                    );
                    continue;
                }
                require(
                    inv.record["logic"][&component.mpn].is_object()
                        && (t.chip.is_empty() || t.chip == component.id),
                    "unsupported driver or multiple active devices",
                )?;
                let on_rail = |role: &str, target: &String| {
                    self.board.pins.iter().any(|g| {
                        g.role == role
                            && &g.net == target
                            && g.id.starts_with(&format!("{}.", component.id))
                    })
                };
                require(
                    on_rail("power", &self.voltage_net) && on_rail("ground", &self.board.d.ground),
                    "isolated logic domain",
                )?;
                t.chip = component.id.clone();
                t.mpn = component.mpn.clone();
                let group = self.function(inv, p, component, signal, &t.role)?;
                require(
                    t.group.is_empty() || t.group == group,
                    "mismatched active functions",
                )?;
                t.group = group;
                active.push(p.id.clone());
            }
        }
        require(
            !active.is_empty()
                && (active.len() == 1 || signal == "DIR" && !sends && active.len() == 2),
            "ambiguous direction",
        )?;
        if !sends {
            t.inputs = active.len();
        }
        t.summary["role"] = json!(t.role);
        t.summary["active"] = json!(active);
        t.summary["passives"] = json!(extras);
        t.summary["active_mpn"] = json!(t.mpn);
        Ok(t)
    }

    fn function(
        &self,
        inv: &Inventory,
        p: &Pin,
        part: &Part,
        sig: &str,
        role: &str,
    ) -> Res<String> {
        let mux = &self.card.design["mux"][&p.net];
        let label = p.id.split_once('.').ok_or("E_CABLE pin label")?.1;
        let m = &inv.books["bga"].interfaces["mcu"];
        if m["mpn"] == part.mpn {
            let ball = &m["balls"][label];
            require(
                mux["ball"] == label
                    && mux["pin"] == p.name
                    && mux["role"] == p.role
                    && ball["name"] == p.name
                    && ball["gpio"] == true
                    && !matches!(p.name.as_str(), "PC13" | "PC14" | "PC15"),
                "GPIO or AF evidence",
            )?;
            if p.role == "signal" {
                require(
                    mux["function"].is_null() && matches!(sig, "DRDY" | "DIR"),
                    "unbound control",
                )?;
                return Ok("gpio".into());
            }
            let af = text(mux, "function")?;
            let (bus, f) = af.rsplit_once('_').ok_or("E_CABLE function")?;
            let expected = match sig {
                "TX" | "RX" => {
                    if role == "output" {
                        "TX"
                    } else {
                        "RX"
                    }
                }
                "CS_N" => "NSS",
                "SCLK" => "SCK",
                "MISO" => "MISO",
                "MOSI" => "MOSI",
                _ => return Err("E_CABLE wrong pin class".into()),
            };
            require(
                p.role == role
                    && f == expected
                    && bus.starts_with(if matches!(sig, "TX" | "RX") {
                        "USART"
                    } else {
                        "SPI"
                    })
                    && !mux["af"].is_null()
                    && ball["af"][af] == mux["af"],
                "mux direction or AF mismatch",
            )?;
            return Ok(bus.to_owned());
        }
        let rec = inv
            .books
            .values()
            .find_map(|book| book.parts.get(&part.mpn))
            .ok_or("E_CABLE unsupported chip")?;
        let idx = label
            .parse::<usize>()
            .map_err(|_| "E_CABLE ordinal")?
            .wrapping_sub(1);
        let valid = matches!(
            (sig, p.name.as_str()),
            ("TX", "D")
                | ("RX", "R")
                | ("DIR", "DE" | "RE_N")
                | ("SCLK", "SCLK")
                | ("CS_N", "CS_N")
                | ("MOSI", "DIN")
                | ("MISO", "DOUT/DRDY_N")
                | ("DRDY", "DRDY_N")
        );
        require(
            valid && p.role == role && rec.functions.get(idx) == Some(&p.name),
            "peripheral function or direction",
        )?;
        Ok("device".into())
    }
    pub(super) fn choices(&self, inv: &Inventory, port: &Port) -> Res<Choices> {
        let (required, option): (&[&str], _) = match port.protocol.as_str() {
            "uart" => (&["TX", "RX", "GND"], "DIR"),
            "spi" => (&["CS_N", "SCLK", "MOSI", "MISO", "GND"], "DRDY"),
            _ => return Err("E_CABLE unsupported protocol, no open-drain proof".into()),
        };
        require(
            required.iter().all(|&s| port.signals.contains_key(s)),
            "required protocol signals",
        )?;
        let mut choices = Map::new();
        for (signal, names) in &port.signals {
            require(
                required.contains(&signal.as_str()) || signal == option,
                "unsupported signal",
            )?;
            let mut used = Set::new();
            let mut ts = vec![];
            for pin in names {
                require(used.insert(pin), "repeated pin choice")?;
                ts.push(
                    self.endpoint(inv, port, signal, pin)
                        .map_err(|e| format!("{signal} {pin}: {e}"))?,
                );
            }
            choices.insert(signal.clone(), ts);
        }
        require(choices.contains_key(option), "required control missing")?;
        Ok(choices)
    }
}
