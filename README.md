# A 股多策略选股 + 回测

程序文件: `limitup_strategy.py`

## 策略逻辑（链式）

1. 先识别涨停日（作为监控起点）
2. 在涨停后 5 个交易日内，必须出现 `缩量下跌`
3. 在满足第 2 步后，且仍在这 5 天内，再找 `低量 + 下影线` 作为买点
4. 买入后按“缩量小阴小阳整理可持有”的思路持仓
5. 若 8 个交易日内未收复涨停价，则按超时出局

## 安装依赖

```bash
pip install -r requirements.txt
```

## 快速使用

1) 离线自测（不依赖行情接口）:

```bash
python limitup_strategy.py --self-test
```

2) 查看可用策略:

```bash
python limitup_strategy.py --list-strategies
```

3) 扫描指定股票:

```bash
python limitup_strategy.py --symbols 000001,600000 --strategy limitup_pullback_hammer --start-date 20240101 --end-date 20260301
```

4) 扫描股票池文件:

```bash
python limitup_strategy.py --symbols-file symbols.txt --strategy limitup_reclaim_breakout --start-date 20240101 --end-date 20260301
```

5) 全市场扫描（默认）:

```bash
python limitup_strategy.py --start-date 20240101 --end-date 20260301 --workers 6
```

6) 使用中等严格预设（推荐日常）:

```bash
python limitup_strategy.py --symbols-file symbols.txt --data-source tx --preset medium --start-date 20250101 --end-date 20260302
```

## 内置策略

- `limitup_pullback_hammer`: 涨停回踩低量下影（原始策略）
- `limitup_reclaim_breakout`: 涨停回踩反包收复
- `limitup_platform_breakout`: 涨停平台整理突破

研究参考（策略家族来源）见: `docs/strategy_research_notes.md`

## 股票池文件格式

`txt` 每行一个代码，或 `代码,名称`:

```text
000001,平安银行
600000,浦发银行
```

`csv` 支持列名:

- `symbol` / `code` / `代码`
- 可选名称列: `name` / `名称`

## 输出结果

默认输出根目录: `output/`

每次运行会自动创建独立子目录:

- `output/<strategy_id>_<YYYYMMDD_HHMMSS>/`
- 示例: `output/limitup_pullback_hammer_20260302_163000/`
- 若同秒重名，会自动追加后缀（如 `_01`、`_02`）

- `signals_history.csv`: 历史全部买点信号
- `current_buy_candidates.csv`: 最新交易日满足买点的候选
- `backtest_trades.csv`: 回测逐笔交易明细
- `backtest_summary.json`: 回测统计汇总
- `errors.csv`: 拉取失败股票与原因

字段增强（兼容旧文件）:

- `signals_history.csv` / `current_buy_candidates.csv` 新增:
  - `limit_to_shrink_days`
  - `limit_to_buy_days`
  - `vol_ratio_to_limit_day`
  - `vol_ratio_to_recent_avg`
  - `lower_shadow_range_ratio_actual`
  - `lower_shadow_body_ratio_actual`
  - `signal_strength_score_raw`
- `backtest_trades.csv` 新增:
  - `mfe_pct`
  - `mae_pct`
  - `days_to_exit`
  - `symbol_trade_index`
- `backtest_summary.json` 新增:
  - `profit_factor`
  - `payoff_ratio`
  - `expectancy_pct`
  - `std_return_pct`
  - `max_drawdown_pct`
  - `max_consecutive_wins`
  - `max_consecutive_losses`
  - `avg_mfe_pct`
  - `avg_mae_pct`
  - `monthly_stats`
  - `funnel`
  - `output_root`
  - `output_dir`

历史目录迁移:

- 运行策略时会自动扫描项目根目录下的历史 `output_*` 目录
- 自动移动到 `output/legacy/<原目录名>/`
- Dashboard 的目录扫描同时兼容新结构与旧结构

## 本地可视化看板

前端页面目录: `dashboard/`

1) 启动看板服务（在项目根目录执行）:

```bash
python dashboard/server.py
```

2) 浏览器打开:

```text
http://localhost:8000/dashboard/
```

