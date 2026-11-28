# -*- coding: utf-8 -*-
"""检索与选型打分。

两条路径：
  1) 精确定位  —— 按牌号/厂家/地区直接查（"Keltan 5470C 是多少"）。
  2) 条件选型  —— 给定目标结构参数（乙烯、ENB、门尼、充油、第三单体类型），
                  在库里做"距离 + 覆盖度"的加权排序，并输出每个维度的得分来源。

打分不是"材料好坏"排序，而是"与你给定的目标有多接近、数据有多全"。
所有分数都可以被拆开解释，这是选型工具能不能被信任的关键。
"""
from __future__ import annotations

import math
import re
import sqlite3
from typing import Dict, List, Optional, Sequence, Tuple

# 默认权重：结构组成 > 门尼 > 充油；用户可覆盖
DEFAULT_WEIGHTS = {
    "ethylene": 1.0,
    "diene": 1.2,      # 第三单体直接决定硫化体系，权重最高
    "mooney": 0.8,
    "oil": 0.6,
    "application": 0.7,
    "completeness": 0.5,
}

# 每一维的默认容差：在这个范围内视为"基本命中"
DEFAULT_TOL = {
    "ethylene": 6.0,   # wt%
    "diene": 2.0,      # wt%
    "mooney": 15.0,    # MU
    "oil": 40.0,       # phr
}

MISSING_SCORE = 0.35   # 数据缺失时的保守得分（不给满分，也不判死）


def _row_score(value: Optional[float], target: Optional[float], tol: float) -> Tuple[float, str]:
    if target is None:
        return 0.0, "未指定"
    if value is None:
        return MISSING_SCORE, "库内缺失该字段"
    d = abs(float(value) - float(target))
    s = max(0.0, 1.0 - d / tol)
    if d <= tol * 0.25:
        tag = "高度吻合"
    elif d <= tol:
        tag = "可接受"
    else:
        tag = "偏离较大"
    return s, f"目标 {target:g} / 实际 {value:g}，偏差 {d:g}（{tag}）"


def _text_hit(text: Optional[str], tokens: Sequence[str]) -> Tuple[float, str]:
    if not tokens or not text:
        return 0.0, ""
    t = text.lower()
    hits = [k for k in tokens if k.lower() in t]
    if not hits:
        return 0.0, ""
    return min(1.0, 0.6 + 0.2 * len(hits)), "应用描述命中：" + "、".join(hits)


def build_query_sql(filters: Dict) -> Tuple[str, List]:
    where, args = ["1=1"], []
    if filters.get("brands"):
        brands = filters["brands"]
        where.append(f"brand IN ({','.join('?' for _ in brands)})")
        args.extend(brands)
    if filters.get("brand"):
        where.append("brand LIKE ?")
        args.append(f"%{filters['brand']}%")
    if filters.get("supplier"):
        where.append("supplier LIKE ?")
        args.append(f"%{filters['supplier']}%")
    if filters.get("region"):
        where.append("region = ?")
        args.append(filters["region"])
    if filters.get("diene_type"):
        where.append("diene_type = ?")
        args.append(filters["diene_type"])
    if filters.get("material_class"):
        where.append("material_class LIKE ?")
        args.append(f"%{filters['material_class']}%")
    if filters.get("ethylene_min") is not None:
        where.append("ethylene_wt >= ?")
        args.append(filters["ethylene_min"])
    if filters.get("ethylene_max") is not None:
        where.append("ethylene_wt <= ?")
        args.append(filters["ethylene_max"])
    if filters.get("diene_min") is not None:
        where.append("diene_wt >= ?")
        args.append(filters["diene_min"])
    if filters.get("diene_max") is not None:
        where.append("diene_wt <= ?")
        args.append(filters["diene_max"])
    if filters.get("mooney_min") is not None or filters.get("mooney_max") is not None:
        where.extend(("mooney_ml = '1+4'", "mooney_temp = ?"))
        args.append(filters.get("mooney_temp_pref", 125.0))
    if filters.get("mooney_min") is not None:
        where.append("mooney_value >= ?")
        args.append(filters["mooney_min"])
    if filters.get("mooney_max") is not None:
        where.append("mooney_value <= ?")
        args.append(filters["mooney_max"])
    if filters.get("oil_free"):
        # "排除充油"：未披露的也保留（未披露不等于充油，但也不能假定为 0）
        where.append("(oil_phr IS NULL OR oil_phr = 0) AND COALESCE(material_class,'') NOT LIKE '%充油%'")
    if filters.get("oil_zero"):
        # "仅明确非充油"：只认来源明确写了 0 / 非充油的
        where.append("(oil_phr IS NOT NULL AND oil_phr = 0)")
    if filters.get("oil_oiled"):
        where.append("(oil_phr > 0 OR material_class LIKE '%充油%')")
    if filters.get("oil_max") is not None:
        where.append("(oil_phr IS NOT NULL AND oil_phr <= ?)")
        args.append(filters["oil_max"])
    if filters.get("keyword"):
        where.append("(grade LIKE ? OR brand LIKE ? OR supplier LIKE ? OR application LIKE ? "
                     "OR note LIKE ? OR material_class LIKE ?)")
        k = f"%{filters['keyword']}%"
        args += [k, k, k, k, k, k]
    if filters.get("exclude_epm"):
        where.append("material_class <> 'EPM'")
    return " AND ".join(where), args


