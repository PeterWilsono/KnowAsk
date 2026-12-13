/* ============================================================
   知问 KnowAsk 前端逻辑 · 琥珀终端
   原生 JS · fetch + SSE 流式 · 交互反馈 ≤ 160ms
   ============================================================ */
const $ = (sel) => document.querySelector(sel);
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;

const state = {
  convId: null,
  sending: false,
  abort: null,                  // 当前这条流的 AbortController
  stopTimer: null,              // 点停止后的兜底中断计时器
  requestId: null,              // 当前这条流的一次性标识（服务端认它来停止）
  settings: null,               // 服务端返回的完整设置
  form: { provider: "", model: "", thinking: "auto" },  // 抽屉里正在编辑的值
  docs: [],                     // 知识库文档（含 category）
  categories: [],               // [{name, count}]，name 为空串 = 未分类
  scope: new Set(),             // 检索范围：选中的分类名；空集 = 全库
};

const token = () => localStorage.getItem("medask_token") || "";

const ICON = {
  chev: '<svg class="chev" viewBox="0 0 24 24" width="11" height="11" aria-hidden="true"><path d="M9 5l7 7-7 7" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  up: '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><path d="M7 11v9H4v-9h3zm3 9h7.2a2 2 0 0 0 2-1.6l1.2-6A2 2 0 0 0 18.4 10H14l.8-3.6A1.6 1.6 0 0 0 12 4.6L7.6 11H10v9z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/></svg>',
  down: '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><path d="M17 13V4h3v9h-3zm-3-9H6.8a2 2 0 0 0-2 1.6l-1.2 6A2 2 0 0 0 5.6 14H10l-.8 3.6a1.6 1.6 0 0 0 2.8 1.8L16.4 13H14V4z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/></svg>',
  trash: '<svg viewBox="0 0 24 24" width="13" height="13" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v6M14 11v6" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  check: '<svg viewBox="0 0 24 24" width="11" height="11" aria-hidden="true"><path d="M4 12.5l5 5L20 6.5" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  alert: '<svg viewBox="0 0 24 24" width="11" height="11" aria-hidden="true"><path d="M12 4l9 16H3L12 4z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/><path d="M12 10v4M12 17v.5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
  copy: '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><rect x="9" y="9" width="11" height="11" rx="2" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M5 15V6a2 2 0 0 1 2-2h9" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>',
  gear: '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><circle cx="12" cy="12" r="3.2" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M19.4 14.6l1.4.8-1.6 2.8-1.5-.7a6.6 6.6 0 0 1-1.7 1l-.2 1.6h-3.2l-.2-1.6a6.6 6.6 0 0 1-1.7-1l-1.5.7L7.6 15.4l1.4-.8a6.6 6.6 0 0 1 0-2l-1.4-.8 1.6-2.8 1.5.7a6.6 6.6 0 0 1 1.7-1l.2-1.6h3.2l.2 1.6a6.6 6.6 0 0 1 1.7 1l1.5-.7 1.6 2.8-1.4.8a6.6 6.6 0 0 1 0 2z" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/></svg>',
  note: '<svg viewBox="0 0 24 24" width="13" height="13" aria-hidden="true"><path d="M5 4h14v11l-5 5H5z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/><path d="M14 20v-5h5M8.5 8.5h7M8.5 12h4" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>',
  pen: '<svg viewBox="0 0 24 24" width="13" height="13" aria-hidden="true"><path d="M4 20l1-4.5L16.5 4a2.1 2.1 0 0 1 3 3L8 18.5 4 20z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/><path d="M14.5 6l3.5 3.5" stroke="currentColor" stroke-width="1.5"/></svg>',
  open: '<svg viewBox="0 0 24 24" width="13" height="13" aria-hidden="true"><path d="M13 4h7v7M20 4l-8.5 8.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/><path d="M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>',
  send: '<svg viewBox="0 0 24 24" width="17" height="17" aria-hidden="true"><path d="M12 19V5M5 12l7-7 7 7" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  // 停止：同一颗按钮换成方块，位置、手感都不变，不用再多长一颗钮
  stop: '<svg viewBox="0 0 24 24" width="12" height="12" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="2.5" fill="currentColor"/></svg>',
};

/* ---------- 请求 ---------- */
async function api(path, opts = {}) {
  opts.headers = Object.assign({}, opts.headers, { "X-Access-Token": token() });
  let resp = await fetch(path, opts);
  if (resp.status === 401) {
    const t = prompt("请输入访问口令（服务端 ACCESS_TOKEN）：");
    if (t) {
      localStorage.setItem("medask_token", t);
      opts.headers["X-Access-Token"] = t;
      resp = await fetch(path, opts);
    }
  }
  if (!resp.ok) {
    let detail = resp.statusText;
    try { detail = (await resp.json()).detail || detail; } catch (e) {}
    throw new Error(detail);
  }
  return resp;
}

function toast(text, isErr = false) {
  const el = document.createElement("div");
  el.className = "toast" + (isErr ? " err" : "");
  el.textContent = text;
  $("#toasts").appendChild(el);
  setTimeout(() => {
    el.classList.add("out");
    el.addEventListener("animationend", () => el.remove(), { once: true });
  }, 2400);
}

/* ---------- 通用动效：点击涟漪 ---------- */
document.addEventListener("pointerdown", (ev) => {
  const btn = ev.target.closest(".btn-primary, .btn-ghost, .btn-danger, .btn-line, .example, .provider, .send");
  if (!btn || reducedMotion) return;
  const rect = btn.getBoundingClientRect();
  const size = Math.max(rect.width, rect.height);
  const ink = document.createElement("span");
  ink.className = "ripple";
  ink.style.width = ink.style.height = size + "px";
  ink.style.left = ev.clientX - rect.left - size / 2 + "px";
  ink.style.top = ev.clientY - rect.top - size / 2 + "px";
  btn.appendChild(ink);
  ink.addEventListener("animationend", () => ink.remove(), { once: true });
});

/* ---------- 确认弹窗（替代原生 confirm，样式统一） ---------- */
let dialogResolve = null;
function confirmDialog({ title, text, ok = "删除", danger = true }) {
  $("#dlg-title").textContent = title;
  $("#dlg-text").textContent = text;
  const okBtn = $("#dlg-ok");
  okBtn.textContent = ok;
  okBtn.className = danger ? "btn-danger" : "btn-primary";
  $("#dialog").hidden = false;
  okBtn.focus();
  return new Promise((resolve) => { dialogResolve = resolve; });
}
function closeDialog(result) {
  $("#dialog").hidden = true;
  if (dialogResolve) { dialogResolve(result); dialogResolve = null; }
}
$("#dlg-cancel").onclick = () => closeDialog(false);
$("#dlg-ok").onclick = () => closeDialog(true);
$("#dialog").onclick = (ev) => { if (ev.target.id === "dialog") closeDialog(false); };
addEventListener("keydown", (ev) => {
  if (ev.key === "Escape") {
    if (!$("#about").hidden) closeAbout();
    else if (!$("#dialog").hidden) closeDialog(false);
    else if (typeof dgAskClose === "function" && !$("#dg-ask").hidden) dgAskClose();
    else if (!$("#cv-help-dlg").hidden) cvHelpClose();
    else if ($("#sheet").classList.contains("open")) closeSheet();
    else if ($("#sidebar").classList.contains("open")) closeDrawer();
  }
});

/* ---------- 关于：设置最下面那条，点开是给新手的说明 ----------
   作者：云程（这是一份礼物） */
function openAbout() {
  const box = $("#about");
  box.hidden = false;
  refreshHealth();               // 顺手问一下后端：文件到底存在哪个目录
  $("#about-close").focus();
}
function closeAbout() {
  $("#about").hidden = true;
  const btn = $("#about-open");
  if (btn) btn.focus();
}
$("#about-open").onclick = openAbout;
$("#about-close").onclick = closeAbout;
$("#about").onclick = (ev) => { if (ev.target.id === "about") closeAbout(); };

const APP_VERSION = "0.6.23";
$("#about-ver").textContent = APP_VERSION;
// 窗口标题带上版本号：覆盖安装后一眼就能看出跑的是不是新版
document.title = `知问 ${APP_VERSION}`;

/* ---------- 渲染 ---------- */
function escapeHtml(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}
/* 行内：先转义，再处理加粗 / 代码 / 引用编号 */
function inlineMd(text) {
  return escapeHtml(text)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
    .replace(/\[(\d+)\]/g, '<sup class="cite" data-n="$1" title="查看出处 $1">$1</sup>');
}

/* 模型有时会忘了写 Markdown 引用，直接把"以下是分析，原文未提及"写成普通段落。
   这里补一层：只要一段话以这句话开头，就整段按推断块处理，
   保证"哪句是原文、哪句是推断"永远能看出区别，而不是指望模型每次都记得。 */
function normalizeAnalysis(text) {
  return String(text || "")
    .split(/\n{2,}/)
    .map((block) => {
      const lines = block.split(/\r?\n/);
      const head = lines[0].replace(/\*\*/g, "").replace(/^[>\s]+/, "").trim();
      const saysAnalysis = /(分析|推断|推测)/.test(head);
      const saysMissing = /(原文|资料|手册|文件)[^。；]{0,4}(未提及|没有提|没提|没写|没有写|没说明|未说明)/.test(head);
      const leadIn = /^(以下是|下面是|以下为|这是|这是我的)/.test(head) && saysAnalysis;
      if (!(saysAnalysis && saysMissing) && !leadIn) return block;
      return lines.map((l) => (l.trim().startsWith(">") ? l : "> " + l)).join("\n");
    })
    .join("\n\n");
}

/* 块级 Markdown：标题 / 列表 / 表格 / 引用 / 分隔线 / 段落。
   模型爱用 Markdown 组织答案，以前只认 ** 和换行，结构全成了字面量。 */
function renderContent(text) {
  const lines = String(normalizeAnalysis(text) || "").split(/\r?\n/);
  const html = [];
  let para = [];
  let list = null; // { tag: "ul" | "ol", items: [] }
  let table = null; // { head: [], rows: [], width }
  let quote = [];

  const flushPara = () => {
    if (!para.length) return;
    html.push(`<p>${para.map(inlineMd).join("<br>")}</p>`);
    para = [];
  };
  const flushList = () => {
    if (!list) return;
    html.push(`<${list.tag}>${list.items.map((i) => `<li>${inlineMd(i)}</li>`).join("")}</${list.tag}>`);
    list = null;
  };
  const flushTable = () => {
    if (!table) return;
    const head = table.head.map((c) => `<th>${inlineMd(c)}</th>`).join("");
    const body = table.rows
      .map((r) => `<tr>${table.head.map((_, i) => `<td>${inlineMd(r[i] || "")}</td>`).join("")}</tr>`)
      .join("");
    html.push(`<div class="md-table"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`);
    table = null;
  };
  const flushQuote = () => {
    if (!quote.length) return;
    // 模型把"原文没写、我推出来的"那段固定放在引用里，单独给一套样式，
    // 让人一眼分清哪句是资料里的、哪句是分析出来的
    const head = quote.join("").slice(0, 60);
    const isAnalysis = /分析|推断|推测|原文未提及/.test(head);
    html.push(
      `<blockquote${isAnalysis ? ' class="analysis"' : ""}>${quote.map(inlineMd).join("<br>")}</blockquote>`
    );
    quote = [];
  };
  const flushAll = () => {
    flushPara();
    flushList();
    flushTable();
    flushQuote();
  };

  for (let i = 0; i < lines.length; i += 1) {
    const raw = lines[i];
    const line = raw.trimEnd();
    const trimmed = line.trim();

    // 表格：| a | b | 且下一行是 | --- | --- |
    if (/^\|.*\|$/.test(trimmed) && !table) {
      const next = (lines[i + 1] || "").trim();
      if (/^\|[\s:|-]+\|$/.test(next) && next.includes("-")) {
        flushPara();
        flushList();
        flushQuote();
        const cells = (s) => s.replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
        table = { head: cells(trimmed), rows: [], width: 0 };
        i += 1; // 跳过分隔行
        continue;
      }
    }
    if (table && /^\|.*\|$/.test(trimmed)) {
      table.rows.push(trimmed.replace(/^\||\|$/g, "").split("|").map((c) => c.trim()));
      continue;
    }
    if (table && !/^\|.*\|$/.test(trimmed)) flushTable();

    if (!trimmed) {
      flushAll();
      continue;
    }
    // 分隔线
    if (/^([-*_])\1{2,}$/.test(trimmed)) {
      flushAll();
      html.push('<hr class="md-hr">');
      continue;
    }
    // 标题（##### 到 #）
    const h = trimmed.match(/^(#{1,5})\s+(.+)$/);
    if (h) {
      flushAll();
      const level = Math.min(6, h[1].length + 1); // # → h2 太抢眼，统一抬两级
      html.push(`<h${level}>${inlineMd(h[2])}</h${level}>`);
      continue;
    }
    // 引用
    if (/^>\s?/.test(trimmed)) {
      flushPara();
      flushList();
      quote.push(trimmed.replace(/^>\s?/, ""));
      continue;
    }
    if (quote.length) flushQuote();
    // 无序列表
    const ul = trimmed.match(/^[-*+·]\s+(.+)$/);
    if (ul) {
      flushPara();
      flushTable();
      if (!list || list.tag !== "ul") {
        flushList();
        list = { tag: "ul", items: [] };
      }
      list.items.push(ul[1]);
      continue;
    }
    // 有序列表
    const ol = trimmed.match(/^(\d+)[.、)]\s+(.+)$/);
    if (ol) {
      flushPara();
      flushTable();
      if (!list || list.tag !== "ol") {
        flushList();
        list = { tag: "ol", items: [] };
      }
      list.items.push(ol[2]);
      continue;
    }
    if (list) flushList();
    para.push(trimmed);
  }
  flushAll();
  return html.join("");
}

const io = new IntersectionObserver((entries) => {
  entries.forEach((e) => {
    if (e.isIntersecting) { e.target.classList.add("visible"); io.unobserve(e.target); }
  });
}, { threshold: 0.1 });
function observeReveals(root = document) {
  root.querySelectorAll(".reveal:not(.visible)").forEach((el) => io.observe(el));
}

/* ---------- 标签 / 抽屉 ---------- */
function moveGlider() {
  const active = document.querySelector(".tab.active");
  const glider = document.querySelector(".glider");
  if (!active || !glider) return;
  glider.style.left = active.offsetLeft + "px";
  glider.style.width = active.offsetWidth + "px";
}
function switchPage(name) {
  document.body.dataset.page = name;
  ["chat", "docs", "digest", "convert"].forEach((p) => {
    const page = document.getElementById("page-" + p);
    if (page) page.classList.toggle("hidden", p !== name);
    const tab = document.getElementById("tab-" + p);
    if (tab) {
      tab.classList.toggle("active", p === name);
      tab.setAttribute("aria-selected", String(p === name));
    }
  });
  moveGlider();
  closeDrawer();
  if (name === "convert") cvInit();   // 第一次进来才去问后端支持哪些格式
  if (name === "digest") dgLoad();    // 第一次进来才拉一遍卡片
}
$("#tab-chat").onclick = () => switchPage("chat");
$("#tab-docs").onclick = () => { switchPage("docs"); loadDocs(); };
$("#tab-digest").onclick = () => switchPage("digest");
$("#tab-convert").onclick = () => switchPage("convert");
addEventListener("resize", moveGlider);
if (document.fonts && document.fonts.ready) document.fonts.ready.then(moveGlider);

function closeDrawer() {
  $("#sidebar").classList.remove("open");
  $("#menu-btn").classList.remove("open");
  const bd = $("#backdrop");
  bd.classList.remove("show");
  setTimeout(() => { bd.hidden = true; }, 180);
}
$("#menu-btn").onclick = () => {
  const open = $("#sidebar").classList.toggle("open");
  $("#menu-btn").classList.toggle("open", open);
  const bd = $("#backdrop");
  if (open) { bd.hidden = false; requestAnimationFrame(() => bd.classList.add("show")); }
  else closeDrawer();
};
$("#backdrop").onclick = closeDrawer;

/* ============================================================
   设置抽屉
   ============================================================ */
function providerById(id) {
  return (state.settings?.providers || []).find((p) => p.id === id) || null;
}

function openSheet() {
  const bd = $("#sheet-backdrop");
  $("#sheet").classList.add("open");
  $("#sheet").setAttribute("aria-hidden", "false");
  bd.hidden = false;
  requestAnimationFrame(() => bd.classList.add("show"));
  loadSettings();
}
function closeSheet() {
  const sheet = $("#sheet");
  // 焦点还在抽屉里就把 aria-hidden 打开，浏览器会报无障碍警告；先松开焦点
  if (sheet.contains(document.activeElement)) document.activeElement.blur();
  sheet.classList.remove("open");
  sheet.setAttribute("aria-hidden", "true");
  const bd = $("#sheet-backdrop");
  bd.classList.remove("show");
  setTimeout(() => { bd.hidden = true; }, 180);
}
$("#settings-btn").onclick = openSheet;
$("#sheet-close").onclick = closeSheet;
$("#sheet-backdrop").onclick = closeSheet;

async function loadSettings() {
  try {
    const resp = await api("/api/settings");
    state.settings = await resp.json();
    const s = state.settings;
    state.form = { provider: s.provider, model: s.model, thinking: s.thinking };
    $("#api-key").value = "";
    $("#api-key").placeholder = s.key_saved ? `已保存 ${s.masked_key}（留空则不修改）` : "粘贴到这里，形如 sk-…";
    // 从没配过时 base_url 是空的，但平台预设里有，先填上，用户就不用碰「高级」
    $("#base-url").value = s.base_url || providerById(s.provider)?.base_url || "";
    renderProviders();
    renderModels();
    renderThinking();
  } catch (e) { toast("读取设置失败：" + e.message, true); }
}

function renderProviders() {
  const grid = $("#provider-grid");
  const list = state.settings?.providers || [];
  grid.innerHTML = list.map((p) => `
    <button type="button" class="provider" role="radio" data-id="${p.id}"
      aria-checked="${p.id === state.form.provider}">
      <span class="p-name">${escapeHtml(p.name)}</span>
      <span class="p-tag">${escapeHtml(p.tagline)}</span>
      <span class="p-check">${ICON.check}</span>
    </button>`).join("");
  grid.querySelectorAll(".provider").forEach((btn) => {
    btn.onclick = () => selectProvider(btn.dataset.id);
  });
}

function selectProvider(id) {
  const p = providerById(id);
  if (!p) return;
  state.form.provider = id;
  $("#provider-grid").querySelectorAll(".provider").forEach((b) => {
    b.setAttribute("aria-checked", b.dataset.id === id);
  });
  if (p.base_url) $("#base-url").value = p.base_url;
  const first = p.models[0]?.id || "";
  const keep = p.models.some((m) => m.id === state.form.model) ? state.form.model : first;
  state.form.model = keep;
  renderModels();
  $("#key-hint").innerHTML = p.key_required
    ? `在 ${escapeHtml(p.name)} 控制台创建，Key 只存这台电脑。`
    : "本机模型不需要 Key，填 ollama 也可以。";
  $("#api-key").placeholder = state.settings?.key_saved
    ? `已保存 ${state.settings.masked_key}（留空则不修改）`
    : (p.key_required ? "粘贴到这里，形如 sk-…" : "填 ollama");
}

/* ---------- 自绘弹层 ----------
   原生 <select> / <datalist> / 浏览器右键菜单一眼就是"网页"，
   这里换成页面自己的元素，样式跟水墨界面同一套。 */
const UiPop = (() => {
  let node = null, owner = null, onKey = null;

  function close() {
    if (node) { node.remove(); node = null; }
    if (owner) { owner.removeAttribute("aria-expanded"); owner = null; }
    if (onKey) { document.removeEventListener("keydown", onKey, true); onKey = null; }
  }
  function isOpenFor(el) { return !!node && owner === el; }

  function place(anchor, el) {
    const r = anchor.getBoundingClientRect();
    const w = Math.round(Math.max(r.width, 160));
    el.style.width = w + "px";
    el.style.left = Math.round(Math.max(8, Math.min(r.left, innerWidth - w - 8))) + "px";
    el.style.top = Math.round(r.bottom + 6) + "px";
    el.style.visibility = "hidden";
    document.body.appendChild(el);
    const box = el.getBoundingClientRect();
    if (box.bottom > innerHeight - 8) {
      el.style.top = Math.round(Math.max(8, r.top - 6 - box.height)) + "px";
    }
    el.style.visibility = "";
  }

  function open(anchor, items, current, onPick) {
    close();
    if (!items.length) return;
    const el = document.createElement("div");
    el.className = "pop-menu";
    el.setAttribute("role", "listbox");
    let active = items.findIndex((i) => i.value === current);
    if (active < 0) active = 0;
    const paint = () => {
      el.innerHTML = items.map((it, i) => `
        <button type="button" role="option" class="pop-item${i === active ? " is-active" : ""}"
          data-i="${i}" aria-selected="${it.value === current}">
          <span class="pop-check">✓</span><span class="pop-label">${escapeHtml(it.label)}</span>${it.note ? `<span class="pop-note">${escapeHtml(it.note)}</span>` : ""}
        </button>`).join("");
      const cur = el.querySelector(".is-active");
      if (cur) cur.scrollIntoView({ block: "nearest" });
    };
    paint();
    // 按下去别让输入框失焦，否则焦点先跑、列表跟着关
    el.addEventListener("mousedown", (ev) => ev.preventDefault());
    el.addEventListener("click", (ev) => {
      const b = ev.target.closest(".pop-item");
      if (!b) return;
      const it = items[Number(b.dataset.i)];
      close();
      onPick(it.value);
    });
    onKey = (ev) => {
      if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); close(); }
      else if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
        ev.preventDefault();
        active = (active + (ev.key === "ArrowDown" ? 1 : items.length - 1)) % items.length;
        paint();
      } else if (ev.key === "Enter") {
        ev.preventDefault(); ev.stopPropagation();
        const it = items[active];
        close();
        onPick(it.value);
      }
    };
    document.addEventListener("keydown", onKey, true);
    owner = anchor;
    node = el;
    anchor.setAttribute("aria-expanded", "true");
    place(anchor, el);
  }

  document.addEventListener("pointerdown", (ev) => {
    if (!node) return;
    if (node.contains(ev.target)) return;
    if (owner && (owner === ev.target || owner.contains(ev.target))) return;
    close();
  }, true);
  addEventListener("resize", close);
  document.addEventListener("scroll", (ev) => {
    if (!node || !node.contains(ev.target)) close();
  }, true);

  return { open, close, isOpenFor };
})();

