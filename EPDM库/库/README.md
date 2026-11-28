# EPDM 牌号知识库 · 采集 / 检索 / 选型建议

### 日常维护入口

双击本目录的 **启动资源库管理.cmd**。启动窗口保持打开，浏览器访问本机管理页。可选择来源联网更新或重放缓存，登记新的 HTML 网站，录入牌号、热分析和带配方条件的试片数据。采集和录入只更新数据库。需要离线产品时，分别点击「导出检索表 .xlsx」或「导出检索器 .html」，选择文件名和保存位置。浏览器不支持另存为接口时使用其下载设置。管理页右上角可进入实时检索器；左侧可查看指标释义、使用建议及代码分工。通过表单登记的新网站和实测数据保存在 `data/epdm.db`。

**2026-11-27 交付版**包含 243 条 EPDM/EPM 记录。检索器和工作簿均位于本目录。新增来源、字段覆盖、配方试片数据、命令及依赖见[复核与指标使用](../说明/EPDM库复核与指标使用_20261127.md)。运行 `python -m epdm.verify_release` 可核对本地交付物。下文保留原始工作流程及历史版式限制。

面向"电缆附件用乙丙橡胶绝缘基料选型"这一课题的小型工具链：
把散落在原厂目录、经销商页面、厂商 TDS 里的 EPDM 牌号参数**采集进一个库**，
再按结构目标**检索出候选牌号**，并给出**可解释的使用建议**。

设计上只遵守两条硬规矩：

1. **宁缺勿错**：解析不出来的字段留 `NULL`，绝不猜；版式没验证过的 PDF 直接跳过并记日志。
2. **句句可追溯**：每个数值都带来源 URL 与原文片段，任何一条结论都能点回去核对。

---

## 一、目录结构

```
epdm_kb/
├─ epdm/
│  ├─ schema.sql      数据表定义（source / grade / observation / crawl_log）
│  ├─ normalize.py    字段归一化（"60 MU；ML(1+4)，125℃" -> 60, 1+4, 125）
│  ├─ db.py           存库、来源登记、牌号合并、冲突记录
│  ├─ sources.py      抓取源配置（改这里就能加源）
│  ├─ crawl.py        抓取 + 表头驱动解析 + PDF 版式解析
│  ├─ seed.py         本地 xlsx 导入（离线种子数据）
│  ├─ search.py       条件检索 + 加权打分 + 近邻(替代料)
│  ├─ advise.py       使用建议规则引擎
│  ├─ scenarios.py    典型场景的目标画像
│  ├─ web.py          本地 Web 服务（/api/*）+ 单文件离线打包
│  ├─ assets/         前端：index.html / style.css / app.js（原生 JS，无框架）
│  └─ cli.py          命令行入口
├─ data/
│  ├─ epdm.db         SQLite 数据库
│  └─ raw/            抓取内容缓存（可删，重跑会重建）
├─ out/
│  ├─ EPDM检索器.html  离线单文件版（双击即用）
│  ├─ grades.json     全量导出
│  └─ 选型报告.md      场景化报告
└─ tests/             冒烟测试
```

## 二、快速开始

```bash
cd epdm_kb

# 1) 建库
python -m epdm.cli init

# 2) 导入本地已核对的牌号表（离线也能跑）
python -m epdm.cli seed "D:/desktop/EPDM/国内外EPDM_EPM牌号资料_单主表汇总.xlsx"

# 3) 联网增量抓取（遵守 robots.txt，1 次/秒）
python -m epdm.cli crawl

# 4) 看库概况 / 数据体检
python -m epdm.cli stats
python -m epdm.cli check

# 5) 查一个牌号（含来源链接）
python -m epdm.cli show "NORDEL IP 4760P"

# 6) 按结构目标选型
python -m epdm.cli find --ethylene 67 --diene 4.9 --mooney 60 --diene-type ENB --top 8

# 7) 给某个牌号出使用建议
python -m epdm.cli advise "Keltan 5470C"

# 8) 找结构最接近的替代料
python -m epdm.cli near "NORDEL IP 4760P" --top 6 --other-supplier

# 9) 跑典型场景，生成选型报告
python -m epdm.cli report

# 10) 在浏览器里检索（本地服务，实时查库）
python -m epdm.cli web            # 打开 http://127.0.0.1:8765/

# 11) 打包成单文件离线版（可发给别人，不需要 Python）
python -m epdm.cli build          # 生成 out/EPDM检索器.html
```

