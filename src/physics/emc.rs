//! Frequency screening of each interrupted projection. Never connect two
//! distinct power islands to one another or infer AC closure from DC labels.
use super::*;
use rf::Z;
fn coordinate(v: &Value) -> Pt {
    Pt(v[0].as_i64().unwrap() as i32, v[1].as_i64().unwrap() as i32)
}
fn coupling(d: &Design, n: &str, l: usize, g: &str) -> Res<f64> {
    let b = &d.board;
    let mut cap = 0.;
    for k in 1..=b.stack.count() {
        if l.abs_diff(k) != 1 || b.stack.copper[k - 1].plane.as_deref() != Some(g) {
            continue;
        }
        let (nx, ny) = mesh::dims(b, 100)?;
        let paint = |net: &str, layer| {
            let mut film = vec![0u8; nx * ny];
            for r in d
                .regions
                .iter()
                .filter(|r| r.spec.net == net && r.spec.layer == layer)
            {
                for &s in &r.rects {
                    mesh::paint(&mut film, nx, 100, s, 1)
                }
            }
            for (pt, dia) in ir::holes(d, net) {
                mesh::paint(&mut film, nx, 100, Shape::circle(pt, dia), 0)
            }
            film
        };
        let area = paint(n, l)
            .into_iter()
            .zip(paint(g, k))
            .filter(|(a, b)| a * b != 0)
            .count() as f64
            * 1e-8;
        let core = &b.stack.dielectrics[l.min(k) - 1];
        cap += line::EPS * core.er_milli as f64 * 1e-3 * area / (core.thickness as f64 * 1e-6);
    }
    Ok(cap)
}
pub(super) fn run(d: &Design, q: &Value, m: &ir::Material) -> V {
    let f = rf::hz(q)?;
    if f[0] == 0. || f.len() > 64 {
        return Err(invalid("1..64 positive frequencies"));
    }
    let b = &d.board;
    let ground = string(q, "ground")?;
    if !b.nets.contains_key(ground) {
        return Err(invalid("ground"));
    }
    let budget = pos(q, "budget_ohm")?;
    let rho = m.resistivity(m.temp)?;
    let mut request = q.clone();
    request["detail"] = json!(true);
    let mut base = returns::run(d, &request)?;
    let mut bridges = BTreeMap::<&str, Vec<_>>::new();
    if let Some(bypass) = q.get("bypass") {
        let esr = pos(bypass, "esr_ohm")?;
        let esl = pos(bypass, "esl_h")?;
        let derate = pos(bypass, "fraction")?;
        let mount = pos(bypass, "mount_h")?;
        if derate > 1. {
            return Err(invalid("fraction"));
        }
        for part in &b.parts {
            if !part.kind.starts_with('C') {
                continue;
            }
            let (Ok(a), Ok(z)) = (
                b.pad(&format!("{}.1", part.id)),
                b.pad(&format!("{}.2", part.id)),
            ) else {
                continue;
            };
            let (p, g) = if z.net == ground { (a, z) } else { (z, a) };
            if g.net != ground || p.net == ground || p.net.is_empty() {
                continue;
            }
            let Ok(c) = crate::electric::ir::num(&json!(part.value), "F") else {
                continue;
            };
            if c > 0. {
                bridges.entry(&p.net).or_default().push((
                    &part.id,
                    p.at,
                    g.at,
                    c * derate,
                    esr,
                    esl + mount,
                ))
            }
        }
    }
    let mut planes = BTreeMap::new();
    let mut records = vec![];
    let mut worst = 0.;
    let mut focus = Value::Null;
    let mut missing = 0;
    let mut over = 0;
    let mut total = 0.;
    for row in base["cuts"].as_array_mut().unwrap() {
        let l = row["ref"].as_u64().unwrap() as usize;
        let layer = row["layer"].as_u64().unwrap() as usize;
        let a = coordinate(&row["a"]);
        let z = coordinate(&row["b"]);
        let n = string(row, "reference_net")?.to_string();
        let sig = string(row, "net")?.to_string();
        let id = hash(&json!([sig, layer, l, point(a), point(z)]).to_string());
        let width = b.width_on(&sig, layer) as f64;
        let thick = b.stack.copper[l - 1].thickness as f64;
        let ground_plane = n == ground;
        let cap = if ground_plane {
            0.
        } else {
            let k = (n.clone(), l);
            if !planes.contains_key(&k) {
                planes.insert(k.clone(), coupling(d, &n, l, ground)?);
            }
            planes[&k]
        };
        let nearest = |p: Pt| {
            bridges
                .get(n.as_str())
                .and_then(|items| items.iter().min_by_key(|v| v.1.d2(p)))
        };
        let (left, right) = (nearest(a), nearest(z));
        let direct = row["path_um"].as_f64().is_some();
        let mut spectrum = vec![];
        let mut peak = 0f64;
        let resolved = row["path_um"].as_f64().is_some_and(|len| len > 0.);
        let closed = resolved
            && (ground_plane || left.zip(right).is_some_and(|(x, y)| x.0 != y.0) || cap > 0.);
        let mut issue = if direct {
            "verify actual endpoint references"
        } else {
            "reroute onto contiguous reference"
        };
        if closed {
            let len = pos(row, "path_um")?;
            let induct = pos(row, "loop_proxy_h")?;
            for &hz in &f {
                let w = 2. * PI * hz;
                let skin = (rho / (4e-7 * PI * PI * hz)).sqrt() * 1e6;
                let mut loss = Z(rho * 1e6 * len / (width * thick.min(skin)), w * induct);
                if !ground_plane {
                    for (pt, c) in [(a, left), (z, right)] {
                        let mut y = Z(0., w * cap * 0.5);
                        if let Some(&(_, p, g, c, r, l)) = c
                            && left.unwrap().0 != right.unwrap().0
                        {
                            let lead = (p.d2(pt) as f64).sqrt() + (p.d2(g) as f64).sqrt();
                            let mount = l + 4e-7
                                * PI
                                * lead
                                * 1e-6
                                * b.stack
                                    .distance(layer, row["ref"].as_u64().unwrap() as usize)
                                    as f64
                                / width;
                            y = y + Z::ONE / Z(r, w * mount - 1. / (w * c))
                        }
                        if y.abs() < 1e-18 {
                            return Err("E_SINGULAR reference transition".into());
                        }
                        loss = loss + Z::ONE / y
                    }
                }
                peak = peak.max(loss.abs());
                spectrum.push([hz, loss.0, loss.1, loss.abs()]);
            }
            if peak > budget {
                over += 1;
                issue = if ground_plane {
                    "shorten detour or add ground stitching"
                } else {
                    "move to ground reference or verify local bypass"
                }
            }
            if peak > worst {
                worst = peak;
                focus = json!([sig, layer, point(a), id])
            }
            total += peak;
        } else {
            missing += 1;
            issue = "no demonstrated AC path, inspect supply island and endpoint bypass"
        }
        row["id"] = json!(id);
        row["dc_same_net_path"] = json!(direct);
        if direct && !resolved {
            row["limitation"] = json!("coincident raster contacts, refine pitch");
            issue = "repeat at finer pitch before estimating loop impedance";
        }
        row["ac_model_available"] = json!(closed);
        row["plane_f"] = json!(cap);
        row["transition_caps"] = json!([left.map(|x| x.0), right.map(|x| x.0)]);
        row["impedance"] = json!(spectrum);
        row["peak_ohm"] = json!(closed.then_some(peak));
        row["within_budget"] = json!(closed.then_some(peak <= budget));
        row["recommendation"] = json!(issue);
        records.push(row.take())
    }
    let mut metrics = base["metrics"].take();
    metrics["unknown"] = json!(missing);
    metrics["over_budget"] = json!(over);
    metrics["peak_ohm"] = json!(focus.is_array().then_some(worst));
    metrics["sum_cut_peaks_ohm"] = json!(total);
    let mut out = json!({"level":1,"metrics":metrics,"worst":focus,"hz":f,"budget_ohm":budget,"classification":base["classification"],"measured":false,"scope":"Local same-net raster detours. Trace-width return strip RL, skin-limited thickness. Ground-referenced endpoints assumed. Separate supply transitions through two half adjacent-plane capacitances and optional distinct physical bypasses. No connector model, full HF current solution, radiation or compliance."});
    if q["detail"] == true {
        out["cuts"] = json!(records);
        out["transitions"] = base["transitions"].take()
    }
    Ok(out)
}
