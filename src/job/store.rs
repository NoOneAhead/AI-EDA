//! Append-only checkpoints. Hard-link publication is a compare-and-swap on the next revision.
use super::*;
use std::io::Write;

pub fn io(e: std::io::Error) -> String {
    format!("E_JOB_IO {e}")
}
fn safe(id: &str) -> Res<&str> {
    require(
        id.len() == 64 && id.bytes().all(|x| x.is_ascii_hexdigit()),
        "invalid digest",
    )?;
    Ok(id)
}
pub(super) fn data(path: &Path) -> Res<String> {
    require(
        fs::symlink_metadata(path).map_err(io)?.is_file()
            && fs::metadata(path).map_err(io)?.len() <= 64 * 1024 * 1024,
        "record size or type",
    )?;
    fs::read_to_string(path).map_err(io)
}
pub fn read(path: &Path) -> Res<Value> {
    serde_json::from_str(&data(path)?).map_err(|e| format!("E_JOB_CORRUPT {e}"))
}
pub(super) fn publish(path: &Path, bytes: &str) -> Res<()> {
    require(bytes.len() <= 64 * 1024 * 1024, "checkpoint limit")?;
    let tmp = path.with_extension(format!(
        "{}.{}.tmp",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos()
    ));
    let mut f = fs::File::create_new(&tmp).map_err(io)?;
    f.write_all(bytes.as_bytes()).map_err(io)?;
    f.sync_all().map_err(io)?;
    drop(f);
    let result = fs::hard_link(&tmp, path);
    let _ = fs::remove_file(&tmp);
    result.map_err(|e| format!("E_JOB_REVISION {e}"))
}
pub fn put(root: &Path, v: &Value) -> Res<Value> {
    let raw = v.to_string();
    let id = fab::hash(&raw);
    let path = root.join("objects").join(&id);
    if path.exists() {
        require(data(&path)? == raw, "corrupt object")?
    } else {
        publish(&path, &raw)?
    }
    Ok(json!(id))
}
// Keep the immutable synthesis binding byte-stable across all descendants.
// Re-serializing floating-point sensitivities on every hop can create phantom variants.
pub fn put_spec(root: &Path, spec: &Value) -> Res<Value> {
    if spec.get("binding_ref").is_none() {
        return put(root, spec);
    }
    let mut reduced = spec.clone();
    for k in ["trace", "intent"] {
        reduced.as_object_mut().unwrap().remove(k);
    }
    put(root, &reduced)
}
pub fn get(root: &Path, id: &Value) -> Res<Value> {
    let mut v = raw_object(root, id)?;
    if let Some(binding) = v.get("binding_ref") {
        let info = raw_object(root, binding)?;
        for k in ["trace", "intent"] {
            require(
                info[k].is_object() && v.get(k).is_none(),
                "binding integrity",
            )?;
            v[k] = info[k].clone()
        }
    }
    Ok(v)
}
fn raw_object(root: &Path, id: &Value) -> Res<Value> {
    let key = safe(text(id)?)?;
    let raw = data(&root.join("objects").join(key))?;
    require(fab::hash(&raw) == key, "corrupt object")?;
    serde_json::from_str(&raw).map_err(|_| "E_JOB_CORRUPT object".into())
}
pub fn stamp() -> Res<String> {
    fn visit(p: &Path, paths: &mut Vec<PathBuf>) -> Res<()> {
        for entry in fs::read_dir(p).map_err(io)? {
            let f = entry.map_err(io)?;
            let path = f.path();
            let kind = f.file_type().map_err(io)?;
            if kind.is_dir() {
                visit(&path, paths)?
            } else if path
                .extension()
                .is_some_and(|e| e == "sha256" || e == "json")
            {
                require(
                    kind.is_file() && f.metadata().map_err(io)?.len() <= 64 * 1024 * 1024,
                    "library record",
                )?;
                paths.push(path)
            }
        }
        Ok(())
    }
    // Rehash actual contents on every request. Neither timestamps nor directory names
    // suffice to invalidate stale evidence after an offline library replacement.
    let root = crate::catalog::root()?;
    let mut paths = vec![];
    visit(&root, &mut paths)?;
    let count = std::thread::available_parallelism()
        .map_or(1, usize::from)
        .min(6);
    let mut files = BTreeMap::new();
    std::thread::scope(|scope| -> Res<()> {
        let mut handles = vec![];
        for chunk in paths.chunks(paths.len().div_ceil(count).max(1)) {
            handles.push(
                std::thread::Builder::new()
                    .stack_size(256 * 1024)
                    .spawn_scoped(scope, || {
                        chunk
                            .iter()
                            .map(|path| {
                                Ok((
                                    path.strip_prefix(&root)
                                        .unwrap()
                                        .to_string_lossy()
                                        .replace('\\', "/"),
                                    fab::hash(&fs::read_to_string(path).map_err(io)?),
                                ))
                            })
                            .collect::<Res<Vec<_>>>()
                    })
                    .map_err(io)?,
            );
        }
        for handle in handles {
            files.extend(handle.join().map_err(|_| "E_JOB catalog worker")??)
        }
        Ok(())
    })?;
    Ok(digest(&json!([env!("CARGO_PKG_VERSION"), files])))
}
fn rev(root: &Path, r: u64) -> PathBuf {
    root.join("revisions").join(format!("{r:08}.json"))
}
fn latest(root: &Path) -> Res<u64> {
    let mut n = 0;
    for f in fs::read_dir(root.join("revisions")).map_err(io)? {
        let name = f.map_err(io)?.file_name();
        if let Some(k) = name
            .to_str()
            .and_then(|s| s.strip_suffix(".json"))
            .and_then(|x| x.parse::<u64>().ok())
        {
            n = n.max(k)
        }
    }
    Ok(n)
}
pub fn commit(root: &Path, h: &mut Value) -> Res<()> {
    let n = uint(&h["rev"]) + 1;
    h["rev"] = json!(n);
    let seal = digest(h);
    publish(
        &rev(root, n),
        &json!({"seal":seal,"head":h.to_string()}).to_string(),
    )?;
    h["parent_revision"] = json!(seal);
    Ok(())
}
pub fn open(root: &Path, deep: bool) -> Res<(Value, Value)> {
    historical(root, deep, false)
}
pub fn historical(root: &Path, deep: bool, archived: bool) -> Res<(Value, Value)> {
    let key = read(&root.join("job.json"))?;
    let input = get(root, &key["input"])?;
    require(
        (archived
            && matches!(
                key["version"].as_str(),
                Some(
                    "0.12.0"
                        | "0.13.0"
                        | "0.14.0"
                        | "0.15.0"
                        | "0.16.0"
                        | "0.17.0"
                        | "0.18.0"
                        | "0.19.0"
                        | "0.20.0"
                        | "0.21.0"
                        | "0.22.0"
                )
            )
            && key["schema"] == 1)
            || key["version"] == env!("CARGO_PKG_VERSION"),
        "stale engine",
    )?;
    let n = latest(root)?;
    require(n > 0 && n < 1000000, "no checkpoint")?;
    let mut prev = digest(&key);
    let mut head = Value::Null;
    for i in if deep { 1..=n } else { n..=n } {
        let record = read(&rev(root, i))?;
        let raw = text(&record["head"])?;
        let mut h: Value = serde_json::from_str(raw).map_err(|_| "E_JOB checkpoint")?;
        require(
            record["seal"] == fab::hash(raw)
                && h["rev"] == i
                && h["job"] == digest(&key)
                && (!deep || h["parent_revision"] == prev),
            "corrupt checkpoint",
        )?;
        prev = text(&record["seal"])?.to_owned();
        h["parent_revision"] = json!(prev);
        head = h;
    }
    if deep {
        require(head["library"] == key["library"], "library mismatch")?;
        let mut visited = BTreeSet::new();
        for s in list(&head["states"]) {
            for k in ["spec", "evidence", "action", "request"] {
                get(root, &s[k])?;
            }
            let id = digest(&json!([
                head["job"],
                s["epoch"],
                s["parent"],
                s["spec"],
                s["action"]
            ]));
            require(
                s["id"] == id
                    && (s["parent"].is_null() || visited.contains(text(&s["parent"])?))
                    && visited.insert(id),
                "invalid state lineage",
            )?;
            let evidence = get(root, &s["evidence"])?;
            require(
                s["quality"] == evidence["quality"]
                    && equivalent(&s["metrics"], &evidence["metrics"])
                    && s["library"] == head["library"],
                "invalid state evidence",
            )?;
        }
        for t in list(&head["queue"]) {
            get(root, &t["spec"])?;
            get(root, &t["action"])?;
        }
        for id in list(&head["archives"]) {
            get(root, id)?;
        }
    }
    Ok((input, head))
}
pub fn create(root: &Path, mut input: Value) -> Res<(Value, Value)> {
    require(input.is_object(), "expected input object")?;
    for (path, key) in [("source_file", "source"), ("intent_file", "intent")] {
        if let Some(file) = input[path].as_str() {
            require(input.get(key).is_none(), "duplicate source")?;
            let raw = data(Path::new(file))?;
            input[format!("{key}_hash")] = json!(fab::hash(&raw));
            input[key] = if key == "intent" {
                serde_json::from_str(&raw).map_err(|_| "E_JOB intent")?
            } else {
                json!(raw)
            }
        }
    }
    validate(&input)?;
    let lock = stamp()?;
    if let Some(p) = root.parent() {
        fs::create_dir_all(p).map_err(io)?
    }
    fs::create_dir(root).map_err(io)?;
    for name in ["objects", "revisions"] {
        fs::create_dir(root.join(name)).map_err(io)?
    }
    let key = json!({"version":env!("CARGO_PKG_VERSION"),"schema":1,"input":put(root,&input)?,"library":lock});
    publish(&root.join("job.json"), &key.to_string())?;
    let mut h = json!({"job":digest(&key),"parent_revision":digest(&key),"rev":0,"library":lock,"status":"ready","queue":[],"states":[],"archives":[],"objectives":input["objectives"],"budget":input["budget"],"used":{},"experience_enabled":input["experience"]!=false,"experience":{},"epoch":0,"decisions":[]});
    super::start(root, &input, &mut h)?;
    commit(root, &mut h)?;
    Ok((input, h))
}
pub fn current(input: &Value, h: &Value) -> Res<bool> {
    for key in ["source", "intent"] {
        if let Some(src) = input[format!("{key}_file")].as_str()
            && !data(Path::new(src)).is_ok_and(|s| input[format!("{key}_hash")] == fab::hash(&s))
        {
            return Ok(false);
        }
    }
    Ok(h["library"] == stamp()?)
}
