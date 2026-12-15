//! No scripts, external fonts, imports or active URLs. All placed text uses
//! a fixed advance and bounded line boxes in page-space coordinates.
use super::*;
use layout::*;
use std::fmt::Write as _;

const INK: &str = "#18364b";
const FAINT: &str = "#4e6475";
const GREEN: &str = "#146752";
const BLUE: &str = "#0e609c";
const RED: &str = "#a42d25";
const MUTED: &str = "#6a7382";
const BG: &str = "#f3f6f7";
const WHITE: &str = "#ffffff";

fn esc(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&apos;")
}
#[test]
fn no_active_markup_from_pin_names() {
    assert_eq!(
        esc("<script>'\"&</script>"),
        "&lt;script&gt;&apos;&quot;&amp;&lt;/script&gt;"
    );
    let mut c = Canvas(String::new());
    assert!(
        c.text([1, 200], (14, INK, false), "net", "end", "wide")
            .is_err()
    );
    assert!(
        c.text(
            [WIDTH - 3, HEIGHT - 2],
            (14, INK, false),
            "net",
            "start",
            "x"
        )
        .is_err()
    );
}
struct Canvas(String);
impl Canvas {
    fn rect(&mut self, x: usize, y: usize, w: usize, h: usize, r: usize, fill: &str) {
        let _ = write!(
            self.0,
            "<rect x='{x}' y='{y}' width='{w}' height='{h}' rx='{r}' fill='{fill}'/>"
        );
    }
    fn line(&mut self, x: usize, y: usize, z: usize, t: usize, c: &str) {
        let _ = write!(
            self.0,
            "<line x1='{x}' y1='{y}' x2='{z}' y2='{t}' stroke='{c}' stroke-width='2'/>"
        );
    }
    fn text(
        &mut self,
        at: [usize; 2],
        style: (usize, &str, bool),
        class: &str,
        anchor: &str,
        s: &str,
    ) -> Res<()> {
        let [x, y] = at;
        let (font, color, bold) = style;
        let advance = (font * 3 + 2) / 5;
        let w = s.chars().map(units).sum::<usize>() * advance;
        let left = match anchor {
            "end" => w,
            "middle" => w / 2,
            _ => 0,
        };
        require(
            w > 0
                && x >= left + 3
                && x + w - left <= WIDTH - 3
                && y >= font
                && y + font / 3 < HEIGHT,
            "text outside page",
        )?;
        let weight = if bold { 700 } else { 400 };
        let value = esc(s);
        let _ = write!(
            self.0,
            "<text class='{class}' x='{x}' y='{y}' fill='{color}' text-anchor='{anchor}' font-size='{font}' font-weight='{weight}' textLength='{w}' lengthAdjust='spacingAndGlyphs'>{value}</text>"
        );
        Ok(())
    }
    fn wrap(
        &mut self,
        at: [usize; 2],
        style: (usize, &str, bool),
        class: &str,
        anchor: &str,
        lines: &[String],
    ) -> Res<()> {
        let [x, y] = at;
        let start = y - (lines.len() - 1) * LINE / 2 + 5;
        for (i, s) in lines.iter().enumerate() {
            self.text([x, start + LINE * i], style, class, anchor, s)?;
        }
        Ok(())
    }

