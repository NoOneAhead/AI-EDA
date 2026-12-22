//! Bounded, immutable projections of a blocked module solve. Never retain
//! artwork, history, raw routes or a write path in this session record.
use super::*;

const MAX_NETS: usize = 16;
const MAX_REPLY: usize = 32_768;

#[derive(Serialize, Deserialize)]
#[serde(tag = "view", rename_all = "snake_case", deny_unknown_fields)]
pub(super) enum View {
    Ports {
        #[serde(default, skip_serializing_if = "Option::is_none")]
        nets: Option<Vec<String>>,
    },
    Power {},
}

impl View {
    pub(super) fn validate(&self) -> Res<()> {
        if let Self::Ports { nets: Some(nets) } = self {
            require(
                (1..=MAX_NETS).contains(&nets.len())
                    && nets.iter().all(|n| !n.is_empty() && n.len() <= 128)
                    && nets.iter().collect::<Set<_>>().len() == nets.len(),
                "diagnostic net selection",
            )?;
        }
        Ok(())
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Read {
    op: String,
    diagnostic_sha256: String,
    diagnostic: View,
}

type Pads = Map<String, Map<String, (Pt, usize)>>;

pub(super) struct Snapshot {
    digest: String,
    board: String,
    unit: Value,
    roles: Map<String, Value>,
    pads: Pads,
    cases: Vec<Value>,
}

impl Snapshot {
    fn capture(full: &Value) -> Res<Self> {
        let d = &full["design"];
        let review = &full["review"];
        let candidate = &review["candidate"];
        if !candidate["board"].is_object() {
            return Err("no physical candidate for pad or power diagnostics".into());
        }
        let b = Board::compile(parse(&candidate["board"])?, &library()?)?;
        require(
            candidate["key"] == b.key
                && review["board"] == b.key
                && full["source_sha256"].is_string()
                && candidate["routes"].is_array(),
            "diagnostic board mismatch",
        )?;
        let mut pads = Pads::new();
        for p in b.pins {
            if !p.net.is_empty() {
                pads.entry(p.net).or_default().insert(p.id, (p.at, p.l));
            }
        }
        let unit = d["port"]["unit"].clone();
        let roles: Map<String, Value> = if full["engine"] == "module_assembly" {
            Map::new()
        } else {
            parse(&d["port"]["roles"])?
        };
        for port in roles.values() {
            require(
                pads.get(port["net"].as_str().unwrap_or_default())
                    .is_some_and(|row| {
                        row.contains_key(port["terminal"].as_str().unwrap_or_default())
                    }),
                "diagnostic port mismatch",
            )?;
        }
        let mut cases = vec![];
        if let Some(rows) = review["power"]["cases"].as_array() {
            let screened =
                full["engine"] == "module_assembly" && review["power"]["rail_screen"].is_object();
            let source = if screened {
                rows
            } else {
                d["mixed_cases"]["cases"]
                    .as_array()
                    .ok_or("E_PACKAGE missing conditions")?
            };
            require(source.len() == rows.len(), "diagnostic case count")?;
            for (index, (row, case)) in rows.iter().zip(source).enumerate() {
                require(row["index"] == index, "diagnostic case order")?;
                let c = &case["conditions"];
                let mut status = json!({"index":index,
                    "ambient_c":c["ambient_c"],"limit_k":c["max_rise_c"],
                    "rise_k":row["rise_k"],"status":row["status"],
                    "hotspot":row["solved"]["hotspot"]});
                if screened {
                    require(
                        c["pitch_um"].is_number()
                            && c["h_w_m2k"].is_number()
                            && row["ok"].is_boolean(),
                        "diagnostic grid conditions",
                    )?;
                    for key in ["pitch_um", "h_w_m2k"] {
                        status[key] = c[key].clone();
                    }
                    for key in ["ok", "converged", "headroom_mv", "drop_margin_mv"] {
                        status[key] = row[key].clone();
                    }
                } else {
                    status["channel"] = case["channel"].clone();
                    status["ok"] = row["combined"]["ok"].clone();
                }
                cases.push(status);
            }
        }
        // A board key alone does not bind copper, the request, or the load cases.
        let mut identity = json!([
            full["source_sha256"],
            b.key,
            hash(&candidate["routes"].to_string()),
            full["holds"],
            full["open"],
            unit,
            roles,
            pads,
            cases
        ]);
        // Equal copper can fail for different fixture targets. Bind access
        // provenance without retaining a copy of the whole search history.
        if candidate["status"] == "missing_access" {
            let contact = json!([
                candidate["fixture"],
                candidate["missing"],
                candidate["blocked"],
                candidate["checks"],
                candidate["budget"],
                candidate["search_reserve_um"]
            ]);
            identity
                .as_array_mut()
                .unwrap()
                .push(json!(hash(&contact.to_string())));
        }
        let identity = identity.to_string();
        require(identity.len() <= 262_144, "diagnostic snapshot limit")?;
        Ok(Self {
            digest: hash(&identity),
            board: b.key,
            unit,
            roles,
            pads,
            cases,
        })
    }

    fn project(&self, view: &View) -> V {
        view.validate()?;
        let mut v = json!({"diagnostic_sha256":self.digest,"board":self.board});
        match view {
            View::Ports { nets } => {
                let selected: Set<&str> = match nets {
                    Some(list) => list.iter().map(String::as_str).collect(),
                    None if self.roles.is_empty() => self
                        .pads
                        .keys()
                        .take(MAX_NETS)
                        .map(String::as_str)
                        .collect(),
                    None => self
                        .roles
                        .values()
                        .filter_map(|p| p["net"].as_str())
                        .collect(),
                };
                require(
                    (1..=MAX_NETS).contains(&selected.len()),
                    "diagnostic net count",
                )?;
                let mut pads = Map::new();
                for &net in &selected {
                    pads.insert(
                        net,
                        self.pads
                            .get(net)
                            .ok_or("E_PACKAGE unknown diagnostic net")?,
                    );
                }
                let roles: Map<_, _> = self
                    .roles
                    .iter()
                    .filter(|(_, p)| p["net"].as_str().is_some_and(|n| selected.contains(n)))
                    .collect();
                v["view"] = json!("ports");
                v["unit"] = self.unit.clone();
                v["roles"] = json!(roles);
                v["pads_um_layer"] = json!(pads);
            }
            View::Power {} => {
                require(!self.cases.is_empty(), "no solved diagnostic cases")?;
                v["view"] = json!("power");
                v["cases"] = json!(self.cases);
            }
        }
        require(v.to_string().len() <= MAX_REPLY, "diagnostic reply limit")?;
        Ok(v)
    }

    pub(super) fn read(&self, q: &Value) -> V {
        let r: Read = parse(q)?;
        require(r.op == "project_read", "stale diagnostic")?;
        self.report(&r.diagnostic_sha256, &r.diagnostic)
    }

    pub(super) fn report(&self, digest: &str, view: &View) -> V {
        require(digest == self.digest, "stale diagnostic")?;
        Ok(
            json!({"ok":true,"status":"diagnostic","project_status":"blocked",
            "written":false,"artifacts":[],"independent_review":"UNKNOWN","risk":"design_blocked",
            "production":false,"qualified":false,"measured":false,
            "diagnostic":self.project(view)?}),
        )
    }
}

// With no placed board there are no pad coordinates to inspect. Show a
// bounded summary only if every recorded pass actually failed at placement.
fn placement_only(full: &Value) -> Option<Value> {
    let mut first = None;
    let mut passes = 0;
    for attempt in full["earlier_attempts"].as_array()? {
        let history = attempt["history"].as_array()?;
        if history.is_empty() || attempt["ok"] != false || !attempt["connected"].is_null() {
            return None;
        }
        for pass in history {
            if pass["stage"] != "placement" {
                return None;
            }
            let error = pass["error"].as_str()?;
            first.get_or_insert(error);
            passes += 1;
        }
    }
    Some(
        json!({"first_error":first?.chars().take(240).collect::<String>(), "failed_passes":passes}),
    )
}

pub(super) fn attach(
    full: &Value,
    requested: Option<&View>,
    slot: Option<&mut readonly::Slot>,
    blocked: &mut Value,
) -> Res<()> {
    let snapshot = match Snapshot::capture(full) {
        Ok(v) => v,
        Err(reason) => {
            // Absence of a bound candidate must never turn a refusal into a success.
            if let Some(slot) = slot {
                slot.failure = None;
            }
            if let Some(info) = placement_only(full) {
                blocked["placement"] = info;
                blocked["next"]["check"] = json!(
                    "Inspect the first failing part, its near limits and allowed placement window. Check bank order, setbacks and outline clearance."
                );
            }
            blocked["diagnostic_unavailable"] = json!(reason);
            return Ok(());
        }
    };
    // Connect the next read to the actual blocking nets, even when a
    // solved thermal case is also available on the incomplete candidate.
    let access = &full["review"]["candidate"];
    let mut targets = vec![];
    // Both mixed and module assemblies share the same fixture search.
    if access["status"] == "missing_access" || full["engine"] == "module_assembly" {
        let pending = if access["status"] == "missing_access" {
            if let Some(names) = access["missing"].as_array() {
                let reasons: Map<_, _> = names
                    .iter()
                    .filter_map(Value::as_str)
                    .take(MAX_NETS)
                    .map(|k| (k, &access["blocked"][k]))
                    .collect();
                blocked["access"] = json!({"missing":names.len(),"reasons":reasons,
                    "checks":access["checks"],"budget":access["budget"],"face":access["fixture"]["face"],
                    "reserve_um":access["search_reserve_um"]});
                blocked["hint"] = json!(
                    "Inspect missing test contacts. Change the placement or outline while preserving fixture tolerances."
                );
                if full["design"]["source"].get("access").is_some() {
                    let audit = &full["design"]["access_recovery"];
                    if audit.is_object() {
                        blocked["access"]["repositioned"] = audit["adopted"].clone();
                        if let Some(reason) = audit.get("reason") {
                            blocked["access"]["retry_error"] = reason.clone();
                        } else {
                            blocked["access"]["retry_checks"] = audit["next_checks"].clone();
                            blocked["access"]["retry_missing"] = audit["next_missing"].clone();
                        }
                    }
                    blocked["hint"] = json!(
                        "Read the blocked ports. Keep the fixture limits and move the endpoints, change the outline or add a connected test terminal."
                    );
                }
            }
            &access["missing"]
        } else {
            &full["open"]
        };
        let d = &full["design"];
        let stopped = d["candidates"]
            .as_array()
            .and_then(|rows| rows.iter().rev().find(|row| row["key"] == d["key"]))
            .and_then(|row| row.get("blocked_bypass"));
        if access["status"] == "input_open"
            && d["status"] == "routing_failed"
            && let Some(link) = stopped
            && let Some(net) = link["net"]
                .as_str()
                .filter(|&k| snapshot.pads.contains_key(k))
        {
            blocked["bypass"] = link.clone();
            blocked["hint"] = json!(
                "Inspect the indicated bypass pads and their escape. Increase size_mm or change the package while preserving centre and copper-path limits."
            );
            targets.push(net.to_owned());
        } else if let Some(nets) = pending.as_array() {
            targets = nets
                .iter()
                .filter_map(Value::as_str)
                .filter(|&k| snapshot.pads.contains_key(k))
                .take(MAX_NETS)
                .map(String::from)
                .collect();
        }
    }
    let selected = View::Ports {
        nets: Some(targets),
    };
    let default = if snapshot.project(&selected).is_ok() {
        selected
    } else if snapshot.cases.is_empty() {
        View::Ports { nets: None }
    } else {
        View::Power {}
    };
    if let Some(view) = requested {
        blocked["diagnostic"] = snapshot.project(view)?;
    }
    if let Some(slot) = slot {
        blocked["next"] = json!({"op":"project_read","diagnostic_sha256":snapshot.digest,
            "diagnostic":default});
        slot.failure = Some(snapshot);
    } else if requested.is_none() {
        blocked["next"] = json!({"retry_patch":{"diagnostic":default}});
    }
    Ok(())
}

#[cfg(test)]
mod tests;

#[cfg(test)]
mod no_candidate_tests {
    use super::*;

    #[test]
    fn show_only_unambiguous_placement_failures() {
        let pass = json!({"stage":"placement","error":"no usable sites"});
        let mut full = json!({"earlier_attempts":[{"connected":null, "ok":false,
            "history":[pass,pass]}]});
        let row = placement_only(&full).unwrap();
        assert_eq!(row["first_error"], "no usable sites");
        assert_eq!(row["failed_passes"], 2);
        full["earlier_attempts"][0]["history"][1]["stage"] = json!("route");
        assert!(placement_only(&full).is_none());
        full["earlier_attempts"][0]["history"] = json!([]);
        assert!(placement_only(&full).is_none());
    }
}
