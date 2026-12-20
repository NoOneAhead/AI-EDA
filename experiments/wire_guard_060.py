"""Second pass for transport_060.audit. Recompute the local edit from each track
and moved pad. No board ID, branch revision or placement is assumed.
"""

from hashlib import sha256
from math import isfinite, hypot
from functools import lru_cache
import json

from common_024 import enc, sha
from hardware_037 import tokenizer

SCOPE = "Review only. Fixed fixture and declared screens. Independent readback and electrical signoff required."
COMMON = {"status", "ok", "rev", "us", "elapsed_us"}
STATE = COMMON | {
    "scope",
    "revision",
    "source_key",
    "schematic_sha256",
    "manifest_sha256",
    "depth",
    "board",
    "engine",
    "measured",
    "production",
    "qualified",
}
MAX_REVIEW_STEP = 100_000


def need(value, message):
    if not value:
        raise ValueError("wire: " + message)


def same(x, y):
    return json.dumps(x, sort_keys=True, allow_nan=False) == json.dumps(
        y, sort_keys=True, allow_nan=False
    )


def parse(raw):
    def unique(items):
        d = dict(items)
        need(len(d) == len(items), "duplicate key")
        return d

    data = json.loads(raw, object_pairs_hook=unique)
    enc(data)
    return data


def integer(x):
    return type(x) is int and x >= 0


def positive(x):
    return type(x) in (float, int) and isfinite(x) and x > 0


@lru_cache(maxsize=1)
def offline():
    return tokenizer()


class Transfer:
    """The optional tokenizer is offline and pinned by hardware_037.
    Counter without a local tokenizer is only bounded, never labelled exact."""

    def __init__(self, bpe):
        self.bpe = bpe
        self.cache = {}
        self.totals = [0, 0, 0, 0]
        self.counted = None

    def count(self, pair, counters):
        logged = [i is not None for i in counters]
        if self.counted is None:
            self.counted = logged[0]
        need(all(x is self.counted for x in logged), "partial token evidence")
        for i, (raw, n) in enumerate(zip(pair, counters, strict=True)):
            self.totals[i] += len(raw)
            if self.counted:
                need(integer(n) and 0 < n <= len(raw), "token bounds")
                if self.bpe is not None:
                    digest = sha256(raw).hexdigest()
                    if digest not in self.cache:
                        self.cache[digest] = len(self.bpe.encode_ordinary(raw.decode()))
                    need(n == self.cache[digest], "token count")
                self.totals[2 + i] += n

    def summary(self):
        return dict(
            bytes=self.totals[:2],
            tokens=self.totals[2:] if self.counted else None,
            exact=bool(self.counted and self.bpe is not None),
        )


def payload(path, usage, q):
    """Bind transport cost to actual bytes, including held or rejected packages."""
    raw = (path / "input.json").read_bytes()
    reply = (path / "stdout.json").read_bytes()
    need(
        raw == enc(q)
        and usage["input_sha256"] == sha256(raw).hexdigest()
        and usage["reply_sha256"] == sha256(reply).hexdigest(),
        "cold digest",
    )
    need(
        all(
            integer(usage[k]) and usage[k] == len(b)
            for k, b in [("request_bytes", raw), ("reply_bytes", reply)]
        ),
        "cold byte count",
    )
    return raw,reply


def project_cost(path,usage,q,engine):
    need(usage["engine"]==engine,"wrong process")
    raw,reply=payload(path,usage,q)
    # cold_052 records process exit and budget compliance separately.
    budget(usage,q["common"]["budget"],resource_only=True)
    if usage["expiry"]:
        if usage["input_tokens"] is not None and offline() is not None:
            need(len(offline().encode_ordinary(raw.decode()))==usage["input_tokens"],"timeout request tokens")
    else:
        Transfer(offline()).count((raw,reply),(usage["input_tokens"],usage["output_tokens"]))
        if usage["code"] == 0 and (path / "package/receipt.json").is_file():
            elapsed = parse(reply).get("elapsed_us")
            need(integer(elapsed) and elapsed <= usage["seconds"]*1e6,"impossible CLI elapsed time")


