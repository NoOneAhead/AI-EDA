//! Change the physical termination of an existing passive port while keeping
//! its ordinal, logical role, NC set and netlist. No caller-defined pads.
use super::*;
use assembly::{Assembly, Assignment, Book};

pub(in crate::hdi) fn catalog() -> V {
    let (book, raw) = Book::document("connectors", "ConnectorParts/1")?;
    let mut choices = json!({});
    for (mpn, mate) in book
        .interfaces
        .as_object()
        .ok_or("E_LAYOUT connector interfaces")?
    {
        let card = book.get(mpn)?;
        choices[mpn] = json!({"kind":card.package,"pins":card.pads_um.len(),
            "pitch_um":card.parameters["pitch_um"],"body_um":card.body_um,
            "height_um":card.height_um,"entry":mate["entry"],"mate":mate["mate"],
            "mated_height_um":mate["mated_height_um"],"nominal_board_um":mate["nominal_board_um"]});
    }
    Ok(json!({
        "connector_sha256":hash(&raw),"connectors":choices,
        "brief.layout":{
          "banks":"[{side:west|east|south|north,signals:[net,...],inset_um?,gap_um?,compact?,reverse?,bottom?}]. Top view. Order west to east or south to north. Up to one top and one bottom SMD bank per edge (e.g. dual-sided PCIe/M.2 gold fingers). No reverse with edge entry.",
          "connectors":"optional net to board MPN. Use one distinct net or instance:net per header in banks. Retains numbered pins. Optional connector_sha256 locks the catalog.",
          "near_um":"optional signal to max pair distance for 2..8 pins across devices",
          "row_weight":"optional 1..100 soft alignment preference",
          "repeat_weight":"optional 1..100 soft preference for the same offset from equivalent port pins to repeated parts and their uniquely assigned near-pin devices",
          "labels":"optional bank signal to uppercase text, max 12. Allow 1850 um or more inset",
          "pinout":"optional list of labelled signals or up to four such lists (12 total). Prints numbered final nets in separate clear areas"
        },
        "scope":"Module projects only. Null thickness means no catalog restriction recorded. Verify wire, tool, coding, mating and finished-hole tolerances."
    }))
}

// Preserve ordinal roles through a connector replacement. The caller must
// either retain every pin or have proved the narrower electrical interface.
fn project(book: &Book, digest: &str, old: &Value, mpn: &str, count: usize) -> V {
    let id = text(old, "id")?;
    let pkg: board::Package = parse(&old["package"])?;
    let mut pins = Assignment::default();
    require(
        pkg.sites.len() >= count && book.get(mpn)?.pads_um.len() == count,
        "E_LAYOUT pin count",
    )?;
    for (i, site) in pkg.sites.iter().take(count).enumerate() {
        require(
            site.0 == (i + 1).to_string(),
            "E_LAYOUT non-sequential header pins",
        )?;
        pins.pin(i + 1, old["bind"][&site.0].as_str().unwrap_or(""))?;
    }
    let mut temp = Assembly::default();
    temp.add(book, id, mpn, pins)?;
    let mut new = temp.parts.pop().ok_or("E_LAYOUT missing termination")?;
    require(
        temp.mounts.is_empty(),
        "E_LAYOUT unsupported termination mounts",
    )?;
    for (i, site) in pkg.sites.iter().take(count).enumerate() {
        let pin = &mut new["package"]["sites"][i];
        require(
            pin[2] == "passive" || pin[2] == "unused",
            "E_LAYOUT non-passive termination",
        )?;
        pin[2] = json!(site.2);
    }
    new["package"]["source"]["termination_sha256"] = json!(digest);
    new["package"]["source"]["mating"] = book.interfaces[mpn].clone();
    Ok(new)
}

