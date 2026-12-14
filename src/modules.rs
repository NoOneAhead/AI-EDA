//! One-level, hygienic circuit modules. Net ports bind to board nets, not
//! textual macros. Both refs and private nets are scoped by the instance.
use crate::{lang::ident, model::Res};
use std::{
    borrow::Cow,
    collections::{BTreeMap, BTreeSet},
};

struct Definition<'a> {
    ports: Vec<&'a str>,
    body: Vec<&'a str>,
}
fn signature(s: &str) -> Res<(&str, Vec<&str>)> {
    let (name, args) = s
        .strip_suffix(')')
        .and_then(|s| s.split_once('('))
        .ok_or("E_MODULE expected Name(PORT,...)")?;
    ident(name)?;
    let args: Vec<_> = args.split(',').map(str::trim).collect();
    for a in &args {
        ident(a)?;
    }
    if args.len() > 32 {
        return Err("E_LIMIT module ports".into());
    }
    Ok((name, args))
}
fn list(s: &str) -> Res<Vec<&str>> {
    s.strip_prefix('[')
        .and_then(|s| s.strip_suffix(']'))
        .map(|s| s.split(',').map(str::trim).collect())
        .ok_or("E_MODULE expected pin list".into())
}
// Prefix only references in the two expressions that may contain them.
// Numeric dimensions, part values and quoted strings remain untouched.
fn qualify(expr: &str, scope: &str, refs: &BTreeSet<&str>) -> Res<String> {
    let mut out = String::new();
    let mut prev = 0;
    let bytes = expr.as_bytes();
    let mut i = 0;
    let mut quoted = false;
    while i < bytes.len() {
        if bytes[i] == b'"' {
            quoted = !quoted;
        }
        if !quoted && bytes[i].is_ascii_alphabetic() {
            let start = i;
            while i < bytes.len() && (bytes[i].is_ascii_alphanumeric() || bytes[i] == b'_') {
                i += 1
            }
            if bytes.get(i) == Some(&b'.') {
                let id = &expr[start..i];
                if !refs.contains(id) {
                    return Err(format!("E_MODULE unbound local part {id}"));
                }
                out.push_str(&expr[prev..start]);
                out.push_str(scope);
                out.push('_');
                prev = start;
            }
        } else {
            i += 1
        }
    }
    out.push_str(&expr[prev..]);
    Ok(out)
}

pub fn expand(input: &str) -> Res<Cow<'_, str>> {
    if !input
        .lines()
        .any(|s| s.trim().starts_with("module ") || s.trim().starts_with("use "))
    {
        return Ok(Cow::Borrowed(input));
    }
    let lines = input
        .lines()
        .map(|s| s.split('#').next().unwrap().trim())
        .filter(|s| !s.is_empty());
    let mut defs = BTreeMap::new();
    let mut outer = vec![];
    let mut lines = lines.peekable();
    while let Some(s) = lines.next() {
        if let Some(spec) = s.strip_prefix("module ") {
            let (name, ports) = signature(spec)?;
            if ports.iter().collect::<BTreeSet<_>>().len() != ports.len() {
                return Err("E_MODULE duplicate port".into());
            }
            let mut body = vec![];
            loop {
                let line = lines.next().ok_or("E_MODULE missing end")?;
                if line == "end" {
                    break;
                }
                if line.starts_with("module ") || line.starts_with("use ") {
                    return Err("E_MODULE nested module".into());
                }
                body.push(line)
            }
            if defs.insert(name, Definition { ports, body }).is_some() {
                return Err("E_MODULE repeated definition".into());
            }
        } else {
            outer.push(s)
        }
    }
    let mut result = String::new();
    let mut nets: BTreeMap<String, Vec<String>> = BTreeMap::new();
    let mut private = BTreeSet::new();
    let mut scopes = BTreeSet::new();
    let mut main_nets = BTreeSet::new();
    let mut size = 0;
    for line in outer {
        if let Some(call) = line.strip_prefix("use ") {
            let (prefix, rhs) = call
                .split_once('=')
                .ok_or("E_MODULE use ID = Module(...)")?;
            let prefix = prefix.trim();
            ident(prefix)?;
            if !scopes.insert(prefix) || scopes.len() > 96 {
                return Err("E_MODULE repeated instance or too many instances".into());
            }
            let (name, args) = signature(rhs.trim())?;
            let def = defs
                .get(name)
                .ok_or_else(|| format!("E_MODULE unknown module {name}"))?;
            if def.ports.len() != args.len() {
                return Err(format!(
                    "E_MODULE {prefix} expects {} ports",
                    def.ports.len()
                ));
            }
            let ports: BTreeMap<_, _> = def.ports.iter().copied().zip(args).collect();
            let refs: BTreeSet<_> = def
                .body
                .iter()
                .filter_map(|s| s.split_once('=').map(|p| p.0.trim()))
                .filter(|k| *k != "nc" && !k.contains(' '))
                .collect();
            let mut used = BTreeSet::new();
            for &body in &def.body {
                size += body.len() + prefix.len() + 1;
                if size > crate::lang::SOURCE_BYTES {
                    return Err("E_LIMIT expanded module size".into());
                }
                let (lhs, rhs) = body
                    .split_once('=')
                    .ok_or("E_MODULE expected local assignment")?;
                let (k, v) = (lhs.trim(), rhs.trim());
                if let Some(key) = k.strip_prefix("net ") {
                    let key = key.trim();
                    ident(key)?;
                    if !used.insert(key) {
                        return Err(format!("E_MODULE duplicate local net {key}"));
                    }
                    let dest = if let Some(bound) = ports.get(key) {
                        if private.contains(*bound) {
                            return Err("E_MODULE port hits private net".into());
                        }
                        bound.to_string()
                    } else {
                        let local = format!("{prefix}_{key}");
                        if nets.contains_key(&local) {
                            return Err("E_MODULE local net collision".into());
                        }
                        private.insert(local.clone());
                        local
                    };
                    let pins = nets.entry(dest).or_default();
                    for pin in list(v)? {
                        pins.push(qualify(pin, prefix, &refs)?)
                    }
                } else if k == "nc" || k.starts_with("pin ") || k.starts_with("require ") {
                    result.push_str(&qualify(body, prefix, &refs)?);
                    result.push('\n');
                } else {
                    ident(k)?;
                    if !v.starts_with("part(") && !v.starts_with("device(") {
                        return Err("E_MODULE local part or device required".into());
                    }
                    result.push_str(&format!("{prefix}_{k} = {}\n", qualify(v, prefix, &refs)?))
                }
            }
            if let Some(port) = def.ports.iter().find(|p| !used.contains(**p)) {
                return Err(format!("E_MODULE unused port {port}"));
            }
        } else if let Some(net) = line.strip_prefix("net ") {
            let (k, v) = net.split_once('=').ok_or("E_NET expected assignment")?;
            let k = k.trim();
            ident(k)?;
            if private.contains(k) || !main_nets.insert(k) {
                return Err(format!("E_DUP_NET {k}"));
            }
            nets.entry(k.into())
                .or_default()
                .extend(list(v.trim())?.into_iter().map(str::to_owned))
        } else {
            result.push_str(line);
            result.push('\n')
        }
    }
    for (net, pins) in nets {
        result.push_str(&format!("net {net} = [{}]\n", pins.join(", ")))
    }
    if result.len() > crate::lang::SOURCE_BYTES {
        return Err("E_LIMIT expanded source exceeds 2 MiB".into());
    }
    Ok(Cow::Owned(result))
}
