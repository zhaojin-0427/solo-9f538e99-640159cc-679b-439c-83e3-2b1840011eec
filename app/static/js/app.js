/* 舞蹈换位排练台 —— 前端交互（原生 JS，无构建步骤） */
"use strict";

const SVG_NS = "http://www.w3.org/2000/svg";
const SETUP_CELL = 54;
const STAGE_CELL = 58;
const ORDINALS = ["甲", "乙", "丙", "丁", "戊"];
const COLORS = ["#e11d48", "#d97706", "#059669", "#2563eb", "#7c3aed"];

const PRESETS = {
  chain: {
    beat_limit: 6, strategy: "early", cols: 5, rows: 3, count: 4,
    dancers: [
      { id: "d1", name: "甲", route: [[0, 1], [1, 1]] },
      { id: "d2", name: "乙", route: [[1, 1], [2, 1]] },
      { id: "d3", name: "丙", route: [[2, 1], [3, 1]] },
      { id: "d4", name: "丁", route: [[3, 1], [4, 1]] },
    ],
  },
  square: {
    beat_limit: 4, strategy: "early", cols: 5, rows: 5, count: 4,
    dancers: [
      { id: "d1", name: "甲", route: [[0, 0], [1, 0], [1, 1]] },
      { id: "d2", name: "乙", route: [[3, 0], [2, 0], [2, 1]] },
      { id: "d3", name: "丙", route: [[0, 3], [0, 2], [1, 2]] },
      { id: "d4", name: "丁", route: [[3, 3], [3, 2], [2, 2]] },
    ],
  },
  swap: {
    beat_limit: 4, strategy: "early", cols: 2, rows: 1, count: 2,
    dancers: [
      { id: "d1", name: "甲", route: [[0, 0], [1, 0]] },
      { id: "d2", name: "乙", route: [[1, 0], [0, 0]] },
    ],
  },
};

const state = {
  editor: null,
  activeDancer: 0,
  session: null,
  pvIndex: -1,
  playing: false,
  playGen: 0,
  arrived: new Set(),
  pendingKey: null,
};

const $ = (id) => document.getElementById(id);

function clone(obj) { return JSON.parse(JSON.stringify(obj)); }
function coord(p) { return `(${p[0]},${p[1]})`; }
function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }
function newReportId() {
  if (window.crypto && typeof crypto.randomUUID === "function") return crypto.randomUUID();
  return "r" + Date.now().toString(36) + Math.random().toString(36).slice(2, 10);
}
function strategyText(s) {
  return s.strategy === "low_follow" ? "少跟进步" : "尽早站齐";
}
function reasonText(reason) {
  if (reason === "beat_limit") return "剩余限拍不足";
  if (reason === "no_solution") return "按路线与交错规则无解";
  return "无法继续";
}

let toastTimer = null;
function toast(message, kind = "") {
  const t = $("toast");
  t.textContent = message;
  t.className = "toast" + (kind ? " " + kind : "");
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, 3200);
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  let data = null;
  try { data = await res.json(); } catch (_) { /* 非 JSON */ }
  if (!res.ok) {
    const msg = (data && (data.messages && data.messages.join("；") || data.message)) || `请求失败（HTTP ${res.status}）`;
    const err = new Error(msg);
    err.data = data;
    err.status = res.status;
    throw err;
  }
  return data;
}

/* ============================================================
 * 一、编排配置编辑器
 * ============================================================ */

function initEditor() {
  state.editor = clone(PRESETS.chain);
  state.activeDancer = 0;

  const colsSel = $("cfgCols");
  const rowsSel = $("cfgRows");
  const countSel = $("cfgCount");
  for (let i = 1; i <= 10; i++) {
    colsSel.insertAdjacentHTML("beforeend", `<option value="${i}">${i}</option>`);
    rowsSel.insertAdjacentHTML("beforeend", `<option value="${i}">${i}</option>`);
  }
  for (let i = 1; i <= 5; i++) {
    countSel.insertAdjacentHTML("beforeend", `<option value="${i}">${i} 人</option>`);
  }
  syncFormFromEditor();

  $("cfgBeatLimit").addEventListener("change", (e) => {
    state.editor.beat_limit = parseInt(e.target.value, 10) || 0;
  });
  document.querySelectorAll('input[name="cfgStrategy"]').forEach((r) => {
    r.addEventListener("change", () => { state.editor.strategy = r.value; });
  });
  colsSel.addEventListener("change", (e) => {
    state.editor.cols = parseInt(e.target.value, 10);
    renderSetupBoard();
  });
  rowsSel.addEventListener("change", (e) => {
    state.editor.rows = parseInt(e.target.value, 10);
    renderSetupBoard();
  });
  countSel.addEventListener("change", (e) => {
    const n = parseInt(e.target.value, 10);
    adjustDancerCount(n);
    renderDancerCards();
    renderSetupBoard();
  });

  document.querySelectorAll("[data-preset]").forEach((btn) => {
    btn.addEventListener("click", () => loadPreset(btn.dataset.preset));
  });

  $("btnUndoPoint").addEventListener("click", () => {
    const d = activeEditorDancer();
    if (d.route.length > 0) { d.route.pop(); renderDancerCards(); renderSetupBoard(); }
  });
  $("btnClearRoute").addEventListener("click", () => {
    activeEditorDancer().route = [];
    renderDancerCards();
    renderSetupBoard();
  });
  $("btnCreate").addEventListener("click", createSession);

  // 舞者卡片区域事件委托
  $("dancerEditors").addEventListener("click", onDancerCardClick);
  $("dancerEditors").addEventListener("input", onDancerCardInput);

  // 棋盘点击录入（委托在常驻 host 上）
  $("setupBoard").addEventListener("click", onSetupBoardClick);

  renderDancerCards();
  renderSetupBoard();
  renderSetupLegend();
}

