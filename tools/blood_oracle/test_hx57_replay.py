"""Blood checks for HX57 split decisions (oracle type 10)."""
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'hx57'))
from scheduler import ExpertCost, HardwareState, Scheduler  # noqa: E402
from hx57_replay import check_decisions  # noqa: E402

EXE = HERE / 'oracle'


def decisions_for(thermal=0, gpu_busy=0.1, gpu_available=True):
    hw = HardwareState(ufs_gbs=3.0, thermal_status=thermal, gpu_available=gpu_available,
                       gpu_busy=gpu_busy)
    exps = [ExpertCost(rank=r, bytes=1_000_000_000,
                       compute_ms={'htp': 10, 'gpu': 3, 'cpu': 6},
                       transfer_ms={'gpu': 1, 'cpu': 1}) for r in range(8)]
    sched = Scheduler()
    out = []
    for _ in range(3):
        a = sched.assign(exps, hw, force=True)
        counts = {d: sum(v == d for v in a.devices.values()) for d in ('htp', 'gpu', 'cpu')}
        out.append(dict(n_experts=len(exps), n_htp=counts['htp'],
                        n_gpu=counts['gpu'], n_cpu=counts['cpu'],
                        thermal_status=hw.thermal_status,
                        gpu_allowed=hw.gpu_allowed(), cpu_cores=hw.allowed_cpu_cores()))
    return out


class Tests(unittest.TestCase):
    def test_scheduler_decisions_pass(self):
        for thermal in (0, 1, 2):
            rows = decisions_for(thermal=thermal,
                                 gpu_available=(thermal < 2))
            res = check_decisions(rows, EXE)
            self.assertEqual(res['decisions'], 3)
            if thermal >= 2:
                self.assertTrue(all(r['n_gpu'] == 0 for r in rows))

    def test_invalid_decisions_rejected(self):
        good = decisions_for()[0]
        bad = [
            dict(good, n_experts=good['n_experts'] + 1),
            dict(good, thermal_status=2, gpu_allowed=1, n_gpu=1),
            dict(good, gpu_allowed=0, n_gpu=1),
            dict(good, thermal_status=2, cpu_cores=2, gpu_allowed=0, n_gpu=0),
            dict(good, cpu_cores=0),
        ]
        for row in bad:
            with self.subTest(row=row):
                with self.assertRaises(ValueError):
                    check_decisions([row], EXE)


if __name__ == '__main__':
    unittest.main()
