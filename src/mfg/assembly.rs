use super::*;
fn glyph(c: char) -> Option<u16> {
    let i = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ .-+/".find(c)?;
    Some(
        [
            0o75557, 0o26227, 0o71747, 0o71717, 0o55711, 0o74717, 0o74757, 0o71222, 0o75757,
            0o75717, 0o25755, 0o65656, 0o34443, 0o65556, 0o74647, 0o74644, 0o34553, 0o55755,
            0o72227, 0o11152, 0o55655, 0o44447, 0o57755, 0o57775, 0o25552, 0o65644, 0o25573,
            0o65655, 0o34216, 0o72222, 0o55557, 0o55552, 0o55775, 0o55255, 0o55222, 0o71247, 0, 2,
            0o00700, 0o02720, 0o11244,
        ][i],
    )
}
struct Legend<'a> {
    b: &'a Board,
    blocked: Vec<(usize, Shape)>,
    ink: Vec<Mark>,
    width: i32,
    pitch: i32,
    clear: i32,
}
impl Legend<'_> {
    fn put(&mut self, id: &str, text: &str, side: usize, at: Pt) -> bool {
        let n = text.len() as i32;
        let step = self.pitch;
        if n == 0 || n > 40 || text.chars().any(|x| glyph(x).is_none()) {
            return false;
        }
        let bbox = Shape::rect(
            at,
            Pt((4 * n - 2) * step + self.width, 4 * step + self.width),
        );
        if self.b.mech.edge(bbox, self.b.size) < self.clear as f64
            || self
                .blocked
                .iter()
                .any(|&(l, h)| (l == side || l == 0) && h.too_close(bbox, self.clear))
        {
            return false;
        }
        let file = format!("{}_Silk.gbr", face(side));
        for (i, c) in text.chars().enumerate() {
            let bits = glyph(c).unwrap();
            for j in 0..5 {
                let row = (bits >> (3 * j)) & 7;
                let pos = |x: i32| {
                    at.plus(Pt(
                        (i as i32 * 4 + x - 2 * n + 1) * step * if side == 1 { 1 } else { -1 },
                        (j - 2) * step,
                    ))
                };
                let mut k = 0;
                while k < 3 {
                    if row & (4 >> k) == 0 {
                        k += 1;
                        continue;
                    }
                    let start = k;
                    while k < 2 && row & (2 >> k) != 0 {
                        k += 1
                    }
                    self.ink.push(Mark::draw(
                        &file,
                        id,
                        "",
                        "legend",
                        pos(start),
                        pos(k),
                        self.width,
                    ));
                    k += 1
                }
            }
        }
        self.blocked.push((side, bbox));
        true
    }
}
pub fn apply(b: &Board, v: &Value, p: &Value, a: &mut Vec<Mark>) -> Res<Report> {
    let mut r = Report::default();
    let n = b.stack.count();
    let lim = &p["limits"];
    let even = |x: i32| (x + 1) / 2 * 2;
    let option = |k: &str, d: i32| lim[k].as_i64().map_or(d, |v| v as i32);
    let width = even(option("silk_width", 150).max(150));
    let pitch = even(
        ((option("silk_height", 1000) - width + 3) / 4)
            .max(width)
            .max(220),
    );
    let mut legend = Legend {
        b,
        blocked: a
            .iter()
            .filter(|x| x.role == "mask" || x.file.ends_with(".drl"))
            .map(|x| {
                (
                    if x.role != "mask" {
                        0
                    } else if x.file.starts_with('F') {
                        1
                    } else {
                        n
                    },
                    x.geom(),
                )
            })
            .collect(),
        ink: vec![],
        width,
        pitch,
        clear: option("silk_pad", 150).max(1),
    };
    for m in array(v, "no_ink")? {
        legend
            .blocked
            .push((0, Shape::rect(pt(&m["at"])?, pt(&m["size"])?)))
    }
    for m in array(v, "marks")? {
        let s = m["text"].as_str().ok_or("E_MARK")?;
        let loc = pt(&m["at"])?;
        if !legend.put(s, s, if m["side"] == "bottom" { n } else { 1 }, loc) {
            r.issue(
                "legend_missing",
                "error",
                None,
                s,
                json!(xy(loc)),
                Value::Null,
                "move custom mark or change text",
            )
        }
    }
    let mut courts: Vec<(usize, bool, &str, Shape)> = Vec::new();
    let mut missing = vec![];
    let gap = option("assembly_gap", 0);
    let mut mixed = BTreeSet::new();
    for x in &b.parts {
        if dnp(v, &x.id) {
            continue;
        }
        let side = x.face;
        let id = &x.id;
        let (_, court) = crate::footprint::geometry(x);
        let info = &v["assembly"][id];
        let mark = Mark::draw(
            &format!("{}_Assembly", face(side)),
            id,
            "",
            "body",
            x.center,
            x.center,
            0,
        );
        if x.kind != "TP" {
            if !thru(x) {
                mixed.insert(side);
            }
            r.limit(
                "body_edge",
                &mark,
                "court",
                b.mech.edge(court, b.size).floor() as i64,
                i64::from(num(info, "edge", 0)?),
            );
            for (l, t, y, shape) in &courts {
                if *l == side || *t || thru(x) {
                    r.limit(
                        "assembly_gap",
                        &mark,
                        y,
                        court.clearance(*shape).floor() as i64,
                        gap.into(),
                    )
                }
            }
            courts.push((side, thru(x), id.as_str(), court));
            for h in &b.mech.holes {
                r.limit(
                    "washer",
                    &mark,
                    &h.id,
                    court.clearance(h.shape(h.guard)).floor() as i64,
                    0,
                )
            }
            if info["height"].is_null() {
                missing.push(id)
            } else if v["height_max"].is_number() {
                r.limit(
                    "height",
                    &mark,
                    "negative",
                    -i64::from(dim(info, "height")?),
                    -i64::from(dim(v, "height_max")?),
                )
            }
            if let Some(rot) = info.get("rotation")
                && int(rot)? != x.rot
            {
                r.issue(
                    "insertion",
                    "error",
                    Some(&mark),
                    "direction",
                    json!(x.rot),
                    rot.clone(),
                    "restore connector angle",
                )
            }
            if let Some(t) = info.get("access") {
                let zone = Shape::rect(
                    x.center.plus(pt(&t["offset"])?.rotate(x.rot)),
                    pt(&t["size"])?,
                );
                for other in &b.parts {
                    if other.id != *id && (other.face == side || thru(other)) && !dnp(v, &other.id)
                    {
                        r.limit(
                            "tool_access",
                            &mark,
                            &other.id,
                            zone.clearance(crate::footprint::geometry(other).1).floor() as i64,
                            1,
                        )
                    }
                }
            }
            if thru(x) && info["direction"].is_null() {
                r.note(
                    "insertion",
                    "unknown",
                    id,
                    "supply mating direction and tool envelope",
                )
            }
        }
        let text = id.to_ascii_uppercase();
        let mut done = false;
        for step in 0..4 {
            let offset = 4 * pitch + step * 6 * pitch;
            let dx = offset + (text.len() as i32 * 2 - 2) * pitch;
            for at in [
                Pt(x.center.0, court.hi.1 + offset),
                Pt(x.center.0, court.lo.1 - offset),
                Pt(court.lo.0 - dx, x.center.1),
                Pt(court.hi.0 + dx, x.center.1),
            ] {
                if legend.put(id, &text, side, at) {
                    done = true;
                    break;
                }
            }
            if done {
                break;
            }
        }
        r.tests += 1;
        if !done {
            r.note(
                "legend_missing",
                "warning",
                id,
                "use assembly drawing or move label",
            )
        }
        if id.starts_with(['D', 'U', 'J', 'Q', 'V']) || info["polar"] == true {
            let pin = b.pads.iter().find(|p| p.id == format!("{id}.1"));
            let placed = pin.is_some_and(|p| {
                let rad = p.size.0.max(p.size.1) / 2 + width + legend.clear;
                let k = format!("{id}/pin1");
                for delta in [
                    Pt(rad, 0),
                    Pt(-rad, 0),
                    Pt(0, rad),
                    Pt(0, -rad),
                    Pt(rad, rad),
                    Pt(-rad, -rad),
                    Pt(-rad, rad),
                    Pt(rad, -rad),
                ] {
                    let pos = p.at.plus(delta);
                    let dot = Shape::circle(pos, width * 2);
                    if b.mech.edge(dot, b.size) >= legend.clear as f64
                        && legend
                            .blocked
                            .iter()
                            .all(|&(l, h)| (l != 0 && l != side) || !h.too_close(dot, legend.clear))
                    {
                        legend.blocked.push((side, dot));
                        legend.ink.push(Mark::draw(
                            &format!("{}_Silk.gbr", face(side)),
                            &k,
                            "",
                            "pin1",
                            pos,
                            pos,
                            width * 2,
                        ));
                        return true;
                    }
                }
                false
            });
            if !placed {
                r.note("pin1", "warning", id, "review polarity on assembly drawing")
            }
        }
    }
    if b.mech.fid.len() < 3 {
        r.note(
            "fiducial",
            "warning",
            "board",
            "confirm local alignment strategy",
        )
    }
    if mixed.len() > 1 {
        r.note(
            "reflow",
            "unknown",
            "bottom",
            "check retention and second pass",
        );
        if p["id"] == "jlc" {
            r.note(
                "economic_smt",
                "unsupported",
                "bottom",
                "select double-sided assembly",
            )
        }
    }
    if !missing.is_empty() {
        r.note(
            "height",
            "unknown",
            &missing.into_iter().cloned().collect::<Vec<_>>().join(","),
            "provide maximum heights",
        )
    }
    r.note(
        "machine",
        "unknown",
        "all",
        "confirm 3D mating, pick origins, nozzle and rework envelopes",
    );
    a.extend(legend.ink);
    Ok(r)
}