// The module revision owns this electrical change. Never shrink an arbitrary
// six-pin port just because a four-pin part was requested. Trace the MCU's
// SWD assignment and remove only the separate reset branch and the NC post.
pub(in crate::hdi) fn swd(spec: &Value, trace: &Value, a: &mut Assembly) -> Res<Option<Value>> {
    let Some(policy) = spec["composition"].get("swd") else {
        return Ok(None);
    };
    let mpn = text(policy, "mpn")?;
    let h = &trace["headers"]["debug"];
    let id = text(h, "id")?;
    let groups = trace["mux"]["selected"].as_array().ok_or("E_SWD mux")?;
    let mut debug = groups.iter().filter(|g| g["interface"] == "debug");
    let owner = debug.next().ok_or("E_SWD missing assignment")?;
    let (book, raw) = Book::document("connectors", "ConnectorParts/1")?;
    let card = book.get(mpn)?;
    let mate = &book.interfaces[mpn];
    require(
        debug.next().is_none()
            && owner["header"] == id
            && owner["unit"] == "SWD"
            && policy["pins"] == json!(["VTREF", "GND", "SWDIO", "SWCLK"])
            && policy["reference"] == "sense_only"
            && policy["pitch_um"] == card.parameters["pitch_um"]
            && mate["entry"] == "vertical"
            && mate["rows"] == 1
            && card.pads_um.len() == 4
            && card.pads_um.windows(2).all(|p| {
                p[0][1] == p[1][1] && policy["pitch_um"] == i64::from(p[1][0]) - i64::from(p[0][0])
            })
            && card.pth_um.len() == 4
            && card.pth_um.iter().all(|p| p[1] > 0)
            && card.npth_um.is_empty(),
        "E_SWD unsupported 1x4 port or source",
    )?;
    let pins = &owner["assignments"];
    let io = text(&pins["SWDIO"], "net")?;
    let clk = text(&pins["SWCLK"], "net")?;
    let names = ["VCC", "GND", io, clk];
    let pos = a
        .parts
        .iter()
        .position(|p| p["id"] == id)
        .ok_or("E_SWD missing port")?;
    let old = &a.parts[pos];
    let reset = format!("{id}.5");
    let spare = format!("{id}.6");
    let terminals = a.nets.get("NRST").ok_or("E_SWD reset circuit")?;
    let processor = format!("{}.", text(&trace["mux"], "controller")?);
    require(
        pins["SWDIO"]["header_pin"] == 3
            && pins["SWCLK"]["header_pin"] == 4
            && h["pins"] == json!(["VCC", "GND", io, clk, "NRST"])
            && old["bind"] == json!({"1":"VCC","2":"GND","3":io,"4":clk,"5":"NRST"})
            && old["package"]["kind"].as_str().is_some_and(eligible)
            && old["package"]["sites"].as_array().is_some_and(|s| {
                s.len() == 6 && s[4][0] == "5" && s[5][0] == "6" && s[5][2] == "unused"
            })
            && a.bom.get(id).is_some_and(|code| old["mpn"] == *code)
            && a.nc.iter().filter(|v| **v == spare).count() == 1
            && terminals.len() >= 3
            && terminals.iter().filter(|v| **v == reset).count() == 1
            && terminals.iter().any(|t| t.starts_with(&processor))
            && names.iter().enumerate().all(|(n, name)| {
                a.nets
                    .get(*name)
                    .is_some_and(|u| u.contains(&format!("{id}.{}", n + 1)))
            }),
        "E_SWD expected a dedicated reset branch and unused spare",
    )?;
    let new = project(&book, &hash(&raw), old, mpn, 4)?;
    require(
        new["bind"] == json!({"1":"VCC","2":"GND","3":io,"4":clk}),
        "E_SWD binding",
    )?;
    a.parts[pos] = new;
    a.nets.get_mut("NRST").unwrap().retain(|n| n != &reset);
    a.nc.retain(|n| n != &spare);
    a.bom.insert(id.to_owned(), mpn.to_owned());
    let test = spec["composition"]["ir"]["test"]
        .as_array()
        .is_some_and(|nets| nets.iter().any(|s| s == "NRST"));
    Ok(Some(
        json!({"id":id,"mpn":mpn,"pins":policy["pins"],"nets":names,"reference":"sense_only",
       "pitch_um":policy["pitch_um"],"nrst_probe_requested":test,"cable_verified":false}),
    ))
}

