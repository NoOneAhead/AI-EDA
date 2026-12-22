//! Outward-facing connector labels on the physical top silkscreen.
//! Ink positions depend only on verified terminal positions. Reserve the
//! entire text box and check actual mask apertures, top bodies and holes.
use super::*;
mod font;
mod pinout;

const STEP: i32 = 220;
const EDGE: i32 = 960;
const CLEAR: i32 = 200;
const DOT: i32 = 600;

pub(in crate::hdi) fn valid(text: &str) -> bool {
    (1..=12).contains(&text.len())
        && text.trim() == text
        && text.chars().all(|c| font::paths(c).is_some())
}

fn obstacles(b: &Board, runs: &[Run]) -> Vec<Shape> {
    let mut blocked: Vec<_> = b
        .bodies
        .iter()
        .filter(|(_, face)| *face == 1)
        .map(|p| p.0)
        .collect();
    for p in &b.pins {
        if let Some(a) = &p.land
            && (p.l == 1 || a.pth_um.is_some())
        {
            blocked.push(a.shape(p.at, a.mask));
            for &[x, y, w, h] in &a.extra_copper_um {
                blocked.push(Shape::rect(
                    p.at.plus(Pt(x, y)),
                    Pt(w, h).plus(a.mask.minus(a.size)),
                ));
            }
        }
    }
    for &(at, dia) in &b.holes {
        blocked.push(Shape::circle(at, dia));
    }
    for r in runs {
        if let Some((at, 1)) = r.probe {
            blocked.push(Shape::circle(at, b.d.rules.probe_opening()));
        }
        for v in &r.vias {
            if v.first == 1 {
                blocked.push(Shape::circle(
                    v.at,
                    v.tool.max(b.d.rules.through_opening_um.unwrap_or(0)),
                ));
            }
        }
    }
    blocked
}

pub(super) fn film(b: &Board, runs: &[Run]) -> Res<String> {
    let d = &b.d;
    let mut blocked = obstacles(b, runs);
    let mut layer = Film::new();
    for (id, text) in &d.rules.port_labels {
        require(valid(text), "E_SILK invalid port legend")?;
        let p = d
            .parts
            .iter()
            .find(|p| &p.id == id && !p.bottom)
            .ok_or("E_SILK top port required")?;
        let pkg = p.package.as_ref().ok_or("E_SILK package")?;
        let edges = d.rules.edge.get(id).ok_or("E_SILK missing edge")?;
        let [(edge, _, rotation)] = edges.as_slice() else {
            return Err("E_SILK ambiguous edge".into());
        };
        require(*rotation == p.rot, "E_SILK port orientation")?;
        // Top view always reads left to right or bottom to top. The round
        // dot follows the true first post even when the row is reversed.
        let (origin, angle) = match edge.as_str() {
            "top" => (Pt(p.at.0, EDGE), 0),
            "bottom" => (Pt(p.at.0, d.size.1 - EDGE), 0),
            "left" => (Pt(EDGE, p.at.1), 90),
            "right" => (Pt(d.size.0 - EDGE, p.at.1), 90),
            _ => return Err("E_SILK edge".into()),
        };
        let one = pkg
            .sites
            .iter()
            .find(|s| s.0 == "1")
            .ok_or("E_SILK missing pin 1")?;
        let pos = one.3.rotate((p.rot + 360 - angle) % 360).0;
        require(
            pos != 0 && p.rot % 180 == angle,
            "E_SILK expected single-axis pin row",
        )?;
        let width = (4 * text.len() as i32 - 1) * STEP;
        let shift = -pos.signum() * (width / 2 + DOT / 2 + CLEAR - pos.abs()).max(0);
        require(
            width / 2 + shift.abs() <= pkg.body.0 / 2,
            "E_SILK legend exceeds bank member",
        )?;
        let here = |x, y| origin.plus(Pt(x, y).rotate(angle));
        let size = if angle == 0 {
            Pt(width, 5 * STEP)
        } else {
            Pt(5 * STEP, width)
        };
        let dot = here(pos, 0);
        for ink in [Shape::rect(here(shift, 0), size), Shape::circle(dot, DOT)] {
            require(
                ink.inside(d.size, 300)
                    && !blocked.iter().any(|other| ink.too_close(*other, CLEAR)),
                &format!(
                    "E_SILK {id} conflicts with edge, body, drill, mask or legend. Increase bank inset"
                ),
            )?;
            blocked.push(ink);
        }
        layer.disc(dot, DOT);
        for (i, c) in text.chars().enumerate() {
            let start = here(shift - width / 2 + STEP / 2 + i as i32 * 4 * STEP, 2 * STEP);
            font::draw(&mut layer, c, start, angle)?;
        }
    }
    if !d.rules.port_pinout.is_empty() {
        pinout::draw(b, &mut layer, &mut blocked)?;
    }
    Ok(layer.done())
}
