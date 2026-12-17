//! Reduce pressure on single-lane rings around an unpopulated ball field.
//! A cut is a demand estimate under separate exits, not a via or routing proof.
use super::*;

struct Cut {
    lo: Pt,
    hi: Pt,
    gates: i32,
}
impl Cut {
    fn inside(&self, p: Pt) -> i32 {
        i32::from(self.lo.0 < p.0 && p.0 < self.hi.0 && self.lo.1 < p.1 && p.1 < self.hi.1)
    }
}

// Enumerate only boundaries containing real balls at every lattice vertex.
// A rectangular boundary carrying more than one lane per edge is out of scope.
fn cuts(pkg: &Package, line: i32, gap: i32) -> Res<Vec<Cut>> {
    require(
        line > 0 && gap > 0 && pkg.kind == "BGA",
        "E_MUX array rules",
    )?;
    let points: Set<_> = pkg.sites.iter().map(|s| s.3).collect();
    let xs: Set<_> = points.iter().map(|p| p.0).collect();
    let ys: Set<_> = points.iter().map(|p| p.1).collect();
    require(
        points.len() == pkg.sites.len()
            && (3..=16).contains(&xs.len())
            && (3..=16).contains(&ys.len())
            && points
                .iter()
                .all(|p| p.0.unsigned_abs() <= 100_000 && p.1.unsigned_abs() <= 100_000),
        "E_MUX cut scope",
    )?;
    let xs: Vec<_> = xs.into_iter().collect();
    let ys: Vec<_> = ys.into_iter().collect();
    let pitch = xs[1] - xs[0];
    let key = &pkg.sites[0].4;
    let land = pkg.lands.get(key).ok_or("E_MUX ball land")?;
    require(
        xs.windows(2)
            .chain(ys.windows(2))
            .all(|p| p[1] - p[0] == pitch)
            && pkg.sites.iter().all(|p| &p.4 == key)
            && !land.rect
            && land.size.0 == land.size.1
            && land.size.0 > 0
            && i64::from(pitch) >= i64::from(land.size.0) + i64::from(line) + 2 * i64::from(gap)
            && i64::from(pitch - land.size.0) < 2 * i64::from(line) + 3 * i64::from(gap),
        "E_MUX single channel",
    )?;
    let mut missing = Vec::new();
    for &x in &xs {
        for &y in &ys {
            if !points.contains(&Pt(x, y)) {
                missing.push(Pt(x, y));
            }
        }
    }
    require(!missing.is_empty(), "E_MUX no central opening")?;
    let mut out = Vec::new();
    for &lo in &points {
        for &hi in &points {
            if hi.0 <= lo.0 || hi.1 <= lo.1 {
                continue;
            }
            let c = Cut {
                lo,
                hi,
                gates: 2 * ((hi.0 - lo.0) + (hi.1 - lo.1)) / pitch,
            };
            if missing.iter().all(|p| c.inside(*p) != 0) {
                out.push(c);
            }
        }
    }
    require(!out.is_empty() && out.len() <= 4096, "E_MUX ring budget")?;
    Ok(out)
}

fn score(values: impl Iterator<Item = i32>) -> (i32, i32) {
    values.fold((0, 0), |(peak, sum), v| (peak.max(v), sum + v.max(0)))
}

