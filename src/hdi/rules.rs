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
    /// All diameters are plated bores. On component thermal vias this
    /// dimension is inspected before the mandatory fill and copper cap.
    PlatedBeforeFill,
}

impl PthDiameter {
    pub fn finished(self, component: bool) -> bool {
        matches!(self, Self::Finished | Self::PlatedBeforeFill)
            || self == Self::FinishedLeads && component
    }

    pub fn tool(&self) -> bool {
        *self == Self::Tool
    }
}

/// Receiving limits for a plated mechanical via. These are drawing
/// requirements, never a representation of supplier approval or lot data.
#[derive(Clone, Copy, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ThroughInspection {
    wall_min_um: i32,
    hole_to_datum_axis_um: i32,
    layer_to_datum_axis_nm: i32,
    tool_plus_um: i32,
    finished_plus_minus_um: i32,
    land_loss_um: i32,
    ring_min_um: i32,
    mask_to_copper_axis_um: i32,
    dam_min_um: i32,
    xray_alignment: bool,
    tight_panel_tooling: bool,
    green_ldi: bool,
}

impl ThroughInspection {
    pub(super) fn fits(&self, [tool, bore, land]: [i32; 3], minimum: i32) -> bool {
        if !self.tight_panel_tooling
            || !self.xray_alignment
            || !self.green_ldi
            || !(1..=500_000).contains(&self.layer_to_datum_axis_nm)
            || !(0..=500).contains(&self.land_loss_um)
            || ![
                self.wall_min_um,
                self.hole_to_datum_axis_um,
                self.tool_plus_um,
                self.finished_plus_minus_um,
                self.ring_min_um,
                self.mask_to_copper_axis_um,
                self.dam_min_um,
            ]
            .into_iter()
            .all(|v| (1..=500).contains(&v))
            || !(1..=5000).contains(&land)
            || !(1..land).contains(&tool)
            || !(1..tool).contains(&bore)
            || !(1..=bore).contains(&minimum)
            || tool - bore < 2 * self.wall_min_um
            || bore - self.finished_plus_minus_um < minimum
        {
            return false;
        }
        // Bound the tool cut and the plated bore separately. Sum two
        // independent axis errors before taking a radial distance. Keep
        // sub-micrometre registration and the final comparison exact.
        let axis_nm = i64::from(self.hole_to_datum_axis_um * 1000 + self.layer_to_datum_axis_nm);
        let max_cut = (tool + self.tool_plus_um).max(bore + self.finished_plus_minus_um);
        let spare_nm =
            i64::from(land - max_cut - 2 * (self.land_loss_um + self.ring_min_um)) * 1000;
        spare_nm >= 0 && spare_nm * spare_nm >= 8 * axis_nm * axis_nm
    }

    pub(super) fn drawing(&self) -> Value {
        json!({"limits":self, "scope":"routed_covered_through", "finish":"ENIG",
            "diameter":"finished", "diameter_reduction":false,
            "inspection":["xray_layer_targets","tool_log","finished_bore","microsection",
                          "copper_annulus_each_layer","mask_aoi_both_faces"],
            "factory_acceptance":null,"production_release":false})
    }
}

/// Limits on the *combined* edge displacement on the manufactured
/// article. Independent of nominal machine accuracy. All terms include
/// registration, growth or loss and measurement uncertainty. No term is
/// a claim about actual production, yield or supplier approval.
#[derive(Clone, Copy, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ArtworkInspection {
    pub wall_min_um: i32,
    pub finished_plus_minus_um: i32,
    datum_axis_um: i32,
    min_ring_um: i32,
    max_ring_loss_um: i32,
    mask_edge_budget_nm: i32,
    min_hole_copper_nm: i32,
    min_hole_gap_nm: i32,
    min_trace_gap_nm: [i32; 2],
    min_web_um: i32,
}

impl ArtworkInspection {
    // The copper between two antipads is a conductor. Etch removes
    // material from both edges. Round up the required final dimension.
    pub(super) fn plane_web(&self, etch: i32) -> i32 {
        let line = self.min_trace_gap_nm[0];
        line / 1000 + i32::from(line % 1000 != 0) + 2 * etch
    }

