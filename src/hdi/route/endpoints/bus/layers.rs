//! Layer assignment for an internally generated board, before routing.
//! An explicit solve request keeps its complete plane and control map.
use super::*;

impl Deck {
    pub(in crate::hdi) fn control_layer(&self) -> Res<usize> {
        let groups = self
            .coupled
            .iter()
            .filter(|p| {
                self.pairs
                    .iter()
                    .any(|(x, y, _)| p.nets.contains(x) || p.nets.contains(y))
            })
            .count();
        let n = self.copper.len();
        let inner = (2..n).filter(|l| !self.planes.contains_key(l));
        let available = inner.clone().count();
        let ground = |l| self.planes.get(&l) == Some(&self.ground);
        // One inner routing layer per matched group leaves no room for
        // control traffic. Keep both outer-face returns, every specified
        // reference and all supply planes. Do not change a populated deck.
        if n >= 6
            && groups > 0
            && available == groups
            && ground(2)
            && ground(n - 1)
            && self.locked.is_empty()
            && self.probes.is_empty()
            && let Some(l) = (3..n - 1)
                .filter(|&l| ground(l) && self.coupled.iter().all(|p| p.reference != l))
                .max_by_key(|&l| (l.min(n + 1 - l), Reverse(l)))
        {
            return Ok(l);
        }
        if groups > 0 && available <= groups && !self.planes.contains_key(&n) {
            return Ok(n);
        }
        inner
            .min_by_key(|&l| {
                self.coupled
                    .iter()
                    .map(|p| l.abs_diff(p.reference))
                    .sum::<usize>()
            })
            .ok_or_else(|| "E_BUS no control layer".to_string())
    }
}
