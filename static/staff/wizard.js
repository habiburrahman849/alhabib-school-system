const staffWizard = document.querySelector("[data-staff-wizard]");
if (staffWizard) {
  const fields = staffWizard.elements;
  for (const group of staffWizard.querySelectorAll("[data-staff-conditional]")) {
    const choice = fields[group.dataset.staffConditional];
    const sync = () => {
      const shown = choice.value === "yes";
      group.hidden = !shown;
      for (const field of group.querySelectorAll("input, textarea")) {
        field.disabled = !shown;
        if (field.closest("[data-required]")) field.required = shown;
      }
    };
    choice.addEventListener("change", sync);
    sync();
  }

  const cnic = fields.cnic;
  if (cnic) {
    cnic.inputMode = "numeric";
    cnic.addEventListener("input", () => {
      const start = cnic.selectionStart;
      const digitsBefore = cnic.value.slice(0, start).replace(/[^0-9]/g, "").length;
      const digits = cnic.value.replace(/[^0-9]/g, "").slice(0, 13);
      cnic.value = [digits.slice(0, 5), digits.slice(5, 12), digits.slice(12)].filter(Boolean).join("-");
      let position = digitsBefore + (digitsBefore > 5 ? 1 : 0) + (digitsBefore > 12 ? 1 : 0);
      cnic.setSelectionRange(position, position);
    });
  }

  const output = staffWizard.querySelector("[data-salary-total]");
  if (output) {
    const cents = (value) => {
      const match = /^([0-9]*)(?:\.([0-9]{0,2}))?$/.exec(value);
      if (!match) return null;
      return BigInt(match[1] || "0") * 100n + BigInt((match[2] || "").padEnd(2, "0"));
    };
    const update = () => {
      const basic = cents(fields.basic_salary.value);
      const allowances = cents(fields.allowances.value);
      if (basic === null || allowances === null || fields.basic_salary.validity.badInput || fields.allowances.validity.badInput) {
        output.value = "Enter valid amounts";
        return;
      }
      const total = basic + allowances;
      output.value = "PKR " + (total / 100n).toLocaleString("en-PK") + "." + String(total % 100n).padStart(2, "0");
    };
    fields.basic_salary.addEventListener("input", update);
    fields.allowances.addEventListener("input", update);
    update();
  }

  const invalid = staffWizard.querySelector('[aria-invalid="true"]:not(:disabled)');
  if (invalid) {
    invalid.closest(".field").scrollIntoView({ block: "center" });
    invalid.focus({ preventScroll: true });
  }
}
