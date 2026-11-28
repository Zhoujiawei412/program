# -*- coding: utf-8 -*-
"""抓取与解析引擎。

设计要点
--------
1. 零第三方依赖：urllib + 可选 lxml + 可选 pdftotext（命令行）。
2. 先看 robots.txt，再限速抓取；每个 URL 的内容做磁盘缓存，重复运行不重复打扰服务器。
3. 解析策略"表头驱动"：先识别表头 -> 建立列到字段的映射 -> 再逐行取值。
   比正则硬抠整行稳得多，也便于解释"这个数字是从哪一列来的"。
4. 解析失败不抛异常，写 crawl_log 说明原因（http_error / robots / parse_empty）。
"""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from typing import Dict, Iterable, List, Optional, Tuple

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    __package__ = os.path.basename(os.path.dirname(os.path.abspath(__file__)))

from . import normalize as N
from . import catalogues

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 EPDM-KB/1.0 (academic use)")

RAW_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "raw")

# ---------------------------------------------------------------- 表头 -> 字段

# 顺序有意义：越具体的越靠前，避免 'monomer' 抢了 'ethylene'
FIELD_ALIASES: List[Tuple[str, Tuple[str, ...]]] = [
    ("ep_ratio", ("e/p", "e/p ratio", "e／p", "乙烯/丙烯比", "c2/c3")),
    ("diene", ("wt.% diene", "diene content", "diene", "enb含量", "第三单体", "third monomer",
               "monomer content", "二烯", "enb含量wt%",
               # 常见简写：'ENB wt%' / 'ENB, wt.%' / 'DCPD %'
               "enb", "dcpd", "vnb")),
    ("ethylene", ("ethylene content", "ethylene", "c2 content", "乙烯含量", "乙烯")),
    ("propylene", ("propylene", "丙烯")),
    ("mooney", ("mooney viscosity", "mooney", "门尼黏度", "门尼粘度", "门尼", "ml 1+4", "ml(1+4)")),
    ("oil", ("extender oil", "oil content", "oil", "充油", "油含量")),
    ("density", ("density", "密度", "比重", "specific gravity")),
    ("mwd", ("mwd", "molecular weight distribution", "分子量分布", "design", "polymer structure")),
    ("form", ("form", "package", "形态", "包装")),
    ("application", ("application", "applications", "应用领域", "应用", "用途", "use")),
    ("grade", ("grade", "grade name", "牌号", "型号", "product", "type")),
]


