/**
 * Dutching Dashboard — client-side logic.
 *
 * Fetches data from Flask API endpoints and renders:
 *   - Alert badges (health)
 *   - Performance cards (findings + value bets)
 *   - CLV summary card
 *   - Bankroll line chart (flat vs Kelly)
 *   - Edge calibration bar chart
 *   - Per-market sortable table
 *   - Per-league sortable table
 *   - Upcoming matches table with odds-history modal trigger
 *
 * @author dutching-dashboard
 */

"use strict";

// ── Chart.js global defaults ────────────────────────────────────────────────

Chart.defaults.color = "#8b949e";
Chart.defaults.borderColor = "#30363d";
Chart.defaults.font.family = 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif';
Chart.defaults.font.size = 11;

// ── Module-level chart instances (for destroy/recreate on period change) ────

/** @type {Chart|null} */
let bankrollChartInstance = null;

/** @type {Chart|null} */
let calibrationChartInstance = null;

/** @type {Chart|null} */
let oddsHistoryChartInstance = null;

// ── Current selected period ──────────────────────────────────────────────────

let currentPeriod = "all";

// ── Helpers ──────────────────────────────────────────────────────────────────

/**
 * Fetch JSON from a URL with error handling.
 *
 * @param {string} url
 * @returns {Promise<any>}
 * @throws {Error} on network or HTTP failure
 */
async function fetchJson(url) {
  const resp = await fetch(url);
  if (!resp.ok) {
    throw new Error(`HTTP ${resp.status} fetching ${url}`);
  }
  return resp.json();
}

/**
 * Format a number as a percentage string.
 *
 * @param {number} value - value between 0 and 1
 * @param {number} [decimals=1]
 * @returns {string}
 */
function fmtPct(value, decimals = 1) {
  return `${(value * 100).toFixed(decimals)}%`;
}

/**
 * Format a number to fixed decimal places with sign colouring class.
 *
 * @param {number} value
 * @param {number} [decimals=2]
 * @returns {{ text: string, cls: string }}
 */
function fmtSigned(value, decimals = 2) {
  const text = (value >= 0 ? "+" : "") + value.toFixed(decimals);
  const cls = value > 0 ? "positive" : value < 0 ? "negative" : "neutral";
  return { text, cls };
}

/**
 * Set the text and class of a DOM element by ID.
 *
 * @param {string} id
 * @param {string} text
 * @param {string} [cls=""]
 */
function setEl(id, text, cls = "") {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = text;
  if (cls) {
    el.className = el.className.replace(/\b(positive|negative|neutral)\b/g, "").trim();
    el.classList.add(cls);
  }
}

/**
 * Format UTC ISO timestamp to "YYYY-MM-DD HH:mm" local time.
 *
 * @param {string} iso
 * @returns {string}
 */
function fmtDateTime(iso) {
  if (!iso) return "–";
  try {
    const d = new Date(iso);
    const dd  = String(d.getDate()).padStart(2, "0");
    const mm  = String(d.getMonth() + 1).padStart(2, "0");
    const yyyy = d.getFullYear();
    const hh  = String(d.getHours()).padStart(2, "0");
    const min = String(d.getMinutes()).padStart(2, "0");
    return `${dd}.${mm}.${yyyy} ${hh}:${min}`;
  } catch {
    return iso;
  }
}

// ── Alerts section ────────────────────────────────────────────────────────────

/**
 * Render system health alert pills in #alerts-row.
 *
 * @returns {Promise<void>}
 */
async function loadAlerts() {
  const container = document.getElementById("alerts-row");
  if (!container) return;

  let data;
  try {
    data = await fetchJson("/api/alerts");
  } catch (err) {
    container.innerHTML = `<span class="alert-pill error"><i class="bi bi-exclamation-triangle-fill"></i> Failed to load alerts: ${err.message}</span>`;
    return;
  }

  const pills = [];

  // Missing results
  const mrClass = data.missing_results > 0 ? "warn" : "ok";
  pills.push(`<span class="alert-pill ${mrClass}" title="Value bets with no nt_results row">
    <i class="bi bi-${data.missing_results > 0 ? 'exclamation-circle' : 'check-circle'}"></i>
    ${data.missing_results} missing results
  </span>`);

  // Unlinked findings
  const ulClass = data.unlinked_findings > 0 ? "warn" : "ok";
  pills.push(`<span class="alert-pill ${ulClass}" title="Findings without nt_event_result_link">
    <i class="bi bi-${data.unlinked_findings > 0 ? 'link-45deg' : 'check2'}"></i>
    ${data.unlinked_findings} unlinked findings
  </span>`);

  // Stale matches
  const smClass = data.stale_matches > 0 ? "error" : "ok";
  pills.push(`<span class="alert-pill ${smClass}" title="fd_matches not FINISHED after 150 min">
    <i class="bi bi-${data.stale_matches > 0 ? 'hourglass-split' : 'check-circle'}"></i>
    ${data.stale_matches} stale matches
  </span>`);

  // Data staleness
  const staleMinutes = Math.max(data.events_stale_minutes ?? 0, data.fd_stale_minutes ?? 0);
  const staleClass = staleMinutes > 120 ? "error" : staleMinutes > 60 ? "warn" : "ok";
  const staleLabel = staleMinutes != null ? `${staleMinutes} min ago` : "unknown";
  pills.push(`<span class="alert-pill ${staleClass}" title="Last data fetch">
    <i class="bi bi-database-check"></i>
    Data: ${staleLabel}
  </span>`);

  container.innerHTML = pills.join("\n");

  // Update navbar timestamp
  const ts = document.getElementById("nav-timestamp");
  if (ts) ts.textContent = `Updated ${new Date().toLocaleTimeString()}`;
}

// ── Performance cards ─────────────────────────────────────────────────────────

/**
 * Load performance stats and populate the findings + value bets cards.
 *
 * @param {string} period - "7d" | "30d" | "all"
 * @returns {Promise<void>}
 */
