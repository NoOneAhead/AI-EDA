//! One layer of the copper-only graph. Probe one candidate by replacing
//! exactly one node. Scores are the resistance of a single series path,
//! not the equivalent thermal resistance of the board.
use std::collections::BinaryHeap;
type Queue = BinaryHeap<std::cmp::Reverse<(u64, usize)>>;

pub(in super::super) struct Layer {
    pub sides: Vec<Vec<usize>>,
    edges: Vec<Vec<(usize, f64)>>,
    group: Vec<usize>,
    pub watts: Vec<f64>,
    dist: Vec<f64>,
    touched: Vec<usize>,
}
impl Layer {
    pub fn new(count: usize) -> Self {
        Self {
            sides: vec![vec![]; count],
            edges: vec![vec![]; count],
            group: vec![usize::MAX; count],
            watts: vec![0.; count],
            dist: vec![f64::INFINITY; count],
            touched: Vec::new(),
        }
    }
    pub fn edge(&mut self, i: usize, j: usize, r: f64) {
        self.edges[i].push((j, r));
        self.edges[j].push((i, r));
    }
    pub fn finish(&mut self, power: &[f64]) {
        let mut pending = Vec::new();
        for root in 0..self.group.len() {
            if self.group[root] != usize::MAX {
                continue;
            }
            self.group[root] = root;
            pending.push(root);
            while let Some(i) = pending.pop() {
                self.watts[root] += power.get(i).copied().unwrap_or(0.);
                for &(j, _) in &self.edges[i] {
                    if self.group[j] == usize::MAX {
                        self.group[j] = root;
                        pending.push(j);
                    }
                }
            }
        }
    }
    pub fn pair(&self, a: usize, z: usize) -> [usize; 2] {
        let x = self.group[a];
        let y = self.group[z];
        [x.min(y), x.max(y)]
    }
    pub fn count(&self) -> usize {
        self.sides.len()
    }
    // Tail nodes and appended boundary links exist only inside one trial.
    pub fn extend(&mut self, m: usize) {
        self.edges.resize_with(self.count() + m, Vec::new);
        self.dist.resize(self.count() + m, f64::INFINITY);
    }
    pub fn restore(&mut self) {
        let n = self.count();
        for child in n..self.edges.len() {
            for index in 0..self.edges[child].len() {
                let outside = self.edges[child][index].0;
                if outside < n {
                    debug_assert!(self.edges[outside].last().is_some_and(|x| x.0 >= n));
                    self.edges[outside].pop();
                }
            }
        }
        self.edges.truncate(n);
        self.dist.truncate(n);
    }
    pub fn series(
        &mut self,
        omit: usize,
        from: usize,
        to: usize,
        budget: &mut usize,
    ) -> Option<f64> {
        if from == omit || to == omit {
            return None;
        }
        let mut q = Queue::new();
        self.dist[from] = 0.;
        self.touched.push(from);
        q.push(std::cmp::Reverse((0, from)));
        let mut found = None;
        // Positive f64 costs order exactly by their bit patterns.
        while let Some(std::cmp::Reverse((bits, i))) = q.pop() {
            if *budget == 0 {
                break;
            }
            *budget -= 1;
            let r = f64::from_bits(bits);
            if r > self.dist[i] {
                continue;
            }
            if i == to {
                found = Some(r);
                break;
            }
            for &(j, d) in &self.edges[i] {
                if j == omit || r + d >= self.dist[j] {
                    continue;
                }
                if self.dist[j].is_infinite() {
                    self.touched.push(j)
                }
                self.dist[j] = r + d;
                q.push(std::cmp::Reverse(((r + d).to_bits(), j)));
            }
        }
        for i in self.touched.drain(..) {
            self.dist[i] = f64::INFINITY
        }
        found
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn replacement_removes_parent_and_cannot_link_next_trial() {
        let mut g = Layer::new(5);
        g.edge(0, 1, 0.5);
        g.edge(1, 2, 0.5);
        g.edge(3, 4, 0.5);
        g.finish(&[0., 0.4, 0.]);
        assert_eq!(g.pair(0, 2), [0, 0]);
        assert_eq!(g.pair(4, 0), [0, 3]);
        assert_eq!(g.watts[0], 0.4);
        let mut n = 200;
        assert_eq!(g.series(1, 0, 2, &mut n), None);
        for _ in 0..3 {
            g.extend(2);
            g.edge(0, 5, 1.);
            g.edge(0, 6, 6.);
            g.edge(5, 6, 2.);
            g.edge(6, 4, 3.);
            assert_eq!(g.series(1, 0, 4, &mut n), Some(6.));
            assert_eq!(g.series(1, 4, 0, &mut n), Some(6.));
            assert_eq!(g.series(1, 0, 4, &mut 0), None);
            g.restore();
            assert_eq!(g.series(1, 0, 4, &mut n), None);
        }
    }
}
