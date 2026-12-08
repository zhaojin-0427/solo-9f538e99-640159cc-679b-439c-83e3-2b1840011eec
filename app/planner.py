"""换位路线的拍级调度器。

领域规则（与需求一一对应）：

* 每位舞者有一条地标路线，路线由若干``段``组成，每段连接两个横/竖相邻的地标；
  每条路线最多 5 段（6 个地标点），舞者至多 5 人。
* 一个拍内，每位舞者要么沿自己的下一段走一步，要么原地等。
* 拍末任何两人不得在同一格。
* 任意两人不得沿同一条边迎面交错（A 走 x->y 的同一拍 B 走 y->x）。
* 若某步的落点在拍初被另一位“本拍也在移动”的舞者占据，则该步是
  「跟进步」——它依赖别人在同一拍腾位。

调度目标有两种：

* ``early``      ：优先最短拍数（尽早站齐），同拍数下尽量少跟进步；
* ``low_follow`` ：优先最少跟进步，同跟步数下尽量短拍数，且总拍数不得超过限拍。

状态用每位舞者“已完成段数”的元组表示；位置恒等于其路线上的第 ``progress``
个地标点，因此状态空间很小（至多 6**5 = 7776 个状态），用分层动态规划 +
父指针重建最优拍表。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import product
from typing import Optional

Coord = tuple[int, int]

STRATEGY_EARLY = "early"
STRATEGY_LOW_FOLLOW = "low_follow"
STRATEGIES = (STRATEGY_EARLY, STRATEGY_LOW_FOLLOW)

MAX_DANCERS = 5
MAX_SEGMENTS = 5
MAX_GRID_SIDE = 12
MIN_BEAT_LIMIT = 1
MAX_BEAT_LIMIT = 30

PALETTE = ["#e11d48", "#d97706", "#059669", "#2563eb", "#7c3aed"]
DEFAULT_NAMES = ["甲", "乙", "丙", "丁", "戊"]


class ConfigError(ValueError):
    """教练配置不合法；``messages`` 给出全部可读错误。"""

    def __init__(self, messages: list[str]):
        super().__init__("; ".join(messages))
        self.messages = messages


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def validate_config(raw: object) -> dict:
    """校验并规范化教练提交的配置。

    返回可直接交给调度器/会话层使用的 dict：
    ``beat_limit, strategy, grid, dancers[{id,name,route}]``。
    任何不合法项都会收集到 :class:`ConfigError.messages` 中一次性返回。
    """
    errors: list[str] = []
    if not isinstance(raw, dict):
        raise ConfigError(["请求体必须是 JSON 对象"])

    beat_limit = raw.get("beat_limit", 8)
    if not _is_int(beat_limit) or not (MIN_BEAT_LIMIT <= beat_limit <= MAX_BEAT_LIMIT):
        errors.append(f"限拍必须是 {MIN_BEAT_LIMIT}–{MAX_BEAT_LIMIT} 之间的整数")
        beat_limit = 8

    strategy = raw.get("strategy", STRATEGY_EARLY)
    if strategy not in STRATEGIES:
        errors.append(f"排法优先级只能是 {STRATEGY_EARLY} 或 {STRATEGY_LOW_FOLLOW}")
        strategy = STRATEGY_EARLY

    grid_raw = raw.get("grid") or {}
    if not isinstance(grid_raw, dict):
        errors.append("网格配置 grid 必须是对象 {cols, rows}")
        cols = rows = 6
    else:
        cols = grid_raw.get("cols", 6)
        rows = grid_raw.get("rows", 6)
        if not _is_int(cols) or not (1 <= cols <= MAX_GRID_SIDE):
            errors.append(f"网格列数必须是 1–{MAX_GRID_SIDE} 的整数")
            cols = 6
        if not _is_int(rows) or not (1 <= rows <= MAX_GRID_SIDE):
            errors.append(f"网格行数必须是 1–{MAX_GRID_SIDE} 的整数")
            rows = 6

    dancers_raw = raw.get("dancers")
    if not isinstance(dancers_raw, list) or not (1 <= len(dancers_raw) <= MAX_DANCERS):
        errors.append(f"路线人数必须是 1–{MAX_DANCERS} 人")
        dancers_raw = []

    dancers: list[dict] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(dancers_raw):
        label = f"第 {index + 1} 位舞者"
        if not isinstance(item, dict):
            errors.append(f"{label}：必须是对象")
            continue

        did = item.get("id")
        if did is None or str(did).strip() == "":
            did = f"d{index + 1}"
        did = str(did).strip()[:24]
        if did in seen_ids:
            errors.append(f"舞者 id 重复：{did}")
        seen_ids.add(did)

        name = item.get("name")
        if name is None or str(name).strip() == "":
            name = DEFAULT_NAMES[index] if index < len(DEFAULT_NAMES) else did
        name = str(name).strip()[:20]

        route_raw = item.get("route")
        if not isinstance(route_raw, list) or not (1 <= len(route_raw) <= MAX_SEGMENTS + 1):
            errors.append(
                f"{name}：路线必须是 1–{MAX_SEGMENTS + 1} 个地标点"
                f"（即至多 {MAX_SEGMENTS} 段）"
            )
            continue

        route: list[Coord] = []
        for point_index, point in enumerate(route_raw):
            if not isinstance(point, (list, tuple)) or len(point) != 2:
                errors.append(f"{name}：第 {point_index + 1} 个地标必须是 [x, y] 坐标")
                route = []
                break
            x, y = point
            if not _is_int(x) or not _is_int(y):
                errors.append(f"{name}：地标坐标必须是整数")
                route = []
                break
            if not (0 <= x < cols and 0 <= y < rows):
                errors.append(
                    f"{name}：地标 ({x}, {y}) 超出网格范围 0≤x<{cols}、0≤y<{rows}"
                )
                route = []
                break
            route.append((x, y))

        if not route:
            continue

        for seg_index in range(1, len(route)):
            x1, y1 = route[seg_index - 1]
            x2, y2 = route[seg_index]
            if abs(x1 - x2) + abs(y1 - y2) != 1:
                errors.append(
                    f"{name}：第 {seg_index} 段 ({x1},{y1})→({x2},{y2}) "
                    f"不是横/竖相邻地标"
                )

        dancers.append({"id": did, "name": name, "route": route})

    if errors:
        raise ConfigError(errors)

    return {
        "beat_limit": beat_limit,
        "strategy": strategy,
        "grid": {"cols": cols, "rows": rows},
        "dancers": dancers,
    }


@dataclass
class Step:
    """一位舞者在某一拍执行的一段移动。"""

    dancer: str
    seg: int  # 第几条段（1 基）
    frm: Coord
    to: Coord
    follow: bool = False
    depends_on: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "dancer": self.dancer,
            "seg": self.seg,
            "from": list(self.frm),
            "to": list(self.to),
            "follow": self.follow,
            "depends_on": self.depends_on,
        }


@dataclass
class Beat:
    """一拍的完整调度结果。"""

    no: int  # 在当前排法内的序号（1 基）
    moves: dict[str, Step]
    waiting: list[str]
    positions_before: dict[str, Coord]
    positions_after: dict[str, Coord]

    @property
    def follow_dancers(self) -> list[str]:
        return [d for d, step in self.moves.items() if step.follow]

    def to_dict(self, base_beat: int = 0) -> dict:
        return {
            "no": self.no,
            "abs_no": base_beat + self.no,
            "moves": {did: step.to_dict() for did, step in self.moves.items()},
            "waiting": list(self.waiting),
            "follow_dancers": self.follow_dancers,
            "positions_before": {d: list(p) for d, p in self.positions_before.items()},
            "positions_after": {d: list(p) for d, p in self.positions_after.items()},
        }


@dataclass
class Schedule:
    beats: list[Beat]
    strategy: str
    follow_total: int

    @property
    def length(self) -> int:
        return len(self.beats)

    @property
    def formation_beat(self) -> int:
        """预计全员完成路线（站齐）的拍内序号；空排法为 0。"""
        return len(self.beats)

    def to_dict(self, base_beat: int = 0) -> dict:
        return {
            "strategy": self.strategy,
            "length": self.length,
            "follow_total": self.follow_total,
            "formation_beat": self.formation_beat,
            "formation_beat_abs": base_beat + self.formation_beat,
            "beats": [beat.to_dict(base_beat) for beat in self.beats],
        }


def _enumerate_transitions(
    routes: dict[str, list[Coord]],
    ids: list[str],
    progress: tuple[int, ...],
):
    """枚举某个进度状态下所有合法的联合拍动作。

    生成 ``(new_progress, beat, follow_add)``；beat 尚未编号。
    """
    options_per_dancer: list[list[tuple[str, int, Coord, Coord]]] = []
    for i, did in enumerate(ids):
        p = progress[i]
        route = routes[did]
        current = route[p]
        opts: list[tuple[str, int, Coord, Coord]] = [("wait", 0, current, current)]
        if p < len(route) - 1:
            opts.append(("move", p + 1, current, route[p + 1]))
        options_per_dancer.append(opts)

    for combo in product(*options_per_dancer):
        moves: dict[str, Step] = {}
        starts: dict[str, Coord] = {}
        ends: dict[str, Coord] = {}
        new_progress = list(progress)

        for i, did in enumerate(ids):
            kind, seg, frm, to = combo[i]
            starts[did] = frm
            ends[did] = to
            if kind == "move":
                moves[did] = Step(dancer=did, seg=seg, frm=frm, to=to)
                new_progress[i] += 1

        # 整拍所有人都等：不推进任何进度，对最优排法没有用处，直接丢弃。
        if not moves:
            continue

        # 规则 1：拍末不得同格（等待者的终点就是原地，也一并检查）。
        end_coords = list(ends.values())
        if len(set(end_coords)) != len(end_coords):
            continue

        # 规则 2：不得沿同一条边迎面交错。
        movers = list(moves)
        swapped = False
        for i in range(len(movers)):
            for j in range(i + 1, len(movers)):
                a, b = movers[i], movers[j]
                if ends[a] == starts[b] and ends[b] == starts[a]:
                    swapped = True
                    break
            if swapped:
                break
        if swapped:
            continue

        # 标注跟进步：落点 == 另一位本拍移动者的拍初位置。
        follow_add = 0
        for did, step in moves.items():
            deps = [other for other in moves if other != did and step.to == starts[other]]
            if deps:
                step.follow = True
                step.depends_on = deps
                follow_add += 1

        before = dict(starts)
        after = dict(ends)
        beat = Beat(no=0, moves=moves, waiting=[d for d in ids if d not in moves],
                    positions_before=before, positions_after=after)
        yield tuple(new_progress), beat, follow_add


@dataclass
class _Label:
    follow: int
    parent: Optional[tuple[int, ...]]
    beat: Optional[Beat]


def plan_schedule(
    routes: dict[str, list[Coord]],
    ids: list[str],
    progress: dict[str, int] | tuple[int, ...] | list[int],
    horizon: int,
    strategy: str = STRATEGY_EARLY,
) -> Optional[Schedule]:
    """从给定实际进度出发，求 horizon 拍内的最优拍表。

    返回 :class:`Schedule`；若限拍内不存在任何合法排法返回 ``None``。
    """
    if strategy not in STRATEGIES:
        raise ConfigError([f"未知排法策略：{strategy}"])
    if horizon < 0:
        return None

    if isinstance(progress, dict):
        p0 = tuple(int(progress[d]) for d in ids)
    else:
        p0 = tuple(int(p) for p in progress)

    segments_total = {d: len(routes[d]) - 1 for d in ids}
    goal = tuple(segments_total[d] for d in ids)

    if p0 == goal:
        return Schedule(beats=[], strategy=strategy, follow_total=0)

    # 每个有效拍至少让总段进度 +1，因此任何非空排法长度都不超过总段数。
    # 搜索层数同时受教练限拍和总段数约束。
    max_depth = min(int(horizon), sum(segments_total.values()))

    # layers[d]：第 d 拍后 每个进度状态 -> 保留的最优标签。
    # 同一 (层, 状态) 下未来可行性只依赖状态，故只留跟步数最少的前缀。
    layers: list[dict[tuple[int, ...], _Label]] = [
        {p0: _Label(follow=0, parent=None, beat=None)}
    ]
    best_low: Optional[tuple[tuple[int, int], int, tuple[int, ...]]] = None

    for depth in range(1, max_depth + 1):
        current: dict[tuple[int, ...], _Label] = {}
        previous = layers[-1]
        for state, label in previous.items():
            for new_state, beat, follow_add in _enumerate_transitions(routes, ids, state):
                follow_total = label.follow + follow_add
                old = current.get(new_state)
                if old is None or follow_total < old.follow:
                    current[new_state] = _Label(
                        follow=follow_total, parent=state, beat=beat
                    )
        if not current:
            break
        layers.append(current)

        goal_label = current.get(goal)
        if goal_label is None:
            continue

        if strategy == STRATEGY_EARLY:
            # 分层 BFS：第一次到达 goal 的层就是最短拍数；层内已取最少跟步。
            return _reconstruct(layers, depth, goal, strategy)

        key = (goal_label.follow, depth)
        if best_low is None or key < best_low[0]:
            best_low = (key, depth, goal)

    if strategy == STRATEGY_LOW_FOLLOW and best_low is not None:
        _, depth, goal_state = best_low
        return _reconstruct(layers, depth, goal_state, strategy)

    return None


def _reconstruct(
    layers: list[dict[tuple[int, ...], _Label]],
    depth: int,
    goal_state: tuple[int, ...],
    strategy: str,
) -> Schedule:
    beats_reversed: list[Beat] = []
    state = goal_state
    for d in range(depth, 0, -1):
        label = layers[d][state]
        assert label.beat is not None
        beats_reversed.append(label.beat)
        assert label.parent is not None
        state = label.parent
    beats = list(reversed(beats_reversed))
    follow_total = 0
    for index, beat in enumerate(beats, start=1):
        beat.no = index
        follow_total += len(beat.follow_dancers)
    return Schedule(beats=beats, strategy=strategy, follow_total=follow_total)


def has_any_solution(
    routes: dict[str, list[Coord]],
    ids: list[str],
    progress: dict[str, int] | tuple[int, ...],
) -> bool:
    """不限拍数（但不超过总段数的有效拍）时是否存在合法排法。"""
    total_segments = sum(len(routes[d]) - 1 for d in ids)
    return plan_schedule(routes, ids, progress, max(1, total_segments),
                         STRATEGY_EARLY) is not None


def duplicate_cells(positions: dict[str, Coord]) -> dict[Coord, list[str]]:
    """返回实际站位中同格的单元格 -> 占据者列表（只含冲突格）。"""
    occupied: dict[Coord, list[str]] = {}
    for did, pos in positions.items():
        occupied.setdefault(pos, []).append(did)
    return {cell: dancers for cell, dancers in occupied.items() if len(dancers) > 1}


def validate_schedule_invariants(
    schedule: Schedule,
    routes: dict[str, list[Coord]],
    ids: list[str],
    start_progress: dict[str, int],
) -> list[str]:
    """供自测使用：逐条核对排法满足全部硬约束并确实走到路线终点。"""
    problems: list[str] = []
    progress = dict(start_progress)
    for beat in schedule.beats:
        # 段相邻且顺序正确
        for did, step in beat.moves.items():
            route = routes[did]
            expected_seg = progress[did] + 1
            if step.seg != expected_seg:
                problems.append(f"第{beat.no}拍 {did} 段号错误：{step.seg} != {expected_seg}")
            if step.frm != route[progress[did]]:
                problems.append(f"第{beat.no}拍 {did} 起点与路线进度不符")
            if step.to != route[progress[did] + 1]:
                problems.append(f"第{beat.no}拍 {did} 终点不是路线下一点")
            if abs(step.to[0] - step.frm[0]) + abs(step.to[1] - step.frm[1]) != 1:
                problems.append(f"第{beat.no}拍 {did} 段不相邻")
            progress[did] += 1
        # 拍末同格
        after = beat.positions_after
        cells = list(after.values())
        if len(set(cells)) != len(cells):
            problems.append(f"第{beat.no}拍存在拍末同格：{after}")
        # 迎面交错
        movers = list(beat.moves)
        for i in range(len(movers)):
            for j in range(i + 1, len(movers)):
                a, b = movers[i], movers[j]
                sa, sb = beat.positions_before[a], beat.positions_before[b]
                ea, eb = beat.positions_after[a], beat.positions_after[b]
                if ea == sb and eb == sa:
                    problems.append(f"第{beat.no}拍 {a}/{b} 迎面交错")
    for did in ids:
        if progress[did] != len(routes[did]) - 1:
            problems.append(f"{did} 未走完路线：progress={progress[did]}")
    return problems
