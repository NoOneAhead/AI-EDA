//! Power wiring choices share the UART, USB and orientation assignment.
use super::*;

#[derive(Deserialize)]
#[serde(untagged)]
pub(super) enum Feed {
    Bus {
        topology: String,
        analog_ground_pins: Vec<usize>,
        tie_ground_pins: Vec<usize>,
        reset_mode: String,
        internal_pullup_inputs: Vec<usize>,
        internal_clock_open: Vec<usize>,
        bias: Vec<Bias>,
        bypass: Vec<Local>,
    },
    Sense {
        sense_pin: usize,
        divider_upper_ohm: i32,
        divider_lower_ohm: i32,
        reset_pullup_ohm: i32,
        bypass_per_supply: Bypass,
    },
}

#[derive(Deserialize)]
pub(super) struct Bias {
    pin: usize,
    net: String,
    rail: String,
    r_ohm: i32,
}
#[derive(Deserialize)]
pub(super) struct Local {
    pin: usize,
    c_f: Vec<Value>,
}
type Pulls = Vec<(i32, String, String)>;
type Rails<'a> = Vec<(usize, &'a [Value])>;

impl Bridge {
    pub(super) fn independent_io(&self) -> bool {
        matches!(self.feed, Feed::Bus { .. })
    }
    pub(super) fn suitable(&self, q: &Request, p: &Record) -> Res<()> {
        let [lo, hi]: [f64; 2] = parse(&self.engineering["vbus_screen_v"])?;
        require(
            q.vbus_v[0] >= lo && q.vbus_v[1] <= hi && p.parameters["regulated_typ_v"] == q.logic_v,
            "rated range or missing operating point",
        )?;
        if let Feed::Bus {
            topology,
            reset_mode,
            ..
        } = &self.feed
        {
            let [vv, vm]: [f64; 2] = parse(&p.limits["vregin_v"])?;
            let [vmin, vmax]: [f64; 2] = parse(&p.limits["vdd_regulated_v"])?;
            let [vilo, vihi]: [f64; 2] = parse(&p.limits["vio_v"])?;
            let [min, max]: [u32; 2] = parse(&p.limits["baud"])?;
            require(
                topology == "bus_ldo_io"
                    && reset_mode == "open"
                    && self.vio_pin.is_some()
                    && self.active_low_inputs.is_empty()
                    && !p.has_exposed_pad()
                    && vv <= lo
                    && hi <= vm
                    && vilo <= vmin
                    && vmin <= q.logic_v
                    && q.logic_v <= vmax
                    && vmax <= vihi
                    && self.engineering["uart_power_export"] == false
                    && self.engineering["factory_eeprom"] == true
                    && self.engineering["clock"] == "internal"
                    && self.engineering["external_series_ohm"] == 0
                    && self.engineering["hardware_flow_control"] == false
                    && self.engineering["nominal_baud"] == q.baud
                    && (min..=max).contains(&q.baud)
                    && p.parameters["usb_full_speed_mbps"] == 12
                    && p.parameters["normal_typ_a"]
                        .as_f64()
                        .is_some_and(|x| x > 0.),
                "bus bridge supply, default mode or timing model",
            )?;
        } else {
            require(
                p.parameters["baud_typ_a"][q.baud.to_string()].is_number(),
                "rated range or missing operating point",
            )?;
        }
        Ok(())
    }
    pub(super) fn bind(&self, map: &mut Assignment, resistors: &mut Pulls) -> Res<Rails<'_>> {
        match &self.feed {
            Feed::Sense {
                sense_pin,
                divider_upper_ohm,
                divider_lower_ohm,
                reset_pullup_ohm,
                bypass_per_supply,
            } => {
                map.pin(*sense_pin, "SENSE")?;
                map.pin(self.reset_pin, "RESET")?;
                resistors.extend([
                    (*divider_upper_ohm, "VBUS".into(), "SENSE".into()),
                    (*divider_lower_ohm, "SENSE".into(), "GND".into()),
                    (*reset_pullup_ohm, "VDD".into(), "RESET".into()),
                ]);
                Ok(bypass_per_supply
                    .pins
                    .iter()
                    .map(|&i| (i, bypass_per_supply.c_f.as_slice()))
                    .collect())
            }
            Feed::Bus {
                analog_ground_pins,
                tie_ground_pins,
                internal_pullup_inputs,
                internal_clock_open,
                bias,
                bypass,
                ..
            } => {
                map.group(analog_ground_pins, "GND")?;
                map.group(tie_ground_pins, "GND")?;
                map.group(internal_pullup_inputs, "")?;
                map.group(internal_clock_open, "")?;
                map.pin(self.reset_pin, "")?;
                for x in bias {
                    require(
                        x.rail == "VDD"
                            && !x.net.is_empty()
                            && !["VDD", "VBUS", "GND", "DP", "DM", "RXD", "TXD"]
                                .contains(&x.net.as_str()),
                        "invalid auxiliary pull network",
                    )?;
                    map.pin(x.pin, &x.net)?;
                    resistors.push((x.r_ohm, x.rail.clone(), x.net.clone()));
                }
                let pins = Set::from([
                    self.vbus_pin,
                    self.vdd_pin,
                    self.vio_pin.ok_or("E_BOOK I/O rail")?,
                ]);
                require(
                    pins.len() == 3
                        && bypass.len() == pins.len()
                        && bypass.iter().map(|x| x.pin).collect::<Set<_>>() == pins
                        && bypass.iter().all(|x| !x.c_f.is_empty()),
                    "missing local bypass",
                )?;
                Ok(bypass.iter().map(|x| (x.pin, x.c_f.as_slice())).collect())
            }
        }
    }
}
