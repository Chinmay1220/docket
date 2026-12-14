/* Docket web dashboard: the Power BI report's seven pages, rebuilt with ECharts.
   Data comes from data/*.json, written by pipeline/04_export_web.py from the same model. */
"use strict";
(() => {
  // Colors: the report's validated palette ("navy rail" style).
  const C = {
    ink: "#191919", ink2: "#666666", ink3: "#9c9c9c", grid: "#EFEFEF", hair: "#E4E9F0", axis: "#D5DBE3",
    blue: "#257de0", orange: "#f47230", gray: "#BDBDBD", green: "#00b894", gold: "#f2a600",
    pink: "#ee7fac", dgreen: "#008a17",
  };
  const OUTCOME_COLORS = {
    "Dismissed": C.blue, "Convicted": C.orange, "Deferred adjudication": C.green, "Probation": C.gold,
    "Acquitted": C.pink, "No bill": C.dgreen, "Other or unspecified": C.ink3,
  };
  const ENDING_COLORS = {
    "Completed": C.blue, "Revoked or adjudicated": C.orange, "Ended unsatisfactorily": C.green, "No end recorded": "#d4d4d4",
  };
  const DIVISION_COLORS = { Felony: C.blue, Misdemeanor: C.orange };
  const AGE = ["0 to 90 days", "91 to 180 days", "181 to 365 days", "Over 1 year"];
  const AGE_RAMP = ["#84b9f3", "#338ced", "#1b64be", "#0e3d7e"];
  const FONT = '"Segoe UI", system-ui, -apple-system, "Helvetica Neue", Roboto, Arial, sans-serif';
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  // Helpers --------------------------------------------------------------------------
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const el = (tag, cls, html) => { const e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; };
  const fmt = {
    int: (v) => (v == null ? "–" : Math.round(v).toLocaleString("en-US")),
    pct1: (v) => (v == null ? "–" : (v * 100).toFixed(1) + "%"),
    pct0: (v) => (v == null ? "–" : Math.round(v * 100) + "%"),
    compact: (v) => {
      if (v == null) return "";
      const a = Math.abs(v);
      if (a >= 1e6) return +(v / 1e6).toFixed(a >= 1e7 ? 0 : 1) + "M";
      if (a >= 1e3) return +(v / 1e3).toFixed(a >= 1e4 ? 0 : 1) + "K";
      return String(Math.round(v));
    },
  };
  const monthLabel = (s) => `${MONTHS[+s.slice(5, 7) - 1]} ${s.slice(0, 4)}`;
  const fyOfMonth = (s) => (+s.slice(5, 7) >= 9 ? +s.slice(0, 4) + 1 : +s.slice(0, 4));
  const fyShort = (y) => "FY" + String(y).slice(2);
  const luminance = (hex) => {
    const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
  };
  const contrast = (a, b) => { const [x, y] = [luminance(a), luminance(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
  const labelInk = (fill) => (contrast(fill, "#ffffff") >= contrast(fill, C.ink) ? "#ffffff" : C.ink);

  // Tooltips and axes shared by every chart.
  const TIP = {
    backgroundColor: "#fff", borderColor: C.hair, borderWidth: 1, padding: [8, 12], confine: true,
    textStyle: { color: C.ink, fontSize: 12.5, fontFamily: FONT },
    extraCssText: "box-shadow:0 6px 20px rgba(21,32,58,.12);border-radius:10px;",
  };
  const tipHead = (t) => `<div style="font-weight:600;margin-bottom:2px">${esc(t)}</div>`;
  const tipRow = (marker, name, val) =>
    `<div style="display:flex;justify-content:space-between;gap:20px;line-height:1.7"><span>${marker}${esc(name)}</span><b style="font-weight:600">${val}</b></div>`;
  const legend = (names) => ({
    data: names, top: 0, left: 0, icon: "circle", itemWidth: 9, itemHeight: 9, itemGap: 16, selectedMode: false,
    textStyle: { color: C.ink2, fontSize: 12.5, fontFamily: FONT },
  });
  const valueAxis = (formatter, extra = {}) => ({
    type: "value", min: 0, splitLine: { lineStyle: { color: C.grid } },
    axisLabel: { color: C.ink3, fontSize: 11.5, formatter }, ...extra,
  });
  const measure = (() => { const c = document.createElement("canvas").getContext("2d"); return (s, px = 12.5) => { c.font = `${px}px ${FONT}`; return c.measureText(s).width; }; })();
  const fitText = (s, max, px = 12.5) => {
    if (measure(s, px) <= max) return s;
    let t = s;
    while (t.length > 1 && measure(t + "…", px) > max) t = t.slice(0, -1);
    return t.trimEnd() + "…";
  };
  const base = (o) => ({ textStyle: { fontFamily: FONT, color: C.ink2 }, animationDuration: 450, animationDurationUpdate: 300, ...o });
  const dim = (hl, i) => (hl >= 0 && i !== hl ? 0.28 : 1);

  // Chart builders: each returns the ECharts option plus a table of the same numbers.
  function lineChart({ x, series, valueFmt = fmt.int, stack = false, total = false }) {
    const fyMode = x.length <= 12;
    const option = base({
      legend: series.length > 1 ? legend(series.map((s) => s.name)) : undefined,
      grid: { left: 4, right: 14, top: series.length > 1 ? 34 : 12, bottom: 2, containLabel: true },
      tooltip: {
        ...TIP, trigger: "axis", axisPointer: { type: "line", lineStyle: { color: "#C3CCD8" } },
        formatter: (ps) => {
          const rows = (stack ? ps.slice().reverse() : ps).map((p) => tipRow(p.marker, p.seriesName, valueFmt(p.value)));
          if (total) rows.push(tipRow("", "Total", valueFmt(ps.reduce((a, p) => a + (p.value || 0), 0))));
          return tipHead(monthLabel(x[ps[0].dataIndex])) + rows.join("");
        },
      },
      xAxis: {
        type: "category", data: x, boundaryGap: false,
        axisLine: { lineStyle: { color: C.axis } }, axisTick: { show: false },
        axisLabel: {
          color: C.ink2, fontSize: 12,
          interval: fyMode ? 0 : (i, v) => v.slice(5, 7) === "01" && +v.slice(0, 4) % 2 === 0,
          formatter: (v) => (fyMode ? MONTHS[+v.slice(5, 7) - 1] : v.slice(0, 4)),
        },
      },
      yAxis: valueAxis(fmt.compact),
      series: series.map((s) => ({
        name: s.name, type: "line", data: s.data, showSymbol: false, symbol: "circle", symbolSize: 7,
        stack: stack ? "all" : undefined, z: s.z || 2,
        lineStyle: { width: stack ? 0 : 2, color: s.color }, itemStyle: { color: s.color },
        areaStyle: s.area ? { color: s.color, opacity: stack ? 1 : 0.16 } : undefined,
        emphasis: { disabled: true },
      })),
    });
    const table = {
      cols: [{ key: "x", label: "Month" }, ...series.map((s, i) => ({ key: "s" + i, label: s.name, num: true, fmt: valueFmt }))],
      rows: x.map((m, j) => Object.fromEntries([["x", monthLabel(m)], ...series.map((s, i) => ["s" + i, s.data[j]])])),
    };
    return { option, table };
  }

  function columnChart({ cats, series, hl = -1, valueFmt = fmt.int, axisFmt = fmt.compact, refLine, catLabel = "Fiscal year" }) {
    const option = base({
      legend: series.length > 1 ? legend(series.map((s) => s.name)) : undefined,
      grid: { left: 4, right: 8, top: series.length > 1 ? 34 : 12, bottom: 2, containLabel: true },
      tooltip: {
        ...TIP, trigger: "axis", axisPointer: { type: "shadow", shadowStyle: { color: "rgba(21,32,58,.05)" } },
        formatter: (ps) => tipHead(ps[0].name) + ps.map((p) => tipRow(p.marker, p.seriesName, valueFmt(p.value))).join(""),
      },
      xAxis: { type: "category", data: cats, axisLine: { lineStyle: { color: C.axis } }, axisTick: { show: false }, axisLabel: { color: C.ink2, fontSize: 11.5, hideOverlap: true } },
      yAxis: valueAxis(axisFmt),
      series: series.map((s, k) => ({
        name: s.name, type: "bar", barMaxWidth: series.length > 1 ? 13 : 26, barGap: "12%",
        itemStyle: { color: s.color, borderRadius: [4, 4, 0, 0] },
        data: s.data.map((v, i) => ({ value: v, itemStyle: { color: s.colorFn ? s.colorFn(v, i) : s.color, opacity: dim(hl, i) } })),
        markLine: refLine != null && k === 0 ? {
          silent: true, symbol: "none", label: { show: false },
          lineStyle: { color: C.ink3, type: [4, 4], width: 1 }, data: [{ yAxis: refLine }],
        } : undefined,
      })),
    });
    const table = {
      cols: [{ key: "x", label: catLabel }, ...series.map((s, i) => ({ key: "s" + i, label: s.name, num: true, fmt: valueFmt }))],
      rows: cats.map((c, j) => Object.fromEntries([["x", c], ...series.map((s, i) => ["s" + i, s.data[j]])])),
    };
    return { option, table };
  }

  function hbarChart({ cats, values, name, color = C.blue, colorFn, valueFmt = fmt.int, labelFmt = fmt.compact, catLabel = "Category", labelWidth = 170 }) {
    const option = base({
      grid: { left: 4, right: 58, top: 4, bottom: 4, containLabel: true },
      tooltip: {
        ...TIP, trigger: "axis", axisPointer: { type: "shadow", shadowStyle: { color: "rgba(21,32,58,.05)" } },
        formatter: (ps) => tipHead(cats[ps[0].dataIndex]) + tipRow(ps[0].marker, name, valueFmt(ps[0].value)),
      },
      xAxis: { type: "value", show: false, min: 0 },
      yAxis: {
        type: "category", inverse: true, data: cats.map((c) => fitText(c, labelWidth)), axisLine: { show: false }, axisTick: { show: false },
        axisLabel: { color: C.ink2, fontSize: 12.5 },
      },
      series: [{
        name, type: "bar", barMaxWidth: 18, barCategoryGap: "32%",
        itemStyle: { borderRadius: [0, 4, 4, 0] },
        label: { show: true, position: "right", color: C.ink2, fontSize: 12, formatter: (p) => (p.value == null ? "" : labelFmt(p.value)) },
        data: values.map((v, i) => ({ value: v, itemStyle: { color: colorFn ? colorFn(v, i) : color } })),
      }],
    });
    const table = {
      cols: [{ key: "x", label: catLabel }, { key: "v", label: name, num: true, fmt: valueFmt }],
      rows: cats.map((c, i) => ({ x: c, v: values[i] })),
    };
    return { option, table, n: cats.length };
  }

  function shareChart({ cats, series, horizontal = true, hl = -1, labels = true, catLabel = "Category" }) {
    series = series.filter((s) => s.counts.some((c) => c > 0));
    const totals = cats.map((_, i) => series.reduce((a, s) => a + (s.counts[i] || 0), 0));
    const catAxis = {
      type: "category", data: horizontal ? cats.map((c) => fitText(c, 160)) : cats, inverse: horizontal,
      axisLine: { show: !horizontal, lineStyle: { color: C.axis } }, axisTick: { show: false },
      axisLabel: { color: C.ink2, fontSize: horizontal ? 12.5 : 11.5, hideOverlap: !horizontal },
    };
    const pctAxis = valueAxis((v) => Math.round(v * 100) + "%", { max: 1, interval: 0.25 });
    const option = base({
      legend: legend(series.map((s) => s.name)),
      grid: { left: 4, right: 14, top: 34, bottom: 2, containLabel: true },
      tooltip: {
        ...TIP, trigger: "axis", axisPointer: { type: "shadow", shadowStyle: { color: "rgba(21,32,58,.05)" } },
        formatter: (ps) => tipHead(cats[ps[0].dataIndex]) + ps.filter((p) => p.data.count > 0)
          .map((p) => tipRow(p.marker, p.seriesName, `${fmt.pct1(p.value)} <span style="color:${C.ink3};font-weight:400">· ${fmt.int(p.data.count)}</span>`)).join("")
          + tipRow("", "Total", fmt.int(totals[ps[0].dataIndex])),
      },
      xAxis: horizontal ? pctAxis : catAxis,
      yAxis: horizontal ? catAxis : pctAxis,
      series: series.map((s) => ({
        name: s.name, type: "bar", stack: "share", barMaxWidth: horizontal ? 26 : 22,
        itemStyle: { color: s.color, borderColor: "#fff", borderWidth: 1 },
        emphasis: { focus: "series" },
        label: labels ? { show: true, color: labelInk(s.color), fontSize: 11.5, fontWeight: 600, formatter: (p) => (p.value >= 0.1 ? fmt.pct0(p.value) : "") } : undefined,
        data: s.counts.map((c, i) => ({ value: totals[i] ? (c || 0) / totals[i] : null, count: c || 0, itemStyle: { opacity: dim(hl, i) } })),
      })),
    });
    const table = {
      cols: [{ key: "x", label: catLabel }, ...series.map((s, i) => ({ key: "s" + i, label: s.name, num: true, fmt: fmt.pct1 })), { key: "t", label: "Total", num: true, fmt: fmt.int }],
      rows: cats.map((c, j) => Object.fromEntries([["x", c], ...series.map((s, i) => ["s" + i, totals[j] ? (s.counts[j] || 0) / totals[j] : null]), ["t", totals[j]]])),
    };
    return { option, table };
  }

  // Tables with click-to-sort headers.
  function renderTable(host, spec) {
    const wrap = el("div", "table-wrap");
    const state = { key: spec.sortKey || null, dir: spec.sortDir || "desc" };
    const draw = () => {
      const rows = spec.rows.slice();
      if (state.key) {
        const col = spec.cols.find((c) => c.key === state.key);
        rows.sort((a, b) => {
          const x = a[state.key], y = b[state.key];
          if (x == null) return 1; if (y == null) return -1;
          const r = col.num ? x - y : String(x).localeCompare(String(y), "en", { numeric: true });
          return state.dir === "asc" ? r : -r;
        });
      }
      const head = spec.cols.map((c) => `<th class="${c.num ? "num" : ""}" data-key="${c.key}" ${state.key === c.key ? `aria-sort="${state.dir === "asc" ? "ascending" : "descending"}"` : ""}>${esc(c.label)}</th>`).join("");
      const body = rows.map((r) => "<tr>" + spec.cols.map((c) => {
        const v = r[c.key];
        const html = c.render ? c.render(v, r) : esc(c.fmt ? c.fmt(v) : v ?? "–");
        return `<td class="${c.num ? "num" : ""} ${c.wrap ? "wrap" : ""}">${html}</td>`;
      }).join("") + "</tr>").join("");
      wrap.innerHTML = `<table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
      wrap.querySelectorAll("th").forEach((th) => th.addEventListener("click", () => {
        const k = th.dataset.key, col = spec.cols.find((c) => c.key === k);
        state.dir = state.key === k ? (state.dir === "asc" ? "desc" : "asc") : (col.num ? "desc" : "asc");
        state.key = k; draw();
      }));
    };
    draw();
    host.appendChild(wrap);
    return wrap;
  }

  // Page definitions ---------------------------------------------------------------------
  const KPI = {
    filed: ["New cases filed", fmt.int, "New criminal cases filed in the period. Motions to revoke or adjudicate and other proceedings are counted separately."],
    disposed: ["Cases disposed", fmt.int, "New cases whose disposition date falls in the period."],
    clearance: ["Clearance rate", fmt.pct1, "Cases disposed ÷ new cases filed. Above 100% means the backlog is shrinking."],
    pending: ["Pending at period end", fmt.int, "New cases still open at the end of the period, including inactive cases such as outstanding warrants."],
    over1y: ["Pending over 1 year", fmt.int, "Open cases filed more than 365 days before the period end."],
    over1y_pct: ["% pending over 1 year", fmt.pct1, "Share of open cases older than one year."],
    median: ["Median days to disposition", fmt.int, "Median days from filing to disposition, for new cases disposed in the period."],
    within180: ["Disposed within 180 days", fmt.pct0, "Share of cases disposed in the period that took 180 days or less."],
    felony: ["Felony", fmt.int, "New cases filed in felony (district) courts."],
    misdemeanor: ["Misdemeanor", fmt.int, "New cases filed in misdemeanor (county) courts."],
    motions: ["Motions to revoke or adjudicate", fmt.int, "Motions to revoke probation or adjudicate guilt filed on existing cases."],
    dismissal: ["Dismissed", fmt.pct1, "Share of disposed cases that were dismissed."],
    conviction: ["Convicted (incl. probation)", fmt.pct1, "Share of disposed cases ending in a conviction, including probation."],
    deferred: ["Deferred adjudication", fmt.pct1, "Share of disposed cases given deferred adjudication."],
    supervision_completed: ["Supervision completed", fmt.pct1, "Of deferred adjudication and probation terms with a recorded ending, the share completed. Terms sentenced through FY2021."],
    records_checked: ["Records checked", fmt.int, "Every filing record checked by the data-quality rules, including duplicate copies."],
    records_with_issues: ["Records with issues", fmt.int, "Records failing at least one data-quality rule."],
    issue_rate: ["Issue rate", fmt.pct1, "Records with issues ÷ records checked."],
    duplicates: ["Exact duplicates removed", fmt.int, "Duplicate copies removed before counting."],
  };

  const partialNote = (ctx) => (ctx.meta.latest_fy_partial ? `${fyShort(ctx.meta.fiscal_years.at(-1))} is partial (${ctx.meta.latest_fy_months}).` : "");
  const fyNote = (ctx) => [partialNote(ctx), ctx.fy ? `${fyShort(ctx.fy)} highlighted.` : ""].filter(Boolean).join(" ");
  const fyHl = (ctx) => (ctx.fy ? ctx.series.by_fy.fy.indexOf(ctx.fy) : -1);
  const fyCats = (ctx) => ctx.series.by_fy.fy.map(fyShort);
  const months = (ctx) => {
    const m = ctx.series.monthly.month;
    const idx = m.map((_, i) => i).filter((i) => !ctx.fy || fyOfMonth(m[i]) === ctx.fy);
    return { idx, x: idx.map((i) => m[i]), pick: (arr) => idx.map((i) => arr[i]) };
  };
  const divisionSeries = (ctx, obj) => Object.entries(obj).map(([name, data]) => ({ name, data, color: DIVISION_COLORS[name] }));
  const outcomeSeries = (rows) => Object.keys(OUTCOME_COLORS).map((o) => ({ name: o, color: OUTCOME_COLORS[o], counts: rows.map((r) => r.outcomes[o] || 0) }));

  const PAGES = [
    {
      key: "overview", nav: "Overview", title: "Harris County criminal courts: caseload overview",
      sub: "New criminal cases in county (misdemeanor) and district (felony) courts",
      kpis: ["filed", "disposed", "clearance", "pending", "median"],
      panels: [
        { title: "New cases filed and disposed, by month", sub: () => "When disposed falls below filed, cases pile up.", span: 6,
          build: (ctx) => { const m = months(ctx), s = ctx.series.monthly;
            return lineChart({ x: m.x, series: [
              { name: "Filed", data: m.pick(s.filed), color: C.gray, z: 1 },
              { name: "Disposed", data: m.pick(s.disposed), color: C.blue, z: 2 }] }); } },
        { title: "Clearance rate by fiscal year", span: 6,
          sub: (ctx) => `Disposed ÷ filed. Orange: under 95%, when the backlog grew fastest. ${fyNote(ctx)}`,
          build: (ctx) => columnChart({ cats: fyCats(ctx), hl: fyHl(ctx), valueFmt: fmt.pct1, axisFmt: (v) => Math.round(v * 100) + "%", refLine: 1,
            series: [{ name: "Clearance rate", data: ctx.series.by_fy.clearance, color: C.gray, colorFn: (v) => (v != null && v < 0.95 ? C.orange : C.gray) }] }) },
        { title: "Pending caseload at month end", sub: () => "Hurricane Harvey flooded the courthouse in Aug 2017; COVID closed courts in 2020.", span: 6,
          build: (ctx) => { const m = months(ctx);
            return lineChart({ x: m.x, series: [{ name: "Pending cases", data: m.pick(ctx.series.monthly.pending), color: C.blue, area: true }] }); } },
        { title: "New cases by offense level", sub: () => "Class C misdemeanors are fine-only and belong in justice and municipal courts.", span: 6,
          build: (ctx) => hbarChart({ cats: ctx.d.levels.map((l) => l.name), values: ctx.d.levels.map((l) => l.filed), name: "New cases", catLabel: "Offense level" }) },
      ],
    },
    {
      key: "backlog", nav: "Backlog", title: "Backlog and time to disposition",
      sub: "How many cases are open, how old they are, and how long cases take to close",
      kpis: ["pending", "over1y", "over1y_pct", "median", "within180"],
      panels: [
        { title: "Pending caseload by case age", sub: () => "Darker is older. The top band is the long-term backlog.", span: 6,
          build: (ctx) => { const m = months(ctx);
            return lineChart({ x: m.x, stack: true, total: true,
              series: AGE.map((a, i) => ({ name: a, data: m.pick(ctx.series.monthly.pending_age[a]), color: AGE_RAMP[i], area: true })) }); } },
        { title: "Median days to disposition, by fiscal year", span: 6,
          sub: (ctx) => `Cases disposed in each year. ${fyNote(ctx)}`,
          build: (ctx) => columnChart({ cats: fyCats(ctx), hl: fyHl(ctx), axisFmt: fmt.int,
            series: divisionSeries(ctx, ctx.series.by_fy.median_by_division) }) },
        { title: "Median days to disposition, by offense level", sub: () => "More serious charges take longer to resolve.", span: 6,
          build: (ctx) => hbarChart({ cats: ctx.d.levels.map((l) => l.name), values: ctx.d.levels.map((l) => l.median), name: "Median days", labelFmt: fmt.int, catLabel: "Offense level" }) },
        { title: "Share of pending cases older than 1 year, by court", sub: () => "Old misdemeanor cases are mostly outstanding warrants.", span: 6, scroll: 300,
          build: (ctx) => { const c = ctx.d.courts.filter((r) => r.pending > 0).sort((a, b) => b.over1y_pct - a.over1y_pct);
            return hbarChart({ cats: c.map((r) => r.court), values: c.map((r) => r.over1y_pct), name: "% over 1 year", valueFmt: fmt.pct1, labelFmt: fmt.pct0, catLabel: "Court" }); } },
      ],
    },
    {
      key: "case-mix", nav: "Case mix", title: "What is being filed",
      sub: "Offense types, levels and arresting agencies for new cases",
      kpis: ["filed", "felony", "misdemeanor", "motions"],
      panels: [
        { title: "New cases by offense category", sub: () => "Grouped from the clerk's offense text.", span: 4, rows: 2, h: 640,
          build: (ctx) => hbarChart({ cats: ctx.d.categories.map((c) => c.name), values: ctx.d.categories.map((c) => c.filed), name: "New cases", catLabel: "Offense category", labelWidth: 175 }) },
        { title: "New cases by fiscal year", span: 8, sub: (ctx) => fyNote(ctx) || " ",
          build: (ctx) => columnChart({ cats: fyCats(ctx), hl: fyHl(ctx), series: divisionSeries(ctx, ctx.series.by_fy.filed_by_division) }) },
        { title: "Most common offenses", sub: () => "Top 25 by new cases. Click a column to sort.", span: 5, table: true,
          build: (ctx) => ({ table: { sortKey: "filed", sortDir: "desc",
            cols: [{ key: "name", label: "Offense (as recorded)", wrap: true }, { key: "category", label: "Category", wrap: true },
              { key: "filed", label: "New cases", num: true, fmt: fmt.int }, { key: "median", label: "Median days", num: true, fmt: fmt.int },
              { key: "dismissal", label: "Dismissed", num: true, fmt: fmt.pct0 }],
            rows: ctx.d.offenses } }) },
        { title: "New cases by agency", sub: () => "Arresting or filing agency.", span: 3,
          build: (ctx) => hbarChart({ cats: ctx.d.agencies.map((a) => a.name), values: ctx.d.agencies.map((a) => a.filed), name: "New cases", catLabel: "Agency", labelWidth: 120 }) },
      ],
    },
    {
      key: "courts", nav: "Courts", title: "Court scorecard",
      sub: "Each criminal court side by side. Filter by division to compare like with like",
      kpis: [],
      panels: [
        { title: "Court scorecard", sub: () => "Pending counts are at the end of the selected period. Click a column to sort.", span: 7, rows: 2, table: true, h: 640,
          build: (ctx) => ({ table: { cols: [
            { key: "court", label: "Court" }, { key: "division", label: "Division" },
            { key: "filed", label: "Filed", num: true, fmt: fmt.int }, { key: "disposed", label: "Disposed", num: true, fmt: fmt.int },
            { key: "clearance", label: "Clearance", num: true, render: (v) => (v != null && v < 0.95 ? `<span style="color:#C2410C;font-weight:600">${fmt.pct1(v)}</span>` : fmt.pct1(v)) },
            { key: "pending", label: "Pending", num: true, fmt: fmt.int }, { key: "over1y_pct", label: "% over 1 yr", num: true, fmt: fmt.pct1 },
            { key: "median", label: "Median days", num: true, fmt: fmt.int }],
            rows: ctx.d.courts } }) },
        { title: "Clearance rate by court, lowest first", sub: () => "Orange: under 95%. Courts 486th to 497th first heard cases in 2023 and 2024.", span: 5, scroll: 262,
          build: (ctx) => { const c = ctx.d.courts.filter((r) => r.clearance != null).sort((a, b) => a.clearance - b.clearance);
            return hbarChart({ cats: c.map((r) => r.court), values: c.map((r) => r.clearance), name: "Clearance rate", valueFmt: fmt.pct1, labelFmt: fmt.pct0, catLabel: "Court",
              colorFn: (v) => (v < 0.95 ? C.orange : C.blue) }); } },
        { title: "Pending cases by court, most first", sub: () => "Open cases at the end of the selected period.", span: 5, scroll: 262,
          build: (ctx) => { const c = ctx.d.courts.filter((r) => r.pending > 0).sort((a, b) => b.pending - a.pending);
            return hbarChart({ cats: c.map((r) => r.court), values: c.map((r) => r.pending), name: "Pending cases", labelFmt: fmt.int, catLabel: "Court" }); } },
      ],
    },
    {
      key: "outcomes", nav: "Outcomes", title: "How cases end",
      sub: "Outcomes of new cases disposed in the period",
      kpis: ["disposed", "dismissal", "conviction", "deferred", "supervision_completed"],
      panels: [
        { title: "Outcome by defense attorney type", sub: () => "Descriptive only: who gets which lawyer depends on custody and charge.", span: 6,
          build: (ctx) => shareChart({ cats: ctx.d.attorney.map((a) => a.name), series: outcomeSeries(ctx.d.attorney), catLabel: "Attorney type" }) },
        { title: "Outcome mix by fiscal year", span: 6,
          sub: (ctx) => `Dismissals rose from 27% of outcomes in FY2011 to about two thirds since FY2020. ${ctx.fy ? fyShort(ctx.fy) + " highlighted." : ""}`,
          build: (ctx) => { const o = ctx.series.by_fy.outcomes;
            return shareChart({ cats: fyCats(ctx), horizontal: false, hl: fyHl(ctx), labels: false, catLabel: "Fiscal year",
              series: Object.keys(OUTCOME_COLORS).filter((k) => o[k]).map((k) => ({ name: k, color: OUTCOME_COLORS[k], counts: o[k] })) }); } },
        { title: "Outcome by offense level", sub: () => "Felonies are dismissed less often than misdemeanors.", span: 6,
          build: (ctx) => shareChart({ cats: ctx.d.levels.map((l) => l.name), series: outcomeSeries(ctx.d.levels), labels: false, catLabel: "Offense level" }) },
        { title: "How supervision terms ended",
          sub: (ctx) => `Sentenced FY2011 to FY${ctx.meta.supervision_last_fy}, so most terms have ended. Counted across all of a case's filings.`, span: 6,
          empty: (ctx) => (ctx.d.supervision.length ? null : `Terms sentenced after FY${ctx.meta.supervision_last_fy} are mostly still running, so their endings aren't judged yet.`),
          build: (ctx) => shareChart({ cats: ctx.d.supervision.map((s) => s.name), catLabel: "Sentence",
            series: Object.keys(ENDING_COLORS).map((e) => ({ name: e, color: ENDING_COLORS[e], counts: ctx.d.supervision.map((s) => s.endings[e] || 0) })) }) },
      ],
    },
    {
      key: "data-quality", nav: "Data quality", title: "Data quality checks",
      sub: "Automated checks run on every record before it is counted",
      kpis: ["records_checked", "records_with_issues", "issue_rate", "duplicates"],
      panels: [
        { title: "Records flagged, by rule", sub: () => "One record can fail several rules.", span: 6,
          build: (ctx) => { const r = ctx.meta.rules.map((x) => ({ rule: x.rule, n: ctx.d.rules_flagged[x.key] || 0 })).sort((a, b) => b.n - a.n);
            return hbarChart({ cats: r.map((x) => x.rule), values: r.map((x) => x.n), name: "Records flagged", labelFmt: fmt.int, catLabel: "Rule", labelWidth: 200 }); } },
        { title: "Issue rate by fiscal year filed", span: 6,
          sub: (ctx) => `Recent filings are lower partly because some checks need a disposition. ${ctx.fy ? fyShort(ctx.fy) + " highlighted." : ""}`,
          build: (ctx) => columnChart({ cats: fyCats(ctx), hl: fyHl(ctx), valueFmt: fmt.pct1, axisFmt: (v) => Math.round(v * 100) + "%",
            series: [{ name: "Issue rate", data: ctx.series.by_fy.issue_rate, color: C.blue }] }) },
        { title: "Rule book", sub: () => "Every check, why it matters, and how many records it flagged.", span: 12, table: true, h: 300,
          build: (ctx) => ({ table: { sortKey: "flagged", sortDir: "desc",
            cols: [{ key: "rule", label: "Rule" },
              { key: "severity", label: "Severity", render: (v) => `<span class="pill ${esc(String(v).toLowerCase())}">${esc(v)}</span>` },
              { key: "what", label: "What it checks", wrap: true }, { key: "why", label: "Why it matters", wrap: true },
              { key: "flagged", label: "Flagged", num: true, fmt: fmt.int }],
            rows: ctx.meta.rules.map((x) => ({ ...x, flagged: ctx.d.rules_flagged[x.key] || 0 })) } }) },
      ],
    },
    { key: "about", nav: "About", title: "About this report", sub: "Sources, definitions and limits", kpis: [], panels: [], about: true },
  ];

  const ABOUT = (meta) => `
    <div class="card about" style="grid-column: span 6">
      <h3>What this shows</h3>
      <p>Criminal caseload for Harris County's 16 County Criminal Courts at Law (misdemeanors) and its criminal district courts (felonies), measured the way the Texas Office of Court Administration measures court performance: filings, dispositions, clearance rate, age of pending cases and time to disposition.</p>
      <h3>Source</h3>
      <p>Harris County District Clerk, Public Datasets: weekly historical criminal extracts, one row per case filing and disposition event, 2000 to today (${fmt.int(meta.rows_read)} rows in the extract of ${esc(meta.extract_date)}). Codes are decoded with the clerk's own record layout and data dictionary. The report window starts in FY2011; older filings are kept so their dispositions and open status still count.</p>
      <h3>Privacy</h3>
      <p>Names, birth dates, addresses, person IDs and attorney names are dropped when the files are read. This site holds only counts, rates and medians.</p>
      <h3>How it's built</h3>
      <p>Python and DuckDB clean the clerk's files into a Parquet star schema with data-quality rules. The Power BI report (semantic model and pages) is generated as code from the same model. This web version uses JSON summaries exported from the model and <a href="https://echarts.apache.org" target="_blank" rel="noopener">Apache ECharts</a>; its numbers match the Power BI report. Code and the Power BI project: <a href="https://github.com/Chinmay1220/docket" target="_blank" rel="noopener">github.com/Chinmay1220/docket</a>.</p>
    </div>
    <div class="card about" style="grid-column: span 6">
      <h3>Definitions</h3>
      <p><b>New case:</b> a filing whose instrument is an information, indictment, complaint or reindictment. Motions to revoke probation or adjudicate guilt are counted separately.</p>
      <p><b>Clearance rate:</b> cases disposed ÷ new cases filed in the same period.</p>
      <p><b>Pending:</b> a new case filed on or before the period end and not yet disposed, including inactive cases such as outstanding warrants.</p>
      <p><b>Time to disposition:</b> days from filing date to the first disposition.</p>
      <p><b>Supervision ending:</b> how a deferred adjudication or probation term ended (completed, revoked or adjudicated, ended unsatisfactorily). Counted per case number across all its filings, because a revocation is recorded on the motion to revoke and overwrites the original filing's disposition.</p>
      <p><b>Fiscal year:</b> Texas state fiscal year, September 1 to August 31.</p>
      <h3>Known limits</h3>
      <p>The extract shows each case's current state, not its full history. Expunged cases are removed by law. Outcome and offense groups come from keyword rules on the clerk's text, listed in pipeline/02_build_model.py.</p>
      <h3>Filters</h3>
      <p>Use the Fiscal year and Division filters in the left menu; they apply to every page. Every chart has a Table button that shows its numbers.</p>
    </div>`;

  // Data loading and rendering ------------------------------------------------------------
  const cache = new Map();
  const load = (name) => {
    if (!cache.has(name)) cache.set(name, fetch(`data/${name}.json`).then((r) => { if (!r.ok) throw new Error(`${name}: ${r.status}`); return r.json(); }));
    return cache.get(name);
  };

  let charts = [];
  let token = 0;
  let lastPage = null;

  function readState() {
    const [path, query] = location.hash.replace(/^#\/?/, "").split("?");
    const q = new URLSearchParams(query || "");
    const page = PAGES.find((p) => p.key === path) || PAGES[0];
    const fy = /^\d{4}$/.test(q.get("fy") || "") ? q.get("fy") : "all";
    const div = ["felony", "misdemeanor"].includes(q.get("div")) ? q.get("div") : "all";
    return { page, fy, div };
  }
  const hashFor = (page, fy, div) => {
    const q = new URLSearchParams();
    if (fy !== "all") q.set("fy", fy);
    if (div !== "all") q.set("div", div);
    return `#/${page}${q.toString() ? "?" + q : ""}`;
  };

  // Legends wrap on narrow cards: measure the items and push the plot down by whole lines.
  const legendTop = (names, width) => {
    let lines = 1, x = 0;
    for (const n of names) { const w = 14 + measure(n); if (x > 0 && x + w > width) { lines++; x = 0; } x += w + 16; }
    return 6 + 28 * lines;
  };

  function mountChart(host, built, height) {
    const box = el("div", "chart");
    box.style.height = height + "px";
    host.appendChild(box);
    const opt = built.option;
    let top = opt.legend ? legendTop(opt.legend.data, box.clientWidth || 600) : null;
    if (top) opt.grid.top = top;
    const inst = echarts.init(box, null, { renderer: "canvas" });
    inst.setOption(opt);
    const ro = new ResizeObserver(() => {
      if (opt.legend) { const t = legendTop(opt.legend.data, box.clientWidth); if (t !== top) { top = t; inst.setOption({ grid: { top } }); } }
      inst.resize();
    });
    ro.observe(box);
    charts.push({ inst, ro });
  }

  function renderPanel(grid, p, ctx) {
    const card = el("article", "card panel");
    card.style.gridColumn = `span ${p.span}`;
    if (p.rows) card.style.gridRow = `span ${p.rows}`;
    const head = el("div", "panel-head");
    const sub = p.sub ? p.sub(ctx) : "";
    head.appendChild(el("div", null, `<h2>${esc(p.title)}</h2>${sub ? `<p class="sub">${esc(sub)}</p>` : ""}`));
    card.appendChild(head);
    grid.appendChild(card);

    const emptyMsg = p.empty && p.empty(ctx);
    if (emptyMsg) { const e = el("div", "empty", esc(emptyMsg)); e.style.minHeight = (p.h || 290) + "px"; card.appendChild(e); return; }
    const built = p.build(ctx);
    const body = el("div");
    card.appendChild(body);
    if (p.table) { const w = renderTable(body, built.table); w.style.maxHeight = (p.h || 290) + "px"; return; }

    const showChart = () => {
      body.innerHTML = "";
      if (p.scroll) {
        const s = el("div", "scroll");
        s.style.maxHeight = p.scroll + "px";
        body.appendChild(s);
        mountChart(s, built, Math.max(p.scroll, built.n * 26 + 12));
      } else {
        mountChart(body, built, p.h || 290);
      }
    };
    const btn = el("button", "toggle", "Table");
    btn.type = "button";
    btn.title = "Show the numbers behind this chart";
    let asTable = false;
    btn.addEventListener("click", () => {
      asTable = !asTable;
      btn.textContent = asTable ? "Chart" : "Table";
      if (asTable) { body.innerHTML = ""; const w = renderTable(body, built.table); w.style.maxHeight = (p.scroll || p.h || 290) + "px"; }
      else showChart();
    });
    head.appendChild(btn);
    showChart();
  }

  async function render() {
    const st = readState();
    const my = ++token;
    document.querySelectorAll("#nav a").forEach((a) => { if (a.dataset.key === st.page.key) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
    $("#fy").value = st.fy; $("#div").value = st.div;
    document.querySelectorAll("#nav a").forEach((a) => { a.href = hashFor(a.dataset.key, st.fy, st.div); });

    let meta, series, d;
    try {
      [meta, series, d] = await Promise.all([load("meta"), load(`series-${st.div}`), load(`fy-${st.fy}-${st.div}`)]);
    } catch (err) {
      $("#grid").innerHTML = `<div class="card empty" style="grid-column: span 12">Could not load the data (${esc(err.message)}).</div>`;
      return;
    }
    if (my !== token) return;

    const ctx = { meta, series, d, fy: st.fy === "all" ? null : +st.fy, div: st.div };
    const page = st.page;
    $("#title").textContent = page.title;
    $("#subtitle").textContent = page.sub;
    document.title = `${page.nav} · Docket · Harris County criminal court analytics`;
    $("#partial").textContent = partialNote(ctx);

    charts.forEach(({ inst, ro }) => { ro.disconnect(); inst.dispose(); });
    charts = [];

    const kpis = $("#kpis");
    kpis.innerHTML = "";
    kpis.style.setProperty("--n", page.kpis.length || 1);
    for (const k of page.kpis) {
      const [label, f, def] = KPI[k];
      const v = d.kpi[k];
      let note = "";
      if (k === "pending" || k === "over1y" || k === "over1y_pct") note = d.kpi.period_end ? `at ${monthLabel(d.kpi.period_end)} month end` : "";
      if (k === "supervision_completed") note = v == null ? `terms sentenced by FY${meta.supervision_last_fy}` : `sentenced by FY${meta.supervision_last_fy}`;
      const tile = el("div", "card kpi", `<div class="kpi-label">${esc(label)}</div><div class="kpi-value">${esc(f(v))}</div>${note ? `<div class="kpi-note">${esc(note)}</div>` : ""}`);
      tile.title = def;
      kpis.appendChild(tile);
    }

    const grid = $("#grid");
    grid.innerHTML = "";
    if (page.about) grid.innerHTML = ABOUT(meta);
    for (const p of page.panels) renderPanel(grid, p, ctx);
    if (lastPage !== page.key) { window.scrollTo(0, 0); lastPage = page.key; }
  }

  async function init() {
    const nav = $("#nav");
    for (const p of PAGES) {
      const a = el("a", null, esc(p.nav));
      a.dataset.key = p.key;
      nav.appendChild(a);
    }
    const meta = await load("meta");
    const fySel = $("#fy");
    fySel.innerHTML = `<option value="all">All</option>` + meta.fiscal_years.slice().reverse().map((y) => `<option value="${y}">FY${y}${y === meta.fiscal_years.at(-1) && meta.latest_fy_partial ? " (partial)" : ""}</option>`).join("");
    $("#asof").textContent = `Through ${meta.as_of}`;
    const go = () => { const st = readState(); location.hash = hashFor(st.page.key, $("#fy").value, $("#div").value); };
    fySel.addEventListener("change", go);
    $("#div").addEventListener("change", go);
    window.addEventListener("hashchange", render);
    render();
  }

  if (window.echarts) init();
  else window.addEventListener("load", init);
})();
