//! Enumerate compatible port bindings with a global reservation ledger.
//! Preserve selected conductors even when electrical screening adds holds.
use super::*;
struct Search {
    limit: usize,
    expanded: usize,
    exhausted: bool,
    diagnostics: Vec<Value>,
}
impl Search {
    fn enter(&mut self) -> bool {
        if self.exhausted || self.expanded >= self.limit {
            self.exhausted = true;
            false
        } else {
            self.expanded += 1;
            true
        }
    }
    fn issue(&mut self, link: &str, reason: &str) {
        if self.diagnostics.len() < 24 {
            self.diagnostics.push(json!({"link":link,"issue":reason}));
        }
    }
}
struct Assignment {
    uses: Set<(String, String, String)>,
    holds: Vec<String>,
    spokes: usize,
    cable: Value,
}
struct Join<'a> {
    a: &'a View<'a>,
    b: &'a View<'a>,
    link: &'a Link,
    pa: &'a Port,
    pb: &'a Port,
}
fn common(choices: &Choices) -> Res<()> {
    let mut bus = Set::new();
    let mut chips = Set::new();
    for t in choices.values().flatten() {
        if t.role == "ground" {
            continue;
        }
        if t.group != "gpio" {
            bus.insert(&t.group);
        }
        chips.insert(&t.chip);
    }
    require(
        bus.len() == 1 && chips.len() == 1,
        "split peripheral or mixed controller",
    )
}
type Row<'a> = (&'a str, &'a Terminal, &'a Terminal);
impl Join<'_> {
    fn enumerate(
        &self,
        inv: &Inventory,
        state: &mut Search,
        pool: &mut Vec<Assignment>,
    ) -> Res<()> {
        let (l, pa, pb) = (self.link, self.pa, self.pb);
        require(
            pa.protocol == l.protocol && pb.protocol == l.protocol && pa.role != pb.role,
            "protocol or role mismatch",
        )?;
        for p in [pa, pb] {
            require(
                (p.rate_hz[0]..=p.rate_hz[1]).contains(&l.rate_hz),
                "rate envelope",
            )?;
        }
        let a = self.a.choices(inv, pa)?;
        let b = self.b.choices(inv, pb)?;
        require(a.keys().eq(b.keys()), "signal roles incomplete")?;
        common(&a)?;
        common(&b)?;
        let (master, slave, h, d, port) = if pa.role == "controller" {
            (self.a.card, self.b.card, &a, &b, pa)
        } else {
            (self.b.card, self.a.card, &b, &a, pb)
        };
        let timing = levels::timing(inv, l, master, slave, port, h, d)?;
        let mut sets = vec![];
        let mut fa = Set::new();
        let mut fb = Set::new();
        for [x, y] in &l.fixed {
            require(
                fa.insert(x)
                    && fb.insert(y)
                    && a.iter().any(|(k, ts)| {
                        ts.iter().any(|t| t.summary["pin"] == *x)
                            && b[k].iter().any(|t| t.summary["pin"] == *y)
                    }),
                "fixed conductor mismatch",
            )?;
        }
        for (k, choices) in &a {
            let mut set = vec![];
            let forced = l
                .fixed
                .iter()
                .find(|[u, _]| choices.iter().any(|x| x.summary["pin"] == *u));
            for x in choices {
                for y in &b[k] {
                    let allows = forced
                        .is_none_or(|[u, v]| x.summary["pin"] == *u && y.summary["pin"] == *v);
                    if allows {
                        set.push((k.as_str(), x, y));
                    }
                }
            }
            require(!set.is_empty(), "no admissible wire")?;
            sets.push(set);
        }
        let mut digits = vec![0usize; sets.len()];
        while state.enter() {
            let rows: Vec<_> = sets.iter().zip(&digits).map(|(s, &i)| s[i]).collect();
            if let Some(choice) = self.bind(inv, &rows, &timing)? {
                if pool.len() >= 256 {
                    state.exhausted = true;
                    state.issue(&l.id, "per-link storage limit");
                    return Ok(());
                }
                pool.push(choice);
            }
            let mut ix = 0;
            loop {
                if ix == sets.len() {
                    return Ok(());
                }
                digits[ix] += 1;
                if digits[ix] < sets[ix].len() {
                    break;
                }
                digits[ix] = 0;
                ix += 1;
            }
        }
        Ok(())
    }
    fn bind(&self, inv: &Inventory, rows: &[Row<'_>], clock: &Value) -> Res<Option<Assignment>> {
        // A fixed pair is a required physical conductor, not a preference.
        if !self.link.fixed.iter().all(|[x, y]| {
            rows.iter()
                .any(|(_, a, b)| a.summary["pin"] == *x && b.summary["pin"] == *y)
        }) {
            return Ok(None);
        }
        let mut uses = Set::new();
        let mut cavities: Map<(String, String), Set<usize>> = Map::new();
        let mut jacks = Map::new();
        let mut levels = vec![];
        let mut current = 0.;
        let ohm = number(&inv.record["wire"], "dcr_nom_ohm_per_kft")?
            * f64::from(self.link.length_mm)
            / 304800.;
        for (name, a, b) in rows {
            for (v, port, t) in [(self.a, self.pa, a), (self.b, self.pb, b)] {
                let id = v.card.id.clone();
                let key = (id.clone(), t.jack.clone());
                let terminal = parse::<usize>(&t.summary["contact"])?;
                if !cavities.entry(key.clone()).or_default().insert(terminal) {
                    return Ok(None);
                }
                if *name != "GND" && !uses.insert((id.clone(), "net".into(), t.net.clone())) {
                    return Ok(None);
                }
                uses.insert((id.clone(), "port".into(), port.id.clone()));
                uses.insert((id.clone(), "jack".into(), t.jack.clone()));
                jacks.insert(key, &t.summary);
            }
            levels.push(if *name == "GND" {
                None
            } else {
                let level = if a.role == "output" {
                    levels::Level::measure(inv, self.a.card, self.b.card, a, b, ohm)?
                } else {
                    levels::Level::measure(inv, self.b.card, self.a.card, b, a, ohm)?
                };
                current += level.current;
                Some(level)
            });
        }
        let mut holds = vec![];
        let mut wires = vec![];
        for ((name, a, b), levels) in rows.iter().zip(levels) {
            let screen = levels.map(|l| l.screen(current * ohm, name, &mut holds));
            wires.push(json!({"signal":name,"a":a.summary,"b":b.summary,"dc":screen}));
        }
        let mut housings = vec![];
        for (key, m) in jacks {
            let n = parse::<usize>(&m["positions"])?;
            let used = &cavities[&key];
            let empty = (1..=n).filter(|i| !used.contains(i)).collect::<Vec<_>>();
            housings.push(
                json!({"board":key.0,"jack":key.1,"housing":m["housing"],"used":used,"empty":empty,
                "triangle_to_board_pin":1,"pin1_pad_um":m["pin1_pad_um"]}),
            );
        }
        let spokes = housings.len();
        let cable = json!({"id":self.link.id,"a_port":self.pa.id,"b_port":self.pb.id,"protocol":self.link.protocol,
          "clock":clock,"length_mm":self.link.length_mm,"rate_hz":self.link.rate_hz,
          "one_wire_nominal_ohm":ohm,"wires":wires,"housings":housings,"holds":holds,
          "terminals":2*wires.len(),"transfer_power":false});
        Ok(Some(Assignment {
            uses,
            holds,
            spokes,
            cable,
        }))
    }
}
struct Best {
    score: [usize; 3],
    selected: Vec<usize>,
}
fn reserve(
    pools: &[Vec<Assignment>],
    path: &mut Vec<usize>,
    state: &mut Search,
    best: &mut Best,
    score: [usize; 3],
) {
    let depth = path.len();
    if depth == pools.len() {
        if score < best.score {
            best.score = score;
            best.selected = path.clone();
        }
        return;
    }
    for (j, pick) in pools[depth].iter().enumerate() {
        if !state.enter() {
            return;
        }
        if path
            .iter()
            .enumerate()
            .any(|(i, &p)| !pools[i][p].uses.is_disjoint(&pick.uses))
        {
            continue;
        }
        let next = [
            score[0] + pick.holds.len(),
            score[1] + usize::from(pick.cable["clock"]["changed"] == true),
            score[2] + pick.spokes,
        ];
        if next < best.score {
            path.push(j);
            reserve(pools, path, state, best, next);
            path.pop();
        }
    }
}
pub(super) fn solve(
    req: &Input,
    boards: &Map<String, View<'_>>,
    inv: &Inventory,
    limit: usize,
    mut holds: Vec<Value>,
) -> V {
    let mut state = Search {
        limit,
        expanded: 0,
        exhausted: false,
        diagnostics: vec![],
    };
    let mut pools = vec![];
    for l in &req.links {
        let (a, b) = (&boards[&l.a.board], &boards[&l.b.board]);
        let mut pool = vec![];
        for i in &l.a.ports {
            for j in &l.b.ports {
                if !state.enter() {
                    break;
                }
                let check = Join {
                    link: l,
                    a,
                    b,
                    pa: &a.card.ports[a.ports[i]],
                    pb: &b.card.ports[b.ports[j]],
                };
                if let Err(e) = check.enumerate(inv, &mut state, &mut pool) {
                    state.issue(&l.id, &format!("{i} to {j} {e}"));
                }
            }
        }
        if pool.is_empty() {
            state.issue(&l.id, "no permitted binding");
        }
        pools.push(pool);
    }
    let mut best = Best {
        score: [usize::MAX; 3],
        selected: vec![],
    };
    if pools.iter().all(|x| !x.is_empty()) {
        reserve(&pools, &mut vec![], &mut state, &mut best, [0; 3]);
        if best.selected.is_empty() && !state.exhausted {
            state.issue("system", "pin, header, port or signal already assigned");
        }
    }
    let wired = !best.selected.is_empty();
    let mut cables = vec![];
    let mut summary = vec![];
    for (i, &j) in best.selected.iter().enumerate() {
        let z = &pools[i][j].cable;
        cables.push(z);
        if !pools[i][j].holds.is_empty() {
            holds.push(json!({"link":z["id"],"issues":z["holds"]}));
        }
        summary.push(json!({"id":z["id"],"a":z["a_port"],"b":z["b_port"],"wires":z["wires"].as_array().map(Vec::len)}));
    }
    let ok = wired && holds.is_empty() && !state.exhausted;
    let status = if state.exhausted {
        "search_budget"
    } else if !wired {
        "conflict"
    } else if !ok {
        "electrical_hold"
    } else {
        "conditional_wiring"
    };
    let count = state.diagnostics.len();
    if !req.detail {
        state.diagnostics.truncate(2);
    }
    let mut ans = json!({"ok":ok,"wiring_ok":wired,"status":status,"qualified":false,"measured":false,"production":false,
        "independent_logic_domains":true,"power_transfer":false,
        "candidate_counts":pools.iter().map(Vec::len).collect::<Vec<_>>(),"selected":summary,"holds":holds,
        "diagnostic_count":count,"diagnostics":state.diagnostics,"expanded":state.expanded,"budget":limit,
        "key":if wired{Some(hash(&json!(cables).to_string()))}else{None}});
    if req.detail {
        ans["cables"] = json!(cables);
        ans["score"] = if wired {
            json!(best.score)
        } else {
            Value::Null
        };
    }
    Ok(ans)
}

#[cfg(test)]
#[test]
fn reserve_conflicting_first_choice_rolls_back() {
    let pick = |name: &str| Assignment {
        uses: Set::from([("controller".into(), "jack".into(), name.into())]),
        holds: vec![],
        spokes: 1,
        cable: Value::Null,
    };
    let pools = vec![vec![pick("A"), pick("B")], vec![pick("A")]];
    let mut best = Best {
        score: [usize::MAX; 3],
        selected: vec![],
    };
    let mut state = Search {
        limit: 10,
        expanded: 0,
        exhausted: false,
        diagnostics: vec![],
    };
    reserve(&pools, &mut vec![], &mut state, &mut best, [0; 3]);
    assert_eq!(best.selected, [1, 0]);
    assert!(!state.exhausted);
    state.expanded = 0;
    state.limit = 1;
    reserve(&pools, &mut vec![], &mut state, &mut best, [0; 3]);
    assert!(state.exhausted);
}
