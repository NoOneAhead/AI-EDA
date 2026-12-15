"""Analytic positive-resistance controls for the independent supply audit."""

from copy import deepcopy
from unittest.mock import patch
import unittest

import transfer_check_054 as transfer


def fixture():
    # S--H--M--{P,Q,I,C}. R=1 milliohm except M-Q=0.5 milliohm.
    # H is VDDA; C is a no-load pad, so voltage samples alone cannot test C.
    s, h, p, q, i, c = "A.1", "B.1", "B.2", "B.3", "B.4", "C.1"
    pins = [s, h, p, q, i, c]
    parts = []
    for ref, n in (("A", 1), ("B", 4), ("C", 1)):
        keys = [str(j + 1) for j in range(n)]
        parts.append(
            dict(
                id=ref,
                at=[0, 0],
                bottom=False,
                rot=0,
                bind={k: "VCC" for k in keys},
                package={
                    "sites": [
                        [k, None, "source" if ref == "A" else "passive", [j, 0], "land"]
                        for j, k in enumerate(keys)
                    ],
                    "lands": {"land": {}},
                },
            )
        )
    groups = {
        k: [v, "G.1"]
        for k, v in zip(("VDDA", "VDD_1", "VDD_2", "VDDIO2"), pins[1:5], strict=True)
    }
    bank = dict(
        name="controller", net="VCC", source=[s, "G.1"], feed=pins[1:5], current_a=0.12
    )
    loads = [
        dict(source=[s, "G.1"], sink=[pin, "G.2"], amps=0.002) for pin in pins[1:5]
    ]
    src = dict(
        key="board",
        board=dict(planes={"2": "VCC"}, parts=parts, copper=[1, 2, 3, 4]),
        routes=[dict(net="VCC")],
        supply_audit=dict(
            domains=[bank],
            declared_domains=[dict(bank, current_a=0.01)],
            supply_groups=dict(pairs=groups),
        ),
        physical=dict(cases=[dict(id="joint", conditions=dict(loads=loads))]),
        schematic=dict(nets=dict(VCC=pins)),
    )
    g = dict(
        nodes=7,
        edges=6,
        ports={k: j for j, k in enumerate(pins)},
        conductance_s=[
            [0, 1, 1000],
            [1, 6, 1000],
            [6, 2, 1000],
            [6, 3, 2000],
            [6, 4, 1000],
            [6, 5, 1000],
        ],
    )
    answer = dict(
        ok=True,
        board="board",
        pitch_um=500,
        copper_c=75,
        plane_refinement=4,
        conductors=dict(VCC=g),
        contact_retries=[],
    )
    after = []
    bound = dict(rows=[], cuts=[], minimum_uv=7.0, other_fraction=1.0)
    for pitch in (500, 400):
        cut = dict(source=s, higher=h, lower=[p, q], proved=True)
        bound["cuts"].append(deepcopy(cut))
        m = dict(
            net="VCC",
            pitch_um=pitch,
            cut=cut,
            copper_c=75,
            refinement=4,
            solver=dict(nodes=7, edges=6, responses=2, residual_a=0.0),
            transfer=[],
            rows=[],
            minimum_uv=7.0,
        )
        for low, expected, slope in (
            (p, 8.0, [0, 0, 2, 1, 1, 1]),
            (q, 7.0, [0, 0, 1, 1.5, 1, 1]),
        ):
            bound["rows"].append(
                dict(
                    pitch_um=pitch,
                    higher=h,
                    lower=low,
                    other_uv_per_ma=0.0,
                    required_uv_per_ma=1.0,
                    other_fraction=1.0,
                )
            )
            m["transfer"].append(
                dict(
                    higher=h,
                    lower=low,
                    volts_per_amp={
                        key: -z / 1000 for key, z in zip(pins, slope, strict=True)
                    },
                )
            )
            m["rows"].append(
                dict(case="joint", higher=h, lower=low, margin_uv=expected)
            )
        after.append(m)
    sha = transfer.canonical(src["routes"])
    trial = dict(
        ok=True,
        key="board",
        route_sha256=sha,
        reinforcement=dict(
            accepted=True,
            balance=dict(after_sha256=sha),
            final=dict(board="board", route_sha256=sha, bound=bound, after=after),
        ),
    )
    # Primal unit drives with arbitrary ground at S.
    pairs = [(s, t) for t in (h, p, q, i)]
    volts = {
        s: [0] * 4,
        h: [-1] * 4,
        p: [-1, -3, -2, -2],
        q: [-1, -2, -2.5, -2],
        i: [-1, -2, -2, -3],
        c: [-1, -2, -2, -2],
    }
    solved = (pairs, {k: [x / 1000 for x in v] for k, v in volts.items()}, 0.0)
    return src, trial, answer, solved


