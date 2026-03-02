function stripBom(text) {
  return String(text || "").replace(/^\uFEFF/, "");
}

function toNumber(value) {
  if (value === null || value === undefined || value === "") {
    return NaN;
  }
  const n = Number.parseFloat(String(value).replaceAll(",", ""));
  return Number.isFinite(n) ? n : NaN;
}

function toInt(value, fallback = 0) {
  const n = Number.parseInt(String(value), 10);
  return Number.isFinite(n) ? n : fallback;
}

function csvToRows(input) {
  const rows = [];
  let row = [];
  let value = "";
  let inQuotes = false;

  for (let i = 0; i < input.length; i += 1) {
    const char = input[i];
    const next = input[i + 1];

    if (char === "\"") {
      if (inQuotes && next === "\"") {
        value += "\"";
        i += 1;
      } else {
        inQuotes = !inQuotes;
      }
      continue;
    }
    if (char === "," && !inQuotes) {
      row.push(value);
      value = "";
      continue;
    }
    if ((char === "\n" || char === "\r") && !inQuotes) {
      if (char === "\r" && next === "\n") {
        i += 1;
      }
      row.push(value);
      rows.push(row);
      row = [];
      value = "";
      continue;
    }
    value += char;
  }
  row.push(value);
  rows.push(row);
  return rows;
}

export function parseCSV(text) {
  const trimmed = stripBom(text).trim();
  if (!trimmed) {
    return [];
  }
  const rows = csvToRows(trimmed);
  if (!rows.length) {
    return [];
  }
  const headers = rows[0].map((h) => stripBom(h).trim());
  const out = [];
  for (let i = 1; i < rows.length; i += 1) {
    const row = rows[i];
    if (row.length === 1 && row[0] === "") {
      continue;
    }
    const obj = {};
    for (let j = 0; j < headers.length; j += 1) {
      obj[headers[j]] = row[j] ?? "";
    }
    out.push(obj);
  }
  return out;
}

function buildHistogram(values, binCount = 16) {
  if (!values.length) {
    return { labels: [], data: [] };
  }
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const bins = Array.from({ length: binCount }, () => 0);
  for (const value of values) {
    const idx = Math.min(binCount - 1, Math.floor(((value - min) / span) * binCount));
    bins[idx] += 1;
  }
  const labels = bins.map((_, i) => {
    const start = min + (span / binCount) * i;
    const end = min + (span / binCount) * (i + 1);
    return `${start.toFixed(1)} ~ ${end.toFixed(1)}`;
  });
  return { labels, data: bins };
}

function monthOf(dateText) {
  const s = String(dateText || "");
  return s.length >= 7 ? s.slice(0, 7) : "";
}

function buildMonthlyFromTrades(trades) {
  const map = new Map();
  for (const t of trades) {
    const month = monthOf(t.entry_date);
    if (!month) {
      continue;
    }
    const entry = map.get(month) || { returns: [], cnt: 0 };
    entry.cnt += 1;
    entry.returns.push(t.return_pct);
    map.set(month, entry);
  }
  const months = Array.from(map.keys()).sort();
  const monthlyReturns = [];
  const monthlyTradeCount = [];
  for (const month of months) {
    const item = map.get(month);
    const avgReturn = item.returns.reduce((a, b) => a + b, 0) / item.returns.length;
    monthlyReturns.push(avgReturn);
    monthlyTradeCount.push(item.cnt);
  }
  return { months, monthlyReturns, monthlyTradeCount };
}

function buildMonthlyFromSummary(summary) {
  const stats = summary?.monthly_stats;
  if (!stats || typeof stats !== "object") {
    return { months: [], monthlyReturns: [], monthlyTradeCount: [] };
  }
  const months = Object.keys(stats).sort();
  return {
    months,
    monthlyReturns: months.map((m) => toNumber(stats[m]?.total_compound_return_pct ?? stats[m]?.avg_return_pct ?? 0)),
    monthlyTradeCount: months.map((m) => toInt(stats[m]?.trade_count, 0)),
  };
}

function computeEquityAndDrawdown(trades) {
  const labels = [];
  const equityPct = [];
  const drawdownPct = [];
  const rollingWin = [];
  const rollingWindow = 20;
  let equity = 1;
  let peak = 1;
  for (let i = 0; i < trades.length; i += 1) {
    const ret = trades[i].return_pct / 100;
    equity *= 1 + ret;
    peak = Math.max(peak, equity);
    labels.push(String(i + 1));
    equityPct.push((equity - 1) * 100);
    drawdownPct.push(((equity - peak) / peak) * 100);
    const start = Math.max(0, i - rollingWindow + 1);
    const slice = trades.slice(start, i + 1);
    const winRate = slice.length ? (slice.filter((x) => x.return_pct > 0).length / slice.length) * 100 : 0;
    rollingWin.push(winRate);
  }
  return { labels, equityPct, drawdownPct, rollingWin };
}

function buildExitReason(trades) {
  const map = new Map();
  for (const t of trades) {
    const key = String(t.exit_reason || "unknown");
    map.set(key, (map.get(key) || 0) + 1);
  }
  return Array.from(map.entries()).map(([name, value]) => ({ name, value }));
}

