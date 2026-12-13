//! Conservative, opt-in electrical rules. Source and ground roles describe
//! an external contract. They are never guessed from a net's name.
use crate::{catalog, model::*};
use serde_json::{Value, json};
use std::{
    cmp::Reverse,
    collections::{BTreeMap, BTreeSet, BinaryHeap},
};

const MAX_CENTER: i32 = 3000;
const MAX_TRACE: i32 = 4000;
#[derive(Debug, Copy, Clone, Eq, PartialEq)]
pub enum Role {
    Ground,
    Source(u32),
    PowerIn,
    GroundIn,
    Input,
    Output,
    OpenDrain,
    Io,
    Gpio,
    Passive,
}
impl Role {
    pub fn name(self) -> &'static str {
        use Role::*;
        match self {
            Ground => "ground",
            Source(_) => "source",
            PowerIn => "power_in",
            GroundIn => "ground_in",
            Input => "input",
            Output => "output",
            OpenDrain => "open_drain",
            Io => "io",
            Gpio => "gpio",
            Passive => "passive",
        }
    }
    pub fn parse(s: &str) -> Res<Self> {
        use Role::*;
        Ok(match s {
            "input" => Input,
            "output" => Output,
            "open_drain" => OpenDrain,
            "io" => Io,
            "passive" => Passive,
            "power_in" => PowerIn,
            "ground_in" => GroundIn,
            "ground" => Ground,
            _ => {
                let digits = s
                    .strip_prefix("source(")
                    .and_then(|s| s.strip_suffix("V)"))
                    .ok_or_else(|| format!("E_ROLE unknown role {s}"))?;
                let (whole, frac) = digits.split_once('.').unwrap_or((digits, ""));
                if whole.is_empty()
                    || frac.len() > 3
                    || !whole
                        .bytes()
                        .chain(frac.bytes())
                        .all(|b| b.is_ascii_digit())
                {
                    return Err("E_VOLTAGE expected source(3.3V)".into());
                }
                let mv = format!("{whole}{frac:0<3}")
                    .parse::<u32>()
                    .ok()
                    .filter(|v| (1..=60000).contains(v))
                    .ok_or("E_VOLTAGE expected 1..60000 mV")?;
                Source(mv)
            }
        })
    }
}
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Bypass {
    pub rail: String,
    pub supply: String,
    pub capacitor: String,
}
#[derive(Default, Clone, Debug, Eq, PartialEq)]
pub struct Electrical {
    pub devices: BTreeMap<String, String>,
    pub roles: BTreeMap<String, Role>,
    pub labels: BTreeMap<String, String>,
    pub links: Vec<Bypass>,
    issues: Vec<Value>,
    pulls: BTreeMap<String, Vec<String>>,
}
impl Electrical {
    pub fn active(&self) -> bool {
        !self.devices.is_empty() || !self.roles.is_empty()
    }
    pub fn register(&mut self, id: &str, d: &catalog::Device) {
        self.devices.insert(id.into(), d.mpn.into());
        for (idx, (label, role)) in d.pins.iter().enumerate() {
            let key = format!("{id}.{}", idx + 1);
            self.labels.insert(key.clone(), (*label).into());
            self.roles.insert(key, *role);
        }
    }
    pub fn resolve(&self, pin: &str) -> String {
        if let Some((id, label)) = pin.split_once('.')
            && let Some(name) = self.devices.get(id)
            && let Ok(d) = catalog::lookup(name)
            && let Some(i) = d.pins.iter().position(|p| p.0 == label)
        {
            return format!("{id}.{}", i + 1);
        }
        pin.into()
    }
    fn issue(&mut self, code: &str, net: &str, pins: &[&str], message: &str) {
        self.issues.push(
            json!({"code":code,"severity":if code.starts_with("W_") {"warning"}else{"error"},
            "net":net,"pins":pins,"detail":message}),
        )
    }
    pub fn status(&self) -> &'static str {
        if !self.active() {
            "unmodeled"
        } else if self.issues.iter().any(|i| i["severity"] == "error") {
            "fail"
        } else if !self.issues.is_empty() {
            "partial"
        } else {
            "pass"
        }
    }
    pub fn enforce(&self) -> Res<()> {
        if let Some(i) = self.issues.iter().find(|i| i["severity"] == "error") {
            return Err(format!(
                "{} net={} pins={} {}",
                i["code"].as_str().unwrap(),
                i["net"],
                i["pins"],
                i["detail"].as_str().unwrap()
            ));
        }
        Ok(())
    }
    pub fn report(&self, b: &Board, measured: Option<&[i32]>) -> Value {
        let links=self.links.iter().enumerate().map(|(i,link)| {
            let mut v=json!({"net":link.rail,"pins":[link.supply,link.capacitor],"max_center_um":MAX_CENTER,"max_trace_um":MAX_TRACE,"layer":1});
            if let Some(m)=measured {
                let a=b.pad(&link.supply).unwrap().at;
                let z=b.pad(&link.capacitor).unwrap().at;
                v["center_um"]=json!((a.d2(z) as f64).sqrt().round() as i32);
                v["trace_um"]=json!(m[i]);
            }
            v
        }).collect::<Vec<_>>();
        let pins=self.roles.iter().map(|(id,role)|{
            let mut v=json!({"pin":id,"role":role.name(),"net":b.pad(id).ok().filter(|p|!p.net.starts_with('~')).map(|p|&p.net)});
            if let Some(name)=self.labels.get(id){v["name"]=json!(name)}
            if let Role::Source(mv)=role {v["mv"]=json!(mv)}
            v
        }).collect::<Vec<_>>();
        json!({"status":self.status(),"board":b.name,"devices":self.devices,"pins":pins,
            "issues":self.issues,"pullups":self.pulls,"bypass":links,"physical_checked":measured.is_some(),
            "scope":"declared_roles_and_topology","release":false})
    }
}
fn positive_r(value: &str) -> bool {
    let n = value.strip_suffix(['k', 'K', 'R', 'M']).unwrap_or(value);
    n.bytes().all(|b| b.is_ascii_digit() || b == b'.')
        && n.parse::<f64>().is_ok_and(|v| v > 0.0 && v.is_finite())
}
fn bypass_value(value: &str) -> bool {
    [("nF", 100.), ("uF", 0.1), ("pF", 100000.)]
        .iter()
        .any(|(suffix, target)| {
            value
                .strip_suffix(suffix)
                .and_then(|n| n.parse::<f64>().ok())
                == Some(*target)
        })
}

