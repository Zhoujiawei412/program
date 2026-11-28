-- EPDM 牌号知识库 schema (SQLite)
-- 设计原则：
--   1) 一个"牌号事实"由多条"观测(observation)"支撑，观测带来源和原文片段，便于溯源与冲突排查。
--   2) grade 表存放合并后的主记录；冲突字段不强行取平均，而是在 note 里说明。
--   3) 缺失一律用 NULL，绝不用 0 代替（充油量、ENB 含量尤其如此）。

PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS custom_crawl_source (
    url TEXT PRIMARY KEY, name TEXT NOT NULL, supplier TEXT NOT NULL,
    mode TEXT NOT NULL CHECK(mode IN ('html_table','single_product'))
);

CREATE TABLE IF NOT EXISTS source (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,              -- 来源名称，如 "Lion EPDM selector guide"
    publisher     TEXT,                       -- 出版社/厂家/经销商
    kind          TEXT,                       -- html_table / html_text / pdf / manual
    url           TEXT NOT NULL,
    region        TEXT,                       -- CN / GLOBAL / JP / KR / EU
    doc_date      TEXT,                       -- 文档标注的版本或日期（未标则 NULL）
    license_note  TEXT,                       -- 版权/使用限制备注
    fetched_at    TEXT,
    http_status   INTEGER,
    content_hash  TEXT,
    bytes         INTEGER,
    UNIQUE(url)
);

CREATE TABLE IF NOT EXISTS grade (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    grade_key      TEXT NOT NULL UNIQUE,      -- 归一化唯一键 supplier|grade
    grade          TEXT NOT NULL,             -- 原始完整牌号（保留后缀）
    brand          TEXT,                      -- NORDEL IP / Keltan / Mitsui EPT ...
    supplier       TEXT,                      -- Dow / ARLANXEO / 中石化三井 ...
    region         TEXT,                      -- CN / GLOBAL
    material_class TEXT,                      -- EPDM / EPDM(充油) / EPDM(液体) / EPM
    ethylene_wt    REAL,                      -- 乙烯 wt%
    propylene_wt   REAL,                      -- 丙烯 wt%（仅在来源直接给出时填）
    diene_type     TEXT,                      -- ENB / DCPD / VNB / NULL / 'NONE'(EPM)
    diene_wt       REAL,                      -- 第三单体 wt%
    mooney_value   REAL,                      -- 门尼值
    mooney_ml      TEXT,                      -- ML(1+4) / ML(1+8)
    mooney_temp    REAL,                      -- 门尼测试温度 ℃
    oil_phr        REAL,                      -- 充油量 phr（NULL = 未披露）
    density        REAL,                      -- g/cm3
    mwd            TEXT,                      -- 窄/中等/宽/双峰
    form           TEXT,                      -- 胶包/颗粒/易碎胶包/液体
    application    TEXT,                      -- 应用领域原文
    n_sources      INTEGER DEFAULT 1,
    confidence     REAL,                      -- 0-1，字段完整度 × 来源可靠性
    missing        TEXT,                      -- 缺失字段列表（分号分隔）
    conflict       TEXT,                      -- 冲突说明
    note           TEXT,
    first_seen     TEXT,
    last_seen      TEXT
);

CREATE INDEX IF NOT EXISTS idx_grade_brand   ON grade(brand);
CREATE INDEX IF NOT EXISTS idx_grade_region  ON grade(region);
CREATE INDEX IF NOT EXISTS idx_grade_diene   ON grade(diene_type);
CREATE INDEX IF NOT EXISTS idx_grade_eth     ON grade(ethylene_wt);
CREATE INDEX IF NOT EXISTS idx_grade_mooney  ON grade(mooney_value);

CREATE TABLE IF NOT EXISTS observation (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    grade_key  TEXT NOT NULL,
    source_id  INTEGER NOT NULL REFERENCES source(id) ON DELETE CASCADE,
    field      TEXT NOT NULL,       -- ethylene_wt / diene_wt / mooney_value / oil_phr ...
    value_text TEXT,                -- 原文写法，如 "67 wt%"、"60 MU；ML(1+4)，125°C"
    value_num  REAL,                -- 解析出的数值（无法解析则 NULL）
    page_ref   TEXT,                -- 页码/表名/行号
    snippet    TEXT,                -- 原始行片段，用于人工核验
    fetched_at TEXT,
    UNIQUE(grade_key, source_id, field, value_text)
);

CREATE INDEX IF NOT EXISTS idx_obs_grade ON observation(grade_key);

CREATE TABLE IF NOT EXISTS crawl_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    url        TEXT,
    status     TEXT,      -- ok / http_error / parse_empty / skipped_robots / cached
    detail     TEXT,
    rows_found INTEGER,
    rows_saved INTEGER,
    ts         TEXT
);

-- 便于检索的宽视图
CREATE VIEW IF NOT EXISTS v_grade AS
SELECT g.*,
       (SELECT COUNT(*) FROM observation o WHERE o.grade_key = g.grade_key) AS n_obs
FROM grade g;
