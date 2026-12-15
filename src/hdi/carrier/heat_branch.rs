//! Candidate-only copper spreading. No route, pin, or board ID is implicit.
use super::*;
mod neck;
mod side;
#[cfg(test)]
mod tests;

#[derive(Deserialize, PartialEq, Eq, Clone, Copy)]
#[serde(rename_all = "snake_case")]
enum Mode {
    Collar,
    Side,
    Both,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Sample {
    pin: String,
    at: Pt,
    layer: usize,
    pitch_um: i32,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Limits {
    arms: usize,
    steps: usize,
    checks: usize,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Policy {
    width_um: i32,
    mask_shift_um: i32,
    via_mask_um: i32,
}

type Link = (String, String, i32, i32);
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    mode: Mode,
    board: Deck,
    routes: Vec<Run>,
    bypass: Vec<Link>,
    hotspots: Vec<Sample>,
    fixed: Vec<String>,
    budget: Limits,
    process: Policy,
}

#[derive(Default, Serialize)]
struct Search {
    eligible: usize,
    examined: usize,
    checked: usize,
    truncated: bool,
    excluded: Map<String, usize>,
    rejected: Vec<Value>,
}

impl Search {
    fn reject(&mut self, reason: &str) {
        *self.excluded.entry(reason.to_owned()).or_default() += 1;
    }

    fn review(&mut self, job: &Job<'_>, next: Vec<Run>, action: Value) -> Option<Proposal> {
        if self.checked >= job.limit.checks {
            self.truncated = true;
            return None;
        }
        self.checked += 1;
        match job
            .check(&next)
            .and_then(|_| slot_guard::screen(job.b, job.initial, &next))
        {
            Ok(slots) if slots["admissible"] == true => Some(Proposal {
                routes: next,
                action,
                slots,
            }),
            Ok(slots) => {
                self.reject("slot");
                self.rejected.push(json!({"action":action,"slots":slots}));
                None
            }
            Err(reason) => {
                if reason.contains("budget") {
                    self.truncated = true
                }
                self.reject("verification");
                self.rejected.push(json!({"action":action,"reason":reason}));
                None
            }
        }
    }
}

struct Proposal {
    routes: Vec<Run>,
    action: Value,
    slots: Value,
}

struct Job<'a> {
    b: &'a Board,
    initial: &'a [Run],
    links: &'a [Link],
    votes: Map<String, usize>,
    fixed: Set<&'a str>,
    limit: &'a Limits,
    policy: &'a Policy,
}

impl Job<'_> {
    fn check(&self, routes: &[Run]) -> Res<()> {
        require(self.b.verify(routes)?.is_empty(), "open supply candidate")?;
        fanout::check_bypass(self.b, routes, &json!(self.links))?;
        require(
            route::power_audit(self.b, routes)?["ok"] == true,
            "supply paths",
        )?;
        Ok(())
    }

    fn candidates(&self, mode: Mode, search: &mut Search) -> Res<Option<Proposal>> {
        if self.limit.arms == 0 || self.limit.checks == 0 {
            search.truncated = true;
            return Ok(None);
        }
        if self
            .b
            .d
            .rules
            .power
            .as_ref()
            .and_then(|p| p["spread_max_um"].as_i64())
            .is_none_or(|v| v < i64::from(self.policy.width_um))
        {
            search.reject("width_policy");
            return Ok(None);
        }
        let mut arms = neck::find(self, mode, search)?;
        if arms.is_empty() {
            return Ok(None);
        }
        if mode == Mode::Side {
            return side::propose(self, self.initial, &arms, search);
        }
        let mut routes = self.initial.to_vec();
        neck::form(&mut routes, &mut arms);
        if mode == Mode::Collar {
            search.examined += 1;
            return Ok(search.review(self, routes, json!({"spines":arms})));
        }
        neck::rank(&mut arms);
        side::propose(self, &routes, &arms, search)
    }
}

