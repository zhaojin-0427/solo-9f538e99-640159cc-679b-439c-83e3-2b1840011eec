# 舞蹈换位排练台（Flask 演示）

教练录入**限拍**与至多 **5 人**的地标路线（每条至多 **5 段**，每段只能走到横/竖相邻地标），
系统按拍生成“谁走一段、谁原地等”的换位拍表，标出**跟进步**与**站齐拍**；
领排人在排练时勾选本拍实际到位的人，未勾者留在原地；撞位整拍退回（拍数与站位照旧），
已记拍重报不推进；有效回报后从**实到位置**重排余拍，无解即停练并显示实到位置。

交付为可直接 `docker compose up` 启动的 Flask 单页演示。

---

## 1. 快速启动

### 方式 A：Docker Compose（推荐）

```bash
docker compose up --build
# 浏览器打开 http://localhost:8000
# 停止：docker compose down
```

- 镜像基于 `python:3.12-slim`，依赖见 `requirements.txt`（Flask 3.1.3 + gunicorn 23.0.0）。
- Compose 映射 `8000:8000`，并配置了 `/api/health` 健康检查。
- 容器以 gunicorn 单 worker + 4 线程运行 `app.server:app`；会话保存在进程内存中
  （演示用途，见文末「待补项」）。

### 方式 B：本机直接运行

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python3 -m app.server          # 默认 0.0.0.0:8000，可用 PORT 改端口
# 或与容器一致：
gunicorn --bind 0.0.0.0:8000 --workers 1 --threads 4 app.server:app
```

打开 <http://localhost:8000>。

### 一键自测

```bash
./run_tests.sh                 # 规划器 14 项 + API 13 项
python3 -m unittest tests.test_planner -v   # 不依赖 Flask 的纯逻辑测试
```

---

## 2. 页面与操作流程

1. **编排配置（左栏）**
   - 填限拍（1–30）、网格列/行数（1–10，服务端上限 12）、人数（1–5）。
   - 选择排法优先级：
     - **尽早站齐**：先最小化总拍数，同拍数下最少跟进步；
     - **少跟进步**：先最小化跟进步总数（依赖别人同拍腾位的步子），同数下最短拍数，
       且总拍数不超过限拍。
   - 每位舞者一张路线卡：可在右侧棋盘**点格子依次录入**（点末点撤销、非横竖相邻会被拒绝），
     也可在文本框粘贴 `0,1 1,1 2,1` 形式的坐标；卡片显示 `段数/5` 与坐标链。
   - 三个示例一键载入：
     - **跟进步长链（4 人 1 拍）**：四人在一行依次右移，前三步都是跟进步；
       切到「少跟进步」会得到 4 拍、0 跟步的逐格腾位排法。
     - **四角向心（4 人 2 拍）**：四角路线各 2 段汇聚中央 2×2，干净的站齐样例。
     - **迎面交错死局（无解）**：甲乙路线互为同一条边的反向，任何拍都无法合法移动，
       创建后即停练并显示起点实到位置。
2. **生成拍表**：后端校验配置并求最优排法，进入排练视图。
   - 舞台棋盘用彩色棋子 + 路线箭头按拍演示；可 `‹ ›` 切拍、`▶ 连播`、`回到待报拍`，
     点击拍表行也会跳到对应拍。黄色虚边/「跟步」角标标记跟进步。
   - 拍表逐拍列出每人「走第 k 段：(x,y)→(x,y)」或「原地等」；
     跟进步带 `跟` 徽标并提示依赖谁腾位；最后一拍带 `🎯 站齐拍（第 N 拍）`。
3. **本拍回报（右栏）**：默认全员勾选；领排人取消本拍没按表到位的人，
   点「提交本拍实到」。
   - 服务端按勾选计算实到位置：勾选且本拍移动者落到表定终点，其余人留在原格。
   - 若实到位置出现同格，或点「报告撞位 · 本拍退回」：**整拍退回**，
     拍数、站位、进度、拍表均不变，记录区新增红色「撞位退回」事件，棋盘闪烁冲突格。
   - 有效回报后：拍数 +1，更新实到位置与各段进度，**从实到位置重排剩余拍**
     （剩余预算 = 限拍 − 已记拍数），新待报拍默认全员勾选。
   - 全部走完 → 绿色「已站齐」；剩余预算内无解（结构死局或限拍不足）→
     红色停练横幅并逐人列出实到位置，回报按钮禁用。
4. **其他**：排练中可随时切换排法策略（立即从当前实到位置重排；若新策略在余拍内无解则保留原拍表并提示）；
   「按原配置重开」重置本会话；「返回编排」可改配置新建会话。
   下方「回报与退回记录」保留每拍每人的到位/留原地状态与撞位事件。

---

## 3. HTTP API

所有请求/响应均为 JSON。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/` | 演示页面 |
| `GET` | `/api/health` | 健康检查 |
| `POST` | `/api/sessions` | 提交配置，创建会话并生成初始拍表 |
| `GET` | `/api/sessions/<sid>` | 获取会话当前完整状态（含拍表/记录） |
| `POST` | `/api/sessions/<sid>/reports` | 提交当前待报拍的到位回报 |
| `POST` | `/api/sessions/<sid>/strategy` | 切换 `early` / `low_follow` 并重排 |
| `POST` | `/api/sessions/<sid>/restart` | 按原配置重置会话 |

