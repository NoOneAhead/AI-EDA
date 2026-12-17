use super::*;
#[derive(Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Debug)]
#[serde(rename_all = "snake_case")]
pub enum Drill {
    Through,
    Laser,
    Blind,
    Buried,
}
#[derive(Clone, Serialize, Deserialize, PartialEq, Eq, Debug)]
#[serde(deny_unknown_fields)]
pub struct Padstack {
    pub at: Pt,
    pub first: usize,
    pub last: usize,
    pub tool: i32,
    pub finished: i32,
    pub plate: i32,
    pub land: i32,
    pub anti: i32,
    pub drill: Drill,
    #[serde(default)]
    pub filled: bool,
    #[serde(default)]
    pub capped: bool,
    #[serde(default)]
    pub vip: bool,
    #[serde(default)]
    pub nfp: Set<usize>,
    #[serde(default)]
    pub backdrill: Option<usize>,
}
pub type Via = Padstack;
impl Padstack {
    pub(super) fn accepts_opening(&self, layers: usize, diameter: i32) -> bool {
        self.drill == Drill::Through
            && self.first == 1
            && self.last == layers
            && !self.filled
            && !self.capped
            && !self.vip
            && self.nfp.is_empty()
            && self.backdrill.is_none()
            && between(diameter)
            && (self.tool..=self.land).contains(&diameter)
    }
    pub fn layers(&self) -> std::ops::RangeInclusive<usize> {
        crate::stack::ViaStack {
            first: self.first,
            last: self.last,
            diameter: self.land,
            drill: self.finished,
        }
        .layers()
    }
    pub fn pad(&self, l: usize) -> i32 {
        if self.nfp.contains(&l) {
            self.tool
        } else {
            self.land
        }
    }
    pub fn step(&self) -> &'static str {
        match self.drill {
            Drill::Through => "finished_core_mechanical",
            Drill::Buried => "inner_core_before_build_up",
            Drill::Laser => "build_up_laser_fill_plate",
            Drill::Blind => "controlled_depth_mechanical",
        }
    }
}
#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Process {
    pub buildup: usize,
    pub min_line: i32,
    pub min_gap: i32,
    pub etch: i32,
    pub mask_bridge: i32,
    pub registration: i32,
    pub ring: i32,
    pub min_tool: i32,
    pub laser_min: i32,
    pub aspect_milli: i32,
    pub laser_aspect_milli: i32,
    pub stagger: i32,
    pub stacked: bool,
    pub hole_gap: i32,
    pub evidence: Value,
}
impl Board {
    pub fn via(&self, p: Pt, laser_layer: Option<usize>) -> Via {
        let n = self.n();
        let micro = laser_layer.is_some();
        let (a, z, t, f, d) = if let Some(l) = laser_layer {
            if l == 1 {
                (1, 2, 100, 70, 250)
            } else {
                (n - 1, n, 100, 70, 250)
            }
        } else {
            let [tool, finished, land] = self.d.through_um.unwrap_or([240, 200, 400]);
            (1, n, tool, finished, land)
        };
        Via {
            at: p,
            first: a,
            last: z,
            tool: t,
            finished: f,
            plate: (t - f) / 2,
            land: d,
            anti: (d + 2 * self.d.gap).max(t + 2 * self.proc.hole_gap),
            drill: if micro { Drill::Laser } else { Drill::Through },
            filled: micro,
            capped: micro,
            vip: micro,
            nfp: Set::new(),
            backdrill: None,
        }
    }
    pub fn depth(&self, v: &Via) -> i32 {
        self.d.dielectric[v.first - 1..v.last - 1]
            .iter()
            .sum::<i32>()
            + self.d.copper[v.first - 1..v.last].iter().sum::<i32>()
    }
    pub fn validate(&self, v: &Via) -> Res<()> {
        self.check_barrel(v, false)
    }
    pub(super) fn check_barrel(&self, v: &Via, component: bool) -> Res<()> {
        let p = &self.proc;
        let n = self.n();
        if !component && let Some(diameter) = self.d.rules.through_opening_um {
            require(
                self.d.through_um.is_some() && v.accepts_opening(n, diameter),
                "routed through mask opening",
            )?;
        }
        require(
            self.d.min_finished_um.is_none_or(|min| v.finished >= min),
            "minimum finished bore",
        )?;
        if v.drill == Drill::Through && !component {
            require(
                self.d
                    .through_um
                    .is_none_or(|spec| spec == [v.tool, v.finished, v.land]),
                "through via contract",
            )?;
        }
        require(v.first > 0 && v.first < v.last && v.last <= n, "span")?;
        require(
            [v.tool, v.finished, v.land, v.anti]
                .into_iter()
                .all(between)
                && (12..=80).contains(&v.plate)
                && v.finished + 2 * v.plate == v.tool,
            "bore or plating",
        )?;
        require(
            v.land - v.tool >= 2 * (p.ring + p.registration)
                && v.anti >= v.land + 2 * self.d.gap
                && v.anti >= v.tool + 2 * p.hole_gap,
            "annulus or antipad",
        )?;
        require(v.nfp.iter().all(|&i| v.first < i && i < v.last), "end land")?;
        require(!v.capped || v.filled, "capped without fill")?;
        require(!v.vip || (v.filled && v.capped), "open via in pad")?;
        require(v.backdrill.is_none(), "backdrill not qualified")?;
        let outer = v.first == 1 || v.last == n;
        if v.drill == Drill::Laser {
            require(
                v.last == v.first + 1 && (v.first <= p.buildup || n - v.first <= p.buildup),
                "laser sequence",
            )?;
            require(
                v.tool >= p.laser_min
                    && v.capped
                    && v.filled
                    && self.d.dielectric[v.first - 1] * 1000 <= v.tool * p.laser_aspect_milli,
                "laser aspect or cap",
            )?;
        } else {
            require(
                v.tool >= p.min_tool && self.depth(v) * 1000 <= v.tool * p.aspect_milli,
                "mechanical aspect",
            )?;
            require(
                match v.drill {
                    Drill::Through => v.first == 1 && v.last == n,
                    Drill::Blind => p.buildup > 0 && outer && (v.first > 1 || v.last < n),
                    Drill::Buried => {
                        p.buildup > 0
                            && v.first == p.buildup + 1
                            && v.last == n - p.buildup
                            && !outer
                    }
                    _ => false,
                },
                "mechanical span",
            )?;
        }
        Ok(())
    }
    pub fn compatible(&self, a: &Via, b: &Via) -> bool {
        if a.last < b.first || b.last < a.first {
            return true;
        }
        let sep = a.at.d2(b.at);
        if a.last == b.first || b.last == a.first {
            if sep == 0 {
                return self.proc.stacked && a.capped && b.capped;
            }
            if sep < i64::from(self.proc.stagger).pow(2) {
                return false;
            }
        }
        let reserve = self.d.rules.drill_reserve_um.unwrap_or(0);
        if reserve > 0 {
            let twice =
                i64::from(a.tool) + i64::from(b.tool) + 2 * i64::from(self.proc.hole_gap + reserve);
            return sep * 4 >= twice.pow(2);
        }
        sep >= i64::from((a.tool + b.tool) / 2 + self.proc.hole_gap).pow(2)
    }
}
