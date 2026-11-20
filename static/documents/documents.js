const issueForm = document.querySelector("[data-document-issue]");
if (issueForm) {
  const type = issueForm.elements.document_type;
  const exam = issueForm.querySelector("[data-doc-exam]");
  const exit = issueForm.querySelector("[data-doc-exit]");
  const override = issueForm.querySelector("[data-doc-override]");
  const gated = JSON.parse(document.getElementById("dues-gated-document-types")?.textContent || "[]");
  const sync = () => {
    exam.hidden = !["MarkSheetDMC", "RollSlip"].includes(type.value);
    issueForm.elements.exam.disabled = exam.hidden;
    exit.hidden = type.value !== "Transfer";
    issueForm.elements.exit_entry.disabled = exit.hidden;
    if (override) {
      override.hidden = !gated.includes(type.value);
      override.disabled = override.hidden;
    }
  };
  type.addEventListener("change", sync);
  sync();
}

const placement = document.querySelector("[data-promotion-placement]");
if (placement) {
  const schoolClass = placement.elements.to_class;
  const section = placement.elements.to_section;
  const sync = () => {
    for (const option of section.options) {
      option.hidden = Boolean(option.dataset.class && schoolClass.value && option.dataset.class !== schoolClass.value);
      option.disabled = option.hidden;
    }
    if (section.selectedOptions[0]?.disabled) section.value = "";
  };
  schoolClass.addEventListener("change", sync);
  sync();
}

document.querySelector("[data-print-document]")?.addEventListener("click", () => window.print());
