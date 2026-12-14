(function () {
  document.querySelectorAll('[data-otp-resend]').forEach(function (button) {
    var label = button.querySelector('[data-resend-label]');
    var readyLabel = button.dataset.readyLabel || (label && label.textContent.trim());
    var identifierInput = button.form && button.form.querySelector('[name="identifier"]');
    var initialIdentifier = (button.dataset.resendIdentifier || '').trim().toLowerCase();
    var seconds = Number(button.dataset.resendSeconds || 0);
    var availableAt = Date.now() + seconds * 1000;

    if (!label) return;

    function setReady() {
      button.disabled = false;
      label.textContent = readyLabel;
    }

    function updateCountdown() {
      if (
        identifierInput
        && identifierInput.value.trim().toLowerCase() !== initialIdentifier
      ) {
        setReady();
        return;
      }

      var remaining = Math.max(0, Math.ceil((availableAt - Date.now()) / 1000));
      if (!remaining) {
        setReady();
        return;
      }

      button.disabled = true;
      label.textContent = 'Повторная отправка через ' + remaining + ' с';
      window.setTimeout(updateCountdown, Math.min(1000, remaining * 1000));
    }

    if (identifierInput) {
      identifierInput.addEventListener('input', updateCountdown);
    }

    updateCountdown();
  });
})();
