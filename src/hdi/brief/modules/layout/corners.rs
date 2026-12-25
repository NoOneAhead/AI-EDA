/// Reserve each physical corner for one of its adjacent edges. There are at
/// most sixteen assignments. Keep the original, independently spaced bank
/// centers whenever they fit, otherwise minimize squared displacement.
/// No circuit or connector order is inferred from these physical projections.
use super::*;

pub(super) struct Row {
    bank: Bank,
    items: Vec<Member>,
    ideal: Vec<i32>,
    setback: i32,
    length: i32,
    extent: i32,
}

impl Row {
    fn item_setback(&self, item: &Member) -> i32 {
        match self.bank.overhang_um {
            Some(oh) => item.depth - oh,
            None => self.setback,
        }
    }

    fn effective_y_bounds(&self, item: &Member) -> (i32, i32) {
        match self.bank.overhang_um {
            Some(oh) if self.bank.side.low() => (item.min_y.min(-oh), item.max_y),
            Some(oh) => (item.min_y, item.max_y.max(self.extent + oh)),
            None => (item.min_y, item.max_y),
        }
    }

    pub(super) fn new(spec: &Value, d: &Deck, bank: Bank, used: &mut Set<String>) -> Res<Self> {
        let Pt(length, extent) = bank.side.axes(d.size);
        let items = seats(spec, d, &bank, used)?;
        let first = items.first().ok_or("E_LAYOUT empty bank")?;
        let last = items.last().unwrap();
        let setback = if bank.overhang_um.is_some() {
            0
        } else {
            items.iter().map(|m| m.depth).max().unwrap() + bank.inset_um.unwrap_or(1200)
        };
        let gap = bank.gap_um.unwrap_or(2000);
        let count = items.len() as i32;
        let width = items.iter().map(|m| 2 * m.radius).sum::<i32>() + (count - 1) * gap;
        let mut left = first.lo - first.radius;
        let free = last.hi + last.radius - left - width;
        let mut ideal = Vec::new();
        for (i, item) in items.iter().enumerate() {
            let item_sb = match bank.overhang_um {
                Some(oh) => item.depth - oh,
                None => setback,
            };
            require(
                item_sb >= 0 && item_sb <= extent,
                &format!("E_LAYOUT {} overhang exceeds body depth", item.name),
            )?;
            let y = if bank.side.low() {
                item_sb
            } else {
                extent - item_sb
            };
            let (eff_min_y, eff_max_y) = match bank.overhang_um {
                Some(oh) if bank.side.low() => (item.min_y.min(-oh), item.max_y),
                Some(oh) => (item.min_y, item.max_y.max(extent + oh)),
                None => (item.min_y, item.max_y),
            };
            require(
                y - item.depth >= eff_min_y && y + item.depth <= eff_max_y,
                &format!("E_LAYOUT {} outside side window", item.name),
            )?;
            let pad = if bank.compact {
                free / 2
            } else {
                free * (i as i32 + 1) / (count + 1)
            };
            ideal.push(left + item.radius + pad);
            left += 2 * item.radius + gap;
        }
        Ok(Self {
            bank,
            items,
            ideal,
            setback,
            length,
            extent,
        })
    }

    fn positions(&self, lo: i32, hi: i32) -> Option<Vec<i32>> {
        let gap = self.bank.gap_um.unwrap_or(2000);
        let mut end = self.length - hi;
        let mut slots = Vec::with_capacity(self.items.len());
        for m in self.items.iter().rev() {
            let last = m.hi.min(end - m.radius);
            slots.push(last);
            end = last - m.radius - gap;
        }
        slots.reverse();
        let mut left = lo;
        for ((m, x), &ideal) in self.items.iter().zip(&mut slots).zip(&self.ideal) {
            let a = m.lo.max(left + m.radius);
            if a > *x {
                return None;
            }
            *x = ideal.clamp(a, *x);
            left = *x + m.radius + gap;
        }
        Some(slots)
    }

    fn store(&self, plan: &mut Value, positions: &[i32]) {
        let side = self.bank.side;
        let rot = (side.turn() + if self.bank.reverse { 180 } else { 0 }) % 360;
        for (item, &x) in self.items.iter().zip(positions) {
            let (min_y, max_y) = self.effective_y_bounds(item);
            let window = [
                side.axes(Pt(x - item.radius, min_y)),
                side.axes(Pt(x + item.radius, max_y)),
            ];
            plan["board"]["rules"]["window"][&item.name] = json!(window);
            plan["placement"]["edge"][&item.name] =
                json!([[side.edge(), self.item_setback(item), rot]]);
            if let Some(oh) = self.bank.overhang_um {
                plan["board"]["overhang"][&item.name] = json!([side.edge(), oh]);
            }
            if self.bank.bottom
                && let Some(parts) = plan["board"]["parts"].as_array_mut()
                && let Some(p) = parts.iter_mut().find(|p| p["id"] == item.name)
            {
                p["bottom"] = json!(true);
            }
        }
    }
}

fn place_face(plan: &mut Value, rows: &[&Row], corner_keepout: i32) -> Res<()> {
    if rows.is_empty() {
        return Ok(());
    }
    let mut reach = [0; 4];
    for row in rows {
        reach[row.bank.side as usize] = row
            .items
            .iter()
            .map(|m| row.item_setback(m) + m.depth)
            .max()
            .unwrap()
            + arrange::BODY_EDGE_UM;
    }
    let mut best = None;
    for mask in 0..16u8 {
        let mut seats = Vec::new();
        let mut cost = 0i64;
        for row in rows {
            // Bits from LSB to MSB denote SW, SE, NW, NE.
            let (low, high) = match row.bank.side {
                Side::West => ((1, Side::South), (4, Side::North)),
                Side::East => ((2, Side::South), (8, Side::North)),
                Side::South => ((1, Side::West), (2, Side::East)),
                Side::North => ((4, Side::West), (8, Side::East)),
            };
            let vertical = matches!(row.bank.side, Side::West | Side::East);
            let reserve = |(bit, side): (u8, Side)| {
                if (mask & bit != 0) == vertical {
                    reach[side as usize]
                } else {
                    0
                }
            };
            let Some(pos) = row.positions(
                reserve(low).max(corner_keepout),
                reserve(high).max(corner_keepout),
            ) else {
                break;
            };
            for (&x, &preferred) in pos.iter().zip(&row.ideal) {
                cost += i64::from(x - preferred).pow(2);
            }
            seats.push(pos);
        }
        if seats.len() == rows.len() && best.as_ref().is_none_or(|(score, _)| cost < *score) {
            best = Some((cost, seats));
            if cost == 0 {
                break;
            }
        }
    }
    let (_, solution) = best.ok_or("E_LAYOUT adjacent connector banks overlap at corners")?;
    for (row, pos) in rows.iter().zip(solution) {
        row.store(plan, &pos)
    }
    Ok(())
}

pub(super) fn place(plan: &mut Value, rows: &[Row], corner_keepout: i32) -> Res<()> {
    let top: Vec<&Row> = rows.iter().filter(|r| !r.bank.bottom).collect();
    let bot: Vec<&Row> = rows.iter().filter(|r| r.bank.bottom).collect();
    place_face(plan, &top, corner_keepout)?;
    place_face(plan, &bot, corner_keepout)?;
    Ok(())
}
