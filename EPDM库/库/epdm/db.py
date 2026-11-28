# -*- coding: utf-8 -*-
"""SQLite 存取层：建库、来源登记、牌号合并写入、观测记录、导出。"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEMA_PATH = os.path.join(HERE, "schema.sql")
DEFAULT_DB = os.path.join(os.path.dirname(HERE), "data", "epdm.db")

# 参与"完整度"评分的核心字段
CORE_FIELDS = ["ethylene_wt", "diene_type", "diene_wt", "mooney_value", "mooney_temp", "oil_phr"]


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")


def connect(db_path: str = DEFAULT_DB, check_same_thread: bool = True) -> sqlite3.Connection:
    """打开数据库。

    Web 服务里每个请求在独立线程中处理，必须传 check_same_thread=False；
    单机只读场景配合一次一个请求的串行访问是安全的（写入仍走主线程/CLI）。
    """
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
        conn.executescript(f.read())
    return conn


# ------------------------------------------------------------------ 来源

def upsert_source(conn: sqlite3.Connection, *, name: str, url: str, publisher: Optional[str] = None,
                  kind: Optional[str] = None, region: Optional[str] = None,
                  doc_date: Optional[str] = None, license_note: Optional[str] = None,
                  fetched_at: Optional[str] = None, http_status: Optional[int] = None,
                  content_hash: Optional[str] = None, nbytes: Optional[int] = None) -> int:
    cur = conn.execute("SELECT id FROM source WHERE url = ?", (url,))
    row = cur.fetchone()
    if row:
        conn.execute(
            """UPDATE source SET name=COALESCE(?,name), publisher=COALESCE(?,publisher),
                   kind=COALESCE(?,kind), region=COALESCE(?,region), doc_date=COALESCE(?,doc_date),
                   license_note=COALESCE(?,license_note), fetched_at=COALESCE(?,fetched_at),
                   http_status=COALESCE(?,http_status), content_hash=COALESCE(?,content_hash),
                   bytes=COALESCE(?,bytes) WHERE id=?""",
            (name, publisher, kind, region, doc_date, license_note, fetched_at,
             http_status, content_hash, nbytes, row["id"]))
        return int(row["id"])
    cur = conn.execute(
        """INSERT INTO source(name,publisher,kind,url,region,doc_date,license_note,fetched_at,
                              http_status,content_hash,bytes)
           VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (name, publisher, kind, url, region, doc_date, license_note, fetched_at,
         http_status, content_hash, nbytes))
    return int(cur.lastrowid)


def hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


# ------------------------------------------------------------------ 牌号写入

def confidence_of(rec: Dict) -> float:
    """完整度 0.7 + 关键字段加权 0.3。只是"数据齐不齐"，不是"材料好不好"。"""
    filled = sum(1 for f in CORE_FIELDS if rec.get(f) is not None)
    completeness = filled / len(CORE_FIELDS)
    bonus = 0.0
    if rec.get("diene_type") is not None:
        bonus += 0.1
    if rec.get("mooney_temp") is not None:
        bonus += 0.1
    if rec.get("oil_phr") is not None:
        bonus += 0.1
    return round(min(1.0, 0.7 * completeness + bonus), 3)


def missing_fields(rec: Dict) -> str:
    return ";".join(f for f in CORE_FIELDS if rec.get(f) is None)


