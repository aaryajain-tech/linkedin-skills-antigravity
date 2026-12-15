/* Manual Publishing Studio progressive-enhancement helpers (same-origin, CSP-safe). */
(function () {
  "use strict";

  function setCopyFeedback(el, ok, message) {
    if (!el) return;
    el.hidden = false;
    el.textContent = message;
    el.className = ok ? "flash flash-success" : "flash flash-error";
  }

  function fallbackExecCopy(textarea) {
    try {
      textarea.focus();
      textarea.select();
      if (typeof textarea.setSelectionRange === "function") {
        textarea.setSelectionRange(0, textarea.value.length);
      }
      return Boolean(document.execCommand && document.execCommand("copy"));
    } catch (_err) {
      return false;
    }
  }

  function attachCopyHandler() {
    var btn = document.getElementById("copy-approved-btn");
    var box = document.getElementById("approved-copy-text");
    var feedback = document.getElementById("copy-feedback");
    if (!btn || !box) return;

    btn.addEventListener("click", function () {
      // Never trim, rewrite, or alter the approved text.
      var exactText = box.value;
      if (!exactText) {
        setCopyFeedback(feedback, false, "No verified approved content is available to copy.");
        return;
      }

      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        navigator.clipboard.writeText(exactText).then(
          function () {
            setCopyFeedback(
              feedback,
              true,
              "Copied exact approved text (SHA-256 verified) to your clipboard. Paste and publish it manually on LinkedIn."
            );
          },
          function () {
            if (fallbackExecCopy(box)) {
              setCopyFeedback(
                feedback,
                true,
                "Copied exact approved text using browser fallback. Paste and publish it manually on LinkedIn."
              );
            } else {
              setCopyFeedback(
                feedback,
                false,
                "Clipboard access failed or was blocked by your browser. Select the text box above and press Ctrl+C / Cmd+C manually."
              );
            }
          }
        );
        return;
      }

      if (fallbackExecCopy(box)) {
        setCopyFeedback(
          feedback,
          true,
          "Copied exact approved text using browser fallback. Paste and publish it manually on LinkedIn."
        );
      } else {
        setCopyFeedback(
          feedback,
          false,
          "Clipboard API unavailable in this browser context. Select the text box above and press Ctrl+C / Cmd+C manually."
        );
      }
    });
  }

  function attachConfirmPrompts() {
    var forms = document.querySelectorAll("form[data-confirm-message]");
    forms.forEach(function (form) {
      form.addEventListener("submit", function (event) {
        var msg = form.getAttribute("data-confirm-message") || "Are you sure?";
        if (!window.confirm(msg)) {
          event.preventDefault();
        }
      });
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    attachCopyHandler();
    attachConfirmPrompts();
  });
})();
