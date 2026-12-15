//! Optional ordered-pair search. It has its own request and never issues
//! InstalledClock evidence or mutates the matched-pair selection path.
use super::*;
mod physical;
use physical::{Domain, Score};

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Stress {
    skew_pf: f64,
    mutual_max_pf: f64,
    assumed_gm_max_ms: f64,
    assumed_rf_min_ohm: f64,
}

const EXT: &str = include_str!("../../../library/timing/shunts.sha256");

fn extend(b: &mut Book) -> V {
    let root = crate::catalog::root()?;
    let read = |file: &str, expected: &str| -> V {
        let body =
            fs::read_to_string(root.join(file)).map_err(|e| format!("E_PAIR {file}: {e}"))?;
        require(
            expected.len() == 64 && hash(&body) == expected,
            "shunt source mismatch",
        )?;
        serde_json::from_str(&body).map_err(|e| format!("E_PAIR {file}: {e}"))
    };
    let registry = read("timing/shunts.json", EXT.trim())?;
    let rated = &registry["rated"];
    require(
        registry["schema"] == "ShuntExtension/1"
            && b.interfaces["synchronized"]["timing_sha256"] == rated["timing_sha256"],
        "shunt controller",
    )?;
    let base = read("mcu_carrier/parts.json", text(rated, "parent_sha256")?)?;
    let hse = read("hse/parts.json", text(rated, "hse_sha256")?)?;
    let extra = registry["parts"].as_object().ok_or("E_PAIR extension")?;
    require(!extra.is_empty() && extra.len() <= 16, "shunt catalog size")?;
    for (name, v) in extra {
        let card: Record = parse(v)?;
        require(
            !b.parts.contains_key(name)
                && card.source.ends_with(name)
                && v["source_sha256"].as_str().is_some_and(|s| s.len() == 64),
            "shunt card",
        )?;
        b.parts.insert(name.clone(), card);
        b.interfaces["contract"]["extra_caps"]
            .as_array_mut()
            .ok_or("E_PAIR list")?
            .push(json!(name));
    }
    let mut sources = json!({});
    for book in [&base, &hse, &registry] {
        for (k, v) in book["parts"].as_object().ok_or("E_PAIR parts")? {
            if b.parts.contains_key(k) {
                require(sources.get(k).is_none(), "duplicate shunt source")?;
                sources[k] = json!({"url":v["source"],"locator":v["locator"],"pdf_sha256":v["source_sha256"]});
            }
        }
    }
    Ok(json!({"parts":sources,"rated":rated,"extension_sha256":EXT.trim()}))
}

struct OptionCard {
    name: String,
    corners: [f64; 2],
    eligible: bool,
}

struct Trial<'a> {
    parts: [&'a str; 2],
    score: Score,
    changes: u8,
    eligible: bool,
}

impl Trial<'_> {
    fn row(&self, threshold: f64) -> Value {
        json!({"parts":self.parts,"load_pf":self.score.load,"error_pf":self.score.error,
        "gain_lower":if self.score.gain>0.{Some(self.score.gain)}else{None},
        "above_conditional_threshold":self.score.gain>threshold,
        "changes":self.changes,"eligible":self.eligible})
    }
}

fn assignment(c: &Circuit<'_>) -> Value {
    json!(
        c.caps
            .map(|p| json!({"ref":p.id,"mpn":p.mpn,"bind":p.bind}))
    )
}

