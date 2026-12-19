//! Keep fixture centres fixed when a moved pad exposes a same-net gap next
//! to a probe lead. Only the attachment of a single straight T branch may
//! slide without changing its host. For a gap at a pad exit, a different
//! repair can shorten the adjoining untapped end of a straight trace.
use super::*;
mod elbow;
use crate::hdi::carrier::{fanout, slot_guard};

const MAX_PATHS: usize = 32;

fn inside(p: Pt, a: Pt, z: Pt) -> bool {
    (a.0 == p.0 && z.0 == p.0 && a.1.min(z.1) < p.1 && p.1 < a.1.max(z.1))
        || (a.1 == p.1 && z.1 == p.1 && a.0.min(z.0) < p.0 && p.0 < a.0.max(z.0))
}

struct Tap {
    index: usize,
    start: Pt,
    probe: Pt,
    layer: usize,
    host: Line,
}

fn tee(r: &Run, before: &Run) -> Option<Tap> {
    let (probe, layer) = r.probe?;
    if r.probe != before.probe || !r.width_um.is_empty() {
        return None;
    }
    let mut ends = r
        .lines
        .iter()
        .enumerate()
        .filter(|(_, (a, z, l))| *l == layer && (*a == probe || *z == probe));
    let (index, &(a, z, _)) = ends.next()?;
    if ends.next().is_some() || !before.lines.contains(&r.lines[index]) {
        return None;
    }
    let start = if a == probe { z } else { a };
    if (start.0 != probe.0 && start.1 != probe.1) || start == probe {
        return None;
    }
    let mut join = r
        .lines
        .iter()
        .enumerate()
        .filter(|(i, (x, y, l))| *i != index && *l == layer && inside(start, *x, *y));
    let (_, &host) = join.next()?;
    if join.next().is_some()
        || !before.lines.contains(&host)
        || (start.0 == probe.0) == (host.0.0 == host.1.0)
        || r.lines
            .iter()
            .enumerate()
            .any(|(i, &(x, y, l))| i != index && l == layer && (x == start || y == start))
        || r.vias.iter().any(|v| v.at == start || v.at == probe)
    {
        return None;
    }
    Some(Tap {
        index,
        start,
        probe,
        layer,
        host,
    })
}

fn paths_for(t: &Tap, step: i32, gap: i32) -> Vec<Vec<Line>> {
    let mut variants = vec![];
    let mut points = Set::new();
    for distance in [step, gap] {
        for shift in [-distance, distance] {
            let delta = if t.start.0 == t.probe.0 {
                Pt(shift, 0)
            } else {
                Pt(0, shift)
            };
            let start = t.start.plus(delta);
            if !inside(start, t.host.0, t.host.1) || !points.insert(start) {
                continue;
            }
            // Start perpendicular to the host. Bend only near the fixed contact.
            for lines in paths(start, t.probe, t.layer) {
                let bend = lines[0].1;
                if (delta.0 == 0 && start.1 == bend.1) || (delta.1 == 0 && start.0 == bend.0) {
                    variants.push(lines);
                }
            }
        }
    }
    variants
}

fn clear(b: &Board, runs: &[Run], name: &str, bypass: &Value) -> bool {
    b.verify(runs).is_ok_and(|nets| nets.is_empty())
        && fanout::check_bypass(b, runs, bypass).is_ok()
        && (b.d.rules.power.is_none() || route::power_audit(b, runs).is_ok_and(|r| r["ok"] == true))
        && route::replay(b, runs)
            .and_then(|w| slot_guard::survey(&w, name))
            .is_ok_and(|g| g.clear())
}

