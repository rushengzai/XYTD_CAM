"""PAD 试转的临时层归属。分配过的名称本身不授予删除权限。"""

import hashlib
import re

from .origin_common import require_active


class PadTemporaryLayers:
    def __init__(self, client, context, notes):
        self.client = client
        self.job, self.step = context.job, context.step
        self.steps = tuple(context.steps)
        self.notes = notes
        self.names = []
        self.owned = {}

    def _matrix(self):
        return self.client.list_layers(self.job, strict_metadata=True, fresh=True)

    def _steps(self):
        steps = self.client.list_steps(self.job, fresh=True)
        if (tuple(steps) != self.steps or self.step not in steps
                or len({step.casefold() for step in steps}) != len(steps)
                or any(not re.fullmatch(r"[\w.+-]+", step) or step in (".", "..") for step in steps)):
            raise RuntimeError("无法确认 PAD 临时层的完整 Step 范围。")

    def before(self, name):
        self._steps()
        require_active(self.client, self.job, self.step)
        rows = self._matrix()
        if any(row.name.casefold() == name.casefold() for row in rows):
            raise RuntimeError(f"临时层名 {name} 已占用，保留并停止。")
        return rows

    def _content(self, name):
        path = f"-t layer -e {self.job}/{self.step}/{name} -d "
        text = self.client.do_info_text(path + "FEATURES", units="mm")
        header = text.strip().split("\n", 1)[0].strip()
        if not header or (header.startswith("###") and header != f"### Layer - {name} features data ###"):
            raise RuntimeError(f"{name} 图元报告为空或层名不匹配。")
        count = self.client.do_info(path + "FEAT_HIST", units="mm").get("gFEAT_HISTtotal")
        actual = sum(bool(re.match(r"^(?:#\d+\s+)?#?(?:P|L|A|T|B|S)\b", line.strip()))
                     for line in text.splitlines())
        if count != str(actual):
            raise RuntimeError(f"{name} 图元总数与回读不符。")
        return text, hashlib.sha256(text.encode("utf-8")).digest()

    def _identity(self, name, rows):
        layer = next((row for row in rows if row.name == name), None)
        if (not layer or layer.context != "misc" or layer.layer_type not in ("signal", "document")
                or layer.side != "none"):
            raise RuntimeError(f"{name} 非预期临时层属性。")
        data = self.client.do_info(f"-t matrix -e {self.job}/matrix -d ROW -p name+polarity", units="mm")
        names, signs = data.get("gROWname"), data.get("gROWpolarity")
        if (not isinstance(names, list) or not isinstance(signs, list) or len(names) != len(signs)
                or [n for n in names if n] != [row.name for row in rows] or signs[names.index(name)] != "positive"):
            raise RuntimeError(f"无法核实 {name} 的正片属性。")
        return layer

    def created(self, name, before, *, optional=False, empty=False):
        """仅在创建命令成功后调用。比较命令和 DFM 可不生成附加层。"""
        rows = self._matrix()
        if optional and rows == before:
            return None
        if tuple(row for row in rows if row.name != name) != before:
            raise RuntimeError(f"{name} 创建前后矩阵有其他变化，停止处理。")
        layer = self._identity(name, rows)
        text, digest = self._content(name)
        if empty and (layer.layer_type != "signal" or text.strip() != f"### Layer - {name} features data ###"):
            raise RuntimeError(f"新建试转层 {name} 非空或属性异常，停止试转。")
        self.owned[name] = (layer, digest)
        return text

    def verify(self, original):
        self._steps()
        for name in self.owned:
            self.check(name)
        rows = self._matrix()
        if (tuple(row for row in rows if row.name not in self.owned) != original
                or any(layer not in rows for layer, _ in self.owned.values())):
            raise RuntimeError("试转期间矩阵发生变化，已停止。")

    def check(self, name, *, updated=False):
        layer, digest = self.owned[name]
        current = self._identity(name, self._matrix())
        text, actual = self._content(name)
        if layer != current or (not updated and actual != digest):
            raise RuntimeError(f"{name} 属性或内容变化。")
        if updated:
            self.owned[name] = (layer, actual)
        return text

    def _verify_other_steps(self, name):
        self._steps()
        for step in self.steps:
            if step == self.step:
                continue
            path = f"-t layer -e {self.job}/{step}/{name} -d "
            hist = self.client.do_info(path + "FEAT_HIST", units="mm")
            if (hist.get("gFEAT_HISTtotal") != "0"
                    or self.client.do_info_text(path + "FEATURES", units="mm").strip()
                    != f"### Layer - {name} features data ###"):
                raise RuntimeError(f"无法确认 {step}/{name} 为空。")

    def cleanup(self):
        for name in self.names:
            try:
                require_active(self.client, self.job, self.step)
                rows = self._matrix()
                matches = [row for row in rows if row.name.casefold() == name.casefold()]
                if not matches:
                    continue
                if name not in self.owned or matches != [self.owned[name][0]]:
                    raise ValueError("未确认本次创建或图层属性变化")
                for _ in range(2):
                    self._verify_other_steps(name)
                    self.check(name)
                self._steps()
                require_active(self.client, self.job, self.step)
                if self._matrix() != rows:
                    raise ValueError("清理期间矩阵变化")
            except (ValueError, RuntimeError, OSError, EOFError) as exc:
                self.notes.append(f"保留临时层 {name}，清理未确认：{str(exc) or type(exc).__name__}")
                if self.client.communication_failed or isinstance(exc, (OSError, EOFError)):
                    return
                continue
            try:
                self.client.checked_com("delete_layer", layer=name)
                after = self._matrix()
                if any(row.name.casefold() == name.casefold() for row in after):
                    raise RuntimeError("删除后仍有同名层")
                if after != tuple(row for row in rows if row.name != name):
                    self.notes.append(f"删除 {name} 后矩阵另有变化，逐层复核其余临时层。")
                    for key, (layer, _) in tuple(self.owned.items()):
                        if layer not in after:
                            self.owned.pop(key)
            except (ValueError, RuntimeError, OSError, EOFError) as exc:
                self.notes.append(f"临时层 {name} 删除未确认，不重试：{str(exc) or type(exc).__name__}")
                return
