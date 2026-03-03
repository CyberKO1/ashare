const chartMap = new Map();

function getChart(id) {
  const dom = document.getElementById(id);
  if (!dom) {
    return null;
  }
  let chart = chartMap.get(id);
  if (!chart) {
    chart = echarts.init(dom, null, { renderer: "canvas" });
    chartMap.set(id, chart);
  }
  return chart;
}

function emptyOption(title = "暂无数据") {
  return {
    title: {
      text: title,
      left: "center",
      top: "center",
      textStyle: { color: "#8ca5bf", fontSize: 14, fontWeight: 500 },
    },
    xAxis: { show: false },
    yAxis: { show: false },
    series: [],
    backgroundColor: "transparent",
  };
}

function baseGrid() {
  return {
    left: 48,
    right: 14,
    top: 26,
    bottom: 34,
  };
}

export function resizeAllCharts() {
  for (const chart of chartMap.values()) {
    chart.resize();
  }
}

export function renderOverviewCharts(derived) {
  renderLine("chartCumulative", "累计收益(%)", derived?.equity?.labels || [], derived?.equity?.equityPct || [], "#f59f2f");
  renderLine("chartDrawdown", "回撤(%)", derived?.equity?.labels || [], derived?.equity?.drawdownPct || [], "#ef5b5b");
  renderLine("chartRollingWin", "滚动胜率(%)", derived?.equity?.labels || [], derived?.equity?.rollingWin || [], "#57b1ff");
  renderBar("chartMonthlyReturn", derived?.monthly?.months || [], derived?.monthly?.monthlyReturns || [], "#6fcf8f");
  renderBar("chartMonthlyTrades", derived?.monthly?.months || [], derived?.monthly?.monthlyTradeCount || [], "#67b7ff");
  renderBar("chartReturnDist", derived?.returnHist?.labels || [], derived?.returnHist?.data || [], "#b596ff", true);
  renderBar("chartHoldDays", derived?.holdHist?.labels || [], derived?.holdHist?.data || [], "#f0b258", true);
  renderPie("chartExitReason", derived?.exitReason || []);
  renderContribution("chartSymbolContribution", derived?.symbolContribution?.merged || []);
  renderMfeMae("chartMfeMae", derived?.trades || []);
}

function axisIndexOfDate(labels, dateText) {
  if (!dateText) {
    return -1;
  }
  return labels.indexOf(String(dateText));
}

function setCandidateKlineMeta(text) {
  const node = document.getElementById("candidateKlineMeta");
  if (!node) {
    return;
  }
  node.textContent = text || "点击左侧候选查看日K线";
}

