document.querySelectorAll("[data-guardian-search]").forEach((search) => {
  const select = search.closest("form").querySelector("[data-guardian-select]");
  const input = search.querySelector("input");
  const summary = search.querySelector("[data-search-summary]");
  const options = Array.from(select.options);
  const normalize = (text) => text.toLowerCase().replace(/[\s-]/g, "");
  search.hidden = false;

  input.addEventListener("input", () => {
    const query = normalize(input.value);
    const current = select.value;
    const matches = options.filter((option) => option.value && normalize(option.textContent).includes(query));
    const visible = options.filter((option) => option.value === "" || option.value === current || matches.includes(option));
    select.replaceChildren(...visible);
    select.value = current;
    summary.textContent = query ? `${matches.length} matching guardian${matches.length === 1 ? "" : "s"}` : "";
  });
});

document.querySelectorAll("[data-placement]").forEach((region) => {
  const schoolClass = region.querySelector('[data-placement-class], [name$="school_class"]');
  const section = region.querySelector('[name$="section"]');
  const year = region.querySelector('[name$="academic_year"]');
  const roll = region.querySelector('[name$="roll_no"]');
  const summary = region.querySelector("[data-roll-summary]");
  let suggestionRequest;

  function filterSections() {
    for (const option of section.options) {
      const available = !schoolClass.value || !option.dataset.class || option.dataset.class === schoolClass.value;
      option.hidden = !available;
      option.disabled = !available;
    }
    if (section.selectedOptions[0]?.disabled) section.value = "";
  }

  async function suggestRoll() {
    if (!roll) return;
    suggestionRequest?.abort();
    summary.textContent = "";
    const yearId = year?.value || region.dataset.year;
    if (!yearId || !schoolClass.value || !section.value) return;
    suggestionRequest = new AbortController();
    const params = new URLSearchParams({ year: yearId, class: schoolClass.value, section: section.value });
    if (region.dataset.enrollment) params.set("exclude", region.dataset.enrollment);
    try {
      const response = await fetch(`${region.dataset.rollUrl}?${params}`, { signal: suggestionRequest.signal });
      if (!response.ok) return;
      const placement = await response.json();
      if (placement.roll_no && !roll.value) {
        summary.textContent = `Next available roll number: ${placement.roll_no}.`;
      }
    } catch {
      // A blank roll number is assigned on the server when the form is saved.
    }
  }

  schoolClass.addEventListener("change", () => {
    filterSections();
    suggestRoll();
  });
  section.addEventListener("change", suggestRoll);
  year?.addEventListener("change", suggestRoll);
  filterSections();
  suggestRoll();
});

