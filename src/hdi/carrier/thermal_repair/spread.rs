//! Conditional, budgeted copper changes. Each new revision invalidates
//! the previous set of thermal checks. A changed route is never committed.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    board: Deck,
    routes: Vec<Run>,
    bypass: Value,
    conditions: Value,
    pitches_um: Vec<i32>,
    evaluations: usize,
    #[serde(default)]
    detail: bool,
}
fn key(r: &[Run]) -> String {
    hash(&json!(r).to_string())
}
fn pitches(v: &[i32], size: Pt, limit: usize) -> Res<()> {
    require(
        !v.is_empty()
            && v.len() <= 4
            && (1..=12).contains(&limit)
            && v.windows(2).all(|w| w[0] < w[1])
            && v.iter()
                .all(|p| (100..=1500).contains(p) && size.0 % p == 0 && size.1 % p == 0),
        "ascending distinct pitches and positive bounded budget",
    )
}

fn check_board(b: &Board, r: &[Run], bypass: &Value) -> Res<()> {
    require(b.verify(r)?.is_empty(), "spread candidate connectivity")?;
    fanout::check_bypass(b, r, bypass)?;
    require(
        route::power_audit(b, r)?["ok"] == true,
        "spread power paths",
    )
}

struct Job<'a> {
    b: &'a Board,
    protected: Set<String>,
    watts: Map<String, f64>,
    bypass: &'a Value,
}
impl Job<'_> {
    fn proposals(
        &self,
        runs: &[Run],
        hot: Pt,
        pitch: i32,
        log: &mut Vec<Value>,
    ) -> Option<Vec<Run>> {
        for turn in 0..4 {
            let trial = if turn == 0 {
                elbow::bend(self.b, runs, hot, &self.watts, &self.protected)
            } else {
                foot::shifted(self.b, runs, hot, pitch, &self.watts, [0, 2, 3][turn - 1])
            };
            let mut row = json!({"option":turn,"before":key(runs)});
            let checked = trial.and_then(|(next, note)| {
                row["change"] = note;
                check_board(self.b, &next, self.bypass)?;
                let slots = slot_guard::screen(self.b, runs, &next)?;
                row["slots"] = slots;
                require(row["slots"]["admissible"] == true, "surface slot rejection")?;
                row["after"] = json!(key(&next));
                row["changed"] = json!(
                    next.iter()
                        .zip(runs)
                        .filter_map(|(n, r)| (n != r).then_some(n))
                        .collect::<Vec<_>>()
                );
                Ok(next)
            });
            match checked {
                Ok(v) => {
                    log.push(row);
                    return Some(v);
                }
                Err(e) => {
                    row["rejected"] = json!(e);
                    log.push(row)
                }
            }
        }
        None
    }
}

pub(in crate::hdi) fn run(q: &Value) -> V {
    let r: Request = parse(q)?;
    pitches(&r.pitches_um, r.board.size, r.evaluations)?;
    let c = &r.conditions;
    require(
        r.op == "thermal_spread"
            && c["heat_model"] == "slices"
            && c["pitch_um"] == r.pitches_um[0]
            && c["plane_refinement"] == 1,
        "expected first slice pitch, plane refinement one",
    )?;
    let b = Board::compile(r.board, &library()?)?;
    check_board(&b, &r.routes, &r.bypass)?;
    let order = priority(&b, &r.bypass, std::slice::from_ref(c), &[], &[])?;
    let job = Job {
        b: &b,
        protected: order.protected,
        watts: parse(&c["watts"])?,
        bypass: &r.bypass,
    };
    let mut runs = r.routes.clone();
    let mut rows = vec![];
    let mut revision = 0;
    let mut clean = 0;
    let mut status = "evaluation_limit";
    for _ in 0..r.evaluations {
        let pitch = r.pitches_um[clean];
        let mut condition = c.clone();
        condition["pitch_um"] = json!(pitch);
        let v = physics::rail::audit(
            &b,
            &runs,
            &json!({"op":"rail_audit","conditions":condition}),
        )?;
        require(
            v["board"] == b.key
                && v["converged"] == true
                && v["heat_model"] == "slices"
                && v["pitch_um"] == pitch
                && number(&v, "balance_w")?.abs() < 1e-7,
            "unusable thermal result",
        )?;
        let mut row = json!({"revision":revision,"copper":key(&runs),"pitch_um":pitch,
            "rise_k":v["max_rise_k"],"hotspot":v["hotspot"],"margin_k":v["thermal_margin_k"],
            "balance_w":v["balance_w"],"ok":v["ok"]});
        if v["ok"] == true {
            clean += 1;
            rows.push(row);
            if clean == r.pitches_um.len() {
                status = if revision == 0 {
                    "unchanged"
                } else {
                    "candidate_requires_review"
                };
                break;
            }
            continue;
        }
        let (hot, layer, _): (Pt, usize, f64) = parse(&v["hotspot"])?;
        if layer != 1
            || number(&v, "thermal_margin_k")? >= 0.
            || revision >= 2
            || rows.len() + 1 == r.evaluations
        {
            status = if rows.len() + 1 == r.evaluations {
                "evaluation_limit"
            } else {
                "unresolved"
            };
            rows.push(row);
            break;
        }
        let mut attempts = vec![];
        let trial = job.proposals(&runs, hot, pitch, &mut attempts);
        row["attempts"] = json!(attempts);
        rows.push(row);
        let Some(next) = trial else {
            status = "no_legal_change";
            break;
        };
        revision += 1;
        clean = 0;
        runs = next;
    }
    let ok = clean == r.pitches_um.len();
    let mut reply = json!({"ok":ok,"status":status,"board":b.key,"initial":key(&r.routes),"final":key(&runs),
        "evaluations":rows.len(),"budget":r.evaluations,"changes":revision,"final_checked":clean,
        "adopted":false,"qualified":false,"measured":false,"production":false,
        "scope":"Conditional slice model only. Pending independent CAM, assembly, terminal bounds, model and convergence review."});
    if r.detail {
        reply["trace"] = json!(rows);
        reply["routes"] = json!(runs);
    }
    Ok(reply)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn no_duplicate_or_skipped_budget() {
        let size = Pt(50000, 30000);
        assert!(pitches(&[200, 250, 500], size, 6).is_ok());
        for v in [&[][..], &[0], &[250, 250], &[500, 250], &[101]] {
            assert!(pitches(v, size, 6).is_err())
        }
        for n in [0, 13, usize::MAX] {
            assert!(pitches(&[250], size, n).is_err())
        }
    }
}