3) 看板核心能力:

- 盘前候选: 评分排序（A/B/C）+ 解释面板 + 多策略字段
- 盘前候选: 点击股票可查看对应日K线（含涨停/缩量/买点标记）
- 回测分析: 12个核心图（累计收益、回撤、滚动胜率、月度收益、月度交易数、收益分布、持有天数、退出原因、symbol贡献、MFE/MAE、漏斗、多目录雷达）
- 交易明细: 多条件筛选
- 信号漏斗: 总漏斗 + 按 symbol 漏斗
- 多目录对比: output 目录排行榜 + 雷达图 + Jaccard 重叠度（可跨策略）
- 运行面板: 支持高级参数运行（含 `strategy` 选择）、实时日志、任务冲突拦截、取消任务、失败日志复制

4) 运行策略（两种）:

- 直接点击“运行默认策略”:
  - 默认等价命令:
    - `python limitup_strategy.py --symbols-file symbols.txt --output-dir output --preset relaxed --data-source auto --workers 6`
  - 注意: `--output-dir` 现在表示“输出根目录”，不是最终结果目录
- 打开“高级运行”面板:
  - 可配置 `preset/start_date/end_date/symbols_file/data_source/workers/output_dir/max_symbols/refresh_cache`
  - 启动后显示 `run_id`、进度和实时 stdout/stderr

5) 手动加载数据（二选一）:

- 输入输出目录名（如 `output/limitup_pullback_hammer_20260302_163000` 或 `output/legacy/output_latest_medium_v3`），点击“加载目录”
- 或点击“文件夹导入”，选中包含以下文件的目录:
  - `backtest_summary.json`
  - `current_buy_candidates.csv`
  - `signals_history.csv`
  - `backtest_trades.csv`
  - `errors.csv`

6) 若只需要纯静态查看（不需要运行按钮和目录排行 API），也可用:

```bash
python -m http.server 8000
```

## 看板 API（dashboard/server.py）

- `GET /api/health`
- `GET /api/strategies`
- `GET /api/kline?symbol=000001&start_date=20250101&end_date=20260302`
- `POST /api/run-default`
- `POST /api/run`
- `GET /api/run/{run_id}`
- `GET /api/run/{run_id}/logs?tail=400`
- `POST /api/run/{run_id}/cancel`
- `GET /api/outputs`

## 关键参数（可调）

- `--observe-start` / `--observe-end`: 涨停后观察窗口（默认 1~5 天）
- `--shrink-volume-ratio`: 缩量下跌阈值（默认 0.9）
- `--low-volume-ratio-to-limit-day`: 低量相对涨停日阈值（默认 0.35）
- `--low-volume-ratio-to-recent-avg`: 低量相对近期均量阈值（默认 0.6）
- `--lower-shadow-range-ratio`: 下影线占振幅比例（默认 0.35）
- `--lower-shadow-body-ratio`: 下影线/实体比例（默认 1.2）
- `--max-hold-days`: 最大持有天数（默认 8）
- `--entry-mode`: `next_open`（默认）或 `signal_close`
- `--data-source`: `auto`（默认，先 EM 后 TX 回退）/ `em` / `tx`
- `--preset`: `relaxed`（默认）/ `medium` / `strict`
- `--strategy`: 选股策略ID（默认 `limitup_pullback_hammer`）
- 若同时传 `--preset` 和具体阈值参数，具体阈值参数优先（会覆盖预设）

## 回测规则说明

- 信号确认于当日收盘后，因此默认按次日开盘价入场（`next_open`）
- 目标价是对应涨停日收盘价（视为“涨停价”）
- 入场后最多持有 8 个交易日:
  - 若期间收盘价收复涨停价，则当日收盘离场
  - 否则第 8 天收盘离场
- 同一只股票若信号重叠，按先来先做，不重叠持仓

## 注意

- 行情接口来自 `akshare`，网络不稳定时可能出现个股拉取失败，失败项会写入 `errors.csv`
- 当 `error_symbol_count == scan_symbol_count` 时，代表本次全部拉数失败，`0` 信号不具备参考意义
- 建议先在少量股票上调参，再做全市场扫描
