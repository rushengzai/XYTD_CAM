"""比对参考与目标 Step 的铜面网络表，检出短路与开路。"""

from __future__ import annotations

import logging
import re
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Dict, Optional, Tuple

from xytd_cam.contracts import (
    NetlistCompareContext, NetlistCompareReport, NetlistCompareRequest, NetlistCompareResult,
    NetlistMismatchGroup,
)
from xytd_cam.core.genesis_client import GenesisClient, StepService

logger = logging.getLogger(__name__)

__all__ = [
    "NetlistCompareService", "check_netlist", "compare_netlists", "parse_netlist_compare_report",
]


def parse_netlist_compare_report(text: str, ref_step: str, target_step: str) -> NetlistCompareReport:
    """读取短路、开路区块的权威计数和网络映射。"""
    totals: Dict[str, int] = {}
    groups: Dict[Tuple[str, str], Dict[str, None]] = {}
    section = ""
    previous_ref = previous_target = ""
    for line in text.splitlines():
        line = line.strip()
        heading = re.fullmatch(r"Mismatch\s+Type\s*:\s*(.*)", line, re.IGNORECASE)
        if heading:
            section = heading[1].casefold()
            previous_ref = previous_target = ""
            continue
        if section not in ("shorted", "broken"):
            continue
        total = re.fullmatch(r"Total\s*:\s*(.*)", line, re.IGNORECASE)
        if total:
            if section in totals or not re.fullmatch(r"[0-9]+", total[1]):
                raise ValueError(f"网络检测报告区块 {section} 的 Total 无效或重复。")
            totals[section] = int(total[1])
            continue
        if section in totals:
            continue
        row = re.fullmatch(r"(\S+)\s+-\s+(\S+)", line)
        if row:
            ref_net, target_net = row.groups()
            previous_ref = previous_ref if ref_net == '"' else ref_net
            previous_target = previous_target if target_net == '"' else target_net
            if previous_ref and previous_target:
                if section == "shorted":
                    groups.setdefault(("short", previous_target), {})[previous_ref] = None
                else:
                    groups.setdefault(("broken", previous_ref), {})[previous_target] = None

    for heading in ("Shorted", "Broken"):
        if heading.casefold() not in totals:
            raise ValueError(f"网络检测报告缺少 {heading} 区块的 Total。")
    mismatches = tuple(
        NetlistMismatchGroup(kind, tuple(nets), (anchor,)) if kind == "short"
        else NetlistMismatchGroup(kind, (anchor,), tuple(nets))
        for (kind, anchor), nets in groups.items()
    )
    return NetlistCompareReport(ref_step, target_step, totals["shorted"], totals["broken"], mismatches, text)


def compare_netlists(
    client: GenesisClient, job: str, ref_step: str, target_step: str, *, show_page: bool, sync_ref: bool = True,
) -> None:
    """默认同步并比对 ref，导出 GBR 仅重算并比对 cur。"""
    net_type = "ref" if sync_ref else "cur"
    netlists = dict(job1=job, step1=ref_step, type1=net_type, job2=job, step2=target_step, type2=net_type)
    if show_page:
        client.checked_com("netlist_page_open", set="check", **netlists)
    sides = ((ref_step, "top"), (target_step, "bottom"))
    for step, display in sides:
        client.checked_com("netlist_recalc", job=job, step=step, type="cur", display=display, layer_list="")
        if sync_ref:
            client.checked_com("netlist_ref_update", job=job, source="cur", step=step, radius="0", reduce="yes")
    if sync_ref:
        for step, display in sides:
            client.checked_com("netlist_recalc", job=job, step=step, type="ref", display=display, layer_list="")
    client.checked_com(
        "netlist_compare", **netlists, display="yes" if show_page else "no",
        filter_ignore_net_names="no", filter_cad_problem="no", filter_nfp="no", filter_attr_diff="no",
        filter_extra_on_pad="no", filter_backdrill="no",
    )


