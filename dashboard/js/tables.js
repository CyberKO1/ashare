function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll("\"", "&quot;")
    .replaceAll("'", "&#39;");
}

function txt(value, fallback = "-") {
  const v = value ?? "";
  if (v === "" || v === "NaN" || v === "undefined" || v === "null") {
    return fallback;
  }
  return String(v);
}

function pct(value, digits = 2) {
  const n = Number(value);
  return Number.isFinite(n) ? `${n.toFixed(digits)}%` : "-";
}

function num(value, digits = 2) {
  const n = Number(value);
  return Number.isFinite(n) ? n.toFixed(digits) : "-";
}

function clsBySign(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) {
    return "";
  }
  if (n > 0) {
    return "pos";
  }
  if (n < 0) {
    return "neg";
  }
  return "";
}

export function renderKpiGrid(cards) {
  const root = document.getElementById("kpiGrid");
  const defs = {
    策略: "当前加载结果对应的策略名称。",
    Preset: "本次运行阈值预设（strict/medium/relaxed）。",
    扫描股票: "本次回测扫描股票总数。",
    当前候选: "最新交易日仍满足买点条件的候选数量。",
    历史信号: "历史全部买点触发次数。",
    回测交易: "回测产生的有效交易笔数。",
    胜率: "盈利交易笔数 / 总交易笔数。",
    均值收益: "所有交易收益率平均值。",
    中位收益: "所有交易收益率中位数。",
    复利收益: "按交易序列复利累计收益率。",
    "Profit Factor": "总盈利 / 总亏损绝对值。",
    "Payoff Ratio": "平均盈利 / 平均亏损绝对值。",
    Expectancy: "单笔期望收益（综合胜率与盈亏比）。",
    "波动(Std)": "单笔收益率标准差。",
    最大回撤: "按交易序列计算的最大净值回撤。",
    "连胜/连败": "最大连续盈利笔数 / 最大连续亏损笔数。",
    "Avg MFE/MAE": "平均最大有利/不利波动。",
    数据失败: "行情拉取失败股票数量。",
  };
  root.innerHTML = cards
    .map(
      (item) => `
      <article class="kpi-card">
        <div class="kpi-label" title="${escapeHtml(defs[item.key] || "")}">${escapeHtml(item.key)}</div>
        <div class="kpi-value">${escapeHtml(item.value)}</div>
        <div class="kpi-sub">${escapeHtml(item.sub || "")}</div>
      </article>
    `,
    )
    .join("");
}

export function renderCandidateTable(rows, onClickRow) {
  const table = document.getElementById("candidateTable");
  if (!rows.length) {
    table.innerHTML = `<tbody><tr><td class="muted">暂无候选数据</td></tr></tbody>`;
    return;
  }
  const columns = [
    { key: "symbol", label: "代码" },
    { key: "name", label: "名称" },
    { key: "strategy_name", label: "策略" },
    { key: "quality_score", label: "评分" },
    { key: "quality_level", label: "等级" },
    { key: "buy_signal_date", label: "买点日期" },
    { key: "buy_signal_close", label: "买点价" },
    { key: "signal_strength_score_raw", label: "强度" },
  ];
  const thead = `<thead><tr>${columns.map((c) => `<th>${escapeHtml(c.label)}</th>`).join("")}</tr></thead>`;
  const tbody = rows
    .map((row, idx) => {
      const levelClass = `tag tag-${String(row.quality_level || "C").toLowerCase()}`;
      return `
      <tr data-row="${idx}">
        <td>${escapeHtml(row.symbol)}</td>
        <td>${escapeHtml(row.name)}</td>
        <td>${escapeHtml(txt(row.strategy_name || row.strategy_id))}</td>
        <td>${escapeHtml(num(row.quality_score))}</td>
        <td><span class="${levelClass}">${escapeHtml(row.quality_level)}</span></td>
        <td>${escapeHtml(txt(row.buy_signal_date))}</td>
        <td>${escapeHtml(num(row.buy_signal_close))}</td>
        <td>${escapeHtml(num(row.signal_strength_score_raw))}</td>
      </tr>
    `;
    })
    .join("");
  table.innerHTML = `${thead}<tbody>${tbody}</tbody>`;

  const body = table.querySelector("tbody");
  body.addEventListener(
    "click",
    (event) => {
      const tr = event.target.closest("tr");
      if (!tr) {
        return;
      }
      const idx = Number.parseInt(tr.getAttribute("data-row"), 10);
      if (Number.isFinite(idx) && rows[idx]) {
        onClickRow(rows[idx]);
      }
    },
    {},
  );
}

