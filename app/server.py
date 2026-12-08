"""Flask 入口：页面与 JSON API。

启动（本地自测）：
    PYTHONPATH=/tmp/pylibs python3 -m app.server
容器内由 gunicorn 加载 ``app.server:app``。
"""

from __future__ import annotations

import os
import uuid
from typing import Any

from flask import Flask, jsonify, render_template, request

from .engine import store, session_dto
from .planner import ConfigError

app = Flask(__name__)


@app.get("/")
def index() -> str:
    return render_template("index.html")


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"ok": True, "service": "dance-rehearsal", "version": "1.0.0"}


@app.post("/api/sessions")
def create_session():
    raw = request.get_json(silent=True)
    try:
        sess = store.create(raw if isinstance(raw, dict) else {})
    except ConfigError as exc:
        return jsonify({"error": "config_invalid", "messages": exc.messages}), 400
    return jsonify(session_dto(sess)), 201


@app.get("/api/sessions/<sid>")
def get_session(sid: str):
    sess = store.get(sid)
    if sess is None:
        return jsonify({"error": "not_found", "message": "会话不存在或已随进程重启消失。"}), 404
    return jsonify(session_dto(sess))


@app.post("/api/sessions/<sid>/reports")
def submit_report(sid: str):
    try:
        sess = store.require(sid)
    except KeyError:
        return jsonify({"error": "not_found", "message": "会话不存在或已随进程重启消失。"}), 404

    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify({"error": "bad_request", "message": "请求体必须是 JSON 对象。"}), 400

    report_id = payload.get("report_id") or uuid.uuid4().hex
    beat_no = payload.get("beat")
    arrived = payload.get("arrived", [])
    collision = bool(payload.get("collision", False))

    if not isinstance(arrived, list) or not all(isinstance(d, str) for d in arrived):
        return jsonify({"error": "bad_request", "message": "arrived 必须是舞者 id 字符串数组。"}), 400
    if beat_no is not None and not isinstance(beat_no, int):
        return jsonify({"error": "bad_request", "message": "beat 必须是整数拍号。"}), 400

    result = store.submit_report(
        sid,
        report_id=str(report_id),
        beat_no=beat_no,
        arrived=arrived,
        collision=collision,
    )

    status_code = 200
    if result.get("error") in ("beat_mismatch", "unknown_dancer"):
        status_code = 409 if result["error"] == "beat_mismatch" else 400
    return jsonify(result), status_code


@app.post("/api/sessions/<sid>/strategy")
def switch_strategy(sid: str):
    try:
        sess = store.require(sid)
    except KeyError:
        return jsonify({"error": "not_found", "message": "会话不存在。"}), 404

    payload = request.get_json(silent=True) or {}
    strategy = payload.get("strategy")
    try:
        updated, applied, notice = store.set_strategy(sid, strategy)
    except ConfigError as exc:
        return jsonify({"error": "config_invalid", "messages": exc.messages}), 400
    return jsonify({
        "strategy_applied": applied,
        "notice": notice,
        "session": session_dto(updated),
    })


@app.post("/api/sessions/<sid>/restart")
def restart_session(sid: str):
    try:
        sess = store.restart(sid)
    except KeyError:
        return jsonify({"error": "not_found", "message": "会话不存在。"}), 404
    return jsonify({"message": "已按原配置重开。", "session": session_dto(sess)})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    app.run(host="0.0.0.0", port=port, debug=False)
