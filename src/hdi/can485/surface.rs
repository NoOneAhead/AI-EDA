//! Append ground bridges to a routed interface. No previous routing, heat or
//! probe result is re-labelled as the outcome of the altered copper.
use super::*;

pub(super) fn extend(mut sol: Value, lib: &Value, sensitive: &Set<String>) -> V {
    let old = Board::compile(parse(&sol["board"])?, lib)?;
    let mut initial: Vec<Run> = parse(&sol["routes"])?;
    require(
        old.n() == 4
            && old.verify(&initial)?.is_empty()
            && old.d.rules.power.is_none()
            && old.d.rules.width_um.is_empty()
            && old.d.locked.is_empty()
            && old.d.probes.is_empty(),
        "requires unlocked bare board",
    )?;
    // Keep the pre-fill routing and both signatures. The ground bridge
    // must preserve every non-ground path of the now rechecked solution.
    require(!sensitive.is_empty(), "missing regulator nets")?;
    let fill = carrier::fill::repair_outer(&old, &mut initial, sensitive)?;
    // Solver metrics for the unfilled route must never describe new copper.
    // Preserve the exact prefix separately for replay and recompute length.
    let mut sol = json!({
        "ok":true,"open":[],"key":old.key,"board":sol["board"].take(),
        "before_fill":sol["routes"].take(),"routes":initial,
        "length_um":initial.iter().map(Run::length).sum::<i64>(),
        "via":initial.iter().map(|r|r.vias.len()).sum::<usize>(),
        "local_sense":sol["local_sense"].take(),
    });
    let (b, runs, trace) = carrier::copper_bridge::balance(&old, &initial, lib)?;
    if trace["changed"] != true {
        sol["surface"] = trace;
        sol["outer_fill"] = fill;
        return Ok(sol);
    }
    Ok(
        json!({"ok":true,"board":b.d,"key":b.key,"routes":runs,"open":[],
        "length_um":runs.iter().map(Run::length).sum::<i64>(),
        "via":runs.iter().map(|r|r.vias.len()).sum::<usize>(),
        "surface":trace,"outer_fill":fill,"before_surface":sol,"local_sense":sol["local_sense"]}),
    )
}
