(function () {
  "use strict";

  const link = document.querySelector("#download-readings");
  const status = document.querySelector("#download-status");
  if (!link || !status) return;

  function show(message, kind) {
    status.textContent = message;
    status.className = `form-status is-${kind}`;
    status.hidden = false;
  }

  link.addEventListener("click", async function (event) {
    event.preventDefault();
    status.hidden = true;
    link.setAttribute("aria-busy", "true");
    try {
      const response = await fetch(link.href, {
        credentials: "same-origin",
      });
      if (!response.ok) {
        show("Не удалось скачать файл.", "error");
        return;
      }
      const contentType = response.headers.get("Content-Type") || "";
      if (contentType.includes("text/html")) {
        show("Сессия истекла. Войдите заново.", "error");
        return;
      }
      const blob = await response.blob();
      const disposition = response.headers.get("Content-Disposition") || "";
      const match = /filename="([^"]+)"/.exec(disposition);
      const filename = match ? match[1] : "12.2026-prilozhenie.xlsx";
      const url = URL.createObjectURL(blob);
      const downloadLink = document.createElement("a");
      downloadLink.href = url;
      downloadLink.download = filename;
      document.body.append(downloadLink);
      downloadLink.click();
      downloadLink.remove();
      URL.revokeObjectURL(url);
      show("Файл скачан.", "success");
    } catch {
      show("Не удалось скачать файл.", "error");
    } finally {
      link.removeAttribute("aria-busy");
    }
  });
})();
