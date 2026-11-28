# -*- coding: utf-8 -*-
"""字段归一化与解析。

这一层的职责：把网页表格里的各种"人写的写法"变成结构化数值，并且
**绝不猜**。凡是无法确定的，返回 None，并在 note 里留下说明。

典型输入：
    "67 wt%"            -> 67.0
    "60 MU；ML(1+4)，125°C" -> mooney 60, ml "1+4", temp 125
    "充油100 phr"        -> oil 100
    "ENB；4.9 wt%"       -> diene ENB, 4.9
"""
from __future__ import annotations

import re
from typing import Optional, Tuple

# ---------------------------------------------------------------- 数字抽取

_NUM = re.compile(r"[-+]?\d+(?:\.\d+)?")


def first_number(text: Optional[str]) -> Optional[float]:
    """取文本中的第一个数字。注意 'ML(1+4)' 会被误取为 1，所以调用前应先剥离 ML 段。"""
    if not text:
        return None
    m = _NUM.search(str(text))
    return float(m.group()) if m else None


def _strip_mooney_tokens(text: str) -> str:
    """把 ML(1+4)、ML 1+8、MU、门尼 等标记去掉，避免误取 1 / 4 / 8。"""
    t = str(text)
    t = re.sub(r"ML\s*[\(（]?\s*\d\s*\+\s*\d\s*[\)）]?", " ", t, flags=re.I)
    t = re.sub(r"\bMU\b", " ", t, flags=re.I)
    t = re.sub(r"门尼|Mooney", " ", t, flags=re.I)
    return t


# ---------------------------------------------------------------- 含量解析

_WT = r"(?:wt\.?\s*%|质量分数|%|％)"


def parse_percent(text: Optional[str]) -> Optional[float]:
    """解析 '67 wt%' / '4.9%' / '55.0' 这类含量。返回百分数数值（不除 100）。"""
    if text is None:
        return None
    t = str(text).strip()
    if t in ("", "-", "—", "–", "/", "n/a", "N/A", "NA"):
        return None
    m = re.search(r"(\d+(?:\.\d+)?)\s*" + _WT, t)
    if m:
        return float(m.group(1))
    # 没有百分号的纯数字，仅在整格就是数字时才接受
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*", t)
    if m:
        return float(m.group(1))
    return None


_DIENE_TYPES = [
    ("ENB", re.compile(r"\bENB\b|亚乙基降冰片烯|乙叉降冰片烯", re.I)),
    ("DCPD", re.compile(r"\bDCPD\b|双环戊二烯", re.I)),
    ("VNB", re.compile(r"\bVNB\b|乙烯基降冰片烯", re.I)),
    ("HD", re.compile(r"\b1,4-HD\b|\bHD\b", re.I)),
]


def parse_diene(text: Optional[str]) -> Tuple[Optional[str], Optional[float]]:
    """从一格文本中同时抽第三单体类型和含量。

    'ENB；4.9 wt%' -> ('ENB', 4.9)
    '无（EPM）'    -> ('NONE', None)
    '9.3 wt%'      -> (None, 9.3)   # 类型交给人/其他列判断
    """
    if text is None:
        return None, None
    t = str(text).strip()
    if t in ("", "-", "—", "–", "/"):
        return None, None
    dtype = None
    for name, pat in _DIENE_TYPES:
        if pat.search(t):
            dtype = name
            break
    if dtype is None and re.search(r"EPM|二元", t, re.I):
        dtype = "NONE"
    val = parse_percent(t)
    if val is None and dtype:
        # '3.1 DCPD' 这类"数值在前、类型在后且无百分号"的写法
        val = first_number(re.sub(r"[A-Za-z]", " ", t))
    return dtype, val


_MOONEY = re.compile(r"ML\s*[\(（]?\s*(\d)\s*\+\s*(\d)\s*[\)）]?", re.I)
_TEMP = re.compile(r"(\d{2,3})\s*(?:°\s*C|℃|C\b)")


def parse_mooney(text: Optional[str]) -> Tuple[Optional[float], Optional[str], Optional[float], str]:
    """返回 (门尼值, '1+4'|'1+8'|None, 温度|None, 备注)。"""
    if text is None:
        return None, None, None, ""
    t = str(text).strip()
    if t in ("", "-", "—", "–", "/"):
        return None, None, None, ""
    note = ""
    ml = None
    m = _MOONEY.search(t)
    if m:
        ml = f"{m.group(1)}+{m.group(2)}"
    temp = None
    mt = _TEMP.search(t)
    if mt:
        temp = float(mt.group(1))
    val = first_number(_strip_mooney_tokens(t))
    if val is None and "Brookfield" in t:
        note = "该来源报告布鲁克菲尔德黏度而非门尼黏度"
    return val, ml, temp, note


_OIL = re.compile(r"(\d+(?:\.\d+)?)\s*phr", re.I)
_NON_OIL = re.compile(r"非充油|non[-\s]?oil|不含油|未充油", re.I)