/* 分类输入框：打字时在下面浮出候选分类（原来是浏览器原生 datalist） */
function bindCategoryCombo(input, autoOpen = false) {
  if (!input || input.dataset.combo === "1") return;
  input.dataset.combo = "1";
  input.removeAttribute("list");
  input.setAttribute("autocomplete", "off");
  input.setAttribute("spellcheck", "false");
  const options = () => {
    const q = (input.value || "").trim().toLowerCase();
    return (state.categories || [])
      .filter((c) => c.name && (!q || c.name.toLowerCase().includes(q)))
      .slice(0, 8)
      .map((c) => ({ value: c.name, label: c.name, note: c.count ? c.count + " 份" : "" }));
  };
  const show = () => {
    const items = options();
    if (!items.length) { UiPop.close(); return; }
    UiPop.open(input, items, input.value.trim(), (v) => {
      input.value = v;
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.focus();
    });
  };
  input.addEventListener("focus", show);
  input.addEventListener("click", () => { if (!UiPop.isOpenFor(input)) show(); });
  input.addEventListener("input", show);
  input.addEventListener("blur", () => setTimeout(() => {
    if (UiPop.isOpenFor(input)) UiPop.close();
  }, 120));
  if (autoOpen) setTimeout(show, 30);
}

/* 右键菜单：换成跟界面同色的一块，不再弹浏览器那套 */
function installContextMenu() {
  const menu = document.createElement("div");
  menu.className = "pop-menu pop-menu--ctx";
  menu.hidden = true;
  document.body.appendChild(menu);
  let target = null;

  const hide = () => { menu.hidden = true; target = null; };
  const editable = (el) => el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.isContentEditable);
  const hasSel = () => (window.getSelection()?.toString() || "").length > 0;
  const insert = (text) => {
    if (!target) return;
    const a = target.selectionStart ?? 0;
    const b = target.selectionEnd ?? a;
    target.setRangeText(text, a, b, "end");
    target.dispatchEvent(new Event("input", { bubbles: true }));
  };

  document.addEventListener("contextmenu", (ev) => {
    ev.preventDefault();
    target = editable(ev.target) ? ev.target : null;
    const sel = hasSel();
    const items = [];
    items.push(["复制", sel, () => document.execCommand("copy")]);
    if (target) {
      items.push(["粘贴", true, async () => {
        try { insert(await navigator.clipboard.readText()); } catch { /* 没授权就不粘 */ }
      }]);
      items.push(["全选", true, () => target.select()]);
    } else {
      items.push(["全选", true, () => {
        const r = document.createRange();
        r.selectNodeContents(document.body);
        const s = getSelection();
        s.removeAllRanges();
        s.addRange(r);
      }]);
    }
    menu.innerHTML = items.map(([label, on], i) =>
      `<button type="button" class="pop-item" data-i="${i}"${on ? "" : " disabled"}>${label}</button>`).join("");
    menu.querySelectorAll(".pop-item").forEach((b) => {
      b.onclick = () => { const f = items[Number(b.dataset.i)][2]; hide(); f(); };
    });
    menu.hidden = false;
    menu.style.left = "0px";
    menu.style.top = "0px";
    const box = menu.getBoundingClientRect();
    menu.style.left = Math.round(Math.min(ev.clientX, innerWidth - box.width - 8)) + "px";
    menu.style.top = Math.round(Math.min(ev.clientY, innerHeight - box.height - 8)) + "px";
  });
  document.addEventListener("pointerdown", (ev) => {
    if (!menu.hidden && !menu.contains(ev.target)) hide();
  }, true);
  document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") hide(); });
  addEventListener("blur", hide);
}

function renderModels() {
  const p = providerById(state.form.provider);
  const btn = $("#model-select");
  const label = btn.querySelector(".select-val");
  const custom = $("#model-custom");
  const models = p?.models || [];
  if (!models.length) {
    btn.hidden = true;
    custom.hidden = false;
    custom.value = state.form.model || "";
    custom.oninput = () => { state.form.model = custom.value.trim(); };
    return;
  }
  btn.hidden = false;
  custom.hidden = true;
  // 首次打开（还没连过模型）时默认落在第一个模型上，别给用户一个空下拉
  if (!state.form.model) state.form.model = models[0].id;
  const known = models.some((m) => m.id === state.form.model);
  const items = models.map((m) => ({ value: m.id, label: m.label, note: m.note || "" }));
  if (!known && state.form.model) {
    items.push({ value: state.form.model, label: state.form.model + "（自定义）", note: "" });
  }
  const cur = items.find((i) => i.value === state.form.model) || items[0];
  label.textContent = cur.label;
  btn.onclick = () => {
    if (UiPop.isOpenFor(btn)) { UiPop.close(); return; }
    UiPop.open(btn, items, state.form.model, (v) => {
      state.form.model = v;
      renderModels();
    });
  };
}

const THINKING_HINT = {
  off: "先给结论，直接回答。",
  auto: "默认档：结论 + 依据。",
  deep: "先理清要点再回答，慢几秒；多份资料对照、算数这类问题更稳。",
};
function renderThinking() {
  const seg = $("#thinking-seg");
  const order = ["off", "auto", "deep"];
  const idx = Math.max(0, order.indexOf(state.form.thinking));
  seg.querySelector(".seg-glider").style.setProperty("--i", idx);
  seg.querySelectorAll("button").forEach((b) => {
    b.setAttribute("aria-checked", b.dataset.v === state.form.thinking);
    b.onclick = () => {
      state.form.thinking = b.dataset.v;
      renderThinking();
    };
  });
  $("#thinking-hint").textContent = THINKING_HINT[state.form.thinking] || THINKING_HINT.auto;
}

$("#key-eye").onclick = () => {
  const input = $("#api-key");
  input.type = input.type === "password" ? "text" : "password";
};

function collectForm() {
  const patch = {
    provider: state.form.provider,
    model: state.form.model,
    thinking: state.form.thinking,
    base_url: $("#base-url").value.trim(),
  };
  const key = $("#api-key").value.trim();
  // 空 = 不修改；含掩码点 = 前端把已保存的掩码回填了，同样不修改
  if (key && !key.includes("•")) patch.api_key = key;
  return patch;
}

$("#test-btn").onclick = async () => {
  const btn = $("#test-btn");
  const box = $("#test-result");
  btn.disabled = true;
  btn.textContent = "测试中…";
  box.className = "test-result show";
  box.textContent = "正在连接服务商…";
  try {
    const resp = await api("/api/settings/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(collectForm()),
    });
    const r = await resp.json();
    box.className = "test-result show " + (r.ok ? "ok" : "err");
    box.textContent = (r.ok ? "✓ " : "✕ ") + r.message;
  } catch (e) {
    box.className = "test-result show err";
    box.textContent = "✕ " + e.message;
  } finally {
    btn.disabled = false;
    btn.textContent = "测试连接";
  }
};

