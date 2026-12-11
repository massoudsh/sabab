const API_BASE = "";
const TOKEN_KEY = "chera-token";
const SETTINGS_KEY = "chera-settings";
const PAGE_SIZE = 10;

const settings = { persianDigits: true, autoInsights: true, reduceMotion: false };
try { Object.assign(settings, JSON.parse(localStorage.getItem(SETTINGS_KEY) || "{}")); } catch (error) { /* پیش‌فرض‌ها */ }

const fa = (value) => { const text = String(value); return settings.persianDigits ? text.replace(/\d/g, (digit) => "۰۱۲۳۴۵۶۷۸۹"[digit]) : text; };
const number = (value) => { const numeric = Number(value || 0); return settings.persianDigits ? numeric.toLocaleString("fa-IR") : numeric.toLocaleString("en-US"); };
const formatDate = (value) => { if (!value) return "—"; const date = new Date(value); if (Number.isNaN(date.getTime())) return "—"; try { return new Intl.DateTimeFormat("fa-IR", { dateStyle: "medium" }).format(date); } catch (error) { return fa(String(value).slice(0, 10)); } };

const state = {
  user: null, currentView: "dashboard", currentDatasetId: null, currentDetail: null,
  currentInsights: [], kpis: [], alerts: [], allAlerts: [], connections: [], comments: [],
  dashboards: [], savedQuestions: [], metrics: [], notifications: [], profile: [],
  datasets: [], datasetTotal: 0, page: 1, demo: false,
  chatHistory: [], workspace: null, llm: null, insightConfig: null,
  vizOptions: [], vizKinds: {}, vizData: {},
};

const titles = { dashboard: "نمای کلی", datasets: "دیتاست‌ها", insights: "بینش‌ها", viz: "نمودارها", reports: "گزارش‌ها", settings: "تنظیمات" };
const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];
const el = { file: $("#file-input"), status: $("#upload-status"), list: $("#dataset-list"), count: $("#dataset-count"), toast: $("#toast") };

let authToken = localStorage.getItem(TOKEN_KEY) || "";

// ---------------------------------------------------------------- networking

async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (authToken) headers.Authorization = `Bearer ${authToken}`;
  const response = await fetch(API_BASE + path, { ...options, headers });
  const data = await response.json().catch(() => ({}));
  if (response.status === 401) {
    if (!state.demo) signOut();
    throw new Error(data.detail || "نشست شما منقضی شده است.");
  }
  if (!response.ok) throw new Error(data.detail || "خطای غیرمنتظره از سرور");
  return data;
}

// ---------------------------------------------------------------- auth

function showAuthScreen() {
  $("#auth-screen").classList.remove("hidden");
  $("#app-shell").classList.add("hidden");
}

function showApp() {
  $("#auth-screen").classList.add("hidden");
  $("#app-shell").classList.remove("hidden");
  $("#user-name").textContent = state.demo ? "نمایشی" : (state.user?.name || "کاربر");
  $("#user-avatar").textContent = (state.user?.name || "چ").trim().charAt(0);
  $("#account-email").textContent = state.demo ? "حساب نمایشی مشترک — بدون ورود" : (state.user?.email || "—");
  $("#demo-banner").classList.toggle("hidden", !state.demo);
  document.body.classList.toggle("has-demo", state.demo);
  const logoutButton = $("#logout-button");
  if (logoutButton) logoutButton.classList.toggle("hidden", state.demo);
}

function bindDemo() {
  const reset = $("#demo-reset");
  if (reset) reset.addEventListener("click", async () => {
    if (!window.confirm("دادهٔ نمایشی به حالت اولیه برگردد؟ تغییرات شما پاک می‌شود.")) return;
    try {
      await api("/api/demo/reset", { method: "POST" });
      state.currentDatasetId = null; state.currentDetail = null;
      await loadDatasets();
      await loadNotifications();
      renderDashboard(); renderInsightsPage(); renderReport();
      showToast("دادهٔ نمایشی بازنشانی شد");
    } catch (error) { showToast(error.message); }
  });
}

function setAuthError(message) { $("#auth-error").textContent = message || ""; }

async function submitAuth(path, payload) {
  setAuthError("");
  try {
    const result = await api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
    authToken = result.token;
    try { localStorage.setItem(TOKEN_KEY, authToken); } catch (error) { /* حالت خصوصی */ }
    state.user = result.user;
    showApp();
    await startApp();
  } catch (error) {
    setAuthError(error.message);
  }
}

function signOut() {
  authToken = "";
  state.user = null;
  try { localStorage.removeItem(TOKEN_KEY); } catch (error) { /* noop */ }
  showAuthScreen();
}

async function logout() {
  try { await api("/api/auth/logout", { method: "POST" }); } catch (error) { /* نشست از قبل باطل است */ }
  signOut();
}

function bindAuth() {
  $("#login-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(event.currentTarget));
    submitAuth("/api/auth/login", { email: data.email, password: data.password });
  });
  $("#register-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(event.currentTarget));
    submitAuth("/api/auth/register", { email: data.email, name: data.name, password: data.password });
  });
  $("#auth-switch").addEventListener("click", () => {
    const switchToRegister = !$("#login-form").classList.contains("hidden");
    $("#login-form").classList.toggle("hidden", switchToRegister);
    $("#register-form").classList.toggle("hidden", !switchToRegister);
    $("#auth-title").textContent = switchToRegister ? "ساخت حساب جدید" : "ورود به حساب";
    $("#auth-subtitle").textContent = switchToRegister ? "با ساخت حساب، داده‌هایت فقط برای خودت قابل مشاهده است." : "برای دیدن داده‌ها و تحلیل‌های خود وارد شوید.";
    $("#auth-switch").textContent = switchToRegister ? "حساب دارید؟ وارد شوید" : "حساب ندارید؟ ثبت‌نام کنید";
    setAuthError("");
  });
}

// ---------------------------------------------------------------- routing

