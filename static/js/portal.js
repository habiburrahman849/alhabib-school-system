(() => {
  "use strict";

  const dateNode = document.querySelector("[data-karachi-date]");
  const timeNode = document.querySelector("[data-karachi-time]");
  if (dateNode && timeNode) {
    const zone = "Asia/Karachi";
    const date = new Intl.DateTimeFormat("en-PK", { timeZone: zone, weekday: "long", day: "numeric", month: "long", year: "numeric" });
    const time = new Intl.DateTimeFormat("en-PK", { timeZone: zone, hour: "numeric", minute: "2-digit", second: "2-digit", hour12: true });
    const hour = new Intl.DateTimeFormat("en-GB", { timeZone: zone, hour: "2-digit", hourCycle: "h23" });
    const isoDate = new Intl.DateTimeFormat("en-CA", { timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit" });
    const greeting = document.querySelector("[data-karachi-greeting]");
    function updateClock() {
      const now = new Date();
      dateNode.textContent = date.format(now);
      const parts = Object.fromEntries(isoDate.formatToParts(now).map(part => [part.type, part.value]));
      dateNode.dateTime = parts.year + "-" + parts.month + "-" + parts.day;
      timeNode.textContent = time.format(now).toUpperCase();
      timeNode.dateTime = now.toISOString();
      if (greeting) {
        const h = Number(hour.format(now));
        const dayPart = h < 12 ? "morning" : h < 18 ? "afternoon" : "evening";
        greeting.textContent = "Good " + dayPart + ", " + greeting.dataset.title;
      }
    }
    updateClock();
    setInterval(updateClock, 1000);
  }

  const finance = document.querySelector("[data-amount-dashboard]");
  const toggle = finance?.querySelector("[data-amount-toggle]");
  if (finance && toggle) {
    const key = "alhabib.privacy." + finance.dataset.amountDashboard;
    function apply(hidden) {
      finance.toggleAttribute("data-amounts-hidden", hidden);
      toggle.setAttribute("aria-pressed", String(hidden));
      toggle.querySelector("span").textContent = hidden ? "Show amounts" : "Hide amounts";
      finance.querySelectorAll("[data-private-amount] > span, [data-private-graphic]").forEach(value => {
        value.setAttribute("aria-hidden", String(hidden || value.localName === "svg"));
      });
    }
    let hidden = false;
    try { hidden = localStorage.getItem(key) === "true"; } catch {}
    apply(hidden);
    toggle.hidden = false;
    toggle.addEventListener("click", () => {
      hidden = !finance.hasAttribute("data-amounts-hidden");
      apply(hidden);
      try { localStorage.setItem(key, String(hidden)); } catch {}
    });
  }

  const lan = document.querySelector("[data-lan-probe]");
  if (lan && window.portalMotion) {
    let pending;
    async function probe() {
      if (pending) return;
      pending = new AbortController();
      const timeout = setTimeout(() => pending?.abort(), 3500);
      window.portalMotion.setBadge(lan, "processing");
      try {
        const response = await fetch(lan.dataset.lanProbe, {
          method: "HEAD", credentials: "same-origin", cache: "no-store", signal: pending.signal,
        });
        window.portalMotion.setBadge(lan, response.ok ? "success" : "error");
      } catch {
        window.portalMotion.setBadge(lan, "error");
      } finally {
        clearTimeout(timeout);
        pending = null;
      }
    }
    probe();
    window.addEventListener("online", probe);
    window.addEventListener("offline", probe);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) probe(); });
  }

  const search = document.querySelector("[data-global-search]");
  if (!search) return;
  const input = search.querySelector("input");
  const dropdown = search.querySelector(".search-dropdown");
  const feedback = search.querySelector("[data-search-feedback]");
  const list = search.querySelector("[data-search-results]");
  const pages = [...document.querySelectorAll(".side-nav a[href]")].map(link => ({
    label: (link.querySelector(".nav-label")?.textContent || link.textContent).trim(),
    url: link.href,
    group: "Page",
  }));
  const sources = [
    [search.dataset.students, "Student"],
    [search.dataset.parents, "Parent / Guardian"],
    [search.dataset.staff, "Staff"],
  ].filter(([url]) => url);
  let request;
  let timer;

  function open() {
    dropdown.hidden = false;
    input.setAttribute("aria-expanded", "true");
  }

  function close() {
    clearTimeout(timer);
    request?.abort();
    dropdown.hidden = true;
    input.setAttribute("aria-expanded", "false");
  }

  function render(items, status = "") {
    feedback.textContent = status;
    list.replaceChildren();
    const seen = new Set();
    for (const item of items) {
      if (seen.has(item.url)) continue;
      seen.add(item.url);
      const li = document.createElement("li");
      const link = document.createElement("a");
      const label = document.createElement("strong");
      const group = document.createElement("small");
      link.href = item.url;
      label.textContent = item.label;
      group.textContent = item.group;
      link.append(label, group);
      li.append(link);
      list.append(li);
    }
  }

  function matchesPages(query) {
    const words = query.toLocaleLowerCase().split(/\s+/).filter(Boolean);
    return pages.filter(item => words.every(word => item.label.toLocaleLowerCase().includes(word))).slice(0, 5);
  }

  async function directoryResults(endpoint, group, query, signal) {
    const url = new URL(endpoint, location.href);
    url.searchParams.set("q", query);
    const response = await fetch(url, { credentials: "same-origin", signal, redirect: "error" });
    if (!response.ok) return [];
    const html = new DOMParser().parseFromString(await response.text(), "text/html");
    return [...html.querySelectorAll("a[data-quick-search-result]")].slice(0, 4).flatMap(node => {
      const link = new URL(node.getAttribute("href"), url);
      return link.origin === location.origin && node.dataset.quickSearchResult
        ? [{ label: node.dataset.quickSearchResult, url: link.href, group }] : [];
    });
  }

  function updateSearch() {
    const query = input.value.trim().slice(0, 150);
    clearTimeout(timer);
    request?.abort();
    open();
    const local = matchesPages(query);
    if (query.length < 2 || !sources.length) {
      render(local, local.length ? "" : "No matching pages.");
      return;
    }
    render(local, "Searching…");
    timer = setTimeout(async () => {
      const controller = new AbortController();
      request = controller;
      const results = await Promise.allSettled(
        sources.map(([url, name]) => directoryResults(url, name, query, controller.signal)),
      );
      if (controller.signal.aborted || request !== controller || dropdown.hidden) return;
      const found = results.flatMap(result => result.status === "fulfilled" ? result.value : []);
      render([...found, ...local], found.length || local.length ? "" : "No matching records or pages.");
    }, 230);
  }

  input.addEventListener("input", updateSearch);
  input.addEventListener("focus", updateSearch);
  search.addEventListener("focusout", () => queueMicrotask(() => {
    if (!search.contains(document.activeElement)) close();
  }));
  document.addEventListener("pointerdown", event => { if (!search.contains(event.target)) close(); });
  document.addEventListener("keydown", event => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      const mobile = document.querySelector('[data-workspace][data-mobile-open] [data-sidebar-toggle]');
      mobile?.click();
      input.focus();
      if (dropdown.hidden) updateSearch();
      return;
    }
    if (dropdown.hidden || !search.contains(event.target)) return;
    const links = [...list.querySelectorAll("a")];
    const selected = links.indexOf(document.activeElement);
    if (event.key === "Escape") {
      event.preventDefault();
      input.focus();
      close();
    } else if (event.key === "ArrowDown" && links.length) {
      event.preventDefault();
      links[Math.min(links.length - 1, selected + 1)].focus();
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      if (selected > 0) links[selected - 1].focus();
      else input.focus();
    } else if (event.key === "Enter" && event.target === input && links.length) {
      event.preventDefault();
      links[0].click();
    }
  });
})();
