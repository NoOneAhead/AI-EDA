//! A topological lower bound, separate from the signed adjoint estimates.
//! Remove the controlled port. No remaining component with a lower port
//! may contain the sole generator. Its only voltage boundary is then the
//! removed port. Positive conductances and nonnegative withdrawals imply
//! by the discrete maximum principle that no node there exceeds that boundary.
//! Equality is possible (e.g. zero downstream current).
use super::*;

// Disjoint sets store negative component sizes at roots. One word per mesh
// node avoids allocating another adjacency graph for a full plane.
struct Components(Vec<isize>);
impl Components {
    fn root(&mut self, mut i: usize) -> usize {
        while self.0[i] >= 0 {
            let p = self.0[i] as usize;
            if self.0[p] >= 0 {
                self.0[i] = self.0[p];
            }
            i = p;
        }
        i
    }
    fn join(&mut self, a: usize, z: usize) {
        let (mut i, mut j) = (self.root(a), self.root(z));
        if i != j {
            if self.0[i] > self.0[j] {
                std::mem::swap(&mut i, &mut j);
            }
            let size = self.0[j];
            self.0[i] += size;
            self.0[j] = i as isize;
        }
    }
    fn size(&self, root: usize) -> usize {
        (-self.0[root]) as usize
    }
}

pub(super) fn one_contact(g: &Net, leader: &str, pairs: &Set<PairKey>) -> Value {
    let mut report = partition(g, leader, pairs)
        .unwrap_or_else(|e| json!({"proved":false,"source":leader,"reason":e}));
    if report["proved"] == true {
        report["scope"] = json!(
            "One contact separation only. Requires the intersection of proofs over all source contacts."
        );
    }
    report
}

fn partition(g: &Net, source: &str, pairs: &Set<PairKey>) -> V {
    let n = g.rhs.len();
    require(
        g.rhs.iter().all(|&i| i == 0.)
            && g.ports.values().all(|&i| i < n)
            && g.ports.values().collect::<Set<_>>().len() == g.ports.len(),
        "cut needs distinct ports and no hidden injections",
    )?;
    let higher = &pairs.first().ok_or("cut missing pair")?.0;
    let lower: Set<_> = pairs.iter().map(|(_, z)| z.as_str()).collect();
    require(
        source != higher.as_str()
            && g.ports.contains_key(source)
            && g.ports.contains_key(higher)
            && pairs
                .iter()
                .all(|(a, z)| a == higher && z != higher && z != source && g.ports.contains_key(z)),
        "cut needs one controlled port distinct from source and lower ports",
    )?;
    let pad = g.ports[higher];
    let mut groups = Components(vec![-1; n]);
    let mut adjacent = Set::new();
    for e in &g.branches {
        require(
            e.a < n && e.z < n && e.a != e.z && e.r20 > 0. && e.r20.is_finite(),
            "cut needs finite positive branches",
        )?;
        if e.a == pad || e.z == pad {
            adjacent.insert(if e.a == pad { e.z } else { e.a });
        } else {
            groups.join(e.a, e.z);
        }
    }
    // Each component must have touched the removed pad in the original
    // graph. A pre-existing open circuit must never count as a separator.
    let touched: Set<_> = adjacent.iter().map(|&i| groups.root(i)).collect();
    require(
        1 + touched.iter().map(|&i| groups.size(i)).sum::<usize>() == n,
        "cut graph already disconnected",
    )?;
    let upstream = groups.root(g.ports[source]);
    let down: Set<_> = lower.iter().map(|&z| groups.root(g.ports[z])).collect();
    require(!down.contains(&upstream), "cut bypass to a lower port")?;
    let count = down.iter().map(|&i| groups.size(i)).sum::<usize>();
    let arcs = adjacent
        .iter()
        .filter(|&&i| down.contains(&groups.root(i)))
        .count();
    Ok(json!({
        "proved":true,"source":source,"higher":higher,"lower":lower,
        "node":pad,"nodes":n,"upstream_nodes":groups.size(upstream),
        "downstream_nodes":count,"downstream_components":down.len(),
        "downstream_neighbors":arcs,"lower_bound_uv":0.0,
        "scope":"DC on this connected positive-resistance graph only. One source, nonnegative sinks, ideal point contacts. No pad spreading, solder, package, reverse injection, startup or transient guarantee."
    }))
}

fn excitation(g: &Net, source: &str, loads: &[Load]) -> Res<()> {
    let present = |s: &str| g.ports.contains_key(s);
    let mut found = false;
    for p in loads {
        require(
            p.amps.is_finite() && p.amps >= 0.,
            "cut negative or invalid load",
        )?;
        require(
            !present(&p.source[1]) && !present(&p.sink[1]),
            "cut return or mixed polarity on feed",
        )?;
        if present(&p.source[0]) || present(&p.sink[0]) {
            require(
                p.source[0] == source && p.sink[0] != source && present(&p.sink[0]),
                "cut load source mismatch or missing sink",
            )?;
            found = true;
        }
    }
    require(found, "cut no supply excitation")
}