function parseRoute() {
  const raw = location.hash.replace(/^#\/?/, "");
  const [path, query] = raw.split("?");
  const params = new URLSearchParams(query || "");
  return { view: titles[path] ? path : "dashboard", dataset: params.get("dataset") };
}

function routeHash(view, datasetId) {
  return `#/${view}${datasetId ? `?dataset=${encodeURIComponent(datasetId)}` : ""}`;
}

function navigate(view, datasetId = state.currentDatasetId, replace = false) {
  const hash = routeHash(view, datasetId);
  if (location.hash === hash) { applyRoute(); return; }
  if (replace) history.replaceState(null, "", hash);
  else location.hash = hash;
}

async function applyRoute() {
  if (!state.user) return;
  const { view, dataset } = parseRoute();
  if (dataset && dataset !== state.currentDatasetId && state.datasets.some((item) => item.id === dataset)) {
    await selectDataset(dataset, false);
  }
  showView(view);
}

function showView(view) {
  state.currentView = view;
  $$(".view").forEach((item) => item.classList.toggle("active", item.id === `view-${view}`));
  $$(".nav-item[data-view]").forEach((item) => item.classList.toggle("active", item.dataset.view === view));
  $("#page-title").textContent = titles[view];
  $("#current-section").textContent = titles[view];
  if (view === "datasets") renderDatasetsTable();
  if (view === "insights") renderInsightsPage();
  if (view === "viz") renderVizPage();
  if (view === "reports") renderReport();
  const heading = $("#page-title");
  if (heading) heading.setAttribute("tabindex", "-1");
}

// ---------------------------------------------------------------- utilities

function escapeHtml(value) { return String(value ?? "").replace(/[&<>"']/g, (character) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[character]); }
function showToast(message) { el.toast.textContent = message; el.toast.classList.add("show"); window.clearTimeout(showToast.timer); showToast.timer = window.setTimeout(() => el.toast.classList.remove("show"), 3200); }
function truncationNotice(detail) {
  return detail?.truncated ? `<p class="upload-status error" role="status">این فایل ${number(detail.original_rows)} سطر دارد؛ فقط ${number(detail.rows)} سطر اول تحلیل می‌شود.</p>` : "";
}
function formatCell(value) { return typeof value === "number" ? number(value) : String(value ?? "—"); }
function renderTable(rows) {
  const columns = Object.keys(rows[0]);
  return `<table class="data-table"><thead><tr>${columns.map((column) => `<th>${escapeHtml(column)}</th>`).join("")}</tr></thead><tbody>${rows.map((row) => `<tr>${columns.map((column) => `<td>${escapeHtml(formatCell(row[column]))}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
}

// ---------------------------------------------------------------- charts (with drill-down)

const chartInstances = new Set();

function destroyCharts() {
  chartInstances.forEach((instance) => { try { instance.destroy(); } catch (error) { /* noop */ } });
  chartInstances.clear();
}

function renderChart(chart, target, options = {}) {
  if (!target || typeof Chart === "undefined") return null;
  target.innerHTML = "";
  const canvas = document.createElement("canvas");
  target.appendChild(canvas);
  const colors = ["#635bdf", "#16b8a6", "#f59e0b", "#ef6a6a"];
  const instance = new Chart(canvas.getContext("2d"), {
    type: chart.type === "line" ? "line" : "bar",
    data: {
      labels: chart.labels,
      datasets: chart.series.map((series, index) => ({
        label: series.name,
        data: series.data,
        backgroundColor: chart.type === "line" ? "transparent" : colors[index % colors.length],
        borderColor: colors[index % colors.length],
        borderWidth: 2,
        tension: 0.3,
      })),
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      onClick: options.onDrill ? (event) => {
        const points = instance.getElementsAtEventForMode(event, "nearest", { intersect: true }, false);
        if (!points.length) return;
        options.onDrill(chart.labels[points[0].index]);
      } : undefined,
      onHover: options.onDrill ? (event, elements) => { canvas.style.cursor = elements.length ? "pointer" : "default"; } : undefined,
      plugins: { legend: { labels: { color: "#718096", font: { family: "Vazirmatn" } } } },
      scales: {
        x: { ticks: { color: "#8995a8" }, grid: { color: "#eef0f5" } },
        y: { ticks: { color: "#8995a8" }, grid: { color: "#eef0f5" } },
      },
    },
  });
  chartInstances.add(instance);
  return instance;
}

// ---------------------------------------------------------------- visualisations (glass / 3D)

const VIZ_PALETTE = ["#7C5CFF", "#00D4B5", "#FF9F43", "#FF6B9D", "#4CC9F0", "#F72585", "#8AC926", "#FFBE0B"];

const glassChartPlugin = {
  id: "glassDepth",
  beforeDatasetDraw(chart) {
    const { ctx } = chart;
    ctx.save();
    ctx.shadowColor = "rgba(70, 60, 170, 0.25)";
    ctx.shadowBlur = 16;
    ctx.shadowOffsetY = 7;
  },
  afterDatasetDraw(chart, args) {
    const { ctx } = chart;
    ctx.restore();
    // درخشش شیشه‌ای: قوس روشن روی حلقهٔ نمودار دایره‌ای
    if (!["doughnut", "pie"].includes(chart.config.type)) return;
    const meta = chart.getDatasetMeta(args.index);
    const element = meta.data[0];
    if (!element) return;
    const { x, y, outerRadius, innerRadius } = element;
    if (!outerRadius) return;
    const gradient = ctx.createRadialGradient(x, y, innerRadius || outerRadius * 0.55, x, y, outerRadius);
    gradient.addColorStop(0, "rgba(255,255,255,0.00)");
    gradient.addColorStop(0.85, "rgba(255,255,255,0.06)");
    gradient.addColorStop(1, "rgba(255,255,255,0.36)");
    ctx.save();
    ctx.beginPath();
    ctx.arc(x, y, outerRadius, 0, Math.PI * 2);
    ctx.fillStyle = gradient;
    ctx.fill();
    ctx.restore();
  },
};

if (typeof Chart !== "undefined") Chart.register(glassChartPlugin);

function vizGradient(ctx, area, hex) {
  const bottom = area && area.bottom ? area.bottom : 200;
  const top = area && area.top ? area.top : 0;
  const fade = (alpha) => {
    const value = parseInt(hex.slice(1), 16);
    return `rgba(${(value >> 16) & 255}, ${(value >> 8) & 255}, ${value & 255}, ${alpha})`;
  };
  const gradient = ctx.createLinearGradient(0, top, 0, bottom);
  gradient.addColorStop(0, fade(0.95));
  gradient.addColorStop(0.55, fade(0.78));
  gradient.addColorStop(1, fade(0.55));
  return gradient;
}

function glassTooltip() {
  return {
    backgroundColor: "rgba(24, 28, 42, 0.82)",
    padding: 12,
    cornerRadius: 12,
    titleFont: { family: "Vazirmatn", size: 12 },
    bodyFont: { family: "Vazirmatn", size: 12 },
    displayColors: true,
    boxPadding: 5,
    callbacks: {
      label: (context) => {
        const value = context.parsed && typeof context.parsed === "object" ? context.parsed.y : context.parsed;
        return ` ${context.dataset.label || context.label}: ${number(value)}`;
      },
    },
  };
}

function renderVizChart(viz, target) {
  if (!target || typeof Chart === "undefined") return null;
  target.innerHTML = "";
  const canvas = document.createElement("canvas");
  target.appendChild(canvas);
  const ctx = canvas.getContext("2d");

  const baseOptions = {
    responsive: true,
    maintainAspectRatio: false,
    animation: settings.reduceMotion ? false : { duration: 650, easing: "easeOutQuart" },
    plugins: { legend: { labels: { color: "#5a6478", font: { family: "Vazirmatn", size: 11 }, boxWidth: 12, usePointStyle: true, pointStyle: "circle" } }, tooltip: glassTooltip() },
  };

  let config;
  if (viz.type === "pie") {
    config = {
      type: "doughnut",
      data: {
        labels: viz.labels,
        datasets: [{
          data: viz.values,
          backgroundColor: viz.labels.map((_, index) => VIZ_PALETTE[index % VIZ_PALETTE.length]),
          borderColor: "rgba(255, 255, 255, 0.72)",
          borderWidth: 4,
          hoverOffset: 16,
          spacing: 2,
        }],
      },
      options: { ...baseOptions, cutout: "62%", plugins: { ...baseOptions.plugins, legend: { ...baseOptions.plugins.legend, position: "left" } } },
    };
  } else if (viz.type === "scatter") {
    config = {
      type: "scatter",
      data: {
        datasets: [{
          label: `${viz.y_label} / ${viz.x_label}`,
          data: viz.points,
          backgroundColor: "rgba(124, 92, 255, 0.55)",
          borderColor: "#7C5CFF",
          borderWidth: 2,
          pointRadius: 7,
          pointHoverRadius: 12,
          pointBorderColor: "rgba(255,255,255,0.85)",
          pointBorderWidth: 2,
        }],
      },
      options: {
        ...baseOptions,
        plugins: { ...baseOptions.plugins, legend: { display: false } },
        scales: {
          x: { title: { display: true, text: viz.x_label, color: "#8995a8", font: { family: "Vazirmatn", size: 10 } }, ticks: { color: "#8995a8" }, grid: { color: "rgba(140,150,175,0.16)" } },
          y: { title: { display: true, text: viz.y_label, color: "#8995a8", font: { family: "Vazirmatn", size: 10 } }, ticks: { color: "#8995a8" }, grid: { color: "rgba(140,150,175,0.16)" } },
        },
      },
    };
  } else {
    const horizontal = viz.type === "bar" && viz.labels.length > 9;
    config = {
      type: "bar",
      data: {
        labels: viz.labels,
        datasets: [{
          label: viz.y_label || "مقدار",
          data: viz.values,
          backgroundColor: (context) => {
            const { chart } = context;
            const color = VIZ_PALETTE[context.dataIndex % VIZ_PALETTE.length];
            return vizGradient(chart.ctx, chart.chartArea, color);
          },
          hoverBackgroundColor: (context) => VIZ_PALETTE[context.dataIndex % VIZ_PALETTE.length],
          borderRadius: 14,
          borderSkipped: false,
          maxBarThickness: 46,
        }],
      },
      options: {
        ...baseOptions,
        indexAxis: horizontal ? "y" : "x",
        plugins: { ...baseOptions.plugins, legend: { display: false } },
        scales: {
          x: { ticks: { color: "#8995a8", font: { family: "Vazirmatn", size: 10 } }, grid: { color: "rgba(140,150,175,0.14)", drawTicks: false } },
          y: { ticks: { color: "#8995a8", font: { family: "Vazirmatn", size: 10 } }, grid: { color: "rgba(140,150,175,0.14)", drawTicks: false }, beginAtZero: true },
        },
      },
    };
  }

  const instance = new Chart(ctx, config);
  chartInstances.add(instance);
  return instance;
}

function vizApplicableKinds(option) {
  const detail = state.currentDetail;
  if (!detail) return [option.kind];
  const numeric = new Set(detail.numeric_columns || []);
  const dates = new Set(detail.date_columns || []);
  const categorical = new Set((detail.columns || []).filter((col) => !numeric.has(col) && !dates.has(col)));
  const kinds = [];
  if (categorical.has(option.x) && numeric.has(option.y)) kinds.push("bar", "pie");
  if (numeric.has(option.x) && !option.y) kinds.push("histogram");
  if (numeric.has(option.x) && option.y && numeric.has(option.y)) kinds.push("scatter");
  return kinds.length ? kinds : [option.kind];
}

const VIZ_KIND_LABEL = { pie: "دایره‌ای", bar: "میله‌ای", histogram: "هیستوگرام", scatter: "پراکنده" };

function fillVizSelect() {
  const select = $("#viz-dataset-select");
  if (!select) return;
  select.innerHTML = state.datasets.map((dataset) => `<option value="${escapeHtml(dataset.id)}" ${dataset.id === state.currentDatasetId ? "selected" : ""}>${escapeHtml(dataset.name)}</option>`).join("");
}

async function renderVizPage() {
  destroyCharts();
  fillVizSelect();
  const grid = $("#viz-grid");
  const subtitle = $("#viz-subtitle");
  if (!state.currentDetail) {
    if (subtitle) subtitle.textContent = "برای دیدن نمودارها یک دیتاست انتخاب کنید.";
    if (grid) grid.innerHTML = '<div class="empty-state viz-empty"><div class="empty-icon">◔</div><h3>داده‌ای برای نمایش نیست</h3><p>یک فایل اضافه کنید تا نمودارها بر اساس نوع ستون‌ها ساخته شوند.</p></div>';
    return;
  }
  if (subtitle) subtitle.textContent = `نمودارهای پیشنهادی برای «${state.currentDetail.name}» — بر اساس نوع هر ستون`;
  try {
    state.vizOptions = await api(`/api/datasets/${state.currentDatasetId}/chart-options`);
  } catch (error) {
    showToast(error.message);
    return;
  }
  if (!state.vizOptions.length) {
    grid.innerHTML = '<div class="empty-state viz-empty"><div class="empty-icon">◔</div><h3>نمودار مناسبی پیدا نشد</h3><p>دیتاست باید حداقل یک ستون عددی داشته باشد.</p></div>';
    return;
  }

  grid.innerHTML = state.vizOptions.map((option) => {
    const kinds = vizApplicableKinds(option);
    const active = state.vizKinds[option.id] || option.kind;
    const buttons = kinds.map((kind) => `<button class="viz-kind ${kind === active ? "active" : ""}" type="button" data-viz-kind="${kind}" data-viz-option="${escapeHtml(option.id)}">${VIZ_KIND_LABEL[kind]}</button>`).join("");
    return `<article class="viz-card" data-viz-card="${escapeHtml(option.id)}">
      <header class="viz-head"><div><h3>${escapeHtml(option.title)}</h3><p class="viz-note">${escapeHtml(option.reason)} — ${escapeHtml(option.x)}${option.y ? " × " + escapeHtml(option.y) : ""}</p></div><div class="viz-switch" role="group" aria-label="نوع نمودار">${buttons}</div></header>
      <div class="viz-canvas" id="viz-canvas-${escapeHtml(option.id)}"></div>
      <p class="viz-foot" id="viz-note-${escapeHtml(option.id)}"></p>
    </article>`;
  }).join("");

  grid.querySelectorAll("[data-viz-kind]").forEach((button) => button.addEventListener("click", () => {
    state.vizKinds[button.dataset.vizOption] = button.dataset.vizKind;
    renderVizPage();
  }));

  await Promise.all(state.vizOptions.map(async (option) => {
    const kind = state.vizKinds[option.id] || option.kind;
    const canvas = document.getElementById(`viz-canvas-${option.id}`);
    const note = document.getElementById(`viz-note-${option.id}`);
    try {
      const query = new URLSearchParams({ kind, x: option.x });
      if (option.y) query.set("y", option.y);
      const viz = await api(`/api/datasets/${state.currentDatasetId}/chart?${query.toString()}`);
      state.vizData[option.id] = viz;
      renderVizChart(viz, canvas);
      if (note) note.textContent = viz.note || "";
    } catch (error) {
      if (canvas) canvas.innerHTML = `<div class="viz-error">${escapeHtml(error.message)}</div>`;
      if (note) note.textContent = "";
    }
  }));
}

// ---------------------------------------------------------------- CSV

function toCsv(rows) {
  if (!rows || !rows.length) return "";
  const columns = Object.keys(rows[0]);
  const cell = (value) => {
    const text = value === null || value === undefined ? "" : String(value);
    return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  };
  return [columns.map(cell).join(","), ...rows.map((row) => columns.map((column) => cell(row[column])).join(","))].join("\r\n");
}

function downloadCsv(filename, rows) {
  const csv = toCsv(rows);
  if (!csv) { showToast("داده‌ای برای خروجی نیست"); return; }
  const blob = new Blob(["﻿" + csv], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

// ---------------------------------------------------------------- datasets

async function loadDatasets() {
  try {
    const page = await api("/api/datasets?limit=200");
    state.datasets = page.items;
    state.datasetTotal = page.total;
    renderDatasetList(); renderStats(); renderDatasetsTable(); fillInsightSelect();
    if (!state.currentDatasetId && state.datasets[0]) await selectDataset(state.datasets[0].id, false);
    else if (!state.datasets.length) renderEmptyState();
  } catch (error) { showToast(error.message); }
}

function renderDatasetList() {
  el.list.innerHTML = state.datasets.length
    ? state.datasets.map((dataset) => `<li class="${dataset.id === state.currentDatasetId ? "active" : ""}" data-id="${escapeHtml(dataset.id)}"><span>${escapeHtml(dataset.name)}</span><span class="rows-badge">${fa(dataset.rows)}</span></li>`).join("")
    : '<li class="muted-text">هنوز دیتاستی ندارید</li>';
  el.count.textContent = fa(state.datasetTotal);
  $$("#dataset-list li[data-id]").forEach((item) => item.addEventListener("click", () => selectDataset(item.dataset.id)));
}

function renderStats() {
  const rows = state.datasets.reduce((total, dataset) => total + dataset.rows, 0);
  const columns = state.datasets.reduce((total, dataset) => total + dataset.columns.length, 0);
  const cards = [
    { label: "دیتاست فعال", value: state.datasetTotal, icon: "▤", color: "#e9e8ff" },
    { label: "کل سطرهای داده", value: rows, icon: "↗", color: "#def8f2" },
    { label: "ستون‌های قابل تحلیل", value: columns, icon: "◈", color: "#fff1d9" },
    { label: "وضعیت تحلیل", value: state.datasets.length ? "آماده" : "—", icon: "✦", color: "#ffe5e5" },
  ];
  $("#overview-stats").innerHTML = cards.map((stat) => `<div class="stat-card" style="--stat-color:${stat.color}"><span class="stat-label">${stat.label}</span><strong class="stat-value">${typeof stat.value === "number" ? fa(number(stat.value)) : stat.value}</strong><span class="stat-icon">${stat.icon}</span></div>`).join("");
}

function renderDatasetsTable() {
  const query = ($("#dataset-search")?.value || "").trim().toLowerCase();
  const filtered = state.datasets.filter((dataset) => dataset.name.toLowerCase().includes(query));
  const pageCount = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  state.page = Math.min(Math.max(1, state.page), pageCount);
  const start = (state.page - 1) * PAGE_SIZE;
  const visible = filtered.slice(start, start + PAGE_SIZE);

  $("#dataset-table-count").textContent = `${fa(filtered.length)} دیتاست`;
  $("#datasets-empty").classList.toggle("hidden", filtered.length > 0);
  $(".dataset-table").classList.toggle("hidden", filtered.length === 0);
  $("#datasets-pagination").classList.toggle("hidden", filtered.length <= PAGE_SIZE);

  $("#datasets-table-body").innerHTML = visible.map((dataset) => `<tr><td><div class="dataset-name">${escapeHtml(dataset.name)}</div><div class="dataset-meta">شناسه: ${escapeHtml(dataset.id.slice(0, 8))}</div></td><td>${fa(number(dataset.rows))}</td><td>${fa(number(dataset.columns.length))}</td><td>${escapeHtml(formatDate(dataset.uploaded_at))}</td><td><span class="status-badge">آماده تحلیل</span></td><td><button class="table-action" type="button" data-select-id="${escapeHtml(dataset.id)}">مشاهده</button><button class="table-action danger" type="button" data-delete-id="${escapeHtml(dataset.id)}">حذف</button></td></tr>`).join("");

  $("#datasets-pagination").innerHTML = `<button class="secondary-button" type="button" id="page-prev" ${state.page <= 1 ? "disabled" : ""}>قبلی</button><span class="muted-text">صفحهٔ ${fa(state.page)} از ${fa(pageCount)}</span><button class="secondary-button" type="button" id="page-next" ${state.page >= pageCount ? "disabled" : ""}>بعدی</button>`;

  $$("[data-select-id]").forEach((button) => button.addEventListener("click", () => { navigate("dashboard", button.dataset.selectId); }));
  $$("[data-delete-id]").forEach((button) => button.addEventListener("click", () => deleteDataset(button.dataset.deleteId)));
  const prev = $("#page-prev"); const next = $("#page-next");
  if (prev) prev.addEventListener("click", () => { state.page -= 1; renderDatasetsTable(); });
  if (next) next.addEventListener("click", () => { state.page += 1; renderDatasetsTable(); });
}

async function selectDataset(id, notify = true) {
  state.currentDatasetId = id;
  renderDatasetList();
  try {
    const [detail, profile, history] = await Promise.all([
      api(`/api/datasets/${id}`),
      api(`/api/datasets/${id}/profile`),
      api(`/api/chat-history?dataset_id=${encodeURIComponent(id)}&limit=30`),
    ]);
    state.currentDetail = detail;
    state.profile = profile;
    state.chatHistory = (history.items || []).slice().reverse();
    state.currentInsights = settings.autoInsights ? await api(`/api/datasets/${id}/insights`) : [];
    if (notify) showToast(`دیتاست «${state.currentDetail.name}» انتخاب شد`);
    history.replaceState(null, "", routeHash(state.currentView, id));
    renderDashboard(); renderInsightsPage(); renderReport();
    await loadFeatureData();
  } catch (error) { showToast(error.message); }
}

async function loadInsights(id) {
  try { state.currentInsights = await api(`/api/datasets/${id}/insights`); renderInsightsPage(); }
  catch (error) { showToast(error.message); }
}

async function deleteDataset(id) {
  const dataset = state.datasets.find((item) => item.id === id);
  if (!window.confirm(`دیتاست «${dataset?.name || id}» و همهٔ تحلیل‌های مرتبط با آن حذف شود؟`)) return;
  try {
    await api(`/api/datasets/${encodeURIComponent(id)}`, { method: "DELETE" });
    if (state.currentDatasetId === id) {
      state.currentDatasetId = null; state.currentDetail = null; state.currentInsights = [];
      state.kpis = []; state.alerts = []; state.connections = []; state.comments = []; state.dashboards = []; state.savedQuestions = []; state.metrics = [];
    }
    showToast("دیتاست حذف شد");
    await loadDatasets();
    renderDashboard(); renderInsightsPage(); renderReport();
  } catch (error) { showToast(error.message); }
}

// ---------------------------------------------------------------- dashboard

function renderDashboard() {
  destroyCharts();
  const detail = state.currentDetail;
  const chat = $("#dashboard-chat");
  if (!detail) {
    chat.innerHTML = '<div class="empty-chat"><div><strong>هنوز دیتاستی انتخاب نشده است</strong><span>با افزودن یک فایل، گفت‌وگوی تحلیلی را شروع کنید.</span></div></div>';
  } else {
    const history = (state.chatHistory || []).map((entry) => `<div class="msg user"><div class="bubble">${escapeHtml(entry.question)}</div></div><div class="msg bot"><div class="bubble">${escapeHtml(entry.answer)}</div></div>`).join("");
    chat.innerHTML = `${truncationNotice(detail)}${history}<div class="msg bot"><div class="bubble">دیتاست «${escapeHtml(detail.name)}» آماده است. ${fa(detail.rows)} سطر و ${fa(detail.columns.length)} ستون برای تحلیل داریم.</div></div>`;
  }
  renderInsightStack($("#dashboard-insights"), state.currentInsights.slice(0, 3));
  renderFeatureCenter();
}

async function clearChatHistory() {
  if (!state.currentDatasetId) return;
  if (!window.confirm("تاریخچهٔ گفت‌وگوی این دیتاست پاک شود؟")) return;
  try {
    await api(`/api/chat-history?dataset_id=${encodeURIComponent(state.currentDatasetId)}`, { method: "DELETE" });
    state.chatHistory = [];
    renderDashboard();
    showToast("تاریخچه پاک شد");
  } catch (error) { showToast(error.message); }
}

function insightClass(insight) { return insight.severity === "warning" ? "warning" : insight.severity === "critical" ? "critical" : ""; }
function insightLabel(type) { return ({ trend: "روند", concentration: "تمرکز", outlier: "دادهٔ متفاوت", quality: "کیفیت داده" })[type] || "بینش خودکار"; }
function renderInsightStack(target, insights) {
  target.innerHTML = insights.length
    ? insights.map((insight) => `<div class="insight-item ${insightClass(insight)}"><span class="insight-type">${insightLabel(insight.type)}</span>${escapeHtml(insight.narrative)}</div>`).join("")
    : '<div class="empty-chat"><div><strong>بینشی برای نمایش نیست</strong><span>یک دیتاست معتبر انتخاب کنید.</span></div></div>';
}

function fillInsightSelect() {
  const select = $("#insight-dataset-select");
  select.innerHTML = state.datasets.map((dataset) => `<option value="${escapeHtml(dataset.id)}" ${dataset.id === state.currentDatasetId ? "selected" : ""}>${escapeHtml(dataset.name)}</option>`).join("");
}

async function renderInsightsPage() {
  destroyCharts();
  fillInsightSelect();
  const subtitle = $("#insights-subtitle");
  if (!state.currentDetail) {
    subtitle.textContent = "دیتاستی را انتخاب کنید تا مهم‌ترین یافته‌ها نمایش داده شوند.";
    $("#insights-grid").innerHTML = '<div class="empty-state"><div class="empty-icon">✦</div><h3>هنوز داده‌ای برای تحلیل نیست</h3><p>یک دیتاست اضافه کنید تا بینش‌ها ساخته شوند.</p></div>';
    return;
  }
  subtitle.textContent = `یافته‌های استخراج‌شده از «${state.currentDetail.name}»`;
  const target = $("#insights-grid");
  if (!settings.autoInsights && !state.currentInsights.length) {
    target.innerHTML = '<div class="empty-state"><div class="empty-icon">✦</div><h3>بینش خودکار خاموش است</h3><p>برای تحلیل این دیتاست، بینش‌ها را دستی بارگذاری کنید.</p><button class="primary-button" id="load-insights" type="button">بارگذاری بینش‌ها</button></div>';
    $("#load-insights").addEventListener("click", () => loadInsights(state.currentDatasetId));
    return;
  }
  target.innerHTML = state.currentInsights.length
    ? state.currentInsights.map((insight, index) => `<article class="insight-card ${insightClass(insight)}"><div class="insight-card-header"><span>${insightLabel(insight.type)}</span><span class="status-badge">${insight.severity === "warning" ? "نیازمند توجه" : "بررسی‌شده"}</span></div><p>${escapeHtml(insight.narrative)}</p>${insight.suggestion ? `<p class="insight-suggestion">پیشنهاد اقدام: ${escapeHtml(insight.suggestion)}</p>` : ""}${insight.chart ? `<div class="insight-chart" id="insight-chart-${index}"></div>` : ""}<div class="insight-actions"><button class="text-button ${insight.feedback === true ? "active" : ""}" type="button" data-feedback="true" data-key="${escapeHtml(insight.key || "")}">مفید بود</button><button class="text-button ${insight.feedback === false ? "active" : ""}" type="button" data-feedback="false" data-key="${escapeHtml(insight.key || "")}">مفید نبود</button></div></article>`).join("")
    : '<div class="empty-state"><div class="empty-icon">✓</div><h3>یافتهٔ خاصی شناسایی نشد</h3><p>این دیتاست فعلاً الگوی غیرعادی قابل‌توجهی ندارد.</p></div>';
  state.currentInsights.forEach((insight, index) => { if (insight.chart) renderChart(insight.chart, $(`#insight-chart-${index}`)); });
  target.querySelectorAll("[data-feedback]").forEach((button) => button.addEventListener("click", () => sendInsightFeedback(button.dataset.key, button.dataset.feedback === "true")));
}

function renderEmptyState() { renderDashboard(); renderInsightsPage(); renderReport(); }

// ---------------------------------------------------------------- reports

function renderReport() {
  const target = $("#report-content");
  const detail = state.currentDetail;
  if (!detail) {
    target.innerHTML = '<div class="panel empty-state"><div class="empty-icon">▥</div><h3>گزارشی برای نمایش نیست</h3><p>یک دیتاست را انتخاب کنید تا گزارش آن ساخته شود.</p></div>';
    return;
  }
  const typeLabel = { number: "عددی", text: "متنی", date: "تاریخ" };
  const profile = state.profile || [];
  const profileDisplay = profile.map((column) => ({
    "ستون": column.name,
    "نوع": typeLabel[column.type] || column.type,
    "درصد خالی": `${fa(column.null_pct)}٪`,
    "مقادیر یکتا": fa(number(column.distinct)),
    "کمینه": column.min == null ? "—" : formatCell(column.min),
    "بیشینه": column.max == null ? "—" : formatCell(column.max),
    "نمونه": column.sample && column.sample.length ? column.sample.join("، ") : "—",
  }));
  const hasPreview = Boolean(detail.preview && detail.preview.length);
  target.innerHTML = `${truncationNotice(detail)}<div class="report-grid"><div class="report-card"><small>نام دیتاست</small><strong>${escapeHtml(detail.name)}</strong></div><div class="report-card"><small>تعداد سطر</small><strong>${fa(number(detail.rows))}</strong></div><div class="report-card"><small>ستون‌های عددی</small><strong>${fa(number(detail.numeric_columns.length))}</strong></div></div><div class="panel report-preview"><div class="panel-header"><div><h3>پروفایل ستون‌ها</h3><p class="muted-text">نوع، درصد مقدار خالی، تعداد مقدار یکتا و دامنهٔ هر ستون</p></div><button class="secondary-button" id="export-profile" type="button">خروجی CSV</button></div><div class="table-scroll">${profileDisplay.length ? renderTable(profileDisplay) : '<div class="empty-state">پروفایلی موجود نیست.</div>'}</div></div><div class="panel report-preview"><div class="panel-header"><div><h3>پیش‌نمایش داده</h3><p class="muted-text">پنج سطر اول دیتاست برای بررسی سریع ساختار داده</p></div><button class="secondary-button" id="export-preview" type="button">خروجی CSV</button></div><div class="table-scroll">${hasPreview ? renderTable(detail.preview) : '<div class="empty-state">پیش‌نمایشی وجود ندارد.</div>'}</div></div>`;
  const profileButton = $("#export-profile");
  if (profileButton) profileButton.addEventListener("click", () => downloadCsv(`${detail.name}-profile.csv`, profile));
  const previewButton = $("#export-preview");
  if (previewButton) previewButton.addEventListener("click", () => downloadCsv(`${detail.name}-preview.csv`, detail.preview || []));
}

// ---------------------------------------------------------------- feature center

function categoricalColumns(detail) {
  if (!detail) return [];
  const numeric = new Set(detail.numeric_columns || []);
  const dates = new Set(detail.date_columns || []);
  return (detail.columns || []).filter((column) => !numeric.has(column) && !dates.has(column));
}

function renderFeatureCenter() {
  const target = $("#feature-center");
  if (!target) return;
  const detail = state.currentDetail;
  const metrics = detail?.numeric_columns || [];
  const dates = detail?.date_columns || [];
  if (!detail) {
    target.innerHTML = '<div class="feature-card muted-feature"><strong>منبع داده، سنجه‌ها، هشدار و پیش‌بینی</strong><span>برای فعال‌سازی قابلیت‌های حرفه‌ای، ابتدا یک دیتاست اضافه کنید.</span></div>';
    return;
  }
  const dashboardList = state.dashboards.length
    ? state.dashboards.map((dashboard) => `<li><span class="feature-list-name">${escapeHtml(dashboard.name)}</span><button class="danger-button" type="button" data-delete-dashboard="${escapeHtml(dashboard.id)}">حذف</button></li>`).join("")
    : '<li class="feature-list-empty">داشبوردی ذخیره نشده است</li>';
  const connectionList = state.connections.length
    ? state.connections.map((connection) => `<li><span class="feature-list-name">${escapeHtml(connection.name)} <small>(${escapeHtml(connection.kind || "file")})</small></span>${connection.kind && connection.kind !== "file" ? `<button class="text-button" type="button" data-sync-connection="${escapeHtml(connection.id)}">همگام‌سازی</button>` : ""}</li>`).join("")
    : '<li class="feature-list-empty">منبعی ثبت نشده است</li>';

  target.innerHTML = `<div class="feature-card"><div class="feature-title">منبع داده <span>↻</span></div><p>فایل آپلودی، نشانی CSV یا Google Sheets عمومی. منبع وب را با «همگام‌سازی» تازه کنید.</p><form data-feature="connection"><input name="name" placeholder="نام منبع" value="${escapeHtml(detail.name)}" required /><select name="kind"><option value="file">فایل آپلودی</option><option value="url_csv">نشانی CSV</option><option value="google_sheets">Google Sheets</option></select><input name="url" placeholder="https://… (برای CSV)" /><input name="sheet_id" placeholder="شناسهٔ Sheet (برای گوگل شیت)" /><button class="secondary-button" type="submit">ثبت منبع</button></form><ul class="feature-list">${connectionList}</ul></div><div class="feature-card"><div class="feature-title">داشبورد تیمی <span>▥</span></div><p>یک نمای تحلیلی قابل اشتراک برای این دیتاست بسازید.</p><form data-feature="dashboard"><input name="name" placeholder="نام داشبورد" required /><button class="secondary-button" type="submit">ذخیره داشبورد</button></form><ul class="feature-list">${dashboardList}</ul></div><div class="feature-card"><div class="feature-title">هشدار هوشمند <span>!</span></div><p>وقتی میانگین یک شاخص از آستانه عبور کرد، هشدار بسازید.</p><form data-feature="alert"><select name="metric" required>${metrics.map((metric) => `<option value="${escapeHtml(metric)}">${escapeHtml(metric)}</option>`).join("")}</select><input name="threshold" type="number" placeholder="آستانه" required /><select name="direction"><option value="below">کمتر از</option><option value="above">بیشتر از</option></select><button class="secondary-button" type="submit">فعال‌سازی</button></form></div><div class="feature-card"><div class="feature-title">پیش‌بینی روند <span>↗</span></div><p>سه دورهٔ آینده را با روند تاریخی برآورد کنید.</p><form data-feature="forecast"><select name="metric" required>${metrics.map((metric) => `<option value="${escapeHtml(metric)}">${escapeHtml(metric)}</option>`).join("")}</select><select name="date" required>${dates.map((date) => `<option value="${escapeHtml(date)}">${escapeHtml(date)}</option>`).join("")}</select><button class="secondary-button" type="submit">محاسبه</button></form><div class="feature-result" id="forecast-result" hidden></div></div><div class="feature-card"><div class="feature-title">همکاری تیمی <span>◌</span></div><p>یادداشت تیمی برای این دیتاست ثبت کنید.</p><form data-feature="comment"><input name="author" placeholder="نام شما" value="${escapeHtml(state.user?.name || "")}" required /><input name="body" placeholder="یادداشت کوتاه" required /><button class="secondary-button" type="submit">ثبت یادداشت</button></form></div>`;

  target.insertAdjacentHTML("beforeend", buildMetricsCard(detail) + buildKpiTargetCard(metrics) + buildSavedQuestionsCard());
  target.insertAdjacentHTML("beforeend", '<div id="feature-status" class="feature-status" aria-live="polite"></div>');

  target.querySelectorAll("form[data-feature]").forEach((form) => form.addEventListener("submit", handleFeatureSubmit));
  target.querySelectorAll("[data-delete-dashboard]").forEach((button) => button.addEventListener("click", () => deleteDashboard(button.dataset.deleteDashboard)));
  target.querySelectorAll("[data-sync-connection]").forEach((button) => button.addEventListener("click", () => syncConnection(button.dataset.syncConnection)));
  target.querySelectorAll("[data-run-question]").forEach((button) => button.addEventListener("click", () => { navigate("dashboard"); askQuestion(button.dataset.runQuestion); }));
  target.querySelectorAll("[data-delete-question]").forEach((button) => button.addEventListener("click", () => deleteSavedQuestion(button.dataset.deleteQuestion)));
  target.querySelectorAll("[data-evaluate-metric]").forEach((button) => button.addEventListener("click", () => evaluateMetric(button.dataset.evaluateMetric)));
  target.querySelectorAll("[data-delete-metric]").forEach((button) => button.addEventListener("click", () => deleteMetric(button.dataset.deleteMetric)));
  renderFeatureStatus();
}

function buildMetricsCard(detail) {
  const metrics = detail.numeric_columns || [];
  const groups = categoricalColumns(detail);
  const list = state.metrics.length
    ? state.metrics.map((metric) => `<li><span class="feature-list-name" title="${escapeHtml(metric.description)}">${escapeHtml(metric.name)}</span><span class="metric-actions"><button class="text-button" type="button" data-evaluate-metric="${escapeHtml(metric.id)}">محاسبه</button><button class="danger-button" type="button" data-delete-metric="${escapeHtml(metric.id)}">حذف</button></span></li>`).join("")
    : '<li class="feature-list-empty">سنجه‌ای تعریف نشده است</li>';
  return `<div class="feature-card"><div class="feature-title">سنجه‌های نام‌دار <span>◈</span></div><p>سنجه را یک‌بار تعریف کنید تا محاسبه‌ها تکرارپذیر بمانند.</p><form data-feature="metric"><input name="name" placeholder="نام سنجه" required /><select name="metric" required>${metrics.map((metric) => `<option value="${escapeHtml(metric)}">${escapeHtml(metric)}</option>`).join("")}</select><select name="func"><option value="sum">مجموع</option><option value="mean">میانگین</option><option value="max">بیشترین</option><option value="min">کمترین</option><option value="count">تعداد</option></select><select name="group"><option value="">بدون گروه‌بندی</option>${groups.map((group) => `<option value="${escapeHtml(group)}">${escapeHtml(group)}</option>`).join("")}</select><button class="secondary-button" type="submit">تعریف سنجه</button></form><ul class="feature-list">${list}</ul><div class="feature-result" id="metric-result" hidden></div></div>`;
}

function buildKpiTargetCard(metrics) {
  const targets = state.kpis.filter((kpi) => kpi.target != null);
  const list = targets.length
    ? targets.map((kpi) => {
      const percent = kpi.attainment == null ? "—" : `${fa(Math.round(kpi.attainment))}٪`;
      return `<li><span class="feature-list-name">${escapeHtml(kpi.name)}</span><span class="kpi-pill ${kpi.met ? "met" : "missed"}">${percent}</span></li>`;
    }).join("")
    : '<li class="feature-list-empty">هدفی تعیین نشده است</li>';
  const options = metrics.map((metric) => `<option value="${escapeHtml(metric)}">${escapeHtml(metric)}</option>`).join("");
  return `<div class="feature-card"><div class="feature-title">هدف KPI <span>◎</span></div><p>برای هر شاخص هدف بگذارید و درصد تحقق را ببینید.</p><form data-feature="kpi"><select name="metric" required>${options}</select><input name="target" type="number" step="any" placeholder="مقدار هدف" required /><select name="direction"><option value="at_least">حداقل</option><option value="at_most">حداکثر</option></select><button class="secondary-button" type="submit">ثبت هدف</button></form><ul class="feature-list">${list}</ul></div>`;
}

function buildSavedQuestionsCard() {
  const list = state.savedQuestions.length
    ? state.savedQuestions.map((item) => `<li><button class="feature-list-run" type="button" data-run-question="${escapeHtml(item.question)}">${escapeHtml(item.question)}</button><button class="danger-button" type="button" data-delete-question="${escapeHtml(item.id)}">حذف</button></li>`).join("")
    : '<li class="feature-list-empty">پرسشی ذخیره نشده است</li>';
  return `<div class="feature-card"><div class="feature-title">پرسش‌های ذخیره‌شده <span>★</span></div><p>پرسش‌های پرکاربرد را ذخیره کنید و با یک کلیک دوباره اجرا کنید.</p><ul class="feature-list">${list}</ul></div>`;
}

async function handleFeatureSubmit(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const values = Object.fromEntries(new FormData(form));
  const kind = form.dataset.feature;
  try {
    if (kind === "connection") {
      const config = values.kind === "url_csv" ? { url: values.url } : values.kind === "google_sheets" ? { sheet_id: values.sheet_id } : {};
      await api("/api/connections", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: values.name, dataset_id: state.currentDatasetId, kind: values.kind, config }) });
    }
    if (kind === "dashboard") await api("/api/dashboards", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: values.name, dataset_id: state.currentDatasetId, widgets: ["overview", "insights", "forecast"] }) });
    if (kind === "alert") await api("/api/alerts", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: `هشدار ${values.metric}`, dataset_id: state.currentDatasetId, metric_col: values.metric, threshold: Number(values.threshold), direction: values.direction }) });
    if (kind === "comment") await api("/api/comments", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ dataset_id: state.currentDatasetId, author: values.author, body: values.body }) });
    if (kind === "kpi") await api("/api/kpi-targets", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ dataset_id: state.currentDatasetId, metric_col: values.metric, target: Number(values.target), direction: values.direction }) });
    if (kind === "metric") await api("/api/metrics", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: values.name, dataset_id: state.currentDatasetId, metric_col: values.metric, func: values.func, group_col: values.group || null }) });
    if (kind === "forecast") {
      const result = await api(`/api/datasets/${state.currentDatasetId}/forecast?metric_col=${encodeURIComponent(values.metric)}&date_col=${encodeURIComponent(values.date)}&periods=3`);
      renderForecastResult(result, values.metric);
      return;
    }
    form.reset();
    showToast("با موفقیت ذخیره شد");
    await loadFeatureData();
    renderFeatureCenter();
  } catch (error) { showToast(error.message); }
}

