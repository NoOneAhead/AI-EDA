//! Physical projection of a synthesized, mux-checked MCU design.
use super::*;
use assembly::{Assembly, Assignment, Book, number, text};
mod balance;
mod bind;
pub(super) mod bypass;
pub(in crate::hdi) use bind::{adapt as catalog_part, book as catalog_book};
mod claims;
mod clearance;
pub(in crate::hdi) mod compose;
pub(super) mod control_route;
pub(super) mod copper_bridge;
pub(in crate::hdi) mod diff_match;
mod dominator;
mod electrical;
pub(in crate::hdi) const SCREEN_PITCH_UM: i32 = 500;
mod feed;
pub(super) mod inner_mesh;
pub(super) mod mixed;
mod strap;
pub(super) mod thermal_repair;
pub(super) use electrical::check_rail;
pub(super) mod fanout;
pub(super) mod heat_branch;
pub(super) mod slot_guard;
pub(super) use fanout::check_links;
mod physical;
mod pocket;
pub(super) mod project;
pub(super) mod seams;
pub(super) use seams::fill;
mod smt_headers;
pub(super) mod supply;
use bind::Circuit;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    source: Value,
    stage: Option<String>,
    claims: Option<Vec<claims::Claim>>,
    #[serde(default)]
    detail: bool,
}

pub(super) fn extra_loads(source: &Value, ma: &[f64]) -> Res<Vec<Value>> {
    let old = crate::design::mcu_brief::module(source)?;
    require(old["ok"] == true, "controller upper load source")?;
    let c = bind::bind(&old["design"]["trace"], &library()?)?;
    let nominal = number(&old["intent"], "core_ma")?;
    ma.iter()
        .map(|x| {
            require(*x > nominal, "additional current must exceed nominal")?;
            electrical::condition(&c, &old, 1, true, *x)
        })
        .collect()
}

pub(super) fn run(q: &Value, out: Option<&Path>) -> V {
    let r: Request = parse(q)?;
    let mut source = r.source;
    let stage = r.stage.as_deref().unwrap_or("review");
    require(
        r.op == "mcu_carrier"
            && source["op"] == "mcu_brief"
            && source["board"]["layers"] == 4
            && matches!(stage, "review" | "netlist" | "place")
            && (out.is_none() || stage == "review"),
        "carrier mode or layers",
    )?;
    source["detail"] = json!(true);
    let old = crate::design::mcu_brief::run(&source, None)?;
    if old["ok"] != true {
        return Ok(json!({"ok":false,"status":"upstream_failed","source":source,"upstream":old}));
    }
    if let Some(contract) = r.claims {
        require(
            out.is_none() && stage == "review",
            "port review is analysis only",
        )?;
        let mut answer = project(&source, &old, stage, true, None)?;
        answer["replay"]["claims"] = json!(contract);
        if answer["review"]["candidate"]["key"].is_string() {
            let assessment = claims::assess(&answer, &old["intent"], &contract)?;
            let pass = assessment["ok"] == true;
            if !pass {
                answer["ok"] = json!(false);
                answer["status"] = json!("port_contract_failed");
            }
            if r.detail {
                answer["port_review"] = assessment;
            } else {
                answer["port_review"] = json!({"ok":pass,"failures":assessment["failures"],"remaining_peak_ma":assessment["remaining_peak_ma"]});
            }
        }
        if !r.detail
            && let Some(obj) = answer.as_object_mut()
        {
            obj.remove("design");
            obj.remove("review");
        }
        return Ok(answer);
    }
    project(&source, &old, stage, r.detail, out)
}

pub(super) fn recover(source: &Value, old: &Value, detail: bool) -> V {
    if old["ok"] != true {
        return Ok(json!({"ok":false,"status":"upstream_failed","accepted":false}));
    }
    project(source, old, "review", detail, None)
}

