import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const { Workbook, SpreadsheetFile } = require("@oai/artifact-tool");
const input = execFileSync(process.env.EPDM_PYTHON || "python", ["-m", "epdm.workbook_data"], {
  cwd: root, encoding: "utf8", maxBuffer: 20 * 1024 * 1024
});
const workbook = Workbook.create();
const widths = [
  [32, 24, 24, 20, 12, 16, 19, 19, 13, 19, 15, 18, 19, 15, 16, 20, 19, 46, 15, 42, 33, 62, 76],
  [30, 42, 14, 24, 80], [20, 48, 54, 55, 63], [95, 26, 20, 76], [30,50,14,95,80]
];
for (const [i, [name, rows]] of Object.entries(JSON.parse(input)).entries()) {
  const sheet = workbook.worksheets.add(name);
  const end = String.fromCharCode(64 + rows[0].length);
  const range = sheet.getRange("A1:" + end + rows.length);
  range.values = rows;
  const table = sheet.tables.add(range.address.split("!").pop(), true, "EPDMTable" + i);
  table.style = "TableStyleMedium2";
  range.format.rowHeight = i === 2 ? 48 : 30;
  sheet.getRange("A1:" + end + "1").format.rowHeight = 32;
  if (i === 2) range.format.wrapText = true;
  widths[i].forEach((width, index) => {
    const col = String.fromCharCode(65 + index);
    sheet.getRange(col + "1:" + col + rows.length).format.columnWidth = width;
  });
  sheet.freezePanes.freezeRows(1);
}
const output = await SpreadsheetFile.exportXlsx(workbook);
await output.save(process.argv[2] || join(root, "EPDM牌号检索主表.xlsx"));