export function renderCandidateDetail(row, symbolTrades) {
  const box = document.getElementById("candidateDetail");
  if (!row) {
    box.innerHTML = `<h3>候选详情</h3><div class="detail-empty">点击左侧候选查看解释信息</div>`;
    return;
  }
  const winRate = symbolTrades.length
    ? (symbolTrades.filter((x) => Number(x.return_pct) > 0).length / symbolTrades.length) * 100
    : NaN;
  const avgReturn = symbolTrades.length
    ? symbolTrades.reduce((a, b) => a + Number(b.return_pct || 0), 0) / symbolTrades.length
    : NaN;
  const items = [
    ["代码", row.symbol],
    ["名称", txt(row.name)],
    ["策略", txt(row.strategy_name || row.strategy_id)],
    ["信号类型", txt(row.signal_reason)],
    ["质量评分", num(row.quality_score)],
    ["评分等级", txt(row.quality_level)],
    ["量能得分", num(row.score_volume)],
    ["下影得分", num(row.score_kline)],
    ["时效得分", num(row.score_recency)],
    ["历史得分", num(row.score_history)],
    ["涨停日", txt(row.limit_up_date)],
    ["缩量日", txt(row.shrink_date)],
    ["买点日", txt(row.buy_signal_date)],
    ["涨停到买点", Number.isFinite(Number(row.limit_to_buy_days)) ? `${row.limit_to_buy_days} 天` : "-"],
    ["量比(买/涨停)", num(row.vol_ratio_to_limit_day, 3)],
    ["量比(买/近期均量)", num(row.vol_ratio_to_recent_avg, 3)],
    ["下影占振幅", num(row.lower_shadow_range_ratio_actual, 3)],
    ["下影/实体", num(row.lower_shadow_body_ratio_actual, 3)],
    ["同股样本数", symbolTrades.length],
    ["同股胜率", pct(winRate)],
    ["同股平均收益", pct(avgReturn)],
  ];
  box.innerHTML = `
    <h3>候选详情</h3>
    <div class="detail-grid">
      ${items
        .map(
          ([k, v]) => `
        <div class="detail-item">
          <span class="k">${escapeHtml(k)}</span>
          <span>${escapeHtml(v)}</span>
        </div>
      `,
        )
        .join("")}
    </div>
  `;
}

export function renderTradesTable(rows) {
  const table = document.getElementById("tradesTable");
  if (!rows.length) {
    table.innerHTML = `<tbody><tr><td class="muted">暂无交易数据</td></tr></tbody>`;
    return;
  }
  const columns = [
    "symbol",
    "name",
    "strategy_name",
    "signal_reason",
    "entry_date",
    "exit_date",
    "hold_days",
    "return_pct",
    "mfe_pct",
    "mae_pct",
    "exit_reason",
    "symbol_trade_index",
  ];
  const thead = `<thead><tr>${columns.map((c) => `<th>${escapeHtml(c)}</th>`).join("")}</tr></thead>`;
  const tbody = rows
    .map((row) => {
      return `
      <tr>
        <td>${escapeHtml(row.symbol)}</td>
        <td>${escapeHtml(row.name)}</td>
        <td>${escapeHtml(txt(row.strategy_name || row.strategy_id))}</td>
        <td>${escapeHtml(txt(row.signal_reason))}</td>
        <td>${escapeHtml(row.entry_date)}</td>
        <td>${escapeHtml(row.exit_date)}</td>
        <td>${escapeHtml(row.hold_days)}</td>
        <td class="${clsBySign(row.return_pct)}">${escapeHtml(pct(row.return_pct))}</td>
        <td>${escapeHtml(pct(row.mfe_pct))}</td>
        <td class="neg">${escapeHtml(pct(row.mae_pct))}</td>
        <td>${escapeHtml(row.exit_reason)}</td>
        <td>${escapeHtml(row.symbol_trade_index)}</td>
      </tr>
    `;
    })
    .join("");
  table.innerHTML = `${thead}<tbody>${tbody}</tbody>`;
}

export function renderFunnelTable(rows) {
  const table = document.getElementById("funnelTable");
  if (!rows.length) {
    table.innerHTML = `<tbody><tr><td class="muted">暂无漏斗数据</td></tr></tbody>`;
    return;
  }
  const cols = ["symbol_name", "buy_count", "trade_count", "trade_conversion_pct"];
  table.innerHTML = `
    <thead><tr>${cols.map((c) => `<th>${escapeHtml(c)}</th>`).join("")}</tr></thead>
    <tbody>
      ${rows
        .map(
          (r) => `
        <tr>
          <td>${escapeHtml(r.symbol_name)}</td>
          <td>${escapeHtml(r.buy_count)}</td>
          <td>${escapeHtml(r.trade_count)}</td>
          <td>${escapeHtml(pct(r.trade_conversion_pct))}</td>
        </tr>
      `,
        )
        .join("")}
    </tbody>
  `;
}