// Geometry is frozen before electrical scoring. A failed net raises its
// priority for the next complete search; all wire dimensions are unchanged.
fn layout(t: &Value, c: &Circuit, plan: &Value, lib: &Value, review: bool) -> V {
    layout_policy(
        t,
        c,
        plan,
        lib,
        if review { Layout::Route } else { Layout::Place },
        &Set::new(),
    )
}
// A bypass land cut off by its own supply leg can be recovered by
// rotating the two-terminal body. Use the actual pad map, and repeat
// the board, proximity and routing checks on every changed orientation.
fn turn_blocked(b: &Board, c: &Circuit, missed: &Value, lib: &Value) -> Option<(Deck, Value)> {
    for failure in missed.as_array()? {
        let Some(pin) = failure["from"].as_str() else {
            continue;
        };
        let Some((id, _)) = pin.split_once('.') else {
            continue;
        };
        let Some((cap, lead, radius, _)) = c
            .bypass
            .iter()
            .find(|v| v.0.split_once('.').is_some_and(|(name, _)| name == id))
        else {
            continue;
        };
        let mut deck = b.d.clone();
        let Some(body) = deck.parts.iter_mut().find(|p| p.id == id) else {
            continue;
        };
        if body.bind.len() != 2
            || deck.rules.fixed.contains(id)
            || body.bind.values().any(|k| deck.locked.contains(k))
        {
            continue;
        }
        let before = body.rot;
        body.rot = (body.rot + 180) % 360;
        let after = body.rot;
        if deck
            .rules
            .rotation
            .get(id)
            .is_some_and(|v| !v.contains(&after))
        {
            continue;
        }
        let Ok(candidate) = Board::compile(deck, lib) else {
            continue;
        };
        if arrange::verify(&candidate).is_err() {
            continue;
        }
        let distance = |board: &Board| {
            let site = |key: &str| board.pins.iter().find(|p| p.id == key).map(|p| p.at);
            Some(site(cap)?.d2(site(lead)?))
        };
        let old = distance(b)?;
        let new = distance(&candidate)?;
        if new < old && new <= i64::from(*radius).pow(2) {
            return Some((
                candidate.d,
                json!({"part":id,"from":before,"to":after,"blocked":pin,"before_um2":old,"after_um2":new}),
            ));
        }
    }
    None
}
#[derive(Clone, Copy, PartialEq, Eq)]
enum Layout {
    Place,
    Route,
    Project,
    Surface,
}

