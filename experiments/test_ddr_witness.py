"""Offline negative controls for a recorded, committed DDR geometry retune."""

from copy import deepcopy
from pathlib import Path
import argparse
import json
import unittest
import ddr_witness as w


class DonorCuts(unittest.TestCase):
    def test_mandatory_region_and_alternative(self):
        import networkx as nx
        from ddr_reach_050 import required_portals

        g = nx.Graph()
        a, b, c = (1, 0), (8, 0), (1, 1)
        ends = {"near": [a], "far": [c], "branch": [b]}
        nx.add_path(g, [a, ("tap", 10), b, ("tap", 20), c])
        self.assertEqual(required_portals(g, ends), {10, 20})
        nx.add_path(g, [a, ("tap", 11), b])
        self.assertEqual(required_portals(g, ends), {20})
        self.assertIsNone(required_portals(g, dict(ends, far=[])))
        self.assertEqual(required_portals(g, dict(ends, far=[b, c])), set())

    def test_strict_spacing(self):
        from ddr_reach_050 import single_site

        self.assertTrue(single_site((0, 1, 3, 5), 6))
        self.assertFalse(single_site((0, 1, 3, 5), 5))
        self.assertFalse(single_site((0, 1, 3, 5), 4))

    def test_archived_relay_copper(self):
        from common_024 import read

        root = Path(__file__).resolve().parents[1]
        store = root / "output/development/relay"
        report = w.verify_dirs(store / "cold-before/original", store / "cold-after/original", root)
        self.assertEqual(json.loads(json.dumps(report["relay"])), read(store / "original.json")["relay"])

    def test_archived_closed_chain(self):
        from common_024 import read

        root = Path(__file__).resolve().parents[1]
        store = root / "output/development"
        src = store / "exchange/cold-after/original"
        dst = store / "chain/cold-after/original"
        report = w.verify_dirs(src, dst, root)
        self.assertEqual(json.loads(json.dumps(report["chain"])), read(store / "chain/original.json")["chain"])
        self.assertFalse(report["after"]["strict_open"])
        self.assertFalse(report["after"]["physical_open"])
        self.assertTrue(report["holds"])

    def test_archived_donor_regions(self):
        self.archived_regions("relay")

    def test_tree_donor_regions(self):
        self.archived_regions("tree")

    def test_link_and_swap_donor_regions(self):
        for name in ("taplink", "swap", "center", "stitch", "pivot"):
            with self.subTest(name=name):
                self.archived_regions(name)

    def test_access_components_and_hall_bounds(self):
        for name in ("center", "stitch", "pivot"):
            with self.subTest(name=name):
                self.surface_bound(name)

    def surface_bound(self, name):
        """Recompute the contact sets and exhaust every subset of contested terminals."""
        from itertools import combinations
        from common_024 import read, sha
        from ddr_reach_050 import Audit, single_site

        root = Path(__file__).resolve().parents[1] / "output/bus-study"
        source = root / name / "stdout.json"
        sol = read(source)["design"]["solution"]
        geom = Audit(sol)
        data = read(root / f"{name}-surface.json")
        self.assertEqual(sha(source), data["source"])
        self.assertEqual(sol["revision"], data["revision"])
        model = data["surface"]
        full = {r["net"] for r in sol["routes"]} - geom.protected - geom.sheets - geom.primary
        locked = {k for k in full if sol["diagnostic"]["work"][k] == sol["board"]["budget"]}
        self.assertEqual(sorted(locked), model["frozen"])
        self.assertEqual(sorted(full-locked), model["active"]["released"])
        trials = [model["active"], *model["local"].values(), *(r["final"] for r in model["paths"].values())]
        if locked:
            self.assertEqual(sorted(full), model["all_ordinary"]["released"])
            trials.append(model["all_ordinary"])
        else:
            self.assertIsNone(model["all_ordinary"])
        self.assertEqual(model["targets"], sol["open"])
        for trial in trials:
            owners = trial["owners"]
            self.assertEqual(owners, {p: geom.pins[p]["net"] for p in trial["face_regions"]})
            faces = {pin: set(map(tuple, zones)) for pin, zones in trial["face_regions"].items()}
            possible = {p: {int(j) for j, area in trial["drills"].items()
                            if zones.intersection(map(tuple, area["zones"]))} for p, zones in faces.items()}
            small = {int(j) for j, area in trial["drills"].items()
                     if single_site(area["bounds"], model["min_separation_um"])}
            bound = {}
            for p, net in owners.items():
                (other,) = [q for q in owners if q != p and owners[q] == net]
                if not (faces[p] & faces[other] or possible[p] & possible[other] or possible[p] - small):
                    bound[p] = sorted(possible[p])
            self.assertEqual(bound, trial["bounded"])
            for target, row in trial["cases"].items():
                pins = [p for p in bound if owners[p] in trial["released"] + [target]]
                def slots(group):
                    return {j for p in group for j in bound[p]}
                witness = row["witness"]["pins"]
                self.assertTrue(set(witness) <= set(pins))
                self.assertEqual(row["witness"]["slots"], sorted(slots(witness)))
                self.assertEqual(len(witness)-len(slots(witness)), row["deficit"])
                self.assertEqual(row["capacity"] + row["deficit"], len(pins))
                self.assertEqual(row["deficit"], max(size-len(slots(group))
                                 for size in range(len(pins)+1) for group in combinations(pins, size)))
        for k, rows in model["extensions"].items():
            trial = model["paths"][k]
            cut = set(model["local"][k]["released"])
            self.assertEqual(set(rows), full - cut)
            self.assertEqual(geom.pins[trial["pin"]]["net"], k)
            for i, record in enumerate(trial["steps"]):
                costs = record["trials"] if i else rows
                self.assertEqual(set(costs), (set(record["neighbors"]) if i else full) - cut)
                winner = min((r["deficit"], -r["area_um2"], n) for n, r in costs.items())
                self.assertEqual(winner[-1], record["pick"])
                cut.add(winner[-1])
                following = trial["steps"][i+1:]
                area = following[0]["before_um2"] if following else trial["final"]["area_um2"]
                self.assertEqual(area, -winner[1])
            self.assertEqual(sorted(cut), trial["final"]["released"])
            self.assertEqual(sorted(cut-set(trial["final"]["owners"].values())), trial["omitted"])

    def test_surface_barriers_keep_drilled_holes(self):
        """Delete top segments on copies and compare with the obstacle-filter implementation."""
        from common_024 import read, sha
        from ddr_reach_050 import Audit, solve

        root = Path(__file__).resolve().parents[1] / "output/bus-study"
        source = root / "stitch/stdout.json"
        sol = read(source)["design"]["solution"]
        data = read(root / "stitch-surface.json")
        self.assertEqual(sha(source), data["source"])
        geometry = Audit(sol)
        model = data["surface"]
        sample = model["fixed_owners"]
        self.assertFalse(model["frozen"])
        self.assertEqual(sample["targets"], sorted(k for k, case in model["active"]["cases"].items()
                                                   if case["deficit"]))
        released = set(model["active"]["released"])
        self.assertEqual(set(sample["trials"]), {r["net"] for r in sol["routes"]}-released)
        slots = sorted(model["active"]["owners"])
        for name, record in sample["trials"].items():
            with self.subTest(owner=name):
                copy = deepcopy(sol["routes"])
                wire, = [r for r in copy if r["net"] == name]
                wire["lines"] = [s for s in wire["lines"] if s[2] != 1]
                region = Audit(dict(sol, routes=copy))
                check = solve(region, slots, released, surface=sample["targets"])
                self.assertEqual(record["top_traces_only"], {k: row["deficit"] for k, row in check["cases"].items()})
                pins = [p for p in sol["pins"] if p["net"] == name]
                counted = len(pins) == 2 and all(
                    p["l"] == 1 and all(m+2*geometry.proc["mask_bridge"] >= size+2*geometry.gap
                                       for m, size in zip(p["land"]["mask"], p["land"]["size"], strict=True))
                    for p in pins)
                self.assertEqual(counted, record["counted"])
                missing = Audit(dict(sol, routes=[r for r in copy if r["net"] != name]))
                contacts = slots + ([p["id"] for p in pins] if counted else [])
                check = solve(missing, contacts, released | {name}, surface=sample["targets"])
                self.assertEqual(record["removed"], {k: row["deficit"] for k, row in check["cases"].items()})

    def test_occupied_corners(self):
        """Compare the exclusion with known routes and recheck every unused-site choice."""
        import math
        from common_024 import read, sha
        from ddr_reach_050 import Audit, separation, solve
        from itertools import combinations

        root = Path(__file__).resolve().parents[1] / "output/bus-study"
        src = root / "stitch/stdout.json"
        index = root / "stitch-surface.json"
        sol = read(src)["design"]["solution"]
        record = read(root / "stitch-corners.json")
        self.assertEqual((sha(src), sha(index), sol["revision"]),
                         (record["source"], record["surface"], record["revision"]))
        active = read(index)["surface"]["active"]
        geom = Audit(sol)
        runs = {r["net"]: r for r in sol["routes"]}
        targets = {row["target"] for row in record["rows"]}
        target, = targets
        pins = active["cases"][target]["witness"]["pins"]
        released = set(active["released"])

        def proof(model, group):
            return solve(model, sorted(active["owners"]), released,
                         surface=[target], occupancy=group)["occupied"]

        self.assertEqual(proof(geom, pins)["status"], "initial_deficit")
        # For every established end, its actual first via must remain in the graph.
        established = [pin for pin in pins if active["owners"][pin] in runs]
        positive = proof(geom, established)
        self.assertEqual(positive["status"], "unresolved")
        fixed, = positive["trials"]
        used = set()
        for pin in established:
            start = geom.pins[pin]["at"]
            route = runs[active["owners"][pin]]
            end, = [q if p == start else p for p, q, l in route["lines"] if l == 1 and start in (p, q)]
            self.assertIn(end, [v["at"] for v in route["vias"]])
            x, y = end
            hit, = [j for j in fixed["reachable"][pin]
                    for u, v, s, t in [positive["bounds"][str(j)]] if u <= x <= s and v <= y <= t]
            used.add(hit)
        self.assertEqual(len(used), len(established))
        pair = sorted({k for row in record["rows"] for k in row["moved"]})
        self.assertEqual(len(pair), 2)
        self.assertEqual(sorted(tuple(sorted(r["moved"])) for r in record["rows"]),
                         sorted(group for n in (1, 2) for group in combinations(pair, n)))
        for row in record["rows"]:
            self.assertTrue(row["check"]["geometry_drc"])
            self.assertEqual(row["check"]["open"], sol["open"])
            self.assertEqual(row["relaxed"]["deficit"], 0)
            changed = dict(runs)
            for k in row["moved"]:
                route = runs[k]
                hole = min(route["vias"], key=lambda v: min(math.dist(v["at"], geom.pins[p]["at"]) for p in pins))
                changed[k] = corner_move(route, hole["at"], row["offset_um"])
                self.assertEqual(changed[k]["vias"], route["vias"])
                self.assertEqual(*[sum(math.dist(a, z) for a, z, _ in r["lines"]) for r in (route, changed[k])])
            board = dict(sol, routes=list(changed.values()))
            self.assertEqual(w.digest(board["routes"]), row["copper"])
            verified = proof(Audit(board), pins)
            self.assertEqual(json.loads(json.dumps(verified)), row["occupied"])
            self.assertEqual(verified["status"], "conflict")
            holes = set(map(int, verified["bounds"]))
            choices = holes if len(holes) > len(pins) else {None}
            self.assertEqual([r["unused"] for r in verified["trials"]], sorted(choices))
            for u, v, x, y in verified["bounds"].values():
                self.assertLess(math.hypot(x-u, y-v), separation(geom))
            for case in verified["trials"]:
                links = case["reachable"]
                self.assertEqual(set(links), set(pins))
                self.assertTrue(all(case["unused"] not in sites for sites in links.values()))
                # Independent Hall witness, without calling the matching routine.
                witness = case["result"]["witness"]
                options = {j for pin in witness["pins"] for j in links[pin]}
                self.assertEqual(sorted(options), witness["slots"])
                self.assertEqual((len(witness["pins"]), len(options)), (4, 3))

    def test_rectangular_peer_cannot_be_omitted(self):
        """A relaxation that counted only array-to-array signals missed a displaced owner."""
        from common_024 import read
        from ddr_reach_050 import Audit, solve

        root = Path(__file__).resolve().parents[1] / "output/bus-study"
        sol = read(root / "center/stdout.json")["design"]["solution"]
        model = read(root / "center-surface.json")["surface"]
        target, donor = "CS_N", "RTC_POR_N"
        path = model["paths"][target]
        cut = set(model["local"][target]["released"])
        for step in path["steps"]:
            cut.add(step["pick"])
            if donor in cut:
                break
        self.assertIn(donor, cut)
        geom = Audit(sol)
        keys = [p for p, k in path["final"]["owners"].items() if k in cut | {target}]
        self.assertTrue(any(geom.pins[p]["land"]["rect"] for p in keys if geom.pins[p]["net"] == donor))
        reduced = [p for p in keys if geom.pins[p]["net"] != donor]
        for group, shortage in ((reduced, 0), (keys, 1)):
            proof = solve(geom, group, cut, surface=[target])
            self.assertEqual(shortage, proof["cases"][target]["deficit"])

    def test_minimal_cuts(self):
        from ddr_reach_050 import minimal_cuts
        options = set(map(frozenset, ("AB", "AC", "ABC", "A", "CD")))
        self.assertEqual(minimal_cuts(options), [frozenset("A"), frozenset("CD")])
        self.assertEqual(minimal_cuts(options | {frozenset()}), [frozenset()])

    def test_shared_pair_and_spare(self):
        import networkx as nx
        from shapely import box
        from ddr_reach_050 import shared_pair

        g = nx.Graph()
        x, y = (1, 0), (3, 0)
        for i in (0, 1):
            nx.add_path(g, [x, ("tap", i), y])
        terminals = [{"a": [x], "b": [y]} for _ in range(3)]
        via = [box(10*i, 0, 10*i+3, 4) for i in range(3)]
        self.assertEqual([r["region"] for r in shared_pair(g, terminals, via, 6)], [0, 1])
        self.assertEqual(shared_pair(g, terminals, via, 5), [])
        nx.add_path(g, [x, ("tap", 2), y])
        self.assertEqual(shared_pair(g, terminals, via, 6), [])

    def test_released_supply_returns(self):
        """With a signal leg in place, flood from every through-via region on the plane."""
        from common_024 import read
        from ddr_reach_050 import Audit
        import networkx as nx

        store = Path(__file__).resolve().parents[1] / "output/bus-study"
        data = read(store / "swap-support.json")
        single = read(store / "swap-donor.json")
        sol = read(store / "swap/stdout.json")["design"]["solution"]
        geom = Audit(sol)
        self.assertEqual(data["source"], single["source"])
        self.assertEqual(set(data["removed"]), set(single["removed"])-set(single["ordinary"]))
        modes = set()
        for name, result in data["removed"].items():
            self.assertEqual({k: v for k, v in result.items() if k not in ("support", "budget")},
                             single["removed"][name])
            if not result["paths"]:
                continue
            budget = result["budget"]
            self.assertEqual(budget["left"] + sol["diagnostic"]["work"][name], sol["board"]["budget"])
            entries = [dict(step, target=e["net"]) for r in sol["diagnostic"]["rounds"]
                       for e in r.get("augment", []) if not e["accepted"]
                       for step in e["trials"] if step["net"] == name]
            self.assertEqual(entries, budget["rejected_augment"])
            self.assertEqual(budget["rejected_work"], sum(e["cost"] for e in entries))
            proof = result["support"]
            if name in geom.sheets:
                modes.add("plane")
                loose = Audit(dict(sol, routes=[r for r in sol["routes"] if r["net"] != name]))
                pins = [i for i, p in geom.pins.items() if p["net"] in result["paths"] and not geom.enumerate(i)[-1]]
                self.assertEqual({r["pin"] for r in proof["launches"]}, set(pins))
                for pin in pins:
                    self.assertEqual({tuple(r["leg"]["vias"][0]["at"]) for r in proof["launches"] if r["pin"] == pin},
                                     loose.enumerate(pin)[-1])
                for launch in proof["launches"]:
                    g = nx.Graph()
                    for j, zones in launch["tap_to_regions"].items():
                        g.add_edges_from(("plane", tuple(z)) for z in zones)
                    self.assertEqual(set(launch["terminals"]), {s for s, p in geom.pins.items() if p["net"] == name})
                    for pin, zones in launch["terminals"].items():
                        g.add_edges_from((pin, tuple(z)) for z in zones)
                    reached = nx.node_connected_component(g, "plane")
                    self.assertEqual(sorted(set(launch["terminals"]) - reached), launch["missing"])
                    self.assertTrue(launch["missing"])
                    retained = [r for r in sol["routes"] if r["net"] != name]
                    for key in launch["missing"]:
                        def exposed(remove):
                            kept = [r for r in retained if r["net"] not in remove]
                            scratch = Audit(dict(sol, routes=kept + [launch["leg"]]))
                            return scratch.enumerate(key)[-1]
                        for release in launch["release_options"][key]:
                            self.assertTrue(set(release) <= set(single["ordinary"]))
                            self.assertTrue(exposed(release))
                            for k in release:
                                self.assertFalse(exposed(set(release)-{k}))
            else:
                modes.add("tree")
                for target, case in proof["cases"].items():
                    self.assertEqual(case["status"], "single_site_conflict")
                    self.assertTrue(case["conflicts"])
                    for clash in case["conflicts"]:
                        x, y, u, v = clash["bounds"]
                        self.assertLess((x-u)**2 + (y-v)**2, proof["min_separation_um"]**2)
                        for net in (name, target):
                            g = nx.Graph()
                            for j, zones in proof["tap_to_regions"].items():
                                g.add_edges_from((int(j), tuple(z)) for z in zones)
                            terminals = proof["terminals"][net]
                            for key, zones in terminals.items():
                                g.add_edges_from((key, tuple(z)) for z in zones)
                            start = next(iter(terminals))
                            self.assertTrue(set(terminals) <= nx.node_connected_component(g, start))
                            g.remove_node(clash["region"])
                            self.assertFalse(set(terminals) <= nx.node_connected_component(g, start))
        self.assertEqual(modes, {"plane", "tree"})

    def test_branching_on_exclusive_sites(self):
        import networkx as nx
        from ddr_reach_050 import exclusion_tree

        graph = nx.Graph()
        start, finish = (1, 0), (1, 1)
        for j in range(2):
            nx.add_path(graph, [start, ("tap", j), finish])
        small = {j: (0, 0, 1, 1) for j in range(2)}
        ends = {n: {"left": [start], "right": [finish]} for n in ("x", "y", "z")}
        self.assertIsNone(exclusion_tree(graph, ends, small, limit=1))
        self.assertIsNone(exclusion_tree(graph, ends, {0: small[0]}))
        self.assertIsNotNone(exclusion_tree(graph, ends, small))
        ends.pop("z")
        self.assertIsNone(exclusion_tree(graph, ends, small))

    def test_tree_stem_occupies_one_site(self):
        import networkx as nx
        from ddr_reach_050 import exclusion_tree

        g = nx.Graph()
        left, right, branch = (1, 0), (1, 1), (1, 2)
        g.add_edges_from((("tap", 0), zone) for zone in (left, right, branch))
        tree = {"tap_net": {"in": [left], "out": [right], "load": [branch]}}
        small = {0: (0, 0, 1, 1)}
        self.assertIsNone(exclusion_tree(g, tree, small))
        tree["other"] = {"source": [left], "sink": [branch]}
        proof = exclusion_tree(g, tree, small)
        self.assertEqual({x["missing"] for x in proof["exclude"]}, set(tree))

    def test_reference_cuts(self):
        from common_024 import read, sha
        from ddr_reach_050 import Audit, launch_cuts
        from ddr_aperture_052 import route_clearance
        from shapely import LineString, Point

        store = Path(__file__).resolve().parents[1] / "output/bus-study"
        record = read(store/"span-reference.json")
        source = store/"span/stdout.json"
        sol = read(source)["design"]["solution"]
        rows = record["reference"]["trials"]
        self.assertEqual((sha(source), sol["revision"]), (record["source"], record["revision"]))
        self.assertEqual(record["reference"]["engine"], read(store/"span/cost.json")["engine"])
        audit = Audit(sol)
        ordinary = {r["net"] for r in sol["routes"]} - audit.primary - audit.protected - audit.sheets
        names = {n: [key for key, pin in audit.pins.items() if pin["net"] == n] for n in ordinary | set(sol["open"])}
        levels = {i for i in range(1, len(audit.b["copper"])+1) if str(i) not in audit.b["planes"]}
        self.assertCountEqual(levels, [t["add"][2] for t in rows])
        for t in rows:
            a, z, layer = t["add"]
            original = next(r for r in sol["routes"] if r["net"] == t["net"])
            self.assertIn(t["net"], sol["diagnostic"]["domains"]["references"])
            self.assertTrue({tuple(a), tuple(z)} <= {tuple(h["at"]) for h in original["vias"]})
            self.assertCountEqual([p for i in t["remove"] for p in original["lines"][i][:2]],
                                  [a, z, t["corner"], t["corner"]])
            expected = sorted({k or "obstacle" for _, k in audit.conflicts(LineString([a, z]), t["net"], layer)})
            self.assertEqual(t["conflicts"], expected)
            if expected:
                self.assertNotIn("geometry_drc", t)

        choice, = [t for t in rows if t.get("geometry_drc")]
        self.assertEqual(choice["opened"], sol["open"])
        trial = deepcopy(sol)
        edited = next(r for r in trial["routes"] if r["net"] == choice["net"])
        original = deepcopy(edited)
        for i in sorted(choice["remove"], reverse=True):
            edited["lines"].pop(i)
        edited["lines"].append(choice["add"])
        self.assertEqual(w.digest(trial["routes"]), choice["routes"])
        free = Audit(dict(sol, routes=[r for r in sol["routes"] if r["net"] != choice["net"]]))
        route_clearance(free, edited["net"], edited)
        self.assertEqual(w.power_delta(sol, trial, original, edited), choice["resistance"])
        self.assertEqual(choice["resistance"]["increased"], 0)
        after = Audit(trial)
        exposed = {p for n in sol["open"] for p in names[n] if launch_cuts(audit, p, ordinary) != [frozenset()]
                   and launch_cuts(after, p, ordinary) == [frozenset()]}
        self.assertTrue(exposed)
        self.assertEqual(exposed, choice["probes"].keys())
        for pin, item in choice["probes"].items():
            target = after.pins[pin]["net"]
            self.assertTrue(any(list(pt) == choice["corner"] and not list(after.conflicts(leg, target, 1))
                                and not list(after.conflicts(Point(pt), target, 0)) for pt, leg in after.patterns(pin)))
            self.assertCountEqual(names[target], [pin, item["peer"]])
            cuts = launch_cuts(after, item["peer"], ordinary)
            self.assertEqual(item["cuts"], list(map(sorted, cuts)))
            self.check_joint_cases(after, names, item["single_releases"],
                                   {(tuple(c), target) for c in cuts if len(c) == 1})

    def test_joint_cuts(self):
        """Rebuild incidence graphs and remove each candidate articulation independently."""
        for name in ("swap", "pivot", "joined", "strobes", "fanout", "span"):
            with self.subTest(name=name):
                self.archived_joint(name, name != "swap", name not in ("swap", "pivot"))

    def archived_joint(self, name, alternatives, displaced):
        from itertools import combinations
        from common_024 import read, sha
        from ddr_reach_050 import Audit, launch_cuts

        store = Path(__file__).resolve().parents[1] / "output/bus-study"
        record = read(store / f"{name}-joint.json")
        source = store / name / "stdout.json"
        sol = read(source)["design"]["solution"]
        self.assertEqual((sha(source), sol["revision"]), (record["source"], record["revision"]))
        audit = Audit(sol)
        summary = record["joint"]
        ordinary = {r["net"] for r in sol["routes"]} - audit.primary - audit.protected - audit.sheets
        self.assertEqual(sorted(ordinary), summary["ordinary"])
        self.assertEqual({n: sol["board"]["budget"] - sol["diagnostic"]["work"][n] for n in ordinary},
                         summary["per_net_left"])
        names = {n: [key for key, pin in audit.pins.items() if pin["net"] == n]
                 for n in ordinary | set(sol["open"])}
        pins = [pin for n in sol["open"] for pin in names[n]]
        cuts = {pin: launch_cuts(audit, pin, ordinary) for pin in pins}
        self.assertEqual({pin: list(map(sorted, rows)) for pin, rows in cuts.items()}, summary["pin_cuts"])
        expected = set()
        for n in sol["open"]:
            a, z = names[n]
            merged = {x | y for x in cuts[a] for y in cuts[z]}
            self.assertEqual({x for x in merged if not any(v < x for v in merged)},
                             set(map(frozenset, summary["minimum_releases"][n])))
            for pair in combinations(sorted(ordinary), 2):
                if all(any(s <= set(pair) for s in cuts[pin]) for pin in (a, z)):
                    expected.add((pair, n))
        self.check_joint_cases(audit, names, summary["groups"], expected)
        self.assertEqual("alternatives" in summary, alternatives)
        self.assertEqual("displaced" in summary, displaced)
        if alternatives:
            extra = set()
            for n, options in summary["minimum_releases"].items():
                for triple in combinations(sorted(ordinary), 3):
                    enabled = [set(row) for row in options if set(row) <= set(triple)]
                    if set(triple) in enabled or any(a | b == set(triple) for a, b in combinations(enabled, 2)):
                        extra.add((triple, n))
            self.check_joint_cases(audit, names, summary["alternatives"], extra)
            if displaced:
                more = set()
                for row in summary["groups"]:
                    release = set(row["donors"])
                    for net, case in row["cases"].items():
                        blockers = {n for c in case["conflicts"] for n in c["nets"]} & release
                        actions = [set(s)-release for n in blockers for pin in names[n]
                                   for s in launch_cuts(audit, pin, ordinary)]
                        for donor in ordinary-release:
                            if {donor} in actions:
                                more.add((tuple(sorted(release | {donor})), net))
                self.check_joint_cases(audit, names, summary["displaced"], more-extra)

    def test_tree_after_shared_escape(self):
        """Keep every tree load when testing a second release on the new copper."""
        from common_024 import read
        from ddr_reach_050 import Audit, joint_worker

        root = Path(__file__).resolve().parents[1] / "output/bus-study"
        sol = read(root / "stitch/stdout.json")["design"]["solution"]
        audit = Audit(sol)
        pairs = [tuple(sorted(("A3", tree))) for tree in sorted(audit.primary - audit.sheets)]
        groups = [joint_worker(sol, (pair, ["BA2"])) for pair in pairs]
        names = {k: [p["id"] for p in sol["pins"] if p["net"] == k]
                 for k in audit.primary | {"BA2", "A3"}}
        self.check_joint_cases(audit, names, groups, {(pair, "BA2") for pair in pairs})
        for row in groups:
            expected = "two_site_conflict" if "MPU" in row["donors"] else "single_site_conflict"
            self.assertEqual(row["cases"]["BA2"]["status"], expected, row["donors"])

    def check_joint_cases(self, audit, names, groups, expected):
        import networkx as nx

        seen = []
        for group in groups:
            pair = tuple(group["donors"])
            self.assertEqual(group["min_separation_um"], max(audit.tool + audit.proc["hole_gap"],
                             audit.diameter + audit.gap, audit.anti + audit.proc["min_line"]))
            base = nx.Graph()
            for tap, zones in group["tap_to_regions"].items():
                base.add_edges_from((int(tap), tuple(zone)) for zone in zones)
            self.assertEqual(set(group["terminals"]), set(group["cases"]) | set(pair))
            required = {}
            for net, ends in group["terminals"].items():
                self.assertEqual(sorted(ends), sorted(names[net]))
                graph = base.copy()
                for pin, zones in ends.items():
                    graph.add_node(pin)
                    graph.add_edges_from((pin, tuple(z)) for z in zones)

                def connected(g):
                    return set(ends) <= nx.node_connected_component(g, next(iter(ends)))

                mandatory = None
                if connected(graph):
                    mandatory = sorted(x for x in nx.articulation_points(graph) if isinstance(x, int)
                                       and not connected(nx.restricted_view(graph, [x], [])))
                self.assertEqual(mandatory, group["required"][net])
                required[net] = mandatory
            for target, case in group["cases"].items():
                seen.append((pair, target))
                nets = [*pair, target]
                missing = sorted(n for n in nets if required[n] is None)
                self.assertEqual(missing, case["missing"])
                for item in case["conflicts"]:
                    self.assertEqual(len(set(item["nets"])), 2)
                    for n in item["nets"]:
                        self.assertIn(n, nets)
                        self.assertIn(item["region"], required[n])
                    x, y, u, v = item["bounds"]
                    self.assertLess((x-u)**2 + (y-v)**2, group["min_separation_um"]**2)
                if "cut" in case:
                    self.assertFalse(missing or case["conflicts"])
                    cut = {c["region"] for c in case["cut"]}
                    self.assertEqual(len(cut), 2)
                    self.assertEqual(len(case["cut"]), 2)
                    for c in case["cut"]:
                        x, y, u, v = c["bounds"]
                        self.assertLess((x-u)**2 + (y-v)**2, group["min_separation_um"]**2)
                    for n in nets:
                        reduced = base.copy()
                        ends = group["terminals"][n]
                        for pin, zones in ends.items():
                            reduced.add_edges_from((pin, tuple(z)) for z in zones)
                        reduced.remove_nodes_from(cut)
                        reachable = nx.node_connected_component(reduced, next(iter(ends)))
                        self.assertFalse(set(ends) <= reachable)
                    status = "two_site_conflict"
                elif "proof" in case:
                    self.assertFalse(missing or case["conflicts"])
                    visited = []

                    def validate(node, banned):
                        visited.append(node)
                        if "missing" in node:
                            n = node["missing"]
                            self.assertIn(n, nets)
                            ends = group["terminals"][n]
                            g = base.copy()
                            for pin, zones in ends.items():
                                g.add_node(pin)
                                g.add_edges_from((pin, tuple(z)) for z in zones)
                            g.remove_nodes_from(j for owner, j in banned if owner == n)
                            reached = nx.node_connected_component(g, next(iter(ends)))
                            self.assertFalse(set(ends) <= reached)
                            return
                        j = node["region"]
                        self.assertIn(j, base)
                        x, y, u, v = node["bounds"]
                        self.assertLess((x-u)**2 + (y-v)**2, group["min_separation_um"]**2)
                        self.assertEqual(len(node["owners"]), 2)
                        self.assertEqual(len(set(node["owners"])), 2)
                        for owner, child in zip(node["owners"], node["exclude"], strict=True):
                            self.assertIn(owner, nets)
                            self.assertNotIn((owner, j), banned)
                            validate(child, banned | {(owner, j)})

                    validate(case["proof"], set())
                    self.assertLessEqual(len(visited), 128)
                    status = "joint_conflict"
                else:
                    status = ("no_individual_path" if missing else
                              "single_site_conflict" if case["conflicts"] else "unresolved")
                self.assertEqual(status, case["status"])
        self.assertEqual(len(seen), len(expected))
        self.assertEqual(set(seen), expected)

    def archived_regions(self, name):
        import networkx as nx
        from common_024 import read, sha
        from ddr_reach_050 import Audit, single_site

        store = Path(__file__).resolve().parents[1] / "output/bus-study"
        screen = read(store / f"{name}-donor.json")
        src = store / name / "stdout.json"
        self.assertEqual(screen["source"], sha(src))
        sol = read(src)["design"]["solution"]
        audit = Audit(sol)
        if name == "relay":
            original = read(store / "relay-reach.json")
            self.assertEqual(screen["fixed"], original["fixed"])
            for net, expected in original["removed"].items():
                row = dict(screen["removed"][net])
                row.pop("restoration", None)
                self.assertEqual(row, expected)
        else:
            from ddr_reach_050 import solve
            ids = [i for i, p in audit.pins.items() if p["net"] in sol["open"]]
            self.assertEqual(screen["fixed"], json.loads(json.dumps(solve(audit, ids, set()))))
            self.assertEqual(set(screen["removed"]), {r["net"] for r in sol["routes"]} - audit.protected)
        signals = {r["net"] for r in sol["routes"]} - audit.sheets - audit.protected - audit.primary
        self.assertEqual(sorted(signals), screen["ordinary"])
        seen = 0
        for name in sorted(signals):
            info = screen["removed"][name]
            if not info["paths"]:
                continue
            proof = info["restoration"]
            self.assertEqual(proof["targets"].keys(), info["paths"].keys())
            self.assertEqual(proof["terminals"].keys(), {i for i, p in audit.pins.items() if p["net"] == name})
            self.assertEqual(proof["min_separation_um"], max(audit.tool + audit.proc["hole_gap"],
                             audit.diameter + audit.gap, audit.anti + audit.proc["min_line"]))
            for k, result in proof["targets"].items():
                for item in result.get("conflicts", []):
                    seen += 1
                    self.assertEqual(result["status"], "single_site_conflict")
                    self.assertTrue(single_site(item["bounds"], proof["min_separation_um"]))
                    for net, terminals in ((name, proof["terminals"]), (k, info["terminal_regions"])):
                        graph = nx.Graph()
                        for j, zones in info["tap_to_regions"].items():
                            graph.add_edges_from((int(j), tuple(z)) for z in zones)
                        ends = [i for i in terminals if audit.pins[i]["net"] == net]
                        for i in ends:
                            graph.add_edges_from((i, tuple(z)) for z in terminals[i])
                        self.assertTrue(set(ends) <= nx.node_connected_component(graph, ends[0]))
                        graph.remove_node(item["region"])
                        self.assertFalse(set(ends) <= nx.node_connected_component(graph, ends[0]))
        self.assertGreater(seen, 0)


