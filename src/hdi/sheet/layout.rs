//! Two columns of pin blocks. Big packages continue on another column
//! instead of shrinking labels until the pin names become illegible.
use super::*;
pub(super) const WIDTH: usize = 2000;
pub(super) const HEIGHT: usize = 1414;
pub(super) const TOP: usize = 148;
pub(super) const BOTTOM: usize = 1334;
pub(super) const BLOCK: usize = 924;
pub(super) const LEFT: usize = 52;
pub(super) const STEP: usize = 972;
pub(super) const GAP: usize = 18;
pub(super) const ROW: usize = 38;
pub(super) const LINE: usize = 17;
pub(super) fn units(c: char) -> usize {
    if c.is_ascii() { 1 } else { 2 }
}
pub(super) fn label(value: &str, width: usize) -> Res<Vec<String>> {
    require(
        !value.trim().is_empty() && value.len() <= 512,
        "empty or oversized schematic label",
    )?;
    let mut text = String::new();
    let mut lines = vec![];
    let mut used = 0;
    for c in value.chars() {
        require(
            !(c.is_control()
                || matches!(c,'\u{061c}'|'\u{200b}'..='\u{200f}'|'\u{2028}'..='\u{202e}'|'\u{2060}'..='\u{206f}'|'\u{feff}'|'\u{fffe}'|'\u{ffff}')),
            "non-printable schematic label",
        )?;
        if used + units(c) > width {
            lines.push(std::mem::take(&mut text));
            used = 0;
        }
        text.push(c);
        used += units(c);
    }
    lines.push(text);
    Ok(lines)
}
pub(super) struct Slot {
    pub ix: usize,
    pub suffix: Vec<String>,
    pub function: Vec<String>,
    pub net: Vec<String>,
    pub kind: &'static str,
}
impl Slot {
    fn height(&self) -> usize {
        ROW + LINE
            * (self
                .suffix
                .len()
                .max(self.function.len())
                .max(self.net.len())
                - 1)
    }
}
pub(super) struct Band {
    pub height: usize,
    pub left: Slot,
    pub right: Option<Slot>,
}
pub(super) struct Symbol {
    pub owner: usize,
    pub start: usize,
    pub count: usize,
    pub head: usize,
    pub rows: Vec<Band>,
    pub x: usize,
    pub y: usize,
    pub height: usize,
    pub section: String,
    pub glyph: Option<symbols::Glyph>,
}
pub(super) struct Plan {
    pub pages: Vec<Vec<Symbol>>,
    pub parts: Map<String, Value>,
    pub pins: Vec<Value>,
    pub nets: Map<String, Vec<String>>,
    pub nc: Vec<String>,
    pub scope: Value,
    pub label: String,
    pub directory: Map<String, Set<usize>>,
    pub channel: Option<channel::Channel>,
}
impl Plan {
    pub fn filename(&self, i: usize) -> String {
        format!("page-{:03}.svg", i + 1)
    }
    pub fn page(&self, i: usize) -> Value {
        let mut parts = Set::new();
        let blocks=self.pages[i].iter().map(|s|{
            parts.insert(&s.section);
            json!({"part":s.section,"slice":[s.start,s.count],"x":s.x,"y":s.y,"width":BLOCK,"height":s.height})
        }).collect::<Vec<_>>();
        json!({"number":i+1,"file":self.filename(i),"parts":parts,"blocks":blocks})
    }
    pub fn mapping(&self, b: &Board, ev: &Evidence, binding: &Value, pages: Vec<Value>) -> Value {
        let bom = self
            .parts
            .keys()
            .map(|k| (k, &self.parts[k]["mpn"]))
            .collect::<Map<_, _>>();
        json!({"schema":"SchematicReview/1","coverage":self.scope,"board":b.key,"board_um":b.d.size,
            "binding":binding,"review":ev.full,"canvas":[WIDTH,HEIGHT],"pages":pages,
            "parts":self.parts,"terminals":self.pins,"net_pages":self.directory,
            "chain":self.channel.as_ref().map(|v|v.report()),
            "schematic":{"bom":bom,"nets":self.nets,"nc":self.nc},
            "scope":"Editable pin projection only. For changes update the source design and perform a fresh binding and board review. A local view is intentionally incomplete."})
    }
    fn locate(&mut self, b: &Board, body: &Symbol, page: usize) {
        let p = &b.d.parts[body.owner];
        for (r, row) in body.rows.iter().enumerate() {
            for (side, slot) in [("left", Some(&row.left)), ("right", row.right.as_ref())] {
                let Some(item) = slot else {
                    continue;
                };
                let pin = &b.pins[item.ix];
                let label = &pin.id[p.id.len() + 1..];
                if pin.net.is_empty() {
                    self.nc.push(pin.id.clone());
                } else {
                    self.nets
                        .entry(pin.net.clone())
                        .or_default()
                        .push(pin.id.clone());
                    self.directory
                        .entry(pin.net.clone())
                        .or_default()
                        .insert(page);
                }
                self.pins.push(json!({"part":p.id,"id":pin.id,"pin":label,"name":pin.name,"role":pin.role,
                    "net":pin.net,"kind":item.kind,"at_um":pin.at,"layer":pin.l,"size_um":pin.land.as_ref().map(|v|v.size),
                    "page":page,"row":r+1,"side":side,"slice":body.start}));
            }
        }
    }
}

