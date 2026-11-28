# -*- coding: utf-8 -*-
"""命令行入口。

常用：
    python -m epdm.cli init                       # 建库
    python -m epdm.cli seed <xlsx>                # 导入本地已核对数据
    python -m epdm.cli crawl --all                # 联网增量抓取
    python -m epdm.cli stats
    python -m epdm.cli show "Keltan 5470C"
    python -m epdm.cli find --ethylene 67 --diene 4.9 --mooney 60 --diene-type ENB --top 8
    python -m epdm.cli near "NORDEL IP 4760P"
    python -m epdm.cli advise "Keltan 5470C"
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Dict, List, Optional

# 直接 `python epdm/cli.py ...` 时补全包名，避免相对导入失败
if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    __package__ = os.path.basename(os.path.dirname(os.path.abspath(__file__)))

from . import advise as AD
from . import crawl as CR
from . import db
from . import search as SE
from . import seed as SD


def _print_kv(row: Dict, keys: Optional[List[str]] = None) -> None:
    for k, v in row.items():
        if keys and k not in keys:
            continue
        if v is None or v == "":
            continue
        print(f"  {k:16s}: {v}")


def cmd_init(a) -> None:
    conn = db.connect(a.db)
    print(f"数据库已就绪：{os.path.abspath(a.db)}")


def cmd_seed(a) -> None:
    conn = db.connect(a.db)
    res = SD.load(a.path, a.db)
    print(f"导入完成：读到 {res['rows']} 行，写入 {res['saved']} 个牌号")


def cmd_crawl(a) -> None:
    conn = db.connect(a.db)
    from .sources import configured
    sources = configured(conn)
    if a.only:
        keys = [k.lower() for k in a.only.split(",") if k.strip()]
        todo = [s for s in sources if any(k in s["name"].lower() or k in s["url"].lower() for k in keys)]
    else:
        todo = sources

    if a.offline and a.no_cache:
        raise SystemExit("--offline 与 --no-cache 只能使用其一")
    print(f"待抓取源：{len(todo)} 个（缓存={not a.no_cache}，遵循 robots={not a.ignore_robots}）")
    first_log = conn.execute("SELECT COALESCE(MAX(id), 0) FROM crawl_log").fetchone()[0]
    total_found = total_saved = 0
    for s in todo:
        f, sv = CR.ingest_url(conn, s, use_cache=not a.no_cache,
                              respect_robots=not a.ignore_robots, offline=a.offline)
        total_found += f
        total_saved += sv
        flag = "OK " if sv else "-- "
        print(f"  {flag}{s['name'][:46]:48s} 解析 {f:3d} 行 / 入库 {sv:3d}")
    print(f"合计：解析 {total_found} 行，入库 {total_saved} 条")

    rows = conn.execute("SELECT url,status,detail,rows_found,rows_saved FROM crawl_log "
                        "WHERE id > ? ORDER BY id DESC", (first_log,)).fetchall()
    fails = [dict(r) for r in rows if r["status"] != "ok"]
    if fails:
        print("\n未成功的源（保留日志，便于复查）：")
        for r in fails[:12]:
            print(f"  [{r['status']}] {r['url'][:70]} — {r['detail'][:70]}")


def cmd_stats(a) -> None:
    conn = db.connect(a.db)
    st = db.stats(conn)
    print(f"牌号 {st['grades']} 个 | 来源 {st['sources']} 个 | 字段观测 {st['observations']} 条 "
          f"| 存在冲突 {st['with_conflict']} 个")
    print("\n按厂家：")
    for r in st["by_brand"]:
        print(f"  {str(r['brand']):22s} {r['c']}")
    print("\n按地区：")
    for r in st["by_region"]:
        print(f"  {str(r['region']):22s} {r['c']}")


def cmd_show(a) -> None:
    conn = db.connect(a.db)
    row = db.get_grade(conn, a.key)
    if row is None:
        print(f"未找到：{a.key}")
        return
    g = dict(row)
    print(f"==== {g['grade']} ====")
    _print_kv(g, keys=[k for k in g if k not in ("id", "note")])
    print("\n-- 观测来源 --")
    for r in conn.execute(
            """SELECT s.name, s.url, o.field, o.value_text, o.snippet
               FROM observation o JOIN source s ON s.id=o.source_id
               WHERE o.grade_key=? AND o.field<>'row_text' ORDER BY s.id LIMIT 20""",
            (g["grade_key"],)):
        print(f"  [{r['field']}] {r['value_text']}  ← {r['name'][:40]}")
        print(f"        {r['url']}")


def cmd_find(a) -> None:
    conn = db.connect(a.db)
    apps = [x.strip() for x in (a.app or "").split(",") if x.strip()]
    res = SE.search(
        conn, target_ethylene=a.ethylene, target_diene=a.diene, target_mooney=a.mooney,
        target_oil=a.oil, diene_type=a.diene_type, applications=apps, top=a.top,
        brand=a.brand, region=a.region, keyword=a.keyword,
        ethylene_min=a.ethylene_min, ethylene_max=a.ethylene_max,
        diene_min=a.diene_min, diene_max=a.diene_max,
        mooney_min=a.mooney_min, mooney_max=a.mooney_max,
        oil_free=a.oil_free, exclude_epm=a.exclude_epm)
    if not res:
        print("没有命中。可放宽容差或去掉硬性过滤条件。")
        return
    print(f"命中 {len(res)} 个候选（按目标接近度排序，不是按材料优劣）：\n")
    for i, r in enumerate(res, 1):
        print(f"[{i}]" + SE.describe(r))
        print()
    if a.advise:
        best = res[0]["grade"]
        print(AD.render(best))


def cmd_near(a) -> None:
    conn = db.connect(a.db)
    base = db.get_grade(conn, a.key)
    if base is None:
        print(f"未找到：{a.key}")
        return
    print(f"与 {base['grade']} 结构最接近的牌号（可用于找替代料）：")
    for r in SE.nearest(conn, a.key, top=a.top, exclude_same_supplier=a.other_supplier):
        g = r["grade"]
        print(f"  距离 {r['distance']:.3f} | {g['grade']:24s} {str(g.get('brand'))[:18]:18s} "
              f"E{g.get('ethylene_wt')} / {g.get('diene_type')}{g.get('diene_wt')} / "
              f"M{g.get('mooney_value')}")


def cmd_advise(a) -> None:
    conn = db.connect(a.db)
    row = db.get_grade(conn, a.key)
    if row is None:
        print(f"未找到：{a.key}")
        return
    print(AD.render(dict(row)))


def cmd_export(a) -> None:
    conn = db.connect(a.db)
    export = db.export_csv if a.path.lower().endswith(".csv") else db.export_json
    n = export(conn, a.path)
    print(f"已导出 {n} 条到 {a.path}")


def cmd_check(a) -> None:
    """数据体检：把"看起来像数据、其实是坑"的记录挑出来。"""
    conn = db.connect(a.db)
    print("== 1. 乙烯+丙烯 > 100 wt%（组成不自洽）==")
    rows = conn.execute("""SELECT grade,brand,ethylene_wt,propylene_wt FROM grade
                           WHERE ethylene_wt IS NOT NULL AND propylene_wt IS NOT NULL
                             AND ethylene_wt + propylene_wt > 100.5""").fetchall()
    for r in rows:
        print(f"  {r['grade']:22s} {r['brand'] or '':14s} E{r['ethylene_wt']}+P{r['propylene_wt']}")
    if not rows:
        print("  无")

    print("\n== 2. 关键字段缺失统计 ==")
    for f in ("ethylene_wt", "diene_type", "diene_wt", "mooney_value", "mooney_temp", "oil_phr"):
        n = conn.execute(f"SELECT COUNT(*) c FROM grade WHERE {f} IS NULL").fetchone()["c"]
        tot = conn.execute("SELECT COUNT(*) c FROM grade").fetchone()["c"]
        print(f"  {f:14s} 缺失 {n}/{tot}")

    print("\n== 3. 门尼测试条件不统一（跨温度直接比较会出错）==")
    for r in conn.execute("""SELECT mooney_temp t, mooney_ml ml, COUNT(*) c FROM grade
                             WHERE mooney_value IS NOT NULL
                             GROUP BY mooney_temp, mooney_ml ORDER BY c DESC"""):
        print(f"  {str(r['t']):>6s} ℃  ML({r['ml']})  {r['c']} 个")

    print("\n== 4. 来源冲突记录 ==")
    rows = conn.execute("SELECT grade,brand,conflict FROM grade WHERE conflict IS NOT NULL").fetchall()
    for r in rows[:a.limit]:
        print(f"  {r['grade']:22s} {r['conflict'][:90]}")
    print(f"  共 {len(rows)} 条")

    print("\n== 5. 疑似重复（同厂家同组成同门尼）==")
    rows = conn.execute("""SELECT brand,ethylene_wt,diene_wt,mooney_value,GROUP_CONCAT(grade,' / ') gs
                           FROM grade WHERE ethylene_wt IS NOT NULL AND diene_wt IS NOT NULL
                                 AND mooney_value IS NOT NULL
                           GROUP BY brand,ethylene_wt,diene_wt,mooney_value HAVING COUNT(*)>1""").fetchall()
    for r in rows[:a.limit]:
        print(f"  {r['brand']}: {r['gs']}  (E{r['ethylene_wt']}/D{r['diene_wt']}/M{r['mooney_value']})")
    if not rows:
        print("  无")


def cmd_report(a) -> None:
    """按典型场景跑一遍选型，输出 Markdown 报告。"""
    from .scenarios import SCENARIOS
    conn = db.connect(a.db)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    L: List[str] = ["# EPDM 基料选型报告（自动生成）", ""]
    L.append(f"- 数据库：`{os.path.abspath(a.db)}`")
    L.append(f"- 库内牌号数：{conn.execute('SELECT COUNT(*) c FROM grade').fetchone()['c']}")
    L.append("- 说明：评分为“与给定目标结构的接近度 + 数据完整度”，**不是材料优劣排名**。")
    L.append("")

    for sc in SCENARIOS:
        res = SE.search(conn, target_ethylene=sc.get("ethylene"), target_diene=sc.get("diene"),
                        target_mooney=sc.get("mooney"), target_oil=sc.get("oil"),
                        diene_type=sc.get("diene_type"), applications=sc.get("apps"),
                        weights=sc.get("weights"), top=a.top)
        L.append(f"## {sc['name']}")
        L.append("")
        L.append(f"**目标画像**：乙烯 {sc.get('ethylene')} wt%、"
                 f"第三单体 {sc.get('diene_type')} {sc.get('diene')} wt%、"
                 f"门尼 {sc.get('mooney')} MU、充油 {sc.get('oil') if sc.get('oil') is not None else '不限'} phr")
        L.append("")
        L.append(f"**为什么这样设**：{sc.get('why')}")
        L.append("")
        L.append("| 排名 | 牌号 | 厂牌 | 乙烯 | 第三单体 | 门尼 | 充油 | 评分 |")
        L.append("|---|---|---|---|---|---|---|---|")
        for i, r in enumerate(res, 1):
            g = r["grade"]
            L.append(f"| {i} | {g['grade']} | {g.get('brand') or '—'} | "
                     f"{g.get('ethylene_wt') if g.get('ethylene_wt') is not None else '—'} | "
                     f"{g.get('diene_type') or '—'} {g.get('diene_wt') if g.get('diene_wt') is not None else ''} | "
                     f"{g.get('mooney_value') if g.get('mooney_value') is not None else '—'}"
                     f"{'(' + str(g['mooney_ml']) + '@' + str(int(g['mooney_temp'])) + '℃)' if g.get('mooney_ml') and g.get('mooney_temp') else ''} | "
                     f"{g.get('oil_phr') if g.get('oil_phr') is not None else '未披露'} | {r['score']:.3f} |")
        L.append("")
        if res:
            L.append("**首选牌号的使用建议**：")
            L.append("")
            L.append("```")
            L.append(AD.render(res[0]["grade"]))
            L.append("```")
            L.append("")
        L.append("---")
        L.append("")

    L.append("## 使用这份报告前必须知道的三件事")
    L.append("")
    L.append("1. 库内数值来自公开目录/经销商页，**是典型值而非批次保证值**；定型前需原厂 TDS + COA。")
    L.append("2. 评分只反映“结构接近目标 + 数据齐全”，没有包含电导率、击穿等实测性能——"
             "因为公开资料里几乎没有同条件可比的数据。")
    L.append("3. 表中“充油 未披露”不能当成 0；这会直接影响配方计算。")
    with open(a.out, "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    print(f"报告已生成：{os.path.abspath(a.out)}")


def cmd_web(a) -> None:
    from . import web
    web.serve(a.db, host=a.host, port=a.port)


def cmd_build(a) -> None:
    from . import web
    out = web.build_static(a.db, a.out)
    size = os.path.getsize(out) / 1024
    print(f"离线单文件已生成：{os.path.abspath(out)}（{size:.0f} KB）")
    print("双击即可在浏览器打开，不需要 Python 环境。")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="epdm", description="EPDM 牌号知识库：抓取 / 检索 / 选型建议")
    p.add_argument("--db", default=db.DEFAULT_DB, help="SQLite 路径")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="初始化数据库")
    s.set_defaults(func=cmd_init)

    s = sub.add_parser("seed", help="导入本地 xlsx 牌号表")
    s.add_argument("path")
    s.set_defaults(func=cmd_seed)

    s = sub.add_parser("crawl", help="联网抓取")
    s.add_argument("--only", default="", help="按名称/网址关键词筛选源，逗号分隔")
    s.add_argument("--no-cache", action="store_true")
    s.add_argument("--offline", action="store_true", help="仅读取已有缓存，无网络请求")
    s.add_argument("--ignore-robots", action="store_true")
    s.add_argument("--all", action="store_true")
    s.set_defaults(func=cmd_crawl)

    s = sub.add_parser("stats", help="库概况")
    s.set_defaults(func=cmd_stats)

    s = sub.add_parser("show", help="查看单个牌号及来源")
    s.add_argument("key")
    s.set_defaults(func=cmd_show)

    s = sub.add_parser("find", help="按条件选型")
    s.add_argument("--ethylene", type=float)
    s.add_argument("--diene", type=float)
    s.add_argument("--mooney", type=float)
    s.add_argument("--oil", type=float)
    s.add_argument("--diene-type", dest="diene_type")
    s.add_argument("--app", help="应用关键词，逗号分隔，如 电缆,绝缘")
    s.add_argument("--brand")
    s.add_argument("--region")
    s.add_argument("--keyword")
    s.add_argument("--ethylene-min", dest="ethylene_min", type=float)
    s.add_argument("--ethylene-max", dest="ethylene_max", type=float)
    s.add_argument("--diene-min", dest="diene_min", type=float)
    s.add_argument("--diene-max", dest="diene_max", type=float)
    s.add_argument("--mooney-min", dest="mooney_min", type=float)
    s.add_argument("--mooney-max", dest="mooney_max", type=float)
    s.add_argument("--oil-free", dest="oil_free", action="store_true")
    s.add_argument("--exclude-epm", dest="exclude_epm", action="store_true")
    s.add_argument("--top", type=int, default=8)
    s.add_argument("--advise", action="store_true", help="对第一名直接给出使用建议")
    s.set_defaults(func=cmd_find)

    s = sub.add_parser("near", help="找结构最接近的牌号（替代料）")
    s.add_argument("key")
    s.add_argument("--top", type=int, default=8)
    s.add_argument("--other-supplier", action="store_true")
    s.set_defaults(func=cmd_near)

    s = sub.add_parser("advise", help="给某个牌号生成使用建议")
    s.add_argument("key")
    s.set_defaults(func=cmd_advise)

    s = sub.add_parser("export", help="导出 JSON 或 CSV（按路径后缀）")
    s.add_argument("--path", default=os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "out", "grades.json"))
    s.set_defaults(func=cmd_export)

    s = sub.add_parser("check", help="数据体检")
    s.add_argument("--limit", type=int, default=15)
    s.set_defaults(func=cmd_check)

    s = sub.add_parser("web", help="启动本地 Web 应用（浏览器里检索）")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.set_defaults(func=cmd_web)

    s = sub.add_parser("build", help="打包成单文件离线版 HTML")
    s.add_argument("--out", default="")
    s.set_defaults(func=cmd_build)

    s = sub.add_parser("report", help="按典型场景生成选型报告")
    s.add_argument("--out", default=os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "out", "选型报告.md"))
    s.add_argument("--top", type=int, default=5)
    s.set_defaults(func=cmd_report)
    return p


def main(argv=None) -> None:
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
