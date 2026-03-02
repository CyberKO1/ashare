function clip01(x) {
  if (!Number.isFinite(x)) {
    return 0;
  }
  return Math.max(0, Math.min(1, x));
}

function daysBetween(latestDate, targetDate) {
  const a = new Date(`${latestDate}T00:00:00`);
  const b = new Date(`${targetDate}T00:00:00`);
  if (Number.isNaN(a.valueOf()) || Number.isNaN(b.valueOf())) {
    return 0;
  }
  return Math.max(0, Math.round((a - b) / (24 * 3600 * 1000)));
}

function grade(score) {
  if (score >= 80) {
    return "A";
  }
  if (score >= 65) {
    return "B";
  }
  return "C";
}

function scoreVolume(row) {
  const limitRatio = Number(row.vol_ratio_to_limit_day);
  const avgRatio = Number(row.vol_ratio_to_recent_avg);
  const s1 = clip01(1 - limitRatio / 0.8);
  const s2 = clip01(1 - avgRatio / 1.0);
  return (s1 * 0.6 + s2 * 0.4) * 35;
}

function scoreKline(row) {
  const range = Number(row.lower_shadow_range_ratio_actual);
  const body = Number(row.lower_shadow_body_ratio_actual);
  const s1 = clip01(range / 0.6);
  const s2 = clip01(body / 2.5);
  return (s1 * 0.55 + s2 * 0.45) * 25;
}

function scoreRecency(row, latestDate) {
  const days = daysBetween(latestDate, row.buy_signal_date || latestDate);
  return clip01(1 - days / 15) * 15;
}

function scoreSymbolHistory(row, symbolStats) {
  const stat = symbolStats.get(row.symbol) || { cnt: 0, win_rate: 0.5, avg_return: 0 };
  const cntWeight = clip01(stat.cnt / 12);
  const winScore = clip01((stat.win_rate - 0.35) / 0.35);
  const retScore = clip01((stat.avg_return + 4) / 12);
  const blended = 0.55 * winScore + 0.45 * retScore;
  return blended * cntWeight * 25 + (1 - cntWeight) * 10;
}

function buildSymbolStats(trades) {
  const map = new Map();
  for (const trade of trades) {
    const symbol = trade.symbol;
    const item = map.get(symbol) || { cnt: 0, wins: 0, sum: 0 };
    item.cnt += 1;
    item.wins += trade.return_pct > 0 ? 1 : 0;
    item.sum += trade.return_pct;
    map.set(symbol, item);
  }
  const out = new Map();
  for (const [symbol, item] of map.entries()) {
    out.set(symbol, {
      cnt: item.cnt,
      win_rate: item.cnt ? item.wins / item.cnt : 0,
      avg_return: item.cnt ? item.sum / item.cnt : 0,
    });
  }
  return out;
}

export function scoreCandidates(candidates, trades, signals) {
  if (!candidates.length) {
    return [];
  }
  const symbolStats = buildSymbolStats(trades);
  const latestDate = [candidates, signals]
    .flat()
    .map((x) => x.buy_signal_date || "")
    .sort()
    .at(-1) || "";

  return candidates
    .map((row) => {
      const volumeScore = scoreVolume(row);
      const klineScore = scoreKline(row);
      const recencyScore = scoreRecency(row, latestDate);
      const historyScore = scoreSymbolHistory(row, symbolStats);
      const total = volumeScore + klineScore + recencyScore + historyScore;
      return {
        ...row,
        quality_score: Number(total.toFixed(2)),
        quality_level: grade(total),
        score_volume: Number(volumeScore.toFixed(2)),
        score_kline: Number(klineScore.toFixed(2)),
        score_recency: Number(recencyScore.toFixed(2)),
        score_history: Number(historyScore.toFixed(2)),
      };
    })
    .sort((a, b) => b.quality_score - a.quality_score);
}