async function loadPerformance(period) {
  let data;
  try {
    data = await fetchJson(`/api/performance?period=${period}`);
  } catch (err) {
    console.error("Performance load failed:", err);
    return;
  }

  const f = data.findings;
  const v = data.value_bets;

  // Findings
  setEl("f-total", f.total);
  setEl("f-eval",  f.evaluable);
  setEl("f-hit",   fmtPct(f.hit_rate));

  const fRoi = fmtSigned(f.actual_roi * 100, 1);
  setEl("f-roi", fRoi.text + "%", fRoi.cls);

  const fPl = fmtSigned(f.pl_units);
  setEl("f-pl", fPl.text, fPl.cls);

  setEl("f-edge", fmtPct(f.mean_edge));

  // Value bets
  setEl("vb-total", v.total);
  setEl("vb-eval",  v.evaluable);
  setEl("vb-hit",   fmtPct(v.hit_rate));

  const vRoi = fmtSigned(v.actual_roi * 100, 1);
  setEl("vb-roi", vRoi.text + "%", vRoi.cls);

  const vPl = fmtSigned(v.pl_units);
  setEl("vb-pl", vPl.text, vPl.cls);
}

// ── CLV summary card ──────────────────────────────────────────────────────────

/**
 * Load CLV data and populate the CLV summary card.
 *
 * @returns {Promise<void>}
 */
async function loadCLV() {
  let rows;
  try {
    rows = await fetchJson("/api/clv");
  } catch (err) {
    console.error("CLV load failed:", err);
    return;
  }

  if (!rows.length) {
    setEl("clv-count", "0", "neutral");
    setEl("clv-avg", "–", "neutral");
    setEl("clv-pos", "–", "neutral");
    return;
  }

  const avgClv = rows.reduce((s, r) => s + (r.clv ?? 0), 0) / rows.length;
  const posCount = rows.filter(r => (r.clv ?? 0) > 0).length;

  setEl("clv-count", rows.length);

  const avgFormatted = fmtSigned(avgClv * 100, 1);
  setEl("clv-avg", avgFormatted.text + "%", avgFormatted.cls);

  setEl("clv-pos", fmtPct(posCount / rows.length));
}

// ── Bankroll chart ────────────────────────────────────────────────────────────

/**
 * Load bankroll time-series data and render the line chart.
 *
 * @returns {Promise<void>}
 */
async function loadBankrollChart() {
  let series;
  try {
    series = await fetchJson("/api/bankroll");
  } catch (err) {
    console.error("Bankroll load failed:", err);
    return;
  }

  const labels = series.map(r => r.date);
  const flatData = series.map(r => r.flat);
  const kellyData = series.map(r => r.kelly);

  const ctx = document.getElementById("bankrollChart")?.getContext("2d");
  if (!ctx) return;

  if (bankrollChartInstance) bankrollChartInstance.destroy();

  bankrollChartInstance = new Chart(ctx, {
    type: "line",
    data: {
      labels,
      datasets: [
        {
          label: "Flat (1 unit)",
          data: flatData,
          borderColor: "#58a6ff",
          backgroundColor: "rgba(88,166,255,0.08)",
          borderWidth: 2,
          pointRadius: 0,
          fill: true,
          tension: 0.1,
        },
        {
          label: "Kelly (capped 5%)",
          data: kellyData,
          borderColor: "#3fb950",
          backgroundColor: "rgba(63,185,80,0.08)",
          borderWidth: 2,
          pointRadius: 0,
          fill: true,
          tension: 0.1,
        },
      ],
    },
    options: {
      animation: false,
      responsive: true,
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { position: "top" },
        tooltip: {
          callbacks: {
            label: ctx => ` ${ctx.dataset.label}: ${ctx.parsed.y.toFixed(1)}`,
          },
        },
      },
      scales: {
        x: {
          ticks: { maxTicksLimit: 10, maxRotation: 0 },
          grid: { color: "#21262d" },
        },
        y: {
          grid: { color: "#21262d" },
          ticks: { callback: v => v.toFixed(0) },
        },
      },
    },
  });
}

// ── Calibration chart ─────────────────────────────────────────────────────────

/**
 * Load calibration data and render the grouped bar chart.
 *
 * @returns {Promise<void>}
 */
async function loadCalibrationChart() {
  let data;
  try {
    data = await fetchJson("/api/calibration");
  } catch (err) {
    console.error("Calibration load failed:", err);
    return;
  }

  const labels = data.map(r => `${r.bucket}\n(n=${r.n})`);

  const ctx = document.getElementById("calibrationChart")?.getContext("2d");
  if (!ctx) return;

  if (calibrationChartInstance) calibrationChartInstance.destroy();

  calibrationChartInstance = new Chart(ctx, {
    type: "bar",
    data: {
      labels,
      datasets: [
        {
          label: "Expected hit rate",
          data: data.map(r => +(r.expected_hit_rate * 100).toFixed(2)),
          backgroundColor: "rgba(88,166,255,0.7)",
          borderColor: "#58a6ff",
          borderWidth: 1,
        },
        {
          label: "Actual hit rate",
          data: data.map(r => +(r.actual_hit_rate * 100).toFixed(2)),
          backgroundColor: "rgba(63,185,80,0.7)",
          borderColor: "#3fb950",
          borderWidth: 1,
        },
      ],
    },
    options: {
      animation: false,
      responsive: true,
      plugins: {
        legend: { position: "top" },
        tooltip: {
          callbacks: {
            label: ctx => ` ${ctx.dataset.label}: ${ctx.parsed.y.toFixed(1)}%`,
          },
        },
      },
      scales: {
        x: { grid: { color: "#21262d" } },
        y: {
          grid: { color: "#21262d" },
          ticks: { callback: v => `${v}%` },
          max: 100,
          min: 0,
        },
      },
    },
  });
}

// ── Sortable table helper ─────────────────────────────────────────────────────

/**
 * Attach click-sort behaviour to a table's thead[data-col] headers.
 *
 * @param {string} tableId        - ID of <table> element
 * @param {string} tbodyId        - ID of <tbody> to sort
 * @param {Array<Object>} dataRef - reference array; replaced on sort
 * @param {Function} renderFn     - callback(data) to re-render tbody
 */
function attachSort(tableId, tbodyId, dataRef, renderFn) {
  const table = document.getElementById(tableId);
  if (!table) return;

  table.querySelectorAll("th[data-col]").forEach(th => {
    th.addEventListener("click", () => {
      const col = th.dataset.col;
      const currentAsc = th.dataset.sortAsc === "true";
      const newAsc = !currentAsc;

      // Reset all headers
      table.querySelectorAll("th[data-col]").forEach(h => delete h.dataset.sortAsc);
      th.dataset.sortAsc = String(newAsc);

      dataRef.sort((a, b) => {
        const av = a[col] ?? "";
        const bv = b[col] ?? "";
        if (typeof av === "number" && typeof bv === "number") {
          return newAsc ? av - bv : bv - av;
        }
        return newAsc
          ? String(av).localeCompare(String(bv))
          : String(bv).localeCompare(String(av));
      });

      renderFn(dataRef);
    });
  });
}

