//! Locally refined face conductances for an equipotential annulus model.
//! Nodes are not indexed by rounded physical positions. Via ports already
//! exist in the trace/barrel graph. Each refined block owns its interior.
use super::super::sheet::row_hits;
use super::*;

struct Block {
    n: usize,
    ids: Vec<Option<usize>>,
    // Only allocated for contact blocks in the opt-in boundary model.
    fractions: Vec<[f64; 4]>,
}

// Relative center is twice (land-cell center minus land center) in um.
// Return the free fraction of the center-to-center line ending at a disk.
// A point inside the same disk is never connected to a distinct unknown.
fn face_distances(Pt(x, y): Pt, diameter: i32, step: i32) -> [f64; 4] {
    let fraction = |along: i32, across: i32| {
        let next = i64::from(along + 2 * step);
        let reach_sq = i64::from(diameter).pow(2) - i64::from(across).pow(2);
        let gap_sq = next.pow(2) - reach_sq;
        if next <= 0 || gap_sq <= 0 {
            return 0.;
        }
        // Rationalize the root difference at a nearly tangent interface.
        gap_sq as f64 / ((next as f64 + (reach_sq as f64).sqrt()) * f64::from(2 * step))
    };
    [
        fraction(-x, y),
        fraction(x, y),
        fraction(-y, x),
        fraction(y, x),
    ]
}
// Both ends can miss a small circular cap that cuts the link between them.
// Work in doubled integer coordinates, and include exact tangencies. A contact
// block has a whole coarse-cell halo, so an intersecting link is fine/fine.
fn unresolved_chord(Pt(x, y): Pt, diameter: i32, step: i32) -> bool {
    let cut = |along: i32, across: i32| {
        let span = i64::from(2 * step);
        let s = i64::from(along);
        let chord = i64::from(diameter).pow(2) - i64::from(across).pow(2);
        -span < s && s < 0 && chord >= 0 && chord < s.pow(2) && chord < (s + span).pow(2)
    };
    cut(x, y) || cut(y, x)
}

impl Block {
    fn edge(&self, u: usize, along_y: bool, high: bool) -> usize {
        let v = if high { self.n - 1 } else { 0 };
        if along_y {
            v * self.n + u
        } else {
            u * self.n + v
        }
    }
    fn fraction(&self, slot: usize, direction: usize) -> f64 {
        self.fractions.get(slot).map_or(1., |f| f[direction])
    }
}

struct Link<'a>(&'a Block, usize);
fn join(
    g: &mut Net,
    src: Link<'_>,
    dst: Link<'_>,
    along_y: bool,
    r20: f64,
    cells: [usize; 2],
) -> Res<()> {
    let (Some(a), Some(z)) = (src.0.ids[src.1], dst.0.ids[dst.1]) else {
        return Ok(());
    };
    if a == z {
        return Ok(());
    }
    let axis = 2 * usize::from(along_y);
    let from = src.0.fraction(src.1, axis + 1);
    let to = dst.0.fraction(dst.1, axis);
    let scale = from.min(to);
    require(
        scale.is_finite()
            && scale > 0.
            && (from == 1. || to == 1.)
            && (scale == 1. || src.0.n == dst.0.n),
        "unresolved or adjacent circular contacts",
    )?;
    let (a, z) = if cells[0] == cells[1] { (z, a) } else { (a, z) };
    g.branches.push(Branch {
        a,
        z,
        r20: r20 * scale,
        kind: Kind::Sheet,
        cells: cells.to_vec(),
    });
    Ok(())
}

fn boundary(
    g: &mut Net,
    a: &Block,
    b: &Block,
    along_y: bool,
    sheet: f64,
    cells: [usize; 2],
) -> Res<()> {
    let n = a.n.max(b.n);
    let weight = 0.5 * ((n / a.n) + (n / b.n)) as f64;
    for k in 0..n {
        let left = a.edge(k * a.n / n, along_y, true);
        let right = b.edge(k * b.n / n, along_y, false);
        join(
            g,
            Link(a, left),
            Link(b, right),
            along_y,
            sheet * weight,
            cells,
        )?;
    }
    Ok(())
}

