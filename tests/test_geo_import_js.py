"""前端单测的 pytest 包装：跑 tests/js/ 下的 node 内置测试。"""

import shutil
import subprocess
from pathlib import Path

import pytest

JS_DIR = Path(__file__).parent / "js"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="需要 node 才能跑前端单测")


def test_geo_import_js_tests_pass():
    # node --test 接目录只在部分版本可用（v25 会把目录当模块加载而报错），
    # 所以直接把测试文件列出来传给 node，任何版本都能跑。
    files = sorted(str(p) for p in JS_DIR.glob("*.test.mjs"))
    if not files:
        pytest.skip("tests/js/ 下没有 *.test.mjs")
    result = subprocess.run(
        [NODE, "--test", *files], capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, result.stdout + result.stderr