def norm_header(text: str) -> str:
    t = str(text or "").lower()
    t = t.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    t = re.sub(r"[®™]", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def map_headers(cells: Iterable[str]) -> Dict[int, str]:
    """把表头单元格映射成 {列号: 字段名}。"""
    out: Dict[int, str] = {}
    used = set()
    for i, c in enumerate(cells):
        h = norm_header(c)
        if not h:
            continue
        for field, aliases in FIELD_ALIASES:
            if field in used and field != "mooney":
                continue
            if any(a in h for a in aliases):
                out[i] = field
                used.add(field)
                break
    return out


_GRADE_LIKE = re.compile(r"^[A-Za-z\u4e00-\u9fa5][A-Za-z0-9\u4e00-\u9fa5\-\u2010-\u2015\.\s®™/()（）]{0,28}\d[A-Za-z]{0,3}$")


def looks_like_grade(text: str) -> bool:
    t = N.clean_grade(text)
    if not t or len(t) > 34:
        return False
    if norm_header(t) in ("grade", "牌号", "型号", "product", "type"):
        return False
    return bool(_GRADE_LIKE.match(t))


# ---------------------------------------------------------------- 网络

def cache_path(url: str, cache_dir: str = RAW_DIR) -> str:
    key = re.sub(r"[^A-Za-z0-9]", "_", url)[-120:]
    return os.path.join(cache_dir, key)


def robots_ok(url: str, timeout: int = 12) -> Optional[bool]:
    """返回 True 允许 / False 禁止 / None 无法判断（robots.txt 不可达）。"""
    try:
        parts = urllib.parse.urlsplit(url)
        robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
        rp = urllib.robotparser.RobotFileParser()
        req = urllib.request.Request(robots_url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            rp.parse(r.read().decode("utf-8", "ignore").splitlines())
        return rp.can_fetch(UA, url)
    except urllib.error.HTTPError as exc:
        return True if exc.code in (404, 410) else None
    except (OSError, ValueError):
        return None


def fetch(url: str, *, cache_dir: str = RAW_DIR, timeout: int = 40,
          retries: int = 2, use_cache: bool = True) -> Tuple[Optional[bytes], int, str]:
    """返回 (内容, HTTP 状态码, 说明)。命中缓存时状态码为 200 且说明含 'cache'。"""
    os.makedirs(cache_dir, exist_ok=True)
    path = cache_path(url, cache_dir)
    if use_cache and os.path.exists(path) and os.path.getsize(path) > 0:
        with open(path, "rb") as f:
            return f.read(), 200, "cache hit"

    last_err = ""
    status = 0
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA,
                "Accept": "text/html,application/xhtml+xml,application/pdf,*/*",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            })
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
                status = getattr(r, "status", 200)
            if data:
                with open(path, "wb") as f:
                    f.write(data)
            return data, status, "ok"
        except urllib.error.HTTPError as e:
            status = e.code
            last_err = f"HTTP {e.code}"
            if e.code in (403, 404, 410):
                break
        except Exception as e:  # 超时、证书、连接重置
            last_err = f"{type(e).__name__}: {e}"
        time.sleep(1.5 * (attempt + 1))
    return None, status, last_err


def http_get(url: str, **kw):
    time.sleep(1.0)  # 礼貌限速
    return fetch(url, **kw)


# ---------------------------------------------------------------- HTML 解析

def _lxml():
    try:
        from lxml import html as LH
        return LH
    except Exception:
        return None


def decode_html(data: bytes, head_hint: str = "") -> str:
    """尽力猜编码：先 meta charset，再 utf-8，再 gb18030。"""
    head = data[:4000].decode("ascii", "ignore").lower()
    m = re.search(r'charset=["\']?([a-z0-9\-_]+)', head)
    cands = []
    if m:
        cands.append(m.group(1))
    cands += ["utf-8", "gb18030", "big5"]
    for enc in cands:
        try:
            return data.decode(enc)
        except Exception:
            continue
    return data.decode("utf-8", "ignore")


def html_tables(text: str) -> List[List[List[str]]]:
    """返回 [[ [cell,cell,...], ... ], ...] == 每张表的每行。"""
    LH = _lxml()
    tables: List[List[List[str]]] = []
    if LH is not None:
        doc = LH.fromstring(text)
        for t in doc.xpath("//table"):
            rows = []
            for tr in t.xpath(".//tr"):
                cells = [re.sub(r"\s+", " ", (c.text_content() or "")).strip()
                         for c in tr.xpath("./td|./th")]
                if any(cells):
                    rows.append(cells)
            if rows:
                tables.append(rows)
        return tables

    from html.parser import HTMLParser

    class P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.stack: List[str] = []
            self.rows: List[List[str]] = []
            self.cur: List[str] = []
            self.cell: Optional[List[str]] = None

        def handle_starttag(self, tag, attrs):
            if tag == "table":
                self.rows = []
            elif tag == "tr":
                self.cur = []
            elif tag in ("td", "th"):
                self.cell = []

        def handle_endtag(self, tag):
            if tag in ("td", "th") and self.cell is not None:
                self.cur.append(re.sub(r"\s+", " ", "".join(self.cell)).strip())
                self.cell = None
            elif tag == "tr" and self.cur:
                self.rows.append(self.cur)
            elif tag == "table" and self.rows:
                tables.append(self.rows)

        def handle_data(self, data):
            if self.cell is not None:
                self.cell.append(data)

    p = P()
    p.feed(text)
    return tables


def _num(text: str) -> Optional[float]:
    return N.first_number(N._strip_mooney_tokens(text))


