(() => {
  "use strict";

  const encoder = new TextEncoder();
  const xlsxMime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
  const crcTable = Uint32Array.from({ length: 256 }, (_, i) => {
    let value = i;
    for (let bit = 0; bit < 8; bit++) value = (value >>> 1) ^ (value & 1 ? 0xedb88320 : 0);
    return value;
  });

  function crc32(bytes) {
    let crc = 0xffffffff;
    for (const byte of bytes) crc = (crc >>> 8) ^ crcTable[(crc ^ byte) & 0xff];
    return (crc ^ 0xffffffff) >>> 0;
  }

  function zip(files) {
    const chunks = [];
    const directory = [];
    let offset = 0;
    let directorySize = 0;
    for (const [name, content] of Object.entries(files)) {
      const filename = encoder.encode(name);
      const bytes = encoder.encode(content);
      const checksum = crc32(bytes);
      const local = new DataView(new ArrayBuffer(30));
      local.setUint32(0, 0x04034b50, true);
      local.setUint16(4, 20, true);
      local.setUint16(12, 33, true);
      local.setUint32(14, checksum, true);
      local.setUint32(18, bytes.length, true);
      local.setUint32(22, bytes.length, true);
      local.setUint16(26, filename.length, true);
      chunks.push(local.buffer, filename, bytes);
      const entry = new DataView(new ArrayBuffer(46));
      entry.setUint32(0, 0x02014b50, true);
      entry.setUint16(4, 20, true);
      entry.setUint16(6, 20, true);
      entry.setUint16(14, 33, true);
      entry.setUint32(16, checksum, true);
      entry.setUint32(20, bytes.length, true);
      entry.setUint32(24, bytes.length, true);
      entry.setUint16(28, filename.length, true);
      entry.setUint32(42, offset, true);
      directory.push(entry.buffer, filename);
      directorySize += entry.byteLength + filename.length;
      offset += local.byteLength + filename.length + bytes.length;
    }
    const end = new DataView(new ArrayBuffer(22));
    end.setUint32(0, 0x06054b50, true);
    end.setUint16(8, Object.keys(files).length, true);
    end.setUint16(10, Object.keys(files).length, true);
    end.setUint32(12, directorySize, true);
    end.setUint32(16, offset, true);
    return new Blob([...chunks, ...directory, end.buffer], { type: xlsxMime });
  }

  function xml(value) {
    return value.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/g, "")
      .replace(/[&<>"']/g, letter => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&apos;" }[letter]));
  }

  function columnName(index) {
    let name = "";
    for (let value = index + 1; value > 0; value = Math.floor((value - 1) / 26)) {
      name = String.fromCharCode(65 + (value - 1) % 26) + name;
    }
    return name;
  }

  function xlsx(rows) {
    const NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main";
    const REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
    const PKG = "http://schemas.openxmlformats.org/package/2006/relationships";
    const item = (value, row, column) => {
      const address = columnName(column) + (row + 1);
      const numeric = row > 0 && !/code|phone|cnic|registration|\bno\./i.test(rows[0][column] || "")
        && /^-?(0|[1-9]\d*)(\.\d+)?$/.test(value);
      return numeric ? '<c r="' + address + '"><v>' + value + '</v></c>'
        : '<c r="' + address + '" t="inlineStr"><is><t xml:space="preserve">' + xml(value) + "</t></is></c>";
    };
    const grid = rows.map((row, idx) =>
      '<row r="' + (idx + 1) + '">' + row.map((value, col) => item(value, idx, col)).join("") + "</row>"
    ).join("");
    return zip({
      "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">' +
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>' +
        '<Default Extension="xml" ContentType="application/xml"/>' +
        '<Override PartName="/xl/workbook.xml" ContentType="' + xlsxMime + '.main+xml"/>' +
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>',
      "_rels/.rels": '<Relationships xmlns="' + PKG + '"><Relationship Id="rId1" Type="' + REL +
        '/officeDocument" Target="xl/workbook.xml"/></Relationships>',
      "xl/workbook.xml": '<workbook xmlns="' + NS + '" xmlns:r="' + REL +
        '"><sheets><sheet name="Data" sheetId="1" r:id="rId1"/></sheets></workbook>',
      "xl/_rels/workbook.xml.rels": '<Relationships xmlns="' + PKG + '"><Relationship Id="rId1" Type="' + REL +
        '/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
      "xl/worksheets/sheet1.xml": '<worksheet xmlns="' + NS + '"><sheetData>' + grid + "</sheetData></worksheet>",
    });
  }

  function tableRows(table) {
    const ignored = new Set();
    const headings = table.tHead?.rows[table.tHead.rows.length - 1]?.cells || [];
    [...headings].forEach((cell, index) => {
      if (cell.hasAttribute("data-export-skip") || /^actions?$/i.test(cell.textContent.trim())) ignored.add(index);
    });
    return [...table.rows].filter(row => !row.hidden && !row.querySelector(".empty-state")).map(row => {
      return [...row.cells].filter((cell, index) => !ignored.has(index) && !cell.hasAttribute("data-export-skip")).map(cell => {
        const clone = cell.cloneNode(true);
        clone.querySelectorAll(".list-avatar, .student-avatar, .sr-only, .row-actions, svg, [data-export-ignore]").forEach(node => node.remove());
        clone.querySelectorAll(".subline").forEach(node => node.before(" "));
        return clone.textContent.replace(/\s+/g, " ").trim();
      });
    });
  }

  function csv(rows) {
    const lines = rows.map(row => row.map(value => {
      if (/^\s*[=+@-]/.test(value) && !/^-?\d+(\.\d+)?$/.test(value)) value = "'" + value;
      return '"' + value.replaceAll('"', '""') + '"';
    }).join(",")).join("\r\n");
    return new Blob(["\ufeff", lines], { type: "text/csv;charset=utf-8" });
  }

  function saveFile(blob, name) {
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = name;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  }

  function printTable(rows, title) {
    const container = document.createElement("section");
    container.className = "table-print-copy";
    const heading = document.createElement("h1");
    heading.textContent = title;
    const table = document.createElement("table");
    const header = table.createTHead();
    const body = table.createTBody();
    rows.forEach((values, index) => {
      const row = (index ? body : header).insertRow();
      for (const value of values) {
        const cell = index ? row.insertCell() : document.createElement("th");
        cell.textContent = value;
        if (!index) {
          cell.scope = "col";
          row.append(cell);
        }
      }
    });
    container.append(heading, table);
    document.body.append(container);
    document.body.setAttribute("data-table-print", "");
    try {
      window.print();
    } finally {
      document.body.removeAttribute("data-table-print");
      container.remove();
    }
  }

  for (const input of document.querySelectorAll("[data-table-search]")) {
    const table = document.getElementById(input.dataset.tableSearch);
    const body = table?.tBodies[0];
    if (!body) continue;
    const rows = [...body.rows].filter(row => !row.querySelector(".empty-state"));
    const empty = body.insertRow();
    empty.hidden = true;
    const notice = empty.insertCell();
    notice.className = "empty-state";
    notice.colSpan = table.tHead.rows[0].cells.length;
    notice.textContent = "No matching rows on this page.";
    notice.setAttribute("role", "status");
    input.addEventListener("input", () => {
      const term = input.value.trim().toLocaleLowerCase();
      let visible = 0;
      for (const row of rows) {
        row.hidden = !row.textContent.replace(/\s+/g, " ").toLocaleLowerCase().includes(term);
        if (!row.hidden) visible++;
      }
      empty.hidden = visible > 0;
    });
  }

  for (const toolbar of document.querySelectorAll("[data-table-exports]")) {
    const table = document.getElementById(toolbar.dataset.tableExports);
    if (!table) continue;
    toolbar.hidden = false;
    toolbar.addEventListener("click", async event => {
      const button = event.target.closest("button[data-export-format]");
      if (!button || button.dataset.motionState === "processing") return;
      const motion = window.portalMotion;
      const job = motion?.startLoading();
      motion?.setBadge(button, "processing", "Preparing…");
      try {
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        const rows = tableRows(table);
        if (rows.length < 2) throw new Error("No rows to export");
        const title = table.getAttribute("aria-label") || "School portal table";
        const name = title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
        const format = button.dataset.exportFormat;
        if (format === "excel") saveFile(xlsx(rows), name + ".xlsx");
        else if (format === "csv") saveFile(csv(rows), name + ".csv");
        else printTable(rows, title);
        motion?.setBadge(button, "success", "Ready");
      } catch {
        motion?.setBadge(button, "error", "Export unavailable");
      } finally {
        motion?.finishLoading(job);
        setTimeout(() => motion?.setBadge(button, "idle"), 1400);
      }
    });
  }
})();
