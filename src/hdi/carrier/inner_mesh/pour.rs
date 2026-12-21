//! Fill sparse signal layers with grounded, overlapping horizontal strokes.
//! Do not infer continuity from a net name. Each component needs at least
//! two distinct, already routed barrels to the unmodified ground plane.
use super::*;
use scan::Span;
use std::collections::VecDeque;

impl Span {
    fn clearance2(self, p: Pt) -> i64 {
        p.d2(Pt(p.0.clamp(self.x, self.stop), self.y))
    }

    fn edge(self) -> Edge {
        (Pt(self.x, self.y), Pt(self.stop, self.y))
    }
}

struct Band {
    span: Span,
    contacts: Set<Pt>,
}

// Keep the barrel centre inside the stroke with one etch guard, or
// stay clear of the entire land. Splitting at one barrel can unseat
// another contact, so check both fragments against every barrel again.
fn clip(
    rows: Vec<Vec<Span>>,
    holes: &[(Pt, i32)],
    w: i32,
    pitch: i32,
    gap: i32,
    guard: i32,
) -> Option<Vec<Band>> {
    let mut out = vec![];
    let reach = i64::from(w / 2 - guard).pow(2);
    for row in rows {
        let mut todo = row;
        while let Some(s) = todo.pop() {
            let mut contacts = Set::new();
            let obstructed = holes.iter().find_map(|&(p, land)| {
                let d = s.clearance2(p);
                if d <= reach {
                    contacts.insert(p);
                    return None;
                }
                let clear = (land + w + 1) / 2 + gap + guard;
                (d < i64::from(clear).pow(2)).then_some((p.0, clear))
            });
            if let Some((x, r)) = obstructed {
                let left = s.x + (x - r - s.x).div_euclid(pitch) * pitch;
                let right = s.stop - (s.stop - x - r).div_euclid(pitch) * pitch;
                if left > s.x && left < s.stop {
                    todo.push(Span { stop: left, ..s });
                }
                if right < s.stop && right > s.x {
                    todo.push(Span { x: right, ..s });
                }
            } else {
                out.push(Band { span: s, contacts });
                if out.len() > SEGMENTS {
                    return None;
                }
            }
        }
    }
    out.sort_unstable_by_key(|band| (band.span.y, band.span.x));
    Some(out)
}

fn flood(bands: &[Band], pitch: i32) -> (Vec<Edge>, Set<Pt>, usize) {
    // The checked pitch guarantees an overlap even on diagonal neighbours.
    // At two steps the entire free gap is preserved.
    let mut adj = vec![vec![]; bands.len()];
    for (i, a) in bands.iter().enumerate() {
        let a = a.span;
        for (j, b) in bands.iter().enumerate().skip(i + 1) {
            let b = b.span;
            if b.y - a.y > pitch {
                break;
            }
            if a.x <= b.stop + pitch && b.x <= a.stop + pitch {
                adj[i].push(j);
                adj[j].push(i);
            }
        }
    }
    let mut seen = vec![false; bands.len()];
    let mut lines = vec![];
    let mut roots = Set::new();
    let mut components = 0;
    for start in 0..bands.len() {
        if seen[start] {
            continue;
        }
        let mut todo = VecDeque::from([start]);
        seen[start] = true;
        let mut contacts = Set::new();
        let mut island = vec![];
        while let Some(j) = todo.pop_front() {
            contacts.extend(bands[j].contacts.iter().copied());
            island.push(bands[j].span.edge());
            for &k in &adj[j] {
                if !seen[k] {
                    todo.push_back(k);
                    seen[k] = true;
                }
            }
        }
        if contacts.len() >= 2 {
            lines.extend(island);
            roots.extend(contacts);
            components += 1;
        }
    }
    lines.sort_unstable();
    (lines, roots, components)
}

pub(super) fn append(b: &Board, runs: &mut [Run], idx: usize, w: i32, pitch: i32) -> V {
    let ground = &b.d.ground;
    let roots = b
        .barrels(runs)
        .filter(|(k, v)| {
            *k == ground.as_str() && !b.fixed_barrels().iter().any(|(_, p)| p.at == v.at)
        })
        .map(|(_, v)| (v.at, v.land))
        .collect::<Vec<_>>();
    let mut layers = vec![];
    let mut total = 0;
    for l in 2..b.n() {
        if b.d.planes.contains_key(&l) {
            continue;
        }
        let rows = scan::Field::for_width(b, runs, l, w)?
            .pour_rows()
            .ok_or("ground row limit")?;
        let bands =
            clip(rows, &roots, w, pitch, b.d.gap, 2 * b.proc.etch).ok_or("ground clip limit")?;
        let (lines, anchors, components) = flood(&bands, pitch);
        total += lines.len();
        require(
            !lines.is_empty() && total <= 2 * SEGMENTS,
            "ground pour budget or anchors",
        )?;
        let r = &mut runs[idx];
        let start = r.lines.len();
        r.lines.extend(lines.iter().map(|&(a, z)| (a, z, l)));
        r.width_um.extend((start..r.lines.len()).map(|j| (j, w)));
        layers.push(
            json!({"layer":l,"start":start,"count":lines.len(),"components":components,
            "anchors_um":anchors,"append_sha256":hash(&json!(&r.lines[start..]).to_string())}),
        );
    }
    require(!layers.is_empty(), "no inner layers for ground pour")?;
    Ok(Value::Array(layers))
}