fn layout_policy(
    t: &Value,
    c: &Circuit,
    plan: &Value,
    lib: &Value,
    mode: Layout,
    priority: &Set<String>,
) -> V {
    let diversify = matches!(mode, Layout::Project | Layout::Surface);
    let mut history = vec![];
    let mut best = None;
    let mut score = usize::MAX;
    let beam = plan["placement"]["beam"]
        .as_u64()
        .ok_or("E_AUTO placement beam")?;
    // Cost truncation clusters equivalent rotations. A narrower beam can
    // preserve a different prefix when the next constrained group is added.
    // Keep both original trials and expose every additional search.
    let mut trials = vec![(150, 5500, beam), (300, 7000, beam)];
    if diversify && beam > 1 {
        trials.extend([(150, 5500, beam / 2), (200, 5500, beam)]);
    }
    for (step, spacing, width) in trials {
        let mut q = plan.clone();
        q["placement"]["beam"] = json!(width);
        q["placement"]["step"] = json!(step);
        let placed = arrange::arrange(&q).and_then(|p| {
            let b = Board::compile(parse(&p["board"])?, lib)?;
            let first = physical::align(t, c, &b, step, spacing);
            if let Err(ref why) = first && diversify {
                let other = if spacing == 5500 {7000} else {5500};
                history.push(json!({"step":step,"beam":width,"stage":"alignment","outward_um":spacing,"error":why}));
                return physical::align(t,c,&b,step,other);
            }
            first
        });
        let mut p = match placed {
            Ok(v) => v,
            Err(e) => {
                history.push(json!({"step":step,"beam":width,"stage":"placement","error":e}));
                continue;
            }
        };
        if mode == Layout::Place {
            return Ok(
                json!({"ok":true,"board":p["board"],"alignment":p["alignment"],"history":history}),
            );
        }
        let mut substitution = Value::Null;
        if mode == Layout::Surface {
            let b = Board::compile(parse(&p["board"])?, lib)?;
            let next = smt_headers::propose(&b, &json!(c.bypass), &Value::Null, &Value::Null, lib)?;
            if next["ok"] != true {
                history.push(
                    json!({"stage":"surface_placement","step":step,"beam":width,"reason":next}),
                );
                continue;
            }
            // Validate all aliases before spending any work on the router.
            smt_headers::rebind(c, &next)?;
            history.push(
                json!({"stage":"surface_placement","step":step,"beam":width,"before":b.key,
                "after":next["key"],"moves":next["moves"],"search":next["search"]}),
            );
            p["board"] = next["board"].clone();
            substitution = next;
        }
        let mut last = vec![];
        for attempt in 0..4 {
            let b = Board::compile(parse(&p["board"])?, lib)?;
            let mut trial = match fanout::ordered(&b, &c.bypass, false, priority) {
                Ok(r) => r,
                Err(e) => {
                    history.push(json!({"step":step,"beam":width,"stage":"route","attempt":attempt,"error":e}));
                    break;
                }
            };
            if trial["reserved"].as_array().is_some_and(|a| !a.is_empty()) {
                history.push(json!({"stage":"reserve_supply","reserved":trial["reserved"],"open":trial["open"],"expanded":trial["expanded"]}));
                if trial["ok"] != true {
                    trial = fanout::solve(&b, &c.bypass, false)?;
                }
            }
            let missed: Vec<String> = parse(&trial["open"])?;
            history.push(json!({"step":step,"beam":width,"alignment":p["alignment"],"attempt":attempt,
                "board":b.key,"connected":trial["connected"],"failed":trial["missed"],
                "priority":b.d.rules.priority,"open":missed,"expanded":trial["expanded"],"ok":trial["ok"]}));
            if diversify
                && attempt < 3
                && trial["ok"] != true
                && let Some((deck, change)) = turn_blocked(&b, c, &trial["missed"], lib)
            {
                history.push(json!({"stage":"rotate_bypass","change":change}));
                p["board"] = json!(deck);
                last.clear();
                continue;
            }
            if missed.len() < score || trial["ok"] == true {
                score = missed.len();
                trial["board"] = json!(b.d);
                trial["key"] = json!(b.key);
                trial["alignment"] = p["alignment"].clone();
                if trial["ok"] == true {
                    trial["history"] = json!(history);
                    if mode == Layout::Surface {
                        trial["substitution"] = substitution;
                    }
                    return Ok(trial);
                }
                best = Some(trial);
            }
            if missed.is_empty() || last == missed {
                break;
            }
            for net in &missed {
                p["board"]["rules"]["priority"][net] = json!(5 + attempt);
            }
            last = missed;
        }
    }
    let mut answer = best.unwrap_or_else(|| json!({"ok":false,"status":"unplaced"}));
    answer["history"] = json!(history);
    Ok(answer)
}

