"""排练会话状态机与内存存储。

一次会话对应教练提交的一份配置。核心循环：

1. 创建时按配置求初始拍表（受 ``beat_limit`` 约束）。
2. 领排人对“当前待报拍”勾选实际到位的舞者并提交回报。
3. 若显式报告撞位，或按实到位置计算出拍末同格 -> 整拍退回：
   拍数、站位、进度、拍表全部照旧，只记一条退回事件。
4. 有效回报：推进一拍，按勾选更新实到位置与各舞者已完成段数，
   然后从实到位置重排剩余拍；剩余限拍内无解则停练并保留实到位置。
5. 重复提交已记录的拍（相同 report_id 或 beat 号不大于已记拍数）不推进。
"""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from . import planner
from .planner import (
    ConfigError,
    Coord,
    PALETTE,
    STRATEGY_EARLY,
    STRATEGY_LOW_FOLLOW,
    Schedule,
    duplicate_cells,
    has_any_solution,
    plan_schedule,
    validate_config,
)

STATUS_RUNNING = "running"
STATUS_COMPLETED = "completed"
STATUS_STOPPED = "stopped"

REASON_NONE = None
REASON_NO_SOLUTION = "no_solution"          # 路线/规则本身导致无解
REASON_BEAT_LIMIT = "beat_limit"            # 剩余限拍不够
REASON_ALL_DONE = "all_done"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _coord_list(points: dict[str, Coord]) -> dict[str, list[int]]:
    return {did: [x, y] for did, (x, y) in points.items()}


@dataclass
class Session:
    sid: str
    config: dict[str, Any]
    ids: list[str]
    names: dict[str, str]
    colors: dict[str, str]
    routes: dict[str, list[Coord]]
    grid: dict[str, int]
    beat_limit: int
    strategy: str

    beat: int = 0
    progress: dict[str, int] = field(default_factory=dict)
    positions: dict[str, Coord] = field(default_factory=dict)
    status: str = STATUS_RUNNING
    stop_reason: Optional[str] = REASON_NONE

    plan: Optional[Schedule] = None
    history: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    seen_reports: set[str] = field(default_factory=set)
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)

    def touch(self) -> None:
        self.updated_at = _now()

    def all_done(self) -> bool:
        return all(
            self.progress[d] == len(self.routes[d]) - 1
            for d in self.ids
        )


