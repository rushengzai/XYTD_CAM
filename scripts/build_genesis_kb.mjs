import fs from "node:fs";
import path from "node:path";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";

const DEFAULT_SRC = "c:\\Users\\Administrator\\Desktop\\脚本\\脚本";
const WORKSPACE = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const SRC_ROOT = process.argv[2] ? path.resolve(process.argv[2]) : DEFAULT_SRC;
const OUT_DIR = path.join(WORKSPACE, "genesis_kb");

function walkFiles(dir, out = []) {
  if (!fs.existsSync(dir)) return out;
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) walkFiles(full, out);
    else if (entry.isFile()) out.push(full);
  }
  return out;
}

function stripNlse(s) {
  return s.replace(/NLSE\("([^"]*)"\)/g, "$1").trim();
}

function decodeHtml(s) {
  return s
    .replace(/&nbsp;/gi, " ")
    .replace(/&amp;/gi, "&")
    .replace(/&lt;/gi, "<")
    .replace(/&gt;/gi, ">")
    .replace(/&quot;/gi, '"')
    .replace(/&#(\d+);/g, (_, n) => String.fromCharCode(Number(n)))
    .replace(/&#x([0-9a-f]+);/gi, (_, h) => String.fromCharCode(parseInt(h, 16)))
    .replace(/\s+/g, " ")
    .trim();
}

function parseHelpHtml(filePath) {
  const raw = fs.readFileSync(filePath, "latin1");
  const bodyMatch = raw.match(/<body[^>]*>([\s\S]*?)<\/body>/i);
  const body = (bodyMatch ? bodyMatch[1] : raw)
    .replace(/<style[\s\S]*?<\/style>/gi, "")
    .replace(/<script[\s\S]*?<\/script>/gi, "")
    .replace(/<!--[\s\S]*?-->/g, "");

  const rows = [...body.matchAll(/<tr[^>]*>([\s\S]*?)<\/tr>/gi)].map((m) =>
    [...m[1].matchAll(/<t[dh][^>]*>([\s\S]*?)<\/t[dh]>/gi)].map((c) =>
      decodeHtml(c[1].replace(/<[^>]+>/g, " "))
    )
  ).filter((r) => r.length > 0);

  if (rows.length >= 2) {
    const header = rows[0].map((h) => h.toLowerCase());
    const dataRows = rows.slice(1).filter((r) => r.some(Boolean));
    if (dataRows.length > 0) {
      const idxScreen = header.findIndex((h) => h.includes("screen"));
      const idxDesc = header.findIndex((h) => h.includes("description") || h.includes("desc"));
      const idxUsed = header.findIndex((h) => h.includes("used") || h.includes("categor"));
      const first = dataRows[0];
      const screenName = idxScreen >= 0 ? (first[idxScreen] || "") : "";
      const descriptions = dataRows
        .map((r) => (idxDesc >= 0 ? r[idxDesc] : r.slice(1).join(" - ")))
        .filter(Boolean);
      const usedBy = idxUsed >= 0 ? (first[idxUsed] || "") : "";
      if (descriptions.length > 0 || screenName) {
        return {
          screen_name: screenName || undefined,
          description: descriptions.join(" | "),
          used_by: usedBy || undefined,
        };
      }
    }
  }

  const plain = decodeHtml(body.replace(/<[^>]+>/g, " "));
  return plain ? { description: plain.slice(0, 600) } : null;
}

function parseErf(filePath) {
  const lines = fs.readFileSync(filePath, "latin1").split(/\r?\n/);
  const doc = {
    name: "",
    uid: "",
    menu: "",
    params: {},
    models: {},
    vars: {},
    ranges: {},
  };

  let currentModel = null;
  let section = null;
  let lastKey = null;

  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line) continue;
    if (line.startsWith("#")) {
      // Continuation comment for preceding var/range description
      if ((section === "vars" || section === "ranges") && lastKey) {
        const extra = line.replace(/^#+\s*/, "").trim();
        if (extra && !extra.startsWith("---") && !extra.startsWith("###")) {
          const target = section === "vars" ? doc.vars[lastKey] : doc.ranges[lastKey];
          if (target && target.comment) target.comment += " " + extra;
        }
      }
      continue;
    }

    if (line.startsWith(".name ")) {
      doc.name = stripNlse(line.slice(6));
      continue;
    }
    if (line.startsWith(".uid ")) {
      doc.uid = line.slice(5).trim();
      continue;
    }
    if (line.startsWith(".menu ")) {
      doc.menu = stripNlse(line.slice(6));
      continue;
    }
    if (line.startsWith(".param ")) {
      const rest = line.slice(7).trim();
      const parts = rest.split(",");
      if (parts.length >= 4) {
        const type = parts[0].trim();
        const name = parts[1].trim();
        const order = Number(parts[2].trim()) || 0;
        const label = stripNlse(parts[3]);
        const extra = stripNlse(parts.slice(4).join(","));
        const entry = { name, type, order, label };
        if (extra) {
          if (extra.includes(";")) {
            entry.options = extra.split(";").map((x) => x.trim()).filter(Boolean);
          } else {
            entry.constraint = extra;
          }
        }
        doc.params[name] = entry;
      }
      continue;
    }
    if (line.startsWith(".model ")) {
      currentModel = line.slice(7).trim();
      if (!doc.models[currentModel]) {
        doc.models[currentModel] = { units: "", pdef: {}, vars: {}, ranges: {} };
      }
      section = null;
      lastKey = null;
      continue;
    }
    if (line.startsWith(".units ") && currentModel) {
      doc.models[currentModel].units = line.slice(7).trim();
      continue;
    }
    if (line === ".pdef" || line.startsWith(".pdef ")) {
      section = "pdef";
      lastKey = null;
      continue;
    }
    if (line === ".vars" || line.startsWith(".vars ")) {
      section = "vars";
      lastKey = null;
      continue;
    }
    if (line === ".ranges" || line.startsWith(".ranges ")) {
      section = "ranges";
      lastKey = null;
      continue;
    }
    if (line.startsWith(".")) {
      section = null;
      lastKey = null;
      continue;
    }

    if (!section || !line.includes("=")) continue;

    const hashIdx = line.indexOf("#");
    const codePart = (hashIdx >= 0 ? line.slice(0, hashIdx) : line).trim();
    const commentPart = hashIdx >= 0 ? line.slice(hashIdx + 1).trim() : "";
    const eqIdx = codePart.indexOf("=");
    if (eqIdx <= 0) continue;

    const key = codePart.slice(0, eqIdx).trim();
    const valRaw = codePart.slice(eqIdx + 1).trim();
    const onlineSplit = valRaw.split(/\s+\.o\s+/);
    const val = onlineSplit[0].trim();
    const onlineVal = onlineSplit.length > 1 ? onlineSplit[1].trim() : undefined;

    if (section === "pdef") {
      if (currentModel) doc.models[currentModel].pdef[key] = onlineVal ? { default: val, online: onlineVal } : val;
      if (doc.params[key] && doc.params[key].default === undefined) {
        doc.params[key].default = val;
        if (onlineVal) doc.params[key].online_default = onlineVal;
      }
    } else if (section === "vars") {
      if (currentModel) doc.models[currentModel].vars[key] = val;
      if (!doc.vars[key]) {
        doc.vars[key] = { name: key, default: val, ...(commentPart ? { comment: commentPart } : {}) };
      } else if (!doc.vars[key].comment && commentPart) {
        doc.vars[key].comment = commentPart;
      }
      lastKey = key;
    } else if (section === "ranges") {
      if (currentModel) doc.models[currentModel].ranges[key] = val;
      if (!doc.ranges[key]) {
        doc.ranges[key] = { name: key, default: val, ...(onlineVal ? { online: onlineVal } : {}), ...(commentPart ? { comment: commentPart } : {}) };
      } else if (!doc.ranges[key].comment && commentPart) {
        doc.ranges[key].comment = commentPart;
      }
      lastKey = key;
    }
  }
  return doc;
}

function isProbablyText(buf) {
  const len = Math.min(buf.length, 4096);
  for (let i = 0; i < len; i++) {
    if (buf[i] === 0) return false;
  }
  return true;
}

function buildActionsKb() {
  const actions = {};
  const ensureAction = (id, category, moduleName) => {
    if (!actions[id]) {
      actions[id] = {
        id,
        category,
        module: moduleName,
        name: "",
        uid: "",
        menu: "",
        help_summary: "",
        sources: [],
        params: {},
        vars: {},
        ranges: {},
        models: [],
      };
    }
    return actions[id];
  };

  // 1. Parse .erf and .hlp from sys/camguide/prog and sys/frontline_prog
  const progRoots = [
    path.join(SRC_ROOT, "sys", "camguide", "prog"),
    path.join(SRC_ROOT, "sys", "frontline_prog"),
  ];
  let erfCount = 0;
  let hlpCount = 0;

  for (const root of progRoots) {
    for (const file of walkFiles(root)) {
      const ext = path.extname(file).toLowerCase();
      if (ext !== ".erf" && ext !== ".hlp") continue;
      const rel = path.relative(root, file).replace(/\\/g, "/");
      const parts = rel.split("/");
      if (parts.length < 2) continue;
      const category = parts[0].toLowerCase();
      const moduleName = path.basename(parts[parts.length - 1], ext).toLowerCase();
      const id = `${category}/${moduleName}`;
      const act = ensureAction(id, category, moduleName);
      const relFromSrc = path.relative(SRC_ROOT, file).replace(/\\/g, "/");
      if (!act.sources.includes(relFromSrc)) act.sources.push(relFromSrc);

      if (ext === ".erf") {
        erfCount++;
        const parsed = parseErf(file);
        if (!act.name && parsed.name) act.name = parsed.name;
        if (!act.uid && parsed.uid) act.uid = parsed.uid;
        if (!act.menu && parsed.menu) act.menu = parsed.menu;
        for (const [k, v] of Object.entries(parsed.params)) {
          act.params[k] = { ...v, ...(act.params[k] || {}) };
        }
        for (const [k, v] of Object.entries(parsed.vars)) {
          act.vars[k] = { ...v, ...(act.vars[k] || {}) };
        }
        for (const [k, v] of Object.entries(parsed.ranges)) {
          act.ranges[k] = { ...v, ...(act.ranges[k] || {}) };
        }
        for (const mName of Object.keys(parsed.models)) {
          if (!act.models.includes(mName)) act.models.push(mName);
        }
      } else if (ext === ".hlp") {
        hlpCount++;
        const txt = fs.readFileSync(file, "latin1").replace(/\r\n/g, "\n").trim();
        if (txt && txt.length > act.help_summary.length) {
          act.help_summary = txt;
        }
      }
    }
  }

  // 2. Merge HTML docs from sys/camguide/erf/help/<category>/<module>/(parameters|variables|ranges)/<name>.htm(l)
  const helpRoot = path.join(SRC_ROOT, "sys", "camguide", "erf", "help");
  let htmlParsed = 0;
  let htmlAttached = 0;
  for (const file of walkFiles(helpRoot)) {
    const ext = path.extname(file).toLowerCase();
    if (ext !== ".htm" && ext !== ".html") continue;
    const rel = path.relative(helpRoot, file).replace(/\\/g, "/");
    const parts = rel.split("/");
    if (parts.length < 3) continue;
    const category = parts[0].toLowerCase();
    const moduleName = parts[1].toLowerCase();
    const id = `${category}/${moduleName}`;
    const act = ensureAction(id, category, moduleName);
    const parsed = parseHelpHtml(file);
    if (!parsed) continue;
    htmlParsed++;

    const kindDir = parts.length >= 4 ? parts[2].toLowerCase() : "";
    const itemName = path.basename(parts[parts.length - 1], ext);
    const bucket =
      kindDir.startsWith("param") ? act.params :
      kindDir.startsWith("var") ? act.vars :
      kindDir.startsWith("range") ? act.ranges : null;

    if (bucket) {
      const existingKey = Object.keys(bucket).find((k) => k.toLowerCase() === itemName.toLowerCase()) || itemName;
      if (!bucket[existingKey]) bucket[existingKey] = { name: existingKey };
      if (parsed.screen_name && !bucket[existingKey].screen_name) bucket[existingKey].screen_name = parsed.screen_name;
      if (parsed.description && (!bucket[existingKey].help || parsed.description.length > bucket[existingKey].help.length)) {
        bucket[existingKey].help = parsed.description;
      }
      if (parsed.used_by && !bucket[existingKey].used_by) bucket[existingKey].used_by = parsed.used_by;
      htmlAttached++;
    } else if (!act.help_summary && parsed.description) {
      act.help_summary = parsed.description;
      htmlAttached++;
    }
  }

  return { actions, stats: { erfCount, hlpCount, htmlParsed, htmlAttached } };
}

function buildComKb() {
  const scriptRoots = [
    path.join(SRC_ROOT, "e105"),
    path.join(SRC_ROOT, "尾孔脚本"),
    path.join(SRC_ROOT, "sys", "scripts"),
    path.join(SRC_ROOT, "sys", "hooks"),
  ];
  const allowedExts = new Set(["", ".csh", ".pl", ".sh", ".tcl", ".pre", ".post", ".pre-bf", ".bat"]);
  const commands = {};
  const doInfo = {};
  let scannedScripts = 0;

  for (const root of scriptRoots) {
    for (const file of walkFiles(root)) {
      const ext = path.extname(file).toLowerCase();
      if (!allowedExts.has(ext)) continue;
      const buf = fs.readFileSync(file);
      if (buf.length === 0 || buf.length > 512 * 1024 || !isProbablyText(buf)) continue;
      scannedScripts++;

      const rel = path.relative(SRC_ROOT, file).replace(/\\/g, "/");
      const lines = buf.toString("latin1").split(/\r?\n/);

      for (let i = 0; i < lines.length; i++) {
        const line = lines[i].trim();
        if (!line || line.startsWith("#")) continue;

        const comMatch = line.match(/\bCOM\s+([a-zA-Z0-9_]+)(?:,(.*))?$/);
        if (comMatch) {
          const cmd = comMatch[1];
          const argStr = (comMatch[2] || "").trim();
          if (!commands[cmd]) {
            commands[cmd] = { command: cmd, count: 0, params: {}, examples: [] };
          }
          const rec = commands[cmd];
          rec.count++;
          if (argStr) {
            for (const pair of argStr.split(",")) {
              const eq = pair.indexOf("=");
              if (eq > 0) {
                const k = pair.slice(0, eq).trim();
                const v = pair.slice(eq + 1).trim();
                if (!rec.params[k]) rec.params[k] = [];
                if (v && rec.params[k].length < 5 && !rec.params[k].includes(v)) {
                  rec.params[k].push(v);
                }
              }
            }
          }
          if (rec.examples.length < 3) {
            rec.examples.push({ line: line.slice(0, 200), source: `${rel}:${i + 1}` });
          }
        }

        const infoMatch = line.match(/\bDO_INFO\s+(.+)$/);
        if (infoMatch) {
          const args = infoMatch[1].trim();
          const tMatch = args.match(/-t\s+(\S+)/);
          const dMatch = args.match(/-d\s+(\S+)/);
          const key = `${tMatch ? tMatch[1] : "unknown"}:${dMatch ? dMatch[1] : "all"}`;
          if (!doInfo[key]) {
            doInfo[key] = {
              entity_type: tMatch ? tMatch[1] : "unknown",
              data_field: dMatch ? dMatch[1] : "all",
              count: 0,
              examples: [],
            };
          }
          doInfo[key].count++;
          if (doInfo[key].examples.length < 2) {
            doInfo[key].examples.push({ line: line.slice(0, 200), source: `${rel}:${i + 1}` });
          }
        }
      }
    }
  }

  return { commands, doInfo, scannedScripts };
}

function renderIndexMd(actions, actStats, comKb) {
  const byCat = {};
  for (const act of Object.values(actions)) {
    if (!byCat[act.category]) byCat[act.category] = [];
    byCat[act.category].push(act);
  }

  const lines = [
    "# Genesis 本地参数与指令速查库",
    "",
    `- **来源目录**：\`${SRC_ROOT}\``,
    `- **动作模块总数**：${Object.keys(actions).length}（解析 \`.erf\` ${actStats.erfCount} 份、\`.hlp\` ${actStats.hlpCount} 份、HTML 参数说明 ${actStats.htmlAttached}/${actStats.htmlParsed} 条）`,
    `- **明文脚本抽取**：扫描 ${comKb.scannedScripts} 个文本脚本，提取 \`COM\` 指令 ${Object.keys(comKb.commands).length} 种、\`DO_INFO\` 查询模式 ${Object.keys(comKb.doInfo).length} 种`,
    "- **完整数据**：[actions.json](./actions.json)（全部参数/变量/范围/默认值与说明）、[com_commands.json](./com_commands.json)（`COM` 与 `DO_INFO` 实测用法）",
    "- **刷新命令**：`node scripts/build_genesis_kb.mjs`（有新录制 `.csh` 或新模板时随时重跑）",
    "",
    "## 一、DFM / Analysis / Cleanup / Flex 模块索引",
    "",
  ];

  for (const cat of Object.keys(byCat).sort()) {
    lines.push(`### ${cat}（${byCat[cat].length} 个模块）`, "");
    lines.push("| 模块 | Action UID | 显示名称 | 参数数 | 变量数 | 范围项 | 典型参数名 |");
    lines.push("| :--- | :--- | :--- | ---: | ---: | ---: | :--- |");
    for (const act of byCat[cat].sort((a, b) => a.module.localeCompare(b.module))) {
      const pKeys = Object.keys(act.params);
      const sampleParams = pKeys.slice(0, 5).map((k) => `\`${k}\``).join(", ") + (pKeys.length > 5 ? " ..." : "");
      lines.push(
        `| \`${act.id}\` | \`${act.uid || "-"}\` | ${act.name || "-"} | ${pKeys.length} | ${Object.keys(act.vars).length} | ${Object.keys(act.ranges).length} | ${sampleParams || "-"} |`
      );
    }
    lines.push("");
  }

  lines.push("## 二、已提取的 `COM` 指令清单", "");
  lines.push("| COM 指令 | 出现次数 | 观测到的参数键 |");
  lines.push("| :--- | ---: | :--- |");
  for (const rec of Object.values(comKb.commands).sort((a, b) => b.count - a.count || a.command.localeCompare(b.command))) {
    const keys = Object.keys(rec.params).map((k) => `\`${k}\``).join(", ") || "-";
    lines.push(`| \`COM ${rec.command}\` | ${rec.count} | ${keys} |`);
  }
  lines.push("");

  lines.push("## 三、已提取的 `DO_INFO` 查询清单", "");
  lines.push("| 实体类型 (`-t`) | 数据字段 (`-d`) | 次数 | 示例 |");
  lines.push("| :--- | :--- | ---: | :--- |");
  for (const rec of Object.values(comKb.doInfo).sort((a, b) => b.count - a.count)) {
    const ex = rec.examples[0] ? `\`${rec.examples[0].line.replace(/\|/g, "\\|")}\`` : "-";
    lines.push(`| \`${rec.entity_type}\` | \`${rec.data_field}\` | ${rec.count} | ${ex} |`);
  }
  lines.push("");

  lines.push("## 四、开发新功能补充参数的常规闭环", "");
  lines.push("1. **DFM / 检查 / 清理动作**：先在 [actions.json](./actions.json) 按 `uid` 或模块名查精确 `params` / `vars` / `ranges` 与默认值。");
  lines.push("2. **界面编辑类 `COM` 操作**：在 Genesis 内点 `Script -> Record` 手动操作一遍拿到 100% 匹配本机版本的 `COM` 参数，将录制脚本存入 `sys/scripts` 或本工作区后重跑 `node scripts/build_genesis_kb.mjs` 即可沉淀进库。");
  lines.push("");

  return lines.join("\n");
}

// Main
fs.mkdirSync(OUT_DIR, { recursive: true });
const { actions, stats: actStats } = buildActionsKb();
const comKb = buildComKb();

// Self-checks to catch silent parse regressions
assert.ok(Object.keys(actions).length >= 50, `Expected >=50 action modules, got ${Object.keys(actions).length}`);
assert.ok(actStats.htmlAttached >= 1000, `Expected >=1000 attached HTML docs, got ${actStats.htmlAttached}`);
assert.ok(Object.keys(comKb.commands).length >= 20, `Expected >=20 COM commands, got ${Object.keys(comKb.commands).length}`);

const sortedActions = Object.fromEntries(Object.keys(actions).sort().map((k) => [k, actions[k]]));
const sortedCom = {
  generated_at: new Date().toISOString(),
  source_root: SRC_ROOT,
  scanned_scripts: comKb.scannedScripts,
  commands: Object.fromEntries(Object.keys(comKb.commands).sort().map((k) => [k, comKb.commands[k]])),
  do_info: Object.fromEntries(Object.keys(comKb.doInfo).sort().map((k) => [k, comKb.doInfo[k]])),
};

fs.writeFileSync(
  path.join(OUT_DIR, "actions.json"),
  JSON.stringify({ generated_at: new Date().toISOString(), source_root: SRC_ROOT, stats: actStats, actions: sortedActions }, null, 2),
  "utf8"
);
fs.writeFileSync(path.join(OUT_DIR, "com_commands.json"), JSON.stringify(sortedCom, null, 2), "utf8");
fs.writeFileSync(path.join(OUT_DIR, "INDEX.md"), renderIndexMd(sortedActions, actStats, comKb), "utf8");

console.log(
  JSON.stringify(
    {
      ok: true,
      out_dir: OUT_DIR,
      action_modules: Object.keys(sortedActions).length,
      erf_parsed: actStats.erfCount,
      hlp_parsed: actStats.hlpCount,
      html_parsed: actStats.htmlParsed,
      html_attached: actStats.htmlAttached,
      scanned_scripts: comKb.scannedScripts,
      com_commands: Object.keys(comKb.commands).length,
      do_info_patterns: Object.keys(comKb.doInfo).length,
    },
    null,
    2
  )
);
