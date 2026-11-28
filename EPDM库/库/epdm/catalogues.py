"""原厂目录的专用解析器。只接收已核对的列和单位。"""
import re


def number(text):
    return float(text) if re.fullmatch(r"\d+(?:\.\d+)?", text) else None


def suprene(tables):
    for table in tables:
        if len(table) < 3 or table[1] != ["100℃", "125℃", "150℃"] or not table[0][0] == "牌号":
            continue
        for row in table[2:]:
            if len(row) != 9 or not re.fullmatch(r"S[\w-]+", row[0]):
                continue
            oil = number(row[6])
            rec = dict(grade="SUPRENE "+row[0], brand="SUPRENE", supplier="SK geo centric",
                       region="CN", material_class="EPDM(充油)" if oil else "EPDM",
                       oil_phr=oil, ethylene_wt=number(row[4]), diene_wt=number(row[5].split()[0]),
                       application=row[7], _cell_text=" | ".join(row))
            if "2)" in row[5]:
                rec["note"] = "二烯总量包含 0.7 wt% DCPD；该总量不用于 ENB 专项筛选。"
            elif "ENB" in row[8]:
                rec["diene_type"] = "ENB"
            for temperature, value in zip((100,125,150),row[1:4]):
                # 括号为辅助值，采用未加括号的主测值；脚注 1 指定 ML(1+8)。
                if re.fullmatch(r"\d+(?:\s+1\))?", value):
                    rec.update(mooney_temp=temperature, mooney_value=float(value.split()[0]),
                               mooney_ml="1+8" if "1)" in value else "1+4")
                    break
            yield rec


def mitsui_4045m(text):
    if not re.search(r"三井EPT\s+4045M", text):
        return
    patterns = [r"ML\(1\+4\)100℃\s+ASTM D 1646\s+(\d+)", r"エチレン\s+ASTM D 3900\s+([\d.]+)",
                r"ジエン\s+ASTM D 6047\s+([\d.]+)"]
    matches = [re.search(pattern, text) for pattern in patterns]
    if all(matches) and re.search(r"ジエン種\s+ENB", text):
        mv, eth, diene = [float(m[1]) for m in matches]
        yield dict(grade="4045M", supplier="Mitsui Chemicals", brand="Mitsui Chemicals", region="JP",
                   material_class="EPDM", ethylene_wt=eth, diene_type="ENB", diene_wt=diene,
                   mooney_value=mv, mooney_ml="1+4", mooney_temp=100,
                   oil_phr=0 if "非油展" in text else None,
                   note="原厂 TDS 标注长链支化。" if "長鎖分岐" in text else None,
                   _cell_text=" | ".join(" ".join(m[0].split()) for m in matches)+" | "+
                   " ".join(w for w in ("長鎖分岐","非油展") if w in text))


def vistalon(tables):
    for table in tables:
        if not table or not {"乙烯成份 (wt%)", "亚乙基-降冰片烯含量 (wt%)", "门尼粘度 (MU)", "通用符号", "市场"} <= set(table[0]):
            continue
        for row in table[1:]:
            if len(row) != len(table[0]) or not re.fullmatch(r"Vistalon™ \w+", row[0]):
                continue
            cells = dict(zip(table[0], row))
            kind = cells["通用符号"]
            if kind not in {"EPDM", "EPM"}:
                continue
            diene = number(cells["亚乙基-降冰片烯含量 (wt%)"])
            rec = dict(grade=row[0].replace("™", ""), supplier="ExxonMobil", brand="ExxonMobil",
                       region="CN", material_class=kind, ethylene_wt=number(cells["乙烯成份 (wt%)"]),
                       diene_wt=diene, diene_type="ENB" if diene is not None else ("NONE" if kind=="EPM" else None),
                       application=None if cells["市场"]=="-" else cells["市场"], _cell_text=" | ".join(row))
            m = re.fullmatch(r"([\d.]+) \(ML (1\+[48]), 257°F\)", cells["门尼粘度 (MU)"])
            if m:
                rec.update(mooney_value=float(m[1]), mooney_ml=m[2], mooney_temp=125)
            yield rec


def eneos(text):
    if not all(label in text for label in ("ML(1+4)", "ENB", "Ethylene", "(PHR)")):
        return
    grade = None
    for line in text.splitlines():
        match = re.search(r"\b(EP [A-Z]?\d+[A-Z]*(?:[∕/]\w+)?)\b", line)
        if match:
            grade = match[1]
            line = line[match.end():]
        props = re.search(r"\b([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+(Bale|Friable|Crumb)\b", line)
        if grade and props:
            enb, eth, mv, oil = map(float, props.groups()[:4])
            yield dict(grade=grade, supplier="ENEOS Materials", brand="ENEOS Materials", region="JP",
                       material_class="EPDM(充油)" if oil else "EPDM", diene_type="ENB", diene_wt=enb,
                       ethylene_wt=eth, mooney_value=mv, mooney_ml="1+4", mooney_temp=125,
                       oil_phr=oil, _cell_text=grade+" | "+line.strip())
            grade = None


def versalis(text):
    if "TER 6235" not in text:
        return
    labels = [r"Mooney Viscosity ML 1\+4\(125\s*°C\)\s+MU", r"Propylene content\s+% wt", r"ENB content\s+% wt", r"Oil content\s+% wt"]
    matches = [re.search(label+r"\s+([\d.,]+)", text, re.I) for label in labels]
    if all(matches):
        mv, prop, enb, oil = [float(m[1].replace(",", ".")) for m in matches]
        yield dict(grade="Dutral TER 6235", supplier="Versalis", brand="Dutral", region="EU",
                   material_class="EPDM(充油)", propylene_wt=prop, diene_type="ENB", diene_wt=enb,
                   mooney_value=mv, mooney_ml="1+4", mooney_temp=125,
                   note=f"丙烯与 ENB 按聚合物基体质量计。油占产品 {oil:g} wt%，未换算 phr。",
                   _cell_text=" | ".join(" ".join(m[0].split()) for m in matches))