fn slot(b: &Board, k: usize, id: &str, rails: &Set<&str>) -> Res<Slot> {
    let p = &b.pins[k];
    let kind = if p.net.is_empty() {
        "NC"
    } else if p.net == b.d.ground {
        "RETURN"
    } else if rails.contains(p.net.as_str()) {
        "RAIL"
    } else {
        "NET"
    };
    Ok(Slot {
        ix: k,
        suffix: label(&p.id[id.len() + 1..], 6)?,
        function: label(&p.name, 16)?,
        net: label(if p.net.is_empty() { "NC" } else { &p.net }, 22)?,
        kind,
    })
}
fn subdivide(b: &Board, i: usize, pins: &[usize], rails: &Set<&str>) -> Res<Vec<Symbol>> {
    let part = &b.d.parts[i];
    let head = 40 + LINE * (label(&part.id, 24)?.len().max(label(&part.mpn, 58)?.len()) - 1);
    let mut blocks = vec![];
    let mut current: Vec<Band> = vec![];
    let mut used = head + 10;
    for pair in pins.chunks(2) {
        let left = slot(b, pair[0], &part.id, rails)?;
        let right = pair
            .get(1)
            .map(|&k| slot(b, k, &part.id, rails))
            .transpose()?;
        let height = left.height().max(right.as_ref().map_or(0, Slot::height));
        require(
            head + 10 + height <= BOTTOM - TOP,
            "pin exceeds the column height",
        )?;
        if used + height > BOTTOM - TOP {
            blocks.push(Symbol {
                owner: i,
                start: blocks.len() + 1,
                count: 0,
                head,
                rows: std::mem::take(&mut current),
                x: 0,
                y: 0,
                height: used,
                section: part.id.clone(),
                glyph: None,
            });
            used = head + 10;
        }
        current.push(Band {
            height,
            left,
            right,
        });
        used += height;
    }
    if !current.is_empty() {
        blocks.push(Symbol {
            owner: i,
            start: blocks.len() + 1,
            count: 0,
            head,
            rows: current,
            x: 0,
            y: 0,
            height: used,
            section: part.id.clone(),
            glyph: None,
        });
    }
    let n = blocks.len();
    for block in &mut blocks {
        block.count = n;
    }
    Ok(blocks)
}