function syncFormFromEditor() {
  const e = state.editor;
  $("cfgBeatLimit").value = e.beat_limit;
  $("cfgCols").value = String(e.cols);
  $("cfgRows").value = String(e.rows);
  $("cfgCount").value = String(e.count);
  const radio = document.querySelector(`input[name="cfgStrategy"][value="${e.strategy}"]`);
  if (radio) radio.checked = true;
}

function activeEditorDancer() {
  return state.editor.dancers[state.activeDancer];
}

function adjustDancerCount(n) {
  const list = state.editor.dancers;
  while (list.length < n) {
    const i = list.length;
    list.push({ id: `d${i + 1}`, name: ORDINALS[i] || `舞者${i + 1}`, route: [] });
  }
  if (list.length > n) list.length = n;
  state.editor.count = n;
  if (state.activeDancer >= n) state.activeDancer = n - 1;
}

function loadPreset(key) {
  const p = PRESETS[key];
  if (!p) return;
  state.editor = clone(p);
  state.activeDancer = 0;
  syncFormFromEditor();
  renderDancerCards();
  renderSetupBoard();
  renderSetupLegend();
  $("cfgError").hidden = true;
  toast(`已载入示例：${p.dancers.map((d) => d.name).join("、")}，可直接生成排法`);
}

function renderDancerCards() {
  const host = $("dancerEditors");
  host.innerHTML = state.editor.dancers.map((d, i) => {
    const color = COLORS[i % COLORS.length];
    const segs = Math.max(0, d.route.length - 1);
    const chips = d.route.length
      ? d.route.map((p, j) =>
          `<span class="route-chip" style="--dc:${color}">${coord(p)}</span>` +
          (j < d.route.length - 1 ? `<span class="route-arrow">→</span>` : "")
        ).join("")
      : `<span class="route-empty">尚未录入地标：先在右图点一个起点</span>`;
    return `
      <div class="dancer-card ${i === state.activeDancer ? "active" : ""}" style="--dc:${color}" data-idx="${i}">
        <div class="dancer-card-head">
          <button type="button" class="dancer-active-btn" data-act="activate" title="把该舞者设为当前录入对象">${i + 1}</button>
          <input class="dancer-name" type="text" maxlength="20" value="${escapeAttr(d.name)}" data-idx="${i}" aria-label="舞者名称">
          <span class="dancer-seg-count">${segs}/5 段 · ${d.route.length}/6 点</span>
          <span class="dancer-card-tools">
            <button type="button" class="btn mini" data-act="undo" data-idx="${i}">撤销</button>
            <button type="button" class="btn mini" data-act="clear" data-idx="${i}">清空</button>
          </span>
        </div>
        <div class="route-chips">${chips}</div>
        <div class="route-text-row">
          <input type="text" placeholder='或直接输入坐标，如：0,1 1,1 2,1（空格分隔）' data-text-idx="${i}" aria-label="路线坐标文本">
          <button type="button" class="btn mini" data-act="apply-text" data-idx="${i}">应用</button>
        </div>
      </div>`;
  }).join("");
}

function onDancerCardClick(e) {
  const btn = e.target.closest("[data-act]");
  if (!btn) {
    const card = e.target.closest(".dancer-card");
    if (card) setActiveDancer(parseInt(card.dataset.idx, 10));
    return;
  }
  const idx = parseInt(btn.dataset.idx, 10);
  const act = btn.dataset.act;
  if (act === "activate") { setActiveDancer(idx); return; }
  state.activeDancer = idx;
  const d = state.editor.dancers[idx];
  if (act === "undo") {
    d.route.pop();
    renderDancerCards(); renderSetupBoard();
  } else if (act === "clear") {
    d.route = [];
    renderDancerCards(); renderSetupBoard();
  } else if (act === "apply-text") {
    const input = $("dancerEditors").querySelector(`input[data-text-idx="${idx}"]`);
    applyRouteText(d, input ? input.value : "");
  }
}

function onDancerCardInput(e) {
  const input = e.target.closest(".dancer-name");
  if (!input) return;
  const idx = parseInt(input.dataset.idx, 10);
  state.editor.dancers[idx].name = input.value;
}

function setActiveDancer(i) {
  state.activeDancer = i;
  renderDancerCards();
  renderSetupBoard();
}

function applyRouteText(d, text) {
  const tokens = text.trim().split(/[\s,;，；]+/).filter(Boolean);
  const coords = [];
  for (let i = 0; i < tokens.length; i += 2) {
    const x = Number(tokens[i]);
    const y = Number(tokens[i + 1]);
    if (!Number.isInteger(x) || !Number.isInteger(y)) {
      toast("坐标格式应为整数，例如 0,1 1,1", "error"); return;
    }
    coords.push([x, y]);
  }
  if (coords.length === 0) { toast("没有解析到坐标", "error"); return; }
  if (coords.length > 6) { toast("每条路线至多 5 段（6 个地标点）", "error"); return; }
  for (let i = 1; i < coords.length; i++) {
    const [x1, y1] = coords[i - 1], [x2, y2] = coords[i];
    if (Math.abs(x1 - x2) + Math.abs(y1 - y2) !== 1) {
      toast(`第 ${i} 段 ${coord(coords[i - 1])}→${coord(coords[i])} 不是横竖相邻`, "error"); return;
    }
    if (x2 < 0 || y2 < 0 || x2 >= state.editor.cols || y2 >= state.editor.rows) {
      toast(`坐标 ${coord(coords[i])} 超出当前网格范围`, "error"); return;
    }
  }
  d.route = coords;
  renderDancerCards();
  renderSetupBoard();
  toast(`${d.name || "该舞者"} 路线已应用：${Math.max(0, coords.length - 1)} 段`);
}

