// ฟังก์ชันที่ใช้ร่วมกันทุกหน้า
async function api(path, opts = {}) {
  const o = { credentials: "same-origin", ...opts, headers: { ...(opts.headers || {}) } };
  if (o.body && !(o.body instanceof FormData)) { o.headers["Content-Type"] = "application/json"; o.body = JSON.stringify(o.body); }
  const r = await fetch(path, o);
  let data = null;
  try { data = await r.json(); } catch (e) { data = { detail: "เซิร์ฟเวอร์ตอบกลับผิดพลาด (" + r.status + ")" }; }
  if (!r.ok) { const err = new Error(data.detail && typeof data.detail === "string" ? data.detail : "เกิดข้อผิดพลาด (" + r.status + ")"); err.status = r.status; throw err; }
  return data;
}
function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v; else if (k.startsWith("on")) e[k] = v; else if (v !== false && v != null) e.setAttribute(k, v);
  }
  for (const k of kids.flat()) if (k != null) e.append(k instanceof Node ? k : document.createTextNode(String(k)));
  return e;
}
function fmtBytes(n) { return n < 1024 ? n + " B" : n < 1048576 ? (n / 1024).toFixed(0) + " KB" : (n / 1048576).toFixed(1) + " MB"; }

// ---- Markdown แบบปลอดภัย: สร้าง DOM เอง ไม่ใช้ innerHTML กับข้อความจาก AI ----
function mdInline(text, parent) {
  const re = /(`[^`\n]+`)|(\*\*[^*\n]+\*\*)|(\[[^\]\n]+\]\((?:https?:\/\/|\/api\/files\/)[^)\s]+\))|((?:https?:\/\/)[^\s<>()]+[^\s<>().,!?;:"'])|(\/api\/files\/[0-9a-f]{32})/g;
  let last = 0, m;
  while ((m = re.exec(text))) {
    if (m.index > last) parent.append(text.slice(last, m.index));
    const t = m[0];
    if (m[1]) parent.append(el("code", {}, t.slice(1, -1)));
    else if (m[2]) parent.append(el("strong", {}, t.slice(2, -2)));
    else if (m[3]) { const i = t.indexOf("]("); const href = t.slice(i + 2, -1);
      parent.append(el("a", { href, target: "_blank", rel: "noopener", class: href.startsWith("/api/files/") ? "file" : null },
        (href.startsWith("/api/files/") ? "⬇ " : "") + t.slice(1, i))); }
    else if (m[4]) parent.append(el("a", { href: t, target: "_blank", rel: "noopener" }, t));
    else if (m[5]) parent.append(el("a", { href: t, target: "_blank", class: "file" }, "⬇ ดาวน์โหลดไฟล์"));
    last = m.index + t.length;
  }
  if (last < text.length) parent.append(text.slice(last));
  return parent;
}
function renderMarkdown(src) {
  const root = el("div", { class: "md" });
  const parts = src.split(/^```/m);
  parts.forEach((part, i) => {
    if (i % 2 === 1) {
      const nl = part.indexOf("\n"); const lang = nl > 0 ? part.slice(0, nl).trim() : "";
      const code = (nl >= 0 ? part.slice(nl + 1) : part).replace(/\n$/, "");
      const pre = el("pre", { class: lang ? "has-lang" : "" }, lang ? el("span", { class: "lang" }, lang) : null, el("code", {}, code));
      const btn = el("button", { class: "copy", type: "button" }, "คัดลอก");
      btn.onclick = () => { navigator.clipboard.writeText(code).then(() => { btn.textContent = "คัดลอกแล้ว"; setTimeout(() => btn.textContent = "คัดลอก", 1500); }); };
      pre.append(btn); root.append(pre); return;
    }
    const lines = part.split("\n"); let j = 0;
    while (j < lines.length) {
      const line = lines[j];
      if (!line.trim()) { j++; continue; }
      let h = line.match(/^(#{1,3})\s+(.*)/);
      if (h) { root.append(mdInline(h[2], el("h" + h[1].length))); j++; continue; }
      if (/^\s*\|.*\|\s*$/.test(line)) {
        const tbl = el("table"); let first = true;
        while (j < lines.length && /^\s*\|.*\|\s*$/.test(lines[j])) {
          const cells = lines[j].trim().slice(1, -1).split("|").map(c => c.trim());
          if (!cells.every(c => /^:?-{2,}:?$/.test(c))) {
            const tr = el("tr"); cells.forEach(c => tr.append(mdInline(c, el(first ? "th" : "td")))); tbl.append(tr); first = false;
          }
          j++;
        }
        root.append(tbl); continue;
      }
      if (/^\s*([-*]|\d+[.)])\s+/.test(line)) {
        const ordered = /^\s*\d/.test(line); const list = el(ordered ? "ol" : "ul");
        while (j < lines.length && /^\s*([-*]|\d+[.)])\s+/.test(lines[j])) {
          list.append(mdInline(lines[j].replace(/^\s*([-*]|\d+[.)])\s+/, ""), el("li"))); j++;
        }
        root.append(list); continue;
      }
      if (/^>\s?/.test(line)) { root.append(mdInline(line.replace(/^>\s?/, ""), el("blockquote"))); j++; continue; }
      const p = el("p"); const buf = [];
      while (j < lines.length && lines[j].trim() && !/^(#{1,3}\s|\s*\||\s*([-*]|\d+[.)])\s|>)/.test(lines[j])) { buf.push(lines[j]); j++; }
      buf.forEach((b, k) => { mdInline(b, p); if (k < buf.length - 1) p.append(el("br")); });
      root.append(p);
    }
  });
  return root;
}

