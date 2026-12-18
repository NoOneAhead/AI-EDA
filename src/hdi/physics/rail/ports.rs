//! Small-signal ports evaluated at exactly the final DC conductances.
use super::*;

pub(in crate::hdi) struct Profile<'a> {
    pub source: [&'a [&'a str]; 2],
    pub ports: &'a [[&'a str; 2]],
}

impl Profile<'_> {
    pub(super) fn reduce(&self, nets: &Map<String, Driven>, temp: &[f64]) -> V {
        let n = self.ports.len();
        require((1..=8).contains(&n), "port matrix budget")?;
        let mut z = vec![vec![0.; n]; n];
        let mut evidence = vec![];
        for (side, source) in self.source.iter().enumerate() {
            require(!source.is_empty(), "empty port reference")?;
            let (name, g) = nets
                .iter()
                .find(|(_, g)| g.graph.ports.contains_key(source[0]))
                .ok_or("E_PORT source")?;
            let g = &g.graph;
            let edges = g.edges(temp)?;
            let node = |pin: &str| {
                g.ports
                    .get(pin)
                    .copied()
                    .ok_or_else(|| format!("E_PORT {pin} not in {name}"))
            };
            let reference: Vec<_> = source.iter().map(|k| node(k)).collect::<Result<_, _>>()?;
            let ix: Vec<_> = self
                .ports
                .iter()
                .map(|p| node(p[side]))
                .collect::<Result<_, _>>()?;
            for (col, &a) in ix.iter().enumerate() {
                let mut rhs = vec![0.; g.rhs.len()];
                rhs[a] += 1.;
                for &id in &reference {
                    rhs[id] -= 1. / reference.len() as f64;
                }
                let (v, stats) = crate::physics::layered_solve(
                    rhs.clone(),
                    vec![0.; rhs.len()],
                    &edges,
                    Some(0),
                )?;
                let avg = reference.iter().map(|&i| v[i]).sum::<f64>() / reference.len() as f64;
                for (row, &b) in ix.iter().enumerate() {
                    z[row][col] += v[b] - avg;
                }
                let mut watts = 0.;
                for &(i, j, y) in &edges {
                    let drop = v[i] - v[j];
                    rhs[i] -= drop * y;
                    rhs[j] += drop * y;
                    watts += drop * drop * y;
                }
                let kcl = rhs.into_iter().map(f64::abs).fold(0., f64::max);
                let power_error = (watts - (v[a] - avg)).abs();
                require(kcl < 1e-7 && power_error < 1e-8, "multiport balance")?;
                evidence.push(json!({"net":name,"port":self.ports[col][side],
                    "kcl_a":kcl,"energy_error_w":power_error,"solver":stats}));
            }
        }
        let mut skew = 0f64;
        for (i, row) in z.iter().enumerate() {
            for (j, &r) in row.iter().enumerate() {
                skew = skew.max((r - z[j][i]).abs());
            }
        }
        require(skew < 1e-7, "multiport reciprocity")?;
        Ok(
            json!({"source":self.source,"ports":self.ports,"ohm":z,"reciprocity_ohm":skew,
             "checks":evidence,"conditions":"DC small signal at converged temperatures. Equal source weights, fixed temperature and regulator impedance excluded."}),
        )
    }
}