`crawl --offline` 仅读取仓库的 HTML/PDF 缓存。PDF 解析需要 PATH 中可用的 `pdftotext`。
`crawl --only royalene --no-cache` 尝试实时更新指定来源。实时请求启用 TLS 校验，无法确认 robots.txt 时记录状态并跳过。

导出带出处的单主表：
```powershell
python -m epdm.cli export --path out/EPDM牌号检索主表.csv
```
CSV 使用 UTF-8 BOM，可直接用 Excel 打开。空白表示未披露或未解析。百分数保留原表数字，比较或引用时请查看来源中的组成基准。登记来源数统计 SQLite 中具有观测的不同来源条目，工作簿登记为一个来源。


## 三、检索是怎么打分的

对每个候选牌号，按维度算"与目标的接近度"，再加权平均：

| 维度 | 默认容差 | 默认权重 | 说明 |
|---|---|---|---|
| 第三单体含量 | ±2.0 wt% | 1.2 | 直接决定硫化体系，权重最高 |
| 乙烯含量 | ±6.0 wt% | 1.0 | 关联结晶度、生胶强度、低温性 |
| 门尼黏度 | ±15 MU | 0.8 | 加工负荷；**只在同温度同 ML 条件下可比** |
| 充油量 | ±40 phr | 0.6 | 影响有效橡胶含量与硬度 |
| 应用关键词 | — | 0.7 | 命中应用描述加分 |
| 数据完整度 | — | 0.5 | 缺字段的记录天然降权 |

- 单维得分 `s = max(0, 1 - |实际 - 目标| / 容差)`；字段缺失给 0.35（不判死，但明显降权）。
- 第三单体类型不匹配 → 该维得分 × 0.5；类型匹配 → +0.15。
- 门尼范围筛选要求 ML(1+4)、125℃。目标排序对条件不符或未披露的门尼不给分，并给出原因。
- 候选按数据库记录键保留，物性数值相同的不同完整牌号也会出现。最近邻用于筛查结构相似的试验候选。
- 输出每个维度的得分及原因。评分适用于原胶初筛，电性能需要同配方条件下的验证。


## 四、数据模型（为什么这样设计）

```
source ──1:N── observation ──N:1── grade
```

- `source`：一个网页/PDF 就是一条来源，带 URL、发布方、版本日期、抓取时间、内容哈希。
- `observation`：**一个字段值就是一条观测**，带原文片段。同一个牌号的乙烯含量如果有两个来源，
  就存两条观测，冲突在 `grade.conflict` 里并列写明（`已存 55.1 / 新来源 60.0`），
  **不做平均、不静默覆盖**。
- `grade`：合并后的主记录，`confidence` 只表示"字段齐不齐"，与材料好坏无关。

合并策略（`db.upsert_grade`）：新值补空 → 已有值不覆盖 → 差异记入 `conflict`。
先导入的原厂/已核对数据优先，后抓的经销商页面顶不掉它。

## 五、已知局限（写论文时请如实说明）

1. **PDF 版式覆盖有限**：目前只对 ARLANXEO Keltan 目录与 Mitsui EPT 手册验证过。
   其它版式（如 ENEOS、单牌号 TDS）会返回 `unsupported_pdf_layout` 并跳过——
   因为自动猜列顺序会写进错误数字，比漏抓危害大得多。新增版式只需在 `crawl.py`
   里加一个 `pdf_style` 分支。
2. **图片型 PDF 无法解析**（如 Kumho KEP 目录），需要 OCR 或手工补录。
3. **部分站点有反爬**：ExxonMobil 的 Vistalon 目录返回 403；MatWeb、SpecialChem 等
   数据库也需要人工浏览。工具会记录失败原因，不会静默跳过。