// ── Per-market table ──────────────────────────────────────────────────────────

let marketData = [];

/**
 * Render market rows into #market-tbody.
 *
 * @param {Array<Object>} rows
 */
function renderMarketTable(rows) {
  const tbody = document.getElementById("market-tbody");
  if (!tbody) return;
  tbody.innerHTML = rows.map(r => {
    const roi = fmtSigned(r.roi * 100, 1);
    const pl  = fmtSigned(r.pl_units);
    return `<tr data-market="${escHtml(r.market_type)}" title="Klikk for individuelle kamper">
      <td>${escHtml(r.market_type)}</td>
      <td>${r.evaluable}</td>
      <td>${r.wins}</td>
      <td>${fmtPct(r.hit_rate)}</td>
      <td class="${roi.cls}">${roi.text}%</td>
      <td class="${pl.cls}">${pl.text}</td>
      <td>
        <button class="btn btn-outline-info btn-sm py-0 px-1 btn-seg-chart"
                data-seg-type="market" data-seg-key="${escHtml(r.market_type)}"
                data-seg-label="Market: ${escHtml(r.market_type)}"
                title="Vis P/L og Rolling ROI" aria-label="Vis graf for ${escHtml(r.market_type)}"
                style="font-size:0.75rem">
          <i class="bi bi-graph-up-arrow"></i>
        </button>
      </td>
    </tr>`;
  }).join("");
}

/**
 * Fetch per-market data and populate the table.
 *
 * @returns {Promise<void>}
 */
async function loadMarketTable() {
  try {
    marketData = await fetchJson("/api/per-market");
  } catch (err) {
    console.error("Per-market load failed:", err);
    return;
  }

  const badge = document.getElementById("mkt-badge");
  if (badge) badge.textContent = `${marketData.length} markets`;

  marketData.sort((a, b) => (b.pl_units ?? -Infinity) - (a.pl_units ?? -Infinity));
  const plThMkt = document.querySelector('#market-table th[data-col="pl_units"]');
  if (plThMkt) plThMkt.dataset.sortAsc = "false";

  renderMarketTable(marketData);
  attachSort("market-table", "market-tbody", marketData, renderMarketTable);

  const marketTbody = document.getElementById("market-tbody");
  if (marketTbody && !marketTbody.dataset.clickBound) {
    marketTbody.dataset.clickBound = "1";
    marketTbody.addEventListener("click", e => {
      if (e.target.closest(".btn-seg-chart")) return;
      const row = e.target.closest("tr[data-market]");
      if (!row) return;
      const market = row.dataset.market;
      openMatchListModal(
        `/api/per-market/matches?type=${encodeURIComponent(market)}`,
        `${market} — Alle kamper`
      );
    });
  }
}

// ── Per-league table ──────────────────────────────────────────────────────────

let leagueData = [];

/**
 * Render league rows into #league-tbody.
 *
 * @param {Array<Object>} rows
 */
function renderLeagueTable(rows) {
  const tbody = document.getElementById("league-tbody");
  if (!tbody) return;
  tbody.innerHTML = rows.map(r => {
    const roi = r.roi != null ? fmtSigned(r.roi * 100, 1) : { text: "\u2013", cls: "neutral" };
    const pl  = r.pl_units != null ? fmtSigned(r.pl_units) : { text: "\u2013", cls: "neutral" };
    return `<tr data-code="${escHtml(r.competition_code ?? '')}" title="Klikk for markedsfordeling">
      <td><strong>${escHtml(r.competition_code ?? "\u2013")}</strong></td>
      <td>${r.total ?? 0}</td>
      <td>${r.evaluable ?? 0}</td>
      <td>${r.wins ?? 0}</td>
      <td>${r.hit_rate != null ? fmtPct(r.hit_rate) : "\u2013"}</td>
      <td class="${roi.cls}">${roi.text}${r.roi != null ? "%" : ""}</td>
      <td class="${pl.cls}">${pl.text}</td>
      <td>${r.avg_goals != null ? Number(r.avg_goals).toFixed(2) : "\u2013"}</td>
      <td>
        <button class="btn btn-outline-info btn-sm py-0 px-1 btn-seg-chart"
                data-seg-type="league" data-seg-key="${escHtml(r.competition_code ?? '')}"
                data-seg-label="League: ${escHtml(r.competition_code ?? '')}"
                title="Vis P/L og Rolling ROI" aria-label="Vis graf for ${escHtml(r.competition_code ?? '')}"
                style="font-size:0.75rem">
          <i class="bi bi-graph-up-arrow"></i>
        </button>
      </td>
    </tr>`;
  }).join("");
}

/**
 * Fetch per-league data and populate the table.
 *
 * @returns {Promise<void>}
 */
async function loadLeagueTable() {
  try {
    leagueData = await fetchJson("/api/per-league");
  } catch (err) {
    console.error("Per-league load failed:", err);
    return;
  }

  const badge = document.getElementById("league-badge");
  if (badge) badge.textContent = `${leagueData.length} leagues`;

  leagueData.sort((a, b) => (b.pl_units ?? -Infinity) - (a.pl_units ?? -Infinity));
  const plThLg = document.querySelector('#league-table th[data-col="pl_units"]');
  if (plThLg) plThLg.dataset.sortAsc = "false";

  renderLeagueTable(leagueData);
  attachSort("league-table", "league-tbody", leagueData, renderLeagueTable);

  // Delegated click: open market drill-down modal for clicked league row
  const leagueTbody = document.getElementById("league-tbody");
  if (leagueTbody && !leagueTbody.dataset.clickBound) {
    leagueTbody.dataset.clickBound = "1";
    leagueTbody.addEventListener("click", e => {
      if (e.target.closest(".btn-seg-chart")) return;
      const row = e.target.closest("tr[data-code]");
      if (row) openLeagueMarketsModal(row.dataset.code);
    });
  }
}

// ── OU 2.5 analyse ────────────────────────────────────────────────────────────

let ouData = null;

/**
 * Render one OU bucket table.
 *
 * @param {string} tbodyId - id of the tbody element
 * @param {Array<Object>} rows - bucket rows from /api/ou-analysis
 * @param {string} [segType] - segment type for the chart button (e.g. "ou-edge")
 */