const wizard = document.querySelector("[data-admission-wizard]");
if (wizard) {
  const fields = wizard.elements;
  if (fields.from_another_school) {
    const group = wizard.querySelector("[data-previous-school-fields]");
    const updatePreviousSchool = () => {
      group.hidden = fields.from_another_school.value !== "yes";
      fields.previous_school.disabled = group.hidden;
      fields.character_certificate_received.disabled = group.hidden;
    };
    fields.from_another_school.addEventListener("change", updatePreviousSchool);
    updatePreviousSchool();
  }
  if (wizard.dataset.registrationUrl) {
    fields.admission_date.addEventListener("change", async () => {
      const date = fields.admission_date.value;
      if (!date) return;
      try {
        const response = await fetch(`${wizard.dataset.registrationUrl}?date=${encodeURIComponent(date)}`);
        if (response.ok && fields.admission_date.value === date) {
          fields.registration_no.value = (await response.json()).registration_no;
        }
      } catch {
        // The server assigns the number when the draft is saved.
      }
    });
  }

  if (fields.guardian_mode) {
    const father = fields.father_name;
    const guardianName = fields.guardian_full_name;
    const relation = fields.guardian_relation;
    const toggle = fields.guardian_is_father;
    const existingGuardian = fields.existing_guardian;
    const existingFields = wizard.querySelector("[data-wizard-existing]");
    const newFields = wizard.querySelector("[data-wizard-new]");
    function syncFather(fromGuardian = false) {
      const existing = fields.guardian_mode.value === "existing";
      const savedFather = existing && existingGuardian.selectedOptions[0]?.dataset.fatherName;
      father.readOnly = Boolean(savedFather);
      if (savedFather) father.value = savedFather;
      else if (!existing && (toggle.checked || relation.value.trim().toLowerCase() === "father")) {
        if (fromGuardian || !father.value) father.value = guardianName.value;
        else guardianName.value = father.value;
      }
    }
    function selectSource() {
      const existing = fields.guardian_mode.value === "existing";
      for (const [group, visible] of [[existingFields, existing], [newFields, !existing]]) {
        group.hidden = !visible;
        group.querySelectorAll("input, select").forEach((field) => { field.disabled = !visible; });
      }
      syncFather();
    }
    fields.guardian_mode.addEventListener("change", selectSource);
    existingGuardian.addEventListener("change", () => syncFather());
    father.addEventListener("input", () => syncFather());
    guardianName.addEventListener("input", () => syncFather(true));
    relation.addEventListener("input", () => {
      if (relation.value.trim().toLowerCase() !== "father") toggle.checked = false;
      syncFather();
    });
    toggle.addEventListener("change", () => {
      if (toggle.checked) relation.value = "Father";
      else if (relation.value === "Father") relation.value = "";
      syncFather();
      relation.dispatchEvent(new Event("change", { bubbles: true }));
    });
    selectSource();
  }
  fields.guardian_cnic?.addEventListener("input", (event) => {
    const field = event.target;
    const position = field.selectionStart;
    const raw = field.value;
    if (!/^[0-9-]*$/.test(raw)) return;
    const count = raw.slice(0, position).replaceAll("-", "").length;
    field.value = raw.replaceAll("-", "").replace(/^([0-9]{5})([0-9])/, "$1-$2").replace(/-([0-9]{7})([0-9])/, "-$1-$2");
    let cursor = 0;
    let digits = 0;
    while (cursor < field.value.length && digits < count) {
      if (field.value[cursor] !== "-") digits += 1;
      cursor += 1;
    }
    field.setSelectionRange(cursor, cursor);
  });
  if (fields.sibling_check) {
    const choices = wizard.querySelector("[data-sibling-choices]");
    const search = choices.querySelector("[data-sibling-search]");
    const options = Array.from(fields.siblings.options);
    search.hidden = false;
    function showSiblings() {
      choices.hidden = fields.sibling_check.value !== "yes";
      fields.siblings.disabled = choices.hidden;
    }
    search.querySelector("input").addEventListener("input", (event) => {
      const query = event.target.value.trim().toLowerCase();
      for (const option of options) {
        option.hidden = !option.selected && !option.textContent.toLowerCase().includes(query);
      }
    });
    fields.sibling_check.addEventListener("change", showSiblings);
    showSiblings();
  }
  const feeTotal = wizard.querySelector("[data-fee-total]");
  if (feeTotal) {
    const money = ["admission_fee", "tuition_fee", "card_fee", "exam_fee", "concession_amount"];
    function updateTotal() {
      let pennies = 0n;
      for (const [index, name] of money.entries()) {
        const value = fields[name].value || "0";
        if (!/^(?:[0-9]+(?:\.[0-9]{0,2})?|\.[0-9]{1,2})$/.test(value)) {
          feeTotal.textContent = "Check the entered amounts";
          return;
        }
        const [whole, fraction = ""] = value.split(".");
        const cents = BigInt(whole || "0") * 100n + BigInt(fraction.padEnd(2, "0"));
        pennies += index === 4 ? -cents : cents;
      }
      feeTotal.textContent = pennies < 0n ? "Concession exceeds the combined fees"
        : `PKR ${pennies / 100n}.${String(pennies % 100n).padStart(2, "0")}`;
    }
    wizard.addEventListener("input", updateTotal);
    updateTotal();
  }
  function focusError(field) {
    field.scrollIntoView({ block: "center" });
    field.focus({ preventScroll: true });
  }
  const serverError = wizard.querySelector('[aria-invalid="true"]:not([disabled])');
  if (serverError) focusError(serverError);
  wizard.addEventListener("submit", (event) => {
    if (!["next", "finalize"].includes(event.submitter?.value)) return;
    let firstError;
    for (const field of wizard.querySelectorAll(".field input, .field select, .field textarea")) {
      const group = field.closest(".field");
      if (field.disabled || group.closest("[hidden]")) continue;
      const priorError = group.querySelector("[data-client-error]");
      if (priorError) {
        priorError.remove();
        field.removeAttribute("aria-invalid");
        field.removeAttribute("aria-errormessage");
      }
      group.classList.remove("wizard-invalid");
      const missing = field.type === "file" ? !field.files.length && !group.hasAttribute("data-saved-file")
        : !field.value.trim();
      let error = "";
      if (group.hasAttribute("data-required") && missing) error = "This field is required.";
      else if (!missing && field.dataset.pattern && !new RegExp(field.dataset.pattern).test(field.value.trim())) {
        error = field.dataset.patternError;
      } else if (!missing && !field.validity.valid) {
        error = field.validationMessage;
      }
      if (error) {
        const message = document.createElement("p");
        message.dataset.clientError = "";
        message.setAttribute("role", "alert");
        message.id = `${field.id}-client-error`;
        message.textContent = error;
        (group.querySelector("[data-error-slot]") || group).append(message);
        group.classList.add("wizard-invalid");
        field.setAttribute("aria-invalid", "true");
        field.setAttribute("aria-errormessage", message.id);
        firstError ||= field;
      }
    }
    if (firstError) {
      event.preventDefault();
      focusError(firstError);
    }
  });
  wizard.querySelector("[data-discard]")?.addEventListener("click", (event) => {
    if (!window.confirm("Discard this draft and its staged uploads?")) event.preventDefault();
  });
}