    fn port(
        &mut self,
        b: &Board,
        ev: &Evidence,
        s: &Slot,
        pos: [usize; 2],
        right: bool,
    ) -> Res<()> {
        let [x, y] = pos;
        let pin = &b.pins[s.ix];
        let (color, back) = if ev.open.contains(&pin.net) {
            (RED, "#ffebe7")
        } else {
            match s.kind {
                "NC" => (MUTED, "#edf0f2"),
                "RAIL" => (BLUE, "#e1effa"),
                "RETURN" => (GREEN, "#e0f4ea"),
                _ => (INK, "#eaf0f4"),
            }
        };
        let at = |z| x + if right { BLOCK - z } else { z };
        let inside = if right { "end" } else { "start" };
        let outside = if right { "start" } else { "end" };
        self.0.push_str(if right {
            "<g class='pin right'>"
        } else {
            "<g class='pin left'>"
        });
        let hh = 11 + (s.net.len() - 1) * LINE / 2;
        self.rect(
            at(if right { 199 } else { 9 }),
            y - hh,
            190,
            2 * hh + 1,
            5,
            back,
        );
        self.wrap([at(193), y], (13, color, true), "net", outside, &s.net)?;
        self.line(at(200), y + 5, at(268), y + 5, color);
        if s.kind == "NC" {
            self.line(at(207), y, at(217), y + 10, color);
            self.line(at(207), y + 10, at(217), y, color);
        } else {
            let dir = match pin.role.as_str() {
                "input" | "power" => 1,
                "output" | "source" => -1,
                _ => 0,
            };
            if dir != 0 {
                let point = if dir > 0 { 253 } else { 220 };
                let base = if dir > 0 { 246 } else { 227 };
                self.line(at(base), y + 1, at(point), y + 5, color);
                self.line(at(base), y + 9, at(point), y + 5, color);
            }
        }
        let _ = write!(
            self.0,
            "<circle cx='{}' cy='{}' r='3' fill='{color}'/>",
            at(268),
            y + 5
        );
        self.text(
            [at(234), y - 3],
            (10, color, false),
            "role",
            "middle",
            &pin.role,
        )?;
        self.wrap([at(274), y], (12, color, true), "number", inside, &s.suffix)?;
        self.wrap(
            [at(320), y],
            (13, INK, false),
            "function",
            inside,
            &s.function,
        )?;
        self.0.push_str("</g>");
        Ok(())
    }

    fn symbol(&mut self, b: &Board, ev: &Evidence, s: &Symbol) -> Res<()> {
        let (x, y) = (s.x, s.y);
        require(
            x + BLOCK <= WIDTH - LEFT && y >= TOP && y + s.height <= BOTTOM,
            "symbol outside page",
        )?;
        let p = &b.d.parts[s.owner];
        let marked = s.rows.iter().any(|r| {
            [Some(&r.left), r.right.as_ref()]
                .into_iter()
                .flatten()
                .any(|slot| ev.open.contains(&b.pins[slot.ix].net))
        });
        let accent = if marked { RED } else { GREEN };
        self.0.push_str("<g class='symbol'>");
        self.rect(x, y, BLOCK, s.height, 7, WHITE);
        self.rect(x, y, BLOCK, s.head, 7, "#dce7eb");
        self.rect(x, y, 6, s.head, 3, accent);
        self.wrap(
            [x + 18, y + s.head / 2],
            (16, INK, true),
            "part",
            "start",
            &label(&p.id, 24)?,
        )?;
        self.wrap(
            [x + 270, y + s.head / 2],
            (14, FAINT, false),
            "mpn",
            "start",
            &label(&p.mpn, 58)?,
        )?;
        self.text(
            [x + BLOCK - 14, y + s.head / 2 + 4],
            (12, accent, true),
            "slice",
            "end",
            &format!("{} / {}", s.start, s.count),
        )?;
        let mut top = y + s.head + 5;
        self.rect(
            x + 268,
            top,
            BLOCK - 536,
            s.height - s.head - 10,
            4,
            "#f4f7fa",
        );
        for row in &s.rows {
            let center = top + row.height / 2;
            self.port(b, ev, &row.left, [x, center], false)?;
            if let Some(pin) = &row.right {
                self.port(b, ev, pin, [x, center], true)?;
                if let Some(g) = &s.glyph {
                    self.glyph(g, x + BLOCK / 2, center)?;
                }
            }
            top += row.height;
        }
        self.line(x + 268, y + s.head + 5, x + 268, top, "#aec2ca");
        self.line(
            x + BLOCK - 268,
            y + s.head + 5,
            x + BLOCK - 268,
            top,
            "#aec2ca",
        );
        self.0.push_str("</g>");
        Ok(())
    }
    fn glyph(&mut self, g: &symbols::Glyph, x: usize, y: usize) -> Res<()> {
        let v = y + 7;
        self.text([x, y - 4], (12, GREEN, true), "value", "middle", &g.text)?;
        match g.kind {
            "c_f" => {
                self.line(x - 66, v, x - 5, v, INK);
                self.line(x + 5, v, x + 66, v, INK);
                for c in [x - 5, x + 5] {
                    self.line(c, v - 7, c, v + 7, INK);
                }
            }
            "r_ohm" => {
                self.line(x - 66, v, x - 28, v, INK);
                self.line(x + 28, v, x + 66, v, INK);
                self.rect(x - 30, v - 5, 60, 10, 0, INK);
                self.rect(x - 28, v - 3, 56, 6, 0, WHITE);
            }
            "l_h" => {
                self.line(x - 66, v, x - 24, v, INK);
                self.line(x + 24, v, x + 66, v, INK);
                for c in [x - 24, x - 12, x, x + 12] {
                    let _ = write!(
                        self.0,
                        "<path d='M {c} {v} a 6 6 0 0 1 12 0' fill='none' stroke='{INK}' stroke-width='2'/>"
                    );
                }
            }
            _ => return Err("E_SHEET unknown passive symbol".into()),
        }
        Ok(())
    }

