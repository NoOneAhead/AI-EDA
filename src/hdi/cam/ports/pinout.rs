//! Optional top-side connection table. Only the ordered set of ports is
//! declared. Each signal name comes from the final physical pin assignment.
use super::*;

const MARGIN: i32 = 2100;
const SEP: i32 = 6;

fn text_width(text: &str) -> i32 {
    4 * text.len() as i32 - 1
}

fn entries(d: &Deck, ids: &[String]) -> Res<Vec<Vec<String>>> {
    let mut rows = vec![vec!["PORT".to_string()]];
    let mut headers = Set::new();
    require((1..=12).contains(&ids.len()), "E_SILK table size")?;
    for id in ids {
        let label = d
            .rules
            .port_labels
            .get(id)
            .ok_or("E_SILK unlabelled table row")?;
        require(headers.insert(label), "E_SILK duplicate table row")?;
        let p = d
            .parts
            .iter()
            .find(|p| p.id == *id && !p.bottom)
            .ok_or("E_SILK missing port")?;
        let pkg = p.package.as_ref().ok_or("E_SILK package")?;
        require(
            (1..=12).contains(&pkg.sites.len()),
            "E_SILK table contact count",
        )?;
        let mut row = vec![label.clone()];
        for (i, pin) in pkg.sites.iter().enumerate() {
            require(
                pin.0 == (i + 1).to_string(),
                "E_SILK sequential contacts required",
            )?;
            let name = p.bind.get(&pin.0).map_or("NC", String::as_str);
            require(
                !name.is_empty()
                    && name.len() <= 16
                    && name.chars().all(|c| font::paths(c).is_some())
                    && (name != "NC" || !p.bind.contains_key(&pin.0)),
                "E_SILK table needs unambiguous uppercase net names up to 16 characters",
            )?;
            if rows[0].len() <= i + 1 {
                rows[0].push(pin.0.clone());
            }
            row.push(name.to_string());
        }
        rows.push(row);
    }
    Ok(rows)
}

// Center a one-bank table along its bank. For mixed banks prefer corners,
// then distance to the selected ports. Keep more breathing room if possible.
// The box must be wholly clear, including blank inter-column space.
fn anchor(b: &Board, ids: &[String], size: Pt, obstacles: &[Shape]) -> Res<Pt> {
    let d = &b.d;
    let free = d.size.minus(size).minus(Pt(2 * MARGIN, 2 * MARGIN));
    require(
        free.0.min(free.1) >= 0,
        "E_SILK table too large. Select fewer ports",
    )?;
    let count = ids.len() as i32;
    let center = d
        .parts
        .iter()
        .filter(|p| ids.contains(&p.id))
        .fold(Pt(0, 0), |sum, p| sum.plus(p.at));
    let center = Pt(center.0 / count, center.1 / count);
    let mut edges = ids.iter().map(|id| {
        d.rules
            .edge
            .get(id)
            .and_then(|row| row.first())
            .map(|e| e.0.as_str())
    });
    let edge = edges.next().flatten();
    let single = edge.filter(|_| count >= 2 && edges.all(|e| e == edge));
    let mut candidates = Vec::new();
    let pitch = 1000.max(free.0.max(free.1) / 90);
    let samples = |span: i32, target: i32| {
        let mut points: Vec<_> = (0..=(span + pitch - 1) / pitch)
            .map(|i| (i * pitch).min(span))
            .collect();
        if single.is_some() {
            points.push(target.clamp(0, span));
        }
        points
    };
    let ys = samples(free.1, center.1 - MARGIN - size.1 / 2);
    for a in samples(free.0, center.0 - MARGIN - size.0 / 2) {
        for &z in &ys {
            let corner = a.min(free.0 - a) + z.min(free.1 - z);
            let at = Pt(MARGIN + size.0 / 2 + a, MARGIN + size.1 / 2 + z);
            let lateral = match single {
                Some("top" | "bottom") => (at.0 - center.0).abs(),
                Some(_) => (at.1 - center.1).abs(),
                None => corner,
            };
            candidates.push((lateral, at.taxicab(center), at));
        }
    }
    candidates.sort_unstable();
    for gap in [1700, 1000, 500] {
        for &(_, _, at) in &candidates {
            let ink = Shape::rect(at, size);
            if obstacles.iter().all(|&s| !ink.too_close(s, gap)) {
                return Ok(at.minus(Pt(size.0 / 2 - STEP / 2, -size.1 / 2 + STEP / 2)));
            }
        }
    }
    Err("E_SILK table has no clear area. Select fewer ports or omit pinout".into())
}

pub(super) fn draw(b: &Board, film: &mut Film, obstacles: &mut Vec<Shape>) -> Res<()> {
    let tables = b.d.rules.port_pinout.groups();
    let mut names = Set::new();
    require(
        (1..=4).contains(&tables.len())
            && tables.iter().flatten().all(|id| names.insert(id))
            && names.len() <= 12,
        "E_SILK duplicate or excessive table rows",
    )?;
    for (part, &(body, _)) in b.d.parts.iter().zip(&b.bodies) {
        if let Some(exit) = arrange::wire_exit(part) {
            obstacles.push(arrange::access_area(body, Some(exit), b.d.size));
        }
    }
    for ids in tables {
        group(b, ids, film, obstacles)?;
    }
    Ok(())
}

fn group(b: &Board, ids: &[String], film: &mut Film, obstacles: &mut Vec<Shape>) -> Res<()> {
    let rows = entries(&b.d, ids)?;
    let widths: Vec<_> = (0..rows[0].len())
        .map(|i| {
            rows.iter()
                .filter_map(|r| r.get(i))
                .map(|s| text_width(s))
                .max()
                .unwrap()
        })
        .collect();
    let width = widths.iter().sum::<i32>() + SEP * (widths.len() as i32 - 1);
    let height = 15 + 9 * (rows.len() as i32 - 2);
    let size = Pt(width * STEP, height * STEP);
    let at = anchor(b, ids, size, obstacles)?;
    obstacles.push(Shape::rect(
        at.plus(Pt((size.0 - STEP) / 2, -(size.1 - STEP) / 2)),
        size,
    ));
    font::rule(film, at.plus(Pt(0, -7 * STEP)), size.0);
    for (i, row) in rows.iter().enumerate() {
        let y0 = if i == 0 { 0 } else { 9 * i as i32 + 1 };
        let mut col = 0;
        for (j, (cell, &span)) in row.iter().zip(&widths).enumerate() {
            let offset = if j == 0 {
                0
            } else {
                (span - text_width(cell)) / 2
            };
            for (k, c) in cell.chars().enumerate() {
                let start = at.plus(Pt((col + offset + 4 * k as i32) * STEP, -y0 * STEP));
                font::draw(film, c, start, 0)?;
            }
            col += span + SEP;
        }
    }
    Ok(())
}