def upsert_grade(conn: sqlite3.Connection, rec: Dict, *, merge: bool = True) -> str:
    """写入或合并一个牌号；返回 grade_key。

    merge=True 时的合并规则（保守、可追溯）：
      - 新值补空：库里为空则填入。
      - 数值字段已有值且新值不同：**不覆盖**，在 conflict 里记录两个值，保留先到的。
      - 文本字段不同：保留先到的，同样记录冲突。
    这样可以避免后抓的经销商页面把原厂数据覆盖掉。
    """
    from .normalize import grade_key as gk

    key = rec.get("grade_key") or gk(rec.get("supplier"), rec["grade"])
    rec = dict(rec)
    rec["grade_key"] = key
    rec["confidence"] = confidence_of(rec)
    rec["missing"] = missing_fields(rec)

    row = conn.execute("SELECT * FROM grade WHERE grade_key=?", (key,)).fetchone()
    if row is None:
        cols = ["grade_key", "grade", "brand", "supplier", "region", "material_class", "ethylene_wt",
                "propylene_wt", "diene_type", "diene_wt", "mooney_value", "mooney_ml", "mooney_temp",
                "oil_phr", "density", "mwd", "form", "application", "n_sources", "confidence",
                "missing", "conflict", "note", "first_seen", "last_seen"]
        vals = []
        for c in cols:
            if c in ("n_sources",):
                vals.append(1)
            elif c in ("first_seen", "last_seen"):
                vals.append(now_iso())
            else:
                vals.append(rec.get(c))
        conn.execute(f"INSERT INTO grade({','.join(cols)}) VALUES({','.join('?' * len(cols))})", vals)
        return key

    if not merge:
        return key

    cur = dict(row)
    conflicts: List[str] = [c for c in (cur.get("conflict") or "").split(";") if c]
    updates: Dict[str, object] = {}
    numeric_fields = ["ethylene_wt", "propylene_wt", "diene_wt", "mooney_value", "mooney_temp",
                      "oil_phr", "density"]
    text_fields = ["brand", "supplier", "region", "material_class", "diene_type", "mooney_ml",
                   "mwd", "form", "application"]

    # 门尼值与试验条件来自同一次观测，避免跨来源拼接。
    if cur.get("mooney_value") is None and rec.get("mooney_value") is not None:
        updates.update({f: rec.get(f) for f in ("mooney_value", "mooney_ml", "mooney_temp")})
    elif cur.get("mooney_value") is not None:
        for f in ("mooney_temp", "mooney_ml"):
            if cur.get(f) is None and rec.get(f) is not None:
                conflicts.append(f"{f}: 首条门尼条件未披露 / 新来源 {rec[f]}")
        conflicts = list(dict.fromkeys(conflicts))

    for f in numeric_fields:
        new = rec.get(f)
        if new is None:
            continue
        old = cur.get(f)
        if old is None:
            if f not in ("mooney_value", "mooney_temp"):
                updates[f] = new
        elif abs(float(old) - float(new)) > (0.0005 if f == "density" else 0.05):
            msg = f"{f}: 已存 {old} / 新来源 {new}"
            if msg not in conflicts:
                conflicts.append(msg)

    for f in text_fields:
        new = rec.get(f)
        if not new:
            continue
        old = cur.get(f)
        if not old:
            if f != "mooney_ml":
                updates[f] = new
        elif str(old) != str(new) and f in ("diene_type", "mooney_ml", "mwd"):
            aliases = {"medium": "中等", "broad": "宽", "narrow": "窄"}
            if aliases.get(str(old).lower(), old) == aliases.get(str(new).lower(), new):
                continue
            msg = f"{f}: 已存 {old} / 新来源 {new}"
            if msg not in conflicts:
                conflicts.append(msg)

    merged = dict(cur)
    merged.update(updates)
    # 乙烯/丙烯来自同一列（E/P 比）时必须成对采纳，否则会出现 67% + 40% 这种自相矛盾的组合
    if any(c.startswith("ethylene_wt") for c in conflicts) and "propylene_wt" in updates:
        updates.pop("propylene_wt")
        merged.pop("propylene_wt", None)
    updates["conflict"] = ";".join(conflicts) or None
    updates["confidence"] = confidence_of(merged)
    updates["missing"] = missing_fields(merged)
    updates["last_seen"] = now_iso()
    if rec.get("note") and not cur.get("note"):
        updates["note"] = rec["note"]

    sets = ",".join(f"{k}=?" for k in updates)
    conn.execute(f"UPDATE grade SET {sets} WHERE grade_key=?", list(updates.values()) + [key])
    return key


OBSERVED_FIELDS = (
    "ethylene_wt", "propylene_wt", "diene_type", "diene_wt", "mooney_value",
    "mooney_ml", "mooney_temp", "oil_phr", "density", "mwd", "form", "application",
)


def refresh_source_counts(conn: sqlite3.Connection) -> None:
    conn.execute("""
        UPDATE grade SET n_sources = (
            SELECT COUNT(DISTINCT source_id) FROM observation WHERE observation.grade_key = grade.grade_key
        )
    """)


def add_observation(conn: sqlite3.Connection, *, grade_key: str, source_id: int, field: str,
                    value_text: Optional[str], value_num: Optional[float] = None,
                    page_ref: Optional[str] = None, snippet: Optional[str] = None) -> None:
    conn.execute(
        """INSERT OR IGNORE INTO observation(grade_key,source_id,field,value_text,value_num,
                                             page_ref,snippet,fetched_at)
           VALUES(?,?,?,?,?,?,?,?)""",
        (grade_key, source_id, field, value_text, value_num, page_ref,
         (snippet or "")[:500], now_iso()))


