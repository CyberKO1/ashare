const REQUIRED_FILES = [
  "backtest_summary.json",
  "current_buy_candidates.csv",
  "signals_history.csv",
  "backtest_trades.csv",
  "errors.csv",
];

async function fetchJson(url, options = {}) {
  const res = await fetch(url, { cache: "no-store", ...options });
  const contentType = res.headers.get("content-type") || "";
  const text = await res.text();
  let data = {};
  if (contentType.includes("application/json")) {
    try {
      data = JSON.parse(text || "{}");
    } catch {
      data = {};
    }
  } else if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { raw: text };
    }
  }
  if (!res.ok) {
    const msg = data.error || data.message || `HTTP ${res.status}`;
    throw new Error(msg);
  }
  return data;
}

async function fetchText(url) {
  const res = await fetch(url, { cache: "no-store" });
  if (!res.ok) {
    throw new Error(`无法读取 ${url}`);
  }
  return await res.text();
}

function normalizeOutputDir(dir) {
  return String(dir || "")
    .trim()
    .replaceAll("\\", "/")
    .replace(/^\/+/, "")
    .replace(/\/+$/, "");
}

export async function loadOutputFiles(outputDir) {
  const safeDir = normalizeOutputDir(outputDir);
  if (!safeDir) {
    throw new Error("输出目录为空");
  }
  const loaded = {};
  for (const fileName of REQUIRED_FILES) {
    const url = `/${safeDir}/${fileName}`;
    loaded[fileName] = await fetchText(url);
  }
  return { outputDir: safeDir, files: loaded };
}

export async function listOutputs() {
  const data = await fetchJson("/api/outputs");
  return data.outputs || [];
}

export async function listStrategies() {
  const data = await fetchJson("/api/strategies");
  return data.strategies || [];
}

export async function createRun(payload) {
  return await fetchJson("/api/run", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload || {}),
  });
}

export async function runDefault(payload = {}) {
  return await fetchJson("/api/run-default", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function getRunStatus(runId) {
  return await fetchJson(`/api/run/${runId}`);
}

export async function getRunLogs(runId, tail = 400) {
  return await fetchJson(`/api/run/${runId}/logs?tail=${tail}`);
}

export async function cancelRun(runId) {
  return await fetchJson(`/api/run/${runId}/cancel`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: "{}",
  });
}

export async function getSymbolKline(params = {}) {
  const query = new URLSearchParams();
  const symbol = String(params.symbol || "").trim();
  if (!symbol) {
    throw new Error("symbol 不能为空");
  }
  query.set("symbol", symbol);
  if (params.start_date) query.set("start_date", String(params.start_date));
  if (params.end_date) query.set("end_date", String(params.end_date));
  if (params.adjust) query.set("adjust", String(params.adjust));
  if (params.data_source) query.set("data_source", String(params.data_source));
  return await fetchJson(`/api/kline?${query.toString()}`);
}