/// Check the whole changed net on each face, including the retained probe
/// and newly exposed portions of previously covered pad edges.
pub(in crate::hdi) fn inspect(
    b: &Board,
    before: &[Run],
    runs: &mut [Run],
    bypass: &Value,
    m: &mut Meter,
    delta: &mut Value,
) -> Res<Option<Value>> {
    let mut pending = Map::new();
    let mut repaired = vec![];
    let base = m.work;
    let mut unresolved = vec![];
    for i in 0..runs.len() {
        let net = runs[i].net.clone();
        if !m.active.contains(&net) {
            continue;
        }
        require(
            before.get(i).is_some_and(|r| r.net == net),
            "local run identity",
        )?;
        let survey = route::replay(b, runs).and_then(|w| slot_guard::survey(&w, &net));
        let openings = match survey {
            Ok(v) if v.clear() => continue,
            Ok(v) => v,
            Err(_) => {
                unresolved.push(net);
                continue;
            }
        };
        let mut accepted = None;
        let start = m.work;
        let free = !b.d.locked.contains(&net)
            && !b.d.rules.width_um.contains_key(&net)
            && b.plane(&net).is_none()
            && !openings.slits.is_empty()
            && runs[i].width_um.is_empty()
            && before[i].width_um.is_empty();
        if free && m.work < m.cap && m.work - base < MAX_PATHS {
            for option in elbow::choices(b, &runs[i], &before[i], &openings) {
                if m.work == m.cap || m.work - base >= MAX_PATHS {
                    break;
                }
                m.step()?;
                let mut candidate = runs[i].clone();
                let action = option.apply(&mut candidate, m.work - start);
                let saved = std::mem::replace(&mut runs[i], candidate);
                if clear(b, runs, &net, bypass) {
                    accepted = Some(action);
                    break;
                }
                runs[i] = saved;
            }
        }
        if free
            && accepted.is_none()
            && b.d.probes.contains(&net)
            && let Some(t) = tee(&runs[i], &before[i])
        {
            let original = runs[i].lines[t.index];
            for variant in paths_for(&t, b.d.grid, b.d.gap) {
                if m.work == m.cap || m.work - base >= MAX_PATHS {
                    break;
                }
                m.step()?;
                let mut candidate = runs[i].clone();
                candidate.lines[t.index] = variant[0];
                candidate.lines.extend_from_slice(&variant[1..]);
                let saved = std::mem::replace(&mut runs[i], candidate);
                if clear(b, runs, &net, bypass) {
                    accepted = Some(json!({"net":net,"old":original,"new":variant,"host":t.host,
                        "probe":t.probe,"index":t.index,"tested":m.work-start}));
                    break;
                }
                runs[i] = saved;
            }
        }
        let row = delta["details"]
            .as_array_mut()
            .and_then(|rows| rows.iter_mut().find(|r| r["net"] == net))
            .ok_or("E_ECO missing edit detail")?;
        row["expanded"] = json!(parse::<usize>(&row["expanded"])? + m.work - start);
        if let Some(action) = accepted {
            // Two pad-exit strokes were already counted during local routing.
            let added = if action["kind"] == "pad_exit" {
                1
            } else {
                action["new"].as_array().unwrap().len()
            };
            row["added"] = json!(parse::<usize>(&row["added"])? + added);
            row["segments_replaced"] = json!(parse::<usize>(&row["segments_replaced"])? + 1);
            row["length_delta_um"] = json!(runs[i].length() - before[i].length());
            delta["segments_retained"] = json!(
                parse::<usize>(&delta["segments_retained"])?
                    .checked_sub(1)
                    .ok_or("E_ECO retained count")?
            );
            delta["segments_added"] = json!(parse::<usize>(&delta["segments_added"])? + added);
            repaired.push(action);
        } else {
            pending.insert(
                net,
                json!({"slits":openings.slits.len(),"cavities":openings.cavities.len(),
                "sample":openings.slits.first().or_else(||openings.cavities.first())}),
            );
        }
    }
    if pending.is_empty() && repaired.is_empty() && unresolved.is_empty() {
        return Ok(None);
    }
    Ok(Some(
        json!({"tried":m.work-base,"pending":pending,"unknown":unresolved,
        "repairs":repaired,"scope":"Changed-net surface estimate. Verify the final CAM independently."}),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn probe_is_fixed_to_the_same_face_and_trunk() {
        for angle in [0, 90, 180, 270] {
            let at = |x, y| Pt(x, y).rotate(angle).plus(Pt(5000, 5000));
            let tip = at(0, 1000);
            let r = Run {
                probe: Some((tip, 2)),
                lines: vec![(at(-500, 0), at(500, 0), 2), (tip, at(0, 0), 2)],
                ..Default::default()
            };
            let t = tee(&r, &r).unwrap();
            for option in paths_for(&t, 100, 150) {
                assert_eq!(option.last().unwrap().1, tip);
                assert!(inside(option[0].0, t.host.0, t.host.1));
                assert!(option.iter().all(|line| line.2 == 2));
                assert_ne!(option[0].0, t.start);
            }
            let mut transition = r.clone();
            transition.width_um.insert(1, 200);
            assert!(tee(&transition, &r).is_none());
            let mut branch = r.clone();
            branch.lines.push((at(0, 0), at(100, -100), 2));
            assert!(tee(&branch, &r).is_none());
        }
    }
    #[test]
    fn a_fixed_probe_exposed_by_a_moving_land_needs_a_separate_budget() {
        let load = |path: &str| -> Value {
            let path = format!("output/composition-modules/rail-grid/shunt_two/{path}/design.json");
            serde_json::from_slice(&fs::read(path).unwrap()).unwrap()
        };
        let before = load("package");
        let after = load("shift_01/cold");
        let b = Board::compile(parse(&after["board"]).unwrap(), &library().unwrap()).unwrap();
        let old: Vec<Run> = parse(&before["routes"]).unwrap();
        let seed: Vec<Run> = parse(&after["routes"]).unwrap();
        let mut meter = Meter::default();
        let mut delta = json!({"details":[],"segments_retained":100,"segments_added":0});
        for (r, a) in seed.iter().zip(&old) {
            if r != a {
                meter.active.insert(r.net.clone());
                delta["details"]
                    .as_array_mut()
                    .unwrap()
                    .push(json!({"net":r.net,"expanded":0,"segments_replaced":1,"added":1}));
            }
        }
        let mut paths = seed.clone();
        let first = inspect(
            &b,
            &old,
            &mut paths,
            &after["bypass"],
            &mut meter,
            &mut delta,
        )
        .unwrap()
        .unwrap();
        assert_eq!(first["tried"], 0);
        assert!(paths == seed);
        assert!(first["pending"].as_object().is_some_and(|x| !x.is_empty()));
        meter.cap = 32;
        let second = inspect(
            &b,
            &old,
            &mut paths,
            &after["bypass"],
            &mut meter,
            &mut delta,
        )
        .unwrap()
        .unwrap();
        assert!(meter.work > 0 && meter.work <= meter.cap);
        assert_eq!(second["pending"], json!({}));
        assert_eq!(second["repairs"].as_array().unwrap().len(), 1);
        assert_eq!(delta["segments_retained"], 99);
        assert!(b.verify(&paths).unwrap().is_empty());
        assert!(
            paths
                .iter()
                .zip(&seed)
                .all(|(a, z)| a.probe == z.probe && a.vias == z.vias)
        );
    }
}