def check_netlist(
    client: GenesisClient, job: str, ref_step: str, target_step: str, *,
    sync_ref: bool = True, log: Optional[logging.Logger] = None,
) -> NetlistCompareReport:
    """静默比对并解析 Genesis 报告；检出缺陷时打开并保留 Genesis 高亮比对页。"""
    log = log or logger
    try:
        with tempfile.TemporaryDirectory(prefix="xytd_net_") as directory:
            path = Path(directory) / "compare_report.txt"
            report_posix = path.as_posix()
            if not report_posix.isascii() or "," in report_posix:
                raise RuntimeError("网络检测报告的临时路径必须使用不含逗号的英文路径。")
            compare_netlists(client, job, ref_step, target_step, show_page=False, sync_ref=sync_ref)
            client.checked_com("netlist_save_compare_results", output="file", out_file=report_posix)
            data = path.read_bytes()
    except OSError as exc:
        raise RuntimeError(f"无法读取网络检测报告：{exc}") from exc

    for encoding in ("utf-8-sig", "gbk"):
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        break
    else:
        text = data.decode("latin-1")
    try:
        report = parse_netlist_compare_report(text, ref_step, target_step)
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc

    if report.has_defects:
        try:
            compare_netlists(client, job, ref_step, target_step, show_page=True, sync_ref=sync_ref)
        except (RuntimeError, OSError) as exc:
            log.warning("无法显示 Genesis 网络比对高亮，工单 %s，%s 与 %s：%s", job, ref_step, target_step, exc)
        else:
            report = replace(report, genesis_page_opened=True)
    return report


class NetlistCompareService(StepService):
    """网络对比：读取工单与 Step，按参考↔目标同步并比对 ref 网络表。"""

    def load_context(self, step: Optional[str] = None) -> NetlistCompareContext:
        client = self._client
        job, active = client.resolve_context(
            self._job, step or self._step, error_message="未提供有效的网络对比工单和 Step。",
        )
        return NetlistCompareContext(job, active, client.list_steps(job))

    def run(self, request: NetlistCompareRequest) -> NetlistCompareResult:
        job = (request.job or "").strip()
        ref_input, target_input = (request.ref_step or "").strip(), (request.target_step or "").strip()
        if not job or not ref_input or not target_input:
            return NetlistCompareResult(False, ref_input, target_input, "请先指定工单、参考 Step 和目标 Step。")
        if ref_input.casefold() == target_input.casefold():
            return NetlistCompareResult(False, ref_input, target_input, "参考与目标 Step 不能相同。")
        try:
            steps = self._client.list_steps(job)
            names = {name.casefold(): name for name in steps}
            ref_step, target_step = names.get(ref_input.casefold(), ""), names.get(target_input.casefold(), "")
            if not ref_step:
                return NetlistCompareResult(
                    False, ref_input, target_input, f"工单 {job} 中不存在参考 Step {ref_input}。",
                )
            if not target_step:
                return NetlistCompareResult(
                    False, ref_input, target_input, f"工单 {job} 中不存在目标 Step {target_input}。",
                )
            report = check_netlist(self._client, job, ref_step, target_step, sync_ref=True)
        except (OSError, RuntimeError) as exc:
            logger.exception("网络对比失败，工单 %s，%s ↔ %s", job, ref_input, target_input)
            return NetlistCompareResult(False, ref_input, target_input, f"网络对比失败：{exc}")
        if report.has_defects:
            page = (
                "已在 Genesis 打开 Netlist Compare 高亮视图。"
                if report.genesis_page_opened
                else "未能自动打开 Genesis 高亮视图，请核对现场。"
            )
            message = f"网络对比完成：短路 {report.short_count} 处，开路 {report.broken_count} 处。{page}"
        else:
            message = f"网络对比通过：{report.ref_step} ↔ {report.target_step}，0 短路 / 0 开路。"
        return NetlistCompareResult(True, report.ref_step, report.target_step, message, report=report)
