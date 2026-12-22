//! The initial opposing edge choices leave handling room around raised
//! headers. A congested assembly can flush them towards the same edges.
//! The body envelope already includes courtyard and drawing tolerances.
use super::*;

fn support(s: Shape, side: &str) -> Res<i32> {
    let extent = match side {
        "left" => -s.lo.0,
        "top" => -s.lo.1,
        "right" => s.hi.0,
        "bottom" => s.hi.1,
        _ => return Err("E_MODULE unknown edge".into()),
    };
    Ok(extent + s.radius)
}

pub(super) fn fit(d: &mut Deck, lib: &Value) -> Res<()> {
    let copper = d.rules.copper_edge();
    for p in &mut d.parts {
        let Some(choices) = d.rules.edge.get_mut(&p.id) else {
            continue;
        };
        let original = p.rot;
        for (side, inset, rot) in choices {
            p.rot = *rot;
            let (body, pins) = p.map(lib, d.copper.len(), true)?;
            let mut limit = support(body, side)? + arrange::BODY_EDGE_UM;
            for pin in pins.iter().filter(|pin| pin.land.is_some()) {
                limit = limit.max(support(pin.shape(), side)? + copper);
            }
            let pitch = d.grid.max(1);
            let flush = ((limit + pitch - 1) / pitch) * pitch;
            if flush > 0 {
                *inset = flush;
            }
        }
        p.rot = original;
    }
    Ok(())
}

// Keep extremes and the midpoint of the legal inset interval in the same
// final placement pass. They share the position counter with the old beams.
pub(super) fn profiles(d: &Deck, lib: &Value, beam: usize) -> Res<Vec<arrange::EdgeTrial>> {
    // The intersection of a bank window and an edge is a user constraint.
    if d.rules
        .edge
        .keys()
        .any(|id| d.rules.window.contains_key(id))
    {
        return Ok(vec![]);
    }
    let mut projected = d.clone();
    fit(&mut projected, lib)?;
    let nearest = projected.rules.edge;
    if nearest == d.rules.edge {
        return Ok(vec![]);
    }
    let mut mid = nearest.clone();
    for (id, options) in &mut mid {
        for (choice, prior) in options.iter_mut().zip(&d.rules.edge[id]) {
            if choice.1 < prior.1 {
                let step = 2 * d.grid.max(1);
                choice.1 = ((choice.1 + prior.1 + step - 1) / step) * d.grid.max(1);
            }
        }
    }
    let mut variants = vec![
        arrange::EdgeTrial {
            name: "near",
            edges: nearest.clone(),
            beam,
            spread: false,
        },
        arrange::EdgeTrial {
            name: "spread",
            edges: nearest.clone(),
            beam: beam / 2,
            spread: true,
        },
    ];
    if mid != nearest && mid != d.rules.edge {
        variants.push(arrange::EdgeTrial {
            name: "mid",
            edges: mid,
            beam,
            spread: false,
        });
    }
    banks(d, lib, beam, &mut variants)?;
    Ok(variants)
}

// A long row of connectors can obstruct the opposite side of a larger IC.
// Pack complete bodies along the longer edge before turning the corner.
// Mirrored choices get the same rules. Never change a user-specified edge.
fn banks(d: &Deck, lib: &Value, beam: usize, out: &mut Vec<arrange::EdgeTrial>) -> Res<()> {
    let Pt(w, h) = d.size;
    let mut used = [0, 0];
    let mut rows = vec![];
    for p in &d.parts {
        if !d.rules.edge.contains_key(&p.id) {
            continue;
        }
        let mut horizontal = p.clone();
        horizontal.rot = 0;
        let (body, _) = horizontal.map(lib, d.copper.len(), true)?;
        rows.push((body.hi.0 - body.lo.0, p.id.as_str()));
    }
    rows.sort_unstable_by(|a, b| b.0.cmp(&a.0).then_with(|| a.1.cmp(b.1)));
    let mut groups = vec![];
    let spans = [
        w.max(h) - 2 * arrange::BODY_EDGE_UM,
        w.min(h) - 2 * arrange::BODY_EDGE_UM,
    ];
    for (length, id) in rows {
        let Some(bank) = (0..2).find(|&i| used[i] + length <= spans[i]) else {
            return Ok(());
        };
        used[bank] += length + 1;
        groups.push((id, bank));
    }
    if used.contains(&0) || groups.len() < 3 {
        return Ok(());
    }
    for vertical in ["left", "right"] {
        for horizontal in ["top", "bottom"] {
            let mut joined = d.clone();
            for &(id, bank) in &groups {
                let along_y = (bank == 0) == (h > w);
                let (side, angle) = if along_y {
                    (vertical, 90)
                } else {
                    (horizontal, 0)
                };
                let opts = joined.rules.edge.get_mut(id).ok_or("E_MODULE edge group")?;
                *opts = vec![
                    (side.to_string(), 0, angle),
                    (side.to_string(), 0, angle + 180),
                ];
            }
            fit(&mut joined, lib)?;
            out.push(arrange::EdgeTrial {
                name: "adjacent",
                edges: joined.rules.edge,
                beam,
                spread: false,
            });
        }
    }
    Ok(())
}