def parse_oil(text: Optional[str]) -> Tuple[Optional[float], str]:
    """充油量。返回 (phr, note)。

    关键约定：**空白/横杠不是 0**。只有来源明确写 '非充油' 或 '0 phr' 才返回 0。
    """
    if text is None:
        return None, ""
    t = str(text).strip()
    if t in ("", "-", "—", "–", "/"):
        return None, "充油量未披露（原表空白或横杠，不视为 0）"
    if _NON_OIL.search(t):
        return 0.0, "来源明确声明非充油"
    m = _OIL.search(t)
    if m:
        return float(m.group(1)), ""
    if re.search(r"充油", t):
        return None, "来源写'充油'但未给数值"
    return None, ""


_DENSITY = re.compile(r"(\d\.\d{2,3})\s*(?:g\s*/\s*cm|kg\s*/\s*dm)", re.I)


def parse_density(text: Optional[str]) -> Optional[float]:
    if not text:
        return None
    m = _DENSITY.search(str(text))
    return float(m.group(1)) if m else None


_FORM_RULES = [
    ("颗粒", re.compile(r"颗粒|pellet|granul|crumb", re.I)),
    ("易碎胶包", re.compile(r"易碎胶包|friable|bale.*friable|crumbled bale", re.I)),
    ("液体", re.compile(r"液体|liquid|液态", re.I)),
    ("胶包", re.compile(r"胶包|bale|block", re.I)),
]


def parse_form(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    for name, pat in _FORM_RULES:
        if pat.search(str(text)):
            return name
    return None


_MWD_RULES = [
    ("双峰", re.compile(r"双峰|bimodal", re.I)),
    ("窄", re.compile(r"窄|narrow", re.I)),
    ("宽", re.compile(r"宽|broad", re.I)),
    ("中等", re.compile(r"中等|medium", re.I)),
]


def parse_mwd(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    for name, pat in _MWD_RULES:
        if pat.search(str(text)):
            return name
    return None


# ---------------------------------------------------------------- 牌号与厂家

_TM = re.compile(r"[®™©]")


def clean_grade(raw: str) -> str:
    """清理牌号原文：去商标符、合并空白、去掉脚注上标字母。"""
    t = _TM.sub("", str(raw)).strip()
    t = re.sub(r"[\u1d43\u1d47\u1d9c\u1d48\u1d49\u02b0]", "", t)  # 上标 a b c d e h
    t = re.sub(r"\s+", " ", t)
    return t


def grade_key(supplier: Optional[str], grade: str) -> str:
    """归一化唯一键：厂家+牌号，去掉所有非字母数字。

    不同厂家可能共用牌号数字（如 4045M），因此必须带厂家前缀，否则会错误合并。
    """
    s = "".join(c for c in (supplier or "UNKNOWN").upper() if c.isalnum())
    g = "".join(c for c in clean_grade(grade).upper() if c.isalnum())
    return f"{s}|{g}"


_SUPPLIER_RULES = [
    ("Dow", re.compile(r"\bDOW\b|NORDEL|陶氏", re.I)),
    ("ARLANXEO", re.compile(r"ARLANXEO|KELTAN|阿朗新科", re.I)),
    ("Mitsui Chemicals", re.compile(r"MITSUI|三井化学|EPT\b", re.I)),
    ("ExxonMobil", re.compile(r"EXXON|VISTALON|埃克森", re.I)),
    ("Lion Elastomers", re.compile(r"LION|ROYALENE|TRILENE", re.I)),
    ("Kumho Polychem", re.compile(r"KUMHO|KEP\b|锦湖", re.I)),
    ("Sumitomo Chemical", re.compile(r"SUMITOMO|ESPRENE|住友", re.I)),
    ("ENEOS Materials", re.compile(r"ENEOS|JSR\b", re.I)),
    ("PetroChina Jilin", re.compile(r"吉林石化|JILIN|中国石油吉林", re.I)),
    ("Sinopec Mitsui", re.compile(r"中石化三井|上海中石化三井", re.I)),
]


def guess_supplier(*texts: Optional[str]) -> Optional[str]:
    blob = " ".join(t for t in texts if t)
    for name, pat in _SUPPLIER_RULES:
        if pat.search(blob):
            return name
    return None


def material_class(diene_type: Optional[str], oil_phr: Optional[float], form: Optional[str],
                   diene_wt: Optional[float]) -> str:
    if diene_type == "NONE" or (diene_type is None and diene_wt == 0):
        return "EPM"
    if form == "液体":
        return "EPDM(液体)"
    if oil_phr and oil_phr > 0:
        return "EPDM(充油)"
    return "EPDM"


def is_epdm_row(text: str) -> bool:
    """判断一行是否真的在讲 EPDM/EPM，避免把页脚、导航当作数据。"""
    t = str(text)
    if re.search(r"EPDM|EPM|乙丙橡胶|ethylene\s*propylene", t, re.I):
        return True
    # 表格行本身不含关键词时，由表头判定（调用方处理）
    return False
