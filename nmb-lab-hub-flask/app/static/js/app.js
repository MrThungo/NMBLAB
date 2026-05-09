// Vanilla JS — replaces the old React islands.

// --- Topbar scroll state (landing page) ---
(function () {
  const bar = document.querySelector("[data-topbar]");
  if (!bar) return;
  const onScroll = () => bar.classList.toggle("is-scrolled", window.scrollY > 24);
  window.addEventListener("scroll", onScroll, { passive: true });
  onScroll();
})();

// --- Notification bell ---
(function () {
  const root = document.querySelector("[data-notification-bell]");
  if (!root) return;
  root.innerHTML = `
    <button type="button" data-bell
      class="relative w-9 h-9 grid place-items-center rounded-full hover:bg-slate-800">
      <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"
           fill="none" stroke="currentColor" stroke-width="2"
           class="w-5 h-5 text-slate-200">
        <path d="M15 17h5l-1.4-1.4A2 2 0 0 1 18 14V11a6 6 0 1 0-12 0v3a2 2 0 0 1-.6 1.4L4 17h5"/>
        <path d="M9 17a3 3 0 0 0 6 0"/>
      </svg>
      <span data-bell-dot class="hidden absolute top-1 right-1 w-2 h-2 rounded-full bg-rose-500"></span>
    </button>
    <div data-bell-panel
         class="notif-panel absolute right-4 top-12 w-80 max-h-[60vh] overflow-auto
                bg-slate-900 border border-slate-800 rounded-lg shadow-xl text-sm">
      <div class="px-4 py-3 border-b border-slate-800 font-medium">Notifications</div>
      <div data-bell-list class="divide-y divide-slate-800">
        <div class="px-4 py-6 text-slate-500 text-center">Loading…</div>
      </div>
    </div>`;

  const btn = root.querySelector("[data-bell]");
  const panel = root.querySelector("[data-bell-panel]");
  const list = root.querySelector("[data-bell-list]");
  const dot = root.querySelector("[data-bell-dot]");

  btn.addEventListener("click", () => panel.classList.toggle("open"));
  document.addEventListener("click", (e) => {
    if (!root.contains(e.target)) panel.classList.remove("open");
  });

  async function load() {
    try {
      const res = await fetch("/api/notifications", { credentials: "same-origin" });
      const items = await res.json();
      if (!Array.isArray(items) || items.length === 0) {
        list.innerHTML = `<div class="px-4 py-6 text-slate-500 text-center">No notifications.</div>`;
        dot.classList.add("hidden");
        return;
      }
      const unread = items.some(i => !i.read);
      dot.classList.toggle("hidden", !unread);
      list.innerHTML = items.map(n => `
        <a href="${n.link || "#"}" data-id="${n.id}"
           class="block px-4 py-3 hover:bg-slate-800 ${n.read ? "opacity-60" : ""}">
          <div class="font-medium">${escape(n.title)}</div>
          ${n.body ? `<div class="text-xs text-slate-400 mt-0.5">${escape(n.body)}</div>` : ""}
          <div class="text-[10px] text-slate-500 mt-1">${new Date(n.created_at).toLocaleString()}</div>
        </a>`).join("");
      list.querySelectorAll("a[data-id]").forEach(a => {
        a.addEventListener("click", () => {
          fetch(`/api/notifications/${a.dataset.id}/read`,
            { method: "POST", credentials: "same-origin" });
        });
      });
    } catch (e) {
      list.innerHTML = `<div class="px-4 py-6 text-rose-400 text-center">Failed to load.</div>`;
    }
  }
  function escape(s) {
    return String(s).replace(/[&<>"']/g, c => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    }[c]));
  }
  load();
  setInterval(load, 10000);
})();

// --- Blocked-user heartbeat: instantly logs the user out + shows a modal alert ---
(function () {
  const modal = document.querySelector("[data-blocked-modal]");
  if (!modal) return;
  let triggered = false;
  async function check() {
    if (triggered) return;
    try {
      const r = await fetch("/api/me", { credentials: "same-origin", cache: "no-store" });
      if (r.status === 401) return; // not logged in
      const data = await r.json();
      if (data && data.blocked) {
        triggered = true;
        modal.classList.remove("hidden");
        // Fire-and-forget logout, then bounce to login.
        setTimeout(() => { window.location.href = "/auth/logout"; }, 1800);
      }
    } catch (e) { /* network blip */ }
  }
  check();
  setInterval(check, 4000);
})();

// --- Snappy nav: prefetch internal links on hover so navigation feels instant. ---
(function () {
  const seen = new Set();
  function prefetch(url) {
    if (seen.has(url)) return;
    seen.add(url);
    const link = document.createElement("link");
    link.rel = "prefetch"; link.href = url; link.as = "document";
    document.head.appendChild(link);
  }
  document.addEventListener("mouseover", (e) => {
    const a = e.target.closest && e.target.closest("a[href]");
    if (!a) return;
    const href = a.getAttribute("href");
    if (!href || href.startsWith("#") || href.startsWith("mailto:") || href.startsWith("javascript:")) return;
    try {
      const u = new URL(href, location.href);
      if (u.origin !== location.origin) return;
      // Skip mutating endpoints and downloads.
      if (/\.(pdf|csv|zip|png|jpg|jpeg|svg)(\?|$)/i.test(u.pathname)) return;
      if (/(logout|delete|block|unblock|cancel|reset-password)/i.test(u.pathname)) return;
      prefetch(u.pathname + u.search);
    } catch (_) {}
  }, { passive: true });
})();

// --- Capture form: live abnormal-flag preview ---
document.querySelectorAll("[data-flag-preview]").forEach(out => {
  const id = out.getAttribute("data-flag-preview");
  const lo = parseFloat(out.getAttribute("data-low"));
  const hi = parseFloat(out.getAttribute("data-high"));
  const input = document.querySelector(`[data-capture-input="${id}"]`);
  if (!input) return;
  const update = () => {
    const v = parseFloat(input.value);
    if (!isFinite(v)) { out.textContent = ""; return; }
    if (isFinite(lo) && v < lo) { out.textContent = "↓ low (will flag)"; out.className = "mt-2 text-xs text-amber-400"; }
    else if (isFinite(hi) && v > hi) { out.textContent = "↑ high (will flag)"; out.className = "mt-2 text-xs text-amber-400"; }
    else { out.textContent = "✓ within reference range"; out.className = "mt-2 text-xs text-emerald-400"; }
  };
  input.addEventListener("input", update);
  update();
});
