//! One package and one blocked diagnostic per MCP session. Read-only, in memory.
use super::*;

pub(super) mod selected;

const MAX_FILES: usize = 512;
const MAX_BYTES: usize = 4_000_000;
const MAX_CHUNK: usize = 32_768;
const INDEX: &str = "receipt.json";

#[derive(Default)]
pub(in crate::hdi) struct Slot {
    package: Option<Package>,
    pub(super) failure: Option<diagnostic::Snapshot>,
}

struct Package {
    revision: String,
    digest: String,
    held: bool,
    files: Map<String, (String, Box<str>)>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Read {
    op: String,
    revision: String,
    receipt_sha256: String,
    file: String,
    #[serde(default)]
    offset: usize,
    limit: Option<usize>,
}

impl Slot {
    // Only called by compose's caller with its freshly indexed, validated names.
    // A refusal or size limit must leave the old snapshot untouched.
    pub(super) fn store(
        &mut self,
        receipt: &Value,
        index: String,
        digest: String,
        files: Files,
        artwork: Files,
    ) -> V {
        let count = files.len() + artwork.len() + 1;
        let bytes = files
            .values()
            .chain(artwork.values())
            .fold(index.len(), |n, s| n.saturating_add(s.len()));
        if count > MAX_FILES || bytes > MAX_BYTES {
            return Ok(
                json!({"stored":false,"reason":"session_limit","bytes":bytes,
                "files":count,"max_bytes":MAX_BYTES,"max_files":MAX_FILES,"rerun":{"artifacts":"--out"}}),
            );
        }
        let revision = receipt["revision"].as_str().ok_or("E_PACKAGE revision")?;
        let mut contents = Map::new();
        let cam = artwork.into_iter().map(|(k, v)| (format!("cam/{k}"), v));
        for (key, text) in files.into_iter().chain(cam) {
            let sha = receipt["entries"][&key]
                .as_str()
                .ok_or("E_PACKAGE missing entry")?;
            contents.insert(key, (sha.to_owned(), text.into_boxed_str()));
        }
        contents.insert(INDEX.into(), (digest.clone(), index.into_boxed_str()));
        require(contents.len() == count, "duplicate package name")?;
        let evidence = json!({"stored":true,"index":INDEX,"review":"review.json",
            "read":{"op":"project_read","revision":revision,"receipt_sha256":digest,"file":INDEX}});
        self.failure = None;
        self.package = Some(Package {
            revision: revision.to_owned(),
            digest,
            held: receipt.get("engineering_hold").is_some(),
            files: contents,
        });
        Ok(evidence)
    }

    pub(in crate::hdi) fn read(&self, q: &Value) -> V {
        if q.get("diagnostic_sha256").is_some() {
            return self
                .failure
                .as_ref()
                .ok_or("E_PACKAGE no stored diagnostic")?
                .read(q);
        }
        let p = self.package.as_ref().ok_or("E_PACKAGE no stored project")?;
        if q.get("select").is_some() {
            require(
                q["revision"] == p.revision && q["receipt_sha256"] == p.digest,
                "stale project or receipt",
            )?;
            let document = |name| -> V {
                let (_, text) = p.files.get(name).ok_or("E_PACKAGE unknown file")?;
                serde_json::from_str(text).map_err(|e| format!("E_PACKAGE {e}"))
            };
            return selected::read(
                q,
                "project_read",
                &p.digest,
                &document(INDEX)?,
                &document("design.json")?,
            );
        }
        let r: Read = parse(q)?;
        require(
            r.op == "project_read" && r.revision == p.revision && r.receipt_sha256 == p.digest,
            "stale project or receipt",
        )?;
        let (sha, text) = p.files.get(&r.file).ok_or("E_PACKAGE unknown file")?;
        let limit = r.limit.unwrap_or(4096);
        // Byte offsets and full-file SHA refer to the exact pre-JSON UTF-8.
        require(
            (4..=MAX_CHUNK).contains(&limit)
                && (r.offset == 0 || r.offset < text.len())
                && text.is_char_boundary(r.offset),
            "invalid project byte range",
        )?;
        let mut end = (r.offset + limit).min(text.len());
        while !text.is_char_boundary(end) {
            end -= 1;
        }
        Ok(json!({"ok":true,"status":"file","written":false,
            "project_status":if p.held {"structure_only"} else {"review_only"},
            "risk":if p.held {"engineering_hold"} else {"application_unverified"},
            "qualified":false,"measured":false,"production":false,
            "revision":p.revision,"receipt_sha256":p.digest,"file":r.file,
            "sha256":sha,"bytes":text.len(),"offset":r.offset,
            "next_offset":(end < text.len()).then_some(end),"content":&text[r.offset..end]}))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn store(slot: &mut Slot, text: &str) -> Value {
        let receipt = json!({"revision":hash("same copper"),"engineering_hold":{"holds":["upstream"]},
            "entries":{"cam/sample.txt":hash(text)}});
        let raw = receipt.to_string();
        slot.store(
            &receipt,
            raw.clone(),
            hash(&raw),
            Files::new(),
            Files::from([("sample.txt".into(), text.into())]),
        )
        .unwrap()
    }

    #[test]
    fn read_exact_snapshot_in_utf8_chunks() {
        let mut slot = Slot::default();
        let text = "甲乙hi";
        let mut q = store(&mut slot, text)["read"].clone();
        let index = slot.read(&q).unwrap();
        assert_eq!(
            hash(index["content"].as_str().unwrap()),
            q["receipt_sha256"]
        );
        q["file"] = json!("cam/sample.txt");
        q["limit"] = json!(5);
        let first = slot.read(&q).unwrap();
        assert_eq!(first["project_status"], "structure_only");
        assert_eq!(first["next_offset"], 3);
        q["offset"] = first["next_offset"].clone();
        let last = slot.read(&q).unwrap();
        assert!(last["next_offset"].is_null());
        let all = first["content"].as_str().unwrap().to_owned() + last["content"].as_str().unwrap();
        assert_eq!(all, text);
        assert_eq!(last["sha256"], hash(text));
    }

    #[test]
    fn reject_stale_or_foreign_reads_and_keep_previous_on_limit() {
        let mut slot = Slot::default();
        let q = store(&mut slot, "洋")["read"].clone();
        for (field, value) in [
            ("file", json!("cam/../receipt.json")),
            ("revision", json!("old")),
            ("out", json!("dir")),
            ("limit", json!(MAX_CHUNK + 1)),
            ("offset", json!(usize::MAX)),
        ] {
            let mut bad = q.clone();
            bad[field] = value;
            assert!(slot.read(&bad).is_err());
        }
        let mut bad = q.clone();
        bad["file"] = json!("cam/sample.txt");
        bad["offset"] = json!(1);
        assert!(slot.read(&bad).is_err());
        assert_eq!(store(&mut slot, &"x".repeat(MAX_BYTES))["stored"], false);
        assert!(slot.read(&q).is_ok());
        let next = store(&mut slot, "new")["read"].clone();
        assert_eq!(next["revision"], q["revision"]);
        assert!(slot.read(&q).is_err());
        assert!(slot.read(&next).is_ok());
    }
}
