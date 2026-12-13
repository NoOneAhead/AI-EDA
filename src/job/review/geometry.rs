//! Nominal artwork in integer micrometres. Convex horizontal sections, no pixel bitmap.
use super::*;
type XY = (i32, i32);
#[derive(Clone, Debug, Ord, PartialOrd, Eq, PartialEq)]
pub(super) struct Shape(pub XY, pub XY, pub i32, pub i32, pub bool);
#[derive(Clone, Debug)]
pub(super) struct Mark {
    pub file: String,
    pub id: String,
    pub net: String,
    pub role: String,
    pub shape: Shape,
}
fn number(v: &Value) -> Res<i32> {
    v.as_i64()
        .filter(|n| n.abs_diff(0) <= 2_000_000)
        .map(|n| n as i32)
        .ok_or_else(|| "E_REVIEW coordinate".into())
}
fn shape(a: XY, b: XY, w: i32, h: i32, rect: bool) -> Res<Shape> {
    check(
        w > 0 && h > 0 && (rect && a == b || !rect && w == h),
        "aperture",
    )?;
    Ok(Shape(a.min(b), a.max(b), w, h, rect))
}
pub(super) fn mark(f: &str, x: &Value) -> Res<Mark> {
    let xy = |i: usize| -> Res<XY> { Ok((number(&x[i])?, number(&x[i + 1])?)) };
    Ok(Mark {
        file: f.into(),
        id: text(&x[0])?.into(),
        net: string(&x[1]).into(),
        role: text(&x[2])?.into(),
        shape: shape(xy(4)?, xy(6)?, number(&x[8])?, number(&x[9])?, x[3] == "R")?,
    })
}
fn mm(s: &str) -> Res<i32> {
    let (a, b) = s.split_once('.').ok_or("E_REVIEW metric")?;
    check(
        b.len() == 3 && b.bytes().all(|x| x.is_ascii_digit()),
        "metric precision",
    )?;
    format!("{a}{b}")
        .parse::<i32>()
        .ok()
        .filter(|x| x.abs_diff(0) <= 2000000)
        .ok_or_else(|| "E_REVIEW dimension".into())
}
fn film(raw: &str, drill: bool) -> Res<Vec<Shape>> {
    let mut out = vec![];
    let mut tools = BTreeMap::new();
    let mut last = None;
    let mut ap = None;
    check(
        if drill {
            raw.starts_with("M48") && raw.contains("METRIC") && raw.trim_end().ends_with("M30")
        } else {
            raw.contains("%FSLAX46Y46*%")
                && raw.contains("%MOMM*%")
                && raw.trim_end().ends_with("M02*")
        },
        "unsupported CAM",
    )?;
    for s in raw.lines().map(|s| s.trim_end_matches('*')) {
        if let Some(tool) = s.strip_prefix("%ADD").and_then(|x| x.strip_suffix("*%")) {
            let (id, ap) = tool.split_once(',').ok_or("E_REVIEW aperture")?;
            let (id, rect) = if let Some(i) = id.strip_suffix('C') {
                (i, false)
            } else {
                (id.strip_suffix('R').ok_or("E_REVIEW aperture shape")?, true)
            };
            let (w, h) = ap.split_once('X').unwrap_or((ap, ap));
            check(
                tools.insert(id, (mm(w)?, mm(h)?, rect)).is_none(),
                "duplicate tool",
            )?;
        } else if let Some(t) = s
            .strip_prefix('T')
            .filter(|_| drill)
            .and_then(|x| x.split_once('C'))
        {
            let d = mm(t.1)?;
            check(
                tools.insert(t.0, (d, d, false)).is_none(),
                "duplicate drill",
            )?;
        } else if let Some(t) = s.strip_prefix(if drill { 'T' } else { 'D' }) {
            ap = Some(*tools.get(t).ok_or("E_REVIEW tool")?);
        } else if s.starts_with('X') || s.starts_with("G00X") || s.starts_with("G01X") {
            let (w, h, rect) = ap.ok_or("E_REVIEW no aperture")?;
            let (xy, op) = if drill {
                if let Some(x) = s.strip_prefix("G00") {
                    (x, "02")
                } else if let Some(x) = s.strip_prefix("G01") {
                    (x, "01")
                } else {
                    (s, "03")
                }
            } else {
                s.split_once('D').ok_or("E_REVIEW mode")?
            };
            let (x, y) = xy
                .strip_prefix('X')
                .and_then(|v| v.split_once('Y'))
                .ok_or("E_REVIEW XY")?;
            let coord = |s: &str| -> Res<i32> {
                if drill {
                    return mm(s);
                }
                let n = s.parse::<i32>().map_err(|_| "E_REVIEW nanometres")?;
                check(n % 1000 == 0 && n.abs_diff(0) <= 2_000_000_000, "precision")?;
                Ok(n / 1000)
            };
            let pt = (coord(x)?, coord(y)?);
            match op {
                "03" => out.push(shape(pt, pt, w, h, rect)?),
                "02" => {}
                "01" => out.push(shape(
                    last.ok_or("E_REVIEW missing start")?,
                    pt,
                    w,
                    h,
                    rect,
                )?),
                _ => return Err("E_REVIEW interpolation".into()),
            }
            last = Some(pt);
        } else {
            check(
                matches!(
                    s,
                    "G01"
                        | "M02"
                        | "M30"
                        | "M48"
                        | "METRIC"
                        | "G05"
                        | "M15"
                        | "M16"
                        | "%"
                        | "%LPD*%"
                        | "%FSLAX46Y46*%"
                        | "%MOMM*%"
                ) || s.starts_with("G04 ")
                    || s.starts_with("%TF.")
                    || s.starts_with(";TYPE="),
                "unsupported CAM command",
            )?;
        }
    }
    Ok(out)
}
pub(super) fn artwork(
    files: &fab::Files,
    ir: &Value,
    warnings: &mut Vec<String>,
) -> Res<Vec<Mark>> {
    let mut out = vec![];
    for (f, raw) in files {
        if !f.ends_with(".drl") && !f.ends_with(".gbr") {
            continue;
        }
        let mut index = BTreeMap::<Shape, Vec<Mark>>::new();
        for x in list(&ir["base"][f]) {
            let m = mark(f, x)?;
            index.entry(m.shape.clone()).or_default().push(m)
        }
        let mut unmapped = 0;
        for geom in film(raw, f.ends_with(".drl"))? {
            let m = index.get_mut(&geom).and_then(Vec::pop).unwrap_or_else(|| {
                unmapped += 1;
                Mark {
                    file: f.clone(),
                    shape: geom,
                    net: "".into(),
                    role: "unmapped".into(),
                    id: String::new(),
                }
            });
            out.push(m)
        }
        if unmapped > 0 || index.values().any(|v| !v.is_empty()) {
            warnings.push(format!(
                "{f}: artwork to unit-net mapping incomplete ({unmapped} unassigned)"
            ));
        }
    }
    check(!out.is_empty() && out.len() <= 500000, "CAM count")?;
    Ok(out)
}
// Interval union on a primitive integer line, direction invariant.
type Key = (i32, i32, i32, i32, i64);
type Lines = BTreeMap<Key, Vec<(i32, i32)>>;
fn segments(r: &Value) -> Res<Lines> {
    let mut groups = Lines::new();
    for (i, z) in list(&r["segments"]).iter().enumerate() {
        let (x, y, u, v, l) = (
            number(&z[0])?,
            number(&z[1])?,
            number(&z[2])?,
            number(&z[3])?,
            number(&z[4])?,
        );
        let w = number(r["widths_um"].get(i).unwrap_or(&r["width_um"]))?;
        check(l > 0 && w > 0 && (x, y) != (u, v), "route dimension")?;
        let (mut a, mut b) = ((u - x).abs(), (v - y).abs());
        while b != 0 {
            (a, b) = (b, a % b);
        }
        if (x, y) > (u, v) {
            a = -a
        }
        let (dx, dy) = ((u - x) / a, (v - y) / a);
        let offset = i64::from(dx) * i64::from(y) - i64::from(dy) * i64::from(x);
        let (start, end) = if dx != 0 { (x, u) } else { (y, v) };
        groups
            .entry((l, w, dx, dy, offset))
            .or_default()
            .push((start.min(end), start.max(end)));
    }
    for g in groups.values_mut() {
        g.sort_unstable();
        let mut result: Vec<(i32, i32)> = vec![];
        for &(x, y) in g.iter() {
            if let Some(end) = result.last_mut().filter(|t| t.1 >= x) {
                end.1 = end.1.max(y)
            } else {
                result.push((x, y))
            }
        }
        *g = result;
    }
    Ok(groups)
}
pub(super) fn routes(p: &mut Project) -> Res<()> {
    for (n, r) in obj(&p.routes["routes"]) {
        let mut parts = vec![];
        let mut total = 0.0;
        for ((l, w, dx, dy, k), lines) in segments(r)? {
            let pt = |t: i32| {
                if dx == 0 {
                    [-k, t as i64]
                } else {
                    [t as i64, (k + i64::from(t) * i64::from(dy)) / i64::from(dx)]
                }
            };
            for (x, y) in lines {
                let ([a, b], [c, d]) = (pt(x), pt(y));
                total += ((c - a) as f64).hypot((d - b) as f64);
                parts.push(json!([a, b, c, d, l, w]));
            }
        }
        let mut vias = list(&r["vias"]).to_vec();
        vias.sort_by_key(Value::to_string);
        for v in &vias {
            let (x, y) = (number(&v[0])?, number(&v[1])?);
            p.rows.insert(format!("via/{n}/{x},{y}"), v.clone());
        }
        p.rows.insert(
            format!("route/{n}"),
            json!({"segments":parts,"vias":vias,"length_um":total,"gap_um":r["gap_um"]}),
        );
    }
    for v in list(&p.routes["zones"])
        .iter()
        .chain(p.routes.get("pour").filter(|z| z.is_object()))
    {
        let key = format!("zone/{}/{}", string(&v["net"]), uint(&v["layer"]));
        let mut x = v.clone();
        for k in ["rects", "strokes"] {
            if let Some(a) = x.get_mut(k).and_then(Value::as_array_mut) {
                a.sort_by_key(Value::to_string);
            }
        }
        p.rows.insert(key, x);
    }
    Ok(())
}
pub(super) fn path(a: &Value, b: &Value) -> Value {
    let mut kept = 0.;
    let mut max_sample = 0.0_f64;
    let mut unmatched = false;
    for x in list(&a["segments"]) {
        let point =
            |r: &Value, i: usize| (r[i].as_f64().unwrap_or(0.), r[i + 1].as_f64().unwrap_or(0.));
        let ((u, v), (s, t)) = (point(x, 0), point(x, 2));
        let (dx, dy) = (s - u, t - v);
        let len = dx.hypot(dy);
        let mut near = [f64::INFINITY; 3];
        for y in list(&b["segments"]).iter().filter(|y| x[4] == y[4]) {
            let ((i, j), (k, l)) = (point(y, 0), point(y, 2));
            if (j - v) * dx == (i - u) * dy && (l - v) * dx == (k - u) * dy && x[5] == y[5] {
                let h = |x: f64, y: f64| ((x - u) * dx + (y - v) * dy) / len;
                kept += (h(k, l).min(len) - h(i, j).max(0.)).max(0.);
            }
            let (m, n) = (k - i, l - j);
            for (z, f) in near.iter_mut().zip([0., 0.5, 1.]) {
                let (a, b) = (u + f * dx - i, v + f * dy - j);
                let r = ((a * m + b * n) / (m * m + n * n)).clamp(0., 1.);
                *z = z.min((a - r * m).hypot(b - r * n));
            }
        }
        for z in near {
            if z.is_finite() {
                max_sample = max_sample.max(z)
            } else {
                unmatched = true
            }
        }
    }
    let length = |x: &Value| x["length_um"].as_f64().unwrap_or(0.);
    json!({"retained_um":kept,"deleted_um":(length(a)-kept).max(0.),"added_um":(length(b)-kept).max(0.),"directed_endpoint_midpoint_max_um":(!unmatched).then_some(max_sample),"vias":[list(&a["vias"]).len(),list(&b["vias"]).len()]})
}

