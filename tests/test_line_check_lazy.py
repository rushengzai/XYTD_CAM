from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path


class LazyImportTests(unittest.TestCase):
    def test_import_line_check_defers_shapely_and_line_analysis(self):
        src_dir = str(Path(__file__).resolve().parents[1] / "src")
        env = os.environ.copy()
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{src_dir}{os.pathsep}{existing}" if existing else src_dir
        script = "\n".join((
            "import sys",
            "import xytd_cam.modules.line_check.service as lc",
            "from xytd_cam.contracts import LayerMeta",
            "def _assert_clean():",
            "    loaded = [",
            "        name for name in sys.modules",
            "        if name == 'shapely' or name.startswith('shapely.')",
            "        or name in ('xytd_cam.modules.line_check.analysis', 'xytd_cam.modules.line_check.geometry')",
            "    ]",
            "    assert not loaded, f'unexpected eager imports: {loaded}'",
            "_assert_clean()",
            "class _StubClient:",
            "    def resolve_context(self, job, step):",
            "        return job or 'JobX', step or 'edit'",
            "    def resolve_step_context(self, job, active_step, preferred='', strict=True):",
            "        return preferred or active_step, ('orig', 'edit')",
            "    def list_layers(self, job):",
            "        return (LayerMeta('gtl', 'board', 'signal', 'top'),)",
            "    def do_info(self, args, units='inch'):",
            "        return {'gFEAT_HISTtotal': '1', 'gFEAT_HISTline': '1', 'gFEAT_HISTarc': '0'}",
            "service = lc.LineCheckService(_StubClient(), job='JobX', step='edit')",
            "ctx = service.load_context()",
            "assert ctx.job == 'JobX' and ctx.step == 'edit' and ctx.layers == ('gtl',), ctx",
            "assert service.clear_ruler().ok",
            "assert lc.line_layers((LayerMeta('gtl', 'board', 'signal', 'top'),)) == ('gtl',)",
            "_assert_clean()",
        ))
        proc = subprocess.run(
            [sys.executable, "-c", script],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)


if __name__ == "__main__":
    unittest.main()
