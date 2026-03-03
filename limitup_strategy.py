from __future__ import annotations

import argparse
import concurrent.futures as futures
import dataclasses
import json
import math
import re
import shutil
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

try:
    import akshare as ak
except Exception as exc:  # pragma: no cover - import error surfaced at runtime
    ak = None
    AK_IMPORT_ERROR = exc
else:
    AK_IMPORT_ERROR = None


@dataclasses.dataclass
class StrategyConfig:
    observe_start: int = 1
    observe_end: int = 5
    shrink_volume_ratio: float = 0.9
    low_volume_lookback: int = 10
    low_volume_ratio_to_limit_day: float = 0.35
    low_volume_ratio_to_recent_avg: float = 0.6
    lower_shadow_range_ratio: float = 0.35
    lower_shadow_body_ratio: float = 1.2
    buy_search_days_after_shrink: int = 3
    max_hold_days: int = 8
    recover_tolerance: float = 0.002
    limit_price_tolerance: float = 0.01
    entry_mode: str = "next_open"


PRESET_CONFIGS: dict[str, dict[str, float | int]] = {
    "strict": {
        "observe_start": 1,
        "observe_end": 5,
        "shrink_volume_ratio": 0.9,
        "low_volume_lookback": 10,
        "low_volume_ratio_to_limit_day": 0.35,
        "low_volume_ratio_to_recent_avg": 0.6,
        "lower_shadow_range_ratio": 0.35,
        "lower_shadow_body_ratio": 1.2,
        "buy_search_days_after_shrink": 3,
        "max_hold_days": 8,
    },
    "medium": {
        "observe_start": 1,
        "observe_end": 5,
        "shrink_volume_ratio": 0.95,
        "low_volume_lookback": 10,
        "low_volume_ratio_to_limit_day": 0.45,
        "low_volume_ratio_to_recent_avg": 0.75,
        "lower_shadow_range_ratio": 0.28,
        "lower_shadow_body_ratio": 0.9,
        "buy_search_days_after_shrink": 4,
        "max_hold_days": 8,
    },
    "relaxed": {
        "observe_start": 1,
        "observe_end": 5,
        "shrink_volume_ratio": 1.0,
        "low_volume_lookback": 10,
        "low_volume_ratio_to_limit_day": 0.6,
        "low_volume_ratio_to_recent_avg": 0.85,
        "lower_shadow_range_ratio": 0.2,
        "lower_shadow_body_ratio": 0.6,
        "buy_search_days_after_shrink": 5,
        "max_hold_days": 8,
    },
}

STRATEGY_CATALOG: dict[str, dict[str, str]] = {
    "limitup_pullback_hammer": {
        "name": "涨停回踩低量下影",
        "description": "涨停后5日内先出现缩量下跌，再出现低量+下影线买点（原始策略）。",
    },
    "limitup_reclaim_breakout": {
        "name": "涨停回踩反包收复",
        "description": "涨停后5日内出现缩量回踩，随后阳线收复前高并放量确认买点。",
    },
    "limitup_platform_breakout": {
        "name": "涨停平台整理突破",
        "description": "涨停后进入低量窄幅平台，突破平台高点且量能放大时买入。",
    },
}

STRATEGY_TOKEN_RE = re.compile(r"[^A-Za-z0-9_-]+")


def get_strategy_catalog() -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for strategy_id, meta in STRATEGY_CATALOG.items():
        rows.append(
            {
                "id": strategy_id,
                "name": meta.get("name", strategy_id),
                "description": meta.get("description", ""),
            }
        )
    return rows


def get_strategy_meta(strategy_id: str) -> dict[str, str]:
    meta = STRATEGY_CATALOG.get(strategy_id, {})
    return {
        "id": strategy_id,
        "name": meta.get("name", strategy_id),
        "description": meta.get("description", ""),
    }


def sanitize_strategy_token(strategy_id: str) -> str:
    token = STRATEGY_TOKEN_RE.sub("_", str(strategy_id or "").strip()).strip("_")
    return token or "strategy"


def build_run_output_dir(output_root: Path, strategy_id: str, run_dt: datetime) -> Path:
    strategy_token = sanitize_strategy_token(strategy_id)
    return output_root / f"{strategy_token}_{run_dt.strftime('%Y%m%d_%H%M%S')}"


def resolve_unique_dir(path: Path) -> Path:
    if not path.exists():
        return path
    index = 1
    while True:
        candidate = path.with_name(f"{path.name}_{index:02d}")
        if not candidate.exists():
            return candidate
        index += 1


def resolve_migrated_target(path: Path) -> Path:
    if not path.exists():
        return path
    index = 1
    while True:
        candidate = path.with_name(f"{path.name}__migrated_{index:02d}")
        if not candidate.exists():
            return candidate
        index += 1


def format_path_for_summary(path: Path, root: Path) -> str:
    resolved_path = path.resolve()
    resolved_root = root.resolve()
    try:
        return resolved_path.relative_to(resolved_root).as_posix()
    except ValueError:
        return resolved_path.as_posix()


def migrate_legacy_output_dirs(output_root: Path) -> None:
    workspace_root = Path.cwd().resolve()
    output_root_resolved = output_root.resolve()
    legacy_root = output_root_resolved / "legacy"
    for legacy_dir in sorted(workspace_root.glob("output_*")):
        if not legacy_dir.is_dir():
            continue
        source_path = legacy_dir.resolve()
        if source_path == output_root_resolved:
            continue
        target_path = resolve_migrated_target(legacy_root / source_path.name)
        try:
            legacy_root.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source_path), str(target_path))
            try:
                target_label = target_path.relative_to(workspace_root).as_posix()
            except ValueError:
                target_label = target_path.as_posix()
            print(f"迁移历史输出目录: {source_path.name} -> {target_label}")
        except Exception as exc:  # noqa: BLE001
            print(f"警告: 历史目录迁移失败: {source_path} ({exc})")