function renderOuTable(tbodyId, rows, segType) {
  const tbody = document.getElementById(tbodyId);
  if (!tbody) return;
  tbody.innerHTML = rows.map(r => {
    const roi = r.roi != null ? fmtSigned(r.roi * 100, 1) : { text: "\u2013", cls: "" };
    const pl  = r.pl_units != null ? fmtSigned(r.pl_units) : { text: "\u2013", cls: "" };
    const chartBtn = segType
      ? `<button class="btn btn-outline-info btn-sm py-0 px-1 btn-seg-chart"
                 data-seg-type="${escHtml(segType)}" data-seg-key="${escHtml(r.bucket)}"
                 data-seg-label="OU – ${escHtml(r.bucket)}"
                 title="Vis P/L og Rolling ROI" aria-label="Vis graf for ${escHtml(r.bucket)}"
                 style="font-size:0.75rem">
           <i class="bi bi-graph-up-arrow"></i>
         </button>`
      : "";
    return `<tr data-bucket="${escHtml(r.bucket)}" title="Klikk for individuelle kamper">
      <td><strong>${escHtml(r.bucket)}</strong></td>
      <td>${r.n}</td>
      <td>${r.n_eval}</td>
      <td>${r.wins}</td>
      <td>${r.hit_rate != null ? fmtPct(r.hit_rate) : "\u2013"}</td>
      <td class="${roi.cls}">${roi.text}${r.roi != null ? "%" : ""}</td>
      <td class="${pl.cls}">${pl.text}</td>
      <td>${r.avg_odds != null ? r.avg_odds.toFixed(2) : "\u2013"}</td>
      <td>${r.avg_edge != null ? r.avg_edge.toFixed(1) + "%" : "\u2013"}</td>
      <td>${r.avg_goals != null ? r.avg_goals.toFixed(2) : "\u2013"}</td>
      <td>${chartBtn}</td>
    </tr>`;
  }).join("");
}

/**
 * Fetch OU 2.5 analysis and populate all sub-tables.
 *
 * @returns {Promise<void>}
 */
async function loadOuAnalysis() {
  try {
    ouData = await fetchJson("/api/ou-analysis");
  } catch (err) {
    console.error("OU analysis load failed:", err);
    return;
  }

  const totalEval = (ouData.method_buckets || []).reduce((s, r) => s + (r.n_eval || 0), 0);
  const badge = document.getElementById("ou-badge");
  if (badge) badge.textContent = `${totalEval} evaluert`;

  renderOuTable("ou-tbody-edge",   ouData.edge_buckets   || [], "ou-edge");
  renderOuTable("ou-tbody-odds",   ouData.odds_buckets   || [], "ou-odds");
  renderOuTable("ou-tbody-league", ouData.league_buckets || [], "ou-league");
  renderOuTable("ou-tbody-dir",    ouData.direction_buckets || [], "ou-dir");
  renderOuTable("ou-tbody-method", ouData.method_buckets || [], "ou-method");
  renderOuTable("ou-tbody-line",   ouData.line_buckets   || [], "ou-line");

  const segTypes = ["ou-edge", "ou-odds", "ou-league", "ou-dir", "ou-method", "ou-line"];
  ["ou-table-edge", "ou-table-odds", "ou-table-league", "ou-table-dir", "ou-table-method", "ou-table-line"].forEach((tblId, i) => {
    const keys = ["edge_buckets", "odds_buckets", "league_buckets", "direction_buckets", "method_buckets", "line_buckets"];
    const tbodyIds = ["ou-tbody-edge", "ou-tbody-odds", "ou-tbody-league", "ou-tbody-dir", "ou-tbody-method", "ou-tbody-line"];
    const data = ouData[keys[i]] || [];
    attachSort(tblId, tbodyIds[i], data, rows => renderOuTable(tbodyIds[i], rows, segTypes[i]));
  });

  // Drill-down: click any OU table row to see individual matches (not the chart button)
  const dimMap = {
    "ou-tbody-edge":   "edge",
    "ou-tbody-odds":   "odds",
    "ou-tbody-league": "league",
    "ou-tbody-dir":    "direction",
    "ou-tbody-method": "method",
    "ou-tbody-line":   "line",
  };
  Object.entries(dimMap).forEach(([tbodyId, dim]) => {
    const tbody = document.getElementById(tbodyId);
    if (!tbody || tbody.dataset.ouClickBound) return;
    tbody.dataset.ouClickBound = "1";
    tbody.addEventListener("click", e => {
      if (e.target.closest(".btn-seg-chart")) return;
      const row = e.target.closest("tr[data-bucket]");
      if (!row) return;
      const bucket = row.dataset.bucket;
      openMatchListModal(
        `/api/ou-analysis/matches?dim=${encodeURIComponent(dim)}&bucket=${encodeURIComponent(bucket)}`,
        `OU — ${bucket}`
      );
    });
  });
}

// ── Upcoming matches table ────────────────────────────────────────────────────

/**
 * Safeguard against XSS: escape HTML special characters.
 *
 * @param {string} str
 * @returns {string}
 */
