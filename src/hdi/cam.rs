//! Deterministic, auditable Gerber subset: circular draws, pad flashes and clear antipads.
use super::*;
mod finish;
use std::fmt::Write;
struct Film {
    apertures: Map<(bool, Pt), usize>,
    commands: String,
}
fn xy(p: Pt) -> String {
    format!("X{}Y{}", p.0 * 1000, p.1 * 1000)
}
impl Film {
    fn new() -> Self {
        Self {
            apertures: Map::new(),
            commands: String::new(),
        }
    }
    fn plot(&mut self, rect: bool, size: Pt, at: Pt, end: Option<Pt>) {
        let next = self.apertures.len() + 10;
        let d = self.apertures.entry((rect, size)).or_insert(next);
        writeln!(self.commands, "D{d}*").unwrap();
        if let Some(z) = end {
            writeln!(self.commands, "{}D02*\n{}D01*", xy(at), xy(z)).unwrap()
        } else {
            writeln!(self.commands, "{}D03*", xy(at)).unwrap()
        }
    }
    fn pad(&mut self, a: &Land, size: Pt, at: Pt) {
        let Some(Pt(x, y)) = a.chamfer_um else {
            self.plot(a.rect, size, at, None);
            return;
        };
        let (u, v) = (x.signum() * size.0 / 2, y.signum() * size.1 / 2);
        let first = Pt(u - x, v);
        self.commands.push_str("G36*\n");
        writeln!(self.commands, "{}D02*", xy(at.plus(first))).unwrap();
        for p in [Pt(-u, v), Pt(-u, -v), Pt(u, -v), Pt(u, v - y), first] {
            writeln!(self.commands, "{}D01*", xy(at.plus(p))).unwrap();
        }
        self.commands.push_str("G37*\n");
    }
    fn disc(&mut self, p: Pt, d: i32) {
        self.plot(false, Pt(d, d), p, None)
    }
    fn done(self) -> String {
        let mut s = "%FSLAX46Y46*%\n%MOMM*%\n%LPD*%\n".to_string();
        for ((rect, Pt(x, y)), n) in self.apertures {
            let d = if rect {
                format!("R,{:.3}X{:.3}", x as f64 / 1000., y as f64 / 1000.)
            } else {
                format!("C,{:.3}", x as f64 / 1000.)
            };
            writeln!(s, "%ADD{n}{d}*%").unwrap()
        }
        s + "G01*\n" + &self.commands + "M02*\n"
    }
}
pub(crate) fn drill(mut holes: Vec<(Pt, i32)>) -> String {
    let mut s = "M48\nMETRIC\n".to_string();
    holes.sort_by_key(|&(at, d)| (d, at));
    let tools = holes.iter().map(|x| x.1).collect::<Set<_>>();
    for (i, &d) in tools.iter().enumerate() {
        writeln!(s, "T{:02}C{:.3}", i + 1, d as f64 / 1000.).unwrap()
    }
    s.push_str("G90\n%\nM71\n");
    for (i, &d) in tools.iter().enumerate() {
        writeln!(s, "T{:02}", i + 1).unwrap();
        for &(p, x) in &holes {
            if x == d {
                writeln!(s, "X{:.3}Y{:.3}", p.0 as f64 / 1000., p.1 as f64 / 1000.).unwrap()
            }
        }
    }
    s + "M30\n"
}
pub fn emit(path: &Path, b: &Board, runs: &[Run]) -> Res<()> {
    write(path, render(b, runs)?)
}
pub(super) fn render(b: &Board, runs: &[Run]) -> Res<Map<String, String>> {
    require(b.proc.buildup <= 1, "2+N+2 CAM unqualified")?;
    require(b.verify(runs)?.is_empty(), "open")?;
    let mut files = Map::new();
    let d = &b.d;
    let mut groups: Map<String, Vec<(Pt, i32)>> = Map::new();
    let mut table = vec![];
    for r in runs {
        for v in &r.vias {
            let kind = match v.drill {
                Drill::Laser => "LASER",
                Drill::Through => "PTH",
                Drill::Buried => "CORE",
                Drill::Blind => return Err("E_CAM blind depth".into()),
            };
            require(
                v.backdrill.is_none() && v.nfp.is_empty(),
                "CAM unsupported barrel trim",
            )?;
            let file = format!("{kind}_L{}-L{}.drl", v.first, v.last);
            groups.entry(file.clone()).or_default().push((v.at, v.tool));
            table.push(json!({"file":file,"hole":v,"operation":v.step(),"depth_um":b.depth(v),"annulus_um":(v.land-v.tool)/2}));
        }
    }
    for (pin, v) in b.fixed_barrels() {
        let file = format!("PTH_L1-L{}.drl", b.n());
        groups.entry(file.clone()).or_default().push((v.at, v.tool));
        table.push(json!({"file":file,"hole":v,"operation":v.step(),"depth_um":b.depth(v),"annulus_um":(v.land-v.tool)/2,
            "component_terminal":b.pins[*pin].id,"assembly":if v.vip{"filled_capped"}else{"lead"}}));
    }
    if !b.holes.is_empty() {
        groups.insert(format!("NPTH_L1-L{}.drl", b.n()), b.holes.clone());
    }
    for (f, h) in groups {
        files.insert(f, drill(h));
    }
    let mut edge = Film::new();
    let Pt(x, y) = d.size;
    for v in [Pt(0, 0), Pt(x, 0), d.size, Pt(0, y), Pt(0, 0)].windows(2) {
        edge.plot(false, Pt(100, 100), v[0], Some(v[1]))
    }
    files.insert("Outline.gbr".into(), edge.done());
    for l in 1..=b.n() {
        let mut copper = Film::new();
        let mut mask = Film::new();
        let mut paste = Film::new();
        let plane = d.planes.get(&l);
        if plane.is_some() {
            require(x % 2 == 0 && y % 2 == 0, "odd plane")?;
            let twice = 2 * d.rules.copper_edge();
            copper.plot(true, Pt(x - twice, y - twice), Pt(x / 2, y / 2), None)
        }
        for p in b.pins.iter().filter(|p| p.l == l) {
            let a = p.land.as_ref().unwrap();
            copper.pad(a, a.size, p.at);
            mask.pad(a, a.mask, p.at);
            for &[dx, dy, w, h] in &a.extra_copper_um {
                let center = p.at.plus(Pt(dx, dy));
                copper.plot(true, Pt(w, h), center, None);
                mask.plot(true, Pt(w, h).plus(a.mask.minus(a.size)), center, None);
            }
            for &[dx, dy, w, h] in &a.paste_windows_um {
                paste.plot(true, Pt(w, h), p.at.plus(Pt(dx, dy)), None);
            }
            for &p0 in a.paste_offsets.as_deref().unwrap_or(&[Pt(0, 0)]) {
                paste.plot(a.rect, a.paste, p.at.plus(p0), None)
            }
        }
        for r in runs {
            for (i, &(a, z, l0)) in r.lines.iter().enumerate() {
                if l0 == l {
                    let width = b.trace_width(r, i);
                    copper.plot(false, Pt(width, width), a, Some(z))
                }
            }
            if let Some((p, face)) = r.probe
                && face == l
            {
                copper.disc(p, 500);
                mask.disc(p, b.d.rules.probe_opening())
            }
        }
        if let Some(net) = plane {
            copper.commands.push_str("%LPC*%\n");
            for r in runs.iter().filter(|r| r.net != *net) {
                for v in &r.vias {
                    if v.layers().contains(&l) {
                        copper.disc(v.at, v.anti)
                    }
                }
            }
            for (i, v) in b.fixed_barrels() {
                if &b.pins[*i].net != net {
                    copper.disc(v.at, v.anti)
                }
            }
            for &(at, dia) in &b.holes {
                copper.disc(at, dia + 500)
            }
            copper.commands.push_str("%LPD*%\n");
        }
        for r in runs {
            for v in &r.vias {
                if v.layers().contains(&l) {
                    copper.disc(v.at, v.pad(l))
                }
            }
        }
        for (i, v) in b.fixed_barrels() {
            let p = &b.pins[*i];
            if l != p.l {
                copper.disc(v.at, v.land);
                if !v.vip && (l == 1 || l == b.n()) {
                    let a = p.land.as_ref().ok_or("E_PTH missing land")?;
                    mask.disc(p.at, a.mask.0)
                }
            }
        }
        files.insert(format!("L{l}.gbr"), copper.done());
        if l == 1 || l == b.n() {
            files.insert(format!("Mask{l}.gbr"), mask.done());
            files.insert(format!("Paste{l}.gbr"), paste.done());
        }
    }
    let mut bom = "ref,part\n".to_string();
    let mut pos = "ref,x_um,y_um,face,ccw_after_mirror\n".to_string();
    for a in &d.parts {
        writeln!(bom, "{},{}", a.id, a.mpn).unwrap();
        writeln!(
            pos,
            "{},{},{},{},{}",
            a.id,
            a.at.0,
            a.at.1,
            if a.bottom { "B" } else { "T" },
            a.rot
        )
        .unwrap();
    }
    files.insert("BOM.csv".into(), bom);
    files.insert("placement.csv".into(), pos);
    let process = finish::declare(&mut table, b.n(), b.proc.buildup, !b.holes.is_empty())?;
    let mut complete = json!({
        "review_only":true,"key":b.key,"policy":b.proc,"process":d.process,
        "planes":d.planes,"copper_um":d.copper,"dielectric_um":d.dielectric,
        "drill_table":table,
        "fixture":runs.iter().filter(|r|r.probe.is_some()).map(|r|(&r.net,r.probe)).collect::<Map<_,_>>()
    });
    let Value::Object(finish) = process else {
        return Err("E_CAM finish".into());
    };
    complete.as_object_mut().unwrap().extend(finish);
    files.insert("process.json".into(), complete.to_string());
    let digests = files
        .iter()
        .map(|(k, v)| (k.clone(), hash(v)))
        .collect::<Map<_, _>>();
    files.insert("manifest.json".into(), json!(digests).to_string());
    Ok(files)
}
pub(super) fn write(path: &Path, files: Map<String, String>) -> Res<()> {
    fs::create_dir(path).map_err(|e| format!("E_CAM new directory {e}"))?;
    for (name, data) in files {
        fs::write(path.join(name), data).map_err(|e| format!("E_CAM {e}"))?
    }
    Ok(())
}

