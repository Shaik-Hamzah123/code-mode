(() => {
  "use strict";

  // ---------------------------------------------------------------- constants
  const MODE_LABEL = { normal: "Normal MCP", codemode: "Code Mode" };
  const WORKING_TEXT = {
    normal: "Calling tools one at a time…",
    codemode: "Searching tools and running a script…",
  };
  // Starter questions (a pool: the welcome screen shows the first few, the rest appear as follow-ups).
  const STARTERS = [
    {
      label: "Build the retention call list",
      prompt:
        "Build a retention call list for the relationship managers. Find customers who (1) have a support ticket " +
        "that is still open and was raised in the last 90 days, (2) saw their total balance across all accounts fall " +
        "by more than 25% between three months ago and now, and (3) have at least one loan. Rank them by total " +
        "outstanding loan amount and give the top 5, with each customer's churn risk, current total balance and " +
        "open-ticket category. End with one line saying who to call first and why.",
    },
    { label: "Loans overdue by 60+ days", prompt: "Which customers have a loan overdue by 60 days or more? Show the loan type and amount outstanding." },
    { label: "Look up customer C0024", prompt: "Give me a full picture of customer C0024: profile, balances, loans, open tickets and churn risk." },
    { label: "Where is salary no longer credited?", prompt: "Which premium-segment customers stopped receiving their salary last month? Include their churn risk." },
    { label: "Open card-fraud alerts", prompt: "Which customers have an open card fraud alert raised in the last 30 days? Show their cards and current balances." },
    { label: "Who is eligible for a new loan?", prompt: "Among small-business customers, who is eligible for a new loan and what is their credit score? Show the top 5 by eligible amount." },
    { label: "Highest-risk premium customers", prompt: "Who are the 5 premium customers with the highest churn risk, and what is driving it for each?" },
    { label: "Unresolved fee disputes", prompt: "List customers with an unresolved fee dispute or interest-rate complaint and their total balance." },
    { label: "Spending on C0010", prompt: "Summarise customer C0010's spending over the last 90 days by category, and flag anything unusual." },
    { label: "Fixed deposits maturing soon", prompt: "Which customers have a fixed deposit maturing in the next 60 days? Show the principal, rate and maturity date, and their segment." },
    { label: "Paused standing orders", prompt: "Which customers have a paused rent (Landlord) standing order, and do they have an open support ticket?" },
    { label: "Premium customers: branch contacts", prompt: "For premium customers in Chicago, list the Chicago branches and their managers, so I know who to escalate to." },
    { label: "Compare segments", prompt: "Compare all four customer segments by number of customers, average monthly income and average credit score." },
    { label: "Apply for a loan", prompt: "Customer C0024 wants a 12,000 USD personal loan over 36 months. Check eligibility and, if they qualify, submit the application." },
    { label: "Invest for a customer", prompt: "Customer C0002 wants to put 5,000 USD into a bond fund. Check they have the balance and submit the investment application." },
    { label: "Customers with no card", prompt: "How many premium customers have no credit card? List the 5 with the highest monthly income." },
    { label: "Students ready for a first loan", prompt: "Which student-segment customers have a credit score of 650 or more and no existing loan? Show their income." },
    { label: "Accounts with large external transfers", prompt: "Find customers who sent more than 3,000 USD in total to external banks in the last 60 days. Show the total per customer." },
    { label: "Customers who stopped logging in", prompt: "Which customers have not logged in for more than 30 days and also have an open support ticket? Include churn risk." },
    { label: "Debt-heavy customers", prompt: "Which customers carry the most debt relative to their monthly income? Show the top 5 with their debt summary." },
  ];
  const INITIAL_CHIPS = 8;
  const MAX_FOLLOWUPS = 6;
  const asked = new Set(); // starter labels already used or suggested away

  const $ = (sel) => document.querySelector(sel);
  const MODES = ["normal", "codemode"];
  const els = {
    chips: $("#chips"),
    form: $("#composer"),
    input: $("#input"),
    send: $("#send"),
    clear: $("#clear"),
    note: $("#model-note"),
  };

  // One pane per mode. Each keeps its own history, so the two conversations stay independent.
  const panes = {};
  MODES.forEach((m) => {
    panes[m] = { mode: m, box: $(`#messages-${m}`), history: [], tokens: 0, cached: 0, replies: 0 };
  });
  const state = { busy: false };
  const hasHistory = () => MODES.some((m) => panes[m].history.length);

  // ---------------------------------------------------------------- helpers
  const fmt = (n) => Number(n || 0).toLocaleString("en-US");

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function scrollToBottom(pane) {
    pane.box.scrollTop = pane.box.scrollHeight;
  }

  // ---------------------------------------------------------------- markdown (escaped first, so model text can't inject HTML)
  function esc(s) {
    return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function inline(text) {
    const codes = [];
    let s = text.replace(/`([^`]+)`/g, (_, c) => {
      codes.push(c);
      return `\u0000${codes.length - 1}\u0000`;
    });
    s = esc(s);
    s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/(^|[^*])\*([^*\s][^*]*)\*/g, "$1<em>$2</em>");
    return s.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${esc(codes[Number(i)])}</code>`);
  }

  const isTableSep = (line) => /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/.test(line || "");
  const splitRow = (line) =>
    line
      .trim()
      .replace(/^\|/, "")
      .replace(/\|$/, "")
      .split("|")
      .map((c) => c.trim());

  function startsBlock(lines, i) {
    const line = lines[i];
    return (
      /^```/.test(line) ||
      /^#{1,4}\s+/.test(line) ||
      /^\s*[-*]\s+/.test(line) ||
      /^\s*\d+[.)]\s+/.test(line) ||
      (line.includes("|") && isTableSep(lines[i + 1]))
    );
  }

  function renderMarkdown(source) {
    const lines = String(source).replace(/\r\n?/g, "\n").split("\n");
    const out = [];
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];

      if (/^\s*$/.test(line)) {
        i++;
        continue;
      }

      if (/^```/.test(line)) {
        const buf = [];
        i++;
        while (i < lines.length && !/^```/.test(lines[i])) buf.push(lines[i++]);
        i++;
        out.push(`<pre><code>${esc(buf.join("\n"))}</code></pre>`);
        continue;
      }

      const h = /^(#{1,4})\s+(.*)$/.exec(line);
      if (h) {
        const level = Math.min(h[1].length + 2, 6);
        out.push(`<h${level}>${inline(h[2])}</h${level}>`);
        i++;
        continue;
      }

      if (line.includes("|") && isTableSep(lines[i + 1])) {
        const head = splitRow(line);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].includes("|") && !/^\s*$/.test(lines[i])) rows.push(splitRow(lines[i++]));
        const th = head.map((c) => `<th>${inline(c)}</th>`).join("");
        const body = rows.map((r) => `<tr>${r.map((c) => `<td>${inline(c)}</td>`).join("")}</tr>`).join("");
        out.push(`<div class="table-wrap"><table><thead><tr>${th}</tr></thead><tbody>${body}</tbody></table></div>`);
        continue;
      }

      const listMatch = /^\s*([-*]|\d+[.)])\s+/.exec(line);
      if (listMatch) {
        const ordered = /\d/.test(listMatch[1]);
        const itemRe = ordered ? /^\s*\d+[.)]\s+(.*)$/ : /^\s*[-*]\s+(.*)$/;
        const items = [];
        while (i < lines.length && itemRe.test(lines[i])) items.push(itemRe.exec(lines[i++])[1]);
        const tag = ordered ? "ol" : "ul";
        out.push(`<${tag}>${items.map((t) => `<li>${inline(t)}</li>`).join("")}</${tag}>`);
        continue;
      }

      const para = [];
      while (i < lines.length && !/^\s*$/.test(lines[i]) && (para.length === 0 || !startsBlock(lines, i))) {
        para.push(lines[i++]);
      }
      out.push(`<p>${para.map(inline).join("<br>")}</p>`);
    }
    return out.join("");
  }

  // ---------------------------------------------------------------- rendering
  function avatar() {
    const a = el("div", "avatar");
    a.setAttribute("aria-hidden", "true");
    a.innerHTML =
      '<svg viewBox="0 0 32 32" width="18" height="18" fill="currentColor"><path d="M16 5 5 11.5V14h22v-2.5zM7.5 16v8h3.2v-8zm6.1 0v8h4.8v-8zm7.7 0v8h3.2v-8zM5 26v2.5h22V26z"/></svg>';
    return a;
  }

  function addUser(pane, text) {
    const row = el("div", "row user");
    const col = el("div", "col");
    col.appendChild(el("div", "bubble", text));
    row.appendChild(col);
    pane.box.appendChild(row);
    scrollToBottom(pane);
  }

  function usageBlock(data) {
    const t = data.usage.totals;
    const wrap = el("div", "usage");
    const row = el("div", "usage-row");
    const reasoning = (t.reasoning_is_estimate ? "~" : "") + fmt(t.reasoning_tokens);
    const tags = [
      [`tag mode-${data.mode}`, MODE_LABEL[data.mode]],
      ["tag", `${t.llm_calls} LLM call${t.llm_calls === 1 ? "" : "s"}`],
      ["tag", `${t.tool_calls} tool call${t.tool_calls === 1 ? "" : "s"}`],
      ["tag", `in ${fmt(t.input_tokens)}`],
      ["tag", `out ${fmt(t.output_tokens)}`],
      ["tag", `reasoning ${reasoning}`],
      ...(t.cached_input_tokens ? [["tag", `cached ${fmt(t.cached_input_tokens)}`]] : []),
      ["tag", `${data.elapsed_s}s`],
    ];
    tags.forEach(([cls, label]) => row.appendChild(el("span", cls, label)));
    wrap.appendChild(row);

    if (data.usage.steps.length) {
      const details = el("details");
      details.appendChild(el("summary", "", "Step breakdown"));
      const table = el("table", "steps");
      const head = el("tr");
      ["Step", "Input", "Cached", "Output", "Reasoning", "Tool calls"].forEach((h) => head.appendChild(el("th", "", h)));
      table.appendChild(head);
      data.usage.steps.forEach((s) => {
        const tr = el("tr");
        const calls = s.tool_calls.length ? s.tool_calls.join(", ") : "final answer";
        const reason = (s.reasoning_estimated ? "~" : "") + fmt(s.reasoning_tokens);
        [s.step, fmt(s.input_tokens), fmt(s.cached_tokens), fmt(s.output_tokens), reason, calls].forEach((v) =>
          tr.appendChild(el("td", "", String(v)))
        );
        table.appendChild(tr);
      });
      details.appendChild(table);
      wrap.appendChild(details);
    }
    return wrap;
  }

  function addAssistant(pane, data) {
    const row = el("div", "row");
    row.appendChild(avatar());
    const col = el("div", "col");
    const bubble = el("div", "bubble");
    bubble.innerHTML = renderMarkdown(data.answer);
    col.appendChild(bubble);
    col.appendChild(usageBlock(data));
    row.appendChild(col);
    pane.box.appendChild(row);
    scrollToBottom(pane);
  }

  function addError(pane, message) {
    const row = el("div", "row");
    row.appendChild(avatar());
    const col = el("div", "col");
    col.appendChild(el("div", "bubble error", message));
    row.appendChild(col);
    pane.box.appendChild(row);
    scrollToBottom(pane);
  }

  function addNotice(message) {
    // Setup problems affect both modes, so show the notice in each pane.
    MODES.forEach((m) => panes[m].box.appendChild(el("div", "notice", message)));
  }

  function showTyping(pane) {
    const row = el("div", "row");
    row.dataset.typing = "1";
    row.appendChild(avatar());
    const col = el("div", "col");
    const bubble = el("div", "bubble typing");
    const dots = el("div", "dots");
    dots.innerHTML = "<span></span><span></span><span></span>";
    bubble.appendChild(dots);
    bubble.appendChild(el("span", "", WORKING_TEXT[pane.mode]));
    col.appendChild(bubble);
    row.appendChild(col);
    pane.box.appendChild(row);
    scrollToBottom(pane);
  }

  function hideTyping(pane) {
    const t = pane.box.querySelector("[data-typing]");
    if (t) t.remove();
  }

  const WELCOME_TEXT = {
    normal: "Every tool definition is loaded into my context, and I call tools one at a time.",
    codemode: "I discover tools on demand and run one script in a sandbox, returning only the final value.",
  };

  function renderWelcome(pane) {
    const box = el("div", "welcome");
    box.appendChild(el("h2", "", MODE_LABEL[pane.mode]));
    box.appendChild(el("p", "", WELCOME_TEXT[pane.mode]));
    box.appendChild(el("p", "", "Ask one question below; both assistants answer it side by side."));
    pane.box.appendChild(box);
  }

  // Customer ids mentioned in the latest answers (most frequent first).
  function recentCustomerIds() {
    const counts = {};
    MODES.forEach((m) => {
      const last = panes[m].history[panes[m].history.length - 1];
      if (last && last.role === "assistant") (last.content.match(/\bC\d{4}\b/g) || []).forEach((id) => (counts[id] = (counts[id] || 0) + 1));
    });
    return Object.keys(counts).sort((a, b) => counts[b] - counts[a]);
  }

  function suggestions() {
    if (!hasHistory()) return { title: "Try asking", items: STARTERS.slice(0, INITIAL_CHIPS) };
    const items = [];
    const [id] = recentCustomerIds();
    if (id) {
      items.push(
        { label: `Full picture of ${id}`, prompt: `Give me a full picture of customer ${id}: profile, balances, loans, open tickets and churn risk.` },
        { label: `Is ${id} eligible for a new loan?`, prompt: `Is customer ${id} eligible for a new loan? Include credit score, debt summary and any overdue loans.` },
        { label: `Draft a call script for ${id}`, prompt: `Look up customer ${id} and draft a short retention call script for their relationship manager.` }
      );
    }
    STARTERS.filter((s) => !asked.has(s.label)).forEach((s) => items.push(s));
    return { title: "Suggested next questions", items: items.slice(0, MAX_FOLLOWUPS) };
  }

  function renderChips() {
    els.chips.textContent = "";
    if (state.busy) return;
    const { title, items } = suggestions();
    if (!items.length) return;
    els.chips.appendChild(el("div", "chips-title", title));
    items.forEach((s) => {
      const b = el("button", "chip", s.label);
      b.type = "button";
      b.addEventListener("click", () => send(s.prompt, s.label));
      els.chips.appendChild(b);
    });
  }

  function renderStats() {
    MODES.forEach((m) => {
      const p = panes[m];
      $(`#stat-${m}`).textContent = fmt(p.tokens);
      $(`#stat-${m}-cached`).textContent = fmt(p.cached);
      $(`#stat-${m}-sub`).textContent = `${p.replies} repl${p.replies === 1 ? "y" : "ies"}`;
    });
  }

  function updateSend() {
    els.send.disabled = state.busy || els.input.value.trim() === "";
  }

  // ---------------------------------------------------------------- actions
  // Send one question to a single pane; resolves when that pane has its reply (or error).
  async function askPane(pane, text) {
    addUser(pane, text);
    showTyping(pane);
    try {
      const res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: pane.mode, messages: [...pane.history, { role: "user", content: text }] }),
      });
      const body = await res.json().catch(() => ({}));
      hideTyping(pane);
      if (!res.ok) {
        const detail = Array.isArray(body.detail) ? body.detail.map((d) => d.msg).join("; ") : body.detail;
        addError(pane, detail || `Request failed (${res.status}).`);
      } else {
        pane.history.push({ role: "user", content: text }, { role: "assistant", content: body.answer });
        const t = body.usage.totals;
        pane.tokens += t.input_tokens + t.output_tokens;
        pane.cached += t.cached_input_tokens || 0;
        pane.replies += 1;
        addAssistant(pane, body);
        renderStats();
      }
    } catch (err) {
      hideTyping(pane);
      addError(pane, "I couldn't reach the server. Check that it is still running and try again.");
    }
  }

  async function send(text, starterLabel) {
    text = text.trim();
    if (!text || state.busy) return;

    const starter = starterLabel ? STARTERS.find((s) => s.label === starterLabel) : STARTERS.find((s) => s.prompt === text);
    if (starter) asked.add(starter.label);
    document.querySelectorAll(".welcome").forEach((w) => w.remove());
    els.input.value = "";
    autosize();
    state.busy = true;
    renderChips();
    updateSend();

    // Both modes run the same question at the same time.
    await Promise.all(MODES.map((m) => askPane(panes[m], text)));

    state.busy = false;
    renderChips();
    updateSend();
    els.input.focus();
  }

  function newChat() {
    if (state.busy) return;
    asked.clear();
    MODES.forEach((m) => {
      const p = panes[m];
      p.history = [];
      p.box.textContent = "";
      renderWelcome(p);
    });
    renderChips();
    els.input.focus();
  }

  function autosize() {
    els.input.style.height = "auto";
    els.input.style.height = Math.min(els.input.scrollHeight, 140) + "px";
  }

  async function init() {
    renderStats();
    MODES.forEach((m) => renderWelcome(panes[m]));
    renderChips();
    try {
      const res = await fetch("/api/info");
      const info = await res.json();
      Object.entries(info.modes).forEach(([m, v]) => {
        const pill = $(`#tools-${m}`);
        if (!pill) return;
        pill.textContent = `${v.tools} tools ▾`;
        const list = $(`#toollist-${m}`);
        (v.tool_names || []).forEach((n) => list.appendChild(el("li", "", n)));
      });
      els.note.textContent = `Synthetic demo data · model ${info.model} · answers may be inaccurate`;
      if (!info.api_key_configured) {
        addNotice(
          `${info.api_key_var} is not set, so chat replies will fail. Add it to .env and restart the server.`
        );
      }
    } catch (_) {
      addNotice("I can't reach the server yet. Start it with: make web");
    }
  }

  // ---------------------------------------------------------------- wiring
  els.form.addEventListener("submit", (e) => {
    e.preventDefault();
    send(els.input.value);
  });
  els.input.addEventListener("input", () => {
    autosize();
    updateSend();
  });
  els.input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      send(els.input.value);
    }
  });
  els.clear.addEventListener("click", newChat);

  // Tool-name dropdowns: click the pill to toggle, click anywhere else (or Esc) to close.
  function closeToolLists(except) {
    MODES.forEach((m) => {
      if (m === except) return;
      $(`#toollist-${m}`).hidden = true;
      $(`#tools-${m}`).setAttribute("aria-expanded", "false");
    });
  }
  MODES.forEach((m) => {
    $(`#tools-${m}`).addEventListener("click", (e) => {
      e.stopPropagation();
      const list = $(`#toollist-${m}`);
      list.hidden = !list.hidden;
      e.currentTarget.setAttribute("aria-expanded", String(!list.hidden));
      closeToolLists(m);
    });
  });
  document.addEventListener("click", (e) => {
    if (!e.target.closest(".toollist")) closeToolLists(null);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeToolLists(null);
  });

  init();
})();
