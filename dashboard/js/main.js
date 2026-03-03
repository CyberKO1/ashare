import { state } from "./state.js";
import { loadOutputFiles, listOutputs, listStrategies, createRun, getRunStatus, getRunLogs, cancelRun, getSymbolKline } from "./api.js";
import { normalizeLoadedData, buildKpiCards } from "./metrics.js";
import { scoreCandidates } from "./scoring.js";
import {
  renderKpiGrid,
  renderCandidateTable,
  renderCandidateDetail,
  renderTradesTable,
  renderFunnelTable,
  renderOutputsTable,
  renderJaccardTable,
  exportRowsToCsv,
} from "./tables.js";
import { renderOverviewCharts, renderFunnelCharts, renderCompareCharts, renderCandidateKline, resizeAllCharts } from "./charts.js";
import { initTabs } from "./components/tabs.js";
import {
  toggleRunPanel,
  readRunPayload,
  updateRunMeta,
  updateLogs,
  setRunButtonsState,
  setRunError,
  copyLogsToClipboard,
} from "./components/runPanel.js";

const REQUIRED_FILES = [
  "backtest_summary.json",
  "current_buy_candidates.csv",
  "signals_history.csv",
  "backtest_trades.csv",
  "errors.csv",
];

let runPollTimer = null;
let candidateKlineReqId = 0;

function setStatus(text, type = "") {
  const node = document.getElementById("globalStatus");
  node.textContent = text;
  node.className = `status ${type}`.trim();
}

function setLoading(flag) {
  document.body.classList.toggle("loading", Boolean(flag));
}

function initQuickOutputSelect(outputs) {
  const select = document.getElementById("quickOutputSelect");
  const current = document.getElementById("outputDirInput").value.trim();
  select.innerHTML = "<option value=''>选择目录...</option>";
  const names = new Set([...outputs.map((x) => x.output_dir), current]);
  for (const dir of names) {
    if (!dir) continue;
    const option = document.createElement("option");
    option.value = dir;
    option.textContent = dir;
    select.appendChild(option);
  }
}

function initRunStrategySelect(strategies) {
  const select = document.getElementById("runStrategy");
  if (!select) {
    return;
  }
  const fallback = [{ id: "limitup_pullback_hammer", name: "涨停回踩低量下影", description: "" }];
  const rows = strategies.length ? strategies : fallback;
  select.innerHTML = "";
  for (const item of rows) {
    const option = document.createElement("option");
    option.value = item.id;
    option.textContent = `${item.name} (${item.id})`;
    option.title = item.description || "";
    select.appendChild(option);
  }
}

function setOutputInput(dir) {
  document.getElementById("outputDirInput").value = dir;
}

function parseDateValue(value) {
  const text = String(value || "").trim();
  if (!text) {
    return null;
  }
  let normalized = text;
  if (/^\d{8}$/.test(text)) {
    normalized = `${text.slice(0, 4)}-${text.slice(4, 6)}-${text.slice(6, 8)}`;
  }
  const date = new Date(normalized);
  if (Number.isNaN(date.getTime())) {
    return null;
  }
  return date;
}

function formatYmd(date) {
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, "0");
  const d = String(date.getDate()).padStart(2, "0");
  return `${y}${m}${d}`;
}

function buildCandidateKlineRange(row) {
  const now = new Date();
  const buyDate = parseDateValue(row?.buy_signal_date);
  if (buyDate) {
    const start = new Date(buyDate);
    const end = new Date(buyDate);
    start.setDate(start.getDate() - 100);
    end.setDate(end.getDate() + 80);
    if (end > now) {
      return { start_date: formatYmd(start), end_date: formatYmd(now) };
    }
    return { start_date: formatYmd(start), end_date: formatYmd(end) };
  }
  const fallbackStart = new Date(now);
  fallbackStart.setDate(fallbackStart.getDate() - 200);
  return { start_date: formatYmd(fallbackStart), end_date: formatYmd(now) };
}

async function loadCandidateKline(row) {
  if (!row?.symbol) {
    renderCandidateKline(null);
    return;
  }
  const reqId = ++candidateKlineReqId;
  renderCandidateKline({
    loading: true,
    symbol: row.symbol,
    name: row.name,
  });
  try {
    const range = buildCandidateKlineRange(row);
    const resp = await getSymbolKline({
      symbol: row.symbol,
      start_date: range.start_date,
      end_date: range.end_date,
      adjust: "qfq",
      data_source: "auto",
    });
    if (reqId !== candidateKlineReqId) {
      return;
    }
    renderCandidateKline({
      symbol: row.symbol,
      name: row.name,
      rows: resp.rows || [],
      buy_signal_date: row.buy_signal_date,
      shrink_date: row.shrink_date,
      limit_up_date: row.limit_up_date,
    });
  } catch (error) {
    if (reqId !== candidateKlineReqId) {
      return;
    }
    renderCandidateKline({
      symbol: row.symbol,
      name: row.name,
      error: `日K线加载失败: ${error.message}`,
    });
  }
}