async function sendInsightFeedback(key, helpful) {
  if (!state.currentDatasetId || !key) return;
  try {
    await api("/api/insights/feedback", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ dataset_id: state.currentDatasetId, key, helpful }) });
    showToast(helpful ? "ممنون؛ ثبت شد" : "ثبت شد؛ می‌توانید آستانه‌ها را تنظیم کنید");
    await loadInsights(state.currentDatasetId);
  } catch (error) { showToast(error.message); }
}

async function syncConnection(id) {
  try {
    const result = await api(`/api/connections/${encodeURIComponent(id)}/sync`, { method: "POST" });
    showToast(`همگام‌سازی شد: ${number(result.dataset.rows)} سطر`);
    await selectDataset(state.currentDatasetId, false);
    await loadDatasets();
  } catch (error) { showToast(error.message); }
}

async function loadWorkspace() {
  try { state.workspace = await api("/api/workspace"); } catch (error) { state.workspace = null; }
}
async function loadLlm() {
  try { state.llm = await api("/api/llm/info"); } catch (error) { state.llm = null; }
}
async function loadInsightConfig() {
  try { state.insightConfig = await api("/api/insight-config"); } catch (error) { state.insightConfig = null; }
}

function renderSettingsExtras() {
  const target = $("#settings-extras");
  if (!target) return;
  const workspace = state.workspace;
  const members = workspace?.members || [];
  const isAdmin = workspace?.role === "admin";
  const invite = workspace?.invite_code
    ? `<div class="setting-row"><span><strong>کد دعوت</strong><small><code>${escapeHtml(workspace.invite_code)}</code> — برای افزودن هم‌تیمی این کد را بفرستید.</small></span><button class="secondary-button" type="button" id="rotate-invite">صدور کد جدید</button></div>`
    : "";
  const memberRows = members.map((member) => `<li><span class="feature-list-name">${escapeHtml(member.name)} <small>${escapeHtml(member.email)}</small></span><span class="kpi-pill">${member.role}</span></li>`).join("");
  const config = state.insightConfig || {};
  const thresholdForm = isAdmin
    ? `<form id="insight-config-form" class="feature-card-form"><label>آستانهٔ روند (٪)<input name="trend" type="number" step="0.01" value="${Number(config.trend_pct ?? 0.2)}" /></label><label>آستانهٔ تمرکز (٪)<input name="concentration" type="number" step="0.01" value="${Number(config.concentration_pct ?? 0.5)}" /></label><label>آستانهٔ مقدار خالی (٪)<input name="nulls" type="number" step="0.01" value="${Number(config.null_pct ?? 0.2)}" /></label><label>آستانهٔ z دستهٔ دورافتاده<input name="outlier" type="number" step="0.1" value="${Number(config.outlier_z ?? 2)}" /></label><button class="primary-button" type="submit">ذخیرهٔ آستانه‌ها</button></form>`
    : '<p class="muted-text">تنظیم آستانه‌ها فقط برای مدیر فضای کاری است.</p>';
  const llm = state.llm;
  const llmLine = llm?.enabled ? `فعال (${escapeHtml(llm.model || "مدل پیش‌فرض")}) — نسخهٔ پرامپت ${escapeHtml(llm.prompt_version)}` : "خاموش؛ سؤال‌های ناشناخته به پاسخ پیش‌فرض می‌روند.";

  target.innerHTML = `
    <div class="panel settings-block"><h3>فضای کاری</h3><p class="muted-text">${escapeHtml(workspace?.name || "—")} — نقش شما: ${escapeHtml(workspace?.role || "—")}</p><ul class="feature-list">${memberRows || '<li class="feature-list-empty">عضوی یافت نشد</li>'}</ul>${invite}</div>
    <div class="panel settings-block"><h3>آستانه‌های بینش</h3><p class="muted-text">هر فضای کاری می‌تواند حساسیت یافته‌های خودکار را تنظیم کند.</p>${thresholdForm}</div>
    <div class="panel settings-block"><h3>موتور زبان</h3><p class="muted-text">${llmLine}</p></div>`;

  const rotate = $("#rotate-invite");
  if (rotate) rotate.addEventListener("click", async () => {
    try { await api("/api/workspace/invite/rotate", { method: "POST" }); await loadWorkspace(); renderSettingsExtras(); showToast("کد دعوت جدید ساخته شد"); }
    catch (error) { showToast(error.message); }
  });
  const form = $("#insight-config-form");
  if (form) form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const values = Object.fromEntries(new FormData(form));
    try {
      await api("/api/insight-config", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ trend_pct: Number(values.trend), concentration_pct: Number(values.concentration), null_pct: Number(values.nulls), outlier_z: Number(values.outlier) }) });
      await loadInsightConfig(); renderSettingsExtras(); showToast("آستانه‌ها ذخیره شد");
    } catch (error) { showToast(error.message); }
  });
}