pub(in crate::hdi) fn terminate(spec: &Value, a: &mut Assembly) -> Res<()> {
    let Some(v) = spec.get("layout") else {
        return Ok(());
    };
    let layout = read_layout(v)?;
    if layout.connectors.is_empty() {
        return Ok(());
    }
    let (book, raw) = Book::document("connectors", "ConnectorParts/1")?;
    let digest = hash(&raw);
    require(
        layout
            .connector_sha256
            .as_ref()
            .is_none_or(|expected| *expected == digest),
        "E_LAYOUT connector catalog changed. Recheck module_catalog layout before updating the lock",
    )?;
    let mut done = Set::new();
    for (signal, mpn) in layout.connectors {
        let key = Selector::parse(&signal).ok_or("E_LAYOUT invalid port selector")?;
        let mut matches = a.parts.iter_mut().filter(|row| {
            key.includes(spec, row["id"].as_str().unwrap_or(""))
                && (row["package"]["kind"].as_str().is_some_and(eligible)
                    || row["package"]["source"].get("termination_sha256").is_some())
                && row["bind"]
                    .as_object()
                    .is_some_and(|b| b.values().any(|n| n == key.net))
        });
        let old = matches
            .next()
            .ok_or_else(|| format!("E_LAYOUT no port for {signal}"))?;
        require(
            matches.next().is_none(),
            &format!("E_LAYOUT ambiguous port for {signal}. Use instance:net"),
        )?;
        let id = text(old, "id")?.to_string();
        require(done.insert(id.clone()), "E_LAYOUT duplicate termination")?;
        let old_pkg: board::Package = parse(&old["package"])?;
        let card = book.get(&mpn)?;
        let mating = &book.interfaces[&mpn];
        if let Some(thick) = mating.get("nominal_board_um") {
            let nominal = &spec["material"]["laminate"]["nominal_board_um"];
            require(
                !nominal.is_null(),
                &format!(
                    "E_LAYOUT {mpn} requires supported nominal board {thick} um. Specify a matching laminate and copper schedule or change the termination"
                ),
            )?;
            require(
                nominal == thick,
                &format!(
                    "E_LAYOUT {mpn} requires supported nominal board {thick} um, got {nominal} um. Change the laminate or termination"
                ),
            )?;
        }
        if mating["entry"] == "edge" {
            require(
                layout
                    .banks
                    .iter()
                    .any(|row| !row.reverse && row.signals.contains(&signal)),
                &format!(
                    "E_LAYOUT {signal} wire entry would face inward. Remove reverse or move it to another bank"
                ),
            )?;
        }
        require(
            old_pkg.sites.len() == card.pads_um.len()
                && card.npth_um.is_empty()
                && card.pth_um.len() == card.pads_um.len()
                && matches!(mating["entry"].as_str(), Some("vertical" | "edge")),
            &format!(
                "E_LAYOUT {signal} requires {} contacts",
                old_pkg.sites.len()
            ),
        )?;
        let ir = &spec["composition"]["ir"];
        let debug = ir["owner"][&id]
            .as_str()
            .and_then(|path| ir["hierarchy"]["instances"][path]["constraints"].get("swd"));
        require(
            debug.is_none_or(|h| h["mpn"] == mpn)
                && (old["package"]["source"].get("termination_sha256").is_none()
                    || old["mpn"] == mpn),
            "E_LAYOUT module already defines this header. Remove the conflicting connector override",
        )?;
        let new = project(&book, &digest, old, &mpn, old_pkg.sites.len())?;
        require(
            new["bind"] == old["bind"] && a.bom.get(&id).is_some_and(|code| old["mpn"] == *code),
            "E_LAYOUT changed pin mapping",
        )?;
        *old = new;
        a.bom.insert(id, mpn);
    }
    Ok(())
}