def parse_date(date_value: str) -> datetime:
    for fmt in ("%Y%m%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(date_value, fmt)
        except ValueError:
            continue
    raise ValueError(f"日期格式不支持: {date_value}, 请使用 YYYYMMDD 或 YYYY-MM-DD")


def apply_preset_to_args(args: argparse.Namespace, argv: list[str]) -> None:
    preset_values = PRESET_CONFIGS.get(args.preset, {})
    if not preset_values:
        return

    explicit_flags = {token.split("=", 1)[0] for token in argv if token.startswith("--")}
    flag_to_attr = {
        "--observe-start": "observe_start",
        "--observe-end": "observe_end",
        "--shrink-volume-ratio": "shrink_volume_ratio",
        "--low-volume-lookback": "low_volume_lookback",
        "--low-volume-ratio-to-limit-day": "low_volume_ratio_to_limit_day",
        "--low-volume-ratio-to-recent-avg": "low_volume_ratio_to_recent_avg",
        "--lower-shadow-range-ratio": "lower_shadow_range_ratio",
        "--lower-shadow-body-ratio": "lower_shadow_body_ratio",
        "--buy-search-days-after-shrink": "buy_search_days_after_shrink",
        "--max-hold-days": "max_hold_days",
    }
    for flag, attr in flag_to_attr.items():
        if flag in explicit_flags:
            continue
        if attr in preset_values:
            setattr(args, attr, preset_values[attr])


def normalize_symbol(symbol: str) -> str:
    s = str(symbol).strip()
    if not s:
        return s
    if "." in s:
        s = s.split(".")[0]
    return s.zfill(6)


def retry_call(func, retries: int, pause: float):
    last_error = None
    for attempt in range(1, retries + 1):
        try:
            return func()
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt < retries:
                time.sleep(pause * attempt)
    raise last_error


def infer_limit_ratio(symbol: str, name: str) -> float:
    upper_name = (name or "").upper()
    if "ST" in upper_name:
        return 0.05
    if symbol.startswith(("300", "301", "688", "689")):
        return 0.20
    if symbol.startswith(("8", "4")):
        return 0.30
    return 0.10


def _pick_column(df: pd.DataFrame, candidates: list[str]) -> str | None:
    for col in candidates:
        if col in df.columns:
            return col
    return None


def normalize_history(raw_df: pd.DataFrame) -> pd.DataFrame:
    rename_map = {
        "日期": "date",
        "Date": "date",
        "开盘": "open",
        "Open": "open",
        "收盘": "close",
        "Close": "close",
        "最高": "high",
        "High": "high",
        "最低": "low",
        "Low": "low",
        "成交量": "volume",
        "Volume": "volume",
        "成交额": "amount",
        "Amount": "amount",
    }
    df = raw_df.rename(columns=rename_map).copy()
    required = ["date", "open", "high", "low", "close", "volume"]
    if "volume" not in df.columns and "amount" in df.columns:
        # 腾讯历史接口返回 amount，这里作为成交量代理用于相对量能判断。
        df["volume"] = df["amount"]
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise ValueError(f"历史数据缺少列: {missing}; 现有列: {list(raw_df.columns)}")

    df["date"] = pd.to_datetime(df["date"])
    for col in ["open", "high", "low", "close", "volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    if "amount" in df.columns:
        df["amount"] = pd.to_numeric(df["amount"], errors="coerce")

    df = df.dropna(subset=["date", "open", "high", "low", "close", "volume"]).copy()
    df = df.sort_values("date").drop_duplicates(subset=["date"]).reset_index(drop=True)
    return df


def is_limit_up(df: pd.DataFrame, idx: int, limit_ratio: float, cfg: StrategyConfig) -> bool:
    if idx <= 0:
        return False
    prev_close = float(df.at[idx - 1, "close"])
    close = float(df.at[idx, "close"])
    if prev_close <= 0:
        return False
    theoretical_limit = round(prev_close * (1 + limit_ratio), 2)
    return close >= theoretical_limit - cfg.limit_price_tolerance


def is_shrink_down(df: pd.DataFrame, idx: int, cfg: StrategyConfig) -> bool:
    if idx <= 0:
        return False
    close_now = float(df.at[idx, "close"])
    close_prev = float(df.at[idx - 1, "close"])
    vol_now = float(df.at[idx, "volume"])
    vol_prev = float(df.at[idx - 1, "volume"])
    if vol_prev <= 0:
        return False
    return close_now < close_prev and vol_now <= vol_prev * cfg.shrink_volume_ratio


def is_low_volume(df: pd.DataFrame, limit_idx: int, idx: int, cfg: StrategyConfig) -> bool:
    vol_now = float(df.at[idx, "volume"])
    limit_day_volume = float(df.at[limit_idx, "volume"])
    if vol_now <= 0 or limit_day_volume <= 0:
        return False

    start = max(0, idx - cfg.low_volume_lookback)
    vol_window = df.loc[start : idx - 1, "volume"]
    if vol_window.empty:
        return False
    recent_avg = float(vol_window.mean())
    if recent_avg <= 0:
        return False

    cond_limit = vol_now <= limit_day_volume * cfg.low_volume_ratio_to_limit_day
    cond_recent = vol_now <= recent_avg * cfg.low_volume_ratio_to_recent_avg
    return cond_limit and cond_recent


def has_lower_shadow(df: pd.DataFrame, idx: int, cfg: StrategyConfig) -> bool:
    open_price = float(df.at[idx, "open"])
    close_price = float(df.at[idx, "close"])
    high_price = float(df.at[idx, "high"])
    low_price = float(df.at[idx, "low"])

    price_range = high_price - low_price
    if price_range <= 0:
        return False

    lower_shadow = min(open_price, close_price) - low_price
    if lower_shadow <= 0:
        return False

    body = abs(close_price - open_price)
    body_ref = max(body, close_price * 0.002)

    cond_range = lower_shadow / price_range >= cfg.lower_shadow_range_ratio
    cond_body = lower_shadow / body_ref >= cfg.lower_shadow_body_ratio
    return cond_range and cond_body


def get_lower_shadow_metrics(df: pd.DataFrame, idx: int) -> tuple[float, float]:
    open_price = float(df.at[idx, "open"])
    close_price = float(df.at[idx, "close"])
    high_price = float(df.at[idx, "high"])
    low_price = float(df.at[idx, "low"])

    price_range = high_price - low_price
    if price_range <= 0:
        return 0.0, 0.0
    lower_shadow = min(open_price, close_price) - low_price
    if lower_shadow <= 0:
        return 0.0, 0.0

    body = abs(close_price - open_price)
    body_ref = max(body, close_price * 0.002)
    return lower_shadow / price_range, lower_shadow / body_ref


def get_recent_avg_volume(df: pd.DataFrame, idx: int, lookback: int) -> float:
    start = max(0, idx - lookback)
    vol_window = df.loc[start : idx - 1, "volume"]
    if vol_window.empty:
        return float("nan")
    recent_avg = float(vol_window.mean())
    return recent_avg if recent_avg > 0 else float("nan")


def calc_signal_strength_score(
    vol_ratio_to_limit_day: float,
    vol_ratio_to_recent_avg: float,
    lower_shadow_range_ratio_actual: float,
    lower_shadow_body_ratio_actual: float,
) -> float:
    if not math.isfinite(vol_ratio_to_limit_day):
        vol_ratio_to_limit_day = 1.0
    if not math.isfinite(vol_ratio_to_recent_avg):
        vol_ratio_to_recent_avg = 1.0
    if not math.isfinite(lower_shadow_range_ratio_actual):
        lower_shadow_range_ratio_actual = 0.0
    if not math.isfinite(lower_shadow_body_ratio_actual):
        lower_shadow_body_ratio_actual = 0.0

    vol_limit_score = max(0.0, min(1.0, 1.0 - vol_ratio_to_limit_day)) * 40
    vol_recent_score = max(0.0, min(1.0, 1.0 - vol_ratio_to_recent_avg)) * 25
    shadow_range_score = max(0.0, min(1.0, lower_shadow_range_ratio_actual / 0.5)) * 20
    shadow_body_score = max(0.0, min(1.0, lower_shadow_body_ratio_actual / 2.0)) * 15
    return float(max(0.0, min(100.0, vol_limit_score + vol_recent_score + shadow_range_score + shadow_body_score)))


def build_signal_record(
    df: pd.DataFrame,
    symbol: str,
    name: str,
    strategy_id: str,
    strategy_name: str,
    signal_reason: str,
    limit_idx: int,
    shrink_idx: int,
    buy_idx: int,
    cfg: StrategyConfig,
) -> dict[str, Any]:
    safe_limit_idx = limit_idx if limit_idx >= 0 else buy_idx
    safe_shrink_idx = shrink_idx if shrink_idx >= 0 else buy_idx
    limit_ratio = infer_limit_ratio(symbol, name)

    buy_vol = float(df.at[buy_idx, "volume"])
    limit_vol = float(df.at[safe_limit_idx, "volume"])
    recent_avg_volume = get_recent_avg_volume(df, buy_idx, cfg.low_volume_lookback)
    vol_ratio_to_limit_day = buy_vol / limit_vol if limit_vol > 0 else float("nan")
    vol_ratio_to_recent_avg = buy_vol / recent_avg_volume if recent_avg_volume > 0 else float("nan")
    lower_shadow_range_ratio_actual, lower_shadow_body_ratio_actual = get_lower_shadow_metrics(df, buy_idx)
    signal_strength_score_raw = calc_signal_strength_score(
        vol_ratio_to_limit_day=vol_ratio_to_limit_day,
        vol_ratio_to_recent_avg=vol_ratio_to_recent_avg,
        lower_shadow_range_ratio_actual=lower_shadow_range_ratio_actual,
        lower_shadow_body_ratio_actual=lower_shadow_body_ratio_actual,
    )

    return {
        "symbol": symbol,
        "name": name,
        "strategy_id": strategy_id,
        "strategy_name": strategy_name,
        "signal_reason": signal_reason,
        "limit_ratio": limit_ratio,
        "limit_up_date": df.at[safe_limit_idx, "date"].date().isoformat(),
        "limit_up_price": float(df.at[safe_limit_idx, "close"]),
        "limit_up_volume": float(df.at[safe_limit_idx, "volume"]),
        "shrink_date": df.at[safe_shrink_idx, "date"].date().isoformat(),
        "buy_signal_date": df.at[buy_idx, "date"].date().isoformat(),
        "buy_signal_close": float(df.at[buy_idx, "close"]),
        "buy_signal_volume": buy_vol,
        "limit_to_shrink_days": int(max(0, safe_shrink_idx - safe_limit_idx)),
        "limit_to_buy_days": int(max(0, buy_idx - safe_limit_idx)),
        "vol_ratio_to_limit_day": vol_ratio_to_limit_day,
        "vol_ratio_to_recent_avg": vol_ratio_to_recent_avg,
        "lower_shadow_range_ratio_actual": lower_shadow_range_ratio_actual,
        "lower_shadow_body_ratio_actual": lower_shadow_body_ratio_actual,
        "signal_strength_score_raw": signal_strength_score_raw,
        "limit_idx": safe_limit_idx,
        "buy_idx": buy_idx,
    }


def detect_signals_limitup_pullback_hammer(
    df: pd.DataFrame,
    symbol: str,
    name: str,
    cfg: StrategyConfig,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    signals: list[dict[str, Any]] = []
    meta = get_strategy_meta("limitup_pullback_hammer")
    limit_ratio = infer_limit_ratio(symbol, name)
    counts = {"limit_up_count": 0, "shrink_hit_count": 0, "buy_hit_count": 0}

    for limit_idx in range(1, len(df)):
        if not is_limit_up(df, limit_idx, limit_ratio, cfg):
            continue
        counts["limit_up_count"] += 1

        observe_start_idx = limit_idx + cfg.observe_start
        observe_end_idx = min(limit_idx + cfg.observe_end, len(df) - 1)
        if observe_start_idx > observe_end_idx:
            continue

        shrink_indices = [idx for idx in range(observe_start_idx, observe_end_idx + 1) if is_shrink_down(df, idx, cfg)]
        if not shrink_indices:
            continue
        counts["shrink_hit_count"] += 1

        buy_idx = -1
        shrink_idx = -1
        for shrink_candidate in shrink_indices:
            search_end = min(observe_end_idx, shrink_candidate + cfg.buy_search_days_after_shrink)
            for idx in range(shrink_candidate, search_end + 1):
                if is_low_volume(df, limit_idx, idx, cfg) and has_lower_shadow(df, idx, cfg):
                    buy_idx = idx
                    shrink_idx = shrink_candidate
                    break
            if buy_idx >= 0:
                break
        if buy_idx < 0:
            continue
        counts["buy_hit_count"] += 1
        signals.append(
            build_signal_record(
                df=df,
                symbol=symbol,
                name=name,
                strategy_id=meta["id"],
                strategy_name=meta["name"],
                signal_reason="shrink_low_volume_lower_shadow",
                limit_idx=limit_idx,
                shrink_idx=shrink_idx,
                buy_idx=buy_idx,
                cfg=cfg,
            )
        )
    return signals, counts


def detect_signals_limitup_reclaim_breakout(
    df: pd.DataFrame,
    symbol: str,
    name: str,
    cfg: StrategyConfig,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    signals: list[dict[str, Any]] = []
    meta = get_strategy_meta("limitup_reclaim_breakout")
    limit_ratio = infer_limit_ratio(symbol, name)
    counts = {"limit_up_count": 0, "shrink_hit_count": 0, "buy_hit_count": 0}

    for limit_idx in range(1, len(df)):
        if not is_limit_up(df, limit_idx, limit_ratio, cfg):
            continue
        counts["limit_up_count"] += 1

        observe_start_idx = limit_idx + cfg.observe_start
        observe_end_idx = min(limit_idx + cfg.observe_end, len(df) - 1)
        if observe_start_idx > observe_end_idx:
            continue

        shrink_indices = [idx for idx in range(observe_start_idx, observe_end_idx + 1) if is_shrink_down(df, idx, cfg)]
        if not shrink_indices:
            continue
        counts["shrink_hit_count"] += 1
        shrink_idx = shrink_indices[0]

        limit_price = float(df.at[limit_idx, "close"])
        buy_idx = -1
        for idx in range(shrink_idx + 1, observe_end_idx + 1):
            close_now = float(df.at[idx, "close"])
            open_now = float(df.at[idx, "open"])
            high_prev = float(df.at[idx - 1, "high"])
            close_prev = float(df.at[idx - 1, "close"])
            vol_now = float(df.at[idx, "volume"])
            vol_prev = float(df.at[idx - 1, "volume"])
            recent_avg_vol = get_recent_avg_volume(df, idx, cfg.low_volume_lookback)
            if not math.isfinite(recent_avg_vol) or recent_avg_vol <= 0:
                continue

            # 阳线反包收复 + 温和放量确认
            cond_bullish = close_now >= open_now
            cond_price_reclaim = close_now > max(high_prev, close_prev) and close_now >= limit_price * 0.97
            cond_volume_confirm = vol_now >= vol_prev * 1.05 and vol_now <= recent_avg_vol * 1.6
            if cond_bullish and cond_price_reclaim and cond_volume_confirm:
                buy_idx = idx
                break

        if buy_idx < 0:
            continue
        counts["buy_hit_count"] += 1
        signals.append(
            build_signal_record(
                df=df,
                symbol=symbol,
                name=name,
                strategy_id=meta["id"],
                strategy_name=meta["name"],
                signal_reason="reclaim_breakout_after_shrink",
                limit_idx=limit_idx,
                shrink_idx=shrink_idx,
                buy_idx=buy_idx,
                cfg=cfg,
            )
        )
    return signals, counts


def detect_signals_limitup_platform_breakout(
    df: pd.DataFrame,
    symbol: str,
    name: str,
    cfg: StrategyConfig,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    signals: list[dict[str, Any]] = []
    meta = get_strategy_meta("limitup_platform_breakout")
    limit_ratio = infer_limit_ratio(symbol, name)
    counts = {"limit_up_count": 0, "shrink_hit_count": 0, "buy_hit_count": 0}

    for limit_idx in range(1, len(df)):
        if not is_limit_up(df, limit_idx, limit_ratio, cfg):
            continue
        counts["limit_up_count"] += 1

        observe_end_idx = min(limit_idx + max(cfg.observe_end + 3, 8), len(df) - 1)
        if limit_idx + 3 > observe_end_idx:
            continue

        setup_hit = False
        buy_idx = -1
        shrink_idx = -1
        for idx in range(limit_idx + 3, observe_end_idx + 1):
            prev3 = df.loc[idx - 3 : idx - 1]
            if len(prev3) < 3:
                continue

            prev_high = float(prev3["high"].max())
            prev_low = float(prev3["low"].min())
            prev_close = float(prev3["close"].iloc[-1])
            range_ratio = (prev_high - prev_low) / max(prev_close, 1e-9)
            recent_avg_vol = get_recent_avg_volume(df, idx, cfg.low_volume_lookback)
            if not math.isfinite(recent_avg_vol) or recent_avg_vol <= 0:
                continue

            platform_volume_ok = float(prev3["volume"].mean()) <= recent_avg_vol * 0.9
            platform_tight_ok = range_ratio <= 0.06
            platform_below_limit = float(prev3["close"].max()) <= float(df.at[limit_idx, "close"]) * 1.03
            if not (platform_volume_ok and platform_tight_ok and platform_below_limit):
                continue

            setup_hit = True
            close_now = float(df.at[idx, "close"])
            open_now = float(df.at[idx, "open"])
            vol_now = float(df.at[idx, "volume"])
            prev_avg_vol = float(prev3["volume"].mean())
            cond_breakout = close_now > prev_high
            cond_volume = vol_now >= prev_avg_vol * 1.2
            cond_bullish = close_now >= open_now
            if cond_breakout and cond_volume and cond_bullish:
                buy_idx = idx
                shrink_idx = idx - 1
                break

        if setup_hit:
            counts["shrink_hit_count"] += 1
        if buy_idx < 0:
            continue
        counts["buy_hit_count"] += 1
        signals.append(
            build_signal_record(
                df=df,
                symbol=symbol,
                name=name,
                strategy_id=meta["id"],
                strategy_name=meta["name"],
                signal_reason="platform_breakout_with_volume",
                limit_idx=limit_idx,
                shrink_idx=shrink_idx,
                buy_idx=buy_idx,
                cfg=cfg,
            )
        )
    return signals, counts


def detect_signals(
    df: pd.DataFrame,
    symbol: str,
    name: str,
    cfg: StrategyConfig,
    strategy_id: str,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    if len(df) < max(cfg.observe_end, 8) + cfg.max_hold_days + 2:
        return [], {"limit_up_count": 0, "shrink_hit_count": 0, "buy_hit_count": 0}

    if strategy_id == "limitup_reclaim_breakout":
        return detect_signals_limitup_reclaim_breakout(df, symbol, name, cfg)
    if strategy_id == "limitup_platform_breakout":
        return detect_signals_limitup_platform_breakout(df, symbol, name, cfg)
    return detect_signals_limitup_pullback_hammer(df, symbol, name, cfg)


def backtest_signals(
    df: pd.DataFrame,
    signals: list[dict[str, Any]],
    cfg: StrategyConfig,
) -> list[dict[str, Any]]:
    if not signals:
        return []

    trades: list[dict[str, Any]] = []
    last_exit_idx = -1
    sorted_signals = sorted(signals, key=lambda x: x["buy_idx"])
    symbol_trade_index: dict[str, int] = {}

    for signal in sorted_signals:
        signal_idx = int(signal["buy_idx"])
        entry_idx = signal_idx + 1 if cfg.entry_mode == "next_open" else signal_idx
        if entry_idx >= len(df):
            continue
        if entry_idx <= last_exit_idx:
            continue

        entry_price = float(df.at[entry_idx, "open"] if cfg.entry_mode == "next_open" else df.at[entry_idx, "close"])
        if not math.isfinite(entry_price) or entry_price <= 0:
            continue

        target_price = float(signal["limit_up_price"])
        max_exit_idx = min(entry_idx + cfg.max_hold_days, len(df) - 1)
        exit_idx = max_exit_idx
        exit_reason = "timeout_no_recover"

        for idx in range(entry_idx, max_exit_idx + 1):
            if float(df.at[idx, "close"]) >= target_price * (1 - cfg.recover_tolerance):
                exit_idx = idx
                exit_reason = "recover_limit_price"
                break

        exit_price = float(df.at[exit_idx, "close"])
        trade_return = exit_price / entry_price - 1
        high_in_hold = float(df.loc[entry_idx:exit_idx, "high"].max())
        low_in_hold = float(df.loc[entry_idx:exit_idx, "low"].min())
        mfe_pct = (high_in_hold / entry_price - 1) * 100
        mae_pct = (low_in_hold / entry_price - 1) * 100
        this_symbol = signal["symbol"]
        symbol_trade_index[this_symbol] = symbol_trade_index.get(this_symbol, 0) + 1

        trades.append(
            {
                "symbol": signal["symbol"],
                "name": signal["name"],
                "strategy_id": signal.get("strategy_id", ""),
                "strategy_name": signal.get("strategy_name", ""),
                "signal_reason": signal.get("signal_reason", ""),
                "limit_up_date": signal["limit_up_date"],
                "buy_signal_date": signal["buy_signal_date"],
                "entry_date": df.at[entry_idx, "date"].date().isoformat(),
                "entry_price": entry_price,
                "exit_date": df.at[exit_idx, "date"].date().isoformat(),
                "exit_price": exit_price,
                "hold_days": int(exit_idx - entry_idx + 1),
                "days_to_exit": int(exit_idx - entry_idx + 1),
                "return_pct": trade_return * 100,
                "mfe_pct": mfe_pct,
                "mae_pct": mae_pct,
                "exit_reason": exit_reason,
                "target_limit_price": target_price,
                "symbol_trade_index": symbol_trade_index[this_symbol],
            }
        )
        last_exit_idx = exit_idx

    return trades


def calc_max_consecutive(result_flags: pd.Series, target_value: int) -> int:
    max_run = 0
    current = 0
    for value in result_flags.tolist():
        if value == target_value:
            current += 1
            if current > max_run:
                max_run = current
        else:
            current = 0
    return int(max_run)


def summarize_trades(trades_df: pd.DataFrame) -> dict[str, Any]:
    if trades_df.empty:
        return {
            "trade_count": 0,
            "win_rate_pct": 0.0,
            "avg_return_pct": 0.0,
            "median_return_pct": 0.0,
            "total_compound_return_pct": 0.0,
            "max_trade_gain_pct": 0.0,
            "max_trade_loss_pct": 0.0,
            "avg_hold_days": 0.0,
            "recover_exit_count": 0,
            "timeout_exit_count": 0,
            "profit_factor": 0.0,
            "payoff_ratio": 0.0,
            "expectancy_pct": 0.0,
            "std_return_pct": 0.0,
            "max_drawdown_pct": 0.0,
            "max_consecutive_wins": 0,
            "max_consecutive_losses": 0,
            "avg_mfe_pct": 0.0,
            "avg_mae_pct": 0.0,
            "monthly_stats": {},
        }

    eval_df = trades_df.copy()
    if "entry_date" in eval_df.columns:
        eval_df["entry_date"] = pd.to_datetime(eval_df["entry_date"], errors="coerce")
        eval_df["symbol_trade_index"] = pd.to_numeric(eval_df.get("symbol_trade_index"), errors="coerce")
        eval_df = eval_df.sort_values(["entry_date", "symbol", "symbol_trade_index"], ascending=[True, True, True], na_position="last")
        eval_df["entry_date"] = eval_df["entry_date"].dt.date.astype(str)

    returns = eval_df["return_pct"] / 100
    total_compound = float((1 + returns).prod() - 1)
    recover_count = int((eval_df["exit_reason"] == "recover_limit_price").sum())
    timeout_count = int((eval_df["exit_reason"] == "timeout_no_recover").sum())
    positive = returns[returns > 0]
    negative = returns[returns < 0]
    gross_profit = float(positive.sum())
    gross_loss_abs = float(abs(negative.sum()))
    profit_factor = gross_profit / gross_loss_abs if gross_loss_abs > 1e-12 else float("inf")
    avg_win = float(positive.mean()) if not positive.empty else 0.0
    avg_loss = float(abs(negative.mean())) if not negative.empty else 0.0
    payoff_ratio = avg_win / avg_loss if avg_loss > 1e-12 else float("inf")
    win_rate = float((returns > 0).mean())
    expectancy = win_rate * avg_win - (1 - win_rate) * avg_loss
    returns_sign = (returns > 0).astype(int)
    max_consecutive_wins = calc_max_consecutive(returns_sign, 1)
    max_consecutive_losses = calc_max_consecutive(returns_sign, 0)
    equity_curve = (1 + returns).cumprod()
    running_peak = equity_curve.cummax()
    drawdown = equity_curve / running_peak - 1
    max_drawdown_pct = float(drawdown.min() * 100) if not drawdown.empty else 0.0

    monthly_stats: dict[str, dict[str, Any]] = {}
    month_col = pd.to_datetime(eval_df["entry_date"], errors="coerce").dt.strftime("%Y-%m")
    grouped = eval_df.assign(entry_month=month_col).groupby("entry_month", dropna=True)
    for month, g in grouped:
        month_returns = g["return_pct"] / 100
        if month_returns.empty:
            continue
        month_compound = float((1 + month_returns).prod() - 1)
        monthly_stats[str(month)] = {
            "trade_count": int(len(g)),
            "win_rate_pct": float((month_returns > 0).mean() * 100),
            "avg_return_pct": float(month_returns.mean() * 100),
            "median_return_pct": float(month_returns.median() * 100),
            "total_compound_return_pct": month_compound * 100,
        }

    summary = {
        "trade_count": int(len(eval_df)),
        "win_rate_pct": win_rate * 100,
        "avg_return_pct": float(returns.mean() * 100),
        "median_return_pct": float(returns.median() * 100),
        "total_compound_return_pct": total_compound * 100,
        "max_trade_gain_pct": float(returns.max() * 100),
        "max_trade_loss_pct": float(returns.min() * 100),
        "avg_hold_days": float(eval_df["hold_days"].mean()),
        "recover_exit_count": recover_count,
        "timeout_exit_count": timeout_count,
        "profit_factor": float(profit_factor if math.isfinite(profit_factor) else 999999.0),
        "payoff_ratio": float(payoff_ratio if math.isfinite(payoff_ratio) else 999999.0),
        "expectancy_pct": expectancy * 100,
        "std_return_pct": float(returns.std(ddof=0) * 100),
        "max_drawdown_pct": max_drawdown_pct,
        "max_consecutive_wins": max_consecutive_wins,
        "max_consecutive_losses": max_consecutive_losses,
        "avg_mfe_pct": float(eval_df["mfe_pct"].mean()) if "mfe_pct" in eval_df.columns else 0.0,
        "avg_mae_pct": float(eval_df["mae_pct"].mean()) if "mae_pct" in eval_df.columns else 0.0,
        "monthly_stats": monthly_stats,
    }
    return summary


def load_symbols_from_file(path: Path) -> list[tuple[str, str]]:
    if not path.exists():
        raise FileNotFoundError(f"股票池文件不存在: {path}")

    if path.suffix.lower() in {".csv", ".tsv"}:
        sep = "\t" if path.suffix.lower() == ".tsv" else ","
        df = pd.read_csv(path, sep=sep, dtype=str)
        symbol_col = _pick_column(df, ["symbol", "code", "代码", "证券代码"])
        if symbol_col is None:
            raise ValueError(f"股票池文件缺少代码列: {path}")
        name_col = _pick_column(df, ["name", "名称", "证券简称"])
        records = []
        for _, row in df.iterrows():
            symbol = normalize_symbol(row[symbol_col])
            if not symbol.isdigit():
                continue
            name = str(row[name_col]).strip() if name_col else ""
            records.append((symbol, name))
        return records

    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        if "," in text:
            symbol, name = text.split(",", 1)
        else:
            symbol, name = text, ""
        symbol = normalize_symbol(symbol)
        if symbol.isdigit():
            records.append((symbol, name.strip()))
    return records


def load_universe(args: argparse.Namespace) -> list[tuple[str, str]]:
    if args.symbols:
        symbols = [normalize_symbol(s) for s in args.symbols.split(",") if s.strip()]
        return deduplicate_universe([(s, "") for s in symbols if s.isdigit()])

    if args.symbols_file:
        return deduplicate_universe(load_symbols_from_file(Path(args.symbols_file)))

    if ak is None:
        raise RuntimeError(f"akshare 未安装或导入失败: {AK_IMPORT_ERROR}")

    def _fetch_spot():
        return ak.stock_zh_a_spot_em()

    spot_df = retry_call(_fetch_spot, retries=args.retries, pause=args.retry_pause)
    symbol_col = _pick_column(spot_df, ["代码", "symbol", "code"])
    name_col = _pick_column(spot_df, ["名称", "name"])
    if symbol_col is None:
        raise ValueError(f"无法识别股票代码列，列名: {list(spot_df.columns)}")

    universe = []
    for _, row in spot_df.iterrows():
        symbol = normalize_symbol(row[symbol_col])
        if not symbol.isdigit():
            continue
        name = str(row[name_col]).strip() if name_col else ""
        universe.append((symbol, name))
    return deduplicate_universe(universe)


def deduplicate_universe(universe: list[tuple[str, str]]) -> list[tuple[str, str]]:
    seen: dict[str, str] = {}
    for symbol, name in universe:
        if symbol not in seen:
            seen[symbol] = name
    return list(seen.items())


def fetch_history(
    symbol: str,
    start_date: str,
    end_date: str,
    adjust: str,
    cache_dir: Path | None,
    refresh_cache: bool,
    retries: int,
    retry_pause: float,
    source: str,
) -> pd.DataFrame:
    if ak is None:
        raise RuntimeError(f"akshare 未安装或导入失败: {AK_IMPORT_ERROR}")

    cache_path = None
    if cache_dir is not None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        adjust_key = adjust if adjust else "none"
        source_key = source or "auto"
        cache_path = cache_dir / f"{symbol}_{start_date}_{end_date}_{adjust_key}_{source_key}.csv"
        if cache_path.exists() and not refresh_cache:
            cached = pd.read_csv(cache_path)
            return normalize_history(cached)

    def _fetch_em():
        return ak.stock_zh_a_hist(
            symbol=symbol,
            period="daily",
            start_date=start_date,
            end_date=end_date,
            adjust=adjust,
        )

    def _to_tx_symbol(raw: str) -> str:
        s = normalize_symbol(raw)
        if s.startswith(("6", "9")):
            return f"sh{s}"
        if s.startswith(("0", "2", "3")):
            return f"sz{s}"
        if s.startswith(("4", "8")):
            return f"bj{s}"
        return f"sz{s}"

    def _fetch_tx():
        tx_symbol = _to_tx_symbol(symbol)
        return ak.stock_zh_a_hist_tx(
            symbol=tx_symbol,
            start_date=start_date,
            end_date=end_date,
            adjust=adjust,
        )

    if source == "em":
        df = retry_call(_fetch_em, retries=retries, pause=retry_pause)
    elif source == "tx":
        df = retry_call(_fetch_tx, retries=retries, pause=retry_pause)
    else:
        em_error = None
        try:
            df = retry_call(_fetch_em, retries=retries, pause=retry_pause)
        except Exception as exc:  # noqa: BLE001
            em_error = exc
            try:
                df = retry_call(_fetch_tx, retries=retries, pause=retry_pause)
            except Exception as tx_exc:  # noqa: BLE001
                raise RuntimeError(f"EM失败: {em_error}; TX失败: {tx_exc}") from tx_exc

    normalized = normalize_history(df)
    if cache_path is not None and not normalized.empty:
        normalized.to_csv(cache_path, index=False, encoding="utf-8-sig")
    return normalized


def analyze_symbol(
    symbol: str,
    name: str,
    args: argparse.Namespace,
    cfg: StrategyConfig,
) -> dict[str, Any]:
    try:
        history = fetch_history(
            symbol=symbol,
            start_date=args.start_date,
            end_date=args.end_date,
            adjust=args.adjust,
            cache_dir=Path(args.cache_dir) if args.cache_dir else None,
            refresh_cache=args.refresh_cache,
            retries=args.retries,
            retry_pause=args.retry_pause,
            source=args.data_source,
        )
    except Exception as exc:  # noqa: BLE001
        return {"symbol": symbol, "name": name, "error": str(exc)}

    min_bars_required = max(cfg.observe_end, 8) + cfg.max_hold_days + 2
    if history.empty or len(history) < min_bars_required:
        return {
            "symbol": symbol,
            "name": name,
            "signals": [],
            "trades": [],
            "current_candidates": [],
            "chain_counts": {"limit_up_count": 0, "shrink_hit_count": 0, "buy_hit_count": 0},
        }

    signals, chain_counts = detect_signals(history, symbol, name, cfg, args.strategy)
    trades = backtest_signals(history, signals, cfg)

    last_date = history["date"].iloc[-1].date().isoformat()
    current_candidates = [s for s in signals if s["buy_signal_date"] == last_date]

    for signal in signals:
        signal.pop("limit_idx", None)
        signal.pop("buy_idx", None)

    return {
        "symbol": symbol,
        "name": name,
        "signals": signals,
        "trades": trades,
        "current_candidates": current_candidates,
        "chain_counts": chain_counts,
    }


def run_strategy(args: argparse.Namespace) -> int:
    strategy_meta = get_strategy_meta(args.strategy)
    output_root = Path(args.output_dir).expanduser()
    run_dt = datetime.now()
    migrate_legacy_output_dirs(output_root)

    universe = load_universe(args)
    if args.max_symbols and args.max_symbols > 0:
        universe = universe[: args.max_symbols]
    if not universe:
        raise RuntimeError("股票池为空，请检查 --symbols / --symbols-file 参数")

    cfg = StrategyConfig(
        observe_start=args.observe_start,
        observe_end=args.observe_end,
        shrink_volume_ratio=args.shrink_volume_ratio,
        low_volume_lookback=args.low_volume_lookback,
        low_volume_ratio_to_limit_day=args.low_volume_ratio_to_limit_day,
        low_volume_ratio_to_recent_avg=args.low_volume_ratio_to_recent_avg,
        lower_shadow_range_ratio=args.lower_shadow_range_ratio,
        lower_shadow_body_ratio=args.lower_shadow_body_ratio,
        buy_search_days_after_shrink=args.buy_search_days_after_shrink,
        max_hold_days=args.max_hold_days,
        recover_tolerance=args.recover_tolerance,
        limit_price_tolerance=args.limit_price_tolerance,
        entry_mode=args.entry_mode,
    )

    output_dir = resolve_unique_dir(build_run_output_dir(output_root, strategy_meta["id"], run_dt))
    output_dir.mkdir(parents=True, exist_ok=True)

    signals_all: list[dict[str, Any]] = []
    trades_all: list[dict[str, Any]] = []
    current_candidates_all: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    chain_totals = {"limit_up_count": 0, "shrink_hit_count": 0, "buy_hit_count": 0}

    start_ts = time.time()
    done = 0
    total = len(universe)

    with futures.ThreadPoolExecutor(max_workers=args.workers) as executor:
        future_map = {
            executor.submit(analyze_symbol, symbol, name, args, cfg): (symbol, name)
            for symbol, name in universe
        }
        for task in futures.as_completed(future_map):
            done += 1
            result = task.result()
            if "error" in result:
                errors.append(
                    {
                        "symbol": result.get("symbol", ""),
                        "name": result.get("name", ""),
                        "error": result["error"],
                    }
                )
            else:
                signals_all.extend(result["signals"])
                trades_all.extend(result["trades"])
                current_candidates_all.extend(result["current_candidates"])
                counts = result.get("chain_counts", {})
                chain_totals["limit_up_count"] += int(counts.get("limit_up_count", 0))
                chain_totals["shrink_hit_count"] += int(counts.get("shrink_hit_count", 0))
                chain_totals["buy_hit_count"] += int(counts.get("buy_hit_count", 0))

            if done % max(1, total // 20) == 0 or done == total:
                elapsed = time.time() - start_ts
                print(f"进度: {done}/{total}, 已用时 {elapsed:.1f}s")

    signal_columns = [
        "symbol",
        "name",
        "strategy_id",
        "strategy_name",
        "signal_reason",
        "limit_ratio",
        "limit_up_date",
        "limit_up_price",
        "limit_up_volume",
        "shrink_date",
        "buy_signal_date",
        "buy_signal_close",
        "buy_signal_volume",
        "limit_to_shrink_days",
        "limit_to_buy_days",
        "vol_ratio_to_limit_day",
        "vol_ratio_to_recent_avg",
        "lower_shadow_range_ratio_actual",
        "lower_shadow_body_ratio_actual",
        "signal_strength_score_raw",
    ]
    signals_df = pd.DataFrame(signals_all, columns=signal_columns)
    if not signals_df.empty:
        signals_df = signals_df.sort_values(["buy_signal_date", "symbol"], ascending=[False, True])
    signals_path = output_dir / "signals_history.csv"
    signals_df.to_csv(signals_path, index=False, encoding="utf-8-sig")

    trade_columns = [
        "symbol",
        "name",
        "strategy_id",
        "strategy_name",
        "signal_reason",
        "limit_up_date",
        "buy_signal_date",
        "entry_date",
        "entry_price",
        "exit_date",
        "exit_price",
        "hold_days",
        "days_to_exit",
        "return_pct",
        "mfe_pct",
        "mae_pct",
        "exit_reason",
        "target_limit_price",
        "symbol_trade_index",
    ]
    trades_df = pd.DataFrame(trades_all, columns=trade_columns)
    if not trades_df.empty:
        trades_df = trades_df.sort_values(["entry_date", "symbol"], ascending=[False, True])
    trades_path = output_dir / "backtest_trades.csv"
    trades_df.to_csv(trades_path, index=False, encoding="utf-8-sig")

    current_df = pd.DataFrame(current_candidates_all, columns=signal_columns)
    if not current_df.empty:
        current_df = current_df.sort_values(["buy_signal_date", "symbol"], ascending=[False, True])
    current_path = output_dir / "current_buy_candidates.csv"
    current_df.to_csv(current_path, index=False, encoding="utf-8-sig")

    errors_df = pd.DataFrame(errors, columns=["symbol", "name", "error"])
    errors_path = output_dir / "errors.csv"
    errors_df.to_csv(errors_path, index=False, encoding="utf-8-sig")

    summary = summarize_trades(trades_df)
    summary.update(
        {
            "scan_symbol_count": total,
            "signal_count": int(len(signals_df)),
            "current_candidate_count": int(len(current_df)),
            "error_symbol_count": int(len(errors_df)),
            "strategy_id": strategy_meta["id"],
            "strategy_name": strategy_meta["name"],
            "strategy_description": strategy_meta["description"],
            "preset": args.preset,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "config": dataclasses.asdict(cfg),
            "date_range": {"start_date": args.start_date, "end_date": args.end_date},
            "funnel": chain_totals,
            "output_root": format_path_for_summary(output_root, Path.cwd()),
            "output_dir": format_path_for_summary(output_dir, Path.cwd()),
        }
    )

    summary_path = output_dir / "backtest_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== 策略执行完成 ===")
    print(f"扫描股票数: {total}")
    print(f"策略: {strategy_meta['name']} ({strategy_meta['id']})")
    print(f"参数预设: {args.preset}")
    print(f"历史信号数: {len(signals_df)}")
    print(f"当前买入候选: {len(current_df)}")
    print(f"回测交易数: {summary['trade_count']}")
    print(f"数据失败股票数: {summary['error_symbol_count']}")
    print(f"胜率: {summary['win_rate_pct']:.2f}%")
    print(f"平均单笔收益: {summary['avg_return_pct']:.2f}%")
    print(f"总复利收益: {summary['total_compound_return_pct']:.2f}%")
    if summary["error_symbol_count"] == total:
        print("提示: 本次所有股票均拉数失败，0信号不具备策略参考意义。")
    print(f"结果目录: {output_dir.resolve()}")
    return 0


def build_synthetic_data() -> pd.DataFrame:
    dates = pd.date_range("2025-01-01", periods=20, freq="B")
    close = np.array(
        [
            10.00,
            11.00,  # 涨停
            10.95,
            10.92,
            10.88,
            10.75,  # 第 4 天: 缩量下跌
            10.80,  # 低量 + 下影线
            10.82,
            10.90,
            11.03,  # 收复涨停价
            11.02,
            11.01,
            11.00,
            10.98,
            10.95,
            10.92,
            10.90,
            10.88,
            10.87,
            10.86,
        ]
    )
    open_ = close.copy()
    high = close + 0.08
    low = close - 0.08
    volume = np.array(
        [
            10_000_000,
            18_000_000,
            13_000_000,
            12_000_000,
            9_000_000,
            7_500_000,
            2_000_000,
            3_200_000,
            4_000_000,
            5_500_000,
            5_200_000,
            4_900_000,
            4_500_000,
            4_300_000,
            4_200_000,
            4_000_000,
            3_800_000,
            3_700_000,
            3_600_000,
            3_500_000,
        ]
    )
    open_[6] = 10.78
    high[6] = 10.84
    low[6] = 10.48  # 明显下影线

    return pd.DataFrame(
        {
            "date": dates,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
        }
    )


def run_self_test() -> int:
    cfg = StrategyConfig()
    df = build_synthetic_data()
    signals, _ = detect_signals(df, symbol="000001", name="平安银行", cfg=cfg, strategy_id="limitup_pullback_hammer")
    trades = backtest_signals(df, signals, cfg=cfg)
    assert len(signals) >= 1, "自测失败：未识别到信号"
    assert len(trades) >= 1, "自测失败：未生成交易"
    print("自测通过。")
    print(f"信号数量: {len(signals)}")
    print(f"交易数量: {len(trades)}")
    if trades:
        print(f"首笔收益: {trades[0]['return_pct']:.2f}%")
    return 0


def build_parser() -> argparse.ArgumentParser:
    default_end = datetime.today().strftime("%Y%m%d")
    default_start = (datetime.today() - timedelta(days=365 * 2)).strftime("%Y%m%d")

    parser = argparse.ArgumentParser(
        description="涨停后 3-5 天缩量下跌 + 低量下影线 买点筛选与回测",
    )
    parser.add_argument("--start-date", default=default_start, help="开始日期: YYYYMMDD")
    parser.add_argument("--end-date", default=default_end, help="结束日期: YYYYMMDD")
    parser.add_argument("--adjust", default="qfq", help="复权方式: qfq/hfq/''(不复权)")
    parser.add_argument("--data-source", choices=["auto", "em", "tx"], default="auto", help="行情源: auto(先em后tx)/em/tx")
    parser.add_argument("--preset", choices=["strict", "medium", "relaxed"], default="relaxed", help="参数预设: strict(严格)/medium(中等严格)/relaxed(宽松)")
    parser.add_argument(
        "--strategy",
        choices=list(STRATEGY_CATALOG.keys()),
        default="limitup_pullback_hammer",
        help="选股策略ID",
    )
    parser.add_argument("--symbols", default="", help="股票代码列表，逗号分隔，如: 000001,600000")
    parser.add_argument("--symbols-file", default="", help="股票池文件路径（txt/csv）")
    parser.add_argument("--max-symbols", type=int, default=0, help="最多扫描股票数，0 为不限制")
    parser.add_argument("--workers", type=int, default=4, help="并行线程数")
    parser.add_argument("--retries", type=int, default=3, help="数据请求重试次数")
    parser.add_argument("--retry-pause", type=float, default=1.5, help="每次重试的基础等待秒数")
    parser.add_argument("--cache-dir", default=".cache/hist", help="历史数据缓存目录，空字符串则禁用")
    parser.add_argument("--refresh-cache", action="store_true", help="忽略缓存，强制重新拉取数据")
    parser.add_argument("--output-dir", default="output", help="输出根目录（每次运行自动创建 strategy_time 子目录）")
    parser.add_argument("--self-test", action="store_true", help="运行内置离线自测")
    parser.add_argument("--list-strategies", action="store_true", help="列出可用策略并退出")

    parser.add_argument("--observe-start", type=int, default=1, help="涨停后观察起始天数")
    parser.add_argument("--observe-end", type=int, default=5, help="涨停后观察结束天数")
    parser.add_argument("--shrink-volume-ratio", type=float, default=0.9, help="缩量下跌: 当日量 <= 前一日量 * 该系数")
    parser.add_argument("--low-volume-lookback", type=int, default=10, help="低量判断回看天数")
    parser.add_argument("--low-volume-ratio-to-limit-day", type=float, default=0.35, help="低量阈值: 当日量 <= 涨停日量 * 系数")
    parser.add_argument("--low-volume-ratio-to-recent-avg", type=float, default=0.6, help="低量阈值: 当日量 <= 近期均量 * 系数")
    parser.add_argument("--lower-shadow-range-ratio", type=float, default=0.35, help="下影线占振幅比例阈值")
    parser.add_argument("--lower-shadow-body-ratio", type=float, default=1.2, help="下影线/实体比例阈值")
    parser.add_argument("--buy-search-days-after-shrink", type=int, default=3, help="缩量下跌后寻找买点的天数")
    parser.add_argument("--max-hold-days", type=int, default=8, help="最多持有天数")
    parser.add_argument("--recover-tolerance", type=float, default=0.002, help="收复涨停价容差")
    parser.add_argument("--limit-price-tolerance", type=float, default=0.01, help="涨停识别价差容差")
    parser.add_argument("--entry-mode", choices=["next_open", "signal_close"], default="next_open", help="入场方式")
    return parser


def validate_args(args: argparse.Namespace) -> None:
    start_dt = parse_date(args.start_date)
    end_dt = parse_date(args.end_date)
    if start_dt > end_dt:
        raise ValueError("开始日期不能晚于结束日期")
    if args.observe_start < 1 or args.observe_end < args.observe_start:
        raise ValueError("观察窗口参数非法: observe_start >=1 且 observe_end >= observe_start")
    if args.workers < 1:
        raise ValueError("workers 必须 >= 1")
    if args.max_hold_days < 1:
        raise ValueError("max_hold_days 必须 >= 1")


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    apply_preset_to_args(args, sys.argv[1:])
    if args.list_strategies:
        for row in get_strategy_catalog():
            print(f"{row['id']}\t{row['name']}\t{row['description']}")
        return 0
    validate_args(args)

    if args.self_test:
        return run_self_test()

    return run_strategy(args)


if __name__ == "__main__":
    raise SystemExit(main())