function renderForecastResult(result, metric) {
  const target = $("#forecast-result");
  if (!target) return;
  const forecast = result.series[0].data.map((value, index) => `دورهٔ ${fa(index + 1)}: ${number(value)}`).join("، ");
  target.hidden = false;
  target.className = "feature-result";
  target.innerHTML = `<strong>پیش‌بینی «${escapeHtml(metric)}»</strong><div>${forecast}</div><div class="feature-result-chart" id="forecast-chart"></div>`;
  renderChart({ type: "line", labels: result.labels, series: result.series }, $("#forecast-chart"));
}

async function evaluateMetric(id) {
  const target = $("#metric-result");
  try {
    const result = await api(`/api/metrics/${encodeURIComponent(id)}/evaluate`);
    target.hidden = false;
    target.className = "feature-result";
    target.innerHTML = `<strong>${escapeHtml(result.definition.name)}</strong><div>${escapeHtml(result.definition.description)}</div><div>مقدار: ${formatCell(result.value)}</div>${result.chart ? '<div class="feature-result-chart" id="metric-chart"></div>' : ""}`;
    if (result.chart) renderChart(result.chart, $("#metric-chart"));
  } catch (error) {
    target.hidden = false;
    target.className = "feature-result error";
    target.textContent = error.message;
  }
}

