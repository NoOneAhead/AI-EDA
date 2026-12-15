//! Parametric land patterns. Geometry is independent of routing pitch.
use crate::model::*;

#[derive(Clone, Debug, PartialEq, Eq)]
enum Family {
    Lands(Vec<(Pt, Pt)>),
    Dual,
    Quad,
    Sot,
    Chip,
    Header,
    Array,
    Tab,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Pattern {
    family: Family,
    count: i32,
    pitch: i32,
    span: i32,
    size: Pt,
    exposed: i32,
    pub(crate) body: Pt,
    drill: i32,
    reverse: bool,
    split: bool,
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
        body: Pt(0, 0),
        drill: 0,
        reverse: false,
        split: false,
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
        let err = "E_PATTERN expected dual|soic|tssop|quad|lqfp|qfn|sot|chip|header(...)";
        let reverse = s.ends_with(" reverse");
        let s = s.strip_suffix(" reverse").unwrap_or(s);
        let (family, args) = s
            .strip_suffix(')')
            .and_then(|s| s.split_once('('))
            .ok_or(err)?;
        let v: Vec<_> = args.split(',').map(str::trim).collect();
        let dim = |v: &str| -> Res<i32> {
            let a = dimension(v)?;
            if !(100..=50000).contains(&a) || a % 2 != 0 {
                return Err("E_PATTERN expected even micrometres 100..50000".into());
            }
            Ok(a)
        };
        if family == "lands" && !reverse {
            let list = v
                .iter()
                .map(|row| {
                    let data = row
                        .split_whitespace()
                        .map(|x| x.parse::<i32>().map_err(|_| err))
                        .collect::<Result<Vec<_>, _>>()?;
                    let [x, y, w, h]: [i32; 4] = data.try_into().map_err(|_| err)?;
                    if x.unsigned_abs() > 50000
                        || y.unsigned_abs() > 50000
                        || !(100..=50000).contains(&w)
                        || !(100..=50000).contains(&h)
                        || w % 2 != 0
                        || h % 2 != 0
                    {
                        return Err(err);
                    }
                    Ok((Pt(x, y), Pt(w, h)))
                })
                .collect::<Result<Vec<_>, _>>()?;
            if !(2..=512).contains(&list.len()) {
                return Err(err.into());
            }
            let mut p = builtin("SOIC8").unwrap();
            p.count = list.len() as i32;
            p.family = Family::Lands(list);
            return Ok(p);
        }
        if family == "bga" && v.len() == 4 {
            let rows = v[0].parse::<i32>().map_err(|_| err)?;
            let cols = v[1].parse::<i32>().map_err(|_| err)?;
            let pitch = dim(v[2])?;
            let a = dim(v[3])?;
            if !(2..=32).contains(&rows) || !(2..=32).contains(&cols) || pitch < a + 150 {
                return Err("E_PATTERN bga square lands".into());
            }
            return Ok(Self {
                family: Family::Array,
                count: rows * cols,
                pitch,
                span: rows,
                size: Pt(a, a),
                exposed: 0,
                body: Pt(cols * pitch, rows * pitch),
                drill: 0,
                reverse,
                split: false,
            });
        }
        if matches!(family, "dpak" | "d2pak" | "tab") && v.len() == 6 {
            let pitch = dim(v[0])?;
            let span = dim(v[1])?;
            let size = Pt(dim(v[2])?, dim(v[3])?);
            let body = Pt(dim(v[4])?, dim(v[5])?);
            if 2 * pitch <= size.1 || span * 2 <= size.0 + body.0 {
                return Err("E_PATTERN tab separation".into());
            }
            return Ok(Self {
                family: Family::Tab,
                count: 3,
                pitch,
                span,
                size,
                exposed: 0,
                body,
                drill: 0,
                reverse,
                split: false,
            });
        }
        if matches!(family, "chip" | "sod" | "power_l" | "polar") && matches!(v.len(), 3 | 5) {
            let span = dim(v[0])?;
            let size = Pt(dim(v[1])?, dim(v[2])?);
            if span <= size.0 {
                return Err("E_PATTERN overlapping chip pads".into());
            }
            let body = if v.len() == 5 {
                Pt(dim(v[3])?, dim(v[4])?)
            } else {
                Pt(0, 0)
            };
            return Ok(Self {
                family: Family::Chip,
                count: 2,
                pitch: 0,
                span,
                size,
                exposed: 0,
                body,
                drill: 0,
                reverse,
                split: false,
            });
        }
        if matches!(family, "header" | "to") && matches!(v.len(), 5 | 7) {
            let rows = v[0].parse::<i32>().map_err(|_| err)?;
            let cols = v[1].parse::<i32>().map_err(|_| err)?;
            let pitch = dim(v[2])?;
            let diameter = dim(v[3])?;
            let drill = dim(v[4])?;
            if !(1..=4).contains(&rows)
                || !(1..=40).contains(&cols)
                || diameter < drill + 200
                || pitch <= diameter
            {
                return Err("E_PATTERN header(rows,cols,pitch,diameter,drill)".into());
            }
            let body = if v.len() == 7 {
                Pt(dim(v[5])?, dim(v[6])?)
            } else {
                Pt(cols * pitch, rows * pitch)
            };
            return Ok(Self {
                family: Family::Header,
                count: rows * cols,
                pitch,
                span: rows,
                size: Pt(diameter, diameter),
                exposed: 0,
                body,
                drill,
                reverse,
                split: false,
            });
        }
        let split = matches!(family, "qfn" | "dfn") && v.len() == 6;
        if v.len() != 5 && !(matches!(family, "quad" | "qfn" | "dfn") && v.len() == 6) {
            return Err(err.into());
        }
        let count = v[0].parse::<i32>().map_err(|_| err)?;
        let family = match family {
            "dual" | "soic" | "tssop" | "ssop" | "sop" | "dfn"
                if (4..=64).contains(&count) && count % 2 == 0 =>
            {
                Family::Dual
            }
            "quad" | "lqfp" | "qfn" | "qfp" if (8..=128).contains(&count) && count % 4 == 0 => {
                Family::Quad
            }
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
            || split && (exposed < 800 || exposed % 8 != 0)
            || family == Family::Quad && span - size.0 <= (count / 4 - 1) * pitch + size.1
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
            body: Pt(0, 0),
            drill: 0,
            reverse,
            split,
        })
    }
    pub(crate) fn body_area(&self) -> i64 {
        i64::from(self.body.0) * i64::from(self.body.1)
    }
    pub fn count(&self) -> usize {
        self.count as usize + usize::from(self.exposed > 0)
    }
    pub fn explicit_lands(&self) -> bool {
        matches!(self.family, Family::Lands(_))
    }
    pub fn drilled(&self) -> bool {
        self.drill != 0
    }
    pub fn discrete(&self) -> bool {
        matches!(self.family, Family::Chip | Family::Header)
    }
    fn pins(&self) -> Vec<(Pt, Pt)> {
        let mut out = Vec::new();
        let n = match self.family {
            Family::Lands(ref sites) => return sites.clone(),
            Family::Array => {
                let rows = self.span;
                let cols = self.count / rows;
                return (0..self.count)
                    .map(|i| {
                        (
                            Pt(
                                (2 * (i % cols) + 1 - cols) * self.pitch / 2,
                                (rows - 1 - 2 * (i / cols)) * self.pitch / 2,
                            ),
                            self.size,
                        )
                    })
                    .collect();
            }
            Family::Tab => {
                return vec![
                    (Pt(-self.span / 2, self.pitch), self.size),
                    (Pt(self.span / 2, 0), self.body),
                    (Pt(-self.span / 2, -self.pitch), self.size),
                ];
            }
            Family::Header => {
                let rows = self.span;
                let cols = self.count / rows;
                return (0..self.count)
                    .map(|i| {
                        (
                            Pt(
                                (2 * (i / rows) + 1 - cols) * self.pitch / 2,
                                (rows - 1 - 2 * (i % rows)) * self.pitch / 2,
                            ),
                            self.size,
                        )
                    })
                    .collect();
            }
            Family::Chip => {
                return vec![
                    (Pt(-self.span / 2, 0), self.size),
                    (Pt(self.span / 2, 0), self.size),
                ];
            }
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
        let offset = if p.face > 1 {
            Pt(-offset.0, offset.1)
        } else {
            offset
        };
        pads.push(Pad {
            face: p.face,
            id: format!("{}.{}", p.id, pads.len() + 1),
            at: p.center.plus(offset.rotate(p.rot)),
            size: Pt(wh.0.abs(), wh.1.abs()),
            round,
            drill,
            net: String::new(),
            window: false,
        })
    };
    if let Some(pattern) = &p.pattern {
        let mut half = Pt(pattern.body.0 / 2, pattern.body.1 / 2);
        let mut pins = pattern.pins();
        if pattern.reverse {
            pins[..pattern.count as usize].reverse()
        }
        for (at, wh) in pins {
            half.0 = half.0.max(at.0.abs() + wh.0 / 2);
            half.1 = half.1.max(at.1.abs() + wh.1 / 2);
            add(at, wh, pattern.drilled(), pattern.drill);
        }
        if pattern.split {
            pads.last_mut().unwrap().window = true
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

pub fn preview(spec: &str, angle: &str) -> Res<serde_json::Value> {
    use serde_json::json;
    let rot = angle
        .parse::<i32>()
        .ok()
        .filter(|r| matches!(r, 0 | 90 | 180 | 270))
        .ok_or("E_ROTATION expected quarter turn")?;
    let p = Part {
        face: 1,
        id: "P".into(),
        value: String::new(),
        kind: "custom".into(),
        rot,
        center: Pt(0, 0),
        pattern: Some(Pattern::parse(spec)?),
    };
    let (pads, body) = geometry(&p);
    for (i, pad) in pads.iter().enumerate() {
        if pads[..i].iter().any(|p| p.shape().touches(pad.shape())) {
            return Err("E_PATTERN overlapping lands".into());
        }
    }
    let film = |p: &Pad, k| {
        p.openings(k)
            .iter()
            .map(|(a, w)| [a.0, a.1, w.0, w.1])
            .collect::<Vec<_>>()
    };
    Ok(
        json!({"status":"ok","unit":"um","angle":rot,"courtyard":[body.lo.0,body.lo.1,body.hi.0,body.hi.1],
        "pads":pads.iter().enumerate().map(|(i,p)|json!({"number":i+1,"shape":if p.round{"circle"}else{"rect"},"drill":p.drill,"copper":film(p,0),"mask":film(p,2),"paste":film(p,4)})).collect::<Vec<_>>()}),
    )
}
