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
    parse_mm(s, 200)
}
fn parse_mm(s: &str, max_mm: i32) -> Res<i32> {
    let (a, b) = s.split_once('.').ok_or("E_CAM expected decimal mm")?;
    let a = number(a)?;
    if b.len() != 3 {
        return Err("E_CAM expected three decimal places".into());
    }
    let fraction = number(b)?;
    if a > max_mm || a == max_mm && fraction != 0 {
        return Err("E_CAM dimension exceeds limit".into());
    }
    Ok(a * 1000 + fraction)
}
fn xy(s: &str, nc: bool) -> Res<Pt> {
    let (x, y) = s
        .strip_prefix('X')
        .and_then(|s| s.split_once('Y'))
        .ok_or("E_CAM expected XY")?;
    let read = |v| {
        if nc {
            parse_mm(v, 500)
        } else {
            let nm = number(v)?;
            if nm % 1000 != 0 || nm > 500000000 {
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
    Zone(usize),
    Flash(Pt, bool, Pt),
    Line(Pt, Pt, i32),
}
fn read(data: &str, type_id: usize, l: Layer, count: usize) -> Res<Vec<Mark>> {
    let mut lines = data.lines();
    let function = match type_id {
        0 | 1 => format!(
            "Copper,L{l},{}",
            if l == 1 {
                "Top"
            } else if l == count {
                "Bot"
            } else {
                "Inr"
            }
        ),
        2 => "Soldermask,Top".into(),
        3 => "Soldermask,Bot".into(),
        4 => "Paste,Top".into(),
        5 => "Profile,NP".into(),
        _ => "Legend,Top".into(),
    };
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
        if let Some(i) = line.strip_prefix("G04 AI-EDA zone ")
            && type_id < 2
            && pos.is_none()
        {
            marks.push(Mark::Zone(number(i)? as usize));
            continue;
        }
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
    let count = b.stack.count();
    if let Some(silk) = files.get("F_Silk.gbr") {
        let expected = crate::fab::legend(b)
            .into_iter()
            .map(|(a, z, w)| Mark::Line(a, z, w))
            .collect::<Vec<_>>();
        if read(silk, 6, 1, count)? != expected {
            return Err("E_FILM legend".into());
        }
    }
    let mut zone_art = vec![vec![]; b.stack.zones.len()];
    let mut marked = vec![false; b.stack.zones.len()];
    let mut checked_fill = vec![];
    let list = CAM[..6]
        .iter()
        .enumerate()
        .map(|(k, s)| (k, if k % 2 == 0 { 1 } else { count }, s.to_string()))
        .chain((2..count).map(|l| (0, l, crate::fab::copper_name(l, count))));
    for (k, l, file) in list {
        let marks = read(&files[&file], k, l, count)?;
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
        let mut zone = None;
        let mut expected: Vec<_> = b
            .pads
            .iter()
            .filter(|p| overlaps(p.layers(), l) && !(k == 4 && p.round))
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
                Mark::Zone(i) => {
                    if pouring || b.stack.zones.get(i).is_none_or(|z| z.layer != l) || marked[i] {
                        return Err("E_ZONE unexpected region".into());
                    }
                    marked[i] = true;
                    zone = Some(i);
                    continue;
                }
                Mark::BeginPour => {
                    if pouring || b.pour.as_ref().is_none_or(|(_, layer)| *layer != l) {
                        return Err("E_POUR unexpected pour".into());
                    }
                    pouring = true;
                    continue;
                }
                Mark::Flash(at, round, size) => {
                    if let Some(i) = zone {
                        if round {
                            return Err("E_ZONE expected rectangle".into());
                        }
                        let shape = Shape::rect(at, size);
                        zone_art[i].push((art.copper.len(), shape));
                        art.push(shape, l, count);
                        continue;
                    }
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
                    if zone.is_some() {
                        return Err("E_ZONE unexpected stroke".into());
                    }
                    if if pouring {
                        d != b.rules.width
                    } else {
                        !b.nets.keys().any(|n| b.width_on(n, l) == d)
                    } {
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
                        checked_fill.push((a, z));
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
            art.push(shape, l, b.stack.count());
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
        if b.width_on(n, l) != w {
            return Err(format!("E_WIDTH {n} expected {} got {w}", b.width_on(n, l)));
        }
        routes
            .get_mut(n)
            .ok_or("E_TRACK on NC")?
            .lines
            .push((x, y, l));
    }
    let regions = crate::zones::build(b, &routes, None, &mut Work::default())?;
    for (i, q) in regions.iter().enumerate() {
        if !marked[i]
            || !q
                .rects
                .iter()
                .copied()
                .eq(zone_art[i].iter().map(|(_, s)| *s))
            || zone_art[i].iter().any(|(id, _)| labels[*id] != q.spec.net)
        {
            return Err(format!("E_ZONE region {i} differs from clipped copper"));
        }
    }
    if files.contains_key("stackup.json")
        && b.pour.is_some()
        && crate::fill::build(b, &routes, None, &mut Work::default())?.0 != checked_fill
    {
        return Err("E_POUR regenerated copper differs".into());
    }
    check::physical(b, &routes, &regions)?;
    let lengths = crate::erc::measure(b, top.into_iter())?;
    if files.contains_key("stackup.json") {
        let actual = Design {
            board: b.clone(),
            routes,
            regions,
            fill: checked_fill,
            work: Work::default(),
            reused: 0,
            scan: Default::default(),
        };
        crate::fab::compare_physical(&actual, files)?;
    }
    Ok(lengths)
}

#[test]
fn long_board_coordinates_are_distinct_from_tool_diameters() {
    assert_eq!(xy("X493.125Y500.000", true).unwrap(), Pt(493125, 500000));
    assert_eq!(
        xy("X493125000Y500000000", false).unwrap(),
        Pt(493125, 500000)
    );
    assert!(xy("X500.001Y0.000", true).is_err());
    assert!(xy("X500000001Y0", false).is_err());
    assert!(decimal("400.000").is_err());
}