// ---------- หน้าต่างถาม/แจ้งในธีม Aetium (แทน confirm/prompt/alert ของเบราว์เซอร์) ----------
function uiDialog({ title = "Aetium", text = "", input = null, ok = "ตกลง", cancel = "ยกเลิก", danger = false } = {}) {
  return new Promise(resolve => {
    const box = input !== null ? el("textarea", { rows: 3, style: "width:100%;margin-top:10px" }) : null;
    if (box) box.value = input || "";
    let done = false;
    const finish = v => { if (done) return; done = true; d.close(); d.remove(); resolve(v); };
    const d = el("dialog", { class: "uidlg" + (danger ? " danger" : "") },
      el("div", { class: "uidlg-h" }, el("span", { class: "uidlg-dot" }), el("span", { class: "uidlg-t" }, title)),
      el("div", { class: "uidlg-b" }, ...String(text).split("\n").map(l => el("div", {}, l || " ")), box),
      el("div", { class: "uidlg-f" },
        cancel ? el("button", { type: "button", onclick: () => finish(input !== null ? null : false) }, cancel) : null,
        el("button", { type: "button", class: danger ? "danger" : "primary", onclick: () => finish(input !== null ? box.value : true) }, ok)));
    d.addEventListener("cancel", e => { e.preventDefault(); finish(input !== null ? null : false); });
    document.body.append(d); d.showModal(); (box || d.querySelector(".uidlg-f button:last-child")).focus();
  });
}
const uiConfirm = (text, opts = {}) => uiDialog({ title: opts.title || "ยืนยัน", text, ok: opts.ok || (/^ลบ/.test(text) ? "ลบ" : "ตกลง"), danger: opts.danger ?? /ลบ|ถาวร|ย้อนกลับไม่ได้|ยกเลิกงาน/.test(text) });
const uiPrompt = (text, value = "", opts = {}) => uiDialog({ title: opts.title || "Aetium", text, input: value, ok: opts.ok || "ตกลง" });
const uiAlert = (text, opts = {}) => uiDialog({ title: opts.title || "Aetium", text, cancel: null, ok: "ตกลง" });