    pub(super) fn fits(&self, [tool, bore, land]: [i32; 3], min: i32) -> bool {
        let q = *self;
        (1..=5000).contains(&land) && (1..land).contains(&tool) && (1..tool).contains(&bore)
            && (1..=bore).contains(&min)
            && (25..=500).contains(&q.wall_min_um) && (1..=500).contains(&q.finished_plus_minus_um)
            && (1..=500).contains(&q.datum_axis_um) && (50..=500).contains(&q.min_ring_um)
            && (1..=500).contains(&q.max_ring_loss_um) && (1..=500).contains(&q.min_web_um)
            && (1..=500000).contains(&q.mask_edge_budget_nm)
            && (1..=2_000_000).contains(&q.min_hole_copper_nm)
            && (1..=2_000_000).contains(&q.min_hole_gap_nm)
            && q.min_trace_gap_nm.iter().all(|n|(1..=2_000_000).contains(n))
            && tool-bore >= 2*q.wall_min_um
            && bore-q.finished_plus_minus_um >= min
            // Include the largest finished opening plus BOTH wall minima.
            // The joint limit still applies at that endpoint. A via can
            // satisfy all scalar hole tolerances yet fail at a layer.
            && q.finished_plus_minus_um + 2*q.wall_min_um <= tool-bore + 2*q.max_ring_loss_um
            && land-tool>=2*(q.min_ring_um+q.max_ring_loss_um)
    }
    pub(super) fn mask(&self, land: Pt, aperture: Pt) -> bool {
        let d = aperture.minus(land);
        i64::from(d.0.min(d.1)) * 500 >= i64::from(self.mask_edge_budget_nm)
    }