function escHtml(str) {
  if (str == null) return "–";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/**
 * Fetch upcoming matches and render the table.
 *
 * @param {boolean} [showHistory=false] - include last 7 days of results
 * @returns {Promise<void>}
 */
async function loadUpcoming(showHistory = false) {
  let rows;
  try {
    rows = await fetchJson("/api/upcoming" + (showHistory ? "?history=1" : ""));
  } catch (err) {
    console.error("Upcoming load failed:", err);
    return;
  }

  const badge = document.getElementById("upcoming-badge");
  if (badge) badge.textContent = `${rows.length}`;

  const tbody = document.getElementById("upcoming-tbody");
  if (!tbody) return;

  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="13" class="text-center text-secondary py-3">
      No bets in the last 7 days or next 48 hours</td></tr>`;
    return;
  }

  /**
   * Return a CS model score badge for value bet rows.
   * Score >= 5 = bet, 3-4 = watch, <3 = low priority. Only shown for CS market.
   * @param {Object} r - row from /api/upcoming
   * @returns {string} HTML badge string or empty string
   */
  function cs12TierBadge(r) {
    if (r.type !== "value_bet") return "";
    if (r.market_type !== "CS" && r.market_type !== "1X2") return "";
    if (r.model_score == null) return "";
    const score = r.model_score;
    const label = r.market_type === "1X2" ? "1X2" : "CS";
    const tag = r.model_tag ? ` [${escHtml(r.model_tag)}]` : "";
    if (score >= 5)
      return `<span class="badge bg-success ms-1" title="${label} model score ${score} – BET${tag}">⭐ ${score}</span>`;
    if (score >= 3)
      return `<span class="badge bg-warning text-dark ms-1" title="${label} model score ${score} – watch${tag}">${score}</span>`;
    if (score >= 1)
      return `<span class="badge bg-secondary ms-1" title="${label} model score ${score} – low pri${tag}">${score}</span>`;
    return `<span class="badge bg-danger ms-1" title="${label} model score ${score} – skip${tag}">${score}</span>`;
  }

  tbody.innerHTML = rows.map(r => {
    const typeBadge = r.type === "value_bet"
      ? `<span class="badge bg-warning text-dark">VB</span>`
      : `<span class="badge bg-info text-dark">F</span>`;

    const edgeFmt = fmtSigned(r.edge * 100, 1);
    const lambdas = (r.lambda_home != null && r.lambda_away != null)
      ? `${Number(r.lambda_home).toFixed(2)} / ${Number(r.lambda_away).toFixed(2)}`
      : "–";

    // NegBin advisory cell: edgeNb / k
    let edgeNbCell = `<span class="text-secondary">–</span>`;
    if (r.edge_negbin != null && r.k_negbin != null) {
      const edgeNbFmt = fmtSigned(r.edge_negbin * 100, 1);
      const kFmt = r.k_negbin >= 1e5 ? "∞" : Number(r.k_negbin).toFixed(0);
      const passes = r.edge_negbin >= 0.05 && r.k_negbin >= 10;
      const passBadge = passes
        ? ` <span class="badge bg-success" title="Passes advisory filter (edgeNb≥5% AND k≥10)">✓</span>`
        : "";
      edgeNbCell = `<span class="${edgeNbFmt.cls} font-monospace">${edgeNbFmt.text}%</span>` +
                   ` <small class="text-secondary">/ k=${kFmt}</small>${passBadge}`;
    }

    // Escape all user-sourced strings to prevent XSS
    const safeEventId   = escHtml(r.event_id);
    const safeEventName = escHtml(r.event_name);

    // Score + AET flag
    const hasResult = r.home_goals != null;
    const isAET     = hasResult && r.result_status &&
                      r.result_status.toLowerCase().includes("extra");
    const aetBadge  = isAET
      ? ` <span class="badge bg-warning text-dark" title="After extra time – OU result uses 90-min score only">AET</span>`
      : "";
    const scoreCell = hasResult
      ? `${r.home_goals} – ${r.away_goals}${aetBadge}`
      : "–";

    // Result badge  (API returns 1/0/null from SQLite, or true/false from Python)
    let resultCell;
    if (!hasResult) {
      resultCell = `<span class="text-secondary" title="Venter på resultat">⏳</span>`;
    } else if (r.won == null) {
      resultCell = `<span class="text-secondary" title="Kan ikke beregne utfall">?</span>`;
    } else if (r.won) {
      resultCell = `<span class="badge bg-success"><i class="bi bi-check-lg"></i></span>`;
    } else {
      resultCell = `<span class="badge bg-danger"><i class="bi bi-x-lg"></i></span>`;
    }

    return `<tr>
      <td>${typeBadge}${cs12TierBadge(r)}</td>
      <td class="text-nowrap">${fmtDateTime(r.start_time)}</td>
      <td>${safeEventName}</td>
      <td>
        ${escHtml(r.market_name)}
        ${r.source ? `<br><small class="text-secondary" style="font-size:0.72em">${escHtml(r.source)}</small>` : ""}
      </td>
      <td>${escHtml(r.selection_name)}</td>
      <td>${r.odds != null ? Number(r.odds).toFixed(2) : "–"}${
        r.odds_original != null && Number(r.odds_original).toFixed(2) !== Number(r.odds).toFixed(2)
          ? ` <small class="text-secondary text-decoration-line-through" title="Opprinnelig odds">${Number(r.odds_original).toFixed(2)}</small>`
          : ""
      }</td>
      <td class="${edgeFmt.cls}">${edgeFmt.text}%</td>
      <td class="text-nowrap">${edgeNbCell}</td>
      <td class="font-monospace text-nowrap">${scoreCell}</td>
      <td>${resultCell}</td>
      <td>${escHtml(r.classification) || "–"}</td>
      <td class="font-monospace">${lambdas}</td>
      <td>
        <button class="btn btn-sm btn-outline-secondary py-0 px-1 btn-odds-history"
                aria-label="Show odds history for ${safeEventName}"
                data-event-id="${escHtml(r.event_id)}"
                data-event-name="${safeEventName}"
                data-selection="${escHtml(r.selection_name)}">
          <i class="bi bi-clock-history"></i>
        </button>
      </td>
    </tr>`;
  }).join("");
}

// ── Odds history modal ────────────────────────────────────────────────────────

/**
 * Open the odds history modal for a given event.
 * Only the dataset matching defaultSelection is visible on open;
 * toggle buttons allow showing/hiding individual lines.
 *
 * @param {string} eventId
 * @param {string} eventName
 * @param {string} [defaultSelection] - selection_name to show by default
 * @returns {Promise<void>}
 */
async function openOddsModal(eventId, eventName, defaultSelection = "") {
  const nameEl = document.getElementById("odds-event-name");
  if (nameEl) nameEl.textContent = eventName;

  const togglesEl = document.getElementById("odds-toggles");
  if (togglesEl) togglesEl.innerHTML = "";

  const modalTitle = document.getElementById("oddsModalLabel");

  const ctx = document.getElementById("oddsHistoryChart")?.getContext("2d");
  if (!ctx) return;

  if (oddsHistoryChartInstance) oddsHistoryChartInstance.destroy();

  let rows;
  try {
    rows = await fetchJson(`/api/odds-history/${encodeURIComponent(eventId)}`);
  } catch (err) {
    console.error("Odds history load failed:", err);
    return;
  }

  if (!rows.length) {
    if (togglesEl) togglesEl.innerHTML = `<span class="text-secondary small">Ingen odds-historikk</span>`;
    if (window._oddsModal) window._oddsModal.show();
    return;
  }

  /**
   * Format an ISO timestamp to short local time string "dd.MM HH:mm".
   *
   * @param {string} iso
   * @returns {string}
   */
  const fmtTick = iso => {
    try {
      const d = new Date(iso);
      const dd  = String(d.getDate()).padStart(2, "0");
      const mm  = String(d.getMonth() + 1).padStart(2, "0");
      const hh  = String(d.getHours()).padStart(2, "0");
      const min = String(d.getMinutes()).padStart(2, "0");
      return `${dd}.${mm} ${hh}:${min}`;
    } catch { return iso; }
  };

  // Group by selection_name, convert timestamps to local labels
  /** @type {Map<string, Array<{x: string, y: number}>>} */
  const grouped = new Map();
  for (const row of rows) {
    const sel = row.selection_name;
    if (!grouped.has(sel)) grouped.set(sel, []);
    grouped.get(sel).push({ x: fmtTick(row.fetched_at), y: row.odds });
  }

  // Parse home/away teams from eventName (handles "X - Y", "X vs Y", "X \u2013 Y")
  const [homeTeam = "", awayTeam = ""] = eventName.split(/\s+(?:vs\.?|[-\u2013])\s+/i).map(s => s.trim());

  const GROUP_META = {
    hub:   { label: "HUB",                    color: "#ff7b72" },
    home:  { label: homeTeam || "Hjemmelag", color: "#58a6ff" },
    away:  { label: awayTeam || "Bortelag",  color: "#3fb950" },
    ou:    { label: "Over / Under",           color: "#d29922" },
    btts:  { label: "BTTS",                   color: "#bc8cff" },
    draw:  { label: "Uavgjort",               color: "#56d364" },
    other: { label: "Andre",                  color: "#8b949e" },
  };

  /**
   * Classify a selection label into a display group.
   *
   * @param {string} label
   * @returns {string}
   */
  const classifyGroup = label => {
    const l = label.toLowerCase().trim();
    const h = homeTeam.toLowerCase();
    const a = awayTeam.toLowerCase();
    // HUB: bare lagnavn (eksakt match) eller "Uavgjort" uten suffix
    if (h && l === h)                  return "hub";
    if (a && l === a)                  return "hub";
    if (l === "uavgjort")              return "hub";
    // Hjemme-relatert (lagnavn + score/mål-suffix)
    if (h && l.startsWith(h))          return "home";
    if (a && l.startsWith(a))          return "away";
    if (l.startsWith("uavgjort"))      return "draw";
    if (/^(over|under)[\s\d]/.test(l)) return "ou";
    if (l === "ja" || l === "nei")     return "btts";
    return "other";
  };

  // Default: show only the exact clicked selection; hide all others.
  // If no defaultSelection provided, show all.
  const datasetDefs = [...grouped.entries()].map(([label, points]) => {
    const group = classifyGroup(label);
    return {
      label,
      data: points,
      color: GROUP_META[group].color,
      group,
      initiallyHidden: defaultSelection ? label !== defaultSelection : false,
    };
  });

  // Update modal title to show active group
  const activeLabel = datasetDefs.find(d => !d.initiallyHidden)?.label ?? datasetDefs[0]?.label ?? "";
  if (modalTitle) {
    modalTitle.innerHTML = `<i class="bi bi-clock-history me-1"></i>Odds: <span class="text-info">${escHtml(activeLabel)}</span>`;
  }

  oddsHistoryChartInstance = new Chart(ctx, {
    type: "line",
    data: {
      datasets: datasetDefs.map(d => ({
        label: d.label,
        data: d.data,
        borderColor: d.color,
        backgroundColor: "transparent",
        borderWidth: 2,
        pointRadius: 3,
        tension: 0.1,
        hidden: d.initiallyHidden,
      })),
    },
    options: {
      animation: false,
      responsive: true,
      parsing: { xAxisKey: "x", yAxisKey: "y" },
      plugins: { legend: { display: false } },
      scales: {
        x: {
          type: "category",
          ticks: { maxTicksLimit: 10, maxRotation: 30 },
          grid: { color: "#21262d" },
        },
        y: {
          grid: { color: "#21262d" },
          title: { display: true, text: "Odds" },
        },
      },
    },
  });

  // Render per-selection toggle buttons
  if (togglesEl) {
    const indexedDefs = datasetDefs.map((d, i) => ({ ...d, chartIdx: i }));

    indexedDefs.forEach(def => {
      const { label, group, chartIdx, initiallyHidden } = def;
      const meta   = GROUP_META[group];
      const active = !initiallyHidden;

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-sm";
      btn.style.cssText = `border: 1px solid ${meta.color}; color: ${meta.color}; background: ${active ? meta.color + "33" : "transparent"}; border-radius: 4px; font-size: 0.75rem;`;
      btn.textContent = label;
      btn.setAttribute("aria-pressed", String(active));

      btn.addEventListener("click", () => {
        const nowActive = btn.getAttribute("aria-pressed") !== "true";
        oddsHistoryChartInstance.data.datasets[chartIdx].hidden = !nowActive;
        oddsHistoryChartInstance.update();
        btn.style.background = nowActive ? meta.color + "33" : "transparent";
        btn.setAttribute("aria-pressed", String(nowActive));

        const firstVisible = oddsHistoryChartInstance.data.datasets.find(s => !s.hidden);
        if (modalTitle && firstVisible) {
          modalTitle.innerHTML = `<i class="bi bi-clock-history me-1"></i>Odds: <span class="text-info">${escHtml(firstVisible.label)}</span>`;
        }
      });

      togglesEl.appendChild(btn);
    });
  }

  if (window._oddsModal) window._oddsModal.show();
}

/**
 * Open the match list drill-down modal.
 *
 * @param {string} url - API endpoint that returns match rows
 * @param {string} title - modal header text
 * @returns {Promise<void>}
 */
async function openMatchListModal(url, title) {
  const labelEl = document.getElementById("matchListLabel");
  const tbody   = document.getElementById("match-list-tbody");
  const modalEl = document.getElementById("matchListModal");
  if (!tbody || !modalEl) return;

  if (labelEl) labelEl.textContent = title;
  tbody.innerHTML = `<tr><td colspan="7" class="text-center text-secondary py-3">Laster...</td></tr>`;

  const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
  modal.show();

  let rows;
  try {
    rows = await fetchJson(url);
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="7" class="text-center text-danger py-3">Feil ved henting</td></tr>`;
    console.error("Match list load failed:", err);
    return;
  }

  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="text-center text-secondary py-3">Ingen evaluerbare bets</td></tr>`;
    return;
  }

  try {
    tbody.innerHTML = rows.map(r => {
      const edgeFmt = fmtSigned((r.edge ?? 0) * 100, 1);
      let resultCell;
      if (r.won == null) {
        resultCell = `<span class="text-secondary" title="Venter">⏳</span>`;
      } else if (r.won) {
        resultCell = `<span class="badge bg-success"><i class="bi bi-check-lg"></i></span>`;
      } else {
        resultCell = `<span class="badge bg-danger"><i class="bi bi-x-lg"></i></span>`;
      }
      return `<tr>
        <td class="text-nowrap">${fmtDateTime(r.start_time)}</td>
        <td>${escHtml(r.event_name)}</td>
        <td>${escHtml(r.selection)}</td>
        <td>${r.odds != null ? Number(r.odds).toFixed(2) : "–"}</td>
        <td class="${edgeFmt.cls}">${edgeFmt.text}%</td>
        <td class="font-monospace">${escHtml(r.score)}</td>
        <td>${resultCell}</td>
      </tr>`;
    }).join("");
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="7" class="text-center text-danger py-3">Feil ved rendering</td></tr>`;
    console.error("Match list render failed:", err);
  }
}