type Span = (f64, f64);
impl Shape {
    fn extents(&self) -> [f64; 4] {
        let Shape((x, y), (u, v), w, h, _) = *self;
        let (r, s) = (w as f64 / 2., h as f64 / 2.);
        [
            x as f64 - r,
            y.min(v) as f64 - s,
            u as f64 + r,
            y.max(v) as f64 + s,
        ]
    }
    // Capsule = segment Minkowski sum disk. Extreme x comes from a cap or a tangent.
    fn slice(&self, z: f64) -> Option<Span> {
        let Shape((x, y), (u, v), w, h, rect) = *self;
        let (x, y, u, v, r) = (x as f64, y as f64, u as f64, v as f64, w as f64 * 0.5);
        if rect {
            return ((z - y).abs() <= h as f64 * 0.5).then_some((x - r, x + r));
        }
        if y == v {
            let d = r * r - (z - y) * (z - y);
            return (d >= 0.).then(|| {
                let a = d.sqrt();
                (x - a, u + a)
            });
        }
        let (mut lo, mut hi) = (f64::INFINITY, f64::NEG_INFINITY);
        for (a, b) in [(x, y), (u, v)] {
            let d = r * r - (z - b) * (z - b);
            if d >= 0. {
                let dx = d.sqrt();
                lo = lo.min(a - dx);
                hi = hi.max(a + dx)
            }
        }
        let (dx, dy) = (u - x, v - y);
        let d = r / dx.hypot(dy);
        for k in [d, -d] {
            let t = (z - y + k * dx) / dy;
            if (0.0..=1.0).contains(&t) {
                let a = x + t * dx + k * dy;
                lo = lo.min(a);
                hi = hi.max(a)
            }
        }
        (lo <= hi).then_some((lo, hi))
    }
}
fn union(rows: &mut Vec<Span>) {
    rows.sort_unstable_by(|a, b| a.0.total_cmp(&b.0));
    let mut n = 0;
    for i in 0..rows.len() {
        let (x, y) = rows[i];
        if n > 0 && rows[n - 1].1 >= x {
            rows[n - 1].1 = rows[n - 1].1.max(y)
        } else {
            rows[n] = (x, y);
            n += 1
        }
    }
    rows.truncate(n)
}
fn widths(a: &[Span], b: &[Span], mut diff: impl FnMut(f64, f64)) -> f64 {
    let mut area = 0.;
    let mut i = 0;
    for &(mut x, y) in a {
        while i < b.len() && b[i].1 <= x {
            i += 1
        }
        let mut j = i;
        while j < b.len() && b[j].0 < y {
            if b[j].0 > x {
                diff(x, b[j].0);
                area += b[j].0 - x
            }
            x = x.max(b[j].1);
            j += 1
        }
        if y > x {
            diff(x, y);
            area += y - x
        }
    }
    area
}
struct Sweep<'a> {
    remaining: Vec<&'a Shape>,
    active: Vec<&'a Shape>,
    mid: Vec<Span>,
    inner: Vec<Span>,
    outer: Vec<Span>,
}
impl<'a> Sweep<'a> {
    fn new(mut a: Vec<&'a Shape>) -> Self {
        a.sort_unstable_by(|a, b| b.extents()[1].total_cmp(&a.extents()[1]));
        Self {
            remaining: a,
            active: vec![],
            mid: vec![],
            inner: vec![],
            outer: vec![],
        }
    }
    fn step(&mut self, [x, y, u, v]: [f64; 4]) {
        while self.remaining.last().is_some_and(|m| m.extents()[1] < v) {
            self.active.push(self.remaining.pop().unwrap())
        }
        self.active.retain(|m| m.extents()[3] > y);
        let add = |s: &mut Vec<Span>, l: f64, r: f64| {
            if l.max(x) < r.min(u) {
                s.push((l.max(x), r.min(u)))
            }
        };
        self.mid.clear();
        self.inner.clear();
        self.outer.clear();
        for m in &self.active {
            let [l, b, r, t] = m.extents();
            if m.4 {
                if b <= y && v <= t {
                    add(&mut self.inner, l, r)
                }
                if b <= (y + v) * 0.5 && t >= (y + v) * 0.5 {
                    add(&mut self.mid, l, r)
                }
                add(&mut self.outer, l, r);
                continue;
            }
            let a = m.slice(y);
            let z = m.slice(v);
            if let Some((l, r)) = m.slice((y + v) * 0.5) {
                add(&mut self.mid, l, r)
            }
            if let (Some((i, j)), Some((k, h))) = (a, z) {
                add(&mut self.inner, i.max(k), j.min(h))
            }
            let mut left = f64::INFINITY;
            let mut right = f64::NEG_INFINITY;
            for (i, j) in [a, z].into_iter().flatten() {
                left = left.min(i);
                right = right.max(j)
            }
            if (y..=v).contains(&(m.0.1 as f64)) {
                left = l
            }
            if (y..=v).contains(&(m.1.1 as f64)) {
                right = r
            }
            add(&mut self.outer, left, right)
        }
        union(&mut self.mid);
        union(&mut self.inner);
        union(&mut self.outer)
    }
}
// Connected components of adjacent, overlapping strip intervals. Nominal screen only.
#[derive(Default)]
struct Components {
    previous: Vec<(Span, usize)>,
    finished: usize,
    smallest: Option<f64>,
}
impl Components {
    fn add(&mut self, row: &[Span]) {
        fn root(p: &mut [usize], mut i: usize) -> usize {
            while p[i] != i {
                p[i] = p[p[i]];
                i = p[i];
            }
            i
        }
        let n = self.previous.len();
        let mut parent: Vec<usize> = (0..n + row.len()).collect();
        for (i, (_, id)) in self.previous.iter().enumerate() {
            parent[i] = *id;
        }
        let mut left = 0;
        for (j, &(x, y)) in row.iter().enumerate() {
            self.smallest = Some(self.smallest.map_or(y - x, |w| w.min(y - x)));
            while left < n && self.previous[left].0.1 < x {
                left += 1
            }
            for (i, item) in self.previous.iter().enumerate().skip(left) {
                if item.0.0 > y {
                    break;
                }
                let a = root(&mut parent, i);
                let b = root(&mut parent, n + j);
                parent[a] = b;
            }
        }
        let mut active = BTreeMap::new();
        self.previous = row
            .iter()
            .enumerate()
            .map(|(i, x)| {
                let id = root(&mut parent, n + i);
                (*x, *active.entry(id).or_insert(i))
            })
            .collect();
        self.finished += (0..n)
            .filter(|&i| parent[i] == i && !active.contains_key(&i))
            .count();
    }
}
fn area(a: Vec<&Shape>, b: Vec<&Shape>, step: f64, roi: [f64; 4], details: bool) -> Res<Value> {
    let mut lo = roi[3];
    let mut hi = roi[1];
    let mut budget = 0.;
    for s in a.iter().chain(&b) {
        let e = s.extents();
        lo = lo.min(e[1]);
        hi = hi.max(e[3]);
        budget += (e[3] - e[1]) / step + 1.;
    }
    check(
        budget < 60_000_000.,
        "geometry work limit, specify ROI or larger step",
    )?;
    lo = lo.max(roi[1]);
    hi = hi.min(roi[3]);
    let mut a = Sweep::new(a);
    let mut b = Sweep::new(b);
    let mut components = [Components::default(), Components::default()];
    let mut old = 0.;
    let mut new = 0.;
    let mut keep = 0.;
    let mut added = 0.;
    let mut removed = 0.;
    let mut uncertainty = 0.;
    let mut bounds = [roi[2], roi[3], roi[0], roi[1]];
    let mut spans = Vec::new();
    let mut count = 0;
    while lo < hi {
        let top = (lo + step).min(hi);
        let h = top - lo;
        for s in [&mut a, &mut b] {
            s.step([roi[0], lo, roi[2], top]);
            uncertainty += h * widths(&s.outer, &s.inner, |_, _| {})
        }
        components[0].add(&a.mid);
        components[1].add(&b.mid);
        let mut record = |add: bool, x: f64, y: f64| {
            count += 1;
            bounds[0] = bounds[0].min(x);
            bounds[1] = bounds[1].min(lo);
            bounds[2] = bounds[2].max(y);
            bounds[3] = bounds[3].max(top);
            if details && spans.len() < 150000 {
                spans.push(json!([add, x, lo, y, top]))
            }
        };
        let da = widths(&a.mid, &b.mid, |x, y| record(false, x, y)) * h;
        let db = widths(&b.mid, &a.mid, |x, y| record(true, x, y)) * h;
        removed += da;
        added += db;
        let area_a = widths(&a.mid, &[], |_, _| {}) * h;
        old += area_a;
        new += area_a - da + db;
        keep += area_a - da;
        lo = top;
    }
    for c in &mut components {
        c.add(&[])
    }
    Ok(
        json!({"sampled_components":[components[0].finished,components[1].finished],"min_horizontal_chord_um":[components[0].smallest,components[1].smallest],"exact_min_neck":"unknown","before_mm2":old/1e6,"after_mm2":new/1e6,"added_mm2":added/1e6,"removed_mm2":removed/1e6,"retained_mm2":keep/1e6,"xor_mm2":(added+removed)/1e6,"abs_error_bound_mm2":uncertainty/1e6+1e-8,"sampled_bounds_um":(count>0).then_some(bounds),"strip_count":count,"spans":spans,"truncated":details&&count>150000}),
    )
}
pub(super) fn region(q: &Value) -> Res<[f64; 4]> {
    if let Some(v) = q.get("region") {
        let mut r = [0.; 4];
        for (i, t) in r.iter_mut().enumerate() {
            *t = number(&v[i])? as f64
        }
        check(r[0] < r[2] && r[1] < r[3], "empty region")?;
        Ok(r)
    } else {
        Ok([-3e6, -3e6, 3e6, 3e6])
    }
}
pub(super) fn visible(m: &Mark, q: &Value, r: [f64; 4]) -> bool {
    let [x, y, u, v] = m.shape.extents();
    x < r[2]
        && u > r[0]
        && y < r[3]
        && v > r[1]
        && q.get("net").is_none_or(|n| *n == m.net)
        && q.get("layer").is_none_or(|n| *n == m.file)
}
pub(super) fn compare(a: &Project, b: &Project, q: &Value) -> Res<Value> {
    if a.marks.is_empty() || b.marks.is_empty() {
        return Ok(Value::Null);
    }
    let roi = region(q)?;
    let step = q["step_um"].as_f64().unwrap_or(5.);
    check((0.25..=100.).contains(&step), "step 0.25..100 um")?;
    let index = |p: &Project| {
        let mut m = BTreeMap::new();
        for x in p.marks.iter().filter(|x| visible(x, q, roi)) {
            m.entry(x.file.clone())
                .or_insert_with(Vec::new)
                .push(x.clone());
        }
        m
    };
    let mut old = index(a);
    let mut new = index(b);
    let mut files = json!({});
    let mut all = true;
    for name in old.keys().chain(new.keys()).cloned().collect::<Names>() {
        let x = old.remove(&name).unwrap_or_default();
        let y = new.remove(&name).unwrap_or_default();
        let shape = |v: &Vec<Mark>| v.iter().map(|m| m.shape.clone()).collect::<BTreeSet<_>>();
        let (sx, sy) = (shape(&x), shape(&y));
        let equal = sx == sy;
        all &= equal;
        let mut nets = Names::new();
        let mut types = Names::new();
        for (v, z) in [(&x, &sy), (&y, &sx)] {
            for m in v.iter().filter(|m| !z.contains(&m.shape)) {
                nets.insert(m.net.clone());
                types.insert(m.role.clone());
            }
        }
        let mut entry = json!({"primitive_count":[x.len(),y.len()],"same_geometry_set":equal,"nets":nets,"roles":types});
        if !equal || q["areas"] == true {
            entry["area"] = area(
                sx.iter().collect(),
                sy.iter().collect(),
                step,
                roi,
                q["op"] == "review_report" || q["spans"] == true,
            )?;
        }
        files[name] = entry;
    }
    check(obj(&files).next().is_some(), "empty layer or region")?;
    Ok(
        json!({"files":files,"same_sets":all,"step_um":step,"scope":"nominal positive image / mask openings before drilling","partial":q.get("net").is_some()||q.get("layer").is_some()||q.get("region").is_some()}),
    )
}
