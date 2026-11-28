"""核对已经交付的 Excel、JSON、HTML 和当前 SQLite。读取 Excel 需要 openpyxl。"""
import json
import re
from pathlib import Path
from openpyxl import load_workbook
from . import db, web
from .workbook_data import sheets


def verify(root=None):
    root = Path(root) if root is not None else Path(__file__).resolve().parents[1]
    conn = db.connect()
    if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise ValueError("SQLite 完整性检查失败")
    grades = [dict(r) for r in conn.execute("SELECT * FROM grade ORDER BY brand, grade")]
    if grades != json.loads((root / "grades.json").read_text(encoding="utf-8")):
        raise ValueError("grades.json 与 SQLite 不一致")
    html = (root / "EPDM检索器.html").read_text(encoding="utf-8")
    match = re.search(r"window\.EPDM_DATA = (.*?);</script>", html)
    payload = json.loads(match[1])
    if payload["grades"] != web.all_grades(conn) or payload["observations"] != web.observations(conn):
        raise ValueError("网页牌号或来源观测与 SQLite 不一致")
    workbook = load_workbook(root / "EPDM牌号检索主表.xlsx", read_only=True)
    try:
        for name, expected in sheets(conn).items():
            actual = list(workbook[name].values)
            normalized = [tuple(None if x == "" else x for x in row) for row in expected]
            if actual != normalized:
                raise ValueError(f"工作表 {name} 与导出数据不一致")
            print(f"{name}：{len(actual)-1} 行")
    finally:
        workbook.close()
        conn.close()
    print(f"SQLite、Excel、JSON、网页核对通过，共 {len(grades)} 条牌号记录")


if __name__ == "__main__":
    verify()
