//! Coordinates in either assembly view are derived from compiled lands, including
//! pin permutation, rotation and any body offset. No separate layout input.
use super::*;
use std::fmt::Write as _;

fn esc(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&apos;")
}

// Preserve the ordinal and net on every terminal. Name aliases affect
// only the two-contact polarity legend, never electrical connectivity.
fn polarity(name: &str) -> Option<&'static str> {
    match name {
        "A" | "ANODE" => Some("A"),
        "K" | "CATHODE" => Some("K"),
        _ => None,
    }
}

fn polar_pair(a: &str, b: &str) -> bool {
    matches!(
        (polarity(a), polarity(b)),
        (Some("A"), Some("K")) | (Some("K"), Some("A"))
    )
}

// The package is reflected in its local frame before rotation onto the
// underside. Viewing the board from below reflects the assembled geometry
// about the board's vertical centreline. Keep labels upright.
fn reflect(Pt(x, y): Pt, axis_sum: i32, bottom: bool) -> Pt {
    Pt(if bottom { axis_sum - x } else { x }, y)
}

// A compiled part may refer to the signed HDI library without an inline
// copy. Resolve the same package as Part::map without rewriting the deck.
fn drawing(p: &board::Part) -> Res<std::borrow::Cow<'_, board::Package>> {
    if let Some(pkg) = &p.package {
        return Ok(std::borrow::Cow::Borrowed(pkg));
    }
    let pkg = parse(&library()?["entries"][&p.mpn])?;
    Ok(std::borrow::Cow::Owned(pkg))
}

/// TSM single-row vertical headers have alternating SMT feet.
/// The mating centerline follows the post row, not the solder toe.
pub(super) fn posts(b: &Board) -> V {
    let mut out = json!({});
    for p in &b.d.parts {
        let pkg = drawing(p)?;
        if pkg.kind != "TSM-SV" {
            continue;
        }
        let mut xs = Vec::new();
        let mut rows = Vec::new();
        for (key, name, _, offset, _) in &pkg.sites {
            xs.push(offset.0);
            let post =
                p.at.plus(reflect(Pt(offset.0, 0), 0, p.bottom).rotate(p.rot));
            rows.push(json!({"pin":key,"name":name,"net":p.bind.get(key),
                "pad_um":p.at.plus(reflect(*offset,0,p.bottom).rotate(p.rot)),"post_um":post}));
        }
        xs.sort_unstable();
        require(
            xs.len() >= 2 && xs.windows(2).all(|v| v[1] - v[0] == 2540),
            "invalid TSM pitch",
        )?;
        out[&p.id] = json!(rows);
    }
    Ok(out)
}

// Mates and crimp contacts are not PCB population. A physical cavity
// whose logical pin is NC remains in the order, with no loose contact.
pub(super) fn harness(b: &Board, files: &mut Files) -> Res<()> {
    let mut csv = String::from(
        "port,board_mpn,mate_mpn,mate_qty,crimp_mpn,crimp_qty,mated_height_um,pin_order\r\n",
    );
    let mut present = false;
    for part in &b.d.parts {
        let Some(package) = &part.package else {
            continue;
        };
        let Some(mate) = package
            .source
            .get("mating")
            .filter(|_| package.source.get("termination_sha256").is_some())
        else {
            continue;
        };
        let loose_header = mate["entry"] == "vertical"
            && mate["unshrouded"] == true
            && mate["mate"].is_null()
            && mate["contact"].is_null()
            && mate["mated_height_um"].is_null();
        let plug = if loose_header || (mate["entry"] == "edge" && mate["mate"].is_null()) {
            ""
        } else {
            assembly::text(mate, "mate")?
        };
        let plugs = usize::from(!plug.is_empty());
        let contact = mate["contact"].as_str().unwrap_or("");
        let height = if loose_header {
            String::new()
        } else {
            parse::<u32>(&mate["mated_height_um"])?.to_string()
        };
        let qty = if contact.is_empty() {
            0
        } else {
            part.bind.len()
        };
        let mut wires = vec![];
        for (n, site) in package.sites.iter().enumerate() {
            require(site.0 == (n + 1).to_string(), "E_LAYOUT cavity order")?;
            let net = part.bind.get(&site.0).map_or("<NC>", String::as_str);
            wires.push(format!("{}={net}", site.0));
        }
        let refdes = &part.id;
        let code = &part.mpn;
        require(
            [refdes.as_str(), code, plug, contact].into_iter().all(|s| {
                s.is_empty()
                    || s.as_bytes()[0].is_ascii_alphanumeric()
                        && !s.contains([',', '"', '\r', '\n'])
            }),
            "E_LAYOUT invalid harness text",
        )?;
        writeln!(
            csv,
            "{refdes},{code},{plug},{plugs},{contact},{qty},{height},{}\r",
            wires.join(" ")
        )
        .unwrap();
        present = true;
    }
    if present {
        files.insert("BOM-harness.csv".into(), csv);
    }
    Ok(())
}