/**
 * Open the league markets drill-down modal for a competition code.
 *
 * @param {string} code - competition_code e.g. "PL"
 * @returns {Promise<void>}
 */
async function openLeagueMarketsModal(code) {
  const leagueName = leagueData.find(x => x.competition_code === code)?.league_name ?? code;
  document.getElementById("leagueMarketsLabel").textContent = `${leagueName} — Markedsfordeling`;

  const tbody = document.getElementById("league-markets-tbody");
  if (!tbody) return;
  tbody.innerHTML = `<tr><td colspan="6" class="text-center text-secondary py-3">Laster...</td></tr>`;
  window._leagueMarketsModal?.show();

  let rows;
  try {
    rows = await fetchJson(`/api/per-league/${encodeURIComponent(code)}/markets`);
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="6" class="text-center text-danger py-3">Feil ved henting</td></tr>`;
    console.error("League markets load failed:", err);
    return;
  }

  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="text-center text-secondary py-3">Ingen evaluerte bets</td></tr>`;
    return;
  }

  tbody.innerHTML = rows.map(r => {
    const roi = fmtSigned(r.roi * 100, 1);
    const pl  = fmtSigned(r.pl_units);
    return `<tr style="cursor:pointer" data-market="${escHtml(r.market_type)}" title="Klikk for individuelle kamper">
      <td>${escHtml(r.market_type)}</td>
      <td>${r.evaluable}</td>
      <td>${r.wins}</td>
      <td>${fmtPct(r.hit_rate)}</td>
      <td class="${roi.cls}">${roi.text}%</td>
      <td class="${pl.cls}">${pl.text}</td>
    </tr>`;
  }).join("");

  tbody.onclick = e => {
    const row = e.target.closest("tr[data-market]");
    if (!row) return;
    const market = row.dataset.market;
    openMatchListModal(
      `/api/per-league/${encodeURIComponent(code)}/markets/matches?type=${encodeURIComponent(market)}`,
      `${leagueName} — ${market}`
    );
  };
}

