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

// Each reviewed regulator in this interface exposes a local ground
// pair (3062fa p.10). Constrain it to a shortest octilinear path,
// with a ceiling per segment, and re-read the final top copper.
fn bonds(b: &Board, trial: &Value) -> Res<Vec<Bypass>> {
    let mut rules = vec![];
    let mut seen = Set::new();
    for bank in trial["power_banks"]
        .as_object()
        .ok_or("E_FIT banks")?
        .values()
    {
        let id = text(bank, "id")?;
        let [a, z]: [String; 2] = parse(&bank["ports"]["ground"])?;
        let at = |k: &str| {
            require(id_of(k) == id, "fit bond owner")?;
            b.pins
                .iter()
                .find(|p| p.id == k && p.net == b.d.ground && p.l == 1)
                .map(|p| p.at)
                .ok_or_else(|| "E_FIT top ground pin".to_string())
        };
        require(seen.insert(id), "repeated ground bond")?;
        let Pt(x, y) = at(&a)?.minus(at(&z)?);
        let d = x.abs().min(y.abs());
        let limit = (x.abs() - y.abs()).abs() + (f64::from(d) * 2_f64.sqrt()).ceil() as i32;
        require(limit > 0, "ground bond length")?;
        rules.push((a, z, limit, limit));
    }
    require(!rules.is_empty(), "missing ground bonds")?;
    Ok(rules)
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
    let direct = check_links(&b, &runs, &json!(bonds(&b, trial)?))?;
    Ok(
        json!({"links":paths,"ground_bonds":direct["bypass"],"netlist":verified,"key":b.key,
        "routes_sha256":hash(&access["routes"].to_string())}),
    )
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
    let ties = bonds(&b, trial)?;
    let audit = &src["supply_audit"];
    let priority = balance::orders(&audit["source"]["controller"], &audit["supply_groups"])?
        .into_iter()
        .map(|p| p.0)
        .collect();
    row["fanout"] = fanout::tied(&b, &bypass, false, &priority, &ties)?;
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
    let mut branch = json!({"qualified":false,"adopted":false});
    if let Err(reason) = improve(src, trial, row, &mut branch) {
        branch["rejected"] = json!(reason);
    }
    row["repair"] = branch;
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

// A cut only certifies a sign for the passive resistance model. Show
// failed attempts separately, including rollback of local gap repairs.
pub(super) fn brief(row: &Value) -> Value {
    let mut result = json!({"status":row["status"], "connected":row["fanout"]["connected"], "error":row["error"]});
    let r = &row["repair"];
    if r.is_object() {
        let cuts = r["final"]["cuts"].as_array();
        result["repair"] = json!({
            "entry":r["entry"]["selected"],
            "ground_bonds":r["review"]["ground_bonds"].as_array().map(Vec::len),
            "cut_grids":cuts.map(|v| v.iter().filter(|x| x["proved"] == true).count()),
            "held":r["seams"]["held"].as_array().map(Vec::len),
            "pockets":r["pockets"]["resolved"],
            "rollback":r["diagonal"]["reason"],
            "rejected":r["rejected"],
        });
    }
    result
}

// Preserve the initial DFT answer even if local power repair fails.
// Every candidate requires new DFT, terminal, top-path and rail proofs.
fn improve(src: &Value, trial: &Value, row: &Value, log: &mut Value) -> Res<()> {
    let lib = crate::hdi::library()?;
    let first = &row["access"];
    let board = Board::compile(parse(&first["board"])?, &lib)?;
    let orig: Vec<Run> = parse(&first["routes"])?;
    let audit = &src["supply_audit"];
    let banks = &trial["power_banks"];
    let bypass = links(trial)?;
    let mut direct = bypass.clone();
    direct.extend(bonds(&board, trial)?);
    let rules = json!(direct);
    let (updated, trace) = feed::bank_search(&board, &orig, &rules, audit, banks)?;
    log["entry"] = trace;
    let mut runs = if updated.is_empty() { orig } else { updated };
    log["seams"] = seams::repair(&board, &mut runs, &rules)?;
    log["pockets"] = pocket::repair(&board, &mut runs, &rules)?;
    log["diagonal"] = pocket::diagonal::repair(&board, &mut runs, &rules)?;
    let (bridged, trace) = copper_bridge::explore(&board, &runs, &rules, true)?;
    log["balance"] = trace;
    let wanted: Set<String> = parse(&src["board"]["probes"])?;
    let access = dft::run(
        &json!({"op":"power_access","board":board.d,"routes":bridged,"nets":wanted,
         "fixture":src["fixture"],"repair":false,"detail":true}),
        None,
    )?;
    log["access"] = access;
    let final_deck = &log["access"];
    require(
        final_deck["ok"] == true
            && final_deck["key"] == board.key
            && final_deck["fixture"] == src["fixture"]
            && final_deck["routes"] == json!(bridged),
        "bank modified access",
    )?;
    log["review"] = check(trial, final_deck, &lib, &json!(bypass), &wanted)?;
    let proof = feed::bank_grid(&board, &bridged, audit, banks)?;
    require(
        proof["route_sha256"] == log["review"]["routes_sha256"],
        "bank route digest",
    )?;
    log["final"] = proof;
    Ok(())
}

#[cfg(test)]
mod tests {
    #[test]
    fn no_claim_after_rollback() {
        let mut r =
            json!({"repair":{"rejected":"E_FIT missed access","diagonal":{"reason":"budget"}}});
        let v = brief(&r);
        assert_eq!(v["repair"]["rejected"], "E_FIT missed access");
        assert_eq!(v["repair"]["rollback"], "budget");
        assert!(v["repair"]["cut_grids"].is_null());
        r["repair"]["final"] = json!({"cuts":[{"proved":true},{"proved":false}]});
        assert_eq!(brief(&r)["repair"]["cut_grids"], 1);
    }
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
