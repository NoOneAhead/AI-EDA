"""Validate PCB feedback against real routed copper, retaining all alternatives."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import os


def ladder(n):
    # Synthetic RC ladder. No part coordinates or placement windows.
    lines = [
        "board rc = rect(36mm,24mm) | layers(2)",
        "rules strategy=balanced angles=45",
        "keepout place 16mm,9mm,20mm,15mm",
        'J = part("HDR3") | auto()',
    ]
    for i in range(n):
        lines.append(f'R{i} = part("R0805", "1k") | auto()')
    for i in range(n):
        lines.append(f'C{i} = part("C0805", "100n") | auto()')
    lines.append("net IN = [J.1,R0.1]")
    for i in range(n):
        far = "J.2" if i == n - 1 else f"R{i+1}.1"
        lines.append(f"net ST{i} = [R{i}.2,C{i}.1,{far}]")
    lines.append("net GND = [J.3," + ",".join(f"C{i}.2" for i in range(n)) + "]")
    return "\n".join(lines)


def cases(root):
    for name in ("analog", "mcu"):
        text = (root / "examples" / (name + ".board")).read_text("utf8")
        yield name, text, {}
        if name == "analog":
            yield "frozen", text, dict(lock=["U1", "C1", "R1", "R2"])
        else:
            yield "graph_input", text.replace("rules ", "rules placement=graph ", 1), {}
    for n in (2, 4, 6):
        yield "ladder" + str(n), ladder(n), {}
    yield "short", """board link = rect(24mm,12mm) | layers(2)
rules grid=0.2mm strategy=balanced
X = part("TP") | at(4mm,6mm)
Y = part("TP") | rotate(0) | auto()
net W = [X.1,Y.1]
""", {}
    raw = root / "output/v0.28.0/G/trials/bank4/system.json"
    for b in json.loads(raw.read_bytes())["boards"]:
        yield "G26/" + b["id"], b["text"], {}


def fingerprint(exe, root, code):
    """One MCP evaluation, then read every part, pad, net, via and segment."""
    with subprocess.Popen([exe, "mcp"], cwd=root, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, env=dict(os.environ,
                          AIEDA_LIBRARY=str(root / "library"))) as p:
        def ask(name, **args):
            msg = dict(jsonrpc="2.0", id=1, method="tools/call",
                       params=dict(name=name, arguments=args))
            p.stdin.write((json.dumps(msg) + "\n").encode())
            p.stdin.flush()
            reply = json.loads(p.stdout.readline())["result"]
            assert not reply["isError"], reply
            result = json.loads(reply["content"][0]["text"])
            result.pop("us")  # wall-clock latency is not part of physical geometry
            return result

        ask("eval", code=code)
        header = ask("inspect")
        h = sha256()
        h.update(json.dumps(header, sort_keys=True).encode())
        for name in header["parts"] + header["nets"]:
            h.update(json.dumps(ask("inspect", target=name), sort_keys=True).encode())
            h.update(b"\n")
        p.stdin.close()
        assert p.wait(timeout=10) == 0
        return h.hexdigest()


def main():
    if not __debug__:
        raise RuntimeError("run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, help="Optional v0.29 same-input MCP comparison")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    root, exe = args.root.resolve(), args.exe.resolve()

    def call(command, code, *other):
        p = subprocess.run(
            [exe, command, "-", *other], input=code.encode(), capture_output=True,
            env=dict(os.environ, AIEDA_LIBRARY=str(root / "library")), cwd=root,
            timeout=300,
        )
        if p.returncode not in (0, 1):
            raise RuntimeError((p.returncode, p.stderr))
        return json.loads(p.stdout)

    rows = []
    for name, text, extra in cases(root):
        q = dict(op="feedback", budget=4, via_cost_um=2000, detail=True, source=True, **extra)
        result = call("pcb", text, json.dumps(q))
        row = dict(name=name, input_sha256=sha256(text.encode()).hexdigest(), result=result)
        rows.append(row)
        if "error" in result:
            continue
        if args.baseline:
            original = fingerprint(args.baseline.resolve(), root, text)
            current = fingerprint(exe, root, text)
            row["history"] = dict(baseline=original, current=current)
        source = result.pop("source")
        row["source_sha256"] = sha256(source.encode()).hexdigest()
        # Candidate and base are independently reparsed and routed from their DSL.
        for key, code in (("before", text), ("after", source)):
            v = call("profile", code)
            assert v["status"] == "pass", (name, key, v)
            routed, m = v["result"], result[key]
            assert routed["constraints"]["hard"] == "pass"
            assert routed["length_um"] == m["length_um"]
            assert routed["vias"] == m["vias"]
            assert routed["constraints"]["soft_penalty_um"] == m["penalty_um"]
        scores = [result["before"]["score_um"]]
        for alt in result["rows"]:
            if "metrics" in alt:
                m = alt["metrics"]
                cost = m["length_um"] + q["via_cost_um"] * m["vias"] + m["penalty_um"]
                assert cost == m["score_um"]
                scores.append(cost)
        assert result["after"]["score_um"] == min(scores)
        assert (result["selected"] == 0) == (min(scores) == scores[0])
        if name == "frozen":
            assert not result["selected"] and text == source
        assert len(result["rows"]) <= q["budget"]
        if not result["selected"]:
            assert text == source
    out = dict(engine=sha256(exe.read_bytes()).hexdigest(), cases=rows)
    if args.baseline:
        out["baseline"] = sha256(args.baseline.read_bytes()).hexdigest()
    report = json.dumps(out, separators=(",", ":"), ensure_ascii=False)
    if args.out:
        args.out.write_text(report + "\n", encoding="utf8")
    else:
        print(report)
    if any("error" in r["result"] for r in rows):
        raise SystemExit("base or feedback failed, see report")
    if args.baseline and any(r["history"]["baseline"] != r["history"]["current"] for r in rows):
        raise SystemExit("unchanged input produced a different board, see report")


if __name__ == "__main__":
    main()
