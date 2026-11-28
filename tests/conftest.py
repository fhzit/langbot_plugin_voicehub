"""新仓库测试套件的公共引导：只调 sys.path，不安装任何宿主桩。

被测代码 ``lib/`` 仅依赖 aiohttp、Pillow 与（延迟导入的）``langbot_plugin``，
因此测试不再需要 AstrBot 的桩模块。这里做三件事：

- 把仓库父目录加入 ``sys.path``，使 ``langbot_plugin_voicehub.lib.*`` 可导入；
- 把仓库根目录也加入 ``sys.path``，兼容 ``lib.*`` 写法（旧套件的习惯）；
- 把 tests 目录加入 ``sys.path``，让模块之间可以互相导入（如 ``test_song``）。
"""

import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent  # 仓库根目录（含 lib/、main.py、manifest.yaml）
WORKSPACE = ROOT.parent  # 仓库父目录（``langbot_plugin_voicehub`` 包所在处）

for entry in (str(WORKSPACE), str(ROOT), str(TESTS)):
    if entry not in sys.path:
        sys.path.insert(0, entry)


@pytest.fixture(scope="session")
def lib():
    """``langbot_plugin_voicehub.lib`` 包，供需要整体访问的测试使用。"""
    import langbot_plugin_voicehub.lib as package

    return package
