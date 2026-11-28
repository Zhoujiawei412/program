# -*- coding: utf-8 -*-
"""把本地已核对的 xlsx 牌号表导入数据库（离线种子数据）。

这样即使完全断网，检索与选型模块也能立刻跑起来；联网抓取只是"增量更新"。

用法：
    python -m epdm.seed  D:/desktop/EPDM/国内外EPDM_EPM牌号资料_单主表汇总.xlsx
"""
from __future__ import annotations

import io
import os
import re
import sys
import zipfile
from typing import Dict, List, Optional
from xml.etree import ElementTree as ET

from . import db
from . import normalize as N

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _col_idx(ref: str) -> int:
    m = re.match(r"([A-Z]+)", ref or "")
    if not m:
        return 0
    n = 0
    for ch in m.group(1):
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def read_xlsx(path: str, sheet_index: int = 1) -> List[List[str]]:
    """零依赖读取 xlsx 第一个（或指定）工作表，返回二维文本表。"""
    z = zipfile.ZipFile(path)
    shared: List[str] = []
    if "xl/sharedStrings.xml" in z.namelist():
        root = ET.fromstring(z.read("xl/sharedStrings.xml"))
        for si in root.findall(NS + "si"):
            shared.append("".join(t.text or "" for t in si.iter(NS + "t")))
    sheet = f"xl/worksheets/sheet{sheet_index}.xml"
    if sheet not in z.namelist():
        raise FileNotFoundError("找不到工作表 " + sheet)
    root = ET.fromstring(z.read(sheet))
    rows: List[List[str]] = []
    for row in root.iter(NS + "row"):
        vals: Dict[int, str] = {}
        for c in row.findall(NS + "c"):
            t = c.get("t")
            v = c.find(NS + "v")
            if t == "inlineStr":
                txt = "".join(x.text or "" for x in c.iter(NS + "t"))
            elif v is None:
                txt = ""
            elif t == "s":
                txt = shared[int(v.text)]
            else:
                txt = v.text or ""
            vals[_col_idx(c.get("r"))] = (txt or "").replace("\n", " | ")
        if vals:
            rows.append([vals.get(i, "") for i in range(max(vals) + 1)])
    return rows


CANON_SUPPLIER = [
    ("Dow", ("DOW", "NORDEL", "陶氏")),
    ("ARLANXEO", ("ARLANXEO", "KELTAN", "阿朗新科")),
    ("Mitsui Chemicals", ("MITSUI", "三井化学")),
    ("Sinopec Mitsui", ("中石化三井",)),
    ("ExxonMobil", ("EXXON", "VISTALON", "埃克森")),
    ("Lion Elastomers", ("LION", "ROYALENE", "TRILENE")),
    ("Kumho Polychem", ("KUMHO", "KEP")),
    ("Sumitomo Chemical", ("SUMITOMO", "ESPRENE", "住友", "RABIGH", "PETRO RABIGH")),
    ("ENEOS Materials", ("ENEOS", "JSR")),
    ("PetroChina Jilin", ("吉林石化", "JILIN", "中国石油吉林")),
]


def canon_supplier(text: str) -> Optional[str]:
    up = (text or "").upper()
    for name, keys in CANON_SUPPLIER:
        if any(k.upper() in up for k in keys):
            return name
    return None


COL = {
    "group": "资料分组", "supplier_raw": "厂家／品牌", "grade": "完整牌号", "mclass": "材料类别",
    "ethylene": "乙烯含量及基准", "diene": "第三单体及含量", "mooney": "门尼黏度及完整条件",
    "oil": "充油及供货形态", "other": "其他基础参数", "note": "缺失／冲突／同名说明",
    "source": "来源、版本与链接",
}


