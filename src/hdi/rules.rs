//! Physical constraints checked after both cold and incremental placement.
use super::*;

/// Interpretation of plated mechanical holes in the vendor drill file.
/// Physical checks always use the actual drill and the plating independently.
#[derive(Clone, Copy, PartialEq, Eq, Default, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum PthDiameter {
    #[default]
    Tool,
    Finished,
    /// Component PTH sizes are compensated by the fabricator, vias are not.
    FinishedLeads,
}

impl PthDiameter {
    pub fn finished(self, component: bool) -> bool {
        self == Self::Finished || self == Self::FinishedLeads && component
    }

    pub fn tool(&self) -> bool {
        *self == Self::Tool
    }
}

#[derive(Clone, Serialize, Deserialize, Default)]
#[serde(default, deny_unknown_fields)]
pub struct Rules {
    #[serde(skip_serializing_if = "PthDiameter::tool")]
    pub pth_file_diameter: PthDiameter,
    /// Copper to routed board edge in micrometres, for all layers.
    /// None retains legacy 300 um geometry and serialized keys.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub edge_um: Option<i32>,
    /// Radial copper clearance from a round non-plated drill, in micrometres.
    /// Omission keeps the original geometry, design keys and CAM schema.
    #[serde(
        default,
        skip_serializing_if = "Option::is_none",
        deserialize_with = "npth_rule"
    )]
    pub npth_clearance_um: Option<i32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub probe_opening_um: Option<i32>,
    /// Extra edge-to-edge reserve between independently drilled barrels.
    /// Does not change the annulus or the antipad for either barrel.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub drill_reserve_um: Option<i32>,
    /// Diameter on each outer mask for ordinary routed mechanical barrels.
    /// Omission retains the existing tented or filled treatment.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub through_opening_um: Option<i32>,
    /// Opening-to-opening minimum. Does not enlarge copper keep-outs.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub mask_dam_um: Option<i32>,
    /// Additional minimum copper neck between plane antipads, independent of drill spacing.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub plane_web_um: Option<i32>,
    /// Whitelist of plane supplies eligible for a two-pin mechanical escape.
    #[serde(skip_serializing_if = "Set::is_empty")]
    pub plane_fanout: Set<String>,
    /// Private regulator input to the external net feeding its resistors.
    #[serde(skip_serializing_if = "Map::is_empty")]
    pub series_feed_from: Map<String, String>,
    #[serde(skip_serializing_if = "Map::is_empty")]
    pub width_um: Map<String, i32>,
    /// Uniform finished artwork on both rails, indexed by the positive net.
    #[serde(skip_serializing_if = "Map::is_empty")]
    pub pair_width_um: Map<String, i32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub power: Option<Value>,
    pub fixed: Set<String>,
    #[serde(skip_serializing_if = "Map::is_empty")]
    pub edge: Map<String, Vec<(String, i32, i32)>>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub near: Vec<(String, String, i32)>,
    pub rotation: Map<String, Vec<i32>>,
    pub window: Map<String, (Pt, Pt)>,
    pub exclusion: Vec<(usize, Pt, Pt)>,
    /// Width/height around a package's origin, before face/rotation transforms.
    /// Blocks traces, pads, probes and holes through all signal layers.
    #[serde(skip_serializing_if = "Map::is_empty")]
    pub routing_keepout: Map<String, Pt>,
    pub no_body: Vec<(usize, Pt, Pt, i32)>,
    pub distance: Vec<(String, String, i32, i32)>,
    pub clearance: Map<String, i32>,
    pub priority: Map<String, i32>,
    pub attract: Vec<(String, String, u32)>,
    pub heat: Map<String, u32>,
}
// Explicit null is not the same contract as an omitted rule.
fn npth_rule<'de, D: serde::Deserializer<'de>>(d: D) -> Result<Option<i32>, D::Error> {
    i32::deserialize(d).map(Some)
}

