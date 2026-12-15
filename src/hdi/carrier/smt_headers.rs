//! Propose a complete family replacement on an already placed carrier.
//! Every result is a fresh, unrouted branch. A footprint cannot inherit a
//! prior electrical result, just as an SMT tail cannot inherit a PTH barrel.
use super::*;
mod search;
#[cfg(test)]
mod tests;

fn parts_book() -> Res<Book> {
    let book = Book::read("harwin_m20", "M20Vertical/1")?;
    require(
        book.interfaces["alternatives"].is_object()
            && book.interfaces["sources"]["drawing"]["sha256"]
                .as_str()
                .is_some_and(|v| v.len() == 64)
            && book.interfaces["sources"]["spec"]["sha256"]
                .as_str()
                .is_some_and(|v| v.len() == 64),
        "SMT header source identity",
    )?;
    Ok(book)
}

struct Substitution {
    package: Package,
    posts: Vec<Pt>,
    rating: Value,
}

/// Compare unrotated mating posts, not the new projected solder lands.
/// Each signal remains on the same numbered plug contact, including NCs.
fn substitute(
    book: &Book,
    id: &str,
    old: &Package,
    bind: &Map<String, String>,
    next: &str,
) -> Res<Substitution> {
    let item = book.get(next)?;
    let p = &item.parameters;
    let n: usize = parse(&p["positions_per_row"])?;
    let posts: Vec<Pt> = parse(&p["mating_post_centers_um"])?;
    require(
        (2..=128).contains(&n)
            && p["rows"] == 2
            && p["type"] == "connector"
            && p["mount"] == "SMT"
            && p["orientation"] == "vertical"
            && p["holes"] == false
            && p["keyed"] == false
            && p["pin1"] == "upper_left_board_convention"
            && p["mating_pitch_um"] == 2540
            && p["mating_row_pitch_um"] == 2540
            && p["mate_candidate"].as_str().is_some_and(|s| !s.is_empty())
            && item.origin == "center"
            && item.npth_um.is_empty()
            && item.pth_um.is_empty()
            && item.source
                == book.interfaces["sources"]["drawing"]["url"]
                    .as_str()
                    .unwrap_or_default()
            && item.limits["verified_array_current_a"].is_null()
            && item.limits["simultaneous_current_verified"] == false
            && old.sites.len() == 2 * n
            && old.lands.len() == 2 * n
            && posts.len() == 2 * n
            && old.route_exclusion_um.is_empty()
            && old.body_offset.is_none()
            && old.overhang_um.is_none()
            && item.functions.len() == 2 * n,
        "SMT header interface family",
    )?;
    item.screen(150, 80, 250)?;
    let wires: Vec<_> = (1..=2 * n)
        .map(|j| bind.get(&j.to_string()).map_or("", String::as_str))
        .collect();
    let mut assembly = Assembly::default();
    assembly.add(book, id, next, Assignment::ordered(&wires))?;
    let mut package: Package = parse(&assembly.parts[0]["package"])?;
    require(
        package.sites.len() == 2 * n
            && package.lands.len() == 2 * n
            && package.route_exclusion_um.is_empty()
            && assembly.parts[0]["bind"] == json!(bind),
        "SMT header count or binding",
    )?;
    for (j, (before, after)) in old.sites.iter().zip(&mut package.sites).enumerate() {
        let num = (j + 1).to_string();
        let post = Pt(
            (2 * (j / 2) as i32 + 1 - n as i32) * 1270,
            if j % 2 == 0 { 1270 } else { -1270 },
        );
        let before_pad = old.lands.get(&num).ok_or("E_HEADER old land")?;
        let after_pad = package.lands.get(&num).ok_or("E_HEADER replacement land")?;
        require(
            before.0 == num
                && before.4 == num
                && after.0 == num
                && after.4 == num
                && before.1 == after.1
                && before.1 == format!("P{num}")
                && before_pad.pth_um.is_some()
                && before.3 == post
                && posts[j] == post
                && after.3.0 == post.0
                && after.3.1.signum() == post.1.signum()
                && i64::from(after.3.1.abs()) * 2 == p["land_row_pitch_um"].as_i64().unwrap_or(-1)
                && after_pad.rect
                && after_pad.pth_um.is_none()
                && after_pad.paste == after_pad.size
                && after_pad.mask == after_pad.size.plus(Pt(100, 100))
                && after_pad.paste_offsets.is_none(),
            "SMT ordinal, mating position or land",
        )?;
        after.2 = before.2.clone();
    }
    let rating = json!({"mpn":next,"source":item.source,"limits":item.limits,"parameters":p});
    Ok(Substitution {
        package,
        posts,
        rating,
    })
}

