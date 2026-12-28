/* NeoBangX Admin Frontend */

/* ---------- 剪贴板复制（兼容 HTTP 内网部署：execCommand 回退，不依赖安全上下文） ---------- */
function copyToClipboard(text) {
  return new Promise((resolve) => {
    const fallback = () => {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.setAttribute("wrap", "off");
      ta.style.cssText = "position:fixed;top:0;left:0;width:2em;height:2em;opacity:0;pointer-events:none;";
      document.body.appendChild(ta);
      const sel = document.getSelection();
      const restore = sel.rangeCount > 0 ? sel.getRangeAt(0) : null;
      ta.focus();
      ta.select();
      ta.setSelectionRange(0, ta.value.length);
      let ok = false;
      try { ok = document.execCommand("copy"); } catch { ok = false; }
      if (restore) {
        sel.removeAllRanges();
        sel.addRange(restore);
      }
      ta.remove();
      resolve(ok);
    };
    if (window.isSecureContext && navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(() => resolve(true), fallback);
    } else {
      fallback();
    }
  });
}

const ADMIN_THEMES = [
  { id: "paper", name: "宣纸", dot: "linear-gradient(135deg,#b4502a,#8c3316)" },
  { id: "celadon", name: "青瓷", dot: "linear-gradient(135deg,#0e6e5f,#0a5245)" },
  { id: "obsidian", name: "曜石", dot: "linear-gradient(135deg,#e9a15b,#cf7038)" },
  { id: "jade", name: "墨翠", dot: "linear-gradient(135deg,#5cb787,#2f8a66)" },
  { id: "sora", name: "悠空", dot: "linear-gradient(160deg,#6fa8d8 0%,#a8cbe8 55%,#eef6fc 100%)" },
];

/* 悠空主题：favicon 联动（云朵图标） */
const FAVICON_SORA = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Cdefs%3E%3ClinearGradient id='g' x1='0' y1='0' x2='0' y2='1'%3E%3Cstop offset='0' stop-color='%236fa8d8'/%3E%3Cstop offset='1' stop-color='%23a8cbe8'/%3E%3C/linearGradient%3E%3C/defs%3E%3Crect width='64' height='64' rx='14' fill='url(%23g)'/%3E%3Cpath d='M20 44a8 8 0 0 1-.9-15.95A11 11 0 0 1 40.5 24 9.5 9.5 0 0 1 44 42.9z' fill='white'/%3E%3C/svg%3E";

/* ===== LOG_FILTER_MODULE_START =====
   使用日志 · 筛选表达式语法（纯函数，无 DOM 依赖，可单独校验）

   一条表达式由若干「条件」组成：
     tool:title              工具包含 title（: 对文本=包含，对枚举/数值/日期=精确）
     -tool:title / !tool:title   排除（前缀 - / ! / 非），即 NOT
     tool=agent              精确等于（=）
     tokens>2000             数值比较（> >= < <=），支持 2k / 3w / 1.5m
     duration>10s            时长比较，支持 ms / s / 分
     date>=2026-11-01        日期比较（YYYY-MM-DD / 今天 / 昨天）
     "Agent 任务标题"         引号内可含空格；裸词在多个字段里自由搜索
     OR / 或 / |             或（组间 OR、组内 AND，AND 优先级更高）

   字段同时接受中文别名（工具 / 模型 / 状态 / 耗时 …），见 LOG_FILTER_FIELDS。
   解析结果编译成紧凑 AST 交给后端：{ v:1, g:[[{f,o,v,n},...],...] }
   g 为 OR 分组、组内 AND、n 为取反。后端只认白名单字段/运算符并参数化编译，
   不拼原始 SQL。每个条件保留在原文中的起止偏移，供条件 chips 精确删除。
   ================================================================ */
const LOG_FILTER_FIELDS = [
  { key: "tool",     label: "工具",       aliases: ["工具", "工具id", "tool_id"],              kind: "text",     example: "tool:title",       tip: "工具 ID 或名称：title（标题生成）/ agent / 13 …" },
  { key: "model",    label: "模型",       aliases: ["模型"],                                   kind: "text",     example: "model:gpt-4o",     tip: "模型 ID 或展示名（模糊）" },
  { key: "provider", label: "Provider",  aliases: ["供应商", "服务商"],                       kind: "text",     example: "provider:openai",  tip: "Provider ID 或名称" },
  { key: "status",   label: "状态",       aliases: ["状态"],                                   kind: "enum",     example: "status:异常",      tip: "成功 / 用户停止 / 异常" },
  { key: "code",     label: "使用码",     aliases: ["使用码", "码"],                           kind: "text",     example: "code:ABCD",        tip: "使用码（模糊）" },
  { key: "device",   label: "设备",       aliases: ["设备"],                                   kind: "text",     example: "device:7",         tip: "设备短码 / 备注 / 昵称 / 指纹；纯数字按设备 ID" },
  { key: "ip",       label: "IP",        aliases: ["地址"],                                   kind: "text",     example: "ip:192.168",       tip: "客户端 IP" },
  { key: "error",    label: "错误",       aliases: ["错误", "错误码", "error_code"],           kind: "text",     example: "error:timeout",    tip: "错误分类码（timeout / context_overflow …）或错误文本" },
  { key: "finish",   label: "结束原因",   aliases: ["结束原因", "finish_reason"],             kind: "text",     example: "finish:length",    tip: "上游结束原因；length 表示输出被截断" },
  { key: "step",     label: "内部步骤",   aliases: ["步骤", "step_name"],                     kind: "text",     example: "step:框架提取",    tip: "并行子调用的步骤名" },
  { key: "request",  label: "请求 ID",    aliases: ["请求id", "request_id", "请求"],          kind: "text",     example: "request:run_1",    tip: "请求 / 任务 ID" },
  { key: "tokens",   label: "总 Tokens",  aliases: ["tokens", "总token", "token"],            kind: "number",   example: "tokens>2k",        tip: "总 token 数；支持 k / w / m 后缀" },
  { key: "input",    label: "输入 Tokens",aliases: ["输入", "输入token", "prompt"],            kind: "number",   example: "input>1k",         tip: "输入 token 数" },
  { key: "output",   label: "输出 Tokens",aliases: ["输出", "输出token", "completion"],        kind: "number",   example: "output>500",       tip: "输出 token 数" },
  { key: "cached",   label: "缓存命中",   aliases: ["缓存", "缓存命中", "cached"],            kind: "number",   example: "cached>0",         tip: "缓存命中 token 数" },
  { key: "duration", label: "耗时",       aliases: ["耗时", "时长"],                           kind: "duration", example: "duration>10s",     tip: "耗时；支持 ms / s / 分" },
  { key: "units",    label: "扣费次数",   aliases: ["次数", "扣费"],                           kind: "number",   example: "units=0",          tip: "本次扣减额度次数；标题生成 / 辅助调用为 0" },
  { key: "fallback", label: "回退次数",   aliases: ["重试", "回退"],                           kind: "number",   example: "fallback>1",       tip: "Provider 回退尝试次数" },
  { key: "id",       label: "日志 ID",    aliases: ["编号", "日志id"],                         kind: "number",   example: "id>1000",          tip: "日志主键 ID" },
  { key: "date",     label: "日期",       aliases: ["日期", "时间"],                           kind: "date",     example: "date>=2026-11-01", tip: "YYYY-MM-DD / 今天 / 昨天；支持 > < 比较" },
];

const LOG_FILTER_ALIAS = (() => {
  const map = new Map();
  for (const f of LOG_FILTER_FIELDS) {
    map.set(f.key.toLowerCase(), f.key);
    for (const a of f.aliases) map.set(a.toLowerCase(), f.key);
  }
  return map;
})();
const LOG_FILTER_BY_KEY = (() => {
  const map = {};
  for (const f of LOG_FILTER_FIELDS) map[f.key] = f;
  return map;
})();

const LOG_FILTER_STATUS = {
  "success": "success", "成功": "success", "正常": "success",
  "cancelled": "cancelled", "用户停止": "cancelled", "停止": "cancelled", "取消": "cancelled",
  "error": "error", "异常": "error", "失败": "error", "错误": "error",
};
const LOG_FILTER_DATE_WORDS = { "today": 0, "今天": 0, "yesterday": -1, "昨天": -1 };

/* 快捷条件 / 组合示例：可视化按钮直接生成标准 token，点一下即切换 */
const LOG_FILTER_PRESET_GROUPS = [
  { title: "状态", items: [
    { label: "只看异常", token: "status:异常", hint: "status = error" },
    { label: "只看成功", token: "status:成功", hint: "status = success" },
    { label: "只看用户停止", token: "status:用户停止", hint: "status = cancelled" },
  ]},
  { title: "快捷排除", items: [
    { label: "排除标题生成", token: "-tool:title", hint: "过滤掉所有标题生成任务（tool_id = title）" },
    { label: "排除未扣费调用", token: "-units=0", hint: "只看实际扣减额度的请求" },
    { label: "排除 Agent", token: "-tool:agent", hint: "过滤掉 Agent 工作台请求" },
  ]},
  { title: "工具", items: [
    { label: "只看 Agent", token: "tool:agent", hint: "tool_id 含 agent" },
    { label: "只看工具 13", token: "tool=13", hint: "试卷可视化全解（并行）" },
    { label: "只看标题生成", token: "tool:title", hint: "tool_id 含 title" },
  ]},
  { title: "用量与质量", items: [
    { label: "大请求 >2k Tokens", token: "tokens>2k", hint: "总 token 数大于 2000" },
    { label: "慢请求 >10s", token: "duration>10s", hint: "耗时超过 10 秒" },
    { label: "输出被截断", token: "finish:length", hint: "上游以 length 结束" },
    { label: "超时错误", token: "error:timeout", hint: "失败分类为超时" },
  ]},
];
const LOG_FILTER_EXAMPLES = [
  { label: "排除标题生成", expr: "-tool:title" },
  { label: "异常且慢", expr: "status:异常 duration>10s" },
  { label: "异常或超时", expr: "status:异常 OR error:timeout" },
  { label: "某码的大请求", expr: "code:ABCD tokens>2k" },
  { label: "排除标题与 Agent", expr: "-tool:title -tool:agent" },
];
/* 工具栏里常驻的一键快捷（引用上面的对象，sig 在下方统一计算） */
const LOG_FILTER_QUICK = [
  LOG_FILTER_PRESET_GROUPS[1].items[0],
  LOG_FILTER_PRESET_GROUPS[0].items[0],
  LOG_FILTER_PRESET_GROUPS[3].items[1],
];

function lfIsSpace(ch) {
  return ch === " " || ch === "\t" || ch === "\n" || ch === "\r" || ch === "\u3000";
}
function lfQuoteEnd(ch) {
  if (ch === '"' || ch === "'") return ch;
  if (ch === "“") return "”";
  if (ch === "‘") return "’";
  return "";
}

/* 按空白切词，引号内的空格保留为一个值；start/end 是原文偏移（含引号） */
function tokenizeLogFilter(text) {
  const tokens = [];
  let i = 0;
  const n = text.length;
  while (i < n) {
    while (i < n && lfIsSpace(text[i])) i++;
    if (i >= n) break;
    const start = i;
    let buf = "";
    let end = "";
    while (i < n) {
      const ch = text[i];
      if (end) {
        if (ch === end) { end = ""; i++; continue; }
        buf += ch; i++; continue;
      }
      const q = lfQuoteEnd(ch);
      if (q) { end = q; i++; continue; }
      if (lfIsSpace(ch)) break;
      buf += ch; i++;
    }
    if (end) return { tokens: [], error: "引号未闭合" };
    tokens.push({ text: buf, start: start, end: i });
  }
  return { tokens: tokens, error: "" };
}

function isLogFilterOr(text) {
  return text.toLowerCase() === "or" || text === "或" || text === "|" || text === "||";
}

function parseLogFilterNumber(raw, kind) {
  let s = "";
  for (const ch of String(raw).toLowerCase()) {
    if (lfIsSpace(ch) || ch === "," || ch === "，" || ch === "_") continue;
    s += ch;
  }
  let i = s[0] === "-" ? 1 : 0;
  const numStart = i;
  let dots = 0;
  while (i < s.length) {
    const ch = s[i];
    if (ch >= "0" && ch <= "9") { i++; continue; }
    if (ch === "." && dots === 0) { dots = 1; i++; continue; }
    break;
  }
  if (i === numStart) return null;
  const num = Number(s.slice(0, i));
  if (!Number.isFinite(num)) return null;
  const u = s.slice(i);
  let result;
  if (kind === "duration") {
    if (u === "" || u === "ms" || u === "毫秒") result = num;
    else if (u === "s" || u === "秒") result = num * 1000;
    else if (u === "m" || u === "min" || u === "分" || u === "分钟") result = num * 60000;
    else return null;
  } else if (u === "") result = num;
  else if (u === "k" || u === "千") result = num * 1000;
  else if (u === "w" || u === "万") result = num * 10000;
  else if (u === "m" || u === "百万") result = num * 1000000;
  else return null;
  // 极大数值乘后缀会溢出成 Infinity，JSON.stringify 会把它变成 null，后端再拒绝；
  // 不如在解析阶段就当非法值挡掉，避免前后端口径不一致。
  return Number.isFinite(result) ? result : null;
}

function normalizeLogFilterDate(raw) {
  const v = String(raw).trim().toLowerCase();
  const off = LOG_FILTER_DATE_WORDS[v];
  if (off !== undefined) {
    const d = new Date();
    d.setDate(d.getDate() + off);
    return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
  }
  const p = v.split("-");
  if (p.length !== 3 || p[0].length !== 4 || p[1].length !== 2 || p[2].length !== 2) return null;
  const y = Number(p[0]), mo = Number(p[1]), da = Number(p[2]);
  const d = new Date(y, mo - 1, da);
  if (d.getFullYear() !== y || d.getMonth() !== mo - 1 || d.getDate() !== da) return null;
  return v;
}

function logFilterClauseSig(c) {
  return c.f + "|" + c.o + "|" + String(c.v).toLowerCase() + "|" + (c.n ? "1" : "0");
}

const LF_OPS = ["!=", "!:", ">=", "<=", ">", "<", "=", ":"];
const LF_OP_LABEL = { contains: "包含", eq: "等于", gt: "大于", gte: "不小于", lt: "小于", lte: "不大于" };

function parseLogFilterToken(t, expr) {
  const raw = expr.slice(t.start, t.end);
  let body = t.text;
  let n = false;
  while (body.length && (body[0] === "-" || body[0] === "!" || body[0] === "非")) {
    n = true;
    body = body.slice(1);
  }
  if (!body) return { error: "条件缺少内容" };

  let op = "", pos = -1;
  for (const cand of LF_OPS) {
    const p = body.indexOf(cand);
    if (p > 0 && (pos < 0 || p < pos)) { pos = p; op = cand; }
  }

  let f, o, v, def;
  if (pos < 0) {
    if (body.length > 200) return { error: "条件值过长（最多 200 字）" };
    f = "free"; o = "contains"; v = body;
  } else {
    const fieldRaw = body.slice(0, pos).trim().toLowerCase();
    f = LOG_FILTER_ALIAS.get(fieldRaw);
    if (!f) return { error: "未知字段「" + body.slice(0, pos).trim() + "」，可用：工具 / 模型 / 状态 / Provider / 使用码 / 设备 / IP / 耗时 / Tokens / 日期" };
    def = LOG_FILTER_BY_KEY[f];
    const isNot = op === "!=" || op === "!:";
    if (isNot) n = true;
    if (op === ":" || op === "!:") o = def.kind === "text" ? "contains" : "eq";
    else if (op === "=" || op === "!=") o = "eq";
    else o = { ">": "gt", ">=": "gte", "<": "lt", "<=": "lte" }[op];
    const cmp = o === "gt" || o === "gte" || o === "lt" || o === "lte";
    if (cmp && !(def.kind === "number" || def.kind === "duration" || def.kind === "date")) {
      return { error: "字段「" + def.label + "」不支持大小比较，请用 : 或 =" };
    }
    const valRaw = body.slice(pos + op.length);
    if (!valRaw.trim()) return { error: "条件「" + def.label + "」缺少值" };
    // 与后端白名单的上限保持一致，避免「前端说合法、后端 400」的错位
    if (valRaw.length > 200) return { error: "条件值过长（最多 200 字）" };
    if (f === "status") {
      const s = LOG_FILTER_STATUS[valRaw.trim().toLowerCase()];
      if (!s) return { error: "状态只能是 成功 / 用户停止 / 异常" };
      v = s;
    } else if (def.kind === "number" || def.kind === "duration") {
      const num = parseLogFilterNumber(valRaw, def.kind);
      if (num === null) return { error: "「" + valRaw + "」不是有效的" + (def.kind === "duration" ? "时长" : "数字") + "（可用 2k / 10s）" };
      v = num;
    } else if (def.kind === "date") {
      const d = normalizeLogFilterDate(valRaw);
      if (!d) return { error: "日期请用 YYYY-MM-DD，或 今天 / 昨天" };
      v = d;
    } else {
      v = valRaw.trim();
    }
  }

  const c = {
    f: f, o: o, v: v, n: n,
    raw: raw, start: t.start, end: t.end,
    label: (n ? "排除：" : "") + (def ? def.label : "全文") + " " + LF_OP_LABEL[o] + " " + v,
  };
  c.sig = logFilterClauseSig(c);
  return { clause: c };
}

function parseLogFilter(text) {
  const expr = String(text == null ? "" : text);
  const bad = (error) => ({ ok: false, error: error, ast: null, clauses: [], groups: [] });
  if (!expr.trim()) return { ok: true, error: "", ast: { v: 1, g: [] }, clauses: [], groups: [], empty: true };
  if (expr.length > 4000) return bad("表达式过长（最多 4000 字）");
  const tz = tokenizeLogFilter(expr);
  if (tz.error) return bad(tz.error);
  const groups = [];
  const clauses = [];
  let cur = [];
  for (const t of tz.tokens) {
    if (isLogFilterOr(t.text)) {
      if (!cur.length) return bad("OR / 或 前面缺少条件");
      groups.push(cur);
      cur = [];
      continue;
    }
    const r = parseLogFilterToken(t, expr);
    if (r.error) return bad(r.error);
    cur.push({ f: r.clause.f, o: r.clause.o, v: r.clause.v, n: r.clause.n });
    clauses.push(r.clause);
    if (clauses.length > 32) return bad("条件过多（最多 32 个）");
  }
  if (cur.length) groups.push(cur);
  else if (groups.length) return bad("OR / 或 后面缺少条件");
  if (groups.length > 8) return bad("OR 分组过多（最多 8 组）");
  return { ok: true, error: "", ast: { v: 1, g: groups }, clauses: clauses, groups: groups, empty: false };
}

function logFilterOperators(kind) {
  if (kind === "number" || kind === "duration" || kind === "date") {
    return [
      { sym: "=", label: "等于" }, { sym: ">", label: "大于" }, { sym: ">=", label: "≥" },
      { sym: "<", label: "小于" }, { sym: "<=", label: "≤" },
    ];
  }
  return [{ sym: ":", label: "包含" }, { sym: "=", label: "等于" }];
}

for (const g of LOG_FILTER_PRESET_GROUPS) {
  for (const p of g.items) {
    const r = parseLogFilter(p.token);
    p.sig = r.ok && r.clauses.length === 1 ? r.clauses[0].sig : p.token;
  }
}
/* ===== LOG_FILTER_MODULE_END ===== */

/* ---------------- 动态光影背景引擎 ---------------- */
function createBackground(canvas) {
  if (!canvas) return null;
  const ctx = canvas.getContext("2d");
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const coarse = matchMedia("(pointer: coarse)").matches;

  let raf = null;
  let t = Math.random() * 100;
  const mouse = { x: innerWidth * 0.72, y: innerHeight * 0.3 };
  const halo = { x: mouse.x, y: mouse.y, tx: mouse.x, ty: mouse.y };
  let pulses = [];
  let sparks = [];
  let clouds = [];
  let birds = [];
  let meteor = null;
  let meteorGap = 360 + Math.random() * 540;

  const parse = (s) => (s || "0,0,0").split(",").map((n) => parseFloat(n) || 0);
  const lerp3 = (a, b, k) => {
    a[0] += (b[0] - a[0]) * k;
    a[1] += (b[1] - a[1]) * k;
    a[2] += (b[2] - a[2]) * k;
  };
  const rgba = (c, a) => `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${a})`;

  function readTheme() {
    const cs = getComputedStyle(document.documentElement);
    return {
      g1: parse(cs.getPropertyValue("--c-glow-1")),
      g2: parse(cs.getPropertyValue("--c-glow-2")),
      gm: parse(cs.getPropertyValue("--c-glow-mouse")),
      p: parse(cs.getPropertyValue("--c-particle")),
      blend: cs.getPropertyValue("--c-glow-blend").trim() || "lighter",
      sky: parseFloat(cs.getPropertyValue("--c-sky")) || 0,
      rays: parseFloat(cs.getPropertyValue("--c-sky-rays")) || 0,
      stars: parseFloat(cs.getPropertyValue("--c-sky-stars")) || 0,
      birds: parseFloat(cs.getPropertyValue("--c-sky-birds")) || 0,
      bird: parse(cs.getPropertyValue("--c-sky-bird")),
      boost: parseFloat(cs.getPropertyValue("--c-glow-boost")) || 1,
      scale: parseFloat(cs.getPropertyValue("--c-glow-scale")) || 1,
    };
  }
  const cur = readTheme();
  let tgt = readTheme(); // 独立目标值，插值原地更新 cur，避免逐帧分配数组

  function wanderer(speed) {
    return {
      x: Math.random() * innerWidth,
      y: Math.random() * innerHeight,
      tx: Math.random() * innerWidth,
      ty: Math.random() * innerHeight,
      k: speed,
    };
  }
  const lights = [wanderer(0.0055), wanderer(0.0038), wanderer(0.0047)];
  function stepLights() {
    const W = innerWidth, H = innerHeight;
    for (const L of lights) {
      L.x += (L.tx - L.x) * L.k;
      L.y += (L.ty - L.y) * L.k;
      const dx = L.tx - L.x, dy = L.ty - L.y;
      if (dx * dx + dy * dy < 3600) {
        L.tx = W * (0.08 + Math.random() * 0.84);
        L.ty = H * (0.08 + Math.random() * 0.84);
      }
    }
  }

  let canvasDpr = 0;
  function resize() {
    const dpr = Math.min(devicePixelRatio || 1, 2);
    const width = Math.floor(innerWidth * dpr), height = Math.floor(innerHeight * dpr);
    if (canvas.width === width && canvas.height === height && canvasDpr === dpr) return false;
    canvasDpr = dpr;
    canvas.width = width;
    canvas.height = height;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return true;
  }
  resize();

  function spawn() {
    // 悠空主题的云絮：大团块、缓慢水平漂移，会被鼠标拨开、被光晕照亮
    clouds = Array.from({ length: coarse ? 6 : 10 }, () => ({
      x: Math.random() * innerWidth,
      y: innerHeight * (0.06 + Math.random() * 0.62),
      s: 50 + Math.random() * 110,
      v: 0.1 + Math.random() * 0.22,
      a: 0.14 + Math.random() * 0.14,
      ox: 0, oy: 0,
    }));
    // 悠空·白昼的飞鸟：一小群（一大两小，大的离“镜头”近），斜向缓缓掠过天际
    birds = Array.from({ length: 3 }, (_, i) => ({
      x: Math.random() * innerWidth,
      y: innerHeight * (0.1 + Math.random() * 0.32),
      s: i === 0 ? 28 + Math.random() * 5 : 17 + Math.random() * 4,
      vx: 0.35 + Math.random() * 0.25,
      vy: -(0.02 + Math.random() * 0.04),
      ph: i * 1.7 + Math.random(),
    }));
  }
  spawn();

  let resizeRaf = null;
  window.addEventListener("resize", () => {
    if (resizeRaf) return;
    resizeRaf = requestAnimationFrame(() => {
      resizeRaf = null;
      if (resize()) {
        spawn();
        // 画布尺寸变了，媒体查询断点（如手机档的 --c-glow-scale）可能翻转，重读目标值
        tgt = readTheme();
        // 减少动态效果模式没有帧循环，改变画布尺寸后必须补画。
        if (reduced) frame(true);
      }
    });
  }, { passive: true });
  window.addEventListener("mousemove", (e) => {
    mouse.x = e.clientX; mouse.y = e.clientY;
    halo.tx = e.clientX; halo.ty = e.clientY;
  }, { passive: true });
  /* 帧循环与暂停：两个独立开关——页面隐藏（visibilitychange）与数据刷新
     期间的程序性暂停（pauseBackgroundForFlush），互不覆盖；循环在任一开关
     置位后的下一跳自行退出（不依赖 cancelAnimationFrame 的可靠性），两者
     都清除后才由对应路径重新拉起。 */
  let hiddenPause = document.hidden;
  let flushPause = false;

  function loop() {
    if (hiddenPause || flushPause) { raf = null; return; }
    t += 0.0035;
    frame(false);
    raf = requestAnimationFrame(loop);
  }

  function stopChain() {
    if (raf) { cancelAnimationFrame(raf); raf = null; }
  }
  function suspend() {
    flushPause = true;
    stopChain();
  }
  function resume() {
    flushPause = false;
    if (!raf && !hiddenPause && !reduced && !document.hidden) loop();
  }

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) { hiddenPause = true; stopChain(); }
    else {
      hiddenPause = false;
      if (!raf && !flushPause && !reduced) loop();
    }
  });

  /* 光斑精灵缓存：稳态下同一颜色每帧重复出现（3 漫游光斑 + 鼠标双光晕 +
     10 云 × 5 团块 + 流星辉光 ≈ 55 次/帧），烘焙一次后统一 drawImage 贴图，
     省去每帧数十次 createRadialGradient + 6×addColorStop + 大面积渐变填充。
     颜色键与 rgba() 同样按通道取整；烘焙精灵的透明度衰减曲线
     (1 / .82 / .56 / .34 / .16 / 0) 与原渐变逐档一致，绘制时用 globalAlpha
     承载原 alpha —— 预乘合成下与逐帧建渐变的像素数学完全等价。
     主题过渡期颜色逐帧漂移、键不稳定：连续两帧出现同色才烘焙，
     过渡帧走原有直接建渐变路径，过渡观感与从前逐帧一致。 */
  const GLOW_SPRITE = 256;
  const GLOW_STOPS = [0, 0.2, 0.42, 0.64, 0.84, 1];
  const GLOW_DECAY = [1, 0.82, 0.56, 0.34, 0.16, 0];
  let frameNo = 0;
  const glowSeen = new Map();   // 颜色键 -> 首次出现帧号（只记一次，烘焙后即删）
  const glowCache = new Map();  // 颜色键 -> 烘焙好的精灵画布（稳态每主题 ≤ 6 张）

  function bakeGlowSprite(r0, g0, b0) {
    const c = document.createElement("canvas");
    c.width = c.height = GLOW_SPRITE;
    const g = c.getContext("2d");
    const half = GLOW_SPRITE / 2;
    const grad = g.createRadialGradient(half, half, 0, half, half, half);
    for (let i = 0; i < GLOW_STOPS.length; i++) {
      grad.addColorStop(GLOW_STOPS[i], `rgba(${r0},${g0},${b0},${GLOW_DECAY[i]})`);
    }
    g.fillStyle = grad;
    g.fillRect(0, 0, GLOW_SPRITE, GLOW_SPRITE);
    return c;
  }

  function glowSpot(x, y, r, color, alpha) {
    // 只跳过完全离开画布的贴图，运动状态仍照常更新。
    if (x + r <= 0 || y + r <= 0 || x - r >= innerWidth || y - r >= innerHeight) return;
    const r0 = color[0] | 0, g0 = color[1] | 0, b0 = color[2] | 0;
    const key = r0 * 65536 + g0 * 256 + b0;
    const sprite = glowCache.get(key);
    if (sprite) {
      glowCache.delete(key);
      glowCache.set(key, sprite); // LRU：常用颜色留在缓存
      ctx.globalAlpha = alpha;
      ctx.drawImage(sprite, x - r, y - r, r * 2, r * 2);
      ctx.globalAlpha = 1;
      return;
    }
    const seen = glowSeen.get(key);
    if (seen !== undefined && seen !== frameNo) {
      // 跨帧同色：烘焙精灵，此后在缓存有效期内走贴图
      const s = bakeGlowSprite(r0, g0, b0);
      glowCache.set(key, s);
      // 每张 RGBA 纹理约 256 KiB，最多 64 张，长期切主题也不会无限增长。
      if (glowCache.size > 64) glowCache.delete(glowCache.keys().next().value);
      glowSeen.delete(key);
      ctx.globalAlpha = alpha;
      ctx.drawImage(s, x - r, y - r, r * 2, r * 2);
      ctx.globalAlpha = 1;
      return;
    }
    if (seen === undefined) {
      if (glowSeen.size > 2000) glowSeen.clear(); // 防御：长期切主题的键位堆积上限
      glowSeen.set(key, frameNo);
    }
    // 首见帧 / 过渡漂移帧：保持原路径（逐帧建渐变）
    const g = ctx.createRadialGradient(x, y, 0, x, y, r);
    // 多段柔和衰减：减小相邻像素的色阶跳变，明显压制 radial-gradient 的色带
    g.addColorStop(0, rgba(color, alpha));
    g.addColorStop(0.2, rgba(color, alpha * 0.82));
    g.addColorStop(0.42, rgba(color, alpha * 0.56));
    g.addColorStop(0.64, rgba(color, alpha * 0.34));
    g.addColorStop(0.84, rgba(color, alpha * 0.16));
    g.addColorStop(1, rgba(color, 0));
    ctx.fillStyle = g;
    ctx.fillRect(x - r, y - r, r * 2, r * 2);
  }

  /* 悠空：一朵云 = 五个柔和团块的叠加 */
  const CLOUD_PUFFS = [[-0.9, 0.15, 0.55], [-0.35, -0.18, 0.7], [0.25, -0.3, 0.8], [0.85, 0.05, 0.6], [0, 0.24, 0.72]];
  function drawCloud(x, y, s, color, alpha) {
    for (const [ox, oy, or] of CLOUD_PUFFS) {
      glowSpot(x + ox * s, y + oy * s, s * or, color, alpha);
    }
  }

  /* 悠空·白昼：云隙光——角度缓缓摇摆、亮度呼吸脉动的阳光光束。
     光束的横向线性渐变只随 x 变化，按宽度烘焙 2px 高的横条后竖向拉伸绘制，
     逐列颜色与原逐帧建渐变完全一致（竖向无变化，拉伸不引入任何插值差异）。 */
  const beamCache = new Map();
  function beamStrip(w) {
    let s = beamCache.get(w);
    if (s) return s;
    const c = document.createElement("canvas");
    c.width = w; c.height = 2;
    const g = c.getContext("2d");
    const grad = g.createLinearGradient(0, 0, w, 0);
    grad.addColorStop(0, "rgba(255,246,222,0)");
    grad.addColorStop(0.5, "rgba(255,246,222,1)");
    grad.addColorStop(1, "rgba(255,246,222,0)");
    g.fillStyle = grad;
    g.fillRect(0, 0, w, 2);
    beamCache.set(w, c);
    return c;
  }
  function drawSunRays(W, H, strength, time) {
    const sway = Math.sin(time * 2.2) * 0.06;
    const pulse = 0.78 + 0.22 * Math.sin(time * 3.1);
    ctx.save();
    ctx.translate(W * 0.8, -H * 0.15);
    ctx.rotate(0.42 + sway);
    for (const [ox, w, a] of [[0, 150, 0.075], [220, 90, 0.05], [-200, 60, 0.032]]) {
      // 与原实现一致按 4 位小数取整 alpha，输入合成器的数值逐位相同
      ctx.globalAlpha = Number((a * strength * pulse).toFixed(4));
      ctx.drawImage(beamStrip(w), ox, 0, w, H * 1.9);
    }
    ctx.globalAlpha = 1;
    ctx.restore();
  }

  /* 悠空·白昼：一只飞鸟 = 实心剪影（前缘双弧 + 后缘围出翼面），翅膀上下扇动。
     翼面要有足够面积（后缘深压），尺寸、实心、深色都是为了隔着
     液态玻璃的 backdrop-filter 模糊后，看到的仍是一只“在扇翅膀的鸟”，
     而不是一团移动的黑点。 */
  function drawBird(b, color, alpha) {
    const f = Math.sin(b.ph);      // -1..1，翅膀上下扇动
    const s = b.s;
    const tipY = b.y - f * s * 0.62; // 翼尖高度随扇动摆动
    ctx.beginPath();
    // 前缘：左翼尖 → 身体 → 右翼尖（经典海鸥“M”形）
    ctx.moveTo(b.x - s, tipY);
    ctx.quadraticCurveTo(b.x - s * 0.5, b.y + s * 0.02, b.x, b.y + s * 0.16);
    ctx.quadraticCurveTo(b.x + s * 0.5, b.y + s * 0.02, b.x + s, tipY);
    // 后缘：右翼尖 → 尾部 → 左翼尖（深压到 0.5s 以下，围出肥厚的实心翼面，向翼尖收窄）
    ctx.quadraticCurveTo(b.x + s * 0.38, b.y + s * 0.66, b.x, b.y + s * 0.52);
    ctx.quadraticCurveTo(b.x - s * 0.38, b.y + s * 0.66, b.x - s, tipY);
    ctx.closePath();
    ctx.fillStyle = rgba(color, alpha);
    ctx.fill();
  }

  /* 悠空·星夜：不放常驻星星（隔着厚毛玻璃怎样都会糊脏），只留流星，
     且流星做得比真实的大得多、亮得多——三层叠光（外柔光带 + 中层晕 +
     暖白亮核）+ 头部大辉光，缓慢修长地划过，以美感为唯一目标。 */
  function drawMeteor(strength, time, animate) {
    if (!animate) return;
    // 流星：等待 → 划过 → 消散；出场有淡入，寿命长、速度慢，看得尽兴
    if (!meteor) {
      meteorGap -= 1;
      if (meteorGap <= 0) {
        const dir = Math.random() < 0.5 ? 1 : -1;
        meteor = {
          x: innerWidth * (0.25 + Math.random() * 0.55),
          y: innerHeight * (0.04 + Math.random() * 0.18),
          vx: dir * (2.6 + Math.random() * 1.4),
          vy: 1.2 + Math.random() * 0.6,
          life: 1,
        };
        meteorGap = 300 + Math.random() * 420;
      }
      return;
    }
    meteor.x += meteor.vx;
    meteor.y += meteor.vy;
    meteor.life -= 0.005;
    if (meteor.life <= 0 || meteor.y > innerHeight * 0.78) { meteor = null; return; }
    const fadeIn = Math.min(1, (1 - meteor.life) / 0.1);
    const a = meteor.life * fadeIn * strength;
    const tail = 46 + 26 * meteor.life;
    const tx = meteor.x - meteor.vx * tail;
    const ty = meteor.y - meteor.vy * tail;
    const stroke = (w, c0, c1, la) => {
      const g = ctx.createLinearGradient(meteor.x, meteor.y, tx, ty);
      g.addColorStop(0, rgba(c0, la * a));
      g.addColorStop(0.35, rgba(c1, la * 0.45 * a));
      g.addColorStop(1, rgba(c1, 0));
      ctx.strokeStyle = g;
      ctx.lineWidth = w;
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(meteor.x, meteor.y);
      ctx.lineTo(tx, ty);
      ctx.stroke();
    };
    stroke(13, [178, 207, 252], [150, 185, 245], 0.16);   // 外层柔光带
    stroke(5.2, [214, 231, 254], [180, 208, 250], 0.42);  // 中层晕
    stroke(2.6, [255, 253, 246], [226, 237, 253], 0.97);  // 暖白亮核
    glowSpot(meteor.x, meteor.y, 46, [232, 241, 254], 0.55 * a); // 头部大辉光
    glowSpot(meteor.x, meteor.y, 16, [255, 252, 244], 0.8 * a);  // 头部亮芯
  }

  function frame(staticOnly) {
    frameNo += 1;
    const W = innerWidth, H = innerHeight;
    // 保持原插值公式与每帧步长，只复用对象和颜色数组。
    lerp3(cur.g1, tgt.g1, 0.06);
    lerp3(cur.g2, tgt.g2, 0.06);
    lerp3(cur.gm, tgt.gm, 0.06);
    lerp3(cur.p, tgt.p, 0.06);
    lerp3(cur.bird, tgt.bird, 0.06);
    cur.blend = tgt.blend;
    cur.sky += (tgt.sky - cur.sky) * 0.06;
    cur.rays += (tgt.rays - cur.rays) * 0.06;
    cur.stars += (tgt.stars - cur.stars) * 0.06;
    cur.birds += (tgt.birds - cur.birds) * 0.06;
    cur.boost += (tgt.boost - cur.boost) * 0.06;
    cur.scale += (tgt.scale - cur.scale) * 0.06;
    ctx.clearRect(0, 0, W, H);
    ctx.globalCompositeOperation = cur.blend === "lighter" ? "lighter" : "source-over";

    if (!staticOnly) stepLights();
    const m = Math.max(W, H);
    glowSpot(lights[0].x, lights[0].y, m * 0.5, cur.g1, 0.09 * cur.boost * cur.scale);
    glowSpot(lights[1].x, lights[1].y, m * 0.46, cur.g2, 0.085 * cur.boost * cur.scale);
    glowSpot(lights[2].x, lights[2].y, m * 0.38, cur.gm, 0.05 * cur.boost * cur.scale);

    if (!staticOnly) {
      halo.x += (halo.tx - halo.x) * 0.07;
      halo.y += (halo.ty - halo.y) * 0.07;
    }
    glowSpot(halo.x, halo.y, 380 + 60 * (cur.boost - 1), cur.gm, 0.12 * cur.boost * cur.scale);
    glowSpot(halo.x, halo.y, 150, cur.gm, 0.06 * cur.boost * cur.scale);

    for (let i = pulses.length - 1; i >= 0; i--) {
      const pu = pulses[i];
      pu.r += 2.4 + pu.r * 0.04;
      pu.a *= 0.94;
      if (pu.a < 0.01) { pulses.splice(i, 1); continue; }
      ctx.beginPath();
      ctx.arc(pu.x, pu.y, pu.r, 0, Math.PI * 2);
      ctx.strokeStyle = rgba(cur.gm, Math.min(0.95, pu.a * 0.65 * cur.boost));
      ctx.lineWidth = 1.3;
      ctx.stroke();
    }

    for (let i = sparks.length - 1; i >= 0; i--) {
      const s = sparks[i];
      s.x += s.vx; s.y += s.vy;
      s.vx *= 0.965; s.vy *= 0.965;
      s.life -= 0.014;
      if (s.life <= 0) { sparks.splice(i, 1); continue; }
      ctx.beginPath();
      ctx.arc(s.x, s.y, s.r * (0.5 + s.life * 0.5), 0, Math.PI * 2);
      ctx.fillStyle = rgba(cur.gm, Math.min(0.95, s.life * 0.75 * cur.boost));
      ctx.fill();
    }

    ctx.globalCompositeOperation = "source-over";

    /* 悠空：云隙光 + 云絮漂移（鼠标可拨开、光晕可照亮）+ 白昼飞鸟 */
    if (cur.sky > 0.02) {
      if (cur.rays > 0.02) drawSunRays(W, H, Math.min(cur.sky, cur.rays), t);
      if (cur.stars > 0.02) drawMeteor(cur.stars, t, !staticOnly);
      for (const c of clouds) {
        if (!staticOnly) {
          c.x += c.v;
          if (c.x - c.s * 2.4 > W) {
            c.x = -c.s * 2.4;
            c.y = H * (0.06 + Math.random() * 0.62);
          }
          if (!coarse) {
            // 鼠标像风一样把云轻轻推开
            const dx = c.x + c.ox - mouse.x, dy = c.y + c.oy - mouse.y;
            const d2 = dx * dx + dy * dy;
            if (d2 < 67600) {
              const d = Math.sqrt(d2) || 1;
              const f = (260 - d) / 260;
              c.ox += (dx / d) * f * 2.2;
              c.oy += (dy / d) * f * 2.2;
            }
            c.ox *= 0.94; c.oy *= 0.94;
          }
        }
        const depth = c.s / 110;
        const px = c.x + c.ox + (mouse.x - W * 0.5) * 0.03 * depth;
        const py = c.y + c.oy + (mouse.y - H * 0.5) * 0.014 * depth;
        // 云飘到光晕附近时被阳光照亮
        const hx = px - halo.x, hy = py - halo.y;
        const lit = Math.max(0, 1 - Math.sqrt(hx * hx + hy * hy) / 320);
        drawCloud(px, py, c.s, cur.p, Math.min(0.55, c.a * cur.sky * (1 + lit * 0.7) * cur.scale));
      }
      if (cur.birds > 0.02) {
        for (const b of birds) {
          if (!staticOnly) {
            b.ph += 0.11;
            b.x += b.vx;
            b.y += b.vy;
            if (b.x - b.s * 2 > W || b.y < -20) {
              b.x = -b.s * 2;
              b.y = H * (0.12 + Math.random() * 0.3);
            }
          }
          drawBird(b, cur.bird, 0.55 * cur.birds);
        }
      }
    }

  }

  if (reduced) { frame(true); }
  else { loop(); }

  return {
    /* 数据刷新等重排突发期间由调用方暂停渲染，把合成器让给主线程 */
    suspend, resume,
    /* 点击反馈（涟漪 + 粒子）已交由 ba-click-fx 播放：见 click-fx.js 与
       vendor/ba-click-fx/。这里只保留光晕跟随，使程序化调用仍能把光晕引过去。
       pulses/sparks 数组与 frame() 里渲染它们的代码保留不动——空数组时循环零开销，
       将来要恢复原地涟漪把推入代码加回来即可。 */
    attract(x, y) {
      halo.tx = x; halo.ty = y;
    },
    themeChanged() { tgt = readTheme(); if (reduced) frame(true); },
  };
}