function onSetupBoardClick(e) {
  const cell = e.target.closest(".cell");
  if (!cell) return;
  const x = parseInt(cell.dataset.x, 10);
  const y = parseInt(cell.dataset.y, 10);
  const d = activeEditorDancer();
  const route = d.route;

  // 点中最后一个地标 -> 撤销末点
  const last = route[route.length - 1];
  if (last && last[0] === x && last[1] === y) {
    route.pop();
    renderDancerCards(); renderSetupBoard();
    return;
  }
  if (route.length >= 6) { toast("每条路线最多 5 段（6 个地标点），请先撤销", "error"); return; }
  if (route.length > 0) {
    const prev = route[route.length - 1];
    if (Math.abs(prev[0] - x) + Math.abs(prev[1] - y) !== 1) {
      toast(`下一点必须与末点 ${coord(prev)} 横竖相邻`, "error");
      return;
    }
  }
  route.push([x, y]);
  renderDancerCards();
  renderSetupBoard();
}

function collectConfig() {
  const e = state.editor;
  return {
    beat_limit: parseInt($("cfgBeatLimit").value, 10),
    strategy: document.querySelector('input[name="cfgStrategy"]:checked').value,
    grid: { cols: e.cols, rows: e.rows },
    dancers: e.dancers.map((d, i) => ({
      id: d.id,
      name: d.name && d.name.trim() ? d.name.trim() : ORDINALS[i],
      route: d.route,
    })),
  };
}

