"""本机资源库管理入口。复用采集、合并、导出和检索逻辑。"""
import argparse
import csv
import json
import math
import os
import subprocess
import sys
import threading
import webbrowser
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote, urlsplit

from . import crawl, db, web
from .normalize import grade_key
from .sources import configured

ROOT = Path(__file__).resolve().parents[1]
EXPORTS = {
    "/download/excel": ("EPDM牌号检索主表.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "/download/html": ("EPDM检索器.html", "text/html"),
}
RUNTIME = Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies"
lock = threading.Lock()
job = {"busy": False, "message": "就绪", "error": False, "revision": 0}


def export_product(endpoint):
    """仅生成所选文件，响应内容读取后即清理临时目录。"""
    filename, _ = EXPORTS[endpoint]
    with TemporaryDirectory() as folder:
        path = Path(folder) / filename
        if endpoint == "/download/html":
            web.build_static(out_path=str(path))
        else:
            node = RUNTIME / "node/bin/node.exe"
            env = dict(os.environ, EPDM_PYTHON=sys.executable, PYTHONUTF8="1")
            if node.exists():
                env["NODE_PATH"] = str(RUNTIME / "node/node_modules")
            subprocess.run([str(node) if node.exists() else "node", str(ROOT / "workbook.mjs"), str(path)],
                           cwd=ROOT, env=env, check=True)
        return path.read_bytes()


def validate_entry(form):
    row = {k: str(v).strip() for k, v in form.items() if v is not None and str(v).strip()}
    if any(not row.get(k) for k in ("grade", "supplier", "source", "url", "location")):
        raise ValueError("请填写厂家、完整牌号、来源名称、网址和资料位置。")
    url = urlsplit(row["url"])
    if url.scheme not in ("http", "https") or not url.hostname:
        raise ValueError("请输入完整的 http 或 https 来源网址。")
    for field in ("ethylene_wt", "propylene_wt", "diene_wt", "mooney_value", "mooney_temp", "oil_phr", "density", "sample_value"):
        if field in row:
            value = float(row[field])
            if not math.isfinite(value) or (field not in ("mooney_temp","sample_value") and value < 0):
                raise ValueError("数值超出有效范围。")
            if field.endswith("_wt") and value > 100:
                raise ValueError("质量百分数应在 0 到 100 之间。")
            row[field] = value
    if row.get("mooney_ml") not in (None, "1+4", "1+8"):
        raise ValueError("请选择正确的门尼条件。")
    if ("mooney_ml" in row or "mooney_temp" in row) and "mooney_value" not in row:
        raise ValueError("填写门尼试验条件时，请一并填写门尼测量值。")
    sample = {"sample_name","sample_value","sample_condition"}
    if sample.intersection(row) and not sample.issubset(row):
        raise ValueError("试片实测需要指标名称及单位、数值和试验条件。")
    thermal = {"crystallinity","tc"}.intersection(row)
    if thermal and not row.get("thermal_method"):
        raise ValueError("请填写热分析的测量条件，原文未给出时可填“未披露”。")
    if not set(db.OBSERVED_FIELDS).intersection(row) and not sample.issubset(row) and not row.get("note") and not thermal:
        raise ValueError("请至少填写一项指标、用途或资料说明。")
    return row


def save_entry(conn, row):
    rec = {k:row[k] for k in (*db.OBSERVED_FIELDS,"grade","supplier","brand","note","region") if k in row}
    rec["material_class"] = row.get("material_class","EPDM")
    if rec["material_class"] not in ("EPDM","EPDM(充油)","EPDM(液体)","EPM"):
        raise ValueError("未知材料类别。")
    if rec["material_class"] == "EPM" and (rec.get("diene_wt") or rec.get("diene_type") not in (None,"NONE")):
        raise ValueError("EPM 与所填写的二烯组分不符，请核对类别。")
    if rec["material_class"] == "EPDM" and rec.get("oil_phr",0)>0:
        rec["material_class"]="EPDM(充油)"
    rec.setdefault("brand",row["supplier"])
    # 新的中文厂家名也必须能区分，沿用已登记牌号的键。
    old = conn.execute("SELECT grade_key FROM grade WHERE supplier=? COLLATE NOCASE AND grade=? COLLATE NOCASE",
                       (rec["supplier"],rec["grade"])).fetchone()
    rec["grade_key"] = old[0] if old else grade_key(rec["supplier"],rec["grade"])
    with conn:
        existing = conn.execute("SELECT id FROM source WHERE url=?", (row["url"],)).fetchone()
        sid = existing[0] if existing else db.upsert_source(conn, name=row["source"], url=row["url"], kind="manual")
        key = db.upsert_grade(conn, rec)
        location = row["source"] + " · " + row["location"]
        def observe(field, value, position):
            db.add_observation(conn, grade_key=key, source_id=sid, field=field, value_text=str(value),
                               value_num=value if isinstance(value,float) else None, page_ref=position,
                               snippet=f"{row['grade']} | {position} | {field} = {value}")
        for field in (*db.OBSERVED_FIELDS,"note"):
            if field in rec:
                observe(field, rec[field], location)
        for field, label in (("crystallinity","结晶度（质量%）"),("tc","结晶温度 Tc（°C）")):
            if field in row:
                observe(label+" · "+row["thermal_method"],row[field],location)
        if "sample_value" in row:
            observe("配方试片 · "+row["sample_name"]+" · "+row["sample_condition"],row["sample_value"],
                    location+" · "+row["sample_condition"])
        db.refresh_source_counts(conn)
    return key


def progress(message):
    with lock:
        job["message"] = message


def run_task(action, params):
    saved = ""
    try:
        if action == "entry":
            with closing(db.connect()) as conn:
                key = save_entry(conn, params)
            saved = f"已保存 {key}。"
        elif action == "crawl":
            offline = params["mode"] == "offline"
            count = misses = 0
            with closing(db.connect()) as conn:
                selected = [s for s in configured(conn) if params["source"] in ("all",s["url"])]
                for i, source in enumerate(selected,1):
                    progress(f"正在处理 {i}/{len(selected)} · {source['name']}")
                    try:
                        _, n = crawl.ingest_url(conn, source, offline=offline, use_cache=offline)
                    except Exception as exc:
                        conn.rollback()
                        db.log_crawl(conn,source["url"],"error",str(exc))
                        conn.commit()
                        n = 0
                    count += n
                    if not n and source["mode"] != "doc_only":
                        misses += 1
            saved = f"采集处理 {len(selected)} 个入口，入库 {count} 行，{misses} 个入口未取得数据。"
        message, error = saved, False
    except Exception as exc:
        message, error = saved + f"操作未完成：{exc}", True
    with lock:
        job.update(message=message,error=error,busy=False,revision=job["revision"]+1)


class Manager(web.Handler):
    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/manage":
            return self._serve_file(str(ROOT/"epdm/assets/manage.html"))
        if path in ("/assets/manage.css","/assets/manage.js"):
            return self._serve_file(str(ROOT/"epdm"/path.lstrip("/")))
        if path == "/api/manage/state":
            with lock:
                status = job.copy()
            logs = [dict(r) for r in self.conn.execute("SELECT * FROM crawl_log ORDER BY id DESC LIMIT 40")]
            return self._json({"job":status,"logs":logs,"stats":db.stats(self.conn)})
        if path == "/api/manage/library":
            with (ROOT/"data/指标字典.tsv").open(encoding="utf-8") as stream:
                metrics = list(csv.reader(stream,delimiter="\t"))[1:]
            return self._json({"sources":[[s["url"],s["name"]] for s in configured(self.conn)],"metrics":metrics,
                               "suppliers":[r[0] for r in self.conn.execute("SELECT DISTINCT supplier FROM grade ORDER BY supplier") if r[0]]})
        if path in EXPORTS:
            filename, mime = EXPORTS[path]
            try:
                body = export_product(path)
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                return self._json({"error": f"生成 {filename} 失败：{exc}"}, 500)
            self.send_response(200)
            self.send_header("Cache-Control","no-store")
            self.send_header("Content-Type",mime)
            self.send_header("Content-Disposition","attachment; filename*=UTF-8''"+quote(filename))
            self.send_header("Content-Length",str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        return super().do_GET()

    def do_POST(self):
        host = f"127.0.0.1:{self.server.server_port}"
        if self.headers.get("Host") != host or self.headers.get("Origin") != "http://"+host:
            return self._json({"error":"请从本机管理页面提交。"},403)
        try:
            action = {"/api/manage/entry":"entry","/api/manage/crawl":"crawl",
                      "/api/manage/source":"source"}[self.path]
            size = int(self.headers.get("Content-Length","0"))
            if not 0 < size <= 32768 or self.headers.get_content_type() != "application/json":
                raise ValueError("请求格式不正确。")
            params = json.loads(self.rfile.read(size))
            if not isinstance(params,dict):
                raise ValueError("请检查表单内容。")
            if action == "entry":
                params = validate_entry(params)
            known_urls = {s["url"] for s in configured(self.conn)}
            if action == "source":
                url = str(params.get("url","")).strip()
                name = str(params.get("name","")).strip()
                supplier = str(params.get("supplier","")).strip()
                mode = params.get("mode")
                parts = urlsplit(url)
                if not name or not supplier or not parts.hostname or parts.scheme not in ("http","https") or mode not in ("html_table","single_product"):
                    raise ValueError("请填写资料名、厂家、完整网址和网页类型。")
                if url in known_urls:
                    raise ValueError("该网址已在来源列表中。")
                with lock, closing(db.connect()) as writer, writer:
                    writer.execute("INSERT OR IGNORE INTO custom_crawl_source(url,name,supplier,mode) VALUES(?,?,?,?)",
                                   (url,name,supplier,mode))
                return self._json({"url":url,"name":name})
            if action == "crawl" and (params.get("source") not in known_urls | {"all"}
                                      or params.get("mode") not in ("live","offline")):
                raise ValueError("请选择已登记的来源和采集方式。")
        except (ValueError,TypeError,KeyError) as exc:
            return self._json({"error":str(exc)},400)
        with lock:
            if job["busy"]:
                return self._json({"error":"已有操作进行中。"},409)
            job.update(busy=True,error=False,message="正在处理…")
        threading.Thread(target=run_task,args=(action,params),daemon=False).start()
        self._json({"accepted":True},202)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port",type=int,default=8766)
    parser.add_argument("--open",action="store_true")
    args = parser.parse_args()
    try:
        httpd = ThreadingHTTPServer(("127.0.0.1",args.port),Manager)
    except OSError:
        from urllib.request import urlopen
        if args.open:
            address = f"http://127.0.0.1:{args.port}"
            with urlopen(address+"/api/manage/library",timeout=2) as response:
                library = json.load(response)
            if "sources" in library and "metrics" in library:
                webbrowser.open(address+"/manage")
                return
        raise
    with httpd as server, closing(db.connect(check_same_thread=False)) as conn:
        Manager.conn = conn
        url = f"http://127.0.0.1:{server.server_port}/manage"
        print("资源库管理界面",url,flush=True)
        if args.open:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()

