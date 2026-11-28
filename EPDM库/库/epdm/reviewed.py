"""重放经公开目录逐行核对的数据，保留版本冲突和结构表征条件。"""
import json
from pathlib import Path
from . import db


def load(conn):
    path = Path(__file__).resolve().parents[1] / "data" / "reviewed.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    with conn:
        for row in rows:
            rec = dict(row)
            rec.setdefault("region", "GLOBAL")
            rec["material_class"] = "EPDM(充油)" if rec.get("oil_phr") else "EPDM"
            sid = db.upsert_source(conn, name=row["source"], url=row["url"], publisher=row["supplier"],
                                   kind="reviewed", region=rec["region"], license_note="公开原厂资料逐行核对")
            key = db.upsert_grade(conn, rec)
            for field in (*db.OBSERVED_FIELDS, *row.get("extra", {})):
                value = rec.get(field, row.get("extra", {}).get(field))
                if value is not None:
                    db.add_observation(conn, grade_key=key, source_id=sid, field=field,
                                       value_text=str(value), value_num=value if isinstance(value,(int,float)) else None,
                                       page_ref=row["location"], snippet=f"{row['grade']} | {row['location']} | {field} = {value}")
            for field, value in row.get("compound", {}).items():
                condition = ("表 2，phr：原胶 100、N650 115、石蜡油 70、DCP-40% 8、TMQ 1、HVA #2 1。"
                             "175 °C 压硫 tc95 + 3 min。")
                db.add_observation(conn, grade_key=key, source_id=sid, field="配方试片 · "+field,
                                   value_text=str(value), value_num=value, page_ref=condition,
                                   snippet=f"{row['grade']} | {field} = {value}")
        db.refresh_source_counts(conn)
    return len(rows)


if __name__ == "__main__":
    print("核对记录行数", load(db.connect()))