`POST /api/sessions` 请求体：

```json
{
  "beat_limit": 6,
  "strategy": "early",
  "grid": { "cols": 5, "rows": 3 },
  "dancers": [
    { "id": "d1", "name": "甲", "route": [[0, 1], [1, 1]] },
    { "id": "d2", "name": "乙", "route": [[1, 1], [2, 1]] }
  ]
}
```

配置错误返回 `400 {"error":"config_invalid","messages":[...]}`。

`POST .../reports` 请求体：

```json
{
  "report_id": "客户端生成的唯一 id（用于幂等）",
  "beat": 1,
  "arrived": ["d1", "d2", "d3", "d4"],
  "collision": false
}
```

响应要点：

- 成功：`200 {"accepted": true, "message": "...", "beat": 1, "session": <会话 DTO>}`；
  `session.status` 为 `running` / `completed` / `stopped`，`stop_reason` 为
  `null` / `no_solution` / `beat_limit` / `all_done`。
- 撞位退回：`200 {"accepted": false, "rolled_back": true, "reason": "collision",
  "beat": 0, "clashes": [{"cell":[3,1],"dancers":["d3","d4"]}], "session": ...}`。
- 重复回报：相同 `report_id` 或 `beat <= 已记拍数` 返回 `{"duplicate": true, ...}` 且不推进；
  拍号跳号返回 `409 beat_mismatch`；未知舞者返回 `400`；未知会话 `404`。

会话 DTO 关键字段：`beat`（已记录拍数）、`positions`（实到坐标）、`progress`（每人已完成段数）、
`plan`（当前余拍拍表：`beats[].moves` 含 `seg/from/to/follow/depends_on`，
`positions_before/after`，`abs_no`；`formation_beat_abs`；`follow_total`）、
`history`（已记录拍）、`events`（撞位/停练事件）。

---

## 4. 调度算法（`app/planner.py`）

- **状态**：`progress = 每人已完成的段数元组`（每人 ≤ 6 个取值，5 人最多 6⁵=7776 态）；
  站位恒为路线上的对应地标点。
- **每拍联合动作**：每人「等」或「走下一段」，至多 2⁵=32 种组合；丢弃整拍全等。
- **硬过滤**：
  1. 拍末所有终点（含等待者原位）互不相同；
  2. 任意两个移动者不得 `A.to == B.from 且 B.to == A.from`（同边迎面交错）。
- **跟进步标注**：移动者落点等于另一位**本拍也移动**者的拍初位置，则该步
  `follow=true` 并记录 `depends_on`。