document.querySelectorAll("form").forEach((form) => {
  const custom = Array.from(form.querySelectorAll('input[name$="_other"]'));
  const present = form.elements.home_address;
  const permanent = form.elements.permanent_address;
  const same = form.elements.same_as_present;
  const orphan = form.elements.is_orphan;
  const transferFields = form.querySelectorAll("[data-edit-transfer]");
  const editOptions = form.querySelectorAll("[data-edit-option]");
  if (!custom.length && !same && !orphan && !transferFields.length && !editOptions.length) return;

  function syncConditionalFields() {
    for (const group of editOptions) {
      group.hidden = !form.elements[group.dataset.editOption].checked;
      group.querySelectorAll("input, select, textarea").forEach((input) => { input.disabled = group.hidden; });
    }
    for (const input of custom) {
      const group = input.closest("[data-other-for]") || input.closest(".field");
      const sourceName = group.dataset.otherFor || input.name.replace(/_other$/, "");
      const source = form.elements[sourceName];
      const selected = source && (source.tagName === "SELECT"
        ? source.value === "Other" : Array.from(form.querySelectorAll('input[type="checkbox"]'))
          .some((option) => option.name === sourceName && option.value === "Other" && option.checked));
      group.hidden = !selected || Boolean(source?.disabled) || Boolean(group.parentElement.closest("[hidden]"));
      input.disabled = group.hidden;
      input.closest(".field").toggleAttribute("data-required", !group.hidden);
    }
    if (same && present && permanent) {
      permanent.readOnly = same.checked;
      if (same.checked) permanent.value = present.value;
    }
    if (orphan) form.toggleAttribute("data-orphan-details", orphan.value === "yes");
    for (const field of transferFields) {
      field.hidden = form.elements.from_another_school.value !== "yes";
      field.querySelector("input").disabled = field.hidden;
    }
  }

  form.addEventListener("change", syncConditionalFields);
  if (same && present) present.addEventListener("input", syncConditionalFields);
  syncConditionalFields();
});

document.querySelectorAll("[data-upload]").forEach((upload) => {
  const input = upload.querySelector("input[type=file]");
  const name = upload.querySelector("[data-upload-name]");
  const preview = upload.querySelector("[data-upload-preview]");
  const savedPreview = preview.getAttribute("src");
  let previewUrl;
  input.addEventListener("change", () => {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    const file = input.files[0];
    name.textContent = file?.name || name.dataset.original || "No new file selected";
    preview.hidden = file ? !file.type.startsWith("image/") : !savedPreview;
    if (file && !preview.hidden) {
      previewUrl = URL.createObjectURL(file);
      preview.src = previewUrl;
    } else if (!file && savedPreview) {
      preview.src = savedPreview;
    } else {
      preview.removeAttribute("src");
    }
  });
});

const printButton = document.querySelector("[data-print]");
printButton?.addEventListener("click", () => window.print());
if (printButton?.hasAttribute("data-auto-print")) {
  window.addEventListener("load", () => window.print(), { once: true });
}