// Only the auto-generated constraints in the third pass may change.
// Recreate both failed placement attempts when the alternative is presented
// as a manufactured design. Earlier failures are charged from one budget.
pub(super) fn verify(source: &Value, mut plan: Value, d: &mut Deck) -> Res<()> {
    let step: usize = parse(&plan["placement"]["step"])?;
    let beam: usize = parse(&plan["placement"]["beam"])?;
    let mut left: usize = parse(&plan["placement"]["budget"])?;
    let log = source["candidates"]
        .as_array()
        .ok_or("E_MODULE edge history")?;
    require(
        log.len() >= 3 && log[2]["edge_search"]["selected"] == true,
        "missing automatic edge fit",
    )?;
    for (turn, grid) in [step, 2 * step / 3].into_iter().enumerate() {
        plan["placement"]["step"] = json!(grid);
        plan["placement"]["budget"] = json!(left);
        let mut m = arrange::SearchBudget::default();
        let err = arrange::measured(&plan, &mut m, turn != 0)
            .err()
            .filter(|_| m.blocked.is_some())
            .ok_or("E_MODULE unneeded edge retry")?;
        left = left
            .checked_sub(m.tried)
            .ok_or("E_MODULE invalid edge budget")?;
        require(
            log[turn] == blocked_row(grid, beam, &err, &m, turn != 0, left),
            "edge retry provenance",
        )?;
    }
    plan["placement"]["step"] = json!(step);
    plan["placement"]["beam"] = json!(beam / 2);
    plan["placement"]["budget"] = json!(left);
    let mut meter = arrange::SearchBudget::default();
    meter.perimeter = true;
    meter.fitted = profiles(d, &library()?, beam)?;
    let last = arrange::measured(&plan, &mut meter, true)?;
    d.rules.edge = parse(&last["board"]["rules"]["edge"])?;
    let remaining = left
        .checked_sub(meter.tried)
        .ok_or("E_MODULE edge positions")?;
    for row in &log[2..] {
        require(
            row["key"] == last["key"]
                && row["edge_search"] == last["edge_search"]
                && row["placement_tried"] == meter.tried
                && row["positions_remaining"] == remaining
                && row["step_um"] == step
                && row["beam"] == beam / 2
                && row["perimeter"] == last["perimeter"]
                && row["spread"] == true,
            "edge candidate mismatch",
        )?;
    }
    Ok(())
}

// A necessary packing condition, separately for each face. Unlike a failed
// search this conflict is invariant under translation and 90 degree turns.
// A positive area margin says nothing about the availability of a layout.
pub(super) fn capacity(d: &Deck, lib: &Value) -> Res<()> {
    if !d.overhang.is_empty() {
        return Ok(());
    }
    let border = 2 * arrange::BODY_EDGE_UM;
    let w = u64::try_from(d.size.0 - border).map_err(|_| "E_MODULE_BOARD usable width")?;
    let h = u64::try_from(d.size.1 - border).map_err(|_| "E_MODULE_BOARD usable height")?;
    require(w > 0 && h > 0, "invalid placement rectangle")?;
    let available = w * h;
    let mut totals = [(0u64, 0usize); 2];
    let mut shortest = [vec![], vec![]];
    for p in &d.parts {
        let (s, _) = p.map(lib, d.copper.len(), true)?;
        let span = s.hi.minus(s.lo);
        shortest[usize::from(p.bottom)].push((span.0.min(span.1), p.id.as_str()));
        let sum = &mut totals[usize::from(p.bottom)];
        sum.0 += span.0 as u64 * span.1 as u64;
        sum.1 += 1;
    }
    for (face, (area, n)) in ["top", "bottom"].into_iter().zip(totals) {
        if area > available {
            let min_width = area.div_ceil(h) + border as u64;
            let min_height = area.div_ceil(w) + border as u64;
            return Err(format!(
                "E_AUTO terminal=board.{face} tried=0 attempts=0 face={face} parts={n} body_um2={area} usable_um2={available} edge_um={} width_floor_um={min_width} height_floor_um={min_height} courtyard area exceeds board",
                arrange::BODY_EDGE_UM
            ));
        }
    }
    // Two disjoint axis-aligned rectangles must be separated on at
    // least one axis, even under all permitted quarter turns.
    for (face, mut sizes) in ["top", "bottom"].into_iter().zip(shortest) {
        sizes.sort_unstable_by(|a, b| b.0.cmp(&a.0).then_with(|| a.1.cmp(b.1)));
        if let [(a, id), (b, peer), ..] = sizes.as_slice()
            && a + b + border > d.size.0.max(d.size.1)
        {
            return Err(format!(
                "E_AUTO terminal={id} tried=0 attempts=0 face={face} peer={peer} short_um={a} other_um={b} edge_um={} span_um={} long_floor_um={} courtyards cannot separate",
                arrange::BODY_EDGE_UM,
                w.max(h),
                a + b + border
            ));
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn a_round_pad_is_bounded_by_its_rim_on_every_edge() {
        let s = Shape::circle(Pt(200, -80), 1000);
        for (edge, expected) in [("top", 580), ("right", 700), ("bottom", 420), ("left", 300)] {
            assert_eq!(support(s, edge).unwrap(), expected);
        }
        assert!(support(s, "diagonal").is_err());
    }
}