def build_record_from_row(cells: List[str], colmap: Dict[int, str],
                          *, supplier: Optional[str], region: Optional[str],
                          default_diene: Optional[str] = None,
                          diene_type_hint: Optional[str] = None) -> Optional[Dict]:
    """按列映射把一行表格变成一个牌号记录（字段未解析到就留 None）。"""
    if not cells:
        return None
    rec: Dict = {"supplier": supplier, "region": region}
    raw_by_field: Dict[str, str] = {}

    for idx, field in colmap.items():
        if idx >= len(cells):
            continue
        raw = cells[idx]
        if not raw:
            continue
        raw_by_field.setdefault(field, raw)

    # 牌号
    grade_raw = raw_by_field.pop("grade", None)
    if not grade_raw or not looks_like_grade(grade_raw):
        grade_raw = next((c for c in cells if looks_like_grade(c)), None)
    if not grade_raw:
        return None
    rec["grade"] = N.clean_grade(grade_raw)

    # 乙烯 / 丙烯
    if "ep_ratio" in raw_by_field:
        m = re.search(r"(\d{2}(?:\.\d)?)\s*/\s*(\d{2}(?:\.\d)?)", raw_by_field["ep_ratio"])
        if m:
            rec["ethylene_wt"] = float(m.group(1))
            rec["propylene_wt"] = float(m.group(2))
    if "ethylene" in raw_by_field:
        rec["ethylene_wt"] = N.parse_percent(raw_by_field["ethylene"])
    if "propylene" in raw_by_field and rec.get("propylene_wt") is None:
        rec["propylene_wt"] = N.parse_percent(raw_by_field["propylene"])

    # 第三单体
    dtype, dval = None, None
    if "diene" in raw_by_field:
        dtype, dval = N.parse_diene(raw_by_field["diene"])
    # 表头写 "ENB含量 wt%"、单元格只写 "0.8" 时，类型要从表头补
    if dtype is None:
        dtype = diene_type_hint or default_diene
    rec["diene_type"] = dtype
    rec["diene_wt"] = dval

    # 门尼
    if "mooney" in raw_by_field:
        v, ml, temp, note = N.parse_mooney(raw_by_field["mooney"])
        rec.update(mooney_value=v, mooney_ml=ml, mooney_temp=temp)
        if note:
            rec["note"] = note

    # 充油
    if "oil" in raw_by_field:
        oil, note = N.parse_oil(raw_by_field["oil"])
        rec["oil_phr"] = oil
        if note and not rec.get("note"):
            rec["note"] = note

    if "density" in raw_by_field:
        rec["density"] = N.parse_density(raw_by_field["density"])
    if "mwd" in raw_by_field:
        rec["mwd"] = N.parse_mwd(raw_by_field["mwd"]) or raw_by_field["mwd"][:20]
    if "form" in raw_by_field:
        rec["form"] = N.parse_form(raw_by_field["form"]) or raw_by_field["form"][:20]
    if "application" in raw_by_field:
        rec["application"] = raw_by_field["application"][:200]

    if rec.get("diene_wt") == 0 and rec.get("diene_type") in (None, "NONE"):
        rec["diene_type"] = "NONE"
    rec["material_class"] = N.material_class(rec.get("diene_type"), rec.get("oil_phr"),
                                             rec.get("form"), rec.get("diene_wt"))
    rec["brand"] = supplier
    rec["_cell_text"] = " | ".join(c for c in cells if c)[:400]
    return rec


