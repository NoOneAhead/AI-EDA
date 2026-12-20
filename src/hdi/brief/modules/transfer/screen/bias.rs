//! Derive signal currents from one DC solution. The rail loads already
//! return every sourced ampere to the local ground pad. Move the output
//! current to its real pad, then stamp the resistors and external devices.
use super::*;
use std::collections::BTreeSet;

pub(super) struct Draw {
    pub pins: [String; 2],
    pub amps: f64,
    pub loss: f64,
}

#[derive(Default)]
pub(super) struct Injections {
    current: BTreeMap<String, f64>,
    balance: BTreeMap<String, f64>,
    feeds: BTreeSet<String>,
    mapped: BTreeSet<String>,
    pub channels: BTreeSet<String>,
}

impl Injections {
    pub(super) fn inject(&mut self, net: &str, pin: &str, amps: f64) {
        *self.current.entry(pin.into()).or_default() += amps;
        *self.balance.entry(net.into()).or_default() += amps;
    }

    pub(super) fn active(&mut self, ir: &Value, idle: &Value, dc: &Value) -> Res<Draw> {
        let label = text(idle, "id")?;
        let (id, _) = label
            .split_once('/')
            .ok_or("E_MODULE_MODEL expected device current branch")?;
        valid(
            self.feeds.insert(id.into()),
            "rail_screen needs one idle branch per active device",
        )?;
        let mpn = text(&ir["bom"][id], "mpn")?;
        let model = model(mpn)?.ok_or("E_MODULE_MODEL missing device")?;
        let branches = model["branches"]
            .as_array()
            .ok_or("E_MODULE_MODEL active branches")?;
        let rail = text(idle, "p")?;
        let supply = branches
            .iter()
            .find(|p| p["type"] == "load")
            .ok_or("E_MODULE_MODEL missing idle load")?;
        let feed = contact(ir, id, text(supply, "p")?, rail)?;
        let ret = contact(ir, id, text(supply, "n")?, "GND")?;
        let iq = number(idle, "value")?;
        valid(
            idle["n"] == "GND" && iq >= 0.,
            "rail_screen idle load orientation",
        )?;
        let mut draw = None;
        for channel in branches.iter().filter(|p| p["type"] == "amp") {
            let key = format!("{id}/{}", text(channel, "suffix")?);
            let nominal = number(channel, "max_v")?;
            let name = text(channel, "p")?;
            let net = text(&ir["bom"][id]["pins"][name], "net")?;
            let out = contact(ir, id, name, net)?;
            valid(
                self.mapped.insert(key.clone())
                    && contact(ir, id, text(channel, "n")?, "GND")? == ret,
                "rail_screen duplicate channel or inconsistent return",
            )?;
            let output = -number(&dc["metrics"], &format!("i:{key}"))?;
            let extra = output.max(0.);
            let heat = extra * nominal + number(&dc["metrics"], &format!("w:{key}"))?;
            valid(heat >= -1e-12, "negative amplifier dissipation")?;
            let d = draw.get_or_insert_with(|| Draw {
                pins: [feed.clone(), ret.clone()],
                amps: iq,
                loss: iq * nominal,
            });
            d.amps += extra;
            d.loss += heat.max(0.);
            self.inject(net, &out, output);
            self.inject("GND", &ret, -output);
        }
        draw.ok_or_else(|| format!("E_MODULE_MODEL terminal={id} unsupported idle load"))
    }

    pub(super) fn finish(
        mut self,
        t: &Transfer,
        dc: &Value,
        ports: &BTreeMap<String, [String; 2]>,
    ) -> V {
        valid(
            self.channels == self.mapped,
            "rail_screen amplifier needs its force and return pads",
        )?;
        let mut pair = |net: &str, amps: f64| {
            self.inject(net, &ports[net][0], amps);
            self.inject("GND", &ports[net][1], -amps);
        };
        for net in t.inputs() {
            pair(net, number(&dc["metrics"], &t.current(net))?);
        }
        for (net, target) in &t.outputs {
            let voltage = number(&dc["metrics"], &format!("v:{net}"))?;
            pair(net, -voltage / target.load_ohm);
        }
        for (net, balance) in self.balance {
            if !balance.is_finite() || balance.abs() > 1e-10 {
                return Err(format!(
                    "E_MODULE_MODEL net={net} rail_screen signal KCL residual={balance} A"
                ));
            }
        }
        self.current.retain(|_, amp| amp.abs() > 1e-14);
        for (pin, i) in &mut self.current {
            if !(0.0..=10.0).contains(&i.abs()) {
                return Err(format!(
                    "E_MODULE_MODEL terminal={pin} rail_screen signal current outside +/-10 A"
                ));
            }
            // Match the fixed-point JSON representation used for supply
            // amperes so reopening the delivered case is byte-stable.
            *i = display(*i)?;
        }
        Ok(json!(self.current))
    }
}
