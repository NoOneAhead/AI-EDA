//! Bind abstract roles to real pads, generate DSL and keep the reverse requirement index.
use super::*;
pub struct Proposal {
    pub code: String,
    pub rule: String,
    pub notes: Value,
    pub metrics: Value,
}
#[derive(Default)]
pub struct Hardware {
    counters: BTreeMap<String, usize>,
    parts: Vec<(String, Part, String)>,
    nets: BTreeMap<String, Vec<String>>,
    pins: BTreeMap<String, String>,
    directives: Vec<String>,
    pub loads: Vec<Value>,
    pub notes: Value,
    extra: Vec<Value>,
}
impl Hardware {
    pub fn record(&mut self, id: &str, v: Value) {
        self.notes["library"][id] = json!([v["revision"], v["sha256"]]);
    }
    pub fn add(&mut self, p: &Part, prefix: &str, why: &str) -> Res<String> {
        let n = self.counters.entry(prefix.into()).or_default();
        *n += 1;
        let id = format!("{prefix}{n}");
        self.parts.push((id.clone(), p.clone(), why.into()));
        self.notes["parts"][&id] = json!({"mpn":p.id(),"why":why,"revision":p.dev.raw["revision"],"device":p.dev.digest,"model":p.model["sha256"],"sources":p.dev.raw["sources"]});
        Ok(id)
    }
    pub fn wire(&mut self, id: &str, pin: &str, net: &str) {
        let key = format!("{id}.{pin}");
        self.pins.insert(key.clone(), net.into());
        self.nets.entry(net.into()).or_default().push(key)
    }
    pub fn role(&mut self, id: &str, pin: &str, role: &str) {
        self.directives.push(format!("pin {id}.{pin} = {role}"))
    }
    pub fn passive(&mut self, p: &Part, a: &str, b: &str, why: &str) -> Res<String> {
        let id = self.add(p, &p.role, why)?;
        self.wire(&id, "1", a);
        self.wire(&id, "2", b);
        Ok(id)
    }
    pub fn decouple(&mut self, id: &str, p: &Part, s: &Stock) -> Res<()> {
        self.record("bypass", template("bypass")?);
        for c in &p.dev.bypass {
            let pin = format!("{id}.{}", c.power);
            let net = self.pins.get(&pin).ok_or("E_PORT bypass")?.clone();
            let v = electric::ir::num(&json!(c.value), "F")?;
            let cap = self.passive(s.exact("C", v, 5.5)?, &net, "GND", &format!("bypass {pin}"))?;
            self.directives.push(format!("bypass {cap}.1 = {pin}"));
        }
        Ok(())
    }
    pub fn header(&mut self, s: &Stock, nets: &[&str], why: &str) -> Res<String> {
        let p = s.find("connector", |p| {
            p.dev.pins.len() >= nets.len()
                && p.dev.pins.len()
                    == if nets.len() <= 4 {
                        4
                    } else if nets.len() <= 6 {
                        6
                    } else {
                        12
                    }
        })?;
        let id = self.add(p, "J", why)?;
        for (i, &net) in nets.iter().enumerate() {
            self.wire(&id, &(i + 1).to_string(), net)
        }
        self.notes["headers"][why] = json!({"id":id,"pins":nets});
        Ok(id)
    }
    pub fn base(x: &Intent, s: &Stock) -> Res<Self> {
        let mut h = Self::default();
        let convert = x.rail != x.supply;
        let rail = if convert { "VIN" } else { "VCC" };
        let input = if x.kind == "mcu" { "VCC" } else { "IN" };
        h.header(s, &[rail, "GND", input, "GND"], "supply")?;
        h.role("J1", "1", &format!("source({}V)", x.supply));
        h.role("J1", "2", "ground");
        if convert {
            h.record("ldo", template("ldo")?);
            let p = s.find("ldo", |p| {
                p.model["parameters"]["vout_v"] == x.rail
                    && p.dev
                        .range_mv
                        .is_some_and(|(a, b)| (a..=b).contains(&((1000. * x.supply) as u32)))
                    && p.model["branches"][0]["dropout"]
                        .as_f64()
                        .is_some_and(|d| x.supply - x.rail >= d)
            })?;
            let id = h.add(p, "U", "supply -> rail")?;
            for (a, b) in [("IN", "VIN"), ("EN", "VIN"), ("GND", "GND"), ("OUT", "VCC")] {
                h.wire(&id, a, b)
            }
            h.decouple(&id, p, s)?;
            h.notes["source"] = json!([format!("{id}.OUT"), format!("{id}.GND")]);
        } else {
            h.notes["source"] = json!(["J1.1", "J1.2"])
        }
        Ok(h)
    }
    pub fn io(&mut self, x: &Intent, s: &Stock, reference: bool, driver: &str) -> Res<()> {
        self.role("J1", "3", "output");
        self.header(
            s,
            &["OUT", "GND", if reference { "REF" } else { "VCC" }, "GND"],
            "output",
        )?;
        self.notes["trace"] = json!({"from":driver,"to":"J2.1","net":"OUT"});
        let input = if x.rs > 0. {
            self.extra.push(json!(["SourceR", "R", "STIM", "IN", x.rs]));
            "STIM"
        } else {
            "IN"
        };
        self.extra.push(json!(["Stimulus","V",input,"GND",x.bias,{"ac":1,"wave":{"type":"sine","frequency":x.freq(),"amplitude":x.peak}}]));
        self.extra.push(json!(["Load", "R", "OUT", "GND", x.load]));
        self.notes["input"] = json!(input);
        Ok(())
    }
    pub fn finish(mut self, x: &Intent, rule: String, margin: f64) -> Res<Proposal> {
        let [w, h] = x.size;
        let mut src = format!(
            "# intent v1, {rule}, dimensions in mm\nboard generated = rect({w:.3}mm,{h:.3}mm) | layers({})\n",
            x.layers
        );
        if x.layers == 4 {
            src += "layer L1 signal ref=L2\nlayer L2 ground net=GND\nlayer L3 power net=VCC\nlayer L4 signal ref=L3\ndielectric L1 thickness=0.18mm er=4.2\ndielectric L2 thickness=1.10mm er=4.2\ndielectric L3 thickness=0.18mm er=4.2\n"
        }
        src += &format!("rules{} angles=45 strategy=balanced\n", x.rules);
        let width = x.raw["board"]
            .get("width")
            .map(|v| intent::scalar(v, "m"))
            .transpose()?
            .unwrap_or(0.0002)
            * 1000.;
        let gap = x.raw["board"]
            .get("gap")
            .map(|v| intent::scalar(v, "m"))
            .transpose()?
            .unwrap_or(0.0002)
            * 1000.;
        let rails = if x.rail == x.supply {
            "VCC,GND"
        } else {
            "VIN,VCC,GND"
        };
        src += &format!(
            "class rail power width={:.3}mm gap={gap:.3}mm = {rails}\n",
            width.max(0.25)
        );
        if self.nets.contains_key("OSCIN") {
            src += &format!(
                "class clk signal width={width:.3}mm gap={gap:.3}mm = OSCIN,OSCOUT\nhard top OSCIN,OSCOUT\nhard length OSCIN max=16mm\nhard length OSCOUT max=16mm\n"
            )
        }
        let mut nc = vec![];
        let mut unique = BTreeSet::new();
        let mut rank = 0;
        let loc = &x.raw["board"]["locations"];
        if !loc.is_null() {
            for k in loc.as_object().ok_or("E_ARGUMENT locations")?.keys() {
                if self.notes["headers"].get(k).is_none() {
                    return Err(format!("E_PORT missing header {k}"));
                }
            }
        }
        for (id, p, why) in &self.parts {
            let pose = if id.starts_with('J')
                && let Some(a) = loc.get(why)
            {
                let mm = |i: usize| intent::scalar(&a[i], "m").map(|x| x * 1000.);
                match a.as_array().map(Vec::len) {
                    Some(2) => format!("at({:.3}mm,{:.3}mm)", mm(0)?, mm(1)?),
                    Some(4) => format!(
                        "auto({:.3}mm,{:.3}mm,{:.3}mm,{:.3}mm)",
                        mm(0)?,
                        mm(1)?,
                        mm(2)?,
                        mm(3)?
                    ),
                    _ => return Err("E_ARGUMENT header location".into()),
                }
            } else if p.role == "mcu" && p.dev.pins.len() > 16 {
                format!(
                    "auto({:.3}mm,{:.3}mm,{:.3}mm,{:.3}mm)",
                    w * 0.25,
                    h * 0.25,
                    w * 0.75,
                    h * 0.75
                )
            } else if id.starts_with('J') && x.kind != "mcu" {
                let (l, r) = if id == "J1" {
                    (0., w * 0.29)
                } else {
                    (w * 0.71, w)
                };
                format!("auto({l:.3}mm,0mm,{r:.3}mm,{h:.3}mm)")
            } else {
                "auto()".into()
            };
            self.notes["placement"][id] = json!([pose, why]);
            src += &format!("{id} = device(\"{}\") | {pose}\n", p.id());
            unique.insert(p.id());
            rank += p.rank;
            for (i, (label, _)) in p.dev.pins.iter().enumerate() {
                let name = format!("{id}.{label}");
                let number = format!("{id}.{}", i + 1);
                if !self.pins.contains_key(&name) && !self.pins.contains_key(&number) {
                    nc.push(number)
                }
            }
        }
        for a in self.directives {
            src += &format!("{a}\n")
        }
        for (n, p) in &self.nets {
            if p.len() < 2 {
                return Err(format!("E_PORT isolated {n}"));
            }
            src += &format!("net {n} = [{}]\n", p.join(","))
        }
        if !nc.is_empty() {
            src += &format!("nc = [{}]\n", nc.join(","))
        }
        if x.layers == 2 {
            src += "pour GND = bottom\n"
        }
        self.notes["nets"] = json!(self.nets);
        self.notes["loads"] = json!(self.loads);
        let mode = if x.kind == "mcu" {
            "interface review, internal MCU behavior excluded"
        } else {
            "low frequency linear nominal, external resistive load"
        };
        src += &format!("#@ {}\n", json!({"mode":mode,"extra":self.extra}));
        let n = self.parts.len();
        let metrics = json!({"parts":n,"bom":unique.len(),"preference":rank,"proxy":n+unique.len(),"margin":margin,"area":w*h,"layers":x.layers});
        Ok(Proposal {
            code: src,
            notes: self.notes,
            rule,
            metrics,
        })
    }
}
