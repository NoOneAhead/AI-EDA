//! Symmetric through-hole, heavy-copper stack selection before placement.
//! Preserve the copper class. A drawing match cannot establish lamination,
//! plating quality or remaining copper, which require separate checks.
use super::*;

pub(super) fn read_book(stem: &str, schema: &str) -> Res<(Value, String)> {
    let dir = crate::catalog::root()?.join("laminate");
    let data =
        std::fs::read_to_string(dir.join(format!("{stem}.json"))).map_err(|e| e.to_string())?;
    let id = hash(&data);
    require(
        std::fs::read_to_string(dir.join(format!("{stem}.sha256"))).is_ok_and(|s| s.trim() == id),
        "heavy stack digest",
    )?;
    let book: Value = serde_json::from_str(&data).map_err(|e| e.to_string())?;
    require(
        book["schema"] == schema && book["qualified"] == false,
        "heavy process scope",
    )?;
    Ok((book, id))
}

fn load() -> Res<(Value, String)> {
    read_book("heavy", "ThroughLaminateCandidates/1")
}

// Separate layer schedules share the same independently pinned process
// limits. The extension digest also binds the exact parent process digest.
pub(in crate::hdi) fn four(copper: &Value) -> V {
    let (mut book, process) = load()?;
    let (ext, digest) = read_book("four_heavy", "ThroughLaminateExtension/1")?;
    require(
        ext["process_sha256"] == process
            && ext["source"] == book["source"]
            && copper.as_array().is_some_and(|v| v.len() == 4),
        "heavy process lock",
    )?;
    for key in ["choices", "scope"] {
        book[key] = ext[key].clone();
    }
    select(
        &json!({"copper":copper,"min_finished_um":250}),
        &book,
        &digest,
    )
}

fn select(board: &Value, book: &Value, digest: &str) -> V {
    let edges = &book["screen"];
    let layers: Vec<i32> = parse(&board["copper"])?;
    let [line, gap]: [i32; 2] = parse(&edges["line_gap_um"])?;
    let edge: i32 = parse(&edges["trace_to_edge_um"])?;
    let loss: i32 = parse(&edges["radial_loss_um"])?;
    let ring: i32 = parse(&edges["nominal_radial_tool_ring_um"])?;
    let min: i32 = parse(&board["min_finished_um"])?;
    let bore_tol: i32 = parse(&edges["finished_plus_minus_um"])?;
    require(
        layers.len() >= 4
            && layers.len() <= 16
            && layers.iter().all(|v| (1..=500).contains(v))
            && (1..=2000).contains(&line)
            && (1..=2000).contains(&gap)
            && (1..=2000).contains(&edge)
            && (1..=1000).contains(&ring)
            && (1..=200).contains(&bore_tol)
            && (1..=3000).contains(&min),
        "invalid stack limits",
    )?;
    let inspection = edges
        .get("inspection")
        .map(parse::<crate::hdi::rules::ThroughInspection>)
        .transpose()?;
    let mut choices = vec![];
    for spec in book["choices"].as_array().ok_or("stack entries")? {
        if spec["copper_um"] != board["copper"] || spec["vendor"] != book["supplier"]["vendor"] {
            continue;
        }
        let ins: Vec<i32> = parse(&spec["dielectric_um"])?;
        let thick: i32 = parse(&spec["laminated_board_um"])?;
        let base = number(spec, "source_outer_base_um")?;
        let inner = layers[1..layers.len() - 1].iter().sum::<i32>();
        let dielectric = if let Some(raw) = spec.get("dielectric_x2_um") {
            let values: Vec<i32> = parse(raw)?;
            require(
                values.len() == ins.len()
                    && values.iter().eq(values.iter().rev())
                    && values
                        .iter()
                        .zip(&ins)
                        .all(|(&a, &b)| (2..=8000).contains(&a) && (a + 1) / 2 == b),
                "stack dielectric rounding",
            )?;
            values.into_iter().map(f64::from).sum::<f64>() / 2.
        } else {
            ins.iter().copied().map(f64::from).sum::<f64>()
        };
        let pressed = 2.0 * base + f64::from(inner) + dielectric;
        // Printed thickness is rounded to 0.01 mm before outer plating.
        require(
            base > 0.
                && base <= f64::from(layers[0])
                && ins.len() + 1 == layers.len()
                && spec["layers"] == layers.len()
                && ins.iter().all(|v| (1..=4000).contains(v))
                && ins.iter().eq(ins.iter().rev())
                && layers.iter().eq(layers.iter().rev())
                && spec["qualified"] == false
                && (pressed / 10.0).round() * 10.0 == f64::from(thick),
            "stock layer schedule",
        )?;
        // The solver retains full planes. Do not choose a low residual
        // range and silently erase existing plane copper to meet it.
        if !board["planes"].as_object().is_some_and(|m| m.is_empty())
            && !spec["residual_inner_pct_max_inclusive"].is_null()
        {
            continue;
        }
        for through in edges["through_options_um"]
            .as_array()
            .ok_or("missing hole candidates")?
        {
            let [tool, bore, land]: [i32; 3] = parse(through)?;
            require(
                0 < bore && bore < tool && tool < land && land <= 5000,
                "drill candidate range",
            )?;
            if bore < min + bore_tol
                || land - tool < 2 * ring
                || inspection.is_some_and(|window| !window.fits([tool, bore, land], min))
            {
                continue;
            }
            let drill = carrier::project::drill::plan(&json!({"through_um":through}), loss)?;
            require(
                drill["position_axis_um"] == edges["xy_each_um"]
                    && drill["ring_um"] == edges["retained_tool_ring_um"]
                    && drill["tool_plus_um"] == edges["tool_plus_um"]
                    && drill["finished_plus_um"] == bore_tol,
                "drill stress mismatch",
            )?;
            if drill["through_um"] != *through {
                continue;
            }
            // Perimeter transitions compete for tangential space. After
            // the same drill stress guard, prefer the smaller footprint.
            let free = bore - min - bore_tol;
            let rank = if edges["via_field"] == "perimeter" {
                (-land, free)
            } else {
                (free, land - tool)
            };
            choices.push((rank, spec, drill));
        }
    }
    let count = choices.len();
    let (_, row, drill) = choices
        .into_iter()
        .max_by_key(|v| v.0)
        .ok_or("no compatible heavy-copper process")?;
    Ok(
        json!({"laminate":row,"drill_design":drill,"line_gap_um":[line,gap],
        "edge_um":edge,"compatible":count,"qualified":false,
        "stock_provenance":{"source":book["source"],"scope":book["scope"],"sha256":digest}}),
    )
}