/* ============ 用量分析绑定缓存 ============
   Alpine 的 x-data 是深层响应式代理：缓存若放组件 this 上，重绑定 flush
   期间写入会再次触发依赖它的 effect 造成循环。因此放模块顶层，以
   analyticsData 的对象引用为失效条件，只用于消除一次 flush 内的重复
   计算（柱高 max、环形图几何、错误分类正则），不承载任何响应式状态。 */
const anaMemo = { ref: null, map: {} };
const anaErrCache = new Map();

function anaMemoized(self, key, fn) {
  if (anaMemo.ref !== self.analyticsData) {
    anaMemo.ref = self.analyticsData;
    anaMemo.map = {};
  }
  if (!(key in anaMemo.map)) anaMemo.map[key] = fn();
  return anaMemo.map[key];
}

/* AI 智力与算力打击评级：AAII v5.1.1 智能指数 → 分数段映射。
   唯一对照表，与用户端 frontend/script.js、Agent 端 rating.mjs 保持一致。
   原始浮点分先四舍五入到整数再匹配；低于 5 分或未录入一律未评级。 */
const AAII_V511_RATING_TIERS = [
  { level: 0, code: "unrated", label: "未评级", shortLabel: "未评级",
    min: -Infinity, max: 4, displayRange: "< 5 分", color: "#a1a1aa", gist: "尚未形成可展示的评级" },
  { level: 1, code: "artillery", label: "Lv.1 常规火炮级", shortLabel: "常规火炮",
    min: 5, max: 20, displayRange: "5–20 分", color: "#64748b",
    gist: "基础逻辑与轻量文本处理；已强于绝大多数普通人，仅在领域专家面前显现智力差距" },
  { level: 2, code: "thermobaric", label: "Lv.2 温压弹级", subLabel: "学科满分级", shortLabel: "温压弹",
    min: 21, max: 30, displayRange: "21–30 分", color: "#d97706",
    gist: "做题家巅峰：彻底打穿人类标准化考试（如高考英语除作文满分），高阶思辨仍受限于既有框架" },
  { level: 3, code: "atomic", label: "Lv.3 原子弹级", subLabel: "曼哈顿时刻", shortLabel: "原子弹",
    min: 31, max: 39, displayRange: "31–39 分", color: "#ea580c",
    gist: "初次眩晕瘫坐：单点突破人类专家盲区，解题解析极其细腻，开始让专业学者产生压迫感" },
  { level: 4, code: "hydrogen", label: "Lv.4 氢弹级", subLabel: "热核聚变", shortLabel: "氢弹",
    min: 40, max: 47, displayRange: "40–47 分", color: "#dc2626",
    gist: "规模化智力溢出：从裂变跃升至聚变，在复杂长链条推理与奥赛级难题上形成无死角覆盖" },
  { level: 5, code: "photoid", label: "Lv.5 光粒级", subLabel: "恒星引爆", shortLabel: "光粒",
    min: 48, max: 54, displayRange: "48–54 分", color: "#7c3aed",
    gist: "跨量级定点抹杀：以近光速质量点直接引爆恒星，定点攻克悬置数十年的单点数学猜想" },
  { level: 6, code: "dual_vector_foil", label: "Lv.6 二向箔级", subLabel: "维度坍缩", shortLabel: "二向箔",
    min: 55, max: 62, displayRange: "55–62 分", color: "#0e7490",
    gist: "连同思考过程一起二维化：不仅给出答案，更把人类探索范式的空间彻底拍扁" },
  { level: 7, code: "unknown", label: "未知", subLabel: "未知的未知", shortLabel: "未知",
    min: 63, max: Infinity, displayRange: "63 分及以上", color: "#52525b",
    gist: "超出评级体系上限：强度不可知，故不设打击级别" },
];

const AA_STRIKE_LEVELS = AAII_V511_RATING_TIERS
  .filter((tier) => tier.code !== "unrated")
  .map((tier) => ({
    lv: tier.level,
    min: tier.min,
    max: Number.isFinite(tier.max) ? tier.max : null,
    name: tier.label.replace(/^Lv\.\d+\s*/, ""),
    alias: tier.subLabel || "",
    color: tier.color,
    gist: tier.gist,
  }));

/* AA 指数 → 打击级别；留空、非数字或四舍五入后低于 5 分返回 null（未评级）。
   63 分及以上返回「未知」档（未知的未知）。 */
function aaLevelOf(aa) {
  const n = Number(aa);
  if (aa == null || aa === "" || !Number.isFinite(n)) return null;
  const rounded = Math.round(n);
  return AA_STRIKE_LEVELS.find((level) => rounded >= level.min && (level.max == null || rounded <= level.max)) || null;
}

/* 区间文案：48–54 分 / 63 分及以上 */
function aaRangeText(level) {
  return level.max == null ? `${level.min} 分及以上` : `${level.min}–${level.max} 分`;
}

