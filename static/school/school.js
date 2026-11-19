const workspace = document.querySelector("[data-workspace]");

if (workspace) {
  const sidebarToggle = workspace.querySelector("[data-sidebar-toggle]");
  const mobileToggle = workspace.querySelector("[data-mobile-toggle]");
  const mobileLayout = window.matchMedia("(max-width: 860px)");
  const userMenu = workspace.querySelector(".user-menu");
  const mainCanvas = workspace.querySelector(".main-canvas");
  const storageKey = "alhabib.sidebar.collapsed";

  function setCollapsed(collapsed) {
    workspace.toggleAttribute("data-collapsed", collapsed);
    if (!mobileLayout.matches) {
      const label = collapsed ? "Expand navigation" : "Collapse navigation";
      sidebarToggle.setAttribute("aria-expanded", String(!collapsed));
      sidebarToggle.setAttribute("aria-label", label);
      sidebarToggle.title = label;
    }
    try {
      localStorage.setItem(storageKey, String(collapsed));
    } catch {
      // The sidebar works even when browser storage is unavailable.
    }
  }

  function setMobileOpen(open, restoreFocus = true) {
    workspace.toggleAttribute("data-mobile-open", open);
    mobileToggle.setAttribute("aria-expanded", String(open));
    mainCanvas.inert = open;
    if (open) {
      sidebarToggle.focus();
    } else if (restoreFocus) {
      mobileToggle.focus();
    }
  }

  function updateLayout() {
    setMobileOpen(false, false);
    if (mobileLayout.matches) {
      sidebarToggle.removeAttribute("aria-expanded");
      sidebarToggle.setAttribute("aria-label", "Close navigation");
      sidebarToggle.title = "Close navigation";
    } else {
      setCollapsed(workspace.hasAttribute("data-collapsed"));
    }
  }

  try {
    setCollapsed(localStorage.getItem(storageKey) === "true");
  } catch {
    setCollapsed(false);
  }
  updateLayout();

  sidebarToggle.addEventListener("click", () => {
    if (mobileLayout.matches) {
      setMobileOpen(false);
    } else {
      setCollapsed(!workspace.hasAttribute("data-collapsed"));
    }
  });
  mobileToggle.addEventListener("click", () => setMobileOpen(true));
  workspace.querySelector(".mobile-scrim").addEventListener("click", () => setMobileOpen(false));
  mobileLayout.addEventListener("change", updateLayout);

  workspace.querySelectorAll(".nav-group > summary").forEach((summary) => {
    summary.addEventListener("click", (event) => {
      if (!mobileLayout.matches && workspace.hasAttribute("data-collapsed")) {
        event.preventDefault();
        setCollapsed(false);
        summary.parentElement.open = true;
      }
    });
  });

  document.addEventListener("click", (event) => {
    if (userMenu.open && !userMenu.contains(event.target)) {
      userMenu.open = false;
    }
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && workspace.hasAttribute("data-mobile-open")) {
      setMobileOpen(false);
    } else if (event.key === "Escape" && userMenu.open) {
      userMenu.open = false;
      userMenu.querySelector("summary").focus();
    }
  });
}