def cost(path, usage, q):
    """Per-run successful artifact binding. Complement, do not replace strict_cost."""
    raw,reply=payload(path,usage,q)
    result = budget(usage, q["common"]["budget"])
    if usage["expiry"] or usage["code"] != 0:
        return dict(
            within_budget=False,
            reason="timeout" if usage["expiry"] else "process_exit",
            exact=False,
        )
    out = parse(reply)
    receipt_path = path / "package/receipt.json"
    receipt = parse(receipt_path.read_bytes())
    need(
        out["written"] is out["ok"] is True
        and out["receipt_sha256"] == sha(receipt_path)
        and all(
            out[k] == receipt[k] for k in ("revision", "board", "engine", "source_key")
        ),
        "receipt identity",
    )
    need(
        all(
            out[k] is receipt[k] is False
            for k in ("qualified", "measured", "production")
        ),
        "review scope",
    )
    if q.get("detail", False) or "receipt" in out:
        need(same(out["receipt"], receipt), "embedded receipt")
    need(
        integer(out["elapsed_us"]) and out["elapsed_us"] <= usage["seconds"] * 1e6,
        "solver exceeds process time",
    )
    spend = Transfer(offline())
    spend.count((raw, reply), (usage["input_tokens"], usage["output_tokens"]))
    return dict(within_budget=result, **spend.summary())


def budget(usage, limit, *, resource_only=False):
    """Validate even an empty killed reply. Timeout is terminal and never qualifies."""
    need(
        set(limit) == {"time_s", "rss_mib", "manual_edits", "logical_cpus"}
        and all(
            type(i) is int and (i == 0 if k == "manual_edits" else i > 0)
            for k, i in limit.items()
        )
        and same(usage["budget"], limit),
        "invalid budget",
    )
    cpus = usage["affinity"]
    need(
        type(cpus) is list
        and cpus
        and all(integer(i) for i in cpus)
        and cpus == sorted(set(cpus)),
        "logical CPUs",
    )
    need(
        positive(usage["seconds"])
        and positive(usage["cpu_s"])
        and usage["cpu_s"] <= usage["seconds"] * len(cpus) + 0.1,
        "CPU time",
    )
    need(
        type(usage["code"]) is int
        and type(usage["expiry"]) is bool
        and integer(usage["peak_bytes"])
        and usage["peak_bytes"] > 0,
        "resource types",
    )
    timeout = usage["expiry"]
    need(
        integer(usage["request_bytes"])
        and usage["request_bytes"] > 0
        and integer(usage["reply_bytes"])
        and (timeout or usage["code"] != 0 or usage["reply_bytes"] > 0),
        "transfer types",
    )
    a, b = usage["input_tokens"], usage["output_tokens"]
    if timeout:
        need(b is None and usage["seconds"] >= limit["time_s"], "timeout chronology")
    elif usage["code"] == 0:
        need((a is None) == (b is None), "partial token evidence")
    need(
        a is None or integer(a) and 0 < a <= usage["request_bytes"],
        "input token bounds",
    )
    need(
        b is None or integer(b) and 0 < b <= usage["reply_bytes"], "output token bounds"
    )
    inside = (
        not timeout
        and (resource_only or usage["code"] == 0)
        and usage["seconds"] <= limit["time_s"]
        and len(cpus) <= limit["logical_cpus"]
        and usage["peak_bytes"] <= limit["rss_mib"] * 1048576
    )
    need(usage["within_budget"] is inside, "budget verdict")
    return inside