async function createSession() {
  const cfg = collectConfig();
  const errBox = $("cfgError");
  errBox.hidden = true;
  const btn = $("btnCreate");
  btn.disabled = true;
  btn.textContent = "正在计算拍表…";
  try {
    const dto = await api("/api/sessions", { method: "POST", body: JSON.stringify(cfg) });
    state.session = dto;
    state.playGen++;
    state.playing = false;
    state.pvIndex = dto.plan && dto.plan.beats.length ? -1 : -1;
    state.arrived = new Set();
    state.pendingKey = null;
    enterRehearsal(dto);
    if (dto.status === "stopped") {
      toast(`初始排法无解：${dto.stop_reason === "no_solution" ? "路线存在无法解开的交错/占位" : "限拍不足"}`, "error");
    } else {
      toast(`拍表已生成：${dto.plan.length} 拍，跟进步共 ${dto.plan.follow_total} 步`);
    }
  } catch (err) {
    errBox.textContent = err.message;
    errBox.hidden = false;
    toast("配置未通过校验", "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "生成拍表并开始排练 →";
  }
}

/* ============================================================
 * 二、通用棋盘绘制
 * ============================================================ */

function boardMarkup({ cols, rows, cell, interactive }) {
  let cells = "";
  if (interactive) {
    for (let y = 0; y < rows; y++) {
      for (let x = 0; x < cols; x++) {
        cells += `<button type="button" class="cell" data-x="${x}" data-y="${y}" aria-label="地标 ${x},${y}">` +
          `<span class="coord">${x},${y}</span></button>`;
      }
    }
    cells = `<div class="cell-layer">${cells}</div>`;
  }
  const pxW = cols * cell, pxH = rows * cell;
  return `<div class="board" style="--cols:${cols};--rows:${rows};--cell:${cell}px;width:${pxW}px;height:${pxH}px">` +
    `<svg class="route-svg" width="${pxW}" height="${pxH}" viewBox="0 0 ${pxW} ${pxH}"></svg>` +
    cells + `<div class="token-layer"></div></div>`;
}

function centerOf(p, cell) {
  return [p[0] * cell + cell / 2, p[1] * cell + cell / 2];
}

function svgEl(name, attrs) {
  const node = document.createElementNS(SVG_NS, name);
  for (const [k, v] of Object.entries(attrs || {})) node.setAttribute(k, v);
  return node;
}

function drawSetupBoard() {
  const host = $("setupBoard");
  const e = state.editor;
  host.innerHTML = boardMarkup({ cols: e.cols, rows: e.rows, cell: SETUP_CELL, interactive: true });
  const board = host.querySelector(".board");
  const svg = board.querySelector(".route-svg");

  // 先画非当前舞者的路线，再画当前舞者
  const order = e.dancers.map((_, i) => i)
    .filter((i) => i !== state.activeDancer)
    .concat([state.activeDancer]);
  for (const i of order) {
    const d = e.dancers[i];
    if (!d || d.route.length === 0) continue;
    drawRouteOnSvg(svg, d.route, COLORS[i % COLORS.length], SETUP_CELL, {
      active: i === state.activeDancer,
      markers: false,
    });
  }

  // 已使用地标格高亮
  const used = new Set();
  e.dancers.forEach((d) => d.route.forEach((p) => used.add(`${p[0]},${p[1]}`)));
  board.querySelectorAll(".cell").forEach((c) => {
    if (used.has(`${c.dataset.x},${c.dataset.y}`)) c.classList.add("waypoint");
  });
}

function renderSetupBoard() { drawSetupBoard(); }

function renderSetupLegend() {
  $("setupLegend").innerHTML = state.editor.dancers.map((d, i) =>
    `<span class="legend-item"><span class="legend-dot" style="background:${COLORS[i % COLORS.length]}"></span>${escapeHtml(d.name || ORDINALS[i])}</span>`
  ).join("");
}

function drawRouteOnSvg(svg, route, color, cell, opts = {}) {
  const pts = route.map((p) => centerOf(p, cell));
  if (pts.length >= 2) {
    svg.appendChild(svgEl("polyline", {
      points: pts.map((p) => p.join(",")).join(" "),
      class: "route-base",
      stroke: color,
      "stroke-width": opts.active ? 4.5 : 3,
      opacity: opts.active ? 0.55 : 0.25,
    }));
  }
  route.forEach((p, idx) => {
    const [cx, cy] = centerOf(p, cell);
    svg.appendChild(svgEl("circle", {
      cx, cy, r: opts.active ? 8 : 6.5, fill: color, class: "wp-circle",
    }));
    const text = svgEl("text", { x: cx, y: cy + 0.5, class: "wp-text" });
    text.textContent = String(idx + 1);
    svg.appendChild(text);
  });
}

/* ============================================================
 * 三、排练视图：舞台 / 拍导航
 * ============================================================ */

const stageView = { board: null, svg: null, edgeLayer: null, tokens: new Map() };

function enterRehearsal(s) {
  $("setupView").hidden = true;
  $("rehearseView").hidden = false;
  $("topActions").hidden = false;
  $("rehStrategy").value = s.strategy;
  mountStage(s);
  renderAllRehearsal(s);
  safeScrollTop();
  // 入场：先显示拍前实到，再滑到新拍表第一拍的终点
  if (s.plan && s.plan.beats.length) {
    const gen = state.playGen;
    setTimeout(() => {
      if (gen === state.playGen && state.session && state.session.session_id === s.session_id
          && state.pvIndex === -1 && !state.playing) {
        state.pvIndex = 0;
        renderStageView();
      }
    }, 420);
  }
}

function safeScrollTop() {
  try { window.scrollTo({ top: 0, behavior: "smooth" }); } catch (_) { window.scrollTo(0, 0); }
}

function mountStage(s) {
  const host = $("stageBoard");
  host.innerHTML = boardMarkup({ cols: s.grid.cols, rows: s.grid.rows, cell: STAGE_CELL, interactive: false });
  const board = host.querySelector(".board");
  stageView.board = board;
  const svg = board.querySelector(".route-svg");
  stageView.svg = svg;

  // 箭头 marker（每人一色）
  const defs = svgEl("defs", {});
  s.dancers.forEach((d) => {
    const marker = svgEl("marker", {
      id: `arrow-${d.id}`, viewBox: "0 0 10 10", refX: "8", refY: "5",
      markerWidth: "7", markerHeight: "7", orient: "auto-start-reverse",
    });
    marker.appendChild(svgEl("path", { d: "M0,0 L10,5 L0,10 z", fill: d.color }));
    defs.appendChild(marker);
  });
  svg.appendChild(defs);

  // 全路线淡底
  s.dancers.forEach((d) => drawRouteOnSvg(svg, d.route, d.color, STAGE_CELL, { active: false }));

  const edgeLayer = svgEl("g", { id: "edgeLayer" });
  svg.appendChild(edgeLayer);
  stageView.edgeLayer = edgeLayer;

  const layer = board.querySelector(".token-layer");
  layer.innerHTML = "";
  stageView.tokens.clear();
  s.dancers.forEach((d) => {
    const t = document.createElement("div");
    t.className = "token";
    t.dataset.id = d.id;
    t.style.setProperty("--token-color", d.color);
    t.innerHTML =
      `<div class="token-body"><span>${escapeHtml((d.name || "?").slice(0, 1))}</span>` +
      `<span class="token-follow-tag">跟步</span></div>` +
      `<span class="token-name-tag">${escapeHtml(d.name)}</span>`;
    layer.appendChild(t);
    stageView.tokens.set(d.id, t);
  });
  renderStageView();
}

function viewedBeat(s) {
  if (s.plan && s.plan.beats.length && state.pvIndex >= 0) {
    return s.plan.beats[Math.min(state.pvIndex, s.plan.beats.length - 1)];
  }
  return null;
}

function renderStageView() {
  const s = state.session;
  if (!s || !stageView.board) return;
  const beat = viewedBeat(s);
  const positions = beat ? beat.positions_after : s.positions;

  for (const d of s.dancers) {
    const t = stageView.tokens.get(d.id);
    if (!t) continue;
    const [x, y] = positions[d.id] || s.positions[d.id];
    t.style.transform = `translate(${x * STAGE_CELL}px, ${y * STAGE_CELL}px)`;
    const step = beat && beat.moves[d.id];
    t.classList.toggle("following", !!(step && step.follow));
  }

  stageView.edgeLayer.innerHTML = "";
  if (beat) {
    for (const did of Object.keys(beat.moves)) {
      const step = beat.moves[did];
      const color = s.colors[did] || "#6366f1";
      drawMoveEdge(stageView.edgeLayer, step, color);
    }
  }
  stageView.board.querySelectorAll(".collision-flag").forEach((n) => n.remove());
  updatePvLabel(s, beat);
  highlightViewingRow();
}

function drawMoveEdge(group, step, color) {
  const c1 = centerOf(step.from, STAGE_CELL);
  const c2 = centerOf(step.to, STAGE_CELL);
  const dx = c2[0] - c1[0], dy = c2[1] - c1[1];
  const len = Math.hypot(dx, dy) || 1;
  const ux = dx / len, uy = dy / len;
  const trim = 24;
  const a = [c1[0] + ux * trim, c1[1] + uy * trim];
  const b = [c2[0] - ux * trim, c2[1] - uy * trim];
  const points = `${a[0]},${a[1]} ${b[0]},${b[1]}`;

  if (step.follow) {
    group.appendChild(svgEl("polyline", {
      points, class: "route-edge follow-edge", stroke: "#fbbf24",
    }));
  }
  group.appendChild(svgEl("polyline", {
    points, class: "route-edge", stroke: color,
    "marker-end": `url(#arrow-${step.dancer})`,
  }));
  if (step.follow) {
    group.appendChild(svgEl("polyline", {
      points, class: "route-edge follow-core",
    }));
  }
}

function showCollisionFlags(clashes) {
  if (!stageView.board || !Array.isArray(clashes)) return;
  clashes.forEach((c) => {
    const [x, y] = c.cell;
    const flag = document.createElement("div");
    flag.className = "collision-flag";
    flag.style.transform = `translate(${x * STAGE_CELL}px, ${y * STAGE_CELL}px)`;
    flag.innerHTML = "<span>!</span>";
    stageView.board.querySelector(".token-layer").appendChild(flag);
    setTimeout(() => flag.remove(), 2800);
  });
}

function updatePvLabel(s, beat) {
  const label = $("pvLabel");
  const prev = $("pvPrev"), next = $("pvNext"), play = $("pvPlay"), pending = $("pvPending");
  const hasPlan = !!(s.plan && s.plan.beats.length);
  prev.disabled = !hasPlan || state.pvIndex <= -1;
  next.disabled = !hasPlan || state.pvIndex >= s.plan.beats.length - 1;
  play.disabled = !hasPlan;
  pending.disabled = !hasPlan;
  $("stageSubtitle").textContent = `网格 ${s.grid.cols}×${s.grid.rows} · 路线圆点数字为地标序号`;

  if (!hasPlan) {
    if (s.status === "completed") label.textContent = "全员已站齐（最终实到）";
    else label.textContent = `停练：${reasonText(s.stop_reason)}（实到位置）`;
    return;
  }
  const K = s.plan.beats.length;
  if (state.pvIndex === -1) {
    label.textContent = `拍前 · 第 ${s.beat} 拍后实到位置`;
  } else {
    const i = state.pvIndex;
    const abs = s.beat + i + 1;
    const tail = i === K - 1 ? " · 🎯 站齐拍" : "";
    label.textContent = `第 ${abs} 拍（排法 ${i + 1}/${K}）${tail}`;
  }
  play.textContent = state.playing ? "⏸ 暂停" : "▶ 连播";
}

function stopPlay() {
  state.playing = false;
  state.playGen++;
  if (state.session) updatePvLabel(state.session, viewedBeat(state.session));
}

async function playPreview() {
  if (state.playing) { stopPlay(); return; }
  const s = state.session;
  if (!s || !s.plan || !s.plan.beats.length) return;
  const gen = ++state.playGen;
  state.playing = true;
  updatePvLabel(s, null);
  state.pvIndex = -1;
  renderStageView();
  await sleep(450);
  const K = s.plan.beats.length;
  for (let i = 0; i < K; i++) {
    if (gen !== state.playGen || !state.playing) break;
    state.pvIndex = i;
    renderStageView();
    await sleep(950);
  }
  if (gen === state.playGen) {
    state.playing = false;
    updatePvLabel(state.session, viewedBeat(state.session));
  }
}

/* ============================================================
 * 四、回报面板 / 拍表 / 记录 / 状态
 * ============================================================ */

function renderAllRehearsal(s) {
  renderReportPanel(s);
  renderBeatTable(s);
  renderHistory(s);
  renderMeta(s);
  renderBanner(s);
  renderStatusPill(s);
  renderStageView();
}

function renderStatusPill(s) {
  const pill = $("statusPill");
  pill.className = "status-pill " + s.status;
  if (s.status === "running") {
    pill.textContent = `排练中 · 已记 ${s.beat}/${s.beat_limit} 拍 · ${strategyText(s)}`;
  } else if (s.status === "completed") {
    pill.textContent = `✅ 已站齐 · 共记录 ${s.beat} 拍`;
  } else {
    pill.textContent = `⛔ 已停练 · ${reasonText(s.stop_reason)}`;
  }
}

function renderBanner(s) {
  const banner = $("stageBanner");
  banner.hidden = false;
  if (s.status === "completed") {
    banner.className = "banner ok";
    banner.textContent = `🎉 有效回报后全员已走完各自路线，于第 ${s.beat} 拍正式站齐！`;
  } else if (s.status === "stopped") {
    banner.className = "banner stop";
    const positions = s.dancers.map((d) => `${d.name}${coord(s.positions[d.id])}`).join("、");
    const why = s.stop_reason === "beat_limit"
      ? `已用满限拍 ${s.beat_limit} 拍（已记 ${s.beat} 拍），从实到位置重排仍无法在余拍内站齐`
      : "从当前实到位置出发，现有路线在「拍末不同格、禁止迎面交错」规则下不存在合法排法";
    banner.innerHTML = `<strong>停练：${why}。</strong><br>实到位置：${escapeHtml(positions)}。`;
  } else {
    banner.className = "banner info";
    const plan = s.plan;
    banner.textContent = plan
      ? `当前待报第 ${s.beat + 1} 拍；本排法共 ${plan.length} 拍，预计第 ${plan.formation_beat_abs} 拍站齐，其中跟进步 ${plan.follow_total} 步。`
      : "等待生成拍表…";
  }
}

function renderMeta(s) {
  const planFollow = s.plan ? s.plan.follow_total : "—";
  $("sessionMeta").innerHTML = `
    <span>会话：<b>${s.session_id}</b></span>
    <span>排法：<b>${strategyText(s)}</b></span>
    <span>已记录拍数：<b>${s.beat}</b> / ${s.beat_limit}</span>
    <span>剩余限拍：<b>${s.remaining_beats}</b></span>
    <span>人数：<b>${s.dancers.length}</b></span>
    <span>当前拍表跟步：<b>${planFollow}</b></span>`;
}

function renderReportPanel(s) {
  const box = $("reportChecks");
  const submit = $("btnSubmit");
  const collision = $("btnCollision");
  const label = $("pendingBeatLabel");

  if (s.status !== "running" || !s.plan || !s.plan.beats.length) {
    box.innerHTML = `<div class="hint" style="padding:8px 2px">${
      s.status === "completed" ? "排练已完成，无需再回报。" : "排练已停练，请查看舞台上的实到位置。"
    }</div>`;
    submit.disabled = true;
    collision.disabled = true;
    label.textContent = s.status === "completed" ? "全员站齐" : "已停练";
    return;
  }
  submit.disabled = false;
  collision.disabled = false;

  const beat = s.plan.beats[0];
  const key = `${s.session_id}:${s.beat}:${beat.abs_no}`;
  if (state.pendingKey !== key) {
    state.pendingKey = key;
    state.arrived = new Set(s.dancers.map((d) => d.id)); // 新拍默认全员按表到位
  }
  // 清理已不存在的 id
  for (const id of [...state.arrived]) if (!s.dancers.some((d) => d.id === id)) state.arrived.delete(id);

  label.innerHTML = `待回报 <strong>第 ${beat.abs_no} 拍</strong>（拍内第 1/${s.plan.length} 拍）· ` +
    (beat.follow_dancers.length
      ? `本拍含 <span class="badge badge-follow">${beat.follow_dancers.length} 个跟进步</span>`
      : "本拍无跟进步");

  box.innerHTML = s.dancers.map((d) => {
    const step = beat.moves[d.id];
    const checked = state.arrived.has(d.id) ? "checked" : "";
    const action = step
      ? `走第 ${step.seg} 段 ${coord(step.from)} → ${coord(step.to)}` +
        (step.follow ? `<span class="badge badge-follow">跟步·靠 ${step.depends_on.map((id) => nameOf(s, id)).join("/")} 腾位</span>` : "")
      : `原地等 @ ${coord(s.positions[d.id])}`;
    return `
      <label class="check-row ${state.arrived.has(d.id) ? "" : "is-unchecked"}">
        <input type="checkbox" data-id="${d.id}" ${checked}>
        <span class="dot" style="background:${d.color}"></span>
        <span class="check-name">${escapeHtml(d.name)}</span>
        <span class="check-action">${action}</span>
      </label>`;
  }).join("");
}

function nameOf(s, id) {
  const d = s.dancers.find((x) => x.id === id);
  return d ? d.name : id;
}

function renderBeatTable(s) {
  const table = $("beatTable");
  const head = `<thead><tr>
      <th class="beat-col">拍号</th>
      ${s.dancers.map((d) => `<th class="dancer-col"><span class="legend-dot" style="background:${d.color}"></span> ${escapeHtml(d.name)}</th>`).join("")}
      <th class="mark-col">跟进步 / 站齐标记</th>
    </tr></thead>`;

  const rows = [];

  // 已记录拍
  for (const rec of s.history) {
    const row = rec.row;
    const cells = s.dancers.map((d) => {
      const step = row.moves[d.id];
      if (step) {
        const confirmed = rec.confirmed_moves.includes(d.id);
        const mark = confirmed
          ? `<div class="arrival-mark yes">✓ 按表到位</div>`
          : `<div class="arrival-mark no">✗ 未走·留原地</div>`;
        return `<td><div class="action-chip ${step.follow ? "move-follow" : ""}">
            <span class="seg">走第${step.seg}段${step.follow ? ' <span class="badge badge-follow">跟</span>' : ""}</span>
            <span class="coords">${coord(step.from)}→${coord(step.to)}</span>${mark}</div></td>`;
      }
      const confirmedWait = rec.arrived.includes(d.id);
      return `<td><span class="wait-chip">原地等</span>${confirmedWait ? '<div class="arrival-mark yes">✓ 已确认</div>' : ""}</td>`;
    }).join("");
    const marks = [];
    if (row.follow_dancers.length) {
      marks.push(`<span class="badge badge-follow">跟步：${row.follow_dancers.map((id) => escapeHtml(nameOf(s, id))).join("、")}</span>`);
    }
    marks.push(`<span class="badge badge-recorded">已记录</span>`);
    rows.push(`<tr class="row-recorded" data-record-beat="${rec.beat}">
        <td class="beat-no-cell">第${rec.beat}拍<span class="abs">已记录</span></td>${cells}
        <td><div class="mark-cell">${marks.join("")}</div></td></tr>`);
  }

  // 当前待报 + 未来拍
  if (s.plan && s.plan.beats.length) {
    s.plan.beats.forEach((b, i) => {
      const isPending = i === 0;
      const isFormation = i === s.plan.beats.length - 1;
      const cls = [
        isPending ? "row-pending" : "",
        isFormation ? "row-formation" : "",
        `data-pv="${i}"`,
      ].join(" ");
      const cells = s.dancers.map((d) => {
        const step = b.moves[d.id];
        if (step) {
          return `<td><div class="action-chip ${step.follow ? "move-follow" : ""}">
              <span class="seg">走第${step.seg}段${step.follow ? ' <span class="badge badge-follow">跟</span>' : ""}</span>
              <span class="coords">${coord(step.from)}→${coord(step.to)}</span></div></td>`;
        }
        return `<td><span class="wait-chip">原地等 @${coord(b.positions_before[d.id])}</span></td>`;
      }).join("");
      const marks = [];
      if (b.follow_dancers.length) {
        marks.push(`<span class="badge badge-follow" title="落点在拍初由同拍移动者腾位">跟步：${b.follow_dancers.map((id) => escapeHtml(nameOf(s, id))).join("、")}</span>`);
      } else {
        marks.push(`<span class="hint">无跟步</span>`);
      }
      if (isFormation) marks.push(`<span class="badge badge-formation">🎯 站齐拍（第${b.abs_no}拍）</span>`);
      if (isPending) marks.push(`<span class="badge badge-pending">本拍待回报</span>`);
      rows.push(`<tr class="${cls}" data-pv-index="${i}">
          <td class="beat-no-cell">第${b.abs_no}拍<span class="abs">排法第${b.no}拍</span></td>${cells}
          <td><div class="mark-cell">${marks.join("")}</div></td></tr>`);
    });
  } else if (!s.history.length) {
    rows.push(`<tr><td colspan="${s.dancers.length + 2}" class="hint" style="padding:22px">当前没有可执行的拍表（${s.status === "stopped" ? reasonText(s.stop_reason) : "已结束"}）。</td></tr>`);
  }

  table.innerHTML = head + `<tbody>${rows.join("")}</tbody>`;
  highlightViewingRow();
}

function highlightViewingRow() {
  if (!state.session) return;
  document.querySelectorAll("#beatTable tr[data-pv-index]").forEach((tr) => {
    const i = parseInt(tr.dataset.pvIndex, 10);
    tr.classList.toggle("row-viewing", state.pvIndex === i);
  });
}

function renderHistory(s) {
  const host = $("historyList");
  const cards = [];
  for (const rec of [...s.history].reverse()) {
    const chips = s.dancers.map((d) => {
      const step = rec.row.moves[d.id];
      if (step && rec.confirmed_moves.includes(d.id)) {
        return `<span class="log-dancer-chip confirm">${escapeHtml(d.name)}：走第${step.seg}段 ✓</span>`;
      }
      if (step) {
        return `<span class="log-dancer-chip miss">${escapeHtml(d.name)}：未到位，留原地</span>`;
      }
      return `<span class="log-dancer-chip">${escapeHtml(d.name)}：原地等</span>`;
    }).join("");
    cards.push(`<div class="log-card">
      <div class="log-title-line"><span class="badge badge-ok">有效回报</span>第 ${rec.beat} 拍已记录
        <span class="log-meta">${formatTime(rec.at)}</span></div>
      <div class="log-dancers">${chips}</div></div>`);
  }
  for (const ev of [...s.events].reverse()) {
    if (ev.kind === "collision_rollback") {
      const clash = (ev.clashes || []).map((c) => `${coord(c.cell)}：${c.dancers.map((id) => nameOf(s, id)).join("/")}`).join("；");
      cards.push(`<div class="log-card collision">
        <div class="log-title-line"><span class="badge" style="background:#fee2e2;color:#991b1b;border:1px solid #fecaca">撞位退回</span>第 ${ev.beat} 拍未入账
          <span class="log-meta">${formatTime(ev.at)}</span></div>
        <div>${escapeHtml(ev.message)}</div>${clash ? `<div class="log-meta" style="margin-top:4px">冲突格：${escapeHtml(clash)}</div>` : ""}
      </div>`);
    } else if (ev.kind === "stopped") {
      cards.push(`<div class="log-card collision">
        <div class="log-title-line"><span class="badge" style="background:#fee2e2;color:#991b1b;border:1px solid #fecaca">停练</span>${escapeHtml(ev.message || "余拍无解，已停练并显示实到位置")}</div>
      </div>`);
    }
  }
  host.innerHTML = cards.length ? cards.join("") : `<div class="hint">暂无回报记录。提交第一拍后，这里会列出每拍的到位情况与撞位退回事件。</div>`;
}

function formatTime(iso) {
  try { return new Date(iso).toLocaleTimeString("zh-CN", { hour12: false }); } catch (_) { return ""; }
}

function showFeedback(text, kind = "info") {
  const box = $("reportFeedback");
  box.className = "feedback show " + kind;
  box.textContent = text;
}

function escapeHtml(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}
function escapeAttr(s) { return escapeHtml(s); }

/* ============================================================
 * 五、排练视图事件与回报提交
 * ============================================================ */

function bindRehearsalEvents() {
  $("pvPrev").addEventListener("click", () => {
    stopPlay();
    const s = state.session;
    if (!s?.plan?.beats?.length) return;
    state.pvIndex = Math.max(-1, state.pvIndex - 1);
    renderStageView();
  });
  $("pvNext").addEventListener("click", () => {
    stopPlay();
    const s = state.session;
    if (!s?.plan?.beats?.length) return;
    state.pvIndex = Math.min(s.plan.beats.length - 1, state.pvIndex + 1);
    renderStageView();
  });
  $("pvPlay").addEventListener("click", playPreview);
  $("pvPending").addEventListener("click", () => {
    stopPlay();
    state.pvIndex = -1;
    renderStageView();
  });

  $("beatTable").addEventListener("click", (e) => {
    const tr = e.target.closest("tr[data-pv-index]");
    if (!tr) return;
    stopPlay();
    state.pvIndex = parseInt(tr.dataset.pvIndex, 10);
    renderStageView();
  });

  $("reportChecks").addEventListener("change", (e) => {
    const cb = e.target.closest('input[type="checkbox"][data-id]');
    if (!cb) return;
    if (cb.checked) state.arrived.add(cb.dataset.id);
    else state.arrived.delete(cb.dataset.id);
    cb.closest(".check-row").classList.toggle("is-unchecked", !cb.checked);
  });

  $("btnSubmit").addEventListener("click", () => submitReport(false));
  $("btnCollision").addEventListener("click", () => submitReport(true));

  $("rehStrategy").addEventListener("change", switchStrategy);
  $("btnRestartTop").addEventListener("click", restartSession);
  $("btnNewTop").addEventListener("click", () => {
    $("rehearseView").hidden = true;
    $("setupView").hidden = false;
    $("topActions").hidden = true;
    stopPlay();
    safeScrollTop();
  });
}

function currentArrivedFromDom() {
  return [...document.querySelectorAll('#reportChecks input[type="checkbox"][data-id]')]
    .filter((cb) => cb.checked)
    .map((cb) => cb.dataset.id);
}

function syncReportButtons() {
  const s = state.session;
  const active = !!(s && s.status === "running" && s.plan && s.plan.beats.length);
  $("btnSubmit").disabled = !active;
  $("btnCollision").disabled = !active;
}

async function submitReport(explicitCollision = false) {
  // 防御：若被直接当作事件监听器绑定，首参可能是 MouseEvent。
  if (typeof explicitCollision !== "boolean") explicitCollision = false;
  const s = state.session;
  if (!s) return;
  if (s.status !== "running" || !s.plan || !s.plan.beats.length) {
    toast("当前没有待回报的拍", "error"); return;
  }
  const btn = explicitCollision ? $("btnCollision") : $("btnSubmit");
  btn.disabled = true;
  try {
    const body = {
      report_id: newReportId(),
      beat: s.beat + 1,
      arrived: currentArrivedFromDom(),
      collision: explicitCollision,
    };
    const data = await api(`/api/sessions/${s.session_id}/reports`, {
      method: "POST", body: JSON.stringify(body),
    });

    if (data.duplicate) {
      showFeedback(data.message, "info");
      toast("重复回报未推进");
      return;
    }

    if (data.rolled_back) {
      state.session = data.session;
      renderHistory(data.session);
      renderStatusPill(data.session);
      showFeedback(data.message, "rollback");
      toast("撞位回报已退回，拍数与站位照旧", "error");
      showCollisionFlags(data.clashes);
      return;
    }

    // 有效回报：服务端已推进拍数并重排
    state.session = data.session;
    state.playGen++;
    state.playing = false;
    state.pendingKey = null; // 强制按新待报拍重置勾选
    state.pvIndex = -1;
    mountStage(data.session);
    renderAllRehearsal(data.session);
    showFeedback(data.message, data.session.status === "stopped" ? "rollback" : "ok");
    if (data.session.status === "stopped") {
      toast("余拍无解，已停练并显示实到位置", "error");
    } else if (data.session.status === "completed") {
      toast("全员站齐！", "ok");
    } else {
      toast(data.message, "ok");
      // 入场动画：先展示实到，再滑到新拍表第一拍的终点
      const dto = data.session;
      if (dto.plan && dto.plan.beats.length) {
        setTimeout(() => {
          if (state.session && state.session.session_id === dto.session_id && state.pvIndex === -1) {
            state.pvIndex = 0;
            renderStageView();
          }
        }, 380);
      }
    }
  } catch (err) {
    showFeedback(`回报失败：${err.message}`, "rollback");
    toast(err.message, "error");
  } finally {
    syncReportButtons();
  }
}

async function switchStrategy() {
  const s = state.session;
  if (!s) return;
  const select = $("rehStrategy");
  const next = select.value;
  try {
    const data = await api(`/api/sessions/${s.session_id}/strategy`, {
      method: "POST", body: JSON.stringify({ strategy: next }),
    });
    if (!data.strategy_applied) {
      select.value = s.strategy;
      showFeedback(data.notice || "该排法在剩余限拍内无解，已保留原拍表。", "info");
      toast("新排法在余拍内无解，保留原拍表", "error");
      return;
    }
    state.session = data.session;
    state.playGen++;
    state.playing = false;
    state.pendingKey = null;
    state.pvIndex = -1;
    mountStage(data.session);
    renderAllRehearsal(data.session);
    showFeedback(`已切换为「${strategyText(data.session)}」并从实到位置重排余拍。`, "ok");
    toast("排法已切换并重排");
  } catch (err) {
    select.value = s.strategy;
    toast(err.message, "error");
  }
}

async function restartSession() {
  const s = state.session;
  if (!s) return;
  try {
    const data = await api(`/api/sessions/${s.session_id}/restart`, { method: "POST" });
    state.session = data.session;
    state.playGen++;
    state.playing = false;
    state.pendingKey = null;
    state.arrived = new Set();
    state.pvIndex = -1;
    $("rehStrategy").value = data.session.strategy;
    mountStage(data.session);
    renderAllRehearsal(data.session);
    showFeedback(data.message + " 拍数与站位已重置。", "info");
    toast("已按原配置重开");
  } catch (err) {
    toast(err.message, "error");
  }
}

/* ============================================================
 * 启动
 * ============================================================ */

document.addEventListener("DOMContentLoaded", () => {
  initEditor();
  bindRehearsalEvents();
  fetch("/api/health").catch(() => { /* 页面仍可打开，API 异常时操作会报错 */ });
});