function applyDataBundle(bundle, sourceLabel) {
  state.sourceLabel = sourceLabel;
  state.summary = bundle.summary;
  state.candidatesRaw = bundle.candidates;
  state.signals = bundle.signals;
  state.trades = bundle.trades;
  state.errors = bundle.errors;
  state.derived = { ...bundle.derived, trades: bundle.trades };
  state.candidates = scoreCandidates(bundle.candidates, bundle.trades, bundle.signals);
  state.filteredCandidates = [];
  candidateKlineReqId += 1;
  renderCandidateDetail(null, []);
  renderCandidateKline(null);
}

function renderAll() {
  renderKpiGrid(buildKpiCards(state.summary));
  applyCandidateFiltersAndRender();
  applyTradeFiltersAndRender();
  renderOverviewCharts(state.derived);
  renderFunnelCharts(state.derived);
  renderFunnelTable(state.derived.symbolFunnel || []);
}

async function loadDirectory(dir, sourceLabel = "") {
  setStatus(`正在加载目录: ${dir}`, "warn");
  setLoading(true);
  try {
    const loaded = await loadOutputFiles(dir);
    const bundle = normalizeLoadedData(loaded.files);
    applyDataBundle(bundle, sourceLabel || loaded.outputDir);
    setOutputInput(loaded.outputDir);
    renderAll();
    setStatus(`加载完成: ${loaded.outputDir}`, "ok");
    return true;
  } catch (error) {
    setStatus(`目录加载失败: ${error.message}`, "error");
    return false;
  } finally {
    setLoading(false);
  }
}

async function loadFromFolderFiles(files) {
  setLoading(true);
  try {
    const map = new Map();
    for (const file of files) {
      map.set(file.name, file);
    }
    for (const req of REQUIRED_FILES) {
      if (!map.has(req)) {
        throw new Error(`缺少文件: ${req}`);
      }
    }
    const loaded = {};
    for (const req of REQUIRED_FILES) {
      loaded[req] = await readFileAsText(map.get(req));
    }
    const bundle = normalizeLoadedData(loaded);
    applyDataBundle(bundle, "已选择目录");
    renderAll();
    setStatus("文件夹加载完成", "ok");
  } finally {
    setLoading(false);
  }
}

async function refreshOutputs() {
  try {
    const outputs = await listOutputs();
    state.outputs = outputs;
    initQuickOutputSelect(outputs);
    renderOutputsTable(outputs, state.compareSelected, (dir, checked) => {
      if (checked) state.compareSelected.add(dir);
      else state.compareSelected.delete(dir);
    });
    return outputs;
  } catch (error) {
    setStatus(`输出目录列表加载失败: ${error.message}`, "error");
    return [];
  }
}

async function refreshStrategies() {
  try {
    const strategies = await listStrategies();
    state.strategies = strategies;
    initRunStrategySelect(strategies);
  } catch (error) {
    initRunStrategySelect([]);
    setStatus(`策略列表加载失败，已使用默认策略: ${error.message}`, "warn");
  }
}

function applyCandidateFiltersAndRender() {
  const keyword = document.getElementById("candidateSearch").value.trim().toLowerCase();
  const minScore = Number.parseFloat(document.getElementById("candidateMinScore").value || "0");
  const level = document.getElementById("candidateLevel").value;
  const sort = document.getElementById("candidateSort").value;

  const rows = state.candidates
    .filter((row) => {
      const text = `${row.symbol} ${row.name}`.toLowerCase();
      if (keyword && !text.includes(keyword)) return false;
      if (Number.isFinite(minScore) && Number(row.quality_score) < minScore) return false;
      if (level && row.quality_level !== level) return false;
      return true;
    })
    .slice();
  rows.sort((a, b) => {
    if (sort === "quality_asc") return Number(a.quality_score) - Number(b.quality_score);
    if (sort === "recent_desc") return String(b.buy_signal_date || "").localeCompare(String(a.buy_signal_date || ""));
    if (sort === "recent_asc") return String(a.buy_signal_date || "").localeCompare(String(b.buy_signal_date || ""));
    if (sort === "raw_desc") return Number(b.signal_strength_score_raw || 0) - Number(a.signal_strength_score_raw || 0);
    return Number(b.quality_score) - Number(a.quality_score);
  });
  state.filteredCandidates = rows;
  document.getElementById("candidateHint").textContent = `筛选后 ${rows.length} 只（总计 ${state.candidates.length}）`;
  if (!rows.length) {
    candidateKlineReqId += 1;
    renderCandidateDetail(null, []);
    renderCandidateKline(null);
  }
  renderCandidateTable(rows, (row) => {
    const symbolTrades = state.trades.filter((t) => t.symbol === row.symbol);
    renderCandidateDetail(row, symbolTrades);
    loadCandidateKline(row);
  });
}

