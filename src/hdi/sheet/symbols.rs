//! Optional passive identity is by hash-checked MPN and package evidence. Neither
//! reference designator prefixes nor a visual footprint imply a value.
use super::*;
use assembly::Book;
#[derive(Clone)]
pub(super) struct Glyph {
    pub text: String,
    pub kind: &'static str,
    pub value: f64,
    pub book: String,
}
pub(super) type Symbols = Map<String, Glyph>;

fn format_si(v: f64, unit: &str) -> String {
    for (k, p) in [
        (1e6, "M"),
        (1e3, "k"),
        (1., ""),
        (1e-3, "m"),
        (1e-6, "u"),
        (1e-9, "n"),
        (1e-12, "p"),
    ] {
        if v >= k * (1. - 1e-12) {
            let s = format!("{:.6}", v / k);
            return format!(
                "{} {p}{unit}",
                s.trim_end_matches('0').trim_end_matches('.')
            );
        }
    }
    format!("{v:.4e} {unit}")
}

pub(super) fn load(b: &Board, list: &[String]) -> Res<Symbols> {
    let mut seen = Set::new();
    let mut values = Symbols::new();
    let adjusted = assembly::fine::adjusted_passives(b)?;
    for name in list {
        let schema = match name.as_str() {
            "analog" => "AnalogParts/1",
            "buck" | "phase_control/buck" | "ether/buck" => "BuckParts/1",
            "precision" => "PrecisionParts/1",
            "bga" => "BgaParts/1",
            "can485" => "Can485Parts/1",
            "ether" | "ether/imports" => "EtherParts/1",
            "ether/isolated" => "EthernetFrontEnd/1",
            "usb_parts" => "UsbParts/1",
            "thermal_parts" => "ThermalParts/1",
            "ddr" => "DdrParts/1",
            "phase" => "PhaseParts/1",
            "phase_control" => "PhaseControl/1",
            "fpga" => "FpgaParts/1",
            _ => return Err("E_SHEET unknown component book".into()),
        };
        require(seen.insert(name), "repeated component book")?;
        let book = if schema == "BuckParts/1" {
            crate::hdi::buck::standard::symbols(b, name)?
        } else if name == "ether/isolated" {
            Book::section("ether", "isolated", schema)?.0
        } else if name == "ether/imports" {
            // Import only the declared MPNs. A whole donor book can contain
            // another land revision of an unrelated power component.
            crate::hdi::ether::load()?
        } else {
            Book::read(name, schema)?
        };
        for part in &b.d.parts {
            let Some(data) = book.parts.get(&part.mpn) else {
                continue;
            };
            if data.pads_um.len() != 2 || data.functions.len() != 2 {
                continue;
            }
            let Some(package) = &part.package else {
                continue;
            };
            let reduction: i32 = adjusted.get(&part.mpn).map(parse).transpose()?.unwrap_or(0);
            for (kind, unit) in [("r_ohm", "ohm"), ("c_f", "F"), ("l_h", "H")] {
                let Some(v) = data.parameters.get(kind).and_then(Value::as_f64) else {
                    continue;
                };
                require(
                    v > 0.
                        && v <= 1e12
                        && package.sites.len() == 2
                        && data.pads_um.iter().enumerate().all(|(idx, &[x, y, w, h])| {
                            let tag = (idx + 1).to_string();
                            package.sites.iter().any(|site| {
                                site.0 == tag
                                    && site.1 == data.functions[idx]
                                    && site.3 == Pt(x, y)
                                    && package.lands.get(&site.4).is_some_and(|a| {
                                        a.size.plus(Pt(reduction, reduction)) == Pt(w, h)
                                    })
                            })
                        }),
                    "passive evidence differs from package",
                )?;
                if let Some(g) = values.get(&part.id) {
                    require(g.kind == kind && g.value == v, "conflicting passive values")?;
                } else {
                    values.insert(
                        part.id.clone(),
                        Glyph {
                            text: format_si(v, unit),
                            kind,
                            value: v,
                            book: name.clone(),
                        },
                    );
                }
            }
        }
    }
    Ok(values)
}
pub(super) fn annotate(plan: &mut layout::Plan, symbols: &Symbols) {
    for block in plan.pages.iter_mut().flatten() {
        let Some(g) = symbols.get(&block.section) else {
            continue;
        };
        plan.parts.get_mut(&block.section).unwrap()["nominal"] =
            json!({"book":g.book,"field":g.kind,"value":g.value,"label":g.text});
        // Keep a clear middle area. Use the ordinary pin symbol if either
        // manufacturer label is too long or the view omits an endpoint.
        if block.rows.len() == 1
            && let Some(other) = &block.rows[0].right
            && [&block.rows[0].left, other].iter().all(|slot| {
                slot.function.len() == 1
                    && slot.function[0].chars().map(layout::units).sum::<usize>() <= 8
            })
            && g.text.len() <= 17
        {
            block.glyph = Some(g.clone());
        }
    }
}

#[cfg(test)]
#[test]
fn nominal_labels_do_not_drop_significant_digits() {
    assert_eq!(format_si(1e-8, "F"), "10 nF");
    assert_eq!(format_si(49900., "ohm"), "49.9 kohm");
    assert_eq!(format_si(1e-6, "H"), "1 uH");
}
