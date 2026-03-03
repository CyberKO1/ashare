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
from datetime import datetime, timedelta
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

ROOT_DIR = Path(__file__).resolve().parents[1]
PROGRESS_RE = re.compile(r"进度:\s*(\d+)\s*/\s*(\d+)")
RESULT_DIR_RE = re.compile(r"结果目录:\s*(.+)$")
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


def format_output_dir(path: Path) -> str:
    resolved_path = path.resolve()
    try:
        return resolved_path.relative_to(ROOT_DIR.resolve()).as_posix()
    except ValueError:
        return resolved_path.as_posix()


def normalize_output_dir_text(raw: str) -> str:
    text = str(raw or "").strip().strip("\"'")
    if not text:
        return ""
    path = Path(text).expanduser()
    if path.is_absolute():
        return format_output_dir(path)
    parts = [part for part in text.replace("\\", "/").split("/") if part not in {"", "."}]
    return "/".join(parts)


def extract_result_output_dir(stdout_text: str) -> str:
    output_dir = ""
    for line in str(stdout_text or "").splitlines():
        match = RESULT_DIR_RE.search(line.strip())
        if not match:
            continue
        candidate = normalize_output_dir_text(match.group(1))
        if candidate:
            output_dir = candidate
    return output_dir


def collect_output_candidate_dirs() -> list[Path]:
    output_dirs: list[Path] = []
    output_root = ROOT_DIR / "output"
    if output_root.is_dir():
        if (output_root / "backtest_summary.json").exists():
            output_dirs.append(output_root)
        for child in sorted(output_root.iterdir()):
            if child.is_dir() and child.name != "legacy":
                output_dirs.append(child)
        legacy_root = output_root / "legacy"
        if legacy_root.is_dir():
            for child in sorted(legacy_root.iterdir()):
                if child.is_dir():
                    output_dirs.append(child)
    for path in sorted(ROOT_DIR.glob("output_*")):
        if path.is_dir():
            output_dirs.append(path)

    unique_dirs: list[Path] = []
    seen: set[str] = set()
    for path in output_dirs:
        resolved = str(path.resolve())
        key = resolved.lower() if os.name == "nt" else resolved
        if key in seen:
            continue
        seen.add(key)
        unique_dirs.append(path)
    return unique_dirs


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
            result_dir_match = RESULT_DIR_RE.search(text)
            if result_dir_match:
                parsed_dir = normalize_output_dir_text(result_dir_match.group(1))
                if parsed_dir:
                    self.output_dir = parsed_dir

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
        strategy_module = load_strategy_module()
        rows = strategy_module.get_strategy_catalog()
        if isinstance(rows, list) and rows:
            return rows
    except Exception:
        pass
    return FALLBACK_STRATEGIES


def load_strategy_module():
    try:
        if str(ROOT_DIR) not in sys.path:
            sys.path.insert(0, str(ROOT_DIR))
        import limitup_strategy as strategy_module  # noqa: PLC0415

        return strategy_module
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"无法加载策略模块: {exc}") from exc


def parse_yyyymmdd(text: str, field_name: str) -> str:
    value = str(text or "").strip()
    if not value:
        raise ValueError(f"{field_name} 不能为空")
    if not re.fullmatch(r"\d{8}", value):
        raise ValueError(f"{field_name} 格式错误: {value}，应为 YYYYMMDD")
    return value


def parse_symbol(text: str) -> str:
    value = str(text or "").strip()
    if not value:
        raise ValueError("symbol 不能为空")
    if not re.fullmatch(r"[A-Za-z0-9._-]{2,20}", value):
        raise ValueError(f"symbol 非法: {value}")
    return value


def serialize_history_rows(history_df) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for _, item in history_df.iterrows():
        date_raw = item.get("date")
        if hasattr(date_raw, "strftime"):
            date_text = date_raw.strftime("%Y-%m-%d")
        else:
            date_text = str(date_raw)[:10]
        rows.append(
            {
                "date": date_text,
                "open": float(item.get("open", 0.0)),
                "high": float(item.get("high", 0.0)),
                "low": float(item.get("low", 0.0)),
                "close": float(item.get("close", 0.0)),
                "volume": float(item.get("volume", 0.0)),
            }
        )
    return rows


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
    for path in collect_output_candidate_dirs():
        summary_path = path / "backtest_summary.json"
        row: dict[str, Any] = {
            "output_dir": format_output_dir(path),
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
        if path == "/api/kline":
            self._get_kline_data(parsed.query)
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

    def _get_kline_data(self, query: str) -> None:
        qs = parse_qs(query or "")
        try:
            symbol = parse_symbol(qs.get("symbol", [""])[0])
            today = datetime.today()
            default_start = (today - timedelta(days=400)).strftime("%Y%m%d")
            default_end = today.strftime("%Y%m%d")
            start_date = parse_yyyymmdd(qs.get("start_date", [default_start])[0], "start_date")
            end_date = parse_yyyymmdd(qs.get("end_date", [default_end])[0], "end_date")
            if start_date > end_date:
                raise ValueError("start_date 不能晚于 end_date")
            adjust = str(qs.get("adjust", ["qfq"])[0] or "qfq").strip()
            if adjust not in {"qfq", "hfq", ""}:
                raise ValueError(f"adjust 非法: {adjust}")
            data_source = str(qs.get("data_source", ["auto"])[0] or "auto").strip()
            if data_source not in {"auto", "em", "tx"}:
                raise ValueError(f"data_source 非法: {data_source}")
        except Exception as exc:  # noqa: BLE001
            self._send_json(400, {"ok": False, "error": str(exc)})
            return

        try:
            strategy_module = load_strategy_module()
            history = strategy_module.fetch_history(
                symbol=symbol,
                start_date=start_date,
                end_date=end_date,
                adjust=adjust,
                cache_dir=ROOT_DIR / ".cache" / "hist",
                refresh_cache=False,
                retries=2,
                retry_pause=1.0,
                source=data_source,
            )
        except Exception as exc:  # noqa: BLE001
            self._send_json(500, {"ok": False, "error": f"K线拉取失败: {exc}"})
            return

        rows = serialize_history_rows(history) if history is not None and not history.empty else []
        self._send_json(
            200,
            {
                "ok": True,
                "symbol": symbol,
                "start_date": start_date,
                "end_date": end_date,
                "rows": rows,
            },
        )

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
            actual_output_dir = extract_result_output_dir(completed.stdout or "") or output_dir
            payload_resp = {
                "ok": completed.returncode == 0,
                "returncode": completed.returncode,
                "output_dir": actual_output_dir,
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
    print("  GET  /api/kline?symbol=000001&start_date=20250101&end_date=20260302")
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