$("#save-btn").onclick = async () => {
  const btn = $("#save-btn");
  const patch = collectForm();
  // 两个必填项在提交前就拦住：报错说人话，别等服务端返 400
  if (!patch.base_url) {
    $("#base-url").closest("details").open = true;
    $("#base-url").focus();
    toast("先填接口地址（选服务商会自动带出来）", true);
    return;
  }
  if (!patch.model) {
    toast("先选一个模型", true);
    return;
  }
  btn.disabled = true;
  btn.textContent = "保存中…";
  try {
    const resp = await api("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
    const r = await resp.json();
    if (r.ok === false) {
      toast(r.error || "保存失败", true);
      return;
    }
    state.settings = r;
    localStorage.setItem("medask_onboarded", "1");
    if (r.ready) toast("已保存 · 之后的回答由 " + r.model + " 生成");
    else toast("已保存，但还缺 API Key，仍是演示模式", true);
    closeSheet();
    refreshHealth();
  } catch (e) {
    toast("保存失败：" + e.message, true);
  } finally {
    btn.disabled = false;
    btn.textContent = "保存并使用";
  }
};

/* ---------- 消息 ---------- */
const heroHTML = $("#messages").innerHTML;
function clearMessages() { $("#messages").innerHTML = ""; }
function scrollBottom() {
  const box = $("#messages");
  box.scrollTop = box.scrollHeight;
}
function bindExamples(root) {
  root.querySelectorAll(".example").forEach((btn) => {
    btn.onclick = () => {
      // 空库时点"资料类"示例只会得到"资料未提及"，不如直接把人带到上传页；
      // 但问软件本身的那几条（data-cap）不需要库，照常放行
      const total = state.categories.reduce((sum, c) => sum + c.count, 0);
      if (!total && !btn.dataset.cap) {
        toast("知识库还是空的，先上传一份资料");
        switchPage("docs");
        loadDocs();
        return;
      }
      sendQuestion(btn.querySelector(".ex-text").textContent);
    };
  });
}
bindExamples(document);

function addUserMsg(text) {
  const div = document.createElement("div");
  div.className = "msg user";
  div.innerHTML = `<div class="bubble">${escapeHtml(text)}</div>`;
  $("#messages").appendChild(div);
  scrollBottom();
  return div;
}
function addAssistantMsg() {
  const div = document.createElement("div");
  div.className = "msg assistant";
  div.innerHTML = `
    <div class="bubble"><span class="content">
      <span class="thinking"><span class="scan"><i></i></span>检索中</span>
    </span></div>
    <div class="feedback-slot"></div><div class="sources-slot"></div>`;
  $("#messages").appendChild(div);
  scrollBottom();
  return div;
}

function renderSources(div, sources) {
  if (!sources || !sources.length) return;
  // 存一份在这条消息上：悬停 [n] 时按编号取原文，不用再回后端查
  div._sources = sources;
  const cards = sources.map((s) => {
    const pct = Math.round(Math.min(Math.max(s.score, 0), 1) * 100);
    // 「文件名 · 章节名」比只给文件名更说明这段是哪一节
    const label = s.section ? `${s.document_name} · ${s.section}` : s.document_name;
    // 相关度很低的片段常是"同文档里被顺带召回"的兄弟块，弱化但不隐藏：
    // 藏起来会让回答里的 [n] 指空，留着又容易被当成同等证据
    const isCtx = !!s.context;
    const weak = pct < 15 ? " weak" : "";
    // 为了讲清上下文补进来的段落本来就没有"相关度"这回事，
    // 硬给一个 8% 反而是误导，直接标成「上下文」
    const meter = s.sample
      ? `<span class="ctx-tag" title="概括整份资料时按顺序抽取的段落，不是全文">全文抽样</span>`
      : isCtx
      ? `<span class="ctx-tag" title="同一份资料的其他段落，用来把话说完整">上下文</span>`
      : `<span class="meter" title="相关度 ${pct}%"><i style="width:${pct}%"></i></span>
        <span>${pct}%</span>`;
    return `
    <div class="source-card${weak}" data-index="${s.index}">
      <span class="rx">${s.index}</span>
      <div class="meta"><span title="${escapeHtml(s.document_name)}">${escapeHtml(label)}</span>
        ${meter}</div>
      <div class="text">${escapeHtml(s.text.replace(/^【[^】]{0,40}】\s*/, ""))}</div>
    </div>`;
  }).join("");
  div.querySelector(".sources-slot").innerHTML = `
    <div class="sources">
      <button class="sources-toggle" type="button" aria-expanded="false">
        ${ICON.chev} 出处 <span class="cnt">${sources.length}</span>
      </button>
      <div class="sources-body"><div class="sources-inner">${cards}</div></div>
    </div>`;
  const wrap = div.querySelector(".sources");
  wrap.querySelector(".sources-toggle").onclick = (ev) => {
    const open = wrap.classList.toggle("open");
    ev.currentTarget.setAttribute("aria-expanded", open);
  };
}

/* 发生改写时给一行极轻的提示：让用户看见系统是怎么理解这句话的 */
function renderRewrite(div, rewritten) {
  if (!rewritten) return;
  const slot = div.querySelector(".sources-slot");
  const el = document.createElement("div");
  el.className = "rewrite";
  el.textContent = "↳ " + rewritten;
  el.title = "已结合上下文补全问题";
  slot.parentNode.insertBefore(el, slot);
}

/* 主语不明时，把库里现有的资料名直接摆出来，点一下就能接着问 */
function renderClarify(div, options) {
  if (!options || !options.length) return;
  const slot = div.querySelector(".sources-slot");
  const box = document.createElement("div");
  box.className = "clarify";
  box.innerHTML = options
    .map((o) => `<button type="button" data-topic="${escapeHtml(o)}">${escapeHtml(o)}</button>`)
    .join("");
  slot.parentNode.insertBefore(box, slot);
  box.querySelectorAll("button").forEach((btn) => {
    btn.onclick = () => {
      questionEl.value = btn.dataset.topic + "里，";
      questionEl.focus();
      questionEl.dispatchEvent(new Event("input"));
    };
  });
}

/* 校验标记：跟在回答末尾，像一句签名。数字对得上就只留数量 */
function renderAudit(div, result) {
  if (!result || result.skipped) return;
  const nums = result.numbers || 0;
  // 没有数字可核时只留一个对勾（悬停看引用数），不要出现「✓ 0」这种没意义的徽章
  if (!nums && !result.citations) return;
  const bubble = div.querySelector(".bubble");
  const el = document.createElement("span");
  el.className = "audit " + (result.ok ? "ok" : "warn");
  const tip = result.ok
    ? (nums
        ? `回答中的 ${nums} 个数值均可在原文找到，引用 ${result.citations} 处编号有效`
        : `引用 ${result.citations} 处编号均有效`)
    : `以下数值在引用原文中未找到：${(result.missing || []).join("、") || "—"}` +
      (result.invalid_citations.length ? `；无效引用编号：${result.invalid_citations.join("、")}` : "");
  el.title = tip;
  el.innerHTML =
    (result.ok ? ICON.check : ICON.alert) +
    (nums ? `<span>${nums}</span>` : "");
  bubble.appendChild(el);
}

/* 调用失败且原因指向配置时，直接在回答下面给一个入口，别让用户去猜 */
function renderFix(div) {
  const slot = div.querySelector(".sources-slot");
  if (!slot || slot.parentNode.querySelector(".fix-hint")) return;
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "btn-ghost fix-hint";
  btn.style.margin = "10px 0 0 16px";
  btn.innerHTML = ICON.gear + " 打开设置检查 Key / 模型";
  btn.onclick = openSheet;
  slot.parentNode.insertBefore(btn, slot);
}

/* ---------- 出处悬停预览 ----------
   回答里的 [1][2] 悬停 140ms 就能看到"这段来自哪份资料的哪一节、原文写了什么"，
   不用先展开整排出处才发现它指的是另一份资料。 */
const citeTip = document.createElement("div");
citeTip.className = "cite-tip";
document.body.appendChild(citeTip);
let citeTimer = null;

function showCiteTip(citeEl) {
  const msg = citeEl.closest(".msg");
  const list = (msg && msg._sources) || [];
  const src = list.find((s) => String(s.index) === citeEl.dataset.n);
  if (!src) return;
  const label = src.section ? `${src.document_name} · ${src.section}` : src.document_name;
  const body = (src.text || "")
    .replace(/^【[^】]{0,40}】\s*/, "")
    .replace(/\s+/g, " ")
    .slice(0, 96);
  citeTip.innerHTML =
    `<div class="tip-head">${escapeHtml(String(src.index))} · ${escapeHtml(label)}</div>` +
    `<div class="tip-body">${escapeHtml(body)}${body.length >= 96 ? "…" : ""}</div>`;
  const r = citeEl.getBoundingClientRect();
  const box = citeTip.getBoundingClientRect();
  const left = Math.min(Math.max(r.left + r.width / 2 - box.width / 2, 10), innerWidth - box.width - 10);
  let top = r.top - box.height - 10;
  if (top < 10) top = r.bottom + 10;
  citeTip.style.left = left + "px";
  citeTip.style.top = top + "px";
  citeTip.classList.add("on");
}
function hideCiteTip() {
  clearTimeout(citeTimer);
  citeTip.classList.remove("on");
}
document.addEventListener("pointerover", (ev) => {
  const cite = ev.target.closest && ev.target.closest("sup.cite");
  if (!cite) return;
  clearTimeout(citeTimer);
  citeTimer = setTimeout(() => showCiteTip(cite), 140);
});
document.addEventListener("pointerout", (ev) => {
  const cite = ev.target.closest && ev.target.closest("sup.cite");
  if (cite) hideCiteTip();
});
window.addEventListener("scroll", hideCiteTip, true);

/* 追问建议：答案下面一排"接着问"，点一下直接发出去 */
function renderFollowups(div, list) {
  if (!list || !list.length) return;
  const slot = div.querySelector(".feedback-slot");
  if (!slot) return;
  const box = document.createElement("div");
  box.className = "followups";
  box.innerHTML =
    '<span class="fu-label">接着问</span>' +
    list.map((t) => `<button type="button">${escapeHtml(t)}</button>`).join("");
  box.querySelectorAll("button").forEach((btn, i) => {
    btn.onclick = () => {
      box.remove();
      // 带上这条回答的编号：后端顺着它用过的资料往下讲，不重新检索，
      // 也就不会出现"点个追问反而说库里没有"的尴尬
      sendQuestion(list[i], div._msgId);
    };
  });
  slot.parentNode.insertBefore(box, slot);
}

/* 引用角标 → 展开出处并高亮定位 */
$("#messages").addEventListener("click", (ev) => {
  const cite = ev.target.closest("sup.cite");
  if (!cite) return;
  const msg = cite.closest(".msg");
  const wrap = msg && msg.querySelector(".sources");
  if (!wrap) return;
  wrap.classList.add("open");
  wrap.querySelector(".sources-toggle").setAttribute("aria-expanded", "true");
  const card = wrap.querySelector(`.source-card[data-index="${cite.dataset.n}"]`);
  if (!card) return;
  setTimeout(() => {
    card.scrollIntoView({ behavior: reducedMotion ? "auto" : "smooth", block: "center" });
    card.classList.remove("flash");
    void card.offsetWidth;
    card.classList.add("flash");
  }, reducedMotion ? 0 : 190);
});

function renderFeedback(div, messageId, answer) {
  const slot = div.querySelector(".feedback-slot");
  slot.innerHTML = `<div class="feedback">
    <button data-r="1" type="button" title="有用" aria-label="有用">${ICON.up}</button>
    <button data-r="-1" type="button" title="没用" aria-label="没用">${ICON.down}</button>
    <button class="copy-btn" type="button" title="复制回答" aria-label="复制回答">${ICON.copy}</button></div>`;
  slot.querySelectorAll("button[data-r]").forEach((btn) => {
    btn.onclick = async () => {
      try {
        await api(`/api/messages/${messageId}/feedback`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ rating: Number(btn.dataset.r) }),
        });
        slot.querySelectorAll("button").forEach((b) => b.classList.remove("chosen"));
        btn.classList.add("chosen");
      } catch (e) { toast("反馈失败：" + e.message, true); }
    };
  });
  const copyBtn = slot.querySelector(".copy-btn");
  copyBtn.onclick = async () => {
    try {
      await navigator.clipboard.writeText(answer || div.querySelector(".content").textContent.trim());
      copyBtn.classList.add("done");
      toast("已复制回答");
      setTimeout(() => copyBtn.classList.remove("done"), 1600);
    } catch (e) { toast("复制失败，请手动选中", true); }
  };
}

/* 发送按钮在"发送/停止"之间切换：同一颗钮、同一个位置，只换图标和提示 */
function setSendMode(on) {
  const btn = $("#send-btn");
  btn.classList.toggle("stop", on);
  btn.innerHTML = on ? ICON.stop : ICON.send;
  btn.title = on ? "停止生成（Enter）" : "发送（Enter）";
  btn.setAttribute("aria-label", on ? "停止生成" : "发送");
}

/* ---------- 发送（SSE） ---------- */
async function sendQuestion(question, followupFrom) {
  if (state.sending || !question.trim()) return;
  state.sending = true;
  state.abort = new AbortController();
  // 一次性标识：服务端用它认领这条流，点停止时才停得掉
  state.requestId = "r" + Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
  setSendMode(true);
  const hint = document.querySelector(".empty-hint");
  if (hint) hint.remove();

  addUserMsg(question);
  const div = addAssistantMsg();
  const contentEl = div.querySelector(".content");
  let answer = "";
  let stopped = false;   // 这一轮是"用户按停"而不是正常结束

  const paint = () => {
    contentEl.innerHTML = renderContent(answer) + '<span class="caret"></span>';
    scrollBottom();
  };

  try {
    const resp = await api("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question,
        conversation_id: state.convId,
        // 选中的分类；空数组 = 全库
        categories: [...state.scope],
        request_id: state.requestId,
        followup_from: followupFrom || null,
      }),
      signal: state.abort.signal,
    });
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split("\n\n");
      buffer = parts.pop();
      for (const part of parts) {
        const line = part.trim();
        if (!line.startsWith("data:")) continue;
        const evt = JSON.parse(line.slice(5));
        if (evt.type === "sources") {
          renderRewrite(div, evt.rewritten);
          if (evt.refused && !(evt.clarify || []).length) div.classList.add("refused");
          renderSources(div, evt.sources);
          renderClarify(div, evt.clarify);
        } else if (evt.type === "delta") {
          answer += evt.text;
          paint();
        } else if (evt.type === "validation") {
          renderAudit(div, evt.result);
        } else if (evt.type === "error") {
          answer += "\n\n[出错] " + evt.message;
          paint();
          toast("大模型调用失败", true);
          if (evt.action === "settings") renderFix(div);
        } else if (evt.type === "done") {
          state.convId = evt.conversation_id;
          stopped = !!evt.stopped;
          if (stopped) {
            // 答案被按停时，末尾那枚"这一轮答完了"的校验徽章就不该出现
            const audit = div.querySelector(".audit");
            if (audit) audit.remove();
          }
          contentEl.innerHTML =
            renderContent(answer) +
            (evt.stopped ? '<span class="stopped-hint">■ 已停止生成</span>' : "");
          // 记下这条回答的编号：下面那排「接着问」点下去要带着它走
          div._msgId = evt.message_id;
          renderFeedback(div, evt.message_id, answer);
          renderFollowups(div, evt.followups);
          loadConversations();
        }
      }
    }
    // 流结束后的收尾要带上"停止"标记：上面 done 里写过一次，这里会把整段重画，
    // 漏了这一步，用户按停后那行小字就没了
    contentEl.innerHTML =
      (answer ? renderContent(answer) : "（未收到回答）") +
      (stopped ? '<span class="stopped-hint">■ 已停止生成</span>' : "");
    if (answer.includes("[出错]")) renderFix(div);
  } catch (e) {
    if (e.name === "AbortError") {
      // 主动停的，不是出错：保留已经写出来的部分，也不弹红条
      contentEl.innerHTML =
        renderContent(answer || "（已停止生成）") + '<span class="stopped-hint">■ 已停止生成</span>';
      div.classList.add("stopped");
      loadConversations();
    } else {
      contentEl.innerHTML = renderContent("请求失败：" + e.message);
      toast("请求失败：" + e.message, true);
    }
  } finally {
    state.sending = false;
    state.abort = null;
    state.requestId = null;
    // 兜底断开用的计时器必须在这里清掉：它记的是"3 秒后中断"，
    // 忘了清就会在下一轮提问时把新的一条流掐断
    if (state.stopTimer) {
      clearTimeout(state.stopTimer);
      state.stopTimer = null;
    }
    setSendMode(false);
    scrollBottom();
  }
}

/* 停止生成：先请服务端别写了（它能立刻跳出），3 秒还没收尾才强行断开前端 */
async function stopGenerating() {
  if (!state.sending) return;
  const rid = state.requestId;
  // 服务端一般几毫秒内就跳出并补发 done；这个计时器只是"万一它不理我"的退路
  state.stopTimer = setTimeout(() => {
    if (state.sending && state.abort) state.abort.abort();
  }, 3000);
  try {
    await api("/api/chat/stop", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ request_id: rid }),
    });
    toast("已停止生成");
  } catch (e) {
    clearTimeout(state.stopTimer);
    state.stopTimer = null;
    if (state.abort) state.abort.abort();
  }
}

const questionEl = $("#question");
const autoGrow = () => {
  questionEl.style.height = "auto";
  questionEl.style.height = Math.min(questionEl.scrollHeight, 140) + "px";
};
questionEl.addEventListener("input", autoGrow);

/* ---------- 语音输入 ----------
   用浏览器自带的语音识别（Edge / Chrome / 安卓 Chrome 都有）。
   好处是不用配 Key、不用装东西；代价是要联网，识别在浏览器厂商那边完成。
   识别结果直接写进输入框，用户还能改错字。 */
const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
const micBtn = $("#mic-btn");
const micHint = document.createElement("div");
micHint.className = "listening-hint";
micHint.hidden = true;
micHint.innerHTML =
  '<span class="bars"><i></i><i></i><i></i><i></i></span><span>正在听，直接说话就行</span>';
$(".composer-wrap").insertBefore(micHint, $("#chat-form"));

let recog = null;
let micWatch = null;

function setListening(on) {
  micBtn.classList.toggle("rec", on);
  $(".composer").classList.toggle("listening", on);
  micHint.hidden = !on;
  questionEl.placeholder = on ? "正在听…" : "输入问题…";
  if (!on && micWatch) {
    clearTimeout(micWatch);
    micWatch = null;
  }
}

function stopMic() {
  if (recog) {
    try {
      recog.stop();
    } catch (e) { /* 已经在停 */ }
  }
  setListening(false);
}

function micErrorText(code) {
  switch (code) {
    case "not-allowed":
    case "service-not-allowed":
      return "没拿到麦克风权限：看窗口上方有没有弹出「使用麦克风」的询问，点「允许」；或到 Windows 设置 → 隐私和安全性 → 麦克风，打开「让桌面应用访问麦克风」";
    case "audio-capture":
      return "找不到麦克风，检查一下设备有没有接好";
    case "network":
      return "语音识别需要联网，检查网络后再试（也可以直接打字）";
    case "no-speech":
      return "没听到声音，靠近麦克风再说一次";
    case "aborted":
      return "";
    default:
      return "语音识别没成功（" + code + "），可以直接打字";
  }
}

function startMic() {
  if (!SpeechRec) {
    toast("这个浏览器不支持语音输入，换成 Edge 或 Chrome 打开知问", true);
    return;
  }
  if (recog) return;
  const base = questionEl.value.trim() ? questionEl.value.replace(/\s+$/, "") + " " : "";
  const r = new SpeechRec();
  r.lang = "zh-CN";
  r.continuous = true;
  r.interimResults = true;
  r.maxAlternatives = 1;

  r.onresult = (ev) => {
    let text = "";
    for (let i = 0; i < ev.results.length; i += 1) text += ev.results[i][0].transcript;
    questionEl.value = base + text;
    autoGrow();
  };
  r.onerror = (ev) => {
    const tip = micErrorText(ev.error);
    if (tip) toast(tip, true);
    if (ev.error === "not-allowed" || ev.error === "service-not-allowed") micBtn.classList.add("nosupport");
  };
  r.onend = () => {
    recog = null;
    setListening(false);
    if (!questionEl.value.trim()) questionEl.focus();
  };

  recog = r;
  try {
    r.start();
    setListening(true);
    // 兜底：最长听 40 秒，免得忘了关一直占着麦克风
    micWatch = setTimeout(stopMic, 40000);
  } catch (e) {
    recog = null;
    setListening(false);
    toast("麦克风启动失败：" + e.message, true);
  }
}

micBtn.addEventListener("click", () => {
  if (!SpeechRec) {
    micBtn.classList.add("nosupport");
    toast("这个浏览器不支持语音输入，换成 Edge 或 Chrome 打开知问", true);
    return;
  }
  if (recog) stopMic();
  else startMic();
});
if (!SpeechRec) {
  micBtn.classList.add("nosupport");
  micBtn.title = "当前浏览器不支持语音输入";
}
$("#chat-form").onsubmit = (ev) => {
  ev.preventDefault();
  // 正在生成时，这颗钮是「停止」；回车也一样
  if (state.sending) { stopGenerating(); return; }
  const q = questionEl.value;
  questionEl.value = "";
  questionEl.style.height = "auto";
  sendQuestion(q);
};
questionEl.addEventListener("keydown", (ev) => {
  if (ev.key === "Enter" && !ev.shiftKey) {
    ev.preventDefault();
    $("#chat-form").requestSubmit();
  }
});

