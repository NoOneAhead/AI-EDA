//! Observe all terminated ports on one solved circuit. Rows contain all
//! DC voltages followed by AC observations in declared port order.
use super::*;
use std::ops::Range;

#[derive(Default)]
pub(crate) struct Observations<'a> {
    pub(crate) ports: Vec<&'a str>,
    pub(crate) ranges: Vec<Range<usize>>,
    frequencies: Vec<Frequency>,
    pub(super) count: usize,
}

struct Frequency {
    hz: f64,
    // Output index and flattened AC column.
    probes: Vec<(usize, usize)>,
}

impl<'a> Observations<'a> {
    pub(crate) fn add(&mut self, net: &'a str, hz: impl Iterator<Item = f64>) {
        let port = self.ports.len();
        self.ports.push(net);
        let start = self.count;
        for f in hz {
            let i = self
                .frequencies
                .binary_search_by(|row| row.hz.total_cmp(&f))
                .unwrap_or_else(|i| {
                    self.frequencies.insert(
                        i,
                        Frequency {
                            hz: f,
                            probes: vec![],
                        },
                    );
                    i
                });
            self.frequencies[i].probes.push((port, self.count));
            self.count += 1;
        }
        self.ranges.push(start..self.count);
    }

    pub(crate) fn frequencies(&self) -> usize {
        self.frequencies.len()
    }

    pub(super) fn bind<'b>(&'b self, c: &Circuit, source: &str) -> Res<BoundPorts<'b>> {
        let nodes = self
            .ports
            .iter()
            .map(|name| c.node(name))
            .collect::<Res<_>>()?;
        Ok(BoundPorts {
            plan: self,
            input: c.node(source)?,
            nodes,
        })
    }

    pub(crate) fn nominal(
        &self,
        root: &Value,
        query: &Value,
        source: &str,
    ) -> Res<(Value, Vec<(f64, f64)>)> {
        let mut solver = Solver::default();
        let (c, result, state) = evaluate(root, query, &mut solver)?;
        let bands = if self.count == 0 || result["status"] != "pass" {
            vec![]
        } else {
            self.bind(&c, source)?.ac(&c, &state, &mut solver, None)?
        };
        Ok((result, bands))
    }
}

pub(super) struct BoundPorts<'a> {
    plan: &'a Observations<'a>,
    input: usize,
    pub(super) nodes: Vec<usize>,
}

impl BoundPorts<'_> {
    pub(super) fn ac(
        &self,
        c: &Circuit,
        bias: &State,
        solver: &mut Solver,
        mut coverage: Option<&mut Coverage>,
    ) -> Res<Vec<(f64, f64)>> {
        let mut values = vec![(0., 0.); self.plan.count];
        for group in &self.plan.frequencies {
            crate::job::spend("simulations")?;
            let mode = Mode::Ac {
                omega: TAU * group.hz,
                bias,
                test: None,
            };
            let r = solver.run(c, mode, None, 100)?;
            let input = at(&r.x, self.input);
            for &(port, column) in &group.probes {
                let output = at(&r.x, self.nodes[port]);
                let (gain, phase) = waves::response(output, input)?;
                if gain == 0. {
                    return Err(format!(
                        "E_MODULE_LIMIT net={} zero or undefined transfer at {}Hz",
                        self.plan.ports[port], group.hz
                    ));
                }
                if let Some(report) = coverage.as_deref_mut() {
                    report.ac(column, solver, output / input)?;
                }
                values[column] = (20. * gain.log10(), phase);
            }
        }
        Ok(values)
    }
}
