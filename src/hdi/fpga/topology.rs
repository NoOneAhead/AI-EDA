//! Construct a single-rail FPGA assembly from audited terminal groups.
use super::*;
use assembly::{Assignment, port};

#[derive(Deserialize)]
pub(super) struct Device {
    pub mpn: String,
    pub limits: Value,
    pub required: Map<String, String>,
    pub clock: Vec<usize>,
    pub banks: Map<String, Bank>,
    defaults: Vec<Bias>,
    decoupling: Vec<Bypass>,
    nc: Vec<usize>,
    reserved_open: Vec<usize>,
}
#[derive(Deserialize)]
pub(super) struct Bank {
    voltage_v: f64,
    gpio_pool: Vec<usize>,
}
#[derive(Deserialize)]
struct Bias {
    signal: String,
    pin: usize,
    rail: String,
    ohm: u32,
}
#[derive(Deserialize)]
struct Bypass {
    pins: Vec<usize>,
    rail: String,
    return_net: String,
    near_pin_nf: u32,
    bulk_uf: u32,
    bulk_count: usize,
    high_load_bulk_count: usize,
}
pub(super) struct Circuit {
    pub a: Assembly,
    pub near: Vec<Value>,
    pub attract: Vec<Value>,
}

pub(super) fn parts() -> Res<Book> {
    let mut book = Book::read("fpga", "FpgaParts/1")?;
    for (dir, schema, sizes) in [
        ("can485", "Can485Parts/1", &[2, 3, 4][..]),
        ("bga", "BgaParts/1", &[5, 9]),
        ("analog", "AnalogParts/1", &[6]),
    ] {
        let mut b = Book::read(dir, schema)?;
        for n in sizes {
            let mpn = header(*n);
            let p = b.parts.remove(&mpn).ok_or("E_HEADER missing size")?;
            require(book.parts.insert(mpn, p).is_none(), "duplicate connector")?;
        }
    }
    book.parts.extend(
        Book::read("ddr", "DdrParts/1")?
            .parts
            .into_iter()
            .filter(|(_, p)| {
                p.parameters.get("r_ohm").is_some() || p.parameters.get("c_f").is_some()
            }),
    );
    Ok(book)
}
fn header(n: usize) -> String {
    format!("TSM-1{n:02}-01-L-SV")
}