def change(obj, path, value):
    keys = path.split("/")
    for k in keys[:-1]:
        obj = obj[int(k) if isinstance(obj, list) else k]
    obj[keys[-1]] = value


class TransferChecks(unittest.TestCase):
    def test_primal_reuse_and_two_rhs(self):
        src, t, a, solved = fixture()
        with patch.object(
            transfer, "reciprocal", side_effect=AssertionError("unexpected solve")
        ):
            shared = transfer.check(src, t, a, 500, solved=solved)
        direct = transfer.check(src, t, a, 500)
        self.assertEqual(shared["extra_rhs"], 0)
        self.assertEqual(direct["extra_rhs"], 2)
        for record in (shared, direct):
            self.assertAlmostEqual(record["minimum_uv"], 7)
            self.assertLess(record["max_extreme_error_uv"], 1e-9)
            self.assertLess(record["max_error_uv_per_ma"], 1e-10)
            self.assertAlmostEqual(record["other_fraction"], 1)

    def test_common_reference_shift(self):
        src, t, a, solved = fixture()
        series = t["reinforcement"]["final"]["after"][0]["transfer"]
        for row in series:
            raw = row["volts_per_amp"]
            for k in raw:
                raw[k] += 0.001
        self.assertAlmostEqual(
            transfer.check(src, t, a, 500, solved=solved)["minimum_uv"], 7.0
        )

    def test_signed_fraction_and_extreme(self):
        self.assertEqual(transfer.fraction(-0.2, 2), -1)
        self.assertEqual(transfer.fraction(2.0, 1.0), 1.0)
        self.assertEqual(transfer.fraction(0.0, -0.01), 0.0)
        self.assertAlmostEqual(transfer.fraction(0.1, -0.4), 0.2)
        src, _, _, _ = fixture()
        c = {"B.1": -0.2, "B.2": 0.4, "B.3": 0.9, "B.4": 0.1}
        self.assertEqual(
            transfer.endpoints(c, src, "VCC", "A.1")["declared_domains"],
            [-2.0, 9.0, -2.0, 9.0],
        )

    def test_signed_other_must_not_be_rounded_even_close_to_zero(self):
        src, t, a, solved = fixture()
        final = t["reinforcement"]["final"]
        # Relocate the unloaded C pad to the H side of M. Both exact
        # reciprocal coefficients are now zero at C.
        a["conductors"]["VCC"]["conductance_s"][-1][0] = 1
        solved[1]["C.1"] = solved[1]["B.1"].copy()
        for mesh in final["after"]:
            for response in mesh["transfer"]:
                response["volts_per_amp"]["C.1"] = 0.0
        v = final["after"][0]["transfer"][0]["volts_per_amp"]
        v["C.1"] = 4e-14
        with self.assertRaisesRegex(ValueError, "signed coefficient"):
            transfer.check(src, t, a, 500, solved=solved)
        row = final["bound"]["rows"][0]
        row["other_uv_per_ma"] = -v["C.1"] * 1000
        row["other_fraction"] = final["bound"]["other_fraction"] = 1 / (
            1 - row["other_uv_per_ma"]
        )
        # This small coefficient is within the cross-solver tolerance. The
        # internal summary must retain its full signed value.
        report = transfer.check(src, t, a, 500, solved=solved)
        self.assertLess(report["responses"][0]["other_fraction_delta"], 0)
        row["other_fraction"] = 1.0
        with self.assertRaisesRegex(ValueError, "signed coefficient"):
            transfer.check(src, t, a, 500, solved=solved)

    def test_unused_terminal_mutation_survives_samples_only(self):
        src, t, a, solved = fixture()
        t["reinforcement"]["final"]["after"][0]["transfer"][0]["volts_per_amp"][
            "C.1"
        ] = -0.002
        with self.assertRaisesRegex(ValueError, "signed terminal"):
            transfer.check(src, t, a, 500, solved=solved)

    def test_invalid_summary_and_context(self):
        for path, value in [
            ("board", "other"),
            ("route_sha256", "stale"),
            ("bound/minimum_uv", 7.1),
            ("bound/other_fraction", 0.8),
            ("bound/rows/0/required_uv_per_ma", 1.1),
            ("bound/rows/1/other_uv_per_ma", -0.01),
            ("bound/rows/2/lower", "B.3"),
            ("bound/rows/1/higher", "B.4"),
            ("bound/rows/1/other_fraction", True),
            ("bound/rows/1/other_fraction", float("nan")),
            ("bound/cuts/0/source", "B.1"),
            ("after/1/pitch_um", 500),
            ("after/0/net", "VIN"),
            ("after/0/refinement", 5),
            ("after/0/copper_c", 25),
            ("after/0/minimum_uv", -1.0),
            ("after/0/solver/responses", 3),
            ("after/0/solver/edges", 7),
            ("after/0/solver/residual_a", -1e-10),
            ("after/0/rows/0/case", "missing"),
            ("after/0/rows/0/higher", "B.4"),
            ("after/0/rows/0/margin_uv", 8.001),
            ("after/0/transfer/1/lower", "B.2"),
            ("after/0/transfer/0/higher", "B.2"),
            ("after/0/transfer/0/volts_per_amp", {}),
            ("after/0/transfer/0/volts_per_amp/A.1", 1e-3),
            ("after/0/transfer/1/volts_per_amp/fake", 0),
            ("after/0/transfer/1/volts_per_amp/B.3", float("inf")),
            ("after/0/transfer/1/volts_per_amp/B.2", 0.001),
        ]:
            with self.subTest(path=path):
                src, t, a, solved = fixture()
                change(t["reinforcement"]["final"], path, value)
                with self.assertRaises(ValueError):
                    transfer.check(src, t, a, 500, solved=solved)

    def test_invalid_answer_or_current_columns(self):
        for path, value in [
            ("board", "stale"),
            ("pitch_um", 400),
            ("contact_retries", [1]),
            ("ok", False),
            ("conductors/VCC/ports/B.3", 2),
            ("conductors/VCC/ports/C.1", 22),
            ("conductors/VCC/edges", 10),
            ("conductors/VCC/conductance_s", []),
        ]:
            with self.subTest(path=path):
                src, t, a, solved = fixture()
                change(a, path, value)
                with self.assertRaises(ValueError):
                    transfer.check(src, t, a, 500, solved=solved)
        src, t, a, (pairs, rows, _) = fixture()
        for solved in [
            (pairs, rows, 1.0),
            (pairs, rows, float("nan")),
            (pairs[:-2], rows, 0.0),
            (pairs + [pairs[0]], rows, 0.0),
            (pairs, dict(rows, **{"B.1": [1, 2, 3, 4]}), 0.0),
        ]:
            with self.assertRaises(ValueError):
                transfer.check(src, t, a, 500, solved=solved)
        a["conductors"]["VCC"]["conductance_s"][0][-1] = -1
        with self.assertRaisesRegex(ValueError, "conductance"):
            transfer.check(src, t, a, 500, solved=(pairs, rows, 0.0))

    def test_nonpassive_and_reversed_currents(self):
        for edit in ("backflow", "second_driver", "empty", "duplicate"):
            with self.subTest(edit=edit):
                src, t, a, solved = fixture()
                loads = src["physical"]["cases"][0]["conditions"]["loads"]
                if edit == "backflow":
                    loads[0]["amps"] = -1e-9
                if edit == "second_driver":
                    loads[0]["source"][0] = "B.4"
                if edit == "empty":
                    loads.clear()
                if edit == "duplicate":
                    src["physical"]["cases"] *= 2
                with self.assertRaises(ValueError):
                    transfer.check(src, t, a, 500, solved=solved)


if __name__ == "__main__":
    unittest.main()