fn branch(
    b: &Board,
    bypass: &Value,
    contacts: &Value,
    fixture: &Value,
    lib: &Value,
    search: &mut search::Stats,
) -> V {
    let book = parts_book()?;
    let mut d = b.d.clone();
    let mut changes = vec![];
    let mut ports = Set::new();
    let mut posts = Map::new();
    let mut ratings = Map::new();
    for p in &mut d.parts {
        let Some(next) = book.interfaces["alternatives"].get(&p.mpn) else {
            continue;
        };
        let next = next.as_str().ok_or("E_HEADER alternative")?;
        require(
            !p.bottom
                && !d.rules.fixed.contains(&p.id)
                && !p.bind.values().any(|k| d.locked.contains(k)),
            "fixed or protected header",
        )?;
        let sub = substitute(
            &book,
            &p.id,
            p.package.as_ref().ok_or("E_HEADER package")?,
            &p.bind,
            next,
        )?;
        changes.push(json!({"id":p.id,"old":p.mpn,"new":next}));
        ports.insert(p.id.clone());
        posts.insert(p.id.clone(), sub.posts);
        ratings.insert(p.id.clone(), sub.rating);
        p.mpn = next.to_owned();
        p.package = Some(sub.package);
    }
    require(!ports.is_empty(), "no supported header family")?;
    search::place(b, &mut d, &ports, bypass, (contacts, fixture), lib, search)?;
    let fresh = Board::compile(d, lib)?;
    require(
        b.pins.len() == fresh.pins.len()
            && b.nets == fresh.nets
            && b.pins.iter().zip(&fresh.pins).all(|(x, y)| {
                x.id == y.id && x.name == y.name && x.role == y.role && x.net == y.net && x.l == y.l
            }),
        "connector terminal partition",
    )?;
    let mut mating = Map::new();
    let mut moves = vec![];
    for (old, p) in b.d.parts.iter().zip(&fresh.d.parts) {
        if old.at != p.at || old.rot != p.rot {
            moves.push(json!({"id":p.id,"from_um":old.at,"to_um":p.at,
                 "from_deg":old.rot,"to_deg":p.rot}));
        }
        if let Some(points) = posts.get(&p.id) {
            let pkg = p.package.as_ref().ok_or("E_HEADER missing package")?;
            let mut rows = vec![];
            for (site, post) in pkg.sites.iter().zip(points) {
                rows.push(json!({"pin":site.0,"name":site.1,"role":site.2,
                       "net":p.bind.get(&site.0),"post_um":p.at.plus(post.rotate(p.rot)),
                       "pad_um":p.at.plus(site.3.rotate(p.rot))}));
            }
            mating.insert(p.id.clone(), rows);
        }
    }
    Ok(
        json!({"ok":true,"stage":"headers_unrouted","source_key":b.key,
       "board":fresh.d,"key":fresh.key,"moves":moves,"changes":changes,
       "mating":mating,"ratings":ratings,"sources":book.interfaces["sources"],
       "requires":["route","DFT","ERC","DRC","power","thermal","CAM","assembly"],
       "contacts_requalified":false,"qualified":false,"production":false,"measured":false}),
    )
}