pub(super) fn legend(b: &Board, files: &mut Files, mating: &Value) -> Res<()> {
    draw(b, files, mating, false)?;
    if b.d.parts.iter().any(|p| p.bottom) {
        draw(b, files, mating, true)?;
    }
    Ok(())
}

fn draw(b: &Board, files: &mut Files, mating: &Value, bottom: bool) -> Res<()> {
    let Pt(width, height) = b.d.size;
    let labels = b.d.parts.iter().filter(|p| p.bind.len() > 2).count();
    let rows = b.pins.len() + labels;
    require(rows <= 4000, "assembly drawing limit")?;
    let mut parts = vec![];
    let mut body = String::new();
    let mut keys = vec![];
    let mut names = String::new();
    for p in b.d.parts.iter().filter(|part| part.bottom == bottom) {
        let pkg = drawing(p)?;
        let angle = if bottom { (360 - p.rot) % 360 } else { p.rot };
        let key = format!("{}.", p.id);
        let mut pins = b
            .pins
            .iter()
            .filter(|pin| pin.id.starts_with(&key))
            .collect::<Vec<_>>();
        require(!pins.is_empty(), "assembly without pins")?;
        pins.sort_by_key(|pin| pin.id[key.len()..].parse::<u32>().unwrap_or(u32::MAX));
        let ka = pins.len() == 2 && polar_pair(&pins[0].name, &pins[1].name);
        require(
            ka || !pins
                .iter()
                .any(|p| matches!(p.name.as_str(), "ANODE" | "CATHODE")),
            "ambiguous polar assembly pins",
        )?;
        let posts = mating.get(&p.id).and_then(Value::as_array);
        let header = pkg.source.get("accessory_catalog").is_some()
            || posts.is_some()
            || pins
                .iter()
                .all(|v| v.land.as_ref().is_some_and(|land| land.pth_um.is_some()));
        let offset = reflect(pkg.body_offset.unwrap_or(Pt(0, 0)), 0, bottom);
        let Pt(x, y) = reflect(p.at.plus(offset.rotate(p.rot)), width, bottom);
        let Pt(mut w, mut h) = pkg.body;
        if p.rot % 180 == 90 {
            std::mem::swap(&mut w, &mut h);
        }
        write!(body,r##"<rect x="{}" y="{}" width="{w}" height="{h}" rx="90" fill="#dcece9" stroke="#277065" stroke-width="42"/>"##,x-w/2,y-h/2).unwrap();
        let size = (w * 5 / (4 * (p.id.len() as i32 + 1))).min(h / 2).min(700);
        write!(names,r##"<text x="{x}" y="{}" text-anchor="middle" font-weight="bold" font-size="{size}" fill="#143340" stroke="#fff" paint-order="stroke" stroke-width="56">{}</text>"##,height-y+size/3,esc(&p.id)).unwrap();
        let mut mapped = vec![];
        if header || ka {
            keys.push((true, format!("{}   {}    {} deg CCW", p.id, p.mpn, angle)));
        }
        for pin in pins {
            let Pt(px, py) = reflect(pin.at, width, bottom);
            let idx = &pin.id[key.len()..];
            let mark = if ka {
                polarity(&pin.name).ok_or("invalid assembly polarity")?
            } else if idx == "1" || (pkg.kind == "BGA" && idx == "A1") {
                "1"
            } else {
                ""
            };
            let color = match mark {
                "K" => "#80398a",
                "A" => "#bd2932",
                "1" => "#ad4600",
                _ => "#507582",
            };
            let radius = if header {
                760
            } else if ka {
                410
            } else if mark == "1" {
                190
            } else {
                115
            };
            write!(
                body,
                r##"<circle data-pin="{}" cx="{px}" cy="{py}" r="{radius}" fill="{color}"/>"##,
                esc(&pin.id)
            )
            .unwrap();
            if header || ka || !mark.is_empty() {
                let caption = if header { idx } else { mark };
                let fs = radius * 6 / 5;
                write!(names,r##"<text x="{px}" y="{}" fill="#fff" text-anchor="middle" font-size="{fs}">{}</text>"##,height-py+fs/3,esc(caption)).unwrap();
            }
            if header || ka {
                let label = if pin.net.is_empty() { "NC" } else { &pin.net };
                keys.push((
                    false,
                    format!("{}   {}   {}", pin.id, if ka { mark } else { "" }, label),
                ));
            }
            let mut row = json!({"id":pin.id,"at":pin.at,"net":pin.net,"mark":mark});
            if let Some(entries) = posts {
                require(entries.len() == pkg.sites.len(), "mating population")?;
                let m = entries
                    .iter()
                    .find(|v| v["pin"] == idx)
                    .ok_or("E_PACKAGE missing post")?;
                let post: Pt = parse(&m["post_um"])?;
                require(
                    m["pad_um"] == json!(pin.at)
                        && m["net"] == json!(p.bind.get(idx))
                        && m["name"] == pin.name,
                    "stale mating post map",
                )?;
                row["post_um"] = json!(post);
            }
            mapped.push(row);
        }
        parts.push(json!({"id":p.id,"mpn":p.mpn,"at":p.at,"rotation":p.rot,
            "pins":mapped,"header":header,"polar":ka}));
    }
    let h = height.max((keys.len() as i32) * 1330 + 2700) + 5800;
    let title = if bottom { "BOTTOM" } else { "TOP" };
    let board_shape = if b.d.outline.is_empty() {
        format!(r##"<rect width="{width}" height="{height}" fill="#f2f8f7" stroke="#143340" stroke-width="78"/>"##)
    } else {
        let pts: String = b
            .d
            .outline
            .iter()
            .map(|p| {
                let px = if bottom { width - p.0 } else { p.0 };
                let py = height - p.1;
                format!("{px},{py}")
            })
            .collect::<Vec<_>>()
            .join(" ");
        format!(r##"<polygon points="{pts}" fill="#f2f8f7" stroke="#143340" stroke-width="78"/>"##)
    };
    let mut svg = format!(
        r##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="-1600 -4300 {} {h}" font-family="Consolas,monospace">
<rect x="-1600" y="-4300" width="{}" height="{h}" fill="#ffffff"/>
<text y="-2450" font-size="1110" fill="#153443">{title} ASSEMBLY / PIN MAP</text>
<text y="-920" font-size="650" fill="#3d5962">{title} VIEW   +Y UP   CCW     1 PIN ONE     A ANODE     K CATHODE     GND RETURN</text>
{board_shape}
<g transform="translate(0 {height}) scale(1 -1)">{body}</g>{names}"##,
        width + 32100,
        width + 32100
    );
    for (idx, (heading, line)) in keys.iter().enumerate() {
        let y = 900 + idx * 1330;
        let ink = if *heading { "#16574e" } else { "#213e50" };
        let weight = if *heading { 700 } else { 400 };
        write!(svg,r##"<text x="{}" y="{y}" font-size="765" fill="{ink}" font-weight="{weight}">{}</text>"##,width+1700,esc(line)).unwrap();
    }
    svg.push_str("</svg>");
    let mut record = json!({"schema":"AssemblyMap/1","view":"top","units":"um","board":b.key,"parts":parts,
      "axes":"x right, y up, angles CCW; coordinates on design copper","scope":"Assembly drawing, not silkscreen, stencil release or production evidence."});
    let stem = if bottom {
        record["view"] = json!("bottom");
        record["axes"] = json!(
            "Design copper coordinates and rotations. Drawing mirrors x = width - x, y unchanged, displayed rotation = -rotation mod 360."
        );
        "assembly-bottom"
    } else {
        "assembly"
    };
    files.insert(format!("{stem}.json"), record.to_string());
    files.insert(format!("{stem}.svg"), svg);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::{Pt, polar_pair, polarity, reflect};

    #[test]
    fn back_view_mirrors_offsets_before_rotation_and_reads_from_below() {
        let local = Pt(-430, 670);
        let body = Pt(12000, 3100);
        for a in [0, 90, 180, 270] {
            let pad = body.plus(reflect(local, 0, true).rotate(a));
            assert_eq!(
                reflect(pad, 34000, true),
                Pt(22000, 3100).plus(local.rotate((360 - a) % 360))
            );
            assert_eq!(reflect(pad, 34000, false), pad);
            assert_eq!(reflect(reflect(pad, 34000, true), 34000, true), pad);
        }
    }

    #[test]
    fn cathode_order_and_passive_pair() {
        assert_eq!(polarity("ANODE"), Some("A"));
        assert_eq!(polarity("CATHODE"), Some("K"));
        assert!(polar_pair("ANODE", "CATHODE"));
        assert!(polar_pair("K", "A"));
        assert!(!polar_pair("A", "B"));
        assert!(!polar_pair("CATHODE", "K"));
    }
}