export function renderCandidateKline(payload) {
  const chart = getChart("chartCandidateKline");
  if (!chart) {
    return;
  }
  if (!payload) {
    setCandidateKlineMeta("点击左侧候选查看日K线");
    chart.setOption(emptyOption("点击候选查看日K线"));
    return;
  }
  if (payload.loading) {
    setCandidateKlineMeta(`${payload.name || payload.symbol || "-"} (${payload.symbol || "-"}) · 加载中`);
    chart.setOption(emptyOption("日K线加载中..."));
    return;
  }
  if (payload.error) {
    setCandidateKlineMeta(`${payload.name || payload.symbol || "-"} (${payload.symbol || "-"})`);
    chart.setOption(emptyOption(payload.error));
    return;
  }
  const rows = payload.rows || [];
  if (!rows.length) {
    setCandidateKlineMeta(`${payload.name || payload.symbol || "-"} (${payload.symbol || "-"})`);
    chart.setOption(emptyOption("暂无K线数据"));
    return;
  }
  setCandidateKlineMeta(`${payload.name || payload.symbol || "-"} (${payload.symbol || "-"})`);

  const labels = rows.map((x) => String(x.date || ""));
  const candle = rows.map((x) => [Number(x.open || 0), Number(x.close || 0), Number(x.low || 0), Number(x.high || 0)]);
  const volume = rows.map((x) => Number(x.volume || 0));
  const markerDefs = [
    { name: "涨停日", date: payload.limit_up_date, color: "#f6c453" },
    { name: "缩量日", date: payload.shrink_date, color: "#57b1ff" },
    { name: "买点日", date: payload.buy_signal_date, color: "#1bc27a" },
  ];
  const markerLines = markerDefs
    .filter((x) => axisIndexOfDate(labels, x.date) >= 0)
    .map((x) => ({
      name: x.name,
      xAxis: x.date,
      label: { formatter: x.name, color: x.color, fontSize: 10, distance: 2 },
      lineStyle: { color: x.color, width: 1.2, type: "dashed" },
    }));

  chart.setOption({
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "cross" },
    },
    axisPointer: {
      link: [{ xAxisIndex: [0, 1] }],
      label: { backgroundColor: "#304b69" },
    },
    grid: [
      { left: 48, right: 12, top: 10, height: "64%" },
      { left: 48, right: 12, top: "73%", bottom: 24 },
    ],
    xAxis: [
      {
        type: "category",
        data: labels,
        boundaryGap: true,
        axisLine: { lineStyle: { color: "#3a5573" } },
        axisLabel: { color: "#9fb4c9", showMinLabel: true, showMaxLabel: true, hideOverlap: true },
        min: "dataMin",
        max: "dataMax",
      },
      {
        type: "category",
        gridIndex: 1,
        data: labels,
        boundaryGap: true,
        axisLine: { lineStyle: { color: "#3a5573" } },
        axisLabel: { show: false },
        axisTick: { show: false },
        min: "dataMin",
        max: "dataMax",
      },
    ],
    yAxis: [
      {
        scale: true,
        splitArea: { show: false },
        axisLine: { lineStyle: { color: "#3a5573" } },
        axisLabel: { color: "#9fb4c9" },
        splitLine: { lineStyle: { color: "rgba(130,160,190,0.12)" } },
      },
      {
        scale: true,
        gridIndex: 1,
        splitNumber: 2,
        axisLine: { lineStyle: { color: "#3a5573" } },
        axisLabel: { color: "#9fb4c9" },
        splitLine: { show: false },
      },
    ],
    dataZoom: [
      { type: "inside", xAxisIndex: [0, 1], start: 55, end: 100 },
      { show: true, type: "slider", xAxisIndex: [0, 1], bottom: 0, height: 16, start: 55, end: 100 },
    ],
    series: [
      {
        name: "K线",
        type: "candlestick",
        data: candle,
        itemStyle: {
          color: "#ef5b5b",
          color0: "#1bc27a",
          borderColor: "#ef5b5b",
          borderColor0: "#1bc27a",
        },
        markLine:
          markerLines.length > 0
            ? {
                symbol: ["none", "none"],
                label: { show: true },
                data: markerLines,
              }
            : undefined,
      },
      {
        name: "成交量",
        type: "bar",
        xAxisIndex: 1,
        yAxisIndex: 1,
        data: volume,
        itemStyle: {
          color: (params) => {
            const idx = params.dataIndex;
            const item = candle[idx] || [0, 0];
            return item[1] >= item[0] ? "rgba(239,91,91,0.7)" : "rgba(27,194,122,0.7)";
          },
        },
      },
    ],
  });
}

function renderLine(id, yName, labels, values, color) {
  const chart = getChart(id);
  if (!chart) {
    return;
  }
  if (!values.length) {
    chart.setOption(emptyOption());
    return;
  }
  chart.setOption({
    tooltip: { trigger: "axis" },
    grid: baseGrid(),
    xAxis: {
      type: "category",
      data: labels,
      axisLabel: { color: "#9fb4c9", showMinLabel: true, showMaxLabel: true },
      axisLine: { lineStyle: { color: "#3a5573" } },
    },
    yAxis: {
      type: "value",
      name: yName,
      axisLabel: { color: "#9fb4c9" },
      splitLine: { lineStyle: { color: "rgba(130,160,190,0.12)" } },
      axisLine: { lineStyle: { color: "#3a5573" } },
      nameTextStyle: { color: "#95adc4" },
    },
    series: [
      {
        type: "line",
        data: values,
        smooth: true,
        showSymbol: false,
        lineStyle: { width: 2, color },
        areaStyle: { color: `${color}33` },
      },
    ],
  });
}

