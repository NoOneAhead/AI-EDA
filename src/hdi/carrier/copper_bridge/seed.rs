//! Optional bounded seed enumeration for connected copper. Geometry and
//! the exact route candidate are rechecked by the ordinary bridge screen.
use super::*;

const CAP: usize = 256;
const WORDS: usize = CAP / 64;
type Mask = [u64; WORDS];
fn set(mask: &mut Mask, i: usize) {
    mask[i / 64] |= 1_u64 << (i % 64);
}
fn blocked(mask: &Mask, i: usize) -> bool {
    mask[i / 64] & (1_u64 << (i % 64)) != 0
}
fn merge(mask: &mut Mask, other: &Mask) {
    for (a, b) in mask.iter_mut().zip(other) {
        *a |= *b;
    }
}

impl Search<'_> {
    pub(super) fn seeded(&self, mut pool: Vec<Link>, target: f64) -> (Vec<Link>, Value) {
        pool.sort_by(|a, b| {
            b.length
                .cmp(&a.length)
                .then(a.names.cmp(&b.names))
                .then(a.points.cmp(&b.points))
        });
        let truncated = pool.len() > CAP;
        pool.truncate(CAP);
        let mut conflict = vec![[0u64; WORDS]; pool.len()];
        let mut estimate = vec![];
        for (i, p) in pool.iter().enumerate() {
            estimate.push(self.estimate(p));
            for (j, q) in pool[..=i].iter().enumerate() {
                if p.pair.iter().any(|k| q.pair.contains(k))
                    || !separated(&p.points, &q.points, self.width, self.margin)
                {
                    set(&mut conflict[i], j);
                    set(&mut conflict[j], i);
                }
            }
        }
        let mut attempts = 0;
        let mut best = (target, 0_usize, 0_i32, Vec::new());
        for i in 0..pool.len() {
            for j in 0..=i {
                if i != j && blocked(&conflict[i], j) {
                    continue;
                }
                attempts += 1;
                let mut selected = if i == j { vec![i] } else { vec![i, j] };
                let mut total = selected.iter().map(|&k| estimate[k]).sum::<f64>();
                let mut ban = conflict[i];
                merge(&mut ban, &conflict[j]);
                for k in 0..pool.len() {
                    if total >= target || selected.len() >= MAX_USED {
                        break;
                    }
                    if blocked(&ban, k)
                        || (target - total - estimate[k]).abs() >= (target - total).abs()
                    {
                        continue;
                    }
                    selected.push(k);
                    merge(&mut ban, &conflict[k]);
                    total += estimate[k];
                }
                let length = selected.iter().map(|&k| pool[k].length).sum::<i32>();
                let score = ((target - total).abs(), selected.len(), length, selected);
                if score < best {
                    best = score;
                }
            }
        }
        let report = json!({"seed_trials":attempts,"considered":pool.len(),"truncated":truncated,
            "estimated_mismatch_mm2":best.0/1e6});
        let selected = best.3.iter().map(|&i| pool[i].clone()).collect();
        (selected, report)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn conflicts_across_word_boundaries() {
        let mut a = [0; WORDS];
        let mut b = [0; WORDS];
        for i in [0, 63, 128] {
            set(&mut a, i);
        }
        for i in [1, 64, 255] {
            set(&mut b, i);
        }
        merge(&mut a, &b);
        for i in 0..CAP {
            assert_eq!(blocked(&a, i), [0, 1, 63, 64, 128, 255].contains(&i));
        }
    }
}
