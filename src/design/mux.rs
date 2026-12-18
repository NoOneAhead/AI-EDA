//! Allocate whole peripheral groups. A remap consumes the same unit as its default map.
use super::*;
use crate::erc::Role;

struct Slot {
    kind: String,
    id: String,
    options: Vec<Value>,
}
pub(crate) fn modes(k: &str) -> Vec<(&'static str, &'static str)> {
    match k {
        "uart" => vec![("TX", "output"), ("RX", "input")],
        "spi" => vec![
            ("SCK", "output"),
            ("MOSI", "output"),
            ("MISO", "input"),
            ("NSS", "output"),
        ],
        "i2c" => vec![("SCL", "open_drain"), ("SDA", "open_drain")],
        "debug" => vec![("SWDIO", "io"), ("SWCLK", "input")],
        "adc" | "irq" => vec![("IN", "input")],
        "pwm" => vec![("PWM", "output")],
        _ => vec![("IO", "io")],
    }
}
fn solve(
    slots: &[Slot],
    used: &mut BTreeSet<String>,
    selected: &mut Vec<Value>,
    result: &mut Vec<Vec<Value>>,
    b: &mut Budget,
) -> Res<()> {
    if result.len() >= b.beam * 4 {
        return Ok(());
    }
    if selected.len() == slots.len() {
        result.push(selected.clone());
        return Ok(());
    }
    let slot = &slots[selected.len()];
    for v in &slot.options {
        if b.tried >= b.params || b.expired() {
            b.truncated = true;
            break;
        }
        b.tried += 1;
        let mut resources = strings(&v["pins"])?;
        resources.push(format!("unit/{}", v["unit"]));
        if resources.iter().any(|p| used.contains(p)) {
            continue;
        }
        used.extend(resources.iter().cloned());
        selected.push(v.clone());
        solve(slots, used, selected, result, b)?;
        selected.pop();
        for key in resources {
            used.remove(&key);
        }
        if result.len() >= b.beam * 4 {
            break;
        }
    }
    Ok(())
}
fn bind(
    x: &Intent,
    s: &Stock,
    p: &Part,
    t: &Value,
    slots: &[Slot],
    choice: &[Value],
    pull_ohm: Option<f64>,
) -> Res<Proposal> {
    let a = &x.raw["interfaces"];
    let mut h = Hardware::base(x, s)?;
    let id = h.add(p, "U", "mcu")?;
    let mut rails = vec![];
    let mut grounds = vec![];
    for (label, r) in &p.dev.pins {
        match r {
            Role::PowerIn => {
                h.wire(&id, label, "VCC");
                rails.push(label)
            }
            Role::GroundIn => {
                h.wire(&id, label, "GND");
                grounds.push(label)
            }
            Role::CapOut => h.wire(&id, label, label),
            _ => (),
        }
    }
    if rails.is_empty() || grounds.is_empty() {
        return Err("E_MODEL missing supply pins".into());
    }
    let current = 0.01;
    for (i, pin) in rails.iter().enumerate() {
        h.loads.push(json!({"pin":format!("{id}.{pin}"),"return":format!("{id}.{}",grounds[i%grounds.len()]),"amps":current/rails.len()as f64}))
    }
    h.notes["load_assumption"] = json!(
        "10 mA engineering scenario evenly divided across power pins, not a device specification"
    );
    h.decouple(&id, p, s)?;
    for k in ["core", "debug"] {
        h.record(k, template(k)?)
    }
    let stm = t["debug"] == "SWD";
    if stm {
        h.record("reset", template("reset")?);
        h.record("boot", template("boot")?);
        let inputs = mcu_extensions::straps(p.id())?;
        for (index, pin) in inputs.iter().enumerate() {
            let n = if index == 0 { "BOOT0" } else { "BOOT1" };
            h.wire(&id, pin, n);
            if index > 0 {
                h.role(&id, pin, "input")
            }
            h.passive(s.exact("R", 10000., x.rail)?, n, "GND", "interfaces.boot")?;
        }
        h.wire(&id, "NRST", "NRST");
        h.passive(s.exact("R", 10000., x.rail)?, "VCC", "NRST", "reset")?;
        h.passive(s.exact("C", 1e-7, x.rail)?, "NRST", "GND", "reset")?;
        let sw = h.add(
            s.find("other", |p| {
                p.dev.raw["parameters"]["contact"] == "normally open"
            })?,
            "S",
            "reset",
        )?;
        h.wire(&sw, "A", "NRST");
        h.wire(&sw, "B", "GND");
    } else {
        h.notes["reset"] = json!("internal POR and UPDI, no dedicated external reset/boot strap")
    }
    if a["clock"] == "8MHz" {
        let pins = strings(&t["clock"])?;
        if pins.len() != 2 {
            return Err("E_MISSING external crystal support".into());
        }
        h.record("crystal", template("crystal")?);
        let y = s
            .all
            .iter()
            .filter(|p| {
                p.dev.raw["parameters"]["frequency_hz"] == 8000000
                    && p.dev.raw["parameters"]["load_pf"] == 18
            })
            .min_by_key(|p| (p.rank, p.dev.pattern.body_area()))
            .ok_or("E_MISSING crystal")?;
        let crystal = h.add(y, "Y", "interfaces.clock")?;
        for (i, n) in ["OSCIN", "OSCOUT"].iter().enumerate() {
            h.wire(&id, &pins[i], n);
            h.wire(&crystal, &(i + 1).to_string(), n);
            h.passive(s.exact("C", 27e-12, x.rail)?, n, "GND", "interfaces.clock")?;
        }
        h.notes["clock"] =
            json!("18 pF CL = 13.5 pF series + assumed 4.5 pF stray; verify startup and drive");
    }
    if count(&a["led"], 0, 1)? == 1 {
        h.record("indicator", template("indicator")?);
        h.passive(
            s.exact("R", 1800., x.rail)?,
            "VCC",
            "LIGHT",
            "interfaces.led",
        )?;
        let d = h.add(s.find("led", |_| true)?, "D", "interfaces.led")?;
        h.wire(&d, "A", "LIGHT");
        h.wire(&d, "K", "GND");
    }
    let mut estimate = 0.;
    let land = crate::footprint::preview(
        p.dev.raw["geometry"].as_str().ok_or("E_MODEL geometry")?,
        "0",
    )?;
    let mut assigned = vec![];
    for (slot, option) in slots.iter().zip(choice) {
        let mut signals = vec!["VCC".to_owned(), "GND".to_owned()];
        let mut host = vec![];
        let mut mapping = json!({});
        let modes = if slot.kind == "debug" && !stm {
            vec![("UPDI", "io")]
        } else {
            modes(&slot.kind)
        };
        let pins = strings(&option["pins"])?;
        if pins.len() != modes.len() {
            return Err("E_MODEL group arity".into());
        }
        for (pin, (suffix, role)) in pins.iter().zip(modes) {
            let pad = p
                .dev
                .pins
                .iter()
                .position(|(n, _)| n == pin)
                .ok_or("E_MODEL mux package")?;
            let net = format!("{}_{suffix}", slot.id.to_uppercase());
            h.wire(&id, pin, &net);
            if p.dev.pins[pad].1 == Role::Gpio {
                h.role(&id, pin, role)
            }
            if role == "input" {
                host.push(signals.len() + 1)
            }
            if role == "open_drain" {
                h.record("i2c", template("i2c")?);
                h.passive(
                    s.exact("R", pull_ohm.unwrap_or(4700.), x.rail)?,
                    "VCC",
                    &net,
                    &slot.id,
                )?;
            }
            mapping[suffix] =
                json!({"pin":pin,"pad":pad+1,"net":net,"role":role,"header_pin":signals.len()+1});
            signals.push(net);
            let loc = &x.raw["board"]["locations"][&slot.id];
            if loc.is_array() {
                for axis in 0..2 {
                    let offset = number(&land["pads"][pad]["copper"][0][axis])? / 1000.;
                    estimate += (x.size[axis] / 2. + offset
                        - intent::scalar(&loc[axis], "m")? * 1000.)
                        .abs();
                }
            }
        }
        if slot.kind == "debug" && stm {
            signals.push("NRST".into())
        }
        let header = h.header(
            s,
            &signals.iter().map(String::as_str).collect::<Vec<_>>(),
            &slot.id,
        )?;
        for pin in host {
            h.role(&header, &pin.to_string(), "output")
        }
        assigned.push(json!({"interface":slot.id,"unit":option["unit"],"firmware":option["config"],"assignments":mapping,"header":header,"alternatives":slot.options}))
    }
    h.notes["mux"] = json!({"mpn":p.id(),"controller":id,"selected":assigned,"revision":t["revision"],"sha256":t["sha256"],"source":t["source"],"estimate_mm":estimate,"method":"Manhattan from central unrotated package to requested header origins"});
    if stm && let Some(profile) = mcu_extensions::profile(p.id())? {
        h.notes["mux"]["controller_profile"] = profile;
    }
    if pull_ohm.is_some() {
        super::mcu_extensions::extend(&mut h, x, s, p, &id)?;
    }
    h.finish(x, p.id().into(), 0.)
}
fn alternatives(
    x: &Intent,
    s: &Stock,
    p: &Part,
    b: &mut Budget,
    pull_ohm: Option<f64>,
) -> Res<Vec<Proposal>> {
    let t = read("mux", p.id())?;
    let a = &x.raw["interfaces"];
    if t["source"].as_str().is_none()
        || p.role != "mcu"
        || !p
            .dev
            .range_mv
            .is_some_and(|(l, h)| x.rail * 1000. >= l as f64 && x.rail * 1000. <= h as f64)
    {
        return Err("E_MISSING MCU supply or mux".into());
    }
    if a["debug"] != t["debug"] {
        return Err("E_MISSING debug profile".into());
    }
    if !matches!(a["clock"].as_str(), Some("internal" | "8MHz")) {
        return Err("E_MISSING clock profile".into());
    }
    if let Some(v) = a.get("boot")
        && (t["debug"] != "SWD" || v != "flash")
    {
        return Err("E_UNSUPPORTED boot mode".into());
    }
    let mut used: BTreeSet<_> = strings(&a["reserved"])?.into_iter().collect();
    let straps = if t["debug"] == "SWD" {
        mcu_extensions::straps(p.id())?
    } else {
        Vec::new()
    };
    for pin in &used {
        if !p
            .dev
            .pins
            .iter()
            .any(|(n, r)| n == pin && matches!(r, Role::Gpio | Role::Io))
            || straps.contains(pin)
            || pin == "NRST"
            || a["clock"] == "8MHz" && strings(&t["clock"])?.contains(pin)
        {
            return Err(format!("E_PIN reservation {pin}"));
        }
    }
    let mut slots = vec![];
    for k in ["debug", "i2c", "spi", "uart", "adc", "pwm", "irq", "gpio"] {
        let n = if k == "debug" {
            1
        } else {
            count(&a[k], 0, 16)?
        };
        for i in 1..=n {
            let id = if k == "debug" {
                k.to_owned()
            } else {
                format!("{k}{i}")
            };
            let mut options = t["groups"][k]
                .as_array()
                .ok_or_else(|| format!("E_MISSING mux {k}"))?
                .clone();
            if let Some(want) = a["fixed"].get(&id) {
                let pins = strings(want)?;
                options.retain(|v| v["pins"] == json!(pins))
            }
            if options.is_empty() {
                return Err(format!("E_PIN unverified assignment {id}"));
            }
            slots.push(Slot {
                kind: k.into(),
                id,
                options,
            });
        }
    }
    if let Some(f) = a.get("fixed") {
        for k in f.as_object().ok_or("E_PIN fixed map")?.keys() {
            if !slots.iter().any(|s| s.id == *k) {
                return Err(format!("E_PIN fixed {k} not requested"));
            }
        }
    }
    let mut choices = vec![];
    solve(&slots, &mut used, &mut vec![], &mut choices, b)?;
    if choices.is_empty() {
        return Err(format!(
            "E_PIN no disjoint peripheral groups for {} with {a}",
            p.id()
        ));
    }
    let mut result = vec![];
    for combo in choices {
        result.push(bind(x, s, p, &t, &slots, &combo, pull_ohm)?)
    }
    result.sort_by(|a, c| {
        loss(&a.notes["mux"], "estimate_mm").total_cmp(&loss(&c.notes["mux"], "estimate_mm"))
    });
    Ok(result)
}
pub fn generate(x: &Intent, s: &Stock, b: &mut Budget, log: &mut Vec<Value>) -> Res<Vec<Proposal>> {
    generate_with_options(x, s, b, log, None)
}
pub(super) fn generate_with_options(
    x: &Intent,
    s: &Stock,
    b: &mut Budget,
    log: &mut Vec<Value>,
    pull_ohm: Option<f64>,
) -> Res<Vec<Proposal>> {
    let devices = if let Some(id) = x.raw["mcu"].as_str() {
        vec![id.into()]
    } else {
        strings(&x.raw["mcu"])?
    };
    if devices.len() > 16 || devices.is_empty() {
        return Err("E_RANGE mcu list 1..16".into());
    }
    let mut result = vec![];
    for name in devices {
        match s
            .get(&name)
            .and_then(|p| alternatives(x, s, p, b, pull_ohm))
        {
            Ok(mut v) => {
                log.push(json!({"device":name,"assignments":v.len(),"queued":v.len().min(b.beam),"heuristic_cap":b.beam*4}));
                v.truncate(b.beam);
                result.append(&mut v)
            }
            Err(e) => log.push(json!({"device":name,"skip":e})),
        }
    }
    b.unique = result.len();
    Ok(result)
}