// ── Refresh all ───────────────────────────────────────────────────────────────

/**
 * Re-fetch all dashboard sections.
 *
 * @returns {Promise<void>}
 */
async function refreshAll() {
  const historyOn = document.getElementById("btn-toggle-history")
    ?.getAttribute("aria-pressed") === "true";
  await Promise.allSettled([
    loadAlerts(),
    loadPerformance(currentPeriod),
    loadCLV(),
    loadBankrollChart(),
    loadCalibrationChart(),
    loadMarketTable(),
    loadLeagueTable(),
    loadOuAnalysis(),
    loadUpcoming(historyOn),
  ]);
}

// ── Segment chart popup ────────────────────────────────────────────────────────

/** @type {Chart|null} */
let segCumPlChartInstance = null;

/** @type {Chart|null} */
let segRollingChartInstance = null;

/**
 * Open the segment chart popup for a market/league/OU bucket row.
 *
 * @param {string} segType - API type: "market", "league", "ou-edge", etc.
 * @param {string} key     - Bucket key value (e.g. "OU2.5", "PL", "15-20%")
 * @param {string} label   - Human-readable label for the modal title
 * @returns {Promise<void>}
 */
async function openSegmentChart(segType, key, label) {
  const modal = window._segmentChartModal;
  if (!modal) return;

  document.getElementById("segmentChartLabel").textContent = label;
  ["seg-eval", "seg-wins", "seg-hit", "seg-pl", "seg-roi"].forEach(id => setEl(id, "…"));

  modal.show();

  let data;
  try {
    data = await fetchJson(
      `/api/segment-chart?type=${encodeURIComponent(segType)}&key=${encodeURIComponent(key)}`
    );
  } catch (err) {
    console.error("Segment chart load failed:", err);
    return;
  }

  const s = data.stats;
  setEl("seg-eval", s.evaluable ?? "–");
  setEl("seg-wins", s.wins ?? "–");
  setEl("seg-hit",  s.hit_rate != null ? fmtPct(s.hit_rate) : "–");

  const pl  = s.pl_units  != null ? fmtSigned(s.pl_units)       : { text: "–", cls: "neutral" };
  const roi = s.roi       != null ? fmtSigned(s.roi * 100, 1)   : { text: "–", cls: "neutral" };
  setEl("seg-pl",  pl.text,  pl.cls);
  setEl("seg-roi", s.roi != null ? roi.text + "%" : "–", roi.cls);

  // Cumulative P/L chart
  const cumCtx = document.getElementById("segCumPlChart")?.getContext("2d");
  if (cumCtx) {
    if (segCumPlChartInstance) { segCumPlChartInstance.destroy(); segCumPlChartInstance = null; }
    const cumCard = document.getElementById("segCumPlChart")?.closest(".card-body");
    const noDataEl = cumCard?.querySelector(".seg-no-data");
    if (data.series.length) {
      if (noDataEl) noDataEl.remove();
      const colors = data.series.map(r => r.won ? "rgba(63,185,80,0.8)" : "rgba(248,81,73,0.8)");
      segCumPlChartInstance = new Chart(cumCtx, {
        type: "line",
        data: {
          labels: data.series.map(r => `#${r.bet_num} ${r.date}`),
          datasets: [
            {
              label: "Kumulativ P/L (units)",
              data: data.series.map(r => r.cumulative_pl),
              borderColor: "#58a6ff",
              backgroundColor: "rgba(88,166,255,0.08)",
              pointBackgroundColor: colors,
              pointRadius: 4,
              pointHoverRadius: 6,
              borderWidth: 2,
              fill: true,
              tension: 0.1,
            },
            {
              label: "Break-even",
              data: new Array(data.series.length).fill(0),
              borderColor: "rgba(139,148,158,0.4)",
              borderWidth: 1,
              borderDash: [4, 4],
              pointRadius: 0,
              fill: false,
            },
          ],
        },
        options: {
          animation: false,
          responsive: true,
          interaction: { mode: "index", intersect: false },
          plugins: {
            legend: { position: "top" },
            tooltip: {
              callbacks: {
                label: ctx => {
                  if (ctx.datasetIndex === 1) return null;
                  const r = data.series[ctx.dataIndex];
                  return [
                    ` P/L: ${ctx.parsed.y.toFixed(2)}u`,
                    ` ${r.event}`,
                    ` Odds: ${r.odds}  ${r.won ? "✓" : "✗"}`,
                  ];
                },
              },
            },
          },
          scales: {
            x: { ticks: { maxTicksLimit: 12, maxRotation: 0 }, grid: { color: "#21262d" } },
            y: { grid: { color: "#21262d" }, ticks: { callback: v => `${v.toFixed(1)}u` } },
          },
        },
      });
    } else {
      if (cumCard && !noDataEl) {
        const msg = document.createElement("p");
        msg.className = "text-secondary text-center seg-no-data mt-3";
        msg.textContent = "Ingen evaluerte bets for dette segmentet.";
        cumCard.appendChild(msg);
      }
    }
  }

  // Rolling ROI + hit rate chart
  const rollCtx = document.getElementById("segRollingChart")?.getContext("2d");
  if (rollCtx) {
    if (segRollingChartInstance) { segRollingChartInstance.destroy(); segRollingChartInstance = null; }
    const rollCard = document.getElementById("segRollingChart")?.closest(".card-body");
    const rollNoDataEl = rollCard?.querySelector(".seg-no-data");
    if (data.rolling.length) {
      if (rollNoDataEl) rollNoDataEl.remove();
      segRollingChartInstance = new Chart(rollCtx, {
        type: "line",
        data: {
          labels: data.rolling.map(r => `#${r.bet_num}`),
          datasets: [
            {
              label: "Rolling ROI % (20b)",
              data: data.rolling.map(r => r.rolling_roi),
              borderColor: "#58a6ff",
              backgroundColor: "transparent",
              borderWidth: 2,
              pointRadius: 2,
              tension: 0.3,
              yAxisID: "yRoi",
            },
            {
              label: "Rolling Hit % (20b)",
              data: data.rolling.map(r => r.rolling_hit),
              borderColor: "#e3b341",
              backgroundColor: "transparent",
              borderWidth: 2,
              borderDash: [5, 3],
              pointRadius: 2,
              tension: 0.3,
              yAxisID: "yHit",
            },
            {
              label: "ROI = 0",
              data: new Array(data.rolling.length).fill(0),
              borderColor: "rgba(139,148,158,0.3)",
              borderWidth: 1,
              borderDash: [3, 3],
              pointRadius: 0,
              fill: false,
              yAxisID: "yRoi",
            },
          ],
        },
        options: {
          animation: false,
          responsive: true,
          interaction: { mode: "index", intersect: false },
          plugins: { legend: { position: "top" } },
          scales: {
            x: { ticks: { maxTicksLimit: 12, maxRotation: 0 }, grid: { color: "#21262d" } },
            yRoi: {
              position: "left",
              grid: { color: "#21262d" },
              ticks: { callback: v => `${v.toFixed(0)}%` },
              title: { display: true, text: "ROI %" },
            },
            yHit: {
              position: "right",
              grid: { drawOnChartArea: false },
              ticks: { callback: v => `${v.toFixed(0)}%` },
              title: { display: true, text: "Hit %" },
              min: 0,
              max: 100,
            },
          },
        },
      });
    } else {
      if (rollCard && !rollNoDataEl) {
        const msg = document.createElement("p");
        msg.className = "text-secondary text-center seg-no-data mt-3";
        msg.textContent = "Ingen rolling data for dette segmentet.";
        rollCard.appendChild(msg);
      }
    }
  }
}

