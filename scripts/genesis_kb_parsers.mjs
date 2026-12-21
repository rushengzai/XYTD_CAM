import fs from "node:fs";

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

export { parseHelpHtml, parseErf };
