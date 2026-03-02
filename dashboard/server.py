from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

ROOT_DIR = Path(__file__).resolve().parents[1]
PROGRESS_RE = re.compile(r"进度:\s*(\d+)\s*/\s*(\d+)")
MAX_LOG_LINES = 5000
MAX_TASK_HISTORY = 80

TASKS: dict[str, "RunTask"] = {}
TASKS_LOCK = threading.Lock()
FALLBACK_STRATEGIES = [
    {
        "id": "limitup_pullback_hammer",
        "name": "涨停回踩低量下影",
        "description": "涨停后5日内先出现缩量下跌，再出现低量+下影线买点。",
    },
    {
        "id": "limitup_reclaim_breakout",
        "name": "涨停回踩反包收复",
        "description": "涨停后缩量回踩，随后阳线收复前高并放量确认买点。",
    },
    {
        "id": "limitup_platform_breakout",
        "name": "涨停平台整理突破",
        "description": "涨停后进入低量窄幅平台，突破平台高点且量能放大时买入。",
    },
]


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


@dataclasses.dataclass
class RunTask:
    run_id: str
    command: list[str]
    output_dir: str
    status: str = "queued"
    started_at: str | None = None
    ended_at: str | None = None
    returncode: int | None = None
    progress_done: int = 0
    progress_total: int = 0
    error: str = ""
    stdout_lines: deque[str] = dataclasses.field(default_factory=lambda: deque(maxlen=MAX_LOG_LINES))
    stderr_lines: deque[str] = dataclasses.field(default_factory=lambda: deque(maxlen=MAX_LOG_LINES))
    process: subprocess.Popen | None = None
    lock: threading.Lock = dataclasses.field(default_factory=threading.Lock)

    def append_stdout(self, line: str) -> None:
        text = line.rstrip("\n")
        if not text:
            return
        with self.lock:
            self.stdout_lines.append(text)
            progress_match = PROGRESS_RE.search(text)
            if progress_match:
                self.progress_done = int(progress_match.group(1))
                self.progress_total = int(progress_match.group(2))

    def append_stderr(self, line: str) -> None:
        text = line.rstrip("\n")
        if not text:
            return
        with self.lock:
            self.stderr_lines.append(text)

    def to_dict(self) -> dict[str, Any]:
        with self.lock:
            return {
                "run_id": self.run_id,
                "status": self.status,
                "started_at": self.started_at,
                "ended_at": self.ended_at,
                "returncode": self.returncode,
                "output_dir": self.output_dir,
                "progress": {
                    "done": self.progress_done,
                    "total": self.progress_total,
                },
                "error": self.error,
                "command": " ".join(self.command),
            }

    def tail_logs(self, tail: int) -> dict[str, list[str]]:
        with self.lock:
            stdout_tail = list(self.stdout_lines)[-tail:]
            stderr_tail = list(self.stderr_lines)[-tail:]
        return {"stdout": stdout_tail, "stderr": stderr_tail}


def read_pipe_forever(stream, append_fn) -> None:
    try:
        for line in iter(stream.readline, ""):
            append_fn(line)
    finally:
        stream.close()