fn project(source: &Value, old: &Value, stage: &str, detail: bool, out: Option<&Path>) -> V {
    let t = &old["design"]["trace"];
    let r = &old["intent"];
    require(
        r["board"]["layers"] == 4,
        "carrier projection requires four layers",
    )?;
    let lib = library()?;
    let c = bind::bind(t, &lib)?;
    let plan = physical::plan(t, &c, r)?;
    let electrical = electrical::screen(&c, old)?;
    let mut d = json!({"ok":false,"acceptance":"unknown","qualified":false,"measured":false,
        "parts":c.a.parts.len(),"nets":c.a.nets.len(),"changes":c.moves,"electrical":electrical,
        "mux":t["mux"],"headers":t["headers"],"terminal_map":c.map,"roles":c.roles,"bypass":c.bypass,
        "schematic":{"bom":c.a.bom,"nets":c.a.nets,"nc":c.a.nc},"request":plan,"source":source});
    let mut z = json!({"status":stage,"ok":true,"stage":stage,"source":source,"baseline_sha256":old["sha256"],
       "replay":{"op":"mcu_carrier","source":source,"stage":stage,"detail":true},
       "parts":c.a.parts.len(),"nets":c.a.nets.len(),"accepted":false,"qualified":false,"measured":false,"production":false});
    if stage != "netlist" {
        let solution = layout(t, &c, &plan, &lib, stage == "review")?;
        z["ok"] = solution["ok"].clone();
        z["attempts"] = json!(solution["history"].as_array().map(Vec::len));
        if solution["board"].is_object() {
            let b = Board::compile(parse(&solution["board"])?, &lib)?;
            d["terminals"] = fabrication::terminals(&d["schematic"], &b)?;
            d["key"] = json!(b.key);
            z["key"] = d["key"].clone();
        }
        d["solution"] = solution;
        if z["ok"] != true {
            z["status"] = json!("routing_or_placement_failed");
            z["open"] = d["solution"]["open"].clone();
        } else if stage == "review" {
            let s = &d["solution"];
            let access = dft::run(
                &json!({"op":"power_access","board":s["board"],"routes":s["routes"],"repair":true,"detail":true}),
                None,
            )?;
            let board = Board::compile(parse(&access["board"])?, &lib)?;
            let runs: Vec<Run> = parse(&access["routes"])?;
            require(board.verify(&runs)?.is_empty(), "carrier cold connectivity")?;
            fabrication::terminals(&d["schematic"], &board)?;
            let mut screens = vec![];
            let core = number(r, "core_ma")?;
            for (idx, tight) in [(0, false), (1, false), (1, true)] {
                let cond = electrical::condition(&c, old, idx, tight, core)?;
                let solved = physics::rail::audit(&board, &runs, &json!({"conditions":cond}))?;
                screens.push(electrical::evaluate(&c, r, cond, solved)?);
            }
            d["power_cases"] = json!(screens);
            d["regulation"] = json!({"rail_v":r["rail_v"],"output_tolerance":r["output_tolerance"],
                "limits":electrical["ldo"]["limits"]});
            d["recommended_conditions"] = screens[2]["conditions"].clone();
            let feasible = electrical["nominal_screen"] == true
                && screens.iter().all(|v| v["ok"] == true)
                && access["ok"] == true;
            d["ok"] = json!(feasible);
            d["status"] = json!(if feasible {
                "conditional"
            } else {
                "screen_failed"
            });
            let mut review = fabrication::run(
                &json!({"op":"fabrication_review","design":d,"repair":true,"detail":true}),
                out,
            )?;
            require(
                review["candidate"]["key"] == access["key"]
                    && review["candidate"]["routes"] == access["routes"],
                "carrier DFT replay mismatch",
            )?;
            z["ok"] = json!(feasible && review["ok"] == true);
            z["status"] = json!(if z["ok"] == true {
                "conditional"
            } else {
                "screen_failed"
            });
            z["access"] = review["access"].clone();
            z["artifact"] = review["artifact"].clone();
            z["dft_key"] = access["key"].clone();
            z["rise_k"] = review["power"]["max_rise_k"].clone();
            z["rise_ns"] = electrical["i2c"]["rise_ns"].clone();
            z["holds"] = json!([
                "core_and_loaded_regulator",
                "clock_tolerance_startup_and_drive",
                "switch_current",
                "assembly_and_physical_test"
            ]);
            if detail {
                z["review"] = review.take();
            }
        }
    }
    if detail {
        z["design"] = d;
    }
    Ok(z)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn missing_edge_keeps_serialized_board_rules() {
        let rules: rules::Rules = parse(&json!({})).unwrap();
        assert_eq!(rules.copper_edge(), 300);
        assert!(rules.empty());
        assert!(json!(rules).get("edge_um").is_none());
        for (inset, valid) in [
            (299, false),
            (300, true),
            (400, true),
            (5000, true),
            (5001, false),
        ] {
            let rules: rules::Rules = parse(&json!({"edge_um":inset})).unwrap();
            assert_eq!(rules.edge_valid(Pt(40000, 30000)), valid);
            assert!(!rules.empty());
            assert!(!rules.edge_valid(Pt(2 * inset, 20000)));
        }
    }

    #[test]
    fn reject_carrier_answer_injection_before_compilation() {
        let mut q =
            json!({"op":"mcu_carrier","source":{"op":"mcu_brief","board":{"layers":4}},"board":{}});
        assert!(run(&q, None).is_err());
        q.as_object_mut().unwrap().remove("board");
        q["source"]["board"]["layers"] = json!(2);
        assert!(run(&q, None).is_err());
    }
}
