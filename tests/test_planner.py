"""规划器与配置校验的单元测试（仅标准库，可直接 python3 运行）。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.planner import (  # noqa: E402
    ConfigError,
    STRATEGY_EARLY,
    STRATEGY_LOW_FOLLOW,
    plan_schedule,
    validate_config,
    validate_schedule_invariants,
)

CHAIN = {
    "beat_limit": 6,
    "strategy": "early",
    "grid": {"cols": 5, "rows": 3},
    "dancers": [
        {"id": "d1", "name": "甲", "route": [[0, 1], [1, 1]]},
        {"id": "d2", "name": "乙", "route": [[1, 1], [2, 1]]},
        {"id": "d3", "name": "丙", "route": [[2, 1], [3, 1]]},
        {"id": "d4", "name": "丁", "route": [[3, 1], [4, 1]]},
    ],
}

SQUARE = {
    "beat_limit": 4,
    "strategy": "early",
    "grid": {"cols": 5, "rows": 5},
    "dancers": [
        {"id": "d1", "name": "甲", "route": [[0, 0], [1, 0], [1, 1]]},
        {"id": "d2", "name": "乙", "route": [[3, 0], [2, 0], [2, 1]]},
        {"id": "d3", "name": "丙", "route": [[0, 3], [0, 2], [1, 2]]},
        {"id": "d4", "name": "丁", "route": [[3, 3], [3, 2], [2, 2]]},
    ],
}

SWAP = {
    "beat_limit": 4,
    "strategy": "early",
    "grid": {"cols": 2, "rows": 1},
    "dancers": [
        {"id": "d1", "name": "甲", "route": [[0, 0], [1, 0]]},
        {"id": "d2", "name": "乙", "route": [[1, 0], [0, 0]]},
    ],
}


def routes_of(cfg):
    return {d["id"]: [tuple(p) for p in d["route"]] for d in cfg["dancers"]}


def ids_of(cfg):
    return [d["id"] for d in cfg["dancers"]]


class ValidationTests(unittest.TestCase):
    def test_valid_chain(self):
        cfg = validate_config(CHAIN)
        self.assertEqual(len(cfg["dancers"]), 4)
        self.assertEqual(cfg["beat_limit"], 6)

    def test_too_many_dancers(self):
        raw = dict(CHAIN)
        raw["dancers"] = [
            {"id": f"d{i}", "name": str(i), "route": [[0, 0], [1, 0]]}
            for i in range(6)
        ]
        with self.assertRaises(ConfigError) as cm:
            validate_config(raw)
        self.assertTrue(any("1–5" in m for m in cm.exception.messages))

    def test_too_many_segments(self):
        raw = {
            "beat_limit": 10, "grid": {"cols": 10, "rows": 1},
            "dancers": [{"id": "d1", "route": [[i, 0] for i in range(7)]}],  # 6 段
        }
        with self.assertRaises(ConfigError) as cm:
            validate_config(raw)
        self.assertTrue(any("至多 5 段" in m for m in cm.exception.messages))

    def test_non_adjacent_segment(self):
        raw = {
            "beat_limit": 10, "grid": {"cols": 5, "rows": 5},
            "dancers": [{"id": "d1", "route": [[0, 0], [2, 0]]}],
        }
        with self.assertRaises(ConfigError) as cm:
            validate_config(raw)
        self.assertTrue(any("相邻" in m for m in cm.exception.messages))

    def test_out_of_grid(self):
        raw = {
            "beat_limit": 10, "grid": {"cols": 2, "rows": 2},
            "dancers": [{"id": "d1", "route": [[0, 0], [1, 0], [2, 0]]}],
        }
        with self.assertRaises(ConfigError):
            validate_config(raw)

    def test_bad_beat_limit(self):
        raw = dict(CHAIN, beat_limit=0)
        with self.assertRaises(ConfigError) as cm:
            validate_config(raw)
        self.assertTrue(any("限拍" in m for m in cm.exception.messages))

    def test_accepts_single_point_route(self):
        cfg = validate_config({
            "beat_limit": 3, "grid": {"cols": 3, "rows": 3},
            "dancers": [{"id": "d1", "route": [[1, 1]]}],
        })
        sched = plan_schedule(routes_of(cfg), ids_of(cfg), {"d1": 0}, 3, STRATEGY_EARLY)
        self.assertIsNotNone(sched)
        self.assertEqual(sched.length, 0)


class ChainTests(unittest.TestCase):
    def test_early_one_beat_with_three_follows(self):
        cfg = validate_config(CHAIN)
        routes, ids = routes_of(cfg), ids_of(cfg)
        sched = plan_schedule(routes, ids, {d: 0 for d in ids}, 6, STRATEGY_EARLY)
        self.assertIsNotNone(sched)
        self.assertEqual(sched.length, 1)
        self.assertEqual(sched.follow_total, 3)
        beat = sched.beats[0]
        self.assertEqual(set(beat.moves), set(ids))
        self.assertEqual(beat.follow_dancers, ["d1", "d2", "d3"])
        self.assertTrue(beat.moves["d1"].depends_on == ["d2"])
        self.assertTrue(beat.moves["d3"].depends_on == ["d4"])
        problems = validate_schedule_invariants(sched, routes, ids, {d: 0 for d in ids})
        self.assertEqual(problems, [])

    def test_low_follow_uses_four_beats_zero_follow(self):
        cfg = validate_config(CHAIN)
        routes, ids = routes_of(cfg), ids_of(cfg)
        sched = plan_schedule(routes, ids, {d: 0 for d in ids}, 6, STRATEGY_LOW_FOLLOW)
        self.assertIsNotNone(sched)
        self.assertEqual(sched.follow_total, 0)
        self.assertEqual(sched.length, 4)
        # 零跟步的顺序必须从链尾 d4 开始逐格腾位
        order = [next(iter(b.moves)) for b in sched.beats]
        self.assertEqual(order, ["d4", "d3", "d2", "d1"])
        problems = validate_schedule_invariants(sched, routes, ids, {d: 0 for d in ids})
        self.assertEqual(problems, [])

    def test_low_follow_forced_into_chain_with_horizon_one(self):
        cfg = validate_config(CHAIN)
        routes, ids = routes_of(cfg), ids_of(cfg)
        sched = plan_schedule(routes, ids, {d: 0 for d in ids}, 1, STRATEGY_LOW_FOLLOW)
        self.assertIsNotNone(sched)
        self.assertEqual(sched.length, 1)
        self.assertEqual(sched.follow_total, 3)


class DeadlockAndSquareTests(unittest.TestCase):
    def test_head_on_swap_is_unsolvable(self):
        cfg = validate_config(SWAP)
        routes, ids = routes_of(cfg), ids_of(cfg)
        for strategy in (STRATEGY_EARLY, STRATEGY_LOW_FOLLOW):
            self.assertIsNone(
                plan_schedule(routes, ids, {d: 0 for d in ids}, 10, strategy),
                f"swap 路线在 {strategy} 下不应有解",
            )

    def test_square_two_beats_clean(self):
        cfg = validate_config(SQUARE)
        routes, ids = routes_of(cfg), ids_of(cfg)
        sched = plan_schedule(routes, ids, {d: 0 for d in ids}, 4, STRATEGY_EARLY)
        self.assertIsNotNone(sched)
        self.assertEqual(sched.length, 2)
        self.assertEqual(sched.follow_total, 0)
        problems = validate_schedule_invariants(sched, routes, ids, {d: 0 for d in ids})
        self.assertEqual(problems, [])
        # 最终站在中央 2x2
        final = sched.beats[-1].positions_after
        self.assertEqual({tuple(final[d]) for d in ids},
                         {(1, 1), (2, 1), (1, 2), (2, 2)})

    def test_horizon_too_small_returns_none(self):
        cfg = validate_config(SQUARE)
        routes, ids = routes_of(cfg), ids_of(cfg)
        self.assertIsNone(plan_schedule(routes, ids, {d: 0 for d in ids}, 1, STRATEGY_EARLY))


class OptimalityAndInvariantFuzzTests(unittest.TestCase):
    def _independent_shortest(self, routes, ids, start, horizon):
        """独立 BFS：返回最短可行拍数（不看跟步），用于交叉验证 early。"""
        goal = tuple(len(routes[d]) - 1 for d in ids)
        p0 = tuple(start[d] for d in ids)
        if p0 == goal:
            return 0
        from app.planner import _enumerate_transitions
        seen = {p0}
        frontier = {p0}
        for depth in range(1, horizon + 1):
            nxt = set()
            for state in frontier:
                for new_state, _beat, _fadd in _enumerate_transitions(routes, ids, state):
                    if new_state == goal:
                        return depth
                    if new_state not in seen:
                        seen.add(new_state)
                        nxt.add(new_state)
            frontier = nxt
            if not frontier:
                break
        return None

    def test_early_length_matches_independent_bfs(self):
        import random
        rng = random.Random(20261208)
        for case in range(40):
            n = rng.randint(1, 5)
            ids = [f"d{i}" for i in range(n)]
            routes = {}
            cols = rows = 6
            for d in ids:
                x, y = rng.randrange(cols), rng.randrange(rows)
                route = [(x, y)]
                for _ in range(rng.randint(0, 5)):
                    x, y = route[-1]
                    candidates = [(x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)]
                    candidates = [c for c in candidates if 0 <= c[0] < cols and 0 <= c[1] < rows]
                    nx, ny = rng.choice(candidates)
                    route.append((nx, ny))
                routes[d] = route
            start = {d: 0 for d in ids}
            sched = plan_schedule(routes, ids, start, 30, STRATEGY_EARLY)
            bfs_len = self._independent_shortest(routes, ids, start, 30)
            if bfs_len is None:
                self.assertIsNone(sched, f"case {case}: BFS 无解但规划器给了解")
            else:
                self.assertIsNotNone(sched, f"case {case}: BFS 有解 {bfs_len} 但规划器无解")
                self.assertEqual(sched.length, bfs_len, f"case {case}: 拍数非最优")
                problems = validate_schedule_invariants(sched, routes, ids, start)
                self.assertEqual(problems, [], f"case {case}: {problems}")
                # low_follow 也必须满足全部硬约束
                low = plan_schedule(routes, ids, start, 30, STRATEGY_LOW_FOLLOW)
                if low is not None:
                    self.assertEqual(validate_schedule_invariants(low, routes, ids, start), [])
                    self.assertLessEqual(low.follow_total, sched.follow_total + 99)


if __name__ == "__main__":
    unittest.main(verbosity=2)
