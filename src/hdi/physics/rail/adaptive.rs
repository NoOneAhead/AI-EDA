//! Locally refined face conductances for an equipotential annulus model.
//! Nodes are not indexed by rounded physical positions. Via ports already
//! exist in the trace/barrel graph. Each refined block owns its interior.
use super::*;

struct Block {
    n: usize,
    ids: Vec<Option<usize>>,
}
impl Block {
    fn cell(&self, x: usize, y: usize) -> Option<usize> {
        self.ids[y * self.n + x]
    }
    fn edge(&self, u: usize, along_y: bool, high: bool) -> Option<usize> {
        let v = if high { self.n - 1 } else { 0 };
        if along_y {
            self.cell(u, v)
        } else {
            self.cell(v, u)
        }
    }
}

fn join(g: &mut Net, a: Option<usize>, b: Option<usize>, r20: f64, x: usize, y: usize) {
    if let (Some(a), Some(b)) = (a, b)
        && a != b
    {
        g.branches.push(Branch {
            a,
            z: b,
            r20,
            kind: Kind::Sheet,
            cells: vec![x, y],
        });
    }
}

fn boundary(g: &mut Net, a: &Block, b: &Block, along_y: bool, sheet: f64, cells: [usize; 2]) {
    let n = a.n.max(b.n);
    let weight = 0.5 * ((n / a.n) + (n / b.n)) as f64;
    for k in 0..n {
        let left = a.edge(k * a.n / n, along_y, true);
        let right = b.edge(k * b.n / n, along_y, false);
        join(g, left, right, sheet * weight, cells[0], cells[1]);
    }
}

pub(super) fn assemble(
    g: &mut Net,
    b: &Board,
    runs: &[Run],
    r: &Run,
    m: &Mesh,
    l: usize,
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
    // Previous sheets allocate unnamed cell nodes outside the coordinate
    // map. Do not alias them when allocating the next plane of this net.
    let mut next = g.node.len().max(g.mesh_nodes);
    for i in 0..count {
        let x = (i % m.nx) as i32 * h;
        let y = (i / m.nx) as i32 * h;
        let halo = Shape::rect(Pt(x + h / 2, y + h / 2), Pt(3 * h + 2, 3 * h + 2));
        cuts.clear();
        pads.clear();
        cuts.extend(obstacles.iter().copied().filter(|s| s.touches(halo)));
        pads.extend(taps.iter().copied().filter(|(s, _)| s.touches(halo)));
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
                if hit(p, s) {
                    require(id.replace(k).is_none(), "overlapping plane taps")?;
                    bonded.insert(k);
                }
            }
            ids.push(Some(id.unwrap_or_else(|| {
                next += 1;
                next - 1
            })));
        }
        let block = Block { n, ids };
        let t = layer + i;
        for y in 0..n {
            for x in 0..n {
                let a = block.cell(x, y);
                if x > 0 {
                    join(g, a, block.cell(x - 1, y), sheet, t, t);
                }
                if y > 0 {
                    join(g, a, block.cell(x, y - 1), sheet, t, t);
                }
            }
        }
        if i % m.nx != 0 {
            boundary(g, &blocks[i - 1], &block, false, sheet, [t - 1, t]);
        }
        if i >= m.nx {
            boundary(g, &blocks[i - m.nx], &block, true, sheet, [t - m.nx, t]);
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
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn coarse_to_fine_flux_is_conservative() {
        let a = Block {
            n: 1,
            ids: vec![Some(0)],
        };
        let b = Block {
            n: 4,
            ids: (1..=16).map(Some).collect(),
        };
        let mut g = Net::default();
        boundary(&mut g, &a, &b, false, 0.5, [3, 4]);
        let current = g.branches.iter().map(|e| 0.625 / e.r20).sum::<f64>();
        assert!((current - 2.).abs() < 1e-12);
        assert_eq!(
            g.branches.iter().map(|e| e.z).collect::<Vec<_>>(),
            [1, 5, 9, 13]
        );
    }
}