/// Call after placement. A successful proposal must be re-routed from scratch.
/// On failure the caller retains the unchanged incoming board and circuit.
pub(super) fn propose(
    b: &Board,
    bypass: &Value,
    contacts: &Value,
    fixture: &Value,
    lib: &Value,
) -> V {
    let mut search = search::Stats::default();
    let mut result = match branch(b, bypass, contacts, fixture, lib, &mut search) {
        Ok(v) => v,
        Err(e) => json!({"ok":false,"stage":"headers_unrouted","source_key":b.key,
                       "error":e,"retained_original":true}),
    };
    result["search"] = json!(search);
    Ok(result)
}

/// Produce a private circuit copy. Do not accept caller-provided assignments
/// or ratings without recreating them from the digest-checked catalog and original BOM.
pub(super) fn rebind(c: &Circuit, proposal: &Value) -> Res<Circuit> {
    require(
        proposal["ok"] == true && proposal["stage"] == "headers_unrouted",
        "missing SMT proposal",
    )?;
    let book = parts_book()?;
    let board: Deck = parse(&proposal["board"])?;
    let mut copy = Circuit {
        a: Assembly {
            parts: c.a.parts.clone(),
            nets: c.a.nets.clone(),
            bom: c.a.bom.clone(),
            nc: c.a.nc.clone(),
            mounts: c.a.mounts.clone(),
        },
        map: c.map.clone(),
        roles: c.roles.clone(),
        moves: c.moves.clone(),
        bypass: c.bypass.clone(),
        interface: c.interface.clone(),
    };
    let mut changes = vec![];
    let mut seen = Set::new();
    require(
        board.parts.len() == copy.a.parts.len(),
        "SMT projection size",
    )?;
    for physical in &board.parts {
        let id = &physical.id;
        require(seen.insert(id.clone()), "duplicate port")?;
        let part = copy
            .a
            .parts
            .iter_mut()
            .find(|p| p["id"] == id.as_str())
            .ok_or("E_HEADER unknown board part")?;
        let old = text(part, "mpn")?.to_owned();
        require(
            copy.a.bom.get(id) == Some(&old) && part["bind"] == json!(physical.bind),
            "stale SMT source or pin binding",
        )?;
        let Some(next) = book.interfaces["alternatives"].get(&old) else {
            require(physical.mpn == old, "unrelated BOM change")?;
            continue;
        };
        let next = next.as_str().ok_or("E_HEADER new MPN")?;
        let original: Package = parse(&part["package"])?;
        let sub = substitute(&book, id, &original, &physical.bind, next)?;
        require(
            physical.mpn == next
                && json!(physical.package) == json!(sub.package)
                && proposal["ratings"][id] == sub.rating,
            "unverified replacement",
        )?;
        for site in &sub.package.sites {
            let term = format!("{id}.{}", site.0);
            let idx = copy.map.get(&term);
            let alias = copy.map.get(&format!("{id}.{}", site.1));
            let net = physical.bind.get(&site.0);
            let matches: Vec<_> = copy
                .a
                .nets
                .iter()
                .filter(|(_, v)| v.contains(&term))
                .map(|(k, _)| k)
                .collect();
            require(
                idx == Some(&term)
                    && alias == idx
                    && matches.as_slice() == net.as_slice()
                    && copy.a.nc.contains(&term) == net.is_none(),
                "stale alias, NC or net",
            )?;
        }
        part["mpn"] = json!(next);
        part["package"] = json!(sub.package);
        copy.a.bom.insert(id.clone(), next.to_owned());
        copy.interface["ratings"][id] = sub.rating;
        changes.push(json!({"id":id,"old":old,"new":next}));
    }
    require(
        !changes.is_empty() && proposal["changes"] == json!(changes),
        "incomplete SMT replacement",
    )?;
    copy.moves.extend(changes);
    Ok(copy)
}