#[cfg(test)]
mod chamfer {
    use super::*;
    fn sample() -> Value {
        json!({"size":[2000,1600],"mask":[2120,1720],"paste":[400,400],"rect":true,
             "chamfer_um":[-350,350],"paste_offsets":[[-400,300],[400,300]]})
    }
    #[test]
    fn pad_regions_keep_nominal_corner_and_registration_margin() {
        let mut pad: Land = parse(&sample()).unwrap();
        let at = Pt(2000, 2000);
        for (x, y) in [(-350, 350), (350, 350), (-350, -350), (350, -350)] {
            pad.chamfer_um = Some(Pt(x, y));
            for size in [pad.size, pad.mask] {
                let mut film = Film::new();
                film.pad(&pad, size, at);
                let text = film.done();
                let poly = text
                    .split_once("G36*\n")
                    .unwrap()
                    .1
                    .split_once("G37*\n")
                    .unwrap()
                    .0;
                let pts: Vec<_> = poly
                    .lines()
                    .map(|line| {
                        let (x, y) = line.strip_prefix('X').unwrap().split_once('Y').unwrap();
                        let point = |s: &str| s.parse::<i64>().unwrap() / 1000;
                        (point(x), point(y.split_once('D').unwrap().0))
                    })
                    .collect();
                assert_eq!(pts.len(), 6);
                assert_eq!(pts.first(), pts.last());
                let area2: i64 = pts
                    .windows(2)
                    .map(|s| s[0].0 * s[1].1 - s[1].0 * s[0].1)
                    .sum();
                assert_eq!(area2.abs(), 2 * i64::from(size.0 * size.1) - 350 * 350);
                let corner = (
                    i64::from(at.0 + x.signum() * size.0 / 2),
                    i64::from(at.1 + y.signum() * size.1 / 2),
                );
                assert!(!pts.contains(&corner));
                assert!(pts.contains(&(corner.0 - i64::from(x), corner.1)));
                assert!(pts.contains(&(corner.0, corner.1 - i64::from(y))));
            }
        }
    }

    #[test]
    fn corner_transform_is_mirror_then_rotate() {
        let mut p: Part =
            parse(&json!({"id":"U1","mpn":"PART","at":[5000,4000],"bind":{"1":"GND"}})).unwrap();
        let lib = json!({"entries":{"PART":{"kind":"QFN","body":[3000,3000],"height":800,"court":200,
              "tolerance":30,"source":{"ref":"test"},"lands":{"EP":sample()},"sites":[["1","EP","ground",[0,0],"EP"]]}}});
        for (back, angle, want) in [
            (false, 0, Pt(-350, 350)),
            (false, 90, Pt(-350, -350)),
            (true, 90, Pt(-350, 350)),
            (true, 180, Pt(-350, -350)),
        ] {
            p.rot = angle;
            p.bottom = back;
            let pins = p.map(&lib, 4, true).unwrap().1;
            assert_eq!(pins[0].land.as_ref().unwrap().chamfer_um, Some(want));
        }
    }
}
