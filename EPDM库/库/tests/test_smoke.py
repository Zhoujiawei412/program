# -*- coding: utf-8 -*-
"""冒烟测试：不联网，验证解析与选型主链路。

运行：  python -m unittest discover -s tests -v
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from epdm import advise, crawl, db, normalize as N, search  # noqa: E402


class TestNormalize(unittest.TestCase):
    def test_percent(self):
        self.assertEqual(N.parse_percent("67.0 wt%"), 67.0)
        self.assertEqual(N.parse_percent("4.5%"), 4.5)
        self.assertIsNone(N.parse_percent("—"))
        self.assertIsNone(N.parse_percent("未披露"))

    def test_mooney_strips_ml_tokens(self):
        # 关键：'ML(1+4)' 里的 1 和 4 不能被当成门尼值
        v, ml, t, _ = N.parse_mooney("60 MU；ML(1+4)，125℃")
        self.assertEqual((v, ml, t), (60.0, "1+4", 125.0))

    def test_mooney_150(self):
        v, ml, t, _ = N.parse_mooney("92 MU；ML(1+8)，150℃")
        self.assertEqual((v, ml, t), (92.0, "1+8", 150.0))

    def test_oil_blank_is_not_zero(self):
        oil, note = N.parse_oil("—")
        self.assertIsNone(oil)
        self.assertIn("不视为 0", note)
        self.assertEqual(N.parse_oil("非充油")[0], 0.0)
        self.assertEqual(N.parse_oil("充油100 phr（每100份橡胶）")[0], 100.0)

    def test_diene_value_before_type(self):
        self.assertEqual(N.parse_diene("3.1 DCPD"), ("DCPD", 3.1))
        self.assertEqual(N.parse_diene("ENB；4.9 wt%"), ("ENB", 4.9))

    def test_grade_key_keeps_supplier_apart(self):
        # 不同厂家的 4045M 不能合并
        self.assertNotEqual(N.grade_key("Mitsui Chemicals", "4045M"),
                            N.grade_key("Sinopec Mitsui", "4045M"))


class TestSeedClassify(unittest.TestCase):
    def test_pending_oil_is_not_oiled_class(self):
        # 原表写 "EPDM／生胶（充油状态待核）" 时不能判成充油牌号
        from epdm import seed
        h = {"grade": 0, "mclass": 1, "group": 2, "supplier_raw": 3}
        row = ["J-2034", "EPDM／生胶（充油状态待核）", "国内资料表", "中国石油吉林石化／吉林"]
        rec = seed.row_to_record(h, row)
        self.assertEqual(rec["material_class"], "EPDM")

    def test_real_oiled_class(self):
        from epdm import seed
        h = {"grade": 0, "mclass": 1}
        rec = seed.row_to_record(h, ["Keltan 5469Q", "充油EPDM原料胶"])
        self.assertEqual(rec["material_class"], "EPDM(充油待核)")


class TestHtmlTable(unittest.TestCase):
    HTML = """
    <table>
      <tr><th>牌号</th><th>乙烯含量 wt%</th><th>ENB含量 wt%</th>
          <th>门尼黏度 ML(1+4)125</th><th>应用领域</th></tr>
      <tr><td>J-2034</td><td>70.0</td><td>0.8</td><td>20</td><td>高压电线电缆料</td></tr>
      <tr><td>J-4090</td><td>52.5</td><td>8.0</td><td>65</td><td>密封制品</td></tr>
    </table>"""

    def test_extract(self):
        recs = crawl.extract_html_table(self.HTML, supplier="PetroChina Jilin", region="CN")
        self.assertEqual(len(recs), 2)
        r = recs[0]
        self.assertEqual(r["grade"], "J-2034")
        self.assertEqual(r["ethylene_wt"], 70.0)
        self.assertEqual(r["diene_type"], "ENB")
        self.assertEqual(r["diene_wt"], 0.8)
        self.assertEqual(r["mooney_value"], 20.0)
        self.assertEqual(r["application"], "高压电线电缆料")

    def test_conditions_from_header(self):
        # 表头 'ENB wt%' 与 'ML(1+4) 125' 里藏着类型/温度，单元格只有数字
        html = ("<table><tr><th>Grade</th><th>Ethylene wt%</th><th>ENB wt%</th>"
                "<th>Mooney ML(1+4) 125C</th></tr>"
                "<tr><td>X-1234</td><td>66</td><td>4.6</td><td>55</td></tr></table>")
        r = crawl.extract_html_table(html, supplier="X", region="CN")[0]
        self.assertEqual(r["diene_type"], "ENB")
        self.assertEqual(r["diene_wt"], 4.6)
        self.assertEqual((r["mooney_ml"], r["mooney_temp"]), ("1+4", 125.0))

    def test_header_mapping_ignores_noise(self):
        m = crawl.map_headers(["SDS", "TDS", "Grade", "Mooney ML 1+4", "WT.% Diene", "E/P Ratio"])
        self.assertEqual(m.get(2), "grade")
        self.assertEqual(m.get(3), "mooney")
        self.assertEqual(m.get(4), "diene")
        self.assertEqual(m.get(5), "ep_ratio")


class TestDbAndSearch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.conn = db.connect(os.path.join(self.tmp, "t.db"))

    def tearDown(self):
        self.conn.close()

    def test_merge_keeps_first_and_records_conflict(self):
        k1 = db.upsert_grade(self.conn, {"grade": "X123", "supplier": "Dow", "ethylene_wt": 67.0,
                                         "diene_type": "ENB", "diene_wt": 4.9,
                                         "mooney_value": 60, "mooney_temp": 125})
        db.upsert_grade(self.conn, {"grade": "X123", "supplier": "Dow", "ethylene_wt": 60.0,
                                    "diene_type": "ENB", "diene_wt": 4.9,
                                    "mooney_value": 60, "mooney_temp": 125})
        row = db.get_grade(self.conn, k1)
        self.assertEqual(row["ethylene_wt"], 67.0)      # 先到的不被覆盖
        self.assertIn("ethylene_wt", row["conflict"])   # 差异被记录

    def test_ethylene_propylene_pair_not_split(self):
        db.upsert_grade(self.conn, {"grade": "P1", "supplier": "Lion", "ethylene_wt": 55.0})
        db.upsert_grade(self.conn, {"grade": "P1", "supplier": "Lion", "ethylene_wt": 60.0,
                                    "propylene_wt": 40.0})
        row = db.get_grade(self.conn, "LION|P1")
        self.assertEqual(row["ethylene_wt"], 55.0)
        self.assertIsNone(row["propylene_wt"])  # 无法与已存乙烯配对时不写入

    def test_search_ranks_by_target(self):
        db.upsert_grade(self.conn, {"grade": "A", "supplier": "S", "ethylene_wt": 67.0,
                                    "diene_type": "ENB", "diene_wt": 4.9, "mooney_value": 60,
                                    "mooney_temp": 125, "oil_phr": 0})
        db.upsert_grade(self.conn, {"grade": "B", "supplier": "S", "ethylene_wt": 50.0,
                                    "diene_type": "ENB", "diene_wt": 9.0, "mooney_value": 30,
                                    "mooney_temp": 125, "oil_phr": 0})
        res = search.search(self.conn, target_ethylene=67, target_diene=4.9,
                            target_mooney=60, diene_type="ENB", top=2)
        self.assertEqual(res[0]["grade"]["grade"], "A")
        self.assertGreater(res[0]["score"], res[1]["score"])

    def test_mooney_temperature_is_penalised(self):
        # 100℃ 测的 45 MU 命中了目标，但温度不同，必须降权，不能排到 125℃ 的同值前面
        db.upsert_grade(self.conn, {"grade": "T100", "supplier": "S", "mooney_value": 45,
                                    "mooney_ml": "1+4", "mooney_temp": 100, "ethylene_wt": 52, "diene_wt": 4.5,
                                    "diene_type": "ENB"})
        db.upsert_grade(self.conn, {"grade": "T125", "supplier": "S", "mooney_value": 46,
                                    "mooney_ml": "1+4", "mooney_temp": 125, "ethylene_wt": 52, "diene_wt": 4.5,
                                    "diene_type": "ENB"})
        res = search.search(self.conn, target_mooney=45, target_ethylene=52, target_diene=4.5,
                            diene_type="ENB", top=2)
        self.assertEqual(res[0]["grade"]["grade"], "T125")
        self.assertIn("缺少同条件", res[1]["breakdown"]["mooney"]["why"])

    def test_mooney_filter_requires_matching_method_and_keeps_distinct_grades(self):
        for grade, method, temp in (("A1", "1+4", 125), ("A2", "1+4", 125),
                                    ("A3", "1+8", 125), ("A4", None, 125), ("A5", "1+4", 100)):
            db.upsert_grade(self.conn, {"grade": grade, "supplier": "S", "mooney_ml": method,
                                        "mooney_temp": temp, "mooney_value": 45, "ethylene_wt": 60})
        res = search.search(self.conn, mooney_min=40, mooney_max=50)
        self.assertEqual([item["grade"]["grade"] for item in res], ["A1", "A2"])

    def test_merge_does_not_attach_conditions_to_another_mooney_value(self):
        key = db.upsert_grade(self.conn, {"grade": "A1", "mooney_value": 45})
        db.upsert_grade(self.conn, {"grade": "A1", "mooney_value": 50,
                                    "mooney_ml": "1+4", "mooney_temp": 125})
        grade = db.get_grade(self.conn, key)
        self.assertEqual(grade["mooney_value"], 45)
        self.assertIsNone(grade["mooney_ml"])
        self.assertIsNone(grade["mooney_temp"])

    def test_advise_flags_epm_sulfur(self):
        out = advise.analyse({"grade": "EP1", "diene_type": "NONE", "material_class": "EPM"})
        joined = " ".join(out["硫化与配方"])
        self.assertIn("过氧化物", joined)


if __name__ == "__main__":
    unittest.main()