def search(conn: sqlite3.Connection, *, target_ethylene: Optional[float] = None,
           target_diene: Optional[float] = None, target_mooney: Optional[float] = None,
           target_oil: Optional[float] = None, diene_type: Optional[str] = None,
           applications: Optional[Sequence[str]] = None, weights: Optional[Dict[str, float]] = None,
           tol: Optional[Dict[str, float]] = None, top: int = 10,
           mooney_temp_pref: float = 125.0,
           candidate_pool: int = -1, **filters) -> List[Dict]:
    """条件选型。返回按总分降序的候选列表，每项带 breakdown 供解释。"""
    w = dict(DEFAULT_WEIGHTS)
    if weights:
        w.update(weights)
    T = dict(DEFAULT_TOL)
    if tol:
        T.update(tol)

    if diene_type:
        filters["diene_type"] = diene_type.upper()

    filters["mooney_temp_pref"] = mooney_temp_pref
    sql_where, args = build_query_sql(filters)
    rows = conn.execute(f"SELECT * FROM grade WHERE {sql_where} ORDER BY grade_key LIMIT ?", args + [candidate_pool]
                        ).fetchall()

    out: List[Dict] = []
    for r in rows:
        r = dict(r)
        details: Dict[str, Dict] = {}

        s_e, why_e = _row_score(r.get("ethylene_wt"), target_ethylene, T["ethylene"])
        details["ethylene"] = {"score": s_e, "why": why_e, "weight": w["ethylene"]}

        s_d, why_d = _row_score(r.get("diene_wt"), target_diene, T["diene"])
        if diene_type and (r.get("diene_type") == diene_type.upper()):
            s_d = min(1.0, s_d + 0.15)
            why_d += "；第三单体类型匹配"
        elif diene_type:
            s_d *= 0.5
            why_d += "；第三单体类型不匹配（-50%）"
        details["diene"] = {"score": s_d, "why": why_d, "weight": w["diene"]}

        s_m, why_m = _row_score(r.get("mooney_value"), target_mooney, T["mooney"])
        if target_mooney is not None and (
            r.get("mooney_ml") != "1+4" or r.get("mooney_temp") != mooney_temp_pref
        ):
            s_m = 0.0
            why_m = f"缺少同条件门尼（ML(1+4)、{mooney_temp_pref:g}℃），本维不计分"
        details["mooney"] = {"score": s_m, "why": why_m, "weight": w["mooney"]}

        s_o, why_o = _row_score(r.get("oil_phr"), target_oil, T["oil"])
        details["oil"] = {"score": s_o, "why": why_o or "未指定充油目标", "weight": w["oil"]}

        s_a, why_a = _text_hit(r.get("application") or r.get("note"), applications or [])
        details["application"] = {"score": s_a, "why": why_a or "无应用关键词", "weight": w["application"]}

        comp = float(r.get("confidence") or 0.0)
        details["completeness"] = {"score": comp,
                                   "why": f"字段完整度 {comp:.2f}；缺失：{r.get('missing') or '无'}",
                                   "weight": w["completeness"]}

        wsum = sum(v["weight"] for v in details.values())
        total = sum(v["score"] * v["weight"] for v in details.values()) / wsum if wsum else 0.0

        out.append({"grade": r, "score": round(total, 4), "breakdown": details})

    out.sort(key=lambda x: (-x["score"], -(x["grade"].get("confidence") or 0)))

    return out[:top]


