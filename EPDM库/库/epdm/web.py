# -*- coding: utf-8 -*-
"""把知识库封装成本地 Web 应用（零第三方依赖）。

两种形态
--------
1. 在线模式：`python -m epdm.cli web`
   用标准库 http.server 起一个本地服务，前端通过 /api/* 实时查询 SQLite。
   改动数据库后刷新页面即可看到，不需要重新构建。

2. 离线单文件：`python -m epdm.cli build`
   把所有牌号、溯源观测、使用建议打包进一个 HTML 文件（约 1 MB），
   双击即可打开、可以发邮件给导师、也可以直接上传到静态托管。

两种形态共用同一套前端与同一份 Python 侧规则（建议文字在构建时预生成，
所以离线版的建议内容与在线版完全一致，不存在两套逻辑）。
"""
from __future__ import annotations

import json
import math
import mimetypes
import os
import posixpath
import sqlite3
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional

from . import advise as AD
from . import db
from . import search as SE

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(HERE, "assets")

GRADE_FIELDS = [
    "grade_key", "grade", "brand", "supplier", "region", "material_class",
    "ethylene_wt", "propylene_wt", "diene_type", "diene_wt",
    "mooney_value", "mooney_ml", "mooney_temp", "oil_phr", "density",
    "mwd", "form", "application", "n_sources", "confidence", "missing",
    "conflict", "note", "first_seen", "last_seen",
]


# ---------------------------------------------------------------- 数据组装

def all_grades(conn: sqlite3.Connection) -> List[Dict]:
    rows = conn.execute("SELECT * FROM grade ORDER BY brand, grade").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        out.append({k: d.get(k) for k in GRADE_FIELDS})
    return out


def observations(conn: sqlite3.Connection) -> Dict[str, List[Dict]]:
    """按牌号归组的溯源观测，供详情页展示"这个数从哪来"。"""
    out: Dict[str, List[Dict]] = {}
    for r in conn.execute(
            """SELECT o.grade_key, o.field, o.value_text, o.snippet, o.page_ref, s.name, s.url, s.doc_date
               FROM observation o JOIN source s ON s.id = o.source_id
               WHERE o.field <> 'row_text'
               ORDER BY s.id"""):
        out.setdefault(r["grade_key"], []).append({
            "field": r["field"], "value": r["value_text"],
            "source": r["name"], "url": r["url"], "docDate": r["doc_date"],
            "location": r["page_ref"],
            "reference": r["snippet"] if r["url"].startswith("file:") else None,
        })
    return out


def facets(conn: sqlite3.Connection) -> Dict:
    brands = [dict(r) for r in conn.execute(
        "SELECT brand, COUNT(*) c FROM grade GROUP BY brand ORDER BY c DESC")]
    diene = [dict(r) for r in conn.execute(
        "SELECT COALESCE(diene_type,'未披露') d, COUNT(*) c FROM grade GROUP BY d ORDER BY c DESC")]
    rg = [dict(r) for r in conn.execute(
        "SELECT COALESCE(region,'—') r, COUNT(*) c FROM grade GROUP BY r ORDER BY c DESC")]
    rng = conn.execute(
        """SELECT MIN(ethylene_wt) a, MAX(ethylene_wt) b, MIN(diene_wt) c, MAX(diene_wt) d,
                  MIN(mooney_value) e, MAX(mooney_value) f FROM grade""").fetchone()
    return {"brands": brands, "dieneTypes": diene, "regions": rg,
            "range": {"ethylene": [rng["a"], rng["b"]], "diene": [rng["c"], rng["d"]],
                      "mooney": [rng["e"], rng["f"]]}}


def grade_detail(conn: sqlite3.Connection, key: str) -> Optional[Dict]:
    row = db.get_grade(conn, key)
    if row is None:
        return None
    d = dict(row)
    return {
        "grade": {k: d.get(k) for k in GRADE_FIELDS},
        "advice": AD.analyse(d),
        "observations": observations(conn).get(d["grade_key"], []),
        "neighbours": [
            {"grade": x["grade"]["grade"], "key": x["grade"]["grade_key"],
             "distance": x["distance"], "brand": x["grade"].get("brand")}
            for x in SE.nearest(conn, d["grade_key"], top=5)
        ],
    }


# ---------------------------------------------------------------- 查询参数

def _f(params: Dict[str, List[str]], name: str) -> Optional[float]:
    v = params.get(name)
    if not v or v[0] == "":
        return None
    try:
        return float(v[0])
    except ValueError:
        return None


def _s(params: Dict[str, List[str]], name: str) -> Optional[str]:
    v = params.get(name)
    return v[0] if v and v[0] != "" else None


