//! A routed, immutable copper snapshot in 10 nm polygon units.
//! Artwork, thermal integration and the constrained triangulator consume these rings.
use super::*;
use fem::{IP, ring};
use i_overlay::core::{
    fill_rule::FillRule,
    overlay::{Overlay, ShapeType},
    overlay_rule::OverlayRule,
};
use serde::{Deserialize, Serialize};
use std::{path::Path, sync::Arc};
mod bench;
mod build;
mod cam;
pub(crate) mod pulse;
mod search;
mod session;
pub(crate) use session::Live;
pub(super) mod switches;
type Aperture = (usize, bool, Pt, Pt, Vec<(Pt, Pt)>);
type Rings = Vec<Vec<IP>>;
#[derive(Clone, Debug, Serialize)]
pub(super) struct Barrel {
    pub at: Pt,
    pub first: usize,
    pub last: usize,
    pub bore: i32,
    pub wall: f64,
    pub tool: i32,
    pub kind: String,
}
#[derive(Default, Debug)]
pub(crate) struct Copper {
    films: BTreeMap<(usize, String), Rings>,
    holes: BTreeMap<String, Vec<Barrel>>,
    npth: Vec<(Pt, i32)>,
    tracks: Vec<(String, usize, Pt, Pt, i32)>,
    apertures: Vec<Aperture>,
}
fn combine(a: &Rings, b: &Rings, rule: OverlayRule) -> Rings {
    let mut o = Overlay::new(64);
    for s in a {
        o.add_contour(s, ShapeType::Subject);
    }
    for s in b {
        o.add_contour(s, ShapeType::Clip);
    }
    o.overlay(rule, FillRule::NonZero)
        .into_iter()
        .flatten()
        .collect()
}
impl Copper {
    pub(super) fn get(&self, n: &str, l: usize) -> Rings {
        self.films.get(&(l, n.into())).cloned().unwrap_or_default()
    }
    pub(super) fn contours(&self, l: usize) -> Rings {
        let a = self
            .films
            .iter()
            .filter(|((k, _), _)| *k == l)
            .flat_map(|(_, r)| r.iter().cloned())
            .collect();
        let b = self
            .holes
            .values()
            .flatten()
            .filter(|v| v.first <= l && l <= v.last)
            .map(|v| ring(Shape::circle(v.at, v.bore)))
            .collect();
        combine(&a, &b, OverlayRule::Difference)
    }
    fn report(&self, b: &Board, detail: bool) -> Value {
        let mut z = json!({"layers":b.stack.count(),"size_um":b.size,"nets":b.nets.len(),"pins":b.pads.len(),"segments":self.tracks.len(),"contours":self.films.values().map(Vec::len).sum::<usize>(),"barrels":self.holes.values().map(Vec::len).sum::<usize>(),"npth":self.npth.len(),"copper_um":b.stack.copper.iter().map(|c|c.thickness).collect::<Vec<_>>(),"dielectric_um":b.stack.dielectrics.iter().map(|d|d.thickness).collect::<Vec<_>>()});
        if detail {
            z["parts"] = json!(
                b.parts
                    .iter()
                    .map(|p| json!([p.id, p.kind, p.value, p.center, p.rot, p.face]))
                    .collect::<Vec<_>>()
            );
            z["pads"] = json!(
                b.pads
                    .iter()
                    .map(|p| json!([p.id, p.net, p.at, p.face.max(1), p.size, p.round, p.drill]))
                    .collect::<Vec<_>>()
            );
            z["drills"] = json!(self.holes);
            z["mechanical"] = json!(self.npth);
            z["tracks"] = json!(self.tracks);
            z["films_10nm"] = json!(
                self.films
                    .iter()
                    .map(|((l, n), r)| json!([
                        l,
                        n,
                        r.iter()
                            .map(|p| p.iter().map(|s| [s.x, s.y]).collect::<Vec<_>>())
                            .collect::<Vec<_>>()
                    ]))
                    .collect::<Vec<_>>()
            );
        }
        z
    }
}
pub(super) fn barrels(d: &Design, n: &str, q: &Value) -> Res<Vec<Barrel>> {
    if let Some(c) = &d.work.physical {
        return Ok(c.holes.get(n).cloned().unwrap_or_default());
    }
    ir::holes(d, n)
        .into_iter()
        .map(|(at, dia)| {
            Ok(Barrel {
                at,
                first: 1,
                last: d.board.stack.count(),
                bore: dia,
                tool: dia,
                wall: pos(q, "plating_um")?,
                kind: "PTH".into(),
            })
        })
        .collect()
}
fn plan(q: &Value) -> V {
    let m = ir::Material::load(q)?;
    let a = pos(q, "amps")?;
    let r = (pos(q, "drop_v")? / a).min(pos(q, "loss_w")? / (a * a));
    let area = m.resistivity(num(q, "temp_c")?)? * pos(q, "length_mm")? * 1e9 / r;
    let step = count(q, "step_um", 50, 5000)? as f64;
    let mut rows = vec![];
    for p in list(q, "stacks_um", 32)? {
        let v = p
            .as_array()
            .filter(|t| !t.is_empty() && t.len() <= 32)
            .ok_or("E_STACK thicknesses")?;
        let t = v
            .iter()
            .map(|x| {
                x.as_u64()
                    .filter(|t| (1..=500).contains(t))
                    .ok_or("E_STACK thickness")
            })
            .sum::<Result<u64, _>>()? as f64;
        let w = (area / t / step).ceil().max(1.) * step;
        let drop = a * r * area / (t * w);
        rows.push(json!({"stack_um":p,"width_um":w,"drop_v":drop,"loss_w":a*drop,"fits":w<=pos(q,"available_um")?}))
    }
    Ok(
        json!({"level":1,"min_area_um2":area,"candidates":rows,"thermal":null,"scope":"uniform bars between equipotential ends, no ports or spreading"}),
    )
}
pub(crate) fn run(q: &Value, out: Option<&Path>) -> V {
    if q["op"] == "power_optimize" {
        return search::optimize(q, out);
    }
    if q["op"] != "power_board" && out.is_some() {
        return Err(invalid("output only for board"));
    }
    match q["op"].as_str() {
        Some("conductor") if q.get("bars").is_some() => return bench::bars(q),
        Some("conductor") => return plan(q),
        Some("switching" | "power_model") => return switches::query(q),
        _ => {}
    }
    let now = std::time::Instant::now();
    let mut a = evaluate(&mut assemble(q)?, q, out, &mut Cache::default())?;
    a["total_us"] = json!(now.elapsed().as_micros());
    Ok(a)
}
fn assemble(q: &Value) -> Res<Snapshot> {
    if let Some(s) = q["text"].as_str() {
        if q.get("board").is_some() {
            return Err(invalid("one geometry source"));
        }
        let mut snap = Snapshot::build(s.into(), None)?;
        let cu = build::from_design(&snap.d, q)?;
        snap.d.work.physical = Some(Arc::new(cu));
        Ok(snap)
    } else {
        crate::hdi::physical(q)
    }
}
fn evaluate(snap: &mut Snapshot, q: &Value, out: Option<&Path>, cache: &mut Cache) -> V {
    let now = std::time::Instant::now();
    let c = snap.d.work.physical.as_ref().ok_or("E_COPPER")?;
    let geometry = c.report(&snap.d.board, true);
    let key = hash(&geometry.to_string());
    if !snap.code.ends_with(&key) {
        snap.code.push_str(&key);
    }
    if q.get("revision").is_some_and(|v| v != &key) {
        return Err("E_CONFLICT stale copper".into());
    }
    let mut result = json!({"ok":true,"qualified":false,"measured":false,"revision":key,"ir":c.report(&snap.d.board,false),"junction_c":null});
    if q.get("loops").is_some() {
        result["loops"] = fem::loops::run(&snap.d, q)?;
    }

    if q.get("conditions").is_some() && q.get("cases").is_some() {
        return Err(invalid("conditions or cases"));
    }
    let mut rows = vec![];
    let items = if let Some(z) = q.get("cases") {
        z.as_array()
            .filter(|z| !z.is_empty() && z.len() <= 128)
            .ok_or("E_CASES")?
            .iter()
            .collect::<Vec<_>>()
    } else {
        q.get("conditions").into_iter().collect()
    };
    for item in items {
        let mut job = item.clone();
        if !job.is_object() {
            return Err(invalid("conditions"));
        }
        job["op"] = json!("electrothermal");
        job["integrate"] = json!("polygon");
        job["spread"] = json!("area");
        job["copper_faces"] = json!(true);
        job["detail"] = json!(true);
        if job.get("switching").is_some() {
            for (site, v) in job["switching"].as_object().ok_or("E_SWITCH devices")? {
                if !snap
                    .d
                    .board
                    .parts
                    .iter()
                    .any(|p| p.id == *site && v["mpn"] == p.value)
                {
                    return Err(invalid("switch site or part mismatch"));
                }
            }
            if job.get("watts").is_some_and(|v| !v.is_object()) {
                return Err(invalid("watts"));
            }
            switches::bind(&mut job)?
        }
        let mut a = cache.request(Some(snap), &job)?;
        let tol = |metric: &str, scale: f64| {
            a["numeric"][metric]
                .as_f64()
                .is_some_and(|v| v >= 0. && v <= 1e-8 + 1e-6 * scale)
        };
        let conductor = ["sheet_w", "barrel_w", "contact_w"]
            .iter()
            .map(|&k| a["metrics"][k].as_f64().unwrap_or_default())
            .sum::<f64>();
        let amps = a["paths"]
            .as_array()
            .into_iter()
            .flatten()
            .map(|x| x[3].as_f64().unwrap_or_default().abs())
            .sum::<f64>();
        let pass = tol("kcl_a", amps)
            && tol("residual_a", amps)
            && tol("electrical_w", conductor)
            && a["constraints"] != "fail"
            && a["constraints"] != "unknown"
            && a["numeric"]["converged"] == true
            && a["numeric"]["thermal_w"].as_f64().is_some_and(|x| {
                x <= 1e-7 + 1e-6 * a["metrics"]["heat_w"].as_f64().unwrap_or_default().abs()
            });
        if !pass {
            result["ok"] = json!(false)
        }
        if q["detail"] != true {
            a = json!({"constraints":a["constraints"],"status":a["status"],"metrics":a["metrics"],"critical":a["critical"],"numeric":a["numeric"],"scope":a["scope"],"checks":a["checks"],"level":3});
        }
        rows.push(a)
    }
    if !rows.is_empty() {
        result["results"] = json!(rows)
    }
    if q["detail"] == true {
        result["ir"] = geometry.clone();
    }
    if let Some(out) = out {
        if result["ok"] != true {
            return Err("E_CAM unconverged".into());
        }
        cam::emit(out, &snap.d, c, &geometry, q.get("mounting"))?;
    }
    result["compute_us"] = json!(now.elapsed().as_micros());
    Ok(result)
}

