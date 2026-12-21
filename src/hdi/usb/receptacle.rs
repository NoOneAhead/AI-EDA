//! Optional, book-declared SMT receptacle review. This only screens a part,
//! never a board buildup or a mating tolerance stack.
use super::*;

pub(super) fn enabled(book: &Book, project: bool) -> Res<bool> {
    match book.interfaces["usbc_sink"].get("project_window") {
        None if project
            && book.parts.values().any(|p| {
                p.origin == "pcb_edge_center" && p.parameters.get("locating_posts").is_some()
            }) =>
        {
            Err("E_BOOK missing USB receptacle window".into())
        }
        None => Ok(false),
        Some(v) if v == "top-smt/1" => Ok(project),
        _ => Err("E_BOOK unknown USB receptacle window".into()),
    }
}

pub(super) fn eligible(p: &Record, q: &Request) -> Res<()> {
    require(
        p.origin == "pcb_edge_center"
            && p.pth_um.is_empty()
            && p.source.starts_with("https://")
            && p.parameters["pcb_thickness_um"].is_null()
            && p.npth_um.iter().all(|&[x, y, d]| {
                x.abs() * 2 + d <= p.body_um[0] && y * 2 >= 800 + d && y * 2 + d <= 2 * p.body_um[1]
            })
            && number(&p.limits, "connector_voltage_v")? >= q.vbus_v[1]
            && number(&p.limits, "vbus_collective_a")? * 1000. >= q.max_ma,
        "USB SMT footprint, nominal thickness restriction or port rating",
    )
}

fn fingerprint(p: &Value, mounts: &Value) -> Res<String> {
    let package: Package = parse(&p["package"])?;
    // Normalize defaults added by serialization of the placed Deck. The pose
    // is free, but local features and electrical roles must survive placement.
    Ok(hash(
        &json!([p["id"], p["mpn"], p["bind"], package, mounts]).to_string(),
    ))
}

fn port<'a>(board: &'a Value, e: &Value) -> Res<&'a Value> {
    let mut iter = board["parts"]
        .as_array()
        .ok_or("E_BOOK missing USB parts")?
        .iter()
        .filter(|p| p["mpn"] == e["connector"]);
    let part = iter.next().ok_or("E_BOOK missing receptacle")?;
    require(iter.next().is_none(), "duplicate USB receptacle")?;
    Ok(part)
}

pub(super) fn record(job: &Value, e: &mut Value, raw: &str) -> Res<()> {
    let p = port(&job["board"], e)?;
    let mounts = &job["placement"]["npth"];
    if e.get("attachment").is_some() {
        let port = panel::confirmed(e)?;
        let (cards, _) = Book::section("usb_parts", "cabled", "UsbCabledPorts/1")?;
        let card = cards.get(text(&port, "mpn")?)?;
        let package: Package = parse(&p["package"])?;
        require(
            mounts.as_array().is_some_and(Vec::is_empty)
                && package.sites.len() == card.pads_um.len()
                && package.lands.len() == card.pads_um.len()
                && card.pads_um.iter().enumerate().all(|(i, &[x, y, w, h])| {
                    let site = &package.sites[i];
                    site.0 == (i + 1).to_string()
                        && site.1 == card.functions[i]
                        && site.3 == Pt(x, y)
                        && package.lands.get(&site.4).is_some_and(|l| {
                            l.rect
                                && !l.smd
                                && l.pth_um.is_none()
                                && l.size == Pt(w, h)
                                && l.paste == l.size
                                && l.mask == Pt(w + 100, h + 100)
                        })
                }),
            "cable header lands or assembly",
        )?;
        e["receptacle"] = json!({
            "window":"cabled-smt/1","book_sha256":hash(raw),
            "assembly_sha256":fingerprint(p,mounts)?,"mask_min_um":50,"web_min_um":100,
            "stock_verified":false,"qualified":false
        });
        e["unknown"].as_array_mut().ok_or("E_BOOK assembly")?.push(json!(
            "Required external USB-C assembly. Verify cable continuity both ways, CC resistance, skew, differential impedance, shield and panel strain relief."
        ));
        return Ok(());
    }
    let source: Value = serde_json::from_str(raw).map_err(|x| x.to_string())?;
    let item = &source["parts"][e["connector"].as_str().ok_or("E_BOOK empty connector")?];
    let contact: Package = parse(&p["package"])?;
    let holes: Vec<[i32; 3]> = parse(&item["npth_um"])?;
    let expected: Vec<Value> = holes
        .iter()
        .map(|&[x, y, d]| json!([p["id"], [x, y], d]))
        .collect();
    let nominal = &source["interfaces"]["usbc_sink"];
    let base = &source["parts"][nominal["mpn"].as_str().ok_or("E_BOOK sink pin map")?];
    require(
        ["pins", "functions", "roles"].iter().all(|&k| {
            base[k]
                .as_array()
                .is_some_and(|v| v.len() == contact.sites.len())
                && item[k] == base[k]
        }) && item["parameters"]["locating_posts"] == holes.len()
            && ["source_sha256", "rating_sha256"].iter().all(|&k| {
                item[k]
                    .as_str()
                    .is_some_and(|s| s.len() == 64 && s.bytes().all(|c| c.is_ascii_hexdigit()))
            })
            && item["rating_source"]
                .as_str()
                .is_some_and(|s| s.starts_with("https://"))
            && !holes.is_empty()
            && mounts.as_array() == Some(&expected)
            && contact.lands.values().all(|l| {
                l.rect
                    && !l.smd
                    && l.pth_um.is_none()
                    && l.paste == l.size
                    && l.mask.0 - l.size.0 >= 100
                    && l.mask.1 - l.size.1 >= 100
            }),
        "USB terminal grouping, mask or locating post mismatch",
    )?;
    let assembly = fingerprint(p, mounts)?;
    e["receptacle"] = json!({
        "window":"top-smt/1","book_sha256":hash(raw),"assembly_sha256":assembly,
        "mask_min_um":50,"web_min_um":100,"npth_gap_um":250,
        "stock_verified":false,"qualified":false
    });
    e["unknown"]
        .as_array_mut()
        .ok_or("E_BOOK missing limitations")?
        .push(json!(
            "Connector post fit, board thickness and assembly process"
        ));
    Ok(())
}

pub(in crate::hdi) fn check_assembly(board: &Value, e: &Value) -> Res<()> {
    let p = port(board, e)?;
    // Deck omits an empty owner-relative mount list when serializing.
    let empty = json!([]);
    let mounts = board.get("mounts").unwrap_or(&empty);
    if e.get("attachment").is_some() {
        panel::confirmed(e)?;
        require(
            e["receptacle"]["window"] == "cabled-smt/1"
                && mounts.as_array().is_some_and(Vec::is_empty),
            "unexpected mounting hardware",
        )?;
    }
    require(
        board["npth"].as_array().is_some_and(Vec::is_empty)
            && p["bottom"] == false
            && e["receptacle"]["assembly_sha256"] == fingerprint(p, mounts)?,
        "USB receptacle changed after assembly",
    )
}

#[cfg(test)]
mod tests;