impl Device {
    pub fn resources(&self, book: &Book, r: &Request) -> Res<Vec<banks::Pin>> {
        let chip = book.get(&self.mpn)?;
        let mut occupied = Set::new();
        let mut claim = |p: usize| {
            require(
                (1..=chip.pads_um.len()).contains(&p) && occupied.insert(p),
                "pin role conflict",
            )
        };
        for k in self.required.keys() {
            let p = k.parse::<usize>().map_err(|_| "E_PIN ordinal")?;
            require(p.to_string() == *k, "pin format")?;
            claim(p)?;
        }
        for &p in self.clock.iter().chain(&self.nc).chain(&self.reserved_open) {
            claim(p)?;
        }
        require(!self.clock.is_empty(), "no clock inputs")?;
        let mut pins = vec![];
        for (bank, desc) in &self.banks {
            require(desc.voltage_v == r.supply_v, "bank voltage")?;
            for &index in &desc.gpio_pool {
                claim(index)?;
                let [x, y, _, _] = chip.pads_um[index - 1];
                pins.push(banks::Pin {
                    index,
                    bank: bank.clone(),
                    at: Pt(x, y),
                });
            }
        }
        require(
            chip.pads_um.len() == occupied.len(),
            "unclassified package pins",
        )?;
        Ok(pins)
    }
    pub fn assemble(
        &self,
        book: &Book,
        r: &Request,
        pins: &[banks::Choice],
        clock: usize,
    ) -> Res<Circuit> {
        let mut a = Assembly::default();
        let mut assign = self.required.clone();
        let rail = "V33";
        let ground = "GND";
        let max = number(&self.limits, "maximum_v")?;
        port(
            &mut a,
            book,
            "JPWR",
            &header(2),
            &[(rail, "source"), (ground, "source")],
        )?;
        port(
            &mut a,
            book,
            "JCLK",
            &header(2),
            &[("CLK", "output"), (ground, "passive")],
        )?;
        port(
            &mut a,
            book,
            "JTAG",
            &header(6),
            &[
                (rail, "passive"),
                ("TMS", "output"),
                ("TCK", "output"),
                ("TDI", "output"),
                ("TDO", "input"),
                (ground, "passive"),
            ],
        )?;
        require(
            self.clock.contains(&clock) && assign.insert(clock.to_string(), "CLK".into()).is_none(),
            "PCLK assignment",
        )?;
        let mut j = 0;
        for (group, chosen) in r.ports.iter().zip(pins) {
            let mut names = vec![];
            for (bit, p) in chosen.pins.iter().enumerate() {
                let net = format!("IO_{}_{bit}", group.name);
                require(
                    assign.insert(p.to_string(), net.clone()).is_none(),
                    "pin in use",
                )?;
                names.push(net);
            }
            let mut left = &names[..];
            while !left.is_empty() {
                let n = [8, 5, 4, 3, 2, 1]
                    .into_iter()
                    .find(|&n| n <= left.len())
                    .ok_or("E_HEADER width")?;
                let mut signals: Vec<_> =
                    left[..n].iter().map(|s| (s.as_str(), "passive")).collect();
                signals.push((ground, "passive"));
                j += 1;
                port(&mut a, book, &format!("J{j}"), &header(n + 1), &signals)?;
                left = &left[n..];
            }
        }
        let mut mapping = Assignment::default();
        for i in 1..=book.get(&self.mpn)?.pads_um.len() {
            mapping.pin(i, assign.get(&i.to_string()).map_or("", String::as_str))?;
        }
        a.add(book, "U1", &self.mpn, mapping)?;
        let mut near = vec![];
        let mut attract = vec![];
        for b in &self.defaults {
            require(
                self.required.get(&b.pin.to_string()) == Some(&b.signal)
                    && [rail, ground].contains(&b.rail.as_str()),
                "bias assignment",
            )?;
            let mpn = book.passive("r_ohm", &json!(b.ohm), max)?;
            let id = format!("R{}", b.pin);
            a.add(book, &id, mpn, Assignment::ordered(&[&b.signal, &b.rail]))?;
            near.push(json!([format!("{id}.1"), format!("U1.{}", b.pin), 10000]));
        }
        let mut bulk = 0;
        for c in &self.decoupling {
            require(
                c.rail == rail && c.return_net == ground && !c.pins.is_empty(),
                "bypass domain",
            )?;
            let pairs = [rail, ground];
            let vf =
                |units: u32, scale: f64| book.passive("c_f", &json!(f64::from(units) / scale), max);
            for p in &c.pins {
                require(
                    self.required.get(&p.to_string()).is_some_and(|x| x == rail),
                    "bypass target",
                )?;
                let id = format!("C{p}");
                a.add(
                    book,
                    &id,
                    vf(c.near_pin_nf, 1e9)?,
                    Assignment::ordered(&pairs),
                )?;
                near.push(json!([format!("{id}.1"), format!("U1.{p}"), 4500]));
            }
            let count = if r.high_load {
                c.high_load_bulk_count
            } else {
                c.bulk_count
            };
            require((1..=4).contains(&count), "bulk count")?;
            for i in 0..count {
                bulk += 1;
                let id = format!("CB{bulk}");
                a.add(book, &id, vf(c.bulk_uf, 1e6)?, Assignment::ordered(&pairs))?;
                attract.push(json!([id, format!("C{}", c.pins[i % c.pins.len()]), 12]));
            }
        }
        for mpn in a.bom.values().collect::<Set<_>>() {
            book.get(mpn)?.screen(150, 80, 250)?;
        }
        a.parts = assembly::mapped_parts(&a, &library()?)?;
        Ok(Circuit { a, near, attract })
    }
}