pub fn analyze(b: &mut Board, explicit: Vec<(String, Role)>) -> Res<()> {
    use Role::*;
    let mut e = std::mem::take(&mut b.electrical);
    let mut declared = BTreeSet::new();
    for (pin, role) in explicit {
        let id = e.resolve(&pin);
        b.pad(&id)?;
        if !declared.insert(id.clone()) {
            return Err(format!("E_ROLE duplicate declaration {id}"));
        }
        match e.roles.get(&id) {
            Some(Gpio) if matches!(role, Input | Output | Io | OpenDrain) => (),
            Some(_) => return Err(format!("E_ROLE fixed device pin or invalid mode {id}")),
            None => {}
        }
        let owner = id.split_once('.').unwrap().0;
        if b.parts
            .iter()
            .any(|p| p.id == owner && matches!(p.kind.as_str(), "R0805" | "C0805"))
        {
            return Err(format!("E_ROLE passive component {id}"));
        }
        e.roles.insert(id, role);
    }
    if !e.active() {
        return Ok(());
    }
    for p in &b.pads {
        let r = e.roles.get(&p.id).copied().unwrap_or(Passive);
        if p.net.starts_with('~') {
            if matches!(
                r,
                Input | PowerIn | GroundIn | OpenDrain | Source(_) | Ground
            ) {
                e.issue("E_ERC_NC", "NC", &[&p.id], "required terminal marked NC")
            }
        } else if r == Gpio {
            e.issue(
                "W_GPIO_MODE",
                &p.net,
                &[&p.id],
                "declare the connected GPIO mode",
            );
        }
    }
    for part in &b.parts {
        if part.pattern.is_some()
            && !e.devices.contains_key(&part.id)
            && b.pads.iter().any(|p| {
                p.id.split_once('.').unwrap().0 == part.id
                    && !p.net.starts_with('~')
                    && !e.roles.contains_key(&p.id)
            })
        {
            e.issue(
                "W_UNTYPED_DEVICE",
                "",
                &[&part.id],
                "some IC pins have no role",
            )
        }
    }
    let mut supplies = BTreeMap::new();
    let mut returns = BTreeSet::new();
    for p in &b.pads {
        match e.roles.get(&p.id) {
            Some(Source(mv)) => {
                supplies.insert(p.net.clone(), *mv);
            }
            Some(Ground) => {
                returns.insert(p.net.clone());
            }
            _ => {}
        }
    }
    let mut bias = BTreeSet::new();
    let mut caps = vec![];
    for p in &b.parts {
        if !matches!(p.kind.as_str(), "R0805" | "C0805") {
            continue;
        }
        let a = b.pad(&format!("{}.1", p.id))?;
        let z = b.pad(&format!("{}.2", p.id))?;
        for (rail, other) in [(a, z), (z, a)] {
            if rail.net == other.net || other.net.starts_with('~') {
                continue;
            }
            if p.kind == "R0805" && positive_r(&p.value) {
                if supplies.contains_key(&rail.net) {
                    e.pulls
                        .entry(other.net.clone())
                        .or_default()
                        .push(p.id.clone());
                    bias.insert(other.net.clone());
                } else if returns.contains(&rail.net) {
                    bias.insert(other.net.clone());
                }
            } else if p.kind == "C0805"
                && bypass_value(&p.value)
                && supplies.contains_key(&rail.net)
                && returns.contains(&other.net)
            {
                caps.push((rail, other));
            }
        }
    }
    for (net, ids) in &b.nets {
        let pins: Vec<_> = ids.iter().map(|&i| b.pads[i].id.as_str()).collect();
        let role = |r: Role| pins.iter().any(|id| e.roles.get(*id) == Some(&r));
        let source = supplies.contains_key(net);
        let ground = returns.contains(net);
        let power_in = role(PowerIn);
        let gnd_in = role(GroundIn);
        let od = role(OpenDrain);
        let out = pins
            .iter()
            .filter(|id| e.roles.get(**id) == Some(&Output))
            .count();
        let sources = pins
            .iter()
            .filter(|id| matches!(e.roles.get(**id), Some(Source(_))))
            .count();
        let input = role(Input);
        if sources > 1 || (source || power_in) && (ground || gnd_in) {
            e.issue(
                "E_ERC_POWER",
                net,
                &pins,
                "conflicting supply sources or ground connection",
            )
        }
        if power_in && !source || gnd_in && !ground {
            e.issue(
                "E_ERC_UNPOWERED",
                net,
                &pins,
                "supply or return lacks a declared external source",
            )
        }
        if out > 1 || out > 0 && od || (out > 0 || od) && (source || ground || power_in || gnd_in) {
            e.issue(
                "E_ERC_DRIVER",
                net,
                &pins,
                "conflicting drivers or output tied directly to a rail",
            )
        }
        if od && !e.pulls.contains_key(net) {
            e.issue(
                "E_ERC_PULLUP",
                net,
                &pins,
                "open-drain net needs a positive resistor to a declared supply",
            )
        }
        if input && !od && out == 0 && !source && !ground && !bias.contains(net) {
            e.issue(
                "E_ERC_FLOAT",
                net,
                &pins,
                "no declared driver or DC bias for input",
            )
        }
    }
    let mut used = BTreeSet::new();
    // A module can repeat on a shared rail. Bind local capacitors first.
    let order = b
        .parts
        .iter()
        .filter_map(|p| {
            e.devices
                .get(&p.id)
                .map(|name| (p.id.clone(), name.clone()))
        })
        .collect::<Vec<_>>();
    for (id, mpn) in order {
        let d = catalog::lookup(&mpn)?;
        let vdd = b.pad(&e.resolve(&format!("{id}.VDD")))?;
        let gnd = b.pad(&e.resolve(&format!("{id}.GND")))?;
        if let Some(&mv) = supplies.get(&vdd.net) {
            let (lo, hi) = d.range_mv;
            if !(lo..=hi).contains(&mv) {
                e.issue(
                    "E_ERC_VOLTAGE",
                    &vdd.net,
                    &[&vdd.id],
                    &format!("{mv}mV outside {lo}..{hi}mV"),
                )
            }
            for pin in &b.pads {
                if pin.id.split_once('.').unwrap().0 != id
                    || e.roles.get(&pin.id) != Some(&OpenDrain)
                {
                    continue;
                }
                if let Some(pulls) = e.pulls.get(&pin.net) {
                    for pull in pulls.clone() {
                        for n in [1, 2] {
                            let p = b.pad(&format!("{pull}.{n}"))?;
                            if supplies.get(&p.net).is_some_and(|v| *v != mv) {
                                e.issue(
                                    "E_ERC_LEVEL",
                                    &pin.net,
                                    &[&pin.id, &p.id],
                                    "pull-up voltage differs from MCU supply",
                                )
                            }
                        }
                    }
                }
            }
            if returns.contains(&gnd.net) {
                let scope = id.rsplit_once('_').map(|p| p.0);
                let cap = caps
                    .iter()
                    .filter(|(p, q)| p.net == vdd.net && q.net == gnd.net && !used.contains(&p.id))
                    .min_by_key(|(p, _)| p.id.rsplit_once('_').map(|p| p.0) != scope);
                if let Some((p, _)) = cap {
                    used.insert(p.id.clone());
                    e.links.push(Bypass {
                        rail: vdd.net.clone(),
                        supply: vdd.id.clone(),
                        capacitor: p.id.clone(),
                    });
                } else {
                    e.issue(
                        "E_ERC_BYPASS",
                        &vdd.net,
                        &[&vdd.id, &gnd.id],
                        "need a dedicated 100nF C0805 across these supply rails",
                    )
                }
            }
        }
    }
    for link in &e.links {
        b.checks
            .push((link.supply.clone(), link.capacitor.clone(), MAX_CENTER))
    }
    b.electrical = e;
    Ok(())
}