/* 带问题直达：?q=示例必利的用法用量 —— 便于把某个问题分享给别人 */
const presetQuestion = new URLSearchParams(location.search).get("q");
if (presetQuestion) {
  sendQuestion(presetQuestion);
}

/* ---------- 会话 ---------- */
async function loadConversations() {
  try {
    const resp = await api("/api/conversations");
    const convs = await resp.json();
    const ul = $("#conv-list");
    ul.innerHTML = "";
    convs.forEach((c) => {
      const li = document.createElement("li");
      li.className = c.id === state.convId ? "active" : "";
      li.innerHTML = `<span class="conv-title" title="${escapeHtml(c.title)}">${escapeHtml(c.title)}</span>
        <button class="conv-del" type="button" title="删除这个对话" aria-label="删除对话">${ICON.trash}</button>`;
      li.querySelector(".conv-title").onclick = () => { openConversation(c.id); closeDrawer(); };
      li.querySelector(".conv-del").onclick = async (ev) => {
        ev.stopPropagation();
        const yes = await confirmDialog({
          title: "删除这个对话？",
          text: `「${c.title}」的问答记录会一起删除，知识库资料不受影响。`,
        });
        if (!yes) return;
        try {
          await api(`/api/conversations/${c.id}`, { method: "DELETE" });
          if (state.convId === c.id) startNewChat();
          toast("已删除对话");
          loadConversations();
        } catch (e) { toast("删除失败：" + e.message, true); }
      };
      ul.appendChild(li);
    });
  } catch (e) {}
}
async function openConversation(id) {
  state.convId = id;
  clearMessages();
  const resp = await api(`/api/conversations/${id}/messages`);
  const msgs = await resp.json();
  msgs.forEach((m) => {
    if (m.role === "user") { addUserMsg(m.content); }
    else {
      const div = addAssistantMsg();
      div.querySelector(".content").innerHTML = renderContent(m.content);
      renderSources(div, m.sources);
      renderFeedback(div, m.id, m.content);
    }
  });
  loadConversations();
}
function startNewChat() {
  state.convId = null;
  $("#messages").innerHTML = heroHTML;
  bindExamples($("#messages"));
  loadHeroExamples();   // 恢复的是静态骨架，问题要按当前库重新贴一遍
  loadConversations();
}
$("#new-chat").onclick = () => { startNewChat(); closeDrawer(); };

/* ---------- 分类与检索范围 ---------- */
const catLabel = (c) => (c && c.trim()) || "未分类";

async function loadCategories() {
  try {
    const resp = await api("/api/documents/categories");
    state.categories = await resp.json();
  } catch (e) { state.categories = []; }
  // 选中的分类若已被清空或改名，从范围里剔掉
  const names = new Set(state.categories.map((c) => c.name));
  [...state.scope].forEach((n) => { if (!names.has(n)) state.scope.delete(n); });
  renderScope();
  renderCategoryOptions();
}

function renderScope() {
  const bar = $("#scope-bar");
  // 全库只有「未分类」时，范围选择没有意义，整条收起来
  const meaningful = state.categories.some((c) => c.name);
  bar.hidden = !meaningful;
  if (!meaningful) {
    state.scope.clear();
    closeScopePanel();
    return;
  }
  updateScopeSummary();
  renderScopeList();
}

function updateScopeSummary() {
  const total = state.categories.reduce((sum, c) => sum + c.count, 0);
  const n = state.scope.size;
  const sum = $("#scope-summary");
  const pip = $("#scope-pip");
  const trig = $("#scope-toggle");
  if (!n) {
    sum.textContent = `全部 · ${total} 份`;
  } else if (n === 1) {
    const only = [...state.scope][0];
    const c = state.categories.find((x) => x.name === only);
    sum.textContent = `${catLabel(only)} · ${c ? c.count : 0} 份`;
  } else {
    const c = state.categories
      .filter((x) => state.scope.has(x.name))
      .reduce((s, x) => s + x.count, 0);
    sum.textContent = `${n} 个分类 · ${c} 份`;
  }
  trig.classList.toggle("has-sel", n > 0);
  pip.textContent = String(n);
}

/* 面板里的列表：网格排布，多了就在面板里滚，不会把范围条撑成一条长龙 */
function renderScopeList() {
  const list = $("#scope-list");
  const total = state.categories.reduce((sum, c) => sum + c.count, 0);
  const kw = ($("#scope-search").value || "").trim().toLowerCase();
  const items = state.categories.filter(
    (c) => !kw || catLabel(c.name).toLowerCase().includes(kw)
  );

  let html = "";
  if (!kw) {
    html += `
      <button type="button" class="scope-item all" data-cat="__all__"
        aria-pressed="${state.scope.size ? "false" : "true"}"
        title="不限定，整库一起找">
        <span class="box">${ICON.check}</span>
        <span class="nm">全部资料</span>
        <span class="ct">${total}</span>
      </button>`;
  }
  html += items.map((c) => `
    <button type="button" class="scope-item" data-cat="${escapeHtml(c.name)}"
      aria-pressed="${state.scope.has(c.name)}"
      title="${state.scope.has(c.name) ? "取消" : "只在这类里找"}：${escapeHtml(catLabel(c.name))}">
      <span class="box">${ICON.check}</span>
      <span class="nm">${escapeHtml(catLabel(c.name))}</span>
      <span class="ct">${c.count}</span>
    </button>`).join("");

  if (!items.length) {
    html += `<p class="scope-empty">没有叫「${escapeHtml(kw)}」的分类</p>`;
  }
  list.innerHTML = html;
}

function toggleScope(name) {
  if (name === "__all__") {
    if (!state.scope.size) { closeScopePanel(); return; }
    state.scope.clear();
    renderScope();
    toast("已恢复全库检索");
    return;
  }
  if (state.scope.has(name)) state.scope.delete(name);
  else state.scope.add(name);
  renderScope();
}

function openScopePanel() {
  const panel = $("#scope-panel");
  const trig = $("#scope-toggle");
  if (!panel.hidden) return;
  panel.hidden = false;
  trig.setAttribute("aria-expanded", "true");
  $("#scope-search").value = "";
  renderScopeList();
  setTimeout(() => { $("#scope-search").focus({ preventScroll: true }); }, 20);
}

function closeScopePanel() {
  const panel = $("#scope-panel");
  if (!panel || panel.hidden) return;
  panel.hidden = true;
  $("#scope-toggle").setAttribute("aria-expanded", "false");
}

$("#scope-toggle").onclick = (ev) => {
  ev.stopPropagation();
  if ($("#scope-panel").hidden) openScopePanel(); else closeScopePanel();
};
$("#scope-list").onclick = (ev) => {
  const btn = ev.target.closest(".scope-item");
  if (btn) toggleScope(btn.dataset.cat);
};
$("#scope-search").oninput = renderScopeList;
$("#scope-search").onkeydown = (ev) => {
  if (ev.key === "Escape") { ev.preventDefault(); closeScopePanel(); $("#scope-toggle").focus(); }
  // 搜到一个就回车选中，省得再点一下
  if (ev.key === "Enter") {
    ev.preventDefault();
    const first = $("#scope-list .scope-item:not(.all)");
    if (first) toggleScope(first.dataset.cat);
  }
};
$("#scope-clear").onclick = () => {
  if (!state.scope.size) { closeScopePanel(); return; }
  state.scope.clear();
  renderScope();
};
document.addEventListener("click", (ev) => {
  if (!ev.target.closest("#scope-bar")) closeScopePanel();
});

function renderCategoryOptions() {
  // 以前这里是给浏览器原生 datalist 喂候选，现在换成了自绘浮层，
  // 候选直接从 state.categories 取，这里留空即可（保留函数名免得到处改调用）。
}

/* ---------- 知识库 ---------- */
const FILE_BADGE = {
  pdf: "PDF", docx: "DOCX", pptx: "PPTX", xlsx: "XLSX", xlsm: "XLSX", csv: "CSV",
  png: "图片", jpg: "图片", jpeg: "图片", bmp: "图片", webp: "图片", tif: "图片", tiff: "图片",
};
function badgeOf(name) {
  const ext = (name.split(".").pop() || "").toLowerCase();
  return FILE_BADGE[ext] || (ext === "md" || ext === "markdown" ? "MD" : "TXT");
}

async function loadDocs() {
  const resp = await api("/api/documents");
  state.docs = await resp.json();
  $("#docs-count").textContent = state.docs.length ? String(state.docs.length).padStart(2, "0") : "";
  $("#clear-docs").hidden = !state.docs.length;
  renderDocs();
  await loadCategories();
}

/* 分类折叠：只记住"哪几组是展开的"，默认全收起，页面先给一张目录
   而不是一长条文件；点分类名展开，再点收起，状态下次打开还在。 */
const FOLD_KEY = "knowask_fold_open";
let foldOpen = new Set();
try { foldOpen = new Set(JSON.parse(localStorage.getItem(FOLD_KEY) || "[]")); } catch (e) { foldOpen = new Set(); }
function saveFold() {
  try { localStorage.setItem(FOLD_KEY, JSON.stringify([...foldOpen])); } catch (e) {}
}
function groupKeys() {
  return [...new Set(state.docs.map((d) => d.category || ""))];
}
function syncFoldAll() {
  const btn = $("#fold-all");
  if (!btn) return;
  btn.hidden = !state.docs.length;
  const keys = groupKeys();
  const allOpen = keys.length > 0 && keys.every((k) => foldOpen.has(k));
  btn.textContent = allOpen ? "收起全部" : "展开全部";
  btn.title = allOpen ? "把每个分类都收起来" : "把每个分类都展开";
}

function renderDocs() {
  const box = $("#docs-groups");
  box.innerHTML = "";
  if (!state.docs.length) {
    box.innerHTML = `<p class="docs-empty">EMPTY · 还没有资料。把手册、流程、合同、报表拖进来就能问。</p>`;
    syncFoldAll();
    return;
  }
  // 按分类归组：文档多的排前面，未分类垫底
  const groups = new Map();
  state.docs.forEach((d) => {
    const k = d.category || "";
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(d);
  });
  const keys = [...groups.keys()].sort((a, b) => {
    if (a === "" && b !== "") return 1;
    if (b === "" && a !== "") return -1;
    const diff = groups.get(b).length - groups.get(a).length;
    if (diff) return diff;
    return a.localeCompare(b, "zh");   // 数量相同按名字，顺序才不会跳
  });
  let idx = 0;
  let gid = 0;
  keys.forEach((key) => {
    const items = groups.get(key);
    const open = foldOpen.has(key);
    gid += 1;
    const bodyId = `doc-group-body-${gid}`;
    const group = document.createElement("section");
    group.className = "doc-group" + (open ? " open" : "");
    const ul = document.createElement("ul");
    ul.className = "docs-list";
    ul.id = bodyId;
    ul.innerHTML = items.map((d) => {
      idx += 1;
      const note = (d.note || "").trim();
      return `
      <li class="doc-row reveal" data-id="${d.id}" style="--i:${Math.min(idx, 12)}">
        <span class="doc-idx">${String(idx).padStart(2, "0")}</span>
        <span class="doc-badge">${badgeOf(d.name)}</span>
        <div class="doc-main">
          <div class="doc-name">
            <button type="button" class="doc-name-link" title="点击用系统默认程序打开">${escapeHtml(d.name)}</button>
          </div>
          <div class="doc-meta">${escapeHtml(d.source)} · ${fmtSize(d.size)} · ${d.chunk_count} 块 · ${d.created_at.replace("T", " ")}</div>
          <div class="doc-note-line${note ? "" : " empty"}" role="button" tabindex="0"
            title="${note ? "点击修改备注" : "点一下写个备注，问答时大模型会看到"}">
            <span class="n-tag">备注</span>
            <span class="n-text">${note ? escapeHtml(note) : "写一句，帮模型认准这份资料"}</span>
          </div>
        </div>
        <span class="doc-cat-wrap">
          <button class="doc-cat${key ? "" : " none"}" type="button" title="点击修改分类">${escapeHtml(catLabel(key))}</button>
        </span>
        <div class="doc-actions">
          <button class="act-btn open" type="button" title="打开原件">${ICON.open}</button>
          <button class="act-btn rename" type="button" title="重命名">${ICON.pen}</button>
          <button class="act-btn note${note ? " note-set" : ""}" type="button" title="${note ? "改备注" : "写备注"}">${ICON.note}</button>
          <button class="del-btn" type="button" title="删除文档" aria-label="删除 ${escapeHtml(d.name)}">${ICON.trash}</button>
        </div>
      </li>`;
    }).join("");
    const head = document.createElement("button");
    head.type = "button";
    head.className = "doc-group-head";
    head.setAttribute("aria-expanded", String(open));
    head.setAttribute("aria-controls", bodyId);
    head.title = open ? "点一下收起这组" : "点一下展开这组";
    head.innerHTML = `
      <svg class="fold-caret" viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><path d="M9 6l6 6-6 6" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>
      <span class="doc-group-name">${escapeHtml(catLabel(key))}</span>
      <span class="doc-group-count">${items.length}</span>
      <span class="doc-group-line"></span>
      <span class="doc-group-hint">展开</span>`;
    head.onclick = () => {
      const next = !group.classList.contains("open");
      group.classList.toggle("open", next);
      head.setAttribute("aria-expanded", String(next));
      head.title = next ? "点一下收起这组" : "点一下展开这组";
      if (next) foldOpen.add(key); else foldOpen.delete(key);
      saveFold();
      syncFoldAll();
    };
    const bodyWrap = document.createElement("div");
    bodyWrap.className = "doc-group-body";
    bodyWrap.appendChild(ul);
    group.append(head, bodyWrap);
    box.appendChild(group);

    ul.querySelectorAll(".doc-row").forEach((li) => {
      const doc = items.find((d) => String(d.id) === li.dataset.id);
      li.querySelector(".doc-name-link").onclick = () => openDoc(doc);
      li.querySelector(".doc-cat").onclick = () => startCatEdit(li, doc);
      li.querySelector(".act-btn.open").onclick = () => openDoc(doc);
      li.querySelector(".act-btn.rename").onclick = () => startRename(li, doc);
      li.querySelector(".act-btn.note").onclick = () => startNoteEdit(li, doc);
      li.querySelector(".doc-note-line").onclick = () => startNoteEdit(li, doc);
      li.querySelector(".del-btn").onclick = async () => {
        const yes = await confirmDialog({
          title: "删除这份资料？",
          text: `「${doc.name}」的 ${doc.chunk_count} 个检索块会一起移除，之后不再被检索到。`,
        });
        if (!yes) return;
        try {
          await api(`/api/documents/${doc.id}`, { method: "DELETE" });
          toast(`已删除：${doc.name}`);
          loadDocs();
          loadHeroExamples();   // 被删掉的那份可能正是主界面问题的来源
          if (dg.loaded) dgLoad(true);
        } catch (e) { toast("删除失败：" + e.message, true); }
      };
    });
  });
  observeReveals(box);
  syncFoldAll();
}

/* 行内改分类：点徽章 → 变成输入框 → 回车提交，Esc 取消 */
function startCatEdit(li, doc) {
  const wrap = li.querySelector(".doc-cat-wrap");
  wrap.innerHTML = `<input class="cat-edit" maxlength="64"
    value="${escapeHtml(doc.category || "")}" placeholder="未分类" aria-label="分类">`;
  const input = wrap.querySelector("input");
  bindCategoryCombo(input, true);
  input.focus();
  input.select();
  let done = false;
  const commit = async () => {
    if (done) return;
    done = true;
    const value = input.value.trim();
    if (value === (doc.category || "")) { renderDocs(); return; }
    try {
      await api(`/api/documents/${doc.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ category: value }),
      });
      toast(value ? `已移动到「${value}」` : "已移出分类");
      if (value) { foldOpen.add(value); saveFold(); }   // 挪到哪一组就展开哪一组
      loadDocs();
    } catch (e) { toast("改分类失败：" + e.message, true); renderDocs(); }
  };
  input.onblur = commit;
  input.onkeydown = (ev) => {
    if (ev.key === "Enter") { ev.preventDefault(); commit(); }
    if (ev.key === "Escape") { ev.preventDefault(); done = true; renderDocs(); }
  };
}

/* 用系统默认程序打开原件；打不开就退成"下载一份"，不让用户卡住 */
async function openDoc(doc) {
  try {
    await api(`/api/documents/${doc.id}/open`, { method: "POST" });
    toast(`已打开：${doc.name}`);
  } catch (e) {
    if (/打不开|不存在|移走/.test(e.message)) {
      toast(e.message, true);
      return;
    }
    try {
      const resp = await api(`/api/documents/${doc.id}/file`);
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = doc.name;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 4000);
      toast("没法直接打开，已下载一份到「下载」文件夹");
    } catch (e2) {
      toast("打不开这份文件：" + e2.message, true);
    }
  }
}

/* 行内改名：扩展名不用写，后端会补回来 */
function startRename(li, doc) {
  const box = li.querySelector(".doc-name");
  box.innerHTML = `<input class="row-edit" maxlength="200" aria-label="文件名"
    value="${escapeHtml(doc.name.replace(/\.[^.]+$/, ""))}"
    placeholder="${escapeHtml(doc.name)}">`;
  const hint = document.createElement("div");
  hint.className = "edit-hint";
  hint.textContent = "回车保存 · Esc 取消（扩展名自动保留）";
  li.querySelector(".doc-main").appendChild(hint);
  const input = box.querySelector("input");
  input.focus();
  input.select();
  let done = false;
  const commit = async () => {
    if (done) return;
    done = true;
    const raw = input.value.trim();
    if (!raw || raw === doc.name.replace(/\.[^.]+$/, "")) { renderDocs(); return; }
    try {
      const resp = await api(`/api/documents/${doc.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: raw }),
      });
      const out = await resp.json();
      toast(`已改名为：${out.name || raw}`);
      loadDocs();
    } catch (e) { toast("改名失败：" + e.message, true); renderDocs(); }
  };
  input.onblur = commit;
  input.onkeydown = (ev) => {
    if (ev.key === "Enter") { ev.preventDefault(); commit(); }
    if (ev.key === "Escape") { ev.preventDefault(); done = true; renderDocs(); }
  };
}