def execute_task(task: RunTask) -> None:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    if task.status == "canceled":
        task.ended_at = now_iso()
        task.returncode = -1
        return
    task.started_at = now_iso()
    task.status = "running"

    try:
        process = subprocess.Popen(
            task.command,
            cwd=ROOT_DIR,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        task.process = process

        stdout_thread = threading.Thread(target=read_pipe_forever, args=(process.stdout, task.append_stdout), daemon=True)
        stderr_thread = threading.Thread(target=read_pipe_forever, args=(process.stderr, task.append_stderr), daemon=True)
        stdout_thread.start()
        stderr_thread.start()

        returncode = process.wait()
        stdout_thread.join(timeout=2)
        stderr_thread.join(timeout=2)

        task.returncode = returncode
        if task.status != "canceled":
            task.status = "completed" if returncode == 0 else "failed"
    except Exception as exc:  # noqa: BLE001
        task.status = "failed"
        task.error = f"运行异常: {exc}"
        task.append_stderr(task.error)
    finally:
        task.ended_at = now_iso()


def parse_json_body(handler: SimpleHTTPRequestHandler) -> dict[str, Any]:
    content_length = int(handler.headers.get("Content-Length", "0"))
    if content_length <= 0:
        return {}
    raw = handler.rfile.read(content_length)
    if not raw:
        return {}
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def trim_text(value: str, limit: int = 12000) -> str:
    if len(value) <= limit:
        return value
    return f"...(truncated)...\n{value[-limit:]}"


def is_safe_relative_path(value: str) -> bool:
    text = str(value or "").strip().replace("\\", "/")
    if not text:
        return False
    if text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        return False
    parts = [p for p in text.split("/") if p not in {"", "."}]
    if not parts:
        return False
    return ".." not in parts


def cleanup_task_history() -> None:
    with TASKS_LOCK:
        if len(TASKS) <= MAX_TASK_HISTORY:
            return
        ordered = sorted(TASKS.values(), key=lambda x: x.started_at or x.ended_at or "")
        removable = len(TASKS) - MAX_TASK_HISTORY
        for task in ordered[:removable]:
            TASKS.pop(task.run_id, None)


def has_active_task() -> RunTask | None:
    with TASKS_LOCK:
        for task in TASKS.values():
            if task.status in {"queued", "running"}:
                return task
    return None


def load_strategy_catalog() -> list[dict[str, str]]:
    try:
        if str(ROOT_DIR) not in sys.path:
            sys.path.insert(0, str(ROOT_DIR))
        import limitup_strategy as strategy_module  # noqa: PLC0415

        rows = strategy_module.get_strategy_catalog()
        if isinstance(rows, list) and rows:
            return rows
    except Exception:
        pass
    return FALLBACK_STRATEGIES


def build_strategy_command(payload: dict[str, Any]) -> tuple[list[str], str]:
    symbols_file = str(payload.get("symbols_file") or "symbols.txt")
    output_dir = str(payload.get("output_dir") or "output")
    preset = str(payload.get("preset") or "relaxed")
    if preset not in {"strict", "medium", "relaxed"}:
        preset = "relaxed"
    data_source = str(payload.get("data_source") or "auto")
    if data_source not in {"auto", "em", "tx"}:
        data_source = "auto"
    strategy = str(payload.get("strategy") or "limitup_pullback_hammer").strip()
    valid_strategy_ids = {row.get("id", "") for row in load_strategy_catalog()}
    if strategy not in valid_strategy_ids:
        strategy = "limitup_pullback_hammer"
    workers = int(payload.get("workers") or 6)

    if not is_safe_relative_path(output_dir):
        raise ValueError(f"output_dir 非法: {output_dir}")
    if not symbols_file.strip():
        raise ValueError("symbols_file 不能为空")

    cmd = [
        sys.executable,
        "limitup_strategy.py",
        "--symbols-file",
        symbols_file,
        "--output-dir",
        output_dir,
        "--preset",
        preset,
        "--strategy",
        strategy,
        "--data-source",
        data_source,
        "--workers",
        str(max(1, workers)),
    ]

    start_date = str(payload.get("start_date") or "").strip()
    end_date = str(payload.get("end_date") or "").strip()
    if start_date:
        cmd.extend(["--start-date", start_date])
    if end_date:
        cmd.extend(["--end-date", end_date])

    max_symbols = payload.get("max_symbols")
    if max_symbols not in (None, "", 0, "0"):
        cmd.extend(["--max-symbols", str(int(max_symbols))])

    if bool(payload.get("refresh_cache")):
        cmd.append("--refresh-cache")

    return cmd, output_dir


def scan_output_dirs() -> list[dict[str, Any]]:
    outputs: list[dict[str, Any]] = []
    for path in sorted(ROOT_DIR.glob("output*")):
        if not path.is_dir():
            continue
        summary_path = path / "backtest_summary.json"
        row: dict[str, Any] = {
            "output_dir": path.name,
            "has_summary": summary_path.exists(),
            "updated_at": datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds"),
        }
        if summary_path.exists():
            try:
                summary = json.loads(summary_path.read_text(encoding="utf-8"))
                row.update(
                    {
                        "strategy_id": summary.get("strategy_id", ""),
                        "strategy_name": summary.get("strategy_name", ""),
                        "preset": summary.get("preset", ""),
                        "current_candidate_count": summary.get("current_candidate_count", 0),
                        "trade_count": summary.get("trade_count", 0),
                        "signal_count": summary.get("signal_count", 0),
                        "win_rate_pct": summary.get("win_rate_pct", 0.0),
                        "avg_return_pct": summary.get("avg_return_pct", 0.0),
                        "total_compound_return_pct": summary.get("total_compound_return_pct", 0.0),
                        "max_drawdown_pct": summary.get("max_drawdown_pct", 0.0),
                        "std_return_pct": summary.get("std_return_pct", 0.0),
                        "profit_factor": summary.get("profit_factor", 0.0),
                        "payoff_ratio": summary.get("payoff_ratio", 0.0),
                        "expectancy_pct": summary.get("expectancy_pct", 0.0),
                        "error_symbol_count": summary.get("error_symbol_count", 0),
                        "generated_at": summary.get("generated_at", ""),
                    }
                )
            except Exception as exc:  # noqa: BLE001
                row["summary_error"] = str(exc)
        outputs.append(row)

    outputs.sort(
        key=lambda x: (
            float(x.get("total_compound_return_pct", 0.0) or 0.0),
            float(x.get("win_rate_pct", 0.0) or 0.0),
            int(x.get("trade_count", 0) or 0),
        ),
        reverse=True,
    )
    for idx, row in enumerate(outputs, start=1):
        row["rank"] = idx
    return outputs


class DashboardHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT_DIR), **kwargs)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/health":
            self._send_json(200, {"ok": True, "time": now_iso()})
            return
        if path == "/api/strategies":
            self._send_json(200, {"ok": True, "strategies": load_strategy_catalog()})
            return
        if path == "/api/outputs":
            self._send_json(200, {"ok": True, "outputs": scan_output_dirs()})
            return
        if path.startswith("/api/run/"):
            self._handle_run_get(path, parsed.query)
            return

        super().do_GET()

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/run-default":
            self._run_default_sync()
            return
        if path == "/api/run":
            self._create_run_task()
            return
        if path.startswith("/api/run/") and path.endswith("/cancel"):
            self._cancel_run_task(path)
            return

        self._send_json(404, {"ok": False, "error": f"未知接口: {path}"})

    def _create_run_task(self) -> None:
        payload = parse_json_body(self)
        try:
            cmd, output_dir = build_strategy_command(payload)
        except Exception as exc:  # noqa: BLE001
            self._send_json(400, {"ok": False, "error": str(exc)})
            return

        run_id = uuid.uuid4().hex[:12]
        task = RunTask(run_id=run_id, command=cmd, output_dir=output_dir)
        with TASKS_LOCK:
            for active_task in TASKS.values():
                if active_task.status in {"queued", "running"}:
                    self._send_json(
                        409,
                        {
                            "ok": False,
                            "error": f"已有任务运行中: {active_task.run_id}",
                            "active_run_id": active_task.run_id,
                            "active_status": active_task.status,
                        },
                    )
                    return
            TASKS[run_id] = task
        cleanup_task_history()
        thread = threading.Thread(target=execute_task, args=(task,), daemon=True)
        thread.start()
        self._send_json(202, {"ok": True, "run_id": run_id, "status": "queued", "output_dir": output_dir, "command": " ".join(cmd)})

    def _handle_run_get(self, path: str, query: str) -> None:
        parts = [p for p in path.split("/") if p]
        # /api/run/{id}
        # /api/run/{id}/logs
        if len(parts) < 3:
            self._send_json(404, {"ok": False, "error": "run_id 缺失"})
            return
        run_id = parts[2]
        task = TASKS.get(run_id)
        if task is None:
            self._send_json(404, {"ok": False, "error": f"任务不存在: {run_id}"})
            return

        if len(parts) == 3:
            self._send_json(200, {"ok": True, "task": task.to_dict()})
            return

        if len(parts) == 4 and parts[3] == "logs":
            qs = parse_qs(query or "")
            tail = int(qs.get("tail", ["400"])[0])
            tail = max(20, min(2000, tail))
            logs = task.tail_logs(tail=tail)
            payload = {
                "ok": True,
                "run_id": run_id,
                "status": task.status,
                "returncode": task.returncode,
                "logs": logs,
            }
            self._send_json(200, payload)
            return

        self._send_json(404, {"ok": False, "error": f"未知路径: {path}"})

    def _cancel_run_task(self, path: str) -> None:
        _ = parse_json_body(self)
        parts = [p for p in path.split("/") if p]
        if len(parts) != 4:
            self._send_json(404, {"ok": False, "error": "取消任务路径非法"})
            return
        run_id = parts[2]
        task = TASKS.get(run_id)
        if task is None:
            self._send_json(404, {"ok": False, "error": f"任务不存在: {run_id}"})
            return

        with task.lock:
            process = task.process
            if task.status not in {"queued", "running"}:
                self._send_json(409, {"ok": False, "error": f"任务当前状态不可取消: {task.status}"})
                return
            task.status = "canceled"

        try:
            if process is None:
                task.returncode = -1
                task.ended_at = now_iso()
                self._send_json(200, {"ok": True, "run_id": run_id, "status": "canceled"})
                return
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
            task.returncode = process.returncode
            task.ended_at = now_iso()
            self._send_json(200, {"ok": True, "run_id": run_id, "status": "canceled"})
        except Exception as exc:  # noqa: BLE001
            self._send_json(500, {"ok": False, "error": f"取消失败: {exc}"})

    def _run_default_sync(self) -> None:
        payload = parse_json_body(self)
        if not payload:
            payload = {"symbols_file": "symbols.txt", "output_dir": "output"}
        active = has_active_task()
        if active is not None:
            self._send_json(
                409,
                {
                    "ok": False,
                    "error": f"已有任务运行中: {active.run_id}",
                    "active_run_id": active.run_id,
                    "active_status": active.status,
                },
            )
            return
        try:
            cmd, output_dir = build_strategy_command(payload)
        except Exception as exc:  # noqa: BLE001
            self._send_json(400, {"ok": False, "error": str(exc)})
            return

        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        try:
            completed = subprocess.run(
                cmd,
                cwd=ROOT_DIR,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60 * 60,
            )
            payload_resp = {
                "ok": completed.returncode == 0,
                "returncode": completed.returncode,
                "output_dir": output_dir,
                "command": " ".join(cmd),
                "stdout": trim_text(completed.stdout or ""),
                "stderr": trim_text(completed.stderr or ""),
            }
            if completed.returncode == 0:
                self._send_json(200, payload_resp)
            else:
                self._send_json(500, payload_resp)
        except subprocess.TimeoutExpired as exc:
            self._send_json(504, {"ok": False, "error": f"运行超时: {exc.timeout} 秒", "output_dir": output_dir})
        except Exception as exc:  # noqa: BLE001
            self._send_json(500, {"ok": False, "error": f"运行异常: {exc}", "output_dir": output_dir})

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        content = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)


def main() -> int:
    parser = argparse.ArgumentParser(description="Dashboard + strategy runner server")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址")
    parser.add_argument("--port", type=int, default=8000, help="监听端口")
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), DashboardHandler)
    print(f"Server started at http://{args.host}:{args.port}/dashboard/")
    print("API:")
    print("  GET  /api/health")
    print("  GET  /api/strategies")
    print("  POST /api/run-default")
    print("  POST /api/run")
    print("  GET  /api/run/{run_id}")
    print("  GET  /api/run/{run_id}/logs?tail=400")
    print("  POST /api/run/{run_id}/cancel")
    print("  GET  /api/outputs")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
