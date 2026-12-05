// Interaction layer. Everything is delegated or re-initialised after an htmx swap.
(() => {
  const reduceMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const number = (value) => new Intl.NumberFormat().format(value);

  /* ---------------------------------------------------------------- clock */
  const clocks = () => document.querySelectorAll("[data-clock]");
  const tickClock = () => {
    const now = new Date().toISOString().slice(11, 19);
    clocks().forEach((node) => { node.textContent = now; });
  };
  setInterval(tickClock, 1000);
  tickClock();

  /* ---------------------------------------------------------------- chart tooltip */
  const tip = document.createElement("div");
  tip.className = "chart-tip";
  tip.hidden = true;
  document.body.append(tip);

  const hideTip = () => {
    tip.hidden = true;
    document.querySelectorAll(".focus-layer").forEach((layer) => layer.replaceChildren());
    document.querySelectorAll(".trend .focus-dot").forEach((dot) => dot.setAttribute("hidden", ""));
  };

  const drawTip = (title, rows, x, y) => {
    const head = document.createElement("p");
    head.className = "tip-title";
    head.textContent = title;
    tip.replaceChildren(head);
    rows.forEach(([name, value]) => {
      if (value === undefined || value === null) return;
      const line = document.createElement("p");
      const label = document.createElement("span");
      label.textContent = name;
      const strong = document.createElement("strong");
      strong.textContent = value;
      line.append(label, strong);
      tip.append(line);
    });
    tip.hidden = false;
    const box = tip.getBoundingClientRect();
    const left = Math.min(window.innerWidth - box.width - 10, Math.max(10, x + 14));
    const top = Math.min(window.innerHeight - box.height - 10, Math.max(10, y - box.height - 10));
    tip.style.left = `${left}px`;
    tip.style.top = `${top}px`;
  };

  const nearest = (share, count) => Math.max(0, Math.min(count - 1, Math.round(share * (count - 1))));

  const focusDot = (svg, cx, cy) => {
    const dot = svg.querySelector(".focus-dot");
    if (!dot) return;
    dot.removeAttribute("hidden");
    dot.setAttribute("cx", cx);
    dot.setAttribute("cy", cy);
  };

  document.addEventListener("pointermove", (event) => {
    const svg = event.target.closest && event.target.closest("svg[data-chart]");
    if (!svg) { hideTip(); return; }
    const box = svg.getBoundingClientRect();
    if (!box.width) return;
    const share = Math.max(0, Math.min(1, (event.clientX - box.left) / box.width));
    const view = svg.viewBox.baseVal;
    const kind = svg.dataset.chart;

    if (kind === "trend") {
      const values = JSON.parse(svg.dataset.values);
      const raw = JSON.parse(svg.dataset.raw);
      const ceiling = parseFloat(svg.dataset.ceiling) || 1;
      const index = nearest(share, values.length);
      const cx = (index / (values.length - 1)) * view.width;
      const cy = view.height - 2 - (Math.min(raw[index], ceiling) / ceiling) * (view.height - 4);
      const cursor = svg.querySelector(".cursor");
      if (cursor) {
        cursor.setAttribute("x1", cx);
        cursor.setAttribute("x2", cx);
      }
      focusDot(svg, cx, cy);
      const ago = (values.length - 1 - index) * 5;
      const label = svg.dataset.service || svg.dataset.label || "reading";
      drawTip(ago ? `about ${ago} s ago` : "now", [[label, values[index]]],
        box.left + (cx / view.width) * box.width, box.top + (cy / view.height) * box.height);
      return;
    }

    if (kind === "signal") {
      const data = JSON.parse(svg.dataset.series);
      const index = nearest(share, data.count);
      const cx = data.left + (index / (data.count - 1)) * data.plot;
      const cross = svg.querySelector(".chart-crosshair");
      if (cross) {
        cross.setAttribute("x1", cx);
        cross.setAttribute("x2", cx);
      }
      const layer = svg.querySelector(".focus-layer");
      if (layer) {
        layer.replaceChildren();
        data.services.forEach((series) => {
          const value = series.raw[index];
          if (value === undefined) return;
          const cy = data.top + (1 - Math.min(value, data.ceiling) / data.ceiling) * data.height;
          const dot = document.createElementNS("http://www.w3.org/2000/svg", "circle");
          dot.setAttribute("cx", cx);
          dot.setAttribute("cy", cy);
          dot.setAttribute("r", "2.4");
          layer.append(dot);
        });
      }
      const ago = data.offsets[index];
      const rows = data.services.map((series) => [series.name, series.values[index]]);
      drawTip(ago ? `about ${ago} s ago` : "now", rows,
        box.left + (cx / view.width) * box.width, event.clientY);
    }
  });

  document.addEventListener("pointerleave", hideTip, true);
  window.addEventListener("scroll", hideTip, { passive: true, capture: true });

  /* ---------------------------------------------------------------- carousels */
  const initCarousels = (root = document) => {
    root.querySelectorAll("[data-carousel]").forEach((carousel) => {
      if (carousel.dataset.bound) return;
      carousel.dataset.bound = "1";
      const track = carousel.querySelector("[data-carousel-track]");
      const prev = carousel.querySelector("[data-carousel-prev]");
      const next = carousel.querySelector("[data-carousel-next]");
      const count = carousel.querySelector("[data-carousel-count]");
      if (!track) return;
      const total = track.children.length;
      if (total <= 1) carousel.classList.add("is-single");

      const gap = () => {
        const styles = getComputedStyle(track);
        return parseFloat(styles.columnGap || styles.gap || "0") || 0;
      };
      const step = () => {
        const card = track.children[0];
        return card ? card.getBoundingClientRect().width + gap() : track.clientWidth * .85;
      };
      const update = () => {
        const max = track.scrollWidth - track.clientWidth;
        const staticCarousel = max <= 2;
        carousel.classList.toggle("is-static", staticCarousel);
        if (prev) prev.disabled = staticCarousel || track.scrollLeft <= 2;
        if (next) next.disabled = staticCarousel || track.scrollLeft >= max - 2;
        if (count) {
          const index = Math.min(total, Math.max(1, Math.round(track.scrollLeft / Math.max(1, step())) + 1));
          count.textContent = `${String(index).padStart(2, "0")} / ${String(total).padStart(2, "0")}`;
        }
      };
      const go = (direction) => {
        const max = track.scrollWidth - track.clientWidth;
        const target = Math.max(0, Math.min(max, track.scrollLeft + direction * step() * (track.clientWidth > 760 ? 1 : .9)));
        const start = track.scrollLeft;
        track.scrollTo({ left: target, behavior: reduceMotion() ? "auto" : "smooth" });
        if (reduceMotion()) return;
        // smooth scrolling can be paused in background tabs; land on the target if nothing moved
        window.clearTimeout(track._fallback);
        track._fallback = window.setTimeout(() => {
          if (Math.abs(track.scrollLeft - start) < 2) track.scrollLeft = target;
          update();
        }, 420);
      };
      if (prev) prev.addEventListener("click", () => go(-1));
      if (next) next.addEventListener("click", () => go(1));
      track.addEventListener("scroll", update, { passive: true });
      track.addEventListener("keydown", (event) => {
        if (event.key === "ArrowRight") { event.preventDefault(); go(1); }
        if (event.key === "ArrowLeft") { event.preventDefault(); go(-1); }
        if (event.key === "Home") { event.preventDefault(); track.scrollTo({ left: 0, behavior: reduceMotion() ? "auto" : "smooth" }); }
        if (event.key === "End") { event.preventDefault(); track.scrollTo({ left: track.scrollWidth, behavior: reduceMotion() ? "auto" : "smooth" }); }
      });
      if ("ResizeObserver" in window) new ResizeObserver(update).observe(track);
      update();
    });
  };

  /* ---------------------------------------------------------------- live refresh */
  // Refresh only when the page is idle: never mid-scroll, never while typing,
  // never in a hidden tab. This keeps the viewport perfectly still.
  let lastActivity = Date.now();
  let scrolling = false;
  let scrollTimer = 0;
  const noteActivity = () => { lastActivity = Date.now(); };

  ["pointerdown", "keydown", "wheel", "touchstart", "input", "focusin"].forEach((type) => {
    document.addEventListener(type, noteActivity, { passive: true, capture: true });
  });
  window.addEventListener("scroll", () => {
    scrolling = true;
    lastActivity = Date.now();
    window.clearTimeout(scrollTimer);
    scrollTimer = window.setTimeout(() => { scrolling = false; }, 320);
  }, { passive: true, capture: true });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") noteActivity();
  });

  const isTyping = () => {
    const el = document.activeElement;
    return !!el && (el.matches("input, textarea, select, [contenteditable]") || el.isContentEditable);
  };
  const refreshable = () => {
    const live = document.getElementById("live");
    return !!live && live.hasAttribute("hx-trigger");
  };

  window.setInterval(() => {
    if (document.visibilityState !== "visible") return;
    if (!refreshable() || scrolling || isTyping()) return;
    if (Date.now() - lastActivity < 4500) return;
    document.body.dispatchEvent(new CustomEvent("sentinel-refresh", { bubbles: true }));
  }, 12000);

  /* ---------------------------------------------------------------- incident filters */
  const applyFilter = (bar) => {
    const list = document.querySelector("[data-filter-list]");
    if (!list) return;
    const active = bar.querySelector("[data-filter].is-active");
    const group = active ? active.dataset.filter : "all";
    const input = bar.querySelector("[data-filter-search]");
    const query = (input ? input.value : "").trim().toLowerCase();
    const cards = [...list.querySelectorAll("[data-group]")];
    let shown = 0;
    cards.forEach((card) => {
      const matchGroup = group === "all" || card.dataset.group === group;
      const matchQuery = !query || (card.dataset.search || "").includes(query);
      card.hidden = !(matchGroup && matchQuery);
      if (!card.hidden) shown += 1;
    });
    const summary = document.querySelector("[data-filter-summary]");
    if (summary) summary.textContent = `${shown} of ${cards.length} incident${cards.length === 1 ? "" : "s"}`;
    const empty = document.querySelector("[data-filter-empty]");
    if (empty) empty.hidden = shown !== 0;
  };
  const initFilters = (root = document) => {
    root.querySelectorAll("[data-filter-bar]").forEach((bar) => applyFilter(bar));
  };
  document.addEventListener("click", (event) => {
    const button = event.target.closest && event.target.closest("[data-filter]");
    if (!button) return;
    const bar = button.closest("[data-filter-bar]");
    if (!bar) return;
    const run = () => {
      bar.querySelectorAll("[data-filter]").forEach((item) => {
        const active = item === button;
        item.classList.toggle("is-active", active);
        item.setAttribute("aria-pressed", active ? "true" : "false");
      });
      applyFilter(bar);
    };
    if (!document.startViewTransition || reduceMotion()) { run(); return; }
    // each card morphs to its new place; cards leaving fade out
    const cards = [...document.querySelectorAll("[data-filter-list] [data-group]")];
    cards.forEach((card, index) => { card.style.viewTransitionName = `case-${index}`; });
    const transition = document.startViewTransition(run);
    transition.finished.finally(() => cards.forEach((card) => { card.style.viewTransitionName = ""; }));
  });
  document.addEventListener("input", (event) => {
    const input = event.target.closest && event.target.closest("[data-filter-search]");
    if (input) {
      const bar = input.closest("[data-filter-bar]");
      if (bar) applyFilter(bar);
    }
    const search = event.target.closest && event.target.closest("[data-table-search]");
    if (search) {
      const table = document.querySelector("[data-filter-table]");
      if (!table) return;
      const query = search.value.trim().toLowerCase();
      const rows = [...table.querySelectorAll("tbody tr")];
      let shown = 0;
      rows.forEach((row) => {
        const match = !query || row.textContent.toLowerCase().includes(query);
        row.hidden = !match;
        if (match) shown += 1;
      });
      const count = document.querySelector("[data-table-count]");
      if (count) count.textContent = `${number(shown)} of ${number(rows.length)} entries`;
    }
  });
  const initTableCount = () => {
    const count = document.querySelector("[data-table-count]");
    const table = document.querySelector("[data-filter-table]");
    if (count && table) {
      const rows = table.querySelectorAll("tbody tr").length;
      count.textContent = `${number(rows)} entries`;
    }
  };

  /* ---------------------------------------------------------------- htmx */
  let openDetails = [];
  let carouselScroll = [];
  let scrollBefore = 0;
  let navigating = false;
  const fromNav = (event) => !!(event.detail && event.detail.elt && event.detail.elt.closest && event.detail.elt.closest(".side nav"));

  // Sidebar state follows the URL; runs inside the view transition so the highlight slides.
  const markNav = () => {
    const path = window.location.pathname;
    document.querySelectorAll(".side nav a").forEach((link) => {
      const href = link.getAttribute("href");
      const current = path === href || (href !== "/" && path.startsWith(`${href}/`));
      if (current) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    });
  };

  document.addEventListener("htmx:beforeRequest", (event) => {
    navigating = fromNav(event);
    scrollBefore = navigating ? 0 : window.scrollY;
    hideTip();
  });
  document.addEventListener("htmx:beforeSwap", () => {
    openDetails = navigating ? [] : [...document.querySelectorAll("#live details[open]")].map((item) => item.id).filter(Boolean);
    carouselScroll = navigating ? [] : [...document.querySelectorAll("[data-carousel-track]")].map((track) => [track.id, track.scrollLeft]);
  });
  document.addEventListener("htmx:afterSwap", () => {
    if (navigating) {
      markNav();
      const live = document.getElementById("live");
      if (live) {
        if (!document.startViewTransition && !reduceMotion()) live.classList.add("page-enter");
        live.focus({ preventScroll: true });
      }
      return;
    }
    if (!scrollBefore) return;
    // restore instantly; the smooth scroll behaviour is for links, not refreshes
    const root = document.documentElement;
    const previous = root.style.scrollBehavior;
    root.style.scrollBehavior = "auto";
    window.scrollTo(0, scrollBefore);
    root.style.scrollBehavior = previous;
  });
  document.addEventListener("htmx:afterSettle", () => {
    openDetails.forEach((id) => {
      const detail = document.getElementById(id);
      if (detail) detail.open = true;
    });
    carouselScroll.forEach(([id, left]) => {
      const track = id && document.getElementById(id);
      if (track) track.scrollLeft = left;
    });
    navigating = false;
    initCarousels();
    initFilters();
    initTableCount();
  });
  // back and forward restore a cached page; keep the sidebar in step
  document.addEventListener("htmx:historyRestore", markNav);
  window.addEventListener("popstate", () => window.setTimeout(markNav, 0));

  /* ---------------------------------------------------------------- start */
  const start = () => {
    initCarousels();
    initFilters();
    initTableCount();
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