/* 备注：一句话，人和模型都看得到；不写也不影响任何东西 */
function startNoteEdit(li, doc) {
  if (li.querySelector(".row-edit.note")) return;
  const line = li.querySelector(".doc-note-line");
  const input = document.createElement("input");
  input.className = "row-edit note";
  input.maxLength = 500;
  input.value = doc.note || "";
  input.placeholder = "例如：2026 版，作废 2024 版";
  input.setAttribute("aria-label", "资料备注");
  line.replaceWith(input);
  input.focus();
  input.select();
  let done = false;
  const commit = async () => {
    if (done) return;
    done = true;
    const v = input.value.trim();
    if (v === (doc.note || "")) { renderDocs(); return; }
    try {
      await api(`/api/documents/${doc.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ note: v }),
      });
      doc.note = v;
      toast(v ? "备注已保存，问答时会一起交给模型" : "备注已清空");
      renderDocs();
    } catch (e) { toast("保存备注失败：" + e.message, true); renderDocs(); }
  };
  input.onblur = commit;
  input.onkeydown = (ev) => {
    if (ev.key === "Enter") { ev.preventDefault(); commit(); }
    if (ev.key === "Escape") { ev.preventDefault(); done = true; renderDocs(); }
  };
}

$("#clear-docs").onclick = async () => {
  const n = state.docs.length;
  const yes = await confirmDialog({
    title: "清空知识库？",
    text: `${n} 份资料会被全部移除，问答将只能回答"资料未提及"。此操作不可撤销。`,
    ok: "全部删除",
  });
  if (!yes) return;
  try {
    await api("/api/documents", { method: "DELETE" });
    state.scope.clear();
    toast("知识库已清空");
    loadDocs();
  } catch (e) { toast("清空失败：" + e.message, true); }
};

/* 展开 / 收起全部：一次只做一件事，按钮文案直接告诉用户下一次会怎样 */
$("#fold-all").onclick = () => {
  const keys = groupKeys();
  const allOpen = keys.length > 0 && keys.every((k) => foldOpen.has(k));
  keys.forEach((k) => { if (allOpen) foldOpen.delete(k); else foldOpen.add(k); });
  saveFold();
  renderDocs();
};

function queueRow(name, category, size) {
  const li = document.createElement("li");
  li.className = "up-row";
  li.dataset.size = String(size || 0);
  li.innerHTML = `<span class="up-name">${escapeHtml(name)}</span>
    ${category ? `<span class="up-cat">${escapeHtml(category)}</span>` : ""}
    <span class="up-bar"><i></i></span><span class="up-state">排队中</span>`;
  $("#upload-queue").appendChild(li);
  return li;
}

function setProgress(row, ratio) {
  const bar = row.querySelector(".up-bar i");
  if (!bar) return;
  bar.style.animation = "none";
  bar.style.width = Math.max(2, Math.round(Math.min(1, ratio) * 100)) + "%";
}

/* 一个文件一个请求：进度条是它自己的，失败也不牵连别的文件 */
function uploadOne(file, category, row) {
  return new Promise((resolve) => {
    const stateEl = row.querySelector(".up-state");
    const big = file.size > 20 * 1024 * 1024;
    const fd = new FormData();
    fd.append("files", file);
    if (category) fd.append("category", category);

    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/documents");
    xhr.setRequestHeader("X-Access-Token", token());
    xhr.responseType = "json";

    xhr.upload.onprogress = (e) => {
      if (!e.lengthComputable) return;
      const r = e.loaded / e.total;
      setProgress(row, r);
      stateEl.textContent = r < 1 ? `上传 ${Math.round(r * 100)}%` : (big ? "解析中…" : "解析中");
    };
    xhr.upload.onload = () => {
      setProgress(row, 1);
      // 大文件解析要几十秒，先把"还要等"说明白，别让人以为卡死
      stateEl.textContent = big ? "解析中…（大文件慢一些）" : "解析中";
    };
    xhr.onload = () => {
      const body = xhr.response || {};
      const item = (body.items || [])[0];
      if (xhr.status >= 300 || !item) {
        row.classList.add("err");
        stateEl.textContent = (item && item.error) || (body.detail || `上传失败（${xhr.status}）`);
        stateEl.title = stateEl.textContent;
        resolve({ ok: false, error: stateEl.textContent });
      } else if (item.ok) {
        row.classList.add("ok");
        setProgress(row, 1);
        stateEl.textContent = (item.replaced ? "已更新 · " : "已入库 · ") + item.chunk_count + " 块";
        setTimeout(() => row.remove(), 2600);
        resolve({ ok: true, item });
      } else {
        row.classList.add("err");
        stateEl.textContent = item.error;
        stateEl.title = item.error;
        resolve({ ok: false, error: item.error });
      }
    };
    xhr.onerror = () => {
      row.classList.add("err");
      stateEl.textContent = "连接中断，请再试一次";
      resolve({ ok: false, error: "连接中断" });
    };
    xhr.send(fd);
  });
}

async function uploadFiles(fileList) {
  const files = Array.from(fileList || []);
  if (!files.length) return;
  const category = ($("#upload-category").value || "").trim();
  const rows = files.map((f) => queueRow(f.name, category, f.size));
  let ok = 0;
  let fail = 0;
  let firstErr = "";
  for (let i = 0; i < files.length; i++) {
    const row = rows[i];
    if (files.length > 1) row.querySelector(".up-state").textContent = `排队 ${i + 1}/${files.length}`;
    const r = await uploadOne(files[i], category, row);
    if (r.ok) ok += 1;
    else {
      fail += 1;
      if (!firstErr) firstErr = r.error || "未知原因";
    }
  }
  if (ok) toast(`已入库 ${ok} 份${category ? `到「${category}」` : ""}${fail ? `，${fail} 份失败` : ""}`, false);
  else if (fail) toast("上传失败：" + firstErr, true);
  if (ok && category) { foldOpen.add(category); saveFold(); }   // 刚传完就展开那一组，让人看见结果
  loadDocs();
  if (ok) { loadHeroExamples(); setTimeout(() => dgLoad(true), 800); }   // 新资料会自己进解读队列
}

const dz = $("#dropzone");
dz.onclick = () => $("#file-input").click();
dz.onkeydown = (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); $("#file-input").click(); } };
$("#file-input").onchange = (ev) => { uploadFiles(ev.target.files); ev.target.value = ""; };
["dragenter", "dragover"].forEach((t) =>
  dz.addEventListener(t, (ev) => { ev.preventDefault(); dz.classList.add("drag"); }));
["dragleave", "drop"].forEach((t) =>
  dz.addEventListener(t, (ev) => { ev.preventDefault(); dz.classList.remove("drag"); }));
dz.addEventListener("drop", (ev) => uploadFiles(ev.dataTransfer.files));
// 拖到页面别处别让浏览器直接打开文件
["dragover", "drop"].forEach((t) =>
  addEventListener(t, (ev) => { if (!dz.contains(ev.target)) ev.preventDefault(); }));

/* 分类输入框：回车直接去选文件，省一次点击 */
const uploadCat = $("#upload-category");
uploadCat.addEventListener("keydown", (ev) => {
  if (ev.key === "Enter") { ev.preventDefault(); $("#file-input").click(); }
});
uploadCat.addEventListener("focus", () => {
  const has = state.categories.some((c) => c.name);
  uploadCat.placeholder = has
    ? "不填 = 未分类，可从已有分类里选"
    : "不填 = 未分类，可输入新分类";
});

/* ---------- 健康状态 ---------- */
async function refreshHealth() {
  try {
    const resp = await fetch("/api/health");
    const h = await resp.json();
    const badge = $("#mode-badge");
    const text = badge.querySelector(".badge-text");
    const gear = $("#settings-btn");
    badge.classList.remove("mock");
    if (h.llm_mode === "mock") {
      badge.classList.add("mock");
      text.textContent = "DEMO";
      badge.title = "演示模式：还没连接大模型，回答是检索摘要。点右上角齿轮去设置。";
      gear.classList.remove("configured");
    } else {
      const short = (h.model || "").split("/").pop();
      text.textContent = short.length > 16 ? short.slice(0, 15) + "…" : short;
      badge.title = `${h.provider || ""} · ${h.model} · 思考档位 ${h.thinking}`;
      gear.classList.add("configured");
    }
    // 「关于」里那条路径要用真实位置：用户可能装在 C 盘、E 盘，甚至别的目录名
    if (h.library_dir) {
      const p = $("#about-path");
      if (p) p.textContent = h.library_dir;
    }
    return h;
  } catch (e) { return null; }
}

function fmtSize(bytes) {
  const n = Number(bytes) || 0;
  if (n <= 0) return "—";
  if (n < 1024 * 1024) return `${Math.max(1, Math.round(n / 1024))}KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)}MB`;
  return `${(n / 1024 / 1024 / 1024).toFixed(2)}GB`;
}

/* 上传区那句"支持什么/多大"由后端说了算，别在前端写死 */
async function loadFormats() {
  try {
    const resp = await api("/api/documents/formats");
    const f = await resp.json();
    const el = $("#dz-formats");
    if (el) el.textContent = `PDF · Word · PPT · Excel · CSV · 图片（自动识别文字） · 单文件 ≤ ${f.max_mb}MB（文本/CSV ≤ ${f.max_text_mb ?? 80}MB）· 可多选`;
  } catch (e) { /* 拿不到就保留默认文案 */ }
}

/* ============================================================
   外观：深色 / 明亮 + 国风水墨
   主题只是换一套 CSS 变量，不重排任何 DOM，所以切换是即时的。
   ============================================================ */
const THEME_KEY = "knowask_theme";
const ART_KEY = "knowask_art";

function setTheme(t) {
  if (t !== "light" && t !== "dark") t = "dark";
  document.documentElement.dataset.theme = t;
  try { localStorage.setItem(THEME_KEY, t); } catch (e) {}
  document.querySelectorAll("#theme-grid .theme-card").forEach((b) => {
    b.setAttribute("aria-checked", String(b.dataset.theme === t));
  });
}

/* ---------- 墨鲤：五条鱼，被鼠标惊到就摆尾窜走 ---------- */
const Ink = (() => {
  let raf = 0, running = false, last = 0, lastRipple = 0;
  const fish = [];
  const mouse = { x: -9999, y: -9999 };
  const wrapAngle = (a) => Math.atan2(Math.sin(a), Math.cos(a));

  // 鱼不是一张贴图在平移：每条鱼预先生成了 32 帧"摆尾"循环
  // （按列做行波位移，整条身子连续弯），这里用 canvas 按节奏放帧，
  // 受惊时放得快一倍 —— 身体是真的在扭，不是整张图在滑。
  const SPRITE = {
    b: { aspect: 305 / 440, count: 40 },   // 朱白锦鲤
    a: { aspect: 294 / 440, count: 40 },   // 淡赭锦鲤
  };
  const FRAMES = { a: [], b: [] };

  function loadFrames() {
    ["a", "b"].forEach((k) => {
      if (FRAMES[k].length) return;
      for (let i = 0; i < SPRITE[k].count; i++) {
        const im = new Image();
        im.src = `/art/koi-${k}-f${String(i).padStart(2, "0")}.webp`;
        FRAMES[k].push(im);
      }
    });
  }

  function drawFish(f) {
    const img = FRAMES[f.key][f.ki];
    if (!img || !img.complete || !img.naturalWidth) return;
    f.ctx.clearRect(0, 0, f.cv.width, f.cv.height);
    f.ctx.drawImage(img, 0, 0, f.cv.width, f.cv.height);
  }

  function place(f) {
    f.el.style.transform =
      `translate3d(${(f.x - f.w / 2).toFixed(1)}px, ${(f.y - f.h / 2).toFixed(1)}px, 0)`;
    if (f.body.dataset.dir !== String(f.dir)) {
      f.body.dataset.dir = String(f.dir);
      f.body.style.transform = f.dir < 0 ? "scaleX(-1)" : "scaleX(1)";
    }
  }

  function spawn(n) {
    const pond = $("#koi-pond");
    if (!pond) return;
    loadFrames();
    pond.innerHTML = "";
    fish.length = 0;
    const W = innerWidth;
    const top = Math.max(330, Math.round(innerHeight * 0.40));
    const bottom = Math.max(top + 160, innerHeight - 200);
    // 分层打散：别让五条鱼排成一条斜线溜过去
    const lane = [0.30, 0.74, 0.12, 0.58, 0.92, 0.44];
    for (let i = 0; i < n; i++) {
      const el = document.createElement("div");
      el.className = "koi";
      const key = i % 2 ? "a" : "b";
      const w = 128 + i * 24;              // 128→224，近大远小
      const h = Math.round(w * SPRITE[key].aspect);
      // 整条鱼都留在纸面上：左边不钻进侧栏，右边不被窗口切掉
      const l = 250 + w / 2, r = Math.max(l + 140, W - 120 - w / 2);
      el.style.width = w + "px";
      el.style.height = h + "px";
      el.innerHTML = `<div class="koi-body"><canvas class="koi-cv"></canvas></div>`;
      pond.appendChild(el);
      const body = el.firstElementChild;
      const cv = body.firstElementChild;
      cv.width = Math.round(w * 2);
      cv.height = Math.round(h * 2);
      const small = w < 160;
      // 起点横向随机，但要和已经放下的鱼拉开，不要开局就叠在一起
      let x = l + Math.random() * (r - l);
      let y = top + lane[i % lane.length] * (bottom - top) + (Math.random() - 0.5) * 30;
      for (let guard = 0; guard < 8; guard++) {
        const hit = fish.some((o) =>
          Math.abs(o.x - x) < (o.w + w) * 0.5 && Math.abs(o.y - y) < (o.h + h) * 0.6);
        if (!hit) break;
        x = l + Math.random() * (r - l);
        y = top + Math.random() * (bottom - top);
      }
      const f = {
        el, body, cv, ctx: cv.getContext("2d"), w, h, key,
        x, y,
        dir: Math.random() < 0.5 ? -1 : 1,
        // 小鱼窜得快、大鱼摆得稳，别一池子同一个速度
        base: (small ? 22 : 17) - w * 0.04 + Math.random() * 6,
        speed: 16,
        drift: (Math.random() < 0.5 ? -1 : 1) * (5 + Math.random() * 5),
        phase: Math.random() * 6.28,
        flee: 0,
        ki: Math.floor(Math.random() * SPRITE[key].count),
        acc: 0,
        ms: 62 + i * 4,                    // 每条鱼节奏略不同，不同步
      };
      fish.push(f);
      place(f);                            // 先摆好位置，避免第一帧堆在左上角
      drawFish(f);
    }
  }

  function ripple(x, y, big) {
    const box = $("#ink-ripples");
    if (!box) return;
    if (box.childElementCount > 12) box.firstElementChild.remove();
    const el = document.createElement("span");
    el.className = "ink-ripple" + (big ? " b" : "");
    el.style.left = x + "px";
    el.style.top = y + "px";
    el.addEventListener("animationend", () => el.remove(), { once: true });
    box.appendChild(el);
  }

  function onMove(ev) {
    mouse.x = ev.clientX;
    mouse.y = ev.clientY;
    const now = performance.now();
    if (now - lastRipple < 85) return;      // 节流：手再快也不会糊一屏
    lastRipple = now;
    ripple(ev.clientX, ev.clientY, false);
  }

  function onDown(ev) {
    ripple(ev.clientX, ev.clientY, true);
    setTimeout(() => ripple(ev.clientX, ev.clientY, true), 90);
    fish.forEach((f) => { f.flee = 1.2; });
  }

  function step(ts) {
    if (!running) return;
    const dt = Math.min(0.05, (ts - (last || ts)) / 1000);
    last = ts;
    const W = innerWidth, H = innerHeight;
    const top = Math.max(330, Math.round(H * 0.40)), bottom = Math.max(top + 140, H - 190);
    // 知识库那页全是表框和文件行，鱼游到上半页会糊住字：那页让它们沉到下三分之一
    const docsPage = document.body.dataset.page === "docs";
    const lo = docsPage ? Math.max(top, Math.round(H * 0.60)) : top;
    const hi = docsPage ? Math.max(lo + 90, H - 150) : bottom;

    for (const f of fish) {
      f.phase += dt * 0.7;
      if (f.flee > 0) f.flee -= dt;

      // 鼠标凑近就摆尾窜走：方向一定是"背对鼠标"，不是随机乱冲
      const dx = f.x - mouse.x, dy = f.y - mouse.y;
      const near = dx * dx + dy * dy < 170 * 170;
      if (near && f.flee <= 0) {
        f.flee = 1.15;
        f.dir = dx >= 0 ? 1 : -1;
        f.y += dy >= 0 ? 18 : -18;
        ripple(f.x, f.y, false);
      }

      if (f.flee > 0) f.speed += (f.base * 3 - f.speed) * Math.min(1, dt * 8);
      else {
        f.speed += (f.base - f.speed) * Math.min(1, dt * 1.6);
        if (Math.random() < dt / 26) f.dir *= -1;   // 没人打扰时偶尔自己掉头
      }

      f.x += f.dir * f.speed * dt;
      f.y += (f.drift + Math.sin(f.phase) * 5) * dt;

      const leftEdge = 250 + f.w / 2, rightEdge = W - 120 - f.w / 2;   // 不钻侧栏、不被切边
      if (f.x < leftEdge) { f.x = leftEdge; f.dir = 1; }
      if (f.x > rightEdge) { f.x = rightEdge; f.dir = -1; }
      if (f.y < lo) {                       // 切到知识库时慢慢沉下去，不是"啪"一下跳
        f.y += (lo - f.y) * Math.min(1, dt * 4);
        if (lo - f.y > 1) f.drift = Math.abs(f.drift);
        else f.y = lo;
      }
      if (f.y > hi) { f.y = hi; f.drift = -Math.abs(f.drift); }

      place(f);

      // 放帧：平时 60 多毫秒一帧，受惊时 30 毫秒一帧（尾巴拍得急）
      f.acc += dt * 1000;
      const ms = f.flee > 0 ? 30 : f.ms;
      if (f.acc >= ms) {
        f.acc = 0;
        f.ki = (f.ki + 1) % SPRITE[f.key].count;
        drawFish(f);
      }
      const fleeing = f.flee > 0;
      if (fleeing !== f.el.classList.contains("flee")) f.el.classList.toggle("flee", fleeing);
    }
    raf = requestAnimationFrame(step);
  }

  return {
    start() {
      if (running || reducedMotion) return;
      running = true;
      spawn(5);
      addEventListener("mousemove", onMove, { passive: true });
      addEventListener("pointerdown", onDown, { passive: true });
      last = 0;
      raf = requestAnimationFrame(step);
    },
    stop() {
      running = false;
      cancelAnimationFrame(raf);
      removeEventListener("mousemove", onMove);
      removeEventListener("pointerdown", onDown);
      const pond = $("#koi-pond");
      if (pond) pond.innerHTML = "";
      fish.length = 0;
      const rp = $("#ink-ripples");
      if (rp) rp.innerHTML = "";
    },
    get running() { return running; },
  };
})();

/* 开关那一刻的过渡：一滴墨从开关位置砸开，铺满屏幕，
   在墨底下把皮肤换掉，再退开露出宣纸 —— 用户看到的是"墨散成画"。 */
function inkSplash(originEl, atMid) {
  const sp = document.createElement("div");
  sp.className = "ink-splash";
  const r = originEl
    ? originEl.getBoundingClientRect()
    : { left: innerWidth / 2, top: innerHeight / 2, width: 0, height: 0 };
  sp.style.setProperty("--x", r.left + r.width / 2 + "px");
  sp.style.setProperty("--y", r.top + r.height / 2 + "px");
  document.body.appendChild(sp);
  setTimeout(() => { try { atMid && atMid(); } catch (e) {} }, 300);
  setTimeout(() => sp.remove(), 900);
}

function inkVeil() {
  const sp = document.createElement("div");
  sp.className = "ink-splash out";
  document.body.appendChild(sp);
  setTimeout(() => sp.remove(), 520);
}

function setArt(on, originEl) {
  const html = document.documentElement;
  const sw = $("#art-switch");
  if (on) {
    if (html.dataset.art === "ink") return;
    inkSplash(originEl || sw, () => { html.dataset.art = "ink"; });
    setTimeout(() => { if (html.dataset.art === "ink") Ink.start(); }, 360);
  } else {
    if (html.dataset.art !== "ink") return;
    Ink.stop();
    html.dataset.art = "off";
    inkVeil();
  }
  try { localStorage.setItem(ART_KEY, on ? "on" : "off"); } catch (e) {}
  if (sw) sw.setAttribute("aria-checked", String(on));
}

$("#theme-grid").onclick = (ev) => {
  const card = ev.target.closest(".theme-card");
  if (card) setTheme(card.dataset.theme);
};
$("#art-switch").onclick = (ev) => {
  setArt(document.documentElement.dataset.art !== "ink", ev.currentTarget);
};

/* ---------- 初始化 ---------- */
/* ---------- 自带外壳（桌面窗口）----------
   用软件自带的窗口打开时，顶栏就是标题栏：右上角三个按钮由页面自己画，
   拖动、双击最大化走系统消息，跟其他 Windows 软件一样跟手。
   在普通浏览器里打开页面时这一整段不生效，什么都不多出来。 */
function setupShellChrome() {
  const api = window.pywebview && window.pywebview.api;
  if (!api || document.body.classList.contains("is-shell")) return;
  document.body.classList.add("is-shell");
  const bar = document.querySelector(".topbar");
  const interactive = (el) => !!el.closest("button, a, input, .tabs, .badge, .win-ctrls");
  bar.addEventListener("mousedown", (ev) => {
    if (ev.button !== 0 || interactive(ev.target)) return;
    api.win_drag();
  });
  bar.addEventListener("dblclick", (ev) => {
    if (interactive(ev.target)) return;
    api.win_max();
  });
  const bind = (id, fn) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("click", (ev) => { ev.preventDefault(); fn(); });
  };
  bind("win-min", () => api.win_min());
  bind("win-max", () => api.win_max());
  bind("win-close", () => api.win_close());
}
window.addEventListener("pywebviewready", setupShellChrome);

(async function init() {
  if (window.pywebview) setupShellChrome();
  moveGlider();
  observeReveals();

  // 把浏览器的原生意气都收掉：右键菜单自己画、分类候选自己弹
  installContextMenu();
  bindCategoryCombo($("#upload-category"));
  document.querySelectorAll("input, textarea").forEach((el) => {
    el.setAttribute("spellcheck", "false");
    el.setAttribute("autocomplete", "off");
  });

  // 外观：首屏脚本已经按 localStorage 定好了主题，这里只同步按钮状态
  setTheme(document.documentElement.dataset.theme);
  const artOn = document.documentElement.dataset.art === "ink";
  $("#art-switch").setAttribute("aria-checked", String(artOn));
  if (artOn) setTimeout(() => Ink.start(), 500);

  await loadCategories();
  loadFormats();
  const h = await refreshHealth();
  loadConversations();
  // 第一次用、且还没连大模型：自动把设置推到面前，但不挡路（可点空白关闭）
  if (h && h.llm_mode === "mock" && !localStorage.getItem("medask_onboarded")) {
    setTimeout(openSheet, 700);
  }
})();

/* ============================================================
   转格式（0.6.23）
   交互参考 Filee：文件丢进来 → 松手的位置弹出"格式轮盘" →
   点某个格式就开转。区别是 Filee 是桌面常驻的拖拽工具，
   这里放在页面里，轮盘只列"这批文件真能转的格式"。
   作者：云程（这是一份礼物）
   ============================================================ */
const cv = {
  info: null,      // 后端 /api/convert/info
  files: [],       // {id,file,name,size,kind,targets,target,state,error,path,count,seconds}
  busy: false,
  seq: 0,
  inited: false,
};

const CV_LABEL = { pdf: "PDF", docx: "Word", pptx: "PPT", txt: "纯文本", png: "PNG", jpg: "JPG", xlsx: "Excel" };
const CV_EXT = { pdf: ".pdf", docx: ".docx", pptx: ".pptx", txt: ".txt", png: ".png", jpg: ".jpg", xlsx: ".xlsx" };

function cvFmtSize(n) {
  n = Number(n) || 0;
  if (!n) return "—";
  if (n < 1024 * 1024) return Math.max(1, Math.round(n / 1024)) + "KB";
  if (n < 1024 * 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + "MB";
  return (n / 1024 / 1024 / 1024).toFixed(2) + "GB";
}

async function cvInit() {
  if (cv.inited) return;
  cv.inited = true;
  try {
    const resp = await api("/api/convert/info");
    cv.info = await resp.json();
  } catch (e) {
    toast("转格式服务没起来：" + e.message, true);
    return;
  }
  const out = $("#cv-out-path");
  if (out && cv.info.output_dir) out.textContent = cv.info.output_dir;
  const kinds = $("#cv-kinds");
  if (kinds && cv.info.kinds) {
    const names = Object.values(cv.info.kinds).filter(Boolean);
    kinds.textContent = names.join(" · ") + " 之间互转";
  }
  cvBind();
}

function cvTargetsFor(name) {
  const ext = (name.match(/\.[^.]+$/) || [""])[0].toLowerCase();
  const found = Object.entries(cvKindsByExt()).find(([, exts]) => exts.includes(ext));
  if (!found) return { kind: "", targets: [] };
  const kind = found[0];
  // 同格式不列：.docx 转 Word 没意义，但 .doc / .rtf 转 Word 有意义
  const targets = (cv.info.targets || [])
    .filter((t) => t.accept.includes(kind) && t.ext !== ext)
    .map((t) => t.id);
  return { kind, targets };
}

/* 后端没把扩展名表发给前端，这里按同一套规则对一遍；对不上就当不支持 */
function cvKindsByExt() {
  return {
    word: [".doc", ".docx", ".docm", ".rtf"],
    excel: [".xls", ".xlsx", ".xlsm", ".csv"],
    ppt: [".ppt", ".pptx", ".pptm"],
    pdf: [".pdf"],
    image: [".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff", ".gif"],
    text: [".txt", ".md", ".markdown", ".log"],
  };
}

function cvDefaultTarget(f) {
  if (!f.targets.length) return "";
  if (f.targets.includes("pdf") && f.kind !== "pdf") return "pdf";
  return f.targets[0];
}

function cvAddFiles(fileList, point) {
  const files = Array.from(fileList || []);
  if (!files.length) return;
  const limit = cv.info ? cv.info.max_files : 30;
  const rejected = [];
  const added = [];
  for (const file of files) {
    if (cv.files.length + added.length >= limit) { rejected.push(`${file.name}（超过 ${limit} 份）`); continue; }
    if (file.size > 500 * 1024 * 1024) { rejected.push(`${file.name}（超过 500MB）`); continue; }
    const { kind, targets } = cvTargetsFor(file.name);
    if (!kind || !targets.length) { rejected.push(`${file.name}（这种格式还不支持）`); continue; }
    const item = {
      id: "f" + (++cv.seq), file, name: file.name, size: file.size, kind,
      targets, target: "", state: "waiting", error: "", path: "", count: 0, seconds: 0,
    };
    item.target = cvDefaultTarget(item);
    added.push(item);
  }
  if (rejected.length) toast(rejected[0] + (rejected.length > 1 ? ` 等 ${rejected.length} 个没加进来` : ""), true);
  if (!added.length) return;
  cv.files = cv.files.concat(added);
  cvRenderList();
  cvCloseResult();

  // 刚加进来就弹轮盘：松手的位置、只含有意义的格式
  cvOpenWheel(added, point || cvDropCenter());
}

function cvDropCenter() {
  const r = $("#cv-drop").getBoundingClientRect();
  return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
}

function cvIntersection(items) {
  if (!items.length) return [];
  return items[0].targets.filter((t) => items.every((f) => f.targets.includes(t)));
}

function cvRenderList() {
  const batch = $("#cv-batch");
  const list = $("#cv-list");
  batch.hidden = cv.files.length === 0;
  $("#cv-drop").classList.toggle("compact", cv.files.length > 0);
  list.innerHTML = cv.files.map(cvRowHtml).join("");
  const done = cv.files.filter((f) => f.state === "done").length;
  const fail = cv.files.filter((f) => f.state === "fail").length;
  let txt = `${cv.files.length} 份`;
  if (done && done === cv.files.length) txt += " · 全部转好";
  else if (done) txt += ` · 已转好 ${done}`;
  if (fail) txt += ` · ${fail} 份没成`;
  $("#cv-count").textContent = cv.files.length ? txt : "";
  cvRenderBatchTargets();
  const allDone = cv.files.length && cv.files.every((f) => f.state === "done");
  $("#cv-go").disabled = cv.busy || !cv.files.length || allDone;
}

function cvRowHtml(f) {
  const chips = f.targets.map((t) => `
    <button type="button" class="cv-chip" data-act="target" data-id="${f.id}" data-t="${t}"
      aria-pressed="${f.target === t}" ${cv.busy ? "disabled" : ""}>${CV_LABEL[t] || t}</button>`).join("");
  const meta = [`<span>${cvFmtSize(f.size)}</span>`,
    f.target ? `<span class="cv-arrow">→</span><span class="cv-target-now">${CV_LABEL[f.target] || f.target}</span>` : "",
    f.state === "done" && f.seconds ? `<span>· ${f.seconds} 秒</span>` : ""].join("");
  const state = {
    waiting: "待转",
    uploading: "上传中",
    running: "转换中…",
    done: f.count > 1 ? `✓ 已存 ${f.count} 张` : "✓ 已保存",
    fail: "没转成",
  }[f.state] || "";
  return `<li class="cv-row" data-id="${f.id}" data-state="${f.state}">
    <span class="cv-badge">${(f.name.match(/\.([^.]+)$/) || [, "?"])[1].slice(0, 4)}</span>
    <div class="cv-main">
      <div class="cv-name" title="${escapeHtml(f.name)}">${escapeHtml(f.name)}</div>
      <div class="cv-meta">${meta}</div>
    </div>
    <div class="cv-chips">${chips}</div>
    <span class="cv-state" title="${escapeHtml(f.error || "")}">${escapeHtml(state)}</span>
  </li>`;
}

function cvPaintRow(f) {
  const li = document.querySelector(`.cv-row[data-id="${f.id}"]`);
  if (!li) return;
  const tmp = document.createElement("ul");
  tmp.innerHTML = cvRowHtml(f);
  li.replaceWith(tmp.firstElementChild);
}

function cvRenderBatchTargets() {
  const box = $("#cv-targets");
  const common = cvIntersection(cv.files);
  if (!common.length) {
    box.innerHTML = `<span class="cv-batch-tip">这批文件没有共同的目标格式，用每行右边各自的格式转</span>`;
    return;
  }
  const active = cv.files.length && cv.files.every((f) => f.target === common[0]) ? common[0] : "";
  box.innerHTML = common.map((t) => `
    <button type="button" class="cv-chip" data-act="all" data-t="${t}" aria-pressed="${active === t}"
      ${cv.busy ? "disabled" : ""}>${CV_LABEL[t] || t}</button>`).join("");
}

function cvSetAllTargets(t) {
  cv.files.forEach((f) => {
    if (!f.targets.includes(t)) return;
    if (f.target !== t) { f.state = "waiting"; f.error = ""; f.path = ""; f.seconds = 0; }
    f.target = t;
  });
  cvRenderList();
}

/* ---------- 格式轮盘 ---------- */
function cvOpenWheel(items, point) {
  const common = cvIntersection(items);
  if (!common.length) {
    toast("这批文件没有共同的格式，用每行右边的按钮各自选吧", true);
    return;
  }
  const slices = $("#cv-wheel-slices");
  const r = common.length <= 2 ? 120 : common.length <= 4 ? 122 : 124;
  const step = 360 / common.length;
  // 只有两个格式时左右放，上下放会顶到中间那圈
  const start = common.length === 2 ? 0 : -90;
  slices.innerHTML = common.map((t, i) => {
    const angle = start + i * step;
    return `<button type="button" class="cv-slice" data-act="slice" data-t="${t}"
      style="--a:${angle}deg;--r:${r}px;--i:${i}" title="${items.length} 份 → ${CV_LABEL[t] || t}"
      aria-label="转成 ${CV_LABEL[t] || t}">
      <b>${CV_LABEL[t] || t}</b><span>${CV_EXT[t] || ""}</span>
    </button>`;
  }).join("");

  $("#cv-wheel-num").textContent = String(items.length);
  const box = $("#cv-wheel-box");
  const cx = Math.min(Math.max(point.x, 172), innerWidth - 172);
  const cy = Math.min(Math.max(point.y, 172), innerHeight - 172);
  box.style.left = cx + "px";
  box.style.top = cy + "px";
  $("#cv-wheel").hidden = false;
  cvWheelTargets = items;
  const first = slices.querySelector(".cv-slice");
  if (first) first.focus({ preventScroll: true });
}

let cvWheelTargets = [];
function cvCloseWheel() {
  $("#cv-wheel").hidden = true;
  cvWheelTargets = [];
}

function cvPickWheelTarget(t) {
  const items = cvWheelTargets.slice();
  cvCloseWheel();
  items.forEach((f) => { if (f.targets.includes(t)) f.target = t; });
  cvRenderList();
  cvStart();
}

/* ---------- 开转 ---------- */
async function cvStart() {
  if (cv.busy) return;
  const ready = cv.files.filter((f) => f.target && f.state !== "done");
  if (!ready.length) {
    if (cv.files.length) toast("这批已经转完了，可以再加文件");
    return;
  }
  cv.busy = true;
  cvCloseResult();
  cv.files.forEach((f) => { if (f.state !== "done") { f.state = "waiting"; f.error = ""; } });
  cvRenderList();

  // 一个目标一组：后端一次只收一个目标格式，分组跑还能少起几次 Office
  const groups = new Map();
  ready.forEach((f) => {
    if (!groups.has(f.target)) groups.set(f.target, []);
    groups.get(f.target).push(f);
  });

  const t0 = Date.now();
  // 转换是"没进度条的黑盒"，给个跳动的秒数，用户就知道它没卡死
  const tick = setInterval(() => {
    const s = ((Date.now() - t0) / 1000).toFixed(0);
    cv.files.forEach((f) => {
      if (f.state !== "running") return;
      const el = document.querySelector(`.cv-row[data-id="${f.id}"] .cv-state`);
      if (el) el.textContent = `转换中 ${s}s`;
    });
  }, 500);
  for (const [target, list] of groups) {
    try {
      const job = await cvUpload(target, list);
      await cvPoll(job, list);
    } catch (e) {
      list.forEach((f) => { f.state = "fail"; f.error = e.message || String(e); cvPaintRow(f); });
    }
  }
  clearInterval(tick);
  cv.busy = false;
  cvRenderList();
  cvRenderResult(Math.round((Date.now() - t0) / 100) / 10);
}

function cvUpload(target, list) {
  return new Promise((resolve, reject) => {
    const fd = new FormData();
    fd.append("target", target);
    list.forEach((f) => fd.append("files", f.file, f.name));
    list.forEach((f) => { f.state = "uploading"; cvPaintRow(f); });

    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/convert/run");
    xhr.setRequestHeader("X-Access-Token", token());
    xhr.responseType = "json";
    xhr.upload.onprogress = (e) => {
      if (!e.lengthComputable) return;
      const pct = Math.round((e.loaded / e.total) * 100);
      list.forEach((f) => {
        const li = document.querySelector(`.cv-row[data-id="${f.id}"] .cv-state`);
        if (li && f.state === "uploading") li.textContent = `上传 ${pct}%`;
      });
    };
    xhr.onload = () => {
      const body = xhr.response || {};
      if (xhr.status >= 300 || !body.id) {
        reject(new Error(body.detail || `提交失败（${xhr.status}）`));
        return;
      }
      list.forEach((f) => { f.state = "running"; cvPaintRow(f); });
      resolve(body);
    };
    xhr.onerror = () => reject(new Error("连接中断，请再试一次"));
    xhr.send(fd);
  });
}

async function cvPoll(job, list) {
  const started = Date.now();
  while (true) {
    await new Promise((r) => setTimeout(r, 500));
    let data;
    try {
      const resp = await api(`/api/convert/job/${job.id}`);
      data = await resp.json();
    } catch (e) {
      if (Date.now() - started > 600000) throw new Error("等太久了，转换可能卡住了");
      continue;
    }
    (data.items || []).forEach((item, i) => {
      const f = list[i];
      if (!f) return;
      if (item.status === "done" && f.state !== "done") {
        f.state = "done";
        f.seconds = item.seconds || 0;
        f.count = item.count || 1;
        f.path = item.path || "";
        cvPaintRow(f);
      } else if (item.status === "fail" && f.state !== "fail") {
        f.state = "fail";
        f.error = item.error || "转换失败";
        f.seconds = item.seconds || 0;
        cvPaintRow(f);
      }
    });
    if (data.status === "done") return;
    if (Date.now() - started > 900000) throw new Error("等太久了（超过 15 分钟）");
  }
}

/* ---------- 结果 ---------- */
function cvRenderResult(seconds) {
  const box = $("#cv-result");
  const done = cv.files.filter((f) => f.state === "done");
  const fail = cv.files.filter((f) => f.state === "fail");
  if (!done.length && !fail.length) { box.hidden = true; return; }
  const dir = (cv.info && cv.info.output_dir) || "";
  const rows = cv.files.map((f) => {
    if (f.state === "done") {
      return `<li><i class="ok-dot"></i><span class="cv-res-name" title="${escapeHtml(f.name)}">${escapeHtml(f.name)}</span>
        <span>→ ${CV_LABEL[f.target] || f.target}${f.count > 1 ? ` · ${f.count} 张` : ""}</span>
        <button class="btn-text" type="button" data-act="open" data-path="${escapeHtml(f.path)}">打开</button></li>`;
    }
    return `<li><i class="bad-dot"></i><span class="cv-res-name" title="${escapeHtml(f.name)}">${escapeHtml(f.name)}</span>
      <span class="cv-res-err">${escapeHtml(f.error || "没转成")}</span></li>`;
  }).join("");

  box.innerHTML = `
    <div class="cv-result-head"><span class="tick">${ICON.check}</span>
      转好了 ${done.length} 份${fail.length ? `，${fail.length} 份没成功` : ""}${seconds ? ` · 共用 ${seconds} 秒` : ""}
    </div>
    <div class="cv-result-path">都放在：<code>${escapeHtml(dir)}</code></div>
    <div class="cv-result-actions">
      <button class="btn-ghost" type="button" data-act="open-dir">打开这个文件夹</button>
      <button class="btn-text" type="button" data-act="again">再转一批</button>
    </div>
    <ul class="cv-result-list">${rows}</ul>`;
  box.hidden = false;
  setTimeout(() => box.scrollIntoView({ behavior: reducedMotion ? "auto" : "smooth", block: "nearest" }), 80);
}

function cvCloseResult() {
  $("#cv-result").hidden = true;
  $("#cv-result").innerHTML = "";
}

async function cvOpenPath(path) {
  try {
    await api("/api/convert/open", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: path || "" }),
    });
  } catch (e) { toast("打不开文件夹：" + e.message, true); }
}

/* ---------- 事件 ---------- */
function cvBind() {
  const drop = $("#cv-drop");
  const input = $("#cv-file");
  drop.onclick = () => input.click();
  drop.onkeydown = (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); input.click(); } };
  input.onchange = (ev) => { cvAddFiles(ev.target.files); ev.target.value = ""; };
  $("#cv-add-more").onclick = () => input.click();

  const page = $("#page-convert");
  ["dragenter", "dragover"].forEach((t) =>
    page.addEventListener(t, (ev) => {
      if (cv.busy) return;
      ev.preventDefault();
      drop.classList.add("drag");
    }));
  ["dragleave", "drop"].forEach((t) =>
    page.addEventListener(t, (ev) => { ev.preventDefault(); drop.classList.remove("drag"); }));
  page.addEventListener("drop", (ev) => {
    if (cv.busy) return;
    cvAddFiles(ev.dataTransfer.files, { x: ev.clientX, y: ev.clientY });
  });

  $("#cv-list").addEventListener("click", (ev) => {
    const chip = ev.target.closest("[data-act='target']");
    if (!chip || cv.busy) return;
    const f = cv.files.find((x) => x.id === chip.dataset.id);
    if (!f || f.target === chip.dataset.t) return;
    f.target = chip.dataset.t;
    f.state = "waiting";      // 换格式就等于要重转，别停在"已保存"
    f.error = "";
    f.path = "";
    f.seconds = 0;
    cvRenderList();
    cvCloseResult();
  });

  $("#cv-targets").addEventListener("click", (ev) => {
    const chip = ev.target.closest("[data-act='all']");
    if (!chip || cv.busy) return;
    cvSetAllTargets(chip.dataset.t);
  });

  $("#cv-go").onclick = () => cvStart();
  $("#cv-reset").onclick = () => {
    if (cv.busy) return;
    cv.files = [];
    cvRenderList();
    cvCloseResult();
  };

  $("#cv-open-dir").onclick = () => cvOpenPath("");
  $("#cv-clear-dir").onclick = async () => {
    const yes = await confirmDialog({
      title: "清空「转格式」文件夹？",
      text: "里面转出来的成品会被全部删除，原文件不受影响。此操作不可撤销。",
      ok: "全部删除",
    });
    if (!yes) return;
    try {
      const resp = await api("/api/convert/clean", { method: "POST" });
      const r = await resp.json();
      toast(`已清空「转格式」文件夹（${r.removed} 项）`);
    } catch (e) { toast("清空失败：" + e.message, true); }
  };

  $("#cv-result").addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-act]");
    if (!btn) return;
    if (btn.dataset.act === "open") cvOpenPath(btn.dataset.path);
    if (btn.dataset.act === "open-dir") cvOpenPath("");
    if (btn.dataset.act === "again") { cv.files = []; cvRenderList(); cvCloseResult(); $("#cv-drop").scrollIntoView({ block: "center" }); }
  });

  $("#cv-wheel").addEventListener("click", (ev) => {
    const slice = ev.target.closest("[data-act='slice']");
    if (slice) { cvPickWheelTarget(slice.dataset.t); return; }
    if (!ev.target.closest("#cv-wheel-box")) cvCloseWheel();   // 点空白处取消
  });
  $("#cv-wheel-hub") ; // 中间那圈不响应点击

  addEventListener("keydown", (ev) => {
    if ($("#cv-wheel").hidden) return;
    if (ev.key === "Escape") { ev.preventDefault(); cvCloseWheel(); return; }
    const n = parseInt(ev.key, 10);
    if (n >= 1 && n <= 9) {
      const btns = document.querySelectorAll("#cv-wheel-slices .cv-slice");
      if (btns[n - 1]) { ev.preventDefault(); cvPickWheelTarget(btns[n - 1].dataset.t); }
    }
  });
}

/* ==========================================================================
   0.6.16 解读
   每份资料一张卡片。名字、备注、分类不在这里存第二份——每次刷新都从
   documents 表现读，所以知识库那边改完，这边刷新就是新的一模一样。
   ========================================================================== */
const dg = {
  items: [],
  stats: {},
  q: "",
  cat: null,          // null = 全部
  sort: "new",
  open: new Set(),    // 展开看细节的卡片
  loaded: false,
  busy: false,
  timer: null,
  tick: 0,
};

function dgTime(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return String(iso).slice(0, 16).replace("T", " ");
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

function dgBytes(n) {
  if (!n) return "";
  if (n < 1024) return n + " B";
  if (n < 1024 * 1024) return (n / 1024).toFixed(0) + " KB";
  return (n / 1024 / 1024).toFixed(1) + " MB";
}

function dgStatusText(status) {
  return { ok: "已解读", running: "解读中", fail: "没读成" }[status] || "待解读";
}
function dgStatusClass(status) {
  return { ok: "is-ok", running: "is-running", fail: "is-fail" }[status] || "is-todo";
}

/* 搜索用的一整段文字：文件名、备注、一句话、要点、标签都搜 */
function dgHay(it) {
  const d = it.digest || {};
  return [
    it.name, it.note, it.category, d.one_liner, d.kind,
    (d.points || []).join(" "), (d.tags || []).join(" "), (d.outline || []).join(" "),
  ].join(" ").toLowerCase();
}

async function dgLoad(silent) {
  if (dg.busy) return;
  dg.busy = true;
  try {
    const resp = await api("/api/digest");
    const data = await resp.json();
    dg.items = data.items || [];
    dg.stats = data.stats || {};
    dgRender();
    if (!silent) dg.loaded = true;
  } catch (e) {
    if (!silent) toast("读取解读列表失败：" + e.message, true);
  } finally {
    dg.busy = false;
  }
  dgPoll();
}

/* 有卡片在解读就每 1.5 秒看一眼；都读完了就停，绝不留一个空转的定时器 */
function dgPoll() {
  const running = dg.items.some((it) => it.digest && it.digest.status === "running");
  if (!running) { dgStopPoll(); return; }
  if (dg.timer) return;
  dg.tick = 0;
  dg.timer = setInterval(async () => {
    dg.tick += 1;
    if (dg.tick > 80) { dgStopPoll(); return; }   // 两分钟还没完就交给"刷新"
    await dgLoad(true);
    if (!dg.items.some((it) => it.digest && it.digest.status === "running")) {
      dgStopPoll();
      loadHeroExamples();      // 新读出来的问题直接换到主界面
    }
  }, 1500);
}
function dgStopPoll() {
  if (dg.timer) { clearInterval(dg.timer); dg.timer = null; }
}

function dgFiltered() {
  const q = dg.q.trim().toLowerCase();
  let list = dg.items.slice();
  if (dg.cat !== null) list = list.filter((it) => (it.category || "") === dg.cat);
  if (q) list = list.filter((it) => dgHay(it).includes(q));
  const byNew = (a, b) => String(b.created_at || "").localeCompare(String(a.created_at || "")) || (b.id - a.id);
  if (dg.sort === "name") list.sort((a, b) => String(a.name).localeCompare(String(b.name), "zh"));
  else if (dg.sort === "todo") {
    const rank = (it) => {
      const s = (it.digest || {}).status;
      return s === "running" ? 0 : s === "ok" ? 2 : 1;
    };
    list.sort((a, b) => rank(a) - rank(b) || byNew(a, b));
  } else list.sort(byNew);
  return list;
}

function dgRender() {
  const s = dg.stats || {};
  const docs = s.docs || 0;
  const ready = s.ready || 0;
  const pending = s.pending || 0;
  const chars = s.chars || 0;

  $("#dg-stats").innerHTML = `
    <div class="dg-stat"><b>${docs}</b><span>份资料</span></div>
    <div class="dg-stat"><b>${ready}</b><span>已解读</span></div>
    <div class="dg-stat${pending ? " is-warn" : ""}"><b>${pending}</b><span>待解读</span></div>
    <div class="dg-stat"><b>${chars >= 10000 ? (chars / 10000).toFixed(1) : chars}<small>${chars >= 10000 ? "万字" : "字"}</small></b><span>读过的正文</span></div>`;

  const all = $("#dg-parse-all");
  all.textContent = pending ? `解读待读的 ${pending} 份` : (ready ? "全部重读" : "解读全部");
  all.disabled = !docs;

  const back = $("#dg-backlog");
  if (pending && docs) {
    back.hidden = false;
    back.innerHTML = `还有 <b>${pending}</b> 份资料没解读，读完这里才有卡片。每份只读一次，用你设置里的模型，没配就走本机规则。
      <button class="btn-text" type="button" data-act="parse-missing">现在就读</button>`;
  } else {
    back.hidden = true;
    back.innerHTML = "";
  }

  // 分类 chips
  const cats = [];
  dg.items.forEach((it) => {
    const c = it.category || "";
    if (!cats.some((x) => x.v === c)) cats.push({ v: c, n: 1 });
    else cats.find((x) => x.v === c).n += 1;
  });
  cats.sort((a, b) => (a.v === "" ? -1 : b.v === "" ? 1 : a.v.localeCompare(b.v, "zh")));
  const catBox = $("#dg-cats");
  if (cats.length > 2) {
    catBox.innerHTML = [{ v: null, n: docs, label: "全部" }]
      .concat(cats.map((c) => ({ v: c.v, n: c.n, label: c.v || "未分类" })))
      .map((c) => `<button class="dg-chip" type="button" data-cat="${escapeHtml(c.v === null ? "" : c.v)}"
        data-all="${c.v === null ? "1" : ""}" aria-pressed="${(c.v === null ? dg.cat === null : dg.cat === c.v)}">${escapeHtml(c.label)} ${c.n}</button>`)
      .join("");
  } else {
    catBox.innerHTML = "";
    dg.cat = null;
  }

  // 排序按钮高亮
  document.querySelectorAll("#dg-sort button").forEach((b) => {
    b.classList.toggle("on", b.dataset.sort === dg.sort);
  });

  const list = dgFiltered();
  const box = $("#dg-list");
  box.innerHTML = list.map(dgCard).join("");

  const empty = $("#dg-empty");
  if (!list.length) {
    empty.hidden = false;
    empty.textContent = !docs
      ? "知识库还是空的。先去「知识库」上传一份资料，回来这里就会有一张卡片。"
      : (dg.q || dg.cat !== null)
        ? "没有符合筛选的资料，换个词或点「全部」看看。"
        : "还没有可以显示的资料。";
  } else empty.hidden = true;
}

function dgCard(it) {
  const d = it.digest || {};
  const status = d.status || "";
  const isHere = dg.open.has(it.id);
  // 正面只放三条：一眼扫完就知道这份文件在说什么；其余的都收进展开里
  const points = (d.points || []).slice(0, 3);
  const tags = (d.tags || []).slice(0, 4);
  const conv = it.converted || {};

  const oneLiner = d.one_liner
    ? `<p class="dg-one">${escapeHtml(d.one_liner)}</p>`
    : (status === "fail"
        ? `<p class="dg-one">没读成：${escapeHtml(d.error || "原因不明")}</p>`
        : `<p class="dg-one" style="color:var(--dim)">${status === "running" ? "正在读这份资料…" : "还没解读。点下面「解读这份」。"}</p>`);

  const pts = points.length
    ? `<ul class="dg-points">${points.map((p) => `<li>${escapeHtml(p)}</li>`).join("")}</ul>`
    : "";
  const tgs = tags.length
    ? `<div class="dg-tags">${tags.map((t) => `<span class="dg-tag">${escapeHtml(t)}</span>`).join("")}</div>`
    : "";

  const times = [];
  times.push(`<span>上传 <b>${escapeHtml(dgTime(it.created_at))}</b></span>`);
  if (d.parsed_at) times.push(`<span>解读 <b>${escapeHtml(dgTime(d.parsed_at))}</b></span>`);
  if (conv.at) {
    times.push(`<span>转格式 <b>${escapeHtml(dgTime(conv.at))}</b>${conv.formats && conv.formats.length ? " · " + escapeHtml(conv.formats.join("/")) : ""}</span>`);
  }

  const note = it.note
    ? `<p class="dg-meta" style="margin-top:6px">备注：${escapeHtml(it.note)}</p>`
    : "";

  const detail = isHere ? dgDetail(it) : "";

  return `
  <article class="dg-card ${status === "fail" ? "is-fail" : status === "" ? "is-todo" : ""} ${isHere ? "is-open" : ""}" data-id="${it.id}">
    <div class="dg-card-top">
      ${d.kind ? `<span class="dg-kind">${escapeHtml(d.kind)}</span>` : ""}
      <div class="dg-name" title="点一下改名">${escapeHtml(it.name)}</div>
      <span class="dg-state ${dgStatusClass(status)}"><i></i>${dgStatusText(status)}</span>
    </div>
    ${oneLiner}
    ${pts}
    ${tgs}
    ${note}
    <div class="dg-times">${times.join("")}</div>
    <div class="dg-edit-slot"></div>
    <div class="dg-actions">
      <button class="dg-act" type="button" data-act="toggle">${isHere ? "收起" : "展开全文"}</button>
      <button class="dg-act" type="button" data-act="note">备注</button>
      <button class="dg-act" type="button" data-act="parse">${status === "ok" ? "重读" : "解读这份"}</button>
      <button class="dg-act" type="button" data-act="open">原件</button>
      <button class="dg-act is-ask" type="button" data-act="ask">问这份 →</button>
    </div>
    ${detail}
  </article>`;
}

function dgDetail(it) {
  const d = it.digest || {};
  const outline = (d.outline || []).slice(0, 16);
  const qs = (d.questions || []).slice(0, 5);
  const facts = (d.facts || []).slice(0, 6);
  const paras = String(d.detail || "").split(/\n{2,}/).map((p) => p.trim()).filter(Boolean);
  const meta = [
    it.category ? `分类：${it.category}` : "分类：未分类",
    it.size ? `大小：${dgBytes(it.size)}` : "",
    d.chars ? `读了 ${d.chars} 字` : "",
    d.seconds ? `用时 ${d.seconds} 秒` : "",
    d.model ? `模型：${d.model}` : "",
  ].filter(Boolean);

  const prose = paras.length
    ? `<div class="dg-prose">${paras.map((p) => `<p>${escapeHtml(p)}</p>`).join("")}</div>`
    : `<div class="dg-prose"><p class="dg-dim">这份还没有详细解读，点「重读」再读一遍。</p></div>`;

  return `
  <div class="dg-detail">
    <div class="dg-sec"><div class="dg-sec-h">详细解读</div>${prose}</div>
    ${facts.length ? `<div class="dg-sec"><div class="dg-sec-h">关键数字</div>
      <div class="dg-facts">${facts.map((f) => `<span>${escapeHtml(f)}</span>`).join("")}</div></div>` : ""}
    ${outline.length ? `<div class="dg-sec"><div class="dg-sec-h">里面有这些部分</div>
      <div class="dg-outline">${outline.map((o) => `<span title="${escapeHtml(o)}">${escapeHtml(o)}</span>`).join("")}</div></div>` : ""}
    ${qs.length ? `<div class="dg-sec"><div class="dg-sec-h">挑一个问它</div>
      <div class="dg-qs">${qs.map((q) => `<button class="dg-q" type="button" data-act="ask" data-q="${escapeHtml(q)}" title="${escapeHtml(q)}">${escapeHtml(q)}</button>`).join("")}</div></div>` : ""}
    <div class="dg-sec"><div class="dg-sec-h">这份资料</div>
      <div class="dg-meta">${meta.map(escapeHtml).join(" · ")}<br>
      改分类：<button class="dg-act" type="button" data-act="cat" style="padding:0 4px">${escapeHtml(it.category || "未分类")}</button></div></div>
    ${d.error && d.status === "ok" ? `<div class="dg-sec"><div class="dg-meta"><em>${escapeHtml(d.error)}</em></div></div>` : ""}
  </div>`;
}

/* ---------------- 卡片上的动作 ---------------- */
$("#dg-list").addEventListener("click", async (ev) => {
  const card = ev.target.closest(".dg-card");
  if (!card) return;
  const id = Number(card.dataset.id);
  const it = dg.items.find((x) => x.id === id);
  if (!it) return;
  const btn = ev.target.closest("[data-act]");
  let act = btn && btn.dataset.act;
  if (!act && ev.target.closest(".dg-name")) act = "rename";   // 点文件名 = 改名，和知识库一致

  if (!act || act === "toggle") {
    if (dg.open.has(id)) dg.open.delete(id); else dg.open.add(id);
    dgRender();
    return;
  }
  if (act === "ask") {
    const q = btn.dataset.q;
    if (q) { dgAskSend(q); return; }      // 展开里点的是具体问题，直接问
    dgAskOpen(it);                        // 卡片底部按钮：先把问题摆出来让用户挑
    return;
  }
  if (act === "open") { openDoc(it); return; }
  if (act === "parse") {
    try {
      await api(`/api/digest/${id}/parse`, { method: "POST" });
      toast("开始读这份资料");
      dgLoad(true);
    } catch (e) { toast("没法解读：" + e.message, true); }
    return;
  }
  if (act === "rename") { dgEditName(card, it); return; }
  if (act === "note") { dgEditNote(card, it); return; }
  if (act === "cat") { dgEditCat(card, it); return; }
});

/* ---------------- 「问这份」：先选问题，再发出去 ----------------
   以前是全自动替用户挑第一个问题就发，用户没得选；现在把这份资料
   能答的五条摆出来，点哪条问哪条，也可以自己写一句。 */
let dgAskDoc = null;

function dgAskOpen(it) {
  dgAskDoc = it;
  const qs = ((it.digest || {}).questions || []).slice(0, 5);
  $("#dg-ask-title").textContent = `问《${it.name}》`;
  $("#dg-ask-list").innerHTML = qs.length
    ? qs.map((q) => `<button class="dg-ask-item" type="button" data-q="${escapeHtml(q)}">
        <span>${escapeHtml(q)}</span><em>→</em></button>`).join("")
    : `<p class="dg-ask-empty">这份还没有现成的问题，直接自己写一句。</p>`;
  $("#dg-ask-input").value = "";
  $("#dg-ask").hidden = false;
  $("#dg-ask-input").focus();
}

function dgAskClose() {
  $("#dg-ask").hidden = true;
  dgAskDoc = null;
}

function dgAskSend(text) {
  const q = String(text || "").trim();
  if (!q) return;
  dgAskClose();
  switchPage("chat");
  setTimeout(() => sendQuestion(q), 60);
}

$("#dg-ask-list").addEventListener("click", (ev) => {
  const item = ev.target.closest(".dg-ask-item");
  if (item) dgAskSend(item.dataset.q);
});
$("#dg-ask-go").onclick = () => dgAskSend($("#dg-ask-input").value);
$("#dg-ask-input").addEventListener("keydown", (ev) => {
  if (ev.key === "Enter") { ev.preventDefault(); dgAskSend(ev.target.value); }
});
$("#dg-ask-cancel").onclick = dgAskClose;
$("#dg-ask").onclick = (ev) => { if (ev.target.id === "dg-ask") dgAskClose(); };

/* 转格式的说明：默认只留四颗小标签，想看细节点「说明」 */
function cvHelpOpen() { $("#cv-help-dlg").hidden = false; $("#cv-help-close").focus(); }
function cvHelpClose() { $("#cv-help-dlg").hidden = true; }
$("#cv-help").onclick = cvHelpOpen;
$("#cv-help-close").onclick = cvHelpClose;
$("#cv-help-dlg").onclick = (ev) => { if (ev.target.id === "cv-help-dlg") cvHelpClose(); };

/* 改名：扩展名后端会补，跟知识库那边一个规矩 */function dgEditName(card, it) {
  const slot = card.querySelector(".dg-edit-slot");
  const stem = it.name.replace(/\.[^.]+$/, "");
  slot.innerHTML = `<div class="dg-edit">
    <input maxlength="200" aria-label="文件名" value="${escapeHtml(stem)}" placeholder="${escapeHtml(it.name)}">
    <button type="button" data-do="ok">保存</button>
    <button type="button" data-do="no">取消</button>
  </div>`;
  const input = slot.querySelector("input");
  input.focus();
  input.select();
  let done = false;
  const close = () => { slot.innerHTML = ""; };
  const commit = async () => {
    if (done) return;
    done = true;
    const raw = input.value.trim();
    if (!raw || raw === stem) { close(); return; }
    try {
      const resp = await api(`/api/documents/${it.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: raw }),
      });
      const out = await resp.json();
      toast(`已改名为：${out.name || raw}`);
      await dgLoad(true);
      loadDocs();          // 知识库那边同名同源，一起刷新
      loadHeroExamples();
    } catch (e) { toast("改名失败：" + e.message, true); close(); }
  };
  slot.querySelector('[data-do="ok"]').onclick = commit;
  slot.querySelector('[data-do="no"]').onclick = () => { done = true; close(); };
  input.onkeydown = (ev) => {
    if (ev.key === "Enter") { ev.preventDefault(); commit(); }
    if (ev.key === "Escape") { ev.preventDefault(); done = true; close(); }
  };
}

