//! One isolated, revisioned electrical laboratory per MCP session.
use super::*;
#[derive(Default)]
pub struct Lab {
    rev: u64,
    board_result: Option<(String, Value)>,
    root: Option<Value>,
    undo: Option<Value>,
    previous: Option<(String, Value, Value)>,
    solver: Solver,
    topology: Option<Circuit>,
    bias: Option<State>,
}
fn equal(a: &Value, b: &Value) -> bool {
    if let (Some(x), Some(y)) = (a.as_f64(), b.as_f64()) {
        return (x - y).abs() <= 1e-10 + 1e-8 * x.abs().max(y.abs());
    }
    if let (Some(x), Some(y)) = (a.as_object(), b.as_object()) {
        return x.len() == y.len() && x.iter().all(|(k, v)| y.get(k).is_some_and(|w| equal(v, w)));
    }
    if let (Some(x), Some(y)) = (a.as_array(), b.as_array()) {
        return x.len() == y.len() && x.iter().zip(y).all(|(v, w)| equal(v, w));
    }
    a == b
}
pub fn patch(root: &mut Value, q: &Value) -> Res<Value> {
    let mut changes = q.get("set").cloned().unwrap_or(json!({}));
    if let Some(goal) = q.get("synthesize") {
        let solution = synth::synth(goal)?;
        if solution["status"] != "pass" {
            return Err("E_TARGET infeasible".into());
        }
        let selected = &solution["candidates"][0]["set"];
        for (key, x) in selected.as_object().ok_or("E_MODEL empty candidate")? {
            if key == "mpn" {
                return Err("E_UNSUPPORTED LDO requires device pin remapping".into());
            }
            let id = q["map"][key].as_str().unwrap_or(key);
            changes
                .as_object_mut()
                .ok_or("E_QUERY set")?
                .insert(id.into(), x.clone());
        }
    }
    if !changes.as_object().ok_or("E_QUERY set")?.is_empty() {
        study::change(root, &changes)?
    }
    Ok(changes)
}
impl Lab {
    pub fn board(&mut self, s: &crate::engine::Snapshot, q: &Value) -> Res<Value> {
        if q["op"] == "pcb" {
            return physical(s, q);
        }
        if !matches!(q["op"].as_str(), Some("dc" | "measure" | "ac" | "tran"))
            || q["waveform"] == true
            || q["matrix"] == true
        {
            return cli(&s.code, q);
        }
        // Re-read seals and compare all electrical inputs, independent of positions.
        let mut ir = board::bind(&crate::lang::compile(&s.code, true)?, &s.code, q)?;
        ir.as_object_mut().unwrap().remove("design");
        let key = hash(&json!([ir, q]).to_string());
        if let Some((k, v)) = &self.board_result
            && k == &key
        {
            let mut out = v.clone();
            out["trace"]["design"] = json!(hash(&s.code));
            out["reuse"] = json!({"electrical":true});
            return Ok(out);
        }
        let v = cli(&s.code, q)?;
        self.board_result = Some((key, v.clone()));
        Ok(v)
    }
    pub fn request(&mut self, q: &Value) -> Res<Value> {
        let commit = q["commit"] == true;
        let rollback = q["op"] == "rollback";
        if (commit || rollback || q.get("base").is_some()) && q["base"].as_u64() != Some(self.rev) {
            return Err(format!("E_STALE lab base={}", self.rev));
        }
        if rollback {
            self.root = Some(self.undo.take().ok_or("E_EMPTY no electrical rollback")?);
            self.rev += 1;
            return Ok(json!({"status":"restored","lab_rev":self.rev}));
        }
        if matches!(q["op"].as_str(), Some("synthesize" | "optimize")) {
            return synth::synth(q);
        }
        let mut root = q
            .get("circuit")
            .or(self.root.as_ref())
            .ok_or("E_EMPTY circuit")?
            .clone();
        if !root.is_object() {
            return Err("E_MODEL circuit object".into());
        }
        let query = Value::Object(
            q.as_object()
                .ok_or("E_QUERY query object")?
                .iter()
                .filter(|(key, _)| {
                    !matches!(
                        key.as_str(),
                        "base"
                            | "commit"
                            | "circuit"
                            | "set"
                            | "map"
                            | "synthesize"
                            | "compare"
                            | "verify"
                    )
                })
                .map(|(k, v)| (k.clone(), v.clone()))
                .collect(),
        );
        let changes = patch(&mut root, q)?;
        let single = matches!(
            query["op"].as_str(),
            None | Some("dc" | "measure" | "tran" | "ac" | "analyze")
        );
        if !single {
            if commit {
                return Err("E_QUERY commit requires one operating analysis".into());
            }
            return cli(&root.to_string(), &query);
        }
        let mut scoped;
        let source = if query.get("scope").is_some() {
            scoped = root.clone();
            board::scope(&mut scoped, &query)?;
            &scoped
        } else {
            &root
        };
        let serialized = source.to_string();
        if serialized.len() > 524288 {
            return Err("E_LIMIT lab circuit".into());
        }
        let mut report = if let Some((past, prev, answer)) = &self.previous
            && *past == serialized
            && *prev == query
        {
            let mut v = answer.clone();
            v["reuse"] = json!({"result":true});
            v
        } else {
            let prepared = study::prepare(source)?;
            let bound = self
                .topology
                .as_ref()
                .map(|old| old.rebind(source, &prepared))
                .transpose()?
                .flatten();
            let same = bound.is_some();
            let c = if let Some(c) = bound {
                c
            } else {
                Circuit::from_parts(source, prepared)?
            };
            if !same {
                self.solver = Solver::default();
                self.bias = None
            }
            self.solver.stats = Stats::default();
            let unchanged = self.topology.as_ref().filter(|_| same).map_or(0, |old| {
                old.parts
                    .iter()
                    .zip(&c.parts)
                    .filter(|(x, y)| x.opt == y.opt && x.v == y.v && x.aux == y.aux)
                    .count()
            });
            let warm = !matches!(query["op"].as_str(), Some("ac" | "tran"))
                && same
                && self.bias.is_some()
                && c.parts
                    .iter()
                    .any(|d| matches!(d.kind, Kind::Diode | Kind::Led));
            let (mut result, state) = analyze(&c, &query, &mut self.solver, self.bias.as_ref())?;
            result["trace"] = trace_input(&serialized, &query, c.temp);
            result["reuse"] = json!({"result":false,"structure":same,"unchanged":unchanged,"branches":c.parts.len(),"warm_start":warm});
            self.topology = Some(c);
            self.bias = Some(state);
            if query["waveform"] != true && query["matrix"] != true {
                self.previous = Some((serialized, query.clone(), result.clone()))
            }
            result
        };
        if q["verify"] == true
            || commit
            || report["reuse"]["structure"] == true
            || report["reuse"]["result"] == true
        {
            let cold = run(source, &query)?;
            if !equal(&cold["metrics"], &report["metrics"])
                || cold["status"] != report["status"]
                || !equal(&cold["checks"], &report["checks"])
                || !equal(&cold["waveform"], &report["waveform"])
                || !equal(&cold["matrix"], &report["matrix"])
            {
                return Err("E_INCONSISTENT cold recomputation disagrees".into());
            }
            report["cold_verified"] = json!(true);
        }
        if q["compare"] == true
            && let Some(prev) = &self.root
        {
            let mut original = prev.clone();
            board::scope(&mut original, &query)?;
            let r = run(&original, &query)?;
            let mut delta = json!({});
            if let Some(metrics) = report["metrics"].as_object() {
                for (key, v) in metrics {
                    if let (Some(x), Some(y)) = (v.as_f64(), r["metrics"][key].as_f64()) {
                        delta[key] = json!(x - y)
                    }
                }
            }
            report["delta"] = delta
        }
        if commit && report["status"] == "pass" {
            self.undo = self.root.replace(root);
            self.rev += 1;
            report["committed"] = json!(true)
        }
        report["set"] = changes;
        report["lab_rev"] = json!(self.rev);
        Ok(report)
    }
}
