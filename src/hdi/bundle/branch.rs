//! Versioned, in-memory review branch. Only a fresh, regenerated package
//! can seed it. Local routing keeps unrelated copper and fixture contacts.
use super::*;
use crate::hdi::eco::{Edit, local};
mod concise;
mod declaration;
mod impact;

// An explicit null must not silently turn a guarded commit into an unconditional one.
fn supplied<'de, D: serde::Deserializer<'de>>(d: D) -> Result<Option<String>, D::Error> {
    String::deserialize(d).map(Some)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Shift {
    id: String,
    delta_um: Pt,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Step {
    from: String,
    shifts: Vec<Shift>,
    budget: usize,
}
#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
enum Command {
    #[serde(rename = "review_open")]
    Open { package: Value },
    #[serde(rename = "review_move")]
    Move {
        step: Value,
        #[serde(default)]
        preview: bool,
        #[serde(default)]
        profile: bool,
        #[serde(default, deserialize_with = "supplied")]
        expected: Option<String>,
    },
    #[serde(rename = "review_undo")]
    Undo { revision: String },
    #[serde(rename = "review_read")]
    Read {
        revision: String,
        file: Option<String>,
        net: Option<String>,
        offset: Option<usize>,
        changes_from: Option<String>,
        #[serde(default, deserialize_with = "supplied")]
        report_sha256: Option<String>,
        diagnostic_sha256: Option<String>,
        diagnostic: Option<diagnostic::View>,
    },
    #[serde(rename = "review_close")]
    Close { revision: String },
}

#[derive(Default)]
pub(in crate::hdi) struct Live(Option<Branch>);
struct Undo {
    state: State,
    origin: Option<(Request, Value)>,
}
struct Branch {
    req: Request,
    provenance: Value,
    library_hash: String,
    current: State,
    undo: Option<Undo>,
    preview: Option<Preview>,
    failure: Option<diagnostic::Snapshot>,
    compact_reports: bool,
    last: Option<concise::Report>,
}

// One single-use proposal per live branch. Physical shifts retain only their
// rail cases or a compact precision projection. Declaration edits can
// confirm a solved, unpublished project.
enum Prepared {
    Rails(fabrication::Batch),
    Precision(accuracy::Projection),
    Modules(declaration::Solution),
}
struct Preview {
    step: String,
    revision: String,
    prepared: Prepared,
}
impl Preview {
    fn binds(&self, raw: &Value, expected: Option<&str>) -> bool {
        // Use exactly the encoding used by lineage, including signed zero.
        if expected != Some(self.revision.as_str()) {
            return false;
        }
        let encoded = raw.to_string();
        self.step == encoded
    }

    fn matching(self, raw: &Value, expected: Option<&str>) -> Option<Prepared> {
        self.binds(raw, expected).then_some(self.prepared)
    }
}
// A rejection keeps only compact diagnostics. The parent package and the
// independent project_read slot must remain unchanged.
#[derive(Default)]
struct Rejection {
    summary: Value,
    failure: Option<diagnostic::Snapshot>,
}

impl Rejection {
    fn capture(&mut self, full: &Value) {
        let attempts = full["earlier_attempts"]
            .as_array()
            .map(Vec::as_slice)
            .unwrap_or_default();
        self.summary = json!({"engine":full["engine"],"written":false,"holds":full["holds"],"production":false,"qualified":false,"measured":false});
        module_failure(full, attempts, false, &mut self.summary);
        if let Some(check) = full["review"]["power"].get("rail_screen") {
            self.summary["rail_screen"] = check.clone();
            self.summary["risk"] = json!("engineering_hold");
        }
        let mut slot = readonly::Slot::default();
        if diagnostic::attach(full, None, Some(&mut slot), &mut self.summary).is_ok() {
            self.failure = slot.failure;
        }
    }
}

struct State {
    layout: Option<carrier::mixed::Layout>,
    index: Value,
    design: Value,
    files: Files,
    artwork: Files,
    screen: Value,
    impact: Option<Value>,
}

impl State {
    fn observe(&self, phase: &str) {
        crate::hdi::preview::design(phase, &self.design, &self.index["revision"]);
    }

    fn assemble(req: &Request, full: &Value) -> Res<Self> {
        // Keep the exact in-memory load values. Re-parsing the serialized
        // design after each transaction can shift a float by one ULP.
        let (index, files, artwork, design) = compose(req, full)?;
        require(
            files
                .get("design.json")
                .is_some_and(|x| hash(x) == index["entries"]["design.json"]),
            "stored design mismatch",
        )?;
        require(design["key"] == index["board"], "package key")?;
        let mut screen = impact::screen(&full["review"]);
        brief::modules::transfer::shunt::summarize(&full["design"]["port"], &mut screen);
        // The post-access mesh belongs to this revision. Never copy the old
        // peak across a physical edit which only solved the nominal cases.
        if index["engine"] == "mixed_capture" {
            let mut summary = json!({});
            cooling_summary(&full["design"], &mut summary);
            if let Some(probe) = summary.get("thermal_sensitivity") {
                screen["thermal_sensitivity"] = probe.clone();
            }
        }
        Ok(Self {
            index,
            design,
            files,
            artwork,
            layout: None,
            screen,
            impact: None,
        })
    }
    fn report(&self, status: &str) -> Value {
        let mut r = json!({"ok":true,"status":status,"revision":self.index["revision"],"board":self.design["key"],
           "source_key":self.index["source_key"],"engine":self.index["engine"],
           "schematic_sha256":self.index["projection"]["schematic_sha256"],
           "manifest_sha256":self.index["entries"]["cam/manifest.json"],
           "depth":self.index["moves"].as_array().map_or(0,Vec::len),
           "measured":false,"production":false,"qualified":false,
           "scope":"Review only. Fixed fixture and declared screens. Independent readback and electrical signoff required."});
        if self.index["moves"]
            .as_array()
            .and_then(|s| s.last())
            .is_some_and(|m| m.get("changes").is_some())
        {
            r["scope"] = self.index["scope"].clone();
        }
        if status != "file" {
            if self.index.get("sizing_index").is_some() {
                r["outline_um"] = self.design["board"]["size"].clone();
            }
            if self.index["engine"] == "mixed_capture" {
                port_summary(&self.design, &mut r);
                debug_summary(&self.design, &mut r);
                if let Some(probe) = self.screen.get("thermal_sensitivity") {
                    r["thermal_sensitivity"] = probe.clone();
                    if probe["status"] == "FAIL" {
                        r["risk"] = json!("thermal_mesh_limit_exceeded");
                    }
                } else {
                    r["thermal_sensitivity"] = json!({"status":"UNKNOWN","mesh_qualified":false});
                }
            }
            brief::modules::transfer::shunt::summarize(&self.design["port"], &mut r);
            if let Some(t) = self.screen.get("precision") {
                r["precision"] = t.clone();
            }
            if let Some(s) = self.index["power"].get("rail_screen") {
                r["rail_screen"] = s.clone();
            }
            if let Some(summary) = self.index.get("test_access") {
                r["access"] = summary.clone();
            }
            if let Some(t) = self.design["source"].get("transfer") {
                r["transfer"] = brief::modules::transfer::summary(t);
            }
            if let Some(report) = self
                .impact
                .as_ref()
                .and_then(|impact| impact.get("surface_estimate"))
            {
                let pending = report["pending"].as_object().map_or(0, |v| v.len())
                    + report["unknown"].as_array().map_or(0, Vec::len);
                let actions = report["repairs"].as_array().map_or(&[][..], Vec::as_slice);
                let exits = actions.iter().filter(|a| a["kind"] == "pad_exit").count();
                r["surface_estimate"] =
                    json!({"pending_nets":pending,"probe_repairs":actions.len()-exits});
                if exits > 0 {
                    r["surface_estimate"]["exit_repairs"] = json!(exits);
                }
                if pending > 0 {
                    r["risk"] = json!("surface_review");
                    r["hint"] = json!(
                        "Inspect the pending nets and review CAM before accepting. Try a smaller or different shift."
                    );
                }
            }
            r["design_sha256"] = self.index["entries"]["design.json"].clone();
            r["receipt_sha256"] = json!(hash(&self.index.to_string()));
            r["independent_review"] = json!("UNKNOWN");
        }
        r
    }
    fn read(&self, name: Option<&str>) -> V {
        let Some(file) = name else {
            return Ok(self.report("current"));
        };
        let mut r = self.report("file");
        if file == "receipt.json" {
            r["content"] = self.index.clone();
        } else {
            let value = if let Some(n) = file.strip_prefix("cam/") {
                self.artwork.get(n)
            } else {
                self.files.get(file)
            }
            .ok_or("E_PACKAGE unknown file")?;
            require(value.len() <= 4_000_000, "oversized file")?;
            r["content"] = json!(value);
            r["sha256"] = self.index["entries"][file].clone();
        }
        Ok(r)
    }
    fn write(self, out: &Path) -> Res<()> {
        require(!out.exists(), "new review branch directory required")?;
        cam::write(out, self.files)?;
        cam::write(&out.join("cam"), self.artwork)?;
        fs::write(out.join("receipt.json"), self.index.to_string())
            .map_err(|e| format!("E_PACKAGE {e}"))
    }
}

impl Branch {
    fn begin(package: &Value) -> Res<Self> {
        let (req, full) = if package["op"] == "stack_search" {
            let (_, solution) = lamination::search(package)?;
            let proposal = solution.ok_or("E_PACKAGE no valid stack to edit")?;
            (proposal.req, proposal.full)
        } else {
            let req: Request = parse(package)?;
            let full = prepare(&req)?;
            (req, full)
        };
        Self::from_review(req, full, None)
    }

    fn from_review(req: Request, mut full: Value, rejected: Option<&mut Rejection>) -> Res<Self> {
        if full["ok"] != true || full["review"]["artifact"]["status"] != "ready" {
            if let Some(reason) = rejected {
                reason.capture(&full);
            }
            return Err("E_HDI review not ready".into());
        }
        require(
            matches!(
                full["engine"].as_str(),
                Some(
                    "analog_capture"
                        | "sensor_interface"
                        | "fpga_carrier"
                        | "bga_controller"
                        | "mcu_carrier"
                        | "mixed_capture"
                        | "module_assembly"
                )
            ),
            "branch unsupported for this electrical model",
        )?;
        let mut state = State::assemble(&req, &full)?;
        let mut model = None;
        if !full["spec"]["max_input_error_mv"].is_null() {
            require(
                req.op == "hardware_project" && full["engine"] == "analog_capture",
                "precision review requires a project with load limits",
            )?;
            let mut basis = analog::edit_basis(
                &full["spec"],
                req.common.as_ref().ok_or("E_PROJECT common")?,
            )?;
            for field in [
                "book_lands",
                "laminate",
                "stock_provenance",
                "drill_design",
                "electrical",
                "conditions",
                "mode",
            ] {
                require(
                    full["design"][field] == basis[field],
                    "precision source changed",
                )?;
            }
            model = Some(basis["model_sha256"].clone());
            state.screen["precision"] = accuracy::edit(&mut basis, &state.design)?;
        }
        let h = hash(&library()?.to_string());
        // Keep no stale branch copper or solver reports in the common header.
        let mut provenance = json!({});
        if let Some(digest) = model {
            provenance["precision_model"] = digest;
        }
        for k in [
            "engine",
            "spec",
            "base_spec",
            "execution",
            "earlier_attempts",
            "source_sha256",
            "policy_sha256",
            "evidence_gaps",
            "holds",
        ] {
            provenance[k] = full[k].take();
        }
        // Pad-to-mux assignments are part of the electrical source.
        // Physical edits keep them, while a declaration edit rebuilds them.
        if state.design["port"].get("swd").is_some() {
            let mux = &full["design"]["mux"];
            require(mux["selected"].is_array(), "E_SWD missing source mux")?;
            provenance["debug_mux"] = mux.clone();
        }
        if let Some(sizes) = full.get("sizing") {
            provenance["sizing"] = sizes.clone();
        }
        if let Some(stack) = full.get("stack_search") {
            provenance["stack_search"] = stack.clone();
            provenance["load_digest"] = json!(hash(&state.design["physical"]["cases"].to_string()));
        }
        if let Some(budget) = state.design.get("dc_budget") {
            provenance["dc_budget"] = budget.clone();
            provenance["knowledge"] = full["design"]["selection"]["knowledge"].clone();
        }
        if full["design"]["mixed_cases"].is_object() {
            provenance["load_digest"] = json!(hash(&state.design["mixed_cases"].to_string()));
        } else if req.op == "hardware_project" {
            provenance["load_digest"] = json!(hash(&state.design["physical"]["cases"].to_string()));
        }
        if req.op == "hardware_project"
            && req.brief["instances"].is_array()
            && matches!(
                provenance["engine"].as_str(),
                Some("mixed_capture" | "module_assembly")
            )
        {
            state.layout = carrier::mixed::Layout::extract(&mut full["design"], &h);
        }
        // Output preferences belong to the session. A committed edit
        // replaces req with the normalized execution declaration.
        Ok(Self {
            compact_reports: !req.detail
                && req.op == "hardware_project"
                && req.brief["instances"].is_array(),
            req,
            provenance,
            library_hash: h,
            current: state,
            undo: None,
            preview: None,
            failure: None,
            last: None,
        })
    }
    fn check(&self, rev: &str) -> Res<()> {
        require(
            self.current.index["revision"] == rev,
            "stale review revision",
        )
    }
    fn lineage(&self, state: &mut State, from: &str, raw: &Value) {
        let prev = &self.current.index;
        let mut history = prev["moves"].as_array().cloned().unwrap_or_default();
        history.push(raw.clone());
        let revision = hash(
            &json!([
                "ReviewBranch/1",
                from,
                raw,
                self.library_hash,
                state.index["revision"]
            ])
            .to_string(),
        );
        state.index["physical_revision"] = state.index["revision"].take();
        state.index["revision"] = json!(revision);
        state.index["schema"] = json!("ReviewBranch/1");
        state.index["parent"] = json!(from);
        state.index["moves"] = Value::Array(history);
        state.index["library_sha256"] = json!(self.library_hash);
    }

    fn attempt(
        &self,
        step: &Step,
        raw: &Value,
        meter: &mut local::Meter,
        trace: &mut fabrication::EditReview,
        projection: &mut Option<accuracy::Projection>,
        rejected: &mut Rejection,
    ) -> Res<(State, Value)> {
        let d = &self.current.design;
        let lib = library()?;
        require(
            self.library_hash == hash(&lib.to_string()),
            "footprints changed",
        )?;
        let basis = if let Some(digest) = self.provenance.get("precision_model") {
            let model = analog::edit_basis(
                &self.provenance["spec"],
                self.req.common.as_ref().ok_or("E_PROJECT common")?,
            )?;
            require(
                &model["model_sha256"] == digest,
                "precision model dependency changed",
            )?;
            Some(model)
        } else {
            None
        };
        if let Some(dc) = self.provenance.get("dc_budget") {
            require(
                d["dc_budget"] == *dc
                    && self.provenance["load_digest"] == hash(&d["physical"]["cases"].to_string()),
                "acquisition load or budget changed",
            )?;
            analog::check_knowledge(&self.provenance["knowledge"])?;
        }
        if self.provenance["engine"] == "mixed_capture" {
            require(
                self.provenance["load_digest"] == hash(&d["mixed_cases"].to_string()),
                "module load cases changed",
            )?;
            carrier::mixed::verify(d)?;
        }
        if self.provenance["engine"] == "mcu_carrier" {
            require(
                d["regulation"]["limits"].is_object()
                    && d["physical"]["cases"].as_array().is_some_and(|c| {
                        if let Some(expected) = self.provenance.get("load_digest") {
                            (3..=8).contains(&c.len())
                                && *expected == hash(&d["physical"]["cases"].to_string())
                        } else {
                            c.len() == 3
                        }
                    }),
                "incomplete carrier regulation cases",
            )?;
        }
        let board = Board::compile(parse(&d["board"])?, &lib)?;
        let runs: Vec<Run> = parse(&d["routes"])?;
        require(board.key == d["key"], "stale deck")?;
        let edits = step
            .shifts
            .iter()
            .map(|s| {
                let p = board
                    .d
                    .parts
                    .iter()
                    .find(|p| p.id == s.id)
                    .ok_or("E_BRANCH unknown part")?;
                let Pt(x, y) = s.delta_um;
                require(
                    (x != 0 || y != 0)
                        && (-5000..=5000).contains(&x)
                        && (-5000..=5000).contains(&y),
                    "local shifts are nonzero and bounded by 5 mm",
                )?;
                Ok(Edit::Move {
                    id: s.id.clone(),
                    at: p.at.plus(s.delta_um),
                    rot: None,
                })
            })
            .collect::<Res<Vec<_>>>()?;
        trace.mark("source");
        let start = Instant::now();
        let (next, mut paths, mut delta) = local::apply(&board, &runs, &edits, meter, &lib)?;
        let surface = if self.provenance["engine"] == "module_assembly" {
            let moved = step.shifts.iter().map(|s| s.id.as_str()).collect();
            if let Some(conflict) = dft::motion::conflict(&next, &paths, &moved, &d["fixture"])? {
                meter.blocked = Some(parse(&conflict["net"])?);
                rejected.summary = json!({"risk":"fixture_conflict","probe_conflict":conflict,
                    "written":false,"artifacts":[],"qualified":false,"measured":false,"production":false,
                    "hint":"Keep the fixture fixed. Reduce the translation or move away from the contact."});
                // Offer a smaller preview, never submit a different displacement.
                if let [shift] = step.shifts.as_slice() {
                    let Pt(dx, dy) = shift.delta_um;
                    let smaller = Pt(dx / 2, dy / 2);
                    if smaller != Pt(0, 0) {
                        let mut suggestion = raw.clone();
                        suggestion["shifts"][0]["delta_um"] = json!(smaller);
                        rejected.summary["next"] =
                            json!({"op":"review_move","step":suggestion,"preview":true});
                    }
                }
                return Err("E_HDI fixed probe clearance".into());
            }
            local::probe::inspect(&next, &runs, &mut paths, &d["bypass"], meter, &mut delta)?
        } else {
            None
        };
        let local_us = start.elapsed().as_micros();
        trace.mark("local");
        let mut changed = d.clone();
        changed["key"] = json!(next.key);
        changed["base_key"] = json!(next.key);
        changed["board"] = json!(next.d);
        changed["routes"] = json!(paths);
        let review = trace.run(&json!({"op":"fabrication_review","design":changed,
            "fixture":d["fixture"],"detail":true,"repair":false}))?;
        require(
            review["ok"] == true && review["artifact"]["status"] == "ready",
            "global screening failed",
        )?;
        let candidate = &review["candidate"];
        require(
            candidate["contacts"] == d["contacts"]
                && candidate["fixture"] == d["fixture"]
                && candidate["key"] == next.key
                && candidate["routes"] == changed["routes"]
                && candidate["added"].as_array().is_some_and(Vec::is_empty),
            "fixture, access or copper changed outside local edit",
        )?;
        let mut full = self.provenance.clone();
        full["power"] = review["power"].clone();
        full["access"] = review["access"].clone();
        full["review"] = review;
        let mut assessment = None;
        if let Some(mut source) = basis {
            let (report, reused) = accuracy::confirm(&mut source, &changed, projection)?;
            trace.mark(if reused {
                "precision_reused"
            } else {
                "precision_solved"
            });
            require(
                report["status"] == "conditional",
                &format!("precision edit outside limits {report}"),
            )?;
            assessment = Some(report);
            full["design"] = source;
        } else {
            full["design"] = changed;
            if let Some(mux) = self.provenance.get("debug_mux") {
                full["design"]["mux"] = mux.clone();
            }
        }
        let mut state = State::assemble(&self.req, &full)?;
        if let Some(t) = assessment {
            state.screen["precision"] = t;
        }
        let prev = &self.current.index;
        require(
            state.index["projection"]["schematic_sha256"] == prev["projection"]["schematic_sha256"]
                && state.index["entries"]["cam/manifest.json"]
                    != prev["entries"]["cam/manifest.json"],
            "unexpected connectivity or unchanged CAM",
        )?;
        self.lineage(&mut state, &step.from, raw);
        state.index["scope"] = json!(
            "Edited source is the local pre-review copper. Re-run from the original brief and ordered moves. Upstream choice and electrical qualification are not re-established."
        );
        state.impact = Some(self.current.changes(
            &state,
            &board,
            &next,
            (&runs, &paths),
            delta["details"].take(),
        )?);
        if let Some(report) = surface {
            state.impact.as_mut().unwrap()["surface_estimate"] = report;
        }
        let mut info = state.report("candidate");
        info["local_us"] = json!(local_us);
        info["delta"] = delta;
        if let Some(m) = info["delta"].as_object_mut() {
            m.remove("details");
        }
        trace.mark("package");
        Ok((state, info))
    }
    fn advance(&mut self, raw: &Value, preview: bool, expected: Option<&str>, profile: bool) -> V {
        let step = if raw.get("changes").is_some() {
            None
        } else {
            Some(parse::<Step>(raw)?)
        };
        self.check(assembly::text(raw, "from")?)?;
        require(
            expected.is_none_or(|s| {
                !preview && s.len() == 64 && s.bytes().all(|b| b.is_ascii_hexdigit())
            }),
            "expected must be a commit revision",
        )?;
        require(
            step.as_ref().is_none_or(|s| {
                s.budget <= 100_000 && !s.shifts.is_empty() && s.shifts.len() <= 16
            }) && self.current.index["moves"]
                .as_array()
                .is_none_or(|v| v.len() < 16),
            "review move budget or depth",
        )?;
        let mut meter = local::Meter {
            cap: step.as_ref().map_or(0, |s| s.budget),
            ..Default::default()
        };
        let prior = self.preview.take().and_then(|p| p.matching(raw, expected));
        let (cases, solution, mut projection) = match prior {
            Some(Prepared::Rails(batch)) => (Some(batch), None, None),
            Some(Prepared::Modules(solved)) => (None, Some(solved), None),
            Some(Prepared::Precision(v)) => (None, None, Some(v)),
            None => (None, None, None),
        };
        let mut trace = fabrication::EditReview::new(preview, cases, profile);
        self.failure = None;
        let mut rejected = Rejection::default();
        let mut origin = None;
        let attempt = if let Some(step) = &step {
            self.attempt(
                step,
                raw,
                &mut meter,
                &mut trace,
                &mut projection,
                &mut rejected,
            )
        } else {
            self.recompile(raw, preview, expected.is_some(), solution, &mut rejected)
                .map(|(b, result)| {
                    origin = Some((b.req, b.provenance));
                    (b.current, result)
                })
        };
        let mut result = match attempt {
            Ok((candidate, mut result)) => {
                require(
                    expected.is_none_or(|s| candidate.index["revision"] == s),
                    "unexpected candidate revision",
                )?;
                if expected.is_none() {
                    result["impact"] = json!(candidate.impact);
                }
                let revision = &candidate.index["revision"];
                candidate.observe(if preview { "preview" } else { "updated" });
                result["next"] = if preview {
                    json!({"op":"review_move","step":raw,"expected":revision})
                } else {
                    json!({"op":"review_undo","revision":revision})
                };
                if !preview {
                    let previous = origin.map(|(req, provenance)| {
                        (
                            std::mem::replace(&mut self.req, req),
                            std::mem::replace(&mut self.provenance, provenance),
                        )
                    });
                    self.undo = Some(Undo {
                        state: std::mem::replace(&mut self.current, candidate),
                        origin: previous,
                    });
                    result["status"] = json!("updated");
                }
                result["committed"] = json!(!preview);
                result
            }
            Err(reason) => {
                self.current.observe("rejected");
                let mut r = self.current.report("rejected");
                r["ok"] = json!(false);
                r["committed"] = json!(false);
                r["rejection"] = json!(reason);
                if reason.starts_with("E_MODULE_")
                    || reason.starts_with("E_MODULE ")
                    || reason.starts_with("E_AUTO ")
                {
                    let mut d = crate::edit::error(&reason);
                    r["rejection"] = d.as_object_mut().unwrap().remove("error").unwrap();
                    r["diagnostic"] = d;
                }
                r["blocked"] = json!(meter.blocked);
                if !rejected.summary.is_null() {
                    if let Some(snapshot) = rejected.failure {
                        let mut next = rejected.summary["next"].take();
                        next["op"] = json!("review_read");
                        next["revision"] = r["revision"].clone();
                        r["next"] = next;
                        self.failure = Some(snapshot);
                    } else if rejected.summary["risk"] == "fixture_conflict"
                        && rejected.summary["next"].is_object()
                    {
                        r["next"] = rejected.summary["next"].take();
                    }
                    rejected.summary.as_object_mut().unwrap().remove("next");
                    r["candidate"] = rejected.summary;
                }
                r
            }
        };
        trace.report(&mut result);
        if step.is_some() && preview && result["ok"] == true {
            let revision = parse(&result["revision"])?;
            self.preview = projection
                .map(Prepared::Precision)
                .or_else(|| trace.finish().map(Prepared::Rails))
                .map(|prepared| Preview {
                    step: raw.to_string(),
                    revision,
                    prepared,
                });
        }
        if step.is_some() {
            result["expanded"] = json!(meter.work);
        }
        result["head"] = self.current.index["revision"].clone();
        Ok(result)
    }
}

impl Live {
    pub(in crate::hdi) fn request(&mut self, q: &Value) -> V {
        let start = Instant::now();
        if q["op"] == "review_read" && q.get("select").is_some() {
            let current = &self.0.as_ref().ok_or("E_PACKAGE no active review")?.current;
            return readonly::selected::read(
                q,
                "review_read",
                &hash(&current.index.to_string()),
                &current.index,
                &current.design,
            );
        }
        let command = parse::<Command>(q)?;
        let summarize = matches!(
            command,
            Command::Open { .. } | Command::Move { .. } | Command::Undo { .. }
        );
        let mut r = match command {
            Command::Open { package } => {
                require(
                    self.0.is_none(),
                    "close the current review before opening another",
                )?;
                let branch = Branch::begin(&package)?;
                branch.current.observe("opened");
                let r = branch.current.report("opened");
                self.0 = Some(branch);
                r
            }
            other => {
                let b = self.0.as_mut().ok_or("E_PACKAGE no active review")?;
                match other {
                    Command::Read {
                        revision,
                        file,
                        net,
                        offset,
                        changes_from,
                        report_sha256,
                        diagnostic_sha256,
                        diagnostic,
                    } => {
                        b.check(&revision)?;
                        match (
                            file,
                            net,
                            offset,
                            changes_from,
                            report_sha256,
                            diagnostic_sha256,
                            diagnostic,
                        ) {
                            (None, None, None, None, Some(digest), None, None) => {
                                b.details(&digest)?
                            }
                            (None, None, None, None, None, Some(digest), Some(view)) => {
                                let mut reply = b
                                    .failure
                                    .as_ref()
                                    .ok_or("E_PACKAGE no rejected candidate")?
                                    .report(&digest, &view)?;
                                reply["head"] = json!(revision);
                                reply
                            }
                            (file, None, None, None, None, None, None) => {
                                b.current.read(file.as_deref())?
                            }
                            (None, Some(net), offset, None, None, None, None) => {
                                b.current.net(&net, offset.unwrap_or(0))?
                            }
                            (None, None, None, Some(from), None, None, None) => {
                                b.current.changes_from(&from)?
                            }
                            _ => return Err("E_PACKAGE conflicting review selectors".into()),
                        }
                    }
                    Command::Move {
                        step,
                        preview,
                        expected,
                        profile,
                    } => {
                        let step = if step == "preview" {
                            require(!preview, "preview reference requires commit")?;
                            b.preview_step(expected.as_deref())?
                        } else {
                            step
                        };
                        b.advance(&step, preview, expected.as_deref(), profile)?
                    }
                    Command::Undo { revision } => {
                        b.check(&revision)?;
                        let u = b.undo.take().ok_or("E_PACKAGE no rollback")?;
                        b.current = u.state;
                        if let Some((req, provenance)) = u.origin {
                            b.req = req;
                            b.provenance = provenance;
                        }
                        b.preview = None;
                        b.failure = None;
                        b.current.observe("restored");
                        b.current.report("restored")
                    }
                    Command::Close { revision } => {
                        b.check(&revision)?;
                        self.0 = None;
                        json!({"ok":true,"status":"closed","revision":revision})
                    }
                    Command::Open { .. } => unreachable!(),
                }
            }
        };
        if summarize && let Some(b) = &mut self.0 {
            r = b.concise(r);
        }
        r["elapsed_us"] = json!(start.elapsed().as_micros());
        Ok(r)
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Replay {
    op: String,
    package: Value,
    moves: Vec<Value>,
    expected: String,
}
pub(in crate::hdi) fn replay(q: &Value, out: Option<&Path>) -> V {
    let req: Replay = parse(q)?;
    require(
        req.op == "review_replay"
            && (1..=16).contains(&req.moves.len())
            && out.is_none_or(|p| !p.exists()),
        "move count or output path",
    )?;
    let mut b = Branch::begin(&req.package)?;
    let mut solved = 0;
    for raw in req.moves {
        let result = b.advance(&raw, false, None, false)?;
        if let Some(cases) = result.get("rail_cases") {
            require(
                cases["reused"] == 0,
                "cold replay must solve every rail case",
            )?;
            solved += parse::<usize>(&cases["solved"])?;
        }
        if result["ok"] != true {
            return Ok(result);
        }
    }
    b.check(&req.expected)?;
    let mut result = b.current.report("replayed");
    if solved > 0 {
        result["rail_cases"] = json!({"solved":solved,"reused":0});
    }
    result["written"] = json!(out.is_some());
    if let Some(folder) = out {
        b.current.write(folder)?;
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn reuse_requires_the_exact_step_and_guard() {
        let step = json!({"from":"parent","shifts":[{"id":"J","delta_um":[50,10]}],"budget":30});
        let preview = || Preview {
            revision: "target".into(),
            step: step.to_string(),
            prepared: Prepared::Rails(Default::default()),
        };
        assert!(preview().matching(&step, Some("target")).is_some());
        assert!(preview().matching(&step, None).is_none());
        assert!(preview().matching(&step, Some("foreign")).is_none());
        for field in ["from", "shifts", "budget"] {
            let mut other = step.clone();
            other[field] = Value::Null;
            assert!(preview().matching(&other, Some("target")).is_none());
        }
    }
    #[test]
    fn bad_commands_do_not_make_a_revision() {
        let mut live = Live::default();
        for cmd in [
            json!({"op":"review_move","step":{"from":"x","budget":20,"shifts":[]}}),
            json!({"op":"review_undo","revision":"x"}),
            json!({"op":"review_read","revision":"x","file":"../../x"}),
            json!({"op":"review_open","package":{"op":"solve"}}),
            json!({"op":"review_close","revision":"x"}),
        ] {
            assert!(live.request(&cmd).is_err());
            assert!(live.0.is_none());
        }
    }
    #[test]
    fn edit_must_be_a_request_not_copper() {
        for s in [
            json!({"from":"x","shifts":[],"budget":1,"routes":[]}),
            json!({"from":"x","shifts":[{"id":"X","delta_um":[1,1],"at":[0,0]}],"budget":1}),
            json!({"from":"x","shifts":[{"id":"X","delta_um":[0.5,0]}],"budget":1}),
        ] {
            assert!(parse::<Step>(&s).is_err());
        }
    }
}