// Reject frozen terminals even on a component-only change. Validate both
// complete board representations, including the schematic and unchanged copper.
fn materialize(
    src: &Value,
    runs: &[Run],
    c: &Circuit<'_>,
    selected: [&str; 2],
    book: &Book,
    lib: &Value,
) -> V {
    let mut board = src["board"].clone();
    let mut sheet = src["schematic"].clone();
    let parts = board["parts"].as_array_mut().ok_or("E_PAIR BOM")?;
    for (p, k) in c.caps.into_iter().zip(selected) {
        require(
            matches_land(p, k, book, c.mask50)? && sheet["bom"][&p.id] == p.mpn,
            "shunt original",
        )?;
        let target = one(
            parts.iter_mut().filter(|e| e["id"] == p.id),
            "shunt binding",
        )?;
        require(
            target["mpn"] == p.mpn && target["bind"] == json!(p.bind),
            "shunt pin drift",
        )?;
        target["mpn"] = json!(k);
        target["package"]["source"]["ref"] = json!(book.get(k)?.source);
        sheet["bom"][&p.id] = json!(k);
    }
    let compiled = Board::compile(parse(&board)?, lib)?;
    require(compiled.verify(runs)?.is_empty(), "shunt candidate copper")?;
    fabrication::terminals(&sheet, &compiled)?;
    let rebound = terminals(&compiled, book, true)?;
    require(
        rebound.nets == c.nets
            && rebound.caps.map(|p| p.mpn.as_str()) == selected
            && rebound.resonator.mpn == c.resonator.mpn,
        "shunt candidate retargeted",
    )?;
    Ok(
        json!({"key":compiled.key,"board":board,"schematic":sheet,"routes":runs,"assignment":assignment(&rebound)}),
    )
}

struct Engine<'a> {
    b: &'a Board,
    c: &'a Circuit<'a>,
    runs: &'a [Run],
    book: &'a Book,
    lib: &'a Value,
}

fn repair(req: &Request, ctx: &Engine<'_>, target: [&str; 2]) -> V {
    let Engine {
        b,
        c,
        runs,
        book,
        lib,
        ..
    } = ctx;
    let next = materialize(&req.design, runs, c, target, book, lib)?;
    require(next["key"] != b.key, "unchanged ordered pair")?;
    let alt = Board::compile(parse(&next["board"])?, lib)?;
    let rebound = terminals(&alt, book, true)?;
    let old = c.caps.map(|p| p.mpn.as_str());
    let rollback = materialize(&next, runs, &rebound, old, book, lib)?;
    require(
        ["key", "board", "schematic", "routes"]
            .iter()
            .all(|k| rollback[*k] == req.design[*k]),
        "shunt undo did not recover original design",
    )?;
    Ok(
        json!({"design":next,"restore":{"key":rollback["key"],"assignment":rollback["assignment"],
        "board_sha256":hash(&rollback["board"].to_string()),"schematic_sha256":hash(&rollback["schematic"].to_string())},
        "verified":["board_compile","route_drc","schematic_terminals","pin_roles","rollback_recompile"],
        "requires_fresh":["installed_clock","electrical","power","thermal","CAM","assembly","delivery"]}),
    )
}

fn solve_domain(
    req: &Request,
    b: &Board,
    c: &Circuit<'_>,
    mcu: &Value,
    projections: [[f64; 3]; 2],
    p: &Stress,
    wire: f64,
) -> Res<Domain> {
    let h = req.test.face_um.unwrap_or(f64::from(b.d.dielectric[0]));
    let mut plate = [[0.; 2]; 2];
    for (row, proj) in plate.iter_mut().zip(projections) {
        *row = req.er.map(|er| {
            8.854_187_812_8e-6 * er * proj[1] * (h.recip() - req.anchor.dielectric_um.recip())
        });
        row.sort_by(f64::total_cmp);
    }
    let q = &c.crystal.parameters;
    let lim = &c.crystal.limits;
    let eps = (number(q, "tolerance_ppm")?
        + number(q, "stability_ppm")?
        + number(q, "aging_first_year_ppm")?)
        * 1e-6;
    let hz = number(q, "frequency_hz")?;
    require(
        (1.0..=1e10).contains(&p.assumed_rf_min_ohm)
            && p.assumed_gm_max_ms <= 1000.
            && wire >= 0.
            && wire.is_finite(),
        "shunt stress domain",
    )?;
    Ok(Domain {
        plate,
        skew: p.skew_pf,
        anchor: req.anchor.stray_pf,
        target: number(q, "load_pf")?,
        gm: [number(mcu, "gm_min_ma_v")?, p.assumed_gm_max_ms],
        hz: [hz * (1. - eps), hz * (1. + eps)],
        rf_min: p.assumed_rf_min_ohm,
        cm_max: p.mutual_max_pf,
        c0_max: number(lim, "c0_max_pf")?,
        loss: number(lim, "esr_max_ohm")? + wire,
    })
}

