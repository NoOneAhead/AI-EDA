//! One blocked launch can borrow a plane site while the opposite pin
//! contracts an internal supply relay. Do both inside a single trial.
use super::*;
use crate::hdi::physics::rail::ports::{pair_ohms, plane_leads};

mod lane;
mod plane;

fn profile(b: &Board, m: &mut Meter, r: &Run) -> Res<Vec<f64>> {
    let n = b.nets[&r.net].len();
    require(m.left(&r.net) >= n, "supply check budget")?;
    m.spend(&r.net, n);
    if b.plane(&r.net).is_some() {
        plane_leads(b, r)
    } else {
        pair_ohms(b, r)
    }
}

fn compare(old: &[f64], next: &[f64], plane: bool) -> Res<i64> {
    let tolerance = if plane { 1e-6 } else { 1e-9 };
    require(
        !old.is_empty()
            && old.len() == next.len()
            && old.iter().zip(next).all(|(x, y)| *y <= *x + tolerance),
        if plane {
            "longer plane lead"
        } else {
            "higher port resistance"
        },
    )?;
    Ok(next.iter().sum::<f64>().round() as i64)
}

pub(super) fn check(b: &Board, m: &mut Meter, old: &Run, next: &Run) -> Res<i64> {
    require(old.net == next.net, "supply identity")?;
    compare(
        &profile(b, m, old)?,
        &profile(b, m, next)?,
        b.plane(&old.net).is_some(),
    )
}

pub(super) struct Pair {
    planes: [usize; 2],
    transit: Pt,
    ends: [Pt; 2],
    rail: usize,
    layer: usize,
}

pub(super) fn options(plan: &Repair, runs: &[Run]) -> Vec<Choice> {
    let Repair {
        b,
        g,
        pins: [p, q],
        h,
    } = *plan;
    let mut starts = vec![];
    let mut ends = vec![];
    for (i, r) in runs.iter().enumerate() {
        if !g.required.contains(&r.net) || !simple(b, r) {
            continue;
        }
        for v in &r.vias {
            if g.planes.contains(&r.net) {
                if straight(v.at, p.at, h) {
                    starts.push((i, v.at));
                }
            } else if straight(v.at, q.at, h) {
                for (_, z, l) in touches(r, v.at) {
                    if l != p.l && straight(z, v.at, 2 * h) && hole(r, z) {
                        ends.push((i, v.at, l));
                    }
                }
            }
        }
    }
    let mut choices = vec![];
    for (i, a) in starts {
        for (j, r) in runs.iter().enumerate() {
            if j == i || !g.planes.contains(&r.net) || !simple(b, r) {
                continue;
            }
            for v in &r.vias {
                if !axial(v.at.minus(a)) || a.taxicab(v.at) != 2 * h {
                    continue;
                }
                for &(rail, z, layer) in &ends {
                    choices.push(Choice::Exchange(Pair {
                        planes: [i, j],
                        transit: v.at,
                        ends: [a, z],
                        rail,
                        layer,
                    }));
                }
            }
        }
    }
    choices
}

impl Pair {
    pub(super) fn apply(
        &self,
        plan: &Repair,
        m: &mut Meter,
        runs: &mut Vec<Run>,
        trace: &mut Value,
    ) -> Res<Vec<String>> {
        let Repair {
            b, pins: [p, q], h, ..
        } = *plan;
        let k = &p.net;
        let [a, z] = self.ends;
        let rail = self.rail;
        charge(m, k)?;
        charge(m, &runs[rail].net)?;
        let old = runs[rail].clone();
        let (start, end, l) =
            contract(&mut runs[rail], z, self.layer, 2 * h).ok_or("branched supply")?;
        require(
            allowed(b, m, self.layer) && allowed(b, m, l),
            "excluded supply layer",
        )?;
        let signal = Run {
            net: k.clone(),
            lines: vec![(p.at, a, p.l), (q.at, z, q.l)],
            vias: vec![b.via(a, None), b.via(z, None)],
            ..Default::default()
        };
        runs.push(signal);
        self.transfer(plan, m, runs, trace)?;
        let gap = Gap {
            index: rail,
            a: start,
            z: end,
            layer: l,
        };
        lane::supply(plan, m, runs, gap, z, trace)?;
        check(b, m, &old, &runs[rail])?;
        trace["rail"] = json!([old.net, start, end, l]);
        let span = lane::open(plan, m, runs, self, l, trace)?;
        let signal = runs.last_mut().ok_or("missing new launch")?;
        signal.lines.extend(span.lines);
        b.flight_length(signal)?;
        b.verify(runs)
    }
}

#[cfg(test)]
#[test]
fn reject_a_single_worse_lead_or_port_even_when_total_improves() {
    assert!(compare(&[5., 7.], &[2., 7.0001], true).is_err());
    assert!(compare(&[0.1, 0.2], &[0.05, 0.20000002], false).is_err());
    assert!(compare(&[0.1, 0.2], &[0.1, 0.199], false).is_ok());
    assert!(compare(&[2., 3.], &[1.], true).is_err());
}
