# -*- coding: utf-8 -*-
"""使用建议生成器（规则引擎）。

为什么用规则而不是大模型直接写：
选材建议必须"可复现、可审计"。每条建议都对应一个明确的物性判据，
用户看到建议时能立刻知道"这是根据哪个数字推出来的"。
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple


def _g(g, k, default=None):
    v = g.get(k)
    return default if v is None else v


def analyse(g: Dict) -> Dict[str, List[str]]:
    """返回 {小节名: [建议条目]}。"""
    out: Dict[str, List[str]] = {}

    e = _g(g, "ethylene_wt")
    dt = _g(g, "diene_type")
    dw = _g(g, "diene_wt")
    mv = _g(g, "mooney_value")
    ml = _g(g, "mooney_ml")
    temp = _g(g, "mooney_temp")
    oil = _g(g, "oil_phr")
    form = _g(g, "form")
    mclass = _g(g, "material_class", "EPDM")

    # ---------------- 1. 材料定位
    pos: List[str] = []
    if mclass and "EPM" in mclass and "EPDM" not in mclass:
        pos.append("这是二元 EPM（无第三单体）：主链与侧基均饱和，耐候/耐臭氧最好，"
                   "但**不能用硫黄硫化**，只能用过氧化物或辐照交联。")
    else:
        pos.append(f"三元 EPDM，第三单体为 {dt or '未披露'}"
                   f"{'，含量约 ' + format(dw, 'g') + ' wt%' if dw is not None else '（含量未披露）'}。")
    if e is not None:
        if e >= 68:
            pos.append(f"乙烯 {e:g} wt% 偏高：可结晶乙烯序列多，生胶强度、挺性和抗塌陷好，"
                       "但低温柔顺性下降、混炼生热大，注意加工温度窗口。")
        elif e >= 58:
            pos.append(f"乙烯 {e:g} wt% 属中高区间：强度与柔顺性较均衡，是通用基体的典型区间。")
        else:
            pos.append(f"乙烯 {e:g} wt% 偏低：链段更无规、结晶倾向小，柔软低温好，"
                       "但生胶强度与挤出挺性较弱，配方上常需填料补强。")
    out["材料定位"] = pos

    # ---------------- 2. 硫化体系
    cur: List[str] = []
    if dt == "NONE":
        cur.append("无残余双键 → 必须过氧化物（如 DCP）或辐照交联；硫黄体系无效。")
    elif dt == "ENB":
        if dw is None:
            cur.append("ENB 含量未披露：先向供应方确认第三单体含量与适用硫化体系，"
                       "拿到 TDS 后复核。")
        elif dw >= 7:
            cur.append(f"ENB {dw:g} wt% 偏高：硫化速度快、交联密度易做高，压缩永久变形好；"
                       "但**焦烧安全期短**，混炼排胶温度和硫化体系（促进剂用量）要收紧。")
        elif dw >= 3:
            cur.append(f"ENB {dw:g} wt% 中等：硫黄硫化与过氧化物硫化都可行，工艺窗口较宽。")
        elif dw >= 1:
            cur.append(f"ENB {dw:g} wt% 偏低：硫黄硫化速度慢、交联密度偏低，"
                       "建议过氧化物体系为主，或提高促进剂/延长硫化时间。")
        else:
            cur.append(f"ENB {dw:g} wt% 极低：几乎只适合过氧化物硫化；硫黄体系难以建立有效网络。")
    elif dt == "DCPD":
        cur.append("DCPD 型：残余双键反应活性与 ENB 不同，硫黄硫化速度通常偏慢，"
                   "**不能按等含量直接替换 ENB 牌号**。")
    elif dt == "VNB":
        cur.append("VNB 型：侧基末端乙烯基在过氧化物体系中效率高，可在同等网络下减少过氧化物用量。")
    else:
        cur.append("第三单体类型未知：先确认是 ENB / DCPD / VNB，再定硫化体系——"
                   "这一步不能靠猜。")
    cur.append("绝缘研究先固定一套基准配方，实测硫化曲线和焦烧时间。再按硫化程度及挥发物验证调整工艺。")
    out["硫化与配方"] = cur

    # ---------------- 3. 加工
    proc: List[str] = []
    if mv is None:
        proc.append("门尼黏度缺失：无法判断混炼负荷，建议先索取 TDS 或做一次 ML 测试。")
    elif ml != "1+4" or temp != 125:
        proc.append(f"门尼 {mv:g} MU，ML 条件 {ml or '待核'}，温度 {temp if temp is not None else '待核'}。请按 125℃ ML(1+4) 补测后比较混炼负荷。")
    else:
        cond = f"（{ml or '条件未知'}{'，' + str(int(temp)) + '℃' if temp else ''}）"
        if mv >= 75:
            proc.append(f"门尼 {mv:g} MU{cond} 偏高：混炼/挤出负荷大，"
                        "建议先测混炼扭矩、料温和焦烧时间，确认加工窗口。")
        elif mv >= 45:
            proc.append(f"门尼 {mv:g} MU{cond} 中等：常规密炼机/开炼机即可，工艺窗口较宽。")
        elif mv >= 20:
            proc.append(f"门尼 {mv:g} MU{cond} 偏低：流动性好、易混炼，"
                        "但胶料挺性差，成型（尤其是挤出/传递模压）时注意塌陷与气泡。")
        else:
            proc.append(f"门尼 {mv:g} MU{cond} 较低：确认供货形态，并测实际配方流动性与成型挺性。")
    if form:
        proc.append(f"供货形态：{form}。" + {
            "颗粒": "颗粒料便于自动称量与连续混炼，但需防结块。",
            "易碎胶包": "易碎胶包开封后易碎散，投料前注意除屑与仓储压实。",
            "液体": "液体胶需专用泵送/计量，注意温度对黏度的影响。",
        }.get(form, "胶包需破胶，注意批次间门尼波动。"))
    out["加工工艺"] = proc

    # ---------------- 4. 充油
    oilsec: List[str] = []
    if oil is None:
        oilsec.append("充油量未披露（原表空白**不等于** 0）：做配方时必须先确认，"
                      "否则有效橡胶含量和硬度都会算错。")
    elif oil == 0:
        oilsec.append("非充油牌号：配方自由度大，油可后加；做基础研究时推荐优先用非充油基体，"
                      "可减少一个未知变量。")
    else:
        oilsec.append(f"已充油 {oil:g} phr：折算有效橡胶含量约 "
                      f"{100 / (100 + oil) * 100:.0f}%，配方计算与成本核算都要按这个基准扣减。"
                      "充油牌号分散性好、混炼快，但油品类型与迁移性会影响电性能与长期老化。")
    out["充油与配方换算"] = oilsec

    # ---------------- 5. 绝缘/电缆附件专项
    ins: List[str] = []
    ins.append("绝缘用途优先关注：体积电导率（同温度/场强/时间下比较）、空间电荷、"
               "直流击穿、界面击穿，而不是只看拉伸强度。")
    if dt in ("ENB", "DCPD", "VNB") and dw is not None:
        ins.append("将第三单体差异设为对照变量，记录交联程度和脱气条件，再比较电导、空间电荷和击穿。")
    if e is not None and e >= 68:
        ins.append(f"乙烯 {e:g} wt% 较高：晶区在接近熔融温区会削弱尺寸稳定性与介电响应的一致性，"
                   "高温工况要结合 DSC（Tm、结晶度）一起评估。")
    ins.append("采用带护环电极测体积电导，采用 PEA 测空间电荷，并测 XLPE/EPDM 界面击穿。")
    ins.append("与 XLPE 复合成型时，硅脂/硅油涂层会显著改变界面电荷与击穿电压，"
               "涂层选择要和本体材料一起定，不能只优化胶料。")
    out["绝缘与电缆附件注意事项"] = ins

    # ---------------- 6. 采购与验证
    buy: List[str] = []
    missing = _g(g, "missing", "")
    if missing:
        buy.append(f"库内仍缺字段：{missing}。下单前务必索取**原厂 TDS + 本批次 COA**。")
    if _g(g, "conflict"):
        buy.append(f"存在来源冲突：{g.get('conflict')}。以原厂现行 TDS 为准，历史论文数据不能当出厂规格。")
    conf = _g(g, "confidence")
    if conf is not None and conf < 0.7:
        buy.append(f"当前记录完整度仅 {conf:.2f}，结论仅供参考，不宜直接用于设计定型。")
    buy.append("建议的最小验证组合：门尼（同条件）→ 硫化曲线（t90/焦烧）→ 交联密度 → "
               "体积电导（目标温度/场强）→ 击穿。五个数据齐了再谈“选它”。")
    out["采购与验证清单"] = buy

    return out


def render(g: Dict) -> str:
    blocks = analyse(g)
    lines = [f"==== 使用建议：{g.get('grade')}（{g.get('brand') or g.get('supplier') or '—'}）===="]
    for sec, items in blocks.items():
        lines.append(f"\n[{sec}]")
        for it in items:
            lines.append(f"  · {it}")
    return "\n".join(lines)
