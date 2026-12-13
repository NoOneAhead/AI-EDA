use super::*;

#[derive(Clone)]
pub struct Mark {
    pub file: String,
    pub id: String,
    pub net: String,
    pub role: &'static str,
    pub at: Pt,
    pub end: Pt,
    pub size: Pt,
    pub kind: char,
}
impl Mark {
    pub fn draw(
        file: &str,
        id: &str,
        net: &str,
        role: &'static str,
        at: Pt,
        end: Pt,
        w: i32,
    ) -> Self {
        Self {
            file: file.into(),
            id: id.into(),
            net: net.into(),
            role,
            at,
            end,
            size: Pt(w, w),
            kind: if at == end { 'C' } else { 'L' },
        }
    }
    pub fn flash(
        file: &str,
        id: &str,
        net: &str,
        role: &'static str,
        at: Pt,
        size: Pt,
        round: bool,
    ) -> Self {
        let mut x = Self::draw(file, id, net, role, at, at, size.0);
        x.size = size;
        if !round {
            x.kind = 'R'
        }
        x
    }
    pub fn geom(&self) -> Shape {
        if self.kind == 'R' {
            Shape::rect(self.at, self.size)
        } else {
            Shape::stroke(self.at, self.end, self.size.0)
        }
    }
    pub fn row(&self) -> Value {
        json!([
            self.id,
            self.net,
            self.role,
            self.kind,
            self.at.0,
            self.at.1,
            self.end.0,
            self.end.1,
            self.size.0,
            self.size.1
        ])
    }
}
pub fn face(l: usize) -> &'static str {
    if l == 1 { "F" } else { "B" }
}
pub fn thru(p: &Part) -> bool {
    p.kind.starts_with("HDR") || p.pattern.as_ref().is_some_and(|v| v.drilled())
}
pub fn box_of(s: Shape) -> Value {
    json!([s.lo.0, s.lo.1, s.hi.0, s.hi.1])
}
pub fn dnp(v: &Value, id: &str) -> bool {
    v["dnp"]
        .as_array()
        .is_some_and(|a| a.iter().any(|x| x == id))
}
pub fn parts(b: &Board, v: &Value) -> Vec<Value> {
    b.parts.iter().map(|p|{
 let (_,court)=crate::footprint::geometry(p);
 let body=p.pattern.as_ref().map_or(court,|t|{
 let wh=t.body.rotate(p.rot);
 Shape::rect(p.center,Pt(wh.0.abs(),wh.1.abs()))});
 let info=&v["assembly"][&p.id];
 json!({"id":p.id,"part":b.electrical.devices.get(&p.id),"package":p.kind,"value":p.value,"at":xy(p.center),"rotation":p.rot,"face":p.face,"mount":if p.kind=="TP"{"probe"}else if thru(p){"THT"}else{"SMT"},"dnp":dnp(v,&p.id),"body":box_of(body),"court":box_of(court),"attributes":info})
 }).collect()
}
pub fn mask_layer(l: usize) -> String {
    format!("{}_Mask.gbr", face(l))
}
pub fn create(d: &Design, v: &Value, profile: &Value) -> Res<Vec<Mark>> {
    let mut a = Vec::new();
    let b = &d.board;
    let n = b.stack.count();
    let mut paths = b.mech.rings.clone();
    if !b.mech.shape {
        let Pt(w, h) = b.size;
        paths.insert(0, vec![Pt(0, 0), Pt(w, 0), Pt(w, h), Pt(0, h), Pt(0, 0)])
    }
    for (i, path) in paths.iter().enumerate() {
        for e in path.windows(2) {
            a.push(Mark::draw(
                "Edge_Cuts.gbr",
                &format!("outline/{i}"),
                "",
                "edge",
                e[0],
                e[1],
                100,
            ))
        }
    }
    for p in &b.pads {
        let id = p.id.split('.').next().unwrap();
        if p.drill > 0 {
            a.push(Mark::draw(
                "PTH.drl", &p.id, &p.net, "pin_hole", p.at, p.at, p.drill,
            ))
        }
        for l in [1, n] {
            if !overlaps(p.layers(), l) {
                continue;
            }
            let rule = &v["mask"][&p.id];
            let ex = num(rule, "expand", num(v, "mask_um", 50)?)?;
            let mut size = p.size.plus(Pt(2 * ex, 2 * ex));
            let mut at = p.at;
            if let Some(s) = rule.get("size") {
                size = pt(s)?
            }
            if let Some(s) = rule.get("offset") {
                at = at.plus(pt(s)?)
            }
            ensure(
                valid(size) && (!p.round || size.0 == size.1),
                "mask size must be even um",
            )?;
            a.push(Mark::flash(
                &mask_layer(l),
                &p.id,
                &p.net,
                "mask",
                at,
                size,
                p.round,
            ));
            if p.round || p.drill > 0 || dnp(v, id) {
                continue;
            }
            let rule = &v["paste"][&p.id];
            if flag(rule, "exclude", false)? {
                continue;
            }
            let scale =
                (num(rule, "area_ppm", num(v, "paste_ppm", 1_000_000)?)? as f64 / 1e6).sqrt();
            let offset = rule.get("offset").map(pt).transpose()?.unwrap_or_default();
            let cells = num(rule, "windows", if p.window { 2 } else { 1 })?;
            ensure((1..=8).contains(&cells), "paste grid")?;
            let web = num(rule, "web", 200)?;
            let one = |x: i32| {
                ((((x - (cells - 1) * web) as f64 / cells as f64) * scale * 0.5).floor() as i32) * 2
            };
            let size = Pt(one(p.size.0), one(p.size.1));
            ensure(valid(size), "invalid paste geometry")?;
            for i in 0..cells {
                for j in 0..cells {
                    let pos = p.at.plus(offset).plus(Pt(
                        (2 * i + 1 - cells) * (size.0 + web) / 2,
                        (2 * j + 1 - cells) * (size.1 + web) / 2,
                    ));
                    a.push(Mark::flash(
                        &format!("{}_Paste.gbr", face(l)),
                        &p.id,
                        &p.net,
                        "paste",
                        pos,
                        size,
                        false,
                    ))
                }
            }
        }
    }
    for (net, r) in &d.routes {
        for (i, &p) in r.vias.iter().enumerate() {
            let id = format!("via/{net}/{i}");
            a.push(Mark::draw(
                "PTH.drl",
                &id,
                net,
                "via_hole",
                p,
                p,
                b.rules.drill,
            ));
            if flag(v, "via_open", false)? {
                for l in [1, n] {
                    a.push(Mark::draw(
                        &mask_layer(l),
                        &id,
                        net,
                        "mask",
                        p,
                        p,
                        b.rules.via,
                    ))
                }
            }
        }
    }
    for h in &b.mech.holes {
        let file = match (h.plated, h.a == h.z) {
            (true, true) => "PTH.drl",
            (false, true) => "NPTH.drl",
            (true, false) => "PTH_Slots.drl",
            (false, false) => "NPTH_Slots.drl",
        };
        a.push(Mark::draw(file, &h.id, "", "mechanical", h.a, h.z, h.dia));
        if h.plated {
            for l in [1, n] {
                a.push(Mark::draw(
                    &mask_layer(l),
                    &h.id,
                    "",
                    "mask",
                    h.a,
                    h.z,
                    h.land,
                ))
            }
        }
    }
    for l in 1..=n {
        let f = fab::copper_name(l, n);
        for p in &b.pads {
            if overlaps(p.layers(), l) {
                a.push(Mark::flash(&f, &p.id, &p.net, "pad", p.at, p.size, p.round))
            }
        }
        for (net, r) in &d.routes {
            for (i, &(x, y, k)) in r.lines.iter().enumerate() {
                if k == l {
                    a.push(Mark::draw(
                        &f,
                        &format!("trace/{net}/{i}"),
                        net,
                        "trace",
                        x,
                        y,
                        b.width_on(net, l),
                    ))
                }
            }
            for (i, &p) in r.vias.iter().enumerate() {
                a.push(Mark::draw(
                    &f,
                    &format!("via/{net}/{i}"),
                    net,
                    "via",
                    p,
                    p,
                    b.rules.via,
                ))
            }
        }
        for (i, z) in d
            .regions
            .iter()
            .enumerate()
            .filter(|(_, z)| z.spec.layer == l)
        {
            for (j, s) in z.rects.iter().enumerate() {
                let Pt(x, y) = s.lo.plus(s.hi);
                a.push(Mark::flash(
                    &f,
                    &format!("zone/{i}/{j}"),
                    &z.spec.net,
                    "zone",
                    Pt(x / 2, y / 2),
                    s.hi.minus(s.lo),
                    false,
                ))
            }
        }
        if let Some((net, k)) = &b.pour
            && *k == l
        {
            for (i, &(x, y)) in d.fill.iter().enumerate() {
                a.push(Mark::draw(
                    &f,
                    &format!("fill/{i}"),
                    net,
                    "fill",
                    x,
                    y,
                    b.rules.width,
                ))
            }
        }
        for h in &b.mech.holes {
            if h.plated {
                a.push(Mark::draw(
                    &f,
                    &h.id,
                    "",
                    "mechanical_land",
                    h.a,
                    h.z,
                    h.land,
                ))
            }
        }
        if l == 1 || l == n {
            for (i, &p) in b.mech.fid.iter().enumerate() {
                let id = format!("fid/{i}");
                a.push(Mark::draw(&f, &id, "", "fiducial", p, p, 1000));
                a.push(Mark::draw(&mask_layer(l), &id, "", "mask", p, p, 2000))
            }
        }
    }
    ensure(!profile.is_null() && a.len() <= 250000, "primitive limit")?;
    Ok(a)
}
fn valid(p: Pt) -> bool {
    p.0 > 0 && p.1 > 0 && p.0 % 2 == 0 && p.1 % 2 == 0
}