pub(super) fn compile(
    b: &Board,
    lib: &Value,
    q: &Request,
    channel: Option<channel::Channel>,
) -> Res<Plan> {
    require(!b.pins.is_empty() && b.pins.len() <= 16384, "pin budget")?;
    let mut all = vec![vec![]; b.d.parts.len()];
    let mut owner = vec![];
    for (i, part) in b.d.parts.iter().enumerate() {
        let read;
        let pkg = if let Some(p) = &part.package {
            p
        } else {
            read = parse::<Package>(&lib["entries"][&part.mpn])?;
            &read
        };
        for (id, _, role, _, _) in &pkg.sites {
            if role == "missing" {
                continue;
            }
            let pos = owner.len();
            require(
                b.pins
                    .get(pos)
                    .is_some_and(|p| p.id == format!("{}.{}", part.id, id)),
                "ordered pin identity",
            )?;
            owner.push(i);
            all[i].push(pos);
        }
        require(!all[i].is_empty(), "package without physical terminals")?;
    }
    require(owner.len() == b.pins.len(), "terminal coverage")?;
    let rails = b
        .pins
        .iter()
        .filter(|p| p.role == "power" && !p.net.is_empty())
        .map(|p| p.net.as_str())
        .collect::<Set<_>>();
    let mut order = vec![];
    let mut parents = Map::new();
    // Pin count chooses the main symbols. For a small support part, prefer
    // the least-shared signal leading to a main symbol, then proximity.
    for (i, pins) in all.iter().enumerate() {
        let p = &b.d.parts[i];
        let mut best = None;
        if pins.len() <= 2 {
            for &ix in pins {
                let net = &b.pins[ix].net;
                if net.is_empty() || net == &b.d.ground {
                    continue;
                }
                let neighbors = &b.nets[net];
                for &other in neighbors {
                    let j = owner[other];
                    if all[j].len() > 2 {
                        let d = p.at.d2(b.d.parts[j].at);
                        let candidate = (neighbors.len(), d, j);
                        if best.is_none_or(|k| candidate < k) {
                            best = Some(candidate);
                        }
                    }
                }
            }
        }
        let anchor = best.map_or(i, |(_, _, j)| j);
        let zone = &b.d.parts[anchor].id;
        parents.insert(i, zone);
        order.push((
            std::cmp::Reverse(all[anchor].len()),
            anchor,
            i != anchor,
            best,
            p.id.as_str(),
            i,
        ));
    }
    order.sort_unstable();
    let mut plan = Plan {
        pages: vec![vec![]],
        parts: Map::new(),
        pins: vec![],
        nets: Map::new(),
        nc: vec![],
        scope: json!({"net":q.net,"part":q.part,"path":channel.as_ref().map(|v|&v.ends),"complete":q.part.is_none()&&q.net.is_none()&&channel.is_none()}),
        label: q
            .net
            .as_ref()
            .map(|v| format!("NET  /  {v}"))
            .or_else(|| q.part.as_ref().map(|v| format!("PART  /  {v}")))
            .or_else(|| channel.as_ref().map(|_| "SIGNAL CHAIN".to_string()))
            .unwrap_or_else(|| "FULL DESIGN".into()),
        channel,
        directory: Map::new(),
    };
    let mut top = if plan.channel.is_some() {
        TOP + 304
    } else {
        TOP
    };
    let mut y = top;
    let mut col = 0;
    for (_, _, _, _, _, i) in order {
        let p = &b.d.parts[i];
        if q.part.as_ref().is_some_and(|id| &p.id != id) {
            continue;
        }
        let shown = all[i]
            .iter()
            .copied()
            .filter(|&ix| {
                q.net
                    .as_ref()
                    .is_none_or(|name| !name.is_empty() && *name == b.pins[ix].net)
                    && plan
                        .channel
                        .as_ref()
                        .is_none_or(|c| c.include.contains(&b.pins[ix].id))
            })
            .collect::<Vec<_>>();
        if shown.is_empty() {
            continue;
        }
        plan.parts.insert(
            p.id.clone(),
            json!({"mpn":p.mpn,"at_um":p.at,"bottom":p.bottom,"rotation":p.rot,
            "group":parents[&i],"total_pins":all[i].len(),"shown":shown.len()}),
        );
        for mut block in subdivide(b, i, &shown, &rails)? {
            if y + block.height > BOTTOM {
                y = top;
                col += 1;
                if col == 2 || y + block.height > BOTTOM {
                    col = 0;
                    top = TOP;
                    y = TOP;
                    require(plan.pages.len() < 384, "schematic page budget")?;
                    plan.pages.push(vec![]);
                }
            }
            block.x = LEFT + col * STEP;
            block.y = y;
            y += block.height + GAP;
            plan.locate(b, &block, plan.pages.len());
            plan.pages.last_mut().unwrap().push(block);
        }
    }
    require(!plan.pins.is_empty(), "unknown sheet selector")?;
    require(
        plan.scope["complete"] != true || plan.pins.len() == b.pins.len(),
        "incomplete sheet mapping",
    )?;
    // Redistribute the last page only. Preserve reading order, pin numbers
    // and page membership while avoiding a needlessly empty right column.
    let last = plan.pages.last_mut().unwrap();
    if last.len() > 1 {
        let height = last.iter().map(|s| s.height + GAP).sum::<usize>();
        let mut prefix = 0;
        let mut split = None;
        for (i, s) in last.iter().enumerate().take(last.len() - 1) {
            prefix += s.height + GAP;
            let right = height - prefix;
            if top + prefix.max(right) - GAP <= BOTTOM {
                let cost = (prefix.abs_diff(right), i + 1);
                if split.is_none_or(|z| cost < z) {
                    split = Some(cost);
                }
            }
        }
        if let Some((_, boundary)) = split {
            let mut cursor = top;
            for (i, s) in last.iter_mut().enumerate() {
                if i == boundary {
                    cursor = top;
                }
                s.x = LEFT + usize::from(i >= boundary) * STEP;
                s.y = cursor;
                cursor += s.height + GAP;
            }
        }
    }
    Ok(plan)
}
