//! Reader for the deliberately small photoplotter and drill dialect we emit.
//! No dependency on router state, net labels, display coordinates or route cache.
use crate::{
    check::{self, Artwork},
    fab::{CAM, Files},
    model::*,
};
use std::collections::BTreeMap;

fn number(s: &str) -> Res<i32> {
    if s.is_empty() || !s.bytes().all(|b| b.is_ascii_digit()) {
        return Err(format!("E_CAM invalid integer {s:?}"));
    }
    s.parse().map_err(|_| "E_CAM integer overflow".into())
}
fn decimal(s: &str) -> Res<i32> {
    let (a, b) = s.split_once('.').ok_or("E_CAM expected decimal mm")?;
    let a = number(a)?;
    if a > 200 || b.len() != 3 {
        return Err("E_CAM expected three decimal places".into());
    }
    Ok(a * 1000 + number(b)?)
}
fn xy(s: &str, nc: bool) -> Res<Pt> {
    let (x, y) = s
        .strip_prefix('X')
        .and_then(|s| s.split_once('Y'))
        .ok_or("E_CAM expected XY")?;
    let read = |v| {
        if nc {
            decimal(v)
        } else {
            let nm = number(v)?;
            if nm % 1000 != 0 || nm > 200000000 {
                return Err("E_CAM position outside micrometre grid".into());
            }
            Ok(nm / 1000)
        }
    };
    Ok(Pt(read(x)?, read(y)?))
}
fn drill(data: &str) -> Res<Vec<(Pt, i32)>> {
    let mut lines = data.lines();
    if lines.next() != Some("M48") || lines.next() != Some("METRIC") {
        return Err("E_XNC header".into());
    }
    let mut tools = BTreeMap::new();
    for line in lines.by_ref() {
        if line == "%" {
            break;
        }
        let (id, d) = line
            .strip_prefix('T')
            .and_then(|x| x.split_once('C'))
            .ok_or("E_XNC definition")?;
        if tools.insert(number(id)?, decimal(d)?).is_some() {
            return Err("E_XNC duplicate tool".into());
        }
    }
    if lines.next() != Some("G05") {
        return Err("E_XNC mode".into());
    }
    let mut hits = vec![];
    let mut diam = None;
    let mut ended = false;
    for line in lines {
        if ended {
            return Err("E_XNC trailing data".into());
        }
        if line == "M30" {
            ended = true
        } else if let Some(s) = line.strip_prefix('T') {
            diam = Some(*tools.get(&number(s)?).ok_or("E_XNC unknown tool")?)
        } else {
            hits.push((xy(line, true)?, diam.ok_or("E_XNC no tool")?))
        }
    }
    if !ended {
        return Err("E_XNC incomplete file".into());
    }
    Ok(hits)
}

#[derive(Copy, Clone, Debug, Eq, PartialEq)]
enum Mark {
    BeginPour,
    Flash(Pt, bool, Pt),
    Line(Pt, Pt, i32),
}
fn read(data: &str, type_id: usize) -> Res<Vec<Mark>> {
    let mut lines = data.lines();
    let function = [
        "Copper,L1,Top",
        "Copper,L2,Bot",
        "Soldermask,Top",
        "Soldermask,Bot",
        "Paste,Top",
        "Profile,NP",
    ][type_id];
    let polarity = if matches!(type_id, 2 | 3) {
        "Negative"
    } else {
        "Positive"
    };
    if !lines
        .next()
        .is_some_and(|l| l.starts_with("G04 ") && l.ends_with('*'))
        || lines.next() != Some(format!("%TF.FileFunction,{function}*%").as_str())
        || lines.next() != Some(format!("%TF.FilePolarity,{polarity}*%").as_str())
        || lines.next() != Some("%FSLAX46Y46*%")
        || lines.next() != Some("%MOMM*%")
        || lines.next() != Some("%LPD*%")
    {
        return Err(format!("E_GERBER header {function}"));
    }
    let mut defs = BTreeMap::new();
    for l in lines.by_ref() {
        if l == "G01*" {
            break;
        }
        let (key, dim) = l
            .strip_prefix("%ADD")
            .and_then(|v| v.strip_suffix("*%"))
            .and_then(|v| v.split_once(','))
            .ok_or("E_GERBER aperture")?;
        let (round, k, size) = if let Some(k) = key.strip_suffix('C') {
            let d = decimal(dim)?;
            (true, k, Pt(d, d))
        } else {
            let (x, y) = dim.split_once('X').ok_or("E_GERBER dimensions")?;
            (
                false,
                key.strip_suffix('R').ok_or("E_GERBER shape")?,
                Pt(decimal(x)?, decimal(y)?),
            )
        };
        if size.0 < 2
            || size.1 < 2
            || size.0 % 2 != 0
            || size.1 % 2 != 0
            || defs.insert(number(k)?, (round, size)).is_some()
        {
            return Err("E_GERBER aperture dimensions/id".into());
        }
    }
    let mut pen = None;
    let mut pos = None;
    let mut end = false;
    let mut marks = vec![];
    for line in lines {
        if end {
            return Err("E_GERBER trailing data".into());
        }
        let line = line
            .strip_suffix('*')
            .ok_or("E_GERBER missing terminator")?;
        if line == "G04 AI-EDA pour" && type_id < 2 && pos.is_none() {
            marks.push(Mark::BeginPour);
            continue;
        }
        if line == "M02" {
            end = true;
            continue;
        }
        if let Some(n) = line.strip_prefix('D') {
            pen = Some(*defs.get(&number(n)?).ok_or("E_GERBER unknown aperture")?);
            continue;
        }
        let (p, op) = line.split_once('D').ok_or("E_GERBER operation")?;
        let at = xy(p, false)?;
        let (round, size) = pen.ok_or("E_GERBER no aperture")?;
        match op {
            "03" => marks.push(Mark::Flash(at, round, size)),
            "02" => pos = Some(at),
            "01" if round => {
                let from: Pt = pos.take().ok_or("E_GERBER missing move")?;
                if from == at {
                    return Err("E_GERBER unsupported line".into());
                }
                marks.push(Mark::Line(from, at, size.0))
            }
            _ => return Err("E_GERBER unexpected operation".into()),
        }
    }
    if !end || pos.is_some() {
        return Err("E_GERBER incomplete file".into());
    }
    Ok(marks)
}