function buildSymbolContribution(trades) {
  const map = new Map();
  for (const t of trades) {
    const symbol = String(t.symbol || "").padStart(6, "0");
    const name = t.name || "";
    const key = `${symbol} ${name}`.trim();
    map.set(key, (map.get(key) || 0) + t.return_pct);
  }
  const arr = Array.from(map.entries()).map(([name, value]) => ({ name, value }));
  arr.sort((a, b) => b.value - a.value);
  const top = arr.slice(0, 8);
  const bottom = arr.slice(-8).reverse();
  return { top, bottom, merged: [...top, ...bottom] };
}

function buildFunnel(summary, signals, trades) {
  const funnel = summary?.funnel || {};
  const limit = toInt(funnel.limit_up_count, signals.length);
  const shrink = toInt(funnel.shrink_hit_count, signals.length);
  const buy = toInt(funnel.buy_hit_count, signals.length);
  const trade = trades.length;
  return {
    total: [
      { name: "涨停事件", value: limit },
      { name: "缩量下跌命中", value: shrink },
      { name: "低量下影命中", value: buy },
      { name: "成交交易", value: trade },
    ],
  };
}

function buildSymbolFunnel(signals, trades) {
  const buyBySymbol = new Map();
  for (const s of signals) {
    const symbol = String(s.symbol || "").padStart(6, "0");
    const name = s.name || "";
    const key = `${symbol} ${name}`.trim();
    buyBySymbol.set(key, (buyBySymbol.get(key) || 0) + 1);
  }

  const tradeBySymbol = new Map();
  for (const t of trades) {
    const symbol = String(t.symbol || "").padStart(6, "0");
    const name = t.name || "";
    const key = `${symbol} ${name}`.trim();
    tradeBySymbol.set(key, (tradeBySymbol.get(key) || 0) + 1);
  }

  const rows = Array.from(buyBySymbol.entries()).map(([symbol_name, buy_count]) => {
    const trade_count = tradeBySymbol.get(symbol_name) || 0;
    return {
      symbol_name,
      limit_count_proxy: buy_count,
      shrink_count_proxy: buy_count,
      buy_count,
      trade_count,
      trade_conversion_pct: buy_count > 0 ? (trade_count / buy_count) * 100 : 0,
    };
  });
  rows.sort((a, b) => b.buy_count - a.buy_count);
  return rows.slice(0, 15);
}

export function normalizeLoadedData(loaded) {
  const summary = JSON.parse(stripBom(loaded["backtest_summary.json"] || "{}"));
  const candidates = parseCSV(loaded["current_buy_candidates.csv"] || "");
  const signals = parseCSV(loaded["signals_history.csv"] || "");
  const trades = parseCSV(loaded["backtest_trades.csv"] || "");
  const errors = parseCSV(loaded["errors.csv"] || "");

  const candidatesN = candidates.map((row) => ({
    ...row,
    symbol: String(row.symbol || "").padStart(6, "0"),
    strategy_id: row.strategy_id || summary.strategy_id || "",
    strategy_name: row.strategy_name || summary.strategy_name || row.strategy_id || summary.strategy_id || "",
    signal_reason: row.signal_reason || "",
    buy_signal_close: toNumber(row.buy_signal_close),
    buy_signal_volume: toNumber(row.buy_signal_volume),
    limit_up_price: toNumber(row.limit_up_price),
    limit_up_volume: toNumber(row.limit_up_volume),
    limit_to_shrink_days: toInt(row.limit_to_shrink_days, 0),
    limit_to_buy_days: toInt(row.limit_to_buy_days, 0),
    vol_ratio_to_limit_day: toNumber(row.vol_ratio_to_limit_day),
    vol_ratio_to_recent_avg: toNumber(row.vol_ratio_to_recent_avg),
    lower_shadow_range_ratio_actual: toNumber(row.lower_shadow_range_ratio_actual),
    lower_shadow_body_ratio_actual: toNumber(row.lower_shadow_body_ratio_actual),
    signal_strength_score_raw: toNumber(row.signal_strength_score_raw),
  }));

  const signalsN = signals.map((row) => ({
    ...row,
    symbol: String(row.symbol || "").padStart(6, "0"),
    strategy_id: row.strategy_id || summary.strategy_id || "",
    strategy_name: row.strategy_name || summary.strategy_name || row.strategy_id || summary.strategy_id || "",
    signal_reason: row.signal_reason || "",
    buy_signal_close: toNumber(row.buy_signal_close),
    buy_signal_volume: toNumber(row.buy_signal_volume),
    signal_strength_score_raw: toNumber(row.signal_strength_score_raw),
    limit_to_buy_days: toInt(row.limit_to_buy_days, 0),
  }));

  const tradesN = trades
    .map((row) => ({
      ...row,
      symbol: String(row.symbol || "").padStart(6, "0"),
      strategy_id: row.strategy_id || summary.strategy_id || "",
      strategy_name: row.strategy_name || summary.strategy_name || row.strategy_id || summary.strategy_id || "",
      signal_reason: row.signal_reason || "",
      entry_price: toNumber(row.entry_price),
      exit_price: toNumber(row.exit_price),
      return_pct: toNumber(row.return_pct),
      hold_days: toInt(row.hold_days, 0),
      days_to_exit: toInt(row.days_to_exit, toInt(row.hold_days, 0)),
      mfe_pct: toNumber(row.mfe_pct),
      mae_pct: toNumber(row.mae_pct),
      symbol_trade_index: toInt(row.symbol_trade_index, 0),
    }))
    .filter((row) => Number.isFinite(row.return_pct));

  const equity = computeEquityAndDrawdown(tradesN);
  const monthlyFromSummary = buildMonthlyFromSummary(summary);
  const monthly = monthlyFromSummary.months.length ? monthlyFromSummary : buildMonthlyFromTrades(tradesN);
  const returnHist = buildHistogram(tradesN.map((x) => x.return_pct), 18);
  const holdHist = buildHistogram(tradesN.map((x) => x.hold_days), 12);
  const exitReason = buildExitReason(tradesN);
  const symbolContribution = buildSymbolContribution(tradesN);
  const funnel = buildFunnel(summary, signalsN, tradesN);
  const symbolFunnel = buildSymbolFunnel(signalsN, tradesN);

  return {
    summary,
    candidates: candidatesN,
    signals: signalsN,
    trades: tradesN,
    errors,
    derived: {
      equity,
      monthly,
      returnHist,
      holdHist,
      exitReason,
      symbolContribution,
      funnel,
      symbolFunnel,
    },
  };
}