def describe(res: Dict) -> str:
    """把一条结果渲染成可读的多行说明。"""
    g = res["grade"]
    lines = [
        f"  {g['grade']}  |  {g.get('brand') or g.get('supplier') or '—'}"
        f"  |  评分 {res['score']:.3f}",
        f"     乙烯 {_fmt(g.get('ethylene_wt'), 'wt%')} · "
        f"第三单体 {g.get('diene_type') or '—'} {_fmt(g.get('diene_wt'), 'wt%')} · "
        f"门尼 {_fmt(g.get('mooney_value'), 'MU')}"
        f"{' ML(' + g['mooney_ml'] + ')' if g.get('mooney_ml') else ''}"
        f"{'@' + str(int(g['mooney_temp'])) + '℃' if g.get('mooney_temp') else ''} · "
        f"充油 {_fmt(g.get('oil_phr'), 'phr', zero_text='非充油')} · "
        f"形态 {g.get('form') or '—'}",
    ]
    if g.get("application"):
        lines.append(f"     应用：{g['application'][:110]}")
    for k, v in res["breakdown"].items():
        if v["why"] != "未指定":
            lines.append(f"     - {k}: {v['score']:.2f} × {v['weight']:.1f} — {v['why']}")
    if g.get("conflict"):
        lines.append(f"     ! 冲突：{g['conflict'][:120]}")
    return "\n".join(lines)


def _fmt(v, unit: str, zero_text: str = "—") -> str:
    if v is None:
        return "（未披露）"
    if v == 0 and zero_text != "—":
        return zero_text
    return f"{v:g} {unit}"


def nearest(conn: sqlite3.Connection, key_or_name: str, top: int = 5,
            exclude_same_supplier: bool = False) -> List[Dict]:
    """找一个牌号的"最近邻"——用于寻找替代料。"""
    from .db import get_grade
    row = get_grade(conn, key_or_name)
    if row is None:
        return []
    base = dict(row)
    rows = [dict(r) for r in conn.execute("SELECT * FROM grade").fetchall()]
    scored = []
    for r in rows:
        if r["grade_key"] == base["grade_key"]:
            continue
        if exclude_same_supplier and r.get("supplier") == base.get("supplier"):
            continue
        d = 0.0
        n = 0
        for f, tol in (("ethylene_wt", 12), ("diene_wt", 4), ("mooney_value", 30)):
            a, b = base.get(f), r.get(f)
            if a is None or b is None:
                continue
            if f == "mooney_value" and (
                not base.get("mooney_ml") or base.get("mooney_temp") is None
                or base["mooney_ml"] != r.get("mooney_ml")
                or base["mooney_temp"] != r.get("mooney_temp")
            ):
                continue
            d += (abs(a - b) / tol) ** 2
            n += 1
        if n == 0:
            continue
        if base.get("diene_type") and r.get("diene_type") and base["diene_type"] != r["diene_type"]:
            d += 0.8
        if base.get("oil_phr") is not None and r.get("oil_phr") is not None:
            d += (abs(base["oil_phr"] - r["oil_phr"]) / 80) ** 2
        scored.append((math.sqrt(d), r))
    scored.sort(key=lambda x: x[0])
    return [{"grade": r, "distance": round(d, 3)} for d, r in scored[:top]]