class SessionStore:
    """进程内会话存储；单容器演示足够，多 worker/重启持久化见 README 待补项。"""

    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}
        self._lock = threading.RLock()

    # ---------- 基础 ----------

    def create(self, raw_config: object) -> Session:
        config = validate_config(raw_config)
        sid = uuid.uuid4().hex[:12]
        ids = [d["id"] for d in config["dancers"]]
        routes = {d["id"]: [tuple(p) for p in d["route"]] for d in config["dancers"]}
        names = {d["id"]: d["name"] for d in config["dancers"]}
        colors = {did: PALETTE[i % len(PALETTE)] for i, did in enumerate(ids)}

        sess = Session(
            sid=sid,
            config=config,
            ids=ids,
            names=names,
            colors=colors,
            routes=routes,
            grid=dict(config["grid"]),
            beat_limit=config["beat_limit"],
            strategy=config["strategy"],
            progress={did: 0 for did in ids},
            positions={did: routes[did][0] for did in ids},
        )
        self._replan_from_actual(sess, initial=True)
        with self._lock:
            self._sessions[sid] = sess
        return sess

    def get(self, sid: str) -> Optional[Session]:
        with self._lock:
            return self._sessions.get(sid)

    def require(self, sid: str) -> Session:
        sess = self.get(sid)
        if sess is None:
            raise KeyError(sid)
        return sess

    def restart(self, sid: str) -> Session:
        with self._lock:
            sess = self.require(sid)
            sess.beat = 0
            sess.progress = {d: 0 for d in sess.ids}
            sess.positions = {d: sess.routes[d][0] for d in sess.ids}
            sess.status = STATUS_RUNNING
            sess.stop_reason = REASON_NONE
            sess.plan = None
            sess.history = []
            sess.events = []
            sess.seen_reports = set()
            self._replan_from_actual(sess, initial=True)
            sess.touch()
            return sess

    def set_strategy(self, sid: str, strategy: str) -> tuple[Session, bool, Optional[str]]:
        """切换排法优先级并立即从实到位置重排当前待报拍。

        若新策略在剩余限拍内无解，保留原拍表并返回 ``applied=False`` 与说明。
        """
        if strategy not in planner.STRATEGIES:
            raise ConfigError([f"未知排法策略：{strategy}"])
        with self._lock:
            sess = self.require(sid)
            if sess.status != STATUS_RUNNING or sess.all_done():
                sess.strategy = strategy
                sess.touch()
                return sess, True, None

            horizon = sess.beat_limit - sess.beat
            sched = plan_schedule(
                sess.routes, sess.ids, sess.progress, horizon, strategy
            )
            if sched is None:
                return sess, False, self._failure_message(sess, horizon)
            sess.strategy = strategy
            sess.plan = sched
            if sched.length == 0:
                sess.status = STATUS_COMPLETED
                sess.stop_reason = REASON_ALL_DONE
            sess.touch()
            return sess, True, None

    # ---------- 回报 ----------

    def submit_report(
        self,
        sid: str,
        *,
        report_id: Optional[str],
        beat_no: Optional[int],
        arrived: list[str],
        collision: bool,
    ) -> dict[str, Any]:
        """处理一次拍回报，返回可直接序列化的结果 dict（含 session DTO）。"""
        with self._lock:
            sess = self.require(sid)

            # 幂等：同一 report_id 重放 -> 原样返回，绝不推进。
            if report_id and report_id in sess.seen_reports:
                return {
                    "accepted": True,
                    "duplicate": True,
                    "rolled_back": False,
                    "message": "该回报已记录，重复提交未推进拍数。",
                    "session": session_dto(sess),
                }

            expected_beat = sess.beat + 1

            # 已记的拍重报（beat 号 <= 已记拍数）-> 不推进。
            if beat_no is not None and isinstance(beat_no, int) and not isinstance(beat_no, bool):
                if beat_no <= sess.beat:
                    return {
                        "accepted": True,
                        "duplicate": True,
                        "rolled_back": False,
                        "message": f"第 {beat_no} 拍已经记录，重报不推进；当前待报第 {expected_beat} 拍。",
                        "session": session_dto(sess),
                    }
                if beat_no != expected_beat:
                    return {
                        "accepted": False,
                        "error": "beat_mismatch",
                        "message": f"拍号不匹配：当前应报第 {expected_beat} 拍，收到第 {beat_no} 拍。",
                        "session": session_dto(sess),
                    }

            if sess.status != STATUS_RUNNING or sess.plan is None or not sess.plan.beats:
                return {
                    "accepted": False,
                    "closed": True,
                    "message": f"排练已结束（{sess.status}），不再接受回报。",
                    "session": session_dto(sess),
                }

            unknown = [d for d in arrived if d not in sess.ids]
            if unknown:
                return {
                    "accepted": False,
                    "error": "unknown_dancer",
                    "message": f"回报中包含不存在的舞者：{', '.join(unknown)}",
                    "session": session_dto(sess),
                }

            pending = sess.plan.beats[0]
            arrived_set = {d for d in arrived if d in sess.ids}

            # 按勾选计算实到位置：勾选且本拍有移动 -> 表定终点；其余一律留在原地。
            actual: dict[str, Coord] = {}
            confirmed_moves: list[str] = []
            for did in sess.ids:
                step = pending.moves.get(did)
                if step is not None and did in arrived_set:
                    actual[did] = step.to
                    confirmed_moves.append(did)
                else:
                    actual[did] = sess.positions[did]

            clashes = duplicate_cells(actual)
            explicit_collision = bool(collision)

            if explicit_collision or clashes:
                # 撞位回报：整拍退回，拍数/站位/进度/拍表照旧。
                event = {
                    "kind": "collision_rollback",
                    "at": _now(),
                    "beat": expected_beat,
                    "explicit": explicit_collision,
                    "clashes": [
                        {"cell": [x, y], "dancers": dancers}
                        for (x, y), dancers in sorted(clashes.items())
                    ],
                    "arrived": sorted(arrived_set),
                    "message": self._collision_message(explicit_collision, clashes),
                }
                sess.events.append(event)
                if report_id:
                    sess.seen_reports.add(report_id)
                sess.touch()
                return {
                    "accepted": False,
                    "rolled_back": True,
                    "reason": "collision",
                    "message": event["message"],
                    "beat": sess.beat,
                    "expected_beat": expected_beat,
                    "clashes": event["clashes"],
                    "event": event,
                    "session": session_dto(sess),
                }

            # ---- 有效回报：提交 ----
            sess.beat = expected_beat
            for did in confirmed_moves:
                sess.progress[did] += 1
            sess.positions = actual
            if report_id:
                sess.seen_reports.add(report_id)

            unchecked_movers = [
                did for did in pending.moves if did not in arrived_set
            ]
            record = {
                "kind": "beat_record",
                "at": _now(),
                "beat": expected_beat,
                "arrived": sorted(arrived_set),
                "confirmed_moves": confirmed_moves,
                "unchecked_movers": unchecked_movers,
                "row": pending.to_dict(base_beat=expected_beat - 1),
                "positions_after": _coord_list(actual),
            }
            sess.history.append(record)

            if sess.all_done():
                sess.status = STATUS_COMPLETED
                sess.stop_reason = REASON_ALL_DONE
                sess.plan = None
                message = f"第 {expected_beat} 拍有效记录：全员已走完路线，正式站齐！"
            else:
                self._replan_from_actual(sess)
                if sess.status == STATUS_STOPPED:
                    message = (
                        f"第 {expected_beat} 拍已记录；从实到位置重排余拍时无解，"
                        f"停练并保留实到位置。"
                    )
                else:
                    assert sess.plan is not None
                    message = (
                        f"第 {expected_beat} 拍有效记录（确认走位 {len(confirmed_moves)} 人"
                        + (f"，{len(unchecked_movers)} 人未按表移动、留在原地" if unchecked_movers else "")
                        + f"）；已从实到位置重排余拍，新拍表 {sess.plan.length} 拍。"
                    )
            sess.touch()
            return {
                "accepted": True,
                "rolled_back": False,
                "duplicate": False,
                "message": message,
                "beat": sess.beat,
                "result_status": sess.status,
                "session": session_dto(sess),
            }

    # ---------- 内部 ----------

    def _replan_from_actual(self, sess: Session, *, initial: bool = False) -> None:
        horizon = sess.beat_limit - sess.beat
        if sess.all_done():
            sess.plan = None
            sess.status = STATUS_COMPLETED
            sess.stop_reason = REASON_ALL_DONE
            return
        if horizon <= 0:
            sess.plan = None
            sess.status = STATUS_STOPPED
            sess.stop_reason = REASON_BEAT_LIMIT
            return

        sched = plan_schedule(
            sess.routes, sess.ids, sess.progress, horizon, sess.strategy
        )
        if sched is not None:
            sess.plan = sched
            sess.status = STATUS_RUNNING
            sess.stop_reason = REASON_NONE
            return

        sess.plan = None
        sess.status = STATUS_STOPPED
        # 区分“结构死局”与“限拍不够”，便于页面给出准确说明。
        total_segments = sum(len(sess.routes[d]) - 1 for d in sess.ids)
        if has_any_solution(sess.routes, sess.ids, sess.progress):
            sess.stop_reason = REASON_BEAT_LIMIT
            message = f"剩余 {horizon} 拍不足以从实到位置走完余路，停练并显示实到位置。"
        else:
            sess.stop_reason = REASON_NO_SOLUTION
            message = "从实到位置出发，现有路线在硬规则下不存在合法排法，停练并显示实到位置。"
        sess.events.append({
            "kind": "stopped",
            "at": _now(),
            "beat": sess.beat,
            "reason": sess.stop_reason,
            "message": message,
        })

    def _failure_message(self, sess: Session, horizon: int) -> str:
        total_segments = sum(len(sess.routes[d]) - 1 for d in sess.ids)
        if has_any_solution(sess.routes, sess.ids, sess.progress):
            return f"当前排法在剩余 {horizon} 拍内没有最优可行解（不限拍数可排，需更多拍）。"
        return "从当前实到位置出发，按现有路线与交错规则不存在任何合法排法。"

    @staticmethod
    def _collision_message(explicit: bool, clashes: dict[Coord, list[str]]) -> str:
        if explicit and not clashes:
            return "领排人报告撞位：本拍回报已退回，拍数与站位照旧，请调整后重报。"
        parts = []
        for (x, y), dancers in sorted(clashes.items()):
            parts.append(f"格 ({x},{y})：{'、'.join(dancers)} 同格")
        prefix = "实到位置出现撞位" if not explicit else "报告撞位且实到位置冲突"
        return f"{prefix}（{'；'.join(parts)}）：本拍已退回，拍数与站位照旧。"


# 模块级单例，供 Flask 路由使用。
store = SessionStore()


def session_dto(sess: Session) -> dict[str, Any]:
    return {
        "session_id": sess.sid,
        "config": sess.config,
        "grid": sess.grid,
        "beat_limit": sess.beat_limit,
        "strategy": sess.strategy,
        "beat": sess.beat,
        "remaining_beats": max(0, sess.beat_limit - sess.beat),
        "status": sess.status,
        "stop_reason": sess.stop_reason,
        "names": sess.names,
        "colors": sess.colors,
        "positions": _coord_list(sess.positions),
        "progress": dict(sess.progress),
        "segment_counts": {d: len(sess.routes[d]) - 1 for d in sess.ids},
        "dancers": [
            {
                "id": did,
                "name": sess.names[did],
                "color": sess.colors[did],
                "route": [[x, y] for x, y in sess.routes[did]],
            }
            for did in sess.ids
        ],
        "plan": sess.plan.to_dict(base_beat=sess.beat) if sess.plan is not None else None,
        "history": sess.history,
        "events": list(sess.events[-30:]),
        "created_at": sess.created_at,
        "updated_at": sess.updated_at,
    }