impl Rules {
    pub fn npth_clearance(&self) -> i32 {
        self.npth_clearance_um.unwrap_or(250)
    }
    pub fn npth_antipad(&self, diameter: i32) -> i32 {
        diameter + 2 * self.npth_clearance()
    }
    pub fn probe_opening(&self) -> i32 {
        self.probe_opening_um.unwrap_or(560)
    }
    pub fn copper_edge(&self) -> i32 {
        self.edge_um.unwrap_or(300)
    }
    pub fn edge_valid(&self, size: Pt) -> bool {
        let inset = self.copper_edge();
        (300..=5000).contains(&inset)
            && (250..=5000).contains(&self.npth_clearance())
            && size.0.min(size.1) > 2 * inset
    }
    pub fn empty(&self) -> bool {
        self.pth_file_diameter.tool()
            && self.edge_um.is_none()
            && self.npth_clearance_um.is_none()
            && self.probe_opening_um.is_none()
            && self.drill_reserve_um.is_none()
            && self.through_opening_um.is_none()
            && self.mask_dam_um.is_none()
            && self.plane_web_um.is_none()
            && self.plane_fanout.is_empty()
            && self.series_feed_from.is_empty()
            && self.width_um.is_empty()
            && self.pair_width_um.is_empty()
            && self.power.is_none()
            && self.fixed.is_empty()
            && self.near.is_empty()
            && self.edge.is_empty()
            && self.rotation.is_empty()
            && self.window.is_empty()
            && self.exclusion.is_empty()
            && self.routing_keepout.is_empty()
            && self.no_body.is_empty()
            && self.distance.is_empty()
            && self.clearance.is_empty()
            && self.priority.is_empty()
            && self.attract.is_empty()
            && self.heat.is_empty()
    }
}
fn block(o: Pt, size: Pt) -> Shape {
    Shape::rect(o, size)
}
impl Board {
    pub fn mask_dam(&self) -> i32 {
        self.d
            .rules
            .mask_dam_um
            .unwrap_or(self.proc.mask_bridge)
            .max(self.proc.mask_bridge)
    }
    pub fn width(&self, k: &str) -> i32 {
        let rules = &self.d.rules;
        if !rules.pair_width_um.is_empty()
            && let Some(pair) = self
                .d
                .coupled
                .iter()
                .find(|p| p.nets.iter().any(|n| n == k))
            && let Some(&width) = rules.pair_width_um.get(&pair.nets[0])
        {
            return width;
        }
        rules.width_um.get(k).copied().unwrap_or(self.d.line)
    }
    pub fn trace_width(&self, r: &Run, i: usize) -> i32 {
        r.width_um
            .get(&i)
            .copied()
            .unwrap_or_else(|| self.width(&r.net))
    }
    pub fn spacing(&self, k: &str) -> i32 {
        *self.d.rules.clearance.get(k).unwrap_or(&self.d.gap)
    }
    pub fn no_trace(&self, s: Shape, l: usize, pad: Option<usize>) -> bool {
        self.d
            .rules
            .exclusion
            .iter()
            .any(|&(i, p, size)| i == l && s.touches(block(p, size)))
            || self.routing_keepout.iter().any(|(owner, w)| {
                // Only a rectangular land on the owning part may terminate
                // exactly at the boundary. The exception never extends to
                // an attached trace, drilled hole, probe or another part.
                let adjacent = pad.is_some_and(|i| owner.contains(&i))
                    && s.radius == 0
                    && (s.hi.0 <= w.lo.0
                        || s.hi.1 <= w.lo.1
                        || s.lo.0 >= w.hi.0
                        || s.lo.1 >= w.hi.1);
                !adjacent && s.touches(*w)
            })
    }
    pub fn constraints(&self, lib: &Value) -> Res<()> {
        let d = &self.d;
        let c = &d.rules;
        require(
            c.pth_file_diameter.tool() || self.proc.buildup == 0 && d.through_um.is_some(),
            "finished hole file requires explicit mechanical stack",
        )?;
        require(
            c.mask_dam_um
                .is_none_or(|v| (self.proc.mask_bridge..=5000).contains(&v))
                && (c.through_opening_um.is_none() || d.through_um.is_some()),
            "mask dam or missing through via dimensions",
        )?;
        require(
            c.plane_web_um
                .is_none_or(|v| !d.planes.is_empty() && (self.proc.min_line..=5000).contains(&v))
                && c.plane_fanout.iter().all(|net| {
                    self.proc.buildup == 0
                        && d.through_um.is_some()
                        && net != &d.ground
                        && self.plane(net).is_some()
                        && self.nets.contains_key(net)
                }),
            "plane web or fanout supply",
        )?;
        require(
            c.power.is_none() == c.width_um.is_empty()
                && c.power.as_ref().is_none_or(Value::is_object)
                && c.width_um.iter().all(|(k, &n)| {
                    self.nets.contains_key(k)
                        && between(n)
                        && (d.line..=6000).contains(&n)
                        && !d.coupled.iter().any(|pair| pair.nets.contains(k))
                }),
            "power declaration, width or pair conflict",
        )?;
        require(
            c.pair_width_um.iter().all(|(net, &width)| {
                between(width)
                    && (d.line..=5000).contains(&width)
                    && d.coupled.iter().any(|pair| {
                        &pair.nets[0] == net
                            && pair.nets.iter().all(|rail| {
                                width
                                    .checked_add(self.spacing(rail))
                                    .is_some_and(|n| pair.pitch >= n)
                            })
                    })
            }),
            "unknown pair, pitch or width",
        )?;
        let valid = |p: Pt, size: Pt| {
            between(size.0)
                && between(size.1)
                && p.0 >= 0
                && p.0 <= d.size.0
                && p.1 >= 0
                && p.1 <= d.size.1
        };
        let parts: Map<_, _> = d.parts.iter().map(|a| (&a.id, a)).collect();
        require(
            c.fixed
                .iter()
                .chain(c.rotation.keys())
                .chain(c.window.keys())
                .chain(c.heat.keys())
                .all(|k| parts.contains_key(k))
                && d.locked
                    .iter()
                    .chain(c.priority.keys())
                    .chain(c.clearance.keys())
                    .all(|k| self.nets.contains_key(k))
                && c.clearance.values().all(|n| (d.gap..=2000).contains(n))
                && c.exclusion.iter().all(|&(l, p, size)| {
                    l >= 1 && l <= self.n() && !d.planes.contains_key(&l) && valid(p, size)
                })
                && c.no_body
                    .iter()
                    .all(|&(l, p, size, h)| (l == 1 || l == self.n()) && valid(p, size) && h >= 0),
            "constraint target",
        )?;
        for (i, u) in d.parts.iter().enumerate() {
            let (s, l) = self.bodies[i];
            let h = u.package.as_ref().map_or_else(
                || lib["entries"][&u.mpn]["height"].as_i64().unwrap_or(0) as i32,
                |p| p.height,
            );
            require(
                c.rotation.get(&u.id).is_none_or(|r| {
                    r.contains(&u.rot) && r.iter().all(|x| matches!(x, 0 | 90 | 180 | 270))
                }) && c.window.get(&u.id).is_none_or(|&(lo, hi)| {
                    s.lo.0 >= lo.0 && s.hi.0 <= hi.0 && s.lo.1 >= lo.1 && s.hi.1 <= hi.1
                }) && c
                    .no_body
                    .iter()
                    .all(|&(face, p, size, z)| l != face || h <= z || !s.touches(block(p, size))),
                &format!("assembly {}", u.id),
            )?
        }
        require(
            c.attract
                .iter()
                .all(|(x, y, w)| parts.contains_key(x) && parts.contains_key(y) && *w <= 10000)
                && c.heat.values().all(|&v| v <= 100000),
            "placement weight",
        )?;
        arrange::verify(self)?;
        pair::validate(self)
    }
}
