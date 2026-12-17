(() => {
  const menus = [];
  const setup = (toggleSelector, panelId) => {
    const toggle = document.querySelector(toggleSelector);
    const panel = document.getElementById(panelId);
    if (!toggle || !panel) {
      return;
    }
    const close = () => {
      panel.hidden = true;
      toggle.setAttribute("aria-expanded", "false");
    };
    toggle.addEventListener("click", () => {
      const open = panel.hidden;
      panel.hidden = !open;
      toggle.setAttribute("aria-expanded", String(open));
    });
    panel.querySelectorAll("a").forEach((link) => {
      link.addEventListener("click", close);
    });
    menus.push({ toggle, panel, close });
  };
  setup("[data-pay-toggle]", "pay-banks");
  setup("[data-receipts-toggle]", "receipts-menu");
  document.addEventListener("click", (event) => {
    menus.forEach(({ toggle, panel, close }) => {
      if (!panel.hidden && !panel.contains(event.target) && !toggle.contains(event.target)) {
        close();
      }
    });
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      menus.forEach(({ close }) => close());
    }
  });
})();