export function buildKpiCards(summary) {
  const safeNum = (v, d = 2) => {
    const n = toNumber(v);
    return Number.isFinite(n) ? n.toFixed(d) : "-";
  };
  const safeInt = (v) => (Number.isFinite(Number(v)) ? toInt(v, 0) : "-");
  return [
    { key: "策略", value: summary.strategy_name || summary.strategy_id || "-", sub: "Strategy" },
    { key: "Preset", value: summary.preset || "-", sub: "参数预设" },
    { key: "扫描股票", value: safeInt(summary.scan_symbol_count), sub: "Universe" },
    { key: "当前候选", value: safeInt(summary.current_candidate_count), sub: "Candidates" },
    { key: "历史信号", value: safeInt(summary.signal_count), sub: "Signals" },
    { key: "回测交易", value: safeInt(summary.trade_count), sub: "Trades" },
    { key: "胜率", value: `${safeNum(summary.win_rate_pct)}%`, sub: "Win Rate" },
    { key: "均值收益", value: `${safeNum(summary.avg_return_pct)}%`, sub: "Avg Return" },
    { key: "中位收益", value: `${safeNum(summary.median_return_pct)}%`, sub: "Median Return" },
    { key: "复利收益", value: `${safeNum(summary.total_compound_return_pct)}%`, sub: "Compound" },
    { key: "Profit Factor", value: safeNum(summary.profit_factor), sub: "收益因子" },
    { key: "Payoff Ratio", value: safeNum(summary.payoff_ratio), sub: "盈亏比" },
    { key: "Expectancy", value: `${safeNum(summary.expectancy_pct)}%`, sub: "期望收益" },
    { key: "波动(Std)", value: `${safeNum(summary.std_return_pct)}%`, sub: "Std Return" },
    { key: "最大回撤", value: `${safeNum(summary.max_drawdown_pct)}%`, sub: "Max Drawdown" },
    { key: "连胜/连败", value: `${safeInt(summary.max_consecutive_wins)} / ${safeInt(summary.max_consecutive_losses)}`, sub: "Streak" },
    { key: "Avg MFE/MAE", value: `${safeNum(summary.avg_mfe_pct)}% / ${safeNum(summary.avg_mae_pct)}%`, sub: "Hold Risk" },
    { key: "数据失败", value: safeInt(summary.error_symbol_count), sub: "Errors" },
  ];
}

export function buildCompareMetrics(item) {
  return {
    win_rate_pct: toNumber(item.win_rate_pct),
    total_compound_return_pct: toNumber(item.total_compound_return_pct),
    avg_return_pct: toNumber(item.avg_return_pct),
    expectancy_pct: toNumber(item.expectancy_pct),
    std_return_pct: toNumber(item.std_return_pct),
    max_drawdown_pct: toNumber(item.max_drawdown_pct),
    candidate_count: toInt(item.current_candidate_count, 0),
    trade_count: toInt(item.trade_count, 0),
    signal_count: toInt(item.signal_count, 0),
    error_symbol_count: toInt(item.error_symbol_count, 0),
  };
}

export function formatDateTime(text) {
  return text || "-";
}

export function numberText(value, digits = 2) {
  const n = toNumber(value);
  if (!Number.isFinite(n)) {
    return "-";
  }
  return n.toFixed(digits);
}

export function percentText(value, digits = 2) {
  const n = toNumber(value);
  if (!Number.isFinite(n)) {
    return "-";
  }
  return `${n.toFixed(digits)}%`;
}