function renderBar(id, labels, values, color, rotate = false) {
  const chart = getChart(id);
  if (!chart) {
    return;
  }
  if (!values.length) {
    chart.setOption(emptyOption());
    return;
  }
  chart.setOption({
    tooltip: { trigger: "axis" },
    grid: baseGrid(),
    xAxis: {
      type: "category",
      data: labels,
      axisLabel: { color: "#9fb4c9", interval: 0, rotate: rotate ? 35 : 0 },
      axisLine: { lineStyle: { color: "#3a5573" } },
    },
    yAxis: {
      type: "value",
      axisLabel: { color: "#9fb4c9" },
      splitLine: { lineStyle: { color: "rgba(130,160,190,0.12)" } },
      axisLine: { lineStyle: { color: "#3a5573" } },
    },
    series: [
      {
        type: "bar",
        data: values,
        barMaxWidth: 22,
        itemStyle: { color },
      },
    ],
  });
}

function renderPie(id, data) {
  const chart = getChart(id);
  if (!chart) {
    return;
  }
  if (!data.length) {
    chart.setOption(emptyOption());
    return;
  }
  chart.setOption({
    tooltip: { trigger: "item" },
    legend: { bottom: 0, textStyle: { color: "#9fb4c9" } },
    series: [
      {
        type: "pie",
        radius: ["38%", "68%"],
        center: ["50%", "45%"],
        data,
        label: { color: "#d5e3f0" },
      },
    ],
  });
}

function renderContribution(id, data) {
  const chart = getChart(id);
  if (!chart) {
    return;
  }
  if (!data.length) {
    chart.setOption(emptyOption());
    return;
  }
  const labels = data.map((x) => x.name);
  const vals = data.map((x) => Number(x.value || 0));
  chart.setOption({
    tooltip: { trigger: "axis" },
    grid: { left: 110, right: 20, top: 20, bottom: 20 },
    xAxis: {
      type: "value",
      axisLabel: { color: "#9fb4c9" },
      splitLine: { lineStyle: { color: "rgba(130,160,190,0.12)" } },
    },
    yAxis: {
      type: "category",
      data: labels,
      axisLabel: { color: "#9fb4c9" },
      axisLine: { lineStyle: { color: "#3a5573" } },
    },
    series: [
      {
        type: "bar",
        data: vals,
        itemStyle: {
          color: (p) => (p.value >= 0 ? "#22c37a" : "#ef5b5b"),
        },
      },
    ],
  });
}

function renderMfeMae(id, trades) {
  const chart = getChart(id);
  if (!chart) {
    return;
  }
  const points = trades
    .filter((x) => Number.isFinite(x.mfe_pct) && Number.isFinite(x.mae_pct))
    .map((x) => [x.mae_pct, x.mfe_pct, x.return_pct]);
  if (!points.length) {
    chart.setOption(emptyOption());
    return;
  }
  chart.setOption({
    tooltip: {
      trigger: "item",
      formatter: (p) => `MAE: ${p.value[0].toFixed(2)}%<br>MFE: ${p.value[1].toFixed(2)}%<br>收益: ${p.value[2].toFixed(2)}%`,
    },
    grid: baseGrid(),
    xAxis: {
      type: "value",
      name: "MAE(%)",
      axisLabel: { color: "#9fb4c9" },
      splitLine: { lineStyle: { color: "rgba(130,160,190,0.12)" } },
    },
    yAxis: {
      type: "value",
      name: "MFE(%)",
      axisLabel: { color: "#9fb4c9" },
      splitLine: { lineStyle: { color: "rgba(130,160,190,0.12)" } },
    },
    series: [
      {
        type: "scatter",
        data: points,
        symbolSize: 7,
        itemStyle: {
          color: (p) => (p.value[2] >= 0 ? "#29ca82" : "#ef5b5b"),
        },
      },
    ],
  });
}

export function renderFunnelCharts(derived) {
  const totalData = derived?.funnel?.total || [];
  const symbolRows = derived?.symbolFunnel || [];
  renderFunnelTotal("chartFunnelTotal", totalData);
  renderFunnelSymbol("chartFunnelSymbol", symbolRows);
}

function renderFunnelTotal(id, data) {
  const chart = getChart(id);
  if (!chart) {
    return;
  }
  if (!data.length) {
    chart.setOption(emptyOption());
    return;
  }
  chart.setOption({
    tooltip: { trigger: "item" },
    series: [
      {
        type: "funnel",
        left: "10%",
        top: 20,
        bottom: 20,
        width: "80%",
        minSize: "10%",
        maxSize: "95%",
        sort: "descending",
        gap: 2,
        label: { color: "#d8e6f4" },
        data,
      },
    ],
  });
}

