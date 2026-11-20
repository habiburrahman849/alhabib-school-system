for (const form of document.querySelectorAll("[data-payment-form]")) {
  const mode = form.elements.payment_mode;
  const bank = form.elements.bank_account;
  const showBank = () => {
    const needed = mode.value !== "Cash";
    bank.closest(".field").hidden = !needed;
    bank.required = needed;
  };
  mode.addEventListener("change", showBank);
  showBank();
  for (const row of form.querySelectorAll("tbody tr")) {
    const input = row.querySelector("input[type=number]");
    const selected = row.querySelector("input[type=checkbox]");
    if (input && selected) {
      input.addEventListener("input", () => { selected.checked = input.value !== ""; });
    }
  }
}

const salaryScript = document.getElementById("salary-options");
if (salaryScript) {
  const staff = document.getElementById("id_staff");
  const deductions = document.getElementById("id_deductions");
  const amounts = JSON.parse(salaryScript.textContent);
  function cents(value) {
    const parts = /^([0-9]*)(?:\.([0-9]{0,2}))?$/.exec(value);
    if (!parts) return null;
    return BigInt(parts[1] || "0") * 100n + BigInt((parts[2] || "").padEnd(2, "0"));
  }
  function format(value) {
    return "PKR " + (value / 100n).toLocaleString("en-PK") + "." + String(value % 100n).padStart(2, "0");
  }
  function update() {
    const record = amounts[staff.value];
    const deduction = cents(deductions.value);
    const basic = record ? cents(record[0]) : null;
    const allowances = record ? cents(record[1]) : null;
    document.querySelector("[data-basic]").textContent = basic === null ? "—" : format(basic);
    document.querySelector("[data-allowances]").textContent = allowances === null ? "—" : format(allowances);
    const net = basic !== null && allowances !== null && deduction !== null && !deductions.validity.badInput
      ? basic + allowances - deduction : null;
    document.querySelector("[data-net]").textContent = net === null ? "—" : net > 0n ? format(net) : "Enter a lower deduction";
  }
  staff.addEventListener("change", update);
  deductions.addEventListener("input", update);
  update();
}

const printButton = document.querySelector("[data-print]");
printButton?.addEventListener("click", () => window.print());
if (printButton?.hasAttribute("data-auto-print")) {
  window.addEventListener("load", () => window.print(), { once: true });
}
