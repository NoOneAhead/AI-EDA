//! Assign complete interface groups to electrically eligible pin banks.
//! Each candidate is a window in package order, skipping fixed functions.
//! Costs are package-local Manhattan spans in um. No board coordinates.
use super::*;

#[derive(Deserialize, Clone)]
#[serde(deny_unknown_fields)]
pub(super) struct Port {
    pub name: String,
    pub bits: usize,
    pub bank: Option<String>,
}

#[derive(Clone, Debug, Eq, PartialEq, Ord, PartialOrd, Serialize)]
pub(super) struct Choice {
    pub span_um: i64,
    pub bank: String,
    pub pins: Vec<usize>,
}

pub(super) struct Pin {
    pub index: usize,
    pub bank: String,
    pub at: Pt,
}

pub(super) struct Search {
    pub trials: usize,
    pub bounded: bool,
    pub plans: Vec<(i64, Vec<Choice>)>,
    assigned: Vec<Option<Choice>>,
    used: Set<usize>,
    limit: usize,
}

impl Search {
    fn branch(&mut self, ordered: &[(usize, Vec<Choice>)], cost: i64) {
        let Some(((i, options), rest)) = ordered.split_first() else {
            let row = (cost, self.assigned.iter().flatten().cloned().collect());
            if let Err(at) = self.plans.binary_search(&row) {
                self.plans.insert(at, row);
                self.plans.truncate(8);
            }
            return;
        };
        for choice in options {
            if self.trials >= self.limit {
                self.bounded = true;
                return;
            }
            self.trials += 1;
            let next = cost + choice.span_um;
            if self.plans.len() == 8 && next > self.plans[7].0 {
                break;
            }
            if choice.pins.iter().any(|p| self.used.contains(p)) {
                continue;
            }
            self.assigned[*i] = Some(choice.clone());
            self.used.extend(&choice.pins);
            self.branch(rest, next);
            for p in &choice.pins {
                self.used.remove(p);
            }
            self.assigned[*i] = None;
        }
    }
}

pub(super) fn assign(ports: &[Port], io: &[Pin], limit: usize) -> Res<Search> {
    require(
        (1..=16).contains(&ports.len()) && io.len() <= 1024 && (1..=250_000).contains(&limit),
        "port count, eligible pins or search budget",
    )?;
    let mut pins = Set::new();
    let mut names = Set::new();
    let mut banks: Map<String, Vec<&Pin>> = Map::new();
    for p in io {
        require(
            p.index > 0 && !p.bank.is_empty() && pins.insert(p.index),
            "duplicate or missing pin identity",
        )?;
        banks.entry(p.bank.clone()).or_default().push(p);
    }
    for b in banks.values_mut() {
        b.sort_by_key(|p| p.index);
    }
    let mut ordered = vec![];
    let mut total = 0;
    for (i, port) in ports.iter().enumerate() {
        require(
            (1..=32).contains(&port.bits)
                && !port.name.is_empty()
                && port.name.len() <= 20
                && port
                    .name
                    .bytes()
                    .all(|x| x.is_ascii_alphanumeric() || x == b'_')
                && names.insert(port.name.to_ascii_uppercase()),
            "port width, name or alias",
        )?;
        total += port.bits;
        let mut options = vec![];
        for (bank, items) in &banks {
            if port.bank.as_ref().is_some_and(|k| k != bank) {
                continue;
            }
            if items.len() < port.bits {
                continue;
            }
            for start in 0..items.len() {
                let group: Vec<_> = (0..port.bits)
                    .map(|j| items[(start + j) % items.len()])
                    .collect();
                let mut min = [i32::MAX; 2];
                let mut max = [i32::MIN; 2];
                for p in &group {
                    for (axis, v) in [p.at.0, p.at.1].into_iter().enumerate() {
                        min[axis] = min[axis].min(v);
                        max[axis] = max[axis].max(v);
                    }
                }
                let span_um = (0..2)
                    .map(|i| i64::from(max[i]) - i64::from(min[i]))
                    .sum::<i64>();
                options.push(Choice {
                    span_um,
                    bank: bank.clone(),
                    pins: group.iter().map(|p| p.index).collect(),
                });
                if items.len() == port.bits {
                    break;
                }
            }
        }
        if options.is_empty() {
            return Err(format!(
                "E_BANK {} needs {} in one eligible bank {:?}, largest {}",
                port.name,
                port.bits,
                port.bank,
                banks
                    .iter()
                    .filter(|(k, _)| port.bank.as_ref().is_none_or(|z| z == *k))
                    .map(|(_, v)| v.len())
                    .max()
                    .unwrap_or_default()
            ));
        }
        options.sort_unstable();
        ordered.push((i, options));
    }
    if total > io.len() {
        return Err(format!("E_BANK {total} requested, {} eligible", io.len()));
    }
    ordered.sort_by_key(|(i, v)| (v.len(), std::cmp::Reverse(ports[*i].bits), *i));
    let mut search = Search {
        trials: 0,
        bounded: false,
        plans: vec![],
        assigned: vec![None; ports.len()],
        used: Set::new(),
        limit,
    };
    search.branch(&ordered, 0);
    if search.plans.is_empty() {
        return Err(if search.bounded {
            "E_BUDGET bank assignment"
        } else {
            "E_BANK no disjoint windows in eligible banks"
        }
        .into());
    }
    Ok(search)
}

#[cfg(test)]
mod tests {
    use super::*;
    fn port(name: &str, bank: Option<&str>) -> Port {
        Port {
            name: name.into(),
            bits: 3,
            bank: bank.map(String::from),
        }
    }
    fn pins() -> Vec<Pin> {
        (1..=6)
            .map(|i| Pin {
                index: i,
                bank: if i < 4 { "A" } else { "B" }.into(),
                at: Pt(i as i32 * 500, 0),
            })
            .collect()
    }
    #[test]
    fn reserves_constrained_group_and_is_order_invariant() {
        let ports = vec![port("data", None), port("sense", Some("A"))];
        let mut io = pins();
        let selected = assign(&ports, &io, 64).unwrap();
        assert_eq!(selected.plans[0].1[0].pins, [4, 5, 6]);
        assert_eq!(selected.plans[0].0, 2000);
        io.reverse();
        assert_eq!(selected.plans, assign(&ports, &io, 64).unwrap().plans);
        assert!(
            assign(&ports, &io, 1)
                .err()
                .unwrap()
                .starts_with("E_BUDGET")
        );
    }
    #[test]
    fn rejects_pin_and_bank_conflicts() {
        let mut io = pins();
        assert!(assign(&[port("L", Some("B")), port("H", Some("B"))], &io, 64).is_err());
        assert!(assign(&[port("a", None), port("A", None)], &io, 64).is_err());
        io[3].index = 1;
        assert!(assign(&[port("IO", None)], &io, 64).is_err());
    }
}
