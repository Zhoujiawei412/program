"use strict";
const el = id => document.getElementById(id);
const sources = new Map();
let metrics = [], logs = [], busy = false, sending = false;
const statusText = {ok:"已入库",parse_empty:"未解析",cache_missing:"无缓存",doc_only:"仅登记",http_error:"下载失败",robots_unavailable:"规则未确认",skipped_robots:"禁止抓取",unsupported_pdf_layout:"版式未适配",error:"处理失败"};
function node(tag,text,cls){
  const n=document.createElement(tag);
  if(text!=null)n.textContent=text;
  if(cls)n.className=cls;
  return n;
}
async function api(path,options){
  const response=await fetch("/api/manage/"+path,options);
  const data=await response.json();
  if(!response.ok)throw Error(data.error || response.statusText);
  return data;
}
function notice(text,error=false){
  el("status").textContent=text;
  el("status").dataset.error=String(error);
}
function disableWrites(){
  document.querySelectorAll("[data-write]").forEach(b=>b.disabled=busy||sending);
}
function refreshLogs(){
  const body=el("logs");body.replaceChildren();
  for(const item of logs){
    if(el("fails").checked && ["ok","doc_only"].includes(item.status))continue;
    const tr=node("tr"), cell=node("td"), link=node("a",sources.get(item.url)||item.url);
    if(/^https?:\/\//i.test(item.url)){link.href=item.url;link.target="_blank";link.rel="noopener";}
    cell.append(link,node("span",item.ts,"time"));
    const result=node("td");result.append(node("span",statusText[item.status]||item.status,"pill"+(item.status==="ok"?" ok":"")));
    let detail=item.detail;
    if(detail==="cache hit")detail=item.status==="ok"?"来自本地缓存":"缓存可读，本次未识别出牌号行";
    if(detail==="ok")detail="联网获取成功";
    tr.append(cell,result,node("td",item.rows_saved||0),node("td",detail));body.append(tr);
  }
  if(!body.children.length){const tr=node("tr"),td=node("td","暂无符合条件的采集记录");td.colSpan=4;tr.append(td);body.append(tr);}
}
let lastRevision=-1;
async function refresh(initial=false){
  const data=await api("state");
  const changed=data.job.revision!==lastRevision;
  if(initial||changed||busy||data.job.busy)notice(data.job.message,data.job.error);
  busy=data.job.busy;lastRevision=data.job.revision;
  el("nGrades").textContent=data.stats.grades;el("nSources").textContent=data.stats.sources;
  el("nConflicts").textContent=data.stats.with_conflict;
  logs=data.logs;refreshLogs();disableWrites();
}
async function perform(action,params){
  if(sending||busy)return;
  sending=true;disableWrites();
  try{
    await api(action,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(params)});
    await refresh(true);
    el("status").scrollIntoView({block:"nearest"});
  }catch(err){notice(err.message,true);el("status").scrollIntoView({block:"nearest"});}
  finally{sending=false;disableWrites();}
}
document.querySelectorAll("nav button").forEach(button=>button.onclick=()=>{
  document.querySelectorAll("nav button").forEach(b=>b.removeAttribute("aria-current"));
  button.setAttribute("aria-current","page");
  document.querySelectorAll(".page").forEach(s=>s.hidden=s.id!==button.dataset.page);
});
function drawMetrics(){
  const query=el("metricQuery").value.trim().toLowerCase(), root=el("dictionary");root.replaceChildren();
  for(const [group,title,use,condition,evidence] of metrics.filter(r=>r.join(" ").toLowerCase().includes(query))){
    const box=node("article",null,"metric");
    box.append(node("small",group),node("strong",title),node("p",use),node("p","比较条件　"+condition),node("p","现有资料　"+evidence));
    root.append(box);
  }
  if(!root.children.length)root.append(node("p","没有匹配项，请换一个指标名称。"));
}
const fields=[
 ["ethylene_wt","乙烯含量（%）","number"],["propylene_wt","丙烯含量（%）","number"],["diene_type","二烯类型",["","ENB","DCPD","VNB","NONE"]],["diene_wt","二烯含量（%）","number"],
 ["mooney_value","门尼黏度（MU）","number"],["mooney_ml","门尼 ML 程序",["","1+4","1+8"]],["mooney_temp","门尼温度（°C）","number"],["oil_phr","充油量（phr）","number"],["density","密度（g/cm³）","number"],["mwd","分子量分布或支化描述","text"],["form","供货形态","text"],["application","用途","text"],["note","资料说明","text"]
];
for(const [key,title,type] of fields){
  const label=node("label",title), input=node(Array.isArray(type)?"select":"input");input.name=key;
  if(Array.isArray(type))type.forEach(v=>input.add(new Option(v||"未披露",v)));
  else{input.type=type;if(type==="number"){input.step="any";if(key!=="mooney_temp")input.min="0";if(key.endsWith("_wt"))input.max="100";}}
  label.append(input);el("materials").append(label);
}
const modules={
 "sources.py":"网站地址、发布方和解析模式。新增自动采集入口从这里登记。",
 "crawl.py":"检查 robots 规则，限速下载或读取缓存，解析网页及 PDF，记录每次结果。",
 "catalogues.py":"按指定厂家的目录版式识别牌号、单位和脚注。",
 "normalize.py / db.py":"规范牌号和单位，合并数据，在 SQLite 中保留来源与冲突。",
 "reviewed.py / seed.py":"分别导入已核录的目录 JSON 和旧版原始资料表。",
 "search.py / scenarios.py / advise.py":"执行范围筛选、场景排序并生成选料建议。",
 "web.py":"提供实时检索接口，并将数据库和检索界面打包为离线 HTML。",
 "workbook_data.py / workbook.mjs":"整理工作表数据并生成 Excel 文件。",
 "verify_release.py":"逐项比较数据库、JSON、Excel 与离线网页。",
 "manager.py / cli.py":"分别提供本管理界面与命令行入口。表单记录直接存入 data/epdm.db。"
};
for(const [name,role] of Object.entries(modules))el("modules").append(node("dt",name),node("dd",role));
el("fails").onchange=refreshLogs;el("metricQuery").oninput=drawMetrics;
for(const [id,action] of [["crawlForm","crawl"],["entryForm","entry"]]){
  el(id).onsubmit=e=>{e.preventDefault();perform(action,Object.fromEntries(new FormData(e.target)));};
}
const products = {
  excel: {name:"EPDM牌号检索主表.xlsx", label:"Excel 检索表", mime:"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ext:".xlsx"},
  html: {name:"EPDM检索器.html", label:"离线检索器", mime:"text/html", ext:".html"}
};
async function exportProduct(button) {
  const kind = button.dataset.export;
  const product = products[kind];
  const status = el("exportStatus");
  let handle;
  button.disabled = true;
  try {
    if (typeof window.showSaveFilePicker === "function") {
      try {
        handle = await window.showSaveFilePicker({
          id:"epdm-" + kind, suggestedName:product.name,
          types:[{description:product.label,accept:{[product.mime]:[product.ext]}}]
        });
      } catch (err) {
        if (err.name !== "SecurityError" && err.name !== "NotAllowedError" && err.name !== "TypeError") throw err;
      }
    }
    status.textContent = "正在生成" + product.label + "…";
    const response = await fetch("/download/" + kind, {cache:"no-store"});
    if (!response.ok) {
      const detail = await response.json().catch(()=>({}));
      throw Error(detail.error || "本地服务未能生成文件");
    }
    const blob = await response.blob();
    if (handle) {
      const stream = await handle.createWritable();
      try {
        await stream.write(blob);
        await stream.close();
      } catch (err) {
        await stream.abort().catch(()=>{});
        throw err;
      }
      status.textContent = "已保存 " + handle.name;
    } else {
      const link = document.createElement("a");
      const url = URL.createObjectURL(blob);
      link.href = url;
      link.download = product.name;
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(()=>URL.revokeObjectURL(url),60000);
      status.textContent = product.label + "已提交浏览器下载。";
    }
  } catch (err) {
    status.textContent = err.name === "AbortError" ? "已取消导出。" : "导出失败：" + err.message;
  } finally {
    button.disabled = false;
  }
}
document.querySelectorAll("[data-export]").forEach(button=>{
  button.onclick = ()=>exportProduct(button);
});
el("sourceForm").onsubmit=async event=>{
  event.preventDefault();
  const form=event.target;
  sending=true;disableWrites();
  try{
    const data=await api("source",{method:"POST",headers:{"Content-Type":"application/json"},
                                  body:JSON.stringify(Object.fromEntries(new FormData(form)))});
    sources.set(data.url,data.name);
    el("sources").add(new Option(data.name,data.url,true,true));
    notice("已登记并选中新来源，可以开始采集。");form.reset();form.closest("details").open=false;
  }catch(err){notice(err.message,true);}
  finally{sending=false;disableWrites();el("status").scrollIntoView({block:"nearest"});}
};
async function boot(){
  const data=await api("library");
  el("sources").add(new Option("全部已配置来源","all"));
  for(const [url,name] of data.sources){sources.set(url,name);el("sources").add(new Option(name,url));}
  data.suppliers.forEach(s=>el("suppliers").append(new Option(s,s)));
  metrics=data.metrics;drawMetrics();await refresh(true);
  async function poll(){try{await refresh();}catch(err){notice("无法连接本地服务，请检查启动窗口。",true);}setTimeout(poll,busy?850:5000);}
  setTimeout(poll,850);
}
boot().catch(err=>notice(err.message,true));