function applyTradeFiltersAndRender() {
  const symbol = document.getElementById("tradeSymbolFilter").value.trim();
  const month = document.getElementById("tradeMonthFilter").value.trim();
  const exitReason = document.getElementById("tradeExitFilter").value;
  const minRet = Number.parseFloat(document.getElementById("tradeMinReturn").value || "-999");
  const maxRet = Number.parseFloat(document.getElementById("tradeMaxReturn").value || "999");

  const rows = state.trades.filter((row) => {
    if (symbol && !row.symbol.includes(symbol)) return false;
    if (month && !String(row.entry_date || "").startsWith(month)) return false;
    if (exitReason && row.exit_reason !== exitReason) return false;
    if (Number.isFinite(minRet) && row.return_pct < minRet) return false;
    if (Number.isFinite(maxRet) && row.return_pct > maxRet) return false;
    return true;
  });
  renderTradesTable(rows);
}

async function launchRun(payload) {
  setStatus("正在创建任务...", "warn");
  setRunError("");
  setRunButtonsState({ running: true, hasRun: true });
  const runResp = await createRun(payload);
  const runId = runResp.run_id;
  state.run.runId = runId;
  state.run.outputDir = runResp.output_dir || payload.output_dir || "output";
  setStatus(`任务已创建: ${runId}`, "warn");
  startRunPolling(runId);
}

function stopRunPolling() {
  if (runPollTimer) {
    clearInterval(runPollTimer);
    runPollTimer = null;
  }
  setRunButtonsState({ running: false, hasRun: Boolean(state.run.runId) });
}

function startRunPolling(runId) {
  stopRunPolling();
  const loop = async () => {
    try {
      const [statusResp, logsResp] = await Promise.all([getRunStatus(runId), getRunLogs(runId, 500)]);
      const task = statusResp.task;
      state.run.status = task.status;
      updateRunMeta(task);
      updateLogs(logsResp.logs);

      if (["completed", "failed", "canceled"].includes(task.status)) {
        stopRunPolling();
        if (task.status === "completed" && task.returncode === 0) {
          setRunError("");
          const finalOutputDir = String(task.output_dir || "").trim();
          if (finalOutputDir) {
            const ok = await loadDirectory(finalOutputDir);
            if (ok) {
              setStatus(`任务完成并已加载: ${finalOutputDir}`, "ok");
            }
          } else {
            setStatus("任务完成，但未解析到输出目录，请手动加载", "warn");
          }
          await refreshOutputs();
        } else if (task.status === "failed") {
          const stderrTail = (logsResp.logs?.stderr || []).slice(-15).join("\n");
          setRunError(stderrTail || task.error || "任务失败，请查看stderr日志");
          setStatus(`任务失败: ${task.error || "请查看stderr日志"}`, "error");
        } else if (task.status === "canceled") {
          setRunError("任务已取消");
          setStatus("任务已取消", "warn");
        }
      }
    } catch (error) {
      stopRunPolling();
      setRunError(error.message);
      setStatus(`任务轮询失败: ${error.message}`, "error");
    }
  };
  runPollTimer = setInterval(loop, 1500);
  loop();
}

async function compareSelectedOutputs() {
  const selected = state.outputs.filter((x) => state.compareSelected.has(x.output_dir));
  if (selected.length < 2) {
    setStatus("请至少选择两个输出目录再对比", "warn");
    return;
  }
  if (selected.length < 3) {
    setStatus("已执行对比。建议选择 >=3 个目录观察稳定性。", "warn");
  }

  renderCompareCharts(selected);
  const symbolSets = [];
  for (const item of selected) {
    try {
      const loaded = await loadOutputFiles(item.output_dir);
      const bundle = normalizeLoadedData(loaded.files);
      symbolSets.push(new Set(bundle.candidates.map((x) => x.symbol)));
    } catch {
      symbolSets.push(new Set());
    }
  }
  const matrix = [];
  for (let i = 0; i < selected.length; i += 1) {
    const row = [];
    for (let j = 0; j < selected.length; j += 1) {
      const a = symbolSets[i];
      const b = symbolSets[j];
      const union = new Set([...a, ...b]);
      const inter = new Set([...a].filter((x) => b.has(x)));
      row.push(union.size ? inter.size / union.size : 1);
    }
    matrix.push(row);
  }
  renderJaccardTable(matrix, selected.map((x) => x.output_dir));
  if (selected.length >= 3) {
    setStatus("多目录对比完成", "ok");
  }
}

