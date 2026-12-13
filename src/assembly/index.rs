//! Deterministic BVH. Parent links allow a rigid edit to refit a single leaf-to-root path.
use super::*;
#[derive(Clone)]
struct Branch {
    bound: Bounds,
    children: Option<(usize, usize)>,
    parent: Option<usize>,
    node: usize,
}
#[derive(Clone, Default)]
pub struct Tree {
    rows: Vec<Branch>,
    leaves: Vec<usize>,
}
impl Tree {
    pub fn build(nodes: &[Node]) -> Self {
        let mut t = Self {
            rows: Vec::with_capacity(2 * nodes.len()),
            leaves: vec![0; nodes.len()],
        };
        let mut ids = (0..nodes.len()).collect::<Vec<_>>();
        t.branch(nodes, &mut ids, None);
        t
    }
    fn branch(&mut self, nodes: &[Node], ids: &mut [usize], parent: Option<usize>) -> usize {
        let bound = ids
            .iter()
            .map(|&k| nodes[k].bounds.grow(nodes[k].tol))
            .reduce(Bounds::join)
            .unwrap();
        let i = self.rows.len();
        self.rows.push(Branch {
            bound,
            children: None,
            parent,
            node: ids[0],
        });
        if ids.len() > 1 {
            let ax = bound.size().max_axis();
            let half = ids.len() / 2;
            ids.select_nth_unstable_by(half, |&l, &r| {
                nodes[l].bounds.mid().a()[ax]
                    .total_cmp(&nodes[r].bounds.mid().a()[ax])
                    .then(l.cmp(&r))
            });
            let (a, b) = ids.split_at_mut(half);
            let l = self.branch(nodes, a, Some(i));
            let r = self.branch(nodes, b, Some(i));
            self.rows[i].children = Some((l, r));
        } else {
            self.leaves[ids[0]] = i
        }
        i
    }
    pub fn refit(&mut self, i: usize, n: &Node) {
        let mut k = self.leaves[i];
        self.rows[k].bound = n.bounds.grow(n.tol);
        while let Some(p) = self.rows[k].parent {
            let (a, b) = self.rows[p].children.unwrap();
            self.rows[p].bound = self.rows[a].bound.join(self.rows[b].bound);
            k = p
        }
    }
    pub fn query(&self, b: Bounds) -> Vec<usize> {
        let mut stack = vec![0];
        let mut result = vec![];
        while let Some(i) = stack.pop() {
            let v = &self.rows[i];
            if !b.hits(v.bound) {
                continue;
            }
            if let Some((l, r)) = v.children {
                stack.push(r);
                stack.push(l)
            } else {
                result.push(v.node)
            }
        }
        result
    }
    pub fn bounds(&self) -> Bounds {
        self.rows[0].bound
    }
}
