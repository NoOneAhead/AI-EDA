use super::*;
use std::{fmt::Write, fs};
fn signed(r: &[IP]) -> i128 {
    r.iter()
        .zip(r.iter().cycle().skip(1))
        .map(|(p, q)| p.x as i128 * q.y as i128 - p.y as i128 * q.x as i128)
        .sum()
}
fn inside(p: Pt, r: &[IP]) -> bool {
    let (x, y) = ((p.0 * 100) as f64, (p.1 * 100) as f64);
    let mut v = false;
    for (a, b) in r.iter().zip(r.iter().cycle().skip(1)) {
        if (a.y as f64 > y) != (b.y as f64 > y)
            && x < a.x as f64 + (b.x - a.x) as f64 * (y - a.y as f64) / (b.y - a.y) as f64
        {
            v = !v
        }
    }
    v
}
fn find(d: &mut [usize], mut i: usize) -> usize {
    while d[i] != i {
        d[i] = d[d[i]];
        i = d[i]
    }
    i
}
impl Copper {
    pub(super) fn verify(&self, b: &Board) -> Res<()> {
        // The seed router has checked clearance. Also verify connectivity after Boolean operations.
        for (net, ids) in &b.nets {
            let mut rings = vec![];
            for ((l, n), r) in &self.films {
                if n == net {
                    for p in r {
                        rings.push((*l, p, signed(p).abs()))
                    }
                }
            }
            let mut ids0 = (0..rings.len()).collect::<Vec<_>>();
            let port = |p: Pt, l: usize| -> Res<usize> {
                let mut count = 0;
                let mut hit = None;
                let mut min = i128::MAX;
                for (i, (z, r, a)) in rings.iter().enumerate() {
                    if *z == l && inside(p, r) {
                        count += 1;
                        if *a < min {
                            min = *a;
                            hit = Some(i)
                        }
                    }
                }
                hit.filter(|_| count % 2 != 0)
                    .ok_or_else(|| format!("E_OPEN {net} {p:?} L{l}"))
            };
            if let Some(v) = self.holes.get(net) {
                for x in v {
                    let a = port(x.at, x.first)?;
                    for l in x.first + 1..=x.last {
                        let k = find(&mut ids0, port(x.at, l)?);
                        ids0[k] = find(&mut ids0, a)
                    }
                }
            }
            let mut nodes = BTreeSet::new();
            for &i in ids {
                let p = &b.pads[i];
                nodes.insert(find(&mut ids0, port(p.at, p.face.max(1))?));
            }
            if nodes.len() != 1 {
                return Err(format!("E_OPEN {net} terminals"));
            }
        }
        Ok(())
    }
}
fn gerber(mut r: Vec<&Vec<IP>>) -> String {
    r.sort_by_key(|p| std::cmp::Reverse(signed(p).abs()));
    let mut s = "%FSLAX46Y46*%\n%MOMM*%\n%ADD10C,0.010*%\nG01*\nD10*\n".to_string();
    let sign = r.first().map_or(1, |p| signed(p).signum());
    for ring in r {
        let tone = if signed(ring).signum() == sign {
            "D"
        } else {
            "C"
        };
        writeln!(s, "%LP{tone}*%\nG36*").unwrap();
        for (i, p) in ring.iter().chain(ring.first()).enumerate() {
            writeln!(
                s,
                "X{}Y{}D0{}*",
                10 * p.x,
                10 * p.y,
                if i == 0 { 2 } else { 1 }
            )
            .unwrap()
        }
        s.push_str("G37*\n")
    }
    s + "M02*\n"
}
pub(super) fn emit(
    path: &Path,
    d: &Design,
    c: &Copper,
    g: &Value,
    mounting: Option<&Value>,
) -> Res<()> {
    let mut bottom = BTreeSet::new();
    if let Some(spec) = mounting {
        let a = spec["tht_bottom"].as_array().ok_or("E_CAM tht_bottom")?;
        for id in a {
            let id = id.as_str().ok_or("E_CAM part")?;
            if !bottom.insert(id)
                || !d
                    .board
                    .pads
                    .iter()
                    .any(|p| p.drill > 0 && p.id.split_once('.').is_some_and(|(r, _)| r == id))
            {
                return Err(invalid("unique through-hole assembly reference"));
            }
        }
    }
    let b = &d.board;
    let mut files = BTreeMap::new();
    for l in 1..=b.stack.count() {
        let r = c
            .films
            .iter()
            .filter(|((k, _), _)| *k == l)
            .flat_map(|(_, v)| v.iter())
            .collect();
        files.insert(format!("L{l}.gbr"), gerber(r));
    }
    let mut groups: BTreeMap<String, Vec<_>> = BTreeMap::new();
    for v in c.holes.values().flatten() {
        groups
            .entry(format!("{}_L{}-L{}.drl", v.kind, v.first, v.last))
            .or_default()
            .push((v.at, v.tool));
    }
    if !c.npth.is_empty() {
        groups.insert(format!("NPTH_L1-L{}.drl", b.stack.count()), c.npth.clone());
    }
    for (name, v) in groups {
        files.insert(name, crate::hdi::cam::drill(v));
    }
    files.insert("Outline.gbr".into(), crate::fab::film(d, 5, 1));
    for (l, side) in [(1, "Top"), (b.stack.count(), "Bot")] {
        if c.apertures.is_empty() {
            files.insert(
                format!("Mask{l}.gbr"),
                crate::fab::film(d, if l == 1 { 2 } else { 3 }, l),
            );
            // Never rewrite a versioned historical CAM manifest. Explicit assembly
            // requests label both stencil faces, including an empty bottom film.
            let mut paste = crate::fab::film(d, 4, l);
            if mounting.is_some() && l != 1 {
                paste = paste.replacen("Paste,Top", "Paste,Bot", 1)
            }
            files.insert(format!("Paste{l}.gbr"), paste);
        } else {
            let mut mask = crate::fab::Film::new(format!("Soldermask,{side}"), true);
            let mut paste = crate::fab::Film::new(format!("Paste,{side}"), false);
            for (layer, circle, at, size, win) in &c.apertures {
                if *layer == l {
                    mask.flash(*at, *circle, *size);
                    for (p, v) in win {
                        paste.flash(*p, *circle, *v)
                    }
                }
            }
            files.insert(format!("Mask{l}.gbr"), mask.finish());
            files.insert(format!("Paste{l}.gbr"), paste.finish());
        }
    }
    let mut bom = String::from("Ref,Footprint,Value,Qty,LibraryID\r\n");
    let mut pos = String::from("Ref,X_mm,Y_mm,Angle_ccw,Side,Mount\r\n");
    let csv = |v: &str| format!("\"{}\"", v.replace('"', "\"\""));
    for p in &b.parts {
        let tht = b
            .pads
            .iter()
            .any(|a| a.drill > 0 && a.id.split_once('.').is_some_and(|(id, _)| id == p.id));
        writeln!(
            bom,
            "{},{},{},1,{}\r",
            csv(&p.id),
            csv(&p.kind),
            csv(&p.value),
            csv(b.electrical.devices.get(&p.id).map_or("", String::as_str))
        )
        .unwrap();
        writeln!(
            pos,
            "{},{:.3},{:.3},{},{},{}\r",
            csv(&p.id),
            p.center.0 as f64 / 1000.,
            p.center.1 as f64 / 1000.,
            p.rot,
            if p.face > 1 || bottom.contains(p.id.as_str()) {
                "Bottom"
            } else {
                "Top"
            },
            if tht { "THT" } else { "SMT" }
        )
        .unwrap();
    }
    files.insert("BOM.csv".into(), bom);
    files.insert("placement.csv".into(), pos);
    files.insert("physical.json".into(), g.to_string());
    files.insert("manifest.json".into(),json!({"review_only":true,"sha256":files.iter().map(|(k,v)|(k,hash(v))).collect::<BTreeMap<_,_>>()}).to_string());
    fs::create_dir(path).map_err(|e| format!("E_OUTPUT {e}"))?;
    for (name, s) in files {
        fs::write(path.join(name), s).map_err(|e| format!("E_OUTPUT {e}"))?
    }
    Ok(())
}