/// Select the full-plane stock before placement. No hole, cover or mask
/// capability is inferred from the laminate or the nominal drill pressure.
pub(in crate::hdi) fn foil(board: &Value) -> Res<Option<(Value, Value)>> {
    let dir = crate::catalog::root()?.join("laminate");
    if !dir.join("foil.json").exists() && !dir.join("foil.sha256").exists() {
        return Ok(None);
    }
    let (book, digest) = read_book("foil", "ThroughLaminateCandidates/1")?;
    let mut schedule = board.clone();
    let copper: Vec<i32> = parse(&board["copper"])?;
    if !book["choices"]
        .as_array()
        .is_some_and(|choices| choices.iter().any(|row| row["layers"] == copper.len()))
        || copper.iter().any(|&v| v > 35)
    {
        return Ok(None);
    }
    schedule["copper"] = json!(vec![35; copper.len()]);
    let choice = select(&schedule, &book, &digest)?;
    Ok(Some((choice, book["screen"].clone())))
}

pub(in crate::hdi) fn apply(board: &mut Value) -> V {
    let (book, digest) = load()?;
    let choice = select(board, &book, &digest)?;
    install(board, &choice)?;
    Ok(choice)
}

pub(in crate::hdi) fn install(board: &mut Value, choice: &Value) -> Res<()> {
    let [line, gap]: [i32; 2] = parse(&choice["line_gap_um"])?;
    let edge: i32 = parse(&choice["edge_um"])?;
    board["line"] = json!(line.max(parse(&board["line"])?));
    board["gap"] = json!(gap.max(parse(&board["gap"])?));
    if let Some(old) = board["rules"].get("edge_um") {
        require(parse::<i32>(old)? <= edge, "cannot reduce edge")?;
    }
    require(edge >= 400, "stock edge clearance")?;
    super::stock::apply(board, choice)?;
    board["rules"]["edge_um"] = json!(edge);
    Ok(())
}

#[cfg(test)]
mod tests;
