"""Flask HTTP / 会话状态机的端到端测试。

运行（需要 Flask）：
    PYTHONPATH=/tmp/pylibs:/workspace python3 tests/test_api.py
或：
    PYTHONPATH=/tmp/pylibs:/workspace python3 -m unittest tests.test_api
"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.server import app  # noqa: E402

CHAIN_CFG = {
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

SQUARE_CFG = {
    "beat_limit": 2,
    "strategy": "early",
    "grid": {"cols": 5, "rows": 5},
    "dancers": [
        {"id": "d1", "name": "甲", "route": [[0, 0], [1, 0], [1, 1]]},
        {"id": "d2", "name": "乙", "route": [[3, 0], [2, 0], [2, 1]]},
        {"id": "d3", "name": "丙", "route": [[0, 3], [0, 2], [1, 2]]},
        {"id": "d4", "name": "丁", "route": [[3, 3], [3, 2], [2, 2]]},
    ],
}

SWAP_CFG = {
    "beat_limit": 4,
    "strategy": "early",
    "grid": {"cols": 2, "rows": 1},
    "dancers": [
        {"id": "d1", "name": "甲", "route": [[0, 0], [1, 0]]},
        {"id": "d2", "name": "乙", "route": [[1, 0], [0, 0]]},
    ],
}


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def post_json(self, path, payload):
        return self.client.post(path, data=json.dumps(payload),
                                content_type="application/json")

    def test_index_and_static(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("舞蹈换位排练台".encode(), r.data)
        with self.client.get("/static/js/app.js") as r2:
            self.assertEqual(r2.status_code, 200)
            self.assertIn(b"submitReport", r2.data)
        with self.client.get("/static/css/styles.css") as r3:
            self.assertEqual(r3.status_code, 200)
            self.assertIn(b"token", r3.data)
        r4 = self.client.get("/api/health")
        self.assertEqual(r4.status_code, 200)
        self.assertTrue(r4.get_json()["ok"])

    def _create_chain(self):
        r = self.post_json("/api/sessions", CHAIN_CFG)
        self.assertEqual(r.status_code, 201, r.data)
        s = r.get_json()
        self.assertEqual(s["status"], "running")
        self.assertEqual(s["beat"], 0)
        self.assertEqual(s["plan"]["length"], 1)
        self.assertEqual(s["plan"]["follow_total"], 3)
        beat = s["plan"]["beats"][0]
        self.assertEqual(beat["abs_no"], 1)
        self.assertEqual(set(beat["moves"]), {"d1", "d2", "d3", "d4"})
        self.assertEqual(beat["follow_dancers"], ["d1", "d2", "d3"])
        # 初始站位
        self.assertEqual(s["positions"]["d1"], [0, 1])
        self.assertEqual(s["positions"]["d4"], [3, 1])
        return s["session_id"]

    def test_create_chain_plan_shape(self):
        self._create_chain()

    def test_full_happy_path_and_idempotent_repost(self):
        sid = self._create_chain()
        body = {"report_id": "rep-1", "beat": 1,
                "arrived": ["d1", "d2", "d3", "d4"]}
        r = self.post_json(f"/api/sessions/{sid}/reports", body)
        self.assertEqual(r.status_code, 200, r.data)
        data = r.get_json()
        self.assertTrue(data["accepted"])
        self.assertFalse(data["rolled_back"])
        self.assertEqual(data["session"]["beat"], 1)
        self.assertEqual(data["session"]["status"], "completed")
        self.assertIsNone(data["session"]["plan"])
        self.assertEqual(len(data["session"]["history"]), 1)
        # 相同 report_id 重放：不推进
        r2 = self.post_json(f"/api/sessions/{sid}/reports", body)
        d2 = r2.get_json()
        self.assertTrue(d2["duplicate"])
        self.assertEqual(d2["session"]["beat"], 1)
        # 已记拍号重报（新 report_id）：同样不推进
        r3 = self.post_json(f"/api/sessions/{sid}/reports",
                            {"report_id": "rep-2", "beat": 1,
                             "arrived": ["d1", "d2", "d3", "d4"]})
        d3 = r3.get_json()
        self.assertTrue(d3["duplicate"])
        self.assertEqual(d3["session"]["beat"], 1)

    def test_explicit_collision_rollback_keeps_state(self):
        sid = self._create_chain()
        r = self.post_json(f"/api/sessions/{sid}/reports",
                           {"report_id": "col-1", "beat": 1, "collision": True,
                            "arrived": ["d1", "d2", "d3", "d4"]})
        data = r.get_json()
        self.assertEqual(r.status_code, 200)
        self.assertTrue(data["rolled_back"])
        self.assertEqual(data["reason"], "collision")
        s = data["session"]
        self.assertEqual(s["beat"], 0)
        self.assertEqual(s["positions"]["d1"], [0, 1])
        self.assertEqual(s["positions"]["d4"], [3, 1])
        self.assertEqual(s["plan"]["length"], 1)  # 拍表照旧
        self.assertEqual(len(s["events"]), 1)
        # 调整后有效回报仍可进行
        r2 = self.post_json(f"/api/sessions/{sid}/reports",
                             {"report_id": "ok-1", "beat": 1,
                              "arrived": ["d1", "d2", "d3", "d4"]})
        self.assertEqual(r2.get_json()["session"]["status"], "completed")

    def test_detected_collision_from_partial_arrival_rolls_back(self):
        sid = self._create_chain()
        # 丁没勾（留在 (3,1)），丙按表走到 (3,1) -> 同格
        r = self.post_json(f"/api/sessions/{sid}/reports",
                           {"report_id": "partial-col", "beat": 1,
                            "arrived": ["d1", "d2", "d3"]})
        data = r.get_json()
        self.assertTrue(data["rolled_back"], data)
        cells = {tuple(c["cell"]): c["dancers"] for c in data["clashes"]}
        self.assertIn((3, 1), cells)
        self.assertIn("d3", cells[(3, 1)])
        self.assertIn("d4", cells[(3, 1)])
        self.assertEqual(data["session"]["beat"], 0)

    def test_valid_partial_report_then_replan_and_complete(self):
        sid = self._create_chain()
        # 甲未勾：甲留在 (0,1)；乙丙丁按链移动，无冲突
        r = self.post_json(f"/api/sessions/{sid}/reports",
                           {"report_id": "partial-ok", "beat": 1,
                            "arrived": ["d2", "d3", "d4"]})
        data = r.get_json()
        self.assertTrue(data["accepted"], data)
        s = data["session"]
        self.assertEqual(s["beat"], 1)
        self.assertEqual(s["status"], "running")
        self.assertEqual(s["positions"]["d1"], [0, 1])
        self.assertEqual(s["positions"]["d2"], [2, 1])
        self.assertEqual(s["progress"]["d1"], 0)
        self.assertEqual(s["progress"]["d2"], 1)
        # 从实到位置重排：甲单独走 0,1->1,1，1 拍且无跟步
        self.assertEqual(s["plan"]["length"], 1)
        self.assertEqual(s["plan"]["follow_total"], 0)
        self.assertEqual(s["plan"]["beats"][0]["moves"]["d1"]["to"], [1, 1])
        # 第二拍全部到位 -> 完成
        r2 = self.post_json(f"/api/sessions/{sid}/reports",
                            {"report_id": "final", "beat": 2,
                             "arrived": ["d1", "d2", "d3", "d4"]})
        s2 = r2.get_json()["session"]
        self.assertEqual(s2["status"], "completed")
        self.assertEqual(s2["beat"], 2)
        self.assertEqual(s2["positions"]["d1"], [1, 1])

    def test_beat_mismatch_conflict(self):
        sid = self._create_chain()
        r = self.post_json(f"/api/sessions/{sid}/reports",
                           {"report_id": "bad-beat", "beat": 5, "arrived": []})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.get_json()["error"], "beat_mismatch")
        # 状态未变
        s = self.client.get(f"/api/sessions/{sid}").get_json()
        self.assertEqual(s["beat"], 0)

    def test_tight_limit_partial_report_stops_with_actual_positions(self):
        r = self.post_json("/api/sessions", SQUARE_CFG)
        self.assertEqual(r.status_code, 201)
        sid = r.get_json()["session_id"]
        # 初始 early 排法 2 拍正好等于限拍 2
        self.assertEqual(r.get_json()["plan"]["length"], 2)
        # 第 1 拍只让甲到位，其余三人留在起点（无冲突）
        r2 = self.post_json(f"/api/sessions/{sid}/reports",
                            {"report_id": "p1", "beat": 1, "arrived": ["d1"]})
        self.assertEqual(r2.status_code, 200, r2.data)
        s = r2.get_json()["session"]
        self.assertEqual(s["status"], "stopped")
        self.assertEqual(s["stop_reason"], "beat_limit")
        self.assertIsNone(s["plan"])
        # 实到位置被保留展示
        self.assertEqual(s["positions"]["d1"], [1, 0])
        self.assertEqual(s["positions"]["d2"], [3, 0])
        self.assertEqual(s["positions"]["d3"], [0, 3])
        self.assertEqual(s["positions"]["d4"], [3, 3])
        self.assertTrue(any(e["kind"] == "stopped" for e in s["events"]))
        # 停练后再报被拒
        r3 = self.post_json(f"/api/sessions/{sid}/reports",
                            {"report_id": "p2", "beat": 2, "arrived": ["d1"]})
        self.assertTrue(r3.get_json().get("closed"))

    def test_initial_unsolvable_swap_stops_and_shows_starts(self):
        r = self.post_json("/api/sessions", SWAP_CFG)
        self.assertEqual(r.status_code, 201)
        s = r.get_json()
        self.assertEqual(s["status"], "stopped")
        self.assertEqual(s["stop_reason"], "no_solution")
        self.assertIsNone(s["plan"])
        self.assertEqual(s["positions"]["d1"], [0, 0])
        self.assertEqual(s["positions"]["d2"], [1, 0])

    def test_strategy_switch_replans(self):
        sid = self._create_chain()
        r = self.client.post(f"/api/sessions/{sid}/strategy",
                             data=json.dumps({"strategy": "low_follow"}),
                             content_type="application/json")
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertTrue(data["strategy_applied"])
        self.assertEqual(data["session"]["strategy"], "low_follow")
        self.assertEqual(data["session"]["plan"]["length"], 4)
        self.assertEqual(data["session"]["plan"]["follow_total"], 0)
        r2 = self.client.post(f"/api/sessions/{sid}/strategy",
                              data=json.dumps({"strategy": "early"}),
                              content_type="application/json")
        s2 = r2.get_json()["session"]
        self.assertEqual(s2["plan"]["length"], 1)
        self.assertEqual(s2["plan"]["follow_total"], 3)

    def test_restart_resets(self):
        r = self.post_json("/api/sessions", CHAIN_CFG)
        sid = r.get_json()["session_id"]
        self.post_json(f"/api/sessions/{sid}/reports",
                        {"report_id": "ok", "beat": 1,
                         "arrived": ["d1", "d2", "d3", "d4"]})
        r2 = self.client.post(f"/api/sessions/{sid}/restart")
        self.assertEqual(r2.status_code, 200)
        s = r2.get_json()["session"]
        self.assertEqual(s["beat"], 0)
        self.assertEqual(s["status"], "running")
        self.assertEqual(s["positions"]["d1"], [0, 1])
        self.assertEqual(len(s["history"]), 0)
        self.assertEqual(s["plan"]["length"], 1)

    def test_validation_errors(self):
        bad_count = dict(CHAIN_CFG)
        bad_count["dancers"] = [
            {"id": f"d{i}", "route": [[0, 0], [1, 0]]} for i in range(6)
        ]
        r = self.post_json("/api/sessions", bad_count)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["error"], "config_invalid")
        self.assertTrue(r.get_json()["messages"])

        bad_edge = dict(CHAIN_CFG)
        bad_edge["dancers"] = [{"id": "d1", "route": [[0, 0], [2, 0]]}]
        r2 = self.post_json("/api/sessions", bad_edge)
        self.assertEqual(r2.status_code, 400)
        self.assertTrue(any("相邻" in m for m in r2.get_json()["messages"]))

    def test_unknown_session_404(self):
        r = self.client.get("/api/sessions/deadbeefdead")
        self.assertEqual(r.status_code, 404)
        r2 = self.post_json("/api/sessions/deadbeefdead/reports",
                             {"report_id": "x", "beat": 1, "arrived": []})
        self.assertEqual(r2.status_code, 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
