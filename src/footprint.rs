//! Parametric demonstration land patterns. Geometry is independent of routing pitch.
use crate::model::*;

#[derive(Clone, Debug, PartialEq, Eq)]
enum Family {
    Dual,
    Quad,
    Sot,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Pattern {
    family: Family,
    count: i32,
    pitch: i32,
    span: i32,
    size: Pt,
    exposed: i32,
}

pub fn builtin(name: &str) -> Option<Pattern> {
    use Family::*;
    let (family, count, pitch, span, size, exposed) = match name {
        "SOIC8" | "SOIC14" | "SOIC16" => {
            (Dual, name[4..].parse().ok()?, 1270, 5400, Pt(1600, 600), 0)
        }
        "QFP32" => (Quad, 32, 800, 8600, Pt(1500, 400), 0),
        "QFN16" => (Quad, 16, 500, 3000, Pt(800, 250), 1600),
        "SOT23" => (Sot, 3, 1900, 2000, Pt(1100, 700), 0),
        "SOT23_5" => (Sot, 5, 950, 2200, Pt(1100, 550), 0),
        "SOT23_6" => (Sot, 6, 950, 2200, Pt(1100, 550), 0),
        _ => return None,
    };
    Some(Pattern {
        family,
        count,
        pitch,
        span,
        size,
        exposed,
    })
}
pub fn legacy(name: &str) -> bool {
    matches!(
        name,
        "R0805" | "C0805" | "TP" | "HDR2" | "HDR3" | "HDR4" | "HDR5" | "HDR6" | "HDR8"
    )
}
impl Pattern {
    pub fn parse(s: &str) -> Res<Self> {
        use crate::lang::dimension;
        let err = "E_PATTERN expected dual|quad|sot(pins,pitch,span,length,width[,exposed])";
        let (family, args) = s
            .strip_suffix(')')
            .and_then(|s| s.split_once('('))
            .ok_or(err)?;
        let v: Vec<_> = args.split(',').map(str::trim).collect();
        if v.len() != 5 && !(family == "quad" && v.len() == 6) {
            return Err(err.into());
        }
        let count = v[0].parse::<i32>().map_err(|_| err)?;
        let family = match family {
            "dual" if (4..=64).contains(&count) && count % 2 == 0 => Family::Dual,
            "quad" if (8..=128).contains(&count) && count % 4 == 0 => Family::Quad,
            "sot" if matches!(count, 3 | 5 | 6) => Family::Sot,
            _ => return Err("E_PATTERN unsupported family or pin count".into()),
        };
        let pitch = dimension(v[1])?;
        let span = dimension(v[2])?;
        let size = Pt(dimension(v[3])?, dimension(v[4])?);
        let exposed = if v.len() == 6 { dimension(v[5])? } else { 0 };
        if [pitch, span, size.0, size.1]
            .iter()
            .any(|&d| d < 100 || d % 2 != 0 || d > 50000)
            || (v.len() == 6 && (exposed < 100 || exposed % 2 != 0))
            || pitch <= size.1
            || span <= size.0 + exposed
        {
            return Err(
                "E_PATTERN invalid dimensions, use even micrometres and separated pads".into(),
            );
        }
        Ok(Self {
            family,
            count,
            pitch,
            span,
            size,
            exposed,
        })
    }
    fn pins(&self) -> Vec<(Pt, Pt)> {
        let mut out = Vec::new();
        let n = match self.family {
            Family::Dual => self.count / 2,
            Family::Quad => self.count / 4,
            Family::Sot => (self.count + 1) / 2,
        };
        // Pin one is upper left. Traverse the left edge downwards, then CCW.
        for side in 0..4 {
            if side % 2 != 0 && self.family != Family::Quad {
                continue;
            }
            let m = if self.family == Family::Sot && side == 2 {
                self.count - n
            } else {
                n
            };
            let pitch = if m == 2 && n == 3 {
                2 * self.pitch
            } else {
                self.pitch
            };
            for j in 0..m {
                let pt = Pt(-self.span / 2, (m - 1 - 2 * j) * pitch / 2).rotate(90 * side);
                let wh = self.size.rotate(90 * side);
                out.push((pt, Pt(wh.0.abs(), wh.1.abs())));
            }
        }
        if self.exposed > 0 {
            out.push((Pt(0, 0), Pt(self.exposed, self.exposed)))
        }
        out
    }
}
pub fn geometry(p: &Part) -> (Vec<Pad>, Shape) {
    let mut pads = vec![];
    let mut add = |offset: Pt, size: Pt, round: bool, drill: i32| {
        let wh = size.rotate(p.rot);
        pads.push(Pad {
            id: format!("{}.{}", p.id, pads.len() + 1),
            at: p.center.plus(offset.rotate(p.rot)),
            size: Pt(wh.0.abs(), wh.1.abs()),
            round,
            drill,
            net: String::new(),
        })
    };
    if let Some(pattern) = &p.pattern {
        let mut half = Pt(0, 0);
        for (at, wh) in pattern.pins() {
            half.0 = half.0.max(at.0.abs() + wh.0 / 2);
            half.1 = half.1.max(at.1.abs() + wh.1 / 2);
            add(at, wh, false, 0);
        }
        let wh = half.plus(Pt(200, 200)).rotate(p.rot);
        return (
            pads,
            Shape::rect(p.center, Pt(wh.0.abs() * 2, wh.1.abs() * 2)),
        );
    }
    let (offset, size) = match p.kind.as_str() {
        "R0805" | "C0805" => {
            for x in [-1000, 1000] {
                add(Pt(x, 0), Pt(1200, 1400), false, 0)
            }
            (Pt(0, 0), Pt(3600, 1800))
        }
        "TP" => {
            add(Pt(0, 0), Pt(1200, 1200), true, 0);
            (Pt(0, 0), Pt(1600, 1600))
        }
        _ => {
            let count = i32::from(p.kind.as_bytes()[3] - b'0');
            for j in 0..count {
                add(Pt(0, -2000 * j), Pt(1400, 1400), true, 800)
            }
            (Pt(0, 1000 * (1 - count)), Pt(2200, 2000 * count + 200))
        }
    };
    let size = size.rotate(p.rot);
    (
        pads,
        Shape::rect(
            p.center.plus(offset.rotate(p.rot)),
            Pt(size.0.abs(), size.1.abs()),
        ),
    )
}
