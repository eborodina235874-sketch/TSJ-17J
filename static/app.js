(() => {
  "use strict";

  const MAX_PURPOSE = 80;
  const APARTMENT_PATTERN = /^\d{1,4}[а-яёa-z]?$/i;
  const METER_VALUE_PATTERN = /^\d{1,6}(?:[.,]\d{1,3})?$/;
  const SPECIALISTS = new Set([
    "слесарь",
    "электрик",
    "бухгалтер",
    "паспортист",
    "председатель ТСЖ",
  ]);
  const METERS = new Set(["cold_water", "hot_water", "electricity"]);

  const isFilePage = window.location.protocol === "file:";
  const fileWarning = document.querySelector("#file-warning");

  const requestForm = document.querySelector("#request-form");
  const requestApartment = document.querySelector("#request-apartment");
  const requestSpecialist = document.querySelector("#request-specialist");
  const requestPurpose = document.querySelector("#request-purpose");
  const requestSubmit = document.querySelector("#request-submit");
  const requestStatus = document.querySelector("#request-status");
  const requestCounter = document.querySelector("#request-counter");
  const requestSuccess = document.querySelector("#request-success");
  const requestSuccessNumber = document.querySelector("#request-success-number");
  const requestSuccessText = document.querySelector("#request-success-text");
  const requestAgain = document.querySelector("#request-again");

  const meterForm = document.querySelector("#meter-form");
  const meterApartment = document.querySelector("#meter-apartment");
  const meterMeter = document.querySelector("#meter-meter");
  const meterValue = document.querySelector("#meter-value");
  const meterSubmit = document.querySelector("#meter-submit");
  const meterStatus = document.querySelector("#meter-status");
  const meterSuccess = document.querySelector("#meter-success");
  const meterSuccessValue = document.querySelector("#meter-success-value");
  const meterSuccessText = document.querySelector("#meter-success-text");
  const meterAgain = document.querySelector("#meter-again");

  const valueFormatter = new Intl.NumberFormat("ru-RU", {
    maximumFractionDigits: 3,
  });

  let lastMeterApartment = "";

  const unicodeLength = (value) => Array.from(value).length;

  function normalizeApartment(value) {
    return value.replace(/\s+/g, "").trim().toLowerCase();
  }

  function normalizeMeterValue(value) {
    return value.trim().replace(",", ".");
  }

  function capitalize(value) {
    return value ? value.charAt(0).toUpperCase() + value.slice(1) : "";
  }

  function setError(input, errorElement, wrapper, message) {
    wrapper.classList.toggle("is-invalid", Boolean(message));
    input.setAttribute("aria-invalid", message ? "true" : "false");
    errorElement.textContent = message || "";
    errorElement.hidden = !message;
  }

  function hideStatus(element) {
    element.hidden = true;
    element.textContent = "";
    element.className = "form-status";
  }

  function showStatus(element, message, kind) {
    element.textContent = message;
    element.className = `form-status is-${kind}`;
    element.hidden = false;
  }

  function setBusy(button, busy, label) {
    button.disabled = busy;
    button.setAttribute("aria-busy", busy ? "true" : "false");
    button.querySelector(".button-label").textContent = label;
  }

  async function postJson(url, payload) {
    const response = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify(payload),
    });

    let data = {};
    try {
      data = await response.json();
    } catch {
      data = {};
    }
    return { response, data };
  }

  function offlineMessage() {
    return isFilePage
      ? "Страница открыта как файл. Запустите start.bat и откройте http://127.0.0.1:8000."
      : "Сервер не отвечает. Запустите start.bat и попробуйте снова.";
  }

  function applyFieldErrors(errors, map) {
    let firstInvalid = null;
    for (const [name, controls] of Object.entries(map)) {
      const message = errors[name];
      if (!message) {
        continue;
      }
      setError(controls.input, controls.error, controls.wrapper, message);
      firstInvalid = firstInvalid || controls.input;
    }
    return firstInvalid;
  }
  /* -- Заявка ------------------------------------------------- */

  if (requestForm) {
    const requestFields = {
    apartment: {
      input: requestApartment,
      error: document.querySelector("#request-apartment-error"),
      wrapper: document.querySelector("#request-apartment-field"),
    },
    specialist: {
      input: requestSpecialist,
      error: document.querySelector("#request-specialist-error"),
      wrapper: document.querySelector("#request-specialist-field"),
    },
    purpose: {
      input: requestPurpose,
      error: document.querySelector("#request-purpose-error"),
      wrapper: document.querySelector("#request-purpose-field"),
    },
  };

  function clearRequestErrors() {
    for (const controls of Object.values(requestFields)) {
      setError(controls.input, controls.error, controls.wrapper, "");
    }
  }

  function validateRequestForm() {
    clearRequestErrors();
    let firstInvalid = null;

    const apartment = normalizeApartment(requestApartment.value);
    if (!apartment) {
      setError(
        requestApartment,
        requestFields.apartment.error,
        requestFields.apartment.wrapper,
        "Укажите номер квартиры.",
      );
      firstInvalid = requestApartment;
    } else if (!APARTMENT_PATTERN.test(apartment)) {
      setError(
        requestApartment,
        requestFields.apartment.error,
        requestFields.apartment.wrapper,
        "До 4 цифр, можно с буквой: например, 12а.",
      );
      firstInvalid = requestApartment;
    }

    const specialist = requestSpecialist.value.trim();
    if (!specialist || !SPECIALISTS.has(specialist)) {
      setError(
        requestSpecialist,
        requestFields.specialist.error,
        requestFields.specialist.wrapper,
        "Выберите специалиста из списка.",
      );
      firstInvalid = firstInvalid || requestSpecialist;
    }

    const purpose = requestPurpose.value.trim();
    const purposeLength = unicodeLength(purpose);
    if (!purpose) {
      setError(
        requestPurpose,
        requestFields.purpose.error,
        requestFields.purpose.wrapper,
        "Опишите, что нужно сделать.",
      );
      firstInvalid = firstInvalid || requestPurpose;
    } else if (purposeLength > MAX_PURPOSE) {
      setError(
        requestPurpose,
        requestFields.purpose.error,
        requestFields.purpose.wrapper,
        `Сократите текст до ${MAX_PURPOSE} символов (сейчас ${purposeLength}).`,
      );
      firstInvalid = firstInvalid || requestPurpose;
    }

    if (firstInvalid) {
      firstInvalid.focus();
      return null;
    }

    return { apartment, specialist, purpose };
  }

  function updatePurposeCounter() {
    const length = unicodeLength(requestPurpose.value);
    requestCounter.textContent = `${length} / ${MAX_PURPOSE}`;
    requestCounter.classList.toggle(
      "is-near",
      length >= MAX_PURPOSE - 15 && length < MAX_PURPOSE,
    );
    requestCounter.classList.toggle("is-limit", length >= MAX_PURPOSE);
  }

  requestPurpose.addEventListener("input", () => {
    updatePurposeCounter();
    if (requestPurpose.value.trim()) {
      setError(
        requestPurpose,
        requestFields.purpose.error,
        requestFields.purpose.wrapper,
        "",
      );
    }
    hideStatus(requestStatus);
  });

  requestApartment.addEventListener("input", () => {
    setError(
      requestApartment,
      requestFields.apartment.error,
      requestFields.apartment.wrapper,
      "",
    );
    hideStatus(requestStatus);
  });

  requestSpecialist.addEventListener("change", () => {
    setError(
      requestSpecialist,
      requestFields.specialist.error,
      requestFields.specialist.wrapper,
      "",
    );
    hideStatus(requestStatus);
  });

  requestForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    hideStatus(requestStatus);

    const values = validateRequestForm();
    if (!values) {
      return;
    }

    setBusy(requestSubmit, true, "Отправляем…");

    try {
      const { response, data } = await postJson("/api/requests", values);

      if (!response.ok) {
        if (data.errors) {
          applyFieldErrors(data.errors, requestFields)?.focus();
        }
        showStatus(
          requestStatus,
          data.message || "Не удалось отправить заявку. Попробуйте ещё раз.",
          "error",
        );
        return;
      }

      if (!data.request || !data.request.number) {
        throw new Error("Сервер не вернул номер заявки");
      }

      requestForm.hidden = true;
      requestSuccess.hidden = false;
      requestSuccessNumber.textContent = data.request.number;
      requestSuccessText.textContent =
        `Заявка передана специалисту «${capitalize(data.request.specialist)}». ` +
        "С вами свяжутся в рабочее время по номеру квартиры.";
      requestSuccess.focus({ preventScroll: true });
    } catch {
      showStatus(requestStatus, offlineMessage(), "error");
    } finally {
      setBusy(requestSubmit, false, "Отправить заявку");
    }
  });

  requestAgain.addEventListener("click", () => {
    requestForm.reset();
    updatePurposeCounter();
    clearRequestErrors();
    hideStatus(requestStatus);
    requestSuccess.hidden = true;
    requestForm.hidden = false;
    requestApartment.focus();
  });

    updatePurposeCounter();
  }

  /* -- Показания ---------------------------------------------- */

  if (meterForm) {
    const meterFields = {
    apartment: {
      input: meterApartment,
      error: document.querySelector("#meter-apartment-error"),
      wrapper: document.querySelector("#meter-apartment-field"),
    },
    meter: {
      input: meterMeter,
      error: document.querySelector("#meter-meter-error"),
      wrapper: document.querySelector("#meter-meter-field"),
    },
    value: {
      input: meterValue,
      error: document.querySelector("#meter-value-error"),
      wrapper: document.querySelector("#meter-value-field"),
    },
  };

  function clearMeterErrors() {
    for (const controls of Object.values(meterFields)) {
      setError(controls.input, controls.error, controls.wrapper, "");
    }
  }

  function validateMeterForm() {
    clearMeterErrors();
    let firstInvalid = null;

    const apartment = normalizeApartment(meterApartment.value);
    if (!apartment) {
      setError(
        meterApartment,
        meterFields.apartment.error,
        meterFields.apartment.wrapper,
        "Укажите номер квартиры.",
      );
      firstInvalid = meterApartment;
    } else if (!APARTMENT_PATTERN.test(apartment)) {
      setError(
        meterApartment,
        meterFields.apartment.error,
        meterFields.apartment.wrapper,
        "До 4 цифр, можно с буквой: например, 12а.",
      );
      firstInvalid = meterApartment;
    }

    const meter = meterMeter.value.trim();
    if (!meter || !METERS.has(meter)) {
      setError(
        meterMeter,
        meterFields.meter.error,
        meterFields.meter.wrapper,
        "Выберите счётчик из списка.",
      );
      firstInvalid = firstInvalid || meterMeter;
    }

    const rawValue = normalizeMeterValue(meterValue.value);
    if (!rawValue) {
      setError(
        meterValue,
        meterFields.value.error,
        meterFields.value.wrapper,
        "Введите текущее показание.",
      );
      firstInvalid = firstInvalid || meterValue;
    } else if (!METER_VALUE_PATTERN.test(rawValue)) {
      setError(
        meterValue,
        meterFields.value.error,
        meterFields.value.wrapper,
        "До 6 цифр до запятой и до 3 после: например, 123,456.",
      );
      firstInvalid = firstInvalid || meterValue;
    }

    if (firstInvalid) {
      firstInvalid.focus();
      return null;
    }

    return { apartment, meter, value: rawValue.replace(",", ".") };
  }

  for (const controls of Object.values(meterFields)) {
    controls.input.addEventListener("input", () => {
      setError(controls.input, controls.error, controls.wrapper, "");
      hideStatus(meterStatus);
    });
  }

  meterMeter.addEventListener("change", () => {
    setError(
      meterMeter,
      meterFields.meter.error,
      meterFields.meter.wrapper,
      "",
    );
    hideStatus(meterStatus);
  });

  meterForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    hideStatus(meterStatus);

    const values = validateMeterForm();
    if (!values) {
      return;
    }

    setBusy(meterSubmit, true, "Отправляем…");

    try {
      const { response, data } = await postJson("/api/meter-readings", values);

      if (!response.ok) {
        if (data.errors) {
          applyFieldErrors(data.errors, meterFields)?.focus();
        }
        showStatus(
          meterStatus,
          data.message || "Не удалось передать показания. Попробуйте ещё раз.",
          "error",
        );
        return;
      }

      const reading = data.reading;
      if (!reading) {
        throw new Error("Сервер не вернул показание");
      }

      meterForm.hidden = true;
      meterSuccess.hidden = false;
      lastMeterApartment = reading.apartment;
      const unit = reading.meter === "electricity" ? "кВт·ч" : "м³";
      meterSuccessValue.textContent =
        `${valueFormatter.format(reading.value)} ${unit}`;
      meterSuccessText.textContent =
        `${reading.meter_label}, квартира ${reading.apartment}. ` +
        (data.message || "");
      meterSuccess.focus({ preventScroll: true });
    } catch {
      showStatus(meterStatus, offlineMessage(), "error");
    } finally {
      setBusy(meterSubmit, false, "Передать показания");
    }
  });

  meterAgain.addEventListener("click", () => {
    meterForm.reset();
    clearMeterErrors();
    hideStatus(meterStatus);
    meterSuccess.hidden = true;
    meterForm.hidden = false;
    meterApartment.value = lastMeterApartment;
    meterApartment.focus();
  });
  }

  /* -- Показания жителей -------------------------------------- */

  const readingsForm = document.querySelector("#readings-form");
  if (readingsForm) {
    const apartmentInput = document.querySelector("#reading-apartment");
    const readingInputs = {
      electricity: document.querySelector("#reading-electricity"),
      cold_water: document.querySelector("#reading-cold-water"),
      hot_water: document.querySelector("#reading-hot-water"),
      gas: document.querySelector("#reading-gas"),
    };
    const readingLabels = {
      electricity: "Электроэнергия",
      cold_water: "Холодная вода",
      hot_water: "Горячая вода",
      gas: "Газ",
    };
    const readingSubmit = document.querySelector("#reading-submit");
    const readingStatus = document.querySelector("#reading-status");

    function clearReadingErrors() {
      apartmentInput.setAttribute("aria-invalid", "false");
      Object.values(readingInputs).forEach((input) => {
        input.setAttribute("aria-invalid", "false");
      });
    }

    function markReadingInvalid(input, message) {
      input.setAttribute("aria-invalid", "true");
      input.focus();
      showStatus(readingStatus, message, "error");
    }

    readingsForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      hideStatus(readingStatus);
      clearReadingErrors();

      const apartment = normalizeApartment(apartmentInput.value);
      if (!apartment) {
        markReadingInvalid(apartmentInput, "Укажите номер квартиры.");
        return;
      }
      if (!APARTMENT_PATTERN.test(apartment)) {
        markReadingInvalid(
          apartmentInput,
          "Номер квартиры: до 4 цифр, можно с буквой. Например, 12а.",
        );
        return;
      }

      const payload = { apartment };
      let filled = 0;
      for (const [name, input] of Object.entries(readingInputs)) {
        const raw = input.value.trim();
        if (!raw) continue;
        if (!METER_VALUE_PATTERN.test(raw)) {
          markReadingInvalid(
            input,
            `${readingLabels[name]}: до 6 цифр до запятой и до 3 после.`,
          );
          return;
        }
        payload[name] = raw.replace(",", ".");
        filled += 1;
      }
      if (filled === 0) {
        markReadingInvalid(
          apartmentInput,
          "Заполните хотя бы один счётчик.",
        );
        return;
      }

      setBusy(readingSubmit, true, "Сохраняем…");
      try {
        const { response, data } = await postJson(
          "/api/meter-submissions",
          payload,
        );
        if (!response.ok) {
          const firstError = data.errors
            ? Object.values(data.errors)[0]
            : null;
          showStatus(
            readingStatus,
            firstError || data.message || "Не удалось сохранить показания.",
            "error",
          );
          return;
        }
        showStatus(
          readingStatus,
          data.message || "Показания сохранены.",
          "success",
        );
      } catch {
        showStatus(readingStatus, offlineMessage(), "error");
      } finally {
        setBusy(readingSubmit, false, "Передать");
      }
    });
  }

  /* -- Быстрые действия и старт ------------------------------- */

  document.querySelectorAll("[data-specialist]").forEach((button) => {
    button.addEventListener("click", () => {
      requestSpecialist.value = button.dataset.specialist;
      requestSpecialist.dispatchEvent(new Event("change"));
      document
        .querySelector("#zayavka")
        .scrollIntoView({ behavior: "smooth", block: "start" });
    });
  });

  const announcementsSection = document.querySelector("#obyavleniya");
  const noticeGrid = document.querySelector("#notice-grid");

  function renderAnnouncement(item) {
    const article = document.createElement("article");
    article.className = "notice";
    const text = document.createElement("p");
    text.className = "notice-text";
    text.textContent = item.body || "";
    article.append(text);
    return article;
  }

  async function loadAnnouncements() {
    if (!announcementsSection || !noticeGrid) return;
    try {
      const response = await fetch("/api/announcements", {
        headers: { Accept: "application/json" },
      });
      if (!response.ok) return;
      const data = await response.json();
      const items = Array.isArray(data.announcements) ? data.announcements : [];
      if (items.length === 0) {
        noticeGrid.replaceChildren();
        announcementsSection.hidden = true;
        announcementsSection.classList.remove("is-visible");
        return;
      }
      noticeGrid.replaceChildren(...items.map(renderAnnouncement));
      announcementsSection.hidden = false;
      announcementsSection.classList.add("is-visible");
    } catch {
      /* Если объявления не загрузились, блок остаётся скрытым. */
    }
  }

  const contactsList = document.querySelector(".contacts-list");

  function renderContact(item) {
    const entry = document.createElement("div");
    entry.className = "contact-entry";

    const term = document.createElement("dt");
    const role = document.createElement("span");
    role.className = "contact-entry-role";
    role.textContent = item.role || "";
    term.append(role);
    if (item.name) {
      const name = document.createElement("span");
      name.className = "contact-entry-name";
      name.textContent = item.name;
      term.append(name);
    }

    const details = document.createElement("dd");
    for (const phone of item.phones || []) {
      if (!phone.tel) continue;
      const link = document.createElement("a");
      link.className = "contact-entry-phone";
      link.href = "tel:" + phone.tel;
      link.textContent = phone.phone || phone.tel;
      const callLabel = "Позвонить: " + (phone.phone || phone.tel);
      link.title = callLabel;
      link.setAttribute("aria-label", callLabel);
      details.append(link);
    }
    entry.append(term, details);
    return entry;
  }

  async function loadContacts() {
    if (!contactsList) return;
    try {
      const response = await fetch("/api/contacts", {
        headers: { Accept: "application/json" },
      });
      if (!response.ok) return;
      const data = await response.json();
      const items = Array.isArray(data.contacts) ? data.contacts : [];
      contactsList.replaceChildren(...items.map(renderContact));
    } catch {
      /* Если контакты не загрузились, остаётся исходный список. */
    }
  }

  loadContacts();
  window.setInterval(loadContacts, 60000);

  loadAnnouncements();
  window.setInterval(loadAnnouncements, 60000);

  if (isFilePage && fileWarning) {
    fileWarning.hidden = false;
  }
})();
