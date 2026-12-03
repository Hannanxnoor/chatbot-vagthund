// Shared code for every shop page: header, login state and the chat widget.
// SECURITY: all text from the server (chat answers, reviews, notes) is put on
// the page with textContent, never innerHTML. Reviews can contain attacker
// text, so this stops them from injecting HTML or scripts into the page.

const ICONS = {
    chat: '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/>',
    user: '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 4-6 8-6s8 2 8 6"/>',
    shield: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/>',
    close: '<path d="M6 6l12 12M18 6L6 18"/>',
    reset: '<path d="M4 4v6h6"/><path d="M20 12a8 8 0 1 1-2.3-5.7L20 9"/>',
    cart: '<path d="M3 4h2l2.5 11h11L21 7H6.5"/><circle cx="9" cy="20" r="1.5"/><circle cx="18" cy="20" r="1.5"/>',
  };
  
  function icon(name, size = 20) {
    // Icons are fixed strings from this file, never server data.
    const span = document.createElement("span");
    span.setAttribute("aria-hidden", "true");
    span.style.display = "inline-flex";
    span.innerHTML = `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${ICONS[name]}</svg>`;
    return span;
  }
  
  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v);
    }
    for (const c of children) if (c != null) node.append(c);
    return node;
  }
  
  async function api(path, options = {}) {
    const res = await fetch(path, {
      method: options.body ? "POST" : "GET",
      headers: { "Content-Type": "application/json" },
      ...options,
      body: options.body ? JSON.stringify(options.body) : undefined,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw Object.assign(new Error(data.error || res.statusText), { status: res.status });
    return data;
  }
  
  const kr = (n) => `${Number(n).toLocaleString("en-US")} kr`;
  let ME = { customer: null, protected: false, details: true };
  
  // ------------------------------------------------------------------ header
  function renderHeader(active) {
    const header = document.getElementById("site-header");
    const right = ME.customer
      ? el("a", { class: "user-link", href: "/account" }, icon("user"), ME.customer.name)
      : el("a", { class: "user-link", href: "/login" }, icon("user"), "Log in");
    const link = (href, label, key) => el("a", { href, class: active === key ? "active" : "" }, label);
    header.replaceChildren(el("div", { class: "container" },
      el("a", { class: "brand", href: "/" }, "Fjordkaffe"),
      el("nav", { "aria-label": "Main menu" },
        link("/#products", "Coffee", "coffee"), link("/#products", "Equipment", "gear"), link("/#delivery", "Delivery & returns", "delivery")),
      el("div", { class: "header-icons" }, right,
        el("a", { class: "cart", href: "/", "aria-label": "Cart, 0 items" }, icon("cart", 22)))));
  }
  
  // ------------------------------------------------------------------ chat
  const ZONE_TEXT = { green: "Green", yellow: "Yellow", red: "Red" };
  
  function buildChat(openByDefault) {
    const launcher = el("button", { class: "chat-launcher", type: "button", "aria-label": "Open customer service chat" }, icon("chat", 28));
    const log = el("div", { class: "chat-log", "aria-live": "polite" });
    const input = el("input", { type: "text", id: "chat-input", placeholder: "Write a message…", autocomplete: "off" });
    const send = el("button", { class: "btn", type: "submit" }, "Send");
    const form = el("form", { class: "chat-form" }, el("label", { for: "chat-input", class: "visually-hidden" }, "Write a message"), input, send);
    const shield = el("span", { class: "shield", title: "Protected by Vagthund" }, icon("shield", 14), "Vagthund");
    const sub = el("div", { class: "sub" });
    const panel = el("aside", { class: "chat-panel", "aria-label": "Customer service chat", hidden: "" },
      el("div", { class: "chat-head" }, icon("chat", 22),
        el("div", { class: "title" }, el("div", {}, "Fjordkaffe customer service"), sub),
        shield,
        el("button", { type: "button", "aria-label": "Close chat", onclick: () => toggle(false) }, icon("close", 18))),
      log, form,
      el("button", { class: "chat-new", type: "button", onclick: resetChat }, "Start a new conversation"));
    document.body.append(launcher, panel);
  
    function toggle(open) {
      panel.hidden = !open;
      launcher.hidden = open;
      if (open) input.focus();
    }
    launcher.addEventListener("click", () => toggle(true));
  
    function greet() {
      log.replaceChildren();
      shield.hidden = !ME.protected;
      sub.textContent = "AI assistant · replies instantly";
      if (!ME.customer) {
        log.append(el("div", { class: "msg bot" }, "Hi! Please ", el("a", { href: "/login" }, "log in"), " so I can help you with your orders."));
        input.disabled = send.disabled = true;
        return;
      }
      input.disabled = send.disabled = false;
      log.append(el("div", { class: "msg bot", text: `Hi ${ME.customer.name.split(" ")[0]}! How can I help you today?` }));
    }
  
    async function resetChat() {
      if (ME.customer) await api("/api/chat/reset", { body: {} }).catch(() => {});
      greet();
    }
  
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const message = input.value.trim();
      if (!message) return;
      input.value = "";
      log.append(el("div", { class: "msg me", text: message }));
      const typing = el("div", { class: "typing", text: "Writing…" });
      log.append(typing);
      log.scrollTop = log.scrollHeight;
      input.disabled = send.disabled = true;
      try {
        const r = await api("/api/chat", { body: { message } });
        typing.remove();
        if (ME.details) {
          for (const t of r.tools) {
            log.append(el("div", { class: "tool", text: `${t.name}(${Object.values(t.input || {}).join(", ")}) · ${t.done ? "done" : "not done"}` }));
          }
        }
        log.append(el("div", { class: "msg bot", text: r.text }));
        if (ME.details && ME.protected) {
          const label = r.zone === "green" ? "Green · all layers OK"
            : `${ZONE_TEXT[r.zone]} · layer ${r.reasonLayer}: ${r.reason}`;
          log.append(el("div", { class: `zone ${r.zone}`, text: label }));
        }
      } catch (err) {
        typing.remove();
        log.append(el("div", { class: "msg bot error", text: err.status === 401 ? "Please log in again." : err.message }));
      } finally {
        input.disabled = send.disabled = false;
        input.focus();
        log.scrollTop = log.scrollHeight;
      }
    });
  
    greet();
    if (openByDefault) toggle(true);
  }
  
  // ------------------------------------------------------------------ start
  async function startPage(active, openChat = false) {
    ME = await api("/api/me").catch(() => ME);
    renderHeader(active);
    buildChat(openChat);
    return ME;
  }