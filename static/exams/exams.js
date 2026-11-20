const marksForm = document.querySelector("[data-marks-form]");
if (marksForm) {
  for (const row of marksForm.querySelectorAll("[data-mark-row]")) {
    const mark = row.querySelector("input[type=number]");
    const absent = row.querySelector("input[type=checkbox]");
    if (!mark || !absent) continue;
    const sync = () => { mark.disabled = absent.checked; };
    absent.addEventListener("change", sync);
    sync();
  }
  const invalid = marksForm.querySelector('[aria-invalid="true"]:not(:disabled)');
  if (invalid) {
    invalid.scrollIntoView({ block: "center" });
    invalid.focus({ preventScroll: true });
  }
}