async function deleteMetric(id) {
  try {
    await api(`/api/metrics/${encodeURIComponent(id)}`, { method: "DELETE" });
    showToast("سنجه حذف شد");
    await loadFeatureData(); renderFeatureCenter();
  } catch (error) { showToast(error.message); }
}

async function deleteSavedQuestion(id) {
  try {
    await api(`/api/saved-questions/${encodeURIComponent(id)}`, { method: "DELETE" });
    showToast("پرسش ذخیره‌شده حذف شد");
    await loadFeatureData(); renderFeatureCenter();
  } catch (error) { showToast(error.message); }
}

async function saveQuestion(question) {
  try {
    await api("/api/saved-questions", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ dataset_id: state.currentDatasetId, question }) });
    showToast("پرسش ذخیره شد؛ در کارت «پرسش‌های ذخیره‌شده» قابل اجراست");
    await loadFeatureData(); renderFeatureCenter();
  } catch (error) { showToast(error.message); }
}

async function deleteDashboard(id) {
  if (!window.confirm("این داشبورد حذف شود؟")) return;
  try {
    await api(`/api/dashboards/${encodeURIComponent(id)}`, { method: "DELETE" });
    showToast("داشبورد حذف شد");
    await loadFeatureData(); renderFeatureCenter();
  } catch (error) { showToast(error.message); }
}

