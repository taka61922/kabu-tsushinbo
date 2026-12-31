/* ==========================================================================
   KabuTechChart — Interactive SVG Candlestick Technical Chart (v2)
   - Split SMA toggles (SMA5 / SMA25 / SMA75 / SMA200), EMA, Ichimoku, BB, RSI/MACD/ATR
   - Dashed-circle GC / DC markers + Gap markers directly on chart
   - Future Forecast Zone (1d / 3d / 5d / 25d / 75d / 200d) with AI trajectory & range band
   - Drawing tools (Trendline, H-Line, Fib Retracement, Fib Fan, Fib Arc)
   - Interactive feature explanation bar & quick reference guide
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

  const HELP_TEXT = {
    showSma5: "【SMA5（5日移動平均線・橙）】直近1週間の平均値。短期の勢い・トレンド転換を最速で捉えます。",
    showSma25: "【SMA25（25日移動平均線・緑）】約1か月の平均値。日本株で最も意識される中期トレンド＆押し目の目安です。",
    showSma75: "【SMA75（75日移動平均線・紫）】約3か月の平均値。中長期の上昇／下落基調の分水嶺です。",
    showSma200: "【SMA200（200日移動平均線・灰破線）】約1年の平均値。機関投資家が強気／弱気相場を判断する最重要ラインです。",
    showEma: "【EMA(12/26)】直近価格に重みを置く指数平滑移動平均線。SMAより早くトレンド変化に反応します。",
    showIchi: "【一目均衡表（転換線・基準線・雲）】ローソク足が「雲」の上なら強気圏、雲の下なら弱気圏。雲は厚い支持帯／抵抗帯になります。",
    showBB: "【ボリンジャーバンド(±1σ/±2σ)】価格の振れ幅（ボラティリティ）を表示。バンドが狭まる(スクイーズ)と大きく放れる前兆です。",
    showCrossMarks: "【GC/DC 点線○マーク】短期線が長期線を上抜く「ゴールデンクロス(橙○=買いサイン)」と下抜く「デッドクロス(紫○=売りサイン)」を表示します。",
    showAutoLines: "【自動サポレジ／ネックライン】スイング高値・安値から支持線・抵抗線・ダブルトップ/ボトムのネックラインを自動描画します。",
    showFutureZone: "【未来予想ゾーン】チャート右側に未来エリアを表示。「✨ ⑤ AIチャート分析」を実行すると翌日〜200日後の予想軌道が描かれます。",
    cursor: "【確認モード】チャート上をなぞると、その日の四本値（始・高・安・終）・出来高・RSIをクロスヘアで確認できます。",
    trendline: "【直線（トレンドライン）】チャート上の安値同士・高値同士を2点クリックして上昇／下落トレンドラインを引きます。",
    hline: "【水平線（サポレジ）】意識される節目価格を1点クリックして水平ラインを引きます。",
    fib_retrace: "【手動リトレースメント】高値と安値を2点クリックすると、押し目・戻りの黄金比（23.6% / 38.2% / 50% / 61.8%）を引きます。",
    showAutoFibRetrace: "【自動フィボナッチ・リトレースメント】表示期間の最高値・最安値から黄金比の押し目／戻り目安ラインを自動描画します。",
    showAutoFibFan: "【自動フィボナッチ・ファン】高安から38.2% / 50% / 61.8%の放射状トレンドラインを引き、角度別の支持・抵抗を確認します。",
    showAutoFibArc: "【自動フィボナッチ・アーク】時間と価格の両面から38.2% / 50% / 61.8%の円弧を描き、反転しやすい節目を探ります。",
    vol: "【出来高】売買の活発さ。ブレイクアウト時に出来高が伴うと信頼度が高まります。",
    rsi: "【RSI(14)】買われすぎ（70以上）・売られすぎ（30以下）を測るオシレーター系指標です。",
    macd: "【MACD(12,26,9)】トレンドの勢いと転換点を測る指標。青線が橙線を上抜けると上昇サインです。",
    atr: "【ATR(14)】1日あたりの平均値幅（ボラティリティ）。数値が大きいほど値動きが荒く、損切り幅の目安になります。",
  };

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
      showSma5: true,
      showSma25: true,
      showSma75: true,
      showSma200: false,
      showEma: false,
      showIchi: false,
      showBB: true,
      showCrossMarks: true,
      showAutoLines: true,
      showFutureZone: true,
      showGuide: false,
      subMode: "vol", // vol | rsi | macd | atr
      tool: "cursor", // cursor | trendline | hline | fib_retrace | fib_fan | fib_arc
      showAutoFibRetrace: false,
      showAutoFibFan: false,
      showAutoFibArc: false,
      pendingPoint: null,
      drawings: [],
      aiLines: [],
      aiForecasts: [], // 6 horizons: 1d, 3d, 5d, 25d, 75d, 200d
      helpText: "各指標・描画ボタンにカーソルを合わせると、ここにわかりやすい機能説明が表示されます。",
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

      const W = 980;
      const mainH = 340;
      const subH = 95;
      const H = mainH + subH + 30;
      const padL = 14;
      const padR = 78;
      const padT = 20;
      const padB = 24;
      const totalPlotW = W - padL - padR;
      const futureW = st.showFutureZone ? Math.round(totalPlotW * 0.22) : 0;
      const histW = totalPlotW - futureW;
      const plotH = mainH - padT - padB;
      const n = candles.length;

      // Compute visible Y range (including forecasts if present)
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
      if (st.showFutureZone && st.aiForecasts.length) {
        const lastP = candles[n - 1].close;
        for (const f of st.aiForecasts) {
          for (const v of [f.target_price, f.range_low, f.range_high]) {
            const num = Number(v);
            if (Number.isFinite(num) && num > lastP * 0.4 && num < lastP * 2.2) {
              yMin = Math.min(yMin, num);
              yMax = Math.max(yMax, num);
            }
          }
        }
      }
      if (!Number.isFinite(yMin) || !Number.isFinite(yMax) || yMax <= yMin) {
        yMin = 0; yMax = 100;
      }
      const padY = (yMax - yMin) * 0.09;
      yMin -= padY;
      yMax += padY;

      const xOf = (idx) => padL + ((idx + 0.5) / n) * histW;
      const yOf = (price) => padT + (1 - (price - yMin) / (yMax - yMin)) * plotH;
      const idxFromX = (x) => Math.max(0, Math.min(n - 1, Math.round(((x - padL) / histW) * n - 0.5)));
      const priceFromY = (y) => yMin + (1 - (y - padT) / plotH) * (yMax - yMin);
      const nowX = padL + histW;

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
      const xStep = Math.max(1, Math.floor(n / 5));
      let xTicks = "";
      for (let i = 0; i < n; i += xStep) {
        const x = xOf(i);
        xTicks += `<text x="${x.toFixed(1)}" y="${mainH - 6}" text-anchor="middle" fill="var(--ink-muted)" font-size="10" font-family="var(--font-mono)">${esc(candles[i].date.slice(2))}</text>`;
      }

      // Future Zone Background & Trajectory
      let futureSvg = "";
      if (st.showFutureZone && futureW > 20) {
        futureSvg += `
          <rect x="${nowX.toFixed(1)}" y="${padT}" width="${futureW}" height="${plotH}" fill="rgba(99,102,241,0.05)" />
          <line x1="${nowX.toFixed(1)}" y1="${padT}" x2="${nowX.toFixed(1)}" y2="${mainH - padB}" stroke="#6366f1" stroke-width="1.2" stroke-dasharray="4 3" opacity="0.75" />
          <text x="${(nowX + futureW / 2).toFixed(1)}" y="${padT + 12}" text-anchor="middle" fill="#6366f1" font-size="9.5" font-weight="700">🔮 未来予想ゾーン</text>
        `;
        const shortHorizons = ["1d", "3d", "5d", "25d", "75d", "200d"];
        const shortLabels = { "1d": "翌", "3d": "3日", "5d": "5日", "25d": "25日", "75d": "75日", "200d": "200日" };
        if (st.aiForecasts.length) {
          const ordered = shortHorizons
            .map((h) => st.aiForecasts.find((f) => f.horizon === h))
            .filter((f) => f && Number.isFinite(Number(f.target_price)));
          if (ordered.length) {
            const startX = xOf(n - 1);
            const startY = yOf(candles[n - 1].close);
            let pathD = `M ${startX.toFixed(1)} ${startY.toFixed(1)}`;
            const upperPts = [`${startX.toFixed(1)},${startY.toFixed(1)}`];
            const lowerPts = [`${startX.toFixed(1)},${startY.toFixed(1)}`];
            let dotsSvg = "";
            ordered.forEach((f, idx) => {
              const fx = nowX + ((idx + 0.7) / (ordered.length + 0.4)) * (futureW - 8);
              const ty = Math.max(padT + 8, Math.min(mainH - padB - 8, yOf(Number(f.target_price))));
              const hi = Number.isFinite(Number(f.range_high)) ? yOf(Number(f.range_high)) : ty - 6;
              const lo = Number.isFinite(Number(f.range_low)) ? yOf(Number(f.range_low)) : ty + 6;
              pathD += ` L ${fx.toFixed(1)} ${ty.toFixed(1)}`;
              upperPts.push(`${fx.toFixed(1)},${Math.max(padT, Math.min(mainH - padB, hi)).toFixed(1)}`);
              lowerPts.unshift(`${fx.toFixed(1)},${Math.max(padT, Math.min(mainH - padB, lo)).toFixed(1)}`);
              const col = f.direction === "up" ? "#dc2626" : f.direction === "down" ? "#2563eb" : "#64748b";
              const arrow = f.direction === "up" ? "▲" : f.direction === "down" ? "▼" : "▶";
              dotsSvg += `
                <circle cx="${fx.toFixed(1)}" cy="${ty.toFixed(1)}" r="3.5" fill="${col}" stroke="#fff" stroke-width="1.2">
                  <title>${esc(f.label)}: ${esc(fmtP(f.target_price, csym, cur))} (${esc(f.reason || "")})</title>
                </circle>
                <text x="${fx.toFixed(1)}" y="${mainH - 6}" text-anchor="middle" fill="${col}" font-size="9" font-weight="700">${shortLabels[f.horizon] || f.horizon}</text>
                ${idx === 2 || idx === ordered.length - 1 ? `<text x="${fx.toFixed(1)}" y="${(ty - 7).toFixed(1)}" text-anchor="middle" fill="${col}" font-size="9" font-weight="700">${arrow}${esc(fmtP(f.target_price, csym, cur))}</text>` : ""}
              `;
            });
            futureSvg += `
              <polygon points="${upperPts.join(" ")} ${lowerPts.join(" ")}" fill="rgba(99,102,241,0.13)" />
              <path d="${pathD}" fill="none" stroke="#6366f1" stroke-width="2" stroke-dasharray="5 3" />
              ${dotsSvg}
            `;
          }
        } else {
          futureSvg += `<text x="${(nowX + futureW / 2).toFixed(1)}" y="${(padT + plotH / 2).toFixed(1)}" text-anchor="middle" fill="var(--ink-muted)" font-size="10">「✨ ⑤ AIチャート分析」で</text><text x="${(nowX + futureW / 2).toFixed(1)}" y="${(padT + plotH / 2 + 14).toFixed(1)}" text-anchor="middle" fill="var(--ink-muted)" font-size="10">翌日〜200日予想を表示</text>`;
        }
      }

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
        let ptsA = [], ptsB = [];
        for (let i = 0; i < n; i++) {
          if (sa[i] != null && sb[i] != null) {
            ptsA.push(`${xOf(i).toFixed(1)},${yOf(sa[i]).toFixed(1)}`);
            ptsB.unshift(`${xOf(i).toFixed(1)},${yOf(sb[i]).toFixed(1)}`);
          }
        }
        if (ptsA.length >= 2) ichiSvg += `<polygon points="${ptsA.join(" ")} ${ptsB.join(" ")}" fill="rgba(99,102,241,0.12)" />`;
        ichiSvg += polyPath(ind.ichimoku.tenkan, "#f59e0b", 1.2);
        ichiSvg += polyPath(ind.ichimoku.kijun, "#8b5cf6", 1.3);
      }

      // Bollinger Bands
      let bbSvg = "";
      if (st.showBB && ind.bb) {
        const u2 = ind.bb.u2 || [], l2 = ind.bb.l2 || [];
        let ptsU = [], ptsL = [];
        for (let i = 0; i < n; i++) {
          if (u2[i] != null && l2[i] != null) {
            ptsU.push(`${xOf(i).toFixed(1)},${yOf(u2[i]).toFixed(1)}`);
            ptsL.unshift(`${xOf(i).toFixed(1)},${yOf(l2[i]).toFixed(1)}`);
          }
        }
        if (ptsU.length >= 2) bbSvg += `<polygon points="${ptsU.join(" ")} ${ptsL.join(" ")}" fill="rgba(14,165,233,0.08)" />`;
        bbSvg += polyPath(ind.bb.u2, "#0ea5e9", 1.1, "3 2");
        bbSvg += polyPath(ind.bb.l2, "#0ea5e9", 1.1, "3 2");
        bbSvg += polyPath(ind.bb.u1, "#38bdf8", 0.9, "2 3");
        bbSvg += polyPath(ind.bb.l1, "#38bdf8", 0.9, "2 3");
        bbSvg += polyPath(ind.bb.mid, "#0284c7", 1.2);
      }

      // Split SMA / EMA
      let maSvg = "";
      if (st.showSma5) maSvg += polyPath(ind.sma5, "#f97316", 1.4);
      if (st.showSma25) maSvg += polyPath(ind.sma25, "#16a34a", 1.6);
      if (st.showSma75) maSvg += polyPath(ind.sma75, "#7c3aed", 1.6);
      if (st.showSma200) maSvg += polyPath(ind.sma200, "#475569", 1.7, "5 3");
      if (st.showEma) {
        maSvg += polyPath(ind.ema12, "#ec4899", 1.3, "3 2");
        maSvg += polyPath(ind.ema26, "#0d9488", 1.3, "3 2");
      }

      // Candlesticks (Japanese: Bullish = Red #dc2626, Bearish = Blue #2563eb)
      const candleW = Math.max(2, Math.min(11, (histW / n) * 0.68));
      const candlesSvg = candles
        .map((c, i) => {
          const x = xOf(i);
          const yO = yOf(c.open), yC = yOf(c.close), yH = yOf(c.high), yL = yOf(c.low);
          const col = c.close >= c.open ? "#dc2626" : "#2563eb";
          const top = Math.min(yO, yC);
          const bh = Math.max(1.2, Math.abs(yC - yO));
          return `
            <line x1="${x.toFixed(1)}" y1="${yH.toFixed(1)}" x2="${x.toFixed(1)}" y2="${yL.toFixed(1)}" stroke="${col}" stroke-width="1.2" />
            <rect x="${(x - candleW / 2).toFixed(1)}" y="${top.toFixed(1)}" width="${candleW.toFixed(1)}" height="${bh.toFixed(1)}" fill="${col}" rx="0.5" />
          `;
        })
        .join("");

      // Dashed-circle GC / DC markers & Gap markers!
      let crossSvg = "";
      if (st.showCrossMarks && Array.isArray(sum.cross_markers)) {
        for (const m of sum.cross_markers) {
          if (m.idx < 0 || m.idx >= n) continue;
          const cx = xOf(m.idx);
          const cy = yOf(m.price);
          const isGc = m.type === "GC";
          const col = isGc ? "#f59e0b" : "#9333ea";
          const bg = isGc ? "rgba(245,158,11,0.14)" : "rgba(147,51,234,0.14)";
          const labelY = Math.max(padT + 14, cy - 18);
          crossSvg += `
            <circle cx="${cx.toFixed(1)}" cy="${cy.toFixed(1)}" r="14" fill="${bg}" stroke="${col}" stroke-width="2.2" stroke-dasharray="4 2">
              <title>${esc(m.label)} (${esc(m.date)}) · ${esc(fmtP(m.price, csym, cur))}</title>
            </circle>
            <rect x="${(cx - 26).toFixed(1)}" y="${(labelY - 11).toFixed(1)}" width="52" height="14" rx="7" fill="${col}" />
            <text x="${cx.toFixed(1)}" y="${(labelY - 1).toFixed(1)}" text-anchor="middle" fill="#fff" font-size="8.5" font-weight="800">${isGc ? "GC" : "DC"} ${esc(m.pair)}</text>
          `;
        }
      }
      if (st.showCrossMarks && Array.isArray(sum.gaps)) {
        for (const g of sum.gaps) {
          if (g.idx < 0 || g.idx >= n) continue;
          const gx = xOf(g.idx);
          const gyTop = yOf(g.high);
          const gyBot = yOf(g.low);
          const col = g.type === "gap_up" ? "#16a34a" : "#dc2626";
          crossSvg += `
            <rect x="${(gx - 8).toFixed(1)}" y="${Math.min(gyTop, gyBot).toFixed(1)}" width="16" height="${Math.max(4, Math.abs(gyBot - gyTop)).toFixed(1)}" fill="${col}" opacity="0.22" stroke="${col}" stroke-dasharray="2 2" />
            <text x="${(gx + 10).toFixed(1)}" y="${((gyTop + gyBot) / 2 + 3).toFixed(1)}" fill="${col}" font-size="8.5" font-weight="700">${g.type === "gap_up" ? "上窓" : "下窓"}</text>
          `;
        }
      }

      // Auto Lines & AI Lines
      let linesSvg = "";
      if (st.showAutoLines && Array.isArray(sum.auto_lines)) {
        for (const ln of sum.auto_lines) {
          const x1 = xOf(Math.max(0, Math.min(n - 1, ln.idx_start ?? 0)));
          const x2 = xOf(Math.max(0, Math.min(n - 1, ln.idx_end ?? n - 1)));
          const y1 = yOf(ln.price_start), y2 = yOf(ln.price_end);
          const col = ln.type === "support" ? "#15803d" : ln.type === "resistance" ? "#b91c1c" : ln.type === "neckline" ? "#d97706" : "#0284c7";
          linesSvg += `
            <line x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="${col}" stroke-width="1.3" stroke-dasharray="5 3" opacity="0.82" />
            <text x="${(padL + 6).toFixed(1)}" y="${Math.max(padT + 10, y1 - 3).toFixed(1)}" fill="${col}" font-size="10" font-weight="700">${esc(ln.label)}</text>
          `;
        }
      }
      for (const ln of st.aiLines) {
        const p1 = Number(ln.price_start);
        const p2 = Number(ln.price_end != null ? ln.price_end : ln.price_start);
        if (!Number.isFinite(p1) || !Number.isFinite(p2)) continue;
        const y1 = Math.max(padT, Math.min(mainH - padB, yOf(p1)));
        const y2 = Math.max(padT, Math.min(mainH - padB, yOf(p2)));
        const col = ln.type === "support" ? "#059669" : ln.type === "resistance" ? "#e11d48" : ln.type === "neckline" ? "#ea580c" : "#7c3aed";
        linesSvg += `
          <line x1="${padL}" y1="${y1.toFixed(1)}" x2="${nowX.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="${col}" stroke-width="2" stroke-dasharray="7 3" />
          <rect x="${(nowX - 150).toFixed(1)}" y="${(y2 - 14).toFixed(1)}" width="146" height="15" rx="3" fill="${col}" opacity="0.92" />
          <text x="${(nowX - 77).toFixed(1)}" y="${(y2 - 3).toFixed(1)}" text-anchor="middle" fill="#ffffff" font-size="9.5" font-weight="700">✨ ${esc(ln.label || ln.type)}</text>
        `;
      }

      // Fibonacci helper
      function renderFibObject(obj) {
        const { kind, i1, p1, i2, p2 } = obj;
        const x1 = xOf(i1), y1 = yOf(p1), x2 = xOf(i2), y2 = yOf(p2);
        let out = "";
        if (kind === "fib_retrace") {
          const leftX = Math.min(x1, x2);
          for (const lv of FIB_LEVELS) {
            const pr = p2 + (p1 - p2) * lv;
            const y = yOf(pr);
            const col = lv === 0.382 || lv === 0.5 || lv === 0.618 ? "#d97706" : "#94a3b8";
            out += `
              <line x1="${leftX.toFixed(1)}" y1="${y.toFixed(1)}" x2="${nowX.toFixed(1)}" y2="${y.toFixed(1)}" stroke="${col}" stroke-width="${lv === 0.5 || lv === 0.618 ? 1.3 : 0.9}" stroke-dasharray="4 3" opacity="0.85" />
              <text x="${(leftX + 4).toFixed(1)}" y="${(y - 2).toFixed(1)}" fill="${col}" font-size="9.5" font-family="var(--font-mono)" font-weight="700">${(lv * 100).toFixed(1)}% (${esc(fmtP(pr, csym, cur))})</text>
            `;
          }
        } else if (kind === "fib_fan") {
          const dx = Math.max(12, Math.abs(x2 - x1));
          const sx = x1 < x2 ? x1 : x2;
          const sy = x1 < x2 ? y1 : y2;
          const ey = x1 < x2 ? y2 : y1;
          const extendRatio = (nowX - sx) / dx;
          for (const lv of [0.382, 0.5, 0.618]) {
            const targetY = sy + (ey - sy) * lv * extendRatio;
            out += `<line x1="${sx.toFixed(1)}" y1="${sy.toFixed(1)}" x2="${nowX.toFixed(1)}" y2="${Math.max(padT, Math.min(mainH - padB, targetY)).toFixed(1)}" stroke="#8b5cf6" stroke-width="1.3" stroke-dasharray="4 2" opacity="0.85" />`;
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

      let drawSvg = "";
      const anc = sum.fib_anchor;
      if (anc) {
        if (st.showAutoFibRetrace) drawSvg += renderFibObject({ kind: "fib_retrace", i1: anc.high_idx, p1: anc.high_price, i2: anc.low_idx, p2: anc.low_price });
        if (st.showAutoFibFan) drawSvg += renderFibObject({ kind: "fib_fan", i1: anc.low_idx, p1: anc.low_price, i2: anc.high_idx, p2: anc.high_price });
        if (st.showAutoFibArc) drawSvg += renderFibObject({ kind: "fib_arc", i1: anc.low_idx, p1: anc.low_price, i2: anc.high_idx, p2: anc.high_price });
      }
      for (const d of st.drawings) {
        if (d.kind === "trendline") {
          drawSvg += `<line x1="${xOf(d.i1).toFixed(1)}" y1="${yOf(d.p1).toFixed(1)}" x2="${xOf(d.i2).toFixed(1)}" y2="${yOf(d.p2).toFixed(1)}" stroke="#f59e0b" stroke-width="2" />`;
        } else if (d.kind === "hline") {
          const y = yOf(d.p1);
          drawSvg += `<line x1="${padL}" y1="${y.toFixed(1)}" x2="${nowX.toFixed(1)}" y2="${y.toFixed(1)}" stroke="#f59e0b" stroke-width="1.8" stroke-dasharray="6 3" /><text x="${(padL + 6).toFixed(1)}" y="${(y - 3).toFixed(1)}" fill="#d97706" font-size="10" font-weight="700">水平線 ${esc(fmtP(d.p1, csym, cur))}</text>`;
        } else {
          drawSvg += renderFibObject(d);
        }
      }
      if (st.pendingPoint) {
        drawSvg += `<circle cx="${xOf(st.pendingPoint.idx).toFixed(1)}" cy="${yOf(st.pendingPoint.price).toFixed(1)}" r="4.5" fill="#f59e0b" stroke="#fff" stroke-width="1.5" />`;
      }

      // Sub-chart
      const subTop = mainH + 14;
      const subPlotH = subH - 18;
      let subSvg = `<rect x="${padL}" y="${subTop}" width="${histW}" height="${subPlotH}" fill="var(--bg-muted)" opacity="0.45" rx="4" />`;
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
        subSvg += `<text x="${padL + 6}" y="${subTop + 12}" fill="var(--ink-muted)" font-size="10">出来高${sum.volume_ratio_5v20 != null ? `（直近5日/20日比: ${sum.volume_ratio_5v20}倍）` : ""}</text>`;
      } else if (st.subMode === "rsi") {
        const yRsi = (v) => subTop + (1 - v / 100) * subPlotH;
        subSvg += `<line x1="${padL}" y1="${yRsi(70).toFixed(1)}" x2="${nowX}" y2="${yRsi(70).toFixed(1)}" stroke="#dc2626" stroke-dasharray="3 3" opacity="0.5" />`;
        subSvg += `<line x1="${padL}" y1="${yRsi(30).toFixed(1)}" x2="${nowX}" y2="${yRsi(30).toFixed(1)}" stroke="#16a34a" stroke-dasharray="3 3" opacity="0.5" />`;
        let d = ""; let started = false;
        (ind.rsi14 || []).forEach((v, i) => {
          if (v == null) { started = false; return; }
          d += `${started ? " L " : " M "}${xOf(i).toFixed(1)} ${yRsi(v).toFixed(1)}`;
          started = true;
        });
        if (d) subSvg += `<path d="${d}" fill="none" stroke="#8b5cf6" stroke-width="1.5" />`;
        subSvg += `<text x="${padL + 6}" y="${subTop + 12}" fill="var(--ink-muted)" font-size="10">RSI(14): ${sum.rsi14 != null ? sum.rsi14 : "—"} (70買われすぎ / 30売られすぎ)</text>`;
      } else if (st.subMode === "macd") {
        const mArr = ind.macd?.macd || [], sArr = ind.macd?.signal || [], hArr = ind.macd?.hist || [];
        const allM = [...mArr, ...sArr, ...hArr].filter((v) => v != null);
        const maxAbs = Math.max(...allM.map((v) => Math.abs(v)), 0.01);
        const yM = (v) => subTop + subPlotH / 2 - (v / maxAbs) * (subPlotH * 0.44);
        subSvg += `<line x1="${padL}" y1="${(subTop + subPlotH / 2).toFixed(1)}" x2="${nowX}" y2="${(subTop + subPlotH / 2).toFixed(1)}" stroke="var(--border)" />`;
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
        const maxA = Math.max(...aArr.filter((v) => v != null), 0.01);
        const yA = (v) => subTop + subPlotH - (v / maxA) * (subPlotH - 12) - 4;
        let d = ""; let stt = false;
        aArr.forEach((v, i) => { if (v == null) { stt = false; return; } d += `${stt ? " L " : " M "}${xOf(i).toFixed(1)} ${yA(v).toFixed(1)}`; stt = true; });
        if (d) subSvg += `<path d="${d}" fill="none" stroke="#0ea5e9" stroke-width="1.5" />`;
        subSvg += `<text x="${padL + 6}" y="${subTop + 12}" fill="var(--ink-muted)" font-size="10">ATR(14): ${sum.atr14 != null ? sum.atr14 : "—"} · ${esc(sum.volatility_state || "")}</text>`;
      }

      const hBtn = (key, label, dotCol = "") => `
        <button class="tc-pill ${st[key] ? "active" : ""}" data-tc-toggle="${key}" data-tc-help="${key}" title="${esc(HELP_TEXT[key] || "")}" type="button">
          ${dotCol ? `<span class="tc-dot" style="background:${dotCol};"></span>` : ""}${label}
        </button>`;

      const tBtn = (toolKey, label) => `
        <button class="tc-pill ${st.tool === toolKey ? "active" : ""}" data-tc-tool="${toolKey}" data-tc-help="${toolKey}" title="${esc(HELP_TEXT[toolKey] || "")}" type="button">${label}</button>`;

      containerEl.innerHTML = `
        <div class="tc-controls-bar">
          <div class="tc-tf-tabs">
            ${TF_ORDER.map((t) => `<button class="tc-btn ${st.tf === t.key ? "active" : ""}" data-tc-tf="${t.key}" type="button">${t.label}</button>`).join("")}
          </div>
          <div class="tc-ind-group">
            <span class="tc-grp-lbl">移動平均(分離):</span>
            ${hBtn("showSma5", "SMA5", "#f97316")}
            ${hBtn("showSma25", "SMA25", "#16a34a")}
            ${hBtn("showSma75", "SMA75", "#7c3aed")}
            ${hBtn("showSma200", "SMA200", "#475569")}
            ${hBtn("showEma", "EMA")}
            ${hBtn("showIchi", "一目均衡表")}
            <span class="tc-grp-lbl">ボラ・印:</span>
            ${hBtn("showBB", "ボリンジャー")}
            ${hBtn("showCrossMarks", "GC/DC○・窓")}
            ${hBtn("showAutoLines", "サポレジ")}
            ${hBtn("showFutureZone", "未来ゾーン")}
          </div>
        </div>

        <div class="tc-draw-bar">
          <div class="tc-tool-group">
            <span class="tc-grp-lbl">描画・フィボ:</span>
            ${tBtn("cursor", "🖱 確認")}
            ${tBtn("trendline", "╱ 直線")}
            ${tBtn("hline", "━ 水平線")}
            ${tBtn("fib_retrace", "📐 手動リトレース")}
            ${hBtn("showAutoFibRetrace", "自動リトレース")}
            ${hBtn("showAutoFibFan", "自動ファン")}
            ${hBtn("showAutoFibArc", "自動アーク")}
            <button class="tc-pill" id="tc-clear-draw-btn" type="button" style="color:var(--accent-vermilion);">🗑 クリア</button>
          </div>
          <div class="tc-sub-group">
            <span class="tc-grp-lbl">サブ:</span>
            ${["vol", "rsi", "macd", "atr"].map((k) => `<button class="tc-pill ${st.subMode === k ? "active" : ""}" data-tc-sub="${k}" data-tc-help="${k}" title="${esc(HELP_TEXT[k] || "")}" type="button">${{ vol: "出来高", rsi: "RSI", macd: "MACD", atr: "ATR" }[k]}</button>`).join("")}
            <button class="tc-pill ${st.showGuide ? "active" : ""}" id="tc-toggle-guide-btn" type="button">📖 見方早見表</button>
          </div>
        </div>

        <!-- Interactive Help Explanation Bar -->
        <div class="tc-help-bar" id="tc-help-bar">ℹ️ ${esc(st.helpText)}</div>

        ${st.showGuide ? `
          <div class="tc-guide-box">
            <div class="tc-guide-grid">
              <div><strong>⭕ ゴールデンクロス / デッドクロス</strong><br/>短期MAが長期MAを下から上抜く＝<span style="color:#d97706;font-weight:700;">GC（橙点線○・買いサイン）</span>。上から下抜く＝<span style="color:#9333ea;font-weight:700;">DC（紫点線○・売りサイン）</span>。</div>
              <div><strong>📈 ダブルボトム / ダブルトップ</strong><br/>二番底（W型）のネックライン上抜けで上昇転換。二番天井（M型）のネックライン割れで下落警戒。</div>
              <div><strong>🪟 窓開け（上窓・下窓）</strong><br/>前日高値より上で始まる（上窓）と強い買い勢い。開いた窓は後から「窓埋め」に戻りやすい傾向があります。</div>
              <div><strong>🕯 ローソク足のヒゲと色</strong><br/><span style="color:#dc2626;font-weight:700;">赤＝陽線(上昇)</span>・<span style="color:#2563eb;font-weight:700;">青＝陰線(下落)</span>。長い下ヒゲ（カラカサ）は底堅さ、長い上ヒゲ（トンカチ・流れ星）は上値の重さ。</div>
            </div>
          </div>
        ` : ""}

        <div class="tc-hover-strip mono" id="tc-hover-strip">
          <span>${esc(tfData.label)} · トレンド: <strong>${esc(sum.trend || "—")}</strong></span>
          <span>期間騰落: <strong class="${(sum.period_return_pct || 0) >= 0 ? "up" : "down"}">${sum.period_return_pct != null ? `${sum.period_return_pct >= 0 ? "+" : ""}${sum.period_return_pct}%` : "—"}</strong></span>
          <span>サポート: <strong>${esc(fmtP(sum.support, csym, cur))}</strong> / レジスタンス: <strong>${esc(fmtP(sum.resistance, csym, cur))}</strong></span>
        </div>

        <div class="tc-svg-wrap">
          <svg id="tc-main-svg" viewBox="0 0 ${W} ${H}" width="100%" style="height:auto;display:block;cursor:${st.tool === "cursor" ? "crosshair" : "cell"};">
            <defs><clipPath id="tc-clip"><rect x="${padL}" y="${padT}" width="${totalPlotW}" height="${plotH}" /></clipPath></defs>
            ${yGrid}
            ${xTicks}
            <g clip-path="url(#tc-clip)">
              ${futureSvg}
              ${ichiSvg}
              ${bbSvg}
              ${maSvg}
              ${candlesSvg}
              ${linesSvg}
              ${crossSvg}
              ${drawSvg}
            </g>
            ${subSvg}
            <line id="tc-cross-x" x1="0" y1="${padT}" x2="0" y2="${H - 6}" stroke="var(--ink-muted)" stroke-dasharray="2 2" opacity="0" />
          </svg>
        </div>

        <div class="tc-patterns-strip">
          <div class="tc-pat-col">
            <span class="tc-pat-head">🕯 検知されたローソク足パターン・窓開け</span>
            <div class="tc-pat-badges">
              ${(sum.candlestick_patterns || []).map((p) => `<span class="tc-pat-badge bias-${esc(p.bias)}" title="${esc(p.desc)}">${esc(p.name)} <small>(${esc(p.date.slice(5))})</small></span>`).join("")}
              ${(sum.gaps || []).map((g) => `<span class="tc-pat-badge bias-${g.type === "gap_up" ? "bullish" : "bearish"}">${esc(g.label)} <small>(${esc(g.date.slice(5))})</small></span>`).join("")}
              ${!(sum.candlestick_patterns || []).length && !(sum.gaps || []).length ? `<span class="tc-pat-empty">直近の特筆ローソク足・窓パターンなし</span>` : ""}
            </div>
          </div>
          <div class="tc-pat-col">
            <span class="tc-pat-head">📐 チャートパターン・GC/DC・ボラティリティ</span>
            <div class="tc-pat-badges">
              ${(sum.cross_markers || []).slice(-4).map((c) => `<span class="tc-pat-badge bias-${c.type === "GC" ? "bullish" : "bearish"}">${c.type === "GC" ? "⭕" : "🟣"} ${esc(c.label)} (${esc(c.date.slice(5))})</span>`).join("")}
              ${(sum.chart_patterns || []).map((cp) => `<span class="tc-pat-badge bias-${esc(cp.bias)}" title="${esc(cp.desc)}">${esc(cp.name)}</span>`).join("")}
              <span class="tc-pat-badge bias-neutral">${esc(sum.volatility_state || "")}</span>
            </div>
          </div>
        </div>
      `;

      // Interactive help hover binding
      const helpBar = containerEl.querySelector("#tc-help-bar");
      containerEl.querySelectorAll("[data-tc-help]").forEach((el) => {
        el.addEventListener("mouseenter", () => {
          const txt = HELP_TEXT[el.dataset.tcHelp];
          if (txt && helpBar) {
            st.helpText = txt;
            helpBar.textContent = `ℹ️ ${txt}`;
          }
        });
      });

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
          const txt = HELP_TEXT[b.dataset.tcToggle];
          if (txt) st.helpText = txt;
          render();
        });
      });
      containerEl.querySelectorAll("[data-tc-tool]").forEach((b) => {
        b.addEventListener("click", () => {
          st.tool = b.dataset.tcTool;
          st.pendingPoint = null;
          const txt = HELP_TEXT[st.tool];
          if (txt) st.helpText = txt;
          render();
        });
      });
      containerEl.querySelectorAll("[data-tc-sub]").forEach((b) => {
        b.addEventListener("click", () => {
          st.subMode = b.dataset.tcSub;
          const txt = HELP_TEXT[st.subMode];
          if (txt) st.helpText = txt;
          render();
        });
      });
      containerEl.querySelector("#tc-toggle-guide-btn")?.addEventListener("click", () => {
        st.showGuide = !st.showGuide;
        render();
      });
      containerEl.querySelector("#tc-clear-draw-btn")?.addEventListener("click", () => {
        st.drawings = [];
        st.aiLines = [];
        st.aiForecasts = [];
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
        return {
          x: ((ev.clientX - rect.left) / rect.width) * W,
          y: ((ev.clientY - rect.top) / rect.height) * H,
        };
      };

      svg?.addEventListener("mousemove", (ev) => {
        const { x } = svgCoords(ev);
        if (x < padL || x > nowX) return;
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
          `;
        }
      });

      svg?.addEventListener("mouseleave", () => {
        if (crossX) crossX.setAttribute("opacity", "0");
      });

      svg?.addEventListener("click", (ev) => {
        if (st.tool === "cursor") return;
        const { x, y } = svgCoords(ev);
        if (x < padL || x > nowX || y < padT || y > mainH - padB) return;
        const idx = idxFromX(x);
        const price = priceFromY(y);
        if (st.tool === "hline") {
          st.drawings.push({ kind: "hline", i1: idx, p1: price, i2: idx, p2: price });
          render();
        } else if (!st.pendingPoint) {
          st.pendingPoint = { idx, price };
          render();
        } else {
          st.drawings.push({ kind: st.tool, i1: st.pendingPoint.idx, p1: st.pendingPoint.price, i2: idx, p2: price });
          st.pendingPoint = null;
          render();
        }
      });
    }

    render();

    return {
      getTimeframe: () => st.tf,
      setAiOverlay: (lines, forecasts) => {
        st.aiLines = Array.isArray(lines) ? lines : [];
        st.aiForecasts = Array.isArray(forecasts) ? forecasts : [];
        if (st.aiForecasts.length) st.showFutureZone = true;
        render();
      },
      setAiLines: (lines) => {
        st.aiLines = Array.isArray(lines) ? lines : [];
        render();
      },
    };
  }

  return { mount };
})();