def extract_html_table(text: str, *, supplier: Optional[str], region: Optional[str],
                       default_diene: Optional[str] = None) -> List[Dict]:
    records: List[Dict] = []
    for rows in html_tables(text):
        colmap: Optional[Dict[int, str]] = None
        header_idx = -1
        for i, r in enumerate(rows[:6]):
            m = map_headers(r)
            if sum(1 for f in m.values() if f in ("grade", "diene", "ethylene", "mooney")) >= 2:
                colmap, header_idx = m, i
                break
        if not colmap:
            continue
        header = rows[header_idx]
        hint = default_diene
        ml_hint, temp_hint = None, None
        for idx, field in colmap.items():
            if idx >= len(header):
                continue
            if field == "diene":
                m = re.search(r"(ENB|DCPD|VNB)", header[idx], re.I)
                if m:
                    hint = m.group(1).upper()
            elif field == "mooney":
                # 门尼条件常写在表头里：'门尼黏度 ML(1+4)125' / 'ML(1+8) 150℃'
                _, ml_hint, temp_hint, _ = N.parse_mooney(header[idx])
                if temp_hint is None:
                    # 表头常省略单位：'ML(1+4)125' 里的 125 就是温度
                    mt = re.search(r"ML\s*[\(（]?\s*\d\s*\+\s*\d\s*[\)）]?\s*(1[0-9]{2})", header[idx])
                    if mt:
                        temp_hint = float(mt.group(1))
        for r in rows[header_idx + 1:]:
            rec = build_record_from_row(r, colmap, supplier=supplier, region=region,
                                       default_diene=default_diene, diene_type_hint=hint)
            if not rec:
                continue
            if rec.get("mooney_value") is not None:
                if rec.get("mooney_ml") is None:
                    rec["mooney_ml"] = ml_hint
                if rec.get("mooney_temp") is None:
                    rec["mooney_temp"] = temp_hint
            records.append(rec)
    return records


# ---------------------------------------------------------------- 单牌号产品页

_PAT_ETH = [r"乙烯(?:含量)?\s*[:：]\s*([\d.]+)\s*(?:wt\s*%|%|％)",
            r"ethylene\s*content\s*[:：]?\s*([\d.]+)\s*%"]
_PAT_DIENE = [r"(ENB|DCPD|VNB)[^:：\n]{0,18}[:：]\s*([\d.]+)\s*(?:wt\s*%|%|％)",
              r"(ENB|DCPD|VNB)\s*[:：]?\s*([\d.]+)\s*(?:wt\s*%|%)"]
_PAT_MOONEY = [r"门尼[^:：\n]{0,40}[:：]\s*([\d.]+)\s*(?:MU|门尼值)",
               r"mooney[^:：\n]{0,40}[:：]\s*([\d.]+)"]
_PAT_OIL = [r"充油[^:：\n]{0,12}[:：]\s*([\d.]+)\s*phr",
            r"oil\s*[:：]?\s*([\d.]+)\s*phr"]
_PAT_APP = [r"适用于([^。；\n]{4,90})", r"产品应用[^。\n]{0,10}[:：]?\s*([^。\n]{4,90})"]


def _first_match(patterns: List[str], text: str):
    for p in patterns:
        m = re.search(p, text, re.I | re.S)
        if m:
            return m
    return None


def extract_single_product(text: str, *, supplier: Optional[str], region: Optional[str]) -> List[Dict]:
    """从单牌号详情页抽取一条记录。牌号取自 <h1>/<title>。"""
    LH = _lxml()
    title = ""
    if LH is not None:
        try:
            doc = LH.fromstring(text)
            h1 = doc.xpath("//h1")
            title = h1[0].text_content().strip() if h1 else (doc.findtext(".//title") or "")
        except Exception:
            title = ""
    flat = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text))

    grade = None
    for cand in re.findall(r"[A-Za-z]{1,6}[\-\s]?\d{3,5}[A-Za-z]{0,3}", title):
        grade = N.clean_grade(cand)
        break
    if grade:
        # 标题常写成 "中石化三井EPDM4045M"，要剥掉材料缩写前缀，只留牌号主体
        grade = re.sub(r"^(?:EPDM|EPM|EPT|EP)(?=\d)", "", grade) or grade
    if not grade:
        return []

    rec: Dict = {"grade": grade, "supplier": supplier, "region": region, "brand": supplier,
                 "material_class": "EPDM"}

    m = _first_match(_PAT_ETH, flat)
    if m:
        rec["ethylene_wt"] = float(m.group(1))
    m = _first_match(_PAT_DIENE, flat)
    if m:
        rec["diene_type"] = m.group(1).upper()
        rec["diene_wt"] = float(m.group(2))
    m = _first_match(_PAT_MOONEY, flat)
    if m:
        rec["mooney_value"] = float(m.group(1))
        rec["mooney_ml"] = "1+4" if "1+4" in flat else None
        mt = re.search(r"ML\s*[（(]\s*1\s*\+\s*4\s*[）)]\s*(\d{2,3})\s*(?:°C|℃)", flat)
        rec["mooney_temp"] = float(mt.group(1)) if mt else None
    m = _first_match(_PAT_OIL, flat)
    if m:
        rec["oil_phr"] = float(m.group(1))
    m = _first_match(_PAT_APP, flat)
    if m:
        rec["application"] = m.group(1)[:200]

    rec["material_class"] = N.material_class(rec.get("diene_type"), rec.get("oil_phr"),
                                             rec.get("form"), rec.get("diene_wt"))
    rec["_cell_text"] = flat[:400]
    return [rec]


