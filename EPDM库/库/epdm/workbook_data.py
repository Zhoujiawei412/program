"""从与检索器相同的数据库生成工作表矩阵，供 workbook.mjs 使用。"""
import csv
from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from . import db


def sheets(conn):
    root = Path(__file__).resolve().parents[1] / "data"
    with TemporaryDirectory() as folder:
        path = Path(folder) / "grades.csv"
        db.export_csv(conn, str(path))
        with path.open(encoding="utf-8-sig", newline="") as stream:
            grades = list(csv.reader(stream))
    for row in grades[1:]:
        for col in (6, 7, 9, 10, 12, 13, 14, 18):
            row[col] = float(row[col]) if row[col] else None
    thermal = [["记录键", "指标与试验条件", "原表值", "位置", "原厂资料"]]
    thermal.extend(list(r) for r in conn.execute("""
        SELECT o.grade_key,o.field,o.value_text,o.page_ref,s.url FROM observation o
        JOIN source s ON s.id=o.source_id WHERE o.field LIKE '结晶%' ORDER BY 1,2"""))
    with (root / "指标字典.tsv").open(encoding="utf-8") as stream:
        metrics = list(csv.reader(stream, delimiter="\t"))
    samples = [["记录键", "配方试片指标", "值", "试验配方与条件", "原厂资料"]]
    samples.extend(list(r) for r in conn.execute("""
        SELECT o.grade_key,o.field,o.value_num,o.page_ref,s.url FROM observation o
        JOIN source s ON s.id=o.source_id WHERE o.field LIKE '配方试片%' ORDER BY 1,2"""))
    return {"EPDM 牌号主表": grades, "原胶热分析": thermal, "指标与用途": metrics,
            "采集核查 1127": [["实测 URL", "状态", "试抓解析行数", "日志"]] +
            json.loads((root / "采集核查_20261127.json").read_text(encoding="utf-8")),
            "配方试片实测": samples}


if __name__ == "__main__":
    with closing(db.connect()) as conn:
        conn.execute("BEGIN")
        print(json.dumps(sheets(conn), ensure_ascii=True))