// ── Bootstrap ─────────────────────────────────────────────────────────────────

document.addEventListener("DOMContentLoaded", () => {
  // Period radio buttons
  document.querySelectorAll('input[name="period"]').forEach(radio => {
    radio.addEventListener("change", async () => {
      currentPeriod = radio.value;
      await loadPerformance(currentPeriod);
    });
  });

  // Manual refresh button
  const btnRefresh = document.getElementById("btn-refresh");
  if (btnRefresh) {
    btnRefresh.addEventListener("click", async () => {
      btnRefresh.disabled = true;
      await refreshAll();
      btnRefresh.disabled = false;
    });
  }

  // Delegated click handler for odds-history buttons in upcoming table
  const upcomingTbody = document.getElementById("upcoming-tbody");
  if (upcomingTbody) {
    upcomingTbody.addEventListener("click", e => {
      const btn = e.target.closest(".btn-odds-history");
      if (!btn) return;
      const eventId      = btn.dataset.eventId;
      const eventName    = btn.dataset.eventName;
      const selectionName = btn.dataset.selection || "";
      if (eventId) openOddsModal(eventId, eventName, selectionName);
    });
  }

  // Global delegated click handler for segment chart buttons
  document.body.addEventListener("click", e => {
    const btn = e.target.closest(".btn-seg-chart");
    if (!btn) return;
    e.stopPropagation();
    openSegmentChart(btn.dataset.segType, btn.dataset.segKey, btn.dataset.segLabel);
  });

  // History toggle for upcoming table
  const btnHistory = document.getElementById("btn-toggle-history");
  if (btnHistory) {
    btnHistory.addEventListener("click", () => {
      const active = btnHistory.getAttribute("aria-pressed") === "true";
      const newState = !active;
      btnHistory.setAttribute("aria-pressed", String(newState));
      btnHistory.classList.toggle("btn-outline-secondary", !newState);
      btnHistory.classList.toggle("btn-secondary", newState);
      loadUpcoming(newState);
    });
  }

  // Initial load
  refreshAll().catch(err => console.error("Dashboard init failed:", err));

  // Auto-refresh every 5 minutes — preserve history toggle state
  setInterval(() => {
    const historyOn = document.getElementById("btn-toggle-history")
      ?.getAttribute("aria-pressed") === "true";
    loadUpcoming(historyOn);
    loadAlerts();
    loadPerformance(currentPeriod);
    loadBankrollChart();
    loadCalibrationChart();
    loadMarketTable();
    loadLeagueTable();
    loadCLV();
  }, 5 * 60 * 1000);
});
