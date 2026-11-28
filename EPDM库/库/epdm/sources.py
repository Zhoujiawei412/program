# -*- coding: utf-8 -*-
"""爬取源配置。

约定
----
mode:
  html_table     页面里有 <table> 牌号表，按表头映射字段（最可靠）
  single_product 单牌号详情页，用"标签：数值"正则抽取
  pdf_table      PDF 里的牌号表（按版式用正则逐行切分，尽力而为）
  doc_only       只登记来源用于引用，不抽取数据

region: CN / GLOBAL / JP / KR / EU，仅表示资料发布地区，不等于生产地。

license_note: 抓取前请自行确认站点条款；本项目默认遵守 robots.txt，
              限速 1 次/秒，且只抓公开产品资料页，不抓登录后内容。
"""
from __future__ import annotations


def configured(conn):
    """界面登记的网页与内置目录共用 CLI 和管理界面入口。"""
    rows = conn.execute("SELECT * FROM custom_crawl_source ORDER BY name")
    return SOURCES + [
        dict(url=r["url"], name=r["name"], supplier=r["supplier"], publisher=r["supplier"],
             region=None, mode=r["mode"], kind="html_table" if r["mode"] == "html_table" else "html_text")
        for r in rows
    ]

SOURCES = [
    dict(name="道恩集团 SUPRENE 牌号表", publisher="道恩集团（国内公开产品表）", region="CN",
         url="https://chanpin.chinadawn.cn/index.php?a=lists&c=index&catid=379&m=content",
         kind="html_table", mode="suprene"),
    dict(name="Vistalon 中国原厂产品数据表", publisher="ExxonMobil", region="CN",
         url="https://www.exxonmobilchemical.com.cn/zh-cn/resources/product-data-sheets/epdm-rubber",
         kind="html_table", mode="vistalon"),
    dict(name="Versalis Dutral TER 6235 TDS", publisher="Versalis", region="EU",
         url="https://versalis.eni.com/assets/documents/versalis/it/portfolio/polimeri-e-intermedi/elastomeri/schede-tecniche/epdm/TDS%20Dutral%20TER%206235%202107.pdf",
         kind="pdf", mode="pdf_table", pdf_style="versalis", doc_date="2021-07"),
    # ---------------- 国外原厂 / 官方目录（HTML） ----------------
    dict(
        name="Lion Elastomers — Royalene / RoyalEdge EPDM 牌号表",
        url="https://www.lionelastomers.com/products/epdm/royalene-epdm-royaledge-epdm",
        publisher="Lion Elastomers", region="GLOBAL", kind="html_table", mode="html_table",
        doc_date=None,
        license_note="原厂官网公开产品页；仅抓取牌号参数表，转载需注明出处。",
    ),
    dict(
        name="Lion Elastomers — Trilene 液体 EPDM 牌号表",
        url="https://www.lionelastomers.com/products/specialty-epdm/trilene-liquid-epdm",
        publisher="Lion Elastomers", region="GLOBAL", kind="html_table", mode="html_table",
        doc_date=None,
        license_note="原厂官网公开产品页。",
    ),

    # ---------------- 国内公开牌号表（HTML） ----------------
    dict(
        name="吉林石化乙丙橡胶牌号参数表（经销商公开页）",
        url="https://wincircle.cn/productinfo/317503.html",
        publisher="经销商转载（中国石油吉林石化产品）", region="CN", kind="html_table", mode="html_table",
        doc_date=None,
        license_note="经销商列示值，未声明典型值/保证值；非原厂 TDS，需向原厂核对。",
    ),

    # ---------------- 国内经销商单牌号页（HTML，单产品） ----------------
    dict(name="中石化三井 EPDM 4045M 产品页", url="http://www.hailichem.com/cn/product/EPDM4045M.html",
         publisher="东莞海丽控股（经销商）", region="CN", kind="html_text", mode="single_product",
         doc_date=None, license_note="经销商单牌号页，参数性质未声明；仅作交叉参考。"),
    dict(name="中石化三井 EPDM 3092M 产品页", url="http://www.hailichem.com/cn/product/EPDM3092M.html",
         publisher="东莞海丽控股（经销商）", region="CN", kind="html_text", mode="single_product",
         doc_date=None, license_note="经销商单牌号页；仅作交叉参考。"),
    dict(name="中石化三井 EPDM 2060M 产品页", url="http://www.hailichem.com/cn/product/EPDM2060M.html",
         publisher="东莞海丽控股（经销商）", region="CN", kind="html_text", mode="single_product",
         doc_date=None, license_note="经销商单牌号页；仅作交叉参考。"),
    dict(name="中石化三井 EPDM 3110M 产品页", url="http://www.hailichem.com/cn/product/EPDM3110M.html",
         publisher="东莞海丽控股（经销商）", region="CN", kind="html_text", mode="single_product",
         doc_date=None, license_note="经销商单牌号页；仅作交叉参考。"),
    dict(name="中石化三井 EPDM 9090M 产品页", url="http://www.hailichem.com/cn/product/EPDM9090M.html",
         publisher="东莞海丽控股（经销商）", region="CN", kind="html_text", mode="single_product",
         doc_date=None, license_note="经销商单牌号页；仅作交叉参考。"),

    # ---------------- 原厂 PDF 牌号目录 ----------------
    dict(
        name="EP(D)M at a glance — Keltan Grades Portfolio EMEA",
        url="https://www.lidorr.com/wp-content/uploads/2021/02/Arlanxeo-RPDM-Keltan.pdf",
        publisher="ARLANXEO", region="EU", kind="pdf", mode="pdf_table", pdf_style="keltan",
        doc_date="EMEA 目录（第三方镜像，版号以原件为准）",
        license_note="原厂目录的第三方镜像；正式引用请以 ARLANXEO 官网版本为准。",
    ),
    dict(
        name="EP(D)M at a glance — Keltan Grades Portfolio APAC",
        url="https://chembase-st.com/wp-content/uploads/arlanxeo-epdm-keltan-apac-en-1.pdf",
        publisher="ARLANXEO", region="GLOBAL", kind="pdf", mode="pdf_table", pdf_style="keltan",
        doc_date="APAC 版（第三方镜像）",
        license_note="原厂目录的第三方镜像；引用前核对版本。",
    ),
    dict(
        name="Mitsui EPT Complete Brochure (Grade List)",
        url="https://us.mitsuichemicals.com/content/dam/mitsuichemicals/sites/mca/documents/sites/default/files/media/document/mitsui-ept_en.pdf.coredownload.inline.pdf",
        publisher="Mitsui Chemicals", region="GLOBAL", kind="pdf", mode="pdf_table", pdf_style="mitsui",
        doc_date="© December 2023",
        license_note="原厂官网公开 PDF；仅提取牌号参数表。",
    ),
    dict(
        name="Mitsui EPT 4045M 单牌号 TDS",
        url="https://jp.mitsuichemicals.com/content/dam/mitsuichemicals/sites/mci/documents/sites/default/files/media/document/2018/4045m.pdf.coredownload.inline.pdf",
        publisher="Mitsui Chemicals", region="JP", kind="pdf", mode="pdf_table", pdf_style="mitsui_4045m",
        doc_date="文件未见明确修订日期",
        license_note="原厂官网公开 TDS。",
    ),
    dict(
        name="ENEOS Ethylene Propylene Rubber / EPM, EPDM 牌号表",
        url="https://www.eneos-materials.com/english/products/s_rubber/pdf/epm_epdm_en.pdf",
        publisher="ENEOS Materials（原 JSR 弹性体业务）", region="JP", kind="pdf", mode="pdf_table",
        pdf_style="eneos", doc_date=None,
        license_note="原厂官网公开 PDF。",
    ),
    dict(
        name="Kumho Polychem KEP 牌号表",
        url="https://www.polychem.co.kr/resources/download/user/eng/documents/KEP_GradeTable_ENG02.pdf",
        publisher="Kumho Polychem", region="KR", kind="pdf", mode="pdf_table", pdf_style="generic",
        doc_date=None,
        license_note="原厂官网公开 PDF（该文件为图片型，文本抽取可能为空）。",
    ),
    dict(
        name="Vistalon EPDM Grade Slate",
        url="https://www.exxonmobilchemical.com/-/media/project/wep/shared/aprimo/2026/03/16/03/48/57263/vistalon-gradeslate-en.pdf",
        publisher="ExxonMobil", region="GLOBAL", kind="pdf", mode="pdf_table", pdf_style="generic",
        doc_date="©2026",
        license_note="原厂官网公开 PDF；站点可能有反爬限制，失败属预期。",
    ),

    # ---------------- 仅登记、用于引用 ----------------
    dict(name="国家标准全文公开系统（GB/T 标准检索入口）", url="https://openstd.samr.gov.cn/bzgk/gb/index",
         publisher="国家市场监督管理总局", region="CN", kind="manual", mode="doc_only",
         doc_date=None, license_note="官方标准查询入口，用于核对试验方法标准号。"),
]