# ---------------------------------------------------------------- PDF 解析

def pdf_to_text(path: str, first: int = 0, last: int = 0, *, allow_pypdf=False) -> str:
    exe = shutil.which("pdftotext")
    if not exe:
        if not allow_pypdf:
            return ""
        try:
            from pypdf import PdfReader
            pages = PdfReader(path).pages
            return "\n".join(p.extract_text(extraction_mode="layout") or ""
                             for p in pages[max(0, first-1):last or len(pages)])
        except Exception:
            return ""
    cmd = [exe, "-layout"]
    if first:
        cmd += ["-f", str(first)]
    if last:
        cmd += ["-l", str(last)]
    cmd += [path, "-"]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=120)
        return r.stdout.decode("utf-8", "ignore")
    except Exception:
        return ""


_KELTAN_ROW = re.compile(
    r"ML\s*\((\d)\+(\d)\)\s*(\d{2,3})\s*°?\s*C\s+(\d{2,3})\s+(\d{2,3})\s+"
    r"(ENB|DCPD|VNB|–|-)\s+([\d.]+)\s+(\S+)\s+(\S+)\s+(\S+)", re.I)
_KELTAN_GRADE_ONLY = re.compile(r"^(Keltan\S*)\s+([\w\-]{3,8})\s*$", re.I)
_KELTAN_GRADE_INLINE = re.compile(r"(Keltan\S*)\s+([\w\-]{3,8})\s+ML\(", re.I)

_MITSUI_ROW = re.compile(
    r"^\s*([A-Z0-9][A-Z0-9\-\.]{2,10})\s+(-|\d+(?:\.\d+)?)\s+(-|\d+(?:\.\d+)?)\s+"
    r"(\d{2,3})\s+(-|\d+(?:\.\d+)?)\s+(-|\d+(?:\.\d+)?)\s+(Broad|Narrow|Medium)", re.I)

_GENERIC_ROW = re.compile(
    r"^\s*([A-Z]{1,4}[\s\-]?\d{2,4}[A-Z]{0,4})\s+((?:-|\d+(?:\.\d+)?)\s+){2,}"
    r"(?:-|\d+(?:\.\d+)?)\s*$")


