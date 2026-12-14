//! Screen discrete laminate schedules without editing the board in-place.
use super::*;
pub(super) fn run(d: &Design, q: &Value, lines: &mut line::Lines) -> V {
    let mut b = d.board.clone();
    let layer = count(q, "layer", 1, b.stack.count())?;
    let width = count(q, "width_um", b.rules.width as usize, 10000)? as i32;
    let target = pos(q, "target_ohm")?;
    let height = count(q, "height_um", 0, 20000)?;
    let tolerance = rf::nonnegative(q, "height_tol_um")?;
    if height == 0 || width < b.rules.width.max(b.stack.copper[layer - 1].width) {
        return Err(invalid("width or height"));
    }
    let gap = q.get("gap_um").map(|_| pos(q, "gap_um")).transpose()?;
    if gap.is_some_and(|g| g < b.rules.gap.max(b.stack.copper[layer - 1].gap) as f64) {
        return Err(invalid("clearance"));
    }
    let mut rows = vec![];
    let mut selected = None;
    let mut error = f64::INFINITY;
    for (i, v) in list(q, "schedules", 128)?.iter().enumerate() {
        let die: Vec<i32> =
            serde_json::from_value(v.clone()).map_err(|_| invalid("dielectrics"))?;
        if die.len() != b.stack.count() - 1 || !die.iter().all(|x| (10..=10000).contains(x)) {
            return Err(invalid("dielectric stack"));
        }
        for (s, &h) in b.stack.dielectrics.iter_mut().zip(&die) {
            s.thickness = h
        }
        let actual = b.stack.height();
        let eligible = (actual as f64 - height as f64).abs() <= tolerance
            && (q["symmetric"] != true
                || die.iter().eq(die.iter().rev())
                    && b.stack.copper.iter().map(|x| x.thickness).eq(b
                        .stack
                        .copper
                        .iter()
                        .rev()
                        .map(|x| x.thickness)));
        let mut section = line::board_section(&b, layer, width)?;
        if let Some(g) = gap {
            section["gap_um"] = json!(g)
        }
        let r = lines.section(&section)?;
        let z = pos(
            &r["metrics"],
            if gap.is_some() { "diff_ohm" } else { "z_ohm" },
        )?;
        let delta = (z - target).abs();
        let score_limit = real(q, "tol_ohm", 1e30)?;
        if eligible && delta <= score_limit && delta < error {
            selected = Some(i);
            error = delta
        }
        let mut density = 0.;
        for (j, core) in b.stack.dielectrics.iter().enumerate() {
            let (x, y) = (&b.stack.copper[j], &b.stack.copper[j + 1]);
            if x.plane.is_some() && y.plane.is_some() && x.ground != y.ground {
                density += line::EPS * core.er_milli as f64 * 1e3 / core.thickness as f64
            }
        }
        rows.push(json!({"id":i,"dielectrics_um":die,"height_um":actual,"eligible_stack":eligible,"impedance_ohm":z,"error_ohm":delta,"adjacent_pg_f_m2":density,"section":section}));
    }
    let mut out = json!({"level":3,"status":if selected.is_some(){"computed"}else{"fail"},"metrics":{"original_um":d.board.stack.height(),"trials":rows.len(),"best_error_ohm":selected.map(|_|error)},"best":selected.map(|i|&rows[i]),"scope":"Declared laminate alternatives, unchanged copper, ideal adjacent planes. Rebuild and verify manufacturing, mechanics and actual copper separately. No supplier approval."});
    if q["detail"] == true {
        out["candidates"] = json!(rows)
    }
    Ok(out)
}
