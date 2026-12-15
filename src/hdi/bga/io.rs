//! Joint mux assignment. Score each controller as a pin group before
//! allocating GPIO banks. An IO name cannot unlock an unavailable alternate.
use super::*;

pub(super) struct Port {
    pub id: String,
    pub side: &'static str,
    pub axis: i32,
    pub pins: Vec<String>,
}
fn side(pt: Pt) -> &'static str {
    if pt.0.abs() > pt.1.abs() {
        if pt.0 > 0 { "right" } else { "left" }
    } else if pt.1 > 0 {
        "bottom"
    } else {
        "top"
    }
}
fn projection(pt: Pt, s: &str) -> i32 {
    if matches!(s, "left" | "right") {
        pt.1
    } else {
        pt.0
    }
}
fn offset(p: Pt, s: &str) -> i32 {
    match s {
        "left" => -p.0,
        "right" => p.0,
        "top" => -p.1,
        _ => p.1,
    }
}
fn centroid(points: &[Pt]) -> Pt {
    let sum = points.iter().copied().fold(Pt(0, 0), Pt::plus);
    Pt(sum.0 / points.len() as i32, sum.1 / points.len() as i32)
}

struct Mux<'a> {
    m: &'a Value,
    at: Map<String, Pt>,
    used: Map<String, String>,
    selected: Map<String, Value>,
    ports: Vec<Port>,
}
impl Mux<'_> {
    fn bind(&mut self, id: &str, k: &str, role: &str, af: Option<&str>) -> Res<()> {
        let p = &self.m["balls"][id];
        require(
            self.at.contains_key(id)
                && p["gpio"] == true
                && self.used.insert(id.into(), k.into()).is_none()
                && !self.selected.contains_key(k),
            "pin conflict",
        )?;
        let value = if let Some(s) = af {
            json!(parse::<u8>(&p["af"][s])?)
        } else {
            Value::Null
        };
        self.selected.insert(
            k.into(),
            json!({"ball":id,"pin":p["name"],"role":role,"function":af,"af":value}),
        );
        Ok(())
    }
    fn port(&mut self, id: &str, pins: Vec<String>, points: &[Pt]) {
        let c = centroid(points);
        let s = side(c);
        self.ports.push(Port {
            id: id.into(),
            side: s,
            axis: projection(c, s),
            pins,
        });
    }

    fn group(&mut self, id: &str, request: &[(String, &str, &str)]) -> Res<()> {
        let mut paths = vec![vec![]];
        for (name, _, _) in request {
            let mut next = vec![];
            for pin in self.at.keys() {
                let desc = &self.m["balls"][pin];
                if matches!(desc["name"].as_str(), Some("PB3" | "PB4" | "PA15"))
                    || self.used.contains_key(pin)
                    || desc["gpio"] != true
                    || !desc["af"][name].is_u64()
                {
                    continue;
                }
                for path in &paths {
                    if !path.contains(pin) {
                        let mut selected = path.clone();
                        selected.push(pin.clone());
                        next.push(selected);
                        require(next.len() <= 16384, "AF combination budget")?;
                    }
                }
            }
            require(!next.is_empty(), &format!("pin mux {name}"))?;
            paths = next;
        }
        let mut best = None;
        for path in paths {
            let points: Vec<_> = path.iter().map(|p| self.at[p]).collect();
            let c = centroid(&points);
            let span: i32 = points.iter().map(|p| p.taxicab(c)).sum();
            let depth = offset(c, side(c));
            // Prefer compact same-edge escapes over unrelated individual pads.
            let score = span - 2 * depth;
            if best.as_ref().is_none_or(|(old, _, _)| score < *old) {
                best = Some((score, path, points));
            }
        }
        let (_, path, points) = best.ok_or("E_MUX absent AF group")?;
        let mut pins = vec![];
        for (ball, (name, k, role)) in path.iter().zip(request) {
            self.bind(ball, k, role, Some(name))?;
            pins.push(k.to_string());
        }
        if id == "JSWD" {
            pins = vec![
                "V33".into(),
                "SWDIO".into(),
                "GND".into(),
                "SWCLK".into(),
                "NRST".into(),
            ];
        } else {
            pins.push("GND".into());
        }
        self.port(id, pins, &points);
        Ok(())
    }

    fn gpio(&mut self, n: usize) -> Res<()> {
        // Assign to the least congested board edge. Exclude oscillator,
        // default debug and low-drive backup-domain pins.
        let mut choices = vec![];
        for s in ["bottom", "left", "right", "top"] {
            let mut pins: Vec<_> = self
                .at
                .iter()
                .filter(|(id, _)| {
                    let p = &self.m["balls"][id.as_str()];
                    p["gpio"] == true
                        && !self.used.contains_key(*id)
                        && p["name"].as_str().is_some_and(|v| {
                            !v.contains("OSC") && !matches!(v, "PC13" | "PB3" | "PB4" | "PA15")
                        })
                })
                .map(|(id, &pt)| (id.clone(), pt))
                .collect();
            pins.sort_by_key(|(_, p)| (-offset(*p, s), projection(*p, s).abs()));
            require(pins.len() >= 8, "GPIO availability")?;
            pins.truncate(8);
            let depth: i32 = pins.iter().map(|(_, p)| offset(*p, s)).sum();
            let demand: i32 = self
                .ports
                .iter()
                .filter(|p| p.side == s)
                .map(|p| p.pins.len() as i32)
                .sum();
            choices.push((5000 * demand - depth, s, pins));
        }
        let (_, s, mut pins) = choices.into_iter().min().ok_or("E_MUX no GPIO banks")?;
        pins.sort_by_key(|(_, p)| projection(*p, s));
        let mut signals = vec![];
        let mut points = vec![];
        for (i, (id, p)) in pins.into_iter().enumerate() {
            let name = format!("GPIO{}", 8 * n + i + 1);
            self.bind(&id, &name, "signal", None)?;
            signals.push(name);
            points.push(p);
        }
        signals.push("GND".into());
        self.port(&format!("JG{}", n + 1), signals, &points);
        Ok(())
    }
}

