"use strict";

// Every piece of text from the server reaches the page through textContent or a text node.
// There is no HTML parsing anywhere in this file, so hostile tool output stays inert.

const root = document.getElementById("app");
const state = { csrf: null, view: "approvals", source: null, status: "", error: false, undo: null };

function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs || {})) {
    if (name === "class") node.className = value;
    else if (name === "text") node.textContent = value;
    else if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value);
  }
  for (const child of children.flat()) {
    if (child !== null && child !== undefined) node.append(child);
  }
  return node;
}

function text(tag, value, cls) {
  return el(tag, cls ? { class: cls, text: String(value) } : { text: String(value) });
}

async function api(method, path, body) {
  const headers = {};
  const init = { method, headers, credentials: "same-origin" };
  if (method !== "GET") {
    headers["Content-Type"] = "application/json";
    headers["X-CSRF-Token"] = state.csrf || "";
    init.body = JSON.stringify(body || {});
  }
  const response = await fetch(path, init);
  let data = {};
  try {
    data = await response.json();
  } catch (_) {
    data = {};
  }
  if (response.status === 401) {
    state.csrf = null;
    stopEvents();
    render();
  }
  if (!response.ok) throw new Error(data.error || "request failed");
  return data;
}

function setStatus(message, error) {
  state.status = message;
  state.error = Boolean(error);
  const node = document.getElementById("status");
  if (node) {
    node.textContent = message;
    node.className = error ? "status error" : "status";
  }
}

async function act(task, done) {
  try {
    await task();
    if (done) setStatus(done, false);
  } catch (error) {
    setStatus(error.message, true);
  }
  refresh();
}

function badge(value, kind) {
  return text("span", value, kind ? "badge " + kind : "badge");
}

function diffBlock(value) {
  const block = el("pre", { class: "diff" });
  for (const line of String(value).split("\n")) {
    const cls = line.startsWith("+") ? "add" : line.startsWith("-") ? "del" : "";
    block.append(el("span", cls ? { class: cls, text: line || " " } : { text: line || " " }));
  }
  return block;
}

// ---- login ---------------------------------------------------------------------------------

function loginView() {
  const input = el("input", {
    type: "password",
    autocomplete: "off",
    "aria-label": "Bootstrap secret",
    size: "44",
  });
  const submit = async () => {
    try {
      const data = await fetch("/api/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({ secret: input.value }),
      });
      input.value = "";
      const body = await data.json();
      if (!data.ok) throw new Error(body.error || "login failed");
      state.csrf = body.csrf;
      startEvents();
      render();
    } catch (error) {
      setStatus(error.message, true);
    }
  };
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") submit();
  });
  return el(
    "section",
    { class: "card" },
    text("h1", "Cloakroom Control Room"),
    text(
      "p",
      "Paste the one-time secret from the owner-only file the daemon wrote in its run directory. " +
        "It works once and then expires.",
      "muted",
    ),
    el("div", { class: "row" }, input, el("button", { onclick: submit, text: "Sign in" })),
    el("div", { id: "status", class: "status", role: "status" }),
  );
}

// ---- view 1: approval cards ----------------------------------------------------------------

const picked = new Set();

function approvalCard(card) {
  const decide = (approved) =>
    act(
      () => api("POST", "/api/approvals/decision", { id: card.id, approved, hash: card.hash }),
      approved ? "Approved." : "Denied.",
    );
  const box = el("input", { type: "checkbox", "aria-label": "Select for batch" });
  box.checked = picked.has(card.id);
  box.addEventListener("change", () => (box.checked ? picked.add(card.id) : picked.delete(card.id)));
  const chain = el("span", { class: "chain" });
  for (const link of card.taint_lineage) chain.append(text("span", link, "link"));
  return el(
    "article",
    { class: "card" },
    el(
      "div",
      { class: "row" },
      card.batchable ? box : null,
      text("strong", card.tool_id),
      badge(card.r_class, card.r_class === "R4" ? "danger" : "warn"),
      badge(card.sink_class),
      ...card.flags.map((flag) => badge(flag, "danger")),
    ),
    card.destinations.length
      ? el("div", { class: "row" }, text("span", "To:", "muted"), ...card.destinations.map((d) => text("code", d)))
      : null,
    card.taint_lineage.length
      ? el("div", { class: "row" }, text("span", "Tainted by:", "muted"), chain)
      : null,
    card.reason ? el("div", { class: "row" }, text("span", "Why:", "muted"), text("span", card.reason)) : null,
    text("pre", card.preview),
    el(
      "div",
      { class: "row muted" },
      text("span", "Payload hash " + card.hash.slice(0, 16) + "…"),
      text("span", "Expires " + card.expires_at),
    ),
    el(
      "div",
      { class: "row" },
      el("button", { class: "approve", onclick: () => decide(true), text: "Approve this exact payload" }),
      el("button", { class: "deny", onclick: () => decide(false), text: "Deny" }),
    ),
  );
}