def run_search(conn: sqlite3.Connection, params: Dict[str, List[str]]) -> Dict:
    apps = [a for a in (_s(params, "apps") or "").split(",") if a]
    weights = {}
    tolerances = {}
    for name in SE.DEFAULT_WEIGHTS:
        value = _f(params, f"weight_{name}")
        if value is not None and math.isfinite(value) and value >= 0:
            weights[name] = value
    for name in SE.DEFAULT_TOL:
        value = _f(params, f"tol_{name}")
        if value is not None and math.isfinite(value) and value > 0:
            tolerances[name] = value
    res = SE.search(
        conn,
        target_ethylene=_f(params, "ethylene"),
        target_diene=_f(params, "diene"),
        target_mooney=_f(params, "mooney"),
        target_oil=_f(params, "oil"),
        diene_type=_s(params, "dieneType"),
        applications=apps, weights=weights, tol=tolerances,
        top=int(_f(params, "top") or 20),
        brand=_s(params, "brand"), brands=params.get("brands", []),
        region=_s(params, "region"),
        keyword=_s(params, "keyword"),
        material_class=_s(params, "class"),
        ethylene_min=_f(params, "ethyleneMin"), ethylene_max=_f(params, "ethyleneMax"),
        diene_min=_f(params, "dieneMin"), diene_max=_f(params, "dieneMax"),
        mooney_min=_f(params, "mooneyMin"), mooney_max=_f(params, "mooneyMax"),
        oil_free=bool(_f(params, "oilFree")),
        oil_zero=bool(_f(params, "oilZero")),
        oil_oiled=bool(_f(params, "oilOiled")),
        exclude_epm=bool(_f(params, "excludeEpm")),
    )
    return {
        "count": len(res),
        "items": [{
            "score": r["score"],
            "grade": {k: r["grade"].get(k) for k in GRADE_FIELDS},
            "breakdown": r["breakdown"],
        } for r in res],
    }


# ---------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "EPDM-KB/1.0"
    conn: sqlite3.Connection = None  # type: ignore

    def log_message(self, fmt, *args):  # 静音，避免刷屏
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj: Any, code: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8")

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = posixpath.normpath(urllib.parse.unquote(parsed.path))
        params = urllib.parse.parse_qs(parsed.query)

        if path == "/" or path == "/index.html":
            return self._serve_file(os.path.join(ASSETS, "index.html"))
        if path in ("/assets/app.js", "/assets/style.css"):
            return self._serve_file(os.path.join(ASSETS, path[len("/assets/"):]))

        try:
            if path == "/api/stats":
                return self._json(db.stats(self.conn))
            if path == "/api/facets":
                return self._json(facets(self.conn))
            if path == "/api/search":
                return self._json(run_search(self.conn, params))
            if path == "/api/grade":
                d = grade_detail(self.conn, _s(params, "key") or "")
                return self._json(d or {"error": "not found"}, 200 if d else 404)
            if path == "/api/advise":
                row = db.get_grade(self.conn, _s(params, "key") or "")
                if row is None:
                    return self._json({"error": "not found"}, 404)
                return self._json({"grade": row["grade"], "advice": AD.analyse(dict(row))})
        except Exception as e:  # 任何异常都返回 JSON，前端才不会白屏
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)

        self._json({"error": "unknown endpoint"}, 404)

    def _serve_file(self, fs_path: str) -> None:
        fs_path = os.path.abspath(fs_path)
        if not fs_path.startswith(os.path.abspath(ASSETS)) or not os.path.isfile(fs_path):
            return self._json({"error": "not found"}, 404)
        ctype = mimetypes.guess_type(fs_path)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype == "application/javascript":
            ctype += "; charset=utf-8"
        with open(fs_path, "rb") as f:
            self._send(200, f.read(), ctype)


def serve(db_path: str = db.DEFAULT_DB, host: str = "127.0.0.1", port: int = 8765) -> None:
    # ThreadingHTTPServer 每个请求一个线程，SQLite 连接必须允许跨线程
    conn = db.connect(db_path, check_same_thread=False)
    Handler.conn = conn
    httpd = ThreadingHTTPServer((host, port), Handler)
    url = f"http://{host}:{port}/"
    print(f"EPDM 知识库服务已启动：{url}")
    print(f"数据库：{os.path.abspath(db_path)}")
    print("按 Ctrl+C 停止。")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        httpd.server_close()
        conn.close()


# ---------------------------------------------------------------- 静态构建

def build_static(db_path: str = db.DEFAULT_DB, out_path: str = "") -> str:
    """把数据与前端打包成一个可双击打开的 HTML 文件。"""
    conn = db.connect(db_path)
    conn.execute("BEGIN")
    grades = all_grades(conn)
    payload = {
        "generatedAt": db.now_iso(),
        "stats": db.stats(conn),
        "facets": facets(conn),
        "grades": grades,
        "advice": {g["grade_key"]: AD.analyse(dict(g)) for g in grades},
    }
    obs = observations(conn)
    payload["observations"] = {k: obs.get(k, []) for k in
                               (g["grade_key"] for g in grades)}
    payload["neighbours"] = {}
    for g in grades:
        payload["neighbours"][g["grade_key"]] = [
            {"grade": x["grade"]["grade"], "key": x["grade"]["grade_key"],
             "distance": x["distance"], "brand": x["grade"].get("brand")}
            for x in SE.nearest(conn, g["grade_key"], top=5)
        ]
    conn.close()

    def read(name: str) -> str:
        with open(os.path.join(ASSETS, name), "r", encoding="utf-8") as f:
            return f.read()

    html = read("index.html")
    css = read("style.css")
    js = read("app.js")
    data = json.dumps(payload, ensure_ascii=False, default=str).replace("<", r"\u003c")

    html = html.replace('<link rel="stylesheet" href="/assets/style.css">',
                        f"<style>\n{css}\n</style>")
    html = html.replace('<script src="/assets/app.js"></script>',
                        f"<script>window.EPDM_DATA = {data};</script>\n"
                        f"<script>\n{js}\n</script>")
    html = html.replace("<title>", "<title>离线版 · ")

    out_path = out_path or os.path.join(os.path.dirname(HERE), "out", "EPDM检索器.html")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    return out_path
