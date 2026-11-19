const phase3Form = document.querySelector("[data-phase3-form]");
if (phase3Form) {
  const invalid = phase3Form.querySelector('[aria-invalid="true"]');
  if (invalid) {
    invalid.scrollIntoView({ block: "center" });
    invalid.focus({ preventScroll: true });
  }
  if (phase3Form.hasAttribute("data-phase3-placement")) {
    const schoolClass = phase3Form.elements.school_class;
    const section = phase3Form.elements.section;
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
}