fn score<'a>(
    d: Domain,
    cards: &'a [OptionCard],
    installed: [&str; 2],
    frozen: [bool; 2],
) -> Res<Vec<Trial<'a>>> {
    let mut rows = vec![];
    for a in cards {
        for b in cards {
            let parts = [a.name.as_str(), b.name.as_str()];
            let changed = [parts[0] != installed[0], parts[1] != installed[1]];
            let eligible = a.eligible
                && b.eligible
                && !changed
                    .iter()
                    .zip(frozen)
                    .any(|(&change, lock)| change && lock);
            let score = d
                .solve(a.corners, b.corners)
                .ok_or("E_PAIR unsupported physical box")?;
            rows.push(Trial {
                parts,
                score,
                changes: u8::from(changed[0]) + u8::from(changed[1]),
                eligible,
            });
        }
    }
    rows.sort_by(|a, b| {
        a.score
            .error
            .total_cmp(&b.score.error)
            .then_with(|| b.score.gain.total_cmp(&a.score.gain))
            .then_with(|| a.changes.cmp(&b.changes))
            .then_with(|| a.parts.cmp(&b.parts))
    });
    Ok(rows)
}

pub(super) fn search(
    req: &Request,
    b: &Board,
    runs: &[Run],
    p: &Stress,
    mut book: Book,
    mcu: &Value,
    lib: &Value,
) -> V {
    let sources = extend(&mut book)?;
    let c = terminals(b, &book, true)?;
    require(
        req.design
            .get("assignment")
            .is_none_or(|x| x == &assignment(&c)),
        "stale shunt assignment",
    )?;
    let projections = [
        area::measure(b, runs, c.nets[0])?,
        area::measure(b, runs, c.nets[1])?,
    ];
    let model = model::Model::new(req, mcu, &book, &c, projections, b.d.dielectric[0])?;
    let mut wire = 0.;
    for n in c.nets {
        let run = one(runs.iter().filter(|r| r.net == n), "oscillator copper")?;
        require(
            !b.fixed_barrels().iter().any(|(i, _)| b.pins[*i].net == n),
            "shunt through-hole",
        )?;
        wire += physics::rail::series_ohm(b, run, req.ambient_c[1]);
    }
    let domain = solve_domain(req, b, &c, mcu, projections, p, wire)?;
    let threshold = number(&book.interfaces["oscillator"], "required_gain_above")?;
    let mut choices: Vec<String> = parse(&book.interfaces["caps"])?;
    choices.extend(parse::<Vec<String>>(
        &book.interfaces["contract"]["extra_caps"],
    )?);
    require(
        choices.iter().collect::<Set<_>>().len() == choices.len() && choices.len() <= 24,
        "shunt roster",
    )?;
    let mut evidence = json!({});
    let mut cards = vec![];
    for name in choices {
        let v = book.get(&name)?;
        let row = model.rank(&name, v)?;
        let corners = parse(&row.values["cap_corners_pf"])?;
        let source = &sources["parts"][&name];
        require(
            matches_land(c.caps[0], &name, &book, c.mask50)?
                && matches_land(c.caps[1], &name, &book, c.mask50)?
                && source["url"] == v.source
                && v.source.ends_with(&name)
                && source["pdf_sha256"].as_str().is_some_and(|s| s.len() == 64),
            "shunt candidate evidence",
        )?;
        let eligible = v.parameters["tcr_ref_c"] == 25 && v.parameters["tcr_condition"].is_string();
        evidence[&name] = json!({"source":source,"parameters":v.parameters,"limits":v.limits,"pf":corners,
            "tcr_reference_declared":eligible});
        cards.push(OptionCard {
            name,
            corners,
            eligible,
        });
    }
    let installed = c.caps.map(|p| p.mpn.as_str());
    let frozen = [0, 1].map(|i| {
        b.d.rules.fixed.contains(&c.caps[i].id)
            || b.d.locked.contains(c.nets[i])
            || b.d.locked.contains(&b.d.ground)
    });
    let rows = score(domain, &cards, installed, frozen)?;
    let old = one(
        rows.iter().filter(|t| t.parts == installed),
        "installed pair",
    )?;
    // Only an eligible non-dominated improvement in *both* metrics (one
    // strictly) can be offered for automatic repair. Preserve all tradeoffs.
    let frontier: Vec<_> = rows
        .iter()
        .filter(|t| {
            t.eligible
                && !rows
                    .iter()
                    .any(|u| u.eligible && u.score.dominates(t.score))
        })
        .collect();
    let better = frontier
        .iter()
        .copied()
        .find(|t| old.eligible && t.score.gain > threshold && t.score.dominates(old.score));
    let trade = frontier
        .iter()
        .copied()
        .find(|t| t.score.error < old.score.error && t.score.gain > threshold);
    let proposal = better.or(trade);
    let kind = if better.is_some() {
        "conditional_dominance"
    } else if trade.is_some() {
        "pareto_only"
    } else {
        "retain"
    };
    let mut out = json!({"schema":"OrderedShuntSearch/1","op":req.op,"ok":true,
        "status":"conditional","parent":b.key,"routes_sha256":hash(&json!(runs).to_string()),
        "profile":p,"current":old.row(threshold),"compared":rows.len(),"eligible":rows.iter().filter(|t|t.eligible).count(),
        "pareto":frontier.iter().map(|t|t.row(threshold)).collect::<Vec<_>>(),
        "proposal":proposal.map(|t|t.row(threshold)),"decision":kind,"applied":false,
        "qualified":false,"measured":false,"production":false,
        "unknown":["fitted_parasitics","oscillator_transfer","startup","electrical_drive","frequency","bus_service"]});
    if req.detail {
        out["conditions"] = json!({"anchor":req.anchor,"er":req.er,"ambient_c":req.ambient_c,
            "dielectric_um":b.d.dielectric[0],"test":req.test,"bus_pf":req.bus_pf,"nets":c.nets,
            "parts":assignment(&c),"frozen":frozen,"controller":mcu["mpn"],"crystal":c.resonator.mpn,
            "projections":projections,"plate_pf":domain.plate,"wire_ohm":wire,"loss_ohm":domain.loss,
            "target_pf":domain.target,"hz":domain.hz,"gm_ms":domain.gm,"c0_max_pf":domain.c0_max,"threshold":threshold});
        out["evidence"] = json!({"cards":evidence,"rated":sources["rated"],"extension_sha256":sources["extension_sha256"],
            "controller":book.interfaces["source"]["device"],"crystal":sources["parts"][&c.resonator.mpn]});
        out["trials"] = json!(rows.iter().map(|t| t.row(threshold)).collect::<Vec<_>>());
        out["scope"] = json!(
            "Level 1 shunt search only. Full anchor allocation for load. Conditional small-signal lower ratio uses only the specified mutual, RF and gm assumptions at rated frequencies. Missing TCR reference uses historical 25 C for comparison only. No mounted oscillator, timing or certification result."
        );
        if let Some(target) = proposal {
            let ctx = Engine {
                b,
                c: &c,
                runs,
                book: &book,
                lib,
            };
            out["branch"] = repair(req, &ctx, target.parts)?;
        }
    }
    Ok(out)
}