async function loadFeatureData() {
  if (!state.currentDatasetId) return;
  const id = encodeURIComponent(state.currentDatasetId);
  try {
    const [kpis, alerts, connections, comments, dashboards, savedQuestions, metrics] = await Promise.all([
      api(`/api/datasets/${id}/kpis`),
      api("/api/alerts"),
      api("/api/connections"),
      api(`/api/comments?dataset_id=${id}`),
      api("/api/dashboards"),
      api(`/api/saved-questions?dataset_id=${id}`),
      api(`/api/metrics?dataset_id=${id}`),
    ]);
    state.kpis = kpis;
    state.allAlerts = alerts;
    state.alerts = alerts.filter((alert) => alert.dataset_id === state.currentDatasetId);
    state.connections = connections.filter((connection) => connection.dataset_id === state.currentDatasetId);
    state.comments = comments;
    state.dashboards = dashboards.filter((dashboard) => dashboard.dataset_id === state.currentDatasetId);
    state.savedQuestions = savedQuestions;
    state.metrics = metrics;
    renderFeatureCenter();
  } catch (error) { showToast(error.message); }
}

function renderFeatureStatus() {
  const target = $("#feature-status");
  if (!target) return;
  const triggered = state.alerts.filter((alert) => alert.triggered).length;
  target.innerHTML = `<div><strong>سنجه‌ها</strong><span>${fa(state.metrics.length)} تعریف</span></div><div class="${triggered ? "status-warning" : ""}"><strong>هشدارها</strong><span>${triggered ? `${fa(triggered)} هشدار فعال` : "همه‌چیز عادی است"}</span></div><div><strong>منبع</strong><span>${fa(state.connections.length)} ثبت‌شده</span></div><div><strong>همکاری</strong><span>${fa(state.comments.length)} یادداشت</span></div>`;
}