pub(super) fn assemble(
    g: &mut Net,
    b: &Board,
    runs: &[Run],
    r: &Run,
    m: &Mesh,
    l: usize,
    circular: bool,
) -> Res<()> {
    let count = m.nx * m.ny;
    let layer = (l - 1) * count;
    let sheet = 0.01724 / f64::from(b.d.copper[l - 1]);
    let factor = m.refine;
    let h = m.pitch;
    let mut obstacles = vec![];
    let mut taps = vec![];
    let mut bonded = Set::new();
    for (net, v) in b.barrels(runs).filter(|(_, v)| v.layers().contains(&l)) {
        if net == r.net {
            require(v.pad(l) > v.tool, "missing plane annulus")?;
            let id = g.id((v.at, l));
            taps.push((Shape::circle(v.at, v.pad(l)), id));
        } else {
            obstacles.push(Shape::circle(v.at, v.anti));
        }
    }
    obstacles.extend(b.holes.iter().map(|&(at, t)| Shape::circle(at, t + 500)));
    require(
        count * (obstacles.len() + taps.len()) <= 50_000_000,
        "DC obstacle budget",
    )?;
    let mut blocks: Vec<Block> = Vec::with_capacity(count);
    let mut refined = 0;
    let mut tests = 0;
    let mut cuts = vec![];
    let mut pads = vec![];
    let mut cut_hits = row_hits(&obstacles, |s| s);
    let mut pad_hits = row_hits(&taps, |(s, _)| s);
    // Previous sheets allocate unnamed cell nodes outside the coordinate
    // map. Do not alias them when allocating the next plane of this net.
    let mut next = g.node.len().max(g.mesh_nodes);
    for i in 0..count {
        let x = (i % m.nx) as i32 * h;
        let y = (i / m.nx) as i32 * h;
        let halo = Shape::rect(Pt(x + h / 2, y + h / 2), Pt(3 * h + 2, 3 * h + 2));
        cut_hits(halo, &mut cuts);
        pad_hits(halo, &mut pads);
        let n = if !cuts.is_empty()
            || !pads.is_empty()
            || !halo.inside(b.d.size, b.d.rules.copper_edge())
        {
            refined += 1;
            factor
        } else {
            1
        };
        tests += n * n;
        require(tests <= 180000, "DC refined mesh budget")?;
        let mut ids = Vec::with_capacity(n * n);
        let mut fractions = if circular && !pads.is_empty() {
            vec![[1.; 4]; n * n]
        } else {
            vec![]
        };
        let step = h / n as i32;
        // Exact centres in half micrometres. Circular void and pad predicates
        // compare squared lengths in the same doubled coordinate system.
        let hit = |p: Pt, s: Shape| p.d2(s.lo.plus(s.lo)) <= i64::from(2 * s.radius).pow(2);
        for j in 0..n * n {
            let p = Pt(
                2 * x + (2 * (j % n) as i32 + 1) * step,
                2 * y + (2 * (j / n) as i32 + 1) * step,
            );
            let inset = 2 * b.d.rules.copper_edge();
            if p.0 < inset
                || p.1 < inset
                || p.0 > 2 * b.d.size.0 - inset
                || p.1 > 2 * b.d.size.1 - inset
                || cuts.iter().any(|s| hit(p, *s))
            {
                ids.push(None);
                continue;
            }
            let mut id = None;
            for &(s, k) in &pads {
                if circular {
                    require(
                        !unresolved_chord(p.minus(s.lo.plus(s.lo)), 2 * s.radius, step),
                        "unresolved refined plane contact",
                    )?;
                }
                if hit(p, s) {
                    require(id.replace(k).is_none(), "overlapping plane taps")?;
                    bonded.insert(k);
                    if circular {
                        *fractions.get_mut(j).ok_or("missing contact fractions")? =
                            face_distances(p.minus(s.lo.plus(s.lo)), 2 * s.radius, step);
                    }
                }
            }
            ids.push(Some(id.unwrap_or_else(|| {
                next += 1;
                next - 1
            })));
        }
        let block = Block { n, ids, fractions };
        let t = layer + i;
        for y in 0..n {
            for x in 0..n {
                let a = y * n + x;
                if x > 0 {
                    join(
                        g,
                        Link(&block, a - 1),
                        Link(&block, a),
                        false,
                        sheet,
                        [t, t],
                    )?;
                }
                if y > 0 {
                    join(g, Link(&block, a - n), Link(&block, a), true, sheet, [t, t])?;
                }
            }
        }
        if i % m.nx != 0 {
            boundary(g, &blocks[i - 1], &block, false, sheet, [t - 1, t])?;
        }
        if i >= m.nx {
            boundary(g, &blocks[i - m.nx], &block, true, sheet, [t - m.nx, t])?;
        }
        blocks.push(block);
    }
    require(
        !taps.is_empty() && taps.iter().all(|(_, id)| bonded.contains(id)),
        "unresolved refined plane contact",
    )?;
    g.mesh_nodes = next;
    g.plane = Some(
        json!({"layer":l,"refined_blocks":refined,"blocks":count,"centres":tests,
        "minimum_pitch_um":h/factor as i32,"bonded":bonded.len(),"scope":"2D sheets; ideal equipotential via land; coarse-fine two-point flux, no contact or boundary calibration"}),
    );
    if circular {
        let info = g.plane.as_mut().ok_or("missing sheet evidence")?;
        info["tap_model"] = json!("line_circle_intersection");
        info["boundary_limit"] =
            json!("ideal land. Stair-step cutouts and coarse-fine flux remain uncalibrated.");
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn circular_link_treats_skim_and_ends_separately() {
        assert!(unresolved_chord(Pt(-100, 700), 704, 100));
        assert!(unresolved_chord(Pt(-700, -100), 704, 100));
        assert!(unresolved_chord(Pt(-100, 704), 704, 100));
        assert!(!unresolved_chord(Pt(-100, 706), 704, 100));
        assert!(!unresolved_chord(Pt(-100, 700), 740, 100));
        assert!(!unresolved_chord(Pt(-100, 700), 704, 50));
        for (p, direction) in [
            (Pt(-600, 0), 0),
            (Pt(600, 0), 1),
            (Pt(0, -600), 2),
            (Pt(0, 600), 3),
        ] {
            let d = face_distances(p, 740, 100);
            assert!((d[direction] - 0.3).abs() < 1e-14);
            assert_eq!(d[direction ^ 1], 0.);
        }
        assert_eq!(face_distances(Pt(740, 0), 740, 100)[1], 1.);
    }

    #[test]
    fn coarse_to_fine_flux_is_conservative() {
        let a = Block {
            n: 1,
            ids: vec![Some(0)],
            fractions: vec![],
        };
        let b = Block {
            n: 4,
            ids: (1..=16).map(Some).collect(),
            fractions: vec![],
        };
        let mut g = Net::default();
        boundary(&mut g, &a, &b, false, 0.5, [3, 4]).unwrap();
        let current = g.branches.iter().map(|e| 0.625 / e.r20).sum::<f64>();
        assert!((current - 2.).abs() < 1e-12);
        assert_eq!(
            g.branches.iter().map(|e| e.z).collect::<Vec<_>>(),
            [1, 5, 9, 13]
        );
    }
}