    fn chain(&mut self, c: &channel::Channel, ev: &Evidence) -> Res<()> {
        let y = 257;
        let ret = 398;
        self.rect(LEFT, TOP, WIDTH - 2 * LEFT, 280, 10, WHITE);
        self.text(
            [78, 181],
            (15, GREEN, true),
            "topology",
            "start",
            "PASSIVE CHAIN   /   NAMED NETS",
        )?;
        self.text(
            [WIDTH - 78, 181],
            (13, if c.unknown.is_empty() { FAINT } else { RED }, true),
            "unknown",
            "end",
            &format!(
                "{} UNMODELLED TAPS    /    LOGICAL CONNECTIVITY ONLY",
                c.unknown.len()
            ),
        )?;
        self.line(106, ret, WIDTH - 106, ret, GREEN);
        for (i, x) in [(0, 160), (1, WIDTH - 160)] {
            self.text([x, y - 23], (12, INK, true), "end", "middle", &c.ends[i])?;
            self.text(
                [x, ret - 16],
                (12, GREEN, true),
                "return",
                "middle",
                &c.returns[i],
            )?;
            self.rect(x - 4, y - 4, 8, 8, 2, INK);
            self.rect(x - 4, ret - 4, 8, 8, 2, GREEN);
        }
        let span = WIDTH - 320;
        let n = c.nets.len();
        for (i, k) in c.nets.iter().enumerate() {
            let start = 160 + i * span / n;
            let end = 160 + (i + 1) * span / n;
            let mid = (start + end) / 2;
            let color = if ev.open.contains(k) { RED } else { BLUE };
            self.line(
                start + usize::from(i > 0) * 66,
                y,
                end - usize::from(i + 1 < n) * 66,
                y,
                color,
            );
            self.text([mid, y - 14], (13, color, true), "node", "middle", k)?;
            if let Some(id) = c.series.get(i) {
                self.text([end, y - 39], (12, INK, true), "series", "middle", id)?;
                self.glyph(c.symbol(id), end, y - 7)?;
            }
            let loads = &c.loads[k];
            for (j, id) in loads.iter().enumerate() {
                let x = if loads.len() == 1 {
                    mid
                } else {
                    mid + j * 156 - 78
                };
                let g = c.symbol(id);
                let _ = write!(self.0, "<circle cx='{x}' cy='{y}' r='5' fill='{color}'/>");
                self.line(x, y, x, y + 30, color);
                self.line(x, y + 70, x, ret, GREEN);
                if g.kind == "c_f" {
                    self.line(x, y + 30, x, y + 46, INK);
                    self.line(x, y + 54, x, y + 70, INK);
                    for h in [46, 54] {
                        self.line(x - 15, y + h, x + 15, y + h, INK);
                    }
                } else if g.kind == "l_h" {
                    // Keep the same four half turns as in the horizontal glyph.
                    for h in [30, 40, 50, 60] {
                        let top = y + h;
                        let _ = write!(
                            self.0,
                            "<path d='M {x} {top} a 5 5 0 0 1 0 10' fill='none' stroke='{INK}' stroke-width='2'/>"
                        );
                    }
                } else {
                    self.rect(x - 6, y + 30, 12, 40, 0, INK);
                    self.rect(x - 4, y + 32, 8, 36, 0, WHITE);
                }
                require(
                    id.len() <= 16 && g.text.len() <= 16,
                    "branch label use full sheet",
                )?;
                self.text([x + 21, y + 47], (11, INK, true), "shunt", "start", id)?;
                self.text(
                    [x + 21, y + 68],
                    (11, GREEN, false),
                    "nominal",
                    "start",
                    &g.text,
                )?;
                self.rect(x - 3, ret - 3, 6, 6, 2, GREEN);
            }
        }
        Ok(())
    }
}
pub(super) fn page(plan: &Plan, ev: &Evidence, b: &Board, i: usize) -> Res<String> {
    let mut c = Canvas(format!(
        "<svg xmlns='http://www.w3.org/2000/svg' width='{WIDTH}' height='{HEIGHT}' viewBox='0 0 {WIDTH} {HEIGHT}' font-family='Consolas, DejaVu Sans Mono, monospace' xml:space='preserve'>"
    ));
    c.rect(0, 0, WIDTH, HEIGHT, 0, BG);
    c.rect(0, 0, WIDTH, 116, 0, INK);
    c.rect(LEFT, 30, 6, 54, 3, "#73d9a8");
    c.text(
        [LEFT + 20, 52],
        (23, WHITE, true),
        "title",
        "start",
        "AI-EDA   SCHEMATIC",
    )?;
    c.text(
        [LEFT + 20, 84],
        (14, "#b9dbe8", false),
        "coverage",
        "start",
        &plan.label,
    )?;
    c.text(
        [WIDTH / 2, 53],
        (17, WHITE, true),
        "counts",
        "middle",
        &format!(
            "{} PARTS   {} PINS   {} NETS   {} NC",
            plan.parts.len(),
            plan.pins.len(),
            plan.nets.len(),
            plan.nc.len()
        ),
    )?;
    let state = if ev.held { "HOLD" } else { "REVIEW" };
    c.text(
        [WIDTH / 2, 84],
        (14, if ev.held { "#ffbfad" } else { "#9ce3bd" }, false),
        "status",
        "middle",
        &format!(
            "{state}    {}    {} FLAGGED",
            ev.status.to_ascii_uppercase().replace('_', " "),
            ev.open.len()
        ),
    )?;
    c.text(
        [WIDTH - LEFT, 54],
        (24, WHITE, true),
        "page",
        "end",
        &format!("{:03} / {:03}", i + 1, plan.pages.len()),
    )?;
    c.text(
        [WIDTH - LEFT, 84],
        (14, "#b9dbe8", false),
        "board",
        "end",
        &format!("PCB  {}", &b.key[..16]),
    )?;
    for block in &plan.pages[i] {
        c.symbol(b, ev, block)?;
    }
    if i == 0
        && let Some(channel) = &plan.channel
    {
        c.chain(channel, ev)?;
    }
    c.line(LEFT, 1350, WIDTH - LEFT, 1350, "#d0dbe0");
    for (x, s, color) in [
        (LEFT, "SIGNAL", INK),
        (215, "POWER", BLUE),
        (370, "GROUND", GREEN),
        (550, "NC / X", MUTED),
        (745, "OPEN OR LENGTH", RED),
    ] {
        c.rect(x, 1374, 14, 14, 3, color);
        c.text([x + 25, 1386], (14, color, true), "legend", "start", s)?;
    }
    c.text(
        [WIDTH - LEFT, 1386],
        (14, FAINT, false),
        "note",
        "end",
        "Matching net names connect across sheets. Geometry and pin review only.",
    )?;
    c.0.push_str("</svg>\n");
    Ok(c.0)
}