export function renderOutputsTable(rows, selectedSet, onToggle) {
  const table = document.getElementById("outputsTable");
  if (!rows.length) {
    table.innerHTML = `<tbody><tr><td class="muted">未发现可用输出目录</td></tr></tbody>`;
    return;
  }
  table.innerHTML = `
    <thead>
      <tr>
        <th>Rank</th><th>选择</th><th>output_dir</th><th>strategy</th><th>preset</th><th>candidates</th><th>trades</th><th>signals</th>
        <th>win_rate</th><th>avg_return</th><th>compound</th><th>max_dd</th><th>std</th><th>expectancy</th><th>errors</th><th>generated_at</th>
      </tr>
    </thead>
    <tbody>
      ${rows
        .map(
          (r, idx) => `
        <tr data-row="${idx}">
          <td>${escapeHtml(r.rank ?? idx + 1)}</td>
          <td><input type="checkbox" data-toggle="${escapeHtml(r.output_dir)}" ${selectedSet.has(r.output_dir) ? "checked" : ""}></td>
          <td>${escapeHtml(r.output_dir)}</td>
          <td>${escapeHtml(txt(r.strategy_name || r.strategy_id))}</td>
          <td>${escapeHtml(r.preset || "-")}</td>
          <td>${escapeHtml(r.current_candidate_count ?? "-")}</td>
          <td>${escapeHtml(r.trade_count ?? "-")}</td>
          <td>${escapeHtml(r.signal_count ?? "-")}</td>
          <td>${escapeHtml(pct(r.win_rate_pct))}</td>
          <td class="${clsBySign(r.avg_return_pct)}">${escapeHtml(pct(r.avg_return_pct))}</td>
          <td class="${clsBySign(r.total_compound_return_pct)}">${escapeHtml(pct(r.total_compound_return_pct))}</td>
          <td class="${clsBySign(r.max_drawdown_pct)}">${escapeHtml(pct(r.max_drawdown_pct))}</td>
          <td>${escapeHtml(pct(r.std_return_pct))}</td>
          <td class="${clsBySign(r.expectancy_pct)}">${escapeHtml(pct(r.expectancy_pct))}</td>
          <td>${escapeHtml(r.error_symbol_count ?? 0)}</td>
          <td>${escapeHtml(r.generated_at || r.updated_at || "-")}</td>
        </tr>
      `,
        )
        .join("")}
    </tbody>
  `;

  table.querySelectorAll("input[data-toggle]").forEach((input) => {
    input.addEventListener("change", () => {
      onToggle(input.getAttribute("data-toggle"), input.checked);
    });
  });
}

export function renderJaccardTable(rows, dirs) {
  const table = document.getElementById("jaccardTable");
  if (!dirs.length) {
    table.innerHTML = `<tbody><tr><td class="muted">请先选择目录并执行对比</td></tr></tbody>`;
    return;
  }
  const head = `<thead><tr><th>目录</th>${dirs.map((d) => `<th>${escapeHtml(d)}</th>`).join("")}</tr></thead>`;
  const body = dirs
    .map((dirA, i) => {
      const tds = dirs
        .map((dirB, j) => {
          const v = rows?.[i]?.[j];
          return `<td>${escapeHtml(Number.isFinite(v) ? `${v.toFixed(3)}` : "-")}</td>`;
        })
        .join("");
      return `<tr><td>${escapeHtml(dirA)}</td>${tds}</tr>`;
    })
    .join("");
  table.innerHTML = `${head}<tbody>${body}</tbody>`;
}

export function exportRowsToCsv(rows, fileName) {
  if (!rows.length) {
    return;
  }
  const headers = Object.keys(rows[0]);
  const lines = [headers.join(",")];
  for (const row of rows) {
    const line = headers
      .map((h) => {
        const cell = String(row[h] ?? "");
        if (cell.includes(",") || cell.includes("\"") || cell.includes("\n")) {
          return `"${cell.replaceAll("\"", "\"\"")}"`;
        }
        return cell;
      })
      .join(",");
    lines.push(line);
  }
  const blob = new Blob(["\ufeff", lines.join("\n")], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = fileName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}
