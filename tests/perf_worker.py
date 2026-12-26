"""让普通 unittest 发现和发布检查以相同方式逐项隔离性能测量。"""

from functools import wraps
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def isolated_benchmark(method):
    module = Path(method.__code__.co_filename).stem
    name = f"{module}.{method.__qualname__}"
    receipt = f"completed {name}"

    @wraps(method)
    def run(self):
        if os.environ.get("_XYTD_PERF_CASE") == name:
            method(self)
            print(receipt, flush=True)
            return

        env = {
            **os.environ,
            "PYTHONPATH": os.pathsep.join(map(str, (ROOT / "tests", ROOT / "src"))),
            "PYTHONIOENCODING": "utf-8",
            "_XYTD_PERF_CASE": name,
        }
        try:
            proc = subprocess.run(
                [sys.executable, "-B", "-m", "unittest", name],
                cwd=ROOT, env=env, capture_output=True, encoding="utf-8", timeout=180,
            )
        except subprocess.TimeoutExpired:
            self.fail(f"{name} 性能测试进程超时")
        # unittest 跳过用例也可能返回 0，只有方法完整返回才有对应回执。
        if proc.returncode or proc.stdout.splitlines().count(receipt) != 1:
            self.fail(f"{name} 未成功完成（退出码 {proc.returncode}）\n{proc.stderr}\n{proc.stdout}")

    return run