// ---------------------------------------------------------------- notifications

async function loadNotifications() {
  try {
    state.notifications = await api("/api/notifications");
    renderNotifications();
  } catch (error) { /* اعلان‌ها نباید بارگذاری اصلی را بشکنند */ }
}

function renderNotifications() {
  const unread = state.notifications.filter((item) => !item.read).length;
  $("#notification-dot").classList.toggle("hidden", unread === 0);
  $("#notification-dot").dataset.count = String(unread);
  $("#notification-list").innerHTML = state.notifications.length
    ? state.notifications.map((item) => `<li class="notification-item ${item.read ? "" : "unread"}"><strong>${escapeHtml(item.title)}</strong><span>${escapeHtml(item.body)}</span><small>${escapeHtml(formatDate(item.created_at))}</small></li>`).join("")
    : '<li class="feature-list-empty">اعلانی وجود ندارد</li>';
}

function toggleNotificationPanel() {
  const panel = $("#notification-panel");
  const willOpen = panel.classList.contains("hidden");
  panel.classList.toggle("hidden", !willOpen);
  if (willOpen) { loadNotifications(); }
}

async function markAllRead() {
  try {
    await api("/api/notifications/read-all", { method: "POST" });
    await loadNotifications();
  } catch (error) { showToast(error.message); }
}

