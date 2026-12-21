//! Probe stack variants on the same XY copper, with all spacing and
//! connectivity checks repeated. No title, IDs or coordinates are inputs.
use super::*;

fn envelope(q: &Request) -> Value {
    let limits = |z: f64| {
        let margin = z * q.tolerance;
        [z - margin, z + margin]
    };
    let u = limits(q.usb_ohm);
    let e = limits(q.ether_ohm);
    json!({"full_trunk":true,"basis":"Uncalibrated correlated material and etch sensitivity. Timing guardrails only.",
        "corners":[{"er":4.1,"dielectric_scale":1.0,"etch_um":0,"mesh_um":3.25},
            {"er":4.25,"dielectric_scale":0.96,"etch_um":-1,"mesh_um":3.25},
            {"er":3.95,"dielectric_scale":1.04,"etch_um":1,"mesh_um":3.25}],
        "min_ohm":e[0].min(u[0]),"max_ohm":e[1].max(u[1]),"max_delay_ps":1000,"max_skew_ps":50,
        "pair_ohm":{"DP":u,"TX_P":e,"RX_P":e}})
}

pub(super) fn bounds(v: &Value) -> Res<([f64; 2], Value)> {
    let mut violation = [0_f64; 2];
    let mut rows = vec![];
    for p in v["pairs"].as_array().ok_or("E_LINK missing pairs")? {
        let [lo, hi] = parse::<[f64; 2]>(&p["range_ohm"])?;
        let mut a = f64::INFINITY;
        let mut b = 0_f64;
        for c in p["corners"].as_array().ok_or("E_LINK no corners")? {
            let [x, y] = parse::<[f64; 2]>(&c["full_trunk"]["diff_range_ohm"])?;
            a = a.min(x);
            b = b.max(y);
        }
        violation[0] = violation[0].max(1. - a / lo);
        violation[1] = violation[1].max(b / hi - 1.);
        rows.push(json!({"nets":p["nets"],"limit":p["range_ohm"],"ohm":[a,b]}));
    }
    require(!rows.is_empty(), "no stacks")?;
    Ok((violation, json!(rows)))
}

fn pair_limits(q: &Request, board: &Value) -> V {
    let mut link = envelope(q);
    for pair in board["coupled"]
        .as_array()
        .ok_or("E_LINK missing pair rules")?
    {
        if let Some(line @ ("MT_P" | "MR_P")) = pair["nets"][0].as_str() {
            require(pair["transitions"] == 0, "E_LINK cable via")?;
            link["pair_ohm"][line] = link["pair_ohm"]["TX_P"].clone();
        }
    }
    Ok(link)
}

/// Screen the narrow isolated launch and the closely coupled trunk before
/// committing space. Leave an infeasible pitch for the full inverse solver.
pub(super) fn size_pairs(q: &Request, board: &mut Value) -> V {
    let link = pair_limits(q, board)?;
    let mut cache = crate::physics::Cache::default();
    let height: f64 = parse(&board["dielectric"][0])?;
    let base: i32 = parse(&board["line"])?;
    let gap: i32 = parse(&board["gap"])?;
    let mut log = vec![];
    let specs: Vec<pair::Pair> = parse(&board["coupled"])?;
    for pair in specs {
        let k = &pair.nets[0];
        let [low, high]: [f64; 2] = parse(&link["pair_ohm"][k])?;
        let guard = (high - low) * 0.05;
        let mut trials = vec![];
        let mut chosen = base;
        let last = (base + base / 2).min(pair.pitch - gap);
        for width in (base..=last).step_by(2) {
            let mut z = [0.; 2];
            for (i, ci) in [1, 2].into_iter().enumerate() {
                let corner = &link["corners"][ci];
                let w = width - 2 * parse::<i32>(&corner["etch_um"])?;
                let mut req = json!({"op":"impedance","er":corner["er"],"level":3,
                    "mesh_um":corner["mesh_um"],"copper_um":board["copper"][0],
                    "height_um":height*parse::<f64>(&corner["dielectric_scale"])?,"width_um":w});
                if i == 0 {
                    req["gap_um"] = json!(pair.pitch - w);
                }
                let answer = cache.request(None, &req)?;
                z[i] = if i == 0 {
                    parse(&answer["metrics"]["diff_ohm"])?
                } else {
                    2. * parse::<f64>(&answer["metrics"]["z_ohm"])?
                };
            }
            trials.push(json!({"width_um":width,"ohm":z}));
            if z[0] < low + guard {
                break;
            }
            if z[1] <= high - guard {
                chosen = width;
                break;
            }
        }
        if chosen != base {
            board["rules"]["pair_width_um"][k] = json!(chosen);
        }
        log.push(json!({"net":k,"guard_ohm":guard,"trials":trials,"selected_um":chosen}));
    }
    Ok(json!(log))
}