4. **公开资料多为"典型值"**，不是出厂保证值；同一牌号不同地区版本参数可能不同
   （三井上海版与全球版就有差异，库里按来源分别记录）。
5. **没有电导率/击穿等实测数据**：当前牌号表没有同配方、同工况的电性能标签，
   所以选型打分里不含电性能，必须靠实测补上。
6. **Web 服务只适合本机使用**：默认绑定 `127.0.0.1`，没有登录、没有鉴权、没有并发保护。
   要放到多人环境请自行加反向代理与认证——数据库里有整表可读，不要直接暴露到公网。
7. **在线/离线两套打分实现**：Python 一份、JS 一份，虽然公式已对齐并有对照验证，
   但改动时容易漏改一边。若只用一种形态，建议删掉另一条路径。

## 六、Web 界面（两种形态，一套逻辑）

### 6.1 在线模式：`python -m epdm.cli web`

标准库 `http.server` 起本地服务，前端实时查 SQLite。改了数据库刷新页面就生效，不用重新构建。

| 接口 | 作用 |
|---|---|
| `GET /api/stats` | 牌号数、来源数、观测数、按厂家/地区分布 |
| `GET /api/facets` | 筛选项（厂家、第三单体类型、取值范围） |
| `GET /api/search?ethylene=66&diene=4.5&mooney=55&dieneType=ENB&top=20` | 加权检索，返回评分与逐维 breakdown |
| `GET /api/grade?key=DOW\|NORDELIP4760P` | 详情 + 使用建议 + 溯源观测 + 近邻替代料 |
| `GET /api/advise?key=...` | 只要使用建议 |

可用筛选参数：`ethylene/diene/mooney/oil`（目标值）、`ethyleneMin/Max`、`dieneMin/Max`、
`mooneyMin/Max`（硬区间）、`dieneType`、`brand`、`region`、`keyword`、`class`、
`oilFree`（排除充油，含未披露）、`oilZero`（仅明确非充油）、`oilOiled`（仅充油）、`excludeEpm`。

界面能力：

- **场景预设**：直流附件绝缘 / 中压交流 / 通用模压 / 低温柔性 / 高硬度高填充，一键换成对应目标画像。
- **可解释排序**：每张卡片直接列出"该维得分 × 权重 — 为什么"，可折叠进论文的可解释性章节。
- **详情抽屉**：全部字段 + 缺失/冲突警示 + 六类使用建议 + 逐条数据溯源链接 + 结构最近邻（替代料）。
- **深链**：`http://127.0.0.1:8765/?key=ARLANXEO|KELTAN5470C` 可直接打开某个牌号，方便发给导师。

### 6.2 离线模式：`python -m epdm.cli build`

构建时把当前数据库的牌号、观测与预生成建议内联进一个 HTML。双击文件即可离线检索，详情页按来源显示字段观测与公开链接。
网页本地模式读实时 SQLite，离线文件在更新数据库后需重新 build。


## 七、加一个新来源

在 `epdm/sources.py` 里加一条：

```python
dict(name="某某 EPDM 牌号表", url="https://example.com/grades",
     publisher="XX 公司", region="CN", kind="html_table", mode="html_table",
     doc_date="2025-06", license_note="公开产品页，转载注明出处")
```

- 页面是 `<table>` 牌号表 → `mode="html_table"`（表头能认出 牌号/乙烯/ENB/门尼 即可）。
- 单牌号详情页、参数写成"乙烯：47.0wt%" → `mode="single_product"`。
- PDF 目录 → `mode="pdf_table"`，并指定 `pdf_style`。
- 只想登记引用不抓数据 → `mode="doc_only"`。

## 八、伦理与合规

- 默认读取并遵守 `robots.txt`；请求间隔 ≥1 秒；只抓公开产品资料页，不碰登录后内容。
- 抓取内容仅本地缓存用于参数抽取，**不再分发原文**；对外只使用结构化字段并注明出处。
- 转载原厂 TDS 的数值请以原厂最新版本为准；经销商页面的数值仅作交叉参考。
