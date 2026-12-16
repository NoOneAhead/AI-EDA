"""The in-memory report must equal the JSON object a cold gate sees."""

import json
import unittest

from channel_gate_059 import transitions
from common_024 import enc


class ChannelTransitionTests(unittest.TestCase):
    def test_reconnected_and_ambiguous_are_json_arrays(self):
        a, z = [0, 0], [200, 0]
        q = dict(
            board=dict(parts=[dict(id="A", bind={"1": "P"})], line=160),
            routes=[dict(net="P", lines=[[a, z, 1], [z, a, 1]], vias=[])],
            conditions=dict(watts={"A.1": 0.1}),
            detail=True,
        )
        missing = ["P", 1, 0]
        ambiguous = ["P", 1, 1]
        one = dict(net="P", layer=1, segment=0, width_um=160, anchors=[a, z])

        def state(head, known, unknown):
            return dict(
                segments=2,
                same_component=2 - len(known) - len(unknown),
                separated=len(known),
                ambiguous_or_void=len(unknown),
                first_separations=head,
                stroke_indices=dict(
                    order=["net", "layer", "segment"],
                    separated=known,
                    ambiguous_or_void=unknown,
                    truncated=False,
                ),
            )

        before = state([one], [missing], [ambiguous])
        after = state([], [], [])
        for left, right in ((before, after), (after, before), (before, before)):
            report = transitions(q, left, right)
            self.assertEqual(report, json.loads(enc(report)))
        self.assertEqual(transitions(q, before, after)["separated_to_same"], [missing])
        self.assertEqual(
            transitions(q, after, before)["same_to_ambiguous"], [ambiguous]
        )
        with self.assertRaises(ValueError):
            transitions(q, state([one], [missing], [missing]), after)