// ---------------------------------------------------------------- ask + drill-down

const answerTables = new Map();
let answerCounter = 0;

function drillQuestion(result, label) {
  const filters = { ...(result.filters || {}), [result.group_col]: label };
  const detail = state.currentDetail;
  const nextGroup = categoricalColumns(detail).find((column) => column !== result.group_col);
  const metric = result.metric_col || (detail?.numeric_columns || [])[0];
  if (nextGroup && metric) {
    return { question: `مجموع ${metric} به تفکیک ${nextGroup}`, filters };
  }
  if (metric) return { question: `مجموع ${metric}`, filters };
  return { question: `مجموع فروش`, filters };
}

async function askQuestion(question, filters = {}) {
  if (!state.currentDatasetId) { showToast("ابتدا یک دیتاست اضافه کنید"); navigate("datasets"); return; }
  const form = $("#ask-form");
  const input = $("#question-input");
  input.disabled = true;
  const scope = Object.entries(filters).map(([column, value]) => `${column} = ${value}`).join("، ");
  $("#dashboard-chat").insertAdjacentHTML("beforeend", `<div class="msg user"><div class="bubble">${escapeHtml(question)}${scope ? `<div class="filter-chip">${escapeHtml(scope)}</div>` : ""}</div></div>`);
  try {
    const result = await api("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ dataset_id: state.currentDatasetId, question, filters }) });
    const answerId = `answer-${++answerCounter}`;
    if (result.table && result.table.length) answerTables.set(answerId, result.table);
    const chips = Object.entries(result.filters || {}).map(([column, value]) => `<span class="filter-chip"><bdi>${escapeHtml(column)} = ${escapeHtml(value)}</bdi></span>`).join("");
    const content = `<div class="msg bot" id="${answerId}"><div class="msg-content">${chips ? `<div class="filter-chips">${chips}</div>` : ""}<div class="bubble">${escapeHtml(result.answer)}</div>${result.table && result.table.length ? `<div class="response-table">${renderTable(result.table)}</div>` : ""}${result.chart ? `<div class="chart-wrap" id="${answerId}-chart"></div>` : ""}<div class="answer-actions"><button class="text-button" type="button" data-save-answer="${answerId}">ذخیره پرسش</button>${result.table && result.table.length ? `<button class="text-button" type="button" data-csv-answer="${answerId}">خروجی CSV</button>` : ""}</div></div></div>`;
    $("#dashboard-chat").insertAdjacentHTML("beforeend", content);

    if (result.chart) {
      const onDrill = result.group_col
        ? (label) => {
          const next = drillQuestion(result, label);
          showToast(`محدود شد به ${label}`);
          askQuestion(next.question, next.filters);
        }
        : undefined;
      renderChart(result.chart, $(`#${answerId}-chart`), { onDrill });
    }

    const node = document.getElementById(answerId);
    const saveButton = node && node.querySelector("[data-save-answer]");
    if (saveButton) saveButton.addEventListener("click", () => saveQuestion(question));
    const csvButton = node && node.querySelector("[data-csv-answer]");
    if (csvButton) csvButton.addEventListener("click", () => downloadCsv("answer.csv", answerTables.get(answerId) || []));
  } catch (error) {
    $("#dashboard-chat").insertAdjacentHTML("beforeend", `<div class="msg bot"><div class="bubble">${escapeHtml(error.message)}</div></div>`);
  } finally {
    input.disabled = false;
    input.focus();
    form.reset();
  }
}

// ---------------------------------------------------------------- upload

async function uploadFile() {
  const file = el.file.files[0];
  if (!file) return;
  el.status.textContent = "در حال بارگذاری…";
  el.status.className = "upload-status";
  try {
    const formData = new FormData();
    formData.append("file", file);
    const meta = await api("/api/datasets/upload", { method: "POST", body: formData });
    el.status.textContent = `«${meta.name}» اضافه شد`;
    await loadDatasets();
    await selectDataset(meta.id);
    showToast("دیتاست با موفقیت اضافه شد");
  } catch (error) {
    el.status.textContent = error.message;
    el.status.className = "upload-status error";
  } finally {
    el.file.value = "";
  }
}

// ---------------------------------------------------------------- settings

function saveSettings() { try { localStorage.setItem(SETTINGS_KEY, JSON.stringify(settings)); } catch (error) { /* noop */ } }

function applySettings() {
  document.body.classList.toggle("reduce-motion", settings.reduceMotion);
  const digits = $("#setting-persian-digits");
  const auto = $("#setting-auto-insights");
  const motion = $("#setting-reduce-motion");
  if (digits) digits.checked = settings.persianDigits;
  if (auto) auto.checked = settings.autoInsights;
  if (motion) motion.checked = settings.reduceMotion;
}

function refreshNumbers() {
  renderStats(); renderDatasetList(); renderDatasetsTable(); renderDashboard(); renderInsightsPage(); renderReport(); renderFeatureStatus();
}

function bindSettings() {
  const digits = $("#setting-persian-digits");
  const auto = $("#setting-auto-insights");
  const motion = $("#setting-reduce-motion");
  if (digits) digits.addEventListener("change", () => { settings.persianDigits = digits.checked; saveSettings(); refreshNumbers(); });
  if (auto) auto.addEventListener("change", () => { settings.autoInsights = auto.checked; saveSettings(); if (auto.checked && state.currentDatasetId && !state.currentInsights.length) loadInsights(state.currentDatasetId); else renderInsightsPage(); });
  if (motion) motion.addEventListener("change", () => { settings.reduceMotion = motion.checked; saveSettings(); applySettings(); });
}

// ---------------------------------------------------------------- bootstrap

function bindShell() {
  $$("[data-view]").forEach((button) => button.addEventListener("click", () => navigate(button.dataset.view)));
  $$("[data-view-link]").forEach((button) => button.addEventListener("click", () => navigate(button.dataset.viewLink)));
  $$(".upload-trigger").forEach((button) => button.addEventListener("click", () => el.file.click()));
  el.file.addEventListener("change", uploadFile);
  $("#ask-form").addEventListener("submit", (event) => { event.preventDefault(); const question = $("#question-input").value.trim(); if (question) askQuestion(question); });
  $$("[data-question]").forEach((button) => button.addEventListener("click", () => { $("#question-input").value = button.dataset.question; $("#question-input").focus(); }));
  $("#dataset-search").addEventListener("input", () => { state.page = 1; renderDatasetsTable(); });
  $("#insight-dataset-select").addEventListener("change", (event) => selectDataset(event.target.value, false));
  const vizSelect = $("#viz-dataset-select");
  if (vizSelect) vizSelect.addEventListener("change", (event) => selectDataset(event.target.value, false));
  $("#print-report").addEventListener("click", () => window.print());
  $("#alerts-button").addEventListener("click", toggleNotificationPanel);
  const clearChat = $("#clear-chat");
  if (clearChat) clearChat.addEventListener("click", clearChatHistory);
  $("#read-all-notifications").addEventListener("click", markAllRead);
  $("#logout-button").addEventListener("click", logout);
  window.addEventListener("hashchange", applyRoute);
}

async function startApp() {
  showApp();
  await Promise.all([loadWorkspace(), loadLlm(), loadInsightConfig()]);
  renderSettingsExtras();
  await loadDatasets();
  await loadNotifications();
  await applyRoute();
  setInterval(loadNotifications, 60000);
}

async function bootstrap() {
  bindAuth();
  bindShell();
  bindSettings();
  bindDemo();
  applySettings();

  const demoInfo = await fetch(API_BASE + "/api/demo").then((response) => response.json()).catch(() => ({ enabled: false }));
  if (demoInfo.enabled) {
    state.demo = true;
    state.user = demoInfo.user;
    authToken = "";
    await startApp();
    return;
  }

  if (!authToken) { showAuthScreen(); return; }
  try {
    state.user = await api("/api/auth/me");
    await startApp();
  } catch (error) {
    showAuthScreen();
  }
}

bootstrap();