// Preserve the initial AF matching and its costs. Only free, verified GPIO and
// ADC alternatives from the same assignment pass may replace a selected ball.
pub(super) fn refine(
    io: &mut Bindings,
    pkg: &Package,
    pos: &Map<String, Pt>,
    ball: &serde_json::Map<String, Value>,
    reset: &Set<String>,
    adc: &Map<String, u8>,
    rules: (i32, i32),
) -> Res<()> {
    let (line, gap) = rules;
    let Ok(rings) = cuts(pkg, line, gap) else {
        return Ok(());
    };
    let old = io.nets.keys().cloned().collect::<Set<_>>();
    let mut history = Vec::new();
    let mut edits = Vec::new();
    for pass in 0..=old.len() {
        let loads: Vec<_> = rings
            .iter()
            .map(|r| io.nets.keys().map(|k| r.inside(pos[k])).sum::<i32>() - r.gates)
            .collect();
        let before = score(loads.iter().copied());
        history.push(before);
        if pass == old.len() || before.0 == 0 {
            break;
        }
        let assigned = io.mux["assigned"].as_object().ok_or("E_MUX mapping")?;
        let mut best = None;
        for (net, row) in assigned {
            let src = text(row, "ball")?;
            require(io.nets.get(src) == Some(net), "E_MUX ownership")?;
            let f = text(row, "function")?;
            if !old.contains(src) || !(f == "GPIO_push_pull" || f.starts_with("ADC3_IN")) {
                continue;
            }
            for dst in pos.keys().filter(|k| !io.nets.contains_key(*k)) {
                let ch = if f == "GPIO_push_pull" {
                    if !reset.contains(dst) {
                        continue;
                    }
                    None
                } else if let Some(&n) = adc.get(dst) {
                    if assigned.iter().any(|(other, v)| {
                        other != net && v["channel"].as_u64() == Some(u64::from(n))
                    }) {
                        continue;
                    }
                    Some(n)
                } else {
                    continue;
                };
                let from = pos[src];
                let to = pos[dst];
                let after = score(
                    rings
                        .iter()
                        .zip(&loads)
                        .map(|(r, n)| n - r.inside(from) + r.inside(to)),
                );
                if after.0 >= before.0 {
                    continue;
                }
                let item = (
                    after,
                    from.d2(to),
                    src.to_owned(),
                    dst.clone(),
                    ch,
                    net.clone(),
                );
                if best.as_ref().is_none_or(|b| &item < b) {
                    best = Some(item);
                }
            }
        }
        let Some((_, dist, src, dst, ch, net)) = best else {
            break;
        };
        require(
            io.nets.remove(&src) == Some(net.clone())
                && io.nets.insert(dst.clone(), net.clone()).is_none(),
            "E_MUX exchange",
        )?;
        let row = &mut io.mux["assigned"][net.as_str()];
        let previous = row.clone();
        row["ball"] = json!(dst);
        row["pad"] = ball[&dst]["name"].clone();
        if let Some(ch) = ch {
            row["channel"] = json!(ch);
            row["function"] = json!(format!("ADC3_IN{ch}"));
        }
        edits.push(json!({"net":net,"previous":previous,"next":row,"shift_um2":dist}));
    }
    require(io.nets.len() == old.len(), "E_MUX cardinality")?;
    io.mux["cut"] = json!({"pressure":history,"rectangles":rings.len(),"moves":edits,
        "width_um":line,"clearance_um":gap,"assumption":"independent_exits","route_checked":false,"qualified":false});
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn preserve_af_and_restrict_moves_to_declared_roles() {
        let q: Request =
            serde_json::from_str(include_str!("../../../../examples/acceptance/ether.json"))
                .unwrap();
        let book = load().unwrap();
        let m = &book.interfaces["mcu"];
        let original = assign(m, &q).unwrap();
        let calc = |card: &Value| assign_with_rules(card, &q, Some((BASE_LINE, BASE_GAP))).unwrap();
        let v = calc(m);
        let x = &v.mux;
        assert_eq!(
            x["cut"]["pressure"],
            json!([[11, 1428], [10, 1243], [9, 1172]])
        );
        assert_eq!(x["cut"]["qualified"], false);
        assert_eq!(x["assigned"]["ADC3"]["channel"], 3);
        assert_eq!(x["assigned"]["PHY_RST"]["pad"], "PJ0");
        assert_eq!(x["search_nodes"], original.mux["search_nodes"]);
        for (k, v) in original.mux["assigned"].as_object().unwrap() {
            if k != "PHY_RST" && k != "ADC3" {
                assert_eq!(x["assigned"][k.as_str()], *v);
            }
        }
        assert_eq!(assign(m, &q).unwrap().nets, original.nets);
        let mut restricted = m.clone();
        restricted["balls"]["R2"]["functions"] = json!(["ADC1_IN3", "ADC2_IN3"]);
        assert_eq!(
            calc(&restricted).mux["cut"]["pressure"],
            json!([[11, 1428], [10, 1351]])
        );
        restricted["balls"]["R2"]["functions"] = json!(["ADC3_IN4"]);
        assert!(assign_with_rules(&restricted, &q, Some((BASE_LINE, BASE_GAP))).is_err());
        let unscored = assign_with_rules(m, &q, Some((70, 70))).unwrap();
        assert_eq!(unscored.mux, original.mux);
        let mut changed = m.clone();
        changed["balls"]["R2"]["gpio"] = json!(false);
        assert_eq!(calc(&changed).mux["cut"]["pressure"][1][0], 10);
        changed["balls"]["P2"]["af"] = json!({});
        assert!(assign_with_rules(&changed, &q, Some((110, 104))).is_err());
    }
}
