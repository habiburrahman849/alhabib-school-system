(() => {
  "use strict";

  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  const badges = new WeakMap();
  const validationTimers = new WeakMap();
  const symbols = document.body.dataset.uiSymbols;
  const formKey = "alhabib.motion.form";
  const layoutKey = "alhabib.motion.layout";
  const navigationKey = "alhabib.motion.navigation";
  const bar = document.querySelector("[data-navigation-progress]");
  let barValue = 0;
  let currentJob = 0;
  let cancelCount = () => {};
  let barTimer;

  function remember(key, value) {
    try { sessionStorage.setItem(key, JSON.stringify(value)); } catch {}
  }

  function take(key) {
    try {
      const item = sessionStorage.getItem(key);
      sessionStorage.removeItem(key);
      return item ? JSON.parse(item) : null;
    } catch {
      return null;
    }
  }

  function animateCounter(target, render, { from = 0, duration = 430, done = () => {} } = {}) {
    if (reduced.matches || from === target) {
      render(target);
      done();
      return () => {};
    }
    const start = performance.now();
    let frame;
    function update(now) {
      const ratio = Math.min(1, (now - start) / duration);
      render(from + (target - from) * (1 - (1 - ratio) ** 3));
      if (ratio < 1) frame = requestAnimationFrame(update);
      else done();
    }
    render(from);
    frame = requestAnimationFrame(update);
    return () => cancelAnimationFrame(frame);
  }

  function icon(name) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    const use = document.createElementNS(svg.namespaceURI, "use");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("class", name === "spinner" ? "icon motion-spinner" : "icon");
    use.setAttribute("href", symbols + "#" + name);
    svg.append(use);
    return svg;
  }

  const feedback = {
    processing: ["spinner", "Processing…"],
    success: ["success", "Completed"],
    error: ["error", "Check details"],
  };

  function setBadge(node, state, label) {
    if (!node || !["idle", "processing", "success", "error"].includes(state)) return;
    let parts = badges.get(node);
    if (!parts) {
      const idle = document.createElement("span");
      idle.className = "motion-idle";
      idle.append(...node.childNodes);
      const result = document.createElement("span");
      result.className = "motion-feedback";
      result.hidden = true;
      node.append(idle, result);
      parts = { idle, result, animation: null };
      badges.set(node, parts);
      node.setAttribute("aria-live", "polite");
    }
    parts.animation?.cancel();
    const old = getComputedStyle(node);
    const first = { width: node.getBoundingClientRect().width, background: old.backgroundColor, color: old.color };
    parts.idle.hidden = state !== "idle";
    parts.result.hidden = state === "idle";
    if (state !== "idle") {
      const [symbol, text] = feedback[state];
      parts.result.replaceChildren(icon(symbol), document.createTextNode(label || node.dataset[state + "Label"] || text));
    }
    node.dataset.motionState = state;
    node.setAttribute("aria-busy", String(state === "processing"));
    if (!reduced.matches && first.width && node.animate) {
      const next = getComputedStyle(node);
      const last = { width: node.getBoundingClientRect().width, background: next.backgroundColor, color: next.color };
      parts.animation = node.animate([
        { width: first.width + "px", backgroundColor: first.background, color: first.color },
        { width: last.width + "px", backgroundColor: last.background, color: last.color },
      ], { duration: 240, easing: "cubic-bezier(.2,.75,.2,1)" });
      const visible = state === "idle" ? parts.idle : parts.result;
      visible.animate([{ opacity: 0, transform: "translateY(3px)" }, { opacity: 1, transform: "translateY(0)" }],
        { duration: 180, easing: "ease-out" });
    }
  }

  function updateBar(value) {
    barValue = value;
    bar.querySelector("[data-navigation-fill]").style.transform = "scaleX(" + value / 100 + ")";
    bar.querySelector("[data-navigation-percent]").textContent = Math.round(value) + "%";
  }

  function startLoading() {
    if (!bar) return 0;
    const job = ++currentJob;
    clearTimeout(barTimer);
    cancelCount();
    bar.hidden = false;
    cancelCount = animateCounter(86, updateBar, { duration: 900 });
    barTimer = setTimeout(() => finishLoading(job), 6500);
    return job;
  }

  function finishLoading(job = currentJob) {
    if (!bar || job !== currentJob) return;
    clearTimeout(barTimer);
    cancelCount();
    cancelCount = animateCounter(100, updateBar, {
      from: barValue, duration: 170,
      done: () => { barTimer = setTimeout(() => { bar.hidden = true; }, 160); },
    });
  }

  function box(node) {
    if (!node) return null;
    const { left, top, width, height } = node.getBoundingClientRect();
    return width && height ? { left, top, width, height } : null;
  }

  function activeLayout(scope) {
    return scope.querySelector('[aria-current="page"][data-layout-id]');
  }

  function animateLayout(scope, first, next = activeLayout(scope)) {
    const last = box(next);
    if (!first || !last || reduced.matches || !next.animate || first.id !== next.dataset.layoutId) return;
    const deltaX = first.left - last.left;
    const deltaY = first.top - last.top;
    if (Math.abs(deltaX) + Math.abs(deltaY) + Math.abs(first.width - last.width) < 3) return;
    const pill = document.createElement("span");
    pill.className = "layout-glide";
    pill.setAttribute("aria-hidden", "true");
    Object.assign(pill.style, {
      left: last.left + "px", top: last.top + "px", width: last.width + "px", height: last.height + "px",
    });
    document.body.append(pill);
    const animation = pill.animate([
      { transform: "translate(" + deltaX + "px," + deltaY + "px) scale(" + first.width / last.width + "," + first.height / last.height + ")" },
      { transform: "none" },
    ], { duration: 310, easing: "cubic-bezier(.2,.8,.2,1)" });
    animation.finished.then(() => pill.remove(), () => pill.remove());
  }

  function animateProgress() {
    document.querySelectorAll("[data-progress-target]").forEach((meter) => {
      const progress = meter.querySelector("progress");
      const label = meter.querySelector("[data-progress-percent]");
      const target = Number(meter.dataset.progressTarget);
      if (!progress || !label || !Number.isFinite(target)) return;
      animateCounter(target, (value) => {
        progress.value = value;
        label.textContent = Math.round(value) + "% complete";
      });
    });
    document.querySelectorAll("[data-ring-target]").forEach((ring) => {
      const circle = ring.querySelector("[data-ring-value]");
      const percent = ring.querySelector("[data-ring-percent]");
      const target = Number(ring.dataset.ringTarget);
      if (!circle || !percent || !Number.isFinite(target)) return;
      animateCounter(target, (value) => {
        circle.setAttribute("stroke-dasharray", value + " 100");
        percent.textContent = Math.round(value) + "%";
      }, { duration: 540 });
    });
  }

  function formButton(form, submitter) {
    return submitter?.matches("[data-multi-state-badge]") ? submitter : !submitter
      ? form.querySelector("button[data-multi-state-badge]:not(:disabled)") : null;
  }

  function showValidationError(button) {
    clearTimeout(validationTimers.get(button));
    setBadge(button, "error");
    validationTimers.set(button, setTimeout(() => {
      if (button.dataset.motionState === "error") setBadge(button, "idle");
    }, 1450));
  }

  document.addEventListener("invalid", (event) => {
    const button = event.target.form && formButton(event.target.form, null);
    if (button) showValidationError(button);
  }, true);

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement) || form.target) return;
    queueMicrotask(() => {
      const button = formButton(form, event.submitter);
      if (event.defaultPrevented) {
        if (button && form.querySelector('[aria-invalid="true"], [data-field-error]')) {
          showValidationError(button);
        }
        return;
      }
      if (new URL(form.action, location.href).origin !== location.origin) return;
      if (button) {
        setBadge(button, "processing");
        remember(formKey, { badge: button.dataset.multiStateBadge, path: location.pathname, time: Date.now() });
      }
      remember(navigationKey, { time: Date.now() });
      startLoading();
    });
  });

  document.addEventListener("click", (event) => {
    if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const anchor = event.target.closest?.("a[href]");
    if (!anchor || anchor.target || anchor.download || !bar) return;
    const url = new URL(anchor.href, location.href);
    if (url.origin !== location.origin || (url.pathname === location.pathname && url.search === location.search)) return;
    if (/\/permission\/|\/certificate\/|\/admission-documents\/|\/export\/|\/staff\/\d+\/documents\//.test(url.pathname)) return;
    queueMicrotask(() => {
      if (event.defaultPrevented) return;
      const scope = anchor.closest("[data-layout-group]");
      const prior = scope && activeLayout(scope);
      const first = box(prior);
      if (first && anchor.dataset.layoutId) {
        first.id = prior.dataset.layoutId;
        remember(layoutKey, { group: scope.dataset.layoutGroup, first, path: url.pathname, search: url.search, time: Date.now() });
        animateLayout(scope, first, anchor);
      }
      remember(navigationKey, { time: Date.now() });
      startLoading();
    });
  });

  document.querySelectorAll('form[method="post"] :is(.form-actions, .auth-card) button[type="submit"]').forEach((button) => {
    if (!button.hasAttribute("data-multi-state-badge") && button.matches(".button-primary, .exam-green, .doc-green, .finance-green")) {
      button.dataset.multiStateBadge = "submit-" + button.textContent.trim().replace(/\s+/g, "-").toLowerCase();
    }
  });

  if (bar) {
    const layout = take(layoutKey);
    if (layout && layout.path === location.pathname && layout.search === location.search && Date.now() - layout.time < 10000) {
      const scope = [...document.querySelectorAll("[data-layout-group]")].find(node => node.dataset.layoutGroup === layout.group);
      if (scope) animateLayout(scope, layout.first);
    }
    const previous = take(navigationKey);
    if (previous && Date.now() - previous.time < 10000) {
      bar.hidden = false;
      updateBar(86);
      finishLoading();
    }
    const form = take(formKey);
    if (form && Date.now() - form.time < 10000) {
      const main = document.getElementById("main-content");
      const failed = Boolean(main?.querySelector(".notice.error, .errorlist, [aria-invalid='true']"));
      const matched = [...document.querySelectorAll("button[data-multi-state-badge]")].find(node => node.dataset.multiStateBadge === form.badge);
      if (matched) {
        setBadge(matched, failed ? "error" : "success");
        setTimeout(() => setBadge(matched, "idle"), 1400);
      } else if (main && !main.querySelector(".notice")) {
        const result = document.createElement("span");
        result.className = "motion-outcome";
        result.setAttribute("role", "status");
        document.body.append(result);
        setBadge(result, failed ? "error" : "success");
        setTimeout(() => result.remove(), 1500);
      }
    }
  }
  window.addEventListener("pageshow", (event) => {
    if (event.persisted && bar) {
      bar.hidden = true;
      badgesForRestore();
    }
  });
  function badgesForRestore() {
    document.querySelectorAll('button[data-motion-state="processing"]').forEach((button) => setBadge(button, "idle"));
  }
  animateProgress();
  window.portalMotion = { setBadge, animateLayout, animateCounter, startLoading, finishLoading };
})();
