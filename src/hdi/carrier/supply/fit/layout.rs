//! Search a new layout for every proposed circuit, independently of the
//! existing copper. The old probe *requirements* and fixture are carried
//! through, but probe locations are derived again from new routes.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Bank {
    capacitor: String,
    supply_contacts: Vec<String>,
    near_um: i32,
    max_route_um: i32,
}

fn links(trial: &Value) -> Res<Vec<Bypass>> {
    let mut links = vec![];
    let mut seen = Set::new();
    for row in parse::<Vec<Bank>>(&trial["bypass_banks"])? {
        require(!row.supply_contacts.is_empty(), "fit empty bank")?;
        for pin in row.supply_contacts {
            require(
                seen.insert((row.capacitor.clone(), pin.clone())),
                "fit repeated link",
            )?;
            links.push((row.capacitor.clone(), pin, row.near_um, row.max_route_um));
        }
    }
    require(!links.is_empty(), "fit missing links")?;
    Ok(links)
}

fn check(trial: &Value, access: &Value, lib: &Value, bypass: &Value, wanted: &Set<String>) -> V {
    let b = Board::compile(parse(&access["board"])?, lib)?;
    let runs: Vec<Run> = parse(&access["routes"])?;
    require(
        b.key == access["key"] && b.verify(&runs)?.is_empty(),
        "fit final copper",
    )?;
    require(wanted.is_subset(&b.d.probes), "fit required probes")?;
    let verified = fabrication::terminals(&trial["schematic"], &b)?;
    let paths = check_links(&b, &runs, bypass)?;
    Ok(json!({"links":paths,"netlist":verified,"key":b.key,
        "routes_sha256":hash(&access["routes"].to_string())}))
}

fn solve(src: &Value, trial: &Value, row: &mut Value) -> Res<&'static str> {
    row["placement"] = position::search(src, trial)?;
    let mut deck: Deck = parse(&row["placement"]["board"])?;
    let requested = std::mem::take(&mut deck.probes);
    require(
        requested == parse::<Set<String>>(&src["board"]["probes"])?,
        "fit probe targets",
    )?;
    let lib = crate::hdi::library()?;
    let b = Board::compile(deck, &lib)?;
    row["erc"] = fabrication::terminals(&trial["schematic"], &b)?;
    let bypass = links(trial)?;
    row["fanout"] = fanout::solve(&b, &bypass, false)?;
    if row["fanout"]["ok"] != true {
        return Ok("FANOUT_INCOMPLETE");
    }
    row["access"] = dft::run(
        &json!({"op":"power_access","board":b.d,"routes":row["fanout"]["routes"],
        "nets":requested,"fixture":src["fixture"],"search_reserve_um":170,"repair":true,"detail":true}),
        None,
    )?;
    let access = &row["access"];
    if access["ok"] != true {
        return Ok("ACCESS_INCOMPLETE");
    }
    require(src["fixture"] == access["fixture"], "fit fixture changed")?;
    row["review"] = check(trial, access, &lib, &json!(bypass), &requested)?;
    Ok("ROUTED_GEOMETRY_ONLY")
}

pub(super) fn review(src: &Value, trial: &Value) -> Value {
    let mut row = json!({"qualified":false,"adopted":false,"trial":hash(&trial.to_string())});
    row["status"] = match solve(src, trial, &mut row) {
        Ok(status) => json!(status),
        Err(e) => {
            row["error"] = json!(e);
            json!("REJECTED")
        }
    };
    row
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn shared_capacitor_binds_every_physical_output() {
        let mut v = json!({"bypass_banks":[{"capacitor":"C1.1","supply_contacts":["U1.3","U1.4"],"near_um":1200,"max_route_um":2000}]});
        let result = links(&v).unwrap();
        assert_eq!(result.len(), 2);
        assert_eq!(
            result[1],
            ("C1.1".to_owned(), "U1.4".to_owned(), 1200, 2000)
        );
        for bad in [json!([]), json!(["U1.3", "U1.3"])] {
            v["bypass_banks"][0]["supply_contacts"] = bad;
            assert!(links(&v).is_err());
        }
    }
}