def extract_pdf_rows(text: str, style: str, *, supplier: Optional[str], region: Optional[str],
                     page_label: str = "") -> List[Dict]:
    """PDF 表格逐行解析。

    只覆盖**已验证版式**（keltan / mitsui）。其它版式一律不猜：
    宁可漏抓，也不能把错误的数字写进选型库——这是本工具的核心约束。
    PDF 版式千差万别，这里只覆盖已验证的几种，其它尽力而为。
    """
    out: List[Dict] = []
    if not text.strip():
        return out
    if style not in ("keltan", "mitsui"):
        return out

    pending: Optional[str] = None

    for line in text.splitlines():
        raw = line.rstrip()
        if not raw.strip():
            continue

        if style == "keltan":
            g = _KELTAN_GRADE_ONLY.match(raw.strip())
            if g:
                pending = f"{g.group(1)} {g.group(2)}"
                continue
            m = _KELTAN_ROW.search(raw)
            if m:
                ml1, ml2, temp, setpoint, eth, dtype, dwt, oil, _otype, struct = m.groups()
                gi = _KELTAN_GRADE_INLINE.search(raw)
                grade = f"{gi.group(1)} {gi.group(2)}" if gi else pending
                if not grade:
                    continue
                rec = {
                    "grade": N.clean_grade(grade), "supplier": supplier, "brand": supplier,
                    "region": region,
                    "ethylene_wt": float(eth),
                    "diene_type": dtype.upper() if dtype not in ("–", "-") else "NONE",
                    "diene_wt": float(dwt),
                    "mooney_value": float(setpoint), "mooney_ml": f"{ml1}+{ml2}",
                    "mooney_temp": float(temp),
                    "mwd": {"N": "窄", "CLCB": "长链支化", "B": "宽"}.get(struct.strip(), struct.strip()),
                    "note": "由 PDF 版式自动解析，字段以原厂现行 TDS 为准。",
                    "_cell_text": raw.strip()[:400],
                }
                oil_s = N.parse_oil(oil)[0]
                rec["oil_phr"] = oil_s
                rec["material_class"] = N.material_class(rec["diene_type"], oil_s, None, rec["diene_wt"])
                out.append(rec)
                pending = None
                continue

        if style == "mitsui":
            m = _MITSUI_ROW.match(raw)
            if m:
                grade, ml125, ml100, eth, dwt, oil, design = m.groups()
                dval = None if dwt.strip() == "-" else float(dwt)
                mooney = None if ml125.strip() == "-" else float(ml125)
                mlcond = "1+4"
                temp = 125.0 if mooney is not None else None
                if mooney is None and ml100.strip() != "-":
                    mooney, temp = float(ml100), 100.0
                rec = {
                    "grade": N.clean_grade(grade), "supplier": supplier, "brand": supplier,
                    "region": region, "ethylene_wt": float(eth),
                    "diene_type": "ENB" if (dval or 0) > 0 else "NONE",
                    "diene_wt": dval, "mooney_value": mooney, "mooney_ml": mlcond,
                    "mooney_temp": temp, "mwd": {"Broad": "宽", "Narrow": "窄", "Medium": "中等"}[design.title()],
                    "oil_phr": None if oil.strip() == "-" else float(oil),
                    "note": "PDF 版式解析；第三单体类型按三井 EPT 系列推定为 ENB（值为 0 视为 EPM），需核 TDS。",
                    "_cell_text": raw.strip()[:400],
                }
                rec["material_class"] = N.material_class(rec["diene_type"], rec["oil_phr"], None, dval)
                out.append(rec)

    return out


# ---------------------------------------------------------------- 主流程