def log_crawl(conn: sqlite3.Connection, url: str, status: str, detail: str = "",
              rows_found: int = 0, rows_saved: int = 0) -> None:
    conn.execute("INSERT INTO crawl_log(url,status,detail,rows_found,rows_saved,ts) VALUES(?,?,?,?,?,?)",
                 (url, status, detail[:800], rows_found, rows_saved, now_iso()))


# ------------------------------------------------------------------ 查询辅助

def stats(conn: sqlite3.Connection) -> Dict:
    out = {}
    out["grades"] = conn.execute("SELECT COUNT(*) c FROM grade").fetchone()["c"]
    out["sources"] = conn.execute("SELECT COUNT(*) c FROM source").fetchone()["c"]
    out["observations"] = conn.execute("SELECT COUNT(*) c FROM observation").fetchone()["c"]
    out["by_brand"] = [dict(r) for r in conn.execute(
        "SELECT brand, COUNT(*) c FROM grade GROUP BY brand ORDER BY c DESC")]
    out["by_region"] = [dict(r) for r in conn.execute(
        "SELECT region, COUNT(*) c FROM grade GROUP BY region ORDER BY c DESC")]
    out["with_conflict"] = conn.execute(
        "SELECT COUNT(*) c FROM grade WHERE conflict IS NOT NULL").fetchone()["c"]
    return out


def get_grade(conn: sqlite3.Connection, key_or_name: str) -> Optional[sqlite3.Row]:
    """按 grade_key / 完整牌号 / 牌号尾段 查找。

    第三级是为了解决"Keltan 9950C"与"9950C"这类同物异名：
    用最后一个词做**整词**后缀匹配，避免 '4045' 误命中 '4045M'。
    """
    q = (key_or_name or "").strip()
    r = conn.execute("SELECT * FROM grade WHERE grade_key=?", (q,)).fetchone()
    if r:
        return r
    r = conn.execute(
        "SELECT * FROM grade WHERE UPPER(REPLACE(grade,' ',''))=UPPER(REPLACE(?,' ','')) LIMIT 1",
        (q,)).fetchone()
    if r:
        return r
    token = q.split()[-1] if q.split() else q
    return conn.execute(
        """SELECT * FROM grade
           WHERE grade = ? OR grade LIKE ? OR grade LIKE ?
           ORDER BY n_sources DESC, confidence DESC LIMIT 1""",
        (token, f"% {token}", f"%-{token}")).fetchone()


def export_json(conn: sqlite3.Connection, path: str) -> int:
    rows = [dict(r) for r in conn.execute("SELECT * FROM grade ORDER BY brand, grade")]
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)
    return len(rows)


def export_csv(conn: sqlite3.Connection, path: str) -> int:
    import csv

    columns = {
        "grade_key": "记录键", "grade": "完整牌号", "supplier": "厂家", "brand": "品牌",
        "region": "资料地区", "material_class": "类别", "ethylene_wt": "乙烯原表值 (%)",
        "propylene_wt": "丙烯原表值 (%)", "diene_type": "第三单体", "diene_wt": "二烯原表值 (%)",
        "mooney_value": "门尼 (MU)", "mooney_ml": "门尼 ML 条件", "mooney_temp": "门尼温度 (°C)",
        "oil_phr": "充油 (phr)", "density": "密度 (g/cm³)", "mwd": "分布或结构",
        "form": "形态", "application": "来源应用描述", "n_sources": "登记来源数",
        "conflict": "冲突", "missing": "缺项", "note": "说明",
    }
    sources = {}
    for row in conn.execute("""
        SELECT DISTINCT o.grade_key, s.name, s.url, s.kind, s.doc_date,
               CASE WHEN s.kind = 'xlsx' THEN o.snippet END AS workbook_reference
        FROM observation o JOIN source s ON o.source_id = s.id
        ORDER BY o.grade_key, s.name, workbook_reference
    """):
        ref = row["workbook_reference"] or row["url"]
        label = f"{row['name']} | {row['doc_date'] or '版本未标'} | {ref}"
        sources.setdefault(row["grade_key"], []).append(label)

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    rows = conn.execute("SELECT * FROM grade ORDER BY supplier, grade, grade_key").fetchall()
    with open(path, "w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([*columns.values(), "来源、版本与网址"])
        for row in rows:
            values = [row[field] for field in columns]
            values.append("\n".join(sources.get(row["grade_key"], [])))
            writer.writerow([
                "'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value
                for value in values
            ])
    return len(rows)