function dgEditNote(card, it) {
  const slot = card.querySelector(".dg-edit-slot");
  slot.innerHTML = `<div class="dg-edit">
    <input maxlength="500" aria-label="备注" value="${escapeHtml(it.note || "")}" placeholder="一句话备注，例如：2026 版，作废 2024 版">
    <button type="button" data-do="ok">保存</button>
    <button type="button" data-do="no">取消</button>
  </div>`;
  const input = slot.querySelector("input");
  input.focus();
  input.select();
  let done = false;
  const close = () => { slot.innerHTML = ""; };
  const commit = async () => {
    if (done) return;
    done = true;
    const v = input.value.trim();
    if (v === (it.note || "")) { close(); return; }
    try {
      await api(`/api/documents/${it.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ note: v }),
      });
      toast(v ? "备注已保存" : "备注已清空");
      await dgLoad(true);
      loadDocs();
    } catch (e) { toast("备注没保存上：" + e.message, true); close(); }
  };
  slot.querySelector('[data-do="ok"]').onclick = commit;
  slot.querySelector('[data-do="no"]').onclick = () => { done = true; close(); };
  input.onkeydown = (ev) => {
    if (ev.key === "Enter") { ev.preventDefault(); commit(); }
    if (ev.key === "Escape") { ev.preventDefault(); done = true; close(); }
  };
}

function dgEditCat(card, it) {
  const slot = card.querySelector(".dg-edit-slot");
  slot.innerHTML = `<div class="dg-edit">
    <input maxlength="64" aria-label="分类" value="${escapeHtml(it.category || "")}" placeholder="未分类">
    <button type="button" data-do="ok">保存</button>
    <button type="button" data-do="no">取消</button>
  </div>`;
  const input = slot.querySelector("input");
  bindCategoryCombo(input, true);
  input.focus();
  input.select();
  let done = false;
  const close = () => { slot.innerHTML = ""; };
  const commit = async () => {
    if (done) return;
    done = true;
    const v = input.value.trim();
    if (v === (it.category || "")) { close(); return; }
    try {
      await api(`/api/documents/${it.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ category: v }),
      });
      if (v) { foldOpen.add(v); saveFold(); }
      toast(v ? `已移动到「${v}」` : "已移出分类");
      await dgLoad(true);
      loadDocs();
    } catch (e) { toast("改分类失败：" + e.message, true); close(); }
  };
  slot.querySelector('[data-do="ok"]').onclick = commit;
  slot.querySelector('[data-do="no"]').onclick = () => { done = true; close(); };
  input.onkeydown = (ev) => {
    if (ev.key === "Enter") { ev.preventDefault(); commit(); }
    if (ev.key === "Escape") { ev.preventDefault(); done = true; close(); }
  };
}