function renderFunnelSymbol(id, rows) {
  const chart = getChart(id);
  if (!chart) {
    return;
  }
  if (!rows.length) {
    chart.setOption(emptyOption());
    return;
  }
  const labels = rows.map((x) => x.symbol_name);
  const buy = rows.map((x) => x.buy_count);
  const trade = rows.map((x) => x.trade_count);
  chart.setOption({
    tooltip: { trigger: "axis" },
    grid: { left: 120, right: 20, top: 20, bottom: 20 },
    xAxis: {
      type: "value",
      axisLabel: { color: "#9fb4c9" },
      splitLine: { lineStyle: { color: "rgba(130,160,190,0.12)" } },
    },
    yAxis: {
      type: "category",
      data: labels,
      axisLabel: { color: "#9fb4c9" },
      axisLine: { lineStyle: { color: "#3a5573" } },
    },
    series: [
      { name: "买点", type: "bar", stack: "total", data: buy, itemStyle: { color: "#4ea7ff" } },
      { name: "成交", type: "bar", stack: "total", data: trade, itemStyle: { color: "#27c477" } },
    ],
  });
}

export function renderCompareCharts(selectedRows) {
  renderCompareRadar("chartCompareRadar", selectedRows);
  renderCompareBar("chartCompareBar", selectedRows);
}

function renderCompareRadar(id, rows) {
  const chart = getChart(id);
  if (!chart) {
    return;
  }
  if (!rows.length) {
    chart.setOption(emptyOption("请选择输出目录后对比"));
    return;
  }

  const maxWin = Math.max(60, ...rows.map((x) => Number(x.win_rate_pct || 0)));
  const maxComp = Math.max(10, ...rows.map((x) => Number(x.total_compound_return_pct || 0)));
  const maxExpectancy = Math.max(2, ...rows.map((x) => Number(x.expectancy_pct || 0)));
  const maxDdAbs = Math.max(1, ...rows.map((x) => Math.abs(Number(x.max_drawdown_pct || 0))));
  const maxStd = Math.max(1, ...rows.map((x) => Number(x.std_return_pct || 0)));

  chart.setOption({
    legend: { bottom: 0, textStyle: { color: "#b8cadb" } },
    radar: {
      indicator: [
        { name: "胜率", max: maxWin },
        { name: "复利收益", max: maxComp },
        { name: "期望收益", max: maxExpectancy },
        { name: "低回撤", max: maxDdAbs },
        { name: "高稳定", max: maxStd },
      ],
      axisName: { color: "#d4e4f3" },
      splitLine: { lineStyle: { color: "rgba(130,160,190,0.15)" } },
      splitArea: { areaStyle: { color: ["rgba(25,45,65,.32)", "rgba(19,35,52,.18)"] } },
    },
    series: [
      {
        type: "radar",
        data: rows.map((x) => ({
          name: x.output_dir,
          value: [
            Number(x.win_rate_pct || 0),
            Number(x.total_compound_return_pct || 0),
            Number(x.expectancy_pct || 0),
            Math.max(0, maxDdAbs - Math.abs(Number(x.max_drawdown_pct || 0))),
            Math.max(0, maxStd - Number(x.std_return_pct || 0)),
          ],
        })),
      },
    ],
  });
}

function renderCompareBar(id, rows) {
  const chart = getChart(id);
  if (!chart) {
    return;
  }
  if (!rows.length) {
    chart.setOption(emptyOption("请选择输出目录后对比"));
    return;
  }
  chart.setOption({
    tooltip: { trigger: "axis" },
    grid: baseGrid(),
    xAxis: {
      type: "category",
      data: rows.map((x) => x.output_dir),
      axisLabel: { color: "#9fb4c9", rotate: 25 },
      axisLine: { lineStyle: { color: "#3a5573" } },
    },
    yAxis: {
      type: "value",
      axisLabel: { color: "#9fb4c9" },
      splitLine: { lineStyle: { color: "rgba(130,160,190,0.12)" } },
    },
    series: [
      {
        type: "bar",
        data: rows.map((x) => Number(x.total_compound_return_pct || 0)),
        itemStyle: {
          color: (p) => (p.value >= 0 ? "#28c97d" : "#ef5b5b"),
        },
      },
    ],
  });
}