async function approvalsView(container) {
  const data = await api("GET", "/api/approvals");
  container.append(text("h2", "Pending approvals (" + data.cards.length + ")"));
  const batchable = data.cards.filter((card) => card.batchable);
  for (const id of [...picked]) if (!batchable.some((card) => card.id === id)) picked.delete(id);
  if (batchable.length > 1) {
    const send = (approved) => {
      const chosen = batchable.filter((card) => picked.has(card.id));
      if (!chosen.length) return setStatus("Select at least one local write.", true);
      const hashes = Object.fromEntries(chosen.map((card) => [card.id, card.hash]));
      return act(
        () => api("POST", "/api/approvals/batch", { ids: chosen.map((c) => c.id), approved, hashes }),
        approved ? "Approved the selected writes." : "Denied the selected writes.",
      );
    };
    container.append(
      el(
        "div",
        { class: "row" },
        text("span", "Batch (untrusted local writes only):", "muted"),
        el("button", { class: "approve", onclick: () => send(true), text: "Approve selected" }),
        el("button", { class: "deny", onclick: () => send(false), text: "Deny selected" }),
      ),
    );
  }
  if (!data.cards.length) container.append(text("p", "Nothing is waiting for you.", "muted"));
  for (const card of data.cards) container.append(approvalCard(card));
}

// ---- view 2: timeline, verified undo, conflict diff ----------------------------------------

let timelineRows = [];

async function timelineView(container) {
  const data = await api("GET", "/api/timeline?limit=50");
  timelineRows = data.entries;
  container.append(text("h2", "Write-ahead log"));
  if (state.undo) {
    container.append(
      el(
        "div",
        { class: "card" },
        text("strong", "Undo result: " + state.undo.status),
        state.undo.diff ? diffBlock(state.undo.diff) : null,
      ),
    );
  }
  const body = el("tbody");
  for (const row of timelineRows) {
    const undo = row.undoable
      ? el("button", { onclick: () => doUndo(row.tx_id), text: "Verified undo" })
      : null;
    const inspect = el("button", {
      onclick: () => {
        state.inspect = row.entry_id;
        switchView("local");
      },
      text: "Local view",
    });
    body.append(
      el(
        "tr",
        {},
        text("td", row.seq_no),
        text("td", row.tool_id),
        el("td", {}, badge(row.r_class)),
        el("td", {}, badge(row.status, row.status === "COMMITTED" ? "ok" : row.status === "UNCERTAIN" ? "warn" : "")),
        text("td", row.tx_id.slice(0, 8)),
        el("td", { class: "row" }, undo, inspect),
      ),
    );
  }
  container.append(
    el(
      "table",
      {},
      el("thead", {}, el("tr", {}, ...["#", "Tool", "Class", "Status", "Tx", ""].map((h) => text("th", h)))),
      body,
    ),
  );
}

async function doUndo(txId) {
  try {
    state.undo = await api("POST", "/api/undo", { tx_id: txId });
    setStatus("Undo: " + state.undo.status, state.undo.status !== "COMPENSATED");
  } catch (error) {
    setStatus(error.message, true);
  }
  refresh();
}

// ---- view 3: de-cloaked local view ----------------------------------------------------------

async function localView(container) {
  const input = el("input", { type: "text", "aria-label": "Entry id", size: "36" });
  input.value = state.inspect || "";
  const out = el("div");
  const show = async () => {
    out.replaceChildren();
    try {
      const data = await api("POST", "/api/decloak", { entry_id: input.value.trim() });
      out.append(
        el(
          "div",
          { class: "row" },
          text("strong", data.entry.tool_id),
          badge(data.entry.status),
          badge(data.revealed + " revealed", "ok"),
          badge(data.withheld + " kept hidden", data.withheld ? "warn" : ""),
          data.available ? null : badge("no local restore connected", "warn"),
        ),
      );
      for (const part of ["arguments", "result"]) {
        out.append(
          text("h2", part),
          el(
            "div",
            { class: "columns" },
            el("div", {}, text("span", "What the model saw", "muted"), text("pre", data[part].cloaked)),
            el("div", {}, text("span", "Local value", "muted"), text("pre", data[part].local)),
          ),
        );
      }
    } catch (error) {
      setStatus(error.message, true);
    }
  };
  container.append(
    text("h2", "De-cloaked local view"),
    text(
      "p",
      "Shown only here. Secrets such as [SECRET_1] are never revealed, even locally.",
      "muted",
    ),
    el("div", { class: "row" }, input, el("button", { onclick: show, text: "Show" })),
    out,
  );
  if (input.value) show();
}

// ---- view 4: clean context, scoped declassification, pin re-approval ------------------------