fn envelope(s: Shape, d: i32) -> Shape {
    if s.radius > 0 {
        // Include the full square registration envelope even on a round opening.
        let margin = s.radius + d;
        Shape {
            lo: s.lo.minus(Pt(margin, margin)),
            hi: s.hi.plus(Pt(margin, margin)),
            radius: 0,
            diagonal: 0,
        }
    } else {
        Shape {
            lo: s.lo.minus(Pt(d, d)),
            hi: s.hi.plus(Pt(d, d)),
            ..s
        }
    }
}

fn samples(b: &Board, rows: &[Sample]) -> Res<Map<String, usize>> {
    require(
        !rows.is_empty() && rows.len() <= 4096,
        "hotspot sample count",
    )?;
    let mut votes = Map::new();
    for row in rows {
        let p = b
            .pins
            .iter()
            .find(|p| p.id == row.pin)
            .ok_or("E_BRANCH unknown source")?;
        require(
            row.layer == p.l
                && row.layer == 1
                && (1..=30000).contains(&row.pitch_um)
                && (0..=b.d.size.0).contains(&row.at.0)
                && (0..=b.d.size.1).contains(&row.at.1),
            "hotspot location",
        )?;
        let h = row.pitch_um;
        let s = p.shape();
        require(
            s.radius == 0
                && 2 * s.lo.0 < 2 * row.at.0 + h
                && 2 * s.hi.0 > 2 * row.at.0 - h
                && 2 * s.lo.1 < 2 * row.at.1 + h
                && 2 * s.hi.1 > 2 * row.at.1 - h,
            "hotspot must overlap rectangular source",
        )?;
        *votes.entry(row.pin.clone()).or_default() += 1;
    }
    Ok(votes)
}

fn limits(v: &Limits, p: &Policy) -> Res<()> {
    require(
        v.arms <= 32 && v.steps <= 128 && v.checks <= 64,
        "branch budget cap",
    )?;
    require(
        between(p.width_um)
            && p.width_um <= 1600
            && (0..=500).contains(&p.mask_shift_um)
            && (1..=3000).contains(&p.via_mask_um)
            && p.via_mask_um >= p.mask_shift_um,
        "branch process",
    )
}

pub(in crate::hdi) fn run(q: &Value) -> V {
    let r: Request = parse(q)?;
    require(r.op == "heat_branch", "branch operation")?;
    limits(&r.budget, &r.process)?;
    let b = Board::compile(r.board, &library()?)?;
    let fixed: Set<_> = r.fixed.iter().map(String::as_str).collect();
    require(
        fixed.len() == r.fixed.len() && fixed.iter().all(|id| b.pins.iter().any(|p| p.id == *id)),
        "fixed terminal",
    )?;
    let mut seen = Set::new();
    require(
        !r.bypass.is_empty()
            && r.bypass.len() <= 256
            && r.bypass.iter().all(|(a, z, x, y)| {
                a != z && *x > 0 && *y > 0 && seen.insert((a.min(z), a.max(z)))
            }),
        "bypass declarations",
    )?;
    let job = Job {
        b: &b,
        initial: &r.routes,
        links: &r.bypass,
        votes: samples(&b, &r.hotspots)?,
        fixed,
        limit: &r.budget,
        policy: &r.process,
    };
    job.check(job.initial)?;
    let mut search = Search::default();
    let proposal = job.candidates(r.mode, &mut search)?;
    let changed = proposal.is_some();
    let status = if changed {
        "candidate_requires_replay"
    } else if search.truncated {
        "budget_exhausted"
    } else {
        "no_feasible_branch"
    };
    let (routes, actions, slots) = match proposal {
        Some(p) => (p.routes, p.action, p.slots),
        None => (r.routes.clone(), Value::Null, Value::Null),
    };
    Ok(
        json!({"ok":changed,"status":status,"changed":changed,"board_key":b.key,
        "initial":hash(&json!(r.routes).to_string()),"proposed":hash(&json!(routes).to_string()),
        "sources":job.votes,"fixed":r.fixed,"budget":r.budget,"process":r.process,
        "actions":actions,"routes":routes,"slots":slots,"search":search,"qualified":false,"adopted":false,
        "requires":["thermal","ordered_power_cuts","port_voltage","cam","assembly","test_access"],
        "scope":"Conditional surface candidate. Explicit hotspot support, geometric connectivity, supply paths and declared bypass limits only."}),
    )
}
