/* ==========================================================================
   KabuTechChart — Interactive SVG Candlestick Technical Chart
   Trend (SMA/EMA/Ichimoku), Volatility (Bollinger Bands/ATR), RSI/MACD,
   Drawing Tools (Trendline, H-Line, Fib Retracement, Fib Fan, Fib Arc),
   Pattern Badges, and AI Chart Line Overlays
   ========================================================================== */

window.KabuTechChart = (() => {
  const TF_ORDER = [
    { key: "2w", label: "2週間" },
    { key: "1m", label: "1か月" },
    { key: "3m", label: "3か月" },
    { key: "6m", label: "6か月" },
    { key: "1d", label: "日足(1年)" },
    { key: "1w", label: "週足(3年)" },
  ];

  const FIB_LEVELS = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0];

  function esc(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtP(v, csym, cur) {
    if (v == null || Number.isNaN(Number(v))) return "—";
    const d = cur === "JPY" || cur === "KRW" || cur === "IDR" ? 0 : 2;
    return `${csym}${Number(v).toLocaleString("ja-JP", { minimumFractionDigits: d, maximumFractionDigits: d })}`;
  }

  function mount(containerEl, techData, opts = {}) {
    if (!containerEl || !techData || !techData.timeframes) return null;
    const csym = opts.currencySymbol || "¥";
    const cur = opts.currency || "JPY";

    const st = {
      tf: "3m",
      showSma: true,
      showEma: false,
      showIchi: false,
      showBB: true,
      showAutoLines: true,
      subMode: "vol", // vol | rsi | macd | atr
      tool: "cursor", // cursor | trendline | hline | fib_retrace | fib_fan | fib_arc
      showAutoFibRetrace: false,
      showAutoFibFan: false,
      showAutoFibArc: false,
      pendingPoint: null, // { idx, price }
      drawings: [], // user-drawn shapes
      aiLines: [], // AI-drawn lines
    };

    function getActiveTfData() {
      return techData.timeframes[st.tf] || techData.timeframes["3m"] || Object.values(techData.timeframes)[0];
    }

    function render() {
      const tfData = getActiveTfData();
      const candles = tfData?.candles || [];
      const ind = tfData?.indicators || {};
      const sum = tfData?.summary || {};
      if (!candles.length) {
        containerEl.innerHTML = `<p style="color:var(--ink-muted);">詳細チャートデータがありません。</p>`;
        return;
      }

      const W = 940;
      const mainH = 330;
      const subH = 95;
      const H = mainH + subH + 30;
      const padL = 14;
      const padR = 76;
      const padT = 18;
      const padB = 24;
      const plotW = W - padL - padR;
      const plotH = mainH - padT - padB;
      const n = candles.length;

      // Compute visible Y range
      let yMin = Infinity;
      let yMax = -Infinity;
      for (let i = 0; i < n; i++) {
        yMin = Math.min(yMin, candles[i].low);
        yMax = Math.max(yMax, candles[i].high);
        if (st.showBB) {
          if (ind.bb?.u2?.[i] != null) yMax = Math.max(yMax, ind.bb.u2[i]);
          if (ind.bb?.l2?.[i] != null) yMin = Math.min(yMin, ind.bb.l2[i]);
        }
        if (st.showIchi) {
          if (ind.ichimoku?.span_a?.[i] != null) { yMax = Math.max(yMax, ind.ichimoku.span_a[i]); yMin = Math.min(yMin, ind.ichimoku.span_a[i]); }
          if (ind.ichimoku?.span_b?.[i] != null) { yMax = Math.max(yMax, ind.ichimoku.span_b[i]); yMin = Math.min(yMin, ind.ichimoku.span_b[i]); }
        }
      }
      if (!Number.isFinite(yMin) || !Number.isFinite(yMax) || yMax <= yMin) {
        yMin = 0; yMax = 100;
      }
      const padY = (yMax - yMin) * 0.08;
      yMin -= padY;
      yMax += padY;

      const xOf = (idx) => padL + ((idx + 0.5) / n) * plotW;
      const yOf = (price) => padT + (1 - (price - yMin) / (yMax - yMin)) * plotH;
      const idxFromX = (x) => Math.max(0, Math.min(n - 1, Math.round(((x - padL) / plotW) * n - 0.5)));
      const priceFromY = (y) => yMin + (1 - (y - padT) / plotH) * (yMax - yMin);

      // Grid lines (Y)
      const yGrid = [0, 0.25, 0.5, 0.75, 1]
        .map((t) => {
          const p = yMin + (1 - t) * (yMax - yMin);
          const y = padT + t * plotH;
          return `
            <line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" stroke="var(--border)" stroke-dasharray="2 3" opacity="0.7" />
            <text x="${W - padR + 6}" y="${(y + 4).toFixed(1)}" fill="var(--ink-muted)" font-size="10" font-family="var(--font-mono)">${esc(fmtP(p, csym, cur))}</text>
          `;
        })
        .join("");

      // X axis labels
      const xStep = Math.max(1, Math.floor(n / 6));
      let xTicks = "";
      for (let i = 0; i < n; i += xStep) {
        const x = xOf(i);
        xTicks += `<text x="${x.toFixed(1)}" y="${mainH - 6}" text-anchor="middle" fill="var(--ink-muted)" font-size="10" font-family="var(--font-mono)">${esc(candles[i].date.slice(2))}</text>`;
      }

      // Line series helper
      const polyPath = (arr, color, width = 1.4, dash = "") => {
        if (!arr) return "";
        let d = "";
        let started = false;
        for (let i = 0; i < n; i++) {
          const v = arr[i];
          if (v == null) { started = false; continue; }
          const x = xOf(i).toFixed(1);
          const y = yOf(v).toFixed(1);
          d += started ? ` L ${x} ${y}` : ` M ${x} ${y}`;
          started = true;
        }
        return d ? `<path d="${d}" fill="none" stroke="${color}" stroke-width="${width}" ${dash ? `stroke-dasharray="${dash}"` : ""} />` : "";
      };

      // Ichimoku cloud
      let ichiSvg = "";
      if (st.showIchi && ind.ichimoku) {
        const sa = ind.ichimoku.span_a || [];
        const sb = ind.ichimoku.span_b || [];
        let ptsA = [];
        let ptsB = [];
        for (let i = 0; i < n; i++) {
          if (sa[i] != null && sb[i] != null) {
            ptsA.push(`${xOf(i).toFixed(1)},${yOf(sa[i]).toFixed(1)}`);
            ptsB.unshift(`${xOf(i).toFixed(1)},${yOf(sb[i]).toFixed(1)}`);
          }
        }
        if (ptsA.length >= 2) {
          ichiSvg += `<polygon points="${ptsA.join(" ")} ${ptsB.join(" ")}" fill="rgba(99,102,241,0.12)" />`;
        }
        ichiSvg += polyPath(ind.ichimoku.tenkan, "#f59e0b", 1.2);
        ichiSvg += polyPath(ind.ichimoku.kijun, "#8b5cf6", 1.3);
      }

      // Bollinger Bands
      let bbSvg = "";
      if (st.showBB && ind.bb) {
        const u2 = ind.bb.u2 || [];
        const l2 = ind.bb.l2 || [];
        let ptsU = [];
        let ptsL = [];
        for (let i = 0; i < n; i++) {
          if (u2[i] != null && l2[i] != null) {
            ptsU.push(`${xOf(i).toFixed(1)},${yOf(u2[i]).toFixed(1)}`);
            ptsL.unshift(`${xOf(i).toFixed(1)},${yOf(l2[i]).toFixed(1)}`);
          }
        }
        if (ptsU.length >= 2) {
          bbSvg += `<polygon points="${ptsU.join(" ")} ${ptsL.join(" ")}" fill="rgba(14,165,233,0.08)" />`;
        }
        bbSvg += polyPath(ind.bb.u2, "#0ea5e9", 1.1, "3 2");
        bbSvg += polyPath(ind.bb.l2, "#0ea5e9", 1.1, "3 2");
        bbSvg += polyPath(ind.bb.u1, "#38bdf8", 0.9, "2 3");
        bbSvg += polyPath(ind.bb.l1, "#38bdf8", 0.9, "2 3");
        bbSvg += polyPath(ind.bb.mid, "#0284c7", 1.2);
      }

      // SMA / EMA
      let maSvg = "";
      if (st.showSma) {
        maSvg += polyPath(ind.sma5, "#f97316", 1.3);
        maSvg += polyPath(ind.sma25, "#16a34a", 1.5);
        maSvg += polyPath(ind.sma75, "#7c3aed", 1.5);
        maSvg += polyPath(ind.sma200, "#475569", 1.6, "5 3");
      }
      if (st.showEma) {
        maSvg += polyPath(ind.ema12, "#ec4899", 1.3, "3 2");
        maSvg += polyPath(ind.ema26, "#0d9488", 1.3, "3 2");
      }

      // Candlesticks (Japanese style: Bullish = Red #dc2626, Bearish = Blue #2563eb)
      const candleW = Math.max(2, Math.min(12, (plotW / n) * 0.68));
      const candlesSvg = candles
        .map((c, i) => {
          const x = xOf(i);
          const yO = yOf(c.open);
          const yC = yOf(c.close);
          const yH = yOf(c.high);
          const yL = yOf(c.low);
          const bull = c.close >= c.open;
          const col = bull ? "#dc2626" : "#2563eb";
          const top = Math.min(yO, yC);
          const bh = Math.max(1.2, Math.abs(yC - yO));
          return `
            <line x1="${x.toFixed(1)}" y1="${yH.toFixed(1)}" x2="${x.toFixed(1)}" y2="${yL.toFixed(1)}" stroke="${col}" stroke-width="1.2" />
            <rect x="${(x - candleW / 2).toFixed(1)}" y="${top.toFixed(1)}" width="${candleW.toFixed(1)}" height="${bh.toFixed(1)}" fill="${col}" rx="0.5" />
          `;
        })
        .join("");

      // Auto Lines (Support / Resistance / Neckline / Trendline)
      let linesSvg = "";
      if (st.showAutoLines && Array.isArray(sum.auto_lines)) {
        for (const ln of sum.auto_lines) {
          const x1 = xOf(Math.max(0, Math.min(n - 1, ln.idx_start ?? 0)));
          const x2 = xOf(Math.max(0, Math.min(n - 1, ln.idx_end ?? n - 1)));
          const y1 = yOf(ln.price_start);
          const y2 = yOf(ln.price_end);
          const col = ln.type === "support" ? "#15803d" : ln.type === "resistance" ? "#b91c1c" : ln.type === "neckline" ? "#d97706" : "#0284c7";
          linesSvg += `
            <line x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="${col}" stroke-width="1.3" stroke-dasharray="5 3" opacity="0.82" />
            <text x="${(padL + 6).toFixed(1)}" y="${Math.max(padT + 10, y1 - 3).toFixed(1)}" fill="${col}" font-size="10" font-weight="700">${esc(ln.label)}</text>
          `;
        }
      }

      // AI Lines overlay
      for (const ln of st.aiLines) {
        const p1 = Number(ln.price_start);
        const p2 = Number(ln.price_end != null ? ln.price_end : ln.price_start);
        if (!Number.isFinite(p1) || !Number.isFinite(p2)) continue;
        const y1 = Math.max(padT, Math.min(mainH - padB, yOf(p1)));
        const y2 = Math.max(padT, Math.min(mainH - padB, yOf(p2)));
        const col = ln.type === "support" ? "#059669" : ln.type === "resistance" ? "#e11d48" : ln.type === "neckline" ? "#ea580c" : "#7c3aed";
        linesSvg += `
          <line x1="${padL}" y1="${y1.toFixed(1)}" x2="${W - padR}" y2="${y2.toFixed(1)}" stroke="${col}" stroke-width="2" stroke-dasharray="7 3" />
          <rect x="${(W - padR - 150).toFixed(1)}" y="${(y2 - 14).toFixed(1)}" width="146" height="15" rx="3" fill="${col}" opacity="0.9" />
          <text x="${(W - padR - 77).toFixed(1)}" y="${(y2 - 3).toFixed(1)}" text-anchor="middle" fill="#ffffff" font-size="9.5" font-weight="700">✨ ${esc(ln.label || ln.type)}</text>
        `;
      }

      // Fibonacci render helper (Retracement / Fan / Arc)
      function renderFibObject(obj) {
        const { kind, i1, p1, i2, p2 } = obj;
        const x1 = xOf(i1), y1 = yOf(p1);
        const x2 = xOf(i2), y2 = yOf(p2);
        let out = "";
        if (kind === "fib_retrace") {
          const leftX = Math.min(x1, x2);
          const rightX = W - padR;
          for (const lv of FIB_LEVELS) {
            const pr = p2 + (p1 - p2) * lv;
            const y = yOf(pr);
            const col = lv === 0.382 || lv === 0.5 || lv === 0.618 ? "#d97706" : "#94a3b8";
            out += `
              <line x1="${leftX.toFixed(1)}" y1="${y.toFixed(1)}" x2="${rightX.toFixed(1)}" y2="${y.toFixed(1)}" stroke="${col}" stroke-width="${lv === 0.5 || lv === 0.618 ? 1.3 : 0.9}" stroke-dasharray="4 3" opacity="0.85" />
              <text x="${(leftX + 4).toFixed(1)}" y="${(y - 2).toFixed(1)}" fill="${col}" font-size="9.5" font-family="var(--font-mono)" font-weight="700">${(lv * 100).toFixed(1)}% (${esc(fmtP(pr, csym, cur))})</text>
            `;
          }
        } else if (kind === "fib_fan") {
          const dx = Math.max(12, Math.abs(x2 - x1));
          const sx = x1 < x2 ? x1 : x2;
          const sy = x1 < x2 ? y1 : y2;
          const ey = x1 < x2 ? y2 : y1;
          const extendRatio = (W - padR - sx) / dx;
          for (const lv of [0.382, 0.5, 0.618]) {
            const targetY = sy + (ey - sy) * lv * extendRatio;
            out += `<line x1="${sx.toFixed(1)}" y1="${sy.toFixed(1)}" x2="${(W - padR).toFixed(1)}" y2="${Math.max(padT, Math.min(mainH - padB, targetY)).toFixed(1)}" stroke="#8b5cf6" stroke-width="1.3" stroke-dasharray="4 2" opacity="0.85" />`;
          }
          out += `<line x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="#6d28d9" stroke-width="1.2" opacity="0.6" />`;
        } else if (kind === "fib_arc") {
          const dist = Math.hypot(x2 - x1, y2 - y1);
          for (const lv of [0.382, 0.5, 0.618]) {
            const r = Math.max(8, dist * lv);
            out += `<circle cx="${x2.toFixed(1)}" cy="${y2.toFixed(1)}" r="${r.toFixed(1)}" fill="none" stroke="#ec4899" stroke-width="1.2" stroke-dasharray="4 3" opacity="0.8" />`;
          }
          out += `<line x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="#be185d" stroke-width="1" stroke-dasharray="2 2" opacity="0.6" />`;
        }
        return out;
      }

      // Auto Fibonacci overlays (from visible high/low anchor)
      let drawSvg = "";
      const anc = sum.fib_anchor;
      if (anc) {
        if (st.showAutoFibRetrace) drawSvg += renderFibObject({ kind: "fib_retrace", i1: anc.high_idx, p1: anc.high_price, i2: anc.low_idx, p2: anc.low_price });
        if (st.showAutoFibFan) drawSvg += renderFibObject({ kind: "fib_fan", i1: anc.low_idx, p1: anc.low_price, i2: anc.high_idx, p2: anc.high_price });
        if (st.showAutoFibArc) drawSvg += renderFibObject({ kind: "fib_arc", i1: anc.low_idx, p1: anc.low_price, i2: anc.high_idx, p2: anc.high_price });
      }

      // User drawings
      for (const d of st.drawings) {
        if (d.kind === "trendline") {
          drawSvg += `<line x1="${xOf(d.i1).toFixed(1)}" y1="${yOf(d.p1).toFixed(1)}" x2="${xOf(d.i2).toFixed(1)}" y2="${yOf(d.p2).toFixed(1)}" stroke="#f59e0b" stroke-width="2" />`;
        } else if (d.kind === "hline") {
          const y = yOf(d.p1);
          drawSvg += `
            <line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" stroke="#f59e0b" stroke-width="1.8" stroke-dasharray="6 3" />
            <text x="${(padL + 6).toFixed(1)}" y="${(y - 3).toFixed(1)}" fill="#d97706" font-size="10" font-weight="700">水平線 ${esc(fmtP(d.p1, csym, cur))}</text>
          `;
        } else {
          drawSvg += renderFibObject(d);
        }
      }
      if (st.pendingPoint) {
        drawSvg += `<circle cx="${xOf(st.pendingPoint.idx).toFixed(1)}" cy="${yOf(st.pendingPoint.price).toFixed(1)}" r="4.5" fill="#f59e0b" stroke="#fff" stroke-width="1.5" />`;
      }

      // Sub-chart (Volume / RSI / MACD / ATR)
      const subTop = mainH + 14;
      const subPlotH = subH - 18;
      let subSvg = `<rect x="${padL}" y="${subTop}" width="${plotW}" height="${subPlotH}" fill="var(--bg-muted)" opacity="0.45" rx="4" />`;
      if (st.subMode === "vol") {
        const maxVol = Math.max(...candles.map((c) => c.volume || 0), 1);
        subSvg += candles
          .map((c, i) => {
            const x = xOf(i);
            const vh = ((c.volume || 0) / maxVol) * (subPlotH - 6);
            const col = c.close >= c.open ? "rgba(220,38,38,0.55)" : "rgba(37,99,235,0.55)";
            return `<rect x="${(x - candleW / 2).toFixed(1)}" y="${(subTop + subPlotH - vh).toFixed(1)}" width="${candleW.toFixed(1)}" height="${vh.toFixed(1)}" fill="${col}" />`;
          })
          .join("");
        subSvg += `<text x="${padL + 6}" y="${subTop + 12}" fill="var(--ink-muted)" font-size="10">出来高</text>`;
      } else if (st.subMode === "rsi") {
        const yRsi = (v) => subTop + (1 - v / 100) * subPlotH;
        subSvg += `<line x1="${padL}" y1="${yRsi(70).toFixed(1)}" x2="${W - padR}" y2="${yRsi(70).toFixed(1)}" stroke="#dc2626" stroke-dasharray="3 3" opacity="0.5" />`;
        subSvg += `<line x1="${padL}" y1="${yRsi(30).toFixed(1)}" x2="${W - padR}" y2="${yRsi(30).toFixed(1)}" stroke="#16a34a" stroke-dasharray="3 3" opacity="0.5" />`;
        let d = ""; let started = false;
        (ind.rsi14 || []).forEach((v, i) => {
          if (v == null) { started = false; return; }
          d += `${started ? " L " : " M "}${xOf(i).toFixed(1)} ${yRsi(v).toFixed(1)}`;
          started = true;
        });
        if (d) subSvg += `<path d="${d}" fill="none" stroke="#8b5cf6" stroke-width="1.5" />`;
        subSvg += `<text x="${padL + 6}" y="${subTop + 12}" fill="var(--ink-muted)" font-size="10">RSI(14): ${sum.rsi14 != null ? sum.rsi14 : "—"} (70買われすぎ / 30売られすぎ)</text>`;
      } else if (st.subMode === "macd") {
        const mArr = ind.macd?.macd || [];
        const sArr = ind.macd?.signal || [];
        const hArr = ind.macd?.hist || [];
        const allM = [...mArr, ...sArr, ...hArr].filter((v) => v != null);
        const maxAbs = Math.max(...allM.map((v) => Math.abs(v)), 0.01);
        const yM = (v) => subTop + subPlotH / 2 - (v / maxAbs) * (subPlotH * 0.44);
        subSvg += `<line x1="${padL}" y1="${(subTop + subPlotH / 2).toFixed(1)}" x2="${W - padR}" y2="${(subTop + subPlotH / 2).toFixed(1)}" stroke="var(--border)" />`;
        hArr.forEach((v, i) => {
          if (v == null) return;
          const x = xOf(i), y0 = subTop + subPlotH / 2, yv = yM(v);
          subSvg += `<rect x="${(x - candleW / 2).toFixed(1)}" y="${Math.min(y0, yv).toFixed(1)}" width="${candleW.toFixed(1)}" height="${Math.abs(yv - y0).toFixed(1)}" fill="${v >= 0 ? "rgba(22,163,74,0.55)" : "rgba(220,38,38,0.55)"}" />`;
        });
        const lineM = (arr, col) => {
          let d = ""; let stt = false;
          arr.forEach((v, i) => { if (v == null) { stt = false; return; } d += `${stt ? " L " : " M "}${xOf(i).toFixed(1)} ${yM(v).toFixed(1)}`; stt = true; });
          return d ? `<path d="${d}" fill="none" stroke="${col}" stroke-width="1.3" />` : "";
        };
        subSvg += lineM(mArr, "#2563eb") + lineM(sArr, "#f97316");
        subSvg += `<text x="${padL + 6}" y="${subTop + 12}" fill="var(--ink-muted)" font-size="10">MACD (12, 26, 9)</text>`;
      } else if (st.subMode === "atr") {
        const aArr = ind.atr14 || [];
        const validA = aArr.filter((v) => v != null);
        const maxA = Math.max(...validA, 0.01);
        const yA = (v) => subTop + subPlotH - (v / maxA) * (subPlotH - 12) - 4;
        let d = ""; let stt = false;
        aArr.forEach((v, i) => { if (v == null) { stt = false; return; } d += `${stt ? " L " : " M "}${xOf(i).toFixed(1)} ${yA(v).toFixed(1)}`; stt = true; });
        if (d) subSvg += `<path d="${d}" fill="none" stroke="#0ea5e9" stroke-width="1.5" />`;
        subSvg += `<text x="${padL + 6}" y="${subTop + 12}" fill="var(--ink-muted)" font-size="10">ATR(14) ボラティリティ: ${sum.atr14 != null ? sum.atr14 : "—"} · ${esc(sum.volatility_state || "")}</text>`;
      }

      const toolHint = {
        cursor: "チャート上をクリック/ホバーで四本値確認",
        trendline: st.pendingPoint ? "2点目をクリックして直線を確定" : "1点目をクリックして直線（トレンドライン）を開始",
        hline: "チャート上をクリックして水平線を配置",
        fib_retrace: st.pendingPoint ? "終点をクリックしてフィボナッチ・リトレースメント確定" : "始点をクリック（または上部ボタンで自動高安フィボナッチ）",
        fib_fan: st.pendingPoint ? "終点をクリックしてフィボナッチ・ファン確定" : "始点をクリックしてファン描画",
        fib_arc: st.pendingPoint ? "終点をクリックしてフィボナッチ・アーク確定" : "始点をクリックしてアーク描画",
      }[st.tool];

      containerEl.innerHTML = `
        <div class="tc-controls-bar">
          <div class="tc-tf-tabs">
            ${TF_ORDER.map((t) => `<button class="tc-btn ${st.tf === t.key ? "active" : ""}" data-tc-tf="${t.key}" type="button">${t.label}</button>`).join("")}
          </div>
          <div class="tc-ind-group">
            <span class="tc-grp-lbl">トレンド:</span>
            <button class="tc-pill ${st.showSma ? "active" : ""}" data-tc-toggle="showSma" type="button">SMA(5/25/75/200)</button>
            <button class="tc-pill ${st.showEma ? "active" : ""}" data-tc-toggle="showEma" type="button">EMA(12/26)</button>
            <button class="tc-pill ${st.showIchi ? "active" : ""}" data-tc-toggle="showIchi" type="button">一目均衡表</button>
            <span class="tc-grp-lbl">ボラ:</span>
            <button class="tc-pill ${st.showBB ? "active" : ""}" data-tc-toggle="showBB" type="button">ボリンジャー(±1/2σ)</button>
            <button class="tc-pill ${st.showAutoLines ? "active" : ""}" data-tc-toggle="showAutoLines" type="button">自動サポレジ/ネック</button>
          </div>
        </div>

        <div class="tc-draw-bar">
          <div class="tc-tool-group">
            <span class="tc-grp-lbl">描画ツール:</span>
            <button class="tc-pill ${st.tool === "cursor" ? "active" : ""}" data-tc-tool="cursor" type="button">🖱 確認</button>
            <button class="tc-pill ${st.tool === "trendline" ? "active" : ""}" data-tc-tool="trendline" type="button">╱ 直線</button>
            <button class="tc-pill ${st.tool === "hline" ? "active" : ""}" data-tc-tool="hline" type="button">━ 水平線</button>
            <button class="tc-pill ${st.tool === "fib_retrace" ? "active" : ""}" data-tc-tool="fib_retrace" type="button">📐 手動リトレース</button>
            <button class="tc-pill ${st.showAutoFibRetrace ? "active" : ""}" data-tc-toggle="showAutoFibRetrace" type="button">自動リトレースメント</button>
            <button class="tc-pill ${st.showAutoFibFan ? "active" : ""}" data-tc-toggle="showAutoFibFan" type="button">自動ファン</button>
            <button class="tc-pill ${st.showAutoFibArc ? "active" : ""}" data-tc-toggle="showAutoFibArc" type="button">自動アーク</button>
            <button class="tc-pill" id="tc-clear-draw-btn" type="button" style="color:var(--accent-vermilion);">🗑 クリア</button>
          </div>
          <div class="tc-sub-group">
            <span class="tc-grp-lbl">サブ:</span>
            <button class="tc-pill ${st.subMode === "vol" ? "active" : ""}" data-tc-sub="vol" type="button">出来高</button>
            <button class="tc-pill ${st.subMode === "rsi" ? "active" : ""}" data-tc-sub="rsi" type="button">RSI</button>
            <button class="tc-pill ${st.subMode === "macd" ? "active" : ""}" data-tc-sub="macd" type="button">MACD</button>
            <button class="tc-pill ${st.subMode === "atr" ? "active" : ""}" data-tc-sub="atr" type="button">ATR</button>
          </div>
        </div>

        <div class="tc-hover-strip mono" id="tc-hover-strip">
          <span>${esc(tfData.label)} · トレンド: <strong>${esc(sum.trend || "—")}</strong></span>
          <span>期間騰落: <strong class="${(sum.period_return_pct || 0) >= 0 ? "up" : "down"}">${sum.period_return_pct != null ? `${sum.period_return_pct >= 0 ? "+" : ""}${sum.period_return_pct}%` : "—"}</strong></span>
          <span>サポート: <strong>${esc(fmtP(sum.support, csym, cur))}</strong> / レジスタンス: <strong>${esc(fmtP(sum.resistance, csym, cur))}</strong></span>
          <span style="color:var(--ink-muted);margin-left:auto;">${esc(toolHint)}</span>
        </div>

        <div class="tc-svg-wrap">
          <svg id="tc-main-svg" viewBox="0 0 ${W} ${H}" width="100%" style="height:auto;display:block;cursor:${st.tool === "cursor" ? "crosshair" : "cell"};">
            <defs><clipPath id="tc-clip"><rect x="${padL}" y="${padT}" width="${plotW}" height="${plotH}" /></clipPath></defs>
            ${yGrid}
            ${xTicks}
            <g clip-path="url(#tc-clip)">
              ${ichiSvg}
              ${bbSvg}
              ${maSvg}
              ${candlesSvg}
              ${linesSvg}
              ${drawSvg}
            </g>
            ${subSvg}
            <line id="tc-cross-x" x1="0" y1="${padT}" x2="0" y2="${H - 6}" stroke="var(--ink-muted)" stroke-dasharray="2 2" opacity="0" />
          </svg>
        </div>

        <div class="tc-patterns-strip">
          <div class="tc-pat-col">
            <span class="tc-pat-head">🕯 検知されたローソク足パターン</span>
            <div class="tc-pat-badges">
              ${(sum.candlestick_patterns || []).length
                ? sum.candlestick_patterns.map((p) => `<span class="tc-pat-badge bias-${esc(p.bias)}" title="${esc(p.desc)}">${esc(p.name)} <small>(${esc(p.date.slice(5))})</small></span>`).join("")
                : `<span class="tc-pat-empty">直近の特筆ローソク足パターンなし</span>`}
            </div>
          </div>
          <div class="tc-pat-col">
            <span class="tc-pat-head">📐 チャートパターン・クロス・ボラティリティ</span>
            <div class="tc-pat-badges">
              ${(sum.crosses || []).map((c) => `<span class="tc-pat-badge bias-${c.type === "GC" ? "bullish" : "bearish"}">${esc(c.label)} (${esc(c.date.slice(5))})</span>`).join("")}
              ${(sum.chart_patterns || []).map((cp) => `<span class="tc-pat-badge bias-${esc(cp.bias)}" title="${esc(cp.desc)}">${esc(cp.name)}</span>`).join("")}
              <span class="tc-pat-badge bias-neutral">${esc(sum.volatility_state || "")}</span>
            </div>
          </div>
        </div>
      `;

      // Bind toolbar events
      containerEl.querySelectorAll("[data-tc-tf]").forEach((b) => {
        b.addEventListener("click", () => {
          st.tf = b.dataset.tcTf;
          st.pendingPoint = null;
          st.drawings = [];
          render();
          if (opts.onTimeframeChange) opts.onTimeframeChange(st.tf);
        });
      });
      containerEl.querySelectorAll("[data-tc-toggle]").forEach((b) => {
        b.addEventListener("click", () => {
          st[b.dataset.tcToggle] = !st[b.dataset.tcToggle];
          render();
        });
      });
      containerEl.querySelectorAll("[data-tc-tool]").forEach((b) => {
        b.addEventListener("click", () => {
          st.tool = b.dataset.tcTool;
          st.pendingPoint = null;
          render();
        });
      });
      containerEl.querySelectorAll("[data-tc-sub]").forEach((b) => {
        b.addEventListener("click", () => {
          st.subMode = b.dataset.tcSub;
          render();
        });
      });
      containerEl.querySelector("#tc-clear-draw-btn")?.addEventListener("click", () => {
        st.drawings = [];
        st.aiLines = [];
        st.showAutoFibRetrace = false;
        st.showAutoFibFan = false;
        st.showAutoFibArc = false;
        st.pendingPoint = null;
        render();
      });

      // SVG hover & click drawing
      const svg = containerEl.querySelector("#tc-main-svg");
      const hoverEl = containerEl.querySelector("#tc-hover-strip");
      const crossX = containerEl.querySelector("#tc-cross-x");

      const svgCoords = (ev) => {
        const rect = svg.getBoundingClientRect();
        const x = ((ev.clientX - rect.left) / rect.width) * W;
        const y = ((ev.clientY - rect.top) / rect.height) * H;
        return { x, y };
      };

      svg?.addEventListener("mousemove", (ev) => {
        const { x } = svgCoords(ev);
        if (x < padL || x > W - padR) return;
        const idx = idxFromX(x);
        const c = candles[idx];
        if (!c) return;
        if (crossX) {
          crossX.setAttribute("x1", xOf(idx).toFixed(1));
          crossX.setAttribute("x2", xOf(idx).toFixed(1));
          crossX.setAttribute("opacity", "0.65");
        }
        if (hoverEl) {
          const bull = c.close >= c.open;
          hoverEl.innerHTML = `
            <strong>${esc(c.date)}</strong>
            <span>始 ${esc(fmtP(c.open, csym, cur))}</span>
            <span>高 ${esc(fmtP(c.high, csym, cur))}</span>
            <span>安 ${esc(fmtP(c.low, csym, cur))}</span>
            <span class="${bull ? "up" : "down"}"><strong>終 ${esc(fmtP(c.close, csym, cur))}</strong></span>
            <span>出来高 ${Number(c.volume || 0).toLocaleString("ja-JP")}</span>
            ${ind.rsi14?.[idx] != null ? `<span>RSI ${ind.rsi14[idx]}</span>` : ""}
            <span style="color:var(--ink-muted);margin-left:auto;">${esc(toolHint)}</span>
          `;
        }
      });

      svg?.addEventListener("mouseleave", () => {
        if (crossX) crossX.setAttribute("opacity", "0");
      });

      svg?.addEventListener("click", (ev) => {
        if (st.tool === "cursor") return;
        const { x, y } = svgCoords(ev);
        if (x < padL || x > W - padR || y < padT || y > mainH - padB) return;
        const idx = idxFromX(x);
        const price = priceFromY(y);
        if (st.tool === "hline") {
          st.drawings.push({ kind: "hline", i1: idx, p1: price, i2: idx, p2: price });
          render();
        } else {
          if (!st.pendingPoint) {
            st.pendingPoint = { idx, price };
            render();
          } else {
            st.drawings.push({ kind: st.tool, i1: st.pendingPoint.idx, p1: st.pendingPoint.price, i2: idx, p2: price });
            st.pendingPoint = null;
            render();
          }
        }
      });
    }

    render();

    return {
      getTimeframe: () => st.tf,
      setAiLines: (lines) => {
        st.aiLines = Array.isArray(lines) ? lines : [];
        render();
      },
    };
  }

  return { mount };
})();
