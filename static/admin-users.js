// База данных жителей: редактирование строки и удаление.
// Карандаш превращает ячейки строки в поля, галочка и дискета —
// сохранение, корзина — удаление с подтверждением.
(function () {
  "use strict";

  const table = document.querySelector(".residents-table");
  if (!table) return;

  const status = document.querySelector("#residents-status");

  function showStatus(text, kind) {
    if (!status) return;
    status.textContent = text;
    status.classList.toggle("is-error", kind === "error");
    status.classList.toggle("is-success", kind === "success");
    status.hidden = false;
  }

  function hideStatus() {
    if (status) status.hidden = true;
  }

  function residentId(row) {
    return row.dataset.id;
  }

  // -- Удаление ------------------------------------------------------

  function deleteResident(row) {
    const id = residentId(row);
    if (!window.confirm("Удалить этого жителя?")) return;

    const form = document.createElement("form");
    form.method = "post";
    form.action = "/admin/users/" + encodeURIComponent(id) + "/delete";
    document.body.appendChild(form);
    form.submit();
  }

  // -- Редактирование ------------------------------------------------

  function makeInput(value, name, options) {
    const input = document.createElement("input");
    input.name = name;
    input.className = "cell-input";
    if (options && options.type) input.type = options.type;
    if (options && options.inputmode) input.inputMode = options.inputmode;
    if (options && options.placeholder) input.placeholder = options.placeholder;
    input.value = value || "";
    return input;
  }

  function startEditing(row) {
    if (row.classList.contains("is-editing")) return;

    const cells = {
      login: row.querySelector(".cell-login"),
      phone: row.querySelector(".cell-phone"),
      email: row.querySelector(".cell-email"),
      consent: row.querySelector(".cell-consent"),
      actions: row.querySelector(".cell-actions"),
    };
    if (!cells.login || !cells.phone || !cells.actions) return;

    const saved = {
      login: cells.login.textContent.trim(),
      phone: cells.phone.textContent.trim(),
      email: cells.email.textContent.trim(),
      consent: cells.consent.textContent.trim() === "✓",
    };
    row._saved = saved;

    row.classList.add("is-editing");

    cells.login.replaceChildren(
      makeInput(saved.login, "login", { inputmode: "numeric", placeholder: "10 цифр" })
    );
    cells.phone.replaceChildren(
      makeInput(saved.phone, "phone", { type: "tel", inputmode: "tel", placeholder: "+7-908-000-00-00" })
    );
    cells.email.replaceChildren(
      makeInput(saved.email, "receipts_email", { type: "email", placeholder: "mail@example.ru" })
    );

    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.className = "cell-checkbox";
    checkbox.name = "receipts_consent";
    checkbox.checked = saved.consent;
    cells.consent.replaceChildren(checkbox);

    const saveButton = document.createElement("button");
    saveButton.type = "button";
    saveButton.className = "row-action row-save";
    saveButton.title = "Сохранить";
    saveButton.innerHTML =
      '<svg class="row-icon" viewBox="0 0 20 20" aria-hidden="true">' +
      '<path d="M5 3h10a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2zm0 6h10M5 6h10M7 12h6"/>' +
      "</svg>";
    saveButton.addEventListener("click", () => saveResident(row));

    const cancelButton = document.createElement("button");
    cancelButton.type = "button";
    cancelButton.className = "row-action row-cancel";
    cancelButton.title = "Отменить";
    cancelButton.innerHTML =
      '<svg class="row-icon" viewBox="0 0 20 20" aria-hidden="true">' +
      '<path d="M5 5l10 10M15 5L5 15"/>' +
      "</svg>";
    cancelButton.addEventListener("click", () => cancelEditing(row));

    const pencil = cells.actions.querySelector(".row-edit");
    const trash = cells.actions.querySelector(".row-delete");
    if (pencil) pencil.hidden = true;
    if (trash) trash.hidden = true;
    cells.actions.append(saveButton, cancelButton);

    const loginInput = cells.login.querySelector("input");
    if (loginInput) loginInput.focus();
  }

  function restoreRow(row, data) {
    const cells = {
      apartment: row.querySelector(".cell-apartment"),
      login: row.querySelector(".cell-login"),
      phone: row.querySelector(".cell-phone"),
      email: row.querySelector(".cell-email"),
      consent: row.querySelector(".cell-consent"),
      actions: row.querySelector(".cell-actions"),
    };
    if (data) {
      cells.apartment.textContent = data.apartment || "";
      cells.login.textContent = data.login || "";
      cells.phone.textContent = data.phone || "";
      cells.email.textContent = data.receipts_email || "—";
      cells.consent.textContent = data.receipts_consent ? "✓" : "—";
    } else if (row._saved) {
      cells.login.textContent = row._saved.login;
      cells.phone.textContent = row._saved.phone;
      cells.email.textContent = row._saved.email || "—";
      cells.consent.textContent = row._saved.consent ? "✓" : "—";
    }
    cells.actions.querySelector(".row-save")?.remove();
    cells.actions.querySelector(".row-cancel")?.remove();
    const pencil = cells.actions.querySelector(".row-edit");
    const trash = cells.actions.querySelector(".row-delete");
    if (pencil) pencil.hidden = false;
    if (trash) trash.hidden = false;
    row.classList.remove("is-editing");
    delete row._saved;
  }

  function cancelEditing(row) {
    restoreRow(row, null);
    hideStatus();
  }

  function collectValues(row) {
    const get = (name) => row.querySelector('input[name="' + name + '"]');
    return {
      login: get("login").value,
      phone: get("phone").value,
      receipts_email: get("receipts_email").value,
      receipts_consent: get("receipts_consent").checked ? "1" : "",
    };
  }

  async function saveResident(row) {
    const id = residentId(row);
    const values = collectValues(row);
    const buttons = row.querySelectorAll(".row-save, .row-cancel");
    buttons.forEach((b) => (b.disabled = true));
    try {
      const response = await fetch("/api/admin/users/" + encodeURIComponent(id), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(values),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        const detail =
          data.errors && (data.errors.login || data.errors.phone || data.errors.receipts_email);
        showStatus(detail || data.message || "Не удалось сохранить изменения.", "error");
        buttons.forEach((b) => (b.disabled = false));
        return;
      }
      restoreRow(row, data.resident);
      showStatus(data.message || "Изменения сохранены.", "success");
    } catch {
      showStatus("Сервер недоступен. Попробуйте ещё раз.", "error");
      buttons.forEach((b) => (b.disabled = false));
    }
  }

  // -- Делегирование кликов ------------------------------------------

  table.addEventListener("click", (event) => {
    const editButton = event.target.closest(".row-edit");
    const deleteButton = event.target.closest(".row-delete");
    if (editButton) {
      startEditing(editButton.closest(".resident-row"));
      return;
    }
    if (deleteButton) {
      deleteResident(deleteButton.closest(".resident-row"));
    }
  });
})();