fn compare(d: &mut Value, q: &Request, request: Value, v: Value) -> Res<()> {
    let link = pair_limits(q, &request["board"])?;
    let stock = request["board"]["rules"]["ground_pour_pitch_um"].is_number();
    let mut best = None;
    let mut history = vec![];
    let base = parse::<[i32; 7]>(&request["board"]["dielectric"])?;
    let (mut low, mut high) = (base[0] * 4 / 5, base[0] * 6 / 5);
    let mut height = base[0];
    for _ in 0..5 {
        // Preserve board thickness, changing two outer prepregs and the core.
        let mut dielectric = base;
        dielectric[0] = height;
        dielectric[6] = height;
        dielectric[4] += base[0] + base[6] - 2 * height;
        let mut board = request["board"].clone();
        board["dielectric"] = json!(dielectric);
        let check = query(
            &json!({"op":"check","board":board,"routes":v["routes"],"link":link,"detail":true}),
            None,
        )?;
        require(
            check["geometry_drc"] == true && check["open"] == json!([]),
            "changed stack opens",
        )?;
        let ok = check["ok"] == true;
        let ([under, over], pairs) = bounds(&check["link"])?;
        let error = under.max(over);
        let row = json!({"height_um":height,"ok":ok,"max_violation_fraction":error,"ranges":pairs,
           "board_key":check["link"]["board_key"],"routes_sha256":check["link"]["routes_sha256"]});
        history.push(row.clone());
        let score = (!ok, error);
        if best.as_ref().is_none_or(|(old, _, _, _)| score < *old) {
            best = Some((score, row, board, check));
        }
        if stock || ok || error == 0. {
            break;
        }
        if under > over {
            low = height + 1;
        } else {
            high = height - 1;
        }
        if low > high {
            break;
        }
        height = (low + high) / 2;
    }
    let (_, mut selected, board, check) = best.ok_or("E_LINK no candidate")?;
    selected["connected"] = v["connected"].clone();
    selected["expanded"] = v["expanded"].clone();
    d["selected"] = selected;
    d["stacks"] = json!(history);
    d["routed"] = json!(true);
    d["link_ok"] = check["ok"].clone();
    if q.link_optimize {
        let mut opt = json!({"op":"link_optimize","board":request["board"],"routes":v["routes"],
                "link":link,"detail":q.detail});
        if stock {
            opt["options"] = json!({"stack":false});
        }
        d["optimization"] = query(&opt, None)?;
    }
    if q.detail {
        d["route_request"] = request;
        d["solution"] = v;
        d["audit"] = check;
        d["candidate"] = json!({"op":"check","board":board,"routes":d["solution"]["routes"],"detail":true,"link":link});
    }
    Ok(())
}

// Each routed variant gets a bounded probe trial on its own optimized
// copper. The allowance is shared across the existing routing strategies.
// Rolling unused work forward avoids spending it on open candidates.
fn access_trial(
    d: &mut Value,
    power: &Value,
    row: &mut Value,
    remaining: &mut usize,
    slots: usize,
) -> Res<bool> {
    let opt = &d["optimization"];
    if opt["ok"] != true {
        row["discarded"] = json!({"stage":"link","reason":opt["status"]});
        return Ok(false);
    }
    let chosen = &opt["candidate"];
    // Probe repair adds branches. Do not spend its separate allowance
    // trying to rescue a board whose input capacitor already lacks its
    // required top path. Check again after probe edits in finish().
    let b = Board::compile(parse(&chosen["board"])?, &library()?)?;
    let routes: Vec<Run> = parse(&chosen["routes"])?;
    if let Err(error) = hardware::input_paths(&b, &routes, power) {
        let Some(sites) = error.strip_prefix("E_CARRIER top bypass path ") else {
            return Err(error);
        };
        let (cap, lead) = sites.split_once(' ').ok_or("missing failed input pair")?;
        let net = &b
            .pins
            .iter()
            .find(|p| p.id == cap)
            .ok_or("missing failed input terminal")?
            .net;
        let run = routes
            .iter()
            .find(|r| &r.net == net)
            .ok_or("missing failed rail")?;
        require(
            opt["selected"]["key"] == b.key
                && opt["selected"]["routes"] == hash(&chosen["routes"].to_string()),
            "controller input path revision mismatch",
        )?;
        row["discarded"] = json!({"stage":"input_bypass","base_key":b.key,"routes":opt["selected"]["routes"],
            "run":run,"cap":cap,"lead":lead,"checks":0});
        return Ok(false);
    }
    let limit = *remaining / slots;
    require(limit > 0, "controller probe budget exhausted")?;
    let access = dft::run(
        &json!({"op":"power_access","board":chosen["board"],
        "routes":chosen["routes"],"link":chosen["link"],"detail":true,
        "repair":true,"allow_bend":true,"budget":limit,
        "fixture":{"drill_pressure":{"xy_each_um":50,"tool_plus_um":75}}}),
        None,
    )?;
    let used: usize = parse(&access["checks"])?;
    require(
        used <= limit
            && access["base_key"] == opt["selected"]["key"]
            && opt["selected"]["routes"] == hash(&chosen["routes"].to_string()),
        "controller trial budget or copper mismatch",
    )?;
    *remaining -= used;
    if access["ok"] != true {
        row["discarded"] = json!({"stage":"power_access","status":access["status"],
            "base_key":access["base_key"],"routes":opt["selected"]["routes"],
            "missing":access["missing"],"blocked":access["blocked"],
            "checks":used,"budget":limit});
        return Ok(false);
    }
    d["access_trial"] = access;
    Ok(true)
}

