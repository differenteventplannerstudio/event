/* ==========================================================================
   Different Event Planner — Client JS (Sliders, Popups, Reviews, Chatbot, Dark Mode)
   Safe DOM only (zero innerHTML with user strings)
   ========================================================================== */
(function () {
  "use strict";

  document.documentElement.classList.add("js-ready");

  const parseJson = (id, fallback) => {
    const n = document.getElementById(id);
    if (!n) return fallback;
    try { return JSON.parse(n.textContent || ""); } catch (_e) { return fallback; }
  };

  let eventsList = parseJson("eventsData", []);
  let galleryItems = parseJson("galleryData", []);
  const siteMeta = parseJson("siteMeta", { brand_name: "Different Event Planner", currency_symbol: "₹", whatsapp_url: "https://wa.me/919157193357", instagram_url: "https://instagram.com/different__event" });
  let expandedEvents = false;
  let activeEventFilter = "all";

  const safeUrl = (url) => {
    if (!url || typeof url !== "string") return "";
    const s = url.trim();
    if (s.startsWith("/static/") || s.startsWith("/media/")) return s;
    try {
      const u = new URL(s, window.location.origin);
      if (u.protocol === "https:" || u.protocol === "http:") return u.href;
    } catch (_e) { return ""; }
    return "";
  };

  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    if (attrs) {
      Object.entries(attrs).forEach(([k, v]) => {
        if (v === undefined || v === null || v === false) return;
        if (k === "className") node.className = v;
        else if (k === "textContent") node.textContent = v;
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

  // 1. Dark Mode Toggle (persisted in localStorage)
  const root = document.documentElement;
  const savedTheme = localStorage.getItem("dep_theme") || "light";
  root.setAttribute("data-theme", savedTheme);
  const themeBtn = document.getElementById("themeToggleBtn");
  const themeLbl = document.getElementById("themeToggleLabel");
  const syncThemeLabel = () => {
    if (themeLbl) themeLbl.textContent = root.getAttribute("data-theme") === "dark" ? "Light Mode" : "Dark Mode";
  };
  syncThemeLabel();
  if (themeBtn) {
    themeBtn.addEventListener("click", () => {
      const next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
      root.setAttribute("data-theme", next);
      localStorage.setItem("dep_theme", next);
      syncThemeLabel();
    });
  }

  // 2. Scroll Reveal
  const revealEls = document.querySelectorAll(".reveal");
  if ("IntersectionObserver" in window && revealEls.length) {
    const io = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) { entry.target.classList.add("is-visible"); io.unobserve(entry.target); }
      });
    }, { threshold: 0.08 });
    revealEls.forEach((n) => io.observe(n));
  } else {
    revealEls.forEach((n) => n.classList.add("is-visible"));
  }

  // 3. Direct Photo & Video Sliders inside each Event Card
  document.querySelectorAll(".event-slider").forEach((slider) => {
    const slides = Array.from(slider.querySelectorAll(".event-slide"));
    const dots = Array.from(slider.querySelectorAll(".slider-dot"));
    if (slides.length <= 1) return;
    let idx = 0;
    const show = (nextIdx) => {
      idx = (nextIdx + slides.length) % slides.length;
      slides.forEach((s, i) => s.classList.toggle("is-active", i === idx));
      dots.forEach((d, i) => d.classList.toggle("is-active", i === idx));
    };
    const prev = slider.querySelector(".slider-prev");
    const next = slider.querySelector(".slider-next");
    if (prev) prev.addEventListener("click", (e) => { e.stopPropagation(); show(idx - 1); });
    if (next) next.addEventListener("click", (e) => { e.stopPropagation(); show(idx + 1); });
    dots.forEach((d, i) => d.addEventListener("click", (e) => { e.stopPropagation(); show(i); }));
  });

  // 4. Event Filters & View More toggle
  const evtFilters = document.getElementById("eventFilters");
  const evtCards = Array.from(document.querySelectorAll("#eventsGrid .event-card"));
  const toggleBtn = document.getElementById("toggleAllEventsBtn");
  const toggleLbl = document.getElementById("toggleAllEventsLabel");

  const applyEventVisibility = () => {
    let count = 0;
    evtCards.forEach((card) => {
      const match = activeEventFilter === "all" || card.dataset.category === activeEventFilter;
      if (!match) { card.hidden = true; return; }
      count += 1;
      const collapsed = activeEventFilter === "all" && !expandedEvents && count > 6 && Boolean(toggleBtn);
      card.hidden = collapsed;
      card.classList.toggle("is-collapsed-extra", collapsed);
      if (!collapsed) card.classList.add("is-visible");
    });
    if (toggleBtn && toggleLbl) {
      toggleBtn.setAttribute("aria-expanded", String(expandedEvents));
      toggleLbl.textContent = expandedEvents ? "Show Less Events" : `View More Events (${evtCards.length})`;
    }
  };

  if (evtFilters && evtCards.length) {
    const cats = Array.from(new Set(evtCards.map((c) => c.dataset.category).filter(Boolean)));
    cats.forEach((c) => {
      const b = el("button", { type: "button", className: "filter-pill", textContent: c });
      b.dataset.filter = c;
      evtFilters.appendChild(b);
    });
    evtFilters.addEventListener("click", (e) => {
      const btn = e.target.closest(".filter-pill");
      if (!btn) return;
      activeEventFilter = btn.dataset.filter;
      evtFilters.querySelectorAll(".filter-pill").forEach((p) => p.classList.toggle("is-active", p === btn));
      applyEventVisibility();
    });
  }
  if (toggleBtn) {
    toggleBtn.addEventListener("click", () => { expandedEvents = !expandedEvents; applyEventVisibility(); });
  }
  applyEventVisibility();

  // 5. Generic Modal Open/Close
  const openModal = (id) => {
    const m = document.getElementById(id);
    if (!m) return;
    m.hidden = false;
    document.body.style.overflow = "hidden";
  };
  const closeModal = (id) => {
    const m = document.getElementById(id);
    if (!m) return;
    m.hidden = true;
    // Restore booking form to inline container when closing popup
    if (id === "bookingPopupModal") {
      const inline = document.getElementById("inlineBookingContainer");
      const form = document.getElementById("bookingForm");
      const success = document.querySelector(".js-booking-success");
      if (inline && form) { inline.appendChild(form); if (success) inline.appendChild(success); }
    }
    document.body.style.overflow = "";
  };
  document.querySelectorAll("[data-close-modal]").forEach((btn) => {
    btn.addEventListener("click", () => closeModal(btn.dataset.closeModal));
  });
  document.querySelectorAll(".ui-modal-backdrop").forEach((bd) => {
    bd.addEventListener("click", (e) => { if (e.target === bd) closeModal(bd.id); });
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      document.querySelectorAll(".ui-modal-backdrop:not([hidden])").forEach((bd) => closeModal(bd.id));
    }
  });

  // 6. Event Details Popup Modal
  document.querySelectorAll(".js-event-detail-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const evt = eventsList.find((x) => Number(x.id) === Number(btn.dataset.eventId));
      if (!evt) return;
      const title = document.getElementById("eventDetailTitle");
      const body = document.getElementById("eventDetailBody");
      if (!title || !body) return;
      title.textContent = evt.title;
      body.replaceChildren();
      const coverSafe = safeUrl(evt.cover_url);
      if (coverSafe) {
        body.appendChild(el("img", { src: coverSafe, alt: evt.title, style: "width:100%;aspect-ratio:16/9;object-fit:cover;border-radius:1rem;" }));
      }
      const embedSafe = safeUrl(evt.embed_video_url);
      const videoSafe = safeUrl(evt.video_url);
      if (embedSafe) {
        body.appendChild(el("iframe", { src: embedSafe, title: `${evt.title} video`, style: "width:100%;aspect-ratio:16/9;border:0;border-radius:1rem;", referrerpolicy: "strict-origin-when-cross-origin", allowFullscreen: true }));
      } else if (videoSafe) {
        body.appendChild(el("video", { src: videoSafe, controls: true, style: "width:100%;border-radius:1rem;" }));
      }
      body.appendChild(el("p", { style: "margin:0;color:var(--ink-body);line-height:1.7;", textContent: evt.description || evt.title }));
      body.appendChild(el("div", { style: "display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:0.75rem;padding-top:0.75rem;border-top:1px solid var(--hairline);" }, [
        el("strong", { style: "font-family:var(--font-display);font-size:1.5rem;", textContent: `From ${siteMeta.currency_symbol || "₹"}${Number(evt.starting_price || 0).toLocaleString("en-IN")}` }),
        el("button", {
          type: "button",
          className: "btn-island",
          textContent: "Book This Event",
          onclick: () => { closeModal("eventDetailModal"); openBookingPopup(evt.title); },
        }),
      ]));
      openModal("eventDetailModal");
    });
  });

  // 7. Booking Form Popup Modal (move form into popup cleanly!)
  const openBookingPopup = (preselectTitle) => {
    const mount = document.getElementById("popupBookingMount");
    const form = document.getElementById("bookingForm");
    const success = document.querySelector(".js-booking-success");
    const select = document.getElementById("event_type");
    if (select && preselectTitle) select.value = preselectTitle;
    if (mount && form) {
      mount.appendChild(form);
      if (success) mount.appendChild(success);
      openModal("bookingPopupModal");
    } else {
      window.location.href = preselectTitle ? `/?book=${encodeURIComponent(preselectTitle)}#booking` : "/#booking";
    }
  };
  document.querySelectorAll(".js-open-booking-popup").forEach((btn) => btn.addEventListener("click", () => openBookingPopup("")));
  document.querySelectorAll(".js-inquire-event").forEach((btn) => btn.addEventListener("click", () => openBookingPopup(btn.dataset.eventTitle || "")));

  // Pre-select event from ?book=... URL param (coming from /events page)
  const urlBook = new URLSearchParams(window.location.search).get("book");
  if (urlBook && document.getElementById("event_type")) {
    document.getElementById("event_type").value = urlBook;
  }

  // 8. Booking Form Submission (Mobile REQUIRED, Email OPTIONAL, NO OTP)
  const bookingForm = document.getElementById("bookingForm");
  if (bookingForm) {
    const lockDatePicker = (el) => {
      if (!el) return;
      const t = new Date();
      el.min = `${t.getFullYear()}-${String(t.getMonth() + 1).padStart(2, "0")}-${String(t.getDate()).padStart(2, "0")}`;
      el.addEventListener("keydown", (e) => {
        const allow = ["Tab", "Shift", "Enter", "Escape", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Backspace", "Delete"];
        if (!allow.includes(e.key)) e.preventDefault();
      });
      el.addEventListener("paste", (e) => e.preventDefault());
    };
    lockDatePicker(document.getElementById("event_date"));
    lockDatePicker(document.getElementById("extra_dates"));

    // Global real-time input sanitization (no special characters except @ and . in email)
    const bindSanitizer = (input, regex, maxLen) => {
      if (!input) return;
      input.addEventListener("input", () => {
        let val = input.value.replace(regex, "");
        if (maxLen && val.length > maxLen) val = val.slice(0, maxLen);
        if (input.value !== val) input.value = val;
      });
    };

    bindSanitizer(document.getElementById("client_name"), /[^A-Za-z ]/g, 120);
    bindSanitizer(document.getElementById("client_phone"), /[^0-9]/g, 10);
    bindSanitizer(document.getElementById("client_email"), /[^A-Za-z0-9._%+\-@]/g, 160);
    bindSanitizer(document.getElementById("city"), /[^A-Za-z ]/g, 100);
    bindSanitizer(document.getElementById("venue"), /[^A-Za-z0-9 ]/g, 200);
    bindSanitizer(document.getElementById("notes"), /[^A-Za-z0-9 ]/g, 100);

    const notesInp = document.getElementById("notes");
    const notesCnt = bookingForm.querySelector(".js-notes-counter");
    if (notesInp && notesCnt) {
      notesInp.addEventListener("input", () => { notesCnt.textContent = `${notesInp.value.length} / 100`; });
    }
    const photoInp = document.getElementById("theme_photo");
    const photoLbl = bookingForm.querySelector(".js-photo-name");
    if (photoInp && photoLbl) {
      photoInp.addEventListener("change", () => {
        const f = photoInp.files && photoInp.files[0];
        photoLbl.textContent = f ? `${f.name} (${(f.size / (1024 * 1024)).toFixed(2)} MB)` : "No file selected";
      });
    }

    const alertBox = bookingForm.querySelector(".js-form-alert");
    const submitBtn = bookingForm.querySelector(".js-submit-btn");
    const successCard = document.querySelector(".js-booking-success");

    const clearErr = () => {
      bookingForm.querySelectorAll(".field-error").forEach((n) => { n.textContent = ""; });
      bookingForm.querySelectorAll(".is-invalid").forEach((n) => n.classList.remove("is-invalid"));
      if (alertBox) { alertBox.hidden = true; alertBox.textContent = ""; }
    };
    const showErr = (field, msg) => {
      const eNode = bookingForm.querySelector(`[data-error-for="${field}"]`);
      if (eNode) eNode.textContent = msg;
      const inp = bookingForm.querySelector(`[name="${field}"]`);
      if (inp) inp.classList.add("is-invalid");
    };
    const clearFieldErr = (field) => {
      const eNode = bookingForm.querySelector(`[data-error-for="${field}"]`);
      if (eNode) eNode.textContent = "";
      const inp = bookingForm.querySelector(`[name="${field}"]`);
      if (inp) inp.classList.remove("is-invalid");
    };

    // Immediately hide field error message once the user enters a valid value
    const emailReLive = /^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,24}$/;
    const fieldValidators = {
      name: (v) => v.trim().length >= 2 && /^[A-Za-z ]+$/.test(v.trim()),
      phone: (v) => /^\d{10}$/.test(v.replace(/\D/g, "")),
      email: (v) => !v.trim() || emailReLive.test(v.trim()),
      city: (v) => !v.trim() || /^[A-Za-z ]+$/.test(v.trim()),
      event_type: (v) => v.trim().length > 0,
      event_date: (v) => /^\d{4}-\d{2}-\d{2}$/.test(v),
      extra_dates: (v) => !v.trim() || /^\d{4}-\d{2}-\d{2}$/.test(v),
      venue: (v) => v.trim().length >= 2 && /^[A-Za-z0-9 ]+$/.test(v.trim()),
      budget: () => true,
      notes: (v) => !v.trim() || /^[A-Za-z0-9 ]+$/.test(v.trim()),
    };
    Object.entries(fieldValidators).forEach(([field, isValid]) => {
      const inp = bookingForm.querySelector(`[name="${field}"]`);
      if (!inp) return;
      const handler = () => {
        if (isValid(inp.value || "")) {
          clearFieldErr(field);
          if (alertBox && !bookingForm.querySelector(".is-invalid")) {
            alertBox.hidden = true;
            alertBox.textContent = "";
          }
        }
      };
      inp.addEventListener("input", handler);
      inp.addEventListener("change", handler);
    });

    bookingForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      clearErr();
      const nameVal = (bookingForm.name.value || "").trim();
      const digits = (bookingForm.phone.value || "").replace(/\D/g, "");
      const emailVal = (bookingForm.email.value || "").trim();
      const cityVal = (bookingForm.city.value || "").trim();
      const venueVal = (bookingForm.venue.value || "").trim();
      const emailRe = /^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,24}$/;
      let bad = false;
      if (nameVal.length < 2 || !/^[A-Za-z ]+$/.test(nameVal)) { showErr("name", "Use alphabets and spaces only (min 2 letters)."); bad = true; }
      if (!/^\d{10}$/.test(digits)) { showErr("phone", "Enter exactly 10 digits."); bad = true; }
      if (emailVal && !emailRe.test(emailVal)) { showErr("email", "Enter a valid email (e.g. name@domain.com)."); bad = true; }
      if (cityVal && !/^[A-Za-z ]+$/.test(cityVal)) { showErr("city", "City must contain alphabets and spaces only."); bad = true; }
      if (!(bookingForm.event_type.value || "").trim()) { showErr("event_type", "Select an event type."); bad = true; }
      if (!/^\d{4}-\d{2}-\d{2}$/.test(bookingForm.event_date.value || "")) { showErr("event_date", "Select a valid date from the picker."); bad = true; }
      if (venueVal.length < 2 || !/^[A-Za-z0-9 ]+$/.test(venueVal)) { showErr("venue", "Venue must use letters, numbers, and spaces only."); bad = true; }
      if (bad) return;

      const fd = new FormData(bookingForm);
      if (submitBtn) submitBtn.disabled = true;
      try {
        const res = await fetch("/api/bookings", { method: "POST", body: fd });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          if (data.fields) Object.entries(data.fields).forEach(([k, v]) => showErr(k, String(v)));
          if (alertBox) { alertBox.textContent = data.error || "Could not submit booking."; alertBox.hidden = false; }
          return;
        }
        bookingForm.hidden = true;
        if (successCard) {
          successCard.querySelector(".js-success-msg").textContent = data.message || "Inquiry received.";
          successCard.querySelector(".js-ref-code").textContent = data.reference_code ? `Ref: ${data.reference_code}` : "";
          if (data.summary) successCard.querySelector(".js-success-summary").textContent = `${data.summary.event_type} · ${data.summary.event_date} · ${data.summary.venue}`;
          const waBtn = successCard.querySelector(".js-wa-order-link");
          const safeWa = safeUrl(data.whatsapp_order_url);
          if (waBtn && safeWa) { waBtn.href = safeWa; waBtn.hidden = false; }
          successCard.hidden = false;
        }
      } catch (_err) {
        if (alertBox) { alertBox.textContent = "Network error. Please try again."; alertBox.hidden = false; }
      } finally {
        if (submitBtn) submitBtn.disabled = false;
      }
    });

    const newBtn = document.querySelector(".js-new-booking-btn");
    if (newBtn && successCard) {
      newBtn.addEventListener("click", () => {
        bookingForm.reset();
        clearErr();
        if (notesCnt) notesCnt.textContent = "0 / 100";
        if (photoLbl) photoLbl.textContent = "No file selected";
        successCard.hidden = true;
        bookingForm.hidden = false;
      });
    }
  }

  // 9. Client Review Submission (sends to Admin as Pending Approval)
  const revForm = document.getElementById("clientReviewForm");
  const revMsg = document.getElementById("clientReviewMsg");
  if (revForm) {
    [
      [revForm.author_name, /[^A-Za-z ]/g, 120],
      [revForm.event_type, /[^A-Za-z0-9 ]/g, 80],
      [revForm.event_location, /[^A-Za-z ]/g, 80],
      [revForm.quote, /[^A-Za-z0-9 ]/g, 800],
    ].forEach(([node, rx, max]) => {
      if (!node) return;
      node.addEventListener("input", () => {
        let v = node.value.replace(rx, "");
        if (v.length > max) v = v.slice(0, max);
        if (node.value !== v) node.value = v;
      });
    });
    revForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (revMsg) revMsg.hidden = true;
      const payload = {
        author_name: revForm.author_name.value.trim(),
        event_type: revForm.event_type.value.trim(),
        event_location: revForm.event_location.value.trim(),
        rating: parseInt(revForm.rating.value || "5", 10),
        quote: revForm.quote.value.trim(),
        website: revForm.website.value || "",
      };
      try {
        const res = await fetch("/api/reviews", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
        const data = await res.json().catch(() => ({}));
        if (revMsg) { revMsg.textContent = data.message || data.error || "Submitted."; revMsg.hidden = false; }
        if (res.ok) revForm.reset();
      } catch (_err) {
        if (revMsg) { revMsg.textContent = "Network error submitting review."; revMsg.hidden = false; }
      }
    });
  }

  // 10. Visual Gallery Filters & Lightbox (supports Instagram Reels/Posts, YouTube, Vimeo, MP4)
  const gFilters = document.getElementById("galleryFilters");
  const gTiles = Array.from(document.querySelectorAll("#galleryGrid .gallery-tile"));
  if (gFilters && gTiles.length) {
    const gCats = Array.from(new Set(gTiles.map((t) => t.dataset.category).filter(Boolean)));
    gCats.forEach((c) => {
      const b = el("button", { type: "button", className: "filter-pill", textContent: c });
      b.dataset.filter = c;
      gFilters.appendChild(b);
    });
    if (gTiles.some((t) => t.dataset.mediaType === "video" || t.dataset.mediaType === "embed")) {
      const vb = el("button", { type: "button", className: "filter-pill", textContent: "Videos" });
      vb.dataset.filter = "__videos__";
      gFilters.appendChild(vb);
    }
    gFilters.addEventListener("click", (e) => {
      const btn = e.target.closest(".filter-pill");
      if (!btn) return;
      const chosen = btn.dataset.filter;
      gFilters.querySelectorAll(".filter-pill").forEach((p) => p.classList.toggle("is-active", p === btn));
      gTiles.forEach((tile) => {
        const show = chosen === "all" || (chosen === "__videos__" ? (tile.dataset.mediaType === "video" || tile.dataset.mediaType === "embed") : tile.dataset.category === chosen);
        tile.hidden = !show;
      });
    });
  }

  const lb = document.getElementById("galleryLightbox");
  const lbMedia = document.getElementById("lightboxMedia");
  let lbIdx = 0;
  const showLb = (i) => {
    if (!galleryItems.length || !lbMedia) return;
    lbIdx = (i + galleryItems.length) % galleryItems.length;
    const item = galleryItems[lbIdx];
    lbMedia.replaceChildren();
    if (item.media_type === "embed" && item.embed_url) {
      const embedSafe = safeUrl(item.embed_url);
      if (embedSafe) {
        lbMedia.appendChild(el("iframe", { src: embedSafe, title: item.title || "Video", referrerpolicy: "strict-origin-when-cross-origin", allowFullscreen: true, allow: "accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture" }));
      }
    } else if (item.media_type === "video") {
      const videoSafe = safeUrl(item.media_url);
      if (videoSafe) {
        lbMedia.appendChild(el("video", { src: videoSafe, controls: true, playsInline: true }));
      }
    } else {
      const imgSafe = safeUrl(item.media_url);
      if (imgSafe) {
        lbMedia.appendChild(el("img", { src: imgSafe, alt: item.title || "Gallery photo" }));
      }
    }
    if (document.getElementById("lightboxTag")) document.getElementById("lightboxTag").textContent = item.event_tag || item.category || "";
    if (document.getElementById("lightboxTitle")) document.getElementById("lightboxTitle").textContent = item.title || "";
    if (document.getElementById("lightboxCaption")) document.getElementById("lightboxCaption").textContent = item.caption || "";
  };
  gTiles.forEach((tile) => tile.addEventListener("click", () => {
    if (!lb) return;
    showLb(parseInt(tile.dataset.index || "0", 10) || 0);
    lb.classList.add("is-open");
    lb.setAttribute("aria-hidden", "false");
  }));
  const closeLb = () => {
    if (!lb) return;
    lb.classList.remove("is-open");
    lb.setAttribute("aria-hidden", "true");
    if (lbMedia) lbMedia.replaceChildren();
  };
  if (document.getElementById("lightboxPrev")) document.getElementById("lightboxPrev").onclick = () => showLb(lbIdx - 1);
  if (document.getElementById("lightboxNext")) document.getElementById("lightboxNext").onclick = () => showLb(lbIdx + 1);
  if (document.getElementById("lightboxClose")) document.getElementById("lightboxClose").onclick = closeLb;
  if (lb) lb.addEventListener("click", (e) => { if (e.target === lb) closeLb(); });

  // 11. Unified Floating Quick-Connect Launcher (1 button -> opens 3 popups: WhatsApp, Instagram, Guide)
  const fabDock = document.getElementById("fabDock");
  const fabLauncher = document.getElementById("fabLauncherBtn");
  const fabMenu = document.getElementById("fabMenu");
  const fabItems = fabMenu ? Array.from(fabMenu.querySelectorAll(".fab-item")) : [];

  const setFabOpen = (open) => {
    if (!fabDock || !fabLauncher || !fabMenu) return;
    fabDock.classList.toggle("is-open", open);
    fabLauncher.setAttribute("aria-expanded", String(open));
    fabMenu.setAttribute("aria-hidden", String(!open));
    fabItems.forEach((item) => { item.setAttribute("tabindex", open ? "0" : "-1"); });
  };

  if (fabLauncher && fabDock) {
    fabLauncher.addEventListener("click", (e) => {
      e.stopPropagation();
      const willOpen = !fabDock.classList.contains("is-open");
      if (!willOpen && chatPanel && !chatPanel.hidden) {
        chatPanel.hidden = true;
        if (chatToggle) chatToggle.setAttribute("aria-expanded", "false");
      }
      setFabOpen(willOpen);
    });
    document.addEventListener("click", (e) => {
      if (!fabDock.contains(e.target)) {
        setFabOpen(false);
        if (chatPanel && !chatPanel.hidden) {
          chatPanel.hidden = true;
          if (chatToggle) chatToggle.setAttribute("aria-expanded", "false");
        }
      }
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        setFabOpen(false);
        if (chatPanel && !chatPanel.hidden) {
          chatPanel.hidden = true;
          if (chatToggle) chatToggle.setAttribute("aria-expanded", "false");
        }
      }
    });
  }

  // 12. Assistant Guide Chatbot (inside unified launcher)
  const chatToggle = document.getElementById("chatbotToggleBtn");
  const chatPanel = document.getElementById("chatbotPanel");
  const chatClose = document.getElementById("chatbotCloseBtn");
  const chatMsgs = document.getElementById("chatbotMessages");
  const chatForm = document.getElementById("chatbotForm");
  const chatInput = document.getElementById("chatbotInput");
  if (chatInput) {
    chatInput.addEventListener("input", () => {
      const clean = chatInput.value.replace(/[^A-Za-z0-9 ]/g, "");
      if (chatInput.value !== clean) chatInput.value = clean;
    });
  }

  const pushChat = (text, isUser, actionLink) => {
    if (!chatMsgs) return;
    const bubble = el("div", { className: `chat-bubble${isUser ? " is-user" : ""}` }, [
      el("span", { textContent: text }),
      actionLink ? el("div", { style: "margin-top:0.35rem;" }, [actionLink]) : null,
    ]);
    chatMsgs.appendChild(bubble);
    chatMsgs.scrollTop = chatMsgs.scrollHeight;
  };

  const handleChatTopic = (raw) => {
    const q = (raw || "").toLowerCase();
    if (q.includes("event") || q.includes("decor") || q.includes("wedding") || q.includes("chori") || q.includes("price")) {
      pushChat(`We offer ${eventsList.length} event services. Open the full Events page to slide through photos & videos.`, false,
        el("a", { href: "/events", className: "btn-text-link", textContent: "Open Our Events" }));
    } else if (q.includes("gallery") || q.includes("photo") || q.includes("video")) {
      pushChat("Jumping to our Visual Gallery!", false, el("a", { href: "#gallery", className: "btn-text-link", textContent: "View Visual Gallery" }));
    } else if (q.includes("review")) {
      pushChat("See client reviews or share yours for studio approval.", false, el("a", { href: "#reviews", className: "btn-text-link", textContent: "Go to Reviews" }));
    } else if (q.includes("about")) {
      pushChat("Learn more about Different Event Planner.", false, el("a", { href: "/about", className: "btn-text-link", textContent: "Open About Us" }));
    } else if (q.includes("book") || q.includes("inquiry") || q.includes("call")) {
      pushChat("Opening the booking form popup for you.", false);
      openBookingPopup("");
    } else if (q.includes("insta")) {
      const igSafe = safeUrl(siteMeta.instagram_url);
      if (igSafe) {
        pushChat("Follow our latest decor work on Instagram.", false, el("a", { href: igSafe, target: "_blank", rel: "noopener noreferrer", className: "btn-text-link", textContent: "Open Instagram" }));
      } else {
        pushChat("Check out our Instagram link in the Quick Contact menu or footer.", false);
      }
    } else if (q.includes("whatsapp") || q.includes("contact")) {
      const waSafe = safeUrl(siteMeta.whatsapp_url);
      if (waSafe) {
        pushChat("You can chat with us directly on WhatsApp.", false, el("a", { href: waSafe, target: "_blank", rel: "noopener noreferrer", className: "btn-text-link", textContent: "Open WhatsApp" }));
      } else {
        pushChat("Use the booking form to reach our studio directly.", false);
      }
    } else {
      pushChat("I can take you to Events, Visual Gallery, Reviews, About Us, Book Event, WhatsApp, or Instagram. Tap a quick button below!", false);
    }
  };

  if (chatToggle && chatPanel) {
    pushChat(`Hi! Welcome to ${siteMeta.brand_name}. Where would you like to go?`, false);
    chatToggle.addEventListener("click", (e) => {
      e.stopPropagation();
      const open = chatPanel.hidden;
      chatPanel.hidden = !open;
      chatToggle.setAttribute("aria-expanded", String(open));
      if (open) setFabOpen(false);
    });
  }
  if (chatClose && chatPanel) {
    chatClose.addEventListener("click", () => {
      chatPanel.hidden = true;
      if (chatToggle) chatToggle.setAttribute("aria-expanded", "false");
    });
  }
  document.querySelectorAll("#chatbotChips button").forEach((b) => {
    b.addEventListener("click", () => { pushChat(b.textContent, true); handleChatTopic(b.dataset.chat); });
  });
  if (chatForm && chatInput) {
    chatForm.addEventListener("submit", (e) => {
      e.preventDefault();
      const val = chatInput.value.trim();
      if (!val) return;
      pushChat(val, true);
      chatInput.value = "";
      handleChatTopic(val);
    });
  }

  // 13. Auto-hide Navigation Rail on scroll (up or down)
  // Desktop: unhide when cursor moves near the navigation area.
  // Mobile & Tablet (touch): hide while scrolling, auto-unhide when scrolling stops or at top.
  const navRail = document.querySelector(".right-rail-nav");
  const navHoverZone = document.querySelector(".nav-hover-zone");
  if (navRail) {
    let lastScrollY = window.scrollY || window.pageYOffset || 0;
    let scrollIdleTimer = null;
    const isTouchDevice = () =>
      window.matchMedia("(hover: none), (pointer: coarse)").matches ||
      navigator.maxTouchPoints > 0 ||
      window.innerWidth <= 1024;

    const hideNav = () => {
      navRail.classList.add("is-nav-hidden");
      document.body.classList.add("nav-is-hidden");
    };
    const showNav = () => {
      navRail.classList.remove("is-nav-hidden");
      document.body.classList.remove("nav-is-hidden");
    };

    window.addEventListener("scroll", () => {
      const currentY = Math.max(0, window.scrollY || window.pageYOffset || 0);
      const delta = Math.abs(currentY - lastScrollY);
      if (delta > 3) {
        if (currentY <= 40) {
          showNav();
        } else if (!navRail.matches(":hover")) {
          hideNav();
        }
        lastScrollY = currentY;
      }

      if (isTouchDevice()) {
        clearTimeout(scrollIdleTimer);
        scrollIdleTimer = setTimeout(() => {
          showNav();
        }, 650);
      }
    }, { passive: true });

    // Desktop cursor reveal: moving cursor toward the navigation area unhides it smoothly
    document.addEventListener("mousemove", (e) => {
      if (window.innerWidth <= 768) {
        if (e.clientY >= window.innerHeight - 64) showNav();
      } else if (e.clientX <= 92) {
        showNav();
      }
    }, { passive: true });

    // Mobile/tablet edge touch reveal
    if (navHoverZone) {
      navHoverZone.addEventListener("mouseenter", showNav);
      navHoverZone.addEventListener("touchstart", showNav, { passive: true });
      navHoverZone.addEventListener("click", showNav);
    }
    navRail.addEventListener("mouseenter", showNav);
    navRail.addEventListener("focusin", showNav);
    window.addEventListener("resize", () => {
      if (isTouchDevice() && (window.scrollY || 0) <= 40) showNav();
    }, { passive: true });
  }

  // 14. Editorial Cinema Hero Backdrop Switcher (click + gentle auto-cycle)
  const heroBgA = document.getElementById("heroCoverImg");
  const heroBgB = document.getElementById("heroCoverImgAlt");
  const heroBtns = Array.from(document.querySelectorAll(".hero-thumb-card[data-hero-src]"));
  const heroSection = document.getElementById("home");
  if (heroBgA && heroBgB && heroBtns.length > 1) {
    let activeBg = heroBgA;
    let standbyBg = heroBgB;
    let heroIdx = 0;
    let heroTimer = null;
    const reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    const selectHeroSlide = (nextIdx) => {
      const idx = (nextIdx + heroBtns.length) % heroBtns.length;
      const btn = heroBtns[idx];
      const nextUrl = safeUrl(btn.dataset.heroSrc || "");
      if (!nextUrl) return;
      heroIdx = idx;

      heroBtns.forEach((b, i) => {
        const active = i === idx;
        b.classList.toggle("is-active", active);
        b.setAttribute("aria-selected", String(active));
      });

      if (activeBg.getAttribute("src") === nextUrl) return;
      standbyBg.setAttribute("src", nextUrl);
      // Swap active class to trigger smooth CSS crossfade + subtle scale ease
      standbyBg.classList.add("is-active");
      activeBg.classList.remove("is-active");
      const prev = activeBg;
      activeBg = standbyBg;
      standbyBg = prev;
    };

    const startHeroCycle = () => {
      if (reducedMotion) return;
      clearInterval(heroTimer);
      heroTimer = setInterval(() => {
        if (document.hidden) return;
        selectHeroSlide(heroIdx + 1);
      }, 6500);
    };

    heroBtns.forEach((btn, i) => {
      btn.addEventListener("click", () => {
        selectHeroSlide(i);
        startHeroCycle();
      });
    });

    if (heroSection) {
      heroSection.addEventListener("mouseenter", () => clearInterval(heroTimer));
      heroSection.addEventListener("mouseleave", startHeroCycle);
    }
    startHeroCycle();
  }

  // 15. Desktop-only slide-by-slide Reviews Carousel (mobile & tablet remain stacked)
  const reviewsStack = document.getElementById("reviewsStack");
  const reviewsPrev = document.getElementById("reviewsPrevBtn");
  const reviewsNext = document.getElementById("reviewsNextBtn");
  const reviewsDots = document.getElementById("reviewsSliderDots");
  const reviewsCount = document.getElementById("reviewsSlideCount");
  if (reviewsStack) {
    const slides = Array.from(reviewsStack.querySelectorAll(":scope > article"));
    if (slides.length > 0) {
      const desktopMq = window.matchMedia("(min-width: 1024px)");
      const reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      let slideIdx = 0;
      let reviewTimer = null;

      const dotButtons = [];
      if (reviewsDots && slides.length > 1) {
        slides.forEach((_, i) => {
          const dot = el("button", {
            type: "button",
            className: "reviews-dot",
            "aria-label": `Show review ${i + 1} of ${slides.length}`,
            "aria-selected": String(i === 0),
          });
          dot.addEventListener("click", () => {
            showSlide(i);
            restartCycle();
          });
          reviewsDots.appendChild(dot);
          dotButtons.push(dot);
        });
      }

      const showSlide = (nextIdx) => {
        slideIdx = (nextIdx + slides.length) % slides.length;
        const isDesktop = desktopMq.matches;
        slides.forEach((slide, i) => {
          const active = i === slideIdx;
          slide.classList.toggle("is-slide-active", isDesktop && active);
          if (isDesktop) {
            slide.setAttribute("aria-hidden", String(!active));
          } else {
            slide.removeAttribute("aria-hidden");
          }
        });
        dotButtons.forEach((dot, i) => {
          const active = i === slideIdx;
          dot.classList.toggle("is-active", active);
          dot.setAttribute("aria-selected", String(active));
        });
        if (reviewsCount) {
          reviewsCount.textContent = `${slideIdx + 1} / ${slides.length}`;
        }
      };

      const stopCycle = () => {
        if (reviewTimer) {
          clearInterval(reviewTimer);
          reviewTimer = null;
        }
      };

      const restartCycle = () => {
        stopCycle();
        if (!desktopMq.matches || reducedMotion || slides.length <= 1) return;
        reviewTimer = setInterval(() => {
          if (document.hidden) return;
          showSlide(slideIdx + 1);
        }, 6500);
      };

      const syncMode = () => {
        const isDesktop = desktopMq.matches;
        reviewsStack.classList.toggle("is-slider-active", isDesktop);
        const controls = document.getElementById("reviewsSliderControls");
        if (controls) {
          controls.classList.toggle("is-single", slides.length <= 1);
        }
        showSlide(slideIdx);
        restartCycle();
      };

      if (reviewsPrev) {
        reviewsPrev.addEventListener("click", () => {
          showSlide(slideIdx - 1);
          restartCycle();
        });
      }
      if (reviewsNext) {
        reviewsNext.addEventListener("click", () => {
          showSlide(slideIdx + 1);
          restartCycle();
        });
      }

      const sliderWrap = reviewsStack.closest(".reviews-slider-wrap");
      if (sliderWrap) {
        sliderWrap.addEventListener("mouseenter", stopCycle);
        sliderWrap.addEventListener("mouseleave", restartCycle);
        sliderWrap.addEventListener("focusin", stopCycle);
        sliderWrap.addEventListener("focusout", restartCycle);
        sliderWrap.addEventListener("keydown", (e) => {
          if (!desktopMq.matches || slides.length <= 1) return;
          if (e.key === "ArrowLeft") {
            e.preventDefault();
            showSlide(slideIdx - 1);
            restartCycle();
          } else if (e.key === "ArrowRight") {
            e.preventDefault();
            showSlide(slideIdx + 1);
            restartCycle();
          }
        });
      }

      if (desktopMq.addEventListener) {
        desktopMq.addEventListener("change", syncMode);
      } else if (desktopMq.addListener) {
        desktopMq.addListener(syncMode);
      }
      syncMode();
    }
  }

  // Disable copy / cut / text selection / right-click across client site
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
})();
