//! Append ground bridges to a routed interface. No previous routing, heat or
//! probe result is re-labelled as the outcome of the altered copper.
use super::*;

fn protected(ground: &str, old: &[Run], runs: &[Run]) -> Res<()> {
    require(old.len() == runs.len(), "surface route count")?;
    for (a, z) in old.iter().zip(runs) {
        if a.net != ground {
            require(a == z, "changed non-ground path")?;
            continue;
        }
        require(
            a.net == z.net
                && a.vias == z.vias
                && a.probe == z.probe
                && z.lines.starts_with(&a.lines)
                && (0..a.lines.len()).all(|i| z.width_um.get(&i) == a.width_um.get(&i))
                && z.lines[a.lines.len()..].iter().all(|t| t.2 == 4),
            "altered existing copper",
        )?;
    }
    Ok(())
}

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
    let mut deck = old.d.clone();
    let gnd = &old.d.ground;
    let names: Vec<_> = old
        .nets
        .get(gnd)
        .ok_or("E_BRIDGE ground net")?
        .iter()
        .map(|&i| old.pins[i].id.clone())
        .collect();
    deck.rules.width_um.insert(gnd.clone(), deck.line);
    deck.rules.power = Some(
        json!({"paths":[{"net":gnd,"terminals":names,"vias":1}],"neck_max_um":0,"spread_max_um":1600}),
    );
    let b = Board::compile(deck, lib)?;
    let (runs, trace) = carrier::copper_bridge::search(&b, &initial, true, |proposed| {
        protected(gnd, &initial, proposed)
    })?;
    if trace["changed"] != true {
        sol["surface"] = trace;
        sol["outer_fill"] = fill;
        return Ok(sol);
    }
    protected(gnd, &initial, &runs)?;
    require(
        b.verify(&runs)?.is_empty() && route::power_audit(&b, &runs)?["ok"] == true,
        "surface validation",
    )?;
    Ok(
        json!({"ok":true,"board":b.d,"key":b.key,"routes":runs,"open":[],
        "length_um":runs.iter().map(Run::length).sum::<i64>(),
        "via":runs.iter().map(|r|r.vias.len()).sum::<usize>(),
        "surface":trace,"outer_fill":fill,"before_surface":sol,"local_sense":sol["local_sense"]}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_append_return_copper_on_back() {
        let mut gnd = Run {
            net: "return".into(),
            ..Run::default()
        };
        gnd.lines.push((Pt(100, 200), Pt(100, 300), 1));
        let old = vec![
            gnd.clone(),
            Run {
                net: "logic".into(),
                ..Run::default()
            },
        ];
        let mut updated = old.clone();
        updated[0].lines.push((Pt(100, 300), Pt(200, 300), 4));
        updated[0].width_um.insert(1, 1600);
        protected("return", &old, &updated).unwrap();
        updated[0].lines[1].2 = 1;
        assert!(protected("return", &old, &updated).is_err());
        updated[0].lines[1].2 = 4;
        updated[1].lines.push((Pt(500, 500), Pt(600, 600), 1));
        assert!(protected("return", &old, &updated).is_err());
        assert!(protected("return", &old, &[]).is_err());
    }
}
