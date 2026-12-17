(() => {
  const viewer = document.querySelector("[data-pdf-viewer]");
  if (!viewer) return;

  const url = viewer.dataset.pdfUrl || "";
  const fallback = document.createElement("a");
  fallback.className = "receipt-pdf-fallback";
  fallback.href = url;
  fallback.target = "_blank";
  fallback.rel = "noopener";
  fallback.textContent = "Открыть квитанцию в отдельном окне";

  function showError() {
    viewer.replaceChildren();
    const message = document.createElement("p");
    message.className = "receipt-pdf-error";
    message.textContent = "Не удалось показать квитанцию.";
    viewer.append(message, fallback);
  }

  if (!url || !window.pdfjsLib) {
    showError();
    return;
  }

  pdfjsLib.GlobalWorkerOptions.workerSrc = "/static/pdf.worker.min.js";
  let renderToken = 0;
  let resizeTimer = null;

  async function render() {
    const token = ++renderToken;
    viewer.replaceChildren();
    const loading = document.createElement("p");
    loading.className = "receipt-pdf-loading";
    loading.textContent = "Загрузка квитанции…";
    viewer.append(loading);

    try {
      const documentTask = pdfjsLib.getDocument({
        url,
        disableFontFace: true,
      });
      const pdf = await documentTask.promise;
      if (token !== renderToken) return;

      const width = Math.max(viewer.clientWidth, 280);
      for (let pageNumber = 1; pageNumber <= pdf.numPages; pageNumber += 1) {
        if (token !== renderToken) return;
        const page = await pdf.getPage(pageNumber);
        const baseViewport = page.getViewport({ scale: 1 });
        const scale = width / baseViewport.width;
        const viewport = page.getViewport({ scale });
        const ratio = window.devicePixelRatio || 1;
        const canvas = document.createElement("canvas");
        canvas.className = "receipt-pdf-page";
        canvas.width = Math.floor(viewport.width * ratio);
        canvas.height = Math.floor(viewport.height * ratio);
        canvas.style.width = `${viewport.width}px`;
        canvas.style.height = `${viewport.height}px`;
        viewer.append(canvas);
        await page.render({
          canvasContext: canvas.getContext("2d"),
          viewport,
          transform: ratio !== 1 ? [ratio, 0, 0, ratio, 0, 0] : null,
        }).promise;
      }
      if (token !== renderToken) return;
      loading.remove();
      viewer.append(fallback);
    } catch (error) {
      if (token !== renderToken) return;
      showError();
    }
  }

  render();
  window.addEventListener("resize", () => {
    window.clearTimeout(resizeTimer);
    resizeTimer = window.setTimeout(render, 250);
  });
})();