pub(super) fn search(input: &Value, q: &Request, project: bool) -> V {
    let mut request = input.clone();
    request["stage"] = json!("place");
    request["link_optimize"] = json!(false);
    request["detail"] = json!(true);
    if q.placement_policy.is_none() {
        request["placement_policy"] = json!("edge");
    }
    let mut d = run_mode(&request, project)?;
    let mut history = vec![];
    if d["placed"] == true {
        // The wide-span pass groups nearby fanout lengths before sorting.
        // Retain the original pass count and per-net and DFT budgets.
        let bin = if d.get("fine_stock").is_some() {
            12500
        } else {
            10000
        };
        let strategies = [("reserve", None), ("channel", None), ("channel", Some(bin))];
        let mut remaining = dft::DEFAULT_BUDGET;
        for (index, (mode, bin)) in strategies.into_iter().enumerate() {
            let mut r = json!({"op":"solve","solver":"mixed","board":d["placement"]["board"],"bus_prune":true,"bus_access":mode,"detail":true});
            if project {
                r["surface_taps"] = json!(true);
                r["surface_repair"] = json!(true);
            }
            if let Some(step) = bin {
                r["mixed_bin_um"] = json!(step)
            }
            let v = query(&r, None)?;
            history.push(json!({"mode":mode,"bin":bin,"ok":v["ok"],"expanded":v["expanded"],"connected":v["connected"],"open":v["open"]}));
            if v["ok"] == true {
                // Keep pre-placement evidence isolated from losing variants.
                let mut candidate = json!({});
                compare(&mut candidate, q, r, v)?;
                if project
                    && !access_trial(
                        &mut candidate,
                        &d["review"]["power"],
                        history.last_mut().unwrap(),
                        &mut remaining,
                        strategies.len() - index,
                    )?
                {
                    continue;
                }
                d.as_object_mut()
                    .unwrap()
                    .append(candidate.as_object_mut().unwrap());
                break;
            }
        }
    }
    d["trials"] = json!(history);
    let mut holds = vec![];
    if d["routed"] != true {
        if q.link_optimize {
            d["optimization"] = json!({"ok":false,"status":"incomplete_routes","qualified":false});
        }
        holds.push(
            if d["trials"]
                .as_array()
                .unwrap()
                .iter()
                .any(|r| r.get("discarded").is_some())
            {
                "link_or_access"
            } else {
                "routing"
            },
        )
    } else if d["link_ok"] != true {
        holds.push("differential_impedance_or_timing")
    }
    if d["adc"]["raw_nominal_ok"] != true {
        holds.push("adc_requires_scale_factor")
    }
    if d["adc"]["conditional_ok"] != true {
        holds.push("adc_error_or_sampling")
    }
    holds.extend(["power_thermal_and_emc", "independent_review_required"]);
    d["holds"] = json!(holds);
    d["ok"] = json!(false);
    d["status"] = json!("review_blocked");
    if !q.detail {
        for k in ["request", "schematic", "placement", "review"] {
            d.as_object_mut().unwrap().remove(k);
        }
    }
    Ok(d)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn whole_ohm_boundaries_survive_replay() {
        let q: Request =
            serde_json::from_str(include_str!("../../../examples/acceptance/integrated.json"))
                .unwrap();
        let result = envelope(&q);
        let replay: Value = serde_json::from_str(&result.to_string()).unwrap();
        assert_eq!(replay, result);
        for key in ["TX_P", "RX_P", "DP"] {
            let target = if key == "DP" { q.usb_ohm } else { q.ether_ohm };
            let [low, high] = parse::<[f64; 2]>(&result["pair_ohm"][key]).unwrap();
            assert_eq!(target - low, high - target);
            assert_eq!(high - target, target * q.tolerance);
        }
    }
    #[test]
    fn separate_limits_apply_to_every_segment_and_corner() {
        let p = |lo, hi, z| {
            json!({"range_ohm":[lo,hi],"corners":[
        {"full_trunk":{"diff_range_ohm":[92.,95.]}},{"full_trunk":{"diff_range_ohm":[z,z]}}]})
        };
        let (err, _) = bounds(&json!({"pairs":[p(81.,99.,105.),p(90.,110.,88.)]})).unwrap();
        assert!((err[0] - 2. / 90.).abs() < 1e-12);
        assert!((err[1] - 6. / 99.).abs() < 1e-12);
        assert!(bounds(&json!({"pairs":[]})).is_err());
    }
}
