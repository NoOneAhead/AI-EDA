//! Optional SVG projection. No GUI state is needed by the solver.
use crate::model::*;
use std::fmt::Write;

fn sheet(title: &str, detail: &str, w: i32, h: i32) -> String {
    format!(
        r##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">
    <rect width="100%" height="100%" fill="#f7f9f7"/>
    <style>text{{font-family:Consolas,monospace;fill:#19333c}}.id{{font-weight:bold}}.net{{fill:#006c69}}.sub{{fill:#476671}}</style>
    <text x="28" y="35" font-size="20" class="id">{title}</text>
    <text x="28" y="59" font-size="13" class="sub">{detail}</text>
    <path d="M28 75 H{}" stroke="#c5d5d2"/>
"##,
        w - 28
    )
}
pub fn pcb(d: &Design) -> String {
    project(d, None)
}
pub fn layer(d: &Design, l: Layer) -> String {
    project(d, Some(l))
}
fn project(d: &Design, only: Option<Layer>) -> String {
    let b = &d.board;
    let scale = 840. / b.size.0 as f64;
    let ph = (scale * b.size.1 as f64).round() as i32;
    let mut s = sheet(
        &format!(
            "{}   /   PCB   /   {}",
            b.name,
            only.map_or_else(|| "ALL".into(), |l| format!("L{l}"))
        ),
        &format!(
            "{} x {} mm   /   top view   /   gold: top   pink: bottom   /   candidate",
            mm(b.size.0),
            mm(b.size.1)
        ),
        920,
        ph + 142,
    );
    writeln!(
        s,
        r##"<g transform="translate(40 {}) scale({scale} -{scale})">
    <rect width="{}" height="{}" fill="#093d40" stroke="#042927" stroke-width="70"/>"##,
        100 + ph,
        b.size.0,
        b.size.1
    )
    .unwrap();
    if let Some((net, l)) = &b.pour
        && only.is_none_or(|q| q == *l)
    {
        let color = if *l == 2 { "#754553" } else { "#bc9751" };
        writeln!(s,r#"<g stroke="{color}" stroke-width="{}" stroke-linecap="round" opacity="0.45"><title>{net} pour on layer {l}</title>"#,b.rules.width).unwrap();
        for (a, z) in &d.fill {
            writeln!(s, r#"<path d="M{} {}H{}"/>"#, a.0, a.1, z.0).unwrap();
        }
        s.push_str("</g>\n");
    }
    for q in &d.regions {
        if only.is_some_and(|l| q.spec.layer != l) {
            continue;
        }
        let color = if b.stack.copper[q.spec.layer - 1].ground {
            "#4da29c"
        } else {
            "#d98455"
        };
        writeln!(
            s,
            r#"<g fill="{color}" opacity="{}"><title>{} L{}</title>"#,
            if only.is_some() { 0.8 } else { 0.14 },
            q.spec.net,
            q.spec.layer
        )
        .unwrap();
        for a in &q.rects {
            writeln!(
                s,
                r#"<rect x="{}" y="{}" width="{}" height="{}"/>"#,
                a.lo.0,
                a.lo.1,
                a.hi.0 - a.lo.0,
                a.hi.1 - a.lo.1
            )
            .unwrap();
        }
        s.push_str("</g>");
    }
    for layer in (1..=b.stack.count()).rev() {
        if only.is_some_and(|l| layer != l) {
            continue;
        }
        let col = if layer == 1 {
            "#f2bc64"
        } else if layer == b.stack.count() {
            "#fd8cb0"
        } else {
            ["#a2dbff", "#7ae1b0", "#cbacff"][layer % 3]
        };
        for (n, r) in &d.routes {
            for &(a, c, l) in &r.lines {
                if l == layer {
                    writeln!(s,r#"<path d="M{} {} L{} {}" stroke="{col}" stroke-linecap="round" stroke-width="{}"><title>{n}</title></path>"#,a.0,a.1,c.0,c.1,b.width_on(n,l)).unwrap();
                }
            }
        }
    }
    for r in d.routes.values() {
        for &Pt(x, y) in &r.vias {
            writeln!(s,r##"<circle cx="{x}" cy="{y}" r="{}" fill="#efc071"/><circle cx="{x}" cy="{y}" r="{}" fill="#051d29"/>"##,b.rules.via/2,b.rules.drill/2).unwrap();
        }
    }
    for p in &b.pads {
        if only.is_some_and(|l| !overlaps(l, p.layers())) {
            continue;
        }
        let Pt(x, y) = p.at;
        writeln!(
            s,
            r##"<g fill="#ffda91"><title>{} {}</title>"##,
            p.id, p.net
        )
        .unwrap();
        if p.round {
            writeln!(s, r#"<circle cx="{x}" cy="{y}" r="{}"/>"#, p.size.0 / 2).unwrap();
            if p.drill > 0 {
                writeln!(
                    s,
                    r##"<circle cx="{x}" cy="{y}" r="{}" fill="#072630"/>"##,
                    p.drill / 2
                )
                .unwrap()
            }
        } else {
            writeln!(
                s,
                r#"<rect x="{}" y="{}" width="{}" height="{}"/>"#,
                x - p.size.0 / 2,
                y - p.size.1 / 2,
                p.size.0,
                p.size.1
            )
            .unwrap()
        }
        s.push_str("</g>\n");
    }
    for p in &b.parts {
        if only.is_some_and(|l| l != 1) {
            break;
        }
        let Pt(x, y) = p.center;
        if p.pattern.is_some() {
            let (_, body) = crate::footprint::geometry(p);
            let pin = b.pad(&format!("{}.1", p.id)).unwrap();
            writeln!(s,r##"<rect x="{}" y="{}" width="{}" height="{}" fill="none" stroke="#9cf9ec" stroke-width="36" stroke-dasharray="145 90"/><circle cx="{}" cy="{}" r="90" fill="#313036"><title>Pin 1</title></circle>"##,
                body.lo.0,body.lo.1,body.hi.0-body.lo.0,body.hi.1-body.lo.1,pin.at.0,pin.at.1).unwrap();
        }
        let (dx, dy) = if p.pattern.is_some() {
            (0, -200)
        } else if p.kind.starts_with("HDR") {
            (if x > b.size.0 / 2 { -1550 } else { 0 }, 1100)
        } else if p.rot % 180 != 0 {
            (if x < b.size.0 / 2 { -1700 } else { 1700 }, -200)
        } else if (p.kind == "C0805" || (p.kind == "R0805" && b.electrical.active()))
            && y < b.size.1 / 2
        {
            (0, -1350)
        } else {
            (0, 1010)
        };
        let tx = (x + dx).clamp(800, b.size.0 - 800);
        let ty = (y + dy).clamp(400, b.size.1 - 700);
        writeln!(s,r##"<text transform="translate({tx} {ty}) scale(1 -1)" font-size="630" text-anchor="middle" style="fill:#e0fcf3;stroke:#093d40;stroke-width:115;paint-order:stroke">{}</text>"##,p.id).unwrap();
    }
    s.push_str("</g></svg>\n");
    s
}

// Named-net drawing. Equal labels are electrically common. No invisible
// cross-sheet wires or guessed signal direction.
pub fn schematic(b: &Board) -> String {
    let mut bottom = [98, 98];
    let mut body = String::new();
    for p in &b.parts {
        let col = usize::from(bottom[0] > bottom[1]);
        let x = col * 445 + 28;
        let y = bottom[col];
        let pins: Vec<_> = b
            .pads
            .iter()
            .filter(|t| t.id.split_once('.').unwrap().0 == p.id)
            .collect();
        let header = p.kind.starts_with("HDR") || p.pattern.as_ref().is_some_and(|p| p.drilled());
        let block = p.pattern.is_some() && !header && !matches!(p.kind.as_str(), "R0805" | "C0805");
        let rows = pins.len().div_ceil(2);
        let height = if block {
            rows * 27 + 67
        } else if header {
            pins.len() * 27 + 55
        } else {
            106
        };
        bottom[col] += height;
        writeln!(
            body,
            r##"<g transform="translate({x} {y})" font-size="14">
        <text x="4" y="15" class="id">{}   {}</text>
        <text x="412" y="15" class="sub" text-anchor="end">{}</text>
        <g stroke="#173c4b" fill="none" stroke-width="2">"##,
            p.id, p.value, p.kind
        )
        .unwrap();
        if block {
            let named = b.electrical.devices.contains_key(&p.id);
            let (x0, w) = if named { (125, 166) } else { (164, 88) };
            writeln!(
                body,
                r#"<rect x="{x0}" y="32" width="{w}" height="{}"/>"#,
                rows * 27
            )
            .unwrap();
            for (index, pin) in pins.iter().enumerate() {
                let left = index < rows;
                let row = if left { index } else { pins.len() - index - 1 };
                let yy = row * 27 + 46;
                let name = if pin.net.starts_with('~') {
                    "NC"
                } else {
                    &pin.net
                };
                let (edge, leg, cx, tx, anchor) = if named && left {
                    (125, 101, 166, 93, "end")
                } else if named {
                    (291, 315, 250, 323, "start")
                } else if left {
                    (164, 132, 181, 124, "end")
                } else {
                    (252, 284, 235, 292, "start")
                };
                let num = index + 1;
                let label = match b.electrical.labels.get(&pin.id) {
                    Some(n) if left => format!("{num} {n}"),
                    Some(n) => format!("{n} {num}"),
                    None => num.to_string(),
                };
                let font = (154 / name.len().max(1)).min(14);
                writeln!(body,r#"<path d="M{edge} {yy}H{leg}"/><text stroke="none" x="{cx}" y="{}" text-anchor="middle">{}</text><text stroke="none" class="net" x="{tx}" y="{}" font-size="{font}" text-anchor="{anchor}">{name}</text>"#,yy+5,label,yy+5).unwrap();
            }
        } else if header {
            writeln!(
                body,
                r#"<rect x="118" y="29" width="52" height="{}"/>"#,
                pins.len() * 27
            )
            .unwrap();
            for (index, pin) in pins.iter().enumerate() {
                let yy = index * 27 + 43;
                let name = if pin.net.starts_with('~') {
                    "NC"
                } else {
                    &pin.net
                };
                writeln!(body,r#"<path d="M170 {yy}h42"/><text stroke="none" x="144" y="{}" text-anchor="middle">{}</text><text stroke="none" class="net" x="222" y="{}">{name}</text>"#,yy+5,index+1,yy+5).unwrap();
            }
        } else {
            let (line, labels) = match p.kind.as_str() {
                "TP" => ("M130 55H197", 1),
                "C0805" => ("M130 55H203M203 39V71M213 39V71M213 55H286", 2),
                _ => ("M130 55H177M177 45H239V65H177ZM239 55H286", 2),
            };
            writeln!(body, r#"<path d="{line}"/>"#).unwrap();
            if labels == 1 {
                body.push_str(r#"<circle cx="204" cy="55" r="7"/>"#)
            }
            for (i, pad) in pins.iter().enumerate() {
                let (x, anchor) = if i == 0 { (120, "end") } else { (296, "start") };
                let name = if pad.net.starts_with('~') {
                    "NC"
                } else {
                    &pad.net
                };
                writeln!(body,r#"<text x="{x}" y="60" text-anchor="{anchor}" class="net" stroke="none">{name}</text><text x="{}" y="47" stroke="none" font-size="11">{}</text>"#,if i==0{143}else{265},i+1).unwrap();
            }
        }
        writeln!(
            body,
            r##"</g><path d="M0 {}H416" stroke="#d6e2df"/></g>"##,
            height - 17
        )
        .unwrap();
    }
    let mut s = sheet(
        &format!("{}   /   SCHEMATIC", b.name),
        "Equal net labels are connected. NC = intentionally open. Pin numbers follow the footprint.",
        920,
        *bottom.iter().max().unwrap() as i32 + 10,
    );
    s.push_str(&body);
    s.push_str("</svg>\n");
    s
}