pub fn verify(b: &Board, files: &Files) -> Res<Vec<i32>> {
    let mut top = vec![];
    let mut tracks = vec![];
    let mut vias = vec![];
    let mut art = Artwork {
        holes: drill(&files[CAM[6]])?,
        ..Default::default()
    };
    let mut extras = art.holes.clone();
    for p in b.pads.iter().filter(|p| p.drill > 0) {
        let i = extras
            .iter()
            .position(|&h| h == (p.at, p.drill))
            .ok_or_else(|| format!("E_HOLE missing or changed {}", p.id))?;
        extras.remove(i);
    }
    if extras
        .iter()
        .any(|&(_, d)| !b.rules.vias || d != b.rules.drill)
    {
        return Err("E_HOLE unexpected via".into());
    }
    for &(at, _) in &extras {
        check::via(b, at)?;
    }
    for (k, file) in CAM[..6].iter().enumerate() {
        let marks = read(&files[*file], k)?;
        if k == 5 {
            let Pt(w, h) = b.size;
            let outline: Vec<_> = [Pt(0, 0), Pt(w, 0), Pt(w, h), Pt(0, h), Pt(0, 0)]
                .windows(2)
                .map(|p| Mark::Line(p[0], p[1], 100))
                .collect();
            if marks != outline {
                return Err("E_PROFILE outline mismatch".into());
            }
            continue;
        }
        let l = if k % 2 == 0 { 1 } else { 2 };
        let mut expected: Vec<_> = b
            .pads
            .iter()
            .filter(|p| p.layers() & l != 0 && !(k == 4 && p.round))
            .flat_map(|p| {
                p.openings(k)
                    .into_iter()
                    .map(|(at, size)| Mark::Flash(at, p.round, size))
            })
            .collect();
        if k >= 2 {
            if marks != expected {
                return Err(format!("E_FILM {file} aperture mismatch"));
            }
            continue;
        }
        for &(p, _) in &extras {
            expected.push(Mark::Flash(p, true, Pt(b.rules.via, b.rules.via)))
        }
        let mut pouring = false;
        for mark in marks {
            let shape = match mark {
                Mark::BeginPour => {
                    if pouring || b.pour.as_ref().is_none_or(|(_, layer)| *layer != l) {
                        return Err("E_POUR unexpected pour".into());
                    }
                    pouring = true;
                    continue;
                }
                Mark::Flash(at, round, size) => {
                    if pouring {
                        return Err("E_POUR unexpected aperture".into());
                    }
                    let Some(i) = expected.iter().position(|v| *v == mark) else {
                        return Err(format!(
                            "E_FLASH unexpected pad or missing drill near {at:?}"
                        ));
                    };
                    expected.swap_remove(i);
                    if round {
                        if extras.iter().any(|v| v.0 == at) {
                            if b.constraints.blocked(Shape::circle(at, size.0), false) {
                                return Err("E_KEEP_ROUTE via".into());
                            }
                            if l == 1 {
                                vias.push((art.copper.len(), at))
                            }
                        }
                        Shape::circle(at, size.0)
                    } else {
                        Shape::rect(at, size)
                    }
                }
                Mark::Line(a, z, d) => {
                    if d != b.rules.width && (pouring || !b.nets.keys().any(|n| b.width(n) == d)) {
                        return Err("E_WIDTH changed track width".into());
                    }
                    let Pt(dx, dy) = a.minus(z);
                    if dx != 0 && dy != 0 && (!b.rules.diagonal || dx.abs() != dy.abs()) {
                        return Err("E_ANGLE illegal track direction".into());
                    }
                    if pouring {
                        if dy != 0 || dx >= 0 {
                            return Err("E_POUR invalid line".into());
                        }
                        art.poured.push(art.copper.len());
                    }
                    if !pouring && l == 1 && !b.electrical.links.is_empty() {
                        top.push((a, z));
                    }
                    let s = Shape::stroke(a, z, d);
                    if b.constraints.blocked(s, false) {
                        return Err("E_KEEP_ROUTE stroke".into());
                    }
                    if !pouring {
                        tracks.push((art.copper.len(), a, z, l, d))
                    }
                    s
                }
            };
            art.push(shape, l);
        }
        if !expected.is_empty() {
            return Err(format!("E_PAD missing flashes in {file}"));
        }
    }
    let labels = check::verify(b, &art)?;
    let mut routes: BTreeMap<String, Route> = b
        .nets
        .keys()
        .map(|n| (n.clone(), Route::default()))
        .collect();
    for (i, p) in vias {
        routes
            .get_mut(&labels[i])
            .ok_or("E_VIA unexpected via")?
            .vias
            .push(p);
    }
    for (i, x, y, l, w) in tracks {
        let n = &labels[i];
        if b.width(n) != w {
            return Err(format!("E_WIDTH {n} expected {} got {w}", b.width(n)));
        }
        routes
            .get_mut(n)
            .ok_or("E_TRACK on NC")?
            .lines
            .push((x, y, l));
    }
    b.constraints.evaluate(&routes)?;
    crate::erc::measure(b, top.into_iter())
}
