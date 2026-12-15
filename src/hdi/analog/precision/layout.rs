//! Rank physical bank orientation, source and analog front-end proximity.
//! Keep the input filter capacitors at the converter, not the connector.
use super::*;

pub(super) fn plan(a: &Assembly, r: &Request, b: &Book, vertical: bool, reverse: bool) -> V {
    let Pt(w, h) = r.size_um;
    let (input, output, power) = sides(vertical);
    let opts = |s| edge_options(r.size_um, s);
    let mut area = json!({"U1":[[w/4,h/4],[w*3/4,h*3/4]]});
    let mut edge = json!({"JPWR":opts(power),"JSPI":opts(output)});
    let mut near = vec![];
    for (capacitor, lead, limit) in [
        ("CA.1", "U1.26", 5000),
        ("CD.1", "U1.16", 5000),
        ("CD.1", "U1.15", 5500),
        ("CRD.1", "U1.30", 4500),
        ("CRD.2", "U1.29", 5000),
        ("CBI.1", "UP.1", 5000),
        ("CBO.1", "UP.5", 5000),
        ("CRI.1", "UR.2", 6200),
        ("CRH.1", "UR.2", 4800),
        ("CRO.1", "UR.7", 5000),
    ] {
        near.push(json!([capacitor, lead, limit]));
    }
    let mut attract = vec![
        json!(["UR", "U1", 20]),
        json!(["UP", "JPWR", 15]),
        json!(["RP", "U1", 5]),
    ];
    for i in 2..=6 {
        let (source, weight) = if i <= 4 { ("JSPI", 18) } else { ("U1", 8) };
        attract.push(json!([format!("RD{i}"), source, weight]));
    }
    let pins: Vec<usize> = parse(&b.interfaces["adc"]["analog_pins"])?;
    for (i, pin) in pins.iter().take(r.channels).enumerate() {
        let n = i + 1;
        let order = if reverse { r.channels - n } else { i };
        let jack = format!("J{n}");
        let cap = format!("C{n}");
        let resistor = format!("R{n}");
        area[&jack] = strip(r.size_um, vertical, order as i32, r.channels as i32);
        edge[&jack] = opts(input);
        near.push(json!([format!("C{n}.1"), format!("U1.{pin}"), 8900]));
        attract.push(json!([resistor, cap, 22]));
        let shunt = format!("XS{n}");
        let divider = format!("XT{n}");
        if a.bom.contains_key(&shunt) {
            near.push(json!([format!("{shunt}.1"), format!("J{n}.1"), 6500]));
            attract.push(json!([shunt, jack, 20]));
        } else if a.bom.contains_key(&divider) {
            let bottom = format!("XB{n}");
            near.push(json!([format!("{divider}.2"), format!("{bottom}.1"), 4500]));
            attract.push(json!([divider, jack, 12]));
            attract.push(json!([bottom, resistor, 8]));
        }
    }
    let mut plan = json!({"op":"arrange","board":{"size":r.size_um,"grid":100,"line":150,"gap":150,"process":"ML23",
        "through_um":[340,300,600],"min_finished_um":250,"copper":[35,35,35,35],"dielectric":[180,1100,180],
        "planes":{"2":"GND"},"ground":"GND","parts":a.parts,"budget":32000,"strategy":"center",
        "rules":{"window":area,"attract":attract}},
        "placement":{"step":300,"beam":4,"budget":1200000,"edge":edge,"near":near}});
    if let Some(f) = &r.front_end {
        f.constrain(&mut plan)?;
    }
    Ok(plan)
}