async function contextView(container) {
  const taint = await api("GET", "/api/taint");
  container.append(text("h2", "Taint and clean context"));
  if (!taint.connected) container.append(text("p", "Taint controls are not connected.", "muted"));
  for (const session of taint.sessions) {
    const rows = el("tbody");
    for (const source of session.sources) {
      rows.append(
        el(
          "tr",
          {},
          text("td", source.tool_id),
          el("td", {}, badge(source.integrity, source.integrity === "UNTRUSTED" ? "danger" : "")),
          text("td", source.since),
          el(
            "td",
            {},
            source.dismissed
              ? text("span", "dismissed", "muted")
              : el("button", {
                  onclick: () =>
                    act(
                      () => api("POST", "/api/taint/dismiss", { session_id: session.session_id, source_id: source.source_id }),
                      "Source dismissed.",
                    ),
                  text: "Dismiss",
                }),
          ),
        ),
      );
    }
    container.append(
      el(
        "article",
        { class: "card" },
        el(
          "div",
          { class: "row" },
          text("strong", "Session " + session.session_id.slice(0, 8)),
          el("button", {
            class: "deny",
            onclick: () => {
              if (window.confirm("Start a clean context for this session?")) {
                act(() => api("POST", "/api/taint/reset", { session_id: session.session_id }), "Context reset.");
              }
            },
            text: "Clean-context reset",
          }),
        ),
        el("table", {}, rows),
        grantForm(session.session_id),
      ),
    );
  }

  const pins = await api("GET", "/api/pins");
  container.append(text("h2", "Pin re-approval"));
  if (!pins.connected) container.append(text("p", "Pin review is not connected.", "muted"));
  else if (!pins.drifts.length) container.append(text("p", "Every tool matches its pin.", "muted"));
  for (const drift of pins.drifts) {
    container.append(
      el(
        "article",
        { class: "card" },
        el(
          "div",
          { class: "row" },
          text("strong", drift.server_id + "." + drift.tool_name),
          badge(drift.status, drift.can_accept ? "warn" : "danger"),
          ...drift.reasons.map((reason) => badge(reason)),
        ),
        drift.diff ? diffBlock(drift.diff) : null,
        drift.can_accept
          ? el("button", {
              class: "approve",
              onclick: () =>
                act(
                  () => api("POST", "/api/pins/accept", { server_id: drift.server_id, tool_name: drift.tool_name }),
                  "Pin accepted.",
                ),
              text: "Accept reviewed change",
            })
          : text("p", "Structural or high-severity change: re-pin it with the init wizard.", "muted"),
      ),
    );
  }
}

function grantForm(sessionId) {
  const scope = el("select", { "aria-label": "Scope" });
  for (const value of ["single_action", "destination", "source"]) scope.append(el("option", { value, text: value }));
  const target = el("input", { type: "text", "aria-label": "Target", placeholder: "target value" });
  const ttl = el("input", { type: "number", min: "1", max: "3600", value: "300", "aria-label": "Seconds" });
  return el(
    "div",
    { class: "row" },
    text("span", "Scoped declassification:", "muted"),
    scope,
    target,
    ttl,
    el("button", {
      onclick: () =>
        act(
          () =>
            api("POST", "/api/taint/grant", {
              session_id: sessionId,
              scope: scope.value,
              target_value: target.value,
              ttl_seconds: Number(ttl.value),
            }),
          "Grant created; it expires on its own.",
        ),
      text: "Grant",
    }),
  );
}

// ---- shell ----------------------------------------------------------------------------------

const VIEWS = {
  approvals: ["Approvals", approvalsView],
  timeline: ["Timeline & undo", timelineView],
  local: ["Local view", localView],
  context: ["Context & pins", contextView],
};

function switchView(name) {
  state.view = name;
  render();
}

async function refresh() {
  const container = document.getElementById("view");
  if (!container || !state.csrf) return;
  const next = el("div");
  try {
    await VIEWS[state.view][1](next);
  } catch (error) {
    next.append(text("p", error.message, "status error"));
  }
  container.replaceChildren(...next.childNodes);
}

function render() {
  if (!state.csrf) {
    root.replaceChildren(loginView());
    return;
  }
  const nav = el("nav");
  for (const [name, [label]] of Object.entries(VIEWS)) {
    nav.append(el("button", { class: name === state.view ? "active" : "", onclick: () => switchView(name), text: label }));
  }
  root.replaceChildren(
    el(
      "header",
      { class: "bar" },
      text("h1", "Cloakroom Control Room"),
      nav,
      el("button", {
        onclick: async () => {
          try {
            await api("POST", "/api/logout", {});
          } finally {
            state.csrf = null;
            stopEvents();
            render();
          }
        },
        text: "Sign out",
      }),
    ),
    el("div", { id: "status", class: state.error ? "status error" : "status", role: "status", text: state.status }),
    el("section", { id: "view" }),
  );
  refresh();
}

// ---- live updates ---------------------------------------------------------------------------

let timer = null;

function startEvents() {
  stopEvents();
  const source = new EventSource("/api/events");
  const poke = () => {
    clearTimeout(timer);
    timer = setTimeout(refresh, 150);
  };
  for (const kind of ["approval", "timeline", "taint", "pin"]) source.addEventListener(kind, poke);
  source.addEventListener("error", () =>
    setStatus("Live updates disconnected; reload to retry.", true),
  );
  state.source = source;
}

function stopEvents() {
  if (state.source) state.source.close();
  state.source = null;
}

(async function boot() {
  try {
    const response = await fetch("/api/session", { credentials: "same-origin" });
    if (response.ok) {
      state.csrf = (await response.json()).csrf;
      startEvents();
    }
  } catch (_) {
    state.csrf = null;
  }
  render();
})();
