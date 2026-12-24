/* ==========================================================================
   Different Event Planner — Client Interactions (Loads live data from GET /site)
   Safe DOM construction only (zero innerHTML with user/server strings)
   ========================================================================== */
(function () {
  "use strict";

  document.documentElement.classList.add("js-ready");

  let eventsList = [];
  let galleryItems = [];
  let activeEventsExpanded = false;
  let activeEventFilter = "all";
  let currencySymbol = "₹";

  const parseSeed = (id) => {
    const node = document.getElementById(id);
    if (!node) return [];
    try {
      const parsed = JSON.parse(node.textContent || "[]");
      return Array.isArray(parsed) ? parsed : [];
    } catch (_e) {
      return [];
    }
  };
  eventsList = parseSeed("eventsData");
  galleryItems = parseSeed("galleryData");

  const safeMediaUrl = (url) => {
    if (!url || typeof url !== "string") return "";
    const trimmed = url.trim();
    if (trimmed.startsWith("/static/") || trimmed.startsWith("/media/")) return trimmed;
    try {
      const u = new URL(trimmed, window.location.origin);
      if (u.protocol === "https:" || u.protocol === "http:") return u.href;
    } catch (_err) {
      return "";
    }
    return "";
  };

  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    if (attrs) {
      Object.entries(attrs).forEach(([k, v]) => {
        if (v === undefined || v === null || v === false) return;
        if (k === "className") node.className = v;
        else if (k === "textContent") node.textContent = v;
        else if (k === "dataset") Object.entries(v).forEach(([dk, dv]) => { node.dataset[dk] = dv; });
        else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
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

  // 1. Scroll Reveal
  const observeReveals = () => {
    const revealEls = document.querySelectorAll(".reveal:not(.is-visible)");
    if ("IntersectionObserver" in window && revealEls.length) {
      const io = new IntersectionObserver(
        (entries) => {
          entries.forEach((entry) => {
            if (entry.isIntersecting) {
              entry.target.classList.add("is-visible");
              io.unobserve(entry.target);
            }
          });
        },
        { threshold: 0.08, rootMargin: "0px 0px -30px 0px" }
      );
      revealEls.forEach((node) => io.observe(node));
    } else {
      revealEls.forEach((node) => node.classList.add("is-visible"));
    }
  };
  observeReveals();

  // 2. Mobile Menu
  const menuToggle = document.getElementById("menuToggle");
  const mobileMenu = document.getElementById("mobileMenu");
  if (menuToggle && mobileMenu) {
    const setMenuOpen = (open) => {
      menuToggle.setAttribute("aria-expanded", String(open));
      menuToggle.setAttribute("aria-label", open ? "Close navigation menu" : "Open navigation menu");
      mobileMenu.classList.toggle("is-open", open);
      mobileMenu.setAttribute("aria-hidden", String(!open));
      document.body.style.overflow = open ? "hidden" : "";
    };
    menuToggle.addEventListener("click", () => {
      setMenuOpen(menuToggle.getAttribute("aria-expanded") !== "true");
    });
    mobileMenu.querySelectorAll("a").forEach((link) => {
      link.addEventListener("click", () => setMenuOpen(false));
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && mobileMenu.classList.contains("is-open")) {
        setMenuOpen(false);
        menuToggle.focus();
      }
    });
  }

  // 2b. Portfolio Squircle Dropdown & Recessed Pill Search
  const dropBtn = document.getElementById("portfolioDropdownBtn");
  const dropMenu = document.getElementById("portfolioDropdownMenu");
  if (dropBtn && dropMenu) {
    const setDrop = (open) => {
      dropBtn.setAttribute("aria-expanded", String(open));
      dropMenu.classList.toggle("is-open", open);
      dropMenu.setAttribute("aria-hidden", String(!open));
    };
    dropBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      setDrop(dropBtn.getAttribute("aria-expanded") !== "true");
    });
    dropMenu.querySelectorAll("a").forEach((a) => a.addEventListener("click", () => setDrop(false)));
    document.addEventListener("click", (e) => {
      if (!dropMenu.contains(e.target) && e.target !== dropBtn) setDrop(false);
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") setDrop(false);
    });
  }

  const navSearchForm = document.getElementById("navSearchForm");
  const navSearchInput = document.getElementById("navSearchInput");
  if (navSearchForm && navSearchInput) {
    navSearchForm.addEventListener("submit", (e) => {
      e.preventDefault();
      const q = navSearchInput.value.trim().toLowerCase();
      activeEventsExpanded = true;
      activeEventFilter = "all";
      const cards = Array.from(document.querySelectorAll("#eventsGrid .event-card"));
      cards.forEach((card) => {
        const text = (card.textContent || "").toLowerCase();
        const show = !q || text.includes(q);
        card.hidden = !show;
        card.classList.toggle("is-collapsed-extra", false);
        if (show) card.classList.add("is-visible");
      });
      const eventsSec = document.getElementById("events");
      if (eventsSec) eventsSec.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  }

  // 2c. Client Phone OTP Confirmation inside Booking Form
  const phoneField = document.getElementById("client_phone");
  const sendOtpBtn = document.getElementById("sendOtpBtn");
  const otpVerifyBox = document.getElementById("otpVerifyBox");
  const otpCodeInput = document.getElementById("otp_code_input");
  const verifyOtpBtn = document.getElementById("verifyOtpBtn");
  const otpStatusText = document.getElementById("otpStatusText");
  const otpTokenHidden = document.getElementById("otp_token");
  const verifiedBadge = document.getElementById("phoneVerifiedBadge");

  if (phoneField) {
    phoneField.addEventListener("input", () => {
      if (otpTokenHidden && otpTokenHidden.value) {
        otpTokenHidden.value = "";
        if (verifiedBadge) verifiedBadge.hidden = true;
      }
    });
  }

  if (sendOtpBtn && phoneField && otpVerifyBox) {
    sendOtpBtn.addEventListener("click", async () => {
      const digits = (phoneField.value || "").replace(/\D/g, "");
      const phone10 = digits.length === 12 && digits.startsWith("91") ? digits.slice(2) : digits;
      if (phone10.length !== 10) {
        if (otpStatusText) otpStatusText.textContent = "Enter a valid 10-digit phone number first.";
        otpVerifyBox.hidden = false;
        return;
      }
      sendOtpBtn.disabled = true;
      sendOtpBtn.textContent = "Sending…";
      try {
        const res = await fetch("/api/otp/send", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ phone: phone10 }),
        });
        const data = await res.json().catch(() => ({}));
        otpVerifyBox.hidden = false;
        if (!res.ok) {
          if (otpStatusText) otpStatusText.textContent = data.error || "Could not send OTP.";
          return;
        }
        let msg = data.message || "OTP sent.";
        if (data.dev_otp) {
          msg += ` (Local test OTP: ${data.dev_otp})`;
        }
        if (otpStatusText) otpStatusText.textContent = msg;
        if (otpCodeInput) otpCodeInput.focus();
      } catch (_err) {
        otpVerifyBox.hidden = false;
        if (otpStatusText) otpStatusText.textContent = "Network error sending OTP.";
      } finally {
        sendOtpBtn.disabled = false;
        sendOtpBtn.textContent = "Resend OTP";
      }
    });
  }

  if (verifyOtpBtn && otpCodeInput && phoneField) {
    verifyOtpBtn.addEventListener("click", async () => {
      const digits = (phoneField.value || "").replace(/\D/g, "");
      const phone10 = digits.length === 12 && digits.startsWith("91") ? digits.slice(2) : digits;
      const code = (otpCodeInput.value || "").replace(/\D/g, "");
      if (phone10.length !== 10 || code.length !== 6) {
        if (otpStatusText) otpStatusText.textContent = "Enter the 6-digit OTP code.";
        return;
      }
      verifyOtpBtn.disabled = true;
      try {
        const res = await fetch("/api/otp/verify", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ phone: phone10, otp: code }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          if (otpStatusText) otpStatusText.textContent = data.error || "Invalid OTP.";
          return;
        }
        if (otpTokenHidden) otpTokenHidden.value = data.verification_token || "";
        if (verifiedBadge) verifiedBadge.hidden = false;
        if (otpStatusText) otpStatusText.textContent = "Phone number confirmed.";
        otpVerifyBox.hidden = true;
      } catch (_err) {
        if (otpStatusText) otpStatusText.textContent = "Network error verifying OTP.";
      } finally {
        verifyOtpBtn.disabled = false;
      }
    });
  }

  // 3. Lightbox (shared for Gallery & Event multi-photo/video viewer)
  const lightbox = document.getElementById("galleryLightbox");
  const lbMedia = document.getElementById("lightboxMedia");
  const lbTag = document.getElementById("lightboxTag");
  const lbTitle = document.getElementById("lightboxTitle");
  const lbCaption = document.getElementById("lightboxCaption");
  const lbPrev = document.getElementById("lightboxPrev");
  const lbNext = document.getElementById("lightboxNext");
  const lbClose = document.getElementById("lightboxClose");
  let activeSlides = [];
  let activeLbIndex = -1;
  let lastTrigger = null;

  const renderLightboxItem = (idx) => {
    if (!activeSlides.length || !lbMedia) return;
    activeLbIndex = ((idx % activeSlides.length) + activeSlides.length) % activeSlides.length;
    const item = activeSlides[activeLbIndex];
    lbMedia.replaceChildren();

    if (item.media_type === "embed" && item.embed_url) {
      const iframe = document.createElement("iframe");
      iframe.src = safeMediaUrl(item.embed_url);
      iframe.title = item.title || "Event video";
      iframe.allow = "accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture";
      iframe.allowFullscreen = true;
      iframe.referrerPolicy = "strict-origin-when-cross-origin";
      lbMedia.appendChild(iframe);
    } else if (item.media_type === "video") {
      const video = document.createElement("video");
      video.src = safeMediaUrl(item.media_url);
      video.controls = true;
      video.playsInline = true;
      video.preload = "metadata";
      if (item.thumbnail_url) video.poster = safeMediaUrl(item.thumbnail_url);
      lbMedia.appendChild(video);
    } else {
      const img = document.createElement("img");
      img.src = safeMediaUrl(item.media_url);
      img.alt = item.title || "Event photography";
      lbMedia.appendChild(img);
    }

    if (lbTag) lbTag.textContent = item.event_tag || item.category || "";
    if (lbTitle) lbTitle.textContent = item.title || "";
    if (lbCaption) lbCaption.textContent = item.caption || (activeSlides.length > 1 ? `${activeLbIndex + 1} / ${activeSlides.length}` : "");
  };

  const openLightbox = (slides, idx, trigger) => {
    if (!lightbox || !slides.length) return;
    activeSlides = slides;
    lastTrigger = trigger || null;
    renderLightboxItem(idx);
    lightbox.classList.add("is-open");
    lightbox.setAttribute("aria-hidden", "false");
    document.body.style.overflow = "hidden";
    if (lbClose) lbClose.focus();
  };

  const closeLightbox = () => {
    if (!lightbox) return;
    lightbox.classList.remove("is-open");
    lightbox.setAttribute("aria-hidden", "true");
    if (lbMedia) lbMedia.replaceChildren();
    document.body.style.overflow = "";
    if (lastTrigger && typeof lastTrigger.focus === "function") lastTrigger.focus();
  };

  if (lbPrev) lbPrev.addEventListener("click", () => renderLightboxItem(activeLbIndex - 1));
  if (lbNext) lbNext.addEventListener("click", () => renderLightboxItem(activeLbIndex + 1));
  if (lbClose) lbClose.addEventListener("click", closeLightbox);
  if (lightbox) {
    lightbox.addEventListener("click", (e) => {
      if (e.target === lightbox) closeLightbox();
    });
  }
  document.addEventListener("keydown", (e) => {
    if (!lightbox || !lightbox.classList.contains("is-open")) return;
    if (e.key === "Escape") closeLightbox();
    if (e.key === "ArrowLeft") renderLightboxItem(activeLbIndex - 1);
    if (e.key === "ArrowRight") renderLightboxItem(activeLbIndex + 1);
  });

  // 4. Events Filtering + View All Events Expand/Collapse (first 5 by default)
  const applyEventsVisibility = () => {
    const cards = Array.from(document.querySelectorAll("#eventsGrid .event-card"));
    let visibleCount = 0;
    cards.forEach((card) => {
      const catMatch = activeEventFilter === "all" || card.dataset.category === activeEventFilter;
      if (!catMatch) {
        card.hidden = true;
        card.classList.remove("is-collapsed-extra");
        return;
      }
      visibleCount += 1;
      const shouldCollapse = activeEventFilter === "all" && !activeEventsExpanded && visibleCount > 5;
      card.hidden = shouldCollapse;
      card.classList.toggle("is-collapsed-extra", shouldCollapse);
      if (!shouldCollapse) card.classList.add("is-visible");
    });

    const toggleWrap = document.getElementById("eventsToggleWrap");
    const toggleBtn = document.getElementById("toggleAllEventsBtn");
    const toggleLabel = document.getElementById("toggleAllEventsLabel");
    if (toggleWrap && toggleBtn && toggleLabel) {
      const showToggle = activeEventFilter === "all" && eventsList.length > 5;
      toggleWrap.hidden = !showToggle;
      toggleBtn.setAttribute("aria-expanded", String(activeEventsExpanded));
      toggleLabel.textContent = activeEventsExpanded ? "Show Less Events" : `View All Events (${eventsList.length})`;
    }
  };

  const toggleAllBtn = document.getElementById("toggleAllEventsBtn");
  if (toggleAllBtn) {
    toggleAllBtn.addEventListener("click", () => {
      activeEventsExpanded = !activeEventsExpanded;
      applyEventsVisibility();
      if (!activeEventsExpanded) {
        const eventsSec = document.getElementById("events");
        if (eventsSec) eventsSec.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    });
  }

  const bindEventCardActions = () => {
    const eventSelect = document.getElementById("event_type");
    document.querySelectorAll(".js-inquire-event").forEach((btn) => {
      btn.addEventListener("click", () => {
        const title = btn.dataset.eventTitle || "";
        if (eventSelect && title) eventSelect.value = title;
        const bookingSection = document.getElementById("booking");
        if (bookingSection) bookingSection.scrollIntoView({ behavior: "smooth", block: "start" });
        setTimeout(() => {
          const nameInput = document.getElementById("client_name");
          if (nameInput) nameInput.focus({ preventScroll: true });
        }, 500);
      });
    });

    document.querySelectorAll(".js-preview-event-media").forEach((btn) => {
      btn.addEventListener("click", () => {
        const evtId = Number(btn.dataset.eventId);
        const evt = eventsList.find((x) => Number(x.id) === evtId);
        if (!evt) return;
        const slides = (evt.photos || []).slice(0, 5).map((url, i) => ({
          media_type: "image",
          media_url: url,
          title: evt.title,
          event_tag: evt.category,
          caption: `Photo ${i + 1}`,
        }));
        if (evt.embed_video_url) {
          slides.push({
            media_type: "embed",
            embed_url: evt.embed_video_url,
            media_url: evt.video_url,
            title: `${evt.title} — Film`,
            event_tag: "Event Video",
            caption: evt.short_summary || "",
          });
        } else if (evt.video_url) {
          slides.push({
            media_type: "video",
            media_url: evt.video_url,
            thumbnail_url: evt.cover_url,
            title: `${evt.title} — Film`,
            event_tag: "Event Video",
            caption: evt.short_summary || "",
          });
        }
        if (slides.length) openLightbox(slides, 0, btn);
      });
    });
  };

  const renderEventsFromData = (list) => {
    eventsList = Array.isArray(list) ? list : [];
    const grid = document.getElementById("eventsGrid");
    const filters = document.getElementById("eventFilters");
    const select = document.getElementById("event_type");
    if (!grid) return;

    if (filters) {
      const cats = Array.from(new Set(eventsList.map((e) => e.category).filter(Boolean)));
      filters.replaceChildren(
        el("button", { type: "button", className: `filter-pill${activeEventFilter === "all" ? " is-active" : ""}`, dataset: { filter: "all" }, textContent: "All" }),
        ...cats.map((c) =>
          el("button", { type: "button", className: `filter-pill${activeEventFilter === c ? " is-active" : ""}`, dataset: { filter: c }, textContent: c })
        )
      );
      filters.onclick = (e) => {
        const btn = e.target.closest(".filter-pill");
        if (!btn) return;
        activeEventFilter = btn.dataset.filter;
        filters.querySelectorAll(".filter-pill").forEach((p) => p.classList.toggle("is-active", p === btn));
        applyEventsVisibility();
      };
    }

    if (select) {
      const prev = select.value;
      select.replaceChildren(
        el("option", { value: "", textContent: "Select an event type" }),
        ...eventsList.map((evt) => el("option", { value: evt.title, textContent: evt.title }))
      );
      if (prev) select.value = prev;
    }

    grid.replaceChildren(
      ...eventsList.map((evt, idx) => {
        const photos = Array.isArray(evt.photos) ? evt.photos : [];
        const pCount = photos.length || (evt.cover_url ? 1 : 0);
        const mediaLabel = `${pCount} Photo${pCount === 1 ? "" : "s"}${evt.video_url ? " · 1 Video" : ""}`;
        return el("article", { className: "bezel event-card is-visible", dataset: { category: evt.category, eventIndex: String(idx) } }, [
          el("div", { className: "bezel-inner event-card-inner" }, [
            el("div", { className: "event-media" }, [
              el("img", { src: safeMediaUrl(evt.cover_url || "/static/images/event-wedding.jpg"), alt: evt.title, loading: "lazy" }),
              el("div", { className: "event-media-badge-row" }, [
                el("span", { className: "event-category-badge", textContent: evt.category }),
                el("button", { type: "button", className: "event-media-count js-preview-event-media", dataset: { eventId: String(evt.id) }, textContent: mediaLabel }),
              ]),
            ]),
            el("div", { className: "event-body" }, [
              el("div", { className: "event-meta-top" }, [
                el("h3", { className: "event-title", textContent: evt.title }),
                evt.capacity ? el("span", { className: "event-capacity", textContent: evt.capacity }) : null,
              ]),
              el("p", { className: "event-summary", textContent: evt.short_summary || evt.description }),
              (evt.deliverables && evt.deliverables.length)
                ? el("ul", { className: "event-deliverables" }, evt.deliverables.map((d) => el("li", { textContent: d })))
                : null,
              el("div", { className: "event-footer" }, [
                el("div", null, [
                  el("span", { className: "event-price-label", textContent: "Starting Investment" }),
                  el("span", { className: "event-price", textContent: `${currencySymbol}${Number(evt.starting_price || 0).toLocaleString("en-IN", { maximumFractionDigits: 0 })}` }),
                ]),
                el("button", { type: "button", className: "btn-island btn-island-outline js-inquire-event", dataset: { eventTitle: evt.title } }, [
                  el("span", { textContent: "Book Now" }),
                  el("span", { className: "btn-icon-wrap", "aria-hidden": "true", textContent: "↗" }),
                ]),
              ]),
            ]),
          ]),
        ]);
      })
    );

    bindEventCardActions();
    applyEventsVisibility();
  };

  // 5. Gallery Filters & Binding
  const bindGalleryTiles = () => {
    const galleryFilters = document.getElementById("galleryFilters");
    const galleryTiles = Array.from(document.querySelectorAll("#galleryGrid .gallery-tile"));
    if (galleryFilters && galleryTiles.length) {
      const gCats = Array.from(new Set(galleryTiles.map((t) => t.dataset.category).filter(Boolean)));
      const hasVideo = galleryTiles.some((t) => t.dataset.mediaType === "video" || t.dataset.mediaType === "embed");
      galleryFilters.replaceChildren(
        el("button", { type: "button", className: "filter-pill is-active", dataset: { filter: "all" }, textContent: "All" }),
        ...gCats.map((c) => el("button", { type: "button", className: "filter-pill", dataset: { filter: c }, textContent: c })),
        hasVideo ? el("button", { type: "button", className: "filter-pill", dataset: { filter: "__videos__" }, textContent: "Videos" }) : null
      );
      galleryFilters.onclick = (e) => {
        const btn = e.target.closest(".filter-pill");
        if (!btn) return;
        const chosen = btn.dataset.filter;
        galleryFilters.querySelectorAll(".filter-pill").forEach((p) => p.classList.toggle("is-active", p === btn));
        galleryTiles.forEach((tile) => {
          let show = true;
          if (chosen === "__videos__") show = tile.dataset.mediaType === "video" || tile.dataset.mediaType === "embed";
          else if (chosen !== "all") show = tile.dataset.category === chosen;
          tile.hidden = !show;
          if (show) tile.classList.add("is-visible");
        });
      };
    }

    galleryTiles.forEach((tile) => {
      tile.onclick = () => {
        const idx = parseInt(tile.dataset.index || "0", 10);
        openLightbox(galleryItems, Number.isNaN(idx) ? 0 : idx, tile);
      };
    });
  };

  // 6. Live hydration from GET /site (zero re-upload needed when owner edits!)
  const hydrateFromSiteApi = async () => {
    try {
      const res = await fetch("/site", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      const s = data.settings || {};
      currencySymbol = s.currency_symbol || "₹";

      const setText = (id, val) => { const n = document.getElementById(id); if (n && val !== undefined) n.textContent = val; };
      setText("heroEyebrow", s.hero_eyebrow);
      setText("heroTitle", s.hero_title);
      setText("heroSubtitle", s.hero_subtitle);
      setText("heroCtaLabel", s.hero_cta_label || "Reserve Your Date");
      setText("heroCaptionBrand", s.brand_name);
      setText("aboutEyebrow", s.about_eyebrow);
      setText("aboutTitle", s.about_title);
      setText("aboutBody", s.about_body);
      setText("statOneVal", s.stat_one_value);
      setText("statOneLbl", s.stat_one_label);
      setText("heroStatOne", s.stat_one_value);
      setText("heroStatOneLabel", s.stat_one_label);
      setText("statTwoVal", s.stat_two_value);
      setText("statTwoLbl", s.stat_two_label);
      setText("heroStatTwo", s.stat_two_value);
      setText("heroStatTwoLabel", s.stat_two_label);
      setText("statThreeVal", s.stat_three_value);
      setText("statThreeLbl", s.stat_three_label);
      setText("googleHeading", s.google_reviews_heading);
      setText("googleNote", s.google_reviews_note);
      setText("footerTagline", s.footer_tagline);
      setText("termsContentText", s.terms_content);
      setText("cancellationContentText", s.cancellation_content);
      setText("footerCopyright", `© 2026 ${s.brand_name || "Different Event Planner"}. All rights reserved.`);

      const heroImg = document.getElementById("heroCoverImg");
      if (heroImg && s.hero_image_url) heroImg.src = safeMediaUrl(s.hero_image_url);

      const gBtn = document.getElementById("googleReviewBtn");
      const fgBtn = document.getElementById("footerGoogleReviewBtn");
      if (s.google_review_url) {
        const safeG = safeMediaUrl(s.google_review_url);
        if (gBtn && safeG) gBtn.href = safeG;
        if (fgBtn && safeG) fgBtn.href = safeG;
      }

      const igLink = document.getElementById("footerInstagramLink");
      if (igLink && s.contact_instagram) igLink.href = safeMediaUrl(s.contact_instagram);

      const fbLink = document.getElementById("footerFacebookLink");
      if (fbLink) {
        if (s.facebook_url) {
          fbLink.href = safeMediaUrl(s.facebook_url);
          fbLink.hidden = false;
        } else {
          fbLink.hidden = true;
        }
      }

      if (Array.isArray(data.events) && data.events.length) {
        renderEventsFromData(data.events);
      }

      if (Array.isArray(data.gallery)) {
        galleryItems = data.gallery;
      }
    } catch (_err) {
      // Keep server-rendered fallback silently
    }
  };

  // Bind initial SSR content, then hydrate fresh data from GET /site
  bindEventCardActions();
  applyEventsVisibility();
  bindGalleryTiles();
  hydrateFromSiteApi();

  // 7. Booking Form (Multipart upload for optional theme reference photo, 800-char counter, honeypot "website")
  const bookingForm = document.getElementById("bookingForm");
  const dateInput = document.getElementById("event_date");
  const notesInput = document.getElementById("notes");
  const notesCounter = document.getElementById("notesCounter");
  const photoInput = document.getElementById("theme_photo");
  const photoName = document.getElementById("themePhotoName");
  const formAlert = document.getElementById("bookingFormAlert");
  const submitBtn = document.getElementById("bookingSubmitBtn");
  const submitLabel = document.getElementById("bookingSubmitLabel");
  const successCard = document.getElementById("bookingSuccess");
  const newBookingBtn = document.getElementById("newBookingBtn");

  if (dateInput) {
    const t = new Date();
    dateInput.min = `${t.getFullYear()}-${String(t.getMonth() + 1).padStart(2, "0")}-${String(t.getDate()).padStart(2, "0")}`;
  }
  if (notesInput && notesCounter) {
    notesInput.addEventListener("input", () => {
      notesCounter.textContent = `${notesInput.value.length} / 800`;
    });
  }
  if (photoInput && photoName) {
    photoInput.addEventListener("change", () => {
      const f = photoInput.files && photoInput.files[0];
      photoName.textContent = f ? `${f.name} (${(f.size / (1024 * 1024)).toFixed(2)} MB)` : "No file selected";
    });
  }

  const clearFieldErrors = () => {
    if (!bookingForm) return;
    bookingForm.querySelectorAll(".field-error").forEach((n) => { n.textContent = ""; });
    bookingForm.querySelectorAll(".is-invalid").forEach((n) => n.classList.remove("is-invalid"));
    if (formAlert) { formAlert.hidden = true; formAlert.textContent = ""; }
  };

  const showFieldError = (fieldName, message) => {
    if (!bookingForm) return;
    const errEl = bookingForm.querySelector(`[data-error-for="${fieldName}"]`);
    if (errEl) errEl.textContent = message;
    const input = bookingForm.querySelector(`[name="${fieldName}"]`);
    if (input) input.classList.add("is-invalid");
  };

  if (bookingForm) {
    bookingForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      clearFieldErrors();

      const name = (bookingForm.name.value || "").trim();
      const email = (bookingForm.email.value || "").trim();
      const phone = (bookingForm.phone.value || "").trim();
      const eventType = (bookingForm.event_type.value || "").trim();
      const eventDate = (bookingForm.event_date.value || "").trim();
      const venue = (bookingForm.venue.value || "").trim();
      const notes = bookingForm.notes.value || "";

      const digits = phone.replace(/\D/g, "");
      const validPhone = digits.length === 10 || (digits.length === 12 && digits.startsWith("91"));
      const validEmail = email.includes("@") && email.includes(".");

      let localInvalid = false;
      if (name.length < 2) { showFieldError("name", "Please enter your full name."); localInvalid = true; }
      if (!validEmail && !validPhone) {
        showFieldError("email", "Please enter a valid email address (with @).");
        localInvalid = true;
      } else if (phone && !validPhone) {
        showFieldError("phone", "Phone number must be 10 digits.");
        localInvalid = true;
      }
      if (!eventType) { showFieldError("event_type", "Please select an event type."); localInvalid = true; }
      if (!eventDate) { showFieldError("event_date", "Please choose a valid event date."); localInvalid = true; }
      if (venue.length < 2) { showFieldError("venue", "Please enter the venue."); localInvalid = true; }
      if (notes.length > 800) { showFieldError("notes", "Notes must be 800 characters or fewer."); localInvalid = true; }

      const file = photoInput && photoInput.files && photoInput.files[0];
      if (file && file.size > 5 * 1024 * 1024) {
        showFieldError("theme_photo", "Theme reference photo must be 5 MB or smaller.");
        localInvalid = true;
      }
      if (localInvalid) return;

      const fd = new FormData(bookingForm);
      if (submitBtn) submitBtn.disabled = true;
      if (submitLabel) submitLabel.textContent = "Submitting…";

      try {
        const res = await fetch("/api/bookings", { method: "POST", body: fd });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          if (data.fields && typeof data.fields === "object") {
            Object.entries(data.fields).forEach(([field, msg]) => showFieldError(field, String(msg)));
          }
          if (formAlert) {
            formAlert.textContent = data.error || "Could not submit your inquiry. Please try again.";
            formAlert.hidden = false;
          }
          return;
        }

        bookingForm.hidden = true;
        if (successCard) {
          document.getElementById("bookingSuccessMsg").textContent = data.message || "Your inquiry has been received.";
          document.getElementById("bookingRefCode").textContent = data.reference_code ? `Ref: ${data.reference_code}` : "";
          if (data.summary) {
            document.getElementById("bookingSuccessSummary").textContent = `${data.summary.event_type} · ${data.summary.event_date} · ${data.summary.venue}`;
          }
          successCard.hidden = false;
        }
      } catch (_err) {
        if (formAlert) {
          formAlert.textContent = "Network error. Please check your connection and try again.";
          formAlert.hidden = false;
        }
      } finally {
        if (submitBtn) submitBtn.disabled = false;
        if (submitLabel) submitLabel.textContent = "Request Availability";
      }
    });
  }

  if (newBookingBtn && bookingForm && successCard) {
    newBookingBtn.addEventListener("click", () => {
      bookingForm.reset();
      clearFieldErrors();
      if (notesCounter) notesCounter.textContent = "0 / 800";
      if (photoName) photoName.textContent = "No file selected";
      successCard.hidden = true;
      bookingForm.hidden = false;
    });
  }
})();
