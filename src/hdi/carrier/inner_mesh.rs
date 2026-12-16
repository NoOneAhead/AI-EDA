//! Optional grounded copper on signal-bearing inner layers of routed power boards.
//! Placement, existing widths, drills and all original centrelines are immutable.
//! The geometry proposal is not a residual-copper, SI, PI or EMC qualification.
use super::*;
use std::cmp::Reverse;

mod graph;
mod scan;

type Edge = (Pt, Pt);
const OFFSETS: usize = 5;
const STRIDE: i32 = 4;
const SEGMENTS: usize = 8192;
const DRILL_ALLOWANCE: i32 = 109;
const REACH: i64 = 50_000; // exploration ceiling on centre distance, not a supplier rule

struct Plan {
    lines: Vec<Edge>,
    roots: Set<Pt>,
    longest: i64,
}
impl Plan {
    fn length(&self) -> i64 {
        self.lines.iter().copied().map(graph::length).sum()
    }
    fn score(&self) -> (i64, Reverse<i64>, usize, Reverse<usize>) {
        (
            self.length(),
            Reverse(self.longest),
            self.roots.len(),
            Reverse(self.lines.len()),
        )
    }
}

// The board verifier allows same-net merging. Refuse *unreported* side
// contacts with other strokes or barrels to keep the measured graph exact.
fn separated(b: &Board, runs: &[Run], p: &Plan, w: i32) -> bool {
    let gap = b.d.gap;
    let mut strokes: Vec<_> = p
        .lines
        .iter()
        .map(|&(a, z)| (Shape::stroke(a, z, w), a, z))
        .collect();
    strokes.sort_unstable();
    for (i, &(s, a, z)) in strokes.iter().enumerate() {
        for &(t, u, v) in &strokes[i + 1..] {
            if t.lo.0 >= s.hi.0 + w + gap {
                break;
            }
            if a == u || a == v || z == u || z == v {
                let (joint, x, y) = if a == u {
                    (a, z, v)
                } else if a == v {
                    (a, z, u)
                } else if z == u {
                    (z, a, v)
                } else {
                    (z, a, u)
                };
                let dir = |j: Pt| ((j.0 - joint.0).signum(), (j.1 - joint.1).signum());
                if dir(x) == dir(y) {
                    return false;
                }
            } else if s.too_close(t, gap) {
                return false;
            }
        }
        for (k, v) in b.barrels(runs) {
            if k != b.d.ground.as_str() {
                continue;
            }
            if p.roots.contains(&v.at) && (v.at == a || v.at == z) {
                continue;
            }
            if s.too_close(Shape::circle(v.at, v.land), gap) {
                return false;
            }
        }
    }
    true
}

fn append(b: &Board, runs: &mut [Run], idx: usize) -> V {
    let ground = &b.d.ground;
    let w = b.width(ground);
    require(
        b.d.rules.power.is_some()
            && b.d.rules.width_um.contains_key(ground)
            && !b.d.locked.contains(ground)
            && b.d.pairs.is_empty()
            && b.d.coupled.is_empty()
            && b.d.rules.clearance.is_empty()
            && b.proc.buildup == 0
            && b.holes.is_empty()
            && b.d.probes.is_empty()
            && runs.iter().all(|r| r.probe.is_none())
            && b.d.planes.values().any(|k| k == ground)
            && w >= b.proc.min_line + 2 * b.proc.etch
            && b.barrels(runs).all(|(_, v)| {
                v.drill == Drill::Through
                    && v.first == 1
                    && v.last == b.n()
                    && !v.vip
                    && !v.capped
                    && !v.filled
                    && v.nfp.is_empty()
                    && v.backdrill.is_none()
            }),
        "inner mesh scope",
    )?;
    let mut rows = vec![];
    let mut total = 0;
    for l in 2..b.n() {
        if b.d.planes.contains_key(&l) {
            continue;
        }
        let field = scan::Field::new(b, runs, l)?;
        let origins = field.origins();
        let mut best: Option<(Pt, Plan)> = None;
        let mut feasible = 0;
        for &a in &origins {
            let Some(plan) = field.plan(a) else { continue };
            feasible += 1;
            if best
                .as_ref()
                .is_none_or(|(_, old)| plan.score() > old.score())
            {
                best = Some((a, plan));
            }
        }
        let (origin, p) =
            best.ok_or_else(|| format!("L{l} insufficient anchors, reach or budget"))?;
        total += p.lines.len();
        require(
            total <= 2 * SEGMENTS && separated(b, runs, &p, w),
            "inner mesh size or incidental contact",
        )?;
        let r = &mut runs[idx];
        let start = r.lines.len();
        r.lines.extend(p.lines.iter().map(|&(a, z)| (a, z, l)));
        rows.push(
            json!({"layer":l,"origin_um":origin,"step_um":field.pitch,"start":start,
            "count":p.lines.len(),"length_um":p.length(),"anchors_um":p.roots,
            "max_distance_x2_um":p.longest,"offsets":origins.len(),"feasible":feasible,
            "append_sha256":hash(&json!(&r.lines[start..]).to_string())}),
        );
    }
    require(!rows.is_empty(), "no eligible signal layer")?;
    Ok(Value::Array(rows))
}

pub(in crate::hdi) fn add(b: &Board, runs: &mut [Run], rules: &Value) -> V {
    let net = &b.d.ground;
    let idx = runs
        .iter()
        .position(|r| &r.net == net)
        .ok_or("missing ground return")?;
    let guard = |paths: &[Run]| -> Res<()> {
        require(b.verify(paths)?.is_empty(), "inner mesh open net")?;
        if b.d.rules.power.is_some() {
            require(
                route::power_audit(b, paths)?["ok"] == true,
                "inner mesh trunk audit",
            )?;
        }
        fanout::check_bypass(b, paths, rules).map(|_| ())
    };
    guard(runs)?;
    let before = hash(&json!(runs).to_string());
    let start = runs[idx].lines.len();
    let result = append(b, runs, idx).and_then(|log| guard(runs).map(|()| log));
    let (status, layers, reason) = match result {
        Ok(rows) => ("geometry_only", rows, None),
        Err(reason) => {
            runs[idx].lines.truncate(start);
            ("baseline_retained", json!([]), Some(reason))
        }
    };
    Ok(
        json!({"status":status,"net":net,"layers":layers,"reason":reason,
       "before_sha256":before,"after_sha256":hash(&json!(runs).to_string()),
       "settings":{"stride":STRIDE,"max_distance_um":REACH,"offset_limit":OFFSETS,
           "segments_per_layer":SEGMENTS,"extra_drill_clearance_um":DRILL_ALLOWANCE,
           "width_um":b.width(net),"distance":"undirected centreline to nearest grounded through via"},
       "qualified":false,"not_evaluated":["supplier residual copper","PDN","thermal","SI/EMC"]}),
    )
}

#[cfg(test)]
mod tests;