def pads(board, step):
    """Old SMD centre -> translated centre, keyed by net and copper layer."""
    parts = {p["id"]: p for p in board["parts"]}
    out = {}
    for edit in step["shifts"]:
        p = parts[edit["id"]]
        dx, dy = edit["delta_um"]
        layer = len(board["copper"]) if p["bottom"] else 1
        for pin, _, _, (x, y), _ in p["package"]["sites"]:
            net = p["bind"].get(pin)
            if not net:
                continue
            if p["bottom"]:
                x = -x
            for _ in range(p["rot"] // 90):
                x, y = -y, x
            x += p["at"][0]
            y += p["at"][1]
            key = (net, x, y, layer)
            need(key not in out, "ambiguous centre")
            out[key] = (x + dx, y + dy)
    return out


def paths(p, q, layer):
    """Distinct line choices in local::connect order."""
    x, y = p
    u, v = q
    a = min(abs(u - x), abs(v - y))
    dx = a if u > x else -a
    dy = a if v > y else -a
    result = []
    for mid in ((x + dx, y + dy), (u - dx, v - dy), (x, v), (u, y)):
        path = [[list(s), list(t), layer] for s, t in [(p, mid), (mid, q)] if s != t]
        if path and path not in result:
            result.append(path)
    return result


def drill_sites(board, r, idx, tail, target):
    """Conservative. If another connection ends at the drill, it cannot slide.
    Other touches can only remove an optional slide, never permit a new site."""
    choices = [tail]
    if r["net"] not in board.get("planes", {}).values():
        return choices
    for via in r["vias"]:
        if tuple(via["at"]) != tail:
            continue
        if (
            via["drill"] != "through"
            or via["vip"]
            or via["nfp"]
            or via["backdrill"] is not None
        ):
            continue
        if any(
            j != idx
            and via["first"] <= layer <= via["last"]
            and tail in (tuple(x), tuple(y))
            for j, (x, y, layer) in enumerate(r["lines"])
        ):
            continue
        x, y = target
        choices.append(target)
        for n in range(1, 7):
            d = n * board["grid"]
            choices.extend([(x + d, y), (x - d, y), (x, y + d), (x, y - d)])
    return list(dict.fromkeys(choices))


def check_track(board, r, z, pins):
    """Check each changed stroke in order, preserving original flare indexing."""
    waves = r["lines"]
    need(
        same(
            {k: v for k, v in r.items() if k not in ("lines", "vias", "width_um")},
            {k: v for k, v in z.items() if k not in ("lines", "vias", "width_um")},
        ),
        "nonlocal run mutation",
    )
    moved = {}
    for before, after in zip(r["vias"], z["vias"], strict=True):
        need(same(dict(before, at=after["at"]), after), "via construction")
        if before["at"] != after["at"]:
            moved[tuple(before["at"])] = tuple(after["at"])
    cut = added = lower = upper = cursor = 0
    seen = set()
    widths = {}
    handled = set()
    for j, (x, y, layer) in enumerate(waves):
        width = r.get("width_um", {}).get(str(j))
        keys = [(r["net"], *v, layer) for v in (x, y)]
        a, b = [pins.get(k) for k in keys]
        if not a and not b:
            need(same(z["lines"][cursor], waves[j]), "retained stroke changed")
            if width is not None:
                widths[str(cursor)] = width
            cursor += 1
            continue
        seen.update(k for k in keys if k in pins)
        need(width is None, "width transition")
        head = a or b
        fixed = tuple(y if a else x)
        target = (
            fixed[0] + head[0] - (x if a else y)[0],
            fixed[1] + head[1] - (x if a else y)[1],
        )
        sites = [b] if a and b else drill_sites(board, r, j, fixed, target)
        end = b if a and b else moved.get(fixed, fixed)
        need(end in sites, "remote drill")
        n = sites.index(end)
        if n:
            need(fixed not in handled, "ambiguous moving via")
            handled.add(fixed)
            lower += n + 1
            upper += n + 1 + sum(len(paths(head, p, layer)) for p in sites[:n])
        elif len(sites) > 1:
            upper += 1
        matches = [
            (i, path)
            for i, path in enumerate(paths(head, end, layer), 1)
            if same(z["lines"][cursor : cursor + len(path)], path)
        ]
        need(len(matches) == 1, "unexpected terminal path")
        ordinal, path = matches[0]
        lower += ordinal
        upper += ordinal
        added += len(path)
        cut += 1
        cursor += len(path)
    need(
        cursor == len(z["lines"])
        and handled == set(moved)
        and same(widths, z.get("width_um", {})),
        "trailing path, flare or via",
    )
    return seen, cut, added, len(moved), lower, upper


def delta(old, new, step, *, precision=None, evidence=None):
    pins = pads(old["board"], step)
    expected = {s["id"]: s["delta_um"] for s in step["shifts"]}
    oldparts = old["board"]["parts"]
    newparts = new["board"]["parts"]
    need(same(dict(old["board"], parts=newparts), new["board"]), "other board change")
    for p, z in zip(oldparts, newparts, strict=True):
        d = expected.pop(p["id"], [0, 0])
        need(
            same(dict(p, at=[a + b for a, b in zip(p["at"], d, strict=True)]), z),
            "other part change",
        )
    need(
        not expected
        and same(
            dict(
                old,
                base_key=new["key"],
                key=new["key"],
                board=new["board"],
                routes=new["routes"],
                **({"precision": precision} if precision is not None else {}),
            ),
            new,
        ),
        "other design change",
    )
    seen = set()
    changed = []
    total = cut = added = via = lo = hi = 0
    for r, z in zip(old["routes"], new["routes"], strict=True):
        total += len(r["lines"])
        if not same(r, z):
            changed.append(r["net"])
        s, c, a, v, m, n = check_track(old["board"], r, z, pins)
        if s and evidence is not None:
            evidence[r["net"]] = (c, a, m, n)
        seen.update(s)
        cut += c
        added += a
        via += v
        lo += m
        hi += n
    need(seen == set(pins) and lo > 0, "missing terminal")
    count = len(old["routes"])
    return (
        dict(
            changed=len(changed),
            net_count=count,
            retained=count - len(changed),
            segments_added=added,
            segments_old=total,
            segments_retained=total - cut,
            touched=sorted({k[0] for k in pins}),
            vias_moved=via,
        ),
        sorted(changed),
        [lo, hi],
    )


def rectangles(board, step):
    shifts = {s["id"]: s["delta_um"] for s in step["shifts"]}
    for p in board["parts"]:
        for pin, _, _, (x, y), _ in p["package"]["sites"]:
            land = p["package"]["lands"].get(pin)
            if not land or not land["rect"]:
                continue
            dx, dy = shifts.get(p["id"], [0, 0])
            w, h = land["size"]
            mw, mh = land["mask"]
            if p["bottom"]:
                x = -x
            for _ in range(p["rot"] // 90):
                x, y, w, h = -y, x, h, w
                mw, mh = mh, mw
            yield (
                f"{p['id']}.{pin}",
                p["id"] in shifts,
                p["bind"].get(pin),
                len(board["copper"]) if p["bottom"] else 1,
                (x + dx + p["at"][0], y + dy + p["at"][1], w / 2, h / 2),
                (x + dx + p["at"][0], y + dy + p["at"][1], mw / 2, mh / 2),
            )


def distance(a, b):
    x, y, u, v = a
    p, q, r, s = b
    return hypot(max(0, abs(x - p) - u - r), max(0, abs(y - q) - v - s))


def obstruction(board, runs, step, *, detailed=False):
    """Witnesses that necessarily precede local::connect. Unknown geometry
    (e.g. compound copper, via masks) can only cause an earlier rejection.
    Do not assign a stage or certify that reason without a witness.
    """
    pins = pads(board, step)
    rs = list(rectangles(board, step))
    overrides = board["rules"].get("clearance", {})

    def gap(a, b):
        return max(overrides.get(k, board["gap"]) for k in (a, b))

    # World::new inserts the ordinary pads first. It uses k="", so same-net
    # pads must also respect the nominal minimum. Only previous sites exist.
    # Reconstruct the diagnostic from the design before reading the report.
    # ML23 has an 80 um mask web, raised by any stricter board override.
    dam = max(80 if board.get("process") == "ML23" else 0, board["rules"].get("mask_dam_um") or 0)
    for j, (name, shifted, _, face, rect, mask) in enumerate(rs):
        for prev, moved, net, z, other, opening in rs[:j]:
            if not (moved or shifted) or face != z:
                continue
            value, minimum = distance(rect, other), gap("", net)
            material = "copper"
            if value >= minimum:
                if not detailed or distance(mask, opening) >= dam:
                    continue
                material, value, minimum = "mask", distance(mask, opening), dam
            cause = "E_HDI pad/bridge " + name
            if detailed:
                cause += (f" at Pt({rect[0]}, {rect[1]}) layer {face} {material} {prev}"
                          f" clearance_um={value:.1f} minimum={minimum}")
            key = "pad_clearance_um" if material == "copper" else "mask_web_um"
            return cause, None, [key, value]
    changed = [v for v in rs if v[1]]
    for r in runs:
        key = r["net"]
        widths = r.get("width_um", {})
        tails = {
            i
            for i, (a, b, z) in enumerate(r["lines"])
            if any((key, *p, z) in pins for p in (a, b))
        }
        # Flare checks precede insertion of *this* net's remaining strokes.
        if any(str(i) in widths for i in tails):
            return (
                "E_HDI local ECO cannot move a width transition",
                key,
                ["width_transition", key],
            )
        for i, (a, b, z) in enumerate(r["lines"]):
            if i in tails:
                continue
            for _, _, net, face, rect, _ in changed:
                if face != z or net == key:
                    continue
                # End-point test is sufficient to prove, never to exclude, a clash.
                width = widths.get(str(i), board["line"])
                upper = min(distance((*p, 0, 0), rect) for p in (a, b)) - width / 2
                if upper < gap(key, net):
                    return (
                        f"E_HDI spacing {key} L{z} Pt({a[0]}, {a[1]})",
                        key,
                        ["stroke_clearance_upper_um", upper],
                    )
    return None


def rejection(old, step, item, *, detailed=False):
    reason = item["rejection"]
    blocked = item["blocked"]
    work = item["expanded"]
    board = old["board"]
    if not {s["id"] for s in step["shifts"]} <= {p["id"] for p in board["parts"]}:
        need(
            reason == "E_BRANCH unknown part" and blocked is None and work == 0,
            "unknown part failure",
        )
        return ["unknown_part", None]
    need(
        blocked is None or blocked in {r["net"] for r in old["routes"]},
        "unknown blocked net",
    )
    first = obstruction(board, old["routes"], step, detailed=detailed)
    if first:
        cause, net, evidence = first
        need(work == 0, "planning failure cannot consume route credit")
        need(
            reason == cause and blocked == net,
            "no independent witness for reported first stop",
        )
        return evidence
    if reason == "E_HDI local ECO budget exhausted":
        need(work == step["budget"], "false exhaustion")
    return None


REPORT = {"receipt_sha256", "design_sha256", "independent_review"}


def current_record(record, generation):
    return ("design_sha256" in record["opened"] if generation is None else generation >= 72)


def revision_screen(folder, precision):
    review = parse((folder / "review.json").read_bytes())
    power = review["power"]
    cases = power.get("cases")
    def extremum(values, reduce):
        return reduce(values) if values and all(v is not None for v in values) else None

    out = dict(
        artifact=review["artifact"]["status"], access=review["access"]["status"],
        power_ok=power["ok"], cases=len(cases) if cases is not None else None,
        max_rise_k=extremum([c.get("rise_k") for c in cases or []], max),
        min_thermal_margin_k=extremum(
            [c.get("solved", {}).get("thermal_margin_k") for c in cases or []], min
        ),
    )
    if precision is not None:
        out["precision"] = precision
    return out


def impact(old, new, start, end, before, after, evidence):
    from itertools import zip_longest
    from math import dist

    board, parts = old["board"], []
    rules = board["rules"]
    for a, b in zip(board["parts"], new["board"]["parts"], strict=True):
        if a != b:
            parts.append(dict(id=a["id"], mpn=a["mpn"], from_um=a["at"], to_um=b["at"],
                              window_um=rules.get("window", {}).get(a["id"])))
    links = []
    for kind in ("bypass", "clock"):
        x, y = (r.get("links", {}).get(kind, []) for r in (start, end))
        links.extend(dict(kind=kind, before=a, after=b)
                     for a, b in zip_longest(x, y) if a != b)
    changed = sorted(key for key in start["entries"].keys() | end["entries"].keys()
                     if start["entries"].get(key) != end["entries"].get(key))
    nets = []

    def length(r):
        return sum(round(dist(a, b)) for a, b, _ in r["lines"])

    for a, b in zip(old["routes"], new["routes"], strict=True):
        name = a["net"]
        if name not in evidence:
            continue
        cut, added, lo, hi = evidence[name]
        nets.append(dict(
            net=name, changed=not same(a, b), segments_replaced=cut, added=added,
            length_delta_um=length(b) - length(a),
            default_width_um=rules.get("width_um", {}).get(name, board["line"]),
            spacing_um=rules.get("clearance", {}).get(name, board["gap"]),
            moved_vias=[{"index": i, "from": v["at"], "to": w["at"]}
                        for i, (v, w) in enumerate(zip(a["vias"], b["vias"], strict=True))
                        if v["at"] != w["at"]],
        ))
    return {
        "from": start["revision"], "parts": parts, "nets": nets,
        "constraints": dict(rules_unchanged=True, fixture_unchanged=True, changed_links=links),
        "screen": dict(before=before, after=after, opens=len(new["open"]),
                       schematic_held=end["projection"]["held"]),
        "artifacts": dict(changed=changed, logical_schematic_unchanged=True),
        "risks": {k: end[k] for k in ("holds", "evidence_gaps")},
    }


def verify_impact(item, expected, evidence, step, revision):
    actual = dict(item["impact"])
    nets = []
    spent = 0
    for raw in actual["nets"]:
        row = dict(raw)
        work = row.pop("expanded")
        _, _, lo, hi = evidence[row["net"]]
        need(integer(work) and lo <= work <= hi, "per-net work")
        spent += work
        nets.append(row)
    actual["nets"] = nets
    follow = (dict(op="review_undo", revision=revision) if item["committed"]
              else dict(op="review_move", step=step, expected=revision))
    need(same(actual, expected) and spent == item["expanded"] and same(item["next"], follow),
         "edit impact or next action")


def state(item, r):
    expected = {
        "scope": SCOPE,
        "source_key": r["source_key"],
        "engine": r["engine"],
        "board": r["board"],
        "revision": r["revision"],
        "depth": len(r.get("moves", [])),
        "measured": False,
        "production": False,
        "qualified": False,
        "manifest_sha256": r["entries"]["cam/manifest.json"],
        "schematic_sha256": r["projection"]["schematic_sha256"],
    }
    need(same({k: item[k] for k in expected}, expected), "branch metadata")


def verify(folder, package, q, frames, record, *, bpe=None, generation=None):
    """Call after transport_060.audit has matched the sequence and file bytes."""
    origin = parse((package / "receipt.json").read_bytes())
    edited = parse((folder / "cold/receipt.json").read_bytes())
    job = parse((folder / "replay.json").read_bytes())
    (move,) = job["moves"]
    need(
        same(
            job,
            dict(
                op="review_replay",
                package=q,
                moves=edited["moves"],
                expected=edited["revision"],
            ),
        ),
        "replay recipe",
    )
    need(
        record["qualified"] is False and positive(record["cold_s"]),
        "summary status or time",
    )
    pair = []
    for directory, file, r in [
        (package, "before.json", origin),
        (folder / "cold", "after.json", edited),
    ]:
        data = (directory / "design.json").read_bytes()
        d = parse(data)
        need(
            sha256(data).hexdigest() == r["entries"]["design.json"]
            and same(d, parse((folder / file).read_bytes()))
            and d["key"] == r["board"],
            "design identity",
        )
        pair.append(d)
    old, new = pair
    modern = current_record(record, generation)
    precision = None
    if modern and "max_input_error_mv" in origin["design_spec"]:
        from precision_edit import exact_hashes

        cold = folder / "cold"
        exact_hashes(cold, parse((cold / "source.json").read_bytes()), new)
        precision = new["precision"]
    evidence = {}
    expected, changed, interval = delta(old, new, move, precision=precision, evidence=evidence)
    if modern:
        before = revision_screen(package, record["opened"].get("precision"))
        after = revision_screen(folder / "cold", record["updated"].get("precision"))
        movement = impact(old, new, origin, edited, before, after, evidence)
        need((precision is not None) == ("precision" in before) == ("precision" in after),
             "unexpected precision screen")
        need(same(record["preview"]["impact"], record["updated"]["impact"]), "changed preview")
    need(
        obstruction(old["board"], old["routes"], move, detailed=modern) is None,
        "commit with known obstruction",
    )
    need(
        same(changed, record["changed"])
        and same(record["unaffected"], expected["retained"]),
        "summary count",
    )
    meter = Transfer(offline() if bpe is None else bpe)
    active = origin
    successful = []
    spend = []
    errors = 0
    unchecked = []
    causes = {}
    times = 0
    for number, ((body, reply), row) in enumerate(
        zip(frames, record["mcp"], strict=True), 1
    ):
        call = parse(body)["params"]["arguments"]["query"]
        op = call["op"]
        msg = parse(reply)
        result = msg["result"]
        (part,) = result["content"]
        need(
            set(msg) == {"id", "jsonrpc", "result"}
            and set(result) == {"content", "isError"}
            and set(part) == {"type", "text"},
            "extra MCP keys",
        )
        item = parse(part["text"])
        need(
            type(item["rev"]) is int
            and item["rev"] == 0
            and integer(item["us"])
            and positive(row["ms"])
            and item["us"] <= row["ms"] * 1000,
            "MCP timing",
        )
        times += item["us"]
        if row["error"]:
            need(
                set(item)
                == {"status", "code", "error", "hint", "location", "rev", "us"}
                and item["location"] is None
                and item["hint"]
                == "Check the referenced declaration, identifiers and units",
                "denial structure",
            )
            if op == "review_open":
                reason = "E_HDI close the current review before opening another"
            elif "file" in call:
                reason = "E_PACKAGE unknown file"
            elif op == "review_read":
                reason = "E_PACKAGE no active review"
            elif "routes" in call.get("step", {}):
                reason = "E_HDI_INPUT unknown field `routes`, expected one of `from`, `shifts`, `budget`"
            elif op == "review_undo" and active == origin:
                reason = "E_PACKAGE no rollback"
            else:
                reason = "E_HDI stale review revision"
            need(item["error"] == reason, "denial reason")
            errors += 1
        else:
            need(
                integer(item["elapsed_us"]) and item["elapsed_us"] <= item["us"],
                "elapsed time",
            )
            target = active
            keys = STATE.copy()
            if op == "review_move":
                keys |= {"head", "committed", "expanded"}
                steps = call["step"]
                work = item["expanded"]
                need(
                    integer(work)
                    and integer(steps["budget"])
                    and work <= steps["budget"] <= MAX_REVIEW_STEP,
                    "edit effort",
                )
                if item["ok"]:
                    keys |= {"delta", "local_us"}
                    need(
                        integer(item["local_us"])
                        and item["local_us"] <= item["elapsed_us"],
                        "local timing",
                    )
                    need(
                        same(item["delta"], expected)
                        and interval[0] <= work <= interval[1],
                        "local geometry or search effort",
                    )
                    successful.append(work)
                    target = edited
                    if item["committed"]:
                        active = edited
                else:
                    keys |= {"blocked", "rejection"}
                    proof = rejection(old, steps, item, detailed=modern)
                    if proof is None:
                        unchecked.append(number)
                    else:
                        causes[str(number)] = proof
                spend.append(work)
            elif op == "review_read":
                if "file" in call:
                    keys.add("content")
                    if call["file"] != "receipt.json":
                        keys.add("sha256")
                else:
                    need(item["status"] == "current", "unexpected read state")
            elif op == "review_undo":
                need(active == edited, "undo current")
                active = target = origin
            elif op == "review_close":
                keys = COMMON | {"revision"}
                need(active == origin, "close modified")
            if modern and op != "review_close" and "file" not in call:
                keys |= REPORT
                pkg = package if target == origin else folder / "cold"
                need(item["independent_review"] == "UNKNOWN"
                     and item["receipt_sha256"] == sha(pkg / "receipt.json")
                     and item["design_sha256"] == target["entries"]["design.json"],
                     "compact revision")
                if precision is not None:
                    keys.add("precision")
                    report = before if target == origin else after
                    need(same(item["precision"], report["precision"]), "precision state")
                if op == "review_move" and item["ok"]:
                    if after["cases"]:
                        keys.add("rail_cases")
                        need(same(item["rail_cases"], dict(solved=after["cases"], reused=0)),
                             "unconfirmed edit reuse")
                    keys |= {"impact", "next"}
                    verify_impact(item, movement, evidence, move, edited["revision"])
            need(set(item) == keys, "state fields")
            if op != "review_close":
                state(item, target)
        logged = [k in row for k in ("query_tokens", "reply_tokens")]
        need(
            logged == [False, False]
            or (
                all(logged)
                and row["query_tokens"] is not None
                and row["reply_tokens"] is not None
            ),
            "incomplete MCP counts",
        )
        meter.count(
            (body.encode(), reply.encode()),
            (row.get("query_tokens"), row.get("reply_tokens")),
        )
    need(not unchecked, "unresolved rejection evidence " + str(unchecked))
    need(
        len(successful) == 2 and successful[0] == successful[1] and active == origin,
        "deterministic work and undo",
    )
    return dict(
        frames=len(frames),
        denied=errors,
        edit_work=spend,
        expanded_total=sum(spend),
        accepted_work_bounds=interval,
        rejection_witnesses=causes,
        unreconstructed_rejections=unchecked,
        delta=expected,
        elapsed_server_us=times,
        transfer=meter.summary(),
    )
