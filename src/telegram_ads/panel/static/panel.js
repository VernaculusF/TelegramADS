(() => {
  const positionRowMenu = (details) => {
    const summary = details.querySelector(":scope > summary");
    const panel = details.querySelector(".row-menu-panel");
    if (!summary || !panel) return;

    const summaryRect = summary.getBoundingClientRect();
    const panelWidth = panel.offsetWidth || 240;
    const panelHeight = panel.offsetHeight || 180;
    const gap = 8;
    const margin = 12;
    const left = Math.min(
      window.innerWidth - panelWidth - margin,
      Math.max(margin, summaryRect.right - panelWidth),
    );
    let top = summaryRect.bottom + gap;
    if (top + panelHeight > window.innerHeight - margin) {
      top = Math.max(margin, summaryRect.top - panelHeight - gap);
    }
    panel.style.setProperty("--row-menu-left", `${left}px`);
    panel.style.setProperty("--row-menu-top", `${top}px`);
  };

  const bindRowMenus = () => {
    document.querySelectorAll(".row-menu").forEach((details) => {
      details.addEventListener("toggle", () => {
        if (!details.open) return;
        document.querySelectorAll(".row-menu[open]").forEach((other) => {
          if (other !== details) other.removeAttribute("open");
        });
        positionRowMenu(details);
      });
    });

    window.addEventListener("resize", () => {
      document.querySelectorAll(".row-menu[open]").forEach(positionRowMenu);
    });

    document.addEventListener("click", (event) => {
      document.querySelectorAll(".row-menu[open]").forEach((details) => {
        if (!details.contains(event.target)) {
          details.removeAttribute("open");
        }
      });
    });
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bindRowMenus);
  } else {
    bindRowMenus();
  }
})();