def row_to_record(h: Dict[str, int], row: List[str]) -> Optional[Dict]:
    def get(name: str) -> str:
        i = h.get(name)
        return row[i] if i is not None and i < len(row) else ""

    grade = N.clean_grade(get("grade"))
    if not grade:
        return None

    sup_raw = get("supplier_raw")
    supplier = canon_supplier(sup_raw) or (sup_raw.split("／")[0] or None)

    rec: Dict = {
        "grade": grade,
        "supplier": supplier,
        "brand": supplier,          # 统一用规范厂家名，便于分组统计
        "region": "CN" if "国内" in get("group") else "GLOBAL",
    }

    rec["ethylene_wt"] = N.parse_percent(get("ethylene"))
    rec["propylene_wt"] = None

    dtype, dval = N.parse_diene(get("diene"))
    rec["diene_type"], rec["diene_wt"] = dtype, dval

    mv, ml, temp, mnote = N.parse_mooney(get("mooney"))
    rec.update(mooney_value=mv, mooney_ml=ml, mooney_temp=temp)

    oil, onote = N.parse_oil(get("oil"))
    rec["oil_phr"] = oil
    rec["form"] = N.parse_form(get("oil"))
    rec["density"] = N.parse_density(get("other"))
    rec["mwd"] = N.parse_mwd(get("other"))

    # 材料类别以"实际数据"为准，文字列只作为补充线索。
    # 注意：原表里很多行写的是"EPDM／生胶（充油状态待核）"，
    # 这句话里含"充油"但其实表示**未确认**，不能据此判成充油牌号。
    mclass = get("mclass")
    rec["material_class"] = N.material_class(rec.get("diene_type"), oil, rec.get("form"),
                                             rec.get("diene_wt"))
    if mclass:
        if "EPM" in mclass and "EPDM" not in mclass:
            rec["material_class"] = "EPM"
            rec["diene_type"] = "NONE"
        elif "液体" in mclass:
            rec["material_class"] = "EPDM(液体)"
        elif mclass.strip().startswith("充油") and oil is None:
            # 来源说这是充油牌号，但没给油量：如实标注"待核"，不冒充 0 也不冒充已知
            rec["material_class"] = "EPDM(充油待核)"

    notes = [x for x in (mnote, onote) if x]
    raw_note = get("note")
    if raw_note:
        # 原表的"缺失／冲突／同名说明"整体作为备注保存；
        # conflict 字段留给抓取合并时自动检测的真冲突，避免把说明文字当冲突。
        rec["note"] = raw_note[:400]
    if notes:
        rec["note"] = ("；".join(notes) + ("；" + rec["note"] if rec.get("note") else ""))
    rec["_source_text"] = get("source")
    return rec


def load(path: str, db_path: str = db.DEFAULT_DB) -> Dict[str, int]:
    conn = db.connect(db_path)
    rows = read_xlsx(path)
    if not rows:
        return {"rows": 0, "saved": 0}

    header = {name: i for i, name in enumerate(rows[0])}
    if "记录键" in header or COL["supplier_raw"] not in header:
        raise ValueError("seed 需要原始资料表（含“厂家／品牌”）。交付主表为导出视图，请直接使用 data/epdm.db。")
    # 列名匹配（表头可能带空格差异）
    h: Dict[str, int] = {}
    for key, title in COL.items():
        for i, cell in enumerate(rows[0]):
            if cell.strip() == title:
                h[key] = i
                break

    # 每个 xlsx 文件视为一个来源
    sid = db.upsert_source(
        conn, name=f"本地已核对牌号表：{os.path.basename(path)}",
        url="file://" + os.path.abspath(path).replace("\\", "/"),
        publisher="学生整理（含原厂/经销商来源标注）", kind="xlsx", region="CN+GLOBAL",
        doc_date="2026-11-03", license_note="表内每条记录自带原始来源与链接，见 source 字段。")

    saved = 0
    for row in rows[1:]:
        rec = row_to_record(h, row)
        if not rec:
            continue
        cell = rec.pop("_source_text", "")
        key = db.upsert_grade(conn, rec)
        for field in db.OBSERVED_FIELDS:
            if rec.get(field) is None:
                continue
            db.add_observation(conn, grade_key=key, source_id=sid, field=field,
                               value_text=str(rec[field]), value_num=rec[field] if isinstance(rec[field], (int, float)) else None,
                               page_ref="xlsx 单主表", snippet=cell)
        saved += 1

    db.refresh_source_counts(conn)
    conn.commit()
    return {"rows": len(rows) - 1, "saved": saved}


if __name__ == "__main__":
    p = sys.argv[1] if len(sys.argv) > 1 else r"D:\desktop\EPDM\国内外EPDM_EPM牌号资料_单主表汇总.xlsx"
    print(load(p))