function bindEvents() {
  document.getElementById("loadOutputBtn").addEventListener("click", async () => {
    const dir = document.getElementById("outputDirInput").value.trim();
    await loadDirectory(dir);
  });

  document.getElementById("quickOutputSelect").addEventListener("change", async (event) => {
    const dir = event.target.value;
    if (!dir) return;
    await loadDirectory(dir);
  });

  document.getElementById("folderPicker").addEventListener("change", async (event) => {
    const files = Array.from(event.target.files || []);
    if (!files.length) return;
    try {
      await loadFromFolderFiles(files);
    } catch (error) {
      setStatus(error.message, "error");
    }
  });

  document.getElementById("toggleRunPanelBtn").addEventListener("click", () => {
    toggleRunPanel();
  });

  document.getElementById("runDefaultBtn").addEventListener("click", async () => {
    const defaultStrategy = state.strategies?.[0]?.id || "limitup_pullback_hammer";
    try {
      await launchRun({ symbols_file: "symbols.txt", output_dir: "output", preset: "relaxed", strategy: defaultStrategy });
    } catch (error) {
      setRunButtonsState({ running: false, hasRun: Boolean(state.run.runId) });
      setRunError(error.message);
      setStatus(`启动失败: ${error.message}`, "error");
    }
  });

  document.getElementById("runAdvancedBtn").addEventListener("click", async () => {
    const payload = readRunPayload();
    try {
      await launchRun(payload);
    } catch (error) {
      setRunButtonsState({ running: false, hasRun: Boolean(state.run.runId) });
      setRunError(error.message);
      setStatus(`启动失败: ${error.message}`, "error");
    }
  });

  document.getElementById("cancelRunBtn").addEventListener("click", async () => {
    if (!state.run.runId) {
      setStatus("当前没有正在运行的任务", "warn");
      return;
    }
    try {
      await cancelRun(state.run.runId);
      setStatus("已发送取消请求", "warn");
    } catch (error) {
      setStatus(`取消失败: ${error.message}`, "error");
    }
  });

  document.getElementById("copyLogsBtn").addEventListener("click", async () => {
    try {
      await copyLogsToClipboard();
      setStatus("日志已复制到剪贴板", "ok");
    } catch (error) {
      setStatus(`复制日志失败: ${error.message}`, "error");
    }
  });

  document.getElementById("candidateSearch").addEventListener("input", applyCandidateFiltersAndRender);
  document.getElementById("candidateMinScore").addEventListener("input", applyCandidateFiltersAndRender);
  document.getElementById("candidateLevel").addEventListener("change", applyCandidateFiltersAndRender);
  document.getElementById("candidateSort").addEventListener("change", applyCandidateFiltersAndRender);
  document.getElementById("exportCandidateBtn").addEventListener("click", () => {
    exportRowsToCsv(state.filteredCandidates.length ? state.filteredCandidates : state.candidates, `candidates_${Date.now()}.csv`);
  });

  ["tradeSymbolFilter", "tradeMonthFilter", "tradeExitFilter", "tradeMinReturn", "tradeMaxReturn"].forEach((id) => {
    document.getElementById(id).addEventListener("input", applyTradeFiltersAndRender);
    document.getElementById(id).addEventListener("change", applyTradeFiltersAndRender);
  });

  document.getElementById("refreshOutputsBtn").addEventListener("click", refreshOutputs);
  document.getElementById("compareSelectedBtn").addEventListener("click", compareSelectedOutputs);

  window.addEventListener("resize", () => resizeAllCharts());
}

function readFileAsText(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error(`读取失败: ${file.name}`));
    reader.readAsText(file, "utf-8");
  });
}

async function bootstrap() {
  initTabs(() => resizeAllCharts());
  bindEvents();
  setRunButtonsState({ running: false, hasRun: false });
  setRunError("");
  await refreshStrategies();
  const outputs = await refreshOutputs();
  const initial = outputs[0]?.output_dir || "";
  if (!initial) {
    setStatus("暂无可加载输出目录，请先运行策略", "warn");
    return;
  }
  await loadDirectory(initial);
}

bootstrap().catch((error) => {
  setStatus(`初始化失败: ${error.message}`, "error");
});
