//! Close a long supply detour between two attachment points of a repaired
//! tree. Do not create holes or cut existing traces. Compare all port pairs
//! on the complete local rail, independently of the signal path length.
use super::*;

pub(super) struct Link {
    pub index: usize,
    pub anchors: [Pt; 2],
}

fn screen(b: &Board, m: &mut Meter, r: &Run, row: &mut Value) -> Option<Vec<f64>> {
    let cost = b.nets[&r.net].len();
    if !(2..=64).contains(&cost) || m.left(&r.net) < cost {
        return None;
    }
    // One assembly and n-1 independent unit-current solves.
    m.spend(&r.net, cost);
    row["screen_work"] = json!(cost);
    match crate::hdi::physics::rail::ports::pair_ohms(b, r) {
        Ok(values) => {
            row["peak_mohm"] = json!(values.iter().copied().fold(0., f64::max) * 1000.);
            row["mean_mohm"] = json!(values.iter().sum::<f64>() * 1000. / values.len() as f64);
            row["pairs"] = json!(values.len());
            Some(values)
        }
        Err(issue) => {
            row["error"] = json!(issue);
            None
        }
    }
}

fn metric(reference: &[f64], trial: &[f64], length: i64) -> Option<(i64, i64, i64)> {
    if reference.len() != trial.len() || trial.iter().zip(reference).any(|(a, b)| *a > *b + 1e-9) {
        return None;
    }
    let peak = |v: &[f64]| (v.iter().copied().fold(0., f64::max) * 1e9).round() as i64;
    (peak(trial) < peak(reference)).then(|| {
        (
            peak(trial),
            (trial.iter().sum::<f64>() * 1e9).round() as i64,
            length,
        )
    })
}

impl Link {
    fn try_layers(
        &self,
        b: &Board,
        m: &mut Meter,
        runs: &mut [Run],
        open: &[String],
        layers: &[usize],
        row: &mut Value,
    ) -> Res<()> {
        let Self {
            index,
            anchors: [a, z],
        } = *self;
        let wire = &runs[index];
        let k = &wire.net;
        let base = screen(b, m, wire, row).ok_or("baseline rail screen")?;
        let world = replay(b, runs)?;
        let mut best = None;
        let mut trials = vec![];
        for &l in layers {
            let fee = b.nets[k].len();
            if m.left(k) <= fee {
                break;
            }
            let before = m.work;
            // Keep the port solve affordable even when a layer is obstructed.
            let old = m.cap;
            m.cap = m.work + (m.left(k) - fee);
            let path = cluster::search_grid(&world, k, [a, z], &[l], m, Some((l, l)), None);
            m.cap = old;
            let mut trial = json!({"layer":l,"grid":m.work-before});
            if let Some(mut added) = path {
                require(added.vias.is_empty(), "extra crossing")?;
                added.lines.retain(|&(p, q, ll)| {
                    !wire.lines.contains(&(p, q, ll)) && !wire.lines.contains(&(q, p, ll))
                });
                if !added.lines.is_empty() {
                    trial["lines"] = json!(added.lines);
                    let mut next = wire.clone();
                    next.lines.extend_from_slice(&added.lines);
                    if let Some(v) = screen(b, m, &next, &mut trial)
                        && let Some(score) = metric(&base, &v, added.length())
                        && best.as_ref().is_none_or(|(prior, _, _)| score < *prior)
                    {
                        best = Some((score, l, next));
                    }
                }
            }
            trials.push(trial);
        }
        row["trials"] = json!(trials);
        if let Some((_, layer, next)) = best {
            let saved = std::mem::replace(&mut runs[index], next);
            if !b.verify(runs).is_ok_and(|left| left == open) {
                runs[index] = saved;
                return Err("rail verification".into());
            }
            row["selected"] = json!(layer);
        }
        Ok(())
    }
}

pub(super) fn run(
    b: &Board,
    m: &mut Meter,
    runs: &mut [Run],
    open: &[String],
    layers: &[usize],
    links: Vec<Link>,
    history: &mut Vec<Value>,
) {
    let start = m.work;
    let mut events = vec![];
    for link in links {
        let before = m.work;
        let mut row = json!({"tree":runs[link.index].net,"anchors":link.anchors});
        if let Err(issue) = link.try_layers(b, m, runs, open, layers, &mut row) {
            row["issue"] = json!(issue);
        }
        if m.work > before {
            row["work"] = json!(m.work - before);
            events.push(row);
        }
    }
    if !events.is_empty() {
        history.push(json!({"rail_links":events,"cost":m.work-start,"expanded":m.work,
            "scope":"20 C trace and barrel centres, pair resistance only. No board load, plane, temperature or qualification result."}));
    }
}

#[test]
fn reject_regressed_pairs_and_equal_peaks() {
    let base = [1.0, 3.0, 2.0];
    assert!(metric(&base, &[1.1, 2.0, 1.9], 100).is_none());
    assert!(metric(&base, &[1., 3., 1.9], 100).is_none());
    assert!(metric(&base, &[1., 2.9, 1.9], 100).is_some());
}