def ingest_url(conn, src: dict, *, use_cache: bool = True, respect_robots: bool = True, offline: bool = False) -> Tuple[int, int]:
    """抓一个源 -> 解析 -> 入库。返回 (rows_found, rows_saved)。"""
    from . import db

    url = src["url"]
    mode = src.get("mode", "html_table")
    sid = db.upsert_source(conn, name=src["name"], url=url, publisher=src.get("publisher"),
                           kind=src.get("kind"), region=src.get("region"),
                           doc_date=src.get("doc_date"), license_note=src.get("license_note"))

    if mode == "doc_only":
        db.log_crawl(conn, url, "doc_only", "仅登记来源，不抽取数据")
        conn.commit()
        return 0, 0

    path = cache_path(url)
    cached = use_cache and os.path.isfile(path) and os.path.getsize(path) > 0
    if cached:
        with open(path, "rb") as stream:
            data, status, msg = stream.read(), 200, "cache hit"
    else:
        if offline:
            db.log_crawl(conn, url, "cache_missing", "离线模式下无可用缓存")
            conn.commit()
            return 0, 0
        if respect_robots:
            ok = robots_ok(url)
            if ok is not True:
                tag = "skipped_robots" if ok is False else "robots_unavailable"
                db.log_crawl(conn, url, tag, "robots.txt 禁止抓取或暂时无法确认规则")
                conn.commit()
                return 0, 0
        data, status, msg = http_get(url, use_cache=False)
    if data is None:
        db.log_crawl(conn, url, "http_error", msg)
        conn.commit()
        return 0, 0

    db.upsert_source(conn, name=src["name"], url=url,
                     fetched_at=None if cached else db.now_iso(),
                     http_status=None if cached else status,
                     content_hash=db.hash_bytes(data), nbytes=len(data))

    supplier = src.get("publisher") if src.get("publisher") in (
        "Lion Elastomers", "ARLANXEO", "Mitsui Chemicals", "ENEOS Materials（原 JSR 弹性体业务）",
        "Kumho Polychem", "ExxonMobil") else None
    if src.get("kind") == "html_text" and "中石化三井" in (src.get("name") or ""):
        supplier = "Sinopec Mitsui"
    if "吉林" in (src.get("name") or ""):
        supplier = "PetroChina Jilin"
    if src.get("supplier"):
        supplier = src["supplier"]

    records: List[Dict] = []
    if str(url).lower().endswith(".pdf") or src.get("kind") == "pdf":
        pdf_parsers = {"eneos": catalogues.eneos, "versalis": catalogues.versalis,
                       "mitsui_4045m": catalogues.mitsui_4045m}
        text = pdf_to_text(path, allow_pypdf=src.get("pdf_style") in pdf_parsers)
        if not text.strip():
            db.log_crawl(conn, url, "parse_empty",
                         "PDF 无文本层（可能为图片型）或未安装 pdftotext；建议手动补充 TDS 数据")
            conn.commit()
            return 0, 0
        parser = pdf_parsers.get(src.get("pdf_style"))
        records = list(parser(text)) if parser else extract_pdf_rows(
            text, src.get("pdf_style", "generic"), supplier=supplier, region=src.get("region"))
        if not records:
            db.log_crawl(conn, url, "unsupported_pdf_layout",
                         "有文本层但版式未被支持（可新增 pdf_style）。为避免写入错误数据，已跳过。")
            conn.commit()
            return 0, 0
    else:
        text = decode_html(data)
        if mode == "vistalon":
            records = list(catalogues.vistalon(html_tables(text)))
        elif mode == "suprene":
            records = list(catalogues.suprene(html_tables(text)))
        elif mode == "html_table":
            records = extract_html_table(
                text, supplier=supplier, region=src.get("region"),
                default_diene=src.get("default_diene"))
        elif mode == "single_product":
            records = extract_single_product(text, supplier=supplier, region=src.get("region"))

    rows_found = len(records)
    saved = 0
    for rec in records:
        cell = rec.pop("_cell_text", "")
        note = rec.get("note")
        key = db.upsert_grade(conn, rec)
        # 逐字段记录观测，保留原文片段，便于人工回溯
        for field in db.OBSERVED_FIELDS:
            val = rec.get(field)
            if val is None:
                continue
            db.add_observation(conn, grade_key=key, source_id=sid, field=field,
                               value_text=str(val), value_num=val if isinstance(val, (int, float)) else None,
                               page_ref=src.get("doc_date") or "", snippet=cell)
        db.add_observation(conn, grade_key=key, source_id=sid, field="row_text",
                           value_text=cell, page_ref=src.get("doc_date") or "", snippet=cell)
        if note:
            db.add_observation(conn, grade_key=key, source_id=sid, field="note",
                               value_text=note, snippet=cell)
        saved += 1

    db.refresh_source_counts(conn)
    status_tag = "ok" if saved else "parse_empty"
    db.log_crawl(conn, url, status_tag, msg, rows_found, saved)
    conn.commit()
    return rows_found, saved


if __name__ == "__main__":
    # 直接运行时等价于：python -m epdm.cli crawl <额外参数>
    from . import cli

    raise SystemExit(cli.main(["crawl", *sys.argv[1:]]))