pub(super) struct Wiring {
    pub pkg: Package,
    pub assignment: Map<String, String>,
    pub evidence: Map<String, Value>,
    pub ports: Vec<Port>,
}
pub(super) fn compile(book: &Book) -> Res<Wiring> {
    let m = &book.interfaces["mcu"];
    let mut pkg: Package = parse(&m["package"])?;
    let mut mux = Mux {
        m,
        at: pkg
            .sites
            .iter()
            .map(|(id, _, _, p, _)| (id.clone(), *p))
            .collect(),
        used: parse(&m["required"])?,
        selected: Map::new(),
        ports: vec![],
    };
    require(
        mux.at.len() == pkg.sites.len()
            && m["ball_count"] == mux.at.len()
            && mux.used.keys().all(|k| mux.at.contains_key(k)),
        "BGA terminals",
    )?;
    mux.bind(
        text(&book.interfaces["boot"], "boot1_ball")?,
        "BOOT1",
        "input",
        None,
    )?;
    mux.group(
        "JSWD",
        &[
            ("SYS_JTMS-SWDIO".into(), "SWDIO", "signal"),
            ("SYS_JTCK-SWCLK".into(), "SWCLK", "input"),
        ],
    )?;
    // Bind scarce UART choices before the more flexible SPI groups.
    for n in 1..=2 {
        let af = |key: &str| format!("USART{n}_{key}");
        mux.group(
            &format!("JU{n}"),
            &[
                (af("TX"), &af("TX"), "output"),
                (af("RX"), &af("RX"), "input"),
            ],
        )?;
    }
    for n in 1..=2 {
        let af = |key: &str| format!("SPI{n}_{key}");
        mux.group(
            &format!("JS{n}"),
            &[
                (af("NSS"), &af("NSS"), "output"),
                (af("SCK"), &af("SCK"), "output"),
                (af("MISO"), &af("MISO"), "input"),
                (af("MOSI"), &af("MOSI"), "output"),
            ],
        )?;
    }
    mux.gpio(0)?;
    mux.gpio(1)?;
    for (id, name, role, _, _) in &mut pkg.sites {
        let pin = &m["balls"][id.as_str()];
        require(
            pin["name"] == *name && pin["role"] == *role,
            "pin evidence mismatch",
        )?;
        if let Some(k) = mux.used.get(id) {
            // Mandatory supply straps are electrical functions. The domain
            // declarations and passive selectors assume these exact net roles.
            if pin["gpio"] != true {
                let expected = match (name.as_str(), role.as_str()) {
                    ("BOOT0", "input") | ("NRST", "signal") => name.as_str(),
                    ("BYPASS_REG", "input") | (_, "ground") => "GND",
                    ("PDR_ON", "input") | (_, "power") => "V33",
                    ("VCAP_1", "source") => "VCAP1",
                    ("VCAP_2", "source") => "VCAP2",
                    _ => return Err("E_MUX unsupported dedicated function".into()),
                };
                require(k == expected, "power or strap mapping")?;
            }
            if let Some(desc) = mux.selected.get(k) {
                *role = text(desc, "role")?.to_owned();
            }
        } else {
            require(pin["gpio"] == true, "unbound mandatory ball")?;
            *role = "unused".into();
        }
    }
    Ok(Wiring {
        pkg,
        assignment: mux.used,
        evidence: mux.selected,
        ports: mux.ports,
    })
}
