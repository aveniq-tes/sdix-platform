(() => {
  "use strict";

  document.querySelectorAll("[data-password-toggle]").forEach((toggle) => {
    toggle.addEventListener("click", () => {
      const field = toggle.parentElement.querySelector('input[type="password"], input[type="text"]');
      if (!field) return;

      const isVisible = field.type === "password";
      field.type = isVisible ? "text" : "password";
      toggle.setAttribute("aria-pressed", String(isVisible));
      toggle.setAttribute("aria-label", isVisible ? "Hide password" : "Show password");
      toggle.textContent = isVisible ? "Hide" : "Show";
    });
  });

  document
    .querySelectorAll("[data-auth-form], #login-form, [data-loading-form]")
    .forEach((form) => {
      form.addEventListener("submit", () => {
        if (!form.checkValidity()) return;

        const submit = form.querySelector(
          'button[type="submit"], input[type="submit"], button:not([type])'
        );
        if (!submit) return;

        submit.disabled = true;
        submit.setAttribute("aria-busy", "true");
        submit.classList.add("is-loading");

        if (submit instanceof HTMLInputElement) {
          submit.dataset.originalValue = submit.value;
          submit.value = submit.dataset.loadingLabel || "Signing in…";
          return;
        }

        const label = submit.querySelector("[data-submit-label]");
        if (label) {
          label.textContent = submit.dataset.loadingLabel || "Signing in…";
        }

        let spinner = submit.querySelector(".button-spinner");
        if (!spinner) {
          spinner = document.createElement("span");
          spinner.className = "button-spinner";
          spinner.setAttribute("aria-hidden", "true");
          submit.append(spinner);
        }
        spinner.hidden = false;
      });
    });
})();