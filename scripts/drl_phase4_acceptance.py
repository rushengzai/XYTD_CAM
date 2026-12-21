"""从固定选样、独立 LT 实录和隔离站回执复核第四阶段。只输出私有核对表。"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from decimal import Decimal
from pathlib import Path

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "src")]

from scripts.drl_hook_input import unique_fields
from scripts.drl_phase4_pair import _read, build_reference
from scripts.drl_phase4_sources import audit_candidate


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _scale(value):
    value = Decimal(value)
    text = format(value, ".5f")
    _require(value == Decimal(text), "涨缩精度超出 NC 注册范围")
    return text[:-1] if text.endswith("0") else text


def _cross_check(row, record, lab):
    """站外复算与 verify_pair 相同的回执格式。真实运行仍需核对站内原始证据和回执来源。"""
    lt, guest = record["lt_run_id"], record["run_id"]
    _require(re.fullmatch(r"20261220_C[A-Za-z0-9_]+", lt)
             and re.fullmatch(r"20261220_DV(?:[4-9][0-9]|[1-9][0-9]{2})", guest), "无效或旧轮次")
    variants = [v for v in row["variants"] if v["sha256"] == record["history_sha256"]
                and v["kind"] in ("original", "scaled")]
    _require(len(variants) == 1, "未指定唯一历史钻带")
    v = variants[0]
    _require(not v["unverified"] and not v["duplicate_hits"] and v["source_hits"] == v["hits"],
             "缺少源对照或存在重复加工")
    _require(not set(v["differences"]).difference({"rounding_delta"}), "仍有未解释的源几何差异")
    x, y = map(_scale, v["scale"])
    archive = row["archive"]
    item = build_reference(lab / lt / "lt/evidence", Path(archive["path"]), Path(v["path"]),
                           job=row["job"], archive_sha256=archive["sha256"], history_sha256=v["sha256"],
                           xscale=x, yscale=y)
    ref = item["ref"]
    _require(ref["revision_sha256"] == archive["revision_sha256"] and
             (ref["operations"], ref["slots"], ref["tool_count"], ref["drl_bytes"]) ==
             (v["hits"], v["slots"], v["tools"], v["bytes"]), "工单版本或加工统计不符")
    fields = ("revision_sha256", "operations", "slots", "tool_count", "drl_bytes", "drl_sha256",
              "tool_report_sha256", "nc_table_sha256", "summary_sha256")
    receipt = {key: ref[key] for key in fields}
    receipt.update(job=item["job"], run_id=guest, lt_run_id=lt, delivery_sha256=ref["drl_sha256"])
    raw = json.dumps(receipt, ensure_ascii=True, sort_keys=True, indent=2).encode("ascii")
    _require(hashlib.sha256(raw).hexdigest() == record["receipt_sha256"], "隔离站回执摘要与 LT 实录不符")
    return dict(receipt=receipt, receipt_sha256=record["receipt_sha256"], kind=v["kind"],
                dependencies=item["dependencies"], reference=ref)


def reconcile(rows, records, lab: Path):
    """每个候选料号族限计一次。原大与涨缩分列，反例、离线试算及未提交回执的项目不计入。"""
    _require(isinstance(records, list), "须提供隔离站回执数组")
    by_job = {}
    families, originals = set(), set()
    for row in rows:
        job = row["job"]
        original = [v for v in row["variants"] if v["kind"] == "original"]
        _require(len(original) == 1 and not row["control"] and not row["issues"]
                 and not original[0]["differences"] and original[0]["directed_sha256"] ==
                 original[0]["source_directed_sha256"], "候选的原大源对照不完整或属于反例")
        _require(job not in by_job and row["family"] not in families and original[0]["sha256"] not in originals,
                 "候选料号族或历史件重复")
        families.add(row["family"])
        originals.add(original[0]["sha256"])
        by_job[job] = dict(job=job, status="信息不足", reason="缺少本轮隔离站回执", trials=[])
    seen = set()
    for record in records:
        job = record["job"]
        _require(job in by_job, "回执未关联候选")
        keys = {record["lt_run_id"], record["run_id"], record["receipt_sha256"], record["history_sha256"]}
        _require(len(keys) == 4 and not keys.intersection(seen), "重复使用轮次、回执或历史件")
        seen.update(keys)
        by_job[job]["trials"].append(record)
    passed = 0
    for row in rows:
        item = by_job[row["job"]]
        if not item["trials"]:
            continue
        verified = []
        for record in item["trials"]:
            try:
                verified.append(_cross_check(row, record, lab))
            except (ValueError, OSError, KeyError, TypeError) as exc:
                item.update(status="信息不足" if isinstance(exc, (OSError, KeyError)) else "差异",
                            reason=str(exc))
                break
        else:
            passed += 1
            item.update(status="回执匹配", reason="")
        item["verified"] = verified
    return dict(candidates=len(rows), matched=passed, jobs=list(by_job.values()))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("--sha256", required=True, help="选样时独立留存的清单摘要")
    parser.add_argument("--root", type=Path, action="append", required=True, help="已授权的料号父目录，可重复")
    parser.add_argument("--font", type=Path, required=True)
    parser.add_argument("--lt-root", type=Path, required=True)
    parser.add_argument("--receipts", type=Path, required=True, help="由隔离站复验后记录的回执清单")
    args = parser.parse_args(argv)
    try:
        raw = _read(args.inventory.absolute())
        _require(hashlib.sha256(raw).hexdigest() == args.sha256.lower(), "选样清单摘要不符")
        data = json.loads(raw, object_pairs_hook=unique_fields)
        _require(Path(data["font"]["path"]) == args.font.absolute(), "字体路径与授权不符")
        _require(len(data["candidates"]) == data["target"] >= 30 and data["shortfall"] == 0, "选样不完整")
        records = json.loads(_read(args.receipts.absolute()), object_pairs_hook=unique_fields)

        def audit(group):
            return [audit_candidate(row, data["font"], roots=args.root) for row in data[group]]

        rows = audit("candidates")
        report = reconcile(rows, records, args.lt_root.absolute())
        report.update(inventory_sha256=args.sha256.lower(), sources=rows, controls=audit("controls"),
                      scope="仅核对选样来源、LT 实录和站内回执。另核对隔离环境、原始实录、设备和放行授权。")
        sys.stdout.buffer.write(json.dumps(report, ensure_ascii=False, indent=2).encode("utf8") + b"\n")
        return int(report["matched"] != report["candidates"])
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f"验收资料无效，{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
