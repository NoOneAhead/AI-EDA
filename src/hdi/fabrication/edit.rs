//! Instrument only the live edit path. Nothing here is serialized in the
//! board, receipt, or CAM. A case batch never enters a request or undo state.
use super::*;

#[cfg_attr(test, derive(Default))]
pub(in crate::hdi) struct Batch {
    key: String,
    rows: Vec<Value>,
}

#[derive(Default)]
pub(in crate::hdi) struct EditReview {
    capture: bool,
    batch: Option<Batch>,
    solved: usize,
    reused: usize,
    last: Option<Instant>,
    phases: Map<&'static str, u128>,
    cases: Vec<u128>,
    pub(super) workers: usize,
    breakdown: Vec<Value>,
}

impl EditReview {
    pub(in crate::hdi) fn new(preview: bool, previous: Option<Batch>, profile: bool) -> Self {
        Self {
            capture: preview,
            batch: previous,
            last: profile.then(Instant::now),
            ..Self::default()
        }
    }

    pub(in crate::hdi) fn run(&mut self, q: &Value) -> V {
        review(q, None, false, self)
    }

    pub(in crate::hdi) fn mark(&mut self, name: &'static str) {
        if let Some(last) = &mut self.last {
            let now = Instant::now();
            self.phases
                .insert(name, now.duration_since(*last).as_micros());
            *last = now;
        }
    }

    pub(in crate::hdi) fn report(&self, reply: &mut Value) {
        if self.solved + self.reused > 0 {
            reply["rail_cases"] = json!({"solved":self.solved,"reused":self.reused});
        }
        if self.last.is_some() {
            reply["phases_us"] = json!(self.phases);
            reply["rail_us"] = json!(self.cases);
            reply["rail_workers"] = json!(self.workers);
            reply["rail_phases_us"] = json!(self.breakdown);
        }
    }

    pub(in crate::hdi) fn finish(self) -> Option<Batch> {
        self.batch.filter(|b| self.capture && !b.rows.is_empty())
    }

    // Bind the complete post-DFT solver inputs. Board::key includes the deck,
    // resolved process and pin geometry. The original request also covers the
    // pre-DFT copper, fixture, limits and every case in order.
    pub(super) fn bind(&mut self, board: &str, runs: &[Run], request: &Value, count: usize) {
        if !self.capture && self.batch.is_none() {
            return;
        }
        let key = hash(&json!([board, runs, request]).to_string());
        self.batch = if self.capture {
            Some(Batch {
                key,
                rows: Vec::with_capacity(count),
            })
        } else {
            self.batch.take().filter(|b| {
                b.key == key
                    && b.rows.len() == count
                    && b.rows
                        .iter()
                        .all(|r| r["board"] == board && r["converged"] == true && r["ok"] == true)
            })
        };
    }

    pub(super) fn reusing(&self) -> bool {
        !self.capture && self.batch.is_some()
    }
    pub(super) fn profiled(&self) -> bool {
        self.last.is_some()
    }

    pub(super) fn case(
        &mut self,
        index: usize,
        solve: impl FnOnce() -> Option<physics::rail::batch::Sample>,
    ) -> V {
        let value = if !self.capture
            && let Some(batch) = &mut self.batch
        {
            self.reused += 1;
            if self.last.is_some() {
                self.cases.push(0);
            }
            batch.rows[index].take()
        } else {
            self.solved += 1;
            let (answer, timing) = solve().ok_or("E_RAIL missing case")?;
            if let Some(row) = timing {
                self.cases.push(parse(&row["total"])?);
                self.breakdown.push(row);
            }
            let v = answer?;
            if let Some(batch) = &mut self.batch {
                batch.rows.push(v.clone());
            }
            v
        };
        Ok(value)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fixture() -> (Value, Vec<Run>) {
        let req = json!({"fixture":{"opening":600},"design":{"physical":{"cases":[
            {"conditions":{"voltage":3.3}},{"conditions":{"voltage":3.4}}
        ]}}});
        let run = Run {
            net: "feed".into(),
            lines: vec![(Pt(0, 0), Pt(100, 0), 1)],
            ..Run::default()
        };
        (req, vec![run])
    }

    fn captured() -> Batch {
        let (q, runs) = fixture();
        let mut t = EditReview::new(true, None, false);
        t.bind("a", &runs, &q, 2);
        for i in 0..2 {
            t.case(i, || {
                Some((
                    Ok(json!({"board":"a","ok":true,"converged":true,"case":i})),
                    None,
                ))
            })
            .unwrap();
        }
        t.finish().unwrap()
    }

    #[test]
    fn exact_inputs_consume_a_whole_batch_without_solving() {
        let (q, runs) = fixture();
        let mut t = EditReview::new(false, Some(captured()), true);
        t.bind("a", &runs, &q, 2);
        for i in 0..2 {
            assert_eq!(t.case(i, || panic!("unexpected solve")).unwrap()["case"], i);
        }
        t.mark("power");
        let mut report = json!({});
        t.report(&mut report);
        assert_eq!(report["rail_cases"], json!({"solved":0,"reused":2}));
        assert!(report["phases_us"]["power"].is_number());
        assert_eq!(report["rail_us"], json!([0, 0]));
        assert_eq!(report["rail_workers"], 0);
        assert_eq!(report["rail_phases_us"], json!([]));
        assert!(t.finish().is_none());
    }

    #[test]
    fn changed_inputs_and_incomplete_batches_solve_every_case() {
        let (q, runs) = fixture();
        for change in 0..10 {
            let mut batch = captured();
            let mut request = q.clone();
            let mut copper = runs.clone();
            let mut board = "a";
            match change {
                0 => board = "b",
                1 => copper[0].lines[0].1 = Pt(90, 0),
                2 => {
                    copper[0].width_um.insert(0, 250);
                }
                3 => request["fixture"]["opening"] = json!(550),
                4 => {
                    request["design"]["physical"]["cases"][0]["conditions"]["voltage"] = json!(3.31)
                }
                5 => request["design"]["physical"]["cases"]
                    .as_array_mut()
                    .unwrap()
                    .reverse(),
                6 => {
                    batch.rows.pop();
                }
                7 => batch.rows[1]["converged"] = json!(false),
                8 => batch.rows[1]["ok"] = json!(false),
                _ => batch.rows[1]["board"] = json!("foreign"),
            }
            let mut t = EditReview::new(false, Some(batch), false);
            t.bind(board, &copper, &request, 2);
            for i in 0..2 {
                assert_eq!(
                    t.case(i, || Some((Ok(json!("fresh")), None))).unwrap(),
                    "fresh"
                );
            }
            assert_eq!((t.solved, t.reused), (2, 0));
            let mut reply = json!({});
            t.report(&mut reply);
            for key in ["phases_us", "rail_us", "rail_phases_us", "rail_workers"] {
                assert!(reply.get(key).is_none());
            }
            assert!(t.finish().is_none());
        }
    }
}
