//! Identify a short passive series chain without regarding a capacitor or
//! return conductor as an alternative through-route. Retain unexplained taps.
use super::*;
use symbols::{Glyph, Symbols};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Selector {
    pub from: String,
    pub to: String,
    pub return_pins: [String; 2],
}

pub(super) struct Channel {
    pub nets: Vec<String>,
    pub include: Set<String>,
    pub series: Vec<String>,
    pub loads: Map<String, Vec<String>>,
    pub unknown: Vec<String>,
    pub returns: [String; 2],
    pub ends: [String; 2],
    pub symbols: Symbols,
}
impl Channel {
    pub fn report(&self) -> Value {
        json!({"from":self.ends[0],"to":self.ends[1],"return_pins":self.returns,"nets":self.nets,
            "series":self.series,"ground_branches":self.loads,"unmodelled_taps":self.unknown,
            "scope":"Unique chain over identified R and L components. Named logical edges only, with direct grounded passive branches. No assumption of DC drive, filter performance, switching model, amplitude or bandwidth."})
    }
    pub fn symbol(&self, id: &str) -> &Glyph {
        &self.symbols[id]
    }
}

type Graph = Map<String, Vec<(String, String)>>;
fn path(
    graph: &Graph,
    src: &str,
    dst: &str,
    omit: Option<&str>,
) -> Option<(Vec<String>, Vec<String>)> {
    let mut seen = Map::new();
    let mut q = std::collections::VecDeque::from([src]);
    while let Some(k) = q.pop_front() {
        if k == dst {
            let mut n = k;
            let mut nets = vec![n.to_owned()];
            let mut ids = vec![];
            while n != src {
                let (prev, id): (&str, &str) = seen[n];
                ids.push(id.to_owned());
                nets.push(prev.to_owned());
                n = prev;
            }
            nets.reverse();
            ids.reverse();
            return Some((nets, ids));
        }
        for (next, id) in graph.get(k).into_iter().flatten() {
            if next != src && !seen.contains_key(next.as_str()) && Some(id.as_str()) != omit {
                seen.insert(next.as_str(), (k, id.as_str()));
                q.push_back(next);
            }
        }
    }
    None
}
pub(super) fn build(b: &Board, view: &Selector, known: &Symbols) -> Res<Channel> {
    let pin = |id: &str| {
        b.pins
            .iter()
            .find(|p| p.id == id)
            .ok_or_else(|| format!("E_SHEET missing endpoint {id}"))
    };
    let from = pin(&view.from)?;
    let to = pin(&view.to)?;
    let supply = b
        .pins
        .iter()
        .filter(|p| p.role == "power")
        .map(|p| p.net.as_str())
        .collect::<Set<_>>();
    let allowed = |net: &str| !net.is_empty() && net != b.d.ground && !supply.contains(net);
    require(
        from.id != to.id && allowed(&from.net) && allowed(&to.net),
        "select two distinct signal pins",
    )?;
    let mut visible = Set::new();
    for (r, end) in view.return_pins.iter().zip([from, to]) {
        let owner = |x: &Pin| x.id.rsplit_once('.').map(|(part, _)| part.to_owned());
        let g = pin(r)?;
        require(
            g.net == b.d.ground && owner(g) == owner(end) && visible.insert(r.clone()),
            "endpoint ground terminal",
        )?;
    }
    let mut graph = Graph::new();
    let mut branches: Map<String, Vec<String>> = Map::new();
    for p in &b.d.parts {
        // A converter's output inductor may legitimately carry a source
        // role. It can be labelled, but is not a passive signal edge.
        if let Some(g) = known.get(&p.id)
            && p.package
                .as_ref()
                .is_some_and(|pkg| pkg.sites.iter().all(|s| s.2 == "passive"))
            && let (Some(a), Some(z)) = (p.bind.get("1"), p.bind.get("2"))
        {
            if a == z {
                continue;
            }
            for (k, t) in [(a, z), (z, a)] {
                if !allowed(k) {
                    continue;
                }
                if *t == b.d.ground {
                    branches.entry(k.clone()).or_default().push(p.id.clone());
                } else if allowed(t) && matches!(g.kind, "r_ohm" | "l_h") {
                    graph
                        .entry(k.clone())
                        .or_default()
                        .push((t.clone(), p.id.clone()));
                }
            }
        }
    }
    let (nets, series) =
        path(&graph, &from.net, &to.net, None).ok_or("E_SHEET no identified R/L chain")?;
    require(series.len() <= 4, "chain exceeds short-view budget")?;
    require(
        series
            .iter()
            .all(|id| path(&graph, &from.net, &to.net, Some(id)).is_none()),
        "multiple known R/L paths",
    )?;
    let mut loads = Map::new();
    let mut symbols = Map::new();
    for n in &nets {
        let load = branches.remove(n).unwrap_or_default();
        require(
            load.len() <= 2,
            "too many ground branches for the path view",
        )?;
        loads.insert(n.clone(), load);
    }
    for id in series.iter().chain(loads.values().flatten()) {
        symbols.insert(id.clone(), known[id].clone());
        for tag in [1, 2] {
            visible.insert(format!("{id}.{tag}"));
        }
    }
    let ends = [from.id.clone(), to.id.clone()];
    let mut unknown = vec![];
    for n in &nets {
        for &i in &b.nets[n] {
            let p = &b.pins[i].id;
            if visible.insert(p.clone()) && !ends.contains(p) {
                unknown.push(p.clone());
            }
        }
    }
    for name in ends
        .iter()
        .chain(view.return_pins.iter())
        .chain(&nets)
        .chain(symbols.keys())
    {
        require(
            name.len() <= 18,
            "long identifier needs the standard sheet view",
        )?;
    }
    Ok(Channel {
        nets,
        include: visible,
        series,
        loads,
        unknown,
        returns: view.return_pins.clone(),
        ends,
        symbols,
    })
}

#[test]
fn alternatives_including_a_longer_path_are_ambiguous() {
    let graph = Graph::from([
        (
            "a".into(),
            vec![("z".into(), "X".into()), ("b".into(), "Y".into())],
        ),
        ("b".into(), vec![("z".into(), "Z".into())]),
    ]);
    assert_eq!(path(&graph, "a", "z", None).unwrap().1, ["X"]);
    assert_eq!(path(&graph, "a", "z", Some("X")).unwrap().1, ["Y", "Z"]);
}