pub(crate) fn from_hdi(
    h: &crate::hdi::board::Board,
    runs: &[crate::hdi::board::Run],
) -> Res<Snapshot> {
    use crate::hdi::stack::Drill;
    let t = &h.d;
    let mut stack = crate::stack::Stack::new(h.n())?;
    for (a, &x) in stack.copper.iter_mut().zip(&t.copper) {
        a.thickness = x
    }
    for (a, &x) in stack.dielectrics.iter_mut().zip(&t.dielectric) {
        a.thickness = x
    }
    let mut b = Board {
        partitions: Default::default(),
        mech: Default::default(),
        stack,
        electrical: Default::default(),
        poses: Default::default(),
        constraints: Default::default(),
        name: h.key.clone(),
        size: t.size,
        rules: Rules {
            edge: 300,
            width: t.line,
            gap: t.gap,
            grid: t.grid,
            ..Default::default()
        },
        parts: vec![],
        pads: vec![],
        nets: h.nets.clone(),
        checks: vec![],
        variant: 0,
        pour: None,
    };
    let mut c = Copper {
        npth: t.npth.clone(),
        ..Default::default()
    };
    for (i, &(a, dia)) in t.npth.iter().enumerate() {
        b.mech.holes.push(crate::mfg::mechanical::Hole {
            id: format!("NPTH{i}"),
            a,
            z: a,
            dia,
            plated: false,
            land: 0,
            guard: dia + 500,
        })
    }
    for p in &t.parts {
        b.parts.push(Part {
            id: p.id.clone(),
            center: p.at,
            face: if p.bottom { h.n() } else { 1 },
            value: p.mpn.clone(),
            kind: p.mpn.clone(),
            pattern: None,
            rot: p.rot,
        });
    }
    let mut films = BTreeMap::<(usize, String), Rings>::new();
    for pin in &h.pins {
        let land = pin.land.as_ref().ok_or("E_LAND")?;
        let p = Pad {
            face: pin.l,
            id: pin.id.clone(),
            at: pin.at,
            size: land.size,
            round: !land.rect,
            window: false,
            drill: 0,
            net: pin.net.clone(),
        };
        c.apertures.push((
            pin.l,
            p.round,
            p.at,
            land.mask,
            land.paste_offsets
                .as_deref()
                .unwrap_or(&[Pt(0, 0)])
                .iter()
                .map(|x| (pin.at.plus(*x), land.paste))
                .collect(),
        ));
        films
            .entry((
                pin.l,
                if pin.net.is_empty() {
                    format!("~{}", pin.id)
                } else {
                    pin.net.clone()
                },
            ))
            .or_default()
            .push(ring(p.shape()));
        b.pads.push(p);
    }
    for (&l, n) in &t.planes {
        let mut holes = vec![];
        for r in runs.iter().filter(|r| r.net != *n) {
            for v in &r.vias {
                if v.layers().contains(&l) {
                    holes.push(ring(Shape::circle(v.at, v.anti)))
                }
            }
        }
        for &(p, d) in &t.npth {
            holes.push(ring(Shape::circle(p, d + 500)))
        }
        let mut base = combine(
            &vec![ring(Shape::rect(
                Pt(t.size.0 / 2, t.size.1 / 2),
                t.size.minus(Pt(600, 600)),
            ))],
            &holes,
            OverlayRule::Difference,
        );
        // Normalize outer orientation before adding further positive features.
        orient(&mut base);
        films.insert((l, n.clone()), base);
    }
    for r in runs {
        for &(a, p, l) in &r.lines {
            c.tracks.push((r.net.clone(), l, a, p, t.line));
            films
                .entry((l, r.net.clone()))
                .or_default()
                .push(ring(Shape::stroke(a, p, t.line)))
        }
        for v in &r.vias {
            if !v.nfp.is_empty() || v.backdrill.is_some() {
                return Err(invalid("trimmed HDI barrel"));
            }
            for l in v.layers() {
                films
                    .entry((l, r.net.clone()))
                    .or_default()
                    .push(ring(Shape::circle(v.at, v.pad(l))))
            }
            let kind = match v.drill {
                Drill::Through => "PTH",
                Drill::Laser => "LASER",
                Drill::Buried => "CORE",
                Drill::Blind => "BLIND",
            };
            c.holes.entry(r.net.clone()).or_default().push(Barrel {
                at: v.at,
                first: v.first,
                last: v.last,
                bore: v.finished,
                tool: v.tool,
                wall: f64::from(v.plate),
                kind: kind.into(),
            });
        }
        if let Some((p, l)) = r.probe {
            films
                .entry((l, r.net.clone()))
                .or_default()
                .push(ring(Shape::circle(p, 500)));
            c.apertures.push((l, true, p, Pt(560, 560), vec![]));
        }
    }
    for (k, r) in films {
        c.films.insert(k, combine(&r, &vec![], OverlayRule::Union));
    }
    c.verify(&b)?;
    Ok(Snapshot {
        code: h.key.clone(),
        d: Design {
            board: b,
            work: Work {
                physical: Some(Arc::new(c)),
                ..Default::default()
            },
            routes: BTreeMap::new(),
            reused: 0,
            fill: vec![],
            scan: Default::default(),
            regions: vec![],
        },
    })
}
fn orient(r: &mut Rings) {
    let area = |p: &Vec<IP>| {
        p.iter()
            .zip(p.iter().cycle().skip(1))
            .map(|(a, b)| a.x as i128 * b.y as i128 - b.x as i128 * a.y as i128)
            .sum::<i128>()
    };
    if r.iter().map(area).sum::<i128>() < 0 {
        for p in r {
            p.reverse()
        }
    }
}
