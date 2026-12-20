//! Reduced DC and thermal networks. Sheet potentials are relative to the source tap.
use super::*;
pub(super) mod bus;
pub(super) mod rail;
mod sheet;
use sheet::HeatModel;
use std::f64::consts::PI;
fn area(v: &Via) -> f64 {
    PI * 0.25 * ((v.tool as f64).powi(2) - (v.finished as f64).powi(2))
}
fn resistance(v: &Via, um: impl Into<f64>) -> f64 {
    0.01724 * um.into() / area(v)
}
pub fn barrel(b: &Board, v: &Via) -> Value {
    let depth = b.depth(v);
    let h = depth as f64;
    let l = 0.0002 * h * ((4. * h / v.tool as f64).ln() + 1.);
    let c = 2. * PI * 8.854e-6 * 4. * h / (v.anti as f64 / v.tool as f64).ln();
    json!({"depth_um":depth,"z_um":b.d.copper[..v.first-1].iter().sum::<i32>()+b.d.dielectric[..v.first-1].iter().sum::<i32>(),"step":v.step(),"ring_um":(v.land-v.tool)/2,"wall_mohm_20c":1000.*resistance(v,depth),"wall_w_k":390e-6*area(v)/h,"partial_nh":(h>=v.tool as f64).then_some(l),"coax_pf":c,"scope":"L1 isolated wall; no fill conductance; coax approximation er=4","qualified":false})
}
fn used(b: &Board, r: &Run, v: &Via) -> (usize, usize) {
    let at = Shape::circle(v.at, v.land);
    let mut ends = vec![];
    for l in v.layers() {
        if b.d.planes.get(&l) == Some(&r.net)
            || b.nets[&r.net]
                .iter()
                .any(|&i| b.pins[i].l == l && b.pins[i].shape().touches(at))
            || r.lines.iter().enumerate().any(|(j, &(a, z, i))| {
                l == i && Shape::stroke(a, z, b.trace_width(r, j)).touches(at)
            })
        {
            ends.push(l)
        }
    }
    (
        *ends.first().unwrap_or(&v.first),
        *ends.last().unwrap_or(&v.last),
    )
}
// Legacy whole-micrometre stub totals are part of the route report and score.
fn span(b: &Board, x: usize, y: usize) -> i32 {
    b.d.dielectric[x - 1..y - 1].iter().sum::<i32>()
        + b.d.copper[x - 1..y - 1].iter().sum::<i32>()
        + (b.d.copper[y - 1] - b.d.copper[x - 1]) / 2
}
// Electrical and thermal branches connect copper centrelines. For mixed
// stacks an odd thickness difference contributes half a micrometre.
fn center_distance(copper: &[i32], gaps: &[i32], x: usize, y: usize) -> f64 {
    let twice = (x - 1..y - 1)
        .map(|i| copper[i] + 2 * gaps[i] + copper[i + 1])
        .sum::<i32>();
    f64::from(twice) * 0.5
}
fn center_span(b: &Board, x: usize, y: usize) -> f64 {
    center_distance(&b.d.copper, &b.d.dielectric, x, y)
}
pub fn risk(b: &Board, runs: &[Run]) -> (usize, usize, i64) {
    let mut interruptions = 0;
    let mut distant = 0;
    let mut stub = 0;
    let g = (1..=b.n())
        .map(|l| b.reference(&b.d.ground, l))
        .collect::<Vec<_>>();
    let returns = runs.iter().find(|r| r.net == b.d.ground);
    for r in runs.iter().filter(|r| b.plane(&r.net).is_none()) {
        for v in &r.vias {
            let (a, z) = used(b, r, v);
            stub += i64::from(span(b, v.first, a) + span(b, z, v.last));
            if !returns.is_some_and(|rr| {
                rr.vias
                    .iter()
                    .any(|u| u.first <= a && u.last >= z && v.at.d2(u.at) <= 1500 * 1500)
            }) {
                distant += 1
            }
        }
        for (i, &(a, z, layer)) in r.lines.iter().enumerate() {
            if let Some(l) = g[layer - 1] {
                let s = Shape::stroke(a, z, b.trace_width(r, i));
                if b.barrels(runs)
                    .filter(|(k, _)| *k != b.d.ground)
                    .map(|(_, v)| v)
                    .any(|v| v.layers().contains(&l) && s.touches(Shape::circle(v.at, v.anti)))
                {
                    interruptions += 1
                }
            }
        }
    }
    (interruptions, distant, stub)
}
pub fn report(b: &Board, runs: &[Run]) -> Value {
    let mut data = vec![];
    for r in runs {
        for v in &r.vias {
            let (a, z) = used(b, r, v);
            data.push(json!({"net":r.net,"at":v.at,"span":[v.first,v.last],"used":[a,z],"stub_um":span(b,v.first,a)+span(b,z,v.last),"model":barrel(b,v)}))
        }
    }
    for (i, v) in b.fixed_barrels() {
        let p = &b.pins[*i];
        data.push(json!({"net":p.net,"at":v.at,"component_terminal":p.id,"span":[v.first,v.last],
          "model":barrel(b,v),"scope":"Plated wall only. Package pad equipotential. Lead, fill conductivity and contact resistance excluded."}));
    }
    let mut loops = vec![];
    for ix in &b.d.parts {
        let pp: Vec<_> = b
            .pins
            .iter()
            .filter(|p| p.id.starts_with(&format!("{}.", ix.id)))
            .collect();
        if pp.len() != 2 || !pp.iter().all(|p| b.plane(&p.net).is_some()) || pp[0].net == pp[1].net
        {
            continue;
        }
        let gap: Vec<_> = pp
            .iter()
            .filter_map(|p| {
                runs.iter()
                    .find(|r| r.net == p.net)?
                    .vias
                    .iter()
                    .map(|v| v.at.d2(p.at))
                    .min()
                    .map(|d| (d as f64).sqrt())
            })
            .collect();
        loops.push(json!({"id":ix.id,"nearest_rail_via_um":gap}))
    }
    let pairs:Vec<_>=b.d.pairs.iter().map(|(p,m,limit)|{
 let metrics=|k:&str|runs.iter().find(|r|r.net==k).map(|r|json!({"xy_um":r.length(),"via":r.vias.len(),"layers":r.lines.iter().map(|t|t.2).collect::<Set<_>>()}));
 json!({"nets":[p,m],"max_skew_um":limit,"paths":[metrics(p),metrics(m)]})
 }).collect();
    json!({"barrels":data,"passives":loops,"pairs":pairs,"risk_counts":risk(b,runs),"ground_reference":b.plane(&b.d.ground),"ground_layers":b.planes_for(&b.d.ground),"limits":"L0 projection includes own antipads. 1.5 mm screening radius. No impedance qualification."})
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Conditions {
    #[serde(default)]
    heat_model: HeatModel,
    slice_samples: Option<usize>,
    pitch: i32,
    ambient_c: f64,
    h_w_m2k: f64,
    watts: Map<String, f64>,
    loads: Vec<(String, String, f64)>,
    basis: String,
}
// Cell-centred thin sheets. Remove copper at alien antipads and all tooling holes.
pub fn field(b: &Board, runs: &[Run], q: &Value) -> V {
    require(
        b.fixed_barrels().is_empty(),
        "use rail_audit for component barrels",
    )?;
    thermal_step(b, runs, q, None, None)
}
fn thermal_step(
    b: &Board,
    runs: &[Run],
    q: &Value,
    mut cache: Option<&mut Option<crate::physics::FixedHeat>>,
    pool: Option<&crate::physics::HeatPool>,
) -> V {
    let c: Conditions = parse(q)?;
    require(
        (100..=1500).contains(&c.pitch)
            && (0.1..=500.).contains(&c.h_w_m2k)
            && (-70.0..=150.).contains(&c.ambient_c)
            && !c.basis.is_empty(),
        "conditions",
    )?;
    require(
        c.heat_model == HeatModel::Point || cache.is_some(),
        "land and slices need rail_audit",
    )?;
    require(
        q.get("slice_samples").is_none()
            || c.heat_model == HeatModel::Slices
                && matches!(c.slice_samples, Some(8 | 16 | 32 | 64)),
        "slice_samples needs slices and 8, 16, 32 or 64",
    )?;
    let h = c.pitch;
    let nx = (b.d.size.0 / h) as usize;
    let ny = (b.d.size.1 / h) as usize;
    let m = nx * ny;
    require(nx > 1 && ny > 1 && m * b.n() <= 450000, "field budget")?;
    let index =
        |p: Pt| (p.0 / h).min(nx as i32 - 1) as usize + nx * (p.1 / h).min(ny as i32 - 1) as usize;
    let center = |i: usize| {
        Pt(
            (i % nx) as i32 * h + h / 2,
            ((i % m) / nx) as i32 * h + h / 2,
        )
    };
    let id = |k: &str| {
        b.pins
            .iter()
            .find(|p| p.id == k)
            .ok_or_else(|| format!("E_PORT {k}"))
    };
    require(
        c.loads.is_empty() || b.d.planes.values().collect::<Set<_>>().len() == b.d.planes.len(),
        "duplicate net planes require rail_audit with physical terminals",
    )?;
    let mut demand = Map::new();
    for (a, z, i) in &c.loads {
        require(
            id(z)?.net == b.d.ground && id(a)?.net != b.d.ground && (0.0..=10.).contains(i),
            "rail pair",
        )?;
        for k in [a, z] {
            let p = id(k)?;
            require(
                b.plane(&p.net).is_some() && p.role != "source",
                "plane load",
            )?;
            *demand.entry(k).or_insert(0.) += i
        }
    }
    let n = m * b.n();
    let mut watts = vec![0.; n];
    for (k, &w) in &c.watts {
        let p = id(k)?;
        require((0.0..=100.).contains(&w), "heat")?;
        let base = (p.l - 1) * m;
        if c.heat_model == HeatModel::Point {
            watts[base + index(p.at)] += w;
        } else {
            sheet::spread(p.shape(), h, nx, &mut watts[base..base + m], w)?;
        }
    }
    // A non-empty operator can only come from a matching case on this
    // immutable board. Device powers are validated and distributed again.
    if let Some(fixed) = cache.as_deref_mut().and_then(Option::as_mut) {
        require(c.loads.is_empty(), "rail heat excludes direct plane loads")?;
        fixed.reset_load(watts)?;
        return Ok(Value::Null);
    }
    let mut sink = vec![0.; n];
    let mut edges = Vec::new();
    let mut rails = vec![];
    let world = route::replay(b, runs)?;
    for l in 1..=b.n() {
        let base = (l - 1) * m;
        let plane = b.d.planes.get(&l);
        let voids: Vec<_> = world
            .holes
            .iter()
            .filter(|(k, v)| v.layers().contains(&l) && plane != Some(k))
            .map(|(_, v)| Shape::circle(v.at, v.anti))
            .chain(b.npth_voids())
            .collect();
        let slices = if c.heat_model == HeatModel::Slices {
            Some(sheet::layer(
                &world,
                l,
                h,
                nx,
                ny,
                &voids,
                c.slice_samples.unwrap_or(8),
            )?)
        } else {
            None
        };
        let mut sheet = vec![false; m];
        let mut metal = vec![false; m];
        for i in 0..m {
            if slices.is_some() {
                break;
            }
            let p = center(i);
            let s = Shape::circle(p, 0);
            sheet[i] = plane.is_some()
                && s.inside(b.d.size, b.d.rules.copper_edge())
                && !voids.iter().any(|v| v.touches(s));
            metal[i] = sheet[i] || world.near(s, l, 0).any(|(_, a)| a.s.touches(s));
        }
        let mut dc = vec![];
        let t = b.d.copper[l - 1] as f64;
        let area_m = (h as f64 * 1e-6).powi(2);
        for i in 0..m {
            if l == 1 || l == b.n() {
                sink[base + i] = area_m * c.h_w_m2k
            }
            if l > 1 {
                edges.push((
                    base + i - m,
                    base + i,
                    0.3 * area_m / (b.d.dielectric[l - 2] as f64 * 1e-6),
                ))
            }
            for j in [i + 1, i + nx] {
                if j >= m || (j == i + 1 && j % nx == 0) {
                    continue;
                }
                if sheet[i] && sheet[j] {
                    dc.push((i, j, t / 0.01724))
                }
                edges.push((
                    base + i,
                    base + j,
                    if let Some(r) = &slices {
                        let axis = if j == i + 1 { 0 } else { 2 };
                        1. / (r[i][axis + 1] + r[j][axis])
                    } else {
                        0.3 * 100e-6 + if metal[i] && metal[j] { 390e-6 * t } else { 0. }
                    },
                ))
            }
        }
        if cache.is_some() {
            continue;
        }
        let Some(net) = plane else { continue };
        let r = runs.iter().find(|r| &r.net == net).ok_or("E_PLANE")?;
        let via = |p: &Pin| {
            r.vias
                .iter()
                .enumerate()
                .filter(|(_, v)| v.layers().contains(&l))
                .min_by_key(|(_, v)| p.at.d2(v.at))
                .ok_or("E_NO_TAP")
        };
        let src = b.nets[net]
            .iter()
            .map(|&i| &b.pins[i])
            .find(|p| p.role == "source")
            .ok_or("E_SOURCE")?;
        let (si, sv) = via(src)?;
        // Coarse sheets can strand a cell between antipads. Never ground a disconnected load.
        let mut adj = vec![Vec::new(); m];
        for &(i, j, _) in &dc {
            adj[i].push(j);
            adj[j].push(i)
        }
        let mut active = vec![false; m];
        let mut todo = vec![index(sv.at)];
        while let Some(i) = todo.pop() {
            if !active[i] {
                active[i] = true;
                todo.extend_from_slice(&adj[i])
            }
        }
        let floating = (0..m).filter(|&i| sheet[i] && !active[i]).count();
        let mut currents = vec![0.; r.vias.len()];
        let mut rhs = vec![0.; m];
        let mut ports = vec![];
        for (&k, &amps) in &demand {
            let p = id(k)?;
            if p.net != *net {
                continue;
            }
            let (j, v) = via(p)?;
            let a = index(v.at);
            require(
                active[a] && sheet[a] && sheet[index(sv.at)],
                "unresolved tap, reduce pitch",
            )?;
            currents[j] += amps;
            currents[si] -= amps;
            rhs[a] += amps;
            ports.push((k, j, a, p.l))
        }
        let (drops, stats) = crate::physics::layered_solve(
            rhs,
            active.iter().map(|&v| if v { 0. } else { 1. }).collect(),
            &dc,
            Some(index(sv.at)),
        )?;
        let feed = currents[si].abs() * resistance(sv, center_span(b, l.min(src.l), l.max(src.l)));
        let losses = currents
            .iter()
            .zip(&r.vias)
            .map(|(i, v)| {
                let power = i * i * resistance(v, b.depth(v));
                watts[base + index(v.at)] += power;
                power
            })
            .sum::<f64>();
        let vals: Vec<_> = ports
            .iter()
            .map(|(k, j, a, face)| {
                json!([
                    k,
                    1000.
                        * (drops[*a]
                            + feed
                            + currents[*j]
                                * resistance(
                                    &r.vias[*j],
                                    center_span(b, l.min(*face), l.max(*face))
                                ))
                ])
            })
            .collect();
        rails.push(json!({"net":net,"floating_unloaded_cells":floating,"tap_a":currents,"wall_loss_bound_w":losses,"drop_mv":vals,"solver":stats}))
    }
    for (_, v) in &world.holes {
        for l in v.first..v.last {
            let i = (l - 1) * m + index(v.at);
            edges.push((i, i + m, 390e-6 * area(v) / center_span(b, l, l + 1)))
        }
    }
    if let Some(target) = cache {
        let sheet = pool
            .filter(|_| c.heat_model == HeatModel::Slices)
            .map(|p| (p, nx, ny));
        *target = Some(crate::physics::FixedHeat::assemble(
            watts, sink, &edges, sheet,
        )?);
        return Ok(Value::Null);
    }
    let total = watts.iter().sum::<f64>();
    let (temp, stats) = crate::physics::layered_solve(watts, sink.clone(), &edges, None)?;
    let out: f64 = sink.iter().zip(&temp).map(|(a, z)| a * z).sum();
    let (i, t) = temp
        .iter()
        .enumerate()
        .max_by(|a, z| a.1.total_cmp(z.1))
        .unwrap();
    Ok(
        json!({"level":3,"basis":c.basis,"pitch_um":h,"rails":rails,"hotspot":[center(i),i/m+1,c.ambient_c+t],"thermal":stats,"heat_balance_w":total-out,"limitations":"Screening only. Nearest same-net plane taps, prescribed currents, no trace drop or plane Joule heat. Centre samples, 100 um lateral substrate, clipped edge cells. FR4 0.3, Cu 390 W/mK, 20 C resistance. No junction, contact, mesh qualification or measurement."}),
    )
}

#[cfg(test)]
mod distance_tests {
    use super::center_distance;
    #[test]
    fn half_micrometre_span_is_mirror_invariant() {
        assert_eq!(center_distance(&[35, 18], &[93], 1, 2), 119.5);
        assert_eq!(center_distance(&[18, 35], &[93], 1, 2), 119.5);
        assert_eq!(center_distance(&[35, 35], &[93], 1, 2), 128.);
    }
    #[test]
    fn mixed_stack_taps_are_additive() {
        let copper = [35, 18, 18, 35];
        let gaps = [93, 230, 93];
        let distance = |x, y| center_distance(&copper, &gaps, x, y);
        assert_eq!(distance(1, 1), 0.);
        assert_eq!(distance(2, 4), 367.5);
        assert_eq!(distance(1, 4), 487.);
        assert_eq!(
            distance(1, 4),
            distance(1, 2) + distance(2, 3) + distance(3, 4)
        );
    }
}