function adminApp() {
  // 请求句柄不进入 Alpine 深层代理；只有最后一次查询可以更新列表与汇总。
  let logsRequest = 0;
  let logsAbort = null;
  let logDetailRequest = 0;
  let logDetailAbort = null;
  const logPayloadAborts = new Map();
  // 运行记录的请求 / 轮询句柄：不进入 Alpine 深层代理。
  let agentRunRequest = 0;
  let agentRunAbort = null;
  let agentTextRequest = 0;
  let agentTextAbort = null;
  let agentPollTimer = null;
  // 一次 Markdown 渲染可能上万个字符：同一份正文只渲染一次（换步即失效）
  let agentHtmlSource = null;
  let agentHtmlValue = "";
  let agentFocusReturn = null;
  return {
    version: "1.2.0",
    theme: "paper",
    themes: ADMIN_THEMES,
    tab: "dashboard",
    loading: false,
    refreshing: false,
    stats: {},
    securityWarning: false,
    securityBannerDismissed: false,
    rotatingSecret: false,
    codes: [],
    codesTotal: 0,
    codesLoading: false,
    codesError: "",
    codesPage: 1,
    codesPageSize: 20,
    codeQuery: "",
    codeEnabledFilter: "",
    codeEnabledMenuOpen: false,
    logs: [],
    logsTotal: 0,
    /* 列表三态：加载中 / 加载失败（带重试）/ 真的没有数据。
       原先三者都显示「暂无数据」，慢请求或后端挂掉时会被当成「确实没日志」 */
    logsLoading: false,
    logsError: "",
    logsPage: 1,
    logsPageSize: 30,
    logsPageSizeOptions: [30, 50, 100],
    logsSizeMenuOpen: false,
    logCode: "",
    logToolId: "",
    logModel: "",
    logDevice: "",
    logStart: "",
    logEnd: "",
    datePickerOpen: null,
    datePickerMode: "days",
    calYear: new Date().getFullYear(),
    calMonth: new Date().getMonth(),
    calHoverIso: "",
    calMonthNames: ["一月", "二月", "三月", "四月", "五月", "六月", "七月", "八月", "九月", "十月", "十一月", "十二月"],
    logsStatusFilter: "",
    logsStatusMenuOpen: false,
    logStatusOptions: [
      { id: "", label: "全部状态" },
      { id: "success", label: "成功" },
      { id: "cancelled", label: "用户停止" },
      { id: "error", label: "异常" },
    ],
    logSummary: {},
    // ============ 使用日志：筛选表达式与高级筛选弹窗 ============
    logFilterExpr: "",            // 人类可读表达式，与工具栏输入框 / 弹窗 textarea 双向绑定
    logFilterParsed: parseLogFilter(""), // parseLogFilter() 结果，供 chips / 校验提示 / 按钮态派生
    logFilterOpen: false,         // 高级筛选弹窗
    logFilterStale: false,        // 后端未接受筛选表达式时的常驻告警（旧版 / 参数丢失）
    logFilterFields: LOG_FILTER_FIELDS,
    logFilterPresets: LOG_FILTER_PRESET_GROUPS,
    logFilterExamples: LOG_FILTER_EXAMPLES,
    logFilterQuick: LOG_FILTER_QUICK,
    logFilterBuilderField: "tool",
    logFilterBuilderOp: ":",
    logFilterBuilderValue: "",
    logFilterBuilderNeg: false,
    logFilterBuilderError: "",
    logFilterToolOptions: [],
    // ============ 用量分析（顶级 LLM API 后台风格，全部自研 UI：分段选择 + div 条形 + SVG 折线 + conic 环形） ============
    analyticsDays: 30,
    analyticsDaysOptions: [
      { id: 7, label: "近 7 天" },
      { id: 14, label: "近 14 天" },
      { id: 30, label: "近 30 天" },
      { id: 90, label: "近 90 天" },
      { id: 0, label: "全部" },
    ],
    analyticsData: null,
    analyticsLoading: false,
    analyticsError: "",
    donutHover: null,
    // 详情抽屉
    logDetailOpen: false,
    logDetail: null,
    logDetailLoading: false,
    logDetailError: "",
    logSteps: [],
    logStepsPage: 1,
    logStepsTotal: 0,
    logStepsLoading: false,
    logStepsError: "",
    logPayloadPageSize: 4096,
    logPayloadParts: [],
    // null = 尚未读取；决定日志页「未开启记录」提示是否展示
    payloadRecording: null,
    // Agent 运行记录：步骤列表 / 运行信息两种右栏；正文按页懒加载，切步即丢弃
    agentRunOpen: false,
    agentLogId: null,
    agentRun: null,
    agentRunLoading: false,
    agentRunError: "",
    agentRefreshing: false,
    agentPane: "step",
    agentFilter: "all",
    agentQuery: "",
    agentEntryId: "",
    agentTab: "",
    agentTabLoading: false,
    agentText: null,
    agentTextError: "",
    agentRaw: false,
    agentPretty: true,
    purgeDays: null,
    purging: false,
    configForm: {
      default_model: "",
      models: [],
      chores_model: "",
      max_tokens: 4096,
      visual_paper_concurrency: 3,
      timeout: 120,
      first_token_timeout: 30,
      max_visible_models: 0,
      log_payload: false,
      log_retention_days: 0,
      tool_reasoning_rules: [],
      // 线路镜像：开关 + 两条线路地址（顺序无关，两条线路是对等的）
      mirror_enabled: false,
      mirror_origins: ["", ""],
      // 线路故障全局横幅开关：默认开，单线路（镜像未启用）时永不打扰
      mirror_banner_enabled: true,
      // Jev 决策模型（错误重试判定）：开关 + 端点 + Key + 模型名 + 超时。
      // api_key 存脱敏值（含 ****）时保存跳过该字段，后端保持原密钥
      jev_enabled: false,
      jev_base_url: "",
      jev_api_key: "",
      jev_model: "jev-latest",
      jev_timeout: 4,
      // 「描述需求找工具」用途开关：可在不改动错误判定开关的情况下单独关掉
      jev_tool_search_enabled: true,
    },
    // Jev 测试状态（与 Provider 测试相互独立）
    testingJev: false,
    jevTestResult: "",
    // 后端解析出的镜像状态（含 ready / reason），仅用于面板上的状态提示
    mirror: null,
    // 线路可用性探活（后端代测两条线路的 /api/health，按需 + 每 60s 轮询）
    mirrorHealth: { loading: false, checkedAt: "", results: [], summary: null, error: "" },
    mirrorBannerDismissed: false,
    _mirrorDismissKey: "",
    _mirrorPollTimer: null,
    savingConfig: false,
    /* 配置草稿：config/logsettings/mirror 三个页签共享同一份 configForm，
       统一走顶栏唯一的「保存设置 / 重置」。configSnapshot 是最近一次保存
       （或加载）后的快照，用于算脏（configDirty）；重置即回到快照。 */
    configSnapshot: "",
    get isConfigTab() {
      return this.tab === "config" || this.tab === "logsettings" || this.tab === "mirror";
    },
    get configSaving() {
      return !!this.savingConfig;
    },
    /* 脏检查：快照对比。Jev Key 回显是脱敏值（含 ****），保存时原样送回、
       后端跳过不覆盖——快照与表单都含同一脱敏值，对比结果不受影响。 */
    get configDirty() {
      try {
        return JSON.stringify(this.configForm || {}) !== (this.configSnapshot || "");
      } catch {
        return true;
      }
    },
    choresModelMenuOpen: false,
    ocrModelMenuOpen: false,
    // 工具推理规则（工具注册表来自 GET /api/admin/tools，与用户端分组一致）
    adminToolGroups: [],
    adminToolsLoaded: false,
    ruleModalOpen: false,
    ruleModalIndex: null,
    ruleForm: { id: "", tool_ids: [], reasoning_effort: "high", on_unsupported: "fallback" },
    ruleEffortMenuOpen: false,
    ruleEffortModes: [
      { id: "none", label: "none" },
      { id: "off", label: "off" },
      { id: "instant", label: "instant" },
      { id: "minimal", label: "minimal" },
      { id: "low", label: "low" },
      { id: "medium", label: "medium" },
      { id: "high", label: "high" },
      { id: "xhigh", label: "xhigh" },
      { id: "max", label: "max" },
    ],
    // MinerU 文档解析
    parseConfig: { mode: "precision", model: "pipeline", has_token: false, token_masked: "" },
    parseTokenInput: "",
    // parse 页同样走草稿：快照对比算脏，顶栏保存/重置统一落盘
    parseSnapshot: "",
    get isParseTab() {
      return this.tab === "parse";
    },
    get parseDirty() {
      try {
        return JSON.stringify({ config: this.parseConfig || {}, token: String(this.parseTokenInput || "") }) !== (this.parseSnapshot || "");
      } catch {
        return true;
      }
    },
    parseModelMenuOpen: false,
    testingMineru: false,
    savingMineru: false,
    get mineruModelLabel() {
      return this.parseConfig.model === "vlm" ? "vlm" : "pipeline（推荐）";
    },
    // Agent 工作台配置
    agentForm: {
      enabled: true,
      slides_enabled: false,
      max_steps: 24,
      max_tokens: 2000000,
      output_tokens: 16384,
      max_seconds: 1800,
      concurrency: 2,
      context_budget: 262144,
      keep_tail_steps: 4,
      provider_attempts: 3,
      retry_wait_cap_seconds: 60,
      mcp_enabled: false,
      mcp_url: "",
      mcp_token: "",
      clear_token: false,
      // 连接时发现的服务端工具名；保存后就是"已接入"的凭据
      mcp_tools: [],
      mcp_timeout: 45,
    },
    // agent 页同样走草稿：快照对比算脏，顶栏保存/重置统一落盘
    agentSnapshot: "",
    // 只有成功读到服务端配置后才允许保存/重置：首次加载失败时表单停在默认值，
    // 一按保存就会把默认值写回去（清掉 MCP 与预算）。
    agentLoaded: false,
    get isAgentTab() {
      return this.tab === "agent";
    },
    /* 草稿类页签（config/logsettings/mirror、parse、agent）共用的顶栏提示与保存条。
       三组互斥，同一时刻至多一个页签在编辑草稿 */
    get isDraftTab() {
      return this.isConfigTab || this.isParseTab || this.isAgentTab;
    },
    get pageDraftDirty() {
      return (this.isConfigTab && this.configDirty) || (this.isParseTab && this.parseDirty) || (this.isAgentTab && this.agentDirty);
    },
    get pageDraftSaving() {
      return !!(this.configSaving || this.savingMineru || this.agentSaving);
    },
    /* 窄屏底部保存条只有一份，按当前草稿页签分发到对应的保存/重置 */
    resetDraft() {
      if (this.isConfigTab) return this.resetConfigDraft();
      if (this.isParseTab) return this.resetParseDraft();
      if (this.isAgentTab) return this.resetAgentDraft();
    },
    saveDraft() {
      if (this.isConfigTab) return this.saveConfig();
      if (this.isParseTab) return this.saveMineru();
      if (this.isAgentTab) return this.saveAgent();
    },
    get agentDirty() {
      if (!this.agentLoaded) return false;
      try {
        return JSON.stringify(this.agentForm || {}) !== (this.agentSnapshot || "");
      } catch {
        return true;
      }
    },
    // 最近一次「测试连接」读到的工具名，以及由服务端推导的提供/缺失情况
    agentDiscovered: [],
    agentProvided: [],
    agentMissing: [],
    // 工具目录是对着哪个地址验证的：改了地址必须先重测，否则保存的是旧服务的目录
    agentVerifiedUrl: "",
    agentHasToken: false,
    agentSaving: false,
    agentConnecting: false,
    agentSearching: false,
    agentTestQuery: "高考英语 阅读理解",
    agentSearchOutput: "",
    get agentTokenHint() {
      if (this.agentForm.mcp_token) return "保存后使用这里填写的令牌。";
      return this.agentHasToken
        ? "已保存；留空保持不变，填写则替换。"
        : "尚未设置；不需要鉴权的服务可以留空。";
    },
    get agentToolsStatus() {
      if (!this.agentForm.mcp_url) return "先填 AnySearch 的 MCP 地址与令牌，再测试连接。";
      const saved = Array.isArray(this.agentForm.mcp_tools) ? this.agentForm.mcp_tools : [];
      if (!saved.length && !this.agentDiscovered.length) {
        return "先测试连接并读取工具；四个检索工具齐全后才能开启网页搜索。";
      }
      if ((this.agentMissing || []).length) {
        return `缺少 AnySearch 工具：${this.agentMissing.join("、")}。请重新测试连接并确认地址。`;
      }
      const names = (this.agentProvided || []).filter(Boolean);
      if (names.length === 4) {
        return `将提供 4 个联网工具：${names.join("、")}；score 是质量反馈，不提供给模型。`;
      }
      return "先测试连接，确认四个检索工具都在。";
    },
    // 多 Provider 聚合
    providers: [],
    modelProviderMap: {},
    modelProviderDetails: {},
    savingProvider: false,
    testingProviderId: null,
    // Provider 测试弹窗（弹窗选模型，自动预填 provider_model_id + prompt）
    providerTestModalOpen: false,
    providerTestForm: { providerId: "", model: "", provider_model_id: "", provider_slugs: "", prompt: "Hello" },
    providerTestModelMenuOpen: false,
    // Provider 弹窗
    providerModalOpen: false,
    providerForm: { id: "", name: "", base_url: "", api_key: "", enabled: true },
    // 模型 Provider 绑定弹窗（每模型独立优先级 + per-provider model id）
    modelProvidersModalOpen: false,
    modelProvidersModelId: "",
    modelProvidersModelName: "",
    modelProvidersOrdered: [], // [{provider_id, provider_model_id, provider_slugs}]
    orProviderPanelKey: null,
    openrouterEndpoints: {},
    orEndpointsLoading: "",
    savingModelProviders: false,
    modelProvidersDragIndex: null,
    modelProvidersDragOverIndex: null,
    modelProvidersPickOpen: true,
    modelProvidersOrderedOpen: true,
    // 模型表格内 Provider 拖拽
    providerDragModelId: null,
    providerDragIndex: null,
    providerDragOverIndex: null,
    // 日志 Provider 筛选
    logProvider: "",
    // 设备指纹
    devices: [],
    devicesTotal: 0,
    devicesLoading: false,
    devicesError: "",
    devicesPage: 1,
    devicesPageSize: 50,
    deviceQuery: "",
    // 设备编辑弹窗（备注 + 自选颜色）
    deviceModalOpen: false,
    savingDevice: false,
    deviceForm: { id: null, short_code: "", auto_name: "", note: "", color: "" },
    // 设备画像抽屉（GET /api/admin/devices/{id}，摘要翻译 + 使用分布）
    deviceDetailOpen: false,
    deviceDetail: null,
    deviceDetailLoading: false,
    deviceDetailError: "",
    // AI 用户画像（POST /api/admin/devices/{id}/ai-profile，Chores 模型生成并落库）
    aiProfileGenerating: false,
    aiProfileError: "",
    aiProfileHtml: "",
    deviceColors: [
      "#c0392b", "#d35400", "#b7791f", "#1e8449", "#0e6e5f", "#148f77",
      "#2471a3", "#2e86c1", "#6c3483", "#884ea0", "#ad1457", "#ca6f1e",
      "#5d6d7e", "#2c3e50",
    ],
    // 模型添加/编辑弹窗
    modelModalOpen: false,
    modelModalIndex: null,
    modelForm: {
      concurrency_mode: "default", visual_paper_concurrency: 3,
      id: "", name: "", description: "", aa_index: null, reasoning_effort: "", extra_body: "",
      user_usable: true, ocr_usable: false, chores_usable: true, agent_usable: false, enabled: true,
      is_free: false, free_no_code: false, agent_free: false,
      free_limits: { minute: 0, hour: 0, day: 0, week: 0, month: 0 },
      agent_free_limits: { minute: 0, hour: 0, day: 0, week: 0, month: 0 },
    },
    freeLimitsOpen: false,
    agentFreeLimitsOpen: false,
    freeLimitKeys: [
      { key: "minute", label: "每分钟" },
      { key: "hour", label: "每小时" },
      { key: "day", label: "每天" },
      { key: "week", label: "每周" },
      { key: "month", label: "每月" },
    ],
    // 模型拖拽排序
    dragIndex: null,
    dragOverIndex: null,
    dragOverBefore: false,
    effortPresets: [
      { id: "default", value: "", label: "default", hint: "留空，跟随模型默认" },
      { id: "none", value: "none", label: "none", hint: "none" },
      { id: "off", value: "off", label: "off", hint: "off" },
      { id: "instant", value: "instant", label: "instant", hint: "instant" },
      { id: "minimal", value: "minimal", label: "minimal", hint: "minimal" },
      { id: "low", value: "low", label: "low", hint: "low" },
      { id: "medium", value: "medium", label: "medium", hint: "medium" },
      { id: "high", value: "high", label: "high", hint: "high" },
      { id: "xhigh", value: "xhigh", label: "xhigh", hint: "xhigh" },
      { id: "max", value: "max", label: "max", hint: "max" },
    ],
    createOpen: false,
    creating: false,
    createForm: { quota: 10, count: 1, note: "" },
    quotaPresets: [
      { value: 1, label: "1" },
      { value: 3, label: "3" },
      { value: 5, label: "5" },
      { value: 10, label: "10" },
      { value: 50, label: "50" },
      { value: 100, label: "100" },
      { value: 200, label: "200" },
      { value: 500, label: "500" },
      { value: 1000, label: "1000" },
      { value: -1, label: "∞ 无限" },
    ],
    createdItems: [],
    quotaModalOpen: false,
    savingQuota: false,
    // 使用码备注弹窗
    codeNoteModalOpen: false,
    savingCodeNote: false,
    codeNoteForm: { id: null, code: "", note: "" },
    editingQuotaId: null,
    editingQuotaCode: "",
    editingQuotaUsed: 0,
    editingQuotaValue: 10,
    // 重置用量确认弹窗
    resetUsageModalOpen: false,
    resettingUsage: false,
    resetUsageForm: { id: null, code: "", used: 0, quota: 0 },
    // 通用确认弹窗（替代浏览器原生 confirm）
    confirmOpen: false,
    confirmTitle: "",
    confirmMessage: "",
    confirmText: "确定",
    confirmCancelText: "取消",
    confirmDanger: false,
    _confirmResolve: null,
    toasts: [],

    get pageTitle() {
      return (
        {
          dashboard: "概览",
          agent: "Agent 工作台",
          analytics: "用量分析",
          codes: "使用码管理",
          logs: "使用日志",
          devices: "设备指纹",
          logsettings: "日志设置",
          config: "API 配置",
          parse: "文档解析",
          mirror: "线路镜像",
        }[this.tab] || "管理后台"
      );
    },
    get pageDesc() {
      return (
        {
          dashboard: "查看整体使用情况与快捷入口",
          agent: "配置 Agent 工作台的执行预算与网页搜索。",
          analytics: "像顶级 LLM API 后台一样看开销大头、趋势与性能瓶颈",
          codes: "生成、启用/禁用/删除使用码，查看额度",
          logs: "查看每次工具调用的详细记录",
          devices: "按浏览器指纹聚合设备，备注区分不同用户",
          logsettings: "配置原始数据记录开关与日志保留策略",
          config: "管理 LLM 密钥、模型与调用参数",
          parse: "配置 PDF 云端解析：精准/轻量模式、模型与 Token",
          mirror: "配置多线路镜像与可用性检测",
        }[this.tab] || ""
      );
    },
    get codeEnabledFilterLabel() {
      const map = { "": "全部状态", true: "已启用", false: "已禁用" };
      return map[this.codeEnabledFilter] || "全部状态";
    },
    get logsStatusFilterLabel() {
      const opt = this.logStatusOptions.find((o) => o.id === this.logsStatusFilter);
      return opt ? opt.label : "全部状态";
    },
    get hasLogFilters() {
      return !!(
        this.logCode.trim() ||
        this.logToolId.trim() ||
        this.logModel.trim() ||
        this.logProvider.trim() ||
        (this.logDevice || "").trim() ||
        this.logsStatusFilter ||
        this.logStart ||
        this.logEnd ||
        this.logFilterExpr.trim()
      );
    },
    get logsPageCount() {
      return Math.max(1, Math.ceil(this.logsTotal / this.logsPageSize));
    },
    /* 表达式有效时给弹窗用的即时匹配数（结果来自同一次 loadLogs 的 summary，无需额外请求） */
    get logFilterMatchText() {
      if (!this.logFilterParsed || !this.logFilterParsed.ok) return "语法有误，修正后自动查询";
      if (!this.logFilterParsed.clauses.length) return "留空表示不筛选；输入条件即时生效";
      if (this.logFilterStale) return "筛选条件未被后端接受，当前匹配数不是筛选后的结果";
      return `✓ ${this.logFilterParsed.clauses.length} 个条件生效 · 当前匹配 ${this.fmtNum(this.logSummary.total)} 条`;
    },
    /* Agent 运行记录：只在这里派生展示数据，不改后端返回结构 */
    get agentEntries() {
      return (this.agentRun && this.agentRun.entries) || [];
    },
    get agentVisibleEntries() {
      const kind = this.agentFilter;
      const query = (this.agentQuery || "").trim().toLowerCase();
      return this.agentEntries.filter((entry) => {
        const problem = ["failed", "interrupted", "incomplete"].includes(entry.status) ||
          !!entry.details?.error_code;
        if (kind === "problem" && !problem) return false;
        if (kind !== "all" && kind !== "problem" && entry.kind !== kind) return false;
        if (!query) return true;
        const text = [entry.label, entry.kind, entry.details?.error, entry.details?.provider_id,
          entry.details?.model_name, entry.details?.model]
          .filter(Boolean).join(" ").toLowerCase();
        return text.includes(query);
      });
    },
    get agentKindCounts() {
      const counts = { all: 0, model: 0, tool: 0, review: 0, compaction: 0, problem: 0 };
      for (const entry of this.agentEntries) {
        counts.all += 1;
        if (counts[entry.kind] != null) counts[entry.kind] += 1;
        if (["failed", "interrupted", "incomplete"].includes(entry.status) || entry.details?.error_code) {
          counts.problem += 1;
        }
      }
      return counts;
    },
    get agentEntry() {
      const visible = this.agentVisibleEntries;
      return visible.find((entry) => entry.id === this.agentEntryId) || visible[0] || null;
    },
    get agentIndex() {
      const entry = this.agentEntry;
      const index = this.agentEntries.findIndex((item) => item.id === entry?.id);
      return index < 0 ? 0 : index;
    },
    get agentRenderHtml() {
      // 只有「完整加载的模型输出」才走 Markdown：分页的局部文本渲染出来会断在半个结构里
      if (!this.agentText || !this.agentText.full || this.agentRaw) return "";
      if (this.agentText.kind !== "output") return "";
      if (agentHtmlSource === this.agentText) return agentHtmlValue;
      agentHtmlSource = this.agentText;
      agentHtmlValue = this.renderAiProfile(this.agentText.text);
      return agentHtmlValue;
    },
    get agentReviewData() {
      if (this.agentRaw || this.agentTab !== "review" || !this.agentText || !this.agentText.full) return null;
      try {
        const data = JSON.parse(this.agentText.text);
        return data && Array.isArray(data.issues) ? data : null;
      } catch {
        return null;
      }
    },
    get defaultModelLabel() {
      const m = this.configForm.models.find((x) => x.id === this.configForm.default_model);
      if (m) return m.name || m.id;
      return this.configForm.default_model || "请选择默认模型";
    },
    get choresModelLabel() {
      if (!this.configForm.chores_model) return `跟随默认（${this.defaultModelLabel}）`;
      const m = this.configForm.models.find((x) => x.id === this.configForm.chores_model);
      if (m) return m.name || m.id;
      return this.configForm.chores_model;
    },
    get ocrModelLabel() {
      if (!this.configForm.ocr_model) return `跟随默认（${this.defaultModelLabel}）`;
      const m = this.configForm.models.find((x) => x.id === this.configForm.ocr_model);
      if (m) return m.name || m.id;
      return this.configForm.ocr_model;
    },
    /* 用途选择器只列勾了对应能力且未禁用的模型：从源头不给选，省得选了再被后端拦下 */
    get choresSelectableModels() {
      return this.configForm.models.filter(
        (m) => m.enabled !== false && m.chores_usable !== false
      );
    },
    get ocrSelectableModels() {
      return this.configForm.models.filter(
        (m) => m.enabled !== false && !!m.ocr_usable
      );
    },
    /* 「跟随默认」这一项的前提是默认模型自己开了对应能力：
       默认模型干不了这件事时跟随它，等于配了个干不了的模型 */
    get defaultModelEntry() {
      return this.configForm.models.find((m) => m.id === this.configForm.default_model) || null;
    },
    get canFollowDefaultForChores() {
      const m = this.defaultModelEntry;
      return !!m && m.enabled !== false && m.chores_usable !== false;
    },
    get canFollowDefaultForOcr() {
      const m = this.defaultModelEntry;
      return !!m && m.enabled !== false && !!m.ocr_usable;
    },
    /* 模型表格里的用途徽章：只列出勾上的项，禁用模型由红色徽章单独表达 */
    modelCapabilityTags(m) {
      const tags = [];
      if (m.user_usable !== false) tags.push("用户");
      if (m.ocr_usable) tags.push("OCR");
      if (m.chores_usable !== false) tags.push("Chores");
      if (m.agent_usable) tags.push("Agent");
      return tags;
    },
    get defaultModelMissing() {
      return (
        !!this.configForm.default_model &&
        this.configForm.models.length > 0 &&
        !this.configForm.models.some((m) => m.id === this.configForm.default_model && m.user_usable !== false && m.enabled !== false)
      );
    },
    get providersById() {
      const map = {};
      for (const p of this.providers) map[p.id] = p;
      return map;
    },
    get hasUnboundModels() {
      return this.configForm.models.some((m) => m.enabled !== false && !(this.modelProviderMap[m.id] && this.modelProviderMap[m.id].length));
    },
    get unboundModelCount() {
      return this.configForm.models.filter((m) => m.enabled !== false && !(this.modelProviderMap[m.id] && this.modelProviderMap[m.id].length)).length;
    },
    /* 线路镜像的当前状态文案（以后端已保存的配置为准，不含尚未保存的编辑） */
    get mirrorStatusText() {
      const m = this.mirror;
      if (!m) return "";
      if (!m.enabled) return "当前状态：未启用。";
      if (m.reason === "need_two_origins") return "当前状态：已开启，但线路地址不足两条，镜像不会生效。";
      const origins = Array.isArray(m.origins) ? m.origins : [];
      return `当前状态：已启用，${origins.join("  ↔  ")}`;
    },
    /* 两条线路协议不一致时给出警告：https 页面里加载 http 的 iframe 会被浏览器
       当作混合内容直接拦掉，那一条线上镜像会静默失效，而配置看起来完全正常。 */
    get mirrorMixedScheme() {
      const list = (this.configForm.mirror_origins || []).map((s) => String(s || "").trim()).filter(Boolean);
      if (list.length < 2) return false;
      const schemes = new Set(list.map((o) => (o.split("://")[0] || "").toLowerCase()));
      return schemes.size > 1;
    },
    /* 线路可用性：以后端探活结果为准（this.mirrorHealth），未检测时不告警 */
    get mirrorBannerEnabled() {
      // 已保存配置为准（草稿未保存前不改变横幅行为）；老数据缺键时按默认开启
      if (!this.mirror || this.mirror.banner_enabled === undefined) return true;
      return !!this.mirror.banner_enabled;
    },
    get mirrorHasFault() {
      if (!this.mirror || !this.mirror.ready) return false;
      const s = this.mirrorHealth && this.mirrorHealth.summary;
      if (s && typeof s.all_ok === "boolean") return !s.all_ok;
      return (this.mirrorHealth.results || []).some((r) => !r.ok);
    },
    get mirrorFaults() {
      return (this.mirrorHealth.results || []).filter((r) => !r.ok);
    },
    get mirrorFaultText() {
      return this.mirrorFaults.map((r) => `${r.origin}（${r.error || "不可用"}）`).join("；");
    },
    get mirrorBannerVisible() {
      return this.mirrorHasFault && this.mirrorBannerEnabled && !this.mirrorBannerDismissed;
    },
    get mirrorHealthText() {
      const h = this.mirrorHealth;
      if (!this.mirror || !this.mirror.enabled) return "";
      if (this.mirror.reason === "need_two_origins") return "";
      if (h.error) return `检测失败：${h.error}`;
      if (!h.checkedAt) return "尚未检测，点击「立即检测」查看两条线路是否可用。";
      const okCount = (h.results || []).filter((r) => r.ok).length;
      const total = (h.results || []).length;
      if (!total) return `检测于 ${this.fmtTime(h.checkedAt)}，暂无结果。`;
      if (okCount === total) {
        const ms = h.results.map((r) => `${r.latency_ms}ms`).join(" / ");
        return `检测于 ${this.fmtTime(h.checkedAt)}：两条线路均正常（${ms}）。`;
      }
      return `检测于 ${this.fmtTime(h.checkedAt)}：${total - okCount} 条线路不可用。`;
    },

    async init() {
      const saved = localStorage.getItem("nbx_admin_theme");
      if (saved && ADMIN_THEMES.some((t) => t.id === saved)) this.theme = saved;
      this.applyTheme();

      // 筛选表达式跨刷新保留：常用条件（如「排除标题生成」）不必每次重敲。
      // 隐私模式 / 存储被禁用时静默跳过，不影响筛选本身。
      try {
        const savedExpr = localStorage.getItem("nbx_admin_log_filter");
        if (typeof savedExpr === "string") this.logFilterExpr = savedExpr;
      } catch { /* localStorage 不可用 */ }
      this.logFilterParsed = parseLogFilter(this.logFilterExpr);

      // 日志筛选：日期与文本条件一变就自动查询（防抖见 scheduleLogReload）。
      // 用 watcher 而不是在每个输入框上挂 @input，改动点集中在一处
      for (const key of ["logCode", "logToolId", "logModel", "logProvider", "logDevice", "logStart", "logEnd"]) {
        this.$watch(key, () => this.scheduleLogReload());
      }
      // 表达式单独一条 watcher：即时刷新 chips/校验态 + 落盘，再走同一套防抖查询
      this.$watch("logFilterExpr", () => {
        this.logFilterParsed = parseLogFilter(this.logFilterExpr);
        // 只持久化合法表达式：半输入的片段不会被存下来，下次进后台不会莫名「查不出日志」
        if (this.logFilterParsed.ok) {
          try { localStorage.setItem("nbx_admin_log_filter", this.logFilterExpr); } catch { /* 忽略 */ }
        }
        this.scheduleLogReload();
      });

      // 弹窗语义与 Esc：11 个弹窗共用一套处理，避免逐个补属性时漏掉一两个
      // （主站那边是逐处写 role/aria-modal，这里弹窗多、且都要跟着同一个关闭函数走）。
      // 背景内容对读屏/键盘仍可达的问题留给焦点陷阱，本次先补齐「能识别 + 能 Esc 关」
      document.querySelectorAll(".modal-mask > .modal").forEach((el) => {
        if (!el.hasAttribute("role")) el.setAttribute("role", "dialog");
        el.setAttribute("aria-modal", "true");
        if (!el.hasAttribute("aria-label") && !el.hasAttribute("aria-labelledby")) {
          const title = el.querySelector("h3, .modal-title");
          if (title && title.textContent.trim()) el.setAttribute("aria-label", title.textContent.trim());
        }
      });
      window.addEventListener("keydown", (e) => {
        if (e.key !== "Escape") return;
        if (this.confirmOpen) { this.resolveConfirm(false); return; }
        if (this.logFilterOpen) { this.logFilterOpen = false; return; }
        if (this.createOpen) { this.createOpen = false; return; }
        if (this.quotaModalOpen) { this.quotaModalOpen = false; return; }
        if (this.resetUsageModalOpen) { this.resetUsageModalOpen = false; return; }
        if (this.codeNoteModalOpen) { this.codeNoteModalOpen = false; return; }
        if (this.modelModalOpen) { this.modelModalOpen = false; return; }
        if (this.ruleModalOpen) { this.ruleModalOpen = false; return; }
        if (this.providerModalOpen) { this.providerModalOpen = false; return; }
        if (this.providerTestModalOpen) { this.providerTestModalOpen = false; return; }
        if (this.modelProvidersModalOpen) { this.modelProvidersModalOpen = false; return; }
        if (this.deviceModalOpen) { this.deviceModalOpen = false; }
      });

      // 运行记录的键盘操作：只在没有抽屉/弹窗压在上面时接管，
      // 否则 Esc 会同时关掉抽屉和运行记录（抽屉自己有 window.escape）。
      window.addEventListener("keydown", (e) => {
        if (!this.agentRunOpen || this.agentKeysBlocked()) return;
        const tag = e.target && e.target.tagName;
        if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
        if (e.key === "Escape") {
          e.preventDefault();
          this.closeAgentRun();
          return;
        }
        if (e.repeat) return;
        if (e.key === "ArrowDown" || e.key === "ArrowUp") {
          e.preventDefault();
          this.agentStep(e.key === "ArrowDown" ? 1 : -1);
          return;
        }
        if (e.key === "Home" || e.key === "End") {
          const entries = this.agentVisibleEntries;
          if (!entries.length) return;
          e.preventDefault();
          this.agentPane = "step";
          this.selectAgentEntry((e.key === "Home" ? entries[0] : entries[entries.length - 1]).id);
        }
      });

      // 悠空 · 两时段天空：每分钟校准一次，回到前台时立即校准
      this._skyTimer = setInterval(() => this.updateSkyPeriod(), 60000);
      document.addEventListener("visibilitychange", () => {
        if (!document.hidden) this.updateSkyPeriod();
      });

      // 动态光影背景 + 主要操作（侧栏导航 / 主按钮）的光晕引导
      // 注：点击的涟漪/粒子反馈已交由 ba-click-fx 播放（见 click-fx.js），这里只引光晕
      this._bg = createBackground(document.getElementById("bgfx"));
      document.addEventListener("click", (e) => {
        const el = e.target.closest(".nav-item, .btn-primary");
        if (el && this._bg) {
          const r = el.getBoundingClientRect();
          this._bg.attract(r.left + r.width * 0.5, r.top + r.height * 0.5);
        }
      });

      // 点击特效的性能自适应提示（click-fx.js 无法直接触达 Alpine，故走自定义事件）
      window.addEventListener("nbx:fx-notice", (e) => {
        const d = e && e.detail;
        if (d && d.msg) this.toast(d.msg, d.type || "warn");
      });

      try {
        this.securityBannerDismissed = sessionStorage.getItem("nbx_jwt_warn_dismissed") === "1";
      } catch {}
      try {
        const key = sessionStorage.getItem("nbx_mirror_banner_dismissed") || "";
        if (key) {
          this.mirrorBannerDismissed = true;
          this._mirrorDismissKey = key;
        }
      } catch {}
      await this.refreshAll();
      // 首屏即探活一次（概览卡与全局横幅都依赖它），之后每 60s 轮询
      this.checkMirrorHealth();
      this.startMirrorPoll();
    },

    dismissMirrorBanner() {
      this.mirrorBannerDismissed = true;
      this._mirrorDismissKey = this._mirrorFaultKey();
      try { sessionStorage.setItem("nbx_mirror_banner_dismissed", this._mirrorDismissKey); } catch {}
    },
    _mirrorFaultKey() {
      const bad = (this.mirrorHealth.results || []).filter((r) => !r.ok).map((r) => r.origin).sort().join("|");
      const origins = ((this.mirror && this.mirror.origins) || []).join("|");
      return `${origins}#${bad}`;
    },
    startMirrorPoll() {
      // 60s 一轮：备用线路挂了最多 1 分钟即被发现；单次检测最多 5s 超时，
      // 两条并发，开销可忽略。页面隐藏时跳过（回到前台由 visibility 补测一次）。
      if (this._mirrorPollTimer) return;
      this._mirrorPollTimer = setInterval(() => {
        if (document.hidden) return;
        if (!this.mirror || !this.mirror.ready) return;
        this.checkMirrorHealth({ silent: true });
      }, 60000);
      document.addEventListener("visibilitychange", () => {
        if (!document.hidden && this.mirror && this.mirror.ready) this.checkMirrorHealth({ silent: true });
      });
    },
    async checkMirrorHealth(opts = {}) {
      const silent = !!opts.silent;
      if (this.mirrorHealth.loading) return;
      // 未启用/未就绪时无需探测（后端同样会直接返回空结果，这里省一次请求）
      if (this.mirror && (this.mirror.enabled === false || this.mirror.reason === "need_two_origins")) return;
      this.mirrorHealth.loading = true;
      if (!silent) this.mirrorHealth.error = "";
      try {
        const data = await this.api("/api/admin/mirror/status");
        // 状态接口自带已保存的镜像配置：同步给概览卡与横幅，
        // 避免仪表盘首屏还要再拉一次全量 config
        if (data && typeof data === "object") {
          this.mirror = {
            enabled: !!data.enabled,
            origins: Array.isArray(data.origins) ? data.origins : [],
            ready: !!data.ready,
            reason: data.reason || "",
            banner_enabled: data.banner_enabled !== false,
          };
        }
        this.mirrorHealth.results = Array.isArray(data.results) ? data.results : [];
        this.mirrorHealth.summary = data.summary || null;
        this.mirrorHealth.checkedAt = data.checked_at || new Date().toISOString();
        this.mirrorHealth.error = "";
        // 故障集合变化时清除旧的"知道了"（新挂的线路必须重新提示）
        const key = this._mirrorFaultKey();
        if (key !== this._mirrorDismissKey) {
          this.mirrorBannerDismissed = false;
          this._mirrorDismissKey = "";
          try { sessionStorage.removeItem("nbx_mirror_banner_dismissed"); } catch {}
        }
      } catch (e) {
        // 探活接口自身失败（如管理后台断连）：镜像 tab 内给一句，其它位置静默
        if (!silent && (this.tab === "mirror" || this.tab === "dashboard")) {
          this.mirrorHealth.error = e.message || "检测失败";
        }
      } finally {
        this.mirrorHealth.loading = false;
      }
    },

    dismissSecurityBanner() {
      this.securityBannerDismissed = true;
      try { sessionStorage.setItem("nbx_jwt_warn_dismissed", "1"); } catch {}
    },

    async rotateJwtSecret() {
      const ok = await this.askConfirm({
        title: "轮换 JWT 密钥？",
        message: "将生成新的随机 JWT 密钥并保存到数据卷：\n\n" +
          "· 本管理后台立即生效\n" +
          "· 主站(8000)需重启后生效（docker-compose restart）\n" +
          "· 主站重启后所有老师需重新输入使用码",
        confirmText: "生成新密钥",
        danger: true,
      });
      if (!ok) return;
      this.rotatingSecret = true;
      try {
        await this.api("/api/admin/jwt-secret/rotate", { method: "POST" });
        this.toast("已生成新密钥并保存；重启主站(8000)后全部生效", "ok");
        await this.loadStats();
      } catch (e) {
        this.toast(e.message || "生成失败，请检查数据卷写入权限", "error");
      } finally {
        this.rotatingSecret = false;
      }
    },

    setTheme(id) {
      if (id === this.theme) {
        // 重复点击当前主题：不转场，仅校准一次天空时段（便于调试两时段）
        this.updateSkyPeriod();
        return;
      }
      // 悠空独占的云扫转场：进入或离开悠空时，一朵云扫过屏幕，扫至满屏时换肤
      const involvesSora = id === "sora" || this.theme === "sora";
      const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
      if (involvesSora && !reduced) {
        this.playSkySweep(() => this._applyThemeNow(id));
      } else {
        this._applyThemeNow(id);
      }
    },
    _applyThemeNow(id) {
      this.theme = id;
      this.applyTheme();
      try { localStorage.setItem("nbx_admin_theme", id); } catch {}
      if (this._bg) this._bg.themeChanged();
    },
    applyTheme() {
      document.documentElement.dataset.theme = this.theme;
      this.updateSkyPeriod();
      this.updateFavicon();
    },
    /* 悠空 · 两时段天空：白昼 6-22 / 星夜 22-6
       调试可用 URL hash 强制锁定时段，如 #sky=night（重新点主题圆点立即生效） */
    skyPeriod() {
      const m = (location.hash || "").match(/sky=(day|night)/);
      if (m) return m[1];
      const h = new Date().getHours();
      return h >= 6 && h < 22 ? "day" : "night";
    },
    updateSkyPeriod() {
      const de = document.documentElement;
      if (this.theme !== "sora") {
        if (de.dataset.sky) delete de.dataset.sky;
        return;
      }
      const p = this.skyPeriod();
      if (de.dataset.sky !== p) {
        de.dataset.sky = p;
        if (this._bg) this._bg.themeChanged();
      }
    },
    updateFavicon() {
      const link = document.querySelector('link[rel="icon"]');
      if (!link) return;
      if (!this._faviconDefault) this._faviconDefault = link.href;
      link.href = this.theme === "sora" ? FAVICON_SORA : this._faviconDefault;
    },
    playSkySweep(midCallback) {
      const el = this.$refs.skySweep;
      if (!el) { midCallback(); return; }
      // 世代计数：连续切主题时，前一次转场的收尾定时器不得误摘后一次的动画类
      this._sweepGen = (this._sweepGen || 0) + 1;
      const gen = this._sweepGen;
      el.classList.remove("run");
      void el.offsetWidth;
      el.classList.add("run");
      setTimeout(midCallback, 520);
      setTimeout(() => { if (gen === this._sweepGen) el.classList.remove("run"); }, 1450);
    },

    async refreshAll({ feedback = false } = {}) {
      if (this.refreshing) return;
      this.refreshing = true;
      // 按钮触发的刷新保底一节旋转的可见时长：请求太快时光标来不及感知，
      // “点了跟没点一样”的观感主要来自这里。初始化走默认路径，不加延迟。
      const minDelay = feedback ? new Promise((r) => setTimeout(r, 450)) : null;
      this.loading = true;
      try {
        // 启动只拉仪表盘自己要的统计；使用码、日志（含汇总）都等进入对应页签时
        // 再拉（nav 已绑定 loadCodes / openLogsTab）。对照实验：日志数据启动即常驻
        // 时高压连点必卡、拦掉则 0 卡死——页签数据不提前加载是这条性能线的硬约束。
        await Promise.all([this.loadStats()]);
        // 顶栏刷新不丢草稿：配置/解析页有未保存修改时跳过重拉，只刷统计。
        // 线路探活读的是已保存配置、不碰草稿，照常刷新。
        if (this.tab === "dashboard" || this.tab === "mirror") this.checkMirrorHealth({ silent: true });
        // 已在日志/使用码页签时当场重拉列表（含汇总），不靠切页签兜底。
        if (this.tab === "codes") await this.loadCodes();
        if (this.tab === "logs") await this.loadLogs();
        if (this.isConfigTab && this.configDirty) return;
        if (this.tab === "parse" && this.parseDirty) return;
        if (this.isAgentTab && this.agentDirty) return;
        if (this.tab === "config" || this.tab === "logsettings" || this.tab === "mirror") await this.loadConfig();
        if (this.tab === "parse") await this.loadMineru();
        if (this.tab === "agent") await this.loadAgent();
        if (this.tab === "analytics") await this.loadAnalytics();
      } finally {
        if (minDelay) await minDelay;
        this.loading = false;
        this.refreshing = false;
      }
    },

    /* 快照：最近一次 loadConfig / saveConfig 成功后的 configForm 深拷贝序列化。
       脏检查只看这一份；Provider 增删改走独立接口、立即生效，不进快照。 */
    snapshotConfig() {
      try {
        this.configSnapshot = JSON.stringify(this.configForm || {});
      } catch {
        this.configSnapshot = "";
      }
    },
    /* 顶栏「重置」：回到最近一次已保存状态（loadConfig 重拉并重建快照）。
       有未保存草稿时先确认，避免手滑丢编辑。 */
    async resetConfigDraft() {
      if (!this.configDirty || this.configSaving) return;
      const ok = await this.askConfirm({
        title: "放弃未保存的修改？",
        message: "将丢弃当前页所有未保存的修改，恢复为最近一次已保存的配置。确定继续吗？",
        confirmText: "放弃修改",
        cancelText: "继续编辑",
        danger: true,
      });
      if (!ok) return;
      await this.loadConfig();
    },
    async switchTab(tab) {
      if (tab === this.tab) return;
      const leavesConfig = this.isConfigTab;
      const entersConfig = tab === "config" || tab === "logsettings" || tab === "mirror";
      const leavesParse = this.tab === "parse";
      const entersParse = tab === "parse";
      const leavesAgent = this.isAgentTab;
      const entersAgent = tab === "agent";
      // config/logsettings/mirror 共用同一份 configForm 草稿：组内切换不重载、不丢草稿。
      // 只有离开整组去别的页签、且有未保存修改时，才确认是否丢弃。
      if (leavesConfig && !entersConfig && this.configDirty) {
        const ok = await this.askConfirm({
          title: "放弃未保存的修改？",
          message: "当前配置有未保存的修改，切换页签会重新加载并丢弃这些修改。确定放弃吗？",
          confirmText: "放弃修改",
          cancelText: "继续编辑",
          danger: true,
        });
        if (!ok) return;
        // 同上：清掉快照，重进页签时从服务端重新加载。
        this.configSnapshot = "";
      }
      if (leavesParse && !entersParse && this.parseDirty) {
        const ok = await this.askConfirm({
          title: "放弃未保存的修改？",
          message: "文档解析页有未保存的修改，切换页签会重新加载并丢弃这些修改。确定放弃吗？",
          confirmText: "放弃修改",
          cancelText: "继续编辑",
          danger: true,
        });
        if (!ok) return;
        this.parseSnapshot = "";
      }
      if (leavesAgent && !entersAgent && this.agentDirty) {
        const ok = await this.askConfirm({
          title: "放弃未保存的修改？",
          message: "Agent 工作台配置有未保存的修改，切换页签会重新加载并丢弃这些修改。确定放弃吗？",
          confirmText: "放弃修改",
          cancelText: "继续编辑",
          danger: true,
        });
        if (!ok) return;
        // 确认放弃就必须真的丢掉草稿：清掉快照，重进页签时重新拉服务端配置。
        this.agentSnapshot = "";
      }
      this.tab = tab;
      // 组内切换（config/logsettings/mirror）共用同一份草稿，不重载；
      // 首次进入（无快照）才拉一次。离开整组后回来同样不重载，草稿还在。
      if (entersConfig) {
        if (!this.configSnapshot) await this.loadConfig();
        if (tab === "mirror") this.checkMirrorHealth({ silent: true });
      }
      else if (entersParse) {
        if (!this.parseSnapshot) await this.loadMineru();
      }
      else if (entersAgent) {
        if (!this.agentSnapshot) await this.loadAgent();
      }
      else if (tab === "analytics") await this.loadAnalytics();
      else if (tab === "codes") await this.loadCodes();
      else if (tab === "logs") { this.loadLogs(); this.loadPayloadFlag(); }
      else if (tab === "devices") await this.loadDevices();
      else if (tab === "dashboard") this.checkMirrorHealth({ silent: true });
    },

    async api(path, options = {}) {
      const { responseType = "json", ...fetchOptions } = options;
      let res;
      try {
        res = await fetch(path, {
          headers: { "Content-Type": "application/json", ...(fetchOptions.headers || {}) },
          ...fetchOptions,
        });
      } catch (e) {
        // 网络层失败：浏览器只给英文的 Failed to fetch / network error，
        // 换成人话再抛，避免原始报文直接出现在 toast 里
        if (e.name === "AbortError") throw e;
        throw new Error("无法连接后端服务，请确认服务已启动、网络正常后重试");
      }
      if (res.ok && responseType === "text") return res.text();
      let data = null;
      try {
        data = await res.json();
      } catch {
        data = null;
      }
      if (!res.ok) {
        let msg =
          (data && (data.detail || data.message)) ||
          `请求失败 HTTP ${res.status}`;
        if (Array.isArray(msg)) {
          // FastAPI 参数校验失败时 detail 是错误对象数组，转成可读文案而非原始 JSON
          const first = msg[0] || {};
          const fieldPath = Array.isArray(first.loc)
            ? first.loc.filter((part) => part !== "body").join(".")
            : "";
          msg = [fieldPath, first.msg].filter(Boolean).join("：") || "提交的参数不合法";
        }
        throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
      }
      return data;
    },

    /* 通用确认弹窗：替代浏览器原生 confirm()，返回 Promise<boolean>
       （确认 = true，取消 / Esc / 点遮罩 = false）。单槽位——已有确认弹窗
       开着时新请求直接按取消返回：异步化后双击会重复进入守卫，原生 confirm
       阻塞事件循环不存在这个问题 */
    askConfirm({ title = "请确认", message = "", confirmText = "确定", cancelText = "取消", danger = false } = {}) {
      return new Promise((resolve) => {
        if (this.confirmOpen) { resolve(false); return; }
        this.confirmTitle = title;
        this.confirmMessage = message;
        this.confirmText = confirmText;
        this.confirmCancelText = cancelText;
        this.confirmDanger = !!danger;
        this._confirmResolve = resolve;
        this.confirmOpen = true;
      });
    },
    resolveConfirm(value) {
      const resolve = this._confirmResolve;
      this._confirmResolve = null;
      this.confirmOpen = false;
      if (resolve) resolve(!!value);
    },

    toast(msg, type = "ok") {
      const id = Date.now() + Math.random();
      this.toasts.push({ id, msg, type });
      setTimeout(() => {
        this.toasts = this.toasts.filter((t) => t.id !== id);
      }, 2800);
    },

    fmtTime(iso) {
      if (!iso) return "—";
      try {
        const d = new Date(iso);
        if (Number.isNaN(d.getTime())) return iso;
        const pad = (n) => String(n).padStart(2, "0");
        return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
      } catch {
        return iso;
      }
    },

    async copyText(text) {
      const ok = await copyToClipboard(text);
      if (ok) this.toast("已复制");
      else this.toast("复制失败，请手动复制", "error");
    },

    async loadStats() {
      try {
        this.stats = await this.api("/api/admin/stats");
        this.securityWarning = !!(
          this.stats.security && this.stats.security.jwt_secret_is_default
        );
      } catch (e) {
        this.toast(e.message || "加载统计失败", "error");
      }
    },

    async loadCodes() {
      this.codesLoading = true;
      this.codesError = "";
      try {
        const params = new URLSearchParams({
          page: String(this.codesPage),
          page_size: String(this.codesPageSize),
        });
        if (this.codeQuery.trim()) params.set("q", this.codeQuery.trim());
        if (this.codeEnabledFilter !== "") params.set("enabled", this.codeEnabledFilter);

        const data = await this.api(`/api/admin/codes?${params}`);
        this.codes = data.items || [];
        this.codesTotal = data.total || 0;
        // 删除/禁用后当前页可能已超出末页（返回空列表但 total 正常），收敛页码重查
        const maxPage = Math.max(1, Math.ceil(this.codesTotal / this.codesPageSize));
        if (this.codesPage > maxPage) {
          this.codesPage = maxPage;
          return this.loadCodes();
        }
      } catch (e) {
        // 常驻错误条 + 重试按钮，不再只飘一个 2.8 秒的 toast（飘完页面上不留任何痕迹）
        this.codesError = e.message || "加载使用码失败";
        this.toast(this.codesError, "error");
      } finally {
        this.codesLoading = false;
      }
    },

    openCreate() {
      this.createForm = { quota: 10, count: 1, note: "" };
      this.createdItems = [];
      this.createOpen = true;
    },

    async createCodes() {
      this.creating = true;
      try {
        // 负数（∞ 无限）归一为 -1，其余缺失/非法值回退 1
        const rawQuota = Number(this.createForm.quota);
        const quota = rawQuota < 0 ? -1 : rawQuota >= 1 ? rawQuota : 1;
        const body = {
          quota,
          count: Number(this.createForm.count) || 1,
          note: this.createForm.note || "",
        };
        const data = await this.api("/api/admin/codes", {
          method: "POST",
          body: JSON.stringify(body),
        });
        this.createdItems = data.items || [];
        this.toast(`已生成 ${data.count} 个使用码`);
        await this.loadCodes();
        await this.loadStats();
      } catch (e) {
        this.toast(e.message || "生成失败", "error");
      } finally {
        this.creating = false;
      }
    },

    async copyCreated() {
      const text = this.createdItems.map((i) => i.code).join("\n");
      await this.copyText(text);
    },

    async toggleCode(c) {
      try {
        await this.api(`/api/admin/codes/${c.id}`, {
          method: "PATCH",
          body: JSON.stringify({ is_enabled: !c.is_enabled }),
        });
        this.toast(c.is_enabled ? "已禁用" : "已启用");
        await this.loadCodes();
        await this.loadStats();
      } catch (e) {
        this.toast(e.message || "更新失败", "error");
      }
    },

    openCodeNoteEditor(c) {
      if (!c) return;
      this.codeNoteForm = { id: c.id, code: c.code || "", note: c.note || "" };
      this.savingCodeNote = false;
      this.codeNoteModalOpen = true;
    },

    async saveCodeNote() {
      const f = this.codeNoteForm;
      if (!f.id) return;
      this.savingCodeNote = true;
      try {
        await this.api(`/api/admin/codes/${f.id}`, {
          method: "PATCH",
          body: JSON.stringify({ note: (f.note || "").trim() }),
        });
        this.codeNoteModalOpen = false;
        this.toast("备注已更新");
        await this.loadCodes();
      } catch (e) {
        this.toast(e.message || "更新失败", "error");
      } finally {
        this.savingCodeNote = false;
      }
    },

    openEditQuota(c) {
      this.editingQuotaId = c.id;
      this.editingQuotaCode = c.code;
      this.editingQuotaUsed = c.used_count;
      this.editingQuotaValue = c.is_unlimited ? -1 : c.quota;
      this.quotaModalOpen = true;
    },

    async saveEditQuota() {
      const raw = parseInt(this.editingQuotaValue, 10);
      if (!Number.isFinite(raw) || raw === 0) {
        this.toast("额度至少为 1，或选择 ∞ 无限", "error");
        return;
      }
      if (raw > 0 && raw < this.editingQuotaUsed) {
        this.toast(`额度不能小于已用次数（${this.editingQuotaUsed}）`, "error");
        return;
      }
      // 负数（∞ 无限）统一提交 -1
      const quota = raw < 0 ? -1 : raw;
      this.savingQuota = true;
      try {
        await this.api(`/api/admin/codes/${this.editingQuotaId}`, {
          method: "PATCH",
          body: JSON.stringify({ quota }),
        });
        this.toast("额度已更新");
        this.quotaModalOpen = false;
        await this.loadCodes();
        // 互转会清零已用次数，概览的「已用次数」需一并刷新
        await this.loadStats();
      } catch (e) {
        this.toast(e.message || "更新失败", "error");
      } finally {
        this.savingQuota = false;
      }
    },

    openResetUsage(c) {
      if (!c) return;
      this.resetUsageForm = {
        id: c.id,
        code: c.code || "",
        used: c.used_count || 0,
        // 无限码正常不出现重置按钮，防御性显示 ∞
        quota: c.is_unlimited ? "∞" : c.quota,
      };
      this.resettingUsage = false;
      this.resetUsageModalOpen = true;
    },

    async confirmResetUsage() {
      const f = this.resetUsageForm;
      if (!f.id) return;
      this.resettingUsage = true;
      try {
        await this.api(`/api/admin/codes/${f.id}/reset-usage`, { method: "POST" });
        this.resetUsageModalOpen = false;
        this.toast("已重置用量");
        await this.loadCodes();
        // 概览的「已用次数」是 sum(used_count)，重置后要一起刷新
        await this.loadStats();
      } catch (e) {
        this.toast(e.message || "重置失败", "error");
      } finally {
        this.resettingUsage = false;
      }
    },

    async deleteCode(c) {
      const ok = await this.askConfirm({
        title: "删除使用码？",
        message: `确定要删除使用码「${c.code}」吗？此操作不可恢复。`,
        confirmText: "删除",
        danger: true,
      });
      if (!ok) return;
      try {
        await this.api(`/api/admin/codes/${c.id}`, { method: "DELETE" });
        this.toast("已删除");
        await this.loadCodes();
        await this.loadStats();
      } catch (e) {
        this.toast(e.message || "删除失败", "error");
      }
    },

    /* ============ 使用日志 ============ */
    logStatusLabel(status) {
      const map = { success: "成功", cancelled: "用户停止", error: "异常" };
      return map[status] || "成功";
    },

    /* 失败分类的中文短标签：取值与后端 app/services/error_explain.py 的 CODE_* 一一对应。
       只用于日志列表里那枚小角标，措辞求短；完整解释由报错解读那条链路负责。 */
    errorCodeLabel(code) {
      const map = {
        context_overflow: "上下文超限",
        content_blocked: "内容拦截",
        provider_auth: "密钥权限",
        provider_busy: "服务繁忙",
        timeout: "超时",
        network: "网络",
        unknown: "未分类",
      };
      return map[code] || code || "";
    },

    fmtNum(value) {
      if (value == null || value === "" || !Number.isFinite(Number(value))) return "—";
      return Number(value).toLocaleString("zh-CN");
    },

    /* 紧凑数字：≥1000 时按 k/M/B/T 进位并保留一位小数（如 1500→1.5k、2300000→2.3M）；
       未达到千位时与 fmtNum 一致，保证小数字仍精确可读 */
    fmtCompact(value) {
      if (value == null || value === "" || !Number.isFinite(Number(value))) return "—";
      const n = Number(value);
      const sign = n < 0 ? "-" : "";
      const abs = Math.abs(n);
      if (abs < 1000) return n.toLocaleString("zh-CN");
      const units = [[1e12, "T"], [1e9, "B"], [1e6, "M"], [1e3, "k"]];
      for (let i = 0; i < units.length; i++) {
        const [unit, suffix] = units[i];
        if (abs >= unit) {
          let v = abs / unit;
          // 四舍五入后满 1000 则向更大单位进位（如 999999→1.0M 而非 1000.0k）
          if (v >= 999.95 && i > 0) {
            const [bigger, biggerSuffix] = units[i - 1];
            return `${sign}${(abs / bigger).toFixed(1)}${biggerSuffix}`;
          }
          return `${sign}${v.toFixed(1)}${suffix}`;
        }
      }
      return n.toLocaleString("zh-CN");
    },

    /* 扣费次数：null = 旧记录升级前未保存该字段，与「本次未扣费」(0) 不是一回事 */
    fmtUnits(units) {
      if (units == null || !Number.isFinite(Number(units))) return "—";
      return Number(units) > 0 ? `${units} 次` : "未扣费";
    },

    fmtDuration(ms) {
      if (ms == null || ms === "" || !Number.isFinite(Number(ms))) return "—";
      const v = Number(ms);
      if (v < 1000) return `${Math.round(v)} ms`;
      if (v < 60000) return `${(v / 1000).toFixed(1)} s`;
      const total = Math.round(v / 1000);
      return `${Math.floor(total / 60)} 分 ${String(total % 60).padStart(2, "0")} 秒`;
    },

    _toIso(date) {
      const y = date.getFullYear();
      const m = String(date.getMonth() + 1).padStart(2, "0");
      const d = String(date.getDate()).padStart(2, "0");
      return `${y}-${m}-${d}`;
    },
    _parseIso(iso) {
      if (!iso || typeof iso !== "string") return null;
      const m = iso.match(/^(\d{4})-(\d{2})-(\d{2})$/);
      if (!m) return null;
      const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
      return Number.isNaN(d.getTime()) ? null : d;
    },
    _todayIso() {
      return this._toIso(new Date());
    },
    fmtDateLabel(iso, placeholder) {
      return this._parseIso(iso) ? iso : placeholder;
    },

    get calCaption() {
      if (this.datePickerMode === "years") {
        const start = Math.floor(this.calYear / 12) * 12;
        return `${start} – ${start + 11}`;
      }
      if (this.datePickerMode === "months") return `${this.calYear} 年`;
      return `${this.calYear} 年 ${this.calMonth + 1} 月`;
    },
    get calYears() {
      const start = Math.floor(this.calYear / 12) * 12;
      return Array.from({ length: 12 }, (_, i) => start + i);
    },
    get calendarCells() {
      const y = this.calYear;
      const m = this.calMonth;
      const first = new Date(y, m, 1);
      const startPad = (first.getDay() + 6) % 7;
      const daysInMonth = new Date(y, m + 1, 0).getDate();
      const prevDays = new Date(y, m, 0).getDate();
      const today = this._todayIso();
      const cells = [];
      for (let i = 0; i < 42; i++) {
        let day;
        let monthOffset;
        if (i < startPad) {
          day = prevDays - startPad + i + 1;
          monthOffset = -1;
        } else if (i < startPad + daysInMonth) {
          day = i - startPad + 1;
          monthOffset = 0;
        } else {
          day = i - startPad - daysInMonth + 1;
          monthOffset = 1;
        }
        const date = new Date(y, m + monthOffset, day);
        const iso = this._toIso(date);
        cells.push({ iso, day, outside: monthOffset !== 0, today: iso === today });
      }
      return cells;
    },

    toggleDatePicker(key) {
      if (this.datePickerOpen === key) {
        this.closeDatePicker();
        return;
      }
      this.logsStatusMenuOpen = false;
      this.datePickerOpen = key;
      this.datePickerMode = "days";
      this.calHoverIso = "";
      const iso = key === "start" ? this.logStart : this.logEnd;
      const base = this._parseIso(iso) || new Date();
      this.calYear = base.getFullYear();
      this.calMonth = base.getMonth();
    },
    closeDatePicker() {
      this.datePickerOpen = null;
      this.datePickerMode = "days";
      this.calHoverIso = "";
    },
    calStep(dir) {
      if (this.datePickerMode === "days") {
        const d = new Date(this.calYear, this.calMonth + dir, 1);
        this.calYear = d.getFullYear();
        this.calMonth = d.getMonth();
      } else if (this.datePickerMode === "months") {
        this.calYear += dir;
      } else {
        this.calYear += dir * 12;
      }
    },
    calDrill() {
      if (this.datePickerMode === "days") this.datePickerMode = "months";
      else if (this.datePickerMode === "months") this.datePickerMode = "years";
    },
    calPickMonth(idx) {
      this.calMonth = idx;
      this.datePickerMode = "days";
    },
    calPickYear(y) {
      this.calYear = y;
      this.datePickerMode = "months";
    },
    calDayClass(cell) {
      const iso = cell.iso;
      const start = this.logStart;
      const end = this.logEnd;
      let from = start;
      let to = end;
      let previewing = false;
      const hover = this.calHoverIso;
      if (hover) {
        if (this.datePickerOpen === "end" && start) { to = hover; previewing = true; }
        if (this.datePickerOpen === "start" && end) { from = hover; previewing = true; }
      }
      const lo = from && to && from > to ? to : from;
      const hi = from && to && from > to ? from : to;
      const selected = previewing ? iso === lo || iso === hi : iso === start || iso === end;
      return {
        outside: cell.outside,
        today: cell.today,
        selected,
        "in-range": !!(lo && hi && iso > lo && iso < hi),
        "range-start": !!(lo && hi && iso === lo && lo !== hi),
        "range-end": !!(lo && hi && iso === hi && lo !== hi),
      };
    },
    pickDate(iso) {
      if (this.datePickerOpen === "start") {
        this.logStart = iso;
        if (this.logStart && this.logEnd && this.logStart > this.logEnd) {
          const tmp = this.logStart;
          this.logStart = this.logEnd;
          this.logEnd = tmp;
        }
        if (!this.logEnd) {
          this.datePickerOpen = "end";
          this.calHoverIso = "";
          return;
        }
      } else if (this.datePickerOpen === "end") {
        this.logEnd = iso;
        if (this.logStart && this.logEnd && this.logStart > this.logEnd) {
          const tmp = this.logStart;
          this.logStart = this.logEnd;
          this.logEnd = tmp;
        }
      }
      this.closeDatePicker();
    },
    calPickToday() {
      this.pickDate(this._todayIso());
    },
    calClear() {
      if (this.datePickerOpen === "start") this.logStart = "";
      else if (this.datePickerOpen === "end") this.logEnd = "";
    },

    /* 日期按管理员本地日历日换算成 UTC 瞬时：结束日期取次日零点（后端上界开区间）。
       语法有误时返回 null：不发请求、保留上一次结果，界面由错误提示说明原因，
       避免「悄悄忽略表达式」导致管理员误以为已经过滤。 */
    _logFilterParams() {
      const parsed = parseLogFilter(this.logFilterExpr);
      this.logFilterParsed = parsed;
      if (!parsed.ok) return null;
      const params = new URLSearchParams();
      if (this.logCode.trim()) params.set("code", this.logCode.trim());
      if (this.logToolId.trim()) params.set("tool_id", this.logToolId.trim());
      if (this.logModel.trim()) params.set("model", this.logModel.trim());
      if (this.logProvider.trim()) params.set("provider", this.logProvider.trim());
      if ((this.logDevice || "").trim()) params.set("device", this.logDevice.trim());
      if (this.logsStatusFilter) params.set("status", this.logsStatusFilter);
      const start = this.logStart ? new Date(`${this.logStart}T00:00:00`) : null;
      if (start && !Number.isNaN(start.getTime())) params.set("start", start.toISOString());
      if (this.logEnd) {
        const end = new Date(`${this.logEnd}T00:00:00`);
        if (!Number.isNaN(end.getTime())) {
          end.setDate(end.getDate() + 1);
          params.set("end", end.toISOString());
        }
      }
      // AST 走独立参数 expr（必须与后端 list_logs / logs_summary 的 Query 参数名一致，
      // 两处改名要同步，否则后端静默忽略、界面却显示筛选已生效）；
      // 与上面的基础筛选在后端 AND 叠加，列表 / 汇总 / 分页共用同一份
      if (parsed.ast.g.length) params.set("expr", JSON.stringify(parsed.ast));
      return params;
    },

    openLogsTab() {
      this.loadLogs();
      this.loadPayloadFlag();
    },

    async loadLogs() {
      // 先解析表达式：语法有误直接返回，避免把「未过滤」的结果误当成过滤后的结果。
      // 必须在置 logsLoading 之前，否则提前 return 会让加载态卡住。
      const params = this._logFilterParams();
      if (!params) return;
      const request = ++logsRequest;
      if (logsAbort) logsAbort.abort();
      const controller = new AbortController();
      logsAbort = controller;
      this.logsLoading = true;
      this.logsError = "";
      try {
        params.set("page", String(this.logsPage));
        params.set("page_size", String(this.logsPageSize));
        params.set("include_summary", "true");
        const data = await this.api(`/api/admin/logs?${params}`, { signal: controller.signal });
        if (request !== logsRequest) return;
        // 新版后端会回显 filter_applied；为 false / 缺失都说明后端没收到 expr
        // （旧版代码、参数名漂移、或反向代理丢参数），必须明确告警而不是假装已筛选
        this.logFilterStale = params.has("expr") && data.filter_applied !== true;
        // 清理后当前页可能已超出末页（返回空列表但 total 正常），收敛页码重查
        const maxPage = Math.max(1, Math.ceil((data.total || 0) / this.logsPageSize));
        if (this.logsPage > maxPage) {
          this.logsPage = maxPage;
          return this.loadLogs();
        }
        let summary = data.summary;
        // 静态文件已更新但旧后端尚未重启时，仍能显示汇总；新版后端无需此请求。
        if (!summary) {
          params.delete("page");
          params.delete("page_size");
          params.delete("include_summary");
          try {
            summary = await this.api(`/api/admin/logs/summary?${params}`, { signal: controller.signal });
          } catch (e) {
            if (e.name === "AbortError") return;
            summary = {};
          }
          if (request !== logsRequest) return;
        }
        // 同一次查询结果一起提交，避免先刷空表再渲染、列表与统计筛选不一致。
        this.logs = data.items || [];
        this.logsTotal = data.total || 0;
        this.logSummary = summary;
      } catch (e) {
        if (request !== logsRequest || e.name === "AbortError") return;
        // 常驻错误条 + 重试：日志查询本身可能是慢请求，失败后不能只飘一个 toast，
        // 否则管理员会以为「确实没有日志」
        this.logsError = e.message || "加载日志失败";
        this.toast(this.logsError, "error");
      } finally {
        if (request === logsRequest) {
          logsAbort = null;
          this.logsLoading = false;
        }
      }
    },

    /* 筛选条件一变就自动查询（300ms 防抖）：日期选完即查、文本输入不必逐个敲回车。
       与状态下拉（选完立即查）行为统一；连点/连输只发最后一次请求 */
    scheduleLogReload() {
      clearTimeout(this._logReloadTimer);
      this._logReloadTimer = setTimeout(() => {
        this.logsPage = 1;
        this.loadLogs();
      }, 300);
    },

    /* ============ 使用日志：筛选表达式交互 ============ */
    logFilterBuilderOps() {
      const def = LOG_FILTER_BY_KEY[this.logFilterBuilderField];
      return logFilterOperators(def ? def.kind : "text");
    },
    logFilterBuilderValues() {
      const key = this.logFilterBuilderField;
      if (key === "status") return [
        { label: "成功", value: "成功" }, { label: "用户停止", value: "用户停止" }, { label: "异常", value: "异常" },
      ];
      if (key === "tool") return this.logFilterToolOptions;
      if (key === "finish") return [
        { label: "正常 stop", value: "stop" }, { label: "截断 length", value: "length" },
      ];
      if (key === "error") return [
        { label: "超时", value: "timeout" }, { label: "上下文超限", value: "context_overflow" }, { label: "内容拦截", value: "content_blocked" },
      ];
      if (key === "units") return [{ label: "0 · 未扣费", value: "0" }, { label: "1 · 已扣费", value: "1" }];
      if (key === "date") return [{ label: "今天", value: "今天" }, { label: "昨天", value: "昨天" }];
      return [];
    },
    logFilterBuilderPlaceholder() {
      const def = LOG_FILTER_BY_KEY[this.logFilterBuilderField];
      return def ? "输入「" + def.label + "」的值" : "输入值";
    },
    setLogFilterBuilderField(key) {
      this.logFilterBuilderField = key;
      this.logFilterBuilderOp = this.logFilterBuilderOps()[0].sym;
      this.logFilterBuilderValue = "";
      this.logFilterBuilderNeg = false;
      this.logFilterBuilderError = "";
    },
    /* 可视化拼接：把「字段 + 运算符 + 值 + 排除」拼成一个标准 token 追加进表达式。
       先用同一个 parser 自检，避免把非法片段塞进去让整条表达式失效。 */
    addLogFilterClause() {
      if (!LOG_FILTER_BY_KEY[this.logFilterBuilderField]) return;
      const val = (this.logFilterBuilderValue || "").trim();
      if (!val) { this.logFilterBuilderError = "请先填写条件值"; return; }
      let hasSpace = false;
      for (const ch of val) { if (lfIsSpace(ch)) { hasSpace = true; break; } }
      const quoted = hasSpace ? '"' + val.split('"').join("'") + '"' : val;
      const token = (this.logFilterBuilderNeg ? "-" : "") + this.logFilterBuilderField + this.logFilterBuilderOp + quoted;
      const check = parseLogFilter(token);
      if (!check.ok) { this.logFilterBuilderError = check.error; return; }
      this.logFilterBuilderError = "";
      this.logFilterExpr = (this.logFilterExpr.trim() ? this.logFilterExpr.trim() + " " : "") + token;
      this.logFilterBuilderValue = "";
      this.logFilterBuilderNeg = false;
      this.focusLogFilterExpr();
    },
    /* 语法速查 / 组合示例：点一下把片段追加到表达式末尾（不覆盖用户已输入的内容） */
    insertLogFilterToken(token) {
      const base = this.logFilterExpr.trim();
      this.logFilterExpr = (base ? base + " " : "") + token;
      this.focusLogFilterExpr();
    },
    focusLogFilterExpr() {
      this.$nextTick(() => {
        const el = this.$refs.logFilterExprInput;
        if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); }
      });
    },
    /* 按 token 在原文中的偏移精确删除一个条件；OR 分隔符按「不留悬空 / 不连续」重建 */
    removeLogFilterClause(idx, parsed) {
      const p = parsed || this.logFilterParsed;
      if (!p || !p.ok) return;
      const c = p.clauses[idx];
      if (!c) return;
      const tz = tokenizeLogFilter(this.logFilterExpr);
      if (tz.error) return;
      const items = tz.tokens.map((t) => ({
        raw: this.logFilterExpr.slice(t.start, t.end),
        or: isLogFilterOr(t.text),
        drop: !isLogFilterOr(t.text) && t.start === c.start && t.end === c.end,
      }));
      const out = [];
      for (const it of items) {
        if (it.drop) continue;
        if (it.or) {
          if (!out.length || out[out.length - 1].or) continue;
          out.push(it);
        } else out.push(it);
      }
      while (out.length && out[out.length - 1].or) out.pop();
      this.logFilterExpr = out.map((x) => (x.or ? "OR" : x.raw)).join(" ");
    },
    isLogFilterPresetOn(p) {
      const parsed = this.logFilterParsed;
      return !!(parsed && parsed.ok && parsed.clauses.some((c) => c.sig === p.sig));
    },
    /* 快捷条件：签名一致即视为已启用，再点一次从表达式里精确摘掉该条件 */
    toggleLogFilterPreset(p) {
      const parsed = parseLogFilter(this.logFilterExpr);
      if (parsed.ok) {
        const idx = parsed.clauses.findIndex((c) => c.sig === p.sig);
        if (idx >= 0) { this.removeLogFilterClause(idx, parsed); return; }
      }
      this.logFilterExpr = (this.logFilterExpr.trim() ? this.logFilterExpr.trim() + " " : "") + p.token;
    },
    clearLogFilterExpr() {
      this.logFilterExpr = "";
    },
    applyLogFilterExpr() {
      clearTimeout(this._logReloadTimer);
      this.logsPage = 1;
      this.loadLogs();
    },
    openLogFilterModal() {
      // 与日期 / 状态下拉互斥，避免弹窗压着浮层
      this.closeDatePicker();
      this.logsStatusMenuOpen = false;
      this.logsSizeMenuOpen = false;
      this.logFilterOpen = true;
      this.loadLogFilterTools();
      this.focusLogFilterExpr();
    },
    closeLogFilterModal() {
      this.logFilterOpen = false;
    },
    /* 可视化拼接里「工具」的常用值来自现成工具目录（含 title 等 Chores 项）；
       目录不可用时静默退回手填，不阻断筛选 */
    async loadLogFilterTools() {
      if (this._logFilterToolsLoaded) return;
      try {
        const data = await this.api("/api/admin/tools");
        const out = [];
        for (const g of data.groups || []) {
          for (const t of g.tools || []) {
            out.push({
              label: t.name + " · " + t.id,
              value: String(t.id),
              hint: (g.title || "") + "：" + (t.description || ""),
            });
          }
        }
        this.logFilterToolOptions = out;
        this._logFilterToolsLoaded = true;
      } catch { /* 退回手填 */ }
    },

    async loadPayloadFlag() {
      try {
        const data = await this.api("/api/admin/config");
        this.payloadRecording = /^(1|true|yes|on)$/i.test(String(data.config?.log_payload ?? ""));
      } catch {
        this.payloadRecording = null;
      }
    },

    /* ============ 用量分析（自研展示组件，无浏览器原生控件） ============ */
    openAnalyticsTab() {
      this.loadAnalytics();
    },
    setAnalyticsDays(d) {
      if (this.analyticsDays === d || this.analyticsLoading) return;
      this.analyticsDays = d;
      this.loadAnalytics();
    },
    /* 数据落地会触发整个分析 tab 的同步重绑定 + 大量内联样式重写；
       期间暂停背景 canvas，让合成器与 GPU 完全让路，800ms 后恢复
       （背景是缓慢漂移的光斑云絮，定格不到一秒无可感知差异） */
    pauseBackgroundForFlush() {
      const bg = this._bg;
      if (!bg || !bg.suspend) return;
      bg.suspend();
      clearTimeout(this._bgResumeTimer);
      this._bgResumeTimer = setTimeout(() => bg.resume(), 800);
    },
    async loadAnalytics() {
      this.analyticsLoading = true;
      this.analyticsError = "";
      this.donutHover = null;
      this.pauseBackgroundForFlush();
      try {
        this.analyticsData = await this.api(`/api/admin/analytics?days=${this.analyticsDays}`);
      } catch (e) {
        this.analyticsError = e.message || "加载用量分析失败";
        this.analyticsData = null;
      } finally {
        this.analyticsLoading = false;
      }
    },
    fmtPct(ratio) {
      if (ratio == null || !Number.isFinite(Number(ratio))) return "—";
      return `${(Number(ratio) * 100).toFixed(1)}%`;
    },
    fmtDeltaRatio(v) {
      if (v == null || !Number.isFinite(Number(v))) return "—";
      const pct = Number(v) * 100;
      const sign = pct > 0 ? "+" : "";
      return `${sign}${pct.toFixed(1)}%`;
    },
    deltaTone(v, invert = false) {
      if (v == null || !Number.isFinite(Number(v)) || Math.abs(v) < 0.0005) return "flat";
      const up = v > 0;
      const good = invert ? !up : up;
      // 中性灰处理极小波动已在 flat 覆盖；此处只区分好/坏
      return good ? "good" : "bad";
    },
    anaKpis() {
      return (this.analyticsData && this.analyticsData.kpis) || {};
    },
    // 输入侧缓存命中率：命中 token 占输入 token 的比例（跨请求汇总）。
    // 供应商未上报命中的请求在库里是 NULL、汇总时按 0 计，所以这个比例是下限——
    // 「有没有上报」看日志详情的「缓存命中」一行。
    cacheHitText(k) {
      const prompt = (k && k.prompt_tokens) || 0;
      if (!prompt) return "";
      const hit = (k && k.cached_tokens) || 0;
      return ` · 缓存命中 ${((hit / prompt) * 100).toFixed(1)}%`;
    },
    anaDeltas() {
      return (this.analyticsData && this.analyticsData.deltas) || null;
    },
    anaDaily() {
      return (this.analyticsData && this.analyticsData.daily) || [];
    },
    anaMaxDaily() {
      return anaMemoized(this, "maxDaily", () => Math.max(1, ...this.anaDaily().map((d) => d.total || 0)));
    },
    anaMaxDailyTokens() {
      return anaMemoized(this, "maxDailyTokens", () => Math.max(1, ...this.anaDaily().map((d) => d.total_tokens || 0)));
    },
    anaMaxDailyLatency() {
      return anaMemoized(this, "maxDailyLatency", () => Math.max(1, ...this.anaDaily().map((d) => d.avg_duration_ms || 0)));
    },
    anaMaxHour() {
      return anaMemoized(this, "maxHour", () => Math.max(1, ...((this.analyticsData && this.analyticsData.by_hour) || []).map((h) => h.requests || 0)));
    },
    anaMaxWeek() {
      return anaMemoized(this, "maxWeek", () => Math.max(1, ...((this.analyticsData && this.analyticsData.by_weekday) || []).map((w) => w.requests || 0)));
    },
    anaMaxBucket() {
      return anaMemoized(this, "maxBucket", () => Math.max(1, ...(((this.analyticsData && this.analyticsData.latency) || {}).buckets || []).map((x) => x.count || 0)));
    },
    anaBarH(v, max) {
      const m = Math.max(1, Number(max) || 1);
      return `${Math.max(3, Math.round((Number(v) || 0) / m * 100))}%`;
    },
    anaRowW(share) {
      const s = Math.max(0, Math.min(1, Number(share) || 0));
      return `${Math.max(1.5, s * 100).toFixed(1)}%`;
    },
    /* Donut segment math: static circles bound per key instead of template x-for,
       which is unreliable inside the SVG namespace. Empty segments yield a
       zero-length dash and stay invisible. */
    donutSeg(key) {
      return anaMemoized(this, "seg-" + key, () => {
        const k = this.anaKpis();
        const total = Math.max(1, Number(k.total) || 0);
        const C = 2 * Math.PI * 44;
        const vals = {
          success: Number(k.success) || 0,
          cancelled: Number(k.cancelled) || 0,
          error: Number(k.error) || 0,
        };
        const order = ["success", "cancelled", "error"];
        let acc = 0;
        for (const o of order) {
          const frac = vals[o] / total;
          if (o === key) {
            if (vals[o] <= 0) return { dash: `0 ${C.toFixed(1)}`, offset: "0", acc: 0, frac: 0 };
            const len = frac * C;
            const gap = frac < 1 ? 2.5 : 0;
            return {
              dash: `${Math.max(0.1, len - gap).toFixed(1)} ${(C - len + gap).toFixed(1)}`,
              offset: (-acc * C).toFixed(1),
              acc,
              frac,
            };
          }
          acc += frac;
        }
        return { dash: `0 ${C.toFixed(1)}`, offset: "0", acc: 0, frac: 0 };
      });
    },
    donutKeyColor(key) {
      return { success: "var(--ok)", cancelled: "var(--faint)", error: "var(--danger)" }[key] || "var(--faint)";
    },
    donutStroke(key) {
      if (!this.donutHover || this.donutHover === key) return this.donutKeyColor(key);
      return "var(--faint)";
    },
    donutStrokeOpacity(key) {
      if (!this.donutHover || this.donutHover === key) return 1;
      return 0.3;
    },
    donutStrokeWidth(key) {
      return this.donutHover === key ? 18 : 14;
    },
    /* External labels (ECharts style): each segment gets a leader line plus a
       two-line value label outside the ring. Line and label come from one
       computation, so they can never disconnect. */
    donutLabels() {
      return anaMemoized(this, "donutLabels", () => {
        const k = this.anaKpis();
        const total = Number(k.total) || 0;
        const defs = [
          { key: "success", name: "成功", value: Number(k.success) || 0 },
          { key: "cancelled", name: "用户停止", value: Number(k.cancelled) || 0 },
          { key: "error", name: "异常", value: Number(k.error) || 0 },
        ];
        let acc = 0;
        const out = [];
        for (const d of defs) {
          const frac = total ? d.value / total : 0;
          if (d.value > 0 && frac > 0) {
            const mid = acc + frac / 2;
            const ang = ((-90 + mid * 360) * Math.PI) / 180;
            const cos = Math.cos(ang), sin = Math.sin(ang);
            out.push({
              key: d.key,
              show: true,
              side: cos >= 0 ? 1 : -1,
              line1: `${d.name} ${this.fmtCompact(d.value)}次`,
              line2: this.fmtPct(total ? d.value / total : 0),
              ax: +(60 + 54 * cos).toFixed(1),
              ay: +(60 + 54 * sin).toFixed(1),
              ex: +(60 + 58 * cos).toFixed(1),
              ey: +(60 + 58 * sin).toFixed(1),
            });
          }
          acc += frac;
        }
        // 同侧标签纵向防重叠：按肘部高度排序并推开，最后整体钳制进画布
        for (const side of [1, -1]) {
          const group = out.filter((l) => l.side === side).sort((a, b) => a.ey - b.ey);
          let prev = -Infinity;
          for (const l of group) {
            l.ly = Math.max(l.ey, prev + 17);
            prev = l.ly;
          }
          const over = prev - 110;
          if (group.length && over > 0) {
            for (const l of group) l.ly -= over;
          }
          for (const l of group) {
            l.ly = +Math.max(6, Math.min(110, l.ly)).toFixed(1);
            l.ly2 = +(l.ly + 14).toFixed(1);
            l.tx = +(l.ex + side * 8).toFixed(1);
            l.anchor = side > 0 ? "start" : "end";
            l.points = `${l.ax},${l.ay} ${l.ex},${l.ey} ${l.tx},${l.ly}`;
          }
        }
        return out;
      });
    },
    donutLabel(key) {
      const hit = this.donutLabels().find((l) => l.key === key);
      return hit || { show: false, points: "", tx: 0, ly: 0, ly2: 0, anchor: "start", line1: "", line2: "", ax: 0, ay: 0 };
    },
    donutCenter() {
      const k = this.anaKpis();
      const total = Number(k.total) || 0;
      if (this.donutHover === "cancelled") {
        return { pct: this.fmtPct(total ? (Number(k.cancelled) || 0) / total : 0), label: "用户停止" };
      }
      if (this.donutHover === "error") {
        return { pct: this.fmtPct(k.error_rate), label: "异常占比" };
      }
      if (this.donutHover === "success") {
        return { pct: this.fmtPct(k.success_rate), label: "成功占比" };
      }
      return { pct: this.fmtPct(k.success_rate), label: "成功率" };
    },
    anaHeatStyle(requests) {
      const max = this.anaMaxHour() || 1;
      const ratio = Math.max(0, Math.min(1, (Number(requests) || 0) / max));
      const pct = Math.round(8 + ratio * 84);
      const bg = `color-mix(in srgb, var(--accent) ${pct}%, var(--code-bg))`;
      const fg = ratio > 0.55 ? "#fff" : "var(--text)";
      return `background:${bg};color:${fg};`;
    },
    anaErrModel(msg) {
      const s = String(msg || "");
      const m = s.match(/[a-z0-9][a-z0-9\-_.]*\/[a-z0-9\-_.:/]+/i);
      if (!m) return "";
      return m[0].slice(0, 64);
    },
    anaErrInfo(msg) {
      const s = String(msg || "").trim();
      if (!s) return { kind: "未知错误", why: "错误信息为空，请点击编号查看该条日志的详情与上下文。" };
      // 同一 flush 里每张错误卡会查询 kind 和 why 各一次，按原文缓存正则结果
      let hit = anaErrCache.get(s);
      if (!hit) {
        hit = this._computeErrInfo(s);
        if (anaErrCache.size >= 200) anaErrCache.clear();
        anaErrCache.set(s, hit);
      }
      return hit;
    },
    _computeErrInfo(s) {
      if (/429|ratelimit|rate-limited|temporarily.*limited/i.test(s)) {
        return { kind: "限流 429", why: "上游供应商暂时限流：可稍后重试，或自备 Key 分散限额；限流集中在某一模型时可临时切换优先级。" };
      }
      if (/cannot connect|connection|ssl|econn|enotfound|socket/i.test(s)) {
        return { kind: "连接失败", why: "无法连通上游网关：多为网络波动或上游不可用；若集中在某一 Provider，请检查其 Base URL 与网络。" };
      }
      if (/timeout|timed out|超时/i.test(s)) {
        return { kind: "请求超时", why: "上游响应过慢或输出过长：可精简 Prompt、限制输出长度，或检查超时与 Fallback 配置。" };
      }
      if (/401|403|unauthorized|invalid key|invalid_api_key|insufficient/i.test(s)) {
        return { kind: "鉴权或额度失败", why: "上游 Key 无效、过期或额度不足：请检查对应 Provider 的 API Key 与剩余额度。" };
      }
      if (/\b400\b|invalid_request|bad request|validation/i.test(s)) {
        return { kind: "请求参数错误", why: "请求参数被上游拒绝：多为模型不支持该参数、内容超限或格式不合法。" };
      }
      if (/apierror|provider returned error|openrouterexception|5\d\d/i.test(s)) {
        return { kind: "上游返回错误", why: "上游网关返回了错误响应：点击编号查看详情中的完整错误信息，确认是否需要切换 Provider。" };
      }
      return { kind: "调用失败", why: "本次调用未成功：点击编号查看详情中的完整错误信息与耗时、Tokens 定位原因。" };
    },
    async copyErrText(text) {
      await this.copyText(String(text || ""));
    },
    anaSparkPoints(values, w, h) {
      const arr = (values || []).map((v) => Number(v) || 0);
      if (!arr.length) return "";
      const max = Math.max(1, ...arr);
      const min = Math.min(...arr);
      const span = Math.max(1e-9, max - min);
      const n = arr.length;
      return arr.map((v, i) => {
        const x = n === 1 ? w / 2 : (i / (n - 1)) * w;
        const y = h - 3 - ((v - min) / span) * (h - 6);
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      }).join(" ");
    },
    /* 带 key 的缓存版：values 总是从当前 analyticsData 派生（同一数据必然
       同一结果），按 key 记住折线点串即可，markup 每次重建的小数组无妨 */
    anaSparkCached(key, values, w, h) {
      return anaMemoized(this, "spark-" + key, () => this.anaSparkPoints(values, w, h));
    },
    anaRangeLabel() {
      const d = this.analyticsData;
      if (!d) return "";
      if (d.range.days === 0) return `全部数据 · 共 ${this.fmtCompact(d.kpis.total)} 次请求`;
      return `近 ${d.range.days} 天 · 共 ${this.fmtCompact(d.kpis.total)} 次请求`;
    },
    async copyAnalyticsSummary() {
      const d = this.analyticsData;
      if (!d) return;
      const k = d.kpis || {};
      const lines = [
        `用量分析（${this.anaRangeLabel()}）`,
        `请求：${k.total ?? "—"} 次（成功 ${k.success ?? 0} / 用户停止 ${k.cancelled ?? 0} / 异常 ${k.error ?? 0}，成功率 ${this.fmtPct(k.success_rate)}）`,
        `Tokens：合计 ${k.total_tokens ?? "—"}（输入 ${k.prompt_tokens ?? 0} / 输出 ${k.completion_tokens ?? 0}，平均 ${k.avg_tokens_per_req ?? "—"} Tokens/次）`,
        `耗时：平均 ${this.fmtDuration(k.avg_duration_ms)} / P95 ${this.fmtDuration(d.latency?.p95)} / P99 ${this.fmtDuration(d.latency?.p99)}`,
        `活跃：使用码 ${k.active_codes ?? 0} · 设备 ${k.active_devices ?? 0} · 模型 ${k.active_models ?? 0} · 工具 ${k.active_tools ?? 0} · 扣费 ${k.units ?? 0} 次`,
        "",
        `模型 Top（按请求）：${(d.by_model || []).slice(0, 5).map((m) => `${m.model_name || m.model}×${m.requests}（${this.fmtPct(m.share)}）`).join("、") || "—"}`,
        `工具 Top（按请求）：${(d.by_tool || []).slice(0, 5).map((t) => `${t.label}×${t.requests}（${this.fmtPct(t.share)}）`).join("、") || "—"}`,
        `Provider Top：${(d.by_provider || []).slice(0, 5).map((p) => `${p.label}×${p.requests}（${this.fmtPct(p.share)}）`).join("、") || "—"}`,
        `使用码 Top：${(d.top_codes || []).slice(0, 5).map((c) => `${c.code}×${c.requests}`).join("、") || "—"}`,
        d.peak ? `单日峰值：${d.peak.date} ${d.peak.total} 次 / ${d.peak.total_tokens} tokens` : "",
        `备用切换：${d.fallback?.count ?? 0} 次（${this.fmtPct(d.fallback?.rate)}），平均尝试 ${d.fallback?.avg_attempts ?? "—"} 次`,
        `错误 Top：${(d.top_errors || []).slice(0, 3).map((e) => `${e.error_message.slice(0, 40)}×${e.count}`).join("；") || "—"}`,
      ].filter(Boolean);
      await this.copyText(lines.join("\n"));
    },
    openAnalyticsLog(id) {
      if (id == null) return;
      this.openLogDetail(id);
    },

    resetLogFilters() {
      this.logCode = "";
      this.logToolId = "";
      this.logModel = "";
      this.logProvider = "";
      this.logDevice = "";
      this.logsStatusFilter = "";
      this.logStart = "";
      this.logEnd = "";
      this.logFilterExpr = "";
      this.closeDatePicker();
      this.logsPage = 1;
      this.loadLogs();
    },

    async openLogDetail(id) {
      this.closeLogDetail();
      const request = logDetailRequest;
      const controller = new AbortController();
      logDetailAbort = controller;
      this.logDetailLoading = true;
      this.logDetailOpen = true;
      try {
        const detail = await this.api(`/api/admin/logs/${id}?include_payload=false`, { signal: controller.signal });
        if (request !== logDetailRequest) return;
        this.logPayloadParts = detail.payload_sizes ? [
          { key: "input", label: "用户输入", open: true },
          { key: "prompt", label: "渲染后的完整 Prompt", open: false },
          { key: "output", label: "模型输出", open: true },
        ].map((part) => ({
          ...part, total: detail.payload_sizes[part.key], page: 0,
          text: "", loaded: false, loadedPage: -1, loading: false, copying: false, error: "",
        })) : [];
        this.logDetail = detail;
        if (detail.step_count) this.loadLogSteps(1);
        for (const part of this.logPayloadParts) {
          if (part.open) this.loadLogPayload(part);
        }
      } catch (e) {
        if (request !== logDetailRequest || e.name === "AbortError") return;
        this.logDetailError = e.message || "加载详情失败";
        this.toast(this.logDetailError, "error");
      } finally {
        if (request === logDetailRequest) {
          this.logDetailLoading = false;
          logDetailAbort = null;
        }
      }
    },

    closeLogDetail() {
      logDetailRequest++;
      if (logDetailAbort) logDetailAbort.abort();
      logDetailAbort = null;
      for (const controller of logPayloadAborts.values()) controller.abort();
      logPayloadAborts.clear();
      this.logDetailOpen = false;
      this.logDetail = null;
      this.logSteps = [];
      this.logStepsPage = 1;
      this.logStepsTotal = 0;
      this.logStepsLoading = false;
      this.logStepsError = "";
      this.logPayloadParts = [];
      this.logDetailLoading = false;
      this.logDetailError = "";
    },

    async loadLogSteps(page = 1) {
      if (!this.logDetail) return;
      const request = logDetailRequest, id = this.logDetail.id;
      logPayloadAborts.get("steps")?.abort();
      const controller = new AbortController();
      logPayloadAborts.set("steps", controller);
      this.logStepsLoading = true;
      this.logStepsError = "";
      try {
        const data = await this.api(`/api/admin/logs/${id}/steps?page=${page}`, { signal: controller.signal });
        if (request !== logDetailRequest || logPayloadAborts.get("steps") !== controller) return;
        this.logSteps = data.items || [];
        this.logStepsPage = data.page;
        this.logStepsTotal = data.total;
      } catch (e) {
        if (request === logDetailRequest && logPayloadAborts.get("steps") === controller && e.name !== "AbortError") this.logStepsError = e.message || "加载调用步骤失败";
      } finally {
        if (request === logDetailRequest && logPayloadAborts.get("steps") === controller) {
          this.logStepsLoading = false;
          logPayloadAborts.delete("steps");
        }
      }
    },
    logStepIssues(step) {
      return Object.entries(step.step_meta?.issues || {}).map(([no, issues]) => `第 ${no} 题：${issues.join('、')}`).join('；');
    },
    /* 工具 13 的生成方式：并行 N 路 / 串行。老日志没有 step_meta.mode，返回空。 */
    logVisualMode(row) {
      const meta = row && row.step_meta;
      if (!meta || !meta.mode) return "";
      if (meta.mode === "parallel") return meta.concurrency ? `并行 ${meta.concurrency} 路` : "并行";
      return "串行";
    },
    /* 悬停/详情里展示的完整原因；串行时这是唯一能回答「为什么没并行」的字段。 */
    logVisualModeTitle(row) {
      const meta = row && row.step_meta;
      const degrade = meta && meta.degrade;
      if (!degrade) return "";
      return `${degrade.code || "degraded"}${degrade.detail ? `：${degrade.detail}` : ""}`;
    },
    /* 框架校验统计：ok=false 时这是判断「锚点失配还是区间 Q 被误杀」的依据。 */
    logFrameworkStats(row) {
      const f = row && row.step_meta && row.step_meta.framework;
      if (!f) return "";
      return `命中 ${f.marks_applied}/${f.marks_total} · 跳过 ${f.marks_skipped}`
        + ` · 结构错误 ${f.structure_errors} · 题目 ${f.questions}`;
    },
    logPayloadPages(part) {
      return Math.max(1, Math.ceil(part.total / this.logPayloadPageSize));
    },

    toggleLogPayload(part, open) {
      if (!this.logPayloadParts.includes(part)) return;
      part.open = open;
      if (open) {
        this.loadLogPayload(part, part.page);
      } else {
        const controller = logPayloadAborts.get(part.key);
        if (controller) controller.abort();
        logPayloadAborts.delete(part.key);
        part.loading = false;
        part.loaded = false;
        part.loadedPage = -1;
        part.text = "";
        part.error = "";
      }
    },

    async loadLogPayload(part, page = 0) {
      if (!this.logDetail || !part.open || !this.logPayloadParts.includes(part)) return;
      page = Math.max(0, Math.min(page, this.logPayloadPages(part) - 1));
      if (part.page === page && (part.loading || (part.loaded && part.loadedPage === page))) return;
      const previous = logPayloadAborts.get(part.key);
      if (previous) previous.abort();
      part.page = page;
      part.error = "";
      // 翻页期间保留上一页正文及其节点，避免抽屉高度收缩导致滚动跳动。
      if (!part.total) {
        part.text = "";
        part.loaded = true;
        part.loadedPage = page;
        return;
      }
      const request = logDetailRequest;
      const controller = new AbortController();
      logPayloadAborts.set(part.key, controller);
      part.loading = true;
      const isCurrent = () => request === logDetailRequest && logPayloadAborts.get(part.key) === controller;
      try {
        const data = await this.api(
          `/api/admin/logs/${this.logDetail.id}/payload/${part.key}?offset=${page * this.logPayloadPageSize}&limit=${this.logPayloadPageSize}`,
          { signal: controller.signal },
        );
        if (!isCurrent()) return;
        part.text = data.text;
        part.total = data.total;
        part.loaded = true;
        part.loadedPage = page;
      } catch (e) {
        if (!isCurrent() || e.name === "AbortError") return;
        part.error = e.message || "加载原始数据失败";
      } finally {
        if (isCurrent()) {
          part.loading = false;
          logPayloadAborts.delete(part.key);
        }
      }
    },

    logPayloadDownloadUrl(part) {
      return this.logDetail ? `/api/admin/logs/${this.logDetail.id}/payload/${part.key}/download` : "";
    },

    async copyLogPayload(part) {
      if (!this.logDetail || part.copying) return;
      const request = logDetailRequest;
      const key = `copy:${part.key}`;
      const controller = new AbortController();
      logPayloadAborts.set(key, controller);
      part.copying = true;
      try {
        const text = await this.api(this.logPayloadDownloadUrl(part), { signal: controller.signal, responseType: "text" });
        if (request !== logDetailRequest) return;
        await this.copyText(text);
      } catch (e) {
        if (request === logDetailRequest && e.name !== "AbortError") this.toast(e.message || "复制失败", "error");
      } finally {
        if (request === logDetailRequest) {
          part.copying = false;
          logPayloadAborts.delete(key);
        }
      }
    },

    filterByLogCode() {
      if (!this.logDetail) return;
      this.logCode = this.logDetail.code || "";
      this.logsPage = 1;
      // 与「查看该设备的全部日志」同一套：关掉详情抽屉、切回日志页签再查，
      // 否则抽屉盖在列表上、界面看起来像没反应
      this.closeLogDetail();
      this.tab = "logs";
      this.loadLogs();
    },

    /* ============ Agent 运行记录 ============ */

    /* Agent 行的默认入口是运行记录；运行记录被级联清掉时退回普通元数据抽屉 */
    openLogFor(l) {
      if (!l) return;
      if (l.tool_id === "agent") {
        if (l.agent_available === false) {
          this.openLogDetail(l.id);
          return;
        }
        this.openAgentRun(l.id);
        return;
      }
      this.openLogDetail(l.id);
    },

    agentModeLabel(mode) {
      const map = { execute: "执行", continue: "继续", review: "审阅", revise: "修订", tool_test: "教学工具试运行" };
      return map[mode] || mode || "执行";
    },

    agentRunStatusLabel() {
      const status = this.agentRun?.run?.status;
      const map = {
        queued: "排队中", running: "运行中", stopping: "正在停止", completed: "已完成",
        failed: "失败", incomplete: "未完成", stopped: "已停止", waiting: "等待补充",
      };
      return map[status] || status || "—";
    },

    agentFinishLabel(reason) {
      const map = {
        stop: "正常结束", length: "达到输出上限", max_tokens: "达到输出上限",
        content_filter: "内容拦截", tool_calls: "继续调用工具", function_call: "继续调用工具",
      };
      return map[reason] || reason || "—";
    },

    agentEntryStatusLabel(entry) {
      const map = { running: "进行中", done: "完成", incomplete: "未完成", failed: "失败",
        interrupted: "已中断", waiting: "等待回答" };
      return map[entry?.status] || entry?.status || "—";
    },

    agentStatusTone(status) {
      if (status === "running") return "live";
      if (["failed", "error"].includes(status)) return "bad";
      if (["waiting", "incomplete", "interrupted", "stopping", "stopped"].includes(status)) return "warn";
      if (["completed", "done", "success"].includes(status)) return "ok";
      return "dim";
    },

    /* Agent 自己的失败分类（与主站 errorCodeLabel 的取值不是一套）。 */
    agentErrorLabel(code) {
      const map = {
        output_limit: "输出上限", model_timeout: "模型超时", model_connection: "连接中断",
        model_auth: "凭证无效", model_not_found: "模型不存在", model_finish_error: "异常结束",
        empty_response: "空响应", missing_finish_reason: "缺少结束标记",
        user_stop: "用户停止", time_limit: "时长上限", execution_cancelled: "执行取消",
        worker_shutdown: "服务重启", budget_reached: "预算用尽",
      };
      return map[code] || this.errorCodeLabel(code) || code || "";
    },

    agentRoleLabel(role) {
      const map = { agent: "调度", writer: "写作", reviewer: "审阅" };
      return map[role] || role || "—";
    },

    agentCompactionReason(reason) {
      const map = { manual: "手动", "frame-break": "配置变更", cold: "切换 Provider", pressure: "上下文超限" };
      return map[reason] || reason || "—";
    },

    agentToolLabel(id) {
      const map = { material_search: "材料检索", regex: "正则检索", vocabulary: "词表检查", web_search: "网页搜索" };
      return map[id] || id;
    },

    agentKindMeta(entry) {
      const kind = entry?.kind;
      if (kind === "compaction") return { name: "压缩上下文", icon: "compact" };
      if (kind === "review") return { name: "审阅", icon: "review" };
      if (kind === "tool") {
        const map = {
          create_document: ["生成成果", "doc"], revise_document: ["修订成果", "edit"],
          patch_document: ["修改成果", "edit"], read_material: ["读取材料", "doc"],
          search_material: ["检索材料", "search"], web_search: ["网页搜索", "search"],
          batch_search: ["网页搜索", "search"], extract: ["网页读取", "doc"],
          get_sub_domains: ["检索能力", "search"], check_vocabulary: ["词表检查", "review"],
          ask_user: ["询问", "ask"],
        };
        const [name, icon] = map[entry.label] || [entry.label || "工具调用", "tool"];
        return { name, icon };
      }
      if (kind === "model") return { name: "模型调用", icon: "model" };
      return { name: kind || "步骤", icon: "doc" };
    },

    agentEntryLabel(entry) {
      if (!entry) return "";
      if (entry.kind === "tool") return this.agentKindMeta(entry).name;
      if (entry.kind === "compaction") return "压缩上下文";
      return entry.label || this.agentKindMeta(entry).name;
    },

    agentOffset(ms) {
      const value = Math.max(0, Number(ms) || 0);
      if (value < 600000) return `${(value / 1000).toFixed(1)}s`;
      return `${(value / 60000).toFixed(1)} 分`;
    },

    agentClock(iso) {
      if (!iso) return "—";
      const d = new Date(iso);
      if (Number.isNaN(d.getTime())) return iso;
      const pad = (n) => String(n).padStart(2, "0");
      return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
    },

    agentEntryTime(entry) {
      return `+${this.agentOffset(entry?.offset_ms)}`;
    },

    agentStepDuration(entry) {
      if (!entry) return "—";
      return `${entry.duration_estimated ? "约 " : ""}${this.fmtDuration(entry.duration_ms)}`;
    },

    agentStepSecondary(entry) {
      if (!entry) return "";
      const details = entry.details || {};
      const sizes = entry.text_sizes || {};
      const parts = [];
      if (entry.kind === "compaction") {
        parts.push(`${this.fmtCompact(details.before)} → ${this.fmtCompact(details.after)}`);
      } else if (entry.kind === "tool") {
        parts.push(`结果 ${this.fmtCompact(sizes.output || 0)} 字`);
      } else {
        if (details.provider_id) parts.push(details.provider_id);
        if (details.context_tokens != null) parts.push(`上下文 ${this.fmtCompact(details.context_tokens)}`);
        if (details.attempts > 1) parts.push(`尝试 ${details.attempts} 次`);
      }
      parts.push(this.agentEntryTime(entry));
      return parts.join(" · ");
    },

    agentRunMeta() {
      const data = this.agentRun;
      if (!data) return "";
      const parts = [this.agentModeLabel(data.run.mode)];
      if (data.run.created_at) parts.push(this.fmtTime(data.run.created_at));
      if (data.log?.code) parts.push(`使用码 ${data.log.code}`);
      const device = data.device;
      if (device) parts.push(device.note || device.auto_name || device.short_code);
      return parts.join(" · ");
    },

    agentRunAlertTitle() {
      const map = { failed: "运行失败", stopped: "运行已停止", incomplete: "运行未完成", waiting: "等待补充" };
      return map[this.agentRun?.run?.status] || "运行结束";
    },

    agentEmptyHint() {
      const run = this.agentRun?.run || {};
      if (run.status === "queued") return "排队中，开始后会显示每一步。";
      if (run.error) return run.error;
      if (run.status === "failed") return "本轮在第一步之前失败了。";
      return "本轮没有执行步骤。";
    },

    agentBudgetLimit() {
      const limit = Number(this.agentRun?.run?.limits?.max_tokens);
      return Number.isFinite(limit) && limit > 0 ? limit : 0;
    },

    agentBudgetText() {
      const tokens = Number(this.agentRun?.run?.tokens) || 0;
      const limit = this.agentBudgetLimit();
      return limit ? `${this.fmtCompact(tokens)} / ${this.fmtCompact(limit)}` : this.fmtCompact(tokens);
    },

    agentBudgetPercent() {
      const limit = this.agentBudgetLimit();
      if (!limit) return 0;
      const tokens = Number(this.agentRun?.run?.tokens) || 0;
      return Math.max(0, Math.min(100, (tokens / limit) * 100));
    },

    agentBudgetHint() {
      return this.agentBudgetLimit() ? `已用 ${this.agentBudgetPercent().toFixed(1)}%` : "未设上限";
    },

    agentCachedRate() {
      const usage = this.agentRun?.run?.usage || {};
      if (!usage.cached_reported || !usage.prompt) return null;
      return Math.max(0, Math.min(100, ((Number(usage.cached) || 0) / usage.prompt) * 100));
    },

    agentCachedText() {
      const usage = this.agentRun?.run?.usage || {};
      if (!usage.cached_reported) return "未上报";
      return `${this.fmtCompact(usage.cached || 0)} tok`;
    },

    agentCacheSub() {
      const usage = this.agentRun?.run?.usage || {};
      if (!usage.cached_reported || !usage.prompt) return "";
      return `${this.fmtCompact(usage.cached)} / ${this.fmtCompact(usage.prompt)} tok`;
    },

    agentCachedRateText() {
      const rate = this.agentCachedRate();
      return rate == null ? "未上报" : `${rate.toFixed(1)}%`;
    },

    agentModelSub() {
      const run = this.agentRun?.run || {};
      const parts = [`Provider ${run.provider || "—"}`];
      const switches = (run.switches || []).length;
      if (switches) parts.push(`切换 ${switches} 次`);
      return parts.join(" · ");
    },

    /* 用量条：缓存命中 / 未命中输入 / 输出，三段占比按原始上报口径 */
    agentUsageShare(kind) {
      const usage = this.agentRun?.run?.usage || {};
      const prompt = Number(usage.prompt) || 0;
      const cached = Math.min(prompt, Number(usage.cached) || 0);
      const completion = Number(usage.completion) || 0;
      const total = Math.max(1, prompt + completion);
      if (kind === "cached") return Math.min(100, (cached / total) * 100);
      if (kind === "uncached") return Math.max(0, ((prompt - cached) / total) * 100);
      return Math.min(100, (completion / total) * 100);
    },

    agentFilterChips() {
      const counts = this.agentKindCounts;
      return [
        { id: "all", label: "全部", count: counts.all },
        { id: "model", label: "模型", count: counts.model },
        { id: "tool", label: "工具", count: counts.tool },
        { id: "review", label: "审阅", count: counts.review },
        { id: "compaction", label: "压缩", count: counts.compaction },
        { id: "problem", label: "出错", count: counts.problem },
      ];
    },

    agentRunBasics() {
      const data = this.agentRun;
      if (!data) return [];
      const run = data.run || {};
      const log = data.log || {};
      return [
        { label: "日志", value: `#${log.id ?? "—"}`, mono: true },
        { label: "运行 ID", value: run.id || "—", mono: true },
        { label: "任务 ID", value: data.task?.id || "—", mono: true },
        { label: "模式", value: this.agentModeLabel(run.mode) },
        { label: "状态", value: this.agentRunStatusLabel() },
        { label: "开始", value: this.fmtTime(run.created_at) },
        { label: "执行时间", value: this.fmtTime(run.started_at) },
        { label: "结束", value: this.fmtTime(run.finished_at) },
        { label: "耗时", value: this.fmtDuration(run.duration_ms) },
        { label: "排队", value: run.queued_ms == null ? "—" : this.fmtDuration(run.queued_ms) },
        { label: "扣费", value: this.fmtUnits(log.units) },
        { label: "使用码", value: log.code || "—", mono: true },
        { label: "设备", value: data.device ? (data.device.note || data.device.auto_name || data.device.short_code) : "—" },
        { label: "IP", value: log.ip || "—", mono: true },
        { label: "User-Agent", value: log.user_agent || "—", mono: true, wide: true },
        { label: "错误", value: run.error || log.error_message || "—", wide: true },
      ];
    },

    agentLimitRows() {
      const limits = this.agentRun?.run?.limits || {};
      const count = (value, unit) => (value != null ? `${this.fmtNum(value)} ${unit}` : "—");
      return [
        { label: "步骤上限", value: count(limits.max_steps, "步") },
        { label: "轮预算", value: count(limits.max_tokens, "tok") },
        { label: "单次输出上限", value: count(limits.output_tokens, "tok") },
        { label: "时长上限", value: limits.max_seconds != null ? this.fmtDuration(Number(limits.max_seconds) * 1000) : "—" },
        { label: "上下文阈值", value: count(limits.context_budget, "tok") },
        { label: "压缩保留步数", value: count(limits.keep_tail_steps, "步") },
        { label: "同家尝试上限", value: count(limits.provider_attempts, "次") },
        { label: "重试等待上限", value: count(limits.retry_wait_cap_seconds, "秒") },
        { label: "切换压缩比例", value: limits.switch_compaction_ratio != null ? String(limits.switch_compaction_ratio) : "—" },
      ];
    },

    agentConfigRows() {
      const run = this.agentRun?.run || {};
      const config = run.config || {};
      const names = run.template_names || {};
      const teachingTool = config.teaching_tool ? (names[config.teaching_tool] || config.teaching_tool) : "";
      return [
        { label: "配置版本", value: config.revision != null ? `r${config.revision}` : "—" },
        { label: "启用工具", value: (config.tools || []).map((id) => this.agentToolLabel(id)).join("、") || "无", wide: true },
        { label: "审阅", value: config.review ? "开" : "关" },
        { label: "自动改进", value: config.auto_improve ? "开" : "关" },
        { label: "审阅轮数", value: `${config.review_rounds_used ?? 0} / ${config.review_rounds ?? 0}` },
        { label: "材料", value: `${config.materials ?? 0} 份` },
        { label: "教学工具", value: teachingTool || "—" },
      ];
    },

    agentUsageRows() {
      return this.agentEntries.map((entry, index) => {
        const details = entry.details || {};
        const usage = details.usage || {};
        const isTool = entry.kind === "tool";
        const compaction = entry.kind === "compaction";
        return {
          id: entry.id,
          index: index + 1,
          kind: this.agentKindMeta(entry).name,
          status: this.agentEntryStatusLabel(entry),
          tone: this.agentStatusTone(entry.status),
          duration: this.agentStepDuration(entry),
          context: compaction
            ? `${this.fmtCompact(details.before)} → ${this.fmtCompact(details.after)}`
            : details.context_tokens != null ? `${this.fmtCompact(details.context_tokens)} tok` : "—",
          prompt: usage.prompt_tokens != null ? `${this.fmtCompact(usage.prompt_tokens)} tok` : "—",
          cached: !isTool && !compaction
            ? (details.cached_tokens != null ? `${this.fmtCompact(details.cached_tokens)} tok` : "未上报")
            : "—",
          completion: usage.completion_tokens != null ? `${this.fmtCompact(usage.completion_tokens)} tok` : "—",
          note: details.error_code
            ? this.agentErrorLabel(details.error_code)
            : isTool ? `${this.fmtCompact((entry.text_sizes || {}).output || 0)} 字`
              : compaction ? this.agentCompactionReason(details.reason)
                : entry.kind === "review" ? `${details.issues ?? 0} 条意见` : "",
        };
      });
    },

    agentAttemptRows(entry) {
      const items = entry?.details?.attempt_log;
      if (!Array.isArray(items) || !items.length) return [];
      const outcome = { retry: "同家重试", switch: "换 Provider", success: "成功",
        partial: "断流", error: "放弃" };
      return items.map((item, index) => {
        const head = [
          `第 ${item.attempt || index + 1} 次`,
          item.provider_name ? `${item.provider_name}（${item.provider}）` : (item.provider || "默认"),
          outcome[item.outcome] || item.outcome || "—",
        ];
        if (item.status) head.push(`HTTP ${item.status}`);
        if (item.error_code) head.push(this.agentErrorLabel(item.error_code));
        if (item.wait_ms != null) head.push(`等待 ${(Number(item.wait_ms) / 1000).toFixed(1)} 秒`);
        return {
          key: `${item.provider || "p"}-${index}`,
          head: head.join(" · "),
          elapsed: item.elapsed_ms != null ? this.fmtDuration(item.elapsed_ms) : "",
          error: item.error || "",
        };
      });
    },

    agentEntryTabs(entry) {
      if (!entry) return [];
      const sizes = entry.text_sizes || {};
      if (entry.kind === "compaction") return ["overview"];
      if (entry.kind === "tool") {
        const tabs = ["overview"];
        if (sizes.input) tabs.push("input");
        if (sizes.output) tabs.push("output");
        return tabs;
      }
      const tabs = ["overview"];
      if (sizes.prompt) tabs.push("context");
      if (entry.kind === "review" && sizes.review) tabs.push("review");
      else if (sizes.output) tabs.push("output");
      if (sizes.reasoning) tabs.push("reasoning");
      if (entry.details?.usage || entry.details?.context_tokens != null) tabs.push("usage");
      return tabs;
    },

    agentTabLabel(tab, entry) {
      if (tab === "overview") return "概览";
      if (tab === "context") return "上下文";
      if (tab === "input") return "参数";
      if (tab === "reasoning") return "思考";
      if (tab === "review") return "审阅意见";
      if (tab === "usage") return "用量";
      if (tab === "output") {
        return entry?.kind === "tool" ? (entry.label === "ask_user" ? "问题与回答" : "结果") : "输出";
      }
      return tab;
    },

    agentTextKind(tab) {
      return { context: "prompt", input: "input", output: "output", reasoning: "reasoning", review: "review" }[tab] || "";
    },

    agentEntryFacts(entry) {
      if (!entry) return [];
      const details = entry.details || {};
      const usage = details.usage || {};
      const facts = [
        { label: "状态", value: this.agentEntryStatusLabel(entry) },
        { label: "耗时", value: this.agentStepDuration(entry) },
        { label: "开始", value: this.agentEntryTime(entry) },
      ];
      if (details.role) facts.push({ label: "角色", value: this.agentRoleLabel(details.role) });
      if (details.model) facts.push({ label: "模型", value: details.model_name || details.model, mono: true });
      if (details.provider_id) facts.push({ label: "Provider", value: details.provider_id, mono: true });
      if (details.attempts != null) facts.push({ label: "尝试", value: `${details.attempts} 次` });
      if (details.first_token_ms != null) facts.push({ label: "首字延迟", value: this.fmtDuration(details.first_token_ms) });
      const prompt = Number(usage.prompt_tokens) || 0;
      if (details.context_tokens != null && (!prompt || Number(details.context_tokens) !== prompt)) {
        facts.push({ label: "上下文", value: `${this.fmtNum(details.context_tokens)} tok` });
      }
      if (usage.prompt_tokens != null) {
        facts.push({ label: "输入", value: `${this.fmtNum(usage.prompt_tokens)} tok` });
        facts.push({
          label: "缓存命中",
          value: details.cached_tokens != null ? `${this.fmtNum(details.cached_tokens)} tok` : "未上报",
          hint: details.cached_tokens != null && prompt
            ? `命中率 ${((details.cached_tokens / prompt) * 100).toFixed(1)}%` : "",
        });
      }
      if (usage.completion_tokens != null) {
        facts.push({ label: "输出", value: `${this.fmtNum(usage.completion_tokens)} tok` });
      }
      if (details.finish_reason) facts.push({ label: "结束原因", value: this.agentFinishLabel(details.finish_reason) });
      if (details.budget_tokens != null) facts.push({ label: "累计预算", value: `${this.fmtNum(details.budget_tokens)} tok` });
      if (details.output_tokens != null) facts.push({ label: "输出上限", value: `${this.fmtNum(details.output_tokens)} tok` });
      if (details.config_revision != null) facts.push({ label: "配置版本", value: `r${details.config_revision}` });
      if (details.message_count != null) facts.push({ label: "消息数", value: `${details.message_count} 条` });
      if (details.tool_count != null) facts.push({ label: "工具数", value: `${details.tool_count} 个` });
      if (details.error_code) {
        facts.push({ label: "错误分类", value: this.agentErrorLabel(details.error_code) });
      }
      if (entry.kind === "compaction") {
        facts.push({ label: "原因", value: this.agentCompactionReason(details.reason) });
        facts.push({ label: "压缩前", value: `${this.fmtNum(details.before)} tok` });
        facts.push({ label: "压缩后", value: `${this.fmtNum(details.after)} tok` });
        facts.push({ label: "丢弃消息", value: `${details.dropped_units ?? "—"} 组` });
        facts.push({ label: "保留消息", value: `${details.kept_units ?? "—"} 组`,
          hint: details.kept_notes ? `含 ${details.kept_notes} 条补充要求` : "" });
        if (details.digest_chars) facts.push({ label: "摘要", value: `${this.fmtNum(details.digest_chars)} 字` });
      }
      if (entry.kind === "tool") {
        const sizes = entry.text_sizes || {};
        facts.push({ label: "参数", value: `${this.fmtCompact(sizes.input || 0)} 字` });
        facts.push({ label: "结果", value: `${this.fmtCompact(sizes.output || 0)} 字` });
      }
      if (entry.kind === "review") {
        facts.push({ label: "问题数", value: `${details.issues ?? 0} 条` });
        if (details.review_summary) {
          facts.push({ label: "审阅摘要", value: details.review_summary, wide: true });
        }
      }
      if (entry.key) facts.push({ label: "步骤键", value: entry.key, mono: true, wide: true });
      return facts;
    },

    agentUsageFacts(entry) {
      if (!entry) return [];
      const details = entry.details || {};
      const usage = details.usage || {};
      const prompt = Number(usage.prompt_tokens) || 0;
      const cached = details.cached_tokens;
      const facts = [];
      if (details.context_tokens != null && (!prompt || Number(details.context_tokens) !== prompt)) {
        facts.push({ label: "上下文", value: `${this.fmtNum(details.context_tokens)} tok` });
      }
      if (usage.prompt_tokens != null) facts.push({ label: "输入", value: `${this.fmtNum(prompt)} tok` });
      facts.push({
        label: "缓存命中", value: cached == null ? "未上报" : `${this.fmtNum(cached)} tok`,
        hint: cached == null ? "" : `命中率 ${prompt ? ((cached / prompt) * 100).toFixed(1) : "0.0"}%`,
      });
      if (usage.completion_tokens != null) {
        facts.push({ label: "输出", value: `${this.fmtNum(usage.completion_tokens)} tok` });
      }
      if (details.budget_tokens != null) {
        facts.push({ label: "本轮累计", value: `${this.fmtNum(details.budget_tokens)} tok` });
      }
      return facts;
    },

    agentAnswerText(entry) {
      const answer = entry?.details?.answer;
      if (!answer) return "";
      const parts = [];
      if (Array.isArray(answer.selected) && answer.selected.length) parts.push(answer.selected.join("、"));
      if (answer.custom) parts.push(`补充：${answer.custom}`);
      if (answer.skipped) parts.push("已跳过");
      return parts.join("；") || "—";
    },

    agentTextSizeLabel() {
      if (this.agentTabLoading) return "读取中…";
      if (!this.agentText) return "";
      if (this.agentText.full) return `${this.fmtNum(this.agentText.total)} 字`;
      return `已加载 ${this.fmtNum(this.agentText.text.length)} / ${this.fmtNum(this.agentText.total)} 字`;
    },

    agentTextPage(delta) {
      if (!this.agentText) return;
      const offset = this.agentText.offset + delta * this.agentText.limit;
      this.loadAgentText(Math.max(0, offset));
    },

    agentPreText() {
      const text = this.agentText?.text || "";
      if (!text) return "";
      const jsonish = ["input", "context"].includes(this.agentTab) || this.agentEntry?.kind === "tool";
      if (this.agentPretty && this.agentText.full && jsonish) {
        try {
          return JSON.stringify(JSON.parse(text), null, 2);
        } catch { /* 不是 JSON：原样展示 */ }
      }
      return text;
    },

    agentDownloadUrl() {
      const entry = this.agentEntry;
      const kind = this.agentTextKind(this.agentTab);
      if (!entry || !kind || this.agentLogId == null) return "";
      return `/api/admin/logs/${this.agentLogId}/agent-run/entries/${entry.id}/download?kind=${kind}`;
    },

    async openAgentRun(logId) {
      if (logId == null) return;
      this.closeLogDetail();
      this.closeAgentRun();
      // 关掉旧面板可能把焦点还回去：等它完成后再记录，关闭时才能回到点击处
      agentFocusReturn = typeof document !== "undefined" ? document.activeElement : null;
      this.agentLogId = logId;
      const request = ++agentRunRequest;
      const controller = new AbortController();
      agentRunAbort = controller;
      this.agentRunOpen = true;
      this.agentRunLoading = true;
      this.agentRunError = "";
      this.agentRun = null;
      this.agentPane = "step";
      this.agentFilter = "all";
      this.agentQuery = "";
      try {
        const data = await this.api(`/api/admin/logs/${logId}/agent-run`, { signal: controller.signal });
        if (request !== agentRunRequest) return;
        this.agentRun = data;
        this._agentDefaultEntry();
        this._scheduleAgentPoll();
        if (typeof this.$nextTick === "function") {
          this.$nextTick(() => {
            try { this.$refs.agentViewer?.focus(); } catch { /* 已关闭 */ }
          });
        }
      } catch (e) {
        if (request !== agentRunRequest || e.name === "AbortError") return;
        this.agentRunError = e.message || "加载运行记录失败";
      } finally {
        if (request === agentRunRequest) {
          this.agentRunLoading = false;
          agentRunAbort = null;
        }
      }
    },

    closeAgentRun() {
      agentRunRequest++;
      if (agentRunAbort) {
        agentRunAbort.abort();
        agentRunAbort = null;
      }
      agentTextRequest++;
      if (agentTextAbort) {
        agentTextAbort.abort();
        agentTextAbort = null;
      }
      clearTimeout(agentPollTimer);
      agentPollTimer = null;
      this.agentRunOpen = false;
      this.agentLogId = null;
      this.agentRun = null;
      this.agentRunLoading = false;
      this.agentRunError = "";
      this.agentRefreshing = false;
      this.agentPane = "step";
      this.agentFilter = "all";
      this.agentQuery = "";
      this.agentEntryId = "";
      this.agentTab = "";
      this.agentTabLoading = false;
      this.agentText = null;
      this.agentTextError = "";
      this.agentRaw = false;
      this.agentPretty = true;
      agentHtmlSource = null;
      agentHtmlValue = "";
      if (agentFocusReturn && typeof agentFocusReturn.focus === "function") {
        try { agentFocusReturn.focus(); } catch { /* 元素已经不在页面上 */ }
      }
      agentFocusReturn = null;
    },

    _agentDefaultEntry() {
      const entries = this.agentVisibleEntries;
      const live = ["queued", "running", "stopping"].includes(this.agentRun?.run?.status);
      const entry = live ? entries[entries.length - 1] : entries[0];
      this.agentEntryId = entry ? entry.id : "";
      this.agentTab = entry ? (this.agentEntryTabs(entry)[0] || "") : "";
      if (!this.agentEntries.length) this.agentPane = "run";
    },

    _agentEnsureSelection() {
      const visible = this.agentVisibleEntries;
      if (!visible.length) {
        this.agentEntryId = "";
        this.agentTab = "";
        this.agentText = null;
        return;
      }
      if (!visible.some((entry) => entry.id === this.agentEntryId)) {
        this.selectAgentEntry(visible[0].id);
      }
    },

    setAgentPane(pane) {
      this.agentPane = pane === "run" ? "run" : "step";
      if (this.agentPane === "step" && !this.agentEntryId) this._agentDefaultEntry();
    },

    setAgentFilter(kind) {
      if (this.agentFilter === kind) return;
      this.agentFilter = kind;
      this.agentPane = "step";
      this._agentEnsureSelection();
    },

    agentQueryChanged() {
      this.agentPane = "step";
      this._agentEnsureSelection();
    },

    agentScrollToSelected() {
      if (typeof document === "undefined" || typeof this.$nextTick !== "function") return;
      const id = this.agentEntryId;
      this.$nextTick(() => {
        const el = document.querySelector(`.arv-step[data-entry="${id}"]`);
        if (el && el.scrollIntoView) el.scrollIntoView({ block: "nearest" });
      });
    },

    selectAgentEntry(id) {
      const entry = this.agentVisibleEntries.find((item) => item.id === id);
      if (!entry) return;
      if (this.agentEntryId !== id) {
        this.agentRaw = false;
        this.agentPretty = true;
      }
      this.agentEntryId = id;
      const tabs = this.agentEntryTabs(entry);
      if (!tabs.includes(this.agentTab)) this.agentTab = tabs[0] || "";
      this.loadAgentText();
      this.agentScrollToSelected();
    },

    setAgentTab(tab) {
      if (this.agentTab === tab) return;
      this.agentTab = tab;
      this.agentRaw = false;
      this.agentPretty = true;
      this.loadAgentText();
    },

    async loadAgentText(offset = 0) {
      const entry = this.agentEntry;
      const kind = this.agentTextKind(this.agentTab);
      agentTextRequest++;
      const request = agentTextRequest;
      if (agentTextAbort) {
        agentTextAbort.abort();
        agentTextAbort = null;
      }
      this.agentText = null;
      this.agentTextError = "";
      this.agentTabLoading = false;
      if (!entry || !kind || this.agentLogId == null) return;
      const total = Number((entry.text_sizes || {})[kind] || 0);
      if (!total) return;
      const limit = total <= 131072 ? total : 16384;
      const start = Math.max(0, Math.min(Number(offset) || 0, Math.max(0, total - 1)));
      const controller = new AbortController();
      agentTextAbort = controller;
      this.agentTabLoading = true;
      try {
        const data = await this.api(
          `/api/admin/logs/${this.agentLogId}/agent-run/entries/${entry.id}/text?kind=${kind}&offset=${start}&limit=${limit}`,
          { signal: controller.signal },
        );
        if (request !== agentTextRequest) return;
        this.agentText = {
          kind,
          offset: data.offset,
          total: data.total,
          limit: data.limit,
          text: data.text,
          full: data.offset === 0 && data.text.length >= data.total,
        };
      } catch (e) {
        if (request !== agentTextRequest || e.name === "AbortError") return;
        this.agentTextError = e.message || "读取正文失败";
      } finally {
        if (request === agentTextRequest) {
          this.agentTabLoading = false;
          agentTextAbort = null;
        }
      }
    },

    async copyAgentText() {
      const url = this.agentDownloadUrl();
      if (!url) return;
      try {
        const text = await this.api(url, { responseType: "text" });
        await this.copyText(text);
      } catch (e) {
        this.toast(e.message || "复制失败", "error");
      }
    },

    async copyAgentEntryMeta() {
      const entry = this.agentEntry;
      if (!entry || !this.agentRun) return;
      const payload = { log_id: this.agentRun.log?.id, run_id: this.agentRun.run?.id, entry };
      await this.copyText(JSON.stringify(payload, null, 2));
    },

    async copyAgentRunMeta() {
      const data = this.agentRun;
      if (!data) return;
      const payload = {
        log: data.log,
        task: data.task,
        run: data.run,
        summary: data.summary,
        entries: this.agentEntries.map((entry) => ({
          id: entry.id, key: entry.key, kind: entry.kind, label: entry.label,
          status: entry.status, created_at: entry.created_at, offset_ms: entry.offset_ms,
          duration_ms: entry.duration_ms, duration_estimated: entry.duration_estimated,
          details: entry.details, text_sizes: entry.text_sizes,
        })),
      };
      await this.copyText(JSON.stringify(payload, null, 2));
    },

    openAgentMeta() {
      if (this.agentLogId == null) return;
      this.openLogDetail(this.agentLogId);
    },

    agentStep(delta = 1) {
      const entries = this.agentVisibleEntries;
      if (!entries.length) return;
      const current = entries.findIndex((entry) => entry.id === this.agentEntryId);
      const next = Math.max(0, Math.min(entries.length - 1, (current < 0 ? 0 : current) + delta));
      this.agentPane = "step";
      if (entries[next].id !== this.agentEntryId) this.selectAgentEntry(entries[next].id);
    },

    async refreshAgentRun(manual = false) {
      const logId = this.agentLogId;
      if (logId == null || !this.agentRunOpen) return;
      const request = agentRunRequest;
      if (manual) this.agentRefreshing = true;
      try {
        const data = await this.api(`/api/admin/logs/${logId}/agent-run`);
        if (request !== agentRunRequest || !this.agentRunOpen) return;
        const previous = this.agentEntryId;
        const lastId = this.agentEntries.length ? this.agentEntries[this.agentEntries.length - 1].id : "";
        const wasLast = !previous || previous === lastId;
        this.agentRun = data;
        const entries = this.agentEntries;
        const newest = entries[entries.length - 1];
        if (wasLast && newest && newest.id !== previous && this.agentPane === "step") {
          this.agentPane = "step";
          this.selectAgentEntry(newest.id);
        } else if (!entries.some((entry) => entry.id === this.agentEntryId)) {
          this._agentDefaultEntry();
          if (this.agentEntryId !== previous) this.loadAgentText();
        }
        this._scheduleAgentPoll();
      } catch (e) {
        if (request === agentRunRequest && this.agentRunOpen) {
          if (manual) this.toast(e.message || "刷新失败", "error");
          this._scheduleAgentPoll();
        }
      } finally {
        if (request === agentRunRequest) this.agentRefreshing = false;
      }
    },

    _scheduleAgentPoll() {
      clearTimeout(agentPollTimer);
      agentPollTimer = null;
      const status = this.agentRun?.run?.status;
      if (!this.agentRunOpen || !["queued", "running", "stopping"].includes(status)) return;
      agentPollTimer = setTimeout(() => this.refreshAgentRun(), 4000);
    },

    agentKeysBlocked() {
      return !!(this.logDetailOpen || this.deviceDetailOpen || this.confirmOpen || this.createOpen ||
        this.quotaModalOpen || this.resetUsageModalOpen || this.modelModalOpen || this.providerModalOpen ||
        this.modelProvidersModalOpen || this.providerTestModalOpen || this.deviceModalOpen ||
        this.codeNoteModalOpen || this.ruleModalOpen);
    },

    /* ============ 设备指纹 ============ */
    deviceBadgeLabel(l) {
      if (!l) return "—";
      const d = l.device;
      if (d) return d.note || d.auto_name || d.short_code || "—";
      if (l.fingerprint) return `${String(l.fingerprint).slice(0, 8)}…`;
      return "—";
    },

    deviceTitle(l) {
      if (!l) return "";
      const d = l.device;
      if (d) {
        return `${d.note || d.auto_name || d.short_code} · ${d.short_code}${d.device_summary ? ` · ${d.device_summary}` : ""}`;
      }
      return l.fingerprint || "";
    },

    filterByLogDevice() {
      if (!this.logDetail || !this.logDetail.device) return;
      const d = this.logDetail.device;
      this.logDevice = d.short_code || String(d.id);
      this.logsPage = 1;
      this.closeLogDetail();
      this.tab = "logs";
      this.loadLogs();
    },

    openDeviceLogs(d) {
      if (!d) return;
      this.logDevice = d.short_code || String(d.id);
      this.logsPage = 1;
      this.tab = "logs";
      this.closeDeviceDetail();
      this.openLogsTab();
    },

    /* ============ 设备画像 ============ */
    renderAiProfile(md) {
      // marked + DOMPurify 渲染；库未加载（如内网无 CDN）时返回空串，UI 回退纯文本
      const text = (md || "").trim();
      if (!text) return "";
      try {
        if (window.marked && window.DOMPurify) {
          return window.DOMPurify.sanitize(window.marked.parse(text, { gfm: true, breaks: true }));
        }
      } catch { /* 降级纯文本 */ }
      return "";
    },

    identityLabel(identity) {
      if (!identity) return "";
      const parts = [];
      const type = identity.device_type || "";
      if (type && type !== "未知") parts.push(type.split("（")[0]);
      const brand = identity.brand || "";
      if (brand && brand !== "未知" && !type.includes(brand)) parts.push(brand);
      const model = identity.model || "";
      if (model) parts.push(model);
      return parts.join(" · ");
    },

    async openDeviceDetail(d) {
      if (!d || d.id == null) return;
      this.deviceDetail = null;
      this.deviceDetailError = "";
      this.aiProfileError = "";
      this.aiProfileHtml = "";
      this.aiProfileGenerating = false;
      this.deviceDetailLoading = true;
      this.deviceDetailOpen = true;
      try {
        const det = await this.api(`/api/admin/devices/${d.id}`);
        this.deviceDetail = det;
        this.aiProfileHtml = this.renderAiProfile(det.ai_profile);
      } catch (e) {
        this.deviceDetailError = e.message || "加载设备画像失败";
        this.toast(this.deviceDetailError, "error");
      } finally {
        this.deviceDetailLoading = false;
      }
    },

    async generateAiProfile() {
      const det = this.deviceDetail;
      if (!det || !det.device || this.aiProfileGenerating) return;
      this.aiProfileGenerating = true;
      this.aiProfileError = "";
      try {
        const data = await this.api(`/api/admin/devices/${det.device.id}/ai-profile`, { method: "POST" });
        this.deviceDetail = {
          ...det,
          ai_profile: data.ai_profile || "",
          ai_profile_at: data.ai_profile_at || null,
          ai_profile_model: data.ai_profile_model || "",
          ai_profile_model_name: data.ai_profile_model_name || "",
          device: { ...det.device, has_ai_profile: true, ai_profile_at: data.ai_profile_at || null },
        };
        this.aiProfileHtml = this.renderAiProfile(data.ai_profile);
        this.toast("AI 用户画像已生成并保存", "success");
      } catch (e) {
        this.aiProfileError = e.message || "生成失败";
      } finally {
        this.aiProfileGenerating = false;
      }
    },

    closeDeviceDetail() {
      this.deviceDetailOpen = false;
      this.deviceDetail = null;
      this.deviceDetailError = "";
      this.aiProfileHtml = "";
      this.aiProfileError = "";
    },

    openDeviceDetailFromLog() {
      if (!this.logDetail || !this.logDetail.device) return;
      const d = this.logDetail.device;
      this.closeLogDetail();
      this.openDeviceDetail(d);
    },

    async openLogFromDevice(logId) {
      if (logId == null) return;
      this.closeDeviceDetail();
      await this.openLogDetail(logId);
    },

    openDeviceEditorFromDetail() {
      if (!this.deviceDetail || !this.deviceDetail.device) return;
      const d = this.deviceDetail.device;
      this.closeDeviceDetail();
      this.openDeviceEditor(d);
    },

    async copyDeviceProfileText() {
      const det = this.deviceDetail;
      if (!det || !det.device) return;
      const d = det.device;
      const st = det.stats || {};
      const lines = [
        `设备画像：${d.note || d.auto_name || d.short_code}（${d.short_code}）`,
        `指纹：${d.fingerprint || "—"}`,
        `首次出现：${this.fmtTime(d.first_seen_at)}`,
        `末次活跃：${this.fmtTime(d.last_seen_at)} · 上报 ${d.seen_count ?? "—"} 次 · 活跃 ${st.active_days ?? "—"} 天`,
        `请求：${st.total_logs ?? "—"} 次（成功 ${st.success ?? 0} / 停止 ${st.cancelled ?? 0} / 异常 ${st.error ?? 0}）`,
        "",
        ...((det.profile || []).map((p) => `${p.label}：${p.value}`)),
        "",
        `关联使用码（${(det.codes || []).length}）：${(det.codes || []).map((c) => `${c.code}×${c.count}`).join("、") || "—"}`,
        `IP（${(det.ips || []).length}）：${(det.ips || []).map((x) => `${x.ip}×${x.count}`).join("、") || "—"}`,
        `常用工具：${(det.tools || []).map((t) => `${t.tool_name || t.tool_id}×${t.count}`).join("、") || "—"}`,
        `常用模型：${(det.models || []).map((m) => `${m.model_name || m.model}×${m.count}`).join("、") || "—"}`,
      ];
      if ((det.signals || []).length) {
        lines.push("", "风险提示（仅供参考）：", ...det.signals.map((s) => `· ${s}`));
      }
      if (det.ai_profile) {
        lines.push(
          "",
          `AI 用户画像（${this.fmtTime(det.ai_profile_at)} · ${det.ai_profile_model_name || det.ai_profile_model || "Chores 模型"}）：`,
          det.ai_profile,
        );
      }
      await this.copyText(lines.join("\n"));
    },

    async loadDevices() {
      this.devicesLoading = true;
      this.devicesError = "";
      try {
        const params = new URLSearchParams({
          page: String(this.devicesPage),
          page_size: String(this.devicesPageSize),
        });
        if ((this.deviceQuery || "").trim()) params.set("q", this.deviceQuery.trim());
        const data = await this.api(`/api/admin/devices?${params}`);
        this.devices = data.items || [];
        this.devicesTotal = data.total || 0;
        const maxPage = Math.max(1, Math.ceil(this.devicesTotal / this.devicesPageSize));
        if (this.devicesPage > maxPage) {
          this.devicesPage = maxPage;
          return this.loadDevices();
        }
      } catch (e) {
        this.devicesError = e.message || "加载设备失败";
        this.toast(this.devicesError, "error");
      } finally {
        this.devicesLoading = false;
      }
    },

    openDeviceEditor(d) {
      if (!d) return;
      this.deviceForm = {
        id: d.id,
        short_code: d.short_code || "",
        auto_name: d.auto_name || "",
        note: d.note || "",
        color: d.color || "",
      };
      this.savingDevice = false;
      this.deviceModalOpen = true;
    },

    get devicePreviewColor() {
      const c = (this.deviceForm.color || "").trim();
      if (/^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.test(c)) return c;
      return "";
    },

    async saveDeviceEditor() {
      const f = this.deviceForm;
      if (!f.id) return;
      const color = (f.color || "").trim();
      if (color && !/^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.test(color)) {
        this.toast("颜色格式不合法，请点选色板或输入 #rrggbb", "error");
        return;
      }
      this.savingDevice = true;
      try {
        const updated = await this.api(`/api/admin/devices/${f.id}`, {
          method: "PATCH",
          body: JSON.stringify({ note: (f.note || "").trim(), color }),
        });
        const target = this.devices.find((x) => x.id === f.id);
        if (target) Object.assign(target, updated);
        // 日志列表与详情中同设备的徽章同步刷新
        for (const l of this.logs) {
          if (l.device && l.device.id === f.id) Object.assign(l.device, updated);
        }
        if (this.logDetail && this.logDetail.device && this.logDetail.device.id === f.id) {
          Object.assign(this.logDetail.device, updated);
        }
        if (this.deviceDetail && this.deviceDetail.device && this.deviceDetail.device.id === f.id) {
          Object.assign(this.deviceDetail.device, updated);
        }
        this.deviceModalOpen = false;
        this.toast("设备已更新");
      } catch (e) {
        this.toast(e.message || "更新失败", "error");
      } finally {
        this.savingDevice = false;
      }
    },

    async copyLogSummaryText() {
      const l = this.logDetail;
      if (!l) return;
      const text = [
        `日志 #${l.id}`,
        `时间：${this.fmtTime(l.created_at)}`,
        `使用码：${l.code}`,
        `工具：${l.tool_name || "—"}（ID ${l.tool_id || "—"}）`,
        `模型：${l.model_name || l.model || "—"}`,
        `Provider：${l.provider_name ? `${l.provider_name} (${l.provider_id})` : (l.provider_id || "—")}  尝试 ${l.fallback_attempts ?? "—"} 次`,
        `状态：${this.logStatusLabel(l.status)}`,
        `耗时：${this.fmtDuration(l.duration_ms)}`,
        `Tokens：输入 ${l.prompt_tokens ?? "—"} / 输出 ${l.completion_tokens ?? "—"} / 合计 ${l.total_tokens ?? "—"}${l.tokens_estimated ? "（估算值）" : ""}`,
        l.cached_tokens != null
          ? `缓存命中：${l.cached_tokens} Tokens（占输入 ${l.prompt_tokens ? ((l.cached_tokens / l.prompt_tokens) * 100).toFixed(1) + "%" : "—"}）`
          : "缓存命中：未上报",
        `扣费：${this.fmtUnits(l.units)}`,
        `IP：${l.ip || "—"}`,
        `UA：${l.user_agent || "—"}`,
        `设备：${l.device ? `${l.device.note || l.device.auto_name || l.device.short_code}（${l.device.short_code}）` : "—"}`,
        `请求 ID：${l.request_id || "—"}`,
        l.error_message ? `错误信息：${l.error_message}` : "",
      ]
        .filter(Boolean)
        .join("\n");
      await this.copyText(text);
    },

    async purgeLogs() {
      const input = Number(this.purgeDays);
      const useConfig = this.purgeDays === null || this.purgeDays === "" || !Number.isFinite(input);
      const days = Math.max(0, Math.floor(useConfig ? Number(this.configForm.log_retention_days) || 0 : input));
      if (days <= 0) {
        this.toast("保留天数为 0 表示永久保留，不会删除任何日志", "error");
        return;
      }
      // 不可恢复的操作不能让人盲猜「会删多少」：先按同一条时间上界问一次条数。
      // 拿不到就只少一句提示，不阻塞清理本身
      let countText = "";
      try {
        const cutoff = new Date(Date.now() - days * 86400000).toISOString();
        const summary = await this.api(`/api/admin/logs/summary?end=${encodeURIComponent(cutoff)}`);
        const total = Number(summary && summary.total);
        if (Number.isFinite(total)) countText = `（约 ${this.fmtNum(total)} 条）`;
      } catch { /* 忽略：条数只是提示 */ }
      const ok = await this.askConfirm({
        title: "永久清理使用日志？",
        message: `将永久删除 ${days} 天之前的全部使用日志${countText}（含原始输入/输出），此操作不可恢复。`,
        confirmText: "立即清理",
        danger: true,
      });
      if (!ok) return;
      this.purging = true;
      try {
        const data = await this.api("/api/admin/logs/purge", {
          method: "POST",
          body: JSON.stringify({ days }),
        });
        this.toast(`已清理 ${data.deleted} 条日志`);
        await Promise.all([this.loadLogs(), this.loadStats()]);
      } catch (e) {
        this.toast(e.message || "清理失败", "error");
      } finally {
        this.purging = false;
      }
    },

    async loadConfig() {
      try {
        const data = await this.api("/api/admin/config");
        const cfg = data.config || {};
        // 能力位：老数据只有 chores_only 时按老语义回填（与后端 parse_capabilities 一致）
        // Agent 不参与回填：缺键一律按未勾选，只能由管理员显式开启
        const capsOf = (m) => {
          const hasCaps = m.user_usable != null || m.ocr_usable != null || m.chores_usable != null || m.agent_usable != null;
          if (hasCaps) {
            return {
              user_usable: m.user_usable !== false,
              ocr_usable: !!m.ocr_usable,
              chores_usable: m.chores_usable !== false,
              agent_usable: !!m.agent_usable,
            };
          }
          return {
            user_usable: !m.chores_only,
            ocr_usable: false,
            chores_usable: true,
            agent_usable: false,
          };
        };
        this.configForm = {
          default_model: cfg.default_model || "",
          models: Array.isArray(cfg.models)
            ? cfg.models.map((m) => ({
                id: m.id || "",
                name: m.name && m.name !== m.id ? m.name : "",
                description: m.description || "",
                aa_index: m.aa_index ?? null,
                reasoning_effort: m.reasoning_effort || null,
                extra_body: m.extra_body || null,
                visual_paper_concurrency: m.visual_paper_concurrency ?? null,
                ...capsOf(m),
                enabled: m.enabled !== false,
                is_free: !!m.is_free,
                free_no_code: !!m.is_free && !!m.free_no_code,
                agent_free: !!m.is_free && !!m.agent_free,
                free_limits: {
                  minute: Number(m.free_limits && m.free_limits.minute) || 0,
                  hour: Number(m.free_limits && m.free_limits.hour) || 0,
                  day: Number(m.free_limits && m.free_limits.day) || 0,
                  week: Number(m.free_limits && m.free_limits.week) || 0,
                  month: Number(m.free_limits && m.free_limits.month) || 0,
                },
                agent_free_limits: {
                  minute: Number(m.agent_free_limits && m.agent_free_limits.minute) || 0,
                  hour: Number(m.agent_free_limits && m.agent_free_limits.hour) || 0,
                  day: Number(m.agent_free_limits && m.agent_free_limits.day) || 0,
                  week: Number(m.agent_free_limits && m.agent_free_limits.week) || 0,
                  month: Number(m.agent_free_limits && m.agent_free_limits.month) || 0,
                },
              }))
            : [],
          chores_model: cfg.chores_model || "",
          ocr_model: cfg.ocr_model || "",
          ocr_max_tokens: Number(cfg.ocr_max_tokens) || 8192,
          max_tokens: Number(cfg.max_tokens) || 4096,
          visual_paper_concurrency: Number(cfg.visual_paper_concurrency ?? 3),
          timeout: Number(cfg.timeout) || 120,
          first_token_timeout: Number(cfg.first_token_timeout) || 30,
          max_visible_models: Number(cfg.max_visible_models) || 0,
          log_payload: /^(1|true|yes|on)$/i.test(String(cfg.log_payload ?? "")),
          log_retention_days: Number(cfg.log_retention_days) || 0,
          mirror_enabled: /^(1|true|yes|on)$/i.test(String(cfg.mirror_enabled ?? "")),
          mirror_banner_enabled: String(cfg.mirror_banner_enabled ?? "").trim() === "" ? true : /^(1|true|yes|on)$/i.test(String(cfg.mirror_banner_enabled ?? "")),
          // Jev 决策模型：Key 以脱敏形式回显（含 ****），保存时原样送回、后端跳过不覆盖
          jev_enabled: /^(1|true|yes|on)$/i.test(String(cfg.jev_enabled ?? "")),
          jev_base_url: String(cfg.jev_base_url ?? ""),
          jev_api_key: String(cfg.jev_api_key ?? ""),
          jev_model: String(cfg.jev_model ?? "") || "jev-latest",
          jev_timeout: Math.max(2, Math.min(30, Math.floor(Number(cfg.jev_timeout) || 4))),
          // 老库没有这个键：解析端按「开」兜底，这里保持一致（不能因为缺键就显示成关）
          jev_tool_search_enabled: String(cfg.jev_tool_search_enabled ?? "").trim() === ""
            ? true
            : /^(1|true|yes|on)$/i.test(String(cfg.jev_tool_search_enabled)),
          // 固定补齐两个输入框，避免数组短于 2 时 x-model 写到越界下标
          mirror_origins: (() => {
            const list = Array.isArray(cfg.mirror_origins) ? cfg.mirror_origins.map(String) : [];
            return [list[0] || "", list[1] || ""];
          })(),
          tool_reasoning_rules: Array.isArray(cfg.tool_reasoning_rules)
            ? cfg.tool_reasoning_rules.map((r) => ({
                id: r.id || "",
                tool_ids: Array.isArray(r.tool_ids) ? r.tool_ids.map(String) : [],
                reasoning_effort: r.reasoning_effort || "high",
                on_unsupported: r.on_unsupported === "fail" ? "fail" : "fallback",
              }))
            : [],
        };
        // 工具注册表（静态，仅首次拉取）
        if (!this.adminToolsLoaded) {
          try {
            const toolsData = await this.api("/api/admin/tools");
            this.adminToolGroups = Array.isArray(toolsData.groups) ? toolsData.groups : [];
            this.adminToolsLoaded = true;
          } catch {}
        }
        this.payloadRecording = this.configForm.log_payload;
        this.mirror = data.mirror && typeof data.mirror === "object" ? data.mirror : null;
        // 多 Provider 聚合
        this.providers = Array.isArray(data.providers) ? data.providers : [];
        this.modelProviderMap = data.model_provider_map && typeof data.model_provider_map === 'object' ? data.model_provider_map : {};
        this.modelProviderDetails = data.model_provider_details && typeof data.model_provider_details === 'object' ? data.model_provider_details : {};
        // 兼容旧接口：若没有 providers 则尝试从 /model-providers 拉取
        if (!this.providers.length || !Object.keys(this.modelProviderMap).length) {
          try {
            const mp = await this.api("/api/admin/model-providers");
            if (!this.providers.length && Array.isArray(mp.providers)) this.providers = mp.providers;
            if (!Object.keys(this.modelProviderMap).length && mp.map) this.modelProviderMap = mp.map;
            if (!Object.keys(this.modelProviderDetails).length && mp.details) this.modelProviderDetails = mp.details;
          } catch {}
        }
        // 若 details 缺失则从 map 构造默认（provider_model_id 回退为逻辑 id）
        if (!Object.keys(this.modelProviderDetails).length && Object.keys(this.modelProviderMap).length) {
          for (const mid in this.modelProviderMap) {
            this.modelProviderDetails[mid] = (this.modelProviderMap[mid] || []).map(pid => ({ provider_id: pid, provider_model_id: mid, priority: 0 }));
          }
        }
        this.snapshotConfig();
      } catch (e) {
        this.toast(e.message || "加载配置失败", "error");
      }
    },

    /* ============ 模型管理 ============ */
    /* 打击级别说明标签：填 AA 智能指数即时映射，悬停看区间与含义 */
    aaLevelLabel(aa) {
      const lv = aaLevelOf(aa);
      return lv ? lv.name : "未评级";
    },
    aaLevelStyle(aa) {
      const lv = aaLevelOf(aa);
      return lv ? `color:${lv.color};border-color:${lv.color}66;background:${lv.color}1a` : "";
    },
    aaLevelTip(aa) {
      const lv = aaLevelOf(aa);
      const n = Number(aa);
      if (!lv) {
        if (aa == null || aa === "") return "未评级：留空不显示打击级别，用户端不显示任何评级角标";
        return `AA 智能指数 ${n}（低于 5 分）：暂无对应打击级别，用户端不显示评级`;
      }
      return `AA 智能指数 ${n}（${aaRangeText(lv)}）→ ${lv.name}${lv.alias ? `（${lv.alias}）` : ""}：${lv.gist}`;
    },
    thinkingLabel(m) {
      const val = (m.reasoning_effort || "").trim();
      return val || "default";
    },

    openAddModel() {
      this.modelModalIndex = null;
      this.modelForm = {
        id: "", name: "", description: "", aa_index: null, reasoning_effort: "", extra_body: "",
        concurrency_mode: "default", visual_paper_concurrency: this.configForm.visual_paper_concurrency,
        user_usable: true, ocr_usable: false, chores_usable: true, agent_usable: false, enabled: true,
        is_free: false, free_no_code: false, agent_free: false,
        free_limits: { minute: 0, hour: 0, day: 0, week: 0, month: 0 },
        agent_free_limits: { minute: 0, hour: 0, day: 0, week: 0, month: 0 },
      };
      this.freeLimitsOpen = false;
      this.agentFreeLimitsOpen = false;
      this.modelModalOpen = true;
    },

    openEditModel(i) {
      const m = this.configForm.models[i];
      if (!m) return;
      this.modelModalIndex = i;
      this.modelForm = {
        id: m.id,
        name: m.name || "",
        concurrency_mode: m.visual_paper_concurrency == null ? "default" : "custom",
        visual_paper_concurrency: m.visual_paper_concurrency ?? this.configForm.visual_paper_concurrency,
        description: m.description || "",
        aa_index: m.aa_index ?? null,
        reasoning_effort: m.reasoning_effort || "",
        extra_body: m.extra_body ? JSON.stringify(m.extra_body, null, 2) : "",
        user_usable: m.user_usable !== false,
        ocr_usable: !!m.ocr_usable,
        chores_usable: m.chores_usable !== false,
        agent_usable: !!m.agent_usable,
        enabled: m.enabled !== false,
        is_free: !!m.is_free,
        free_no_code: !!m.is_free && !!m.free_no_code,
        agent_free: !!m.is_free && !!m.agent_free,
        agent_free_limits: {
          minute: Number(m.agent_free_limits && m.agent_free_limits.minute) || 0,
          hour: Number(m.agent_free_limits && m.agent_free_limits.hour) || 0,
          day: Number(m.agent_free_limits && m.agent_free_limits.day) || 0,
          week: Number(m.agent_free_limits && m.agent_free_limits.week) || 0,
          month: Number(m.agent_free_limits && m.agent_free_limits.month) || 0,
        },
        free_limits: {
          minute: Number(m.free_limits && m.free_limits.minute) || 0,
          hour: Number(m.free_limits && m.free_limits.hour) || 0,
          day: Number(m.free_limits && m.free_limits.day) || 0,
          week: Number(m.free_limits && m.free_limits.week) || 0,
          month: Number(m.free_limits && m.free_limits.month) || 0,
        },
      };
      this.freeLimitsOpen = false;
      this.agentFreeLimitsOpen = false;
      this.modelModalOpen = true;
    },

    /* 防滥用限额：-1/0/空 视为不限制，其余取非负整数 */
    normalizeFreeLimit(value) {
      const n = Math.floor(Number(value));
      if (!Number.isFinite(n) || n <= 0) return 0;
      return Math.min(n, 1000000);
    },

    /* 折叠头摘要：把已配置的限额列成一句话，未配置则提示当前不限制 */
    freeLimitsSummary() {
      return this.freeLimitsSummaryOf("free_limits", "次");
    },

    agentFreeLimitsSummary() {
      return this.freeLimitsSummaryOf("agent_free_limits", "轮");
    },

    freeLimitsSummaryOf(key, unit) {
      const limits = (this.modelForm && this.modelForm[key]) || {};
      const parts = this.freeLimitKeys
        .map((item) => {
          const n = this.normalizeFreeLimit(limits[item.key]);
          return n > 0 ? `${item.label} ${n} ${unit}` : "";
        })
        .filter(Boolean);
      return parts.length ? `当前限制：${parts.join(" · ")}` : "当前不限制";
    },

    async saveModelModal() {
      const id = (this.modelForm.id || "").trim();
      if (!id) {
        this.toast("模型 ID 不能为空", "error");
        return;
      }
      const dupIndex = this.configForm.models.findIndex((m) => m.id === id);
      if (dupIndex !== -1 && dupIndex !== this.modelModalIndex) {
        this.toast("该模型 ID 已在列表中", "error");
        return;
      }
      let extraBody = null;
      if (this.modelForm.extra_body && this.modelForm.extra_body.trim()) {
        try {
          const parsed = JSON.parse(this.modelForm.extra_body.trim());
          if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
            this.toast("自定义请求体 (Extra Body) 必须是 JSON 对象，如 {\"key\": \"value\"}", "error");
            return;
          }
          extraBody = parsed;
        } catch (err) {
          this.toast("自定义请求体 (Extra Body) 不是合法的 JSON 格式", "error");
          return;
        }
      }
      // 空串/未填都归一为 null（未评级）；其余校验 0-100，避免 x-model.number 空值变成 ""
      const aaRaw = this.modelForm.aa_index;
      const aaIndex = aaRaw === "" || aaRaw == null ? null : Number(aaRaw);
      if (aaIndex != null && (!Number.isFinite(aaIndex) || aaIndex < 0 || aaIndex > 100)) {
        this.toast("AA 智能指数需为 0 到 100 之间的数字，留空则为未评级", "error");
        return;
      }
      this.modelForm.aa_index = aaIndex;
      const enabled = this.modelForm.enabled !== false;
      // 四项用途：未禁用的模型至少要勾一项，否则它在任何入口都到不了
      const userUsable = !!this.modelForm.user_usable;
      const ocrUsable = !!this.modelForm.ocr_usable;
      const choresUsable = !!this.modelForm.chores_usable;
      const agentUsable = !!this.modelForm.agent_usable;
      if (enabled && !userUsable && !ocrUsable && !choresUsable && !agentUsable) {
        this.toast("请至少勾选一项用途（用户可用 / 用于 OCR / 用于 Chores / Agent），或把该模型禁用", "error");
        return;
      }
      const isFree = !!this.modelForm.is_free;
      // 无码可用 / Agent 免费都是免费模型的子开关；限额未填/0/-1 一律归零（= 不限制）
      const freeNoCode = isFree && !!this.modelForm.free_no_code;
      const agentFree = isFree && !!this.modelForm.agent_free;
      const rawLimits = this.modelForm.free_limits || {};
      const freeLimits = {};
      for (const item of this.freeLimitKeys) {
        freeLimits[item.key] = this.normalizeFreeLimit(rawLimits[item.key]);
      }
      const rawAgentLimits = this.modelForm.agent_free_limits || {};
      const agentFreeLimits = {};
      for (const item of this.freeLimitKeys) {
        agentFreeLimits[item.key] = this.normalizeFreeLimit(rawAgentLimits[item.key]);
      }
      const editingOldId = this.modelModalIndex !== null ? this.configForm.models[this.modelModalIndex].id : null;
      const targetId = id;
      if (!userUsable && targetId && this.configForm.default_model === targetId) {
        this.validationError("默认模型必须勾选「用户可用」，请先切换默认模型", "模型管理");
        return;
      }
      if (!enabled && targetId && this.configForm.default_model === targetId) {
        this.toast("默认模型不可直接禁用，请先切换默认模型", "error");
        return;
      }
      if (!enabled && targetId && this.configForm.chores_model === targetId) {
        this.toast("该模型正被用作 Chores 模型，请先切换 Chores 模型再禁用", "error");
        return;
      }
      if (!enabled && targetId && this.configForm.ocr_model === targetId) {
        this.toast("该模型正被用作 OCR 模型，请先切换 OCR 模型再禁用", "error");
        return;
      }
      if (!choresUsable && targetId && this.configForm.chores_model === targetId) {
        this.toast("该模型正被用作 Chores 模型，请先切换 Chores 模型，或为它勾上「用于 Chores」", "error");
        return;
      }
      if (!ocrUsable && targetId && this.configForm.ocr_model === targetId) {
        this.toast("该模型正被用作 OCR 模型，请先切换 OCR 模型，或为它勾上「用于 OCR」", "error");
        return;
      }
      const effort = (this.modelForm.reasoning_effort || "").trim() || null;
      const concurrency = this.modelForm.concurrency_mode === "custom" ? Number(this.modelForm.visual_paper_concurrency) : null;
      if (concurrency !== null && !Number.isInteger(concurrency)) {
        this.toast("试卷并发需为整数，0 或负数表示不限并发", "error");
        return;
      }
      const entry = {
        id,
        name: (this.modelForm.name || "").trim(),
        description: (this.modelForm.description || "").trim(),
        aa_index: this.modelForm.aa_index,
        reasoning_effort: effort,
        extra_body: extraBody,
        visual_paper_concurrency: concurrency,
        user_usable: userUsable,
        ocr_usable: ocrUsable,
        chores_usable: choresUsable,
        agent_usable: agentUsable,
        enabled,
        is_free: isFree,
        free_no_code: freeNoCode,
        agent_free: agentFree,
        free_limits: freeLimits,
        agent_free_limits: agentFreeLimits,
      };
      const oldId =
        this.modelModalIndex !== null ? this.configForm.models[this.modelModalIndex].id : null;
      if (this.modelModalIndex === null) {
        this.configForm.models.push(entry);
      } else {
        this.configForm.models.splice(this.modelModalIndex, 1, entry);
        if (oldId && this.configForm.default_model === oldId) {
          this.configForm.default_model = id;
        }
        if (oldId && this.configForm.chores_model === oldId) {
          this.configForm.chores_model = id;
        }
        if (oldId && this.configForm.ocr_model === oldId) {
          this.configForm.ocr_model = id;
        }
      }
      if (!this.configForm.default_model && userUsable && enabled) this.configForm.default_model = id;
      this.modelModalOpen = false;
      // 只写草稿：统一走顶栏唯一的「保存设置」落盘，不再偷偷自动保存
    },

    async removeModel(i) {
      const m = this.configForm.models[i];
      if (!m) return;
      const ok = await this.askConfirm({
        title: "移除模型？",
        message: `确定从列表移除模型「${m.name || m.id}」？`,
        confirmText: "移除",
        danger: true,
      });
      if (!ok) return;
      this.configForm.models.splice(i, 1);
      if (this.configForm.default_model === m.id) {
        const next = this.configForm.models.find(x => x.user_usable !== false && x.enabled !== false) || this.configForm.models[0];
        this.configForm.default_model = next?.id || "";
      }
      if (this.configForm.chores_model === m.id) {
        this.configForm.chores_model = "";
      }
      if (this.configForm.ocr_model === m.id) {
        this.configForm.ocr_model = "";
      }
    },

    moveModel(i, dir) {
      const j = i + dir;
      if (j < 0 || j >= this.configForm.models.length) return;
      const arr = this.configForm.models;
      [arr[i], arr[j]] = [arr[j], arr[i]];
    },

    /* ============ 工具推理规则 ============ */
    toolName(tid) {
      const id = String(tid);
      for (const g of this.adminToolGroups) {
        const t = (g.tools || []).find((x) => x.id === id);
        if (t) return t.name;
      }
      return `工具 ${id}`;
    },
    ruleEffortLabel(mode) {
      const opt = this.ruleEffortModes.find((o) => o.id === mode);
      return opt ? opt.label : mode;
    },
    groupAllSelected(g) {
      return (g.tools || []).length > 0 && (g.tools || []).every((t) => this.ruleForm.tool_ids.includes(t.id));
    },
    toggleGroup(g) {
      const ids = (g.tools || []).map((t) => t.id);
      if (this.groupAllSelected(g)) {
        this.ruleForm.tool_ids = this.ruleForm.tool_ids.filter((id) => !ids.includes(id));
      } else {
        this.ruleForm.tool_ids = [...new Set([...this.ruleForm.tool_ids, ...ids])];
      }
    },
    openAddRule() {
      this.ruleModalIndex = null;
      this.ruleForm = { id: "", tool_ids: [], reasoning_effort: "high", on_unsupported: "fallback" };
      this.ruleEffortMenuOpen = false;
      this.ruleModalOpen = true;
    },
    openEditRule(i) {
      const r = this.configForm.tool_reasoning_rules[i];
      if (!r) return;
      this.ruleModalIndex = i;
      this.ruleForm = {
        id: r.id || "",
        tool_ids: [...r.tool_ids],
        reasoning_effort: r.reasoning_effort || "high",
        on_unsupported: r.on_unsupported === "fail" ? "fail" : "fallback",
      };
      this.ruleEffortMenuOpen = false;
      this.ruleModalOpen = true;
    },
    async saveRuleModal() {
      if (!this.ruleForm.tool_ids.length) {
        this.toast("请至少选择一个适用工具", "error");
        return;
      }
      const entry = {
        // 新规则前端即生成 ID（表格 key 用），后端会原样保留
        id: this.ruleForm.id || "r_" + Math.random().toString(16).slice(2, 10) + Date.now().toString(16).slice(-4),
        tool_ids: [...this.ruleForm.tool_ids],
        reasoning_effort: this.ruleForm.reasoning_effort,
        on_unsupported: this.ruleForm.on_unsupported === "fail" ? "fail" : "fallback",
      };
      if (this.ruleModalIndex === null) {
        this.configForm.tool_reasoning_rules.push(entry);
      } else {
        this.configForm.tool_reasoning_rules.splice(this.ruleModalIndex, 1, entry);
      }
      this.ruleModalOpen = false;
      // 只写草稿：统一走顶栏唯一的「保存设置」落盘，不再偷偷自动保存
    },
    async removeRule(i) {
      const r = this.configForm.tool_reasoning_rules[i];
      if (!r) return;
      const names = r.tool_ids.map((t) => this.toolName(t)).join("、");
      const ok = await this.askConfirm({
        title: "删除推理规则？",
        message: `确定删除覆盖「${names}」的推理规则？删除后是草稿，还要点顶栏“保存设置”才落盘。`,
        confirmText: "删除",
        danger: true,
      });
      if (!ok) return;
      this.configForm.tool_reasoning_rules.splice(i, 1);
    },
    moveRule(i, dir) {
      const j = i + dir;
      if (j < 0 || j >= this.configForm.tool_reasoning_rules.length) return;
      const arr = this.configForm.tool_reasoning_rules;
      [arr[i], arr[j]] = [arr[j], arr[i]];
    },

    /* ============ 模型拖拽排序 ============ */
    startModelDrag(i, e) {
      this.dragIndex = i;
      this.dragOverIndex = null;
      this.dragOverBefore = false;
      if (e && e.dataTransfer) {
        e.dataTransfer.effectAllowed = "move";
        e.dataTransfer.setData("text/plain", String(i));
      }
    },

    endModelDrag() {
      this.dragIndex = null;
      this.dragOverIndex = null;
      this.dragOverBefore = false;
    },

    dragModelOver(i, e) {
      if (this.dragIndex === null || i === this.dragIndex) return;
      this.dragOverIndex = i;
      if (e && e.dataTransfer) e.dataTransfer.dropEffect = "move";
      const rect = e.currentTarget.getBoundingClientRect();
      this.dragOverBefore = e.clientY < rect.top + rect.height / 2;
    },

    dragLeaveModel() {
      if (this.dragIndex !== null) this.dragOverIndex = null;
    },

    dropModel() {
      const from = this.dragIndex;
      const to = this.dragOverIndex;
      if (from === null || to === null || from === to) {
        this.endModelDrag();
        return;
      }
      const arr = this.configForm.models;
      const [moved] = arr.splice(from, 1);
      const shifted = to > from ? to - 1 : to;
      const insertAt = this.dragOverBefore ? shifted : shifted + 1;
      arr.splice(insertAt, 0, moved);
      this.endModelDrag();
    },

    setDefaultModel(id) {
      const m = this.configForm.models.find(x => x.id === id);
      if (m && m.user_usable === false) {
        this.toast("未勾选「用户可用」的模型不可设为默认，请先勾上该项", "error");
        return;
      }
      if (m && m.enabled === false) {
        this.toast("已禁用模型不可设为默认，请先启用", "error");
        return;
      }
      this.configForm.default_model = id;
    },

    async toggleModelEnabled(i) {
      const m = this.configForm.models[i];
      if (!m) return;
      const nextEnabled = m.enabled === false;
      if (!nextEnabled) {
        if (this.configForm.default_model === m.id) {
          this.toast("默认模型不可直接禁用，请先切换默认模型", "error");
          return;
        }
        if (this.configForm.chores_model === m.id) {
          this.toast("该模型正被用作 Chores 模型，请先切换 Chores 模型再禁用", "error");
          return;
        }
      }
      // 只改草稿：统一走顶栏「保存设置」落盘；未保存前顶栏会提示有未保存修改
      m.enabled = nextEnabled;
    },

    /* 校验失败时把视线带到出问题的那一块：只弹 toast 的话，配置页这种长表单
       （模型表 / Provider 表 / 规则表都在滚动区里）用户不知道该往哪滚。
       按卡片标题定位，找不到卡片就只弹提示，不打断保存流程 */
    validationError(message, cardTitle) {
      this.toast(message, "error");
      if (!cardTitle) return;
      const card = [...document.querySelectorAll(".card")].find((c) => {
        const title = (c.querySelector(".card-title") || {}).textContent || "";
        return title.trim().startsWith(cardTitle);
      });
      if (card && typeof card.scrollIntoView === "function") {
        card.scrollIntoView({ block: "start", behavior: "smooth" });
      }
    },

    async saveConfig() {
      if (!this.configForm.models.length) {
        this.validationError("模型列表不能为空，请至少添加一个模型", "模型管理");
        return;
      }
      if (this.defaultModelMissing || !this.configForm.default_model) {
        this.validationError("请从模型列表中选择默认模型", "模型管理");
        return;
      }
      const defaultHit = this.configForm.models.find(m => m.id === this.configForm.default_model);
      if (defaultHit && defaultHit.user_usable === false) {
        this.validationError("默认模型必须勾选「用户可用」", "模型管理");
        return;
      }
      if (defaultHit && defaultHit.enabled === false) {
        this.validationError("默认模型已禁用，请先切换默认模型再保存", "模型管理");
        return;
      }
      for (const m of this.configForm.models) {
        if (m.enabled !== false && !m.user_usable && !m.ocr_usable && !m.chores_usable && !m.agent_usable) {
          this.validationError(`模型「${m.name || m.id}」没有勾选任何用途，请至少勾一项或把它禁用`, "模型管理");
          return;
        }
      }
      if (this.configForm.chores_model) {
        const cm = this.configForm.models.find(m => m.id === this.configForm.chores_model);
        if (!cm) {
          this.validationError("Chores 模型不存在于模型列表", "高级设置");
          return;
        }
        if (cm.enabled === false) {
          this.validationError("Chores 模型已禁用，请先切换 Chores 模型再保存", "高级设置");
          return;
        }
        if (!cm.chores_usable) {
          this.validationError("Chores 模型未勾选「用于 Chores」，请先切换或补上该项", "高级设置");
          return;
        }
      }
      if (this.configForm.ocr_model) {
        const om = this.configForm.models.find(m => m.id === this.configForm.ocr_model);
        if (!om) {
          this.validationError("OCR 模型不存在于模型列表", "高级设置");
          return;
        }
        if (om.enabled === false) {
          this.validationError("OCR 模型已禁用，请先切换 OCR 模型再保存", "高级设置");
          return;
        }
        if (!om.ocr_usable) {
          this.validationError("OCR 模型未勾选「用于 OCR」，请先切换或补上该项", "高级设置");
          return;
        }
      }
      for (const r of this.configForm.tool_reasoning_rules) {
        if (!r.tool_ids.length) {
          this.validationError("工具推理规则至少需要选择一个工具", "工具推理规则");
          return;
        }
      }
      // 线路镜像：开启就必须配够两条，否则前端无法确定自己的对端（后端也会拒）
      const mirrorOrigins = (this.configForm.mirror_origins || [])
        .map((s) => String(s || "").trim())
        .filter(Boolean);
      if (this.configForm.mirror_enabled && mirrorOrigins.length < 2) {
        this.toast("启用线路镜像需要填写两条线路地址", "error");
        return;
      }
      // Jev 判定：启用就必须配齐端点 + 模型名；Key 允许用已保存的（脱敏值含 **** 即视为已有）
      if (this.configForm.jev_enabled) {
        if (!String(this.configForm.jev_base_url || "").trim()) {
          this.toast("启用 Jev 需要填写端点地址", "error");
          return;
        }
        if (!String(this.configForm.jev_model || "").trim()) {
          this.toast("启用 Jev 需要填写模型名", "error");
          return;
        }
        const jevKey = String(this.configForm.jev_api_key || "");
        if (!jevKey.trim()) {
          this.toast("启用 Jev 需要填写 API Key", "error");
          return;
        }
      }
      const concurrency = Number(this.configForm.visual_paper_concurrency);
      if (!Number.isInteger(concurrency)) {
        this.toast("默认试卷并发需为整数，0 或负数表示不限并发", "error");
        return;
      }
      this.savingConfig = true;
      try {
        const body = {
          default_model: this.configForm.default_model,
          chores_model: this.configForm.chores_model || "",
          ocr_model: this.configForm.ocr_model || "",
          ocr_max_tokens: Math.max(256, Math.min(32768, Math.floor(Number(this.configForm.ocr_max_tokens) || 8192))),
          max_tokens: this.configForm.max_tokens,
          visual_paper_concurrency: Number(this.configForm.visual_paper_concurrency),
          timeout: this.configForm.timeout,
          first_token_timeout: this.configForm.first_token_timeout,
          max_visible_models: Math.max(0, Math.min(50, Math.floor(Number(this.configForm.max_visible_models) || 0))),
          log_payload: !!this.configForm.log_payload,
          log_retention_days: Math.max(0, Math.floor(Number(this.configForm.log_retention_days) || 0)),
          mirror_enabled: !!this.configForm.mirror_enabled,
          mirror_origins: (this.configForm.mirror_origins || [])
            .map((s) => String(s || "").trim())
            .filter(Boolean),
          mirror_banner_enabled: this.configForm.mirror_banner_enabled !== false,
          jev_enabled: !!this.configForm.jev_enabled,
          jev_base_url: String(this.configForm.jev_base_url || "").trim(),
          jev_model: String(this.configForm.jev_model || "").trim(),
          jev_timeout: Math.max(2, Math.min(30, Math.floor(Number(this.configForm.jev_timeout) || 4))),
          jev_tool_search_enabled: this.configForm.jev_tool_search_enabled !== false,
          tool_reasoning_rules: this.configForm.tool_reasoning_rules.map((r) => ({
            id: r.id || "",
            tool_ids: r.tool_ids.map(String),
            reasoning_effort: r.reasoning_effort,
            on_unsupported: r.on_unsupported === "fail" ? "fail" : "fallback",
          })),
          models: this.configForm.models.map((m) => ({
            id: m.id,
            name: m.name || "",
            description: m.description || "",
            aa_index: m.aa_index ?? null,
            reasoning_effort: m.reasoning_effort || null,
            extra_body: m.extra_body || null,
            visual_paper_concurrency: m.visual_paper_concurrency ?? null,
            user_usable: m.user_usable !== false,
            ocr_usable: !!m.ocr_usable,
            chores_usable: m.chores_usable !== false,
            agent_usable: !!m.agent_usable,
            enabled: m.enabled !== false,
            is_free: !!m.is_free,
            free_no_code: !!m.is_free && !!m.free_no_code,
            agent_free: !!m.is_free && !!m.agent_free,
            free_limits: {
              minute: this.normalizeFreeLimit(m.free_limits && m.free_limits.minute),
              hour: this.normalizeFreeLimit(m.free_limits && m.free_limits.hour),
              day: this.normalizeFreeLimit(m.free_limits && m.free_limits.day),
              week: this.normalizeFreeLimit(m.free_limits && m.free_limits.week),
              month: this.normalizeFreeLimit(m.free_limits && m.free_limits.month),
            },
            agent_free_limits: {
              minute: this.normalizeFreeLimit(m.agent_free_limits && m.agent_free_limits.minute),
              hour: this.normalizeFreeLimit(m.agent_free_limits && m.agent_free_limits.hour),
              day: this.normalizeFreeLimit(m.agent_free_limits && m.agent_free_limits.day),
              week: this.normalizeFreeLimit(m.agent_free_limits && m.agent_free_limits.week),
              month: this.normalizeFreeLimit(m.agent_free_limits && m.agent_free_limits.month),
            },
          })),
        };
        // Jev Key 脱敏值（含 ****）表示未修改：不发送，后端保持原密钥；清空则传空串清掉
        const jevKeyInput = String(this.configForm.jev_api_key || "");
        if (!jevKeyInput.includes("****")) body.jev_api_key = jevKeyInput;
        await this.api("/api/admin/config", {
          method: "PUT",
          body: JSON.stringify(body),
        });
        this.toast("配置已保存");
        await this.loadConfig();
        // 镜像地址/开关变了，已有的探活结果即过期，立即重测一次
        this.checkMirrorHealth({ silent: true });
      } catch (e) {
        this.toast(e.message || "保存失败", "error");
      } finally {
        this.savingConfig = false;
      }
    },

    /* ============ MinerU 文档解析 ============ */
    snapshotParse() {
      try {
        this.parseSnapshot = JSON.stringify({ config: this.parseConfig || {}, token: String(this.parseTokenInput || "") });
      } catch {
        this.parseSnapshot = "";
      }
    },
    /* parse 页顶栏「重置」：回到已保存状态。有草稿时先确认。 */
    async resetParseDraft() {
      if (!this.parseDirty || this.savingMineru) return;
      const ok = await this.askConfirm({
        title: "放弃未保存的修改？",
        message: "将丢弃文档解析页所有未保存的修改，恢复为最近一次已保存的配置。确定继续吗？",
        confirmText: "放弃修改",
        cancelText: "继续编辑",
        danger: true,
      });
      if (!ok) return;
      await this.loadMineru();
    },
    async loadMineru() {
      try {
        const data = await this.api("/api/admin/mineru");
        this.parseConfig = {
          mode: data.mode === "agent" ? "agent" : "precision",
          model: data.model === "vlm" ? "vlm" : "pipeline",
          has_token: !!data.has_token,
          token_masked: data.token_masked || "",
        };
        this.parseTokenInput = "";
        this.snapshotParse();
      } catch (e) {
        this.toast(e.message || "加载文档解析配置失败", "error");
      }
    },
    async testMineru() {
      if (this.testingMineru) return;
      this.testingMineru = true;
      try {
        const data = await this.api("/api/admin/mineru/test", { method: "POST" });
        this.toast(`Token 有效（${data.latency_ms ?? "?"}ms）`);
      } catch (e) {
        this.toast(e.message || "Token 测试失败", "error");
      } finally {
        this.testingMineru = false;
      }
    },
    async saveMineru() {
      if (this.savingMineru) return;
      const mode = this.parseConfig.mode === "agent" ? "agent" : "precision";
      const model = this.parseConfig.model === "vlm" ? "vlm" : "pipeline";
      // 精准模式前端拦截：无 token 且未填写 → 提示先填写并测试
      if (mode === "precision" && !this.parseConfig.has_token && !(this.parseTokenInput || "").trim()) {
        this.toast("精准解析 API 需要填写 MinerU Token，请填写并通过测试后再保存", "error");
        return;
      }
      this.savingMineru = true;
      try {
        const body = { mode, model };
        const tokenIn = (this.parseTokenInput || "").trim();
        if (tokenIn) body.token = tokenIn;
        const data = await this.api("/api/admin/mineru", { method: "PUT", body: JSON.stringify(body) });
        this.parseConfig = {
          mode: data.mode === "agent" ? "agent" : "precision",
          model: data.model === "vlm" ? "vlm" : "pipeline",
          has_token: !!data.has_token,
          token_masked: data.token_masked || "",
        };
        this.parseTokenInput = "";
        this.snapshotParse();
        this.toast("文档解析配置已保存");
      } catch (e) {
        this.toast(e.message || "保存失败", "error");
      } finally {
        this.savingMineru = false;
      }
    },

    /* ============ Agent 工作台 ============ */
    snapshotAgent() {
      try {
        this.agentSnapshot = JSON.stringify(this.agentForm || {});
      } catch {
        this.agentSnapshot = "";
      }
    },
    /* 表单 → 提交体。工具目录随测试连接一起提交；缺哪个由服务端再校验一次。 */
    agentPayload() {
      const ranges = {
        max_steps: [2, 100, "每轮最多步骤"],
        output_tokens: [2048, 131072, "单次输出 token 上限"],
        max_seconds: [60, 7200, "每轮最长秒数"],
        concurrency: [1, 8, "执行并发数"],
        context_budget: [8192, 2000000, "上下文压缩阈值"],
        keep_tail_steps: [1, 20, "压缩后保留步数"],
        provider_attempts: [1, 6, "同一 Provider 重试次数"],
        retry_wait_cap_seconds: [0, 600, "重试等待上限"],
        mcp_timeout: [5, 180, "单次请求超时"],
      };
      const numbers = {};
      // 预算不设范围：不同模型思考量差别很大，管理员自己定
      if (this.agentForm.max_tokens != null && this.agentForm.max_tokens !== "") {
        const budget = Number(this.agentForm.max_tokens);
        if (!Number.isInteger(budget)) throw new Error("每轮 token 预算必须是整数");
        numbers.max_tokens = budget;
      }
      for (const [key, [min, max, label]] of Object.entries(ranges)) {
        // 老配置可能没有新加的口径字段：不传就让后端保持原值，别用 NaN 拦下保存
        if (this.agentForm[key] == null || this.agentForm[key] === "") continue;
        const value = Number(this.agentForm[key]);
        if (!Number.isInteger(value) || value < min || value > max) {
          throw new Error(`${label}必须是 ${min}–${max} 之间的整数`);
        }
        numbers[key] = value;
      }
      return {
        ...numbers,
        enabled: !!this.agentForm.enabled,
        slides_enabled: !!this.agentForm.slides_enabled,
        mcp_enabled: !!this.agentForm.mcp_enabled,
        mcp_url: String(this.agentForm.mcp_url || "").trim(),
        mcp_token: String(this.agentForm.mcp_token || ""),
        clear_token: !!this.agentForm.clear_token,
        mcp_tools: Array.isArray(this.agentForm.mcp_tools) ? [...this.agentForm.mcp_tools] : [],
      };
    },
    async loadAgent() {
      try {
        const data = await this.api("/api/admin/agent");
        this.agentHasToken = !!data.has_token;
        this.agentForm = {
          enabled: data.enabled !== false,
          slides_enabled: !!data.slides_enabled,
          max_steps: data.max_steps ?? 24,
          max_tokens: data.max_tokens ?? 2000000,
          output_tokens: data.output_tokens ?? 16384,
          max_seconds: data.max_seconds ?? 1800,
          concurrency: data.concurrency ?? 2,
          context_budget: data.context_budget ?? 262144,
          keep_tail_steps: data.keep_tail_steps ?? 4,
          provider_attempts: data.provider_attempts ?? 3,
          retry_wait_cap_seconds: data.retry_wait_cap_seconds ?? 60,
          mcp_enabled: !!data.mcp_enabled,
          mcp_url: data.mcp_url || "",
          // 令牌只写不读：接口不回传明文，输入框永远从空开始
          mcp_token: "",
          clear_token: false,
          mcp_tools: Array.isArray(data.mcp_tools) ? [...data.mcp_tools] : [],
          mcp_timeout: data.mcp_timeout ?? 45,
        };
        // 已保存的目录直接标明提供/缺失；描述要再测一次连接才有，界面不展示。
        this.agentDiscovered = [];
        this.agentProvided = Array.isArray(data.mcp_provided) ? data.mcp_provided : [];
        this.agentMissing = Array.isArray(data.mcp_missing) ? data.mcp_missing : [];
        // 已保存的目录只能证明它对着保存时那个地址验证过。
        this.agentVerifiedUrl = this.agentForm.mcp_tools.length ? this.agentForm.mcp_url.trim() : "";
        this.snapshotAgent();
        this.agentLoaded = true;
      } catch (e) {
        this.agentLoaded = false;
        this.toast(e.message || "加载 Agent 配置失败", "error");
      }
    },
    /* agent 页顶栏「重置」：回到已保存状态。有草稿时先确认。 */
    async resetAgentDraft() {
      if (this.agentSaving) return;
      // 首次加载失败时"重置"就是重新拉取：否则用户只能刷新整页。
      if (!this.agentLoaded) {
        await this.loadAgent();
        return;
      }
      if (!this.agentDirty) return;
      const ok = await this.askConfirm({
        title: "放弃未保存的修改？",
        message: "将丢弃 Agent 工作台配置里所有未保存的修改，恢复为最近一次已保存的配置。确定继续吗？",
        confirmText: "放弃修改",
        cancelText: "继续编辑",
        danger: true,
      });
      if (!ok) return;
      await this.loadAgent();
    },
    async saveAgent() {
      if (this.agentSaving) return;
      if (!this.agentLoaded) {
        this.toast("配置尚未加载成功，请先重新加载再保存", "error");
        return;
      }
      let body;
      try {
        body = this.agentPayload();
      } catch (e) {
        this.toast(e.message, "error");
        return;
      }
      // 后端同样会拦，这里先给一句人话：开启搜索前四个工具必须都在
      if (body.mcp_enabled && (!body.mcp_url || !body.mcp_tools.length || (this.agentMissing || []).length)) {
        this.toast("请先测试连接，确认 AnySearch 的四个检索工具都在，再开启网页搜索", "error");
        return;
      }
      if (body.mcp_enabled && body.mcp_url !== this.agentVerifiedUrl) {
        this.toast("MCP 地址改过了，请重新测试连接后再保存", "error");
        return;
      }
      this.agentSaving = true;
      try {
        // 这里提交整份表单；接口是 PATCH 语义，少传字段不会再被重置成默认值。

        await this.api("/api/admin/agent", { method: "PATCH", body: JSON.stringify(body) });
        await this.loadAgent();
        this.toast("Agent 配置已保存");
      } catch (e) {
        this.toast(e.message || "保存失败", "error");
      } finally {
        this.agentSaving = false;
      }
    },
    async connectAgentMcp() {
      if (this.agentConnecting) return;
      let body;
      try {
        body = this.agentPayload();
      } catch (e) {
        this.toast(e.message, "error");
        return;
      }
      if (!body.mcp_url) {
        this.toast("请先填写 MCP 地址", "error");
        return;
      }
      this.agentConnecting = true;
      try {
        const data = await this.api("/api/admin/agent/connect", { method: "POST", body: JSON.stringify(body) });
        const tools = Array.isArray(data.tools) ? data.tools : [];
        this.agentDiscovered = tools.map((tool) => tool && tool.name).filter(Boolean);
        this.agentProvided = Array.isArray(data.provided) ? data.provided : [];
        this.agentMissing = Array.isArray(data.missing) ? data.missing : [];
        // 连接成功即视为"这个服务暴露了这些工具"，保存时按这份目录校验
        this.agentForm.mcp_tools = [...this.agentDiscovered];
        this.agentVerifiedUrl = body.mcp_url;
        const tail = this.agentMissing.length
          ? `；缺少 ${this.agentMissing.join("、")}，无法开启`
          : "；四个检索工具齐全，保存后生效";
        this.toast(`连接成功，发现 ${this.agentDiscovered.length} 个工具${tail}`);
      } catch (e) {
        this.toast(e.message || "MCP 连接失败", "error");
      } finally {
        this.agentConnecting = false;
      }
    },
    async testAgentSearch() {
      if (this.agentSearching) return;
      const query = String(this.agentTestQuery || "").trim();
      if (!query) {
        this.toast("请先填写试搜内容", "error");
        return;
      }
      let body;
      try {
        body = this.agentPayload();
      } catch (e) {
        this.toast(e.message, "error");
        return;
      }
      if (!body.mcp_url) {
        this.toast("请先填写 MCP 地址", "error");
        return;
      }
      this.agentSearching = true;
      try {
        const data = await this.api("/api/admin/agent/search", {
          method: "POST",
          body: JSON.stringify({ settings: body, query }),
        });
        // 展示的就是模型将看到的归一化结构，便于对照体积与字段
        this.agentSearchOutput = JSON.stringify(data, null, 2);
        this.toast("搜索成功；当前表单尚未保存");
      } catch (e) {
        this.toast(e.message || "搜索失败", "error");
      } finally {
        this.agentSearching = false;
      }
    },

    /* ============ Provider 聚合 ============ */
    /* Provider 增删只刷 Provider 部分，不碰 configForm 草稿：
       loadConfig 会整页重载并覆盖用户未保存的编辑，这里只同步 providers 列表。 */
    async reloadProvidersOnly() {
      try {
        const data = await this.api("/api/admin/config");
        this.providers = Array.isArray(data.providers) ? data.providers : [];
        if (data.model_provider_map && typeof data.model_provider_map === "object") {
          this.modelProviderMap = data.model_provider_map;
        }
        if (data.model_provider_details && typeof data.model_provider_details === "object") {
          this.modelProviderDetails = data.model_provider_details;
        }
      } catch {}
    },
    providerHasKey(id) {
      const p = this.providersById[id];
      return !!(p && p.has_api_key);
    },
    providerBoundCount(providerId) {
      let n = 0;
      for (const mid in this.modelProviderMap) {
        if ((this.modelProviderMap[mid] || []).includes(providerId)) n++;
      }
      return n;
    },
    openAddProvider() {
      this.providerForm = { id: "", name: "", base_url: "", api_key: "", enabled: true };
      this.providerModalOpen = true;
    },
    openEditProvider(p) {
      this.providerForm = { id: p.id, name: p.name || "", base_url: p.base_url || "", api_key: p.api_key || "", enabled: !!p.enabled };
      this.providerModalOpen = true;
    },
    async saveProviderModal() {
      const name = (this.providerForm.name || "").trim();
      if (!name) { this.toast("Provider 名称不能为空", "error"); return; }
      const baseUrl = (this.providerForm.base_url || "").trim();
      if (baseUrl && !/^https?:\/\//.test(baseUrl)) { this.toast("Base URL 必须以 http:// 或 https:// 开头", "error"); return; }
      this.savingProvider = true;
      try {
        if (this.providerForm.id) {
          const body = { name, base_url: baseUrl, enabled: !!this.providerForm.enabled };
          if (this.providerForm.api_key && !this.providerForm.api_key.includes("****")) body.api_key = this.providerForm.api_key;
          else if (!this.providerForm.api_key) body.api_key = "";
          // 若包含 **** 则不传 api_key，保持原密钥
          if (body.api_key === undefined || (typeof this.providerForm.api_key === 'string' && this.providerForm.api_key.includes("****"))) {
            delete body.api_key;
          }
          await this.api(`/api/admin/providers/${this.providerForm.id}`, { method: "PATCH", body: JSON.stringify(body) });
          this.toast("Provider 已更新");
        } else {
          await this.api("/api/admin/providers", { method: "POST", body: JSON.stringify({ name, base_url: baseUrl, api_key: (this.providerForm.api_key || "").trim(), enabled: !!this.providerForm.enabled }) });
          this.toast("Provider 已添加");
        }
        this.providerModalOpen = false;
        await this.reloadProvidersOnly();
      } catch (e) { this.toast(e.message || "保存失败", "error"); }
      finally { this.savingProvider = false; }
    },
    async removeProvider(p) {
      const ok = await this.askConfirm({
        title: "删除 Provider？",
        message: `确定删除 Provider「${p.name}」(${p.id})？该 Provider 在所有模型的绑定将被同步移除。`,
        confirmText: "删除",
        danger: true,
      });
      if (!ok) return;
      try {
        await this.api(`/api/admin/providers/${p.id}`, { method: "DELETE" });
        this.toast("已删除");
        await this.reloadProvidersOnly();
      } catch (e) { this.toast(e.message || "删除失败", "error"); }
    },
    async toggleProviderEnabled(p) {
      const next = !p.enabled;
      // 先乐观置位：这个开关是**即时生效**的（与同卡片里「模型改动是草稿」不同，
      // 页面上有文案说明）。失败必须翻回去——Alpine 只按 p.enabled 重渲染，
      // 不改回去的话复选框会停在服务端并未生效的状态上，刷新才发现回弹
      p.enabled = next;
      try {
        await this.api(`/api/admin/providers/${p.id}`, { method: "PATCH", body: JSON.stringify({ enabled: next }) });
        this.toast(next ? "已启用" : "已禁用");
      } catch (e) {
        p.enabled = !next;
        this.toast(e.message || "更新失败，开关已复原", "error");
      }
    },
    async resetProviderBreakers() {
      try {
        const data = await this.api("/api/admin/providers/reset-breakers", { method: "POST" });
        this.toast(`已清空 ${data.cleared || 0} 家的熔断状态`);
      } catch (e) { this.toast(e.message || "重置熔断失败", "error"); }
    },
    openTestProvider(p) {
      const pid = p.id;
      const bound = [];
      for (const mid in this.modelProviderDetails) {
        const arr = this.modelProviderDetails[mid] || [];
        const hit = arr.find(b => b.provider_id === pid);
        if (hit) {
          const m = this.configForm.models.find(x => x.id === mid);
          bound.push({ id: mid, name: m ? (m.name || m.id) : mid, provider_model_id: hit.provider_model_id || mid, provider_slugs: hit.provider_slugs || "" });
        }
      }
      let defaultModel = "";
      let defaultProviderModelId = "";
      let defaultSlugs = "";
      if (bound.length) {
        defaultModel = bound[0].id;
        defaultProviderModelId = bound[0].provider_model_id;
        defaultSlugs = bound[0].provider_slugs || "";
      } else if (this.configForm.models.length) {
        defaultModel = this.configForm.models[0].id;
        defaultProviderModelId = defaultModel;
      }
      this.providerTestForm = { providerId: pid, model: defaultModel, provider_model_id: defaultProviderModelId, provider_slugs: defaultSlugs, prompt: "Hello" };
      this.providerTestModelMenuOpen = false;
      this.orProviderPanelKey = null;
      this.providerTestModalOpen = true;
    },
    onProviderTestModelChange(modelId) {
      this.providerTestForm.model = modelId;
      const pid = this.providerTestForm.providerId;
      const details = this.modelProviderDetails[modelId] || [];
      const hit = details.find(b => b.provider_id === pid);
      this.providerTestForm.provider_model_id = hit ? (hit.provider_model_id || modelId) : modelId;
      this.providerTestForm.provider_slugs = hit ? (hit.provider_slugs || "") : "";
      this.providerTestModelMenuOpen = false;
      this.orProviderPanelKey = null;
    },
    get providerTestModels() {
      const pid = this.providerTestForm.providerId;
      if (!pid) return [];
      const bound = [];
      for (const mid in this.modelProviderDetails) {
        const arr = this.modelProviderDetails[mid] || [];
        const hit = arr.find(b => b.provider_id === pid);
        if (hit) {
          const m = this.configForm.models.find(x => x.id === mid);
          bound.push({ id: mid, name: m ? (m.name || m.id) : mid, provider_model_id: hit.provider_model_id || mid });
        }
      }
      if (bound.length) return bound;
      return this.configForm.models.map(m => ({ id: m.id, name: m.name || m.id, provider_model_id: m.id }));
    },
    async confirmTestProvider() {
      const f = this.providerTestForm;
      if (!f.providerId) return;
      const model = (f.model || "").trim();
      if (!model) { this.toast("请选择测试模型", "error"); return; }
      const provider_model_id = (f.provider_model_id || "").trim() || model;
      const provider_slugs = this.normalizeOrSlugsInput(f.provider_slugs);
      const prompt = (f.prompt || "").trim() || "Hello";
      this.testingProviderId = f.providerId;
      try {
        const data = await this.api(`/api/admin/providers/${f.providerId}/test`, { method: "POST", body: JSON.stringify({ model, provider_model_id, provider_slugs, prompt }) });
        const via = data.provider_slugs ? `${data.provider_model_id} @ ${data.provider_slugs}` : data.provider_model_id;
        this.toast(`测试成功（${data.latency_ms}ms）[${via}]: ${(data.output || "").slice(0,80)}`, "ok");
      } catch (e) { this.toast(e.message || "测试失败", "error"); }
      finally { this.testingProviderId = null; }
    },
    // 兼容旧调用（若有外部直接调 testProvider）
    async testProvider(p) { this.openTestProvider(p); },

    /* ============ Jev 决策模型（错误重试判定） ============ */
    async testJev() {
      // 用表单当前值测试（Key 为脱敏值时后端自动用已保存的），便于「先测试再保存」
      const keyInput = String(this.configForm.jev_api_key || "");
      const payload = {
        base_url: String(this.configForm.jev_base_url || "").trim(),
        model: String(this.configForm.jev_model || "").trim(),
        timeout: Math.max(2, Math.min(30, Math.floor(Number(this.configForm.jev_timeout) || 4))),
      };
      if (!keyInput.includes("****")) payload.api_key = keyInput;
      this.testingJev = true;
      this.jevTestResult = "";
      try {
        const data = await this.api("/api/admin/jev/test", { method: "POST", body: JSON.stringify(payload) });
        this.jevTestResult = `连通正常（${data.latency_ms}ms，模型 ${data.model}）`;
        this.toast(`Jev 测试成功（${data.latency_ms}ms）`, "ok");
      } catch (e) {
        this.jevTestResult = "";
        this.toast(e.message || "Jev 测试失败", "error");
      } finally {
        this.testingJev = false;
      }
    },

    /* ============ 模型 Provider 绑定（每模型独立优先级 + per-provider model id） ============ */
    openModelProviders(modelId) {
      const m = this.configForm.models.find(x => x.id === modelId);
      this.modelProvidersModelId = modelId;
      this.modelProvidersModelName = m ? (m.name || m.id) : modelId;
      const details = this.modelProviderDetails[modelId] || [];
      // details 为 [{provider_id, provider_model_id, provider_slugs}]
      this.modelProvidersOrdered = details.map(d => ({ provider_id: d.provider_id, provider_model_id: d.provider_model_id || modelId, provider_slugs: d.provider_slugs || "" }));
      // 兼容旧 map 若 details 为空但 map 有
      if (!this.modelProvidersOrdered.length && (this.modelProviderMap[modelId] || []).length) {
        this.modelProvidersOrdered = (this.modelProviderMap[modelId] || []).map(pid => ({ provider_id: pid, provider_model_id: modelId, provider_slugs: "" }));
      }
      this.modelProvidersDragIndex = null;
      this.modelProvidersDragOverIndex = null;
      this.orProviderPanelKey = null;
      this.modelProvidersModalOpen = true;
    },
    toggleModelProvider(pid) {
      const idx = this.modelProvidersOrdered.findIndex(o => o.provider_id === pid);
      if (idx === -1) this.modelProvidersOrdered.push({ provider_id: pid, provider_model_id: this.modelProvidersModelId, provider_slugs: "" });
      else this.modelProvidersOrdered.splice(idx, 1);
    },
    isProviderSelected(pid) {
      return this.modelProvidersOrdered.some(o => o.provider_id === pid);
    },
    async saveModelProvidersModal() {
      if (!this.modelProvidersModelId) return;
      // 校验 provider_model_id 非空且长度，规范化 OpenRouter slug
      for (const b of this.modelProvidersOrdered) {
        const pmid = (b.provider_model_id || "").trim();
        if (!pmid) { this.toast("Provider 模型 ID 不能为空", "error"); return; }
        if (pmid.length > 256) { this.toast("Provider 模型 ID 过长", "error"); return; }
        const slugs = this.normalizeOrSlugsInput(b.provider_slugs);
        if (slugs.length > 512) { this.toast("OpenRouter 供应商列表过长（≤512 字符）", "error"); return; }
        b.provider_slugs = slugs;
      }
      this.savingModelProviders = true;
      try {
        const bindings = this.modelProvidersOrdered.map(o => ({ provider_id: o.provider_id, provider_model_id: (o.provider_model_id || "").trim() || this.modelProvidersModelId, provider_slugs: this.normalizeOrSlugsInput(o.provider_slugs) }));
        await this.api(`/api/admin/models/${encodeURIComponent(this.modelProvidersModelId)}/providers`, {
          method: "PUT",
          body: JSON.stringify({ bindings }),
        });
        // 本地更新 map 与 details
        const pids = bindings.map(b => b.provider_id);
        this.modelProviderMap[this.modelProvidersModelId] = [...pids];
        this.modelProviderDetails[this.modelProvidersModelId] = bindings.map((b, i) => ({ provider_id: b.provider_id, provider_model_id: b.provider_model_id, provider_slugs: b.provider_slugs, priority: i }));
        this.modelProviderMap = { ...this.modelProviderMap };
        this.modelProviderDetails = { ...this.modelProviderDetails };
        this.modelProvidersModalOpen = false;
        this.toast("优先级已保存");
      } catch (e) { this.toast(e.message || "保存失败", "error"); }
      finally { this.savingModelProviders = false; }
    },
    startModelProvidersDrag(idx, e) {
      this.modelProvidersDragIndex = idx;
      this.modelProvidersDragOverIndex = null;
      if (e && e.dataTransfer) { e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", String(idx)); }
    },
    endModelProvidersDrag() {
      this.modelProvidersDragIndex = null;
      this.modelProvidersDragOverIndex = null;
    },
    dragModelProvidersOver(idx, e) {
      if (this.modelProvidersDragIndex === null || idx === this.modelProvidersDragIndex) return;
      this.modelProvidersDragOverIndex = idx;
      if (e && e.dataTransfer) e.dataTransfer.dropEffect = "move";
    },
    dropModelProviders() {
      const from = this.modelProvidersDragIndex;
      const to = this.modelProvidersDragOverIndex;
      if (from === null || to === null || from === to) { this.endModelProvidersDrag(); return; }
      const arr = this.modelProvidersOrdered;
      const [moved] = arr.splice(from, 1);
      const insertAt = to > from ? to : to;
      // 根据拖拽方向决定插入前后：简化为插入到目标位置之前
      // 若拖动时从上往下，目标索引已因 splice 前移一位，处理与模型拖拽一致
      const shifted = to > from ? to - 1 : to;
      arr.splice(shifted, 0, moved);
      // 若是直接 drop 到目标项上（未计算 before/after），上面 shifted 逻辑已处理
      // 为兼容未精确 before/after 的情况，若 from<to 则把 moved 放到 shifted+1
      // 这里保持简单：若 from<to 则已在 shifted，符合前移预期
      this.endModelProvidersDrag();
    },

    /* 模型表格内 Provider 拖拽（每模型独立） */
    startProviderDrag(modelId, idx, e) {
      this.providerDragModelId = modelId;
      this.providerDragIndex = idx;
      this.providerDragOverIndex = null;
      if (e && e.dataTransfer) { e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", String(idx)); }
    },
    endProviderDrag() {
      this.providerDragModelId = null;
      this.providerDragIndex = null;
      this.providerDragOverIndex = null;
    },
    dragProviderOver(modelId, idx, e) {
      if (this.providerDragModelId !== modelId || this.providerDragIndex === null || idx === this.providerDragIndex) return;
      this.providerDragOverIndex = idx;
      if (e && e.dataTransfer) e.dataTransfer.dropEffect = "move";
    },
    dragLeaveProvider() {
      if (this.providerDragModelId !== null) this.providerDragOverIndex = null;
    },
    async dropProvider(modelId) {
      const from = this.providerDragIndex;
      const to = this.providerDragOverIndex;
      const mid = this.providerDragModelId;
      if (from === null || to === null || mid !== modelId || from === to) { this.endProviderDrag(); return; }
      // 优先操作 details（含 provider_model_id），回退到 map
      const srcDetails = this.modelProviderDetails[modelId];
      if (srcDetails && srcDetails.length) {
        const arr = [...srcDetails];
        const [moved] = arr.splice(from, 1);
        const shifted = to > from ? to - 1 : to;
        arr.splice(shifted, 0, moved);
        this.modelProviderDetails[modelId] = arr;
        this.modelProviderDetails = { ...this.modelProviderDetails };
        this.modelProviderMap[modelId] = arr.map(o => o.provider_id);
        this.modelProviderMap = { ...this.modelProviderMap };
        this.endProviderDrag();
        try {
          const bindings = arr.map(o => ({ provider_id: o.provider_id, provider_model_id: o.provider_model_id || modelId, provider_slugs: o.provider_slugs || "" }));
          await this.api(`/api/admin/models/${encodeURIComponent(modelId)}/providers`, {
            method: "PUT",
            body: JSON.stringify({ bindings }),
          });
          this.toast("优先级已更新");
        } catch (e) { this.toast(e.message || "保存优先级失败", "error"); await this.reloadProvidersOnly(); }
        return;
      }
      const arr = [...(this.modelProviderMap[modelId] || [])];
      const [moved] = arr.splice(from, 1);
      const shifted = to > from ? to - 1 : to;
      arr.splice(shifted, 0, moved);
      this.modelProviderMap[modelId] = arr;
      this.modelProviderMap = { ...this.modelProviderMap };
      this.endProviderDrag();
      try {
        await this.api(`/api/admin/models/${encodeURIComponent(modelId)}/providers`, {
          method: "PUT",
          body: JSON.stringify({ ordered_provider_ids: arr }),
        });
        this.toast("优先级已更新");
      } catch (e) { this.toast(e.message || "保存优先级失败", "error"); await this.reloadProvidersOnly(); }
    },
    async moveProviderInModel(modelId, idx, dir) {
      const details = this.modelProviderDetails[modelId];
      if (details && details.length) {
        const j = idx + dir;
        if (j < 0 || j >= details.length) return;
        const arr = [...details];
        [arr[idx], arr[j]] = [arr[j], arr[idx]];
        this.modelProviderDetails[modelId] = arr;
        this.modelProviderDetails = { ...this.modelProviderDetails };
        this.modelProviderMap[modelId] = arr.map(o => o.provider_id);
        this.modelProviderMap = { ...this.modelProviderMap };
        try {
          const bindings = arr.map(o => ({ provider_id: o.provider_id, provider_model_id: o.provider_model_id || modelId, provider_slugs: o.provider_slugs || "" }));
          await this.api(`/api/admin/models/${encodeURIComponent(modelId)}/providers`, {
            method: "PUT",
            body: JSON.stringify({ bindings }),
          });
          this.toast("优先级已更新");
        } catch (e) { this.toast(e.message || "保存失败", "error"); await this.reloadProvidersOnly(); }
        return;
      }
      const arr = [...(this.modelProviderMap[modelId] || [])];
      const j = idx + dir;
      if (j < 0 || j >= arr.length) return;
      [arr[idx], arr[j]] = [arr[j], arr[idx]];
      this.modelProviderMap[modelId] = arr;
      this.modelProviderMap = { ...this.modelProviderMap };
      try {
        await this.api(`/api/admin/models/${encodeURIComponent(modelId)}/providers`, {
          method: "PUT",
          body: JSON.stringify({ ordered_provider_ids: arr }),
        });
        this.toast("优先级已更新");
      } catch (e) { this.toast(e.message || "保存失败", "error"); await this.reloadProvidersOnly(); }
    },
    moveModelProviderOrdered(idx, dir) {
      const j = idx + dir;
      if (j < 0 || j >= this.modelProvidersOrdered.length) return;
      const arr = this.modelProvidersOrdered;
      [arr[idx], arr[j]] = [arr[j], arr[idx]];
    },

    /* ============ OpenRouter 内部供应商（绑定级，写请求体 provider） ============ */
    isOpenRouterModelId(modelId) {
      // 与后端一致：严格以 openrouter/ 开头，不做子串匹配
      return (modelId || "").trim().startsWith("openrouter/");
    },
    orCatalogSlug(pmid, fallbackId) {
      const raw = (pmid || fallbackId || "").trim();
      const stripped = raw.startsWith("openrouter/") ? raw.slice("openrouter/".length) : raw;
      return stripped.split(":")[0].trim();
    },
    orSlugsList(raw) {
      const out = [];
      String(raw || "").replace(/，/g, ",").split(",").forEach(s => {
        const t = s.trim();
        if (t && !out.includes(t)) out.push(t);
      });
      return out;
    },
    normalizeOrSlugsInput(raw) {
      return this.orSlugsList(raw).join(",");
    },
    orSlugsInclude(raw, slug) {
      return this.orSlugsList(raw).includes(slug);
    },
    orTierLabel(tier) {
      if (tier === "flex") return "Flex";
      if (tier === "priority" || tier === "fast") return "Fast";
      return tier || "标准";
    },
    orProviderPreview(raw) {
      const slugs = this.orSlugsList(raw);
      if (!slugs.length) return "";
      return "provider: " + JSON.stringify({ order: slugs, only: slugs, allow_fallbacks: false });
    },
    modelProviderSlugsLabel(modelId, pid) {
      const arr = this.modelProviderDetails[modelId] || [];
      const hit = arr.find(b => b.provider_id === pid);
      if (!hit || !this.isOpenRouterModelId(hit.provider_model_id || modelId)) return "";
      return hit.provider_slugs || "";
    },
    modelProviderSlugsBadge(modelId, pid) {
      const raw = this.modelProviderSlugsLabel(modelId, pid);
      if (!raw) return "";
      const slugs = this.orSlugsList(raw);
      if (!slugs.length) return "";
      if (slugs[0].endsWith("/flex")) return slugs.length > 1 ? "Flex+兜底" : "Flex";
      return slugs.length > 1 ? slugs[0] + "…" : slugs[0];
    },
    orEndpointsFor(pmid, fallbackId) {
      const key = this.orCatalogSlug(pmid, fallbackId);
      return this.openrouterEndpoints[key] || [];
    },
    async loadOpenRouterEndpoints(pmid, fallbackId, force) {
      const key = this.orCatalogSlug(pmid, fallbackId);
      if (!key) { this.toast("请先填写真实 Model ID", "error"); return null; }
      if (!force && this.openrouterEndpoints[key]) return this.openrouterEndpoints[key];
      this.orEndpointsLoading = key;
      try {
        const data = await this.api(`/api/admin/openrouter/endpoints?model=${encodeURIComponent(key)}`);
        const list = Array.isArray(data.endpoints) ? data.endpoints : [];
        this.openrouterEndpoints = { ...this.openrouterEndpoints, [key]: list };
        return list;
      } catch (e) {
        this.toast(e.message || "查询 OpenRouter 端点失败，可手动输入 slug", "error");
        return null;
      } finally {
        if (this.orEndpointsLoading === key) this.orEndpointsLoading = "";
      }
    },
    toggleOrProviderPanel(key, pmid, fallbackId, evt) {
      if (this.orProviderPanelKey === key) { this.orProviderPanelKey = null; return; }
      this.orProviderPanelKey = key;
      if (!this.orEndpointsFor(pmid, fallbackId).length) this.loadOpenRouterEndpoints(pmid, fallbackId);
      const box = evt && evt.target && evt.target.closest(".field");
      setTimeout(() => {
        const panel = box && box.querySelector("[data-or-panel]");
        if (panel) panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
      }, 80);
    },
    async applyQuickFlex(item, fallbackId) {
      const eps = await this.loadOpenRouterEndpoints(item.provider_model_id, fallbackId);
      if (!eps) return;
      const flex = eps.find(e => e.service_tier === "flex");
      if (!flex) { this.toast("该模型在 OpenRouter 暂无 Flex 端点，可在列表中选其它供应商", "error"); return; }
      item.provider_slugs = flex.tag;
      this.toast(`已设为 Flex：${flex.tag}`);
    },
    async applyFlexWithFallback(item, fallbackId) {
      const eps = await this.loadOpenRouterEndpoints(item.provider_model_id, fallbackId);
      if (!eps) return;
      const flex = eps.find(e => e.service_tier === "flex");
      if (!flex) { this.toast("该模型在 OpenRouter 暂无 Flex 端点", "error"); return; }
      const baseTag = flex.tag.endsWith("/flex") ? flex.tag.slice(0, -5) : flex.tag;
      const hasBase = eps.some(e => e.tag === baseTag);
      item.provider_slugs = hasBase ? `${flex.tag},${baseTag}` : flex.tag;
      this.toast(hasBase ? `已设为 ${flex.tag} → ${baseTag}（兜底按实际命中价计费）` : `已设为 ${flex.tag}（未找到标准兄弟端点）`);
    },
    setOrProviderSingle(item, slug) {
      item.provider_slugs = slug;
    },
    appendOrProviderSlug(item, slug) {
      const list = this.orSlugsList(item.provider_slugs);
      if (!list.includes(slug)) list.push(slug);
      item.provider_slugs = list.join(",");
    },
    selectAllEnabledProviders() {
      const prev = new Map(this.modelProvidersOrdered.map(o => [o.provider_id, o]));
      this.modelProvidersOrdered = this.providers.filter(p => p.enabled).map(p => {
        const old = prev.get(p.id);
        return old ? { ...old } : { provider_id: p.id, provider_model_id: this.modelProvidersModelId, provider_slugs: "" };
      });
    },
  };
}
