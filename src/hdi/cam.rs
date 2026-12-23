//! Deterministic, auditable Gerber subset: circular draws, pad flashes and clear antipads.
use super::*;
mod finish;
pub(in crate::hdi) mod ports;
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
    let pth = d.rules.pth_file_diameter;
    let before_fill = pth == rules::PthDiameter::PlatedBeforeFill;
    require(
        !before_fill
            || (d.rules.through_opening_um.is_none()
                && b.fixed_barrels()
                    .iter()
                    .any(|(_, v)| v.vip && v.filled && v.capped)),
        "E_CAM no component via for pre-fill inspection",
    )?;
    let file_diameter = |v: &Via, component: bool| -> Res<i32> {
        if pth.tool() {
            return Ok(v.tool);
        }
        require(
            v.drill == Drill::Through
                && v.first == 1
                && v.last == b.n()
                && ((!v.vip && !v.filled && !v.capped)
                    || (before_fill && component && v.vip && v.filled && v.capped)),
            "E_CAM unqualified finished hole treatment",
        )?;
        Ok(if pth.finished(component) {
            v.finished
        } else {
            v.tool
        })
    };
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
            groups
                .entry(file.clone())
                .or_default()
                .push((v.at, file_diameter(v, false)?));
            table.push(json!({"file":file,"hole":v,"operation":v.step(),"depth_um":b.depth(v),"annulus_um":(v.land-v.tool)/2}));
        }
    }
    for (pin, v) in b.fixed_barrels() {
        let file = format!("PTH_L1-L{}.drl", b.n());
        groups
            .entry(file.clone())
            .or_default()
            .push((v.at, file_diameter(v, true)?));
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
    let ring: Vec<Pt> = if d.outline.is_empty() {
        vec![Pt(0, 0), Pt(x, 0), d.size, Pt(0, y), Pt(0, 0)]
    } else {
        let mut pts = d.outline.clone();
        if pts.last() != pts.first() {
            pts.push(pts[0]);
        }
        pts
    };
    for v in ring.windows(2) {
        edge.plot(false, Pt(100, 100), v[0], Some(v[1]))
    }
    files.insert("Outline.gbr".into(), edge.done());
    for l in 1..=b.n() {
        let mut copper = Film::new();
        let mut mask = Film::new();
        let mut paste = Film::new();
        let plane = d.planes.get(&l);
        let layer_zones: Vec<_> = d.zones.iter().filter(|z| z.layer == l).collect();
        if plane.is_some() {
            require(x % 2 == 0 && y % 2 == 0, "odd plane")?;
            let twice = 2 * d.rules.copper_edge();
            copper.plot(true, Pt(x - twice, y - twice), Pt(x / 2, y / 2), None)
        }
        for z in &layer_zones {
            let size = Pt(z.hi.0 - z.lo.0, z.hi.1 - z.lo.1);
            let center = Pt((z.lo.0 + z.hi.0) / 2, (z.lo.1 + z.hi.1) / 2);
            copper.plot(true, size, center, None);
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
                copper.disc(at, d.rules.npth_antipad(dia))
            }
            let margin = d.rules.copper_edge();
            for &(lo, hi) in &d.cutouts {
                let x0 = (lo.0 - margin).max(0);
                let y0 = (lo.1 - margin).max(0);
                let x1 = (hi.0 + margin).min(x);
                let y1 = (hi.1 + margin).min(y);
                let w = ((x1 - x0) / 2) * 2;
                let h = ((y1 - y0) / 2) * 2;
                if w >= 2 && h >= 2 {
                    copper.plot(true, Pt(w, h), Pt((x0 + x1) / 2, (y0 + y1) / 2), None);
                }
            }
            copper.commands.push_str("%LPD*%\n");
        } else if !layer_zones.is_empty() {
            copper.commands.push_str("%LPC*%\n");
            for z in &layer_zones {
                let zs = z.shape();
                for r in runs.iter().filter(|r| r.net != z.net) {
                    for v in &r.vias {
                        if v.layers().contains(&l) && zs.touches(Shape::circle(v.at, v.anti)) {
                            copper.disc(v.at, v.anti);
                        }
                    }
                }
                for (i, v) in b.fixed_barrels() {
                    if b.pins[*i].net != z.net && zs.touches(Shape::circle(v.at, v.anti)) {
                        copper.disc(v.at, v.anti);
                    }
                }
                for &(at, dia) in &b.holes {
                    let anti = d.rules.npth_antipad(dia);
                    if zs.touches(Shape::circle(at, anti)) {
                        copper.disc(at, anti);
                    }
                }
            }
            copper.commands.push_str("%LPD*%\n");
        }
        for r in runs {
            for v in &r.vias {
                if v.layers().contains(&l) {
                    copper.disc(v.at, v.pad(l));
                    if (l == 1 || l == b.n())
                        && let Some(diameter) = d.rules.through_opening_um
                    {
                        mask.disc(v.at, diameter);
                    }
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
    let process = finish::declare(
        &mut table,
        b.n(),
        b.proc.buildup,
        !b.holes.is_empty(),
        d.rules.through_opening_um,
    )?;
    let mut complete = json!({
        "review_only":true,"key":b.key,"policy":b.proc,"process":d.process,
        "planes":d.planes,"copper_um":d.copper,"dielectric_um":d.dielectric,
        "drill_table":table,
        "fixture":runs.iter().filter(|r|r.probe.is_some()).map(|r|(&r.net,r.probe)).collect::<Map<_,_>>()
    });
    if before_fill {
        complete["plated_bore_inspection"] = json!({
            "units":"um","file_basis":"after_plating_before_fill",
            "fixed_vias":b.fixed_barrels().iter().filter(|(_,v)| v.vip).count(),
            "treatment":"resin_fill_planarize_copper_cap",
            "routing_vias":"tented_both_sides","final_open_vip":false,
            "supplier_approval":null});
    }
    if let Some(window) = d.rules.artwork_inspection {
        let order = assembly::fine::order(
            b,
            complete["drill_table"]
                .as_array()
                .ok_or("missing drill table")?,
        )?;
        let mut instruction = window.drawing();
        instruction["order"] = order;
        complete["artwork_inspection"] = instruction;
    }
    if let Some(window) = d.rules.through_inspection {
        complete["through_inspection"] = window.drawing();
    }
    if let Some(gap) = d.rules.npth_clearance_um {
        complete["npth_clearance_um"] = json!(gap);
    }
    if !pth.tool() {
        complete["pth_file_diameter"] = json!(pth);
    }
    let Value::Object(finish) = process else {
        return Err("E_CAM finish".into());
    };
    complete.as_object_mut().unwrap().extend(finish);
    if !d.rules.port_labels.is_empty() || !d.rules.port_pinout.is_empty() {
        files.insert("Silk1.gbr".into(), ports::film(b, runs)?);
    }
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
mod through_opening {
    use super::*;

    fn deck(rules: Value) -> Value {
        json!({"size":[12000,12000],"grid":100,"line":120,"gap":140,
              "through_um":[250,210,450],"min_finished_um":200,"process":"ML23",
              "copper":vec![35;8],"dielectric":[140,200,255,200,255,200,140],
              "ground":"g","planes":{},"rules":rules,
              "parts":[{"id":"one","mpn":"test","at":[4000,4000],"bind":{"1":"s"}},
                       {"id":"two","mpn":"test","at":[7200,4400],"bottom":true,"bind":{"1":"s"}}]})
    }
    fn compile(d: &Value) -> Res<Board> {
        let mut parts: Value =
            serde_json::from_str(include_str!("../../library/hdi/parts23.json")).unwrap();
        parts["test"] = json!({"kind":"smt","body":[400,400],"height":500,"tolerance":0,"court":0,
           "source":{"type":"synthetic"},"sites":[["1","test","passive",[0,0],"a"]],
           "lands":{"a":{"size":[400,400],"mask":[500,500],"paste":[400,400]}}});
        Board::compile(parse(d)?, &json!({"entries":parts}))
    }
    fn barrel(b: &Board) -> Run {
        let at = Pt(4400, 4400);
        Run {
            net: "s".into(),
            lines: vec![(Pt(4000, 4000), at, 1), (at, Pt(7200, 4400), b.n())],
            vias: vec![b.via(at, None)],
            ..Run::default()
        }
    }
    #[test]
    fn npth_radial_gap_is_not_a_drill_or_plating_change() {
        let mut d = deck(json!({}));
        d["planes"] = json!({"2":"s"});
        d["npth"] = json!([[[8600, 8400], 1000]]);
        let old = compile(&d).unwrap();
        let a = render(&old, &[barrel(&old)]).unwrap();
        assert!(!a["process.json"].contains("npth_clearance_um"));
        assert!(a["L2.gbr"].contains("C,1.500*%"));
        d["rules"]["npth_clearance_um"] = json!(300);
        let b = compile(&d).unwrap();
        assert_ne!(old.key, b.key);
        assert_eq!(b.npth_voids().next().unwrap().radius, 800);
        let z = render(&b, &[barrel(&b)]).unwrap();
        assert_eq!(z["L2.gbr"], a["L2.gbr"].replace("C,1.500*%", "C,1.600*%"));
        let process: Value = serde_json::from_str(&z["process.json"]).unwrap();
        assert_eq!(process["npth_clearance_um"], 300);
        for (name, original) in &a {
            if !matches!(name.as_str(), "L2.gbr" | "manifest.json" | "process.json") {
                assert_eq!(&z[name], original);
            }
        }
        let w = World::new(&b).unwrap();
        for l in [1, 3, b.n()] {
            let shape = |x| Shape::circle(Pt(x, 8400), 220);
            assert!(w.clear("s", shape(9510), l));
            assert!(!w.clear("s", shape(9509), l));
        }
        for v in [
            Value::Null,
            json!(true),
            json!(249),
            json!(5001),
            json!("300"),
        ] {
            d["rules"]["npth_clearance_um"] = v;
            assert!(compile(&d).is_err());
        }
    }
    #[test]
    fn finished_hole_only_changes_pth_artwork_and_evidence() {
        let mut d = deck(json!({"through_opening_um":500,"mask_dam_um":100}));
        d["through_um"] = json!([350, 250, 600]);
        let original = compile(&d).unwrap();
        // The original test launch clears a 350 um window, not a 500 um window.
        assert!(render(&original, &[barrel(&original)]).is_err());
        let wide = |b: &Board| {
            let mut r = barrel(b);
            let old = r.vias[0].at;
            let new = old.plus(Pt(400, 0));
            r.vias[0].at = new;
            r.lines[1].0 = new;
            r.lines.insert(1, (old, new, 1));
            r
        };
        let a = render(&original, &[wide(&original)]).unwrap();
        d["rules"]["pth_file_diameter"] = json!("tool");
        assert_eq!(original.key, compile(&d).unwrap().key);
        d["rules"]["pth_file_diameter"] = json!("finished");
        let board = compile(&d).unwrap();
        assert_ne!(original.key, board.key);
        let files = render(&board, &[wide(&board)]).unwrap();
        let name = "PTH_L1-L8.drl";
        assert!(a[name].contains("T01C0.350"));
        assert_eq!(files[name], a[name].replace("T01C0.350", "T01C0.250"));
        for (k, v) in &a {
            if !matches!(
                k.as_str(),
                "PTH_L1-L8.drl" | "process.json" | "manifest.json"
            ) {
                assert_eq!(files[k], *v);
            }
        }
        let old: Value = serde_json::from_str(&a["process.json"]).unwrap();
        let meta: Value = serde_json::from_str(&files["process.json"]).unwrap();
        assert_eq!(meta["pth_file_diameter"], "finished");
        assert_eq!(meta["drill_table"], old["drill_table"]);
        assert_eq!(meta["drill_table"][0]["annulus_um"], 125);
        for invalid in [Value::Null, json!(true), json!("unplated"), json!(350)] {
            d["rules"]["pth_file_diameter"] = invalid;
            assert!(compile(&d).is_err());
        }
        d["rules"] = json!({"pth_file_diameter":"finished"});
        d.as_object_mut().unwrap().remove("through_um");
        assert!(compile(&d).is_err());
    }
    #[test]
    fn flashed_both_faces_never_stencilled() {
        let d = deck(json!({"through_opening_um":350,"mask_dam_um":100}));
        let b = compile(&d).unwrap();
        let via = barrel(&b);
        let open = render(&b, std::slice::from_ref(&via)).unwrap();
        let old = compile(&deck(json!({}))).unwrap();
        assert_ne!(b.key, old.key);
        let tent = render(&old, std::slice::from_ref(&via)).unwrap();
        let flash = format!("{}D03*", xy(via.vias[0].at));
        for l in [1, b.n()] {
            let mask = format!("Mask{l}.gbr");
            let paste = format!("Paste{l}.gbr");
            assert_eq!(open[&mask].matches(flash.as_str()).count(), 1);
            assert!(open[&mask].contains("C,0.350*%"));
            assert!(!tent[&mask].contains(&flash));
            assert_eq!(open[&paste], tent[&paste]);
            assert!(!open[&paste].contains(&flash));
        }
        for (k, v) in &tent {
            if !k.starts_with("Mask") && k != "process.json" && k != "manifest.json" {
                assert_eq!(v, &open[k]);
            }
        }
        let process = |files: &Map<String, String>| {
            serde_json::from_str::<Value>(&files["process.json"]).unwrap()
        };
        let bare = process(&open);
        let covered = process(&tent);
        assert_eq!(
            bare["mechanical_finish"]["routed_through"],
            "open_both_sides"
        );
        assert_eq!(bare["drill_table"][0]["finish"], "open_both_sides");
        assert_eq!(bare["drill_table"][0]["mask_opening_um"], 350);
        assert_eq!(covered["mechanical"], "tented both sides");
        assert!(covered["drill_table"][0].get("mask_opening_um").is_none());
    }
    #[test]
    fn both_copper_and_window_boundaries_hold() {
        // With a 400-by-400 dogbone the land-to-mask gap is 90.685 um.
        // A 430 opening leaves 100.685 um of actual dam, 432 leaves 99.685.
        for (diameter, accepted) in [
            (250, true),
            (350, true),
            (430, true),
            (432, false),
            (450, false),
        ] {
            let b = compile(&deck(
                json!({"through_opening_um":diameter,"mask_dam_um":100}),
            ))
            .unwrap();
            assert_eq!(render(&b, &[barrel(&b)]).is_ok(), accepted);
        }
        let mut d = deck(json!({"through_opening_um":250,"mask_dam_um":100}));
        d["parts"][0]["at"] = json!([4010, 4010]);
        let b = compile(&d).unwrap();
        // The smaller opening still leaves ample exposed-web clearance,
        // but the 450 land is within 80 of the pad mask.
        assert!(
            !World::new(&b)
                .unwrap()
                .drill("s", &b.via(Pt(4400, 4400), None))
        );

        // The first enlarged opening crosses a spatial index bin boundary.
        d["parts"][0]["at"] = json!([3790, 4000]);
        d["parts"][1]["bottom"] = json!(false);
        d["parts"][1]["at"] = json!([4390, 4000]);
        assert!(compile(&d).is_ok());
        d["parts"][1]["at"] = json!([4389, 4000]);
        assert!(compile(&d).is_err());
    }
    #[test]
    fn ordinary_drills_and_probe_windows_are_order_independent() {
        let mut d =
            deck(json!({"through_opening_um":450,"mask_dam_um":100,"probe_opening_um":600}));
        d["probes"] = json!(["s"]);
        let b = compile(&d).unwrap();
        let start = Pt(2000, 2000);
        let via = b.via(start, None);
        let mut w = World::new(&b).unwrap();
        w.insert(&Run {
            net: "s".into(),
            vias: vec![via.clone()],
            ..Run::default()
        })
        .unwrap();
        assert!(w.drill("s", &b.via(start.plus(Pt(550, 0)), None)));
        assert!(!w.drill("s", &b.via(start.plus(Pt(549, 0)), None)));
        for l in [1, b.n()] {
            for (pitch, accepted) in [(625, true), (624, false)] {
                let point = start.plus(Pt(pitch, 0));
                assert_eq!(w.terminal("s", point, l), accepted);
                let mut reverse = World::new(&b).unwrap();
                reverse
                    .insert(&Run {
                        net: "s".into(),
                        probe: Some((point, l)),
                        ..Run::default()
                    })
                    .unwrap();
                assert_eq!(reverse.drill("s", &via), accepted);
            }
        }
    }
    #[test]
    fn reject_unqualified_openings_and_barrels() {
        for rules in [
            json!({"through_opening_um":248}),
            json!({"through_opening_um":351}),
            json!({"through_opening_um":452}),
            json!({"mask_dam_um":79}),
            json!({"mask_dam_um":5001}),
        ] {
            assert!(compile(&deck(rules)).is_err());
        }
        let mut d = deck(json!({"through_opening_um":350}));
        let b = compile(&d).unwrap();
        d.as_object_mut().unwrap().remove("through_um");
        assert!(compile(&d).is_err());
        for (name, value) in [
            ("filled", json!(true)),
            ("capped", json!(true)),
            ("vip", json!(true)),
            ("drill", json!("blind")),
            ("nfp", json!([2])),
            ("backdrill", json!(2)),
        ] {
            let mut v = json!(barrel(&b).vias[0]);
            v[name] = value;
            let v: Via = parse(&v).unwrap();
            assert!(b.validate(&v).is_err());
            assert!(!World::new(&b).unwrap().drill("s", &v));
        }
    }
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