fn sole<'a>(sources: &[&'a str]) -> Res<&'a str> {
    match sources {
        [id] => Ok(*id),
        _ => Err("cut requires exactly one declared source".into()),
    }
}

pub(super) fn certificate(
    b: &Board,
    g: &Net,
    net: &str,
    pairs: &Set<PairKey>,
    cases: &[Value],
) -> V {
    let sources: Vec<_> = b
        .pins
        .iter()
        .filter(|p| p.net == net && p.role == "source")
        .map(|p| p.id.as_str())
        .collect();
    // Absence of a structural certificate leaves every numeric result intact.
    // Propagate malformed case syntax as usual, not as a bypass finding.
    let source = match sole(&sources) {
        Ok(s) => s,
        Err(e) => return Ok(json!({"proved":false,"reason":e,"sources":sources})),
    };
    require(!cases.is_empty(), "cut no load cases")?;
    for row in cases {
        let c: Case = parse(&row["conditions"])?;
        if let Err(e) = excitation(g, source, &c.loads) {
            return Ok(json!({"proved":false,"source":source,"case":row["id"],"reason":e}));
        }
    }
    Ok(partition(g, source, pairs)
        .unwrap_or_else(|e| json!({"proved":false,"source":source,"reason":e})))
}

#[cfg(test)]
mod tests {
    use super::*;
    fn branch(a: usize, z: usize, r20: f64) -> Branch {
        Branch {
            a,
            z,
            r20,
            kind: Kind::Trace,
            cells: vec![0],
        }
    }
    fn graph() -> Net {
        Net {
            ports: Map::from([
                ("s".into(), 0),
                ("a".into(), 2),
                ("b".into(), 4),
                ("c".into(), 5),
            ]),
            branches: [(0, 1), (1, 2), (2, 3), (3, 4), (3, 5)]
                .into_iter()
                .map(|(i, j)| branch(i, j, 0.001))
                .collect(),
            rhs: vec![0.; 6],
            ..Net::default()
        }
    }
    fn pairs() -> Set<PairKey> {
        Set::from([("a".into(), "b".into()), ("a".into(), "c".into())])
    }
    #[test]
    fn mandatory_contact_and_two_downstream_components() {
        let mut g = graph();
        let p = partition(&g, "s", &pairs()).unwrap();
        assert_eq!(p["upstream_nodes"], 2);
        assert_eq!(p["downstream_nodes"], 3);
        assert_eq!(p["downstream_neighbors"], 1);
        assert_eq!(p["lower_bound_uv"], 0.0);
        g.branches.pop();
        g.branches.push(branch(2, 5, 1e-15));
        let p = partition(&g, "s", &pairs()).unwrap();
        assert_eq!(p["downstream_components"], 2);
        assert_eq!(p["downstream_neighbors"], 2);
        g.branches.push(branch(1, 5, 1e15));
        assert!(partition(&g, "s", &pairs()).is_err());
    }
    #[test]
    fn no_cutoff_for_positive_bypass() {
        for r in [1e-15, 1., 1e15] {
            let mut g = graph();
            g.branches.push(branch(3, 0, r));
            assert!(partition(&g, "s", &pairs()).is_err());
        }
    }
    #[test]
    fn reject_open_invalid_merged_or_injected_graph() {
        for r in [0., -1., f64::INFINITY, f64::NAN] {
            let mut g = graph();
            g.branches[1].r20 = r;
            assert!(partition(&g, "s", &pairs()).is_err());
        }
        let mut g = graph();
        g.branches.pop();
        assert!(partition(&g, "s", &pairs()).is_err());
        let mut g = graph();
        g.ports.insert("alias".into(), 2);
        assert!(partition(&g, "s", &pairs()).is_err());
        let mut g = graph();
        g.rhs[1] = 1e-20;
        assert!(partition(&g, "s", &pairs()).is_err());
        let mut p = pairs();
        p.insert(("b".into(), "c".into()));
        assert!(partition(&graph(), "s", &p).is_err());
    }
    #[test]
    fn single_source_nonnegative_withdrawals_only() {
        let g = graph();
        assert!(sole(&[]).is_err());
        assert!(sole(&["s", "b"]).is_err());
        let source = sole(&["s"]).unwrap();
        let check = |a: &str, z: &str, ret: &str, amps: f64| {
            excitation(
                &g,
                source,
                &[Load {
                    source: [a.into(), "ground".into()],
                    sink: [z.into(), ret.into()],
                    amps,
                    voltage_v: 3.3,
                }],
            )
        };
        assert!(check("s", "b", "return", 0.).is_ok());
        assert!(check("s", "a", "return", 1e-15).is_ok());
        assert!(check("s", "c", "return", -1e-15).is_err());
        assert!(check("s", "c", "return", f64::NAN).is_err());
        assert!(check("b", "c", "return", 0.1).is_err());
        assert!(check("s", "c", "a", 0.1).is_err());
        assert!(check("s", "missing", "return", 0.1).is_err());
    }
}
