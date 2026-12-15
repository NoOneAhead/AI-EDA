//! Optional physical and RC changes for the multiplexed precision converter.
//! The assembly is regenerated from the same requested electrical conditions.
use super::*;

#[derive(Clone, Copy, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
enum Reference {
    Standard,
    DualGround,
    Paired,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct FrontEnd {
    series: String,
    filter: String,
    reference: Reference,
}

fn options() -> Res<Book> {
    let b = Book::read("precision_rc", "PrecisionFilter/1")?;
    let pairs = b.interfaces["pairs"].as_array().ok_or("E_FILTER table")?;
    let mut seen = Set::new();
    require((1..=4).contains(&pairs.len()), "filter set limit")?;
    for pair in pairs {
        let r = text(pair, "series")?;
        let c = text(pair, "filter")?;
        let rs = b.get(r)?;
        let cs = b.get(c)?;
        require(
            seen.insert((r, c))
                && r != c
                && rs.functions.len() == 2
                && cs.functions.len() == 2
                && number(&rs.parameters, "r_ohm")? > 0.
                && number(&cs.parameters, "c_f")? > 0.
                && cs.parameters["dielectric"] == "C0G"
                && number(&rs.limits, "rated_w_70c")? > 0.
                && number(&cs.limits, "rated_v")? > 0.,
            "invalid filter pair",
        )?;
        for part in [rs, cs] {
            require(
                (0.0..100.).contains(&number(&part.parameters, "tolerance_pct")?)
                    && (0.0..10000.).contains(&number(&part.parameters, "tcr_ppm_per_k")?),
                "invalid filter drift or tolerance",
            )?;
        }
    }
    Ok(b)
}

impl FrontEnd {
    pub(super) fn apply(&self, book: &mut Book) -> Res<()> {
        if self.series == text(&book.interfaces["mode"], "analog_series")?
            && self.filter == text(&book.interfaces["passives"], "filter")?
        {
            return Ok(());
        }
        let mut b = options()?;
        require(
            b.interfaces["pairs"].as_array().is_some_and(|pairs| {
                pairs
                    .iter()
                    .any(|p| p["series"] == self.series && p["filter"] == self.filter)
            }),
            "unreviewed filter pair",
        )?;
        for mpn in [&self.series, &self.filter] {
            let record = b.parts.remove(mpn).ok_or("E_FILTER missing part")?;
            require(
                book.parts.insert(mpn.clone(), record).is_none(),
                "filter shadow",
            )?;
        }
        book.interfaces["mode"]["analog_series"] = json!(self.series);
        book.interfaces["passives"]["filter"] = json!(self.filter);
        Ok(())
    }
    pub(super) fn constrain(&self, plan: &mut Value) -> Res<()> {
        // These are additional proximity limits. Keep the original bypass
        // constraints, process, stack thickness and router work limits.
        if self.reference != Reference::Standard {
            plan["board"]["planes"]["3"] = json!("GND");
        }
        if self.reference == Reference::Paired {
            plan["board"]["rules"]["priority"]["VREF"] = json!(1);
            let near = plan["placement"]["near"]
                .as_array_mut()
                .ok_or("E_FILTER no proximity")?;
            near.push(json!(["UR.7", "U1.30", 4000]));
            near.push(json!(["UR.8", "U1.29", 4000]));
        }
        Ok(())
    }
}

// The feedback lead carries current. Accept a straight collinear interval
// assembled from multiple segments, never a detour or layer change.
fn sense_span(b: &Board, runs: &[Run]) -> Res<i32> {
    let pin = |id: &str| {
        b.pins
            .iter()
            .find(|p| p.id == id && p.net == "VREF")
            .ok_or("E_FILTER OUTS")
    };
    let a = pin("UR.6")?;
    let z = pin("UR.7")?;
    let swap = a.at.0 == z.at.0;
    let xy = |p: Pt| if swap { (p.1, p.0) } else { (p.0, p.1) };
    let (x, y) = xy(a.at);
    let (other, y2) = xy(z.at);
    require(
        y == y2 && x != other && a.l == z.l,
        "OUTS/OUTF collinearity",
    )?;
    let mut intervals: Vec<_> = runs
        .iter()
        .filter(|r| r.net == "VREF")
        .flat_map(|r| &r.lines)
        .filter_map(|&(p, q, l)| {
            let (px, py) = xy(p);
            let (qx, qy) = xy(q);
            (l == a.l && py == y && qy == y).then_some((px.min(qx), px.max(qx)))
        })
        .collect();
    intervals.sort_unstable();
    let start = x.min(other);
    let mut end = start;
    for (left, right) in intervals {
        if left <= end {
            end = end.max(right);
        }
    }
    require(end >= x.max(other), "OUTS to OUTF must have a direct track")?;
    Ok(x.max(other) - start)
}

fn probe(d: &Value, conditions: &Value, row: &mut Value) -> Res<()> {
    let r = fabrication::run(
        &json!({"op":"fabrication_review","repair":false,"design":d}),
        None,
    )?;
    row["fabrication"] = json!({"ok":r["ok"],"board":r["board"],"assembly":r["assembly"]["schematic_sha256"],
        "power":r["power"]["ok"],"holds":r["holds"],"artifact":r["artifact"]});
    require(
        r["board"] == d["key"]
            && r["ok"] == true
            && r["power"]["ok"] == true
            && r["access"]["added"] == 0
            && r["artifact"]["status"] == "ready",
        "fabrication or rail screen",
    )?;
    let p = accuracy::assess(d, conditions)?;
    require(p["board"] == d["key"], "accuracy revision mismatch")?;
    row["assessment"] = p;
    Ok(())
}

fn rank(row: &Value) -> Option<(f64, i64, u64)> {
    let p = &row["assessment"];
    let mv = p["worst_mv"].as_f64()?;
    (row["status"] == "conditional"
        && p["status"] == "conditional"
        && p["ok"] == true
        && mv >= 0.
        && mv <= p["limit_mv"].as_f64()?)
    .then_some((mv, row["length_um"].as_i64()?, row["vias"].as_u64()?))
}

fn evidence(d: &Value, row: &mut Value, conditions: &Value, calls: &mut usize) -> Res<()> {
    for k in [
        "status",
        "key",
        "ok",
        "geometry_ok",
        "connected",
        "open",
        "length_um",
        "vias",
        "attempts",
        "trials",
        "budget",
    ] {
        row[k] = d[k].clone();
    }
    let e = &d["electrical"];
    row["filter"] = e["filter"].clone();
    row["host_margin_us"] = e["schedule"]["remaining_host_us"].clone();
    row["settling_mv"] = e["schedule"]["rc_step_mv"].clone();
    if d["ok"] != true || d["geometry_ok"] != true {
        return Ok(());
    }
    require(
        e["filter"]["within_nominal_odr_to_10x"] == true
            && number(&e["schedule"], "remaining_host_us")? >= 0.
            && number(&e["budget"], "remaining_mv")? >= 0.,
        "band, timing or electrical budget",
    )?;
    let b = Board::compile(parse(&d["solution"]["board"])?, &library()?)?;
    let runs: Vec<Run> = parse(&d["solution"]["routes"])?;
    require(
        b.key == d["key"] && b.verify(&runs)?.is_empty(),
        "cold routing mismatch",
    )?;
    row["sense_direct_um"] = json!(sense_span(&b, &runs)?);
    let watts = d["recommended_conditions"]["watts"]
        .as_object()
        .ok_or("E_FILTER power")?
        .values()
        .try_fold(0., |a, v| v.as_f64().map(|w| w + a).ok_or("E_FILTER watts"))?;
    row["declared_w"] = json!(watts);
    if *calls >= ASSESS_LIMIT {
        row["status"] = json!("unassessed_budget");
        return Ok(());
    }
    *calls += 1;
    probe(d, conditions, row)?;
    row["status"] = row["assessment"]["status"].clone();
    Ok(())
}

const ASSESS_LIMIT: usize = 4;

pub(super) fn preview(q: &Value, out: Option<&Path>) -> V {
    let mut source = q.clone();
    let fields = source.as_object_mut().ok_or("E_FILTER preview object")?;
    let conditions = fields
        .remove("preview_conditions")
        .ok_or("E_FILTER missing conditions")?;
    let expected = fields.remove("preview_key");
    require(
        conditions.as_object().is_some_and(|c| {
            c.keys()
                .all(|k| matches!(k.as_str(), "extra_leak_na" | "extra_ref_ppm" | "pulse"))
        }) && source.get("stage").is_none_or(|s| s == "route")
            && source.get("detail").is_none_or(Value::is_boolean)
            && expected.as_ref().is_none_or(Value::is_string),
        "precision preview request",
    )?;
    accuracy::validate(&conditions)?;
    source["detail"] = json!(true);
    let d = run(&source, None)?;
    let mut row = json!({});
    if let Err(msg) = evidence(&d, &mut row, &conditions, &mut 0) {
        row["status"] = json!("rejected");
        row["error"] = json!(msg);
    }
    if expected.as_ref().is_some_and(|key| key != &d["key"]) {
        row["status"] = json!("revision_mismatch");
    }
    let ok = rank(&row).is_some();
    let mut artifact = json!({"status":"blocked"});
    if ok {
        artifact = row["fabrication"]["artifact"].clone();
        if let Some(path) = out {
            let r = fabrication::run(
                &json!({"op":"fabrication_review","repair":false,"design":d}),
                Some(path),
            )?;
            require(
                r["ok"] == true
                    && r["board"] == d["key"]
                    && r["artifact"]["manifest_sha256"] == artifact["manifest_sha256"],
                "precision CAM replay mismatch",
            )?;
            artifact = r["artifact"].clone();
        }
    }
    let mut z = json!({"ok":ok,"status":row["status"],"key":d["key"],"conditions":conditions,
        "worst_mv":row["assessment"]["worst_mv"],"margin_uv":row["assessment"]["margin_uv"],
        "artifact":artifact,"qualified":false,"measured":false,"ripple_verified":false,
        "scope":"Conditional model and CAM review only."});
    if q["detail"] == true {
        z["design"] = d;
        z["screen"] = row;
    }
    Ok(z)
}

fn portfolio() -> Res<Vec<FrontEnd>> {
    let base = records()?;
    let mut pairs = vec![(
        text(&base.interfaces["mode"], "analog_series")?.to_owned(),
        text(&base.interfaces["passives"], "filter")?.to_owned(),
    )];
    let b = options()?;
    for pair in b.interfaces["pairs"]
        .as_array()
        .ok_or("E_FILTER missing pairs")?
    {
        pairs.push((
            text(pair, "series")?.to_owned(),
            text(pair, "filter")?.to_owned(),
        ));
    }
    let mut out = vec![];
    for reference in [
        Reference::Standard,
        Reference::DualGround,
        Reference::Paired,
    ] {
        for (r, c) in &pairs {
            out.push(FrontEnd {
                series: r.clone(),
                filter: c.clone(),
                reference,
            });
        }
    }
    Ok(out)
}

pub(in crate::hdi) fn recover(spec: &Value, base: &Value, detail: bool, conditions: &Value) -> V {
    let mut rows = vec![];
    let mut best = None;
    let mut picked = None;
    let mut calls = 0;
    let mut work = 0u64;
    let mut submitted = 0usize;
    for (i, f) in portfolio()?.into_iter().enumerate() {
        let mut source = spec.clone();
        source["detail"] = json!(true);
        let mut row = json!({"index":i,"baseline":i==0,"front_end":f});
        let started = Instant::now();
        let result = if i == 0 {
            Ok(base.clone())
        } else {
            source["front_end"] = json!(f);
            submitted += 1;
            run(&source, None)
        };
        match result {
            Ok(d) => {
                if let Err(msg) = evidence(&d, &mut row, conditions, &mut calls) {
                    row["status"] = json!("rejected");
                    row["error"] = json!(msg);
                }
                if i != 0
                    && let Some(trials) = d["trials"].as_array()
                {
                    work += trials
                        .iter()
                        .filter_map(|t| t["expanded"].as_u64())
                        .sum::<u64>();
                }
                if let Some(score) = rank(&row)
                    && best.is_none_or(|s| score < s)
                {
                    best = Some(score);
                    picked = Some((i, source, d));
                }
            }
            Err(msg) => {
                row["status"] = json!("rejected");
                row["error"] = json!(msg);
            }
        }
        row["elapsed_us"] = json!(started.elapsed().as_micros());
        rows.push(row);
    }
    let mut ans = json!({"status":"no_verified_candidate","conditional_screen":false,
        "accepted":false,"qualified":false,"guaranteed":false,"measured":false,"ripple_verified":false,
        "tried":rows.len(),"cost":{"additional_designs":submitted,"additional_expanded":work,
        "audit_attempts":calls,"audit_cap":ASSESS_LIMIT},
        "conditions":conditions,"baseline":rows[0]["assessment"]["worst_mv"],
        "baseline_conditional":rank(&rows[0]).is_some(),
        "scope":"Rebuilt RC and routing options. Minimum conditional worst mV, then total length and via count among screened options only. No ADC bias guarantee, verified ripple or physical calibration."});
    if let Some((i, source, d)) = picked {
        let row = &rows[i];
        ans["status"] = json!(if i == 0 {
            "baseline_retained"
        } else {
            "conditional_candidate"
        });
        ans["conditional_screen"] = json!(true);
        ans["selected"] = json!(i);
        let mut replay = source.clone();
        replay["preview_conditions"] = conditions.clone();
        replay["preview_key"] = row["key"].clone();
        ans["replay"] = replay;
        ans["worst_mv"] = row["assessment"]["worst_mv"].clone();
        ans["remaining_na"] = row["assessment"]["remaining_na"].clone();
        ans["key"] = row["key"].clone();
        if let Some(before) = ans["baseline"].as_f64() {
            ans["improvement_uv"] = json!((before - number(&ans, "worst_mv")?) * 1e3);
        }
        if detail {
            ans["source"] = source;
            ans["candidate"] = d;
        }
    }
    ans["reviewed"] = json!(
        rows.iter()
            .filter(|row| row["assessment"]["worst_mv"].is_number())
            .count()
    );
    if !detail && ans["conditional_screen"] != true {
        ans["failures"] = json!(
            rows.iter()
                .map(|row| json!({"index":row["index"],
            "state":row["status"],"worst_mv":row["assessment"]["worst_mv"],
            "pulse_margin_mv":row["assessment"]["pulse_margin_mv"]}))
                .collect::<Vec<_>>()
        );
    }
    if detail {
        ans["rows"] = Value::Array(rows);
    }
    Ok(ans)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn input() -> Value {
        let mut v: Value = serde_json::from_str(include_str!(
            "../../../../examples/acceptance/precision.json"
        ))
        .unwrap();
        v["detail"] = json!(true);
        v["stage"] = json!("netlist");
        v
    }

    #[test]
    fn approved_pairs_recalculate_step_and_band_at_unchanged_delay() {
        let mut q = input();
        let old = run(&q, None).unwrap();
        let choices = portfolio().unwrap();
        assert!(choices.len() >= 6);
        for f in &choices {
            q["front_end"] = json!(f);
            let d = run(&q, None).unwrap();
            assert_eq!(d["ok"], true);
            let e = &d["electrical"];
            assert_eq!(e["input_v"], old["electrical"]["input_v"]);
            assert_eq!(e["filter"]["within_nominal_odr_to_10x"], true);
            assert_eq!(
                e["schedule"]["min_delay_us"],
                old["electrical"]["schedule"]["min_delay_us"]
            );
            let decay = -number(&e["schedule"], "min_delay_us").unwrap()
                / number(&e["filter"], "tau_max_us").unwrap();
            let span = e["input_v"][1].as_f64().unwrap() - e["input_v"][0].as_f64().unwrap();
            assert!(
                (number(&e["schedule"], "rc_step_mv").unwrap() - span * 1e3 * decay.exp()).abs()
                    < 1e-11
            );
            assert_eq!(d["schematic"]["nets"], old["schematic"]["nets"]);
            assert_eq!(d["schematic"]["bom"]["R1"], f.series);
            assert_eq!(d["schematic"]["bom"]["C1"], f.filter);
            assert_eq!(d["recommended_conditions"], old["recommended_conditions"]);
            assert_eq!(
                d["request"]["board"]["planes"]["3"] == "GND",
                f.reference != Reference::Standard
            );
            assert_eq!(
                d["request"]["board"]["budget"],
                old["request"]["board"]["budget"]
            );
        }
    }

    #[test]
    fn explicit_filter_refuses_cross_pairing_and_out_of_band_source() {
        let mut q = input();
        let choices = portfolio().unwrap();
        q["front_end"] = json!(choices[1]);
        q["front_end"]["filter"] = json!(choices[0].filter);
        assert!(run(&q, None).is_err());
        q["front_end"] = json!(choices[1]);
        q["source_ohm"] = json!(85000.);
        let blocked = run(&q, None).unwrap();
        assert_eq!(blocked["ok"], false);
        assert_eq!(blocked["status"], "filter_band");
        q["front_end"]["reference"] = json!("unverified");
        assert!(run(&q, None).is_err());
    }

    #[test]
    fn reject_derived_evidence_and_invalid_excitation_before_solving() {
        let mut q = input();
        q["stage"] = json!("route");
        for invalid in [
            json!(null),
            json!({"detail":true}),
            json!({"matrices":false}),
            json!({"pulse":null}),
            json!({"extra_ref_ppm":-1}),
            json!({"extra_leak_na":-0.001}),
        ] {
            q["preview_conditions"] = invalid;
            assert!(run(&q, None).is_err());
        }
        q["preview_conditions"] = json!({});
        q["stage"] = json!("place");
        assert!(run(&q, None).is_err());
    }

    #[test]
    fn unassessed_and_failing_options_cannot_win() {
        let mut row = json!({"status":"conditional","assessment":{"status":"conditional",
            "worst_mv":2.4,"ok":true,"limit_mv":2.5},"length_um":900,"vias":3});
        assert!(rank(&row).is_some());
        row["assessment"]["worst_mv"] = json!(2.500001);
        assert!(rank(&row).is_none());
        row["assessment"]["worst_mv"] = json!(2.4);
        for k in [
            "rejected",
            "fail",
            "unknown",
            "partial",
            "unassessed_budget",
            "revision_mismatch",
        ] {
            row["status"] = json!(k);
            assert!(rank(&row).is_none());
        }
    }
}