// Reconstruct local top-side centerline paths from physical track endpoints.
// Only explicit endpoints form graph nodes. Never count a via, plane or
// accidental mid-segment contact as a short decoupling connection.
pub fn measure(b: &Board, lines: impl Iterator<Item = (Pt, Pt)>) -> Res<Vec<i32>> {
    if b.electrical.links.is_empty() {
        return Ok(vec![]);
    }
    let mut graph: BTreeMap<Pt, Vec<(Pt, i32)>> = BTreeMap::new();
    for (a, z) in lines {
        let length = (a.d2(z) as f64).sqrt().round() as i32;
        graph.entry(a).or_default().push((z, length));
        graph.entry(z).or_default().push((a, length));
    }
    let mut lengths = vec![];
    for link in &b.electrical.links {
        let start = b.pad(&link.supply)?.entry(b.rules.grid);
        let end = b.pad(&link.capacitor)?.entry(b.rules.grid);
        let mut queue = BinaryHeap::from([Reverse((0, start))]);
        let mut seen = BTreeSet::new();
        loop {
            let Some(Reverse((cost, p))) = queue.pop() else {
                return Err(format!(
                    "E_BYPASS_ROUTE {} {} need top-only path <= {MAX_TRACE}um",
                    link.supply, link.capacitor
                ));
            };
            if !seen.insert(p) {
                continue;
            }
            if p == end {
                lengths.push(cost);
                break;
            }
            if let Some(neighbors) = graph.get(&p) {
                for &(n, d) in neighbors {
                    if cost + d <= MAX_TRACE && !seen.contains(&n) {
                        queue.push(Reverse((cost + d, n)))
                    }
                }
            }
        }
    }
    Ok(lengths)
}
pub fn measure_design(d: &Design) -> Res<Vec<i32>> {
    measure(
        &d.board,
        d.routes
            .values()
            .flat_map(|r| r.lines.iter().filter(|p| p.2 == 1).map(|p| (p.0, p.1))),
    )
}
