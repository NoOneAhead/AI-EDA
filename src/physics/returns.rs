//! Resolve every legacy interruption back onto the fabricated reference film.
use super::*;
use std::{cmp::Reverse, collections::BinaryHeap};
struct Film {
    grid: Vec<u8>,
    nx: usize,
    pitch: i32,
}
impl Film {
    fn path(&self, a: Pt, z: Pt, margin: i32) -> Result<(f64, f64), &'static str> {
        let h = self.pitch;
        let nx = self.nx as i32;
        let ny = (self.grid.len() / self.nx) as i32;
        let index = |p: Pt| (p.1 * nx + p.0) as usize;
        let centre = |p: Pt| Pt(p.0 * h + h / 2, p.1 * h + h / 2);
        let valid =
            |p: Pt| p.0 >= 0 && p.1 >= 0 && p.0 < nx && p.1 < ny && self.grid[index(p)] == 1;
        let nearest = |p: Pt| {
            let at = Pt(p.0 / h, p.1 / h);
            let mut best = None;
            let mut distance = i64::MAX;
            for i in -6..=6 {
                for j in -6..=6 {
                    let k = at.plus(Pt(i, j));
                    let d = p.d2(centre(k));
                    if d < distance && valid(k) {
                        best = Some(k);
                        distance = d
                    }
                }
            }
            best
        };
        let src = nearest(a).ok_or("no_launch_copper")?;
        let dst = nearest(z).ok_or("no_destination_copper")?;
        let mut dist = std::collections::HashMap::new();
        dist.insert(src, 0i32);
        let heuristic = |p: Pt| {
            let x = (dst.0 - p.0).abs();
            let y = (dst.1 - p.1).abs();
            1000 * (x + y) - 586 * x.min(y)
        };
        let mut todo = BinaryHeap::from([Reverse((heuristic(src), 0, src))]);
        while let Some(Reverse((_, v, p))) = todo.pop() {
            if p == dst {
                return Ok((
                    v as f64 * h as f64 / 1000.,
                    ((v - heuristic(src)) as f64 * h as f64 / 1000.).max(0.),
                ));
            }
            if v != dist[&p] {
                continue;
            }
            if dist.len() > 30000 {
                return Err("search_limit");
            }
            for i in -1..=1 {
                for j in -1..=1 {
                    let k = p.plus(Pt(i, j));
                    if !valid(k) || !valid(Pt(p.0, k.1)) || !valid(Pt(k.0, p.1)) {
                        continue;
                    }
                    let d = v + if i * j != 0 { 1414 } else { 1000 };
                    let f = d + heuristic(k);
                    if f > heuristic(src) + margin * 1000 / h
                        || dist.get(&k).is_some_and(|&y| y <= d)
                    {
                        continue;
                    }
                    dist.insert(k, d);
                    todo.push(Reverse((f, d, k)))
                }
            }
        }
        Err("split_or_detour_over_5mm")
    }
}
pub(super) fn run(d: &Design, q: &Value) -> V {
    let b = &d.board;
    let h = count(q, "pitch_um", 200, 400)? as i32;
    let (nx, ny) = mesh::dims(b, h)?;
    let mut records = vec![];
    let old = crate::quality::walk(b, &d.routes, &d.regions, |n, a, z, l, r| {
        records.push((n.to_owned(), a, z, l, r))
    })?;
    let mut films = BTreeMap::new();
    let mut data = Vec::new();
    let mut counts = BTreeMap::new();
    let mut reasons = BTreeMap::new();
    let mut region_paths = 0;
    let (mut peak, mut max_loop, mut area) = (0f64, 0f64, 0.);
    let mut transitions = vec![];
    for (net, route) in &d.routes {
        if q.get("net").is_some() && q["net"] != *net {
            continue;
        }
        for &p in &route.vias {
            let refs = route
                .lines
                .iter()
                .filter(|&&(a, z, _)| Shape::stroke(a, z, 0).touches(Shape::circle(p, 0)))
                .filter_map(|s| b.stack.copper[s.2 - 1].reference)
                .collect::<BTreeSet<_>>();
            if refs.len() > 1 {
                transitions.push(json!([net, point(p), refs]))
            }
        }
    }
    for (n, a, z, l, k) in records {
        if q.get("net").is_some() && q["net"] != n {
            continue;
        }
        let primary = b.stack.copper[k - 1]
            .plane
            .as_deref()
            .ok_or("E_REFERENCE plane")?;
        let mut net = primary;
        let mut path = Err("unknown");
        let mut evidence = vec![];
        let regions = d
            .regions
            .iter()
            .filter(|r| r.spec.layer == k && r.spec.net != primary && r.spec.net != n)
            .map(|r| r.spec.net.as_str())
            .collect::<BTreeSet<_>>();
        for candidate in std::iter::once(primary).chain(regions) {
            if candidate != primary
                && (path.is_ok() && net == primary
                    || b.stack.paths.get(&n).is_some_and(|v| v.reference.is_some()))
            {
                break;
            }
            if !films.contains_key(&(k, candidate)) && (films.len() + 1) * nx * ny > 48000000 {
                return Err(invalid("reference film budget"));
            }
            let f = films.entry((k, candidate)).or_insert_with(|| {
                let mut grid = vec![0; nx * ny];
                for s in ir::shapes(d, candidate, k) {
                    mesh::paint(&mut grid, nx, h, s, 1)
                }
                for (p, dia) in ir::holes(d, candidate) {
                    mesh::paint(&mut grid, nx, h, Shape::circle(p, dia), 0)
                }
                Film { nx, grid, pitch: h }
            });
            let trial = f.path(a, z, 5000);
            evidence.push(json!([candidate, trial.err().unwrap_or("connected")]));
            if candidate == primary
                || trial.is_ok_and(|(_, dv)| path.is_err() || path.is_ok_and(|(_, old)| dv < old))
            {
                net = candidate;
                path = trial
            }
        }
        if net != primary {
            region_paths += 1
        }
        let via = d.routes[&n].vias.iter().find(|&&v| v == a || v == z);
        let nearest = via.and_then(|&v| {
            ir::holes(d, net)
                .keys()
                .map(|p| p.d2(v))
                .min()
                .map(|v| (v as f64).sqrt())
        });
        let category = match path {
            Ok((_, dv)) if dv <= 500. => "nearby",
            _ if nearest.is_some_and(|v| v > 1500.) && b.stack.copper[k - 1].ground => {
                "check_stitch"
            }
            Ok(_) => "check_reroute",
            Err(_) => "unresolved",
        };
        *counts.entry(category).or_insert(0usize) += 1;
        let mut summary = json!({"net":n,"layer":l,"ref":k,"a":point(a),"b":point(z),"action":category,"near_via_um":nearest});
        let reason = path.err().unwrap_or(if net != primary {
            "separate_zone_needs_ac_return"
        } else if b.stack.copper[k - 1].ground {
            "ground_path"
        } else {
            "supply_needs_ac_return"
        });
        *reasons.entry(reason).or_insert(0usize) += 1;
        summary["reason"] = json!(reason);
        summary["reference_net"] = json!(net);
        summary["trials"] = json!(evidence);
        if let Ok((len, dv)) = path {
            let separation = b.stack.distance(l, k) as f64;
            let length = (a.d2(z) as f64).sqrt();
            let surface = length * (separation + dv * 0.5);
            let induct = 4e-7 * PI * 1e-6 * surface / b.width_on(&n, l) as f64;
            max_loop = max_loop.max(induct);
            area += surface;
            peak = peak.max(dv);
            summary["path_um"] = json!(len);
            summary["excess_um"] = json!(dv);
            summary["loop_proxy_h"] = json!(induct)
        }
        data.push(summary)
    }
    data.sort_by(|a, b| {
        b["excess_um"]
            .as_f64()
            .partial_cmp(&a["excess_um"].as_f64())
            .unwrap()
    });
    let mut r = json!({"level":1,"metrics":{"all_interruptions":old["interrupted"],"selected":data.len(),"ref_changes":transitions.len(),"max_extra_um":peak,"loop_proxy_h":max_loop,"sum_proxy_mm2":area*1e-6},"classification":counts,"alternate_region_paths":region_paths,"reasons":reasons,"electrical_risk":"unknown","scope":"all geometric cuts, nearest available contacts within 6 pixels, 8-way copper paths <=5 mm excess. Extra distance area and wide-plate L are screening proxies only. Separate copper nets never joined. Supply as AC reference unverified. No current distribution or waveform."});
    if q["detail"] == true {
        r["transitions"] = Value::Array(transitions)
    } else {
        data.truncate(3)
    }
    r["cuts"] = Value::Array(data);
    Ok(r)
}
