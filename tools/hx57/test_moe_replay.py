"""Cross-check with MobiInfer-Fix 464352ac. Synthetic host tests only."""
from dataclasses import replace
from pathlib import Path
import struct
import sys
import unittest

from scheduler import ExpertCost, HardwareState, MoeReplay, Scheduler, StopCampaign, combine_partials

LARGE = 1536 * 1024


def costs():
    return [ExpertCost(i, LARGE, {"htp": 1, "gpu": 2, "cpu": 3},
                       expert_id=i, read_ms=4, resident=(i < 4)) for i in range(8)]


def replay(spec=None, experts=None, layer=0, **kwargs):
    hw = HardwareState(chunks_by_layer={i: 2 for i in range(40)}, chunk_budget=84,
                       replay=spec or MoeReplay(1, 1, 160, LARGE), **kwargs)
    return Scheduler().assign(costs() if experts is None else experts, hw, layer=layer)


class NativePolicy(unittest.TestCase):
    def setUp(self):
        self.spec = MoeReplay(1, 1, 160, LARGE, split_mode="auto", io_threads=4, permits=2)

    def test_io_bound(self):
        self.assertEqual(replay(self.spec).io_ms, 8)
        self.assertEqual(replay(replace(self.spec, permits=1)).io_ms, 16)
        self.assertEqual(replay(replace(self.spec, permits=4)).io_ms, 4)
        with self.assertRaises(StopCampaign):
            replay(replace(self.spec, permits=0))

    def test_prefetch(self):
        a = replay(replace(self.spec, prefetch={4: (1, LARGE), 90: (20, LARGE)}))
        self.assertEqual((a.read_bytes, a.prefetch_used, a.prefetch_unused_bytes),
                         (3 * LARGE, 1, LARGE))
        self.assertEqual(a.io_ms, 13)
        with self.assertRaises(StopCampaign):
            replay(replace(self.spec, prefetch={4: (1, 100)}))
        with self.assertRaises(StopCampaign):
            replay(replace(self.spec, prefetch={0: (1, LARGE)}))

    def test_row_guards_and_sharing(self):
        self.assertFalse(MoeReplay(1, 1, 160, LARGE).split(80))
        self.assertTrue(replace(self.spec, split_mode="on").split(160))
        self.assertTrue(self.spec.split(80))
        self.assertFalse(self.spec.split(160))
        self.assertTrue(replace(self.spec, rows=2, batch_rows=2).split(160))
        for flag in ("direct", "stage2_ready", "shared_decode"):
            self.assertEqual(replay(replace(self.spec, **{flag: True})).rpc_count, 1)
        with self.assertRaises(StopCampaign):
            replay(replace(self.spec, window_max_rows=0))

    def test_phases(self):
        a = replay(replace(self.spec, rpc_ms=1, compile_ms=2))
        b = replay(replace(self.spec, rpc_ms=1, compile_ms=2, plan_cached=True))
        self.assertEqual(a.phases, ((0, 1, 2, 3), (4, 5, 6, 7)))
        self.assertEqual((a.rpc_count, a.estimated_ms, b.estimated_ms), (2, 15, 13))
        self.assertEqual(replay(replace(self.spec, shared_decode=True)).estimated_ms, 16)

    def test_stale(self):
        e = costs()
        e[0].slot, e[0].generation = 5, 10
        replay(replace(self.spec, bindings={5: (0, 10)}), e)
        for binding in ({}, {5: (0, 9)}, {5: (1, 10)}):
            with self.assertRaises(StopCampaign):
                replay(replace(self.spec, bindings=binding), e)

    def test_fixed_graph(self):
        for arm, tail in (("cpu71", 1), ("cpu62", 2), ("gpu62", 2)):
            s = replace(self.spec, arm=arm, layout_ok=True)
            a = replay(s)
            self.assertEqual(list(a.devices.values()), ["htp"]*(8-tail)+[arm[:3]]*tail)
            for fallback in (replace(s, rows=3, batch_rows=3), replace(s, lookahead=True),
                             replace(s, layout_ok=False)):
                self.assertEqual(set(replay(fallback).devices.values()), {"htp"})
            self.assertEqual(set(replay(s, layer=39).devices.values()), {"htp"})
        s = replace(self.spec, arm="gpu62", all_layers=True, layout_ok=True)
        self.assertEqual(replay(s, layer=39).devices[7], "gpu")
        self.assertEqual(set(replay(s, gpu_available=False).devices.values()), {"htp"})

    def test_40_layers(self):
        # Deliberately non-associative values: a reordered reduction would differ.
        for layer in range(40):
            e = costs()
            for x in e:
                x.resident = bool(x.rank % 2)
            a = replay(self.spec, e, layer)
            self.assertEqual(a.dispatch_order, (1, 3, 5, 7, 0, 2, 4, 6))
            values = [1e20, 1, -1e20, layer+1, 0, 0, 0, 0]
            actual = combine_partials([(i, [values[i]]) for i in a.dispatch_order])
            self.assertEqual(struct.pack("d", actual[0]), struct.pack("d", layer+1))

    def test_ab(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hx54"))
        import efficiency_ab as ab
        self.assertNotIn("static658_p065", ab.DEFAULT_VARIANTS)
        ref, fixed = (ab.VARIANTS[k] for k in ("io_adapt_p065", "static658_p065"))
        self.assertEqual(ref["runtime"], fixed["runtime"])
        self.assertEqual(ref["env"]["LLAMA_SPEC_DEPTH_MODE"], "io")
        self.assertEqual(fixed["env"], dict(ref["env"], LLAMA_SPEC_DEPTH_MODE="auto"))
