/* EPDM 牌号检索器 —— 纯原生 JS，无框架。
   同一套逻辑支持两种运行方式：
     · 在线：window.EPDM_DATA 不存在 → 走 /api/* 实时查 SQLite
     · 离线：构建时把数据写成 window.EPDM_DATA → 在浏览器里本地打分
   打分公式与 Python 侧 epdm/search.py 保持一致（改动时两边都要改）。 */
(function () {
  "use strict";

  // ---------------------------------------------------------------- 常量
  var DEFAULT_W = { diene: 1.2, ethylene: 1.0, mooney: 0.8, oil: 0.6, application: 0.7, completeness: 0.5 };
  var W_LABEL = {
    diene: "第三单体含量", ethylene: "乙烯含量", mooney: "门尼黏度",
    oil: "充油量", application: "应用关键词", completeness: "数据完整度"
  };
  var MISSING_SCORE = 0.35;

  var PRESETS = [
    { id: "dc", name: "直流附件绝缘", e: 66, d: 4.5, m: 55, oil: "nofree", type: "ENB",
      apps: ["电缆", "绝缘", "附件", "cable"],
      tip: "直流下空间电荷与电导主导：中等偏高乙烯保证尺寸稳定，中等 ENB 保证可硫化又不过多残余双键，优先非充油以排除油品变量。" },
    { id: "mv", name: "中压交流绝缘", e: 62, d: 4.5, m: 55, oil: "", type: "ENB",
      apps: ["电缆", "绝缘", "cable"],
      tip: "交流下以介损与耐热为主，加工性权重更高；充油与否按硬度需求选。" },
    { id: "mold", name: "通用模压密封", e: 58, d: 5.5, m: 55, oil: "", type: "ENB",
      apps: ["模压", "密封", "制品"],
      tip: "要求流动性与压缩永久变形平衡，中乙烯、中高 ENB 是常规选择。" },
    { id: "cold", name: "低温柔性制品", e: 52, d: 4.5, m: 45, oil: "", type: "ENB",
      apps: ["胶管", "低温", "柔性"],
      tip: "低乙烯降低结晶倾向，Tg 与低温脆化表现更好；门尼偏低便于低温成型。" },
    { id: "hard", name: "高硬度高填充", e: 70, d: 5, m: 70, oil: "", type: "ENB",
      apps: ["高硬度", "填充"],
      tip: "高乙烯提供生胶强度，高门尼承受高填充；注意混炼生热与焦烧。" },
    { id: "custom", name: "自由检索", e: null, d: null, m: null, oil: "", type: "",
      apps: [], tip: "不预设目标，只看硬性过滤条件。" }
  ];

  var OFF = !!window.EPDM_DATA;
  var DATA = window.EPDM_DATA || null;
  var state = {
    weights: Object.assign({}, DEFAULT_W),
    brandSet: new Set(),
    preset: null,
    results: [],
    lastQuery: 0
  };

  // ---------------------------------------------------------------- 小工具
  function $(id) { return document.getElementById(id); }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function fmt(v, unit, zeroText) {
    if (v === null || v === undefined || v === "") return zeroText || "—";
    if (v === 0 && zeroText) return zeroText;
    return (Math.round(v * 100) / 100) + (unit ? " " + unit : "");
  }
  function boldify(s) {
    return esc(s).replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  }
  function numOr(v) { return (v === "" || v === null || isNaN(v)) ? null : Number(v); }
  function debounce(fn, ms) {
    var t; return function () { var a = arguments, c = this; clearTimeout(t); t = setTimeout(function () { fn.apply(c, a); }, ms || 220); };
  }

  // ---------------------------------------------------------------- 打分（镜像 Python）
  function dim(v, target, tol) {
    if (target === null || target === undefined) return { s: 0, why: "未指定" };
    if (v === null || v === undefined) return { s: MISSING_SCORE, why: "库内缺失该字段" };
    var d = Math.abs(v - target), s = Math.max(0, 1 - d / tol);
    var tag = d <= tol * 0.25 ? "高度吻合" : (d <= tol ? "可接受" : "偏离较大");
    return { s: s, why: "目标 " + target + " / 实际 " + v + "，偏差 " + (Math.round(d * 100) / 100) + "（" + tag + "）" };
  }

  function scoreItem(g, t) {
    var b = {}, w = state.weights;

    var e = dim(g.ethylene_wt, t.ethylene, t.tolEthylene);
    b.ethylene = { score: e.s, why: e.why, weight: w.ethylene };

    var d = dim(g.diene_wt, t.diene, t.tolDiene);
    var whyD = d.why, sD = d.s;
    if (t.dieneType) {
      if ((g.diene_type || "") === t.dieneType) { sD = Math.min(1, sD + 0.15); whyD += "；第三单体类型匹配"; }
      else { sD = sD * 0.5; whyD += "；第三单体类型不匹配（-50%）"; }
    }
    b.diene = { score: sD, why: whyD, weight: w.diene };

    var m = dim(g.mooney_value, t.mooney, t.tolMooney);
    if (t.mooney != null && (g.mooney_ml !== "1+4" || g.mooney_temp !== 125)) {
      m = { s: 0, why: "缺少同条件门尼（ML(1+4)、125℃），本维不计分" };
    }
    b.mooney = { score: m.s, why: m.why, weight: w.mooney };

    var o = dim(g.oil_phr, t.oil, 40);
    b.oil = { score: o.s, why: o.why, weight: w.oil };

    var sA = 0, whyA = "";
    if (t.apps && t.apps.length) {
      var hay = (g.application || g.note || "").toLowerCase();
      var hits = t.apps.filter(function (k) { return hay.indexOf(String(k).toLowerCase()) >= 0; });
      if (hits.length) { sA = Math.min(1, 0.6 + 0.2 * hits.length); whyA = "应用描述命中：" + hits.join("、"); }
      else whyA = "无应用关键词命中";
    }
    b.application = { score: sA, why: whyA || "未指定应用关键词", weight: w.application };

    var comp = g.confidence || 0;
    b.completeness = { score: comp, why: "字段完整度 " + comp.toFixed(2) + "；缺失：" + (g.missing || "无"), weight: w.completeness };

    var wsum = 0, tot = 0;
    Object.keys(b).forEach(function (k) { wsum += b[k].weight; tot += b[k].score * b[k].weight; });
    return { score: wsum ? tot / wsum : 0, breakdown: b };
  }

  function passFilter(g, f) {
    if (f.excludeEpm && g.material_class === "EPM") return false;
    if (f.brands.length && f.brands.indexOf(g.brand) < 0) return false;
    if (f.dieneType && (g.diene_type || "") !== f.dieneType) return false;
    var oiled = g.oil_phr > 0 || (g.material_class || "").includes("充油");
    if (f.oil === "nofree" && oiled) return false;
    if (f.oil === "free" && !(g.oil_phr === 0)) return false;
    if (f.oil === "oiled" && !oiled) return false;
    if (f.ethMin != null && (g.ethylene_wt == null || !(g.ethylene_wt >= f.ethMin))) return false;
    if (f.ethMax != null && (g.ethylene_wt == null || !(g.ethylene_wt <= f.ethMax))) return false;
    if (f.dieneMin != null && (g.diene_wt == null || !(g.diene_wt >= f.dieneMin))) return false;
    if (f.dieneMax != null && (g.diene_wt == null || !(g.diene_wt <= f.dieneMax))) return false;
    if ((f.mooneyMin != null || f.mooneyMax != null) &&
        (g.mooney_ml !== "1+4" || g.mooney_temp !== 125)) return false;
    if (f.mooneyMin != null && (g.mooney_value == null || !(g.mooney_value >= f.mooneyMin))) return false;
    if (f.mooneyMax != null && (g.mooney_value == null || !(g.mooney_value <= f.mooneyMax))) return false;
    if (f.keyword) {
      var hay = [g.grade, g.brand, g.supplier, g.application, g.note, g.material_class].join(" ").toLowerCase();
      if (hay.indexOf(f.keyword.toLowerCase()) < 0) return false;
    }
    return true;
  }

  // ---------------------------------------------------------------- 状态读取
  function readTargets() {
    var t = { apps: [] };
    t.ethylene = $("useEthylene").checked ? Number($("fEthylene").value) : null;
    t.diene = $("useDiene").checked ? Number($("fDiene").value) : null;
    t.mooney = $("useMooney").checked ? Number($("fMooney").value) : null;
    t.tolEthylene = Number($("tolEthylene").value) || 6;
    t.tolDiene = Number($("tolDiene").value) || 2;
    t.tolMooney = Number($("tolMooney").value) || 15;
    t.oil = $("fOil").value === "free" || $("fOil").value === "nofree" ? 0 : null;
    t.dieneType = $("fDieneType").value || "";
    var p = PRESETS.filter(function (x) { return x.id === state.preset; })[0];
    if (p && p.apps) t.apps = p.apps;
    return t;
  }

  function readFilters() {
    return {
      brands: Array.from(state.brandSet),
      dieneType: $("fDieneType").value || "",
      oil: $("fOil").value || "",
      excludeEpm: $("fExcludeEpm").checked,
      ethMin: numOr($("fEthMin").value), ethMax: numOr($("fEthMax").value),
      dieneMin: numOr($("fDieneMin").value), dieneMax: numOr($("fDieneMax").value),
      mooneyMin: numOr($("fMooneyMin").value), mooneyMax: numOr($("fMooneyMax").value),
      keyword: ($("fKeyword").value || "").trim(),
      top: Number($("fTop").value) || 20
    };
  }

  // ---------------------------------------------------------------- 查询
  function localSearch(t, f) {
    var items = [];
    DATA.grades.forEach(function (g) {
      if (!passFilter(g, f)) return;
      var r = scoreItem(g, t);
      items.push({ grade: g, score: Math.round(r.score * 10000) / 10000, breakdown: r.breakdown });
    });
    items.sort(function (a, b) {
      return (b.score - a.score) || ((b.grade.confidence || 0) - (a.grade.confidence || 0)) ||
        (a.grade.grade_key < b.grade.grade_key ? -1 : 1);
    });
    return items.slice(0, f.top);
  }

  function remoteSearch(t, f) {
    var q = new URLSearchParams();
    if (t.ethylene != null) q.set("ethylene", t.ethylene);
    if (t.diene != null) q.set("diene", t.diene);
    if (t.mooney != null) q.set("mooney", t.mooney);
    if (t.oil === 0) q.set("oil", 0);
    if (t.dieneType) q.set("dieneType", t.dieneType);
    if (t.apps.length) q.set("apps", t.apps.join(","));
    q.set("top", f.top);
    f.brands.forEach(function (brand) { q.append("brands", brand); });
    Object.keys(state.weights).forEach(function (name) {
      q.set("weight_" + name, state.weights[name]);
    });
    q.set("tol_ethylene", t.tolEthylene);
    q.set("tol_diene", t.tolDiene);
    q.set("tol_mooney", t.tolMooney);
    if (f.keyword) q.set("keyword", f.keyword);
    if (f.ethMin != null) q.set("ethyleneMin", f.ethMin);
    if (f.ethMax != null) q.set("ethyleneMax", f.ethMax);
    if (f.dieneMin != null) q.set("dieneMin", f.dieneMin);
    if (f.dieneMax != null) q.set("dieneMax", f.dieneMax);
    if (f.mooneyMin != null) q.set("mooneyMin", f.mooneyMin);
    if (f.mooneyMax != null) q.set("mooneyMax", f.mooneyMax);
    if (f.oil === "nofree") q.set("oilFree", 1);
    if (f.oil === "free") q.set("oilZero", 1);
    if (f.oil === "oiled") q.set("oilOiled", 1);
    if (f.excludeEpm) q.set("excludeEpm", 1);
    var token = ++state.lastQuery;
    return fetch("/api/search?" + q.toString())
      .then(function (r) { return r.json(); })
      .then(function (d) { return token === state.lastQuery ? d.items : null; });
  }

  function search() {
    var t = readTargets(), f = readFilters();
    $("labEthylene").textContent = t.ethylene == null ? "不限" : t.ethylene + " wt%";
    $("labDiene").textContent = t.diene == null ? "不限" : t.diene + " wt%";
    $("labMooney").textContent = t.mooney == null ? "不限" : t.mooney + " MU";
    $("fEthylene").value = t.ethylene == null ? 66 : t.ethylene;
    $("fDiene").value = t.diene == null ? 4.5 : t.diene;
    $("fMooney").value = t.mooney == null ? 55 : t.mooney;

    if (OFF) {
      state.results = localSearch(t, f);
      render(state.results);
    } else {
      remoteSearch(t, f).then(function (items) {
        if (!items) return;
        state.results = items;
        render(items);
      }).catch(function () {
        $("results").innerHTML = '<div class="empty">接口请求失败：请确认服务仍在运行（python -m epdm.cli web）。</div>';
      });
    }
  }

  // ---------------------------------------------------------------- 渲染
  function render(items) {
    $("count").textContent = items.length;
    var box = $("results");
    if (!items.length) {
      box.innerHTML = '<div class="empty">没有命中的牌号。<br>可以放宽容差、取消"排除 EPM"，或去掉厂家限制。</div>';
      return;
    }
    box.innerHTML = items.map(function (it, i) {
      var g = it.grade, pct = Math.round(it.score * 100);
      var whys = Object.keys(it.breakdown)
        .filter(function (k) { return it.breakdown[k].score > 0.001 || (k === "mooney" && it.breakdown[k].why.indexOf("缺少同条件") === 0); })
        .sort(function (a, b) { return it.breakdown[b].score - it.breakdown[a].score; })
        .slice(0, 3)
        .map(function (k) {
          return '<div><span class="k">' + W_LABEL[k] + '</span> ' +
            it.breakdown[k].score.toFixed(2) + " × " + it.breakdown[k].weight.toFixed(1) +
            " — " + esc(it.breakdown[k].why) + "</div>";
        }).join("");

      var tags = [];
      if (g.region) tags.push('<span class="tag region" title="资料发布地区，不等于生产地">' + esc(g.region) + "</span>");
      if (g.material_class === "EPM") tags.push('<span class="tag epm">EPM 二元</span>');
      if (g.oil_phr > 0) tags.push('<span class="tag oil">充油 ' + g.oil_phr + " phr</span>");

      return '<article class="card" tabindex="0" role="button" data-key="' + esc(g.grade_key) + '">' +
        "<div>" +
          '<div class="card-head"><span class="card-rank">#' + (i + 1) + "</span>" +
            '<span class="card-grade">' + esc(g.grade) + "</span>" +
            '<span class="tag">' + esc(g.brand || g.supplier || "—") + "</span>" + tags.join("") + "</div>" +
          '<div class="params">' +
            "<span><i>乙烯</i><b>" + fmt(g.ethylene_wt, "wt%") + "</b></span>" +
            "<span><i>第三单体</i><b>" + (g.diene_type ? esc(g.diene_type) : "—") +
              (g.diene_wt != null ? " " + fmt(g.diene_wt, "wt%") : "") + "</b></span>" +
            "<span><i>门尼</i><b>" + fmt(g.mooney_value, "MU") +
              (g.mooney_ml ? " ML(" + g.mooney_ml + ")" : "") +
              (g.mooney_temp ? "@" + g.mooney_temp + "℃" : "") + "</b></span>" +
            "<span><i>充油</i><b>" + fmt(g.oil_phr, "phr", "未披露") + "</b></span>" +
            "<span><i>形态</i><b>" + esc(g.form || "—") + "</b></span>" +
          "</div>" +
          (whys ? '<div class="why">' + whys + "</div>" : "") +
          (g.conflict ? '<div class="warnline">⚠ 来源冲突：' + esc(String(g.conflict).slice(0, 80)) + "</div>" : "") +
          (g.missing ? '<div class="missline">缺：' + esc(g.missing) + "</div>" : "") +
        "</div>" +
        '<div class="score"><div class="score-val">' + it.score.toFixed(3) + "</div>" +
          '<div class="score-bar"><i style="width:' + pct + '%"></i></div>' +
          '<div class="score-lab">结构接近度</div></div>' +
      "</article>";
    }).join("");
  }

  // ---------------------------------------------------------------- 详情
  function openDetail(key) {
    var drawer = $("drawer");
    drawer.classList.add("open");
    drawer.setAttribute("aria-hidden", "false");
    $("drawerBody").innerHTML = '<div class="empty">加载中…</div>';

    var p;
    if (OFF) {
      var g = DATA.grades.filter(function (x) { return x.grade_key === key; })[0];
      p = Promise.resolve({
        grade: g, advice: DATA.advice[key], observations: DATA.observations[key] || [],
        neighbours: DATA.neighbours[key] || []
      });
    } else {
      p = fetch("/api/grade?key=" + encodeURIComponent(key)).then(function (r) { return r.json(); });
    }
    p.then(renderDetail).catch(function (e) {
      $("drawerBody").innerHTML = '<div class="empty">加载失败：' + esc(e.message) + "</div>";
    });
  }

  function renderDetail(d) {
    var g = d.grade;
    if (!g) { $("drawerBody").innerHTML = '<div class="empty">未找到该牌号。</div>'; return; }
    var rows = [
      ["厂家", g.supplier], ["品牌", g.brand], ["地区", g.region], ["材料类别", g.material_class],
      ["乙烯", fmt(g.ethylene_wt, "wt%")], ["丙烯", fmt(g.propylene_wt, "wt%")],
      ["第三单体类型", g.diene_type], ["第三单体含量", fmt(g.diene_wt, "wt%")],
      ["门尼", g.mooney_value != null ? fmt(g.mooney_value, "MU") + (g.mooney_ml ? " ML(" + g.mooney_ml + ")" : "") + (g.mooney_temp ? " @ " + g.mooney_temp + "℃" : "") : "—"],
      ["充油", g.oil_phr === null || g.oil_phr === undefined ? "未披露（≠0）" : fmt(g.oil_phr, "phr", "非充油")],
      ["密度", fmt(g.density, "g/cm³")], ["分子量分布或支化描述", g.mwd], ["供货形态", g.form],
      ["数据完整度", (g.confidence || 0).toFixed(2) + (g.missing ? "（缺 " + g.missing + "）" : "")],
      ["来源数量", g.n_sources]
    ].map(function (kv) {
      var v = kv[1];
      var na = (v === null || v === undefined || v === "");
      return '<div class="k">' + kv[0] + '</div><div class="v' + (na ? " na" : "") + '">' +
        esc(na ? "—" : v) + "</div>";
    }).join("");

    var html = '<h2 class="d-title">' + esc(g.grade) + "</h2>" +
      '<div class="d-sub">' + esc(g.brand || g.supplier || "—") +
        (g.region ? " · " + esc(g.region) : "") + " · " + esc(g.material_class || "") + "</div>";

    if (g.application) html += '<div class="note">应用：' + boldify(g.application) + "</div>";
    if (g.conflict) html += '<div class="note danger">来源冲突（以原厂现行 TDS 为准）：' + esc(g.conflict) + "</div>";
    if (g.note) html += '<div class="note">备注：' + boldify(g.note) + "</div>";

    html += '<div class="d-sec"><h3>关键参数</h3><div class="kv">' + rows + "</div></div>";

    if (d.advice) {
      html += '<div class="d-sec"><h3>使用建议</h3>';
      Object.keys(d.advice).forEach(function (sec) {
        html += '<div class="adv"><h4>' + esc(sec) + "</h4><ul>" +
          d.advice[sec].map(function (li) { return "<li>" + boldify(li) + "</li>"; }).join("") +
          "</ul></div>";
      });
      html += "</div>";
    }

    if (d.neighbours && d.neighbours.length) {
      html += '<div class="d-sec"><h3>结构最接近（可作为替代料交叉验证）</h3><div class="near">' +
        d.neighbours.map(function (n) {
          return '<span class="chip" data-goto="' + esc(n.key) + '">' + esc(n.grade) +
            " · 距离 " + n.distance + "</span>";
        }).join("") + "</div></div>";
    }

    if (d.observations && d.observations.length) {
      html += '<div class="d-sec"><h3>来源与试验条件</h3>';
      var groups = new Map();
      d.observations.forEach(function (o) {
        if (!groups.has(o.url)) groups.set(o.url, []);
        groups.get(o.url).push(o);
      });
      var labels = {
        ethylene_wt: "乙烯 (%)", propylene_wt: "丙烯 (%)", diene_type: "第三单体",
        diene_wt: "二烯 (%)", mooney_value: "门尼 (MU)", mooney_ml: "ML 条件",
        mooney_temp: "门尼温度 (℃)", oil_phr: "充油 (phr)", density: "密度 (g/cm³)",
        mwd: "分布或结构", form: "形态", application: "用途", note: "说明"
      };
      groups.forEach(function (items) {
        var first = items[0];
        var refs = new Set();
        items.forEach(function (o) {
          var matches = (o.reference || "").match(/https?:[^\s，；|<>]+/g) || [];
          matches.forEach(function (url) { refs.add(url); });
        });
        if (/^https?:/i.test(first.url)) refs.add(first.url);
        html += '<details class="src"><summary>' + esc(first.source) +
          (first.docDate ? " · " + esc(first.docDate) : "") + '</summary>';
        refs.forEach(function (url) {
          html += '<div><a href="' + esc(url) + '" target="_blank" rel="noopener">' + esc(url) + "</a></div>";
        });
        html += "<ul>" + items.map(function (o) {
          return "<li>" + esc(labels[o.field] || o.field) + "　" + esc(o.value) +
            (o.location ? " · " + esc(o.location) : "") + "</li>";
        }).join("") + "</ul></details>";
      });
      html += "</div>";
    }

    $("drawerBody").innerHTML = html;
  }

  // ---------------------------------------------------------------- 侧栏渲染
  function renderFacets(f) {
    [["ethylene","fEthylene"],["diene","fDiene"],["mooney","fMooney"]].forEach(function (pair) {
      var bounds = (f.range || {})[pair[0]];
      if (bounds && bounds[0] != null && bounds[1] != null) {
        $(pair[1]).min = Math.floor(bounds[0]);
        $(pair[1]).max = Math.ceil(bounds[1]);
      }
    });
    var box = $("brandList");
    box.innerHTML = (f.brands || []).map(function (b) {
      return '<label><input type="checkbox" data-brand="' + esc(b.brand) + '"> ' +
        esc(b.brand || "未署名") + '<span class="cnt">' + b.c + "</span></label>";
    }).join("");
  }

  function renderWeights() {
    $("weights").innerHTML = Object.keys(DEFAULT_W).map(function (k) {
      return '<div class="wrow"><span>' + W_LABEL[k] + '</span>' +
        '<input type="range" data-w="' + k + '" min="0" max="2" step="0.1" value="' + state.weights[k] + '">' +
        "<b>" + state.weights[k].toFixed(1) + "</b></div>";
    }).join("");
  }

  function renderPresets() {
    $("presets").innerHTML = PRESETS.map(function (p) {
      return '<span class="chip' + (state.preset === p.id ? " on" : "") + '" data-preset="' + p.id + '">' + p.name + "</span>";
    }).join("");
  }

  function applyPreset(id) {
    var p = PRESETS.filter(function (x) { return x.id === id; })[0];
    if (!p) return;
    state.preset = id;
    $("useEthylene").checked = p.e != null;
    $("useDiene").checked = p.d != null;
    $("useMooney").checked = p.m != null;
    if (p.e != null) $("fEthylene").value = p.e;
    if (p.d != null) $("fDiene").value = p.d;
    if (p.m != null) $("fMooney").value = p.m;
    $("fDieneType").value = p.type || "";
    $("fOil").value = p.oil || "";
    renderPresets();
    var tip = document.querySelector(".sidebar .hint");
    if (tip) tip.textContent = p.tip;
    search();
  }

  function resetAll() {
    state.preset = null;
    ["useEthylene", "useDiene", "useMooney"].forEach(function (id) { $(id).checked = false; });
    ["fEthMin", "fEthMax", "fDieneMin", "fDieneMax", "fMooneyMin", "fMooneyMax", "fKeyword"].forEach(function (id) { $(id).value = ""; });
    $("fDieneType").value = ""; $("fOil").value = "";
    state.brandSet.clear();
    document.querySelectorAll("[data-brand]").forEach(function (c) { c.checked = false; });
    state.weights = Object.assign({}, DEFAULT_W);
    renderWeights(); renderPresets(); search();
  }

  // ---------------------------------------------------------------- 事件绑定
  function bind() {
    $("btnCatalogue").addEventListener("click", function () {
      var keyword = $("fKeyword").value;
      $("fExcludeEpm").checked = false;
      resetAll();
      $("fKeyword").value = keyword;
      search();
      $("fKeyword").focus();
    });
    $("results").addEventListener("keydown", function (ev) {
      if (ev.target.dataset.key && (ev.key === "Enter" || ev.key === " ")) {
        ev.preventDefault();
        openDetail(ev.target.dataset.key);
      }
    });
    document.addEventListener("input", debounce(function (ev) {
      var t = ev.target;
      if (t.matches("input[type=range],input[type=number],input[type=text],input[type=checkbox],select")) search();
    }, 200));

    document.addEventListener("change", function (ev) {
      var t = ev.target;
      if (t.dataset && t.dataset.brand !== undefined) {
        if (t.checked) state.brandSet.add(t.dataset.brand); else state.brandSet.delete(t.dataset.brand);
        search();
      }
    });

    $("presets").addEventListener("click", function (ev) {
      var el = ev.target.closest("[data-preset]");
      if (el) applyPreset(el.dataset.preset);
    });

    $("weights").addEventListener("input", function (ev) {
      var k = ev.target.dataset.w;
      if (!k) return;
      state.weights[k] = Number(ev.target.value);
      ev.target.parentNode.querySelector("b").textContent = state.weights[k].toFixed(1);
    });

    $("btnReset").addEventListener("click", resetAll);

    $("results").addEventListener("click", function (ev) {
      var card = ev.target.closest("[data-key]");
      if (card) openDetail(card.dataset.key);
    });

    $("drawer").addEventListener("click", function (ev) {
      if (ev.target.dataset.close) closeDrawer();
      var go = ev.target.closest("[data-goto]");
      if (go) openDetail(go.dataset.goto);
    });
    document.addEventListener("keydown", function (ev) { if (ev.key === "Escape") closeDrawer(); });
  }

  function closeDrawer() {
    var d = $("drawer");
    d.classList.remove("open");
    d.setAttribute("aria-hidden", "true");
  }

  // ---------------------------------------------------------------- 启动
  function boot() {
    var badge = $("modeBadge");
    if (OFF) {
      badge.textContent = "离线版";
      badge.classList.add("offline");
      var st = DATA.stats || {};
      $("stats").innerHTML = "<span><b>" + (st.grades || DATA.grades.length) + "</b> 牌号</span>" +
        "<span><b>" + (st.sources || "—") + "</b> 来源</span>" +
        "<span><b>" + (st.observations || "—") + "</b> 字段观测</span>";
      renderFacets(DATA.facets || {});
      renderWeights(); renderPresets(); bind();
      applyPreset("dc");
      openFromUrl();
    } else {
      badge.textContent = "在线";
      Promise.all([
        fetch("/api/stats").then(function (r) { return r.json(); }),
        fetch("/api/facets").then(function (r) { return r.json(); })
      ]).then(function (res) {
        var st = res[0] || {};
        $("stats").innerHTML = "<span><b>" + (st.grades || 0) + "</b> 牌号</span>" +
          "<span><b>" + (st.sources || 0) + "</b> 来源</span>" +
          "<span><b>" + (st.observations || 0) + "</b> 字段观测</span>";
        renderFacets(res[1] || {});
        renderWeights(); renderPresets(); bind();
        applyPreset("dc");
        openFromUrl();
      });
    }
  }

  // 支持 ?key=SUPPLIER|GRADE 直接打开某个牌号，方便把结论发给别人
  function openFromUrl() {
    var k = new URLSearchParams(location.search).get("key");
    if (k) openDetail(k);
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
