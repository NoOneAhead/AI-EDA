//! Per-layer raster union followed by adaptive block finite volumes.
//! The square lattice is independent of the router. Preserve thin channels.
use super::*;
use sha2::{Digest, Sha256};
use std::rc::Rc;
const VOID: u32 = u32::MAX;
const FREE: u32 = VOID - 1;
#[derive(Clone, Copy)]
pub(super) struct Face {
    pub a: usize,
    pub b: usize,
    pub area: f64,
    pub len: f64,
    pub hole: bool,
}
pub(super) struct Slice {
    pub cells: Vec<(Pt, i32)>,
    faces: Vec<Face>,
    pins: BTreeMap<Pt, usize>,
    raw: usize,
}
#[derive(Default)]
pub(super) struct Store {
    layers: BTreeMap<String, Rc<Slice>>,
    size: usize,
    pub hits: usize,
    pub built: usize,
}
pub(super) struct Mesh {
    pub cells: Vec<(Pt, usize, i32)>,
    pub faces: Vec<Face>,
    pub ports: BTreeMap<String, usize>,
    pub raw: usize,
}
pub(super) fn paint<T: Copy>(buf: &mut [T], nx: usize, h: i32, s: Shape, v: T) {
    let ny = buf.len() / nx;
    let bound = |x: i32, n: usize| (x.div_euclid(h)).clamp(0, n as i32) as usize;
    let a = bound(s.lo.1 - s.radius, ny);
    let z = bound(s.hi.1 + s.radius + h, ny);
    let half = h / 2;
    for j in a..z {
        let y = j as i32 * h + half;
        let dy = (s.lo.1 - y).max(y - s.hi.1).max(0);
        if dy > s.radius {
            continue;
        }
        let (lo, hi) = if s.diagonal == 0 {
            let x = ((i64::from(s.radius).pow(2) - i64::from(dy).pow(2)) as f64).sqrt() as i32;
            (s.lo.0 - x, s.hi.0 + x)
        } else {
            let x = s.ends().0.0 + (y - s.ends().0.1) * s.diagonal;
            (
                (x - 2 * s.radius).max(s.lo.0 - s.radius),
                (x + 2 * s.radius).min(s.hi.0 + s.radius),
            )
        };
        let i = bound(lo - half + h - 1, nx);
        let k = bound(hi - half + h, nx);
        if i >= k {
            continue;
        }
        if s.diagonal == 0 {
            buf[j * nx + i..j * nx + k].fill(v)
        } else {
            for x in i..k {
                if s.touches(Shape::circle(Pt(x as i32 * h + half, y), 0)) {
                    buf[j * nx + x] = v
                }
            }
        }
    }
}
pub(super) fn dims(b: &Board, h: i32) -> Res<(usize, usize)> {
    if !(10..=5000).contains(&h) || h % 2 != 0 {
        return Err(invalid("pitch_um even 10..5000"));
    }
    let (x, y) = (
        ((b.size.0 + h - 1) / h) as usize,
        ((b.size.1 + h - 1) / h) as usize,
    );
    if x * y > 16_000_000 {
        return Err("E_LIMIT raster pixels per layer".into());
    }
    Ok((x, y))
}
fn slice(
    b: &Board,
    shapes: &[Shape],
    contacts: &BTreeMap<Pt, i32>,
    h: i32,
    block: usize,
    t: i32,
    refine: &[Pt],
) -> Res<Slice> {
    let (nx, ny) = dims(b, h)?;
    let mut id = vec![VOID; nx * ny];
    for &s in shapes {
        paint(&mut id, nx, h, s, FREE)
    }
    let raw = id.iter().filter(|&&i| i == FREE).count();
    let mut cells = vec![];
    let mut pins = BTreeMap::new();
    for (&p, &d) in contacts {
        let i = (p.1 / h) as usize * nx + (p.0 / h) as usize;
        if id.get(i) != Some(&FREE) {
            return Err(format!("E_MESH contact {p:?} unresolved, refine pitch_um"));
        }
        let n = cells.len();
        cells.push((p, h));
        pins.insert(p, n);
        id[i] = n as u32;
        // Dirichlet collar at the bore. No sheet cells inside this equipotential.
        if d > 0 {
            let r = d / 2 + h;
            let (ox, oy) = (p.0 / h, p.1 / h);
            for y in (oy - r / h - 1).max(0)..=(oy + r / h + 1).min(ny as i32 - 1) {
                for x in (ox - r / h - 1).max(0)..=(ox + r / h + 1).min(nx as i32 - 1) {
                    let j = y as usize * nx + x as usize;
                    if id[j] == FREE
                        && p.d2(Pt(x * h + h / 2, y * h + h / 2)) <= i64::from(d / 2).pow(2)
                    {
                        id[j] = n as u32
                    }
                }
            }
        }
    }
    let mut k = block;
    while k > 1 {
        for y in (0..ny).step_by(k) {
            for x in (0..nx).step_by(k) {
                if x == 0 || y == 0 || x + k >= nx || y + k >= ny || id[y * nx + x] != FREE {
                    continue;
                }
                let step = k as i32 * h;
                let p = Pt(x as i32 * h + step / 2, y as i32 * h + step / 2);
                if refine
                    .iter()
                    .any(|z| z.d2(p) < i64::from(2 * step + 500).pow(2))
                {
                    continue;
                }
                if !(y..y + k).all(|j| id[j * nx + x..j * nx + x + k].iter().all(|&v| v == FREE)) {
                    continue;
                }
                if (x..x + k).any(|i| id[(y - 1) * nx + i] == VOID || id[(y + k) * nx + i] == VOID)
                    || (y..y + k).any(|j| id[j * nx + x - 1] == VOID || id[j * nx + x + k] == VOID)
                {
                    continue;
                }
                let n = cells.len() as u32;
                cells.push((p, step));
                for j in y..y + k {
                    id[j * nx + x..j * nx + x + k].fill(n)
                }
            }
        }
        k /= 2
    }
    for (j, v) in id.iter_mut().enumerate() {
        if *v == FREE {
            *v = cells.len() as u32;
            cells.push((
                Pt((j % nx) as i32 * h + h / 2, (j / nx) as i32 * h + h / 2),
                h,
            ))
        }
    }
    if cells.len() > 600000 {
        return Err("E_LIMIT sheet unknowns, coarsen broad planes".into());
    }
    let mut faces = vec![];
    for j in 0..id.len() {
        let a = id[j] as usize;
        if a >= cells.len() {
            continue;
        }
        for next in [
            if j % nx + 1 < nx { j + 1 } else { j },
            if j + nx < id.len() { j + nx } else { j },
        ] {
            let c = id[next] as usize;
            if c == a || c >= cells.len() {
                continue;
            }
            faces.push(Face {
                a: a.min(c),
                b: a.max(c),
                len: (cells[a].1 + cells[c].1) as f64 / 2.,
                area: h as f64 * t as f64,
                hole: false,
            })
        }
    }
    // Combine all fine faces sharing the same pair before measuring current density.
    faces.sort_unstable_by_key(|e| (e.a, e.b));
    faces.dedup_by(|x, y| {
        if (x.a, x.b) == (y.a, y.b) {
            y.area += x.area;
            true
        } else {
            false
        }
    });
    Ok(Slice {
        cells,
        faces,
        pins,
        raw,
    })
}
// Keep topology raster finer than narrow traces. Agglomerate only interior volumes.
pub(super) fn pitch(q: &Value) -> Res<i32> {
    let coarse = count(q, "pitch_um", 100, 500)? as i32;
    if !(10..=500).contains(&coarse) || coarse % 2 != 0 {
        return Err(invalid("even pitch_um"));
    }
    if q["adaptive"] == true {
        Ok(((coarse / 6) * 2).max(10))
    } else {
        Ok(coarse)
    }
}
impl Store {
    pub fn mesh(&mut self, d: &Design, n: &str, q: &Value) -> Res<Mesh> {
        let b = &d.board;
        let h = pitch(q)?;
        let block = count(q, "block", if q["adaptive"] == true { 16 } else { 8 }, 32)?;
        if !block.is_power_of_two() {
            return Err(invalid("block power of two"));
        }
        let mut refine = vec![];
        if q.get("refine_um").is_some() {
            for p in list(q, "refine_um", 64)? {
                let coord = |i: usize| {
                    p[i].as_u64()
                        .filter(|&x| x <= 1_000_000)
                        .ok_or("E_QUERY refine coordinate")
                        .map(|v| v as i32)
                };
                refine.push(Pt(coord(0)?, coord(1)?))
            }
        }
        let holes = ir::holes(d, n);
        let mut prev = BTreeMap::new();
        let mut m = Mesh {
            cells: vec![],
            ports: BTreeMap::new(),
            faces: vec![],
            raw: 0,
        };
        for l in 1..=b.stack.count() {
            let shapes = ir::shapes(d, n, l);
            if shapes.is_empty() {
                continue;
            }
            let mut contacts = holes.clone();
            if l == 1 || l == b.stack.count() {
                for &i in &b.nets[n] {
                    if b.pads[i].face != l {
                        continue;
                    }
                    contacts.entry(b.pads[i].at).or_default();
                }
            }
            let t = b.stack.copper[l - 1].thickness;
            let mut sha = Sha256::new();
            sha.update(format!(
                "{n}:{l}:{:?}:{h}:{block}:{t}:{contacts:?}:{refine:?}",
                b.size
            ));
            for s in &shapes {
                for i in [s.lo.0, s.lo.1, s.hi.0, s.hi.1, s.radius, s.diagonal] {
                    sha.update(i.to_le_bytes())
                }
            }
            let key = format!("{:x}", sha.finalize());
            let r = if let Some(r) = self.layers.get(&key) {
                self.hits += 1;
                Rc::clone(r)
            } else {
                let r = Rc::new(slice(b, &shapes, &contacts, h, block, t, &refine)?);
                if self.size + r.cells.len() > 500000 || self.layers.len() > 128 {
                    self.layers.clear();
                    self.size = 0
                }
                self.size += r.cells.len();
                self.layers.insert(key, r.clone());
                self.built += 1;
                r
            };
            let base = m.cells.len();
            if base + r.cells.len() > 650000 {
                return Err("E_LIMIT copper mesh".into());
            }
            m.raw += r.raw;
            m.cells.extend(r.cells.iter().map(|&(p, w)| (p, l, w)));
            m.faces.extend(r.faces.iter().map(|f| Face {
                a: f.a + base,
                b: f.b + base,
                ..*f
            }));
            if l == 1 || l == b.stack.count() {
                for &i in &b.nets[n] {
                    if b.pads[i].face != l {
                        continue;
                    }
                    let p = &b.pads[i];
                    m.ports.insert(p.id.clone(), base + r.pins[&p.at]);
                }
            }
            for (&p, &drill) in &holes {
                let id = base + r.pins[&p];
                if let Some((a, k)) = prev.insert(p, (id, l)) {
                    let wall = pos(q, "plating_um")?;
                    if wall > drill as f64 / 2. {
                        return Err(invalid("plating_um"));
                    }
                    m.faces.push(Face {
                        a,
                        b: id,
                        len: b.stack.distance(k, l) as f64,
                        area: PI * wall * (drill as f64 + wall),
                        hole: true,
                    })
                }
            }
        }
        Ok(m)
    }
}
