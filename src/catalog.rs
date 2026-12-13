//! Device data is part of the binary and is versioned with the solver.
//! Source references and limits of the model are recorded in docs/attiny412.md.
use crate::{erc::Role, model::Res};
use serde_json::{Value, json};

pub struct Device {
    pub mpn: &'static str,
    pub package: &'static str,
    pub geometry: &'static str,
    pub range_mv: (u32, u32),
    pub pins: &'static [(&'static str, Role)],
}
pub static TINY: Device = Device {
    mpn: "ATtiny412-SSN",
    package: "SOIC8_SN",
    geometry: "dual(8,1.27mm,5.40mm,1.55mm,0.60mm)",
    range_mv: (1800, 5500),
    pins: &[
        ("VDD", Role::PowerIn),
        ("PA6", Role::Gpio),
        ("PA7", Role::Gpio),
        ("PA1", Role::Gpio),
        ("PA2", Role::Gpio),
        ("PA0", Role::Io),
        ("PA3", Role::Gpio),
        ("GND", Role::GroundIn),
    ],
};
pub fn lookup(mpn: &str) -> Res<&'static Device> {
    if mpn == TINY.mpn {
        Ok(&TINY)
    } else {
        Err(format!("E_DEVICE unknown part {mpn}"))
    }
}
pub fn describe() -> Value {
    let d = &TINY;
    json!({"mpn":d.mpn,"manufacturer":"Microchip","package":d.package,"geometry":d.geometry,
        "supply_mv":[d.range_mv.0,d.range_mv.1],
        "pins":d.pins.iter().enumerate().map(|(i,(name,role))|json!({"number":i+1,"name":name,"role":role.name()})).collect::<Vec<_>>(),
        "functions":{"PA0":"UPDI","PA1":"SDA","PA2":"SCL","PA6":"TXD","PA7":"RXD"},
        "sources":["DS40002287A, section 5, SOIC 8-pin","C04-2057-SN Rev K","ATtiny412 ordering information"],
        "scope":"pinout, nominal supply window, land pattern. Firmware mux, timing, loads and silicon not verified."})
}
