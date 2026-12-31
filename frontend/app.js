/* ==========================================================================
   株式通信簿 (Kabu Tsushinbo) — Interactive Frontend Controller & SVG Charts
   ========================================================================== */

(() => {
  const state = {
    marketFilter: "ALL",
    currentReport: null,
    settings: null,
    presets: [],
    watchlist: [],
    compareList: [], // up to 4 ReportCardResponse objects
    searchResults: [],
    searchFocusIdx: -1,
    searchDebounce: null,
    authRequired: false,
    firebaseAuth: null,
    firebaseSdk: null,
    firebaseUser: null,
    userProfile: null,
    allowedUsers: [],
    favFilters: {
      stage: "ALL",
      stockType: "ALL",
      sector: "ALL",
      priceBand: "ALL",
      keyword: "",
    },
    aiResults: {}, // per-symbol cache: { shikiho, news_digest, ir_summary, chart_analysis, macro_fundamental, holistic }
  };

  const $ = (id) => document.getElementById(id);

  /* ---------------- Formatting Helpers ---------------- */

  function escHtml(str) {
    if (str == null) return "";
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtPrice(val, csym, currency) {
    if (val == null || Number.isNaN(Number(val))) return "—";
    const num = Number(val);
    const digits = currency === "JPY" || currency === "IDR" || currency === "KRW" ? 0 : 2;
    return `${csym}${num.toLocaleString("ja-JP", { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
  }

  function fmtPct(val, withPlus = true) {
    if (val == null || Number.isNaN(Number(val))) return "—";
    const n = Number(val);
    const sign = withPlus && n > 0 ? "+" : "";
    return `${sign}${n.toFixed(1)}%`;
  }

  function fmtLargeVal(val, currency, csym) {
    if (val == null) return "—";
    const abs = Math.abs(val);
    const sign = val < 0 ? "-" : "";
    if (currency === "JPY") {
      if (abs >= 1e12) return `${sign}${csym}${(abs / 1e12).toFixed(2)}兆`;
      if (abs >= 1e8) return `${sign}${csym}${(abs / 1e8).toFixed(0)}億`;
      return `${sign}${csym}${abs.toLocaleString("ja-JP")}`;
    }
    if (abs >= 1e12) return `${sign}${csym}${(abs / 1e12).toFixed(2)}T`;
    if (abs >= 1e9) return `${sign}${csym}${(abs / 1e9).toFixed(1)}B`;
    if (abs >= 1e6) return `${sign}${csym}${(abs / 1e6).toFixed(0)}M`;
    return `${sign}${csym}${abs.toLocaleString("en-US")}`;
  }

  function starsHtml(rating5) {
    const n = Math.max(1, Math.min(5, Number(rating5 || 3)));
    return "★".repeat(n) + "☆".repeat(5 - n);
  }

  function showStatus(msg, type = "success", autoHideMs = 4500) {
    const el = $("status-banner");
    el.className = `status-banner ${type}`;
    el.innerHTML = `<span>${escHtml(msg)}</span><button class="btn-ghost" type="button" id="close-banner-btn" style="padding:2px 6px;">✕</button>`;
    el.classList.remove("hidden");
    $("close-banner-btn")?.addEventListener("click", () => el.classList.add("hidden"));
    if (autoHideMs > 0) {
      clearTimeout(el._timer);
      el._timer = setTimeout(() => el.classList.add("hidden"), autoHideMs);
    }
  }

  /* ---------------- API Client ---------------- */

  async function apiJson(url, options = {}) {
    const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
    if (state.authRequired && state.firebaseUser) {
      const token = await state.firebaseUser.getIdToken();
      headers["Authorization"] = `Bearer ${token}`;
    }
    const res = await fetch(url, {
      ...options,
      headers,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      if (res.status === 401 && state.authRequired) {
        showAuthPanel("login");
      }
      throw new Error(data.detail || `APIエラー (${res.status})`);
    }
    return data;
  }

  /* ---------------- View & Theme Switching ---------------- */

  function switchView(viewName) {
    document.querySelectorAll(".nav-tab").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.view === viewName);
    });
    document.querySelectorAll(".view-pane").forEach((pane) => {
      const active = pane.id === `view-${viewName}`;
      pane.classList.toggle("active", active);
      pane.classList.toggle("hidden", !active);
    });
    if (viewName === "market") loadMarketOverview();
    if (viewName === "scanner") renderWatchlistBar();
    if (viewName === "compare") renderCompareView();
  }

  function applyTheme(theme) {
    const t = theme === "night" ? "night" : "editorial";
    document.documentElement.setAttribute("data-theme", t);
    $("theme-icon").textContent = t === "night" ? "☀" : "☾";
    localStorage.setItem("kabu_theme", t);
  }

  /* ---------------- Search & Autocomplete ---------------- */

  async function fetchSearchSuggestions(query) {
    try {
      const q = encodeURIComponent(query || "");
      const m = encodeURIComponent(state.marketFilter);
      const list = await apiJson(`/api/search?q=${q}&market=${m}&limit=10`);
      state.searchResults = list;
      state.searchFocusIdx = -1;
      renderSearchDropdown();
    } catch (_) {
      // ignore transient autocomplete error
    }
  }

  function renderSearchDropdown() {
    const dd = $("search-dropdown");
    if (!state.searchResults.length) {
      dd.classList.add("hidden");
      return;
    }
    dd.innerHTML = state.searchResults
      .map((item, idx) => {
        const focused = idx === state.searchFocusIdx ? "focused" : "";
        return `
          <div class="search-option ${focused}" role="option" data-idx="${idx}" data-symbol="${escHtml(item.symbol)}">
            <div class="search-opt-left">
              <span>${escHtml(item.flag)}</span>
              <span class="search-opt-sym">${escHtml(item.symbol)}</span>
              <div>
                <div class="search-opt-name">${escHtml(item.name)}</div>
                ${item.name_en && item.name_en !== item.name ? `<div class="search-opt-sub">${escHtml(item.name_en)}</div>` : ""}
              </div>
            </div>
            <span class="search-opt-tag">${escHtml(item.rakuten_category)}${item.sector ? ` · ${escHtml(item.sector)}` : ""}</span>
          </div>
        `;
      })
      .join("");
    dd.classList.remove("hidden");

    dd.querySelectorAll(".search-option").forEach((el) => {
      el.addEventListener("mousedown", (e) => {
        e.preventDefault();
        const sym = el.dataset.symbol;
        $("stock-search-input").value = sym;
        dd.classList.add("hidden");
        loadStockReport(sym);
      });
    });
  }

  /* ---------------- Load Report Card ---------------- */

  async function loadStockReport(query, forceRefresh = false) {
    const q = (query || "").trim();
    if (!q) return;
    switchView("report");
    $("search-dropdown").classList.add("hidden");
    $("report-empty").classList.add("hidden");
    $("report-content").classList.add("hidden");
    $("report-loading").classList.remove("hidden");
    $("loading-title").textContent = `「${q}」の株式情報・財務諸表・過去3年月次データを分析中...`;
    $("stock-search-submit").disabled = true;

    try {
      const url = `/api/report/${encodeURIComponent(q)}?market=${encodeURIComponent(state.marketFilter)}&refresh=${forceRefresh ? "true" : "false"}`;
      const report = await apiJson(url);
      state.currentReport = report;
      $("stock-search-input").value = report.symbol;
      renderReportCard(report);
      $("report-content").classList.remove("hidden");
      window.scrollTo({ top: 0, behavior: "smooth" });
    } catch (err) {
      showStatus(err.message || "銘柄の分析に失敗しました", "error", 7000);
      if (state.currentReport) {
        $("report-content").classList.remove("hidden");
      } else {
        $("report-empty").classList.remove("hidden");
      }
    } finally {
      $("report-loading").classList.add("hidden");
      $("stock-search-submit").disabled = false;
    }
  }

  /* ---------------- SVG Chart Builders ---------------- */

  function buildRadarSvg(pillars) {
    const cx = 180;
    const cy = 122;
    const rMax = 72;
    // Order: top=業績, right=財務, bottom=株価指標, left=開示・ニュース
    const angles = [-Math.PI / 2, 0, Math.PI / 2, Math.PI];
    const shortLabels = ["① 業績", "② 財務", "③ 株価指標", "④ 開示変化"];

    const pt = (angle, ratio) => [cx + Math.cos(angle) * rMax * ratio, cy + Math.sin(angle) * rMax * ratio];

    const rings = [0.25, 0.5, 0.75, 1.0]
      .map((lvl) => {
        const coords = angles.map((a) => pt(a, lvl).map((n) => n.toFixed(1)).join(",")).join(" ");
        return `<polygon points="${coords}" fill="none" stroke="var(--border-strong)" stroke-width="${lvl === 1 ? 1.2 : 0.8}" stroke-dasharray="${lvl < 1 ? "3,3" : ""}" />`;
      })
      .join("");

    const axes = angles
      .map((a) => {
        const [x, y] = pt(a, 1.0);
        return `<line x1="${cx}" y1="${cy}" x2="${x.toFixed(1)}" y2="${y.toFixed(1)}" stroke="var(--border-strong)" stroke-width="0.9" />`;
      })
      .join("");

    const dataPts = pillars.map((p, idx) => pt(angles[idx], Math.max(0.08, p.score / 100)));
    const polyPoints = dataPts.map((p) => p.map((n) => n.toFixed(1)).join(",")).join(" ");

    const dots = dataPts
      .map(
        ([x, y], idx) =>
          `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="4.5" fill="var(--accent-indigo)" stroke="var(--bg-surface)" stroke-width="1.5"><title>${shortLabels[idx]}: ${pillars[idx].score}点 (${pillars[idx].grade})</title></circle>`
      )
      .join("");

    const labelOffsets = [
      [cx, cy - rMax - 14, "middle"],
      [cx + rMax + 12, cy + 4, "start"],
      [cx, cy + rMax + 22, "middle"],
      [cx - rMax - 12, cy + 4, "end"],
    ];

    const labels = pillars
      .map((p, idx) => {
        const [lx, ly, anchor] = labelOffsets[idx];
        return `<text x="${lx}" y="${ly}" text-anchor="${anchor}" fill="var(--ink)" font-size="11.5" font-weight="700">${shortLabels[idx]} <tspan fill="var(--accent-indigo)" font-family="var(--font-mono)">${Math.round(p.score)}</tspan></text>`;
      })
      .join("");

    return `
      <svg viewBox="0 0 360 246" width="100%" style="max-width:340px;height:auto;" role="img" aria-label="4軸通信簿レーダーチャート">
        ${rings}
        ${axes}
        <polygon points="${polyPoints}" fill="var(--accent-indigo)" fill-opacity="0.18" stroke="var(--accent-indigo)" stroke-width="2.2" />
        ${dots}
        ${labels}
      </svg>
    `;
  }

  function buildPriceZoneSvg(val) {
    const z = val.price_zones || {};
    const cur = val.current_price;
    const nums = [cur, z.strong_buy, z.target_buy, z.fair_value, z.sell_target, z.low_52w, z.high_52w].filter(
      (n) => typeof n === "number" && n > 0
    );
    if (nums.length < 2) return "";
    const minP = Math.min(...nums) * 0.94;
    const maxP = Math.max(...nums) * 1.06;
    const span = Math.max(maxP - minP, 1e-6);
    const W = 760;
    const padL = 24;
    const padR = 24;
    const usable = W - padL - padR;
    const xOf = (p) => padL + ((p - minP) / span) * usable;

    const sbX = z.strong_buy ? xOf(z.strong_buy) : padL;
    const tbX = z.target_buy ? xOf(z.target_buy) : sbX;
    const fvX = z.fair_value ? xOf(z.fair_value) : tbX;
    const stX = z.sell_target ? xOf(z.sell_target) : W - padR;
    const curX = xOf(cur);

    const markers = [
      { label: "強気買い", val: z.strong_buy, color: "#157a4c", yOff: 68 },
      { label: "買い目安", val: z.target_buy, color: "#2b9360", yOff: 84 },
      { label: "適正株価", val: z.fair_value, color: "#1d4e89", yOff: 68 },
      { label: "利確警戒", val: z.sell_target, color: "#c2362b", yOff: 84 },
    ]
      .filter((m) => m.val != null)
      .map((m) => {
        const mx = xOf(m.val);
        return `
          <line x1="${mx.toFixed(1)}" y1="36" x2="${mx.toFixed(1)}" y2="56" stroke="${m.color}" stroke-width="2" />
          <text x="${mx.toFixed(1)}" y="${m.yOff}" text-anchor="middle" fill="${m.color}" font-size="10.5" font-weight="700">${m.label} ${fmtPrice(m.val, val.currency_symbol, val.currency)}</text>
        `;
      })
      .join("");

    return `
      <svg viewBox="0 0 ${W} 96" width="100%" style="height:auto;display:block;" role="img" aria-label="適正株価と現在価格の位置ゲージ">
        <!-- Base Track -->
        <rect x="${padL}" y="40" width="${usable}" height="12" rx="6" fill="var(--border)" />
        <!-- Strong Buy Zone -->
        <rect x="${padL}" y="40" width="${Math.max(0, sbX - padL).toFixed(1)}" height="12" rx="6" fill="#157a4c" opacity="0.85" />
        <!-- Buy Zone -->
        <rect x="${sbX.toFixed(1)}" y="40" width="${Math.max(0, tbX - sbX).toFixed(1)}" height="12" fill="#32a86f" opacity="0.72" />
        <!-- Fair Zone -->
        <rect x="${tbX.toFixed(1)}" y="40" width="${Math.max(0, fvX - tbX).toFixed(1)}" height="12" fill="#e6a23c" opacity="0.58" />
        <!-- High / Overvalued Zone -->
        <rect x="${fvX.toFixed(1)}" y="40" width="${Math.max(0, W - padR - fvX).toFixed(1)}" height="12" rx="6" fill="#c2362b" opacity="0.5" />
        ${markers}
        <!-- Current Price Marker -->
        <polygon points="${curX.toFixed(1)},36 ${(curX - 7).toFixed(1)},24 ${(curX + 7).toFixed(1)},24" fill="var(--ink)" />
        <rect x="${Math.max(padL, Math.min(W - padR - 116, curX - 58)).toFixed(1)}" y="3" width="116" height="20" rx="4" fill="var(--ink)" />
        <text x="${Math.max(padL + 58, Math.min(W - padR - 58, curX)).toFixed(1)}" y="17" text-anchor="middle" fill="var(--bg-surface)" font-size="11" font-weight="700" font-family="var(--font-mono)">現在 ${fmtPrice(cur, val.currency_symbol, val.currency)}</text>
      </svg>
    `;
  }

  function buildSeasonalityOverlaySvg(season) {
    const stats = season.monthly_stats || [];
    const years = season.analyzed_years || [];
    if (!stats.length || !years.length) return "";

    const matchedSet = new Set(season.best_pair ? [season.best_pair.year_a, season.best_pair.year_b] : []);
    const buyMonths = new Set(season.recommended_buy_months || []);
    const sellMonths = new Set(season.recommended_sell_months || []);

    const allVals = [];
    stats.forEach((ms) => {
      years.forEach((yr) => {
        const v = ms.yearly_levels?.[String(yr)];
        if (typeof v === "number") allVals.push(v);
      });
    });
    if (!allVals.length) return "";

    const minV = Math.min(92, Math.min(...allVals) - 2);
    const maxV = Math.max(108, Math.max(...allVals) + 2);
    const span = Math.max(maxV - minV, 1);

    const W = 760;
    const H = 230;
    const padL = 44;
    const padR = 20;
    const padT = 18;
    const padB = 34;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const xOf = (m) => padL + ((m - 1) / 11) * plotW;
    const yOf = (v) => padT + ((maxV - v) / span) * plotH;
    const colW = plotW / 11;

    // Shaded buy/sell month bands
    const bands = stats
      .map((ms) => {
        const cx = xOf(ms.month);
        const bx = Math.max(padL, cx - colW * 0.42);
        const bw = Math.min(W - padR - bx, colW * 0.84);
        if (buyMonths.has(ms.month)) {
          return `<rect x="${bx.toFixed(1)}" y="${padT}" width="${bw.toFixed(1)}" height="${plotH}" fill="#157a4c" opacity="0.14" rx="4" />`;
        }
        if (sellMonths.has(ms.month)) {
          return `<rect x="${bx.toFixed(1)}" y="${padT}" width="${bw.toFixed(1)}" height="${plotH}" fill="#b4690e" opacity="0.11" rx="4" />`;
        }
        return "";
      })
      .join("");

    // Horizontal baseline at 100 (annual average)
    const y100 = yOf(100);
    const grid = `
      <line x1="${padL}" y1="${y100.toFixed(1)}" x2="${W - padR}" y2="${y100.toFixed(1)}" stroke="var(--border-strong)" stroke-width="1" stroke-dasharray="4,4" />
      <text x="${padL - 6}" y="${(y100 + 4).toFixed(1)}" text-anchor="end" fill="var(--ink-muted)" font-size="10" font-family="var(--font-mono)">100</text>
      <text x="${padL - 6}" y="${padT + 8}" text-anchor="end" fill="var(--ink-muted)" font-size="10" font-family="var(--font-mono)">${Math.round(maxV)}</text>
      <text x="${padL - 6}" y="${H - padB}" text-anchor="end" fill="var(--ink-muted)" font-size="10" font-family="var(--font-mono)">${Math.round(minV)}</text>
    `;

    const palette = ["#1d4e89", "#c2362b", "#157a4c"];
    const lines = years
      .map((yr, idx) => {
        const isMatched = matchedSet.has(yr);
        const color = palette[idx % palette.length];
        const pts = [];
        stats.forEach((ms) => {
          const v = ms.yearly_levels?.[String(yr)];
          if (typeof v === "number") {
            pts.push([xOf(ms.month), yOf(v), ms.month, v, ms.yearly_returns?.[String(yr)]]);
          }
        });
        if (pts.length < 2) return "";
        const d = pts.map((p, i) => `${i === 0 ? "M" : "L"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
        const circles = pts
          .map(
            (p) =>
              `<circle cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="${isMatched ? 3.8 : 2.6}" fill="${color}" opacity="${isMatched ? 1 : 0.6}"><title>${yr}年${p[2]}月: 季節指数 ${p[3].toFixed(1)} (月次騰落 ${p[4] != null ? fmtPct(p[4]) : "—"})</title></circle>`
          )
          .join("");
        return `
          <path d="${d}" fill="none" stroke="${color}" stroke-width="${isMatched ? 2.6 : 1.5}" stroke-dasharray="${isMatched ? "" : "5,4"}" opacity="${isMatched ? 0.95 : 0.55}" />
          ${circles}
        `;
      })
      .join("");

    const xLabels = stats
      .map((ms) => {
        const x = xOf(ms.month);
        const isBuy = buyMonths.has(ms.month);
        const isSell = sellMonths.has(ms.month);
        const fill = isBuy ? "var(--accent-jade)" : isSell ? "var(--accent-amber)" : "var(--ink-secondary)";
        return `<text x="${x.toFixed(1)}" y="${H - 12}" text-anchor="middle" fill="${fill}" font-size="11" font-weight="${isBuy || isSell ? 700 : 500}">${ms.month}月</text>`;
      })
      .join("");

    const legend = years
      .map((yr, idx) => {
        const color = palette[idx % palette.length];
        const isMatched = matchedSet.has(yr);
        return `<span class="legend-item"><span class="legend-swatch" style="background:${color};${isMatched ? "" : "opacity:0.5;border-top:2px dashed " + color}"></span>${yr}年${isMatched && season.has_2yr_pattern ? "（類似ペア）" : ""}</span>`;
      })
      .join("");

    return `
      <div class="chart-legend">
        ${legend}
        ${season.has_2yr_pattern ? `<span class="legend-item"><span class="legend-swatch" style="background:#157a4c;height:10px;opacity:0.35;"></span>買い時予測月</span>` : ""}
        ${season.has_2yr_pattern ? `<span class="legend-item"><span class="legend-swatch" style="background:#b4690e;height:10px;opacity:0.3;"></span>利確目安月</span>` : ""}
      </div>
      <svg viewBox="0 0 ${W} ${H}" width="100%" style="height:auto;display:block;" role="img" aria-label="過去3年間の月次季節カーブ重ね合わせチャート">
        ${bands}
        ${grid}
        ${lines}
        ${xLabels}
      </svg>
    `;
  }

  function buildPriceHistorySvg(report) {
    const pts = report.price_history_3y || [];
    if (pts.length < 3) return "";
    const val = report.valuation;
    const closes = pts.map((p) => p.close);
    const refNums = [...closes];
    if (val.fair_value) refNums.push(val.fair_value);
    if (val.target_buy_price) refNums.push(val.target_buy_price);

    const minP = Math.min(...refNums) * 0.94;
    const maxP = Math.max(...refNums) * 1.05;
    const span = Math.max(maxP - minP, 1e-6);

    const W = 780;
    const H = 220;
    const padL = 66;
    const padR = 158;
    const padT = 18;
    const padB = 30;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const xOf = (i) => padL + (i / (pts.length - 1)) * plotW;
    const yOf = (v) => padT + ((maxP - v) / span) * plotH;

    const pathD = pts.map((p, i) => `${i === 0 ? "M" : "L"}${xOf(i).toFixed(1)},${yOf(p.close).toFixed(1)}`).join(" ");
    const areaD = `${pathD} L${xOf(pts.length - 1).toFixed(1)},${H - padB} L${padL},${H - padB} Z`;

    const refLine = (price, label, color, yShift = 0) => {
      if (!price || price < minP || price > maxP) return "";
      const y = yOf(price);
      const labelY = Math.max(padT + 10, Math.min(H - padB - 4, y + yShift));
      return `
        <line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" stroke="${color}" stroke-width="1.4" stroke-dasharray="5,4" />
        <rect x="${W - padR + 6}" y="${(labelY - 10).toFixed(1)}" width="${padR - 10}" height="20" rx="4" fill="var(--bg-surface)" stroke="${color}" stroke-width="1" />
        <text x="${W - padR + 12}" y="${(labelY + 3.5).toFixed(1)}" text-anchor="start" fill="${color}" font-size="10" font-weight="700">${label} ${fmtPrice(price, report.currency_symbol, report.currency)}</text>
      `;
    };

    // Prevent vertical overlap if fair_value and target_buy_price are close
    let buyShift = 0;
    if (val.fair_value && val.target_buy_price) {
      const diffY = Math.abs(yOf(val.target_buy_price) - yOf(val.fair_value));
      if (diffY < 22) buyShift = 18;
    }

    const tickIdxs = [0, Math.floor(pts.length / 3), Math.floor((pts.length * 2) / 3), pts.length - 1];
    const xTicks = tickIdxs
      .map((i) => `<text x="${xOf(i).toFixed(1)}" y="${H - 10}" text-anchor="middle" fill="var(--ink-muted)" font-size="10.5" font-family="var(--font-mono)">${pts[i].date.slice(0, 7)}</text>`)
      .join("");

    const yTicks = [maxP, (maxP + minP) / 2, minP]
      .map(
        (v) =>
          `<text x="${padL - 8}" y="${(yOf(v) + 4).toFixed(1)}" text-anchor="end" fill="var(--ink-muted)" font-size="10" font-family="var(--font-mono)">${fmtPrice(v, report.currency_symbol, report.currency)}</text>`
      )
      .join("");

    return `
      <svg viewBox="0 0 ${W} ${H}" width="100%" style="height:auto;display:block;" role="img" aria-label="過去3年間の月次株価推移と適正買値ライン">
        <defs>
          <linearGradient id="priceAreaGrad" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="var(--accent-indigo)" stop-opacity="0.22" />
            <stop offset="100%" stop-color="var(--accent-indigo)" stop-opacity="0.01" />
          </linearGradient>
        </defs>
        ${yTicks}
        <path d="${areaD}" fill="url(#priceAreaGrad)" />
        <path d="${pathD}" fill="none" stroke="var(--accent-indigo)" stroke-width="2.2" />
        ${refLine(val.fair_value, "適正", "#1d4e89", 0)}
        ${refLine(val.target_buy_price, "買目安", "#157a4c", buyShift)}
        ${xTicks}
      </svg>
    `;
  }

  function buildAnnualTrendsSvg(trends, currency, csym) {
    const valid = (trends || []).filter((t) => t.revenue != null || t.operating_income != null);
    if (valid.length < 2) return "";
    const maxRev = Math.max(...valid.map((t) => Math.max(t.revenue || 0, t.operating_income || 0)), 1);
    const W = 480;
    const H = 135;
    const padB = 24;
    const padT = 18;
    const plotH = H - padB - padT;
    const groupW = (W - 30) / valid.length;

    const bars = valid
      .map((t, i) => {
        const gx = 15 + i * groupW;
        const bw = Math.min(28, groupW * 0.34);
        const revH = Math.max(2, ((Math.max(0, t.revenue || 0)) / maxRev) * plotH);
        const opH = Math.max(2, ((Math.max(0, t.operating_income || 0)) / maxRev) * plotH);
        const yRev = padT + plotH - revH;
        const yOp = padT + plotH - opH;
        const xRev = gx + groupW * 0.5 - bw - 2;
        const xOp = gx + groupW * 0.5 + 2;
        return `
          <rect x="${xRev.toFixed(1)}" y="${yRev.toFixed(1)}" width="${bw.toFixed(1)}" height="${revH.toFixed(1)}" rx="3" fill="var(--accent-indigo)" opacity="0.78"><title>${t.year}年 売上高: ${fmtLargeVal(t.revenue, currency, csym)}</title></rect>
          <rect x="${xOp.toFixed(1)}" y="${yOp.toFixed(1)}" width="${bw.toFixed(1)}" height="${opH.toFixed(1)}" rx="3" fill="var(--accent-jade)" opacity="0.88"><title>${t.year}年 営業利益: ${fmtLargeVal(t.operating_income, currency, csym)}${t.operating_margin_pct != null ? ` (${t.operating_margin_pct}%)` : ""}</title></rect>
          <text x="${(gx + groupW * 0.5).toFixed(1)}" y="${H - 6}" text-anchor="middle" fill="var(--ink-secondary)" font-size="11" font-family="var(--font-mono)">${escHtml(t.year)}</text>
        `;
      })
      .join("");

    return `
      <div style="margin-top:8px;">
        <div class="chart-legend" style="margin-bottom:4px;">
          <span class="legend-item"><span class="legend-swatch" style="background:var(--accent-indigo);height:8px;"></span>売上高</span>
          <span class="legend-item"><span class="legend-swatch" style="background:var(--accent-jade);height:8px;"></span>営業利益</span>
        </div>
        <svg viewBox="0 0 ${W} ${H}" width="100%" style="height:auto;display:block;background:var(--bg-muted);border-radius:6px;border:1px solid var(--border);">${bars}</svg>
      </div>
    `;
  }

  /* ---------------- Render Full Stock Report Card ---------------- */

  function renderReportCard(r) {
    const wlItem = state.watchlist.find((w) => w.symbol.toUpperCase() === r.symbol.toUpperCase()) || null;
    const inWatchlist = Boolean(wlItem);
    const isFav = Boolean(wlItem && wlItem.favorite);
    const curStage = (wlItem && wlItem.stage) || "candidate";
    const curMemo = (wlItem && wlItem.memo) || "";
    const curTags = (wlItem && Array.isArray(wlItem.tags) ? wlItem.tags.join(", ") : "");
    const prevSnap = (wlItem && wlItem.last_snapshot) || null;
    const inCompare = state.compareList.some((c) => c.symbol.toUpperCase() === r.symbol.toUpperCase());
    const chgClass = r.change_pct == null ? "" : r.change_pct >= 0 ? "up" : "down";
    const v = r.valuation;
    const s = r.seasonality;
    const ta = r.turnaround_analysis || {};
    const sh = r.shikiho_sheet || {};

    const categoryLabels = {
      disclosure: "適時・法定開示",
      earnings: "決算・業績",
      dividend: "配当・還元",
      catalyst: "材料・変化",
      news: "ニュース",
    };
    const sentLabels = { positive: "好材料", negative: "懸念", neutral: "中立" };

    const snapDiffHtml = (() => {
      if (!prevSnap || !prevSnap.checked_at) return "";
      const prevPrice = Number(prevSnap.price);
      const priceDiffPct = prevPrice > 0 ? ((r.current_price - prevPrice) / prevPrice) * 100 : null;
      const scoreDiff = prevSnap.overall_score != null ? Number((r.overall_score - Number(prevSnap.overall_score)).toFixed(1)) : null;
      const taDiff = prevSnap.turnaround_score != null && ta.score != null ? Number((ta.score - Number(prevSnap.turnaround_score)).toFixed(1)) : null;
      return `
        <div class="snapshot-diff-banner">
          <div class="snap-diff-head">
            <strong>📊 前回チェック時（${escHtml(prevSnap.checked_at)}）からの変化トラッカー</strong>
            <span class="snap-diff-sub">継続観察で企業の変化を自動比較</span>
          </div>
          <div class="snap-diff-metrics">
            <span>株価: ${fmtPrice(prevPrice, r.currency_symbol, r.currency)} → <strong>${fmtPrice(r.current_price, r.currency_symbol, r.currency)}</strong> ${priceDiffPct != null ? `<em class="${priceDiffPct >= 0 ? "up" : "down"}">(${fmtPct(priceDiffPct)})</em>` : ""}</span>
            <span>総合点: ${prevSnap.overall_grade || ""} ${prevSnap.overall_score ?? "—"}点 → <strong>${escHtml(r.overall_grade)} ${r.overall_score.toFixed(1)}点</strong> ${scoreDiff != null ? `<em class="${scoreDiff >= 0 ? "up" : "down"}">(${scoreDiff >= 0 ? "+" : ""}${scoreDiff}pt)</em>` : ""}</span>
            ${taDiff != null ? `<span>変化点: ${prevSnap.turnaround_score}点 → <strong>${ta.score}点</strong> <em class="${taDiff >= 0 ? "up" : "down"}">(${taDiff >= 0 ? "+" : ""}${taDiff}pt)</em></span>` : ""}
          </div>
        </div>
      `;
    })();

    $("report-content").innerHTML = `
      <!-- A. Masthead & Overall Report Card -->
      <section class="panel-card report-masthead">
        <div class="company-head-row">
          <div>
            <div class="company-badges">
              <span class="badge-market">${escHtml(r.flag)} ${escHtml(r.stock_type || r.rakuten_category)}</span>
              <span class="badge-ticker">${escHtml(r.symbol)}</span>
              ${r.sector ? `<span class="badge-sector">${escHtml(r.sector)}${r.industry ? ` · ${escHtml(r.industry)}` : ""}</span>` : ""}
              ${ta.level && ta.level !== "none" ? `<span class="badge-turnaround ta-${escHtml(ta.level)}">${escHtml(ta.label)} (${ta.score}点)</span>` : ""}
            </div>
            <h2 class="company-name-main">${escHtml(r.name)}</h2>
            ${r.name_en && r.name_en !== r.name ? `<div class="company-name-sub">${escHtml(r.name_en)}</div>` : ""}
          </div>
          <div class="price-block">
            <div class="price-current">${fmtPrice(r.current_price, r.currency_symbol, r.currency)}</div>
            <div class="price-change ${chgClass}">${r.change_pct != null ? `前日比 ${fmtPct(r.change_pct)}` : ""}</div>
            <div class="price-meta">時価総額 ${escHtml(r.market_cap_formatted)} · 通貨 ${escHtml(r.currency)}</div>
          </div>
        </div>

        <div class="company-toolbar">
          <div class="data-sources-tags">
            <span>情報ソース:</span>
            ${r.data_sources_used.map((src) => `<span class="source-pill">${escHtml(src)}</span>`).join("")}
            <span class="mono">(${escHtml(r.generated_at)})</span>
          </div>
          <div class="panel-actions">
            <button id="btn-toggle-favorite" class="btn-outline ${isFav ? "active-fav" : ""}" type="button" title="お気に入り（★）切替">
              ${isFav ? "★ お気に入り済" : "☆ お気に入り"}
            </button>
            <button id="btn-toggle-watchlist" class="btn-outline ${inWatchlist ? "active-toggle" : ""}" type="button">
              ${inWatchlist ? "✓ 管理リスト済" : "＋ リスト追加"}
            </button>
            <button id="btn-toggle-compare" class="btn-outline ${inCompare ? "active-toggle" : ""}" type="button">
              ${inCompare ? "✓ 比較に追加済" : "＋ 比較に追加"}
            </button>
            <button id="btn-refresh-report" class="btn-outline" type="button">↻ 最新取得</button>
            <button id="btn-export-md" class="btn-outline" type="button">↓ MD保存</button>
            <button id="btn-print-report" class="btn-outline" type="button">⎙ 印刷/PDF</button>
          </div>
        </div>

        ${(() => {
          const rec = r.recommended_preset || {};
          if (!rec.id) return "";
          const curPreset = state.settings?.preset || "balanced";
          const isMatch = curPreset === rec.id;
          return `
            <div class="rec-preset-banner ${isMatch ? "is-matched" : ""}">
              <div class="rec-preset-main">
                <span class="rec-preset-pill">${isMatch ? "✓ 最適な見方を適用中" : "💡 この銘柄のおすすめの見方"}</span>
                <strong>${escHtml(rec.name || rec.short_name)}</strong>
                <span class="rec-preset-type">（企業タイプ: ${escHtml(rec.company_type || "")}）</span>
                <div class="rec-preset-reason">${escHtml(rec.reason || "")}</div>
              </div>
              ${
                isMatch
                  ? ""
                  : `<button id="btn-apply-rec-preset" data-rec-preset="${escHtml(rec.id)}" class="btn-mini btn-rec-switch" type="button">▶ ${escHtml(rec.short_name || rec.name)}で見直す</button>`
              }
            </div>
          `;
        })()}

        ${snapDiffHtml}

        <!-- Sticky Note / Funnel Stage / Snapshot Save Bar -->
        <div class="funnel-memo-bar">
          <div class="fm-group">
            <label for="report-stage-select">観察段階</label>
            <select id="report-stage-select" class="select-compact">
              <option value="candidate" ${curStage === "candidate" ? "selected" : ""}>① 候補（100枠）</option>
              <option value="researching" ${curStage === "researching" ? "selected" : ""}>② 深掘り中</option>
              <option value="shortlist" ${curStage === "shortlist" ? "selected" : ""}>③ 厳選（30枠）</option>
              <option value="holding" ${curStage === "holding" ? "selected" : ""}>④ 監視・保有</option>
            </select>
          </div>
          <div class="fm-group fm-grow">
            <label for="report-memo-input">付箋メモ（気づき・次回決算ポイント）</label>
            <input type="text" id="report-memo-input" class="input-compact" value="${escHtml(curMemo)}" placeholder="例: 事業売却で黒字転換、次回Q3決算を確認..." maxlength="240" />
          </div>
          <div class="fm-group">
            <label for="report-tags-input">タグ（カンマ区切り）</label>
            <input type="text" id="report-tags-input" class="input-compact" value="${escHtml(curTags)}" placeholder="例: 黒字転換, AI, 低位株" style="width:160px;" />
          </div>
          <button id="btn-save-memo-snap" class="btn-mini btn-save-snap" type="button">💾 メモ＆今回値を記録</button>
        </div>

        ${(() => {
          const ohlc = r.latest_ohlc || {};
          const bench = r.benchmark_comparison || {};
          const jpx = r.jpx_context || {};
          const earn = jpx.earnings_schedule;
          const items = [];
          if (ohlc.open != null) {
            items.push(`<span class="ohlc-item"><span>四本値(${escHtml(ohlc.date || "直近")})</span> 始 <strong>${fmtPrice(ohlc.open, r.currency_symbol, r.currency)}</strong> / 高 <strong>${fmtPrice(ohlc.high, r.currency_symbol, r.currency)}</strong> / 安 <strong>${fmtPrice(ohlc.low, r.currency_symbol, r.currency)}</strong> / 終 <strong>${fmtPrice(ohlc.close, r.currency_symbol, r.currency)}</strong>${ohlc.volume != null ? ` · 出来高 <strong>${Number(ohlc.volume).toLocaleString("ja-JP")}</strong>` : ""}</span>`);
          }
          if (bench.stock_return_1y_pct != null) {
            const alphaCls = (bench.alpha_1y_pct || 0) >= 0 ? "color:var(--accent-jade)" : "color:var(--accent-vermilion)";
            items.push(`<span class="ohlc-item"><span>1年騰落</span> <strong>${fmtPct(bench.stock_return_1y_pct)}</strong> <span>vs ${escHtml(bench.benchmark_label)} (${fmtPct(bench.benchmark_return_1y_pct)})</span> <strong style="${alphaCls}">超過 ${fmtPct(bench.alpha_1y_pct)}</strong></span>`);
          }
          if (earn && earn.date) {
            const daysTxt = earn.days_until != null ? (earn.days_until >= 0 ? `あと${earn.days_until}日` : `${Math.abs(earn.days_until)}日前`) : "";
            items.push(`<span class="event-pill-warn">📅 JPX決算発表予定: ${escHtml(earn.date)} ${escHtml(earn.quarter_type || "")} ${daysTxt ? `(${daysTxt})` : ""}</span>`);
          }
          if (jpx.total_short_pct > 0) {
            items.push(`<span class="event-pill-warn" style="background:var(--accent-vermilion-soft);color:var(--accent-vermilion);">⚠ 機関空売り報告合計: ${jpx.total_short_pct.toFixed(2)}% (${(jpx.short_positions || []).length}件)</span>`);
          }
          return items.length ? `<div class="ohlc-strip">${items.join("")}</div>` : "";
        })()}

        <div class="grade-hero-grid">
          <div>
            <div class="grade-left-top">
              <div class="hanko-seal grade-${escHtml(r.overall_grade)}" aria-label="総合評価 ${escHtml(r.overall_grade)}">
                <span class="hanko-letter">${escHtml(r.overall_grade)}</span>
                <span class="hanko-sub">総合判定</span>
              </div>
              <div class="overall-score-meta">
                <div class="overall-score-line">
                  <span class="overall-num">${r.overall_score.toFixed(1)}<span style="font-size:0.95rem;color:var(--ink-muted);"> / 100点</span></span>
                  <span class="rating-5-badge">通信簿評定 ${r.overall_rating_5} / 5 (${starsHtml(r.overall_rating_5)})</span>
                </div>
                <div style="font-size:0.82rem;color:var(--ink-muted);">4軸加重評価（右の「詳細設定」から配点ウェイト調整可能）</div>
                <div id="masthead-ai-reeval-badge" class="masthead-ai-badge hidden"></div>
              </div>
            </div>

            <div class="teacher-box">
              <span class="teacher-label">■ 総合所見（通信簿コメント）</span>
              ${escHtml(r.teacher_comment)}
            </div>

            <div class="pillar-mini-strip">
              ${r.pillars
                .map(
                  (p) => `
                  <div class="pillar-mini-cell" data-scroll-pillar="${p.id}">
                    <div class="pillar-mini-title">${escHtml(p.title)}</div>
                    <div class="pillar-mini-row">
                      <span class="pillar-mini-grade grade-text-${escHtml(p.grade)}">${escHtml(p.grade)}</span>
                      <span class="pillar-mini-score">${p.score.toFixed(0)}点 · 評定${p.rating_5}</span>
                    </div>
                  </div>
                `
                )
                .join("")}
            </div>
          </div>

          <div class="radar-wrap">
            ${buildRadarSvg(r.pillars)}
          </div>
        </div>

        <div class="strengths-risks-grid">
          <div class="sr-box good">
            <h3>▲ この企業の強み・注目ポイント</h3>
            <ul>${r.strengths.map((x) => `<li>${escHtml(x)}</li>`).join("")}</ul>
          </div>
          <div class="sr-box risk">
            <h3>▼ 注意点・リスクチェック</h3>
            <ul>${r.risks.map((x) => `<li>${escHtml(x)}</li>`).join("")}</ul>
          </div>
        </div>
      </section>

      <!-- Sleek Sticky Quick-Jump Bar -->
      <nav class="report-quick-nav" aria-label="レポート内ジャンプ">
        <a href="#section-turnaround">🔄 変化点・四季報順</a>
        <a href="#section-ai-panel">✨ AI多角分析</a>
        <a href="#section-technical-chart">📈 詳細チャート(11期間)</a>
        <a href="#section-valuation">💰 買い判定・適正買値</a>
        <a href="#section-seasonality">📅 3年季節周期</a>
        <a href="#section-pillars">📊 4軸通信簿詳細</a>
        <a href="#section-news">📰 開示・ニュース(日本語)</a>
      </nav>

      <!-- A2. Turnaround (変化点検知) & Shikiho Check-Order Quick Sheet -->
      <section class="shikiho-turnaround-grid" id="section-turnaround" aria-label="変化点検知・四季報チェック順クイックシート">
        <!-- Proposal 1: Turnaround / Change-Point Analysis -->
        <div class="panel-card turnaround-card ta-border-${escHtml(ta.level || "none")}">
          <div class="panel-head-row" style="margin-bottom:10px;">
            <div>
              <span class="section-kicker">TURNAROUND &amp; CATALYST DETECTOR</span>
              <h2 class="section-title" style="font-size:1.05rem;">変化点・ターンアラウンド判定</h2>
            </div>
            <div class="ta-score-box ta-${escHtml(ta.level || "none")}">
              <span class="ta-score-num">${ta.score != null ? Number(ta.score).toFixed(0) : 0}</span>
              <span class="ta-score-unit">/100</span>
            </div>
          </div>
          <div class="ta-status-line ta-text-${escHtml(ta.level || "none")}">${escHtml(ta.label || "— 通常推移")}</div>
          <p class="section-sub" style="margin-top:4px;">${escHtml(ta.headline || "")}</p>
          ${
            (ta.signals || []).length
              ? `<div class="ta-signals-list">
                  ${ta.signals
                    .map(
                      (sig) => `
                    <div class="ta-sig-item impact-${escHtml(sig.impact || "low")}">
                      <span class="ta-sig-tag">${escHtml(sig.tag)}</span>
                      <div>
                        <div class="ta-sig-title">${escHtml(sig.title)}</div>
                        <div class="ta-sig-detail">${escHtml(sig.detail)}</div>
                      </div>
                    </div>
                  `
                    )
                    .join("")}
                </div>`
              : `<p style="font-size:0.82rem;color:var(--ink-muted);margin-top:10px;">※黒字転換・赤字縮小・EPS急伸・構造改革ワードなどの顕著な変化点は現在検出されていません。</p>`
          }
          ${
            (ta.matched_keywords || []).length
              ? `<div class="kw-chip-row">
                  <span class="kw-label">検知ワード:</span>
                  ${ta.matched_keywords.map((k) => `<span class="kw-chip kw-${escHtml(k.category)}">#${escHtml(k.word)}</span>`).join("")}
                </div>`
              : ""
          }
        </div>

        <!-- Proposal 2: Shikiho Check-Order Quick Sheet -->
        <div class="panel-card shikiho-card">
          <div class="panel-head-row" style="margin-bottom:10px;">
            <div>
              <span class="section-kicker">SHIKIHO PRO CHECK ORDER</span>
              <h2 class="section-title" style="font-size:1.05rem;">四季報チェック順クイックシート</h2>
            </div>
            <span class="shikiho-pass-badge">${sh.passed_count ?? 0} / ${sh.total_checks ?? 5} クリア</span>
          </div>

          <div class="shikiho-steps-row">
            <div class="sh-step">
              <span class="sh-step-num">① 見出し・材料</span>
              <div class="sh-step-val">${(sh.step1_keywords || []).length ? sh.step1_keywords.slice(0, 4).map((w) => `#${escHtml(w)}`).join(" ") : "特筆ワードなし"}</div>
            </div>
            <div class="sh-step">
              <span class="sh-step-num">② 時価総額・自己資本</span>
              <div class="sh-step-val">${escHtml(sh.step2_market_cap || "—")} <small>(${escHtml(sh.step2_size_label || "")})</small> / 自己資本 <strong>${sh.step2_equity_ratio_pct != null ? `${sh.step2_equity_ratio_pct}%` : "—"}</strong></div>
            </div>
            <div class="sh-step">
              <span class="sh-step-num">③ ROE・営業CF</span>
              <div class="sh-step-val">ROE <strong>${sh.step3_roe_pct != null ? `${sh.step3_roe_pct}%` : "—"}</strong> / 営業CF <strong class="${sh.step3_ocf_positive ? "up" : "down"}">${escHtml(sh.step3_ocf || "—")}</strong></div>
            </div>
          </div>

          <div class="sh-step-num" style="margin:10px 0 4px;">④ 業績推移（売上高 → 営業利益 → 純利益 → EPS）</div>
          <table class="data-table shikiho-table">
            <thead>
              <tr>
                <th>項目</th>
                <th class="num">前期 / 実績</th>
                <th class="num">直近 / 予想</th>
                <th class="num">変化・伸び</th>
              </tr>
            </thead>
            <tbody>
              ${(sh.step4_table || [])
                .map(
                  (row) => `
                <tr>
                  <td><strong>${escHtml(row.label)}</strong></td>
                  <td class="num mono">${escHtml(row.prev)}</td>
                  <td class="num mono">${escHtml(row.curr)}</td>
                  <td class="num mono ${row.positive ? "up" : ""}" style="font-weight:700;">${escHtml(row.change)}</td>
                </tr>
              `
                )
                .join("")}
            </tbody>
          </table>

          <div class="shikiho-checklist">
            ${(sh.checks || [])
              .map(
                (c) => `<span class="sh-chk ${c.passed ? "ok" : "ng"}">${c.passed ? "✓" : "・"} ${escHtml(c.label)}</span>`
              )
              .join("")}
          </div>
        </div>
      </section>

      ${(() => {
        const ai = getAiConfig();
        const showF1 = ai.enabled && ai.enable_shikiho_comment;
        const showF2 = ai.enabled && ai.enable_news_digest;
        const showF4 = ai.enabled && ai.enable_ir_summary;
        const showF6 = ai.enabled && ai.enable_macro_fundamental;
        if (!showF1 && !showF2 && !showF4 && !showF6) return "";
        return `
          <!-- A3. Gemini AI Analysis Panel -->
          <section class="panel-card ai-panel-card" id="section-ai-panel">
            <div class="panel-head-row" style="margin-bottom:10px;">
              <div>
                <span class="section-kicker">GEMINI AI ANALYST · ${escHtml(ai.model)}</span>
                <h2 class="section-title" style="font-size:1.05rem;">✨ Gemini AI 定性・ファンダ・マクロ多角分析</h2>
                <p class="section-sub">${ai.key_set ? "ボタンを押した時だけ実行されます（実行ごとにトークン数と推定費用を自動記録）。" : "※「⚙ 詳細設定 → 外部API連携」で Gemini APIキーを設定すると利用できます。"}</p>
              </div>
              <div class="panel-actions" style="flex-wrap:wrap;">
                ${showF1 ? `<button id="btn-ai-shikiho" class="btn-outline btn-ai-accent" type="button">✨ ① AI四季報風コメント</button>` : ""}
                ${showF2 ? `<button id="btn-ai-news" class="btn-outline btn-ai-accent" type="button">📰 ② AIニュース深掘り</button>` : ""}
                ${showF4 ? `<button id="btn-ai-ir-toggle" class="btn-outline btn-ai-accent" type="button">📄 ④ 決算短信・IR要約</button>` : ""}
                ${showF6 ? `<button id="btn-ai-macro" class="btn-outline btn-ai-accent" type="button">🌍 ⑥ ファンダ・業界・経済・政治社会</button>` : ""}
              </div>
            </div>

            ${showF4 ? `
              <div id="ai-ir-input-box" class="ai-ir-box hidden">
                <div class="field-box" style="margin-bottom:8px;">
                  <label for="ai-ir-textarea">決算短信・IR資料のテキスト貼り付け（または下のPDFを選択）</label>
                  <textarea id="ai-ir-textarea" rows="4" class="ai-textarea" placeholder="決算短信の経営成績・業績予想・IR説明テキストを貼り付けてください..."></textarea>
                </div>
                <div class="ai-ir-controls">
                  <label class="btn-mini" style="cursor:pointer;">
                    📎 PDFファイルを選択（6MB以内）
                    <input type="file" id="ai-ir-pdf-file" accept=".pdf,application/pdf" style="display:none;" />
                  </label>
                  <span id="ai-ir-pdf-name" style="font-size:0.78rem;color:var(--ink-muted);">PDF未選択</span>
                  <button id="btn-ai-ir-run" class="btn-primary" type="button" style="margin-left:auto;">✨ IR資料をAI要約</button>
                </div>
              </div>
            ` : ""}

            <div id="ai-report-result" class="ai-result-box hidden"></div>

            <!-- Feature 7: Holistic AI Re-evaluation Bar (News + Current Affairs + Chart + All AI Analyses) -->
            <div class="ai-reeval-bar">
              <div class="ai-reeval-left">
                <div style="font-size:0.82rem;font-weight:700;color:var(--ink);">⚡ ⑦ AI全分析統合・再評価（財務数値だけでは見えないニュース・時事・チャート込み予測）</div>
                <div class="ai-reeval-pills" id="ai-reeval-status-pills">
                  <span class="ai-done-pill" data-ai-pill="shikiho">①四季報</span>
                  <span class="ai-done-pill" data-ai-pill="news_digest">②ニュース</span>
                  <span class="ai-done-pill" data-ai-pill="ir_summary">④IR要約</span>
                  <span class="ai-done-pill" data-ai-pill="chart_analysis">⑤チャート</span>
                  <span class="ai-done-pill" data-ai-pill="macro_fundamental">⑥時事・マクロ</span>
                </div>
              </div>
              <div class="ai-reeval-right">
                <label class="ai-autorun-chk" title="チェックを入れると、未実行の②ニュース・⑤チャート・⑥時事を自動で順番に実行してから⑦総合再評価を行います">
                  <input type="checkbox" id="chk-ai-autorun-all" />
                  <span>未実行の②⑤⑥も自動実行して統合</span>
                </label>
                <button id="btn-ai-holistic-reeval" class="btn-primary" type="button">⚡ AI全分析で再評価する</button>
              </div>
            </div>

            <div id="ai-holistic-result" class="ai-result-box hidden"></div>
          </section>
        `;
      })()}

      <!-- A4. Detailed Technical Chart (11 Periods, Candlesticks, Trend/Volatility/Volume Profile, Drawing, Fibonacci & AI Chart Analysis) -->
      <section class="panel-card" id="section-technical-chart">
        <div class="panel-head-row" style="margin-bottom:10px;">
          <div>
            <span class="section-kicker">DETAILED TECHNICAL CHART · 11期間（5日〜10年）日本式ローソク足</span>
            <h2 class="section-title">詳細テクニカルチャート（価格帯別出来高・トレンド・オシレーター・描画）</h2>
            <p class="section-sub">5日〜10年の11期間切替、SMA(5/25/75/200)・WMA・EMA・一目均衡表・価格帯別出来高(POC)・ボリンジャー、サブ指標10種（OBV/MACD/ストキャスティクス/RSI/CCI/DMI・ADX/ATR/ウィリアムズ%R等）と描画に対応。</p>
          </div>
          <div class="panel-actions" style="flex-wrap:wrap;">
            ${(() => {
              const ai = getAiConfig();
              if (!(ai.enabled && ai.enable_chart_analysis)) return "";
              const m = ai.model || "gemini-3.5-flash-lite";
              return `
                <select id="ai-chart-model-select" class="select-compact" title="AIチャート分析に使用するモデルを選択">
                  <option value="gemini-3.5-flash-lite" ${m === "gemini-3.5-flash-lite" ? "selected" : ""}>Flash-Lite (最安)</option>
                  <option value="gemini-3.5-flash" ${m === "gemini-3.5-flash" ? "selected" : ""}>Flash (標準)</option>
                  <option value="gemini-3.5-pro" ${m === "gemini-3.5-pro" ? "selected" : ""}>Pro (高精度)</option>
                </select>
                <button id="btn-ai-chart-analysis" class="btn-primary" type="button">✨ ⑤ AIチャート分析（多時間軸＋未来6期間予想）</button>
              `;
            })()}
          </div>
        </div>
        <div id="tech-chart-mount" class="tc-mount-wrap">
          <div class="ai-loading">📈 詳細ローソク足・11期間テクニカル指標を読み込み中...</div>
        </div>
        <div id="ai-chart-result" class="ai-result-box hidden"></div>
      </section>

      <!-- B. Buy Verdict & Target Buy Price -->
      <section class="panel-card" id="section-valuation">
        <div class="panel-head-row">
          <div>
            <span class="section-kicker">VALUATION & ENTRY TARGET</span>
            <h2 class="section-title">買い判定 ＆ 適正買値（現在が買いか・いくらなら買いか）</h2>
            <p class="section-sub">最大6つの理論価格モデルを統合し、安全域マージン ${v.margin_of_safety_pct.toFixed(0)}% を差し引いた買い目安価格を算出しています。</p>
          </div>
        </div>

        <div class="verdict-banner verdict-${escHtml(v.verdict_code)}">
          <div>
            <span class="verdict-tag">${escHtml(v.verdict_label)}</span>
            <h3 class="verdict-headline">${escHtml(v.action_headline)}</h3>
            <p class="verdict-detail">${escHtml(v.action_detail)}</p>
          </div>
        </div>

        <div class="price-kpi-grid">
          <div class="price-kpi-card">
            <div class="price-kpi-label">現在株価</div>
            <div class="price-kpi-val">${fmtPrice(v.current_price, v.currency_symbol, v.currency)}</div>
            <div class="price-kpi-sub">${v.technical_context?.rsi_14 != null ? `RSI(14): ${v.technical_context.rsi_14}` : "最新市場価格"}</div>
          </div>
          <div class="price-kpi-card">
            <div class="price-kpi-label">推計適正株価 (Fair Value)</div>
            <div class="price-kpi-val">${fmtPrice(v.fair_value, v.currency_symbol, v.currency)}</div>
            <div class="price-kpi-sub">${v.upside_to_fair_pct != null ? `現在比乖離 ${fmtPct(v.upside_to_fair_pct)}` : "複数モデル統合"}</div>
          </div>
          <div class="price-kpi-card emphasis">
            <div class="price-kpi-label">買い目安価格（安全域 -${v.margin_of_safety_pct.toFixed(0)}%）</div>
            <div class="price-kpi-val" style="color:var(--accent-jade);">${fmtPrice(v.target_buy_price, v.currency_symbol, v.currency)}</div>
            <div class="price-kpi-sub">${v.gap_to_buy_pct != null ? (v.gap_to_buy_pct >= 0 ? `目安より ${v.gap_to_buy_pct.toFixed(1)}% お得` : `あと ${Math.abs(v.gap_to_buy_pct).toFixed(1)}% 下落で到達`) : ""}</div>
          </div>
          <div class="price-kpi-card">
            <div class="price-kpi-label">強気買いライン（深い押し目）</div>
            <div class="price-kpi-val">${fmtPrice(v.strong_buy_price, v.currency_symbol, v.currency)}</div>
            <div class="price-kpi-sub">利確警戒: ${fmtPrice(v.sell_target_price, v.currency_symbol, v.currency)}</div>
          </div>
        </div>

        <div class="zone-gauge-wrap">
          <div class="zone-gauge-title">価格帯ポジションマップ（強気買い → 買い目安 → 適正株価 → 利確警戒）</div>
          ${buildPriceZoneSvg(v)}
        </div>

        <div style="overflow-x:auto;">
          <table class="data-table">
            <thead>
              <tr>
                <th>算出モデル</th>
                <th>算出根拠・計算式</th>
                <th class="num">推計適正価格</th>
                <th class="num">買い目安（安全域込）</th>
                <th>備考</th>
              </tr>
            </thead>
            <tbody>
              ${v.models
                .map(
                  (m) => `
                  <tr class="${m.available ? "" : "row-disabled"}">
                    <td><strong>${escHtml(m.name)}</strong></td>
                    <td class="mono" style="font-size:0.78rem;">${escHtml(m.formula)}</td>
                    <td class="num">${m.available ? fmtPrice(m.fair_price, v.currency_symbol, v.currency) : "対象外"}</td>
                    <td class="num" style="color:var(--accent-jade);font-weight:700;">${m.available ? fmtPrice(m.buy_price, v.currency_symbol, v.currency) : "—"}</td>
                    <td style="font-size:0.78rem;color:var(--ink-muted);">${escHtml(m.note)}</td>
                  </tr>
                `
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </section>

      <!-- C. 3-Year Monthly Seasonality & Buy Month Prediction -->
      <section class="panel-card" id="section-seasonality">
        <div class="panel-head-row">
          <div>
            <span class="section-kicker">3-YEAR MONTHLY CYCLE PREDICTOR</span>
            <h2 class="section-title">過去3年の月次周期性 ＆ 買いの時期（何月か）予測</h2>
            <p class="section-sub">過去3年間（${s.analyzed_years.join("年・")}年）の月ごとの上がり下がりをペア比較し、2年間で類似の動きが確認できた企業について買い時月を予測します。</p>
          </div>
        </div>

        <div class="season-hero-grid">
          <div class="season-summary-box ${s.has_2yr_pattern ? "detected" : ""}">
            <span class="season-badge ${escHtml(s.pattern_strength)}">${escHtml(s.pattern_label)}</span>
            <h3 class="verdict-headline" style="margin-bottom:6px;">${escHtml(s.prediction_headline)}</h3>
            <p class="verdict-detail">${escHtml(s.prediction_detail)}</p>
          </div>

          <div class="season-month-cards">
            <div class="month-call-card ${s.has_2yr_pattern ? "buy" : ""}">
              <span class="month-call-label">予測「買いの時期」</span>
              <div class="month-call-big" style="${s.has_2yr_pattern ? "color:var(--accent-jade);" : "color:var(--ink-muted);"}">
                ${s.has_2yr_pattern && s.primary_buy_month ? `${s.primary_buy_month}月` : "周期なし"}
              </div>
              <div class="month-call-sub">
                ${
                  s.has_2yr_pattern
                    ? `${s.recommended_buy_months.length > 1 ? `第2候補: ${s.recommended_buy_months[1]}月 / ` : ""}${
                        s.is_currently_buy_season ? "今月が買いシーズン！" : `次回まで約${s.months_until_next_buy}ヶ月`
                      }`
                    : "割安価格を優先判断"
                }
              </div>
            </div>
            <div class="month-call-card ${s.has_2yr_pattern ? "sell" : ""}">
              <span class="month-call-label">高値・利確目安月</span>
              <div class="month-call-big" style="${s.has_2yr_pattern ? "color:var(--accent-amber);" : "color:var(--ink-muted);"}">
                ${s.has_2yr_pattern && s.primary_sell_month ? `${s.primary_sell_month}月` : "—"}
              </div>
              <div class="month-call-sub">
                ${s.best_pair ? `最類似ペア: ${s.best_pair.year_a}年×${s.best_pair.year_b}年 (r=${s.best_pair.combined_corr?.toFixed(2) ?? "—"})` : "データ不足"}
              </div>
            </div>
          </div>
        </div>

        ${
          s.all_pairs.length
            ? `
            <div class="pair-pills-grid">
              ${s.all_pairs
                .map(
                  (p) => `
                  <div class="pair-card ${p.is_similar ? "matched" : ""}">
                    <div class="pair-card-head">
                      <span>${p.year_a}年 × ${p.year_b}年</span>
                      <span class="sent-pill ${p.is_similar ? "sent-positive" : "sent-neutral"}">${p.is_similar ? "類似周期一致 ✓" : "基準未満"}</span>
                    </div>
                    <div class="pair-card-stats">
                      <span>統合相関 r=${p.combined_corr != null ? p.combined_corr.toFixed(2) : "—"}</span>
                      <span>方向一致 ${p.matched_months}/${p.compared_months}ヶ月 (${p.direction_match_pct ?? 0}%)</span>
                    </div>
                  </div>
                `
                )
                .join("")}
            </div>
          `
            : ""
        }

        ${
          s.has_sufficient_data
            ? `
            <div class="chart-box">
              <div class="zone-gauge-title">過去3年間の年内季節波カーブ重ね合わせ（年平均=100、トレンド除去後の上がり下がり比較）</div>
              ${buildSeasonalityOverlaySvg(s)}
            </div>

            <div class="zone-gauge-title">1月〜12月 月別パフォーマンス・ヒートマップ</div>
            <div class="heatmap-grid">
              ${s.monthly_stats
                .map((ms) => {
                  const isBuy = s.has_2yr_pattern && s.recommended_buy_months.includes(ms.month);
                  const isSell = s.has_2yr_pattern && s.recommended_sell_months.includes(ms.month);
                  const retVal = ms.matched_pair_avg_return_pct ?? ms.avg_return_pct;
                  const retClass = retVal == null ? "" : retVal >= 0 ? "pos" : "neg";
                  return `
                    <div class="heat-cell ${isBuy ? "is-buy-month" : isSell ? "is-sell-month" : ""}">
                      <div class="heat-top">
                        <span>${ms.month}月</span>
                        ${isBuy ? `<span class="heat-tag buy">買い候補</span>` : isSell ? `<span class="heat-tag sell">高値圏</span>` : ""}
                      </div>
                      <div class="heat-ret ${retClass}">${fmtPct(retVal)}</div>
                      <div class="heat-sub">勝率 ${ms.win_rate_pct != null ? `${ms.win_rate_pct}%` : "—"}</div>
                      <div class="heat-sub">翌2ヶ月 ${fmtPct(ms.forward_2m_return_pct)}</div>
                    </div>
                  `;
                })
                .join("")}
            </div>
          `
            : ""
        }
      </section>

      <!-- D. 4-Pillar Detailed Breakdown -->
      <section id="section-pillars" aria-label="4軸通信簿詳細">
        <div class="pillars-grid">
          ${r.pillars
            .map(
              (p) => `
              <div class="pillar-card" id="pillar-${p.id}">
                <div class="pillar-card-head">
                  <div>
                    <h3 class="pillar-title">${escHtml(p.title)}</h3>
                    <div class="pillar-subtitle">${escHtml(p.subtitle)}</div>
                  </div>
                  <div class="pillar-grade-pill">
                    <div class="pillar-score-stack">
                      <div class="pillar-score-num">${p.score.toFixed(1)}点 <span style="font-size:0.78rem;color:var(--ink-muted);">評定${p.rating_5}</span></div>
                      <div class="pillar-weight-note">配点ウェイト ${p.weight_pct.toFixed(0)}%</div>
                    </div>
                    <div class="pillar-grade-badge grade-text-${escHtml(p.grade)}">${escHtml(p.grade)}</div>
                  </div>
                </div>
                <p class="pillar-summary">${escHtml(p.summary)}</p>
                <div class="metric-list">
                  ${p.metrics
                    .map(
                      (m) => `
                      <div class="metric-row">
                        <div class="metric-row-top">
                          <span class="metric-label">${escHtml(m.label)}</span>
                          <span class="metric-val">${escHtml(m.formatted)}</span>
                        </div>
                        <div class="metric-bar-track">
                          <div class="metric-bar-fill fill-${escHtml(m.status)}" style="width:${m.status === "na" ? 15 : Math.max(4, Math.min(100, m.score))}%"></div>
                        </div>
                        <div class="metric-row-bot">
                          <span>${escHtml(m.comment)}</span>
                          <span>基準: ${escHtml(m.benchmark)}</span>
                        </div>
                      </div>
                    `
                    )
                    .join("")}
                </div>
                ${p.id === "earnings" ? buildAnnualTrendsSvg(r.annual_trends, r.currency, r.currency_symbol) : ""}
              </div>
            `
            )
            .join("")}
        </div>
      </section>

      <!-- E. PL/BS/CF & JPX Short Selling (3-Year price chart consolidated into interactive 11-period Technical Chart above) -->

      ${
        (r.annual_trends && r.annual_trends.length) || (r.jpx_context && (r.jpx_context.short_positions || []).length)
          ? `
        <section class="panel-card">
          <div class="panel-head-row">
            <div>
              <span class="section-kicker">FINANCIAL STATEMENTS & JPX SUPPLY-DEMAND</span>
              <h2 class="section-title">財務諸表（PL / BS / CF 年次推移）${r.market === "JP" ? " ＆ JPX機関空売り残高報告" : ""}</h2>
              <p class="section-sub">売上・利益・キャッシュフロー・自己資本・有利子負債の推移（3時間サーバーキャッシュ）</p>
            </div>
          </div>

          ${
            r.annual_trends && r.annual_trends.length
              ? `
            <div style="overflow-x:auto;">
              <table class="data-table">
                <thead>
                  <tr>
                    <th>年度</th>
                    <th class="num">売上高 (PL)</th>
                    <th class="num">営業利益 (PL)</th>
                    <th class="num">純利益 (PL)</th>
                    <th class="num">営業CF</th>
                    <th class="num">フリーCF</th>
                    <th class="num">総資産 (BS)</th>
                    <th class="num">自己資本 (BS)</th>
                    <th class="num">有利子負債 (BS)</th>
                  </tr>
                </thead>
                <tbody>
                  ${r.annual_trends
                    .map(
                      (t) => `
                      <tr>
                        <td class="mono"><strong>${escHtml(t.year)}</strong></td>
                        <td class="num">${fmtLargeVal(t.revenue, r.currency, r.currency_symbol)}</td>
                        <td class="num">${fmtLargeVal(t.operating_income, r.currency, r.currency_symbol)}</td>
                        <td class="num">${fmtLargeVal(t.net_income, r.currency, r.currency_symbol)}</td>
                        <td class="num">${fmtLargeVal(t.operating_cash_flow, r.currency, r.currency_symbol)}</td>
                        <td class="num">${fmtLargeVal(t.free_cash_flow, r.currency, r.currency_symbol)}</td>
                        <td class="num">${fmtLargeVal(t.total_assets, r.currency, r.currency_symbol)}</td>
                        <td class="num">${fmtLargeVal(t.stockholders_equity, r.currency, r.currency_symbol)}</td>
                        <td class="num">${fmtLargeVal(t.total_debt, r.currency, r.currency_symbol)}</td>
                      </tr>
                    `
                    )
                    .join("")}
                </tbody>
              </table>
            </div>
          `
              : ""
          }

          ${
            r.market === "JP" && r.jpx_context
              ? `
            <div class="mt-16">
              <div class="zone-gauge-title">JPX公式 機関投資家の空売り残高報告（公表日: ${escHtml(r.jpx_context.short_disclosed_date || "最新")}）</div>
              ${
                (r.jpx_context.short_positions || []).length
                  ? `
                <div style="overflow-x:auto;">
                  <table class="data-table">
                    <thead>
                      <tr>
                        <th>計算日</th>
                        <th>空売り機関名</th>
                        <th class="num">空売り残高割合</th>
                        <th class="num">空売り株数</th>
                      </tr>
                    </thead>
                    <tbody>
                      ${r.jpx_context.short_positions
                        .map(
                          (sp) => `
                          <tr>
                            <td class="mono">${escHtml(sp.calc_date)}</td>
                            <td>${escHtml(sp.seller)}</td>
                            <td class="num" style="color:var(--accent-vermilion);font-weight:700;">${sp.ratio_pct != null ? `${sp.ratio_pct.toFixed(2)}%` : "—"}</td>
                            <td class="num">${sp.shares != null ? `${Number(sp.shares).toLocaleString("ja-JP")}株` : "—"}</td>
                          </tr>
                        `
                        )
                        .join("")}
                    </tbody>
                  </table>
                </div>
              `
                  : `<p style="margin:0;font-size:0.84rem;color:var(--ink-muted);">直近のJPX公表ファイルに、この銘柄に対する0.5%以上の機関空売り残高報告はありません（需給の売り圧力は比較的軽微）。</p>`
              }
            </div>
          `
              : ""
          }
        </section>
      `
          : ""
      }

      <section class="panel-card" id="section-news">
        <div class="panel-head-row">
          <div>
            <span class="section-kicker">DISCLOSURES & NEWS FEED</span>
            <h2 class="section-title">④ 最新の適時開示・決算・ニュース（変化チェック）</h2>
            <p class="section-sub">上方修正・増配・自社株買い等のポジティブ変化と懸念材料を自動タグ付けしています。</p>
          </div>
        </div>
        <div class="news-list">
          ${
            r.news_disclosures.length
              ? r.news_disclosures
                  .map(
                    (n) => `
                    <a class="news-item" href="${escHtml(n.url)}" target="_blank" rel="noopener noreferrer">
                      <div>
                        <p class="news-title">${escHtml(n.title)}</p>
                        <div class="news-meta">
                          <span class="cat-pill">${escHtml(categoryLabels[n.category] || n.category)}</span>
                          <span>${escHtml(n.source)}</span>
                          <span class="mono">${escHtml(n.published_at)}</span>
                          ${n.matched_keywords.map((kw) => `<span>#${escHtml(kw)}</span>`).join("")}
                        </div>
                      </div>
                      <span class="sent-pill sent-${escHtml(n.sentiment)}">${escHtml(sentLabels[n.sentiment] || "中立")}</span>
                    </a>
                  `
                  )
                  .join("")
              : `<p style="color:var(--ink-muted);font-size:0.88rem;">直近のニュース記事は見つかりませんでした。</p>`
          }
        </div>
      </section>
    `;

    // Wire report action buttons
    $("btn-apply-rec-preset")?.addEventListener("click", async (e) => {
      const targetPreset = e.currentTarget.dataset.recPreset;
      if (!targetPreset) return;
      try {
        const res = await apiJson("/api/settings", { method: "PUT", body: JSON.stringify({ preset: targetPreset }) });
        state.settings = res.settings;
        if ($("quick-preset-select")) $("quick-preset-select").value = targetPreset;
        populateSettingsModal();
        showStatus(`おすすめの評価スタイルへ切り替えて再計算します。`);
        loadStockReport(r.symbol, false);
      } catch (err) {
        showStatus(err.message, "error");
      }
    });
    $("btn-toggle-favorite")?.addEventListener("click", () => toggleFavorite(r));
    $("btn-toggle-watchlist")?.addEventListener("click", () => toggleWatchlist(r));
    $("btn-save-memo-snap")?.addEventListener("click", () => saveReportMemoAndSnapshot(r));
    $("report-stage-select")?.addEventListener("change", () => saveReportMemoAndSnapshot(r, true));
    $("btn-toggle-compare")?.addEventListener("click", () => toggleCompare(r));
    $("btn-refresh-report")?.addEventListener("click", () => loadStockReport(r.symbol, true));
    $("btn-print-report")?.addEventListener("click", () => window.print());
    $("btn-export-md")?.addEventListener("click", () => exportReportMarkdown(r));
    $("btn-ai-shikiho")?.addEventListener("click", () => runAiShikiho(r));
    $("btn-ai-news")?.addEventListener("click", () => runAiNewsDigest(r));
    $("btn-ai-ir-toggle")?.addEventListener("click", () => {
      $("ai-ir-input-box")?.classList.toggle("hidden");
    });
    $("ai-ir-pdf-file")?.addEventListener("change", (e) => {
      const f = e.target.files?.[0];
      if ($("ai-ir-pdf-name")) $("ai-ir-pdf-name").textContent = f ? `${f.name} (${(f.size / 1024).toFixed(0)} KB)` : "PDF未選択";
    });
    $("btn-ai-ir-run")?.addEventListener("click", () => runAiIrSummary(r));
    $("btn-ai-macro")?.addEventListener("click", () => runAiMacroFundamental(r));
    $("btn-ai-chart-analysis")?.addEventListener("click", () => runAiChartAnalysis(r));
    $("btn-ai-holistic-reeval")?.addEventListener("click", () => runAiHolisticReeval(r));
    refreshAiReevalStatus(r);
    document.querySelectorAll("[data-scroll-pillar]").forEach((el) => {
      el.addEventListener("click", () => {
        document.getElementById(`pillar-${el.dataset.scrollPillar}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
      });
    });

    // Asynchronously load & mount interactive multi-timeframe technical chart
    loadTechnicalChart(r);
  }

  function exportReportMarkdown(r) {
    const v = r.valuation;
    const s = r.seasonality;
    const lines = [
      `# 株式通信簿：${r.name} (${r.symbol})`,
      `- 市場: ${r.rakuten_category} / ${r.market_label}`,
      `- 現在株価: ${fmtPrice(r.current_price, r.currency_symbol, r.currency)}（作成日時: ${r.generated_at}）`,
      `- **総合評価: ${r.overall_grade}（${r.overall_score.toFixed(1)}点 / 評定 ${r.overall_rating_5}/5）**`,
      "",
      `## 総評`,
      r.teacher_comment,
      "",
      `## 4軸通信簿`,
      ...r.pillars.map((p) => `- **${p.title}**: ${p.grade}（${p.score.toFixed(1)}点・評定${p.rating_5}）— ${p.summary}`),
      "",
      `## 買い判定＆適正買値`,
      `- 判定: **${v.verdict_label}**`,
      `- ${v.action_headline}`,
      `- 推計適正株価: ${fmtPrice(v.fair_value, v.currency_symbol, v.currency)} / 買い目安価格: ${fmtPrice(v.target_buy_price, v.currency_symbol, v.currency)} / 強気買い: ${fmtPrice(v.strong_buy_price, v.currency_symbol, v.currency)}`,
      "",
      `## 過去3年の月次周期性＆買い月予測`,
      `- ステータス: **${s.pattern_label}**`,
      `- ${s.prediction_headline}`,
      `- ${s.prediction_detail}`,
    ];
    const blob = new Blob([lines.join("\n")], { type: "text/markdown;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `kabu-tsushinbo_${r.symbol.replace(/[^A-Za-z0-9]/g, "_")}.md`;
    a.click();
    URL.revokeObjectURL(a.href);
    showStatus(`${r.symbol} の通信簿をMarkdown形式で保存しました。`);
  }

  /* ---------------- Market Overview (JPX Official Free Data + Global Indices) ---------------- */

  let _marketOverviewCache = null;

  async function loadMarketOverview(force = false) {
    if (_marketOverviewCache && !force) {
      renderMarketOverview(_marketOverviewCache);
      return;
    }
    $("market-loading")?.classList.remove("hidden");
    try {
      const data = await apiJson("/api/market-overview");
      _marketOverviewCache = data;
      renderMarketOverview(data);
    } catch (err) {
      showStatus(err.message || "マーケット概況の取得に失敗しました", "error");
    } finally {
      $("market-loading")?.classList.add("hidden");
    }
  }

  function renderMarketOverview(ov) {
    const el = $("market-overview-content");
    if (!el || !ov) return;
    const cal = ov.calendar || {};
    const inv = ov.investor_type || {};
    const mrg = ov.margin_summary || {};
    const shp = ov.short_positions_summary || {};
    const earn = ov.earnings_schedule_summary || {};

    el.innerHTML = `
      <!-- 1. TSE Calendar & Global Indices OHLC -->
      <section class="panel-card">
        <div class="panel-head-row">
          <div>
            <span class="section-kicker">MARKET OVERVIEW · ${escHtml(ov.cache_policy || "3〜6時間キャッシュ")}</span>
            <h2 class="section-title">主要市場指数（四本値）＆ 東証取引カレンダー</h2>
            <p class="section-sub">現在時刻: ${escHtml(cal.now_jst || "")} · 本日の東証: <strong>${escHtml(cal.today_reason || "")}（${escHtml(cal.session_status || "")}）</strong> · 次回営業日: <span class="mono">${escHtml(cal.next_trading_day || "")}</span></p>
          </div>
          <div class="panel-actions">
            <button id="refresh-market-btn" class="btn-outline" type="button">↻ 再読込</button>
          </div>
        </div>

        <div class="index-cards-grid">
          ${(ov.indices || [])
            .map((ix) => {
              const cls = (ix.change_pct || 0) >= 0 ? "up" : "down";
              return `
                <div class="index-card">
                  <div style="font-size:0.78rem;font-weight:700;color:var(--ink-secondary);">${escHtml(ix.label)}</div>
                  <div class="mono" style="font-size:1.3rem;font-weight:700;margin-top:4px;">${escHtml(ix.prefix)}${Number(ix.close).toLocaleString("ja-JP")}</div>
                  <div class="price-change ${cls}" style="font-size:0.82rem;margin-top:2px;">前日比 ${fmtPct(ix.change_pct)} · 1年 ${fmtPct(ix.return_1y_pct)}</div>
                  <div class="mono" style="font-size:0.72rem;color:var(--ink-muted);margin-top:4px;">始 ${ix.open ?? "—"} / 高 ${ix.high ?? "—"} / 安 ${ix.low ?? "—"}</div>
                </div>
              `;
            })
            .join("")}
        </div>

        ${
          (cal.upcoming_holidays || []).length
            ? `<div class="ohlc-strip" style="margin-top:12px;">
                <span style="font-weight:700;color:var(--ink-secondary);">直近の東証休場日:</span>
                ${cal.upcoming_holidays.map((h) => `<span class="source-pill mono">${escHtml(h.date)} ${escHtml(h.name)}</span>`).join("")}
              </div>`
            : ""
        }
      </section>

      <!-- 2. JPX Investor-Type Flows & Market Margin Balance -->
      <div class="market-grid-2">
        <section class="panel-card">
          <span class="section-kicker">JPX OFFICIAL WEEKLY DATA</span>
          <h2 class="section-title">投資部門別 売買状況（海外投資家 vs 個人 vs 自社株買い）</h2>
          <p class="section-sub">${inv.available ? `${escHtml(inv.market)} · 対象週 ${escHtml(inv.week_label)}（${escHtml(inv.unit)}）` : "データ取得待ち"}</p>
          <div class="mt-12">
            ${
              inv.available
                ? (inv.sectors || [])
                    .map((sec) => {
                      const pos = (sec.net_oku || 0) >= 0;
                      const col = pos ? "var(--accent-jade)" : "var(--accent-vermilion)";
                      return `
                        <div class="flow-row">
                          <div>
                            <strong>${escHtml(sec.label)}</strong>
                            <div style="font-size:0.74rem;color:var(--ink-muted);">${escHtml(sec.note)}</div>
                          </div>
                          <div class="mono" style="font-weight:700;font-size:0.95rem;color:${col};white-space:nowrap;">
                            ${pos ? "+" : ""}${Number(sec.net_oku).toLocaleString("ja-JP")}億円
                          </div>
                        </div>
                      `;
                    })
                    .join("")
                : `<p style="color:var(--ink-muted);font-size:0.85rem;">JPX公式ファイルの読み込みに失敗しました。</p>`
            }
          </div>
        </section>

        <section class="panel-card">
          <span class="section-kicker">JPX OFFICIAL MARGIN BALANCE</span>
          <h2 class="section-title">東証 信用取引現在高（市場全体の需給）</h2>
          <p class="section-sub">${mrg.available ? `基準日: ${escHtml(mrg.as_of)}（二市場 合計金額・億円）` : "データ取得待ち"}</p>
          ${
            mrg.available
              ? `
            <div class="price-kpi-grid" style="grid-template-columns:repeat(2,1fr);margin-top:14px;margin-bottom:0;">
              <div class="price-kpi-card">
                <div class="price-kpi-label">信用買残高（将来の売り圧力）</div>
                <div class="price-kpi-val">${Number(mrg.buy_balance_oku).toLocaleString("ja-JP")}億</div>
                <div class="price-kpi-sub">前週比 ${mrg.buy_change_oku >= 0 ? "+" : ""}${Number(mrg.buy_change_oku).toLocaleString("ja-JP")}億円</div>
              </div>
              <div class="price-kpi-card">
                <div class="price-kpi-label">信用売残高（将来の買い戻し）</div>
                <div class="price-kpi-val">${Number(mrg.sell_balance_oku).toLocaleString("ja-JP")}億</div>
                <div class="price-kpi-sub">前週比 ${mrg.sell_change_oku >= 0 ? "+" : ""}${Number(mrg.sell_change_oku).toLocaleString("ja-JP")}億円</div>
              </div>
              <div class="price-kpi-card" style="grid-column:span 2;">
                <div class="price-kpi-label">東証全体 信用倍率（買残 ÷ 売残）</div>
                <div class="price-kpi-val">${Number(mrg.margin_ratio).toFixed(2)}倍</div>
                <div class="price-kpi-sub">一般的に信用倍率が極端に高いと上値が重く、低いほど踏み上げ余地あり</div>
              </div>
            </div>
          `
              : `<p class="mt-12" style="color:var(--ink-muted);font-size:0.85rem;">JPX信用残高データ未取得</p>`
          }
        </section>
      </div>

      <!-- 3. JPX Institutional Short Positions Top 15 & Earnings Schedule Calendar -->
      <div class="market-grid-2">
        <section class="panel-card">
          <span class="section-kicker">JPX SHORT SELLING REPORT (${escHtml(shp.disclosed_date || "最新")})</span>
          <h2 class="section-title">機関投資家 空売り残高 注目ランキング</h2>
          <p class="section-sub">JPX公表 ${shp.unique_stocks || 0}銘柄中、報告合計割合が高い上位15銘柄（クリックで通信簿を開く）</p>
          <div style="overflow-x:auto;margin-top:12px;">
            <table class="data-table">
              <thead>
                <tr>
                  <th>銘柄</th>
                  <th class="num">合計空売り</th>
                  <th class="num">機関数</th>
                </tr>
              </thead>
              <tbody>
                ${(shp.top_shorted || [])
                  .map(
                    (it) => `
                    <tr class="scanner-row" data-market-open="${escHtml(it.symbol)}">
                      <td><strong>${escHtml(it.stock_name)}</strong> <span class="mono" style="font-size:0.75rem;color:var(--ink-muted);">${escHtml(it.symbol)}</span></td>
                      <td class="num" style="color:var(--accent-vermilion);font-weight:700;">${Number(it.total_short_pct).toFixed(2)}%</td>
                      <td class="num">${it.institution_count}社</td>
                    </tr>
                  `
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </section>

        <section class="panel-card">
          <span class="section-kicker">JPX EARNINGS CALENDAR (${escHtml(earn.as_of || "最新")})</span>
          <h2 class="section-title">直近の決算発表予定日（東証上場企業）</h2>
          <p class="section-sub">JPX公式スケジュール ${earn.total_scheduled || 0}社から直近予定を表示（クリックで通信簿を開く）</p>
          <div style="overflow-x:auto;margin-top:12px;">
            <table class="data-table">
              <thead>
                <tr>
                  <th>発表予定日</th>
                  <th>銘柄</th>
                  <th>種別</th>
                </tr>
              </thead>
              <tbody>
                ${(earn.upcoming || [])
                  .map(
                    (it) => `
                    <tr class="scanner-row" data-market-open="${escHtml(it.symbol)}">
                      <td class="mono">${escHtml(it.date)}</td>
                      <td><strong>${escHtml(it.name)}</strong> <span class="mono" style="font-size:0.75rem;color:var(--ink-muted);">${escHtml(it.symbol)}</span></td>
                      <td><span class="cat-pill">${escHtml(it.quarter_type || "決算")}</span></td>
                    </tr>
                  `
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </section>
      </div>

      <!-- 4. Top-Down Approach: Leader / Central Bank / Policy -> Theme & Related Stocks -->
      ${(() => {
        const td = ov.topdown_policy || { events: [], themes: [] };
        const themes = td.themes || [];
        const events = td.events || [];
        const ai = getAiConfig();
        const m = ai.model || "gemini-3.5-flash-lite";
        return `
          <section class="panel-card" style="margin-top:18px;">
            <div class="panel-head-row" style="margin-bottom:10px;">
              <div>
                <span class="section-kicker">TOP-DOWN MACRO &amp; POLICY APPROACH (${escHtml(td.as_of || "3時間キャッシュ")})</span>
                <h2 class="section-title">🏛 トップダウンアプローチ（要人発言・大統領令・日銀・政策 → 恩恵銘柄）</h2>
                <p class="section-sub">各国の大統領・首相・財務大臣・日銀・FRBの発言や政策ニュースから注目テーマを抽出し、関連銘柄をワンクリックで通信簿分析できます。</p>
              </div>
              <div class="panel-actions" style="flex-wrap:wrap;">
                ${ai.enabled && ai.enable_macro_fundamental ? `
                  <select id="ai-topdown-model-select" class="select-compact" title="AIトップダウン分析モデル">
                    <option value="gemini-3.5-flash-lite" ${m === "gemini-3.5-flash-lite" ? "selected" : ""}>Flash-Lite</option>
                    <option value="gemini-3.5-flash" ${m === "gemini-3.5-flash" ? "selected" : ""}>Flash</option>
                    <option value="gemini-3.5-pro" ${m === "gemini-3.5-pro" ? "selected" : ""}>Pro</option>
                  </select>
                  <button id="btn-ai-topdown" class="btn-primary" type="button">✨ AIトップダウン深掘り</button>
                ` : ""}
              </div>
            </div>

            <div id="ai-topdown-result" class="ai-result-box hidden"></div>

            <div class="topdown-themes-grid">
              ${themes
                .map(
                  (th) => `
                <div class="topdown-theme-card">
                  <div class="td-head">
                    <strong>${escHtml(th.name)}</strong>
                    <span class="cat-pill">関連ニュース ${th.news_count || 0}件</span>
                  </div>
                  <p class="td-hint">${escHtml(th.impact_hint || "")}</p>
                  <div class="td-stocks-row">
                    ${(th.stocks || [])
                      .map((st) => `<button class="quick-chip td-stock-btn" data-market-open="${escHtml(st.symbol)}" type="button">${escHtml(st.name)} <small class="mono">${escHtml(st.symbol)}</small></button>`)
                      .join("")}
                  </div>
                </div>
              `
                )
                .join("")}
            </div>

            ${
              events.length
                ? `<div style="margin-top:14px;">
                    <div style="font-size:0.8rem;font-weight:700;color:var(--ink-muted);margin-bottom:6px;">📰 直近の要人発言・大統領令・中央銀行ニュース</div>
                    <div class="news-list">
                      ${events
                        .slice(0, 10)
                        .map(
                          (ev) => `
                        <div class="td-event-row">
                          <div style="flex:1;">
                            <a href="${escHtml(ev.url)}" target="_blank" rel="noopener noreferrer" class="news-title" style="display:block;color:var(--ink-primary);text-decoration:none;">${escHtml(ev.title)}</a>
                            <div class="news-meta" style="margin-top:3px;">
                              <span class="cat-pill">${escHtml(ev.theme_name)}</span>
                              <span>${escHtml(ev.source)}</span>
                              <span class="mono">${escHtml(ev.published_at)}</span>
                            </div>
                          </div>
                          <div class="td-event-stocks">
                            ${(ev.related_stocks || [])
                              .slice(0, 3)
                              .map((st) => `<button class="btn-mini" data-market-open="${escHtml(st.symbol)}" type="button">${escHtml(st.name)}</button>`)
                              .join("")}
                          </div>
                        </div>
                      `
                        )
                        .join("")}
                    </div>
                  </div>`
                : ""
            }
          </section>
        `;
      })()}

      <!-- 5. Major Global Investment Banks Analyst Ratings Feed -->
      ${(() => {
        const rt = ov.wallst_ratings || { items: [], firms: [] };
        const firms = rt.firms || [];
        return `
          <section class="panel-card" style="margin-top:18px;">
            <div class="panel-head-row" style="margin-bottom:10px;">
              <div>
                <span class="section-kicker">GLOBAL INVESTMENT BANK RATINGS (${escHtml(rt.as_of || "3時間キャッシュ")})</span>
                <h2 class="section-title">🏦 大手外資系証券 レーティング・買い／売り推奨一覧</h2>
                <p class="section-sub">モルガン・スタンレー、ゴールドマン・サックス、J.P.モルガン、バンク・オブ・アメリカ、シティグループの最新格上げ・格下げ・目標株価ニュース（3時間キャッシュ）。</p>
              </div>
            </div>

            <div class="wallst-filter-row">
              <select id="wallst-firm-filter" class="select-compact">
                <option value="ALL">すべての外資系証券（5社）</option>
                ${firms.map((f) => `<option value="${escHtml(f)}">${escHtml(f)}</option>`).join("")}
              </select>
              <select id="wallst-action-filter" class="select-compact">
                <option value="ALL">すべての判定</option>
                <option value="buy">▲ 買い推奨・格上げのみ</option>
                <option value="sell">▼ 売り・格下げのみ</option>
                <option value="neutral">・ 目標株価・継続</option>
              </select>
              <span id="wallst-count-label" style="font-size:0.78rem;color:var(--ink-muted);margin-left:auto;"></span>
            </div>

            <div id="wallst-ratings-table-wrap" style="overflow-x:auto;margin-top:10px;"></div>
          </section>
        `;
      })()}
    `;

    $("refresh-market-btn")?.addEventListener("click", () => loadMarketOverview(true));

    // Render filterable Wall St ratings table
    const renderWallStTable = () => {
      const wrap = $("wallst-ratings-table-wrap");
      if (!wrap) return;
      const allItems = (ov.wallst_ratings && ov.wallst_ratings.items) || [];
      const fFirm = $("wallst-firm-filter")?.value || "ALL";
      const fAct = $("wallst-action-filter")?.value || "ALL";
      const filtered = allItems.filter((it) => {
        if (fFirm !== "ALL" && it.firm !== fFirm) return false;
        if (fAct !== "ALL" && it.action !== fAct) return false;
        return true;
      });
      if ($("wallst-count-label")) {
        $("wallst-count-label").textContent = `表示: ${filtered.length} / ${allItems.length}件`;
      }
      if (!filtered.length) {
        wrap.innerHTML = `<p style="color:var(--ink-muted);font-size:0.84rem;">該当する外資系証券レーティング記事はありません。</p>`;
        return;
      }
      wrap.innerHTML = `
        <table class="data-table" style="font-size:0.82rem;">
          <thead>
            <tr>
              <th style="width:155px;">証券会社</th>
              <th style="width:110px;">判定</th>
              <th style="width:110px;">銘柄</th>
              <th>ニュース見出し（クリックで元記事）</th>
              <th style="width:115px;">日時</th>
            </tr>
          </thead>
          <tbody>
            ${filtered
              .map(
                (it) => `
              <tr>
                <td><strong>${escHtml(it.firm)}</strong></td>
                <td><span class="tc-pat-badge bias-${it.action === "buy" ? "bullish" : it.action === "sell" ? "bearish" : "neutral"}">${escHtml(it.action_label)}</span></td>
                <td>
                  ${
                    it.symbol
                      ? `<button class="btn-mini" data-market-open="${escHtml(it.symbol)}" type="button" style="font-weight:700;">${escHtml(it.symbol)} 分析</button>`
                      : `<span style="color:var(--ink-muted);font-size:0.75rem;">記事参照</span>`
                  }
                </td>
                <td><a href="${escHtml(it.url)}" target="_blank" rel="noopener noreferrer" style="color:var(--ink-primary);text-decoration:none;">${escHtml(it.title)}</a></td>
                <td class="mono" style="font-size:0.74rem;color:var(--ink-muted);">${escHtml(it.published_at)}</td>
              </tr>
            `
              )
              .join("")}
          </tbody>
        </table>
      `;
      wrap.querySelectorAll("[data-market-open]").forEach((btn) => {
        btn.addEventListener("click", () => loadStockReport(btn.dataset.marketOpen));
      });
    };
    renderWallStTable();
    $("wallst-firm-filter")?.addEventListener("change", renderWallStTable);
    $("wallst-action-filter")?.addEventListener("change", renderWallStTable);

    // AI Top-Down Deep Dive button
    $("btn-ai-topdown")?.addEventListener("click", async () => {
      const out = $("ai-topdown-result");
      if (!out) return;
      const modelOverride = $("ai-topdown-model-select")?.value || "";
      out.classList.remove("hidden");
      out.innerHTML = `<div class="ai-loading">✨ Gemini AI が最新の要人発言・政策・中央銀行ニュースからトップダウン恩恵銘柄を抽出中...</div>`;
      try {
        const res = await apiJson("/api/ai/topdown-analysis", {
          method: "POST",
          body: JSON.stringify({ model_override: modelOverride || null }),
        });
        const d = res.result || {};
        const plays = Array.isArray(d.policy_plays) ? d.policy_plays : [];
        out.innerHTML = `
          <div class="ai-res-head">
            <strong>✨ AI トップダウン政策・マクロ分析</strong>
            <button class="btn-mini" id="close-ai-td-btn" type="button">✕ 閉じる</button>
          </div>
          <p class="ai-main-text"><strong>${escHtml(d.macro_headline || d.raw_text || "")}</strong></p>
          <div class="macro-4-grid">
            ${plays
              .map(
                (p) => `
              <div class="macro-card">
                <div class="macro-card-head">
                  <strong>🏛 ${escHtml(p.theme)}</strong>
                  <span class="cat-pill">${escHtml(p.impact_direction || "")}</span>
                </div>
                <p class="macro-card-sum">${escHtml(p.trigger || "")}</p>
                <div style="font-size:0.76rem;color:var(--ink-muted);margin-bottom:6px;">注目セクター: <strong>${escHtml(p.beneficiary_sectors || "")}</strong></div>
                <div class="td-stocks-row">
                  ${(p.stocks || [])
                    .map((st) => `<button class="quick-chip td-stock-btn" data-ai-td-open="${escHtml(st.symbol)}" type="button" title="${escHtml(st.reason || "")}">${escHtml(st.name)} <small class="mono">${escHtml(st.symbol)}</small></button>`)
                    .join("")}
                </div>
              </div>
            `
              )
              .join("")}
          </div>
          ${d.risk_note ? `<div class="ai-trigger-line">⚠ <strong>今後の政治・金融イベント注意点:</strong> ${escHtml(d.risk_note)}</div>` : ""}
          ${renderAiCostFoot(res.call_usage)}
        `;
        $("close-ai-td-btn")?.addEventListener("click", () => out.classList.add("hidden"));
        out.querySelectorAll("[data-ai-td-open]").forEach((btn) => {
          btn.addEventListener("click", () => loadStockReport(btn.dataset.aiTdOpen));
        });
        loadAiUsage();
      } catch (err) {
        out.innerHTML = `<div class="api-test-msg err">${escHtml(err.message)}</div>`;
      }
    });

    el.querySelectorAll("[data-market-open]").forEach((row) => {
      row.addEventListener("click", () => loadStockReport(row.dataset.marketOpen));
    });
  }

  /* ---------------- Favorites, 100->30 Funnel & Batch Scanner ---------------- */

  const STAGE_META = {
    candidate: { label: "① 候補（100枠）", short: "①候補" },
    researching: { label: "② 深掘り中", short: "②深掘り" },
    shortlist: { label: "③ 厳選（30枠）", short: "③厳選30" },
    holding: { label: "④ 監視・保有", short: "④監視/保有" },
  };

  function buildSnapshotFromReport(r) {
    return {
      checked_at: r.generated_at || new Date().toISOString().slice(0, 16).replace("T", " "),
      price: r.current_price,
      overall_score: r.overall_score,
      overall_grade: r.overall_grade,
      turnaround_score: (r.turnaround_analysis || {}).score ?? 0,
      verdict_label: (r.valuation || {}).verdict_label || "",
    };
  }

  async function loadWatchlist() {
    try {
      state.watchlist = await apiJson("/api/watchlist");
      $("watchlist-count-badge").textContent = String(state.watchlist.length);
      renderWatchlistBar();
    } catch (_) {}
  }

  async function toggleFavorite(report) {
    const existing = state.watchlist.find((w) => w.symbol.toUpperCase() === report.symbol.toUpperCase());
    const nextFav = !(existing && existing.favorite);
    try {
      state.watchlist = await apiJson(`/api/watchlist/${encodeURIComponent(report.symbol)}`, {
        method: "PATCH",
        body: JSON.stringify({
          name: report.name,
          market: report.market,
          favorite: nextFav,
          sector: report.sector || null,
          stock_type: report.stock_type || null,
          price: report.current_price,
          currency: report.currency,
          currency_symbol: report.currency_symbol,
          last_snapshot: existing?.last_snapshot || buildSnapshotFromReport(report),
        }),
      });
      $("watchlist-count-badge").textContent = String(state.watchlist.length);
      showStatus(nextFav ? `★ ${report.name} をお気に入りに登録しました。` : `${report.name} のお気に入りを解除しました。`);
      renderReportCard(report);
      renderWatchlistBar();
    } catch (err) {
      showStatus(err.message, "error");
    }
  }

  async function saveReportMemoAndSnapshot(report, stageOnly = false) {
    const stage = $("report-stage-select")?.value || "candidate";
    const memo = ($("report-memo-input")?.value || "").trim();
    const rawTags = ($("report-tags-input")?.value || "").trim();
    const tags = rawTags
      ? rawTags.split(/[,、\s]+/).map((t) => t.trim()).filter(Boolean).slice(0, 10)
      : [];
    const existing = state.watchlist.find((w) => w.symbol.toUpperCase() === report.symbol.toUpperCase());
    try {
      const patchBody = {
        name: report.name,
        market: report.market,
        stage,
        memo,
        tags,
        sector: report.sector || null,
        stock_type: report.stock_type || null,
        price: report.current_price,
        currency: report.currency,
        currency_symbol: report.currency_symbol,
      };
      if (!stageOnly || !existing?.last_snapshot) {
        patchBody.last_snapshot = buildSnapshotFromReport(report);
      }
      state.watchlist = await apiJson(`/api/watchlist/${encodeURIComponent(report.symbol)}`, {
        method: "PATCH",
        body: JSON.stringify(patchBody),
      });
      $("watchlist-count-badge").textContent = String(state.watchlist.length);
      showStatus(
        stageOnly
          ? `${report.name} の観察段階を「${STAGE_META[stage]?.label || stage}」に更新しました。`
          : `💾 ${report.name} の付箋メモ・今回スナップショットを保存しました（次回比較に使われます）。`
      );
      renderReportCard(report);
      renderWatchlistBar();
    } catch (err) {
      showStatus(err.message, "error");
    }
  }

  async function toggleWatchlist(report) {
    const exists = state.watchlist.some((w) => w.symbol.toUpperCase() === report.symbol.toUpperCase());
    try {
      if (exists) {
        state.watchlist = await apiJson(`/api/watchlist/${encodeURIComponent(report.symbol)}`, { method: "DELETE" });
        showStatus(`${report.name} を管理リストから解除しました。`);
      } else {
        state.watchlist = await apiJson("/api/watchlist", {
          method: "POST",
          body: JSON.stringify({
            symbol: report.symbol,
            name: report.name,
            market: report.market,
            favorite: false,
            stage: "candidate",
            sector: report.sector || null,
            stock_type: report.stock_type || null,
            price: report.current_price,
            currency: report.currency,
            currency_symbol: report.currency_symbol,
            last_snapshot: buildSnapshotFromReport(report),
          }),
        });
        showStatus(`${report.name} を管理リスト（①候補）に追加しました。`);
      }
      $("watchlist-count-badge").textContent = String(state.watchlist.length);
      renderReportCard(report);
      renderWatchlistBar();
    } catch (err) {
      showStatus(err.message, "error");
    }
  }

  function matchesPriceBand(item, band) {
    if (!band || band === "ALL") return true;
    const p = item.price != null ? Number(item.price) : (item.last_snapshot?.price != null ? Number(item.last_snapshot.price) : null);
    if (p == null || Number.isNaN(p)) return false;
    const isJpy = (item.currency || (item.market === "JP" ? "JPY" : "USD")) === "JPY";
    if (band === "under500") return isJpy && p < 500;
    if (band === "500_1500") return isJpy && p >= 500 && p < 1500;
    if (band === "1500_3000") return isJpy && p >= 1500 && p < 3000;
    if (band === "3000_5000") return isJpy && p >= 3000 && p < 5000;
    if (band === "over5000") return isJpy && p >= 5000;
    if (band === "usd_under50") return !isJpy && p < 50;
    if (band === "usd_50_200") return !isJpy && p >= 50 && p < 200;
    if (band === "usd_over200") return !isJpy && p >= 200;
    return true;
  }

  function getFilteredWatchlist() {
    const f = state.favFilters;
    const kw = (f.keyword || "").trim().toLowerCase();
    return state.watchlist.filter((w) => {
      if (f.stage === "FAV" && !w.favorite) return false;
      if (f.stage !== "ALL" && f.stage !== "FAV" && (w.stage || "candidate") !== f.stage) return false;
      if (f.stockType !== "ALL" && (w.stock_type || "") !== f.stockType) return false;
      if (f.sector !== "ALL" && (w.sector || "未分類") !== f.sector) return false;
      if (!matchesPriceBand(w, f.priceBand)) return false;
      if (kw) {
        const hay = `${w.symbol} ${w.name} ${w.sector || ""} ${w.stock_type || ""} ${w.memo || ""} ${(w.tags || []).join(" ")}`.toLowerCase();
        if (!hay.includes(kw)) return false;
      }
      return true;
    });
  }

  function renderWatchlistBar() {
    const bar = $("watchlist-chips-bar");
    if (!bar) return;

    // Update funnel counts
    const setCnt = (id, n) => { const el = $(id); if (el) el.textContent = String(n); };
    setCnt("fcnt-ALL", state.watchlist.length);
    setCnt("fcnt-FAV", state.watchlist.filter((w) => w.favorite).length);
    setCnt("fcnt-candidate", state.watchlist.filter((w) => (w.stage || "candidate") === "candidate").length);
    setCnt("fcnt-researching", state.watchlist.filter((w) => w.stage === "researching").length);
    setCnt("fcnt-shortlist", state.watchlist.filter((w) => w.stage === "shortlist").length);
    setCnt("fcnt-holding", state.watchlist.filter((w) => w.stage === "holding").length);

    // Dynamically populate sector dropdown
    const secSel = $("filter-sector");
    if (secSel) {
      const curSec = state.favFilters.sector || "ALL";
      const sectors = Array.from(new Set(state.watchlist.map((w) => w.sector || "未分類"))).sort();
      secSel.innerHTML = `<option value="ALL">すべての業種 (${sectors.length})</option>` +
        sectors.map((sec) => `<option value="${escHtml(sec)}" ${sec === curSec ? "selected" : ""}>${escHtml(sec)}</option>`).join("");
    }

    const filtered = getFilteredWatchlist();
    if (!state.watchlist.length) {
      bar.innerHTML = `<p style="color:var(--ink-muted);font-size:0.85rem;margin:8px 0;">登録銘柄がありません。個別銘柄の通信簿から「☆ お気に入り」または「＋ リスト追加」を押して登録してください。</p>`;
      return;
    }
    if (!filtered.length) {
      bar.innerHTML = `<p style="color:var(--ink-muted);font-size:0.85rem;margin:8px 0;">現在の絞り込み条件に一致する銘柄はありません（「絞り込み解除」で全件表示）。</p>`;
      return;
    }

    bar.innerHTML = `
      <div class="fav-list-meta">表示中: <strong>${filtered.length}</strong> / ${state.watchlist.length} 銘柄</div>
      <div class="fav-table-wrap">
        <table class="data-table fav-manage-table">
          <thead>
            <tr>
              <th style="width:42px;text-align:center;">★</th>
              <th>銘柄</th>
              <th>市場区分・業種</th>
              <th class="num">確認株価</th>
              <th>観察段階</th>
              <th>前回スコア・付箋メモ</th>
              <th style="width:52px;"></th>
            </tr>
          </thead>
          <tbody>
            ${filtered
              .map((w) => {
                const pVal = w.price != null ? w.price : w.last_snapshot?.price;
                const csym = w.currency_symbol || (w.market === "JP" ? "¥" : "$");
                const cur = w.currency || (w.market === "JP" ? "JPY" : "USD");
                const snap = w.last_snapshot;
                return `
                  <tr>
                    <td style="text-align:center;">
                      <button class="fav-star-btn ${w.favorite ? "is-fav" : ""}" data-toggle-fav="${escHtml(w.symbol)}" type="button" title="お気に入り切替">${w.favorite ? "★" : "☆"}</button>
                    </td>
                    <td>
                      <button class="wl-chip-open fav-name-link" data-open-sym="${escHtml(w.symbol)}" type="button">
                        <strong>${escHtml(w.name)}</strong>
                        <span class="mono" style="font-size:0.76rem;color:var(--ink-muted);margin-left:4px;">${escHtml(w.symbol)}</span>
                      </button>
                      ${(w.tags || []).length ? `<div class="fav-tags-inline">${w.tags.map((t) => `<span class="fav-tag-pill">#${escHtml(t)}</span>`).join("")}</div>` : ""}
                    </td>
                    <td>
                      <span class="type-pill type-${escHtml(w.stock_type === "東証グロース" ? "growth" : w.stock_type === "東証プライム" ? "prime" : w.stock_type === "東証スタンダード" ? "std" : "other")}">${escHtml(w.stock_type || w.market)}</span>
                      ${w.sector ? `<span class="sector-pill-mini">${escHtml(w.sector)}</span>` : ""}
                    </td>
                    <td class="num mono">${pVal != null ? fmtPrice(pVal, csym, cur) : "<span style='color:var(--ink-muted);'>未取得</span>"}</td>
                    <td>
                      <select class="select-compact stage-inline-sel" data-stage-sym="${escHtml(w.symbol)}">
                        ${Object.entries(STAGE_META)
                          .map(([k, m]) => `<option value="${k}" ${(w.stage || "candidate") === k ? "selected" : ""}>${escHtml(m.short)}</option>`)
                          .join("")}
                      </select>
                    </td>
                    <td>
                      ${snap ? `<span class="snap-mini-pill">${escHtml(snap.overall_grade || "")} ${snap.overall_score ?? "—"}点${snap.turnaround_score >= 32 ? ` · 🔥${snap.turnaround_score}` : ""}</span>` : ""}
                      ${w.memo ? `<span class="memo-preview" title="${escHtml(w.memo)}">${escHtml(w.memo)}</span>` : `<span style="color:var(--ink-muted);font-size:0.78rem;">—</span>`}
                    </td>
                    <td style="text-align:right;">
                      <button class="wl-chip-del" data-del-sym="${escHtml(w.symbol)}" type="button" title="リストから削除">✕</button>
                    </td>
                  </tr>
                `;
              })
              .join("")}
          </tbody>
        </table>
      </div>
    `;

    bar.querySelectorAll("[data-open-sym]").forEach((btn) => {
      btn.addEventListener("click", () => loadStockReport(btn.dataset.openSym));
    });
    bar.querySelectorAll("[data-toggle-fav]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const sym = btn.dataset.toggleFav;
        const curItem = state.watchlist.find((x) => x.symbol.toUpperCase() === sym.toUpperCase());
        if (!curItem) return;
        state.watchlist = await apiJson(`/api/watchlist/${encodeURIComponent(sym)}`, {
          method: "PATCH",
          body: JSON.stringify({ favorite: !curItem.favorite }),
        });
        renderWatchlistBar();
      });
    });
    bar.querySelectorAll("[data-stage-sym]").forEach((sel) => {
      sel.addEventListener("change", async () => {
        const sym = sel.dataset.stageSym;
        state.watchlist = await apiJson(`/api/watchlist/${encodeURIComponent(sym)}`, {
          method: "PATCH",
          body: JSON.stringify({ stage: sel.value }),
        });
        renderWatchlistBar();
      });
    });
    bar.querySelectorAll("[data-del-sym]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        state.watchlist = await apiJson(`/api/watchlist/${encodeURIComponent(btn.dataset.delSym)}`, { method: "DELETE" });
        $("watchlist-count-badge").textContent = String(state.watchlist.length);
        renderWatchlistBar();
      });
    });
  }

  async function runBatchScan() {
    const filtered = getFilteredWatchlist();
    const symbols = (filtered.length ? filtered : state.watchlist).map((w) => w.symbol).slice(0, 15);
    if (!symbols.length) {
      showStatus("スキャンする銘柄を登録してください。", "error");
      return;
    }
    $("scanner-loading").classList.remove("hidden");
    $("run-batch-scan-btn").disabled = true;
    try {
      const data = await apiJson("/api/scan", {
        method: "POST",
        body: JSON.stringify({ symbols }),
      });
      renderScannerTable(data.items || []);
    } catch (err) {
      showStatus(err.message, "error");
    } finally {
      $("scanner-loading").classList.add("hidden");
      $("run-batch-scan-btn").disabled = false;
    }
  }

  function renderScannerTable(items) {
    const wrap = $("scanner-results");
    if (!items.length) {
      wrap.innerHTML = `<p style="color:var(--ink-muted);">スキャン結果がありません。</p>`;
      return;
    }
    wrap.innerHTML = `
      <table class="data-table">
        <thead>
          <tr>
            <th>銘柄</th>
            <th class="num">総合評価</th>
            <th>4軸（業/財/指/開）</th>
            <th class="num">現在株価</th>
            <th class="num">買い目安</th>
            <th>買い判定</th>
            <th>3年周期・買い月予測</th>
          </tr>
        </thead>
        <tbody>
          ${items
            .map((it) => {
              const pg = it.pillar_grades || {};
              const gradesStr = ["earnings", "financial", "valuation", "disclosure"]
                .map((k) => `<span class="grade-text-${pg[k]?.grade || "B"}" style="font-weight:800;">${pg[k]?.grade || "-"}</span>`)
                .join(" / ");
              const cycleStr = it.has_2yr_pattern
                ? `<strong style="color:var(--accent-jade);">${it.primary_buy_month}月買い候補</strong> ${it.is_currently_buy_season ? "🔥今月!" : ""} <span class="mono" style="font-size:0.74rem;color:var(--ink-muted);">(r=${it.best_pair_corr?.toFixed(2) ?? "-"})</span>`
                : `<span style="color:var(--ink-muted);">明確な周期なし</span>`;
              return `
                <tr class="scanner-row" data-scan-sym="${escHtml(it.symbol)}">
                  <td><strong>${escHtml(it.flag)} ${escHtml(it.name)}</strong><div class="mono" style="font-size:0.75rem;color:var(--ink-muted);">${escHtml(it.symbol)}</div></td>
                  <td class="num"><span class="grade-text-${escHtml(it.overall_grade)}" style="font-family:var(--font-serif);font-size:1.15rem;font-weight:900;">${escHtml(it.overall_grade)}</span> <span style="font-size:0.8rem;">(${it.overall_score.toFixed(0)})</span></td>
                  <td class="mono">${gradesStr}</td>
                  <td class="num">${fmtPrice(it.current_price, it.currency_symbol, it.currency)}</td>
                  <td class="num" style="color:var(--accent-jade);font-weight:700;">${fmtPrice(it.target_buy_price, it.currency_symbol, it.currency)}</td>
                  <td><span class="sent-pill ${it.verdict_code === "STRONG_BUY" || it.verdict_code === "BUY" ? "sent-positive" : it.verdict_code === "OVERVALUED" ? "sent-negative" : "sent-neutral"}">${escHtml(it.verdict_label)}</span></td>
                  <td>${cycleStr}</td>
                </tr>
              `;
            })
            .join("")}
        </tbody>
      </table>
    `;
    wrap.querySelectorAll("[data-scan-sym]").forEach((row) => {
      row.addEventListener("click", () => loadStockReport(row.dataset.scanSym));
    });
  }

  /* ---------------- Comparison Tray ---------------- */

  function toggleCompare(report) {
    const idx = state.compareList.findIndex((c) => c.symbol.toUpperCase() === report.symbol.toUpperCase());
    if (idx >= 0) {
      state.compareList.splice(idx, 1);
      showStatus(`${report.name} を比較リストから外しました。`);
    } else {
      if (state.compareList.length >= 4) {
        showStatus("比較できるのは最大4銘柄までです。", "error");
        return;
      }
      state.compareList.push(report);
      showStatus(`${report.name} を比較リストに追加しました（現在 ${state.compareList.length}銘柄）。`);
    }
    $("compare-count-badge").textContent = String(state.compareList.length);
    renderReportCard(report);
    renderCompareView();
  }

  function renderCompareView() {
    const el = $("compare-container");
    if (!state.compareList.length) {
      el.innerHTML = `<p style="color:var(--ink-muted);font-size:0.88rem;">まだ比較対象の銘柄がありません。通信簿分析画面で「＋ 比較に追加」ボタンを押すと最大4銘柄を横並び比較できます。</p>`;
      return;
    }
    el.innerHTML = state.compareList
      .map(
        (r) => `
        <div class="compare-card">
          <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;">
            <div>
              <div style="font-size:0.75rem;color:var(--ink-muted);">${escHtml(r.flag)} ${escHtml(r.symbol)}</div>
              <strong style="font-family:var(--font-serif);font-size:1.05rem;">${escHtml(r.name)}</strong>
            </div>
            <span class="grade-text-${escHtml(r.overall_grade)}" style="font-family:var(--font-serif);font-size:1.6rem;font-weight:900;">${escHtml(r.overall_grade)}</span>
          </div>
          <div class="compare-kv"><span>総合スコア</span><strong class="mono">${r.overall_score.toFixed(1)}点 (評定${r.overall_rating_5})</strong></div>
          ${r.pillars.map((p) => `<div class="compare-kv"><span>${escHtml(p.title)}</span><strong class="mono grade-text-${p.grade}">${p.grade} (${p.score.toFixed(0)})</strong></div>`).join("")}
          <div class="compare-kv"><span>現在株価</span><strong class="mono">${fmtPrice(r.current_price, r.currency_symbol, r.currency)}</strong></div>
          <div class="compare-kv"><span>推計適正株価</span><strong class="mono">${fmtPrice(r.valuation.fair_value, r.currency_symbol, r.currency)}</strong></div>
          <div class="compare-kv"><span>買い目安価格</span><strong class="mono" style="color:var(--accent-jade);">${fmtPrice(r.valuation.target_buy_price, r.currency_symbol, r.currency)}</strong></div>
          <div class="compare-kv"><span>買い判定</span><strong>${escHtml(r.valuation.verdict_label)}</strong></div>
          <div class="compare-kv"><span>3年周期・買い月</span><strong>${r.seasonality.has_2yr_pattern ? `${r.seasonality.primary_buy_month}月` : "周期なし"}</strong></div>
          <div style="display:flex;gap:8px;margin-top:6px;">
            <button class="btn-outline" style="flex:1;" data-cmp-open="${escHtml(r.symbol)}" type="button">詳細を見る</button>
            <button class="btn-ghost" data-cmp-del="${escHtml(r.symbol)}" type="button">外す</button>
          </div>
        </div>
      `
      )
      .join("");

    el.querySelectorAll("[data-cmp-open]").forEach((btn) => {
      btn.addEventListener("click", () => loadStockReport(btn.dataset.cmpOpen));
    });
    el.querySelectorAll("[data-cmp-del]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.compareList = state.compareList.filter((c) => c.symbol !== btn.dataset.cmpDel);
        $("compare-count-badge").textContent = String(state.compareList.length);
        renderCompareView();
      });
    });
  }

  /* ---------------- Settings Modal ---------------- */

  async function loadSettings() {
    try {
      const data = await apiJson("/api/settings");
      state.settings = data.settings;
      state.presets = data.presets || [];
      $("quick-preset-select").value = state.settings.preset || "balanced";
      populateSettingsModal();
      loadAiUsage();
    } catch (_) {}
  }

  function populateSettingsModal() {
    const s = state.settings;
    if (!s) return;

    // Presets
    const pc = $("modal-preset-cards");
    pc.innerHTML = state.presets
      .map(
        (p) => `
        <button class="preset-card ${s.preset === p.id ? "selected" : ""}" data-preset-id="${escHtml(p.id)}" type="button">
          <strong>${escHtml(p.name)}</strong>
          <span>${escHtml(p.description)}</span>
        </button>
      `
      )
      .join("");

    pc.querySelectorAll(".preset-card").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pid = btn.dataset.presetId;
        const p = state.presets.find((x) => x.id === pid);
        if (!p) return;
        s.preset = pid;
        $("set-w-earnings").value = p.weights.earnings;
        $("set-w-financial").value = p.weights.financial;
        $("set-w-valuation").value = p.weights.valuation;
        $("set-w-disclosure").value = p.weights.disclosure;
        $("set-per-jp").value = p.target_per_jp;
        $("set-per-us").value = p.target_per_us;
        $("set-per-asia").value = p.target_per_asia;
        $("set-pbr").value = p.target_pbr;
        $("set-roe").value = p.target_roe;
        $("set-div").value = p.target_dividend_yield;
        $("set-mos").value = p.margin_of_safety_pct;
        $("set-dcf-r").value = p.dcf_discount_rate;
        $("set-dcf-g").value = p.dcf_terminal_growth;
        updateWeightLabels();
        pc.querySelectorAll(".preset-card").forEach((b) => b.classList.toggle("selected", b.dataset.presetId === pid));
      });
    });

    // Weights
    const w = s.weights || {};
    $("set-w-earnings").value = w.earnings ?? 30;
    $("set-w-financial").value = w.financial ?? 25;
    $("set-w-valuation").value = w.valuation ?? 25;
    $("set-w-disclosure").value = w.disclosure ?? 20;
    updateWeightLabels();

    // Valuation
    const vr = s.valuation_rules || {};
    $("set-per-jp").value = vr.target_per_jp ?? 15;
    $("set-per-us").value = vr.target_per_us ?? 22;
    $("set-per-asia").value = vr.target_per_asia ?? 14;
    $("set-pbr").value = vr.target_pbr ?? 1.5;
    $("set-roe").value = vr.target_roe ?? 12;
    $("set-div").value = vr.target_dividend_yield ?? 3.5;
    $("set-mos").value = vr.margin_of_safety_pct ?? 15;
    $("set-dcf-r").value = vr.dcf_discount_rate ?? 8.5;
    $("set-dcf-g").value = vr.dcf_terminal_growth ?? 2.0;
    $("set-m-per").checked = vr.enable_per_model !== false;
    $("set-m-pbr").checked = vr.enable_pbr_roe_model !== false;
    $("set-m-graham").checked = vr.enable_graham_model !== false;
    $("set-m-dcf").checked = vr.enable_dcf !== false;
    $("set-m-div").checked = vr.enable_dividend_model !== false;
    $("set-m-analyst").checked = vr.enable_analyst_model !== false;

    // Seasonality
    const sr = s.seasonality_rules || {};
    $("set-sea-corr").value = sr.correlation_threshold ?? 0.45;
    $("set-sea-dir").value = sr.direction_match_threshold ?? 66.7;
    $("set-sea-mode").value = sr.mode || "hybrid";
    updateSeasonalityLabels();

    // Data sources & APIs
    const ds = s.data_sources || {};
    const flags = s.data_source_status || {};
    $("set-ds-yfnews").checked = ds.use_yahoo_news !== false;
    $("set-ds-gnews").checked = ds.use_google_news !== false;
    if ($("set-jquants-apikey")) {
      $("set-jquants-apikey").value = ds.jquants_api_key || ds.jquants_refresh_token || "";
    }
    $("set-edinet-key").value = ds.edinet_api_key || "";
    $("set-finnhub-key").value = ds.finnhub_api_key || "";
    $("set-av-key").value = ds.alpha_vantage_api_key || "";
    if ($("set-gemini-key")) {
      $("set-gemini-key").value = ds.gemini_api_key || "";
    }

    const setBadge = (id, isSet) => {
      const el = $(id);
      if (!el) return;
      el.textContent = isSet ? "設定済" : "未設定";
      el.classList.toggle("configured", Boolean(isSet));
    };
    setBadge("badge-jquants", flags.jquants_api_key_set || flags.jquants_refresh_token_set);
    setBadge("badge-edinet", flags.edinet_api_key_set);
    setBadge("badge-finnhub", flags.finnhub_api_key_set);
    setBadge("badge-alpha", flags.alpha_vantage_api_key_set);
    setBadge("badge-gemini", flags.gemini_api_key_set);

    // AI feature toggles & model
    const ai = s.ai_features || {};
    if ($("set-ai-enabled")) $("set-ai-enabled").checked = ai.enabled !== false;
    if ($("set-ai-f1")) $("set-ai-f1").checked = ai.enable_shikiho_comment !== false;
    if ($("set-ai-f2")) $("set-ai-f2").checked = ai.enable_news_digest !== false;
    if ($("set-ai-f3")) $("set-ai-f3").checked = ai.enable_portfolio_review !== false;
    if ($("set-ai-f4")) $("set-ai-f4").checked = ai.enable_ir_summary !== false;
    if ($("set-ai-f5")) $("set-ai-f5").checked = ai.enable_chart_analysis !== false;
    if ($("set-ai-f6")) $("set-ai-f6").checked = ai.enable_macro_fundamental !== false;
    if ($("set-ai-model")) {
      const mVal = ai.model && ai.model !== "gemini-2.5-flash" && ai.model !== "gemini-2.0-flash" ? ai.model : "gemini-3.5-flash-lite";
      $("set-ai-model").value = mVal;
    }
    if ($("set-ai-usdjpy")) $("set-ai-usdjpy").value = ai.usd_jpy_rate ?? 155;
    syncAiUiVisibility();
  }

  function updateWeightLabels() {
    const e = Number($("set-w-earnings").value);
    const f = Number($("set-w-financial").value);
    const v = Number($("set-w-valuation").value);
    const d = Number($("set-w-disclosure").value);
    $("w-val-earnings").textContent = `${e}%`;
    $("w-val-financial").textContent = `${f}%`;
    $("w-val-valuation").textContent = `${v}%`;
    $("w-val-disclosure").textContent = `${d}%`;
    const total = e + f + v + d;
    $("weight-total-note").textContent = `合計: ${total}%${total !== 100 ? "（自動で100%に正規化）" : ""}`;
  }

  function updateSeasonalityLabels() {
    const corr = Number($("set-sea-corr").value);
    const dir = Number($("set-sea-dir").value);
    const mo = Math.round((dir / 100) * 12);
    $("sea-corr-val").textContent = corr.toFixed(2);
    $("sea-dir-val").textContent = `${dir.toFixed(1)}% (約${mo}/12ヶ月)`;
  }

  async function saveSettingsFromModal() {
    const selectedPresetEl = document.querySelector(".preset-card.selected");
    const payload = {
      preset: selectedPresetEl ? selectedPresetEl.dataset.presetId : state.settings?.preset || "balanced",
      weights: {
        earnings: Number($("set-w-earnings").value),
        financial: Number($("set-w-financial").value),
        valuation: Number($("set-w-valuation").value),
        disclosure: Number($("set-w-disclosure").value),
      },
      valuation_rules: {
        target_per_jp: Number($("set-per-jp").value),
        target_per_us: Number($("set-per-us").value),
        target_per_asia: Number($("set-per-asia").value),
        target_pbr: Number($("set-pbr").value),
        target_roe: Number($("set-roe").value),
        target_dividend_yield: Number($("set-div").value),
        margin_of_safety_pct: Number($("set-mos").value),
        dcf_discount_rate: Number($("set-dcf-r").value),
        dcf_terminal_growth: Number($("set-dcf-g").value),
        enable_per_model: $("set-m-per").checked,
        enable_pbr_roe_model: $("set-m-pbr").checked,
        enable_graham_model: $("set-m-graham").checked,
        enable_dcf: $("set-m-dcf").checked,
        enable_dividend_model: $("set-m-div").checked,
        enable_analyst_model: $("set-m-analyst").checked,
      },
      seasonality_rules: {
        correlation_threshold: Number($("set-sea-corr").value),
        direction_match_threshold: Number($("set-sea-dir").value),
        mode: $("set-sea-mode").value,
      },
      data_sources: {
        use_yahoo_news: $("set-ds-yfnews").checked,
        use_google_news: $("set-ds-gnews").checked,
        jquants_api_key: $("set-jquants-apikey") ? $("set-jquants-apikey").value.trim() : "",
        edinet_api_key: $("set-edinet-key").value.trim(),
        finnhub_api_key: $("set-finnhub-key").value.trim(),
        alpha_vantage_api_key: $("set-av-key").value.trim(),
        gemini_api_key: $("set-gemini-key") ? $("set-gemini-key").value.trim() : "",
      },
      ai_features: {
        enabled: $("set-ai-enabled") ? $("set-ai-enabled").checked : true,
        model: $("set-ai-model") ? $("set-ai-model").value : "gemini-3.5-flash-lite",
        enable_shikiho_comment: $("set-ai-f1") ? $("set-ai-f1").checked : true,
        enable_news_digest: $("set-ai-f2") ? $("set-ai-f2").checked : true,
        enable_portfolio_review: $("set-ai-f3") ? $("set-ai-f3").checked : true,
        enable_ir_summary: $("set-ai-f4") ? $("set-ai-f4").checked : true,
        enable_chart_analysis: $("set-ai-f5") ? $("set-ai-f5").checked : true,
        enable_macro_fundamental: $("set-ai-f6") ? $("set-ai-f6").checked : true,
        usd_jpy_rate: $("set-ai-usdjpy") ? Number($("set-ai-usdjpy").value || 155) : 155,
      },
    };
    try {
      const res = await apiJson("/api/settings", { method: "PUT", body: JSON.stringify(payload) });
      state.settings = res.settings;
      $("quick-preset-select").value = state.settings.preset || "balanced";
      $("settings-modal").classList.add("hidden");
      syncAiUiVisibility();
      loadAiUsage();
      showStatus("詳細設定を保存しました。最新設定で通信簿を再計算します。");
      if (state.currentReport) {
        loadStockReport(state.currentReport.symbol, false);
      }
    } catch (err) {
      showStatus(err.message, "error");
    }
  }

  /* ---------------- Gemini AI Features (1-6) & Cost Tracker ---------------- */

  function getAiConfig() {
    const ai = state.settings?.ai_features || {};
    const flags = state.settings?.data_source_status || {};
    return {
      enabled: ai.enabled !== false,
      model: ai.model || "gemini-3.5-flash-lite",
      enable_shikiho_comment: ai.enable_shikiho_comment !== false,
      enable_news_digest: ai.enable_news_digest !== false,
      enable_portfolio_review: ai.enable_portfolio_review !== false,
      enable_ir_summary: ai.enable_ir_summary !== false,
      enable_chart_analysis: ai.enable_chart_analysis !== false,
      enable_macro_fundamental: ai.enable_macro_fundamental !== false,
      usd_jpy_rate: Number(ai.usd_jpy_rate || 155),
      key_set: Boolean(flags.gemini_api_key_set),
    };
  }

  function syncAiUiVisibility() {
    const ai = getAiConfig();
    const portBtn = $("run-ai-portfolio-btn");
    if (portBtn) {
      portBtn.classList.toggle("hidden", !(ai.enabled && ai.enable_portfolio_review));
    }
    const topCost = $("topbar-ai-cost-btn");
    if (topCost) {
      topCost.classList.toggle("hidden", !ai.enabled);
    }
  }

  function fmtJpyCost(usd, rate = 155) {
    const jpy = Number(usd || 0) * Number(rate || 155);
    if (jpy === 0) return "¥0.0";
    if (jpy < 1) return `¥${jpy.toFixed(2)}`;
    return `¥${jpy.toFixed(1)}`;
  }

  async function loadAiUsage() {
    try {
      const data = await apiJson("/api/ai/usage");
      const rate = Number(data.usd_jpy_rate || 155);
      const mUsage = data.current_month_usage || {};
      if ($("topbar-ai-cost-val")) {
        $("topbar-ai-cost-val").textContent = fmtJpyCost(mUsage.cost_usd || 0, rate);
      }
      renderAiUsageDashboard(data);
    } catch (_) {}
  }

  function renderAiUsageDashboard(data) {
    const box = $("ai-usage-dashboard");
    if (!box || !data) return;
    const u = data.usage || {};
    const m = data.current_month_usage || {};
    const rate = Number(data.usd_jpy_rate || 155);
    const labels = data.feature_labels || {};
    const byFeat = u.by_feature || {};
    const logs = u.recent_logs || [];

    box.innerHTML = `
      <div class="ai-kpi-grid">
        <div class="ai-kpi-card">
          <span class="ai-kpi-label">今月 (${escHtml(data.current_month || "")}) の推定費用</span>
          <strong class="ai-kpi-val">${fmtJpyCost(m.cost_usd || 0, rate)}</strong>
          <small class="mono">$${Number(m.cost_usd || 0).toFixed(4)} · ${m.calls || 0}回</small>
        </div>
        <div class="ai-kpi-card">
          <span class="ai-kpi-label">今月のトークン数</span>
          <strong class="ai-kpi-val">${Number((m.input_tokens || 0) + (m.output_tokens || 0)).toLocaleString("ja-JP")}</strong>
          <small class="mono">入力 ${Number(m.input_tokens || 0).toLocaleString("ja-JP")} / 出力 ${Number(m.output_tokens || 0).toLocaleString("ja-JP")}</small>
        </div>
        <div class="ai-kpi-card">
          <span class="ai-kpi-label">累計推定費用</span>
          <strong class="ai-kpi-val">${fmtJpyCost(u.total_cost_usd || 0, rate)}</strong>
          <small class="mono">$${Number(u.total_cost_usd || 0).toFixed(4)} · 計${u.total_calls || 0}回</small>
        </div>
      </div>

      ${
        Object.keys(byFeat).length
          ? `<div style="margin-top:12px;">
              <div style="font-size:0.78rem;font-weight:700;color:var(--ink-muted);margin-bottom:4px;">機能別の利用内訳</div>
              <table class="data-table" style="font-size:0.8rem;">
                <thead><tr><th>機能</th><th class="num">回数</th><th class="num">入力Tok</th><th class="num">出力Tok</th><th class="num">推定費用</th></tr></thead>
                <tbody>
                  ${Object.entries(byFeat)
                    .map(
                      ([k, v]) => `
                    <tr>
                      <td>${escHtml(labels[k] || k)}</td>
                      <td class="num mono">${v.calls || 0}</td>
                      <td class="num mono">${Number(v.input_tokens || 0).toLocaleString("ja-JP")}</td>
                      <td class="num mono">${Number(v.output_tokens || 0).toLocaleString("ja-JP")}</td>
                      <td class="num mono"><strong>${fmtJpyCost(v.cost_usd || 0, rate)}</strong></td>
                    </tr>
                  `
                    )
                    .join("")}
                </tbody>
              </table>
            </div>`
          : `<p style="font-size:0.8rem;color:var(--ink-muted);margin-top:8px;">まだAI分析の実行履歴はありません。</p>`
      }

      ${
        logs.length
          ? `<div style="margin-top:12px;max-height:180px;overflow-y:auto;">
              <div style="font-size:0.78rem;font-weight:700;color:var(--ink-muted);margin-bottom:4px;">直近の実行ログ（最大25件）</div>
              <table class="data-table" style="font-size:0.76rem;">
                <thead><tr><th>日時</th><th>機能</th><th>対象</th><th>モデル</th><th class="num">推定費用</th></tr></thead>
                <tbody>
                  ${logs
                    .map(
                      (l) => `
                    <tr>
                      <td class="mono">${escHtml(l.timestamp)}</td>
                      <td>${escHtml(l.feature_label || l.feature)}</td>
                      <td class="mono">${escHtml(l.symbol)}</td>
                      <td class="mono">${escHtml(l.model)}</td>
                      <td class="num mono">${fmtJpyCost(l.cost_usd || 0, rate)}</td>
                    </tr>
                  `
                    )
                    .join("")}
                </tbody>
              </table>
            </div>`
          : ""
      }
    `;
  }

  function renderAiCostFoot(callUsage) {
    if (!callUsage) return "";
    return `<div class="ai-call-cost-foot mono">モデル: ${escHtml(callUsage.model)} · 入力 ${Number(callUsage.input_tokens || 0).toLocaleString("ja-JP")} / 出力 ${Number(callUsage.output_tokens || 0).toLocaleString("ja-JP")} tokens · 今回推定費用: <strong>約¥${Number(callUsage.cost_jpy || 0).toFixed(2)}</strong> ($${Number(callUsage.cost_usd || 0).toFixed(5)})</div>`;
  }

  async function runAiShikiho(r) {
    const out = $("ai-report-result");
    if (!out) return;
    out.classList.remove("hidden");
    out.innerHTML = `<div class="ai-loading">✨ Gemini AI が四季報風コメント＆変化点シナリオを作成中...</div>`;
    try {
      const ctx = {
        symbol: r.symbol,
        name: r.name,
        stock_type: r.stock_type,
        sector: r.sector,
        current_price: r.current_price,
        currency: r.currency,
        market_cap: r.market_cap_formatted,
        overall_grade: r.overall_grade,
        overall_score: r.overall_score,
        pillars: (r.pillars || []).map((p) => ({ title: p.title, grade: p.grade, score: p.score, summary: p.summary })),
        valuation: {
          verdict: r.valuation?.verdict_label,
          fair_value: r.valuation?.fair_value,
          target_buy_price: r.valuation?.target_buy_price,
        },
        turnaround: r.turnaround_analysis,
        shikiho_sheet: r.shikiho_sheet,
        recent_news: (r.news_disclosures || []).slice(0, 6).map((n) => n.title),
      };
      const res = await apiJson("/api/ai/shikiho-comment", {
        method: "POST",
        body: JSON.stringify({ symbol: r.symbol, report_context: ctx }),
      });
      const d = res.result || {};
      const tags = Array.isArray(d.headline_tags) ? d.headline_tags : [];
      out.innerHTML = `
        <div class="ai-res-head">
          <strong>✨ ① AI 四季報風コメント＆変化点シナリオ</strong>
          <div>${tags.map((t) => `<span class="ai-shikiho-tag">${escHtml(t)}</span>`).join("")}</div>
        </div>
        <p class="ai-main-text">${escHtml(d.shikiho_comment || d.raw_text || "")}</p>
        <div class="ai-two-col">
          <div class="ai-sub-box good"><strong>▲ 注目変化点・上振れシナリオ</strong><p>${escHtml(d.bull_scenario || "—")}</p></div>
          <div class="ai-sub-box risk"><strong>▼ 崩れるリスク・撤退確認ライン</strong><p>${escHtml(d.bear_risk || "—")}</p></div>
        </div>
        ${d.watch_trigger ? `<div class="ai-trigger-line">🎯 <strong>次回決算の最重要KPI:</strong> ${escHtml(d.watch_trigger)}</div>` : ""}
        ${renderAiCostFoot(res.call_usage)}
      `;
      saveSymAiResult(r, "shikiho", d);
      loadAiUsage();
    } catch (err) {
      out.innerHTML = `<div class="api-test-msg err">${escHtml(err.message)}</div>`;
    }
  }

  async function runAiNewsDigest(r) {
    const out = $("ai-report-result");
    if (!out) return;
    out.classList.remove("hidden");
    out.innerHTML = `<div class="ai-loading">📰 Gemini AI がニュース・開示を仕分け＆ノイズ除去中...</div>`;
    try {
      const res = await apiJson("/api/ai/news-digest", {
        method: "POST",
        body: JSON.stringify({ symbol: r.symbol, name: r.name, news: r.news_disclosures || [] }),
      });
      const d = res.result || {};
      const items = Array.isArray(d.material_items) ? d.material_items : [];
      out.innerHTML = `
        <div class="ai-res-head">
          <strong>📰 ② AI ニュース・開示 深掘り＆ノイズ除去</strong>
          <span class="cat-pill">ノイズ除外: ${d.noise_filtered_count ?? 0}件${d.key_theme ? ` · 主軸: ${escHtml(d.key_theme)}` : ""}</span>
        </div>
        <p class="ai-main-text">${escHtml(d.overall_tone || d.raw_text || "")}</p>
        <div class="ai-material-list">
          ${items
            .map(
              (m) => `
            <div class="ai-mat-item sent-${escHtml(m.impact || "neutral")}">
              <span class="sent-pill sent-${escHtml(m.impact || "neutral")}">${m.impact === "positive" ? "好材料" : m.impact === "negative" ? "懸念" : "中立"}</span>
              <div><strong>${escHtml(m.title)}</strong><div style="font-size:0.8rem;color:var(--ink-secondary);">${escHtml(m.reason)}</div></div>
            </div>
          `
            )
            .join("")}
        </div>
        ${renderAiCostFoot(res.call_usage)}
      `;
      saveSymAiResult(r, "news_digest", d);
      loadAiUsage();
    } catch (err) {
      out.innerHTML = `<div class="api-test-msg err">${escHtml(err.message)}</div>`;
    }
  }

  async function runAiPortfolioReview() {
    const out = $("ai-portfolio-result");
    if (!out) return;
    const filtered = getFilteredWatchlist();
    const targets = filtered.length ? filtered : state.watchlist;
    if (!targets.length) {
      showStatus("総評対象の銘柄を登録してください。", "error");
      return;
    }
    const label = `${STAGE_META[state.favFilters.stage]?.label || (state.favFilters.stage === "FAV" ? "★お気に入り" : "全登録銘柄")} / ${state.favFilters.stockType} / ${state.favFilters.sector}`;
    out.classList.remove("hidden");
    out.innerHTML = `<div class="ai-loading">✨ Gemini AI が ${targets.length}銘柄のポートフォリオ構成と変化点を総評中...</div>`;
    try {
      const res = await apiJson("/api/ai/portfolio-review", {
        method: "POST",
        body: JSON.stringify({ filter_label: label, items: targets }),
      });
      const d = res.result || {};
      const warns = Array.isArray(d.balance_warnings) ? d.balance_warnings : [];
      const picks = Array.isArray(d.top_watch_picks) ? d.top_watch_picks : [];
      const acts = Array.isArray(d.next_actions) ? d.next_actions : [];
      out.innerHTML = `
        <div class="ai-res-head">
          <strong>✨ ③ AI ポートフォリオ総評（${targets.length}銘柄）</strong>
          <button class="btn-mini" id="close-ai-port-btn" type="button">✕ 閉じる</button>
        </div>
        <p class="ai-main-text">${escHtml(d.summary || d.raw_text || "")}</p>
        <div class="ai-two-col">
          <div class="ai-sub-box good">
            <strong>🔥 今月重点チェックの変化点トップ3</strong>
            <ul style="margin:6px 0 0 16px;font-size:0.82rem;">
              ${picks.map((p) => `<li><button class="wl-chip-open fav-name-link" data-ai-open="${escHtml(p.symbol)}" type="button"><strong>${escHtml(p.name || p.symbol)}</strong> (${escHtml(p.symbol)})</button>: ${escHtml(p.reason)}</li>`).join("")}
            </ul>
          </div>
          <div class="ai-sub-box risk">
            <strong>⚖ バランス偏り診断 ＆ 次アクション</strong>
            <ul style="margin:6px 0 0 16px;font-size:0.82rem;">
              ${warns.map((w) => `<li>⚠ ${escHtml(w)}</li>`).join("")}
              ${acts.map((a) => `<li>→ ${escHtml(a)}</li>`).join("")}
            </ul>
          </div>
        </div>
        ${renderAiCostFoot(res.call_usage)}
      `;
      $("close-ai-port-btn")?.addEventListener("click", () => out.classList.add("hidden"));
      out.querySelectorAll("[data-ai-open]").forEach((btn) => {
        btn.addEventListener("click", () => loadStockReport(btn.dataset.aiOpen));
      });
      loadAiUsage();
    } catch (err) {
      out.innerHTML = `<div class="api-test-msg err">${escHtml(err.message)}</div>`;
    }
  }

  async function runAiIrSummary(r) {
    const out = $("ai-report-result");
    if (!out) return;
    const textContent = ($("ai-ir-textarea")?.value || "").trim();
    const pdfFile = $("ai-ir-pdf-file")?.files?.[0] || null;
    let pdfBase64 = "";
    if (pdfFile) {
      if (pdfFile.size > 6 * 1024 * 1024) {
        showStatus("PDFファイルは6MB以内にしてください。", "error");
        return;
      }
      pdfBase64 = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result || ""));
        reader.onerror = () => reject(new Error("PDF読込に失敗しました"));
        reader.readAsDataURL(pdfFile);
      });
    }
    if (!pdfBase64 && textContent.length < 20) {
      showStatus("決算短信・IRテキストを20文字以上貼り付けるか、PDFを選択してください。", "error");
      return;
    }
    out.classList.remove("hidden");
    out.innerHTML = `<div class="ai-loading">📄 Gemini AI が決算短信・IR資料を要点整理中...</div>`;
    try {
      const res = await apiJson("/api/ai/ir-summary", {
        method: "POST",
        body: JSON.stringify({ symbol: r.symbol, name: r.name, text_content: textContent, pdf_base64: pdfBase64 }),
      });
      const d = res.result || {};
      const drivers = Array.isArray(d.earnings_drivers) ? d.earnings_drivers : [];
      const sugTags = Array.isArray(d.suggested_tags) ? d.suggested_tags : [];
      out.innerHTML = `
        <div class="ai-res-head">
          <strong>📄 ④ AI 決算短信・IR資料 要約</strong>
          ${d.suggested_memo ? `<button id="btn-apply-ir-memo" class="btn-mini btn-save-snap" type="button">💾 付箋メモ＆タグへ転記</button>` : ""}
        </div>
        <p class="ai-main-text"><strong>${escHtml(d.headline || d.raw_text || "")}</strong></p>
        ${drivers.length ? `<ul style="margin:6px 0 8px 18px;font-size:0.84rem;">${drivers.map((x) => `<li>${escHtml(x)}</li>`).join("")}</ul>` : ""}
        <div class="ai-two-col">
          <div class="ai-sub-box good"><strong>📈 会社計画の強気度・進捗</strong><p>${escHtml(d.guidance_stance || "—")}</p></div>
          <div class="ai-sub-box"><strong>🔍 次四半期の注目点</strong><p>${escHtml(d.next_quarter_focus || "—")}</p></div>
        </div>
        ${d.suggested_memo ? `<div class="ai-trigger-line">📝 <strong>付箋メモ案:</strong> ${escHtml(d.suggested_memo)} ${sugTags.map((t) => `<span class="fav-tag-pill">#${escHtml(t)}</span>`).join(" ")}</div>` : ""}
        ${renderAiCostFoot(res.call_usage)}
      `;
      $("btn-apply-ir-memo")?.addEventListener("click", () => {
        if ($("report-memo-input")) $("report-memo-input").value = d.suggested_memo || "";
        if ($("report-tags-input") && sugTags.length) $("report-tags-input").value = sugTags.join(", ");
        saveReportMemoAndSnapshot(r);
      });
      saveSymAiResult(r, "ir_summary", d);
      loadAiUsage();
    } catch (err) {
      out.innerHTML = `<div class="api-test-msg err">${escHtml(err.message)}</div>`;
    }
  }

  let _activeTechChartCtrl = null;

  async function loadTechnicalChart(r) {
    const mountEl = $("tech-chart-mount");
    if (!mountEl || !window.KabuTechChart) return;
    _activeTechChartCtrl = null;
    try {
      const data = await apiJson(`/api/technical/${encodeURIComponent(r.symbol)}`);
      if (!state.currentReport || state.currentReport.symbol !== r.symbol) return;
      _activeTechChartCtrl = window.KabuTechChart.mount(mountEl, data, {
        currencySymbol: r.currency_symbol,
        currency: r.currency,
      });
    } catch (err) {
      mountEl.innerHTML = `<div class="api-test-msg err">詳細チャート読込エラー: ${escHtml(err.message)}</div>`;
    }
  }

  async function runAiChartAnalysis(r) {
    const out = $("ai-chart-result");
    if (!out) return;
    const activeTf = _activeTechChartCtrl ? _activeTechChartCtrl.getTimeframe() : "3m";
    const modelOverride = $("ai-chart-model-select")?.value || "";
    out.classList.remove("hidden");
    out.innerHTML = `<div class="ai-loading">✨ Gemini AI (${escHtml(modelOverride || getAiConfig().model)}) が全6時間軸＋未来6期間（翌日〜200日）を分析中...</div>`;
    try {
      const res = await apiJson("/api/ai/chart-analysis", {
        method: "POST",
        body: JSON.stringify({
          symbol: r.symbol,
          name: r.name,
          currency: r.currency,
          active_tf: activeTf,
          model_override: modelOverride || null,
        }),
      });
      const d = res.result || {};
      const tfRows = Array.isArray(d.timeframe_table) ? d.timeframe_table : [];
      const forecasts = Array.isArray(d.price_forecasts) ? d.price_forecasts : [];
      const aiLines = Array.isArray(d.ai_lines) ? d.ai_lines : [];
      const keyPats = Array.isArray(d.key_patterns) ? d.key_patterns : [];
      const wl = d.watch_levels || {};

      // Overlay AI lines AND 6-horizon future trajectory onto the live interactive chart!
      if (_activeTechChartCtrl) {
        if (_activeTechChartCtrl.setAiOverlay) {
          _activeTechChartCtrl.setAiOverlay(aiLines, forecasts);
        } else if (aiLines.length) {
          _activeTechChartCtrl.setAiLines(aiLines);
        }
      }

      const dirBadge = (dir) =>
        dir === "up"
          ? `<span class="tc-pat-badge bias-bullish">▲ 上昇予想</span>`
          : dir === "down"
            ? `<span class="tc-pat-badge bias-bearish">▼ 下落予想</span>`
            : `<span class="tc-pat-badge bias-neutral">▶ 横ばい・レンジ</span>`;

      out.innerHTML = `
        <div class="ai-res-head">
          <strong>✨ ⑤ AI チャート分析（全6時間軸 ＋ 未来予想＆AIライン描画済）</strong>
          <span class="tc-pat-badge bias-${d.trend_bias === "bullish" ? "bullish" : d.trend_bias === "bearish" ? "bearish" : "neutral"}">${escHtml(d.overall_trend || "—")}</span>
        </div>
        <p class="ai-main-text">${escHtml(d.summary || d.raw_text || "")}</p>

        ${
          forecasts.length
            ? `<div style="margin:10px 0;">
                <div style="font-size:0.8rem;font-weight:700;color:var(--accent-indigo);margin-bottom:4px;">🔮 未来6期間 AI方向性＆価格帯予想（トレンド・出来高・RSI・MACD総合判定）</div>
                <div style="overflow-x:auto;">
                  <table class="data-table" style="font-size:0.8rem;">
                    <thead>
                      <tr>
                        <th>期間（SMA対応）</th>
                        <th>方向性</th>
                        <th class="num">予想目安価格</th>
                        <th class="num">想定レンジ</th>
                        <th>確度</th>
                        <th>テクニカル根拠</th>
                      </tr>
                    </thead>
                    <tbody>
                      ${forecasts
                        .map(
                          (f) => `
                        <tr>
                          <td><strong>${escHtml(f.label || f.horizon)}</strong></td>
                          <td>${dirBadge(f.direction)}</td>
                          <td class="num mono"><strong>${fmtPrice(f.target_price, r.currency_symbol, r.currency)}</strong></td>
                          <td class="num mono" style="font-size:0.75rem;">${fmtPrice(f.range_low, r.currency_symbol, r.currency)} 〜 ${fmtPrice(f.range_high, r.currency_symbol, r.currency)}</td>
                          <td><span class="cat-pill">${escHtml(f.confidence || "中")}</span></td>
                          <td style="font-size:0.78rem;">${escHtml(f.reason || "")}</td>
                        </tr>
                      `
                        )
                        .join("")}
                    </tbody>
                  </table>
                </div>
              </div>`
            : ""
        }

        ${
          tfRows.length
            ? `<div style="overflow-x:auto;margin:8px 0;">
                <div style="font-size:0.8rem;font-weight:700;color:var(--ink-muted);margin-bottom:4px;">📊 全6時間軸テクニカル傾向</div>
                <table class="data-table" style="font-size:0.8rem;">
                  <thead><tr><th>時間軸</th><th>トレンド</th><th>主要シグナル（GC/DC/パターン）</th><th>AI解説</th></tr></thead>
                  <tbody>
                    ${tfRows
                      .map(
                        (row) => `
                      <tr>
                        <td><strong>${escHtml(row.label || row.tf)}</strong></td>
                        <td><span class="cat-pill">${escHtml(row.trend || "—")}</span></td>
                        <td>${escHtml(row.signal || "—")}</td>
                        <td>${escHtml(row.note || "—")}</td>
                      </tr>
                    `
                      )
                      .join("")}
                  </tbody>
                </table>
              </div>`
            : ""
        }

        <div class="ai-two-col">
          <div class="ai-sub-box good">
            <strong>📐 AIがチャート上へ描画した重要ライン（${aiLines.length}本）</strong>
            <ul style="margin:6px 0 0 16px;font-size:0.8rem;">
              ${aiLines.map((l) => `<li><strong>${escHtml(l.label || l.type)}</strong>: ${escHtml(l.reason || "")}</li>`).join("") || "<li>ライン候補なし</li>"}
            </ul>
          </div>
          <div class="ai-sub-box">
            <strong>🎯 注目価格帯 ＆ パターン解説</strong>
            <div style="font-size:0.8rem;margin-top:4px;line-height:1.55;">
              ${wl.breakout_up ? `<div>▲ 上抜け注目: <strong>${escHtml(wl.breakout_up)}</strong></div>` : ""}
              ${wl.support_hold ? `<div>🛡 下値支持・押し目: <strong>${escHtml(wl.support_hold)}</strong></div>` : ""}
              ${wl.invalidation ? `<div>⚠ 崩れ警戒ライン: <strong>${escHtml(wl.invalidation)}</strong></div>` : ""}
              ${keyPats.length ? `<ul style="margin:6px 0 0 16px;">${keyPats.map((p) => `<li>${escHtml(p)}</li>`).join("")}</ul>` : ""}
            </div>
          </div>
        </div>
        ${renderAiCostFoot(res.call_usage)}
      `;
      saveSymAiResult(r, "chart_analysis", d);
      loadAiUsage();
    } catch (err) {
      out.innerHTML = `<div class="api-test-msg err">${escHtml(err.message)}</div>`;
    }
  }

  async function runAiMacroFundamental(r) {
    const out = $("ai-report-result");
    if (!out) return;
    out.classList.remove("hidden");
    out.innerHTML = `<div class="ai-loading">🌍 Gemini AI が「ファンダメンタル・業界動向・経済指標・政治社会要因」の4切り口で深掘り分析中...</div>`;
    try {
      const ctx = {
        symbol: r.symbol,
        name: r.name,
        market: r.market,
        stock_type: r.stock_type,
        sector: r.sector,
        industry: r.industry,
        currency: r.currency,
        current_price: r.current_price,
        market_cap: r.market_cap_formatted,
        overall_grade: r.overall_grade,
        overall_score: r.overall_score,
        company_summary: (r.company_summary || "").slice(0, 700),
        pillars: (r.pillars || []).map((p) => ({ title: p.title, grade: p.grade, score: p.score, summary: p.summary })),
        annual_trends: (r.annual_trends || []).slice(-3),
        recent_news: (r.news_disclosures || []).slice(0, 6).map((n) => n.title),
      };
      const res = await apiJson("/api/ai/macro-fundamental", {
        method: "POST",
        body: JSON.stringify({ symbol: r.symbol, context: ctx }),
      });
      const d = res.result || {};
      const cardHtml = (icon, title, obj) => {
        if (!obj) return "";
        const pts = Array.isArray(obj.points) ? obj.points : [];
        return `
          <div class="macro-card">
            <div class="macro-card-head">
              <strong>${icon} ${title}</strong>
              ${obj.rating ? `<span class="cat-pill">${escHtml(obj.rating)}</span>` : ""}
            </div>
            <p class="macro-card-sum">${escHtml(obj.summary || "")}</p>
            ${pts.length ? `<ul class="macro-pts">${pts.map((p) => `<li>${escHtml(p)}</li>`).join("")}</ul>` : ""}
          </div>
        `;
      };
      const events = Array.isArray(d.key_watch_events) ? d.key_watch_events : [];
      out.innerHTML = `
        <div class="ai-res-head">
          <strong>🌍 ⑥ AI ファンダメンタル・業界・経済指標・政治社会 4軸分析</strong>
        </div>
        <p class="ai-main-text"><strong>${escHtml(d.headline || d.raw_text || "")}</strong></p>
        <div class="macro-4-grid">
          ${cardHtml("📊", "① ファンダメンタル分析", d.fundamental)}
          ${cardHtml("🏭", "② 業界の状況・構造変化", d.industry)}
          ${cardHtml("💹", "③ 経済指標（金利・為替・景気）", d.economy)}
          ${cardHtml("🏛", "④ 政治的・社会的要因", d.political_social)}
        </div>
        ${events.length ? `<div class="ai-trigger-line">🗓 <strong>今後3〜6か月の重要監視イベント:</strong> ${events.map((e) => `<span class="fav-tag-pill">${escHtml(e)}</span>`).join(" ")}</div>` : ""}
        ${renderAiCostFoot(res.call_usage)}
      `;
      saveSymAiResult(r, "macro_fundamental", d);
      loadAiUsage();
    } catch (err) {
      out.innerHTML = `<div class="api-test-msg err">${escHtml(err.message)}</div>`;
    }
  }

  /* ---------------- Feature 7: Holistic AI Re-Evaluation ---------------- */

  function saveSymAiResult(r, key, data) {
    if (!r || !r.symbol) return;
    if (!state.aiResults[r.symbol]) state.aiResults[r.symbol] = {};
    state.aiResults[r.symbol][key] = data;
    refreshAiReevalStatus(r);
  }

  function refreshAiReevalStatus(r) {
    if (!r || !r.symbol) return;
    const bag = state.aiResults[r.symbol] || {};
    document.querySelectorAll("#ai-reeval-status-pills [data-ai-pill]").forEach((el) => {
      const k = el.dataset.aiPill;
      const done = Boolean(bag[k]);
      el.classList.toggle("done", done);
      const base = el.textContent.replace(" ✓", "");
      el.textContent = done ? `${base} ✓` : base;
    });
    if (bag.holistic) {
      renderHolisticReevalResult(r, bag.holistic, bag.holistic_usage || null);
    }
  }

  function renderHolisticReevalResult(r, d, callUsage) {
    const out = $("ai-holistic-result");
    if (!out || !d) return;
    out.classList.remove("hidden");

    const qScore = Number(r.overall_score || 0);
    const aiScore = Number(d.ai_score != null ? d.ai_score : qScore);
    const delta = d.score_delta != null ? Number(d.score_delta) : aiScore - qScore;
    const deltaStr = `${delta >= 0 ? "+" : ""}${delta.toFixed(1)}点`;
    const deltaCls = delta > 0.5 ? "pos" : delta < -0.5 ? "neg" : "flat";
    const aiGrade = d.ai_grade || r.overall_grade || "B";
    const biasCls = d.reeval_bias === "bullish" ? "bullish" : d.reeval_bias === "bearish" ? "bearish" : "neutral";

    // Also update Masthead live AI badge at the top of the report card!
    const mastBadge = $("masthead-ai-reeval-badge");
    if (mastBadge) {
      mastBadge.classList.remove("hidden");
      mastBadge.innerHTML = `
        <span>⚡ AI時事・チャート統合再評価:</span>
        <span class="grade-text-${escHtml(aiGrade)}" style="font-size:1rem;">${escHtml(aiGrade)}ランク (${aiScore.toFixed(1)}点)</span>
        <span class="holistic-delta-pill ${deltaCls}">定量比 ${deltaStr}</span>
        <span style="color:var(--ink-secondary);font-weight:600;">${escHtml(d.reeval_verdict_label || "")}</span>
      `;
    }

    const fi = d.factor_impacts || {};
    const sc = d.scenarios || {};
    const beyond = Array.isArray(d.beyond_numbers) ? d.beyond_numbers : [];
    const fCard = (icon, title, obj) => {
      if (!obj) return "";
      return `
        <div class="macro-card">
          <div class="macro-card-head">
            <strong>${icon} ${title}</strong>
            <span class="cat-pill">${escHtml(obj.impact || "中立")}${obj.delta_hint ? ` (${escHtml(obj.delta_hint)})` : ""}</span>
          </div>
          <p class="macro-card-sum">${escHtml(obj.note || "")}</p>
        </div>
      `;
    };

    out.innerHTML = `
      <div class="ai-res-head">
        <strong>⚡ ⑦ AI全分析統合・再評価レポート（ニュース・時事・チャート込み）</strong>
        <span class="tc-pat-badge bias-${biasCls}">${escHtml(d.reeval_verdict_label || "再評価完了")}</span>
      </div>

      <div class="holistic-hero-row">
        <div class="holistic-score-compare">
          <div class="holistic-score-box">
            <span class="holistic-score-lbl">従来の定量評価（業績・財務・PER等）</span>
            <span class="holistic-score-val grade-text-${escHtml(r.overall_grade)}">${escHtml(r.overall_grade)} · ${qScore.toFixed(1)}点</span>
          </div>
          <span style="font-size:1.2rem;font-weight:800;color:var(--ink-muted);">➔</span>
          <div class="holistic-score-box after">
            <span class="holistic-score-lbl">✨ AI統合再評価（ニュース・時事・チャート込）</span>
            <span class="holistic-score-val grade-text-${escHtml(aiGrade)}">${escHtml(aiGrade)} · ${aiScore.toFixed(1)}点</span>
          </div>
          <span class="holistic-delta-pill ${deltaCls}">定量比 ${deltaStr}</span>
        </div>
      </div>

      <p class="ai-main-text"><strong>${escHtml(d.headline || d.raw_text || "")}</strong></p>

      ${
        beyond.length
          ? `<div class="ai-sub-box good" style="margin-bottom:10px;">
              <strong>🔎 財務数値（自己資本・ROE・PER・業績）だけでは見えない現在地・変化</strong>
              <ul style="margin:6px 0 0 18px;font-size:0.82rem;line-height:1.55;">
                ${beyond.map((b) => `<li>${escHtml(b)}</li>`).join("")}
              </ul>
            </div>`
          : ""
      }

      <div class="macro-4-grid">
        ${fCard("📰", "個別ニュース・材料", fi.news)}
        ${fCard("🌍", "時事・政治・金融政策", fi.current_affairs)}
        ${fCard("📈", "チャート・出来高/POC", fi.chart_supply)}
        ${fCard("⚖️", "定量評価とのギャップ", fi.quant_gap)}
      </div>

      <div class="holistic-scenarios-grid">
        <div class="holistic-sc-card bull">
          <strong style="color:var(--accent-jade);">▲ 強気シナリオ（上振れ）</strong>
          <div style="font-weight:700;margin:4px 0;">${escHtml(sc.bull?.target_hint || "—")}</div>
          <div style="color:var(--ink-secondary);">${escHtml(sc.bull?.trigger || "")}</div>
        </div>
        <div class="holistic-sc-card base">
          <strong style="color:var(--accent-indigo);">▶ ベースシナリオ（標準）</strong>
          <div style="font-weight:700;margin:4px 0;">${escHtml(sc.base?.target_hint || "—")}</div>
          <div style="color:var(--ink-secondary);">${escHtml(sc.base?.trigger || "")}</div>
        </div>
        <div class="holistic-sc-card bear">
          <strong style="color:var(--accent-vermilion);">▼ 警戒シナリオ（下振れ）</strong>
          <div style="font-weight:700;margin:4px 0;">${escHtml(sc.bear?.target_hint || "—")}</div>
          <div style="color:var(--ink-secondary);">${escHtml(sc.bear?.trigger || "")}</div>
        </div>
      </div>

      ${d.next_action_note ? `<div class="ai-trigger-line" style="margin-top:10px;">🎯 <strong>今後の最優先チェックポイント:</strong> ${escHtml(d.next_action_note)}</div>` : ""}
      ${callUsage ? renderAiCostFoot(callUsage) : ""}
    `;
  }

  async function runAiHolisticReeval(r) {
    const out = $("ai-holistic-result");
    if (!out) return;
    out.classList.remove("hidden");

    const autoRunMissing = Boolean($("chk-ai-autorun-all")?.checked);
    const bag = state.aiResults[r.symbol] || {};

    try {
      // Optional 1-click auto-run of missing ② news, ⑥ macro/current affairs, ⑤ chart analysis
      if (autoRunMissing) {
        const ai = getAiConfig();
        if (!bag.news_digest && ai.enable_news_digest) {
          out.innerHTML = `<div class="ai-loading">⚡ ステップ 1/4: ② AIニュース深掘りを実行中...</div>`;
          await runAiNewsDigest(r);
        }
        if (!bag.macro_fundamental && ai.enable_macro_fundamental) {
          out.innerHTML = `<div class="ai-loading">⚡ ステップ 2/4: ⑥ ファンダ・業界・経済・政治社会を実行中...</div>`;
          await runAiMacroFundamental(r);
        }
        if (!bag.chart_analysis && ai.enable_chart_analysis) {
          out.innerHTML = `<div class="ai-loading">⚡ ステップ 3/4: ⑤ AIチャート分析（多時間軸＋未来6期間予想）を実行中...</div>`;
          await runAiChartAnalysis(r);
        }
      }

      const latestBag = state.aiResults[r.symbol] || {};
      const priorAnalyses = {};
      for (const k of ["shikiho", "news_digest", "ir_summary", "chart_analysis", "macro_fundamental"]) {
        if (latestBag[k]) priorAnalyses[k] = latestBag[k];
      }
      const doneCount = Object.keys(priorAnalyses).length;
      out.innerHTML = `<div class="ai-loading">⚡ Gemini AI が定量通信簿・最新ニュース・現在の時事/政策・テクニカル${doneCount > 0 ? `＋実行済AI分析(${doneCount}種)` : ""}をすべて統合して再評価中...</div>`;

      const baseReport = {
        symbol: r.symbol,
        name: r.name,
        market: r.market,
        stock_type: r.stock_type,
        sector: r.sector,
        industry: r.industry,
        currency: r.currency,
        current_price: r.current_price,
        market_cap: r.market_cap_formatted,
        quant_overall_grade: r.overall_grade,
        quant_overall_score: r.overall_score,
        pillars: (r.pillars || []).map((p) => ({ title: p.title, grade: p.grade, score: p.score, summary: p.summary })),
        valuation: {
          verdict_label: r.valuation?.verdict_label,
          fair_value: r.valuation?.fair_value,
          target_buy_price: r.valuation?.target_buy_price,
          strong_buy_price: r.valuation?.strong_buy_price,
        },
        turnaround: r.turnaround_analysis ? { label: r.turnaround_analysis.label, score: r.turnaround_analysis.score, headline: r.turnaround_analysis.headline } : null,
      };

      const res = await apiJson("/api/ai/holistic-reeval", {
        method: "POST",
        body: JSON.stringify({
          symbol: r.symbol,
          base_report: baseReport,
          recent_news: (r.news_disclosures || []).slice(0, 14).map((n) => ({
            title: n.title,
            category: n.category_label || n.category,
            sentiment: n.sentiment,
            published_at: n.published_at,
          })),
          prior_ai_analyses: priorAnalyses,
        }),
      });

      const d = res.result || {};
      if (!state.aiResults[r.symbol]) state.aiResults[r.symbol] = {};
      state.aiResults[r.symbol].holistic = d;
      state.aiResults[r.symbol].holistic_usage = res.call_usage;
      renderHolisticReevalResult(r, d, res.call_usage);
      loadAiUsage();
    } catch (err) {
      out.innerHTML = `<div class="api-test-msg err">${escHtml(err.message)}</div>`;
    }
  }

  /* ---------------- Event Wiring & Boot ---------------- */

  function bindEvents() {
    // Nav tabs
    document.querySelectorAll(".nav-tab").forEach((btn) => {
      btn.addEventListener("click", () => switchView(btn.dataset.view));
    });

    $("brand-logo").addEventListener("click", () => switchView("report"));

    // Theme toggle
    $("theme-toggle-btn").addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme");
      applyTheme(cur === "night" ? "editorial" : "night");
    });

    // Quick preset selector
    $("quick-preset-select").addEventListener("change", async (e) => {
      const preset = e.target.value;
      try {
        const res = await apiJson("/api/settings", { method: "PUT", body: JSON.stringify({ preset }) });
        state.settings = res.settings;
        populateSettingsModal();
        showStatus(`評価スタイルを「${e.target.selectedOptions[0].textContent}」に切り替えました。`);
        if (state.currentReport) loadStockReport(state.currentReport.symbol, false);
      } catch (err) {
        showStatus(err.message, "error");
      }
    });

    // Market filter pills
    document.querySelectorAll(".market-pill").forEach((pill) => {
      pill.addEventListener("click", () => {
        state.marketFilter = pill.dataset.market;
        document.querySelectorAll(".market-pill").forEach((p) => p.classList.toggle("active", p === pill));
        const q = $("stock-search-input").value.trim();
        if (q) fetchSearchSuggestions(q);
      });
    });

    // Search form & autocomplete
    const input = $("stock-search-input");
    input.addEventListener("input", () => {
      clearTimeout(state.searchDebounce);
      state.searchDebounce = setTimeout(() => fetchSearchSuggestions(input.value), 180);
    });
    input.addEventListener("focus", () => {
      if (input.value.trim()) fetchSearchSuggestions(input.value);
    });
    input.addEventListener("blur", () => {
      setTimeout(() => $("search-dropdown").classList.add("hidden"), 180);
    });
    input.addEventListener("keydown", (e) => {
      const dd = $("search-dropdown");
      if (dd.classList.contains("hidden") || !state.searchResults.length) return;
      if (e.key === "ArrowDown") {
        e.preventDefault();
        state.searchFocusIdx = (state.searchFocusIdx + 1) % state.searchResults.length;
        renderSearchDropdown();
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        state.searchFocusIdx = (state.searchFocusIdx - 1 + state.searchResults.length) % state.searchResults.length;
        renderSearchDropdown();
      } else if (e.key === "Enter" && state.searchFocusIdx >= 0) {
        e.preventDefault();
        const sym = state.searchResults[state.searchFocusIdx].symbol;
        input.value = sym;
        dd.classList.add("hidden");
        loadStockReport(sym);
      } else if (e.key === "Escape") {
        dd.classList.add("hidden");
      }
    });

    $("stock-search-form").addEventListener("submit", (e) => {
      e.preventDefault();
      loadStockReport(input.value);
    });

    // Quick stock chips
    document.querySelectorAll(".quick-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        const sym = chip.dataset.symbol;
        input.value = sym;
        loadStockReport(sym);
      });
    });

    // Scanner, Favorites Funnel & Compare buttons
    $("run-batch-scan-btn").addEventListener("click", runBatchScan);
    $("run-ai-portfolio-btn")?.addEventListener("click", runAiPortfolioReview);
    $("clear-compare-btn").addEventListener("click", () => {
      state.compareList = [];
      $("compare-count-badge").textContent = "0";
      renderCompareView();
    });

    document.querySelectorAll("#funnel-stage-tabs .funnel-tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        state.favFilters.stage = tab.dataset.stage;
        document.querySelectorAll("#funnel-stage-tabs .funnel-tab").forEach((t) => t.classList.toggle("active", t === tab));
        renderWatchlistBar();
      });
    });
    $("filter-stock-type")?.addEventListener("change", (e) => {
      state.favFilters.stockType = e.target.value;
      renderWatchlistBar();
    });
    $("filter-sector")?.addEventListener("change", (e) => {
      state.favFilters.sector = e.target.value;
      renderWatchlistBar();
    });
    $("filter-price-band")?.addEventListener("change", (e) => {
      state.favFilters.priceBand = e.target.value;
      renderWatchlistBar();
    });
    $("filter-keyword")?.addEventListener("input", (e) => {
      state.favFilters.keyword = e.target.value;
      renderWatchlistBar();
    });
    $("reset-fav-filters-btn")?.addEventListener("click", () => {
      state.favFilters = { stage: "ALL", stockType: "ALL", sector: "ALL", priceBand: "ALL", keyword: "" };
      document.querySelectorAll("#funnel-stage-tabs .funnel-tab").forEach((t) => t.classList.toggle("active", t.dataset.stage === "ALL"));
      if ($("filter-stock-type")) $("filter-stock-type").value = "ALL";
      if ($("filter-sector")) $("filter-sector").value = "ALL";
      if ($("filter-price-band")) $("filter-price-band").value = "ALL";
      if ($("filter-keyword")) $("filter-keyword").value = "";
      renderWatchlistBar();
    });

    // Settings Modal
    const openSettingsTab = (tabName = null) => {
      populateSettingsModal();
      loadAiUsage();
      $("settings-modal").classList.remove("hidden");
      if (tabName) {
        document.querySelectorAll(".modal-tab").forEach((t) => t.classList.toggle("active", t.dataset.stab === tabName));
        document.querySelectorAll(".stab-pane").forEach((p) => {
          const active = p.id === `stab-${tabName}`;
          p.classList.toggle("active", active);
          p.classList.toggle("hidden", !active);
        });
      }
    };
    $("open-settings-btn").addEventListener("click", () => openSettingsTab());
    $("topbar-ai-cost-btn")?.addEventListener("click", () => openSettingsTab("ai"));
    $("btn-refresh-ai-usage")?.addEventListener("click", () => loadAiUsage());
    $("btn-reset-ai-usage")?.addEventListener("click", async () => {
      if (!confirm("AI利用履歴・費用カウンターをリセットしますか？")) return;
      try {
        await apiJson("/api/ai/usage/reset", { method: "POST" });
        await loadAiUsage();
        showStatus("AI利用履歴・費用カウンターをリセットしました。");
      } catch (err) {
        showStatus(err.message, "error");
      }
    });
    const closeModal = () => $("settings-modal").classList.add("hidden");
    $("close-settings-btn").addEventListener("click", closeModal);
    $("cancel-settings-btn").addEventListener("click", closeModal);
    $("settings-modal").addEventListener("click", (e) => {
      if (e.target === $("settings-modal")) closeModal();
    });

    document.querySelectorAll(".modal-tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        const target = tab.dataset.stab;
        document.querySelectorAll(".modal-tab").forEach((t) => t.classList.toggle("active", t === tab));
        document.querySelectorAll(".stab-pane").forEach((p) => {
          const active = p.id === `stab-${target}`;
          p.classList.toggle("active", active);
          p.classList.toggle("hidden", !active);
        });
      });
    });

    ["set-w-earnings", "set-w-financial", "set-w-valuation", "set-w-disclosure"].forEach((id) => {
      $(id).addEventListener("input", updateWeightLabels);
    });
    ["set-sea-corr", "set-sea-dir"].forEach((id) => {
      $(id).addEventListener("input", updateSeasonalityLabels);
    });

    $("save-settings-btn").addEventListener("click", saveSettingsFromModal);
    $("reset-settings-btn").addEventListener("click", async () => {
      try {
        const res = await apiJson("/api/settings/reset", { method: "POST" });
        state.settings = res.settings;
        populateSettingsModal();
        showStatus("評価・買値・周期性設定を初期値にリセットしました。");
      } catch (err) {
        showStatus(err.message, "error");
      }
    });

    // External API Test Buttons
    document.querySelectorAll("[data-test-api]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const provider = btn.dataset.testApi;
        const msgEl = $(`test-msg-${provider}`);
        msgEl.className = "api-test-msg";
        msgEl.textContent = "接続テスト中（まず現在の入力を保存します）...";
        // Save current API inputs first
        await apiJson("/api/settings", {
          method: "PUT",
          body: JSON.stringify({
            data_sources: {
              jquants_api_key: $("set-jquants-apikey") ? $("set-jquants-apikey").value.trim() : "",
              edinet_api_key: $("set-edinet-key").value.trim(),
              finnhub_api_key: $("set-finnhub-key").value.trim(),
              alpha_vantage_api_key: $("set-av-key").value.trim(),
              gemini_api_key: $("set-gemini-key") ? $("set-gemini-key").value.trim() : "",
            },
          }),
        });
        const res = await apiJson(`/api/settings/test-api/${provider}`, { method: "POST" });
        msgEl.className = `api-test-msg ${res.ok ? "ok" : "err"}`;
        msgEl.textContent = res.message;
        await loadSettings();
      });
    });
    // Admin User Management Modal
    $("open-admin-btn")?.addEventListener("click", async () => {
      $("admin-modal").classList.remove("hidden");
      await loadAdminUsers();
    });
    const closeAdminModal = () => $("admin-modal")?.classList.add("hidden");
    $("close-admin-btn")?.addEventListener("click", closeAdminModal);
    $("close-admin-footer-btn")?.addEventListener("click", closeAdminModal);
    $("admin-modal")?.addEventListener("click", (e) => {
      if (e.target === $("admin-modal")) closeAdminModal();
    });

    $("admin-add-user-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const email = $("admin-new-email").value.trim();
      const note = $("admin-new-note").value.trim();
      if (!email) return;
      $("admin-add-submit-btn").disabled = true;
      try {
        const res = await apiJson("/api/admin/allowed-users", {
          method: "POST",
          body: JSON.stringify({ email, note }),
        });
        state.allowedUsers = res.users || [];
        renderAdminUsers();
        $("admin-new-email").value = "";
        $("admin-new-note").value = "";
        showStatus(`${email} を利用許可リストに追加しました。`);
      } catch (err) {
        showStatus(err.message, "error");
      } finally {
        $("admin-add-submit-btn").disabled = false;
      }
    });

    // Auth Gate buttons
    $("google-signin-btn")?.addEventListener("click", handleGoogleSignIn);
    $("signout-btn")?.addEventListener("click", handleSignOut);
    $("auth-denied-signout-btn")?.addEventListener("click", handleSignOut);
    $("auth-retry-check-btn")?.addEventListener("click", async () => {
      if (state.firebaseUser) {
        await verifyAuthorizedSession(state.firebaseUser);
      }
    });
  }

  /* ---------------- Firebase Auth & Admin Allowlist ---------------- */

  function showAuthPanel(panelName) {
    const gate = $("auth-gate");
    const shell = $("app-shell");
    if (!gate || !shell) return;
    if (panelName === "authorized") {
      gate.classList.add("hidden");
      shell.classList.remove("hidden");
      return;
    }
    shell.classList.add("hidden");
    gate.classList.remove("hidden");
    ["loading", "login", "denied"].forEach((p) => {
      $(`auth-state-${p}`)?.classList.toggle("hidden", p !== panelName);
    });
  }

  function showAuthError(msg, showFallback = false) {
    const box = $("auth-error-box");
    if (box) {
      box.textContent = msg;
      box.classList.remove("hidden");
    }
    if (showFallback) {
      showBrowserSignInFallback();
    }
  }

  function showBrowserSignInFallback() {
    const fb = $("auth-browser-fallback");
    const link = $("auth-open-browser-link");
    if (!fb || !link) return;
    const standaloneUrl = new URL(window.location.href);
    if (standaloneUrl.hostname === "127.0.0.1") {
      standaloneUrl.hostname = "localhost";
    }
    link.href = standaloneUrl.toString();
    fb.classList.remove("hidden");
  }

  async function handleGoogleSignIn() {
    if (!state.firebaseAuth || !state.firebaseSdk) return;
    // Normalize 127.0.0.1 -> localhost before signInWithPopup
    const standaloneUrl = new URL(window.location.href);
    if (standaloneUrl.hostname === "127.0.0.1") {
      standaloneUrl.hostname = "localhost";
      window.location.replace(standaloneUrl.toString());
      return;
    }
    $("auth-error-box")?.classList.add("hidden");
    const btn = $("google-signin-btn");
    btn.disabled = true;
    try {
      const provider = new state.firebaseSdk.GoogleAuthProvider();
      provider.setCustomParameters({ prompt: "select_account" });
      await state.firebaseSdk.signInWithPopup(state.firebaseAuth, provider);
    } catch (err) {
      const code = err?.code || "";
      if (
        code === "auth/popup-blocked" ||
        code === "auth/popup-closed-by-user" ||
        code === "auth/cancelled-popup-request" ||
        code === "auth/unauthorized-domain"
      ) {
        showAuthError(`ログインウィンドウが開けませんでした (${code})。下のボタンから別タブで開いてお試しください。`, true);
      } else {
        showAuthError(`ログインに失敗しました: ${err?.message || code}`);
      }
    } finally {
      btn.disabled = false;
    }
  }

  async function handleSignOut() {
    if (state.firebaseAuth && state.firebaseSdk) {
      await state.firebaseSdk.signOut(state.firebaseAuth);
    }
    state.firebaseUser = null;
    state.userProfile = null;
    state.currentReport = null;
    state.compareList = [];
    $("compare-count-badge").textContent = "0";
    $("report-content").classList.add("hidden");
    $("report-empty").classList.remove("hidden");
    if (state.authRequired) {
      showAuthPanel("login");
    }
  }

  async function verifyAuthorizedSession(fbUser) {
    state.firebaseUser = fbUser;
    showAuthPanel("loading");
    try {
      const me = await apiJson("/api/me");
      state.userProfile = me;
      if (!me.authorized) {
        $("denied-email-display").textContent = me.email || fbUser.email || "";
        showAuthPanel("denied");
        return;
      }
      // Authorized!
      $("user-account-chip")?.classList.remove("hidden");
      $("user-email-label").textContent = me.email;
      $("open-admin-btn")?.classList.toggle("hidden", !me.is_admin);
      showAuthPanel("authorized");
      await Promise.all([loadSettings(), loadWatchlist()]);
    } catch (err) {
      showAuthPanel("login");
      showAuthError(err.message || "認証確認に失敗しました。再度ログインしてください。");
    }
  }

  async function loadAdminUsers() {
    const listEl = $("admin-users-list");
    listEl.innerHTML = `<p style="color:var(--ink-muted);font-size:0.84rem;">許可ユーザー一覧を読み込み中...</p>`;
    try {
      const res = await apiJson("/api/admin/allowed-users");
      state.allowedUsers = res.users || [];
      renderAdminUsers();
    } catch (err) {
      listEl.innerHTML = `<p style="color:var(--accent-vermilion);font-size:0.84rem;">${escHtml(err.message)}</p>`;
    }
  }

  function renderAdminUsers() {
    const listEl = $("admin-users-list");
    if (!state.allowedUsers.length) {
      listEl.innerHTML = `<p style="color:var(--ink-muted);font-size:0.84rem;">登録ユーザーはいません。</p>`;
      return;
    }
    listEl.innerHTML = state.allowedUsers
      .map(
        (u) => `
        <div class="admin-user-row">
          <div>
            <div class="mono" style="font-weight:700;font-size:0.86rem;">${escHtml(u.email)}</div>
            <div style="font-size:0.76rem;color:var(--ink-muted);margin-top:2px;">
              <span class="cat-pill">${u.role === "admin" ? "管理者" : "許可ユーザー"}</span>
              ${u.note ? ` · ${escHtml(u.note)}` : ""}
              ${u.created_at ? ` · 登録 ${escHtml(u.created_at)}` : ""}
            </div>
          </div>
          ${
            u.locked
              ? `<span style="font-size:0.75rem;color:var(--ink-muted);">変更不可</span>`
              : `<button class="btn-mini" style="color:var(--accent-vermilion);" data-del-user="${escHtml(u.email)}" type="button">削除</button>`
          }
        </div>
      `
      )
      .join("");

    listEl.querySelectorAll("[data-del-user]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const em = btn.dataset.delUser;
        if (!confirm(`${em} の利用許可を取り消しますか？`)) return;
        try {
          const res = await apiJson(`/api/admin/allowed-users/${encodeURIComponent(em)}`, { method: "DELETE" });
          state.allowedUsers = res.users || [];
          renderAdminUsers();
          showStatus(`${em} を許可リストから削除しました。`);
        } catch (err) {
          showStatus(err.message, "error");
        }
      });
    });
  }

  async function init() {
    applyTheme(localStorage.getItem("kabu_theme") || "editorial");
    bindEvents();

    // Check whether Firebase Auth is enabled on this deployment
    try {
      const cfgResp = await fetch("/api/firebase-config").then((r) => r.json());
      state.authRequired = Boolean(cfgResp.auth_required && cfgResp.firebase_config);

      if (!state.authRequired) {
        showAuthPanel("authorized");
        await Promise.all([loadSettings(), loadWatchlist()]);
        return;
      }

      // Auth required -> show auth gate and initialize Firebase Web SDK v11
      showAuthPanel("loading");
      if (window.self !== window.top) {
        showBrowserSignInFallback();
      }
      const [fbAppMod, fbAuthMod] = await Promise.all([
        import("https://www.gstatic.com/firebasejs/11.1.0/firebase-app.js"),
        import("https://www.gstatic.com/firebasejs/11.1.0/firebase-auth.js"),
      ]);
      const fbApp = fbAppMod.initializeApp(cfgResp.firebase_config);
      const fbAuth = fbAuthMod.getAuth(fbApp);
      state.firebaseAuth = fbAuth;
      state.firebaseSdk = fbAuthMod;

      fbAuthMod.onAuthStateChanged(fbAuth, async (user) => {
        if (!user) {
          state.firebaseUser = null;
          state.userProfile = null;
          showAuthPanel("login");
          return;
        }
        await verifyAuthorizedSession(user);
      });
    } catch (err) {
      showAuthPanel("login");
      showAuthError(`認証初期化エラー: ${err.message}`);
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
