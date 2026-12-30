/* ==========================================================================
   Different Event Planner — Owner Studio JS (Safe DOM only, zero innerHTML)
   ========================================================================== */
(function () {
  "use strict";

  const state = {
    csrfToken: "",
    ownerId: "",
    currency: "₹",
    statusFilter: "all",
    dateFilter: "",
    searchQuery: "",
    overview: null,
    activeTab: "overview",
    pendingResetToken: "",
  };

  // Helpers
  const $ = (id) => document.getElementById(id);

  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    if (attrs) {
      Object.entries(attrs).forEach(([k, v]) => {
        if (v === undefined || v === null || v === false) return;
        if (k === "className") node.className = v;
        else if (k === "textContent") node.textContent = v;
        else if (k === "dataset") Object.entries(v).forEach(([dk, dv]) => { node.dataset[dk] = dv; });
        else if (k.startsWith("on")) { if (typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v); }
        else if (v === true) node.setAttribute(k, "");
        else node.setAttribute(k, String(v));
      });
    }
    if (children) {
      (Array.isArray(children) ? children : [children]).forEach((c) => {
        if (c === null || c === undefined || c === false) return;
        node.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
      });
    }
    return node;
  }

  function safeUrl(url) {
    if (!url || typeof url !== "string") return "";
    const s = url.trim();
    if (s.startsWith("/static/") || s.startsWith("/media/")) return s;
    try {
      const u = new URL(s, window.location.origin);
      if (u.protocol === "https:" || u.protocol === "http:") return u.href;
    } catch (_e) {
      return "";
    }
    return "";
  }

  function formatMoney(amount) {
    const num = Number(amount || 0);
    return `${state.currency}${num.toLocaleString("en-IN", { maximumFractionDigits: 2 })}`;
  }

  let toastTimer = null;
  function showToast(msg) {
    const t = $("toast");
    if (!t) return;
    t.textContent = msg;
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.hidden = true; }, 3400);
  }

  function showAuthMessage(type, msg) {
    const err = $("authAlert");
    const ok = $("authSuccess");
    if (err) { err.hidden = true; err.textContent = ""; }
    if (ok) { ok.hidden = true; ok.textContent = ""; }
    if (!msg) return;
    if (type === "ok" && ok) { ok.textContent = msg; ok.hidden = false; }
    else if (err) { err.textContent = msg; err.hidden = false; }
  }

  async function api(path, options) {
    const opts = Object.assign({ headers: {} }, options || {});
    const isFormData = opts.body instanceof FormData;
    if (opts.body && !isFormData && typeof opts.body !== "string") {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    if (opts.method && !["GET", "HEAD"].includes(opts.method.toUpperCase()) && state.csrfToken) {
      opts.headers["X-CSRF-Token"] = state.csrfToken;
    }
    const res = await fetch(path, opts);
    const data = await res.json().catch(() => ({}));
    if (res.status === 401 && path.startsWith("/api/admin/") && path !== "/api/admin/login" && path !== "/api/admin/reset-password") {
      showAuthView("login");
      showAuthMessage("error", data.error || "Session expired. Please sign in again.");
      throw new Error(data.error || "Unauthorized");
    }
    if (!res.ok) {
      throw new Error(data.error || `Request failed (${res.status})`);
    }
    return data;
  }

  // Modal helpers
  function openModal(title, contentNode) {
    $("modalTitle").textContent = title;
    const body = $("modalBody");
    body.replaceChildren(contentNode);
    $("modalBackdrop").hidden = false;
  }

  function closeModal() {
    $("modalBackdrop").hidden = true;
    $("modalBody").replaceChildren();
  }

  $("modalCloseBtn").addEventListener("click", closeModal);
  $("modalBackdrop").addEventListener("click", (e) => {
    if (e.target === $("modalBackdrop")) closeModal();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("modalBackdrop").hidden) closeModal();
  });

  // Password show/hide toggles
  document.querySelectorAll("[data-toggle-pw]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = $(btn.dataset.togglePw);
      if (!target) return;
      const isPw = target.type === "password";
      target.type = isPw ? "text" : "password";
      btn.textContent = isPw ? "Hide" : "Show";
    });
  });

  // Auth View Switching
  function showAuthView(which) {
    $("authScreen").hidden = false;
    $("dashboardApp").hidden = true;
    $("setupView").hidden = which !== "setup";
    $("recoveryShowView").hidden = which !== "recovery-show";
    $("loginView").hidden = which !== "login";
    $("forgotView").hidden = which !== "forgot";
  }

  function setForgotTab(tab) {
    document.querySelectorAll("[data-forgot-tab]").forEach((b) => {
      b.classList.toggle("is-active", b.dataset.forgotTab === tab);
    });
    $("forgotEmailForm").hidden = tab !== "email";
    $("resetCodeForm").hidden = tab !== "code";
  }

  document.querySelectorAll("[data-forgot-tab]").forEach((b) => {
    b.addEventListener("click", () => setForgotTab(b.dataset.forgotTab));
  });
  $("goForgotBtn").addEventListener("click", () => {
    showAuthMessage("", "");
    setForgotTab("email");
    showAuthView("forgot");
  });
  $("backToLoginBtn").addEventListener("click", () => {
    state.pendingResetToken = "";
    $("resetOwnerIdWrap").hidden = false;
    $("resetCodeWrap").hidden = false;
    showAuthMessage("", "");
    showAuthView("login");
  });

  // Boot check & ?reset_token= detection (immediately strip from URL!)
  async function boot() {
    const params = new URLSearchParams(window.location.search);
    const token = params.get("reset_token");
    if (token) {
      state.pendingResetToken = token;
      window.history.replaceState({}, document.title, window.location.pathname);
    }

    try {
      const status = await api("/api/admin/status");
      if (status.authenticated) {
        state.csrfToken = status.csrf_token || "";
        state.ownerId = status.owner_id || "";
        $("persistenceWarn").hidden = !(status.persistence && status.persistence.ephemeral_warning);
        $("authScreen").hidden = true;
        $("dashboardApp").hidden = false;
        await loadOverview();
        return;
      }
      if (status.needs_setup) {
        $("setupTokenField").hidden = !status.setup_requires_token;
        if (status.setup_locked) {
          showAuthMessage("error", "Set OWNER_ID and OWNER_PASSWORD (or SETUP_TOKEN) in Vercel Environment Variables first.");
        }
        showAuthView("setup");
        return;
      }
      if (state.pendingResetToken) {
        showAuthView("forgot");
        setForgotTab("code");
        $("resetOwnerIdWrap").hidden = true;
        $("resetCodeWrap").hidden = true;
        showAuthMessage("ok", "Reset link verified format. Choose your new strong password below.");
        return;
      }
      showAuthView("login");
    } catch (err) {
      showAuthView("login");
      showAuthMessage("error", err.message);
    }
  }

  // First-time setup submit
  $("setupForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    showAuthMessage("", "");
    try {
      const res = await api("/api/admin/setup", {
        method: "POST",
        body: {
          setup_token: ($("setup_token").value || "").trim(),
          owner_id: ($("setup_owner_id").value || "").trim(),
          email: ($("setup_email").value || "").trim(),
          password: $("setup_password").value || "",
        },
      });
      state.csrfToken = res.csrf_token;
      state.ownerId = res.owner_id;
      const grid = $("recoveryCodesGrid");
      grid.replaceChildren(...(res.recovery_codes || []).map((c) => el("div", { className: "recovery-code-pill", textContent: c })));
      $("copyCodesBtn").onclick = () => {
        navigator.clipboard?.writeText((res.recovery_codes || []).join("\n"));
        showToast("Recovery codes copied.");
      };
      showAuthView("recovery-show");
    } catch (err) {
      showAuthMessage("error", err.message);
    }
  });

  $("continueToDashBtn").addEventListener("click", async () => {
    $("authScreen").hidden = true;
    $("dashboardApp").hidden = false;
    await loadOverview();
  });

  // Login submit
  $("loginForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    showAuthMessage("", "");
    const btn = $("loginSubmitBtn");
    btn.disabled = true;
    try {
      const res = await api("/api/admin/login", {
        method: "POST",
        body: {
          owner_id: ($("login_owner_id").value || "").trim(),
          password: $("login_password").value || "",
        },
      });
      state.csrfToken = res.csrf_token;
      state.ownerId = res.owner_id;
      $("login_password").value = "";
      $("authScreen").hidden = true;
      $("dashboardApp").hidden = false;
      await loadOverview();
    } catch (err) {
      showAuthMessage("error", err.message);
    } finally {
      btn.disabled = false;
    }
  });

  // Forgot password email request
  $("forgotEmailForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    showAuthMessage("", "");
    try {
      const res = await api("/api/admin/forgot-password", {
        method: "POST",
        body: { identifier: ($("forgot_identifier").value || "").trim() },
      });
      showAuthMessage("ok", res.message || "Reset instructions processed.");
      if (!res.email_configured) {
        setForgotTab("code");
      }
    } catch (err) {
      showAuthMessage("error", err.message);
    }
  });

  // Reset password (email token OR recovery code)
  $("resetCodeForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    showAuthMessage("", "");
    try {
      const payload = { new_password: $("reset_new_password").value || "" };
      if (state.pendingResetToken) {
        payload.reset_token = state.pendingResetToken;
      } else {
        payload.owner_id = ($("reset_owner_id").value || "").trim();
        payload.recovery_code = ($("reset_recovery_code").value || "").trim();
      }
      const res = await api("/api/admin/reset-password", { method: "POST", body: payload });
      state.pendingResetToken = "";
      $("resetOwnerIdWrap").hidden = false;
      $("resetCodeWrap").hidden = false;
      $("resetCodeForm").reset();
      showAuthView("login");
      showAuthMessage("ok", res.message || "Password updated.");
    } catch (err) {
      showAuthMessage("error", err.message);
    }
  });

  // Logout
  $("logoutBtn").addEventListener("click", async () => {
    try {
      await api("/api/admin/logout", { method: "POST" });
    } catch (_e) {}
    state.csrfToken = "";
    state.overview = null;
    showAuthView("login");
    showAuthMessage("ok", "Signed out safely.");
  });

  // Sidebar / Tabs
  const tabTitles = {
    overview: "Overview",
    bookings: "Bookings & Payments",
    events: "Events Manager",
    gallery: "Gallery (Photos & Videos)",
    reviews: "Reviews & Google Link",
    settings: "Brand, Logo & Footer",
    policies: "Terms & Cancellation",
    reports: "Weekly / Monthly / Yearly Reports",
    security: "Security & Account",
  };

  function switchTab(tabName) {
    state.activeTab = tabName;
    document.querySelectorAll(".sidebar-btn[data-tab]").forEach((b) => {
      b.classList.toggle("is-active", b.dataset.tab === tabName);
    });
    document.querySelectorAll(".dock-btn[data-jump-tab]").forEach((b) => {
      b.classList.toggle("is-active", b.dataset.jumpTab === tabName);
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.hidden = p.id !== `tab-${tabName}`;
    });
    $("tabTitle").textContent = tabTitles[tabName] || "Studio";
    if ($("adminBottomDock")) $("adminBottomDock").hidden = false;
    if (tabName === "reports") loadReport(currentReportPeriod);
    $("sidebar").classList.remove("is-open");
    $("sidebarScrim").classList.remove("is-open");
  }

  document.querySelectorAll(".sidebar-btn[data-tab]").forEach((b) => {
    b.addEventListener("click", () => switchTab(b.dataset.tab));
  });
  document.querySelectorAll("[data-jump-tab]").forEach((b) => {
    b.addEventListener("click", () => {
      switchTab(b.dataset.jumpTab);
      const dm = $("adminPortfolioDropMenu");
      const db = $("adminPortfolioDropBtn");
      if (dm && db) {
        dm.classList.remove("is-open");
        dm.setAttribute("aria-hidden", "true");
        db.setAttribute("aria-expanded", "false");
      }
    });
  });

  // Admin pill Portfolio squircle dropdown & pill search
  const aDropBtn = $("adminPortfolioDropBtn");
  const aDropMenu = $("adminPortfolioDropMenu");
  if (aDropBtn && aDropMenu) {
    const setADrop = (open) => {
      aDropBtn.setAttribute("aria-expanded", String(open));
      aDropMenu.classList.toggle("is-open", open);
      aDropMenu.setAttribute("aria-hidden", String(!open));
    };
    aDropBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      setADrop(aDropBtn.getAttribute("aria-expanded") !== "true");
    });
    document.addEventListener("click", (e) => {
      if (!aDropMenu.contains(e.target) && e.target !== aDropBtn) setADrop(false);
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") setADrop(false);
    });
  }

  const aSearchForm = $("adminPillSearchForm");
  const aSearchInput = $("adminPillSearchInput");
  if (aSearchForm && aSearchInput) {
    aSearchForm.addEventListener("submit", (e) => {
      e.preventDefault();
      state.searchQuery = aSearchInput.value.trim().toLowerCase();
      if ($("bookingSearch")) $("bookingSearch").value = aSearchInput.value.trim();
      switchTab("bookings");
      renderBookings();
    });
  }
  // Dark Mode Toggle (persisted)
  const aRoot = document.documentElement;
  const savedAdminTheme = localStorage.getItem("dep_theme") || "light";
  aRoot.setAttribute("data-theme", savedAdminTheme);
  if ($("adminThemeToggleBtn")) {
    $("adminThemeToggleBtn").addEventListener("click", () => {
      const next = aRoot.getAttribute("data-theme") === "dark" ? "light" : "dark";
      aRoot.setAttribute("data-theme", next);
      localStorage.setItem("dep_theme", next);
      if ($("adminThemeLabel")) $("adminThemeLabel").textContent = next === "dark" ? "Light Mode" : "Dark Mode";
    });
  }

  // Safe Delete Confirmation Modal (must type "delete")
  let pendingDeleteFn = null;
  const closeDeleteModal = () => {
    pendingDeleteFn = null;
    if ($("deleteConfirmBackdrop")) $("deleteConfirmBackdrop").hidden = true;
    if ($("deleteConfirmInput")) $("deleteConfirmInput").value = "";
    if ($("deleteConfirmBtn")) $("deleteConfirmBtn").disabled = true;
  };
  function confirmTypeDelete(label, onConfirm) {
    pendingDeleteFn = onConfirm;
    $("deleteConfirmDesc").textContent = `You are about to permanently delete "${label}". This action cannot be undone.`;
    $("deleteConfirmInput").value = "";
    $("deleteConfirmBtn").disabled = true;
    $("deleteConfirmBackdrop").hidden = false;
    setTimeout(() => $("deleteConfirmInput").focus(), 50);
  }
  if ($("deleteConfirmInput")) {
    $("deleteConfirmInput").addEventListener("input", () => {
      $("deleteConfirmBtn").disabled = $("deleteConfirmInput").value.trim().toLowerCase() !== "delete";
    });
  }
  if ($("deleteConfirmBtn")) {
    $("deleteConfirmBtn").addEventListener("click", async () => {
      const fn = pendingDeleteFn;
      closeDeleteModal();
      if (typeof fn === "function") await fn();
    });
  }
  if ($("deleteCancelBtn")) $("deleteCancelBtn").addEventListener("click", closeDeleteModal);
  if ($("deleteCancelBtn2")) $("deleteCancelBtn2").addEventListener("click", closeDeleteModal);

  // Safe null checks for removed top pill elements
  if ($("drawerToggle")) {
    $("drawerToggle").addEventListener("click", () => {
      $("sidebar").classList.toggle("is-open");
      $("sidebarScrim").classList.toggle("is-open");
    });
  }
  if ($("sidebarScrim")) {
    $("sidebarScrim").addEventListener("click", () => {
      $("sidebar").classList.remove("is-open");
      $("sidebarScrim").classList.remove("is-open");
    });
  }
  $("refreshBtn").addEventListener("click", () => loadOverview(true));

  // Load Overview
  async function loadOverview(toastOnDone) {
    try {
      const data = await api("/api/admin/overview");
      state.overview = data;
      state.currency = (data.settings && data.settings.currency_symbol) || "₹";
      $("ownerBadge").textContent = `Signed in as ${data.account.owner_id}`;
      $("sidebarBrandName").textContent = (data.settings && data.settings.brand_name) || "Different Event Planner";
      renderOverview();
      renderBookings();
      renderEvents();
      renderGallery();
      renderReviews();
      populateSettings();
      populatePolicies();
      renderSecurity();
      if (toastOnDone) showToast("Dashboard refreshed.");
    } catch (err) {
      if (err.message !== "Unauthorized") showToast(err.message);
    }
  }

  if ($("dockQuickAddBtn")) {
    $("dockQuickAddBtn").addEventListener("click", () => {
      switchTab("events");
      openEventModal(null);
    });
  }

  // Render Overview (Spatial Glass Hero Bento + Bar Chart + Circular Progress Rings)
  function renderOverview() {
    const k = state.overview.kpis;
    if ($("adminBottomDock")) $("adminBottomDock").hidden = false;

    const pctPaid = k.contract_total > 0 ? Math.min(100, Math.round((k.collected_total / k.contract_total) * 100)) : 0;
    const pctConf = k.total_bookings > 0 ? Math.min(100, Math.round((k.confirmed_count / k.total_bookings) * 100)) : 0;
    const pctPend = k.total_bookings > 0 ? Math.min(100, Math.round((k.pending_count / k.total_bookings) * 100)) : 0;
    const pctEvents = Math.min(100, Math.round((k.events_count / 19) * 100));
    const pctGallery = Math.min(100, Math.round((k.media_count / 12) * 100));

    // Hero Bento: Collected summary + 6-bar mini chart
    const heroBento = $("glassHeroBento");
    if (heroBento) {
      const barsData = [
        { lbl: "Req", val: k.total_bookings || 1 },
        { lbl: "Pend", val: k.pending_count || 0 },
        { lbl: "Conf", val: k.confirmed_count || 0 },
        { lbl: "Evt", val: k.events_count || 0 },
        { lbl: "Media", val: k.media_count || 0 },
        { lbl: "Paid", val: Math.max(1, Math.round(pctPaid / 10)), accent: true },
      ];
      const maxBar = Math.max(1, ...barsData.map((d) => d.val));

      heroBento.replaceChildren(
        el("div", { className: "bezel-card" }, [
          el("div", { className: "card hero-bento-inner" }, [
            el("div", null, [
              el("div", { className: "kpi-label", textContent: "Payments Collected" }),
              el("div", { className: "kpi-value", style: "font-size:2.6rem;", textContent: formatMoney(k.collected_total) }),
              el("div", { className: "kpi-sub", textContent: `${pctPaid}% of ${formatMoney(k.contract_total)} active quotes` }),
              el("div", { className: "progress-track", style: "margin-top:1.1rem;height:10px;" }, [
                el("div", { className: "progress-fill", style: `width:${pctPaid}%;background:linear-gradient(90deg,#d95f3b,#e88d67);` }),
              ]),
            ]),
            el("div", { className: "glass-chart-bars", "aria-label": "Studio activity bars" },
              barsData.map((d) =>
                el("div", { className: "glass-bar-col" }, [
                  el("div", { className: `glass-bar-fill${d.accent ? " is-accent" : ""}`, style: `height:${Math.max(14, Math.round((d.val / maxBar) * 100))}%` }),
                  el("span", { className: "glass-bar-lbl", textContent: d.lbl }),
                ])
              )
            ),
          ]),
        ]),
        el("div", { className: "bezel-card" }, [
          el("div", { className: "card form-stack", style: "gap:0.75rem;" }, [
            el("div", { className: "kpi-label", textContent: "Quick Summary" }),
            el("div", { className: "payment-item" }, [el("span", { textContent: "Pending Requests" }), el("strong", { textContent: String(k.pending_count) })]),
            el("div", { className: "payment-item" }, [el("span", { textContent: "Confirmed Events" }), el("strong", { textContent: String(k.confirmed_count) })]),
            el("div", { className: "payment-item" }, [el("span", { textContent: "Balance Due" }), el("strong", { textContent: formatMoney(k.balance_due) })]),
          ]),
        ])
      );
    }

    // Circular progress ring cards
    const ringsGrid = $("glassRingsGrid");
    if (ringsGrid) {
      const rings = [
        { pct: pctPaid, title: "Collected", sub: formatMoney(k.collected_total) },
        { pct: pctConf, title: "Confirmed", sub: `${k.confirmed_count} of ${k.total_bookings}` },
        { pct: pctPend, title: "Pending", sub: `${k.pending_count} requests` },
        { pct: pctEvents, title: "Events Live", sub: `${k.events_count} services` },
        { pct: pctGallery, title: "Gallery", sub: `${k.media_count} items` },
      ];
      const circ = 2 * Math.PI * 36;
      const svgNS = "http://www.w3.org/2000/svg";

      ringsGrid.replaceChildren(
        ...rings.map((r) => {
          const svg = document.createElementNS(svgNS, "svg");
          svg.setAttribute("width", "88");
          svg.setAttribute("height", "88");
          svg.setAttribute("viewBox", "0 0 88 88");
          const bg = document.createElementNS(svgNS, "circle");
          bg.setAttribute("cx", "44"); bg.setAttribute("cy", "44"); bg.setAttribute("r", "36");
          bg.setAttribute("class", "ring-bg-circle");
          bg.setAttribute("fill", "none"); bg.setAttribute("stroke-width", "8");
          const fg = document.createElementNS(svgNS, "circle");
          fg.setAttribute("cx", "44"); fg.setAttribute("cy", "44"); fg.setAttribute("r", "36");
          fg.setAttribute("fill", "none"); fg.setAttribute("stroke", "#d95f3b"); fg.setAttribute("stroke-width", "8");
          fg.setAttribute("stroke-linecap", "round");
          fg.setAttribute("stroke-dasharray", String(circ));
          fg.setAttribute("stroke-dashoffset", String(circ * (1 - r.pct / 100)));
          svg.appendChild(bg);
          svg.appendChild(fg);

          return el("div", { className: "ring-card" }, [
            el("div", { className: "ring-svg-wrap" }, [
              svg,
              el("span", { className: "ring-pct-text", textContent: `${r.pct}%` }),
            ]),
            el("div", { className: "ring-card-title", textContent: r.title }),
            el("div", { className: "ring-card-sub", textContent: r.sub }),
          ]);
        })
      );
    }

    // Upcoming Event Reminders (next 14 days)
    const remCard = $("remindersCard");
    const remList = $("remindersList");
    const reminders = (state.overview && state.overview.reminders) || [];
    if (remCard && remList) {
      if (!reminders.length) {
        remCard.hidden = true;
      } else {
        remCard.hidden = false;
        remList.replaceChildren(
          ...reminders.map((r) => {
            const whenTxt = r.days_until === 0 ? "Today" : r.days_until === 1 ? "Tomorrow" : `In ${r.days_until} days`;
            const wa = buildWhatsAppHref(r);
            return el("div", { className: "payment-item" }, [
              el("div", null, [
                el("strong", { textContent: `${r.event_type} — ${r.client_name} (${whenTxt})` }),
                el("div", { style: "font-size:0.78rem;color:var(--ink-muted);", textContent: `${r.event_date} · ${r.venue} · Balance ${formatMoney(r.balance_due)}` }),
              ]),
              el("div", { className: "action-row" }, [
                el("a", { href: `/api/admin/bookings/${r.id}/event.ics`, className: "btn btn-sm", textContent: "Add Reminder (.ics)" }),
                buildGoogleCalHref(r) ? el("a", { href: buildGoogleCalHref(r), target: "_blank", rel: "noopener noreferrer", className: "btn btn-sm", textContent: "Google Cal" }) : null,
                wa ? el("a", { href: wa, target: "_blank", rel: "noopener noreferrer", className: "btn btn-sm btn-whatsapp", textContent: "WhatsApp" }) : null,
              ]),
            ]);
          })
        );
      }
    }

    const recent = (state.overview.bookings || []).slice(0, 5);
    const wrap = $("recentBookingsWrap");
    if (!recent.length) {
      wrap.replaceChildren(el("div", { className: "empty-state", textContent: "No booking inquiries yet. Client submissions appear here instantly." }));
      return;
    }
    wrap.replaceChildren(buildBookingsTable(recent));
  }

  // Bookings Filtering & Table
  $("bookingStatusFilters").addEventListener("click", (e) => {
    const btn = e.target.closest(".chip-btn");
    if (!btn) return;
    state.statusFilter = btn.dataset.status;
    $("bookingStatusFilters").querySelectorAll(".chip-btn").forEach((c) => c.classList.toggle("is-active", c === btn));
    renderBookings();
  });
  $("bookingSearch").addEventListener("input", (e) => {
    state.searchQuery = e.target.value.trim().toLowerCase();
    renderBookings();
  });
  $("bookingDateFilter").addEventListener("change", (e) => {
    state.dateFilter = e.target.value || "";
    renderBookings();
  });
  $("clearDateFilterBtn").addEventListener("click", () => {
    state.dateFilter = "";
    $("bookingDateFilter").value = "";
    renderBookings();
  });

  function renderBookings() {
    let list = state.overview.bookings || [];
    if (state.statusFilter !== "all") {
      list = list.filter((b) => b.status === state.statusFilter);
    }
    if (state.dateFilter) {
      list = list.filter((b) => b.event_date === state.dateFilter);
    }
    if (state.searchQuery) {
      list = list.filter((b) =>
        [b.reference_code, b.client_name, b.client_email, b.client_phone, b.city, b.event_type, b.venue, b.budget]
          .join(" ")
          .toLowerCase()
          .includes(state.searchQuery)
      );
    }
    const wrap = $("bookingsTableWrap");
    if (!list.length) {
      wrap.replaceChildren(el("div", { className: "empty-state", textContent: "No matching booking requests found." }));
      return;
    }
    wrap.replaceChildren(buildBookingsTable(list));
  }

  function buildGoogleCalHref(b) {
    const cleanDate = String(b.event_date || "").replace(/-/g, "");
    if (cleanDate.length !== 8) return "";
    const text = encodeURIComponent(`${b.event_type} - ${b.client_name} (${b.reference_code})`);
    const details = encodeURIComponent(`Client: ${b.client_name} | Mobile: ${b.client_phone || ""} | Venue: ${b.venue}`);
    const loc = encodeURIComponent(b.venue || "");
    return `https://calendar.google.com/calendar/render?action=TEMPLATE&text=${text}&dates=${cleanDate}/${cleanDate}&details=${details}&location=${loc}`;
  }

  function buildWhatsAppHref(b) {
    const digits = String(b.client_phone || "").replace(/\D/g, "");
    if (digits.length < 10) return "";
    const normalized = digits.length === 10 ? `91${digits}` : digits;
    const msg = b.status === "confirmed"
      ? `Hello ${b.client_name}, your booking (${b.reference_code}) for ${b.event_type} on ${b.event_date} at ${b.venue} is CONFIRMED.`
      : `Hi ${b.client_name}, regarding your ${b.event_type} booking (${b.reference_code}) on ${b.event_date} at ${b.venue}.`;
    return `https://wa.me/${normalized}?text=${encodeURIComponent(msg)}`;
  }

  function buildBookingsTable(rows) {
    const table = el("table", { className: "data-table" });
    table.appendChild(
      el("thead", null, [
        el("tr", null, [
          el("th", { textContent: "Client / Ref" }),
          el("th", { textContent: "Event & Date" }),
          el("th", { textContent: "Status" }),
          el("th", { textContent: "Payment Tracker" }),
          el("th", { textContent: "Actions" }),
        ]),
      ])
    );
    const tbody = el("tbody");
    rows.forEach((b) => {
      const pct = b.total_amount > 0 ? Math.min(100, Math.round((b.paid_amount / b.total_amount) * 100)) : 0;
      const contactLine = [b.client_email, b.client_phone, b.city].filter(Boolean).join(" · ");
      const actions = el("div", { className: "action-row" });

      if (b.status !== "confirmed") {
        actions.appendChild(
          el("button", {
            type: "button",
            className: "btn btn-sm btn-confirm",
            textContent: "Confirm",
            onclick: () => quickUpdateStatus(b.id, "confirmed"),
          })
        );
      }

      // Double-tap Cancel button
      if (b.status !== "cancelled") {
        let cancelTimer = null;
        const cancelBtn = el("button", {
          type: "button",
          className: "btn btn-sm btn-danger",
          textContent: "Cancel",
        });
        cancelBtn.addEventListener("click", () => {
          if (!cancelBtn.classList.contains("is-armed")) {
            cancelBtn.classList.add("is-armed");
            cancelBtn.textContent = "Tap Again to Cancel";
            clearTimeout(cancelTimer);
            cancelTimer = setTimeout(() => {
              cancelBtn.classList.remove("is-armed");
              cancelBtn.textContent = "Cancel";
            }, 4000);
          } else {
            clearTimeout(cancelTimer);
            quickUpdateStatus(b.id, "cancelled");
          }
        });
        actions.appendChild(cancelBtn);
      }

      const waHref = buildWhatsAppHref(b);
      if (waHref) {
        actions.appendChild(
          el("a", {
            href: waHref,
            target: "_blank",
            rel: "noopener noreferrer",
            className: "btn btn-sm btn-whatsapp",
            textContent: "WhatsApp",
          })
        );
      }

      actions.appendChild(
        el("a", {
          href: `/api/admin/bookings/${b.id}/quotation.pdf`,
          className: "btn btn-sm",
          textContent: "PDF",
        })
      );

      actions.appendChild(
        el("button", {
          type: "button",
          className: "btn btn-sm",
          textContent: "Edit / Payments",
          onclick: () => openBookingModal(b),
        })
      );

      tbody.appendChild(
        el("tr", null, [
          el("td", null, [
            el("strong", { textContent: b.client_name }),
            b.email_verified ? el("span", { className: "badge badge-confirmed", style: "margin-left:0.4rem;", textContent: "Email Verified" }) : null,
            el("div", { style: "font-size:0.78rem;color:var(--ink-muted);", textContent: b.reference_code }),
            el("div", { style: "font-size:0.78rem;color:var(--ink-body);", textContent: contactLine }),
          ]),
          el("td", null, [
            el("div", { style: "font-weight:600;", textContent: b.event_type }),
            el("div", { style: "font-size:0.8rem;color:var(--ink-muted);", textContent: `${b.event_date}${b.extra_dates ? ` (+ ${b.extra_dates})` : ""} · ${b.venue}` }),
            b.budget ? el("div", { style: "font-size:0.76rem;color:var(--gold);", textContent: `Budget: ${b.budget}` }) : null,
          ]),
          el("td", null, [
            el("span", { className: `badge badge-${b.status}`, textContent: b.status }),
          ]),
          el("td", null, [
            el("div", { style: "display:flex;align-items:center;gap:0.45rem;flex-wrap:wrap;" }, [
              el("span", { className: `badge badge-${b.payment_status}`, textContent: b.payment_status.replace("_", " ") }),
              el("span", { style: "font-size:0.8rem;", textContent: `${formatMoney(b.paid_amount)} / ${formatMoney(b.total_amount)}` }),
            ]),
            b.total_amount > 0
              ? el("div", { className: "progress-track" }, [el("div", { className: "progress-fill", style: `width:${pct}%` })])
              : null,
          ]),
          el("td", null, [actions]),
        ])
      );
    });
    table.appendChild(tbody);
    return table;
  }

  async function quickUpdateStatus(bookingId, status) {
    try {
      const res = await api(`/api/admin/bookings/${bookingId}`, { method: "PATCH", body: { status } });
      if (status === "confirmed" && res && res.notifications) {
        const n = res.notifications;
        const parts = ["Booking confirmed."];
        if (n.client_email_sent) parts.push("Confirmation email sent to client.");
        if (n.client_whatsapp_sent) parts.push("WhatsApp confirmation sent.");
        if (!n.client_email_sent && !n.client_whatsapp_sent) {
          parts.push("Tap WhatsApp button to notify client directly.");
        }
        showToast(parts.join(" "));
      } else {
        showToast(`Booking marked ${status}.`);
      }
      await loadOverview();
    } catch (err) {
      showToast(err.message);
    }
  }

  function openBookingModal(booking) {
    let current = booking;
    const wrap = el("div", { className: "form-stack" });

    const renderContent = () => {
      wrap.replaceChildren();
      const topActions = el("div", { style: "display:flex;flex-wrap:wrap;gap:0.5rem;" }, [
        el("a", { href: `/api/admin/bookings/${current.id}/quotation.pdf`, className: "btn btn-sm", textContent: "Quotation PDF" }),
        el("a", { href: `/api/admin/bookings/${current.id}/receipt.pdf`, className: "btn btn-sm", textContent: "Receipt PDF" }),
        el("a", { href: `/api/admin/bookings/${current.id}/event.ics`, className: "btn btn-sm", textContent: "Calendar Reminder (.ics)" }),
      ]);
      const gCal = buildGoogleCalHref(current);
      if (gCal) {
        topActions.appendChild(el("a", { href: gCal, target: "_blank", rel: "noopener noreferrer", className: "btn btn-sm", textContent: "Google Calendar" }));
      }
      const waHref = buildWhatsAppHref(current);
      if (waHref) {
        topActions.appendChild(el("a", { href: waHref, target: "_blank", rel: "noopener noreferrer", className: "btn btn-sm btn-whatsapp", textContent: "WhatsApp Client" }));
        if (current.balance_due > 0) {
          const digits = String(current.client_phone || "").replace(/\D/g, "");
          const norm = digits.length === 10 ? `91${digits}` : digits;
          const dueMsg = `Hi ${current.client_name}, friendly payment reminder for ${current.event_type} (${current.reference_code}). Remaining balance: ${formatMoney(current.balance_due)}.`;
          topActions.appendChild(el("a", { href: `https://wa.me/${norm}?text=${encodeURIComponent(dueMsg)}`, target: "_blank", rel: "noopener noreferrer", className: "btn btn-sm btn-danger", textContent: "Payment Due Reminder" }));
        }
      }
      const refPhotoSafe = safeUrl(current.reference_photo_url);
      if (refPhotoSafe) {
        topActions.appendChild(el("a", { href: refPhotoSafe, target: "_blank", rel: "noopener noreferrer", className: "btn btn-sm", textContent: "View Theme Photo" }));
      }
      wrap.appendChild(topActions);

      // Editable Booking + Status & Quote Form
      const nameInp = el("input", { className: "input", required: true, value: current.client_name || "" });
      const emailInp = el("input", { className: "input", type: "email", value: current.client_email || "" });
      const phoneInp = el("input", { className: "input", value: current.client_phone || "" });
      const cityInp = el("input", { className: "input", value: current.city || "" });
      const evtTypeInp = el("input", { className: "input", required: true, value: current.event_type || "" });
      const dateInp = el("input", { className: "input", type: "date", required: true, value: current.event_date || "" });
      const extraInp = el("input", { className: "input", value: current.extra_dates || "" });
      const venueInp = el("input", { className: "input", required: true, value: current.venue || "" });
      const budgetInp = el("input", { className: "input", value: current.budget || "" });
      const statusSel = el("select", { className: "select" }, [
        el("option", { value: "pending", textContent: "Pending", selected: current.status === "pending" }),
        el("option", { value: "confirmed", textContent: "Confirmed", selected: current.status === "confirmed" }),
        el("option", { value: "cancelled", textContent: "Cancelled", selected: current.status === "cancelled" }),
      ]);
      const totalInp = el("input", { className: "input", type: "number", step: "0.01", min: "0", value: String(current.total_amount || 0) });

      // Quotation Line Items Editor
      const qItems = Array.isArray(current.quotation_items) ? current.quotation_items.map((x) => Object.assign({}, x)) : [];
      const qListWrap = el("div", { className: "form-stack", style: "gap:0.45rem;" });
      const recalcQuoteTotal = () => {
        if (qItems.length) {
          const sum = qItems.reduce((acc, it) => acc + (Number(it.qty || 0) * Number(it.rate || 0)), 0);
          totalInp.value = String(Math.round(sum * 100) / 100);
        }
      };
      const renderQuoteItems = () => {
        qListWrap.replaceChildren(
          ...qItems.map((item, idx) => {
            const dInp = el("input", { className: "input", placeholder: "Item description", value: item.description || "" });
            const qtyInp = el("input", { className: "input", type: "number", min: "0", step: "1", value: String(item.qty || 1), placeholder: "Qty" });
            const rateInp = el("input", { className: "input", type: "number", min: "0", step: "0.01", value: String(item.rate || 0), placeholder: "Rate" });
            dInp.addEventListener("input", () => { item.description = dInp.value; });
            qtyInp.addEventListener("input", () => { item.qty = parseFloat(qtyInp.value || "0"); recalcQuoteTotal(); });
            rateInp.addEventListener("input", () => { item.rate = parseFloat(rateInp.value || "0"); recalcQuoteTotal(); });
            return el("div", { className: "quote-item-row" }, [
              dInp,
              qtyInp,
              rateInp,
              el("button", { type: "button", className: "btn btn-sm btn-danger", textContent: "×", onclick: () => { qItems.splice(idx, 1); recalcQuoteTotal(); renderQuoteItems(); } }),
            ]);
          })
        );
      };
      renderQuoteItems();
      const addQuoteItemBtn = el("button", {
        type: "button",
        className: "btn btn-sm",
        textContent: "+ Add Quotation Item",
        onclick: () => { qItems.push({ description: "", qty: 1, rate: 0 }); renderQuoteItems(); },
      });
      const clientNotesInp = el("textarea", { className: "textarea", maxlength: "800" });
      clientNotesInp.value = current.notes || "";
      const notesInp = el("textarea", { className: "textarea", placeholder: "Private owner notes…" });
      notesInp.value = current.internal_notes || "";

      const metaForm = el("form", {
        className: "form-stack",
        onsubmit: async (e) => {
          e.preventDefault();
          try {
            const res = await api(`/api/admin/bookings/${current.id}`, {
              method: "PUT",
              body: {
                client_name: nameInp.value.trim(),
                client_email: emailInp.value.trim(),
                client_phone: phoneInp.value.trim(),
                city: cityInp.value.trim(),
                event_type: evtTypeInp.value.trim(),
                event_date: dateInp.value,
                extra_dates: extraInp.value.trim(),
                venue: venueInp.value.trim(),
                budget: budgetInp.value.trim(),
                notes: clientNotesInp.value.trim(),
                status: statusSel.value,
                total_amount: parseFloat(totalInp.value || "0"),
                quotation_items: qItems.filter((it) => (it.description || "").trim()),
                internal_notes: notesInp.value,
              },
            });
            current = res.booking;
            showToast("Booking updated.");
            await loadOverview();
            renderContent();
          } catch (err) {
            showToast(err.message);
          }
        },
      }, [
        el("div", { className: "form-grid-2" }, [
          el("div", { className: "field" }, [el("label", { className: "label", textContent: "Client Name" }), nameInp]),
          el("div", { className: "field" }, [el("label", { className: "label", textContent: "Email" }), emailInp]),
          el("div", { className: "field" }, [el("label", { className: "label", textContent: "Phone" }), phoneInp]),
          el("div", { className: "field" }, [el("label", { className: "label", textContent: "City" }), cityInp]),
          el("div", { className: "field" }, [el("label", { className: "label", textContent: "Event Type" }), evtTypeInp]),
          el("div", { className: "field" }, [el("label", { className: "label", textContent: "Event Date" }), dateInp]),
          el("div", { className: "field" }, [el("label", { className: "label", textContent: "Extra Dates" }), extraInp]),
          el("div", { className: "field" }, [el("label", { className: "label", textContent: "Venue" }), venueInp]),
          el("div", { className: "field" }, [el("label", { className: "label", textContent: "Client Budget" }), budgetInp]),
          el("div", { className: "field" }, [el("label", { className: "label", textContent: "Booking Status" }), statusSel]),
          el("div", { className: "field field-full" }, [el("label", { className: "label", textContent: `Total Quote (${state.currency})` }), totalInp]),
        ]),
        el("div", { className: "field", style: "background:var(--bg-canvas);padding:0.85rem;border-radius:0.85rem;" }, [
          el("div", { style: "display:flex;justify-content:space-between;align-items:center;margin-bottom:0.45rem;" }, [
            el("label", { className: "label", textContent: "Quotation Items" }),
            addQuoteItemBtn,
          ]),
          qListWrap,
        ]),
        el("div", { className: "field" }, [el("label", { className: "label", textContent: "Client Notes" }), clientNotesInp]),
        el("div", { className: "field" }, [el("label", { className: "label", textContent: "Internal Owner Notes" }), notesInp]),
        el("div", { style: "display:flex;justify-content:space-between;flex-wrap:wrap;gap:0.5rem;" }, [
          el("button", { type: "submit", className: "btn btn-primary", textContent: "Save Booking & Quote" }),
          el("button", {
            type: "button",
            className: "btn btn-danger btn-sm",
            textContent: "Delete Booking",
            onclick: () => {
              confirmTypeDelete(current.reference_code, async () => {
                try {
                  await api(`/api/admin/bookings/${current.id}`, { method: "DELETE" });
                  closeModal();
                  showToast("Booking deleted.");
                  await loadOverview();
                } catch (err) {
                  showToast(err.message);
                }
              });
            },
          }),
        ]),
      ]);
      wrap.appendChild(metaForm);

      // Payment Ledger
      const divider = el("hr", { style: "border:0;border-top:1px solid var(--hairline);margin:0.4rem 0;" });
      wrap.appendChild(divider);
      // Full Payment Tracker Summary Grid
      const advStatus = current.paid_amount > 0 ? "Advance Received" : "Advance Pending";
      const fullStatus = current.total_amount > 0 && current.balance_due <= 0 ? "Full Payment Received" : (current.paid_amount > 0 ? "Partially Paid" : "Unpaid");
      wrap.appendChild(
        el("div", { className: "form-grid-2", style: "gap:0.65rem;" }, [
          el("div", { className: "payment-item" }, [el("span", { textContent: "Total Quotation" }), el("strong", { textContent: formatMoney(current.total_amount) })]),
          el("div", { className: "payment-item" }, [el("span", { textContent: "Total Received" }), el("strong", { textContent: formatMoney(current.paid_amount) })]),
          el("div", { className: "payment-item" }, [el("span", { textContent: "Remaining Balance" }), el("strong", { textContent: formatMoney(current.balance_due) })]),
          el("div", { className: "payment-item" }, [el("span", { textContent: advStatus }), el("span", { className: `badge badge-${current.payment_status}`, textContent: fullStatus })]),
        ])
      );
      wrap.appendChild(
        el("div", { style: "display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:0.5rem;" }, [
          el("h3", { className: "font-display", style: "font-size:1.35rem;margin:0;", textContent: "Payment History" }),
          el("a", { href: `/api/admin/bookings/${current.id}/receipt.pdf`, className: "btn btn-sm", textContent: "Receipt PDF" }),
        ])
      );

      const pList = el("div", { className: "form-stack" });
      if (!current.payments.length) {
        pList.appendChild(el("div", { style: "font-size:0.84rem;color:var(--ink-muted);", textContent: "No payments recorded yet." }));
      } else {
        current.payments.forEach((p) => {
          pList.appendChild(
            el("div", { className: "payment-item" }, [
              el("div", null, [
                el("strong", { textContent: `${formatMoney(p.amount)} · ${p.method}` }),
                el("div", { style: "font-size:0.78rem;color:var(--ink-muted);", textContent: [p.payment_date, p.reference, p.note].filter(Boolean).join(" · ") }),
              ]),
              el("button", {
                type: "button",
                className: "btn btn-sm btn-danger",
                textContent: "Remove",
                onclick: () => {
                  confirmTypeDelete(`Payment ${formatMoney(p.amount)}`, async () => {
                    try {
                      const res = await api(`/api/admin/bookings/${current.id}/payments/${p.id}`, { method: "DELETE" });
                      current = res.booking;
                      showToast("Payment entry removed.");
                      await loadOverview();
                      renderContent();
                    } catch (err) {
                      showToast(err.message);
                    }
                  });
                },
              }),
            ])
          );
        });
      }
      wrap.appendChild(pList);

      // Add payment entry form
      const pAmt = el("input", { className: "input", type: "number", step: "0.01", min: "1", required: true, placeholder: "Amount" });
      const pDate = el("input", { className: "input", type: "date", value: new Date().toISOString().slice(0, 10), required: true });
      const pMethod = el("select", { className: "select" }, ["UPI", "Bank Transfer", "Card", "Cash", "Cheque", "Other"].map((m) => el("option", { value: m, textContent: m })));
      const pRef = el("input", { className: "input", type: "text", placeholder: "Txn / Receipt Ref (optional)" });
      const pNote = el("input", { className: "input", type: "text", placeholder: "e.g. Booking retainer deposit" });

      const addPayForm = el("form", {
        className: "form-stack",
        style: "background:var(--bg-canvas);padding:1rem;border-radius:0.9rem;",
        onsubmit: async (e) => {
          e.preventDefault();
          try {
            const res = await api(`/api/admin/bookings/${current.id}/payments`, {
              method: "POST",
              body: {
                amount: parseFloat(pAmt.value || "0"),
                payment_date: pDate.value,
                method: pMethod.value,
                reference: pRef.value.trim(),
                note: pNote.value.trim(),
              },
            });
            current = res.booking;
            showToast("Payment recorded.");
            await loadOverview();
            renderContent();
          } catch (err) {
            showToast(err.message);
          }
        },
      }, [
        el("div", { className: "label", textContent: "Record New Payment" }),
        el("div", { className: "form-grid-2" }, [pAmt, pDate, pMethod, pRef]),
        pNote,
        el("button", { type: "submit", className: "btn btn-confirm", textContent: "+ Record Payment" }),
      ]);
      wrap.appendChild(addPayForm);
    };

    renderContent();
    openModal(`Booking · ${booking.reference_code}`, wrap);
  }

  // Reusable upload helper
  async function uploadMediaFile(file, kind, folder) {
    const fd = new FormData();
    fd.append("kind", kind);
    fd.append("folder", folder || "gallery");
    fd.append("file", file);
    return api("/api/admin/upload", { method: "POST", body: fd });
  }

  // Events CRUD
  function renderEvents() {
    const grid = $("eventsAdminGrid");
    const list = state.overview.events || [];
    if (!list.length) {
      grid.replaceChildren(el("div", { className: "empty-state", textContent: "No events created yet." }));
      return;
    }
    grid.replaceChildren(
      ...list.map((evt) =>
        el("div", { className: "bezel-card" }, [
          el("div", { className: "card form-stack", style: "gap:0.7rem;" }, [
            evt.cover_url ? el("img", { src: safeUrl(evt.cover_url), alt: evt.title, className: "media-thumb" }) : null,
            el("div", { style: "display:flex;justify-content:space-between;align-items:center;gap:0.5rem;" }, [
              el("span", { className: "badge badge-unquoted", textContent: evt.category }),
              el("span", { className: `badge ${evt.is_published ? "badge-confirmed" : "badge-cancelled"}`, textContent: evt.is_published ? "Live" : "Hidden" }),
            ]),
            el("div", { className: "font-display", style: "font-size:1.45rem;font-weight:600;line-height:1.15;", textContent: evt.title }),
            el("div", { style: "font-size:0.84rem;color:var(--ink-muted);", textContent: `${formatMoney(evt.starting_price)} · ${evt.capacity || "Custom"}` }),
            el("div", { className: "action-row" }, [
              el("button", { type: "button", className: "btn btn-sm", textContent: "Edit", onclick: () => openEventModal(evt) }),
              el("button", {
                type: "button",
                className: "btn btn-sm btn-danger",
                textContent: "Delete",
                onclick: () => {
                  confirmTypeDelete(`Event: ${evt.title}`, async () => {
                    try {
                      await api(`/api/admin/events/${evt.id}`, { method: "DELETE" });
                      showToast("Event deleted.");
                      await loadOverview();
                    } catch (err) {
                      showToast(err.message);
                    }
                  });
                },
              }),
            ]),
          ]),
        ])
      )
    );
  }

  $("newEventBtn").addEventListener("click", () => openEventModal(null));

  function openEventModal(evt) {
    const isEdit = Boolean(evt);
    const titleInp = el("input", { className: "input", required: true, value: evt ? evt.title : "" });
    const catInp = el("input", { className: "input", value: evt ? evt.category : "Weddings" });
    const priceInp = el("input", { className: "input", type: "number", step: "0.01", min: "0", value: evt ? String(evt.starting_price) : "0" });
    const capInp = el("input", { className: "input", placeholder: "e.g. 100 – 400 Guests", value: evt ? evt.capacity : "" });
    const sumInp = el("input", { className: "input", value: evt ? evt.short_summary : "" });
    const delivInp = el("input", { className: "input", placeholder: "Separate with | (e.g. Styling|Lighting|AV)", value: evt ? evt.deliverables_raw : "" });
    const descInp = el("textarea", { className: "textarea" });
    descInp.value = evt ? evt.description : "";
    const photos = evt && Array.isArray(evt.photos) ? evt.photos.slice(0, 5) : (evt && evt.cover_url ? [evt.cover_url] : []);
    const photosStrip = el("div", { className: "event-photos-strip" });
    const photosCountLabel = el("span", { style: "font-size:0.78rem;color:var(--ink-muted);" });
    const renderPhotosStrip = () => {
      photosCountLabel.textContent = `${photos.length} / 5 photos`;
      photosStrip.replaceChildren(
        ...photos.map((url, idx) =>
          el("div", { className: "event-photo-chip" }, [
            el("img", { src: safeUrl(url), alt: `Photo ${idx + 1}` }),
            el("button", {
              type: "button",
              "aria-label": "Remove photo",
              textContent: "×",
              onclick: () => { photos.splice(idx, 1); renderPhotosStrip(); },
            }),
          ])
        )
      );
    };
    renderPhotosStrip();

    const videoInp = el("input", { className: "input", placeholder: "Optional 1 video URL (MP4/YouTube/Vimeo)", value: evt ? evt.video_url : "" });
    const sortInp = el("input", { className: "input", type: "number", value: evt ? String(evt.sort_order) : "0" });
    const pubChk = el("input", { type: "checkbox", checked: evt ? evt.is_published : true });
    const featChk = el("input", { type: "checkbox", checked: evt ? evt.is_featured : false });

    const fileInp = el("input", { type: "file", accept: ".jpg,.jpeg,.png,.webp,.gif", hidden: true });
    fileInp.addEventListener("change", async () => {
      const f = fileInp.files && fileInp.files[0];
      if (!f) return;
      if (photos.length >= 5) {
        showToast("Maximum 5 photos allowed per event.");
        return;
      }
      try {
        showToast("Uploading event photo…");
        const up = await uploadMediaFile(f, "image", "events");
        photos.push(up.url);
        renderPhotosStrip();
        showToast("Photo added.");
      } catch (err) {
        showToast(err.message);
      } finally {
        fileInp.value = "";
      }
    });

    const videoFileInp = el("input", { type: "file", accept: ".mp4,.webm,.mov", hidden: true });
    videoFileInp.addEventListener("change", async () => {
      const f = videoFileInp.files && videoFileInp.files[0];
      if (!f) return;
      try {
        showToast("Uploading event video…");
        const up = await uploadMediaFile(f, "video", "events");
        videoInp.value = up.url;
        showToast("Event video uploaded!");
      } catch (err) {
        showToast(err.message);
      } finally {
        videoFileInp.value = "";
      }
    });

    const form = el("form", {
      className: "form-stack",
      onsubmit: async (e) => {
        e.preventDefault();
        const body = {
          title: titleInp.value.trim(),
          category: catInp.value.trim(),
          starting_price: parseFloat(priceInp.value || "0"),
          capacity: capInp.value.trim(),
          short_summary: sumInp.value.trim(),
          deliverables: delivInp.value.trim(),
          description: descInp.value.trim(),
          cover_url: photos[0] || "",
          photos: photos.slice(0, 5),
          video_url: videoInp.value.trim(),
          sort_order: parseInt(sortInp.value || "0", 10),
          is_published: pubChk.checked,
          is_featured: featChk.checked,
        };
        try {
          if (isEdit) await api(`/api/admin/events/${evt.id}`, { method: "PUT", body });
          else await api("/api/admin/events", { method: "POST", body });
          closeModal();
          showToast(isEdit ? "Event updated live!" : "Event added live!");
          await loadOverview();
        } catch (err) {
          showToast(err.message);
        }
      },
    }, [
      el("div", { className: "form-grid-2" }, [
        el("div", { className: "field" }, [el("label", { className: "label", textContent: "Title *" }), titleInp]),
        el("div", { className: "field" }, [el("label", { className: "label", textContent: "Category" }), catInp]),
        el("div", { className: "field" }, [el("label", { className: "label", textContent: `Starting Price (${state.currency})` }), priceInp]),
        el("div", { className: "field" }, [el("label", { className: "label", textContent: "Guest Capacity" }), capInp]),
      ]),
      el("div", { className: "field" }, [el("label", { className: "label", textContent: "Short Summary" }), sumInp]),
      el("div", { className: "field" }, [el("label", { className: "label", textContent: "Description" }), descInp]),
      el("div", { className: "field" }, [el("label", { className: "label", textContent: "Deliverables (separate with | )" }), delivInp]),
      el("div", { className: "field" }, [
        el("div", { style: "display:flex;justify-content:space-between;align-items:center;" }, [
          el("label", { className: "label", textContent: "Event Photos (Max 5)" }),
          photosCountLabel,
        ]),
        photosStrip,
        el("div", { className: "upload-row" }, [
          el("label", { className: "btn btn-sm", style: "cursor:pointer;" }, ["+ Upload Photo (max 4 MB)", fileInp]),
        ]),
      ]),
      el("div", { className: "form-grid-2" }, [
        el("div", { className: "field" }, [
          el("label", { className: "label", textContent: "Event Video (Max 1)" }),
          el("div", { className: "upload-row" }, [
            el("label", { className: "btn btn-sm", style: "cursor:pointer;" }, ["Upload MP4/WebM", videoFileInp]),
          ]),
          videoInp,
        ]),
        el("div", { className: "field" }, [el("label", { className: "label", textContent: "Display Order" }), sortInp]),
      ]),
      el("div", { className: "check-row" }, [
        el("label", { className: "check-label" }, [pubChk, "Published on client site"]),
        el("label", { className: "check-label" }, [featChk, "Featured"]),
      ]),
      el("button", { type: "submit", className: "btn btn-primary", textContent: isEdit ? "Save Event Changes" : "Publish Event" }),
    ]);

    openModal(isEdit ? "Edit Event" : "Add Event", form);
  }

  // Gallery CRUD
  function renderGallery() {
    const grid = $("galleryAdminGrid");
    const list = state.overview.gallery || [];
    if (!list.length) {
      grid.replaceChildren(el("div", { className: "empty-state", textContent: "No gallery media uploaded yet." }));
      return;
    }
    grid.replaceChildren(
      ...list.map((item) => {
        let preview;
        if (item.media_type === "image") {
          preview = el("img", { src: safeUrl(item.media_url), alt: item.title, className: "media-thumb" });
        } else if (item.media_type === "video") {
          preview = el("video", { src: safeUrl(item.media_url), className: "media-thumb", controls: true, preload: "metadata" });
        } else {
          preview = el("div", { className: "media-thumb", style: "display:flex;align-items:center;justify-content:center;color:var(--ink-muted);font-weight:600;font-size:0.84rem;", textContent: "Embedded Video" });
        }
        return el("div", { className: "bezel-card" }, [
          el("div", { className: "card form-stack", style: "gap:0.65rem;" }, [
            preview,
            el("div", { style: "display:flex;justify-content:space-between;gap:0.5rem;" }, [
              el("span", { className: "badge badge-unquoted", textContent: `${item.category} · ${item.media_type}` }),
            ]),
            el("div", { style: "font-weight:600;", textContent: item.title }),
            item.caption ? el("div", { style: "font-size:0.8rem;color:var(--ink-muted);", textContent: item.caption }) : null,
            el("div", { className: "action-row" }, [
              el("button", { type: "button", className: "btn btn-sm", textContent: "Edit", onclick: () => openGalleryModal(item) }),
              el("button", {
                type: "button",
                className: "btn btn-sm btn-danger",
                textContent: "Delete",
                onclick: () => {
                  confirmTypeDelete(`Gallery: ${item.title}`, async () => {
                    try {
                      await api(`/api/admin/gallery/${item.id}`, { method: "DELETE" });
                      showToast("Media removed.");
                      await loadOverview();
                    } catch (err) {
                      showToast(err.message);
                    }
                  });
                },
              }),
            ]),
          ]),
        ]);
      })
    );
  }

  $("newGalleryBtn").addEventListener("click", () => openGalleryModal(null));

  function openGalleryModal(item) {
    const isEdit = Boolean(item);
    const titleInp = el("input", { className: "input", required: true, value: item ? item.title : "" });
    const catInp = el("input", { className: "input", value: item ? item.category : "Weddings" });
    const tagInp = el("input", { className: "input", placeholder: "e.g. Destination Wedding", value: item ? item.event_tag : "" });
    const typeSel = el("select", { className: "select" }, [
      el("option", { value: "image", textContent: "Photo (Image)", selected: !item || item.media_type === "image" }),
      el("option", { value: "video", textContent: "Uploaded Video (MP4/WebM/MOV)", selected: item && item.media_type === "video" }),
      el("option", { value: "embed", textContent: "External Video Link (YouTube/Vimeo)", selected: item && item.media_type === "embed" }),
    ]);
    const urlInp = el("input", { className: "input", required: true, placeholder: "Upload below or paste https:// URL", value: item ? item.media_url : "" });
    const thumbInp = el("input", { className: "input", placeholder: "Optional thumbnail URL (for videos)", value: item ? item.thumbnail_url : "" });
    const captionInp = el("textarea", { className: "textarea", placeholder: "Optional editorial caption…" });
    captionInp.value = item ? item.caption : "";

    const uploadInp = el("input", { type: "file", accept: ".jpg,.jpeg,.png,.webp,.gif,.mp4,.webm,.mov", hidden: true });
    uploadInp.addEventListener("change", async () => {
      const f = uploadInp.files && uploadInp.files[0];
      if (!f) return;
      try {
        showToast("Validating & uploading media…");
        const up = await uploadMediaFile(f, "any", "gallery");
        urlInp.value = up.url;
        typeSel.value = up.media_type === "video" ? "video" : "image";
        if (up.media_type === "image") thumbInp.value = up.url;
        showToast("Media uploaded securely!");
      } catch (err) {
        showToast(err.message);
      }
    });

    const form = el("form", {
      className: "form-stack",
      onsubmit: async (e) => {
        e.preventDefault();
        const body = {
          title: titleInp.value.trim(),
          category: catInp.value.trim(),
          event_tag: tagInp.value.trim(),
          media_type: typeSel.value,
          media_url: urlInp.value.trim(),
          thumbnail_url: thumbInp.value.trim(),
          caption: captionInp.value.trim(),
        };
        try {
          if (isEdit) await api(`/api/admin/gallery/${item.id}`, { method: "PUT", body });
          else await api("/api/admin/gallery", { method: "POST", body });
          closeModal();
          showToast(isEdit ? "Gallery item updated live!" : "Added to live gallery!");
          await loadOverview();
        } catch (err) {
          showToast(err.message);
        }
      },
    }, [
      el("div", { className: "field" }, [
        el("label", { className: "label", textContent: "Upload Photo or Video (max 4 MB)" }),
        el("div", { className: "upload-row" }, [
          el("label", { className: "btn", style: "cursor:pointer;" }, ["Choose File (JPG, PNG, WebP, GIF, MP4, WebM, MOV)", uploadInp]),
        ]),
      ]),
      el("div", { className: "form-grid-2" }, [
        el("div", { className: "field" }, [el("label", { className: "label", textContent: "Title *" }), titleInp]),
        el("div", { className: "field" }, [el("label", { className: "label", textContent: "Category" }), catInp]),
        el("div", { className: "field" }, [el("label", { className: "label", textContent: "Media Type" }), typeSel]),
        el("div", { className: "field" }, [el("label", { className: "label", textContent: "Event Tag" }), tagInp]),
      ]),
      el("div", { className: "field" }, [el("label", { className: "label", textContent: "Media URL *" }), urlInp]),
      el("div", { className: "field" }, [el("label", { className: "label", textContent: "Thumbnail URL (optional)" }), thumbInp]),
      el("div", { className: "field" }, [el("label", { className: "label", textContent: "Caption" }), captionInp]),
      el("button", { type: "submit", className: "btn btn-primary", textContent: isEdit ? "Save Changes" : "Add to Live Gallery" }),
    ]);

    openModal(isEdit ? "Edit Gallery Media" : "Add Photo or Video", form);
  }

  // Reviews & Google Link
  function renderReviews() {
    const s = state.overview.settings || {};
    $("g_review_url").value = s.google_review_url || "";
    $("g_heading").value = s.google_reviews_heading || "";
    $("g_note").value = s.google_reviews_note || "";
    $("previewGoogleLink").href = safeUrl(s.google_review_url) || "#";

    const grid = $("reviewsAdminGrid");
    const list = state.overview.reviews || [];
    if (!list.length) {
      grid.replaceChildren(el("div", { className: "empty-state", textContent: "No reviews added yet." }));
      return;
    }
    grid.replaceChildren(
      ...list.map((r) =>
        el("div", { className: "bezel-card" }, [
          el("div", { className: "card form-stack", style: "gap:0.65rem;" }, [
            el("div", { style: "display:flex;justify-content:space-between;gap:0.5rem;" }, [
              el("span", { className: "badge badge-unquoted", textContent: `${r.rating} / 5 · ${r.source}` }),
              el("span", { className: `badge ${r.is_published ? "badge-confirmed" : "badge-pending"}`, textContent: r.is_published ? "Approved / Live" : "Pending Approval" }),
            ]),
            el("div", { style: "font-weight:700;", textContent: r.author_name }),
            el("div", { style: "font-size:0.86rem;color:var(--ink-body);font-style:italic;", textContent: `"${r.quote}"` }),
            el("div", { className: "action-row" }, [
              el("button", {
                type: "button",
                className: `btn btn-sm ${r.is_published ? "" : "btn-confirm"}`,
                textContent: r.is_published ? "Hide" : "Approve",
                onclick: async () => {
                  try {
                    await api(`/api/admin/reviews/${r.id}`, {
                      method: "PUT",
                      body: Object.assign({}, r, { is_published: !r.is_published }),
                    });
                    showToast(r.is_published ? "Review hidden." : "Review approved & live!");
                    await loadOverview();
                  } catch (err) { showToast(err.message); }
                },
              }),
              el("button", { type: "button", className: "btn btn-sm", textContent: "Edit", onclick: () => openReviewModal(r) }),
              el("button", {
                type: "button",
                className: "btn btn-sm btn-danger",
                textContent: "Delete",
                onclick: () => {
                  confirmTypeDelete(`Review by ${r.author_name}`, async () => {
                    try {
                      await api(`/api/admin/reviews/${r.id}`, { method: "DELETE" });
                      showToast("Review deleted.");
                      await loadOverview();
                    } catch (err) {
                      showToast(err.message);
                    }
                  });
                },
              }),
            ]),
          ]),
        ])
      )
    );
  }

  $("googleLinkForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/admin/settings", {
        method: "PUT",
        body: {
          google_review_url: $("g_review_url").value.trim(),
          google_reviews_heading: $("g_heading").value.trim(),
          google_reviews_note: $("g_note").value.trim(),
        },
      });
      showToast("Google Review link saved live!");
      await loadOverview();
    } catch (err) {
      showToast(err.message);
    }
  });

  $("newReviewBtn").addEventListener("click", () => openReviewModal(null));

  function openReviewModal(rev) {
    const isEdit = Boolean(rev);
    const authorInp = el("input", { className: "input", required: true, value: rev ? rev.author_name : "" });
    const evtInp = el("input", { className: "input", value: rev ? rev.event_type : "" });
    const locInp = el("input", { className: "input", value: rev ? rev.event_location : "" });
    const srcInp = el("input", { className: "input", value: rev ? rev.source : "Google Review" });
    const rateSel = el("select", { className: "select" }, [5, 4, 3, 2, 1].map((n) => el("option", { value: String(n), textContent: `${n} Stars`, selected: rev ? rev.rating === n : n === 5 })));
    const quoteInp = el("textarea", { className: "textarea", required: true });
    quoteInp.value = rev ? rev.quote : "";
    const pubChk = el("input", { type: "checkbox", checked: rev ? rev.is_published : true });

    const form = el("form", {
      className: "form-stack",
      onsubmit: async (e) => {
        e.preventDefault();
        const body = {
          author_name: authorInp.value.trim(),
          event_type: evtInp.value.trim(),
          event_location: locInp.value.trim(),
          source: srcInp.value.trim(),
          rating: parseInt(rateSel.value, 10),
          quote: quoteInp.value.trim(),
          is_published: pubChk.checked,
        };
        try {
          if (isEdit) await api(`/api/admin/reviews/${rev.id}`, { method: "PUT", body });
          else await api("/api/admin/reviews", { method: "POST", body });
          closeModal();
          showToast("Review saved live!");
          await loadOverview();
        } catch (err) {
          showToast(err.message);
        }
      },
    }, [
      el("div", { className: "form-grid-2" }, [
        el("div", { className: "field" }, [el("label", { className: "label", textContent: "Client Name *" }), authorInp]),
        el("div", { className: "field" }, [el("label", { className: "label", textContent: "Rating" }), rateSel]),
        el("div", { className: "field" }, [el("label", { className: "label", textContent: "Event Type" }), evtInp]),
        el("div", { className: "field" }, [el("label", { className: "label", textContent: "City / Location" }), locInp]),
        el("div", { className: "field field-full" }, [el("label", { className: "label", textContent: "Source Label" }), srcInp]),
      ]),
      el("div", { className: "field" }, [el("label", { className: "label", textContent: "Quote *" }), quoteInp]),
      el("label", { className: "check-label" }, [pubChk, "Show on client website"]),
      el("button", { type: "submit", className: "btn btn-primary", textContent: isEdit ? "Save Review" : "Publish Review" }),
    ]);

    openModal(isEdit ? "Edit Review" : "Add Review", form);
  }

  // Brand, Logo & Footer Settings
  function populateSettings() {
    const s = state.overview.settings || {};
    const form = $("settingsForm");
    Array.from(form.elements).forEach((input) => {
      if (input.name && s[input.name] !== undefined) {
        input.value = s[input.name];
      }
    });
    const box = $("logoPreviewBox");
    box.replaceChildren();
    if (s.logo_url) {
      box.appendChild(el("img", { src: safeUrl(s.logo_url), alt: "Current logo" }));
    } else {
      box.textContent = "Using Monogram";
    }
    $("heroUrlHint").textContent = s.hero_image_url ? `Current: ${s.hero_image_url}` : "";
  }

  $("logoFileInput").addEventListener("change", async (e) => {
    const f = e.target.files && e.target.files[0];
    if (!f) return;
    try {
      showToast("Uploading logo…");
      const up = await uploadMediaFile(f, "logo", "logo");
      await api("/api/admin/settings", { method: "PUT", body: { logo_url: up.url } });
      showToast("Logo updated live!");
      await loadOverview();
    } catch (err) {
      showToast(err.message);
    } finally {
      e.target.value = "";
    }
  });

  $("removeLogoBtn").addEventListener("click", async () => {
    try {
      await api("/api/admin/settings", { method: "PUT", body: { logo_url: "" } });
      showToast("Logo reset to monogram.");
      await loadOverview();
    } catch (err) {
      showToast(err.message);
    }
  });

  $("heroFileInput").addEventListener("change", async (e) => {
    const f = e.target.files && e.target.files[0];
    if (!f) return;
    try {
      showToast("Uploading hero cover…");
      const up = await uploadMediaFile(f, "image", "events");
      await api("/api/admin/settings", { method: "PUT", body: { hero_image_url: up.url } });
      showToast("Hero cover updated live!");
      await loadOverview();
    } catch (err) {
      showToast(err.message);
    } finally {
      e.target.value = "";
    }
  });

  $("settingsForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {};
    Array.from(e.target.elements).forEach((input) => {
      if (input.name) payload[input.name] = input.value.trim();
    });
    try {
      await api("/api/admin/settings", { method: "PUT", body: payload });
      showToast("Site settings saved live!");
      await loadOverview();
    } catch (err) {
      showToast(err.message);
    }
  });

  // Policies
  function populatePolicies() {
    const s = state.overview.settings || {};
    $("pol_terms").value = s.terms_content || "";
    $("pol_cancel").value = s.cancellation_content || "";
  }

  $("policiesForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/admin/settings", {
        method: "PUT",
        body: {
          terms_content: $("pol_terms").value,
          cancellation_content: $("pol_cancel").value,
        },
      });
      showToast("Policies saved live!");
      await loadOverview();
    } catch (err) {
      showToast(err.message);
    }
  });

  // Weekly / Monthly / Yearly Reports
  let currentReportPeriod = "monthly";
  let lastReportData = null;

  async function loadReport(period) {
    currentReportPeriod = period || "monthly";
    try {
      const data = await api(`/api/admin/reports?period=${encodeURIComponent(currentReportPeriod)}`);
      lastReportData = data;
      if ($("reportSummaryLabel")) $("reportSummaryLabel").textContent = data.label;
      if ($("reportKpiGrid")) {
        const cards = [
          { lbl: "Total Bookings", val: String(data.total_bookings), sub: `${data.confirmed_count} confirmed · ${data.pending_count} pending` },
          { lbl: "Total Quotation", val: formatMoney(data.total_quoted), sub: `${data.cancelled_count} cancelled excluded` },
          { lbl: "Amount Collected", val: formatMoney(data.total_collected), sub: `${(data.payments || []).length} payment(s)` },
          { lbl: "Remaining Balance", val: formatMoney(data.remaining_balance), sub: "Active period balance" },
        ];
        $("reportKpiGrid").replaceChildren(
          ...cards.map((c) =>
            el("div", { className: "bezel-card" }, [
              el("div", { className: "card" }, [
                el("div", { className: "kpi-label", textContent: c.lbl }),
                el("div", { className: "kpi-value", textContent: c.val }),
                el("div", { className: "kpi-sub", textContent: c.sub }),
              ]),
            ])
          )
        );
      }
      if ($("reportTopEvents")) {
        const top = data.top_events || [];
        if (!top.length) {
          $("reportTopEvents").replaceChildren(el("div", { className: "empty-state", textContent: "No bookings in this period yet." }));
        } else {
          const maxCnt = Math.max(1, ...top.map((t) => t.count));
          $("reportTopEvents").replaceChildren(
            ...top.map((t) =>
              el("div", { className: "field" }, [
                el("div", { style: "display:flex;justify-content:space-between;font-size:0.86rem;" }, [
                  el("strong", { textContent: t.event_type }),
                  el("span", { textContent: `${t.count} booking(s)` }),
                ]),
                el("div", { className: "progress-track" }, [
                  el("div", { className: "progress-fill", style: `width:${Math.round((t.count / maxCnt) * 100)}%;background:#d95f3b;` }),
                ]),
              ])
            )
          );
        }
      }
      if ($("reportBookingsWrap")) {
        const bks = data.bookings || [];
        $("reportBookingsWrap").replaceChildren(bks.length ? buildBookingsTable(bks) : el("div", { className: "empty-state", textContent: "No bookings in this period." }));
      }
    } catch (err) {
      if (err.message !== "Unauthorized") showToast(err.message);
    }
  }

  if ($("reportPeriodBtns")) {
    $("reportPeriodBtns").addEventListener("click", (e) => {
      const btn = e.target.closest(".chip-btn");
      if (!btn) return;
      $("reportPeriodBtns").querySelectorAll(".chip-btn").forEach((c) => c.classList.toggle("is-active", c === btn));
      loadReport(btn.dataset.period);
    });
  }

  if ($("exportReportCsvBtn")) {
    $("exportReportCsvBtn").addEventListener("click", () => {
      if (!lastReportData || !(lastReportData.bookings || []).length) {
        showToast("No report bookings to export.");
        return;
      }
      const esc = (v) => {
        let s = String(v ?? "");
        if (/^[=+\-@\t\r]/.test(s)) s = `'${s}`;
        return `"${s.replace(/"/g, '""')}"`;
      };
      const header = ["Reference", "Client", "Mobile", "Email", "Event", "Date", "Venue", "Status", "Total Quote", "Received", "Balance"];
      const rows = lastReportData.bookings.map((b) =>
        [b.reference_code, b.client_name, b.client_phone, b.client_email, b.event_type, b.event_date, b.venue, b.status, b.total_amount, b.paid_amount, b.balance_due].map(esc).join(",")
      );
      const csv = [header.join(","), ...rows].join("\n");
      const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `different-event-report-${currentReportPeriod}.csv`;
      a.click();
      URL.revokeObjectURL(url);
      showToast("Report CSV downloaded.");
    });
  }

  // Delete payment with safe type-"delete" confirmation
  function renderSecurity() {
    const acc = state.overview.account || {};
    $("acc_owner_id").value = acc.owner_id || "";
    $("acc_email").value = acc.email || "";
    $("unusedCodesText").textContent = `${acc.unused_recovery_codes || 0} unused one-time recovery code(s) available.`;

    const wrap = $("auditLogWrap");
    const logs = state.overview.audit_logs || [];
    if (!logs.length) {
      wrap.replaceChildren(el("div", { className: "empty-state", textContent: "No audit events recorded yet." }));
      return;
    }
    const table = el("table", { className: "data-table" });
    table.appendChild(
      el("thead", null, [
        el("tr", null, [
          el("th", { textContent: "Time (UTC)" }),
          el("th", { textContent: "Actor" }),
          el("th", { textContent: "Action" }),
          el("th", { textContent: "Detail" }),
          el("th", { textContent: "IP" }),
        ]),
      ])
    );
    const tbody = el("tbody");
    logs.forEach((l) => {
      tbody.appendChild(
        el("tr", null, [
          el("td", { style: "white-space:nowrap;font-size:0.78rem;color:var(--ink-muted);", textContent: (l.created_at || "").slice(0, 19).replace("T", " ") }),
          el("td", { textContent: l.actor }),
          el("td", { style: "font-weight:600;", textContent: l.action }),
          el("td", { style: "font-size:0.82rem;color:var(--ink-body);", textContent: l.detail || "" }),
          el("td", { style: "font-size:0.78rem;color:var(--ink-muted);", textContent: l.ip_address || "" }),
        ])
      );
    });
    table.appendChild(tbody);
    wrap.replaceChildren(table);
  }

  $("accountForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const res = await api("/api/admin/account", {
        method: "PUT",
        body: {
          owner_id: $("acc_owner_id").value.trim(),
          email: $("acc_email").value.trim(),
          current_password: $("acc_current_pw").value,
          new_password: $("acc_new_pw").value,
        },
      });
      state.csrfToken = res.csrf_token;
      $("acc_current_pw").value = "";
      $("acc_new_pw").value = "";
      showToast("Owner credentials updated!");
      await loadOverview();
    } catch (err) {
      showToast(err.message);
    }
  });

  $("regenCodesForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const res = await api("/api/admin/recovery-codes/regenerate", {
        method: "POST",
        body: { current_password: $("regen_pw").value },
      });
      $("regen_pw").value = "";
      const out = $("regenCodesOutput");
      out.replaceChildren(...(res.recovery_codes || []).map((c) => el("div", { className: "recovery-code-pill", textContent: c })));
      out.hidden = false;
      showToast("6 new recovery codes generated. Save them now!");
      await loadOverview();
    } catch (err) {
      showToast(err.message);
    }
  });

  // Disable copy / cut / text selection / right-click across admin panel
  // (keeps form inputs and textareas usable for typing)
  const isEditableTarget = (target) => {
    if (!target || !target.closest) return false;
    return Boolean(target.closest("input, textarea, [contenteditable='true']"));
  };
  document.addEventListener("copy", (e) => {
    if (!isEditableTarget(e.target)) e.preventDefault();
  });
  document.addEventListener("cut", (e) => {
    if (!isEditableTarget(e.target)) e.preventDefault();
  });
  document.addEventListener("contextmenu", (e) => {
    if (!isEditableTarget(e.target)) e.preventDefault();
  });
  document.addEventListener("selectstart", (e) => {
    if (!isEditableTarget(e.target)) e.preventDefault();
  });
  document.addEventListener("dragstart", (e) => {
    if (!isEditableTarget(e.target)) e.preventDefault();
  });
  document.addEventListener("keydown", (e) => {
    if (isEditableTarget(e.target)) return;
    if ((e.ctrlKey || e.metaKey) && ["c", "x", "a", "s", "u"].includes((e.key || "").toLowerCase())) {
      e.preventDefault();
    }
  });

  boot();
})();