- **最优搜索**：分层动态规划 + 父指针重建。每层对同一状态只保留跟步数最少的前缀；
  `early` 在首次到达目标的层返回（最短拍数，层内最少跟步）；
  `low_follow` 遍历到限拍层，按 `(跟步总数, 拍数)` 取全局最优。
  搜索层数同时受限拍与「总段数」约束（每个有效拍至少推进一段）。
- 无解判定：限拍内无目标即 `None`；引擎再用不限拍搜索区分
  「结构死局 `no_solution`」与「限拍不足 `beat_limit`」。

会话状态机与回报语义在 `app/engine.py`，HTTP 层在 `app/server.py`，
前端为无构建步骤的原生 JS（`app/static/js/app.js` + `css/styles.css`）。

---

## 5. 实测结果（2026-12-08，本沙箱）

| 验证 | 命令/方式 | 结果 |
| --- | --- | --- |
| 规划器/校验单测 | `python3 -m unittest tests.test_planner` | **14/14 通过**（含 40 组随机路线与独立 BFS 对拍最优拍数、全部排法硬约束不变量） |
| Flask API/状态机 | `PYTHONPATH=<flask目录> python3 tests/test_api.py` | **13/13 通过**（建会话、快乐路径、幂等重报、显式/自动撞位退回、部分回报重排、限拍停练、死局停练、策略切换、重启、400/404） |
| 真实 HTTP 冒烟 | `python3 /tmp/smoke/smoke.py http://127.0.0.1:8000` | **18/18 检查通过**（分别在 Flask 开发服务器与 gunicorn 23.0.0 下执行） |
| 无头 DOM 交互 | jsdom 加载真实模板 + `app.js` 对接运行中的服务器 | **33/33 检查通过**：棋盘录入/邻接拒绝、建表、拍表标记、勾选、入场动画、取消勾选制造撞位→退回→补勾→站齐、死局停练横幅、策略切换 4 拍表 |
| 静态检查 | `node --check app/static/js/app.js`；`python3 -m compileall app tests`；PyYAML 解析 compose | 全部通过 |

jsdom 测试过程中发现并修复了两个真实前端问题：

1. **「提交本拍实到」按钮把点击事件对象当成 `collision` 参数**（`addEventListener("click", submitReport)`
   导致 `explicitCollision` 恒为真，正常提交会被服务端当作撞位退回）——已改为箭头包装并加布尔收敛；
2. 完成态下 `finally` 会重新启用提交按钮——已改为按会话状态统一同步按钮禁用态；
   另补充了首次进入排练的入场滑动动画。

> 说明：本沙箱**没有 Docker 二进制与守护进程**，因此未实际执行 `docker compose build/up`；
> 已用与 Dockerfile 完全相同的 gunicorn 启动命令（`app.server:app`，Flask 3.1.3 / gunicorn 23.0.0）
> 在本机验证通过，`docker-compose.yml` 已通过 YAML 解析与字段核对。

## 6. 待补项 / 已知限制

- 会话为**进程内存存储**且 Compose 固定单 worker：容器重启或多副本部署会丢失排练会话；
  生产化需把会话状态外置到 Redis/数据库并加锁，或改用粘性会话。
- 无登录/权限与多人协同；「领排人」勾选是单浏览器演示，未做并发回报冲突处理
  （服务端已有线程锁与幂等键，可平滑扩展）。
- 前端只做了 jsdom 逻辑级自动化验证，环境无 Chromium，未做真实浏览器截图/视觉回归；
  动画依赖现代浏览器 CSS transform 过渡。
- 题设上限固化为：舞者 ≤5、每路线 ≤5 段、限拍 1–30、网格 ≤12；如需更大规模可调整
  `app/planner.py` 常量与前端选项。
- 未接入前端构建/ lint / CI；未提供 Docker 镜像在真实 Docker 引擎上的构建记录。
