//! Passive, self-contained review. Never interpolate design text into script or HTML.
use super::*;
use std::fmt::Write;
fn esc(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&#39;")
}
fn svg(a: &Project, b: &Project, v: &Value, q: &Value) -> Res<String> {
    let roi = geometry::region(q)?;
    let visible = |m: &&geometry::Mark| geometry::visible(m, q, roi);
    let key = |m: &geometry::Mark| (m.file.clone(), m.shape.clone(), m.net.clone());
    let before: BTreeSet<_> = a.marks.iter().filter(visible).map(key).collect();
    let after: BTreeSet<_> = b.marks.iter().filter(visible).map(key).collect();
    let mut graphics = String::new();
    let mut w = 0;
    let mut h = 0;
    for (p, sign, other) in [(a, "removed", &after), (b, "added", &before)] {
        for m in p.marks.iter().filter(visible) {
            let kept = other.contains(&key(m));
            if kept && sign == "removed" {
                continue;
            }
            let state = if kept {
                "same"
            } else if m.role == "unmapped" {
                "unknown"
            } else {
                sign
            };
            let geometry::Shape((x, y), (u, t), dx, dy, rect) = m.shape;
            w = w.max(u + dx);
            h = h.max(t.max(y) + dy);
            write!(
                graphics,
                r#"<g class="{state}" data-l="{}" data-n="{}"><title>{} · {} · {state}</title>"#,
                esc(&m.file),
                esc(&m.net),
                esc(&m.id),
                esc(&m.net)
            )
            .unwrap();
            if rect {
                write!(
                    graphics,
                    r#"<rect x="{}" y="{}" width="{dx}" height="{dy}"/>"#,
                    x - dx / 2,
                    y - dy / 2
                )
                .unwrap()
            } else {
                write!(graphics,r#"<path d="M{x} {y}L{u} {t}" stroke-width="{dx}" stroke="currentColor" stroke-linecap="round"/>"#).unwrap()
            }
            graphics.push_str("</g>");
        }
    }
    for (f, file) in obj(&v["geometry"]["files"]) {
        let mut data = [String::new(), String::new()];
        for r in list(&file["area"]["spans"]) {
            let i = usize::from(r[0] == true);
            write!(
                data[i],
                "M{:.3} {:.3}H{:.3}V{:.3}H{:.3}Z",
                r[1].as_f64().unwrap_or(0.),
                r[2].as_f64().unwrap_or(0.),
                r[3].as_f64().unwrap_or(0.),
                r[4].as_f64().unwrap_or(0.),
                r[1].as_f64().unwrap_or(0.)
            )
            .unwrap()
        }
        let net = if list(&file["nets"]).len() == 1 {
            string(&file["nets"][0])
        } else {
            ""
        };
        for (d, c) in data.iter().zip(["removed", "added"]) {
            if !d.is_empty() {
                write!(
                    graphics,
                    r#"<path class="{c} xor" data-l="{}" data-n="{}" d="{d}"/>"#,
                    esc(f),
                    esc(net)
                )
                .unwrap()
            }
        }
    }
    for c in list(&v["changes"]) {
        if string(&c["object"]).starts_with("position/")
            && c["before"]["at"].is_array()
            && c["after"]["at"].is_array()
        {
            let (p, z) = (&c["before"]["at"], &c["after"]["at"]);
            write!(graphics,r#"<path class="modified" data-l="displacement" data-n="" stroke="currentColor" stroke-width="115" d="M{} {}L{} {}"><title>{}</title></path>"#,uint(&p[0]),uint(&p[1]),uint(&z[0]),uint(&z[1]),esc(string(&c["object"]))).unwrap();
        }
    }
    if graphics.is_empty() {
        graphics.push_str(r##"<text x="50" y="-120" fill="#64748b" font-size="70">No artwork · use solve=true</text>"##);
    }
    Ok(format!(
        r#"<svg xmlns="http://www.w3.org/2000/svg" viewBox="-500 -500 {} {}" role="img" aria-label="PCB change review"><style>.same{{color:#64748b;opacity:.3}}.removed{{color:#e3464d}}.added{{color:#0aaf78}}.modified{{color:#ea8a10}}.unknown{{color:#9f68ef}}.same,.removed,.added,.modified,.unknown{{fill:currentColor}}.hide{{display:none}}</style><g transform="scale(1,-1)">{graphics}</g></svg>"#,
        w + 1000,
        h + 1000
    ))
}
fn graph_view(a: &Project, b: &Project, review: &Value) -> String {
    let mut s = String::new();
    let mut y = 30;
    for c in list(&review["changes"]) {
        let k = string(&c["object"]);
        let color = match string(&c["kind"][0]) {
            "added" => "#0c845f",
            "removed" => "#bf2c47",
            "ambiguous" => "#854cca",
            _ => "#b55908",
        };
        let label = |v: &Value| v.to_string().chars().take(62).collect::<String>();
        write!(s,r#"<text x="12" y="{y}" fill="{color}">{}</text><text x="320" y="{y}">{}</text><text x="850" y="{y}">{}</text>"#,esc(k),esc(&label(&c["before"])),esc(&label(&c["after"]))).unwrap();
        y += 25;
    }
    for p in [a, b] {
        for (k, v) in p.rows.iter().filter(|(k, _)| k.starts_with("net/")) {
            let mut x = 155;
            write!(
                s,
                r##"<text x="12" y="{y}">{}</text><path stroke="#b0bccb" d="M145 {}h1200"/>"##,
                esc(k),
                y + 7
            )
            .unwrap();
            for pin in list(v) {
                if x > 1250 {
                    x = 155;
                    y += 28
                }
                write!(
                    s,
                    r##"<text x="{x}" y="{y}">{}</text><path stroke="#64748b" d="M{x} {}v9"/>"##,
                    esc(string(pin)),
                    y + 1
                )
                .unwrap();
                x += 140;
            }
            y += 36;
        }
        y += 30;
    }
    format!(
        r##"<svg xmlns="http://www.w3.org/2000/svg" width="1440" height="{y}" viewBox="0 0 1440 {y}" font-family="monospace" font-size="13" fill="#173044">{s}</svg>"##
    )
}
pub(super) fn export(a: &Project, b: &Project, v: &Value, q: &Value) -> Res<()> {
    let out = Path::new(text(&q["out"])?);
    let map = svg(a, b, v, q)?;
    let graph = graph_view(a, b, v);
    let dir = archive::stage(out)?;
    store::publish(&dir.join("pcb.svg"), &map)?;
    store::publish(&dir.join("changes.svg"), &graph)?;
    store::publish(&dir.join("impact.svg"), &engineering(v))?;
    let mut compact = v.clone();
    if let Some(f) = compact["geometry"]["files"].as_object_mut() {
        for f in f.values_mut() {
            if let Some(x) = f["area"].as_object_mut() {
                x.remove("spans");
            }
        }
    }
    let data = compact
        .to_string()
        .replace('<', "\\u003c")
        .replace('>', "\\u003e")
        .replace('&', "\\u0026");
    let page = include_str!("offline.html")
        .replace("<!--PCB-->", &map)
        .replace("<!--JSON-->", &data);
    store::publish(&dir.join("index.html"), &page)?;
    archive::finish(&dir, out, "review.json", v)
}

fn engineering(v: &Value) -> String {
    let mut g = String::new();
    let mut y = 35;
    let title = |g: &mut String, y: i32, s: &str| {
        write!(
            g,
            r##"<text font-size="18" font-weight="600" x="24" y="{y}" fill="#18344a">{}</text>"##,
            esc(s)
        )
        .unwrap()
    };
    title(&mut g, y, "Change impact  /  影响和复验");
    y += 30;
    for c in list(&v["changes"])
        .iter()
        .filter(|r| !matches!(string(&r["domain"]), "performance" | "manufacturing"))
    {
        let key = string(&c["object"]);
        if key.starts_with("via/") || key.starts_with("pad/") {
            continue;
        }
        let text = esc(key);
        let color = if list(&v["issues"])
            .iter()
            .any(|i| i["blocks"] == true && i["object"] == key)
        {
            "#b53448"
        } else {
            "#237067"
        };
        write!(g,r##"<g><text x="24" y="{y}" fill="{color}">{text}</text><text x="350" y="{y}">→ {}</text><text x="545" y="{y}">→ {}</text></g>"##,esc(string(&c["domain"])),crate::job::review::diff::effects(key).join(" · ")).unwrap();
        y += 24;
    }
    title(
        &mut g,
        y + 20,
        "Metrics  /  指标与 BOM　蓝色为基准，绿色为候选，按各行最大绝对值缩放",
    );
    y += 55;
    for c in list(&v["changes"])
        .iter()
        .filter(|c| c["before"].is_number() && c["after"].is_number())
    {
        let (l, r) = (
            c["before"].as_f64().unwrap_or(0.),
            c["after"].as_f64().unwrap_or(0.),
        );
        let scale = 420. / l.abs().max(r.abs()).max(1e-30);
        write!(g,r##"<text x="24" y="{y}">{}</text><rect fill="#466ab0" x="380" y="{}" width="{}" height="6"/><rect fill="#009775" x="380" y="{}" width="{}" height="6"/><text x="830" y="{y}">{l:.8} → {r:.8}</text>"##,esc(string(&c["object"])),y-9,l.abs()*scale,y,r.abs()*scale).unwrap();
        y += 25
    }
    let sets = list(&v["behavior"]["series"]);
    if sets.len() == 2 {
        title(
            &mut g,
            y + 18,
            "AC magnitude (V)  /  声明激励下的电压幅值，横轴为对数频率",
        );
        y += 42;
        let peak = sets
            .iter()
            .flat_map(|s| list(&s["waveform"]))
            .filter_map(|r| r[1].as_f64())
            .fold(1e-30_f64, f64::max);
        let f0 = v["behavior"]["request"]["start"].as_f64().unwrap_or(1.);
        let f1 = v["behavior"]["request"]["stop"].as_f64().unwrap_or(1.);
        for (data, color) in sets.iter().zip(["#466ab0", "#009775"]) {
            let mut path = String::new();
            for row in list(&data["waveform"]) {
                if let (Some(f), Some(m)) = (row[0].as_f64(), row[1].as_f64()) {
                    write!(
                        path,
                        "{:.2},{:.2} ",
                        60. + 1040. * (f / f0).ln() / (f1 / f0).ln(),
                        f64::from(y) + 195. * (1. - m / peak)
                    )
                    .unwrap();
                }
            }
            write!(
                g,
                r#"<polyline fill="none" stroke="{color}" stroke-width="2.4" points="{path}"/>"#
            )
            .unwrap();
        }
        write!(g,r#"<text x="4" y="{y}">{peak:.2}</text><text x="55" y="{}">{f0} Hz</text><text x="1050" y="{}">{f1} Hz</text>"#,y+215,y+215).unwrap();
        y += 245
    }
    format!(
        r##"<svg xmlns="http://www.w3.org/2000/svg" width="1460" height="{y}" viewBox="0 0 1460 {y}" font-family="system-ui" font-size="13" fill="#16334c">{g}</svg>"##
    )
}
pub(super) fn decision(v: &Value) -> String {
    let mut rows = String::new();
    let mut y = 40;
    for (label, entries, color) in [
        ("A", list(&v["provenance"]["a"]), "#466ab0"),
        ("B", list(&v["provenance"]["b"]), "#008366"),
        ("solver", list(&v["regenerated"]), "#aa6500"),
        ("conflict", list(&v["conflicts"]), "#b53448"),
    ] {
        for e in entries {
            let value = if e.get("kind").is_some() {
                e["kind"].to_string()
            } else {
                e["after"].to_string()
            };
            write!(rows,r#"<text x="24" y="{y}" fill="{color}">{label}</text><text x="115" y="{y}">{}</text><text x="570" y="{y}">{}</text>"#,esc(string(&e["path"])),esc(&value.chars().take(80).collect::<String>())).unwrap();
            y += 23;
        }
    }
    format!(
        r##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 {y}" font-family="monospace" font-size="14" fill="#18344a">{rows}</svg>"##
    )
}