def reject(label, expected, fn, result):
    try:
        fn()
    except ValueError as exc:
        if str(exc) == expected:
            result[label] = expected
            return
        raise
    raise AssertionError("not rejected: " + label)


def controls(before, after, root=Path(".")):
    proof = w.compare(before, after, root)
    if "channels" in proof.get("work", {}):
        return face_controls(before, after, root, proof["work"])
    x = w.audit(before, root)
    y = w.audit(after, root)
    result = {}
    candidates = y["paths"] if "mesh" in proof else proof.get("changed", y["paths"])
    route_name = next(k for k in candidates if y["paths"][k]["unused_barrel_um"] > 0)

    def check(label, expected, change):
        q = deepcopy(after)
        s = q["design"]["solution"]
        change(s, q["route_screen"]["copper"], s["diagnostic"])
        reject(label, expected, lambda: w.compare(before, q, root), result)

    def actual_via(s):
        return next(r for r in s["routes"] if r["net"] == route_name)["vias"][0]

    def barrel(s):
        return next(
            v
            for v in s["physics"]["barrels"]
            if v["net"] == route_name and v["stub_um"] > 0
        )

    def fake_via(s, c, g):
        actual_via(s)["last"] -= 1
        s["revision"] = c["revision"] = w.digest([s["key"], s["routes"]])

    check(
        "different_revision",
        "copper identity",
        lambda s, c, g: s.update(routes=list(reversed(s["routes"])) if "enclosure" in proof or "retry" in proof
                                 else before["design"]["solution"]["routes"]),
    )
    check("signed_partial_wall", "through wall required", fake_via)
    check(
        "wrong_used_layers",
        "wall span or stub",
        lambda s, c, g: barrel(s).update(used=barrel(s)["span"]),
    )
    check(
        "hidden_stub", "wall span or stub", lambda s, c, g: barrel(s).update(stub_um=0)
    )
    check(
        "incomplete_length_ledger",
        "pair measurement",
        lambda s, c, g: g["length_pairs"].pop(),
    )
    check(
        "altered_delta",
        "pair measurement",
        lambda s, c, g: g["length_pairs"][0].update(delta_um=-1),
    )
    check(
        "removed_failure",
        "pair inventory",
        lambda s, c, g: (
            c["failed_pair_index_delta_um"].pop()
            if c["failed_pair_index_delta_um"]
            else c["failed_pair_index_delta_um"].append([0, 1.0])
        ),
    )
    check(
        "false_physical_pass",
        "physical connectivity",
        lambda s, c, g: c["physical_open"].pop() if c["physical_open"] else c["physical_open"].append(route_name),
    )
    check(
        "false_strict_count",
        "strict inventory",
        lambda s, c, g: c.update(connected=s["connected"] + 1),
    )
    check("false_budget", "work ledger", lambda s, c, g: g["work"].update({route_name: 0}))
    if "mesh" in proof:
        def mesh(diag):
            return next(r for r in diag["rounds"] if r.get("mesh"))

        def donor(diag):
            return next(
                t for row in diag["rounds"] for t in row.get("augment", [])
                if t["accepted"] and t["trials"]
            )

        check(
            "hidden_radius", "mesh radius",
            lambda s, c, g: mesh(g)["short_first_radius_um"].popitem(),
        )
        check(
            "protected_radius", "mesh radius",
            lambda s, c, g: mesh(g)["short_first_radius_um"].update({route_name: 1}),
        )
        check(
            "unreported_rejection", "mesh donor debit",
            lambda s, c, g: donor(g)["trials"].pop(0),
        )
        check(
            "changed_preflight", "mesh preflight",
            lambda s, c, g: g["rounds"][0].update(expanded=0),
        )
        check(
            "fabricated_slot", "mesh preflight",
            lambda s, c, g: mesh(g)["assigned"].append(route_name),
        )
        check(
            "hidden_required", "mesh lost connection or timing",
            lambda s, c, g: g["domains"]["power"].pop(),
        )
        check(
            "invented_open_count", "mesh lost connection or timing",
            lambda s, c, g: g["domains"]["open_counts_timing_planes_required_total"].__setitem__(-1, int(not s["open"])),
        )
        if "chain" in proof:
            def step(d):
                return d["rounds"][-1]["launch_chain"][-1]

            def side(d, key):
                return next(s for s in step(d)["sides"] if key in s)

            check("chain_prefix", "chain prefix", lambda s, c, d: d["rounds"][-2].update(cost=0))
            check("chain_rejected", "chain commit", lambda s, c, d: step(d).update(accepted=False))
            check("chain_false_exit", "chain endpoints",
                  lambda s, c, d: step(d)["sides"][0].update(launch=[0, 0]))
            check("chain_wrong_pin", "chain endpoints", lambda s, c, d: step(d).update(pin=""))
            check("chain_wrong_face", "chain launch", lambda s, c, d: step(d).update(layer=1))
            check("chain_missing_member", "chain inheritance",
                  lambda s, c, d: side(d, "transition")["members"].pop(0))
            check("chain_claimed_owner", "chain owners", lambda s, c, d: step(d)["channel"].update(track=step(d)["net"]))
            check("chain_hidden_swap", "chain swap", lambda s, c, d: side(d, "exchange")["exchange"]["vias"].reverse())
            check("chain_wrong_transition", "chain supply holes",
                  lambda s, c, d: side(d, "transition")["transition"].update(via=[0, 0]))
            check("chain_false_tangent", "chain normal shift",
                  lambda s, c, d: side(d, "tangent")["tangent"].__setitem__(3, 0))
            check("chain_false_translation", "chain normal shift",
                  lambda s, c, d: side(d, "transition")["transition"]["slide"].__setitem__(2, [0, 0]))
            check("chain_false_step", "chain shoulder",
                  lambda s, c, d: step(d)["channel"]["slides"][0].__setitem__(2, 1))
            check("chain_false_clearance", "chain lane",
                  lambda s, c, d: step(d)["channel"]["clearance"].__setitem__(1, [0, 0]))
            check("chain_missing_overpass", "chain overpass",
                  lambda s, c, d: side(d, "overpass")["overpass"].__setitem__(1, [0, 0]))
            check("chain_wrong_channel", "chain passage",
                  lambda s, c, d: step(d)["channel"].update(layer=0))
            check("chain_free", "chain ledger", lambda s, c, d: step(d).update(work=0))
            check("chain_missing_debit", "chain ledger",
                  lambda s, c, d: d["rounds"][-1]["charges"].pop(step(d)["net"]))
            check("chain_claimed_impedance", "scope must remain a blocked geometry screen",
                  lambda s, c, d: c.update(impedance="verified"))
            check("chain_claimed_timing", "scope must remain a blocked geometry screen",
                  lambda s, c, d: c.update(flight_time="verified"))
            for name, update in (("chain_false_package", dict(written=True)),
                                 ("chain_removed_holds", dict(holds=[])),
                                 ("chain_wrong_status", dict(reason="geometry_blocked"))):
                reject(name, "mesh upstream drift", lambda: w.compare(before, dict(after, **update), root), result)
        elif "exchange" in proof:
            def step(d):
                return d["rounds"][-1]["plane_exchange"][-1]

            def transfer(d):
                return step(d)["transfer"]

            check("plane_prefix", "plane exchange prefix", lambda s, c, d: d["rounds"][-2].update(cost=1))
            check("plane_rejected", "plane exchange commit", lambda s, c, d: step(d).update(accepted=False))
            check("plane_wrong_owner", "plane exchange owners", lambda s, c, d: transfer(d).update(bend=step(d)["net"]))
            check("plane_wrong_pin", "plane exchange pin", lambda s, c, d: step(d).update(pin=""))
            check("plane_wrong_transfer", "plane exchange transfer",
                  lambda s, c, d: transfer(d)["sites"].__setitem__(1, [0, 0]))
            check("plane_missing_supply", "plane exchange supply",
                  lambda s, c, d: step(d)["rail"].__setitem__(1, [0, 0]))
            check("plane_wrong_layer", "plane exchange chord layer",
                  lambda s, c, d: step(d)["rail"].__setitem__(3, 0))
            check("plane_wrong_lead", "plane exchange lead",
                  lambda s, c, d: transfer(d)["leads_um"].__setitem__(1, 0))
            check("plane_missing_site", "plane exchange site", lambda s, c, d: step(d).update(sites=[]))
            check("plane_false_shoulder", "plane exchange recovery",
                  lambda s, c, d: step(d)["shoulder"].update(after_um=1))
            check("plane_false_passage", "plane exchange recovery",
                  lambda s, c, d: step(d)["passage"]["ends"].__setitem__(0, [0, 0]))
            check("plane_unbilled", "plane exchange ledger", lambda s, c, d: step(d).update(work=0))
            check("plane_free_rail", "plane exchange ledger",
                  lambda s, c, d: d["rounds"][-1]["charges"].pop(step(d)["rail"][0]))
        elif "relay" in proof:
            def step(d):
                return d["rounds"][-1]["relay"][-1]

            check("relay_prefix", "relay prefix", lambda s, c, d: d["rounds"][-2].update(cost=1))
            check("relay_rejected", "relay commit", lambda s, c, d: step(d).update(accepted=False))
            check("relay_switched", "relay owners", lambda s, c, d: step(d).update(shift=step(d)["rail"][0]))
            check("relay_wrong_site", "relay holes", lambda s, c, d: step(d)["via"].reverse())
            check("relay_wrong_far_end", "relay holes", lambda s, c, d: step(d)["rail"].__setitem__(2, step(d)["via"][1]))
            check("relay_forged_elbow", "relay corner", lambda s, c, d: step(d)["bridge"].__setitem__(2, 0))
            check("relay_fake_slide", "relay diagonal", lambda s, c, d: step(d)["slide"].__setitem__(2, 0))
            check("relay_wrong_clip", "relay channel", lambda s, c, d: step(d)["detour"]["clip"].reverse())
            check("relay_wrong_layer", "relay channel", lambda s, c, d: step(d).update(exit_layer=0))
            check("relay_wrong_shift", "relay length cell",
                  lambda s, c, d: step(d)["passage"].__setitem__(3, step(d)["passage"][3] + 1))
            check("relay_trial_free", "relay ledger", lambda s, c, d: step(d).update(work=0))
            check("relay_missing_cost", "relay ledger", lambda s, c, d: d["rounds"][-1]["charges"].pop(step(d)["net"]))
        elif "bridge" in proof:
            def chosen(d):
                return d["rounds"][-1]["fanout_exchange"][-1]

            def bridge(d):
                return chosen(d)["bridge"]

            check("changed_attempt", "bridge prefix", lambda s, c, d: d["rounds"][-2].update(cost=1))
            check("rejected_bridge", "bridge commit", lambda s, c, d: bridge(d).update(accepted=False))
            check("fake_plane", "bridge owners", lambda s, c, d: bridge(d).update(plane=chosen(d)["net"]))
            check("fake_site", "bridge cell", lambda s, c, d: bridge(d).update(site=bridge(d)["old"][0]))
            check("wrong_face", "bridge cell", lambda s, c, d: bridge(d).update(layer=0))
            check("fake_diagonal", "bridge cell", lambda s, c, d: bridge(d)["parallel"].reverse())
            check("unpaid_plane", "bridge ledger", lambda s, c, d: d["rounds"][-1]["charges"].update(
                {bridge(d)["plane"]: d["rounds"][-1]["charges"][bridge(d)["plane"]]-1}))
            check("false_charge", "bridge ledger", lambda s, c, d: (chosen(d).update(trunk_cost=1),
                                                                     bridge(d).update(trunk_cost=1)))
            check("double_bill", "bridge commit", lambda s, c, d: chosen(d).update(trunk_cost=2*bridge(d)["trunk_cost"]))
        elif "fanout" in proof:
            def exchange(diag):
                return next(t for t in diag["rounds"][-1]["fanout_exchange"] if t["accepted"])

            check("duplicate_stage", "fanout prefix", lambda s, c, d: d["rounds"][-2].update(cost=1))
            check("false_commit", "fanout commit", lambda s, c, d: exchange(d).update(accepted=False))
            check("wrong_rail", "fanout owners", lambda s, c, d: exchange(d).update(supply=exchange(d)["pin"]))
            check("wrong_tap", "fanout sites", lambda s, c, d: exchange(d)["tap"].reverse())
            check("wrong_row", "fanout sites", lambda s, c, d: exchange(d)["promoted"].reverse())
            check("false_ground", "fanout ground bridge",
                  lambda s, c, d: exchange(d)["return_bridge"].__setitem__(1, exchange(d)["return_bridge"][0]))
            check("missing_debit", "fanout ledger", lambda s, c, d: d["rounds"][-1].update(cost=1))
            check("unpaid_trunk", "fanout ledger", lambda s, c, d: exchange(d).update(trunk_cost=1))
        elif "pivot" in proof:
            def pivot(d):
                return d["rounds"][-1]["pair_pivot"][0]

            def report(s, d):
                return next(r for r in s["coupled"] if set(r["nets"]) == set(pivot(d)["pair"]))

            check("missing_lane", "pivot commit", lambda s, c, d: pivot(d).update(joined=4))
            check("old_stage_recharged", "pivot prefix", lambda s, c, d: d["rounds"][-2].update(cost=1))
            check("wrong_entry", "pivot endpoints", lambda s, c, d: pivot(d)["near"].reverse())
            check("wrong_clock", "pivot barrel exchange", lambda s, c, d: pivot(d)["pair"].reverse())
            check("unpaid_turn", "pivot charges", lambda s, c, d: d["rounds"][-1].update(cost=0))
            check("lost_gate", "pivot gate", lambda s, c, d: pivot(d)["gate"].update(layer=0))
            check("false_hole", "pivot barrel exchange",
                  lambda s, c, d: pivot(d)["gate"].update(new=pivot(d)["gate"]["old"]))
            check("wrong_reuse", "pivot recycled barrel",
                  lambda s, c, d: pivot(d).update(face_owner=pivot(d)["peer"]))
            check("false_coupling", "pivot pair coupling", lambda s, c, d: report(s, d).update(coupled_um=0))
            check("false_skew", "pivot pair length", lambda s, c, d: report(s, d).update(skew_um=1))
            check("unmatched_lead", "pivot match", lambda s, c, d: pivot(d)["matched_copper_um"].pop())
            check("false_stub", "pivot other pair fields", lambda s, c, d: report(s, d).update(stub_um=[]))
            check("false_uncoupled", "pivot pair coupling", lambda s, c, d: report(s, d).update(uncoupled_max_um=0))

            # Reverse all line directions and split the longest straight.
            # Neither the overlapping spans nor the continuous gaps can change.
            sol = after["design"]["solution"]
            spec, = [r for r in sol["board"]["coupled"] if set(r["nets"]) == set(proof["pivot"]["pair"])]
            paths = deepcopy({r["net"]: r for r in sol["routes"]})
            for key in spec["nets"]:
                lines = paths[key]["lines"]
                lines[:] = [[z, a, l] for a, z, l in reversed(lines)]
                i = max((j for j, (a, z, _) in enumerate(lines) if a[0] == z[0] or a[1] == z[1]),
                        key=lambda j: sum(abs(x-y) for x, y in zip(*lines[j][:2])))
                a, z, l = lines.pop(i)
                mid = [(x+y)//2 for x, y in zip(a, z)]
                lines.extend([[a, mid, l], [mid, z, l]])
            w.need(w.check_pivot_pair(sol, spec, paths) == proof["pivot"]["after"], "pivot segmentation")
            for hole in paths[sol["board"]["ground"]]["vias"]:
                hole["last"] -= 1
            reject("shallow_reference", "pivot return depth",
                   lambda: w.check_pivot_pair(sol, spec, paths), result)

            def shift(d):
                charges = d["rounds"][-1]["charges"]
                charges[pivot(d)["net"]] -= 1
                charges[pivot(d)["peer"]] += 1
            check("wrong_routing_debit", "pivot ledger", lambda s, c, d: shift(d))
        elif "stitch" in proof:
            def swap(d):
                return d["rounds"][-1]["stitch_exchange"][0]

            def remap(d):
                return next(r for r in d["rounds"] if "remap" in r)

            check("withdraw_commit", "stitch commit", lambda s, c, d: swap(d).update(accepted=False))
            check("false_target", "stitch terminals", lambda s, c, d: swap(d).update(pin=swap(d)["pull"]))
            check("hidden_detour", "stitch domains", lambda s, c, d: swap(d)["patches"].pop())
            check("wrong_far_hole", "stitch endpoint", lambda s, c, d: swap(d).update(far=swap(d)["entry"]))
            check("reverse_launches", "stitch chain", lambda s, c, d: swap(d)["row"].reverse())
            check("false_return", "stitch pull", lambda s, c, d: swap(d)["return"].reverse())
            check("wrong_timing_index", "stitch timing section",
                  lambda s, c, d: swap(d)["slides"][0].update(index=-1))
            check("unpaid_lane", "stitch translation",
                  lambda s, c, d: swap(d)["slides"][0]["lane"][0].__setitem__(0, 0))
            check("missing_local_share", "stitch reserve",
                  lambda s, c, d: remap(d)["repair_reserved"].clear())
            check("missing_supply_retry", "stitch remap",
                  lambda s, c, d: remap(d)["remap"][-1]["trials"].pop())
            check("changed_prior_exchange", "stitch prefix", lambda s, c, d: d["rounds"][-2].update(cost=0))
            check("false_direct_win", "stitch cost", lambda s, c, d: swap(d)["direct"].update(issue=None))
            check("unpaid_exchange", "stitch cost", lambda s, c, d: d["rounds"][-1].update(cost=0))

            def shift(d):
                fees = d["rounds"][-1]["charges"]
                fees[swap(d)["net"]] -= 1
                fees[swap(d)["slides"][0]["net"]] += 1
            check("reassign_cost", "stitch ledger", lambda s, c, d: shift(d))
        elif "retry" in proof:
            def skip(d):
                return next(r for r in d["rounds"] if "unavailable_trunks" in r)

            check("missing_victim", "retry prefix", lambda s, c, d: skip(d)["victims"].clear())
            check("wrong_supply_pin", "retry owner",
                  lambda s, c, d: skip(d)["unavailable_trunks"].update(dict.fromkeys(skip(d)["unavailable_trunks"], "")))
            check("false_shelter", "retry shelter", lambda s, c, d: skip(d)["sheltered"].popitem())
            check("wrong_prefix_cost", "retry prefix", lambda s, c, d: skip(d).update(expanded=0))
            check("hidden_access", "retry debit", lambda s, c, d: d["rounds"][-1].update(cost=1))
            check("changed_retry_tail", "retry suffix", lambda s, c, d: d["rounds"][-2].update(cost=1))
            check("lost_window", "retry windows", lambda s, c, d: d["rounds"][-1]["access_windows"].pop())
            def redistribute(s, c, d):
                first, second = skip(d)["sheltered"]
                d["work"][first] -= 1
                d["work"][second] += 1
            check("redistributed_debit", "retry ledger", redistribute)
        elif "enclosure" in proof:
            def probe(d):
                return next(t for r in d["rounds"] for a in r.get("augment", [])
                            for t in a["trials"] if "enclosure" in t)

            check("forgot_probe", "unexplained saving", lambda s, c, d: probe(d).pop("enclosure"))
            check("wrong_scene", "enclosure event", lambda s, c, d: probe(d)["enclosure"].update(snapshot=""))
            check("wrong_island", "enclosure event", lambda s, c, d: probe(d)["enclosure"].update(pin=""))
            check("unknown_enclosure", "enclosure debit", lambda s, c, d: probe(d)["enclosure"].update(closed=False))
            check("wrong_visited", "enclosure debit", lambda s, c, d: probe(d)["enclosure"].update(cells=0))
            check("other_face", "enclosure debit", lambda s, c, d: probe(d)["enclosure"].update(layer=0))
            check("changed_suffix", "enclosure suffix", lambda s, c, d: d["rounds"][-1].update(cost=1))
            check("lost_retry", "enclosure suffix",
                  lambda s, c, d: next(r["transfer"] for r in d["rounds"] if "transfer" in r).pop())
        elif "window" in proof:
            def choice(d):
                return next(e for e in d["rounds"][-1]["access_windows"] if e["accepted"])

            def portal(d):
                return choice(d)["attempts"][-1]

            check("hidden_candidate", "window prefix", lambda s, c, d: choice(d).update(accepted=False))
            check("false_owner", "window domains", lambda s, c, d: choice(d).update(donor=choice(d)["net"]))
            check("unpaid_retry", "window ledger", lambda s, c, d: d["rounds"][-1].update(cost=0))
            check("unpaid_grid", "window search", lambda s, c, d: portal(d)["windows"][0].update(face=1))
            check("buried_teleport", "window barrels", lambda s, c, d: choice(d).update(back=choice(d)["entry"]))
            check("fake_escape", "window sections", lambda s, c, d: choice(d).update(launch=[]))
            check("false_donor_length", "window lengths", lambda s, c, d: portal(d).update(donor_um=0))
            check("lost_plane_pin", "window ground", lambda s, c, d: portal(d)["repairs"][0]["pins"].pop())
            check("hidden_drill", "window placement", lambda s, c, d: portal(d)["windows"][0].update(probe=1))
            check("wrong_window", "window placement", lambda s, c, d: portal(d)["windows"][0].update(site=[0, 0]))
            if "first" in portal(after["design"]["solution"]["diagnostic"])["windows"][0]:
                check("false_span", "window midpoint", lambda s, c, d: portal(d)["windows"][0].update(span_um=0))
                check("wrong_normal", "window midpoint", lambda s, c, d: portal(d)["windows"][0].update(axis=[0, 0]))
        elif "swap" in proof:
            def exchange(d):
                return next(r for r in d["rounds"][-1]["escape_swaps"] if r["accepted"])

            check("invented_conflict", "swap conflict",
                  lambda s, c, d: next(r for r in d["rounds"][-1]["escape_swaps"] if not r["accepted"])
                  .update(issue="blocked"))
            check("free_signal", "swap charges", lambda s, c, d: exchange(d).update(signal_work=0))
            check("free_donor", "swap charges", lambda s, c, d: exchange(d).update(donor_work=0))
            check("lost_layer_probe", "swap charges", lambda s, c, d: exchange(d)["tails"].pop())
            check("hidden_swap", "swap prefix", lambda s, c, d: exchange(d).update(accepted=False))
            check("shifted_charge", "swap ledger",
                  lambda s, c, d: d["rounds"][-1].update(cost=1))
            check("wrong_donor", "swap domains",
                  lambda s, c, d: exchange(d).update(donor=exchange(d)["net"]))
            check("wrong_launch", "swap contacts",
                  lambda s, c, d: exchange(d).update(launch=exchange(d)["exit"]))
            check("wrong_detour", "swap placement",
                  lambda s, c, d: exchange(d).update(guide=exchange(d)["shifted"]))
            check("false_signal_length", "swap lengths", lambda s, c, d: exchange(d).update(length_um=1))
            check("false_donor_length", "swap lengths", lambda s, c, d: exchange(d).update(donor_um=1))
        elif "link" in proof:
            def bridge(d):
                return d["rounds"][-1]["rail_links"][0]

            def candidate(d):
                return next(x for x in bridge(d)["trials"] if x.get("lines"))

            check("fake_anchor", "rail link context",
                  lambda s, c, d: bridge(d)["anchors"].pop())
            check("missing_layer", "rail link debit",
                  lambda s, c, d: bridge(d)["trials"].pop())
            check("free_port_solve", "rail link debit",
                  lambda s, c, d: candidate(d).update(screen_work=0))
            check("free_grid", "rail link debit",
                  lambda s, c, d: bridge(d)["trials"][0].update(grid=0))
            check("false_peak", "rail port solve",
                  lambda s, c, d: candidate(d).update(peak_mohm=0))
            check("false_baseline", "rail port solve",
                  lambda s, c, d: bridge(d).update(mean_mohm=0))
            check("hidden_pair", "rail port solve",
                  lambda s, c, d: candidate(d).update(pairs=1))
            check("false_winner", "rail selection",
                  lambda s, c, d: bridge(d).update(selected=0))
            check("wrong_copper_layer", "rail link geometry",
                  lambda s, c, d: candidate(d)["lines"][0].__setitem__(2, 0))
        elif "junction" in proof:
            def joint(diag):
                return next(e for e in diag["rounds"][-1]["supply_junctions"] if e["accepted"])

            check("free_rejected_route", "junction rejection",
                  lambda s, c, d: d["rounds"][-1]["supply_junctions"][0].update(work=0))
            check("unreported_work", "junction debit", lambda s, c, d: joint(d).update(signal_work=0))
            check("free_tree_path", "junction debit",
                  lambda s, c, d: joint(d)["legs"][0].update(work=0))
            check("bad_anchor", "junction contact",
                  lambda s, c, d: joint(d)["legs"][0].update(to=[0, 0]))
            check("invented_hole", "junction barrels",
                  lambda s, c, d: joint(d)["released"].append([0, 0]))
            check("hidden_barrel", "junction barrels",
                  lambda s, c, d: joint(d)["legs"][0]["added"].pop())
            check("wrong_junction_side", "junction origin",
                  lambda s, c, d: joint(d).update(face=0))
            check("bad_path_length", "junction length",
                  lambda s, c, d: joint(d).update(length_um=0))
            check("bad_tree_length", "junction length",
                  lambda s, c, d: joint(d).update(segments_um=0))
            check("hidden_reserve", "tree reservation",
                  lambda s, c, d: next(q for q in d["rounds"] if "remap" in q)["tree_reserved"].clear())
            check("unreported_tree_attempt", "tree trial",
                  lambda s, c, d: next(q for q in d["rounds"] if "remap" in q)["remap"][0]["trials"].pop())
        elif "branches" in proof:
            def step(d):
                return next(x for x in d["rounds"][-1]["plane_branches"] if x["accepted"])

            check("swapped_plane_pin", "plane restoration",
                  lambda s, c, d: step(d)["detached"].pop())
            check("missing_repair", "plane restoration",
                  lambda s, c, d: step(d).update(added=0))
            check("missing_plane_charge", "branch debit",
                  lambda s, c, d: step(d).update(plane_work=0))
            check("free_escape", "branch probes",
                  lambda s, c, d: step(d)["access"][0].update(cost=0))
            check("free_failed_probe", "branch probes",
                  lambda s, c, d: d["rounds"][-1]["plane_branches"][0].update(signal_work=0))
            check("bogus_fanout", "branch entry",
                  lambda s, c, d: step(d)["access"][0].update(at=[0, 0]))
            check("false_length", "branch path", lambda s, c, d: step(d).update(length_um=0))
            check("hidden_open", "branch prefix",
                  lambda s, c, d: step(d)["missing"].append("still_open"))
            if step(after["design"]["solution"]["diagnostic"]).get("protected"):
                check("invented_reservation", "plane preference",
                      lambda s, c, d: step(d).update(protected=[0, 0]))
                check("understated_plane", "plane preference",
                      lambda s, c, d: step(d).update(plane_segments_um=0))
        if "relaunch" in proof:
            def replay(diag):
                return next(row for row in diag["rounds"] if "relaunch" in row)

            def launch(diag):
                return next(row for row in replay(diag)["relaunch"] if row["accepted"])

            check("invented_reserve", "relaunch debit",
                  lambda s, c, g: replay(g)["held"].update({launch(g)["net"]: s["board"]["budget"]}))
            check("wrong_entry_face", "relaunch path",
                  lambda s, c, g: launch(g)["legs"].reverse())
            check("false_length", "relaunch path",
                  lambda s, c, g: launch(g).update(length_um=0))
            check("unreported_relaunch", "relaunch scope",
                  lambda s, c, g: replay(g)["relaunch"].pop(0))
            check("wrong_control_layer", "relaunch scope",
                  lambda s, c, g: replay(g).update(layer=1))
            check("false_trunk_cost", "relaunch debit",
                  lambda s, c, g: launch(g).update(prior=0))
            check("wrong_shared_sites", "shared drill inventory",
                  lambda s, c, g: launch(g).update(shared_sites=[]))
            check("free_rejected_retry", "relaunch debit",
                  lambda s, c, g: replay(g)["relaunch"][0].update(work=0))
        if "shortened" in proof:
            def record(diag):
                return next(v for t in diag["rounds"][-2]["transfer"] for e in t["events"]
                            for v in e.get("refinements", []) if v["accepted"])

            check("free_search", "shorten debit",
                  lambda s, c, d: record(d).update(cost=0))
            check("hidden_length", "shorten length",
                  lambda s, c, d: record(d).update(length_um=1))
            check("swapped_endpoint", "shorten section",
                  lambda s, c, d: record(d)["ends"].reverse())
            check("false_shared_probes", "shared drill inventory",
                  lambda s, c, d: record(d).update(shared_probes=0))
            check("lost_shared_holes", "shared drill inventory",
                  lambda s, c, d: record(d).update(shared_sites=[]))
            check("wrong_search_window", "shorten window",
                  lambda s, c, d: record(d).update(offset_um=0))
            check("lost_transfer", "shorten exchange",
                  lambda s, c, d: record(d).update(accepted=False))
        if "deferred" in proof:
            def task(d):
                return next(t for t in d["rounds"][-2]["transfer"] if t["accepted"])

            def transfer(d):
                return next(v for v in task(d)["events"] if v.get("accepted"))

            check("early_direct", "deferred scope",
                  lambda s, c, d: next(r for r in d["rounds"] if "deferred_direct" in r)["deferred_direct"].pop())
            check("free_fallback", "deferred work",
                  lambda s, c, d: d["rounds"][-1].update(cost=-1))
            check("free_transfer", "transfer work",
                  lambda s, c, d: task(d)["charges"].clear())
            check("wrong_plane_hole", "transfer holes",
                  lambda s, c, d: transfer(d).update(plane_tap=transfer(d)["new"]))
            check("hidden_detour", "transfer lengths",
                  lambda s, c, d: transfer(d).update(donor_um=[0, 0]))
            check("false_target_length", "transfer lengths",
                  lambda s, c, d: transfer(d).update(signal_um=0))
        for name, reason, change in (
            ("claim_return", "mesh return summary", lambda d, r: r["return_screen"].update(verified=True)),
            ("change_limit", "mesh upstream drift", lambda d, r: d["request"].update(board_limit=100)),
            ("hide_corner", "mesh upstream drift", lambda d, r: r.update(clock={})),
        ):
            trial = deepcopy(after)
            change(trial["design"], trial["route_screen"])
            reject(name, reason, lambda: w.compare(before, trial, root), result)
        return result
    if "assignment" in proof:

        def alter(name, reason, fn):
            q = deepcopy(after)
            fn(q["design"], q["route_screen"])
            reject(name, reason, lambda: w.compare(before, q, root), result)

        alter(
            "claim_verified",
            "protected layer assignment",
            lambda d, r: d["layer_assignment"].update(return_path="verified"),
        )
        alter(
            "change_plane",
            "layer upstream drift",
            lambda d, r: d["request"]["board"]["planes"].update({"1": "VCC"}),
        )
        alter(
            "changed_selector",
            "protected layer assignment",
            lambda d, r: r["selector"].update(control_layer=0),
        )
        alter(
            "claimed_return", "layer return summary", lambda d, r: r["return_screen"].update(verified=True)
        )
        alter("changed_power", "layer upstream drift", lambda d, r: d.update(power_tree={}))
        alter(
            "different_budget",
            "layer upstream drift",
            lambda d, r: d["request"].update(board_limit=d["request"]["board_limit"] + 1),
        )
        alter("changed_clock", "layer upstream drift", lambda d, r: r.update(clock={}))
        check("hidden_open", "physical connectivity", lambda s, c, g: c["physical_open"].clear())
        check("unmeasured_lengths", "pair inventory", lambda s, c, g: c.update(length_not_checked=1))
        check(
            "claim_flight_time",
            "scope must remain a blocked geometry screen",
            lambda s, c, g: c.update(flight_time="verified"),
        )
        return result
    if "relief" in proof["work"]:
        check("free_relief", "relief debit", lambda s, c, g: g["rounds"][-1].update(cost=0))
        check("changed_prefix", "relief prefix", lambda s, c, g: g["rounds"][0].update(hidden=True))
        check("changed_window", "relief flight", lambda s, c, g: g["rounds"][-1].update(bounds_um=[0, 1]))
        check(
            "lost_transfer", "relief section", lambda s, c, g: g["rounds"][-1]["change"].update(section=[])
        )
        check(
            "false_contact",
            "relief wall contact",
            lambda s, c, g: g["rounds"][-1]["change"].update(
                layers=[g["rounds"][-1]["change"]["layers"][0], 1]
            ),
        )
        check(
            "hidden_wall",
            "relief flight",
            lambda s, c, g: g["rounds"][-1]["change"].update(unused_barrel_um=[0, 0]),
        )
        check(
            "protected_donor",
            "relief protected or unbilled",
            lambda s, c, g: g["rounds"][-1]["change"].update(straightened=route_name),
        )

        def hide_returns(s, c, g):
            for v in (s, s["reports"][0]):
                v.update(return_risk=[0, 0, 0])
            s["physics"].update(risk_counts=[0, 0, 0])

        check("false_return", "face projection", hide_returns)
        check(
            "drop_operating_limits",
            "scope must remain a blocked geometry screen",
            lambda s, c, g: c.update(flight_time="verified"),
        )
        return result
    check(
        "free_rejected_work",
        "round debit",
        lambda s, c, g: next(
            r for r in g["rounds"] if r.get("provisional") is False and "local_timing" in r
        ).update(cost=0),
    )
    check(
        "double_charge",
        "final transaction",
        lambda s, c, g: g["rounds"][-1].update(
            spent_in_rounds=2 * proof["work"]["extra"]
        ),
    )
    check(
        "different_final_wall",
        "accepted residual wall",
        lambda s, c, g: next(r for r in g["rounds"] if r.get("balance"))["adjusted"][
            -1
        ].update(unused_barrel_um=[0.0, -1.0]),
    )
    check(
        "drop_operating_limits",
        "scope must remain a blocked geometry screen",
        lambda s, c, g: c.update(flight_time="verified"),
    )
    check(
        "erase_worst",
        "worst length error",
        lambda s, c, g: s["errors"].update(
            {proof["remaining_pairs"][0]["nets"][0]: "ok"}
        ),
    )
    # A smaller failure count alone must never overrule a lost previously passing edge.
    fewer = deepcopy(y)
    edge = x["passed"][0]
    fewer["passed"].remove(edge)
    fewer["failed"][edge] = (
        before["design"]["solution"]["board"]["pairs"][edge][2] + 1.0
    )
    assert len(fewer["failed"]) < len(x["failed"])
    reject(
        "lost_match_despite_net_gain",
        "lost passing pair",
        lambda: w.gains(x, fewer),
        result,
    )
    worse = deepcopy(y)
    edge = next(iter(y["failed"]))
    worse["failed"][edge] = x["failed"][edge] + 1.0
    reject(
        "larger_remaining_error",
        "worse failing pair",
        lambda: w.gains(x, worse),
        result,
    )
    return result


def face_controls(before, after, root, proof):
    old = before["design"]["solution"]
    base = len(old["routes"])
    prefix = len(old["diagnostic"]["rounds"])
    result = {}

    def check(name, reason, mutation):
        trial = deepcopy(after)
        sol = trial["design"]["solution"]
        mutation(sol, sol["routes"][base], sol["diagnostic"]["rounds"][prefix:])
        sol["revision"] = trial["route_screen"]["copper"]["revision"] = w.digest(
            [sol["key"], sol["routes"]]
        )
        reject(name, reason, lambda: w.compare(before, trial, root), result)

    def reallocate(sol, run, rows):
        work = sol["diagnostic"]["work"]
        other = next(k for k in work if k != run["net"] and work[k] < sol["board"]["budget"])
        work[run["net"]] -= 1
        work[other] += 1

    check(
        "change_old_copper",
        "face changed prior copper",
        lambda s, r, t: s["routes"][0]["lines"].reverse(),
    )
    check("false_filled", "face launch", lambda s, r, t: r["vias"][0].update(filled=True))
    check(
        "false_antipad",
        "face width or antipad",
        lambda s, r, t: r["vias"][0].update(anti=r["vias"][0]["land"]),
    )
    check(
        "false_leg",
        "face return path",
        lambda s, r, t: r["lines"][0].__setitem__(slice(2), list(reversed(r["lines"][0][:2]))),
    )
    check(
        "wrong_face_summary",
        "face domain inventory",
        lambda s, r, t: s["diagnostic"].update(domains=old["diagnostic"]["domains"]),
    )
    if "opposite_face" in proof["attempts"][0]:
        check("wrong_charge", "face debit", lambda s, r, t: t[0].update(cost=0))
        check(
            "unbounded_tests",
            "face debit",
            lambda s, r, t: t[0].update(visibility_tests=18 * t[0]["cost"] + 1),
        )
        check(
            "renamed_attempt",
            "face attempt order",
            lambda s, r, t: t[0].update(opposite_face=s["routes"][0]["net"]),
        )
        check(
            "missing_attempt",
            "face attempt inventory",
            lambda s, r, t: s["diagnostic"]["rounds"].remove(
                next(a for a in reversed(t) if "opposite_face" in a)
            ),
        )
    check(
        "changed_prefix",
        "face prefix",
        lambda s, r, t: s["diagnostic"]["rounds"][0].update(expanded=-1),
    )
    if any(t["accepted"] and "opposite_face" in t for t in proof["attempts"]):
        check(
            "failed_accept",
            "face attempt outcome",
            lambda s, r, t: next(x for x in t if x["accepted"]).update(rejection="no clear face"),
        )
    if "donors" in proof:
        trade_controls(check, proof)
    check("unbilled_net", "face per-net ledger", reallocate)
    check("short_wall", "through wall required", lambda s, r, t: r["vias"][0].update(last=1))
    check(
        "false_timing",
        "pair measurement",
        lambda s, r, t: s["diagnostic"]["length_pairs"][0].update(delta_um=-1),
    )
    return result


def trade_controls(check, proof):
    def first(rows):
        return next(t for t in rows if "face_trade" in t)

    def risk(s, r, t):
        for row in (s["return_risk"], s["reports"][0]["return_risk"], s["physics"]["risk_counts"]):
            row[0] += 1

    def barrel(s, r, t):
        v = next(v for v in s["physics"]["barrels"] if v["net"] == r["net"])
        v["model"]["depth_um"] += 1

    check("forged_projection", "face projection", risk)
    check("false_barrel_model", "face barrel binding", barrel)
    check(
        "false_measurement",
        "scope must remain a blocked geometry screen",
        lambda s, r, t: s.update(measured=True),
    )
    check("stale_layer_totals", "solver summary", lambda s, r, t: s["reports"][0].update(layer_um=[]))
    check("trade_old_runs", "trade identity", lambda s, r, t: first(t)["prior"].reverse())
    check(
        "trade_false_corner", "trade identity", lambda s, r, t: first(t).update(site=first(t)["old_via"])
    )
    check("trade_hidden_combination", "trade identity", lambda s, r, t: first(t).update(combinations=0))
    check(
        "trade_unbilled_shift",
        "trade debit",
        lambda s, r, t: first(t)["charges"].update({first(t)["shift"]: 0}),
    )
    check(
        "trade_inflated_tests",
        "trade debit",
        lambda s, r, t: first(t).update(visibility_tests=first(t)["cost"] * 18),
    )
    check(
        "trade_outcome",
        "trade outcome",
        lambda s, r, t: first(t).update(rejection="invalid" if first(t)["accepted"] else None),
    )
    if proof["donors"]:

        def shift(s, r, t):
            name = next(x["shift"] for x in t if "face_trade" in x and x["accepted"])
            lines = next(a["lines"] for a in s["routes"] if a["net"] == name)
            lines[-1], lines[-2] = lines[-2], lines[-1]

        check("trade_resigned_shift", "trade projected shift", shift)
        check(
            "trade_prune_log",
            "face attempt inventory",
            lambda s, r, t: s["diagnostic"]["rounds"].remove(
                next(x for x in t if "face_trade" in x and x["accepted"])
            ),
        )


def checkpoint(report, revision, attempts):
    # Trust this digest only when frozen separately from the final reply.
    return w.digest([report["input_sha256"], report["baseline"]["reply_sha256"], revision, attempts])


def check_prefix(report, before, after, expected):
    # The trade may only replace original donors. All first-stage escapes are frozen.
    work = report["work"]
    rows = [r for r in work["attempts"] if "opposite_face" in r]
    w.need(rows and work.get("donors"), "two-stage gain required")
    old = before["design"]["solution"]
    new = after["design"]["solution"]
    start = len(old["routes"])
    count = sum(r["accepted"] for r in rows)
    first = old["routes"] + new["routes"][start : start + count]
    revision = w.digest([old["key"], first])
    w.need(count and checkpoint(report, revision, rows) == expected, "face checkpoint")
    return dict(sha256=expected, revision=revision, expanded=rows[-1]["expanded"])


def additional_controls(before, after, rules, root):
    proof = w.additional_returns(before, after, rules, root)
    proof["geometry"] = w.layer_geometry(after["design"]["solution"], root)
    errors = {}

    def check(label, expected, change):
        doc = deepcopy(after)
        change(doc)
        reject(label, expected, lambda: w.additional_returns(before, doc, rules, root), errors)

    check("hidden_return", "return screen",
          lambda d: d["route_screen"]["return_screen"].update(distant_vias=0))
    check("replaced_board", "return upstream",
          lambda d: d["design"]["solution"].update(key=before["design"]["solution"]["key"]))
    check("invented_board", "board identity", lambda d: d["design"]["solution"].update(key="0"*64))
    check("extra_edit", "return upstream", lambda d: d["design"]["request"]["board"].update(grid=1))
    check("missing_pair", "return timing", lambda d: d["design"]["solution"]["coupled"].pop())
    reject("duplicate", "return list",
           lambda: w.additional_returns(before, after, rules+rules[-1:], root), errors)
    return dict(rejected=errors, **proof)


def additional_sweep(baseline, trial, exe, root):
    """Fixed copper and a fresh project one micrometre below the observed pair boundary."""
    import time
    from common_024 import run, sha
    from composition import cost
    from hardware_037 import tokenizer

    raw, before, _ = w.cold(baseline)
    edited, after, _ = w.cold(trial)
    engine, bpe = sha(exe), tokenizer()
    query = json.loads(edited)
    new_rules = query["brief"]["coupled"][len(json.loads(raw)["brief"]["coupled"]):]
    report = w.additional_returns(before, after, query["brief"]["coupled"], root)
    sol = after["design"]["solution"]
    request = sol["board"]
    rows = []

    def measure(q):
        wire = []
        start = time.perf_counter()
        result = run(q, exe=exe, wire=wire, strict=False)
        seconds = time.perf_counter()-start
        w.need(sha(exe) == engine, "multiple return engine")
        return result, dict(request=w.digest(q), cost=dict(seconds=seconds, **cost(wire, bpe)))

    for rule in new_rules:
        observed, = [v for v in report["pairs"][1] if set(v["nets"]) == set(rule["nets"])]
        w.need(rule["stitch"]-1 < max(observed["return_um"]) <= rule["stitch"], "observed boundary")
        board = deepcopy(request)
        changed, = [v for v in board["coupled"] if set(v["nets"]) == set(rule["nets"])]
        changed["stitch"] -= 1
        verdict, bill = measure(dict(op="check", board=board, routes=sol["routes"]))
        w.need(verdict.get("error") == "E_HDI pair return", "fixed strobe limit")
        rule["stitch"] -= 1
        rows.append(dict(**bill, error=verdict["error"], applied=rule))

    narrower, bill = measure(query)
    facts = w.audit(narrower, root)
    changed = narrower["design"]["solution"]
    expected = deepcopy(request)
    for rule in new_rules:
        item, = [r for r in expected["coupled"] if set(r["nets"]) == set(rule["nets"])]
        item["stitch"] = rule["stitch"]
    w.need(expected == changed["board"] and changed["pins"] == sol["pins"]
           and narrower["holds"] == after["holds"], "narrowed return board")
    check = w.inspect(changed)
    w.need(check["remaining"] == changed["open"] and len(check["above"]) == len(facts["failed"])
           and len(check["unevaluated"]) == len(facts["skipped"]), "narrowed return timing")
    return dict(engine=engine, fixed=rows, cold=dict(**bill, revision=changed["revision"], open=changed["open"],
                expanded=facts["spent"], strict=facts["connected"], physical=facts["physical_connected"],
                timing={k: len(facts[k]) for k in ("passed", "failed", "skipped")}, risk=changed["return_risk"]))


def verify_joint(baseline, trial, root=Path(".")):
    raw, before, original = w.cold(baseline)
    edited, after, final = w.cold(trial)
    a, b = map(json.loads, (raw, edited))
    rules = b["brief"]["coupled"]
    w.need(b == dict(a, brief=dict(a["brief"], coupled=rules)), "only return limits may change")
    if "coupled" in a["brief"]:
        previous = a["brief"]["coupled"]
        w.need(rules[:len(previous)] == previous, "preserve earlier rules")
        return dict(baseline=original, trial=final, declared=rules, input_sha256=w.sha256(edited).hexdigest(),
                    **additional_controls(before, after, rules, root))
    rule, = rules
    proof = w.joint_return(before, after, rule, root)
    proof["geometry"] = w.layer_geometry(after["design"]["solution"], root)
    rejected = {}

    def check(name, reason, change):
        q = deepcopy(after)
        sol = q["design"]["solution"]
        row = sol["diagnostic"]["rounds"][-1]
        event = row["stitch_exchange"][0]
        change(sol, row, event)
        reject(name, reason, lambda: w.joint_return(before, q, rule, root), rejected)

    check("accept_intermediate", "joint turn", lambda s, r, e: e.pop("joint_turn"))
    check("wrong_return", "joint exchange", lambda s, r, e: e["return"].reverse())
    check("wrong_pair", "joint turn",
          lambda s, r, e: e["joint_turn"][0]["pair_pivot"][0]["near"].reverse())
    check("double_count", "joint debit", lambda s, r, e: r.update(cost=r["cost"]+e["joint_turn"][0]["cost"]))
    check("missing_charge", "joint debit", lambda s, r, e: r["charges"].popitem())
    check("wrong_trial", "joint turn", lambda s, r, e: e["joint_turn"][0].update(expanded=r["expanded"]-1))
    check("same_revision", "joint copper", lambda s, r, e: s.update(revision=before["design"]["solution"]["revision"]))
    check("changed_copper", "joint copper", lambda s, r, e: s["routes"].reverse())
    check("wrong_pin", "joint upstream", lambda s, r, e: s["pins"][0].update(at=[0, 0]))
    check("wrong_budget", "work ledger", lambda s, r, e: s["diagnostic"].update(remaining=0))
    reject("wrong_radius", "joint upstream",
           lambda: w.joint_return(before, after, dict(rule, stitch=rule["stitch"]-1), root), rejected)
    return dict(baseline=original, trial=final, declared=rule, input_sha256=w.sha256(edited).hexdigest(),
                rejected=rejected, **proof)


def joint_sweep(baseline, trial, exe, root=Path(".")):
    """Replay the edited project, explicit router checkpoints and malformed requests."""
    import time
    from common_024 import run, sha, read
    from composition import cost
    from hardware_037 import tokenizer

    raw, source, original = w.cold(baseline)
    edited, after, _ = w.cold(trial)
    if "coupled" in json.loads(raw)["brief"]:
        return additional_sweep(baseline, trial, exe, root)
    template = json.loads(edited)
    before = source["design"]["solution"]
    final = after["design"]["solution"]
    q = after["design"]["request"]
    selected, = template["brief"]["coupled"]
    debit = w.joint_debit(before, final)
    engine, bpe = sha(exe), tokenizer()
    prior = read(baseline.parent / (baseline.name+"-priority.json"))
    old = {r["radius_um"]: r for r in prior["return_limits"]["rows"] if "connected" in r}
    radius = selected["stitch"]
    w.need(prior["engine"] == original["engine"] and old[radius]["request"] == w.digest(q), "old radius source")
    restore = max(old)
    rows, caps, invalid = [], [], []

    def measured(request):
        wire = []
        started = time.perf_counter()
        result = run(request, exe=exe, strict=False, wire=wire)
        seconds = time.perf_counter()-started
        w.need(sha(exe) == engine, "joint control engine")
        return result, dict(request=w.digest(request), cost=dict(seconds=seconds, **cost(wire, bpe)))

    def project(rules):
        return dict(template, brief=dict(template["brief"], coupled=rules))

    for r in sorted({radius-1, *old}):
        rule = dict(selected, stitch=r)
        spec = project([rule]) if r != restore else json.loads(raw)
        answer, entry = measured(spec)
        sol = answer["design"]["solution"]
        facts = w.audit(answer, root)
        request = answer["design"]["request"]
        fixed, check = measured(dict(op="check", board=request["board"], routes=before["routes"]))
        w.need(not facts["failed"] and not facts["skipped"] and answer["holds"] == source["holds"],
               "return sweep timing")
        if r in old:
            previous = old[r]
            w.need(previous["request"] == w.digest(request) and fixed.get("geometry_drc")
                   and fixed["open"] == before["open"] and not fixed["qualified"], "replayed radius")
            if r == restore:
                w.need(answer == dict(source, elapsed_us=answer["elapsed_us"]), "joint restore")
            else:
                w.joint_return(source, answer, rule, root)
                w.need(set(previous["open"])-set(sol["open"]) == {debit["exchange"], debit["turn"]},
                       "joint gain")
                if r == radius:
                    w.need(answer == dict(after, elapsed_us=answer["elapsed_us"]), "joint cold replay")
            entry.update(previous=previous)
        else:
            expected = deepcopy(q)
            row, = [c for c in expected["board"]["coupled"] if set(c["nets"]) == set(selected["nets"])]
            row["stitch"] = r
            w.need(request == expected and fixed.get("error") == "E_HDI pair return"
                   and sol["open"] == old[radius]["open"]
                   and w.digest([final["key"], sol["routes"]]) == old[radius]["revision"], "return lower bound")
        rows.append(dict(**entry, radius_um=r, revision=sol["revision"], connected=sol["connected"],
                         expanded=sol["expanded"], open=sol["open"], checked=len(facts["passed"]),
                         fixed=dict(**check, error=fixed.get("error"))))

    diag = final["diagnostic"]
    exchange = before["diagnostic"]["rounds"][-2]["charges"]
    ledger = {k: v-debit["charges"].get(k, 0) for k, v in diag["work"].items()}
    top = final["expanded"]
    middle = top-debit["turn_cost"]
    for budget in (debit["prefix"], middle-1, middle, top-1, top):
        sol, entry = measured(dict(q, board_limit=budget))
        history = sol["diagnostic"]
        last = history["rounds"][-1]
        stats = w.inspect(sol)
        w.need(sol["board"] == final["board"] and sol["pins"] == final["pins"] and sol["key"] == final["key"]
               and sol["geometry_drc"] and not sol["qualified"] and not sol["measured"]
               and w.digest([sol["key"], sol["routes"]]) == sol["revision"]
               and budget == sol["expanded"] == sum(history["work"].values()) and history["remaining"] == 0
               and all(0 <= x <= q["board"]["budget"] for x in history["work"].values())
               and stats["remaining"] == sol["open"] and stats["connected_centers"] == sol["connected"]
               and not stats["above"] and not stats["unevaluated"], "joint cap audit")
        same_prefix = history["rounds"][:-1] == diag["rounds"][:-1]
        if budget != debit["prefix"]:
            w.need(same_prefix and last["cost"] == budget-debit["prefix"] == sum(last["charges"].values())
                   and history["work"] == {k: v+last["charges"].get(k, 0) for k, v in ledger.items()},
                   "joint cap ledger")
            if budget == top:
                w.need(all(sol[k] == final[k] for k in ("revision", "routes", "open"))
                       and history == dict(diag, remaining=0), "joint commit")
            else:
                event, = last["stitch_exchange"]
                w.need(not event["accepted"] and event["issue"] and sol["revision"] == old[radius]["revision"]
                       and sol["open"] == old[radius]["open"], "joint rollback")
                if budget == middle-1:
                    w.need("joint_turn" not in event and event["slides"][-1]["issue"], "abort exchange")
                elif budget == middle:
                    w.need(event["joint_turn"] == [] and last["charges"] == exchange, "abort before turn")
                else:
                    from collections import Counter
                    inner, = event["joint_turn"]
                    w.need(Counter(exchange)+Counter(inner["charges"]) == last["charges"], "nested rollback debit")
                    turn, = inner["pair_pivot"]
                    w.need(not turn["accepted"] and turn["issue"] and 0 < turn["joined"]
                           < before["diagnostic"]["rounds"][-1]["pair_pivot"][0]["joined"]
                           and inner["cost"] == sum(inner["charges"].values()) == debit["turn_cost"]-1
                           and inner["expanded"] == budget, "abort turn")
        caps.append(dict(**entry, budget=budget, same_prefix=same_prefix, connected=sol["connected"],
                         revision=sol["revision"], open=sol["open"], stage=last))

    for label, changes in (
        ("empty", []), ("duplicate", [selected, dict(selected, nets=selected["nets"][::-1])]),
        ("unknown", [dict(selected, nets=["UNBOUND", selected["nets"][1]])]),
        ("zero", [dict(selected, stitch=0)]), ("looser", [dict(selected, stitch=restore+1)]),
        ("extra_field", [dict(selected, pitch=999)]),
    ):
        answer, entry = measured(project(changes))
        w.need(answer.get("error") and not answer.get("written") and "route_screen" not in answer,
               "invalid pair rule")
        invalid.append(dict(**entry, case=label, error=answer["error"]))
    return dict(engine=engine, prior=original["engine"], radii=rows, budgets=caps, rejected=invalid)


def verify(baseline, trial, root=Path("."), *, prefix_sha256=None):
    captured = []

    def check(a, b, book):
        captured.extend((a, b))
        return controls(a, b, book)

    report = w.verify_dirs(baseline, trial, root, checks=check)
    if prefix_sha256 is not None:
        before, after = captured
        report["face_checkpoint"] = check_prefix(report, before, after, prefix_sha256)
        # Shift one charge between attempts of the same net while preserving every final total.
        shifted = deepcopy(report)
        rows = shifted["work"]["attempts"]
        trade = next(r for r in rows if "face_trade" in r and r["accepted"])
        key = trade["face_trade"]
        prev = next(r for r in rows if r.get("opposite_face") == key)
        prev["cost"] += 1
        trade["cost"] -= 1
        trade["charges"][key] -= 1
        for row in rows[rows.index(prev) : rows.index(trade)]:
            row["expanded"] += 1
        reject(
            "cross_stage_charge",
            "face checkpoint",
            lambda: check_prefix(shifted, before, after, prefix_sha256),
            report["rejected"],
        )
    return report


def recovery_budget(sol, clipped):
    """Reconstruct the last two rounds and check the prefix against a real capped solve."""
    from collections import Counter

    diag = sol["diagnostic"]
    prefix = clipped["diagnostic"]
    rounds = diag["rounds"]
    augment, transfer = rounds[-2:]
    tail = Counter()
    search = Counter()
    for event in transfer["transfer"]:
        charges = event["charges"]
        w.need(
            not event["accepted"] and all(type(v) is int and v > 0 for v in charges.values())
            and event["work"] == sum(charges.values()),
            "transfer cost",
        )
        tail.update(charges)
    w.need(
        sum(tail.values()) == transfer["cost"] == sol["expanded"] - clipped["expanded"]
        and all(sol[k] == clipped[k] for k in ("key", "revision", "routes", "open", "return_risk"))
        and prefix["rounds"] == rounds[:-1] and prefix["remaining"] == 0
        and diag["work"].keys() == prefix["work"].keys()
        and set(tail) <= diag["work"].keys()
        and all(v == prefix["work"][k] + tail[k] for k, v in diag["work"].items()),
        "transfer checkpoint",
    )
    accepted = {}
    for event in augment["augment"]:
        steps = event["trials"]
        w.need(
            event["work"] == sum(t["cost"] for t in steps)
            and all(type(t["cost"]) is int and t["cost"] >= 0 for t in steps),
            "augment cost",
        )
        for step in steps:
            search[step["net"]] += step["cost"]
        if event["accepted"]:
            accepted[event["net"]] = event["work"]
    spent = {k: v - search[k] for k, v in prefix["work"].items()}
    w.need(
        set(search) <= spent.keys() and min(spent.values()) >= 0
        and sum(search.values()) == augment["cost"]
        and sum(spent.values()) == rounds[-3]["expanded"] == clipped["expanded"] - augment["cost"],
        "augment checkpoint",
    )
    return dict(
        before_augment=sum(spent.values()), augment=augment["cost"], accepted=accepted,
        rejected=augment["cost"] - sum(accepted.values()), transfer=sum(tail.values()),
        exhausted_before=sorted(k for k, v in spent.items() if v == sol["board"]["budget"]),
        per_open_before_augment_transfer={k: [spent[k], search[k], tail[k]] for k in sol["open"]},
    )


def branch_limits(request, earlier, final, exe, digest, root, bpe):
    """Check abort and commit at the two adjacent grid limits on a frozen solver."""
    from common_024 import run, sha
    from composition import cost
    import math
    import time

    stages = final["diagnostic"]["rounds"]
    spent = earlier["expanded"]
    caps = []
    for event in stages[-1]["plane_branches"]:
        if event.get("new_holes"):
            floor = spent + event["signal_work"] + event["grid"] * 2
            caps.extend([floor - 1, floor])
        spent += event["signal_work"] + event["plane_work"]
    w.need(len(caps) == 4 and spent == final["expanded"], "plane limits")
    trials = []
    samples = []
    for cap in caps:
        wire = []
        start = time.perf_counter()
        data = run(dict(request, board_limit=cap), exe=exe, wire=wire)
        seconds = time.perf_counter() - start
        dg = data["diagnostic"]
        w.need(
            sha(exe) == digest and data["key"] == earlier["key"]
            and data["revision"] == w.digest([data["key"], data["routes"]])
            and data["board"] == earlier["board"] and data["pins"] == earlier["pins"]
            and data["geometry_drc"] and not data["qualified"]
            and data["expanded"] == sum(dg["work"].values()) <= cap
            and max(dg["work"].values()) <= request["board"]["budget"]
            and dg["rounds"][:-1] == stages[:-1]
            and w.inspect(data)["remaining"] == data["open"],
            "plane capped solve",
        )
        trials.append(dict(limit=cap, expanded=data["expanded"], connected=data["connected"],
                           revision=data["revision"], cost=dict(seconds=seconds, **cost(wire, bpe))))
        samples.append(data)
    a, b, c, d = samples
    w.need(a["routes"] == earlier["routes"] and b["routes"] == c["routes"] and d["routes"] == final["routes"],
           "plane rollback")
    prior = w.unique(earlier["routes"], lambda r: r["net"])
    def audit(sol):
        now = w.unique(sol["routes"], lambda r: r["net"])
        changed = sorted(k for k in prior if prior[k] != now.get(k))
        return w.branch_proof(earlier, sol, prior, now, changed)
    before, after = audit(b), audit(d)
    first = next(t for t in before["stage"]["plane_branches"] if t["accepted"])
    second = next(t for t in after["stage"]["plane_branches"] if t["accepted"])
    reported = next(r for r in after["stage"]["plane_branches"]
                    if r["net"] == first["net"] and r["plane"] == first["plane"] and not r["accepted"])
    w.need(dict(reported, accepted=True) == first, "rejected candidate replay")
    nearest = min((math.dist(x, via["at"]), via["at"]) for x in first["new_holes"]
                  for via in before["path"]["via"])[1]
    w.need(
        list(nearest) == second["protected"] and before["signal"] == after["signal"]
        and before["plane"] == after["plane"]
        and after["max_surface_um"][1] < before["max_surface_um"][1]
        and after["union_surface_um"][1] < before["union_surface_um"][1],
        "plane trial comparison",
    )
    return dict(trials=trials, geometry=w.layer_geometry(b, root), nearest=nearest,
                max_surface_um=[a["max_surface_um"][1] for a in (before, after)],
                union_surface_um=[a["union_surface_um"][1] for a in (before, after)])


def junction_limits(request, earlier, final, exe, digest, bpe):
    """Replay the last step of the second supply branch and its adjacent abort."""
    from common_024 import run, sha
    from composition import cost
    import time

    tail = final["diagnostic"]["rounds"][-1]
    chosen = tail["supply_junctions"][-1]
    w.need(chosen["accepted"], "junction final trial")
    status = []
    for offset, ref in ((-1, earlier), (0, final)):
        cap = final["expanded"] + offset
        wire = []
        start = time.perf_counter()
        data = run(dict(request, board_limit=cap), exe=exe, wire=wire)
        seconds = time.perf_counter() - start
        d = data["diagnostic"]
        w.need(sha(exe) == digest and data["routes"] == ref["routes"]
               and data["key"] == earlier["key"] == final["key"]
               and data["revision"] == ref["revision"] == w.digest([data["key"], data["routes"]])
               and data["board"] == final["board"] and data["pins"] == final["pins"]
               and data["geometry_drc"] and not data["qualified"]
               and data["expanded"] == cap == sum(d["work"].values())
               and max(d["work"].values()) <= request["board"]["budget"]
               and d["rounds"][:-1] == final["diagnostic"]["rounds"][:-1]
               and w.inspect(data)["remaining"] == data["open"] == ref["open"],
               "junction rollback")
        proof = d["rounds"][-1]
        bill = dict(final["diagnostic"]["work"])
        bill[chosen["tree"]] += offset
        w.need(d["work"] == bill and proof["expanded"] == cap and proof["cost"] == tail["cost"]+offset,
               "junction limit debit")
        event = proof["supply_junctions"][-1]
        w.need(proof["supply_junctions"][:-1] == tail["supply_junctions"][:-1], "junction rejected trials")
        if offset:
            last = chosen["legs"][-1]
            w.need(event["issue"] == "tree path" and not event["accepted"]
                   and event["legs"] == chosen["legs"][:-1] + [
                       {"from": last["from"], "work": last["work"]-1}]
                   and event["signal_work"] == chosen["signal_work"]
                   and event["released"] == chosen["released"]
                   and event["work"] == chosen["work"]-1, "junction last leg")
        else:
            w.need(tail == proof, "junction restore")
        status.append(dict(limit=cap, connected=data["connected"], revision=data["revision"],
                           stage=proof, cost=dict(seconds=seconds, **cost(wire, bpe))))
    return status


def link_limits(request, earlier, final, exe, digest, bpe):
    """Clip the first feasible layer's grid by one pop, then restore it."""
    from common_024 import run, sha
    from composition import cost
    import time

    prefix = earlier["diagnostic"]["rounds"]
    tail = final["diagnostic"]["rounds"][-1]
    (link,) = tail["rail_links"]
    net, fee = link["tree"], link["screen_work"]
    first = next(i for i, r in enumerate(link["trials"]) if "lines" in r)
    best = link["trials"][first]
    before = earlier["expanded"]
    boundary = before + 2 * fee + sum(r["grid"] for r in link["trials"][:first]) + 3 * best["grid"]
    w.need(best["layer"] == link["selected"] and boundary <= request["board_limit"]
           and boundary-before <= request["board"]["budget"]-earlier["diagnostic"]["work"][net],
           "rail limit scope")
    results = []
    for cap, ref in ((before, earlier), (boundary-1, earlier), (boundary, final)):
        wire = []
        start = time.perf_counter()
        sol = run(dict(request, board_limit=cap), exe=exe, wire=wire)
        seconds = time.perf_counter() - start
        diag = sol["diagnostic"]
        expected, charge, trials = prefix, 0, []
        if cap > before:
            charge = fee
            for t in link["trials"]:
                left = cap - before - charge - fee
                if left <= 0:
                    break
                quota = left // 3
                clipped = t if quota >= t["grid"] else dict(layer=t["layer"], grid=quota)
                charge += clipped["grid"] + clipped.get("screen_work", 0)
                trials.append(clipped)
            event = dict(link, work=charge, trials=trials)
            if cap < boundary:
                event.pop("selected")
            expected = prefix + [dict(tail, rail_links=[event], cost=charge, expanded=before+charge)]
        bill = dict(earlier["diagnostic"]["work"])
        bill[net] += charge
        w.need(sha(exe) == digest and diag["rounds"] == expected and diag["work"] == bill
               and before+charge == sol["expanded"] == sum(bill.values()) <= cap
               and max(bill.values()) <= request["board"]["budget"]
               and all(sol[k] == ref[k] for k in ("routes", "revision", "key", "board", "pins", "open",
                                                "connected", "geometry_drc", "coupled", "return_risk"))
               and w.digest([sol["key"], sol["routes"]]) == sol["revision"] and not sol["qualified"]
               and w.inspect(sol)["remaining"] == sol["open"], "rail cap replay")
        results.append(dict(limit=cap, expanded=sol["expanded"], grids=[t["grid"] for t in trials],
                            revision=sol["revision"], connected=sol["connected"], accepted=ref is final,
                            cost=dict(seconds=seconds, **cost(wire, bpe))))
    return results


def swap_limits(request, earlier, final, exe, digest, bpe, *, saved=0):
    """Clip the final search by one state, keeping all work for rejected changes."""
    from common_024 import run, sha
    from composition import cost
    import time

    rounds = final["diagnostic"]["rounds"]
    stage = rounds[-1]
    events = stage["escape_swaps"]
    i, chosen = next((i, r) for i, r in enumerate(events) if r["accepted"])
    last = chosen["tails"][-1]
    prefix = sum(r["donor_work"] + r["signal_work"] for r in events[:i+1])
    prior = earlier["expanded"] - saved
    boundary = prior + prefix + 2 * last["grid"]
    w.need((saved > 0 or rounds[:-1] == earlier["diagnostic"]["rounds"])
           and prior + stage["cost"] == final["expanded"] and boundary < request["board_limit"],
           "swap limit scope")
    rows = []
    for offset, ref in ((-1, earlier), (0, final)):
        cap = boundary + offset
        wire = []
        start = time.perf_counter()
        probe = run(dict(request, board_limit=cap), exe=exe, wire=wire)
        seconds = time.perf_counter() - start
        d = probe["diagnostic"]
        proof = d["rounds"][-1]
        changed = proof["escape_swaps"]
        event = changed[i]
        w.need(sha(exe) == digest and d["rounds"][:-1] == rounds[:-1]
               and changed[:i] == events[:i] and changed[i+1:] == events[i+1:]
               and probe["expanded"] == sum(d["work"].values()) == proof["expanded"] <= cap
               and max(d["work"].values()) <= request["board"]["budget"]
               and probe["revision"] == w.digest([probe["key"], probe["routes"]])
               and all(probe[k] == ref[k] for k in ("board", "pins", "routes", "revision", "key", "open",
                                                      "connected", "geometry_drc", "coupled", "return_risk"))
               and not probe["qualified"] and w.inspect(probe)["remaining"] == ref["open"],
               "swap rollback")
        bill = dict(final["diagnostic"]["work"])
        if offset:
            # Failure of the chosen layer can still debit later layers.
            n = len(chosen["tails"])
            rest = event["tails"][n:]
            debit = sum(t["grid"] for t in rest) - 1
            rejected = dict(chosen, accepted=False, issue="remote access",
                            signal_work=chosen["signal_work"]+debit,
                            tails=chosen["tails"][:-1]+[dict(last, grid=last["grid"]-1)]+rest)
            rejected.pop("length_um")
            bill[chosen["net"]] += debit
            w.need(event == rejected and all(t["layer"] > last["layer"] and t["grid"] > 0 for t in rest),
                   "swap aborted tail")
        else:
            w.need(proof == stage, "swap commit")
        w.need(d["work"] == bill and proof["cost"] == probe["expanded"]-prior,
               "swap limit debit")
        rows.append(dict(limit=cap, expanded=probe["expanded"], revision=probe["revision"],
                         connected=probe["connected"], stage=proof, cost=dict(seconds=seconds, **cost(wire, bpe))))
    return rows


def window_limits(request, earlier, final, exe, digest, bpe):
    """One less unit in the winning inner-layer search must leave the previous copper intact."""
    from common_024 import run, sha
    from composition import cost
    import time

    stage = final["diagnostic"]["rounds"][-1]
    events = stage["access_windows"]
    i, chosen = next((j, e) for j, e in enumerate(events) if e["accepted"])
    trial = chosen["attempts"][-1]
    last = trial["windows"][-1]["links"][-1]
    # The single-layer search receives one third of the available balance.
    prefix = final["diagnostic"]["rounds"][:-1]
    spent = prefix[-1]["expanded"]
    initial = dict(final["diagnostic"]["work"])
    for e in events:
        for k, debit in e["charges"].items():
            initial[k] -= debit
    w.need(spent == sum(initial.values()) and min(initial.values()) >= 0, "window prefix work")
    if not any("unavailable_trunks" in r for r in prefix):
        w.need(prefix == earlier["diagnostic"]["rounds"] and initial == earlier["diagnostic"]["work"],
               "window baseline")
    cap = spent + sum(sum(e["charges"].values()) for e in events[:i+1]) + 2*last["cost"]
    rows = []
    for limit, ref in [(cap-1, earlier), (cap, final)]:
        wire = []
        start = time.perf_counter()
        sol = run(dict(request, board_limit=limit), exe=exe, wire=wire)
        seconds = time.perf_counter()-start
        diag = sol["diagnostic"]
        step = diag["rounds"][-1]
        observed = step["access_windows"]
        bill = dict(initial)
        for row in observed:
            for k, cost0 in row["charges"].items():
                bill[k] += cost0
        w.need(sha(exe) == digest and diag["rounds"][:-1] == prefix
               and observed[:i] == events[:i] and bill == diag["work"]
               and sol["expanded"] == step["expanded"] == sum(bill.values()) <= limit
               and step["cost"] == sol["expanded"]-spent
               and max(bill.values()) <= request["board"]["budget"]
               and sol["revision"] == w.digest([sol["key"], sol["routes"]])
               and all(sol[k] == ref[k] for k in ("board", "pins", "routes", "revision", "key", "open",
                                                    "connected", "geometry_drc", "coupled", "return_risk"))
               and not sol["qualified"] and w.inspect(sol)["remaining"] == ref["open"], "window rollback")
        if limit == cap:
            w.need(step == stage, "window commit")
        else:
            aborted = observed[i]["attempts"][len(chosen["attempts"])-1]
            failed = aborted["windows"][0]
            w.need(not any(t["accepted"] for t in observed) and aborted["issue"] == "remote access"
                   and aborted["repairs"] == trial["repairs"] and aborted["restore"] == trial["restore"]
                   and failed == dict(trial["windows"][0], links=failed["links"])
                   and failed["links"][0] == dict(last, cost=last["cost"]-1), "window abort")
        rows.append(dict(limit=limit, expanded=sol["expanded"], revision=sol["revision"],
                         connected=sol["connected"], stage=step, cost=dict(seconds=seconds, **cost(wire, bpe))))
    return rows


def corner_move(route, origin, offset):
    """Move the far end of an axial escape along its next straight lead."""
    lines = route["lines"]
    starts = [i for i, (a, z, l) in enumerate(lines) if a == origin and l != 1]
    if len(starts) != 1 or offset <= 0:
        return None
    i, = starts
    a, z, layer = lines[i]
    turns = [j for j, (b, _, l) in enumerate(lines) if l == layer and b == z]
    if len(turns) != 1:
        return None
    j, = turns
    end = lines[j][1]
    axis = 0 if a[0] == z[0] else 1
    delta = end[axis] - z[axis]
    if (a[axis] != z[axis] or a == z or end[1-axis] != z[1-axis] or abs(delta) <= offset
            or any(v["at"] == z for v in route["vias"])):
        return None
    u, v = list(a), list(z)
    for p in (u, v):
        p[axis] += offset if delta > 0 else -offset
    candidate = deepcopy(route)
    new = candidate["lines"]
    new[j] = [v, end, layer]
    new[i:i+1] = [[a, u, layer], [u, v, layer]]
    return candidate


def corner_trials(source, surface, exe):
    """Check length-neutral local corner changes with the same executable and independent hole model."""
    from itertools import combinations
    import math
    import time
    from common_024 import read, run, sha
    from composition import cost
    from hardware_037 import tokenizer
    from ddr_reach_050 import Audit, solve

    study = read(surface)
    sol = read(source)["design"]["solution"]
    w.need(study["source"] == sha(source) and study["revision"] == sol["revision"]
           and sol["revision"] == w.digest([sol["key"], sol["routes"]]), "corner source")
    geom = Audit(sol)
    active = study["surface"]["active"]
    owners = study["surface"]["fixed_owners"]
    free = set(active["released"])
    runs = {r["net"]: r for r in sol["routes"]}
    w.need(free == set(runs) - geom.protected - geom.primary - geom.sheets, "corner releases")
    engine = sha(exe)
    bpe = tokenizer()
    rows = []
    for net in owners["targets"]:
        witness = active["cases"][net]["witness"]["pins"]
        for spec in sol["board"]["coupled"]:
            pair = spec["nets"]
            if not any(owners["trials"][k]["removed"][net] == 0 for k in pair):
                continue
            pitch = spec["via_pitch_um"]
            if pitch % 2:
                continue
            # Try the paired transition nearest the affected cluster of pins.
            ends = zip(*(runs[k]["vias"] for k in pair), strict=True)
            nearest = min(ends, key=lambda holes: min(math.dist(v["at"], geom.pins[p]["at"])
                                                       for v in holes for p in witness))
            offers = {k: corner_move(runs[k], v["at"], pitch//2) for k, v in zip(pair, nearest, strict=True)}
            for size in range(1, len(pair)+1):
                for group in combinations([k for k in pair if offers[k]], size):
                    routes = [offers[r["net"]] if r["net"] in group else r for r in sol["routes"]]
                    wire = []
                    start = time.perf_counter()
                    check = run(dict(op="check", board=sol["board"], routes=routes),
                                exe=exe, strict=False, wire=wire)
                    seconds = time.perf_counter()-start
                    w.need(sha(exe) == engine, "corner engine")
                    row = dict(target=net, moved=list(group), offset_um=pitch//2, copper=w.digest(routes),
                               check=check, cost=dict(seconds=seconds, **cost(wire, bpe)))
                    rows.append(row)
                    if not check.get("geometry_drc"):
                        continue
                    w.need(check["open"] == sol["open"] and not check["qualified"], "corner open")
                    old, new = [next(c for c in result["coupled"] if c["nets"] == pair) for result in (sol, check)]
                    w.need(all(old[k] == new[k] for k in ("length_um", "skew_um", "paired_transitions")),
                           "corner length")
                    h = Audit(dict(sol, routes=routes))
                    proof = solve(h, sorted(active["owners"]), free, surface=[net], occupancy=witness)
                    row.update(relaxed=proof["cases"][net], occupied=proof["occupied"])
    return dict(engine=engine, source=study["source"], revision=sol["revision"], surface=sha(surface),
                rows=rows, scope="Single and joint corner offsets on copies only. Fixed holes and pairing. "
                "Release ordinary signals after checking the copper. Region bounds assume the original "
                "witness terminals each need a first through hole. No routing, solver debit or score change.")


def return_limits(request, earlier, final, exe):
    """Tighten only the active pair's return radius, recheck both boards, reroute, then undo."""
    import math
    import time
    from common_024 import run, sha
    from composition import cost
    from hardware_037 import tokenizer

    bpe = tokenizer()
    engine = sha(exe)
    board = request["board"]
    (entry,) = [r for r in final["diagnostic"]["rounds"][-1]["stitch_exchange"] if r["accepted"]]
    _, moved = entry["return"]
    routed = {r["net"]: r for r in final["routes"]}
    candidates = []
    for j, c in enumerate(board["coupled"]):
        for holes in zip(*(routed[k]["vias"] for k in c["nets"]), strict=True):
            if max(math.dist(moved, v["at"]) for v in holes) == c["stitch"]:
                candidates.append(j)
    (index,) = candidates
    tight = deepcopy(request)
    spec = tight["board"]["coupled"][index]
    spec["stitch"] -= 1
    rows = []

    def measure(q, mode):
        wire = []
        start = time.perf_counter()
        res = run(q, exe=exe, wire=wire, strict=False)
        seconds = time.perf_counter()-start
        w.need(sha(exe) == engine, "return engine")
        rows.append(dict(mode=mode, request=w.digest(q), revision=res.get("revision"), error=res.get("error"),
                         connected=res.get("connected"), open=res.get("open"), expanded=res.get("expanded"),
                         cost=dict(seconds=seconds, **cost(wire, bpe))))
        return res

    for src in [earlier, final]:
        check = measure(dict(op="check", board=tight["board"], routes=src["routes"]),
                        "fixed_" + src["revision"][:8])
        if src is earlier:
            w.need(check["geometry_drc"] and check["open"] == src["open"], "old stitch")
        else:
            w.need(check.get("code") == "E_HDI" and check.get("error") == "E_HDI pair return", "new stitch")
    for q, ref, label in [(tight, earlier, "tightened"), (request, final, "restored")]:
        sol = measure(q, label)
        check = w.inspect(sol)
        w.need(sol["geometry_drc"] and not sol["qualified"] and not sol["measured"]
               and sol["routes"] == ref["routes"] and sol["return_risk"] == ref["return_risk"]
               and sol["open"] == ref["open"] == check["remaining"] and not check["above"]
               and not check["unevaluated"] and sol["pins"] == ref["pins"]
               and sol["revision"] == w.digest([sol["key"], sol["routes"]])
               and sum(sol["diagnostic"]["work"].values()) == sol["expanded"] <= q["board_limit"]
               and max(sol["diagnostic"]["work"].values()) <= board["budget"], "stitch reroute")
        if label == "restored":
            w.need(sol["revision"] == ref["revision"] and sol["diagnostic"] == ref["diagnostic"],
                   "return rollback")
        else:
            w.need(sol["key"] != ref["key"] and sol["board"]["coupled"][index]["stitch"] == spec["stitch"],
                   "stale return constraint")
    return dict(engine=engine, pair=spec["nets"], tightened_um=spec["stitch"], rows=rows)


def pivot_return_limits(request, earlier, final, exe, digest, bpe):
    """Separate the spacing of each fixed layout from the reach of a cold replay."""
    import math
    import time
    from common_024 import run, sha
    from composition import cost

    event, = [r for r in final["diagnostic"]["rounds"][-1]["pair_pivot"] if r["accepted"]]
    index, = [i for i, c in enumerate(final["board"]["coupled"]) if set(c["nets"]) == set(event["pair"])]
    spec = final["board"]["coupled"][index]
    sources = (earlier, final)
    limits = [math.ceil(max(w.check_pivot_pair(s, spec, {r["net"]: r for r in s["routes"]})["return_um"]))
              for s in sources]
    rows = []
    for radius in sorted({limits[1]-1, limits[1], limits[0]-1, spec["stitch"]}):
        q = deepcopy(request)
        q["board"]["coupled"][index]["stitch"] = radius
        for i, src in enumerate([*sources, None]):
            if src is None and radius < limits[1]:
                continue
            wire = []
            started = time.perf_counter()
            data = dict(op="check", board=q["board"], routes=src["routes"]) if src else q
            result = run(data, exe=exe, strict=False, wire=wire)
            seconds = time.perf_counter()-started
            w.need(sha(exe) == digest, "pivot control engine")
            row = dict(radius_um=radius, request=w.digest(data), cost=dict(seconds=seconds, **cost(wire, bpe)))
            if src:
                if radius < limits[i]:
                    w.need(result.get("code") == "E_HDI" and result["error"] == "E_HDI pair return",
                           "pivot rejected radius")
                else:
                    w.need(result["geometry_drc"] and result["open"] == src["open"]
                           and not result["qualified"], "pivot allowed radius")
                row.update(fixed=src["revision"], error=result.get("error"), open=result.get("open"))
            else:
                stats = w.inspect(result)
                w.need(result["geometry_drc"] and not result["qualified"] and not result["measured"]
                       and result["connected"] == stats["connected_centers"]
                       and stats["remaining"] == result["open"] and not stats["above"] and not stats["unevaluated"]
                       and result["board"]["coupled"][index]["stitch"] == radius
                       and sum(result["diagnostic"]["work"].values()) == result["expanded"] <= q["board_limit"]
                       and max(result["diagnostic"]["work"].values()) <= q["board"]["budget"]
                       and w.digest([result["key"], result["routes"]]) == result["revision"], "pivot cold radius")
                if radius == spec["stitch"]:
                    w.need(all(result[k] == final[k] for k in ("revision", "routes", "diagnostic", "open")),
                           "pivot radius restore")
                row.update(connected=result["connected"], open=result["open"], revision=result["revision"],
                           expanded=result["expanded"], checked=stats["evaluated"])
            rows.append(row)
    return dict(pair=spec["nets"], minimum_um=limits, rows=rows)


def partial_fanout(request, old, new, exe, digest, bpe, *, cell=False):
    """Revert one owner at a time, or drop the bridge without restoring the old spokes."""
    import math
    import time
    from common_024 import run, sha
    from composition import cost
    stage = new["diagnostic"]["rounds"][-1]
    relay = "relay" in stage
    exchange = "plane_exchange" in stage
    chain = "launch_chain" in stage
    kind = next(k for k in ("launch_chain", "plane_exchange", "relay", "fanout_exchange") if k in stage)
    event, = [e for e in stage[kind] if e["accepted"]]
    net = {p["id"]: p["net"] for p in new["pins"]}
    old_runs = {r["net"]: r for r in old["routes"]}
    ground = new["board"]["ground"]
    rows = []
    if chain or exchange or relay:
        owners = [r["net"] for r in new["routes"] if r["net"] in old_runs and old_runs[r["net"]] != r] + [None]
    if chain:
        ground, a, z, _, layer = next(s["overpass"] for s in event["sides"] if "overpass" in s)
        # The first short segment can be contained within the land. Cut
        # through the longest interior segment, clear of both barrels.
        join = max((line[:2] for r in new["routes"] if r["net"] == ground for line in r["lines"]
                    if line[2] == layer and a not in line[:2] and z not in line[:2]
                    and line not in old_runs[ground]["lines"]), key=lambda ends: math.dist(*ends))
    elif exchange:
        ground, a, z, layer = event["rail"]
        join = next(line[:2] for r in new["routes"] if r["net"] == ground for line in r["lines"]
                    if line[2] == layer and a in line[:2] and line not in old_runs[ground]["lines"])
    elif relay:
        ground = event["bridge"][0]
        bridge, = [level_id for r in new["routes"] if r["net"] == ground for level_id in r["lines"]
                   if level_id not in old_runs[ground]["lines"]]
        join = bridge[:2]
    elif cell:
        t = event["bridge"]
        ground = t["plane"]
        join = [t["old"][0], t["parallel"][0]]
        owners = (ground, None)
    else:
        join = event["return_bridge"]
        owners = (ground, net[event["supply"]], net[event["entry"]], event["matched"], None)
    for owner in owners:
        routes = deepcopy(new["routes"])
        if owner is None:
            trace = next(r for r in routes if r["net"] == ground)
            bridge, = [line for line in trace["lines"] if line[:2] == join
                       and line not in old_runs[ground]["lines"]]
            trace["lines"].remove(bridge)
        else:
            routes = [old_runs[owner] if r["net"] == owner else r for r in routes]
        wire = []
        start = time.perf_counter()
        result = run(dict(op="check", board=request["board"], routes=routes),
                     strict=False, exe=exe, wire=wire)
        seconds = time.perf_counter()-start
        w.need(sha(exe) == digest, "changed partial engine")
        if owner is None:
            w.need(result["geometry_drc"] and not result["qualified"]
                   and result["open"] == sorted([*new["open"], ground]), "undetected ground break")
        elif relay or exchange or chain:
            w.need(result.get("code") == "E_HDI" and result["error"].startswith(
                ("E_HDI via conflict ", "E_HDI spacing ")), "undetected relay conflict")
        elif cell:
            x, y = t["site"]
            expected = f'E_HDI via conflict {event["net"]} Pt({x}, {y})'
            w.need(result.get("code") == "E_HDI" and result["error"] == expected, "undetected via collision")
        else:
            w.need(result.get("code") == "E_HDI" and result["error"].startswith("E_HDI spacing "),
                   "undetected partial exchange")
        rows.append(dict(revert=owner, remove_bridge=owner is None, routes=w.digest(routes),
                         error=result.get("error"), open=result.get("open"),
                         geometry_drc=result.get("geometry_drc"), cost=dict(seconds=seconds, **cost(wire, bpe))))
    return rows


def stitch_limits(request, earlier, final, exe, digest, bpe):
    """Stop inside the final search and verify that all owners revert together."""
    from common_024 import run, sha
    from composition import cost
    import time

    rows = []
    diag = final["diagnostic"]
    stage = diag["rounds"][-1]
    prior = diag["rounds"][-2]["expanded"]
    for limit in (final["expanded"]-1, final["expanded"]):
        wire = []
        started = time.perf_counter()
        sol = run(dict(request, board_limit=limit), exe=exe, wire=wire)
        seconds = time.perf_counter()-started
        result = sol["diagnostic"]
        last = result["rounds"][-1]
        base = final if limit == final["expanded"] else earlier
        ledger = dict(diag["work"])
        for net, amount in stage["charges"].items():
            ledger[net] -= amount
        for net, amount in last["charges"].items():
            ledger[net] += amount
        w.need(sha(exe) == digest and sol["geometry_drc"] and not sol["qualified"]
               and result["rounds"][:-1] == diag["rounds"][:-1] and result["work"] == ledger
               and sum(ledger.values()) == sol["expanded"] == last["expanded"] <= limit
               and max(ledger.values()) <= request["board"]["budget"]
               and sum(last["charges"].values()) == last["cost"] == sol["expanded"]-prior
               and all(sol[k] == base[k] for k in ("key", "pins", "routes", "revision", "connected", "open",
                                                   "return_risk", "coupled", "board"))
               and w.digest([sol["key"], sol["routes"]]) == sol["revision"]
               and w.inspect(sol)["remaining"] == base["open"], "stitch rollback")
        if base is final:
            w.need(last == stage, "stitch threshold")
        else:
            if any(k in stage for k in ("relay", "plane_exchange", "launch_chain")):
                kind = next(k for k in ("launch_chain", "plane_exchange", "relay") if k in stage)
                w.need(last["cost"] == stage["cost"]-1 and all(
                    not row["accepted"] and row["issue"] for row in last[kind])
                    and sum(row["work"] for row in last[kind]) == last["cost"], "relay abort")
            elif "fanout_exchange" in stage:
                chosen, = [e for e in stage["fanout_exchange"] if e["accepted"]]
                expected = dict(chosen, accepted=False, issue="blocked exterior", trunk_cost=chosen["trunk_cost"]-1)
                if "bridge" in chosen:
                    expected["bridge"] = dict(chosen["bridge"], accepted=False, issue="blocked exterior",
                                              trunk_cost=expected["trunk_cost"])
                w.need(last["fanout_exchange"] == [*stage["fanout_exchange"][:-1], expected]
                       and not any(t["accepted"] for t in last["fanout_exchange"])
                       and last["cost"] == stage["cost"]-1, "fanout abort")
            elif "pair_pivot" in stage:
                failed, = last["pair_pivot"]
                chosen, = stage["pair_pivot"]
                w.need(not failed["accepted"] and failed["issue"]
                       and 0 < failed["joined"] < chosen["joined"] and failed["gate"] == chosen["gate"]
                       and last["cost"] == stage["cost"]-1, "pivot abort")
            else:
                failed, = last["stitch_exchange"]
                w.need(not failed["accepted"] and failed["issue"] and failed["slides"][0]["issue"]
                       and failed["direct"] == stage["stitch_exchange"][0]["direct"], "stitch abort")
        rows.append(dict(limit=limit, connected=sol["connected"], revision=sol["revision"],
                         stage=last, cost=dict(seconds=seconds, **cost(wire, bpe))))
    return rows


def resolve_web(request, final, exe, digest, bpe):
    """Vary one process floor and reroute, independently of the fixed-copper checks."""
    import math
    import time
    from common_024 import read, run, sha
    from composition import cost
    floor = read("library/hdi/index.json")["entries"][request["board"]["process"]]["min_line"]
    rows = []
    from shapely import LineString, Point
    (base,) = [t for r in final["diagnostic"]["rounds"] for t in r.get("access_windows", []) if t["accepted"]]
    for value in range(floor, floor+8):
        q = deepcopy(request)
        q["board"]["rules"]["plane_web_um"] = value
        wire = []
        start = time.perf_counter()
        sol = run(q, exe=exe, wire=wire)
        seconds = time.perf_counter()-start
        data = sol["diagnostic"]
        check = w.inspect(sol)
        w.need(sha(exe) == digest and sol["geometry_drc"] and not sol["qualified"]
               and sol["pins"] == final["pins"]
               and sol["board"] == dict(final["board"], rules=dict(final["board"]["rules"], plane_web_um=value))
               and w.digest([sol["key"], sol["routes"]]) == sol["revision"]
               and not check["above"] and not check["unevaluated"] and check["remaining"] == sol["open"]
               and sum(data["work"].values()) == sol["expanded"] <= q["board_limit"]
               and max(data["work"].values()) <= q["board"]["budget"], "web reroute")
        holes = [(r["net"], v) for r in sol["routes"] for v in r["vias"]]
        worst = min(math.dist(v["at"], other["at"]) - (
                    v["land" if plane == k else "anti"]+other["land" if plane == n else "anti"])/2
                    for i, (k, v) in enumerate(holes) for n, other in holes[:i]
                    for plane in set(sol["board"]["planes"].values()) if k != plane or n != plane)
        w.need(worst >= value, "plane web clearance")
        attempts = [t for e in data["rounds"] for t in e.get("access_windows", [])]
        candidates = [t for t in attempts if t["accepted"]]
        target = [t for t in attempts if (t["net"], t["donor"]) == (base["net"], base["donor"])]
        trace_gap = None
        if any(t["accepted"] for t in target):
            hole = next(r for r in sol["routes"] if r["net"] == base["net"])["vias"][-1]
            trace_gap = min(Point(hole["at"]).distance(LineString([a, z]))
                            for r in sol["routes"] if r["net"] != base["net"] for a, z, _ in r["lines"])
            trace_gap -= (hole["land"] + sol["board"]["line"])/2
            w.need(trace_gap >= sol["board"]["gap"], "window foreign trace")
        if value == floor:
            w.need(sol["routes"] == final["routes"], "explicit web default")
        rows.append(dict(web_um=value, min_um=worst, request=w.digest(q), key=sol["key"], revision=sol["revision"],
                         opened=sol["open"], connected=sol["connected"], expanded=sol["expanded"],
                         risk=sol["return_risk"], accepted=candidates, trace_gap_um=trace_gap,
                         rejected=[t for t in target if not t["accepted"]], checked=check["evaluated"],
                         cost=dict(seconds=seconds, **cost(wire, bpe))))
    return rows


def web_checks(request, final, exe, digest, bpe):
    """Keep the complete copper fixed. Change only the explicit minimum plane web."""
    import math
    from common_024 import read, run, sha
    from composition import cost
    import time

    board = request["board"]
    floor = read("library/hdi/index.json")["entries"][board["process"]]["min_line"]
    rows = []
    for value in range(floor, floor+4):
        deck = dict(board, rules=dict(board["rules"], plane_web_um=value))
        query = dict(op="check", board=deck, routes=final["routes"])
        wire = []
        start = time.perf_counter()
        verdict = run(query, exe=exe, strict=False, wire=wire)
        seconds = time.perf_counter()-start
        # Independently identify conflicting barrel pairs on real plane layers.
        conflicts = []
        holes = [(r["net"], v) for r in final["routes"] for v in r["vias"]]
        for i, (k, v) in enumerate(holes):
            for n, other in holes[:i]:
                distance = math.dist(v["at"], other["at"])
                if distance >= (v["anti"]+other["anti"])/2+value:
                    continue
                for layer, plane in board["planes"].items():
                    if k == n == plane:
                        continue
                    copper = (v["land" if plane == k else "anti"]+other["land" if plane == n else "anti"])/2
                    if distance < copper + value:
                        conflicts.append(dict(layer=layer, nets=[k, n], centers=[v["at"], other["at"]],
                                              gap_um=distance-copper))
        w.need(sha(exe) == digest and
               (verdict.get("code") == "E_HDI" and "via conflict" in verdict["error"] if conflicts else
                verdict["geometry_drc"] and verdict["open"] == final["open"] and not verdict["qualified"]),
               "plane web replay")
        rows.append(dict(web_um=value, revision=final["revision"], input=w.digest(query),
                         conflicts=conflicts, error=verdict.get("error"), cost=dict(seconds=seconds, **cost(wire, bpe))))
    return rows


def translated_swaps(request, final, exe, digest, bpe, root):
    """Exercise geometry and name dependence through ordinary explicit solves."""
    from common_024 import run, sha
    from composition import cost
    import time

    stage = final["diagnostic"]["rounds"][-1]
    kind = next(k for k in ("launch_chain", "plane_exchange", "relay", "fanout_exchange", "pair_pivot", "stitch_exchange", "access_windows", "escape_swaps") if k in stage)
    event = next(r for r in stage[kind] if r["accepted"])
    pitch = request["board"]["coupled"][0]["via_pitch_um"]
    if kind == "launch_chain":
        donor = next(s["members"][0] for s in event["sides"] if "transition" in s)
    elif kind == "plane_exchange":
        donor = event["shoulder"]["net"]
    elif kind == "relay":
        donor = event["shift"]
    elif kind in ("fanout_exchange", "stitch_exchange"):
        pin = event["surface" if kind == "fanout_exchange" else "pull"]
        donor = next(p["net"] for p in final["pins"] if p["id"] == pin)
    else:
        donor = event["peer"] if kind == "pair_pivot" else event["donor"]
    names = {k: k + "_wire" for k in (event["net"], donor)}
    original = {r["net"]: r for r in final["routes"]}
    rows = []
    for dx, dy, rename in ((pitch, -pitch, {}), (137, -83, {}), (0, 0, names)):
        def move(xy):
            return [xy[0] + dx, xy[1] + dy]

        query = deepcopy(request)
        for part in query["board"]["parts"]:
            part["at"] = move(part["at"])
            part["bind"] = {k: rename.get(v, v) for k, v in part["bind"].items()}
        wire = []
        start = time.perf_counter()
        sol = run(query, exe=exe, wire=wire)
        seconds = time.perf_counter()-start
        stats = w.inspect(sol)
        diag = sol["diagnostic"]
        w.need(sha(exe) == digest and sol["geometry_drc"] and not sol["qualified"] and not sol["measured"]
               and sol["key"] != final["key"] and sol["revision"] == w.digest([sol["key"], sol["routes"]])
               and sol["connected"] == final["connected"] and sol["open"] == final["open"] == stats["remaining"]
               and stats["connected_centers"] == len(sol["routes"]) and not stats["above"]
               and not stats["unevaluated"] and stats["evaluated"] == len(query["board"]["pairs"])
               and sum(diag["work"].values()) == sol["expanded"] <= query["board_limit"]
               and max(diag["work"].values()) <= query["board"]["budget"]
               and sol["pins"] == [dict(p, at=move(p["at"]), net=rename.get(p["net"], p["net"]))
                                   for p in final["pins"]], "translated solve")
        actual = {r["net"]: r for r in sol["routes"]}
        expected = {}
        for net, old in original.items():
            name = rename.get(net, net)
            expected[name] = dict(old, net=name, lines=[[move(a), move(z), l] for a, z, l in old["lines"]],
                                  vias=[dict(h, at=move(h["at"])) for h in old["vias"]])
        different = sorted(k for k in expected if expected[k] != actual.get(k))
        (choice,) = [r for r in diag["rounds"][-1][kind] if r["accepted"]]
        if kind == "launch_chain":
            planned = deepcopy(event)
            for side in planned["sides"]:
                side["launch"] = move(side["launch"])
                side["members"] = [rename.get(k, k) for k in side["members"]]
                if "transition" in side:
                    t = side["transition"]
                    t["via"] = move(t["via"])
                if "exchange" in side:
                    swap = side["exchange"]
                    swap["vias"] = list(map(move, swap["vias"]))
                    swap["nets"] = [rename.get(k, k) for k in swap["nets"]]
                if "overpass" in side:
                    side["overpass"][1:3] = list(map(move, side["overpass"][1:3]))
            lane = planned["channel"]
            lane["clearance"][:2] = list(map(move, lane["clearance"][:2]))
            for slide in lane["slides"]:
                slide[0] = rename.get(slide[0], slide[0])
        elif kind == "plane_exchange":
            planned = deepcopy(event)
            planned["shoulder"]["net"] = rename.get(donor, donor)
            planned["rail"][1:3] = list(map(move, event["rail"][1:3]))
            for key in ("shoulder", "passage"):
                planned[key]["ends"] = list(map(move, event[key]["ends"]))
            planned["transfer"]["sites"] = list(map(move, event["transfer"]["sites"]))
            for candidate in planned["sites"]:
                candidate["site"] = move(candidate["site"])
        elif kind == "relay":
            planned = deepcopy(event)
            planned["shift"] = rename.get(donor, donor)
            planned["via"] = list(map(move, event["via"]))
            planned["bridge"][1] = move(event["bridge"][1])
            planned["detour"]["ends"] = list(map(move, event["detour"]["ends"]))
            planned["rail"][1:3] = list(map(move, event["rail"][1:3]))
        elif kind == "fanout_exchange":
            planned = deepcopy(event)
            for field in ("tap", "promoted", "return_bridge"):
                planned[field] = list(map(move, event[field]))
            if "bridge" in event:
                for field in ("old", "parallel"):
                    planned["bridge"][field] = list(map(move, event["bridge"][field]))
                planned["bridge"]["site"] = move(event["bridge"]["site"])
        elif kind == "pair_pivot":
            planned = deepcopy(event)
            for field in ("near", "exit"):
                planned[field] = list(map(move, event[field]))
            for field in ("old", "new"):
                planned["gate"][field] = move(event["gate"][field])
            planned["peer"] = rename.get(donor, donor)
        elif kind == "stitch_exchange":
            planned = deepcopy(event)
            for field in ("entry", "far"):
                planned[field] = move(event[field])
            planned["return"] = list(map(move, event["return"]))
            for old, name in rename.items():
                issue = planned["direct"]["issue"]
                if issue and issue.startswith(f"blocked {old} on L"):
                    planned["direct"]["issue"] = issue.replace(f"blocked {old} on L", f"blocked {name} on L", 1)
            for trial in planned["slides"]:
                a, z, level = trial["lane"]
                trial["lane"] = [move(a), move(z), level]
        elif kind == "access_windows":
            planned = deepcopy(event)
            for field in ("entry", "exit", "back"):
                planned[field] = move(planned[field])
            def shift(lines):
                return [[move(a), move(b), l] for a, b, l in lines]
            planned["launch"] = shift(event["launch"])
            planned["charges"] = {rename.get(n, n): cost for n, cost in planned["charges"].items()}
            for step in planned["attempts"]:
                step["escape"] = shift(step["escape"])
                step["site"] = move(step["site"])
                for hole in step.get("windows", []):
                    hole["site"] = move(hole["site"])
                    if "first" in hole:
                        hole["first"] = move(hole["first"])
        else:
            planned = dict(event, **{k: move(event[k]) for k in
                                      ("launch", "replacement", "exit", "shifted", "guide", "site")})
        for k in ("net", "donor"):
            if k in planned:
                planned[k] = rename.get(planned[k], planned[k])
        w.need(expected.keys() == actual.keys() and choice == planned
               and not set(different) & {choice["net"], rename.get(donor, donor)}
               and (dx % pitch or dy % pitch or not different), "translated swap")
        rows.append(dict(shift_um=[dx, dy], parts=len(query["board"]["parts"]), rename=rename,
                         request_sha256=w.digest(query), key=sol["key"], revision=sol["revision"],
                         changed_relative=different, accepted=choice, expanded=sol["expanded"],
                         geometry=w.layer_geometry(sol, root), opened=sol["open"], connected=sol["connected"],
                         return_risk=sol["return_risk"], checked=stats["evaluated"],
                         cost=dict(seconds=seconds, **cost(wire, bpe))))
    return rows


def control_layers(baseline, trial, exe, root=Path(".")):
    """Reuse explicit solve requests to isolate the role assignment from trace rules."""
    import time
    from common_024 import run, sha
    from composition import cost
    from hardware_037 import tokenizer

    data, old, _ = w.cold(baseline)
    other, new, _ = w.cold(trial)
    w.need(data == other, "layer input drift")
    original = old["design"]["request"]
    request = new["design"]["request"]
    board = request["board"]
    count = len(board["copper"])
    active = [level for level in range(2, count + 1) if str(level) not in board["planes"]]
    ordering = request == original
    if ordering:
        ranks = w.radius_by_net(old["design"]["solution"])
        w.need(ranks and not board["rules"].get("priority"), "ambiguous priority control")

        def explicit(priority):
            return dict(request, board=dict(board, rules=dict(board["rules"], priority=priority)))

        options = [
            ("equal", explicit(dict.fromkeys(ranks, 0))),
            ("radius", explicit(ranks)),
            ("restore", request),
        ]
    else:
        options = [("prior", original)]
        options += [(str(level), dict(request, bus_control_layer=level)) for level in active]
    bpe = tokenizer()
    digest = sha(exe)
    rows = {}
    for name, q in options:
        wire = []
        start = time.perf_counter()
        sol = run(q, exe=exe, wire=wire)
        seconds = time.perf_counter() - start
        diag = sol["diagnostic"]
        pairs = diag["length_pairs"]
        w.need(
            sha(exe) == digest
            and sol["expanded"] == sum(diag["work"].values()) <= q["board_limit"]
            and max(diag["work"].values()) <= board["budget"]
            and sol["geometry_drc"] is True,
            "layer sweep debit or geometry",
        )
        for record in ((new,) if ordering else (old, new)):
            if q == record["design"]["request"]:
                ref = record["design"]["solution"]
                w.need(
                    all(ref[k] == sol[k] for k in ("key", "revision", "expanded", "routes", "open")),
                    "explicit solve drift",
                )
        rows[name] = dict(
            control=q["bus_control_layer"],
            planes=q["board"]["planes"],
            key=sol["key"],
            revision=sol["revision"],
            strict=sol["connected"],
            physical=len(sol["routes"]),
            opened=sol["open"],
            expanded=sol["expanded"],
            checked=len(pairs),
            failed=sum(p["delta_um"] > p["max_um"] + 1e-8 for p in pairs),
            missing_required=diag["domains"]["open_counts_timing_planes_required_total"][2],
            risk=sol["return_risk"],
            seconds=seconds,
            **cost(wire, bpe),
        )
        if ordering:
            reference = old["design"]["solution"]
            base = reference["board"]
            target = q["board"]["rules"].get("priority", {})
            centers = w.inspect(sol)
            w.need(
                sol["board"] == dict(base, rules=dict(base["rules"], priority=target))
                and sol["pins"] == reference["pins"]
                and w.digest([sol["key"], sol["routes"]]) == sol["revision"]
                and centers["remaining"] == sol["open"]
                and centers["connected_centers"] == len(sol["routes"])
                and not centers["unevaluated"] and not centers["above"]
                and diag["domains"]["open_counts_timing_planes_required_total"][:3] == [0, 0, 0]
                and any("short_first_radius_um" in t for t in diag["rounds"]) == (name == "restore"),
                "ordering replay",
            )
            if name == "equal" and not any(
                "short_first_radius_um" in row for row in reference["diagnostic"]["rounds"]
            ):
                w.need(
                    all(sol[k] == reference[k] for k in ("routes", "expanded", "open", "diagnostic")),
                    "equal priority did not reproduce original search",
                )
            rows[name].update(
                priority=target, geometry=w.layer_geometry(sol, root),
                added=sorted(set(reference["open"]) - set(sol["open"])),
                lost=sorted(set(sol["open"]) - set(reference["open"])),
            )
    result = dict(
        engine=digest,
        trials=rows,
        scope="Separate explicit solves. No inherited electrical or fabrication results.",
    )
    if ordering:
        final = new["design"]["solution"]
        stage = final["diagnostic"]["rounds"][-1]
        if any(k in stage for k in ("launch_chain", "plane_exchange", "relay")):
            earlier = old["design"]["solution"]
            key = next(k for name, k in (("launch_chain", "chain_limits"), ("plane_exchange", "exchange_limits"),
                                        ("relay", "relay_limits")) if name in stage)
            result[key] = stitch_limits(request, earlier, final, exe, digest, bpe)
            result["partial"] = partial_fanout(request, earlier, final, exe, digest, bpe)
            result["translated"] = translated_swaps(request, final, exe, digest, bpe, root)
        elif "fanout_exchange" in stage:
            earlier = old["design"]["solution"]
            if "fanout_exchange" in earlier["diagnostic"]["rounds"][-1]:
                # The earlier design has the longer escape already. Reproduce the common
                # pre-exchange copper from the same request, without using a saved board.
                prior = final["diagnostic"]["rounds"][-2]["expanded"]
                wire = []
                start = time.perf_counter()
                prefix = run(dict(request, board_limit=prior), exe=exe, wire=wire)
                seconds = time.perf_counter()-start
                win, = [e for e in stage["fanout_exchange"] if e["accepted"]]
                w.need(sha(exe) == digest and prefix["expanded"] == prior and prefix["geometry_drc"]
                       and prefix["diagnostic"]["rounds"] == final["diagnostic"]["rounds"][:-1]
                       and prefix["open"] == sorted([*final["open"], win["net"]])
                       and prefix["diagnostic"]["work"] == {
                           k: v-stage["charges"].get(k, 0) for k, v in final["diagnostic"]["work"].items()}
                       and w.digest([prefix["key"], prefix["routes"]]) == prefix["revision"], "bridge rollback base")
                result["prefix"] = dict(limit=prior, revision=prefix["revision"], connected=prefix["connected"],
                                        cost=dict(seconds=seconds, **cost(wire, bpe)))
                result["partial_bridge"] = partial_fanout(request, earlier, final, exe, digest, bpe, cell=True)
                earlier = prefix
            result["fanout_limits"] = stitch_limits(request, earlier, final, exe, digest, bpe)
            result["partial"] = partial_fanout(request, earlier, final, exe, digest, bpe)
            result["translated"] = translated_swaps(request, final, exe, digest, bpe, root)
        elif "stitch_exchange" in stage or "pair_pivot" in stage:
            earlier = old["design"]["solution"]
            pivot = "pair_pivot" in stage
            result["return_limits"] = (pivot_return_limits(request, earlier, final, exe, digest, bpe) if pivot
                                       else return_limits(request, earlier, final, exe))
            result["pivot_limits" if pivot else "stitch_limits"] = stitch_limits(request, earlier, final, exe, digest, bpe)
            result["web"] = web_checks(request, final, exe, digest, bpe)
            result["rerouted"] = resolve_web(request, final, exe, digest, bpe)
            result["translated"] = translated_swaps(request, final, exe, digest, bpe, root)
        elif "access_windows" in final["diagnostic"]["rounds"][-1]:
            earlier = old["design"]["solution"]
            if any("unavailable_trunks" in row for row in final["diagnostic"]["rounds"]):
                ref = w.cold(root / "output/bus-study/guarded")[1]
                w.need("window" in w.compare(ref, old, root) and "retry" in w.compare(old, new, root),
                       "window rollback source")
                earlier = ref["design"]["solution"]
            result["window_limits"] = window_limits(request, earlier, final, exe, digest, bpe)
            result["web"] = web_checks(request, final, exe, digest, bpe)
            result["rerouted"] = resolve_web(request, final, exe, digest, bpe)
            result["translated"] = translated_swaps(request, final, exe, digest, bpe, root)
        if "escape_swaps" in final["diagnostic"]["rounds"][-1]:
            earlier = old["design"]["solution"]
            saved = 0
            if "escape_swaps" in earlier["diagnostic"]["rounds"][-1]:
                # Verify both transitions before reusing the pre-swap copper
                # as the abort reference on a cheaper search prefix.
                ref = w.cold(root / "output/bus-study/taplink")[1]
                w.need("swap" in w.compare(ref, old, root), "rollback input")
                saved = w.compare(old, new, root)["enclosure"]["saved"]
                earlier = ref["design"]["solution"]
            result["swap_limits"] = swap_limits(request, earlier, final, exe, digest, bpe, saved=saved)
            result["translated"] = translated_swaps(request, final, exe, digest, bpe, root)
        if "rail_links" in final["diagnostic"]["rounds"][-1]:
            result["link_limits"] = link_limits(request, old["design"]["solution"], final, exe, digest, bpe)
        if "supply_junctions" in final["diagnostic"]["rounds"][-1]:
            result["junction_limits"] = junction_limits(request, old["design"]["solution"], final, exe, digest, bpe)
        if any(t.get("protected") for t in final["diagnostic"]["rounds"][-1].get("plane_branches", [])):
            result["plane_limits"] = branch_limits(request, old["design"]["solution"], final, exe, digest, root, bpe)
        if "relaunch" in final["diagnostic"]["rounds"][-2]:
            # Probe adjacent limits. A one-layer grid keeps two thirds of
            # its residual budget for other searches, so we ask for three
            # units per popped grid state. Both are actual cold solve calls.
            rounds = final["diagnostic"]["rounds"]
            stage = rounds[-2]
            event = stage["relaunch"][-1]
            key = event["net"]
            states = event["work"] - event["shared_probes"] - sum(x["work"] for x in event["legs"])
            boundary = stage["expanded"] + 2 * states
            w.need(event["accepted"] and states > 0 and boundary < final["expanded"], "relaunch cutoff")
            caps = []
            for shift, target in ((-1, old["design"]["solution"]), (0, final)):
                cap = boundary + shift
                wire = []
                start = time.perf_counter()
                probe = run(dict(request, board_limit=cap), exe=exe, wire=wire)
                seconds = time.perf_counter() - start
                diag = probe["diagnostic"]
                history = diag["rounds"]
                changed = dict(event, work=event["work"] + shift, accepted=shift == 0,
                               length_um=event["length_um"] if not shift else None)
                expected = dict(stage, expanded=stage["expanded"] + shift, cost=stage["cost"] + shift,
                                relaunch=stage["relaunch"][:-1] + [changed])
                tail = history[-1]
                w.need(
                    sha(exe) == digest and history[:-2] == rounds[:-2] and history[-2] == expected
                    and probe["expanded"] == cap == sum(diag["work"].values())
                    and max(diag["work"].values()) <= board["budget"]
                    and diag["work"][key] == changed["prior"] + changed["work"]
                    and tail["expanded"] == cap == expected["expanded"] + tail["cost"]
                    and tail["cost"] == sum(x["expanded"] for x in tail["direct_access"])
                    and not any(x["connected"] for x in tail["direct_access"])
                    and all(probe[k] == target[k] for k in ("board", "pins", "key", "routes", "revision",
                                                             "open", "connected", "geometry_drc", "coupled"))
                    and w.inspect(probe)["remaining"] == target["open"],
                    "relaunch rollback",
                )
                caps.append(dict(limit=cap, accepted=not shift, grid_states=states + shift,
                                 revision=probe["revision"], connected=probe["connected"],
                                 prefix_sha256=w.digest(history[:-2]), cost=dict(seconds=seconds, **cost(wire, bpe))))
            result["relaunch"] = dict(net=key, trials=caps)
        tail = final["diagnostic"]["rounds"][-1]
        if tail.get("transfer") and tail["cost"] and not any(t["accepted"] for t in tail["transfer"]):
            cap = final["expanded"] - tail["cost"]
            wire = []
            start = time.perf_counter()
            clipped = run(dict(request, board_limit=cap), exe=exe, wire=wire)
            seconds = time.perf_counter() - start
            w.need(sha(exe) == digest and clipped["expanded"] == cap, "transfer cap")
            proof = recovery_budget(final, clipped)
            errors = {}
            changed = deepcopy(final)
            entries = changed["diagnostic"]["rounds"][-1]["transfer"]
            charges = next(t["charges"] for t in entries if t["charges"])
            a = next(iter(charges))
            b = next(k for k in final["diagnostic"]["work"] if k != a)
            charges[b] = charges.get(b, 0) + 1
            if charges[a] == 1:
                del charges[a]
            else:
                charges[a] -= 1
            reject("shift_charge", "transfer checkpoint", lambda: recovery_budget(changed, clipped), errors)
            hidden = deepcopy(clipped)
            hidden["diagnostic"]["rounds"][-1]["augment"].pop()
            reject("hide_trial", "transfer checkpoint", lambda: recovery_budget(final, hidden), errors)
            result["recovery"] = dict(
                ledger=proof, rejected=errors, board_limit=cap, revision=clipped["revision"],
                seconds=seconds, **cost(wire, bpe),
            )
    return result


def replay_board_edits(baseline, template, exe):
    """Carry a prior single-field matrix forward on the same declared board."""
    from common_024 import run, sha, read
    from composition import cost
    from hardware_037 import tokenizer
    import time

    _, seed, meta = w.cold(baseline)
    old = read(template)
    request = seed["design"]["request"]
    digest = sha(exe)
    bpe = tokenizer()
    w.need(old["engine"] == meta["engine"] and old["rows"], "control source")
    rows = []
    for prior in old["rows"]:
        edit = prior["board_edit"]
        w.need(len(edit) == 1 and edit.keys() <= request["board"].keys(), "single board edit")
        query = dict(request, board=dict(request["board"], **edit))
        wire = []
        start = time.perf_counter()
        sol = run(query, exe=exe, wire=wire)
        seconds = time.perf_counter() - start
        data = sol["diagnostic"]
        pairs = data["length_pairs"]
        before = prior["after"]
        check = w.inspect(sol)
        w.need(sol["key"] == before["key"] and sol["geometry_drc"] and sha(exe) == digest
               and sol["expanded"] == sum(data["work"].values()) <= request["board_limit"]
               and max(data["work"].values()) <= request["board"]["budget"]
               and sol["revision"] == w.digest([sol["key"], sol["routes"]])
               and check["remaining"] == sol["open"]
               and len(check["above"]) == sum(p["delta_um"] > p["max_um"]+1e-8 for p in pairs)
               and check["evaluated"] == len(pairs), "control verification")
        after = dict(key=sol["key"], revision=sol["revision"], connected=sol["connected"],
                     opened=sol["open"], status=data["domains"]["open_counts_timing_planes_required_total"],
                     checked=len(pairs), failed=len(check["above"]), risk=sol["return_risk"],
                     expanded=sol["expanded"])
        rows.append(dict(board_edit=edit,
                         auto=any("short_first_radius_um" in r for r in data["rounds"]),
                         deferred=any("deferred_direct" in r for r in data["rounds"]),
                         before=before, after=after, added=sorted(set(before["opened"])-set(after["opened"])),
                         lost=sorted(set(after["opened"])-set(before["opened"])),
                         cost=dict(seconds=seconds, **cost(wire, bpe))))
    return dict(engine=digest, reference=old["engine"], template=sha(template),
                base_request=w.digest(request), rows=rows, scope=old["scope"])


def compact_cost(older, newer, first, second, root):
    """Use the archived compact input and compare two local engines in symmetric order."""
    from common_024 import read, sha
    from cold_052 import cold

    cases = ((older, first), (newer, second))
    inputs = [(case/"input.json").read_bytes() for case, _ in cases]
    w.need(inputs[0] == inputs[1] and not json.loads(inputs[0]).get("detail"), "compact input")
    rows = []
    for j, i in enumerate((0, 1, 1, 0)):
        src, exe = cases[i]
        folder = root/str(j)
        cold(exe, json.loads(inputs[i]), folder)
        raw, reply, _ = w.cold(folder)
        expected = read(src/"stdout.json")
        expected["elapsed_us"] = reply["elapsed_us"]
        cost = read(folder/"cost.json")
        w.need(raw == inputs[i] and cost["engine"] == sha(exe) and reply == expected
               and cost["within_budget"] and not (folder/"package").exists(), "compact control")
        rows.append(dict(engine_case=src.name.removesuffix("-compact"), **cost))
    return dict(order=[r["engine_case"] for r in rows], trials=rows,
                scope="Symmetric serial cold launches. Only elapsed_us may vary within each build. "
                      "No inference about steady-state speed.")


def package_evidence(template, output, engine, bill, *, readback=False):
    """Bind delivery and optional independent checks to the declared stack and the same revision."""
    from common_024 import read, sha

    original = template.parent/"package"
    receipt = output/"receipt.json"
    w.need(sha(receipt) == sha(original/"receipt.json"), "package receipt")
    index = read(receipt)
    files = index["entries"]
    w.need(files and all(sha(output/name) == value == sha(original/name) for name, value in files.items()),
           "package mismatch")
    result = dict(input=template.as_posix(), input_sha256=sha(template), engine=engine,
                  receipt_sha256=sha(receipt), entries_verified=len(files), all_identical=True, cost=bill)
    if readback:
        from composition import audit
        wire = read(template)["brief"]
        live = read(output/"design.json")
        stack = live["board"]["copper"]
        cam_layers = {name for name in files if name.startswith("cam/L") and name.endswith(".gbr")}
        w.need(wire == index["execution"]["brief"] and wire["layers"] == len(stack)
               and wire.get("copper_um", stack) == stack
               and cam_layers == {f"cam/L{i+1}.gbr" for i in range(len(stack))}, "package stack")
        proof = audit(output)
        w.need(proof["revision"] == index["revision"] and not live["open"]
               and proof["artwork"]["nets"] == len(live["routes"]), "package readback")
        result.update(layers=len(stack), copper_um=stack, parts=len(live["board"]["parts"]),
                      nets=len(live["routes"]), revision=index["revision"], independent=proof)
    return result


def compare_package(template, exe, output, *, readback=False):
    """Regenerate a separate hardware project and compare the receipt and all listed files."""
    from common_024 import read, sha
    from hardware_037 import call, tokenizer
    from composition import cost

    engine = sha(exe)
    wire = []
    w.need(not output.exists(), "package output exists")
    reply, bill = call(exe, read(template), output, wire=wire)
    w.need(sha(exe) == engine and reply["written"], "package generation")
    return package_evidence(template, output, engine, {**bill, **cost(wire, tokenizer())}, readback=readback)


def verify_runs(directory, repeat, compact):
    """Bind the two cold runs and the compact reply to one frozen executable."""
    from peer_061 import blocked_record

    first_request, first, cold_meta = w.cold(directory)
    query = json.loads(first_request)
    budget = query["common"]["budget"]
    limit = budget["time_s"] * 1_000_000
    projection = blocked_record(first, detail=True, project_lists=True, max_us=limit)
    costs = {}
    for label, path in (("initial", directory), ("repeat", repeat), ("compact", compact)):
        data, reply, meta = w.cold(path)
        detail = label != "compact"
        expected = query.copy()
        if not detail:
            w.need(expected.pop("detail") is True, "detail flag")
        w.need(
            meta["engine"] == cold_meta["engine"]
            and json.loads(data) == expected
            and (not detail or first_request == data)
            and not (path / "package").exists(),
            "frozen cold run",
        )
        record = blocked_record(
            reply, detail=detail, max_us=limit, project_lists=True, prior=first if detail else None
        )
        w.need(projection == record, "compact projection")
        cost = json.loads((path / "cost.json").read_bytes())
        w.need(
            cost["budget"] == budget
            and cost["seconds"] <= budget["time_s"]
            and cost["peak_bytes"] <= budget["rss_mib"] * 1048576
            and 0 < len(cost["affinity"]) <= budget["logical_cpus"]
            and cost["request_bytes"] == len(data)
            and cost["reply_bytes"] == (path / "stdout.json").stat().st_size,
            "cold measurement",
        )
        costs[label] = cost
    return dict(projection, costs=costs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("trial", type=Path)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--prefix-sha256", help="trusted earlier stage checkpoint")
    parser.add_argument("--repeat", type=Path)
    parser.add_argument("--compact", type=Path)
    parser.add_argument(
        "--sweep", type=Path, help="also replay explicit layer or priority controls with this executable"
    )
    parser.add_argument("--return-edit", action="store_true", help="verify tightened common-return rules")
    q = parser.parse_args()
    if bool(q.repeat) != bool(q.compact):
        parser.error("supply both --repeat and --compact")
    if q.return_edit and q.prefix_sha256:
        parser.error("a return edit cannot also specify a face checkpoint")
    report = (verify_joint(q.baseline, q.trial, q.root) if q.return_edit else
              verify(q.baseline, q.trial, q.root, prefix_sha256=q.prefix_sha256))
    if q.repeat:
        report["cold"] = verify_runs(q.trial, q.repeat, q.compact)
    if q.sweep:
        sweep = joint_sweep if q.return_edit else control_layers
        report["control_trials"] = sweep(q.baseline, q.trial, q.sweep, q.root)
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
