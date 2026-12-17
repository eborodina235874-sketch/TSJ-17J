(function () {
  "use strict";

  const accountInput = document.querySelector("#login");

  function isAdminAccount() {
    return (
      accountInput &&
      accountInput.value.trim().toLowerCase() === "admin"
    );
  }

  const phoneInputs = document.querySelectorAll("[data-phone-input]");

  phoneInputs.forEach(function (input) {
    function replaceLeadingEight() {
      if (isAdminAccount()) return;
      if (input.value.startsWith("8")) {
        input.value = "+7" + input.value.slice(1);
      }
    }

    input.addEventListener("input", replaceLeadingEight);
    input.addEventListener("blur", replaceLeadingEight);
  });

  const consent = document.querySelector("#receipts-consent");
  const emailField = document.querySelector("#receipts-email-field");
  const emailInput = document.querySelector("#receipts-email");

  if (!consent || !emailField || !emailInput) return;

  function updateEmailField() {
    const enabled = consent.checked;
    emailField.hidden = !enabled;
    emailInput.required = enabled;
    if (!enabled) emailInput.value = "";
  }

  consent.addEventListener("change", updateEmailField);
  updateEmailField();
})();