/* ---------------- 页头与工具条 ---------------- */
$("#dg-search").addEventListener("input", (ev) => {
  dg.q = ev.target.value;
  dgRender();
});
$("#dg-sort").addEventListener("click", (ev) => {
  const b = ev.target.closest("button[data-sort]");
  if (!b) return;
  dg.sort = b.dataset.sort;
  dgRender();
});
$("#dg-cats").addEventListener("click", (ev) => {
  const b = ev.target.closest(".dg-chip");
  if (!b) return;
  dg.cat = b.dataset.all ? null : b.dataset.cat;
  dgRender();
});

async function dgParseRequest(mode, ids) {
  const body = ids ? { mode: "ids", ids } : { mode };
  const resp = await api("/api/digest/parse", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return resp.json();
}

$("#dg-parse-all").onclick = async () => {
  const pending = (dg.stats || {}).pending || 0;
  if (pending) {
    try {
      const r = await dgParseRequest("missing");
      toast(r.queued ? `开始读 ${r.queued} 份资料` : "没有需要读的资料");
      dgLoad(true);
    } catch (e) { toast("没开始：" + e.message, true); }
    return;
  }
  const yes = await confirmDialog({
    title: "全部重读一遍？",
    text: "已经解读过的资料会重新读一次，会再消耗一次模型调用。内容没变的资料其实不用重读，除非你换了模型或想换一种归纳方式。",
    ok: "全部重读",
    danger: false,
  });
  if (!yes) return;
  try {
    const r = await dgParseRequest("all");
    toast(r.queued ? `开始重读 ${r.queued} 份资料` : "没有可读的资料");
    dgLoad(true);
  } catch (e) { toast("没开始：" + e.message, true); }
};

$("#dg-backlog").addEventListener("click", async (ev) => {
  if (!ev.target.closest('[data-act="parse-missing"]')) return;
  try {
    const r = await dgParseRequest("missing");
    toast(r.queued ? `开始读 ${r.queued} 份资料` : "没有需要读的资料");
    dgLoad(true);
  } catch (e) { toast("没开始：" + e.message, true); }
});

$("#dg-refresh").onclick = () => {
  dgLoad(false);
  loadHeroExamples();
};

/* ---------------- 主界面那三个问题：跟着库走 ---------------- */
// 不再让模型现生成：解读时每份资料已经产出过"可以直接这样问"，
// 这里只是挑三条不一样的。零额外调用、零延迟、不会编。
async function loadHeroExamples() {
  const box = $("#hero-examples");
  if (!box) return;
  let list = [];
  let fromDocs = false;
  try {
    const resp = await api("/api/digest/suggestions");
    const data = await resp.json();
    list = (data.questions || []).filter((q) => q && String(q).trim()).slice(0, 3);
    fromDocs = !!data.from_docs;
  } catch (e) { return; }
  if (!list.length) return;
  const key = JSON.stringify(list);
  if (box.dataset.qs === key) return;   // 没变就别动 DOM
  box.dataset.qs = key;
  const arrow = '<svg class="ex-arrow" viewBox="0 0 24 24" width="15" height="15" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  box.innerHTML = list
    .map((q, i) => `<button class="example rise" style="--i:${3 + i}" type="button"${fromDocs ? "" : ' data-cap="1"'}>
      <span class="ex-text">${escapeHtml(q)}</span>${arrow}</button>`)
    .join("");
  bindExamples(box);
}

// 第一次打开：问一下后端这三条该是什么
setTimeout(() => loadHeroExamples(), 300);


