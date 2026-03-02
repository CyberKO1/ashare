function setText(id, text) {
  const node = document.getElementById(id);
  if (node) {
    node.textContent = text;
  }
}

export function toggleRunPanel() {
  const panel = document.getElementById("runPanel");
  panel.classList.toggle("hidden");
}

export function setRunButtonsState({ running = false, hasRun = false } = {}) {
  const runBtn = document.getElementById("runAdvancedBtn");
  const cancelBtn = document.getElementById("cancelRunBtn");
  const copyBtn = document.getElementById("copyLogsBtn");
  const runDefaultBtn = document.getElementById("runDefaultBtn");
  if (runBtn) {
    runBtn.disabled = running;
  }
  if (runDefaultBtn) {
    runDefaultBtn.disabled = running;
  }
  if (cancelBtn) {
    cancelBtn.disabled = !running;
  }
  if (copyBtn) {
    copyBtn.disabled = !hasRun;
  }
}

export function readRunPayload() {
  return {
    strategy: document.getElementById("runStrategy").value,
    preset: document.getElementById("runPreset").value,
    start_date: document.getElementById("runStartDate").value.trim(),
    end_date: document.getElementById("runEndDate").value.trim(),
    symbols_file: document.getElementById("runSymbolsFile").value.trim() || "symbols.txt",
    data_source: document.getElementById("runDataSource").value,
    workers: Number.parseInt(document.getElementById("runWorkers").value, 10) || 6,
    output_dir: document.getElementById("runOutputDir").value.trim() || "output",
    max_symbols: Number.parseInt(document.getElementById("runMaxSymbols").value, 10) || 0,
    refresh_cache: document.getElementById("runRefreshCache").checked,
  };
}

export function updateRunMeta(task) {
  if (!task) {
    setText("runMeta", "尚未启动任务");
    setRunProgress(0, 0);
    setRunButtonsState({ running: false, hasRun: false });
    return;
  }
  const msg = `run_id=${task.run_id} | status=${task.status} | output=${task.output_dir} | returncode=${task.returncode ?? "-"}`;
  setText("runMeta", msg);
  const progress = task.progress || {};
  setRunProgress(progress.done || 0, progress.total || 0);
  setRunButtonsState({
    running: task.status === "running" || task.status === "queued",
    hasRun: true,
  });
}

export function updateLogs(logs) {
  const stdout = (logs?.stdout || []).join("\n");
  const stderr = (logs?.stderr || []).join("\n");
  const outNode = document.getElementById("stdoutLog");
  const errNode = document.getElementById("stderrLog");
  outNode.textContent = stdout;
  errNode.textContent = stderr;
  outNode.scrollTop = outNode.scrollHeight;
  errNode.scrollTop = errNode.scrollHeight;
}

export function setRunProgress(done, total) {
  const bar = document.getElementById("runProgressBar");
  if (!bar) {
    return;
  }
  const pct = total > 0 ? Math.max(0, Math.min(100, (done / total) * 100)) : 0;
  bar.style.width = `${pct.toFixed(2)}%`;
}

export function setRunError(text = "") {
  const node = document.getElementById("runErrorSummary");
  if (!node) {
    return;
  }
  if (!text) {
    node.textContent = "";
    node.classList.add("hidden");
    return;
  }
  node.textContent = text;
  node.classList.remove("hidden");
}

export async function copyLogsToClipboard() {
  const stdout = document.getElementById("stdoutLog")?.textContent || "";
  const stderr = document.getElementById("stderrLog")?.textContent || "";
  const content = [`[stdout]`, stdout, "", `[stderr]`, stderr].join("\n");
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(content);
    return;
  }
  const area = document.createElement("textarea");
  area.value = content;
  document.body.appendChild(area);
  area.select();
  document.execCommand("copy");
  area.remove();
}
