"""Run a local AI-EDA MCP editing session using only the Python standard library."""
import itertools
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "dist/aieda.exe"
if not ENGINE.is_file():
    ENGINE = ROOT / "target/release/aieda.exe"


def demo():
    with tempfile.TemporaryDirectory(prefix="aieda-demo-") as workdir, subprocess.Popen(
        [ENGINE, "mcp"], cwd=workdir, stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as proc:
        serial = itertools.count(1)

        def rpc(method, params, notify=False):
            req = dict(jsonrpc="2.0", method=method, params=params)
            if not notify:
                req["id"] = next(serial)
            proc.stdin.write(json.dumps(req, separators=(",", ":")).encode() + b"\n")
            proc.stdin.flush()
            if not notify:
                reply = json.loads(proc.stdout.readline())
                if reply.get("id") != req["id"] or "error" in reply:
                    raise RuntimeError(reply)
                return reply["result"]

        def call(name, **args):
            result = rpc("tools/call", dict(name=name, arguments=args))
            data = json.loads(result["content"][0]["text"])
            if result["isError"]:
                raise RuntimeError(data)
            print(name, json.dumps(data, separators=(",", ":")))
            return data

        try:
            rpc("initialize", dict(protocolVersion="2025-11-25", capabilities={},
                                   clientInfo=dict(name="edit-session", version="1")))
            rpc("notifications/initialized", {}, notify=True)
            code = (ROOT / "examples/filter4.board").read_text(encoding="utf-8")
            initial = call("eval", code=code)
            call("tx", action="checkpoint", tag="original", base=initial["rev"])
            edits = [dict(id="R1", at_um=[14000, 18000])]
            trial = call("eval", base=initial["rev"], edits=edits, delta=True, preview=True)
            if trial["rev"] != initial["rev"] or trial["cost"]["reused"] != 7:
                raise RuntimeError("Preview did not preserve the seven unrelated nets")
            call("eval", base=initial["rev"], edits=edits, delta=True, branch="moved")
            branch = call("tx", base=initial["rev"], action="compare", tag="moved")
            if branch["delta"] != trial["delta"]:
                raise RuntimeError("Branch differs from preview")
            moved = call("tx", base=initial["rev"], action="checkout", tag="moved")
            part = call("inspect", target="R1")
            if part["pins"][0]["at_um"] != [13000, 18000]:
                raise RuntimeError("Move failed")
            call("export", base=moved["rev"], dir="filter_run1", views=True)
            check = subprocess.check_output([ENGINE, "verify", "filter_run1"], cwd=workdir)
            print("verify", check.decode().strip())
            # A second design can be ranked without overwriting the first.
            other = (ROOT / "examples/analog.board").read_text(encoding="utf-8")
            ranked = call("explore", base=moved["rev"], code=other, via_cost_um=0)
            chosen = call("eval", base=ranked["rev"], batch=ranked["batch"],
                          variant=ranked["best"])
            if not chosen.get("from_explore") or chosen["length_um"] != ranked["candidates"][0]["length_um"]:
                raise RuntimeError("Candidate selection failed")
            call("export", base=chosen["rev"], dir="analog_run1", views=True)
            # ERC can reject a hypothetical patch without committing it.
            controller = (ROOT / "examples/mcu.board").read_text(encoding="utf-8")
            model = call("eval", base=chosen["rev"], code=controller)
            preview = rpc("tools/call", dict(name="erc", arguments={
                "base": model["rev"], "patch": {"pin J1.1": "source(6V)"}
            }))
            fault = json.loads(preview["content"][0]["text"])
            if not preview["isError"] or fault["issues"][0]["code"] != "E_ERC_VOLTAGE":
                raise RuntimeError("Unexpected electrical check result")
            print("rejected", fault["issues"][0]["code"], "rev", fault["rev"])
            call("export", base=model["rev"], dir="mcu_run1", views=True)
            call("tx", action="rollback", tag="original", base=model["rev"])
            if call("inspect", target="R1")["pins"][0]["at_um"] != [11000, 18000]:
                raise RuntimeError("Restore failed")
        finally:
            proc.stdin.close()
            proc.wait(timeout=10)


if __name__ == "__main__":
    demo()