    pub(super) fn drawing(&self) -> Value {
        json!({"limits":self,"scope":"customer_acceptance_drawing","finish":"ENIG","color":"green",
            "diameter":"plated_before_tent_or_fill","reduce_finished_vias":false,
            "procurement":{"performance_reference":"IPC-6012F","class_requested":3,
               "criteria":["3.4.2","3.6.2.9","3.7.1"],"compliance_claimed":false,
               "performance_conformance_required":true,"standard_service_substitution":false,
               "mask_class":"IPC-SM-840 H","agreement_required_below_pitch_um":650,
               "fine_pitch_encroachment_um":0,"acceptance_on_actual_edges":true,
               "require_signed_drawing_before_build":true,"require_as_built_report":true,
               "allow_local_annular_loss":false,"allow_mask_encroachment":false,
               "allow_exposed_foreign_copper":false,"allow_missing_web":false,
               "inspect_mask_to_copper_both_faces":true,"check_before_fill":true,
               "reject_if_uncertainty_crosses_limit":true},
            "ring":"Worst tool and plated edge to actual pad edge at every layer. Include hole growth, eccentricity, registration, etch and metrology in one radial loss.",
            "mask":"Inspect actual openings against exposed pads, test contacts and foreign copper on both faces. No encroachment, extra exposure or removed webs. Count registration, edge variation and metrology together.",
            "inspect":["tool_and_datum_log","layer_overlay_each_hole","bore_and_wall_before_fill",
                "cross_section","copper_aoi","mask_aoi_both_faces","electrical_test"],
            "hold":["supplier_review","fine_pitch_agreement","combined_registration","incoming_inspection"],
            "standard_tolerances_sufficient":false,"acceptance_required":true,
            "supplier_approval":null,"lot_measurement":null,"production_release":false})
    }
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ArtworkSource {
    pub sha256: String,
    pub entry: u16,
}

/// A single pin legend or up to four groups sharing one wire-order contract.
#[derive(Clone, Serialize, Deserialize)]
#[serde(untagged)]
pub enum Pinout {
    One(Vec<String>),
    Groups(Vec<Vec<String>>),
}

impl Default for Pinout {
    fn default() -> Self {
        Self::One(Vec::new())
    }
}

impl Pinout {
    pub fn groups(&self) -> &[Vec<String>] {
        match self {
            Self::One(v) if v.is_empty() => &[],
            Self::One(v) => std::slice::from_ref(v),
            Self::Groups(group) => group,
        }
    }
    pub fn is_empty(&self) -> bool {
        self.groups().is_empty()
    }
}

#[derive(Clone, Serialize, Deserialize, Default)]
#[serde(default, deny_unknown_fields)]
pub struct Rules {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub artwork_source: Option<ArtworkSource>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub artwork_inspection: Option<ArtworkInspection>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub through_inspection: Option<ThroughInspection>,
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
    #[serde(skip_serializing_if = "Map::is_empty")]
    pub width_um: Map<String, i32>,
    /// Fixed return width on inner signal layers. Back bridges also use
    /// this width unless a pour pitch sets a lower limit on the back.
    #[serde(
        default,
        skip_serializing_if = "Option::is_none",
        deserialize_with = "npth_rule"
    )]
    pub ground_fill_width_um: Option<i32>,
    /// Pitch for overlapping inner ground strokes. Every diagonal overlap
    /// must retain one trace width and non-neighbours must clear the gap.
    #[serde(
        default,
        skip_serializing_if = "Option::is_none",
        deserialize_with = "npth_rule"
    )]
    pub ground_pour_pitch_um: Option<i32>,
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
    /// Optional soft preference for neighboring components sharing a row or column.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub row_weight: Option<u8>,
    /// Relative, same-rotation placement of components serving repeated ports.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub repeat_weight: Option<u8>,
    /// Keep a body with tolerance clear of foreign exposed solder lands.
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub guard_mounts: bool,
    #[serde(skip_serializing_if = "Map::is_empty")]
    pub port_labels: Map<String, String>,
    #[serde(skip_serializing_if = "Pinout::is_empty")]
    pub port_pinout: Pinout,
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
            && self.through_inspection.is_none()
            && self.artwork_inspection.is_none()
            && self.artwork_source.is_none()
            && self.edge_um.is_none()
            && self.npth_clearance_um.is_none()
            && self.probe_opening_um.is_none()
            && self.drill_reserve_um.is_none()
            && self.through_opening_um.is_none()
            && self.mask_dam_um.is_none()
            && self.plane_web_um.is_none()
            && self.plane_fanout.is_empty()
            && self.ground_fill_width_um.is_none()
            && self.ground_pour_pitch_um.is_none()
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
            && self.row_weight.is_none()
            && self.repeat_weight.is_none()
            && !self.guard_mounts
            && self.port_labels.is_empty()
            && self.port_pinout.is_empty()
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
        if let Some(pair) = self
            .d
            .diff_pairs
            .iter()
            .find(|p| p.nets.iter().any(|n| n == k))
        {
            return pair.width_um;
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
            c.artwork_inspection.is_some() == c.artwork_source.is_some(),
            "unpaired drawing and source",
        )?;
        if let Some(art) = c.artwork_inspection {
            let minimum = d.min_finished_um.unwrap_or(0);
            require(
                self.proc.buildup == 0
                    && c.through_inspection.is_none()
                    && c.through_opening_um.is_none()
                    && d.through_um.is_some_and(|v| art.fits(v, minimum))
                    && art.min_ring_um >= self.proc.ring
                    && art.min_web_um >= self.proc.mask_bridge
                    && [d.line, d.gap].into_iter().zip(art.min_trace_gap_nm).all(
                        |(value, limit)| {
                            (i64::from(value) - 2 * i64::from(self.proc.etch)) * 1000
                                >= i64::from(limit)
                        },
                    )
                    && art.min_hole_gap_nm >= 1000 * self.proc.hole_gap
                    && art.mask_edge_budget_nm >= 1000 * self.proc.registration
                    && art.mask(Pt(500, 500), Pt(c.probe_opening(), c.probe_opening()))
                    && self.pins.iter().all(|p| {
                        p.land.as_ref().is_some_and(|a| {
                            !a.smd && a.pth_um.is_none() && art.mask(a.size, a.mask)
                        })
                    })
                    && if self.fixed_barrels().is_empty() {
                        c.pth_file_diameter == PthDiameter::Finished
                    } else {
                        c.pth_file_diameter == PthDiameter::PlatedBeforeFill
                            && self.fixed_barrels().iter().all(|(_, v)| {
                                v.vip
                                    && v.filled
                                    && v.capped
                                    && art.fits([v.tool, v.finished, v.land], minimum)
                            })
                    },
                "artwork or barrel outside inspection limits",
            )?;
        }
        if let Some(inspect) = c.through_inspection {
            require(
                c.pth_file_diameter == PthDiameter::Finished
                    && c.through_opening_um.is_none()
                    && c.mask_dam_um.is_some_and(|v| v >= inspect.dam_min_um)
                    && d.through_um
                        .is_some_and(|via| inspect.fits(via, d.min_finished_um.unwrap_or(0)))
                    && self.fixed_barrels().is_empty(),
                "through drawing outside inspection limits",
            )?;
        }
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
            c.ground_pour_pitch_um.is_none_or(|p| {
                (100..=1600).contains(&p)
                    && c.ground_fill_width_um.is_some_and(|w| {
                        (d.line..=1600).contains(&w)
                            && w % 2 == 0
                            && 2 * p >= w + d.gap
                            && i64::from(w - d.line).pow(2) >= 2 * i64::from(p).pow(2)
                    })
            }),
            "invalid ground pour pitch",
        )?;
        require(
            c.ground_fill_width_um.is_none_or(|w| {
                between(w)
                    && (d.line..=1600).contains(&w)
                    && c.power.is_none()
                    && self.nets.contains_key(&d.ground)
                    && self.plane(&d.ground).is_some()
                    && (2..self.n()).any(|l| !d.planes.contains_key(&l))
                    && !d.coupled.iter().any(|pair| pair.nets.contains(&d.ground))
                    && !d.locked.contains(&d.ground)
            }),
            "invalid ground fill width",
        )?;
        require(
            (c.power.is_none() == c.width_um.is_empty()
                || (!d.diff_pairs.is_empty() && c.power.is_none()))
                && c.power.as_ref().is_none_or(Value::is_object)
                && c.width_um.iter().all(|(k, &n)| {
                    self.nets.contains_key(k)
                        && between(n)
                        && (d.line..=6000).contains(&n)
                        && !d.coupled.iter().any(|pair| pair.nets.contains(k))
                        && !d.diff_pairs.iter().any(|pair| pair.nets.contains(k))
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
            body_dim(size.0)
                && body_dim(size.1)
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
