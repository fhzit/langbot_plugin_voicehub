"""宿主中立性守卫：``lib/`` 必须能在没有 LangBot SDK 的环境里导入。

旧套件为了导入 AstrBot 版插件主模块，必须先装一套 ``astrbot`` 桩模块；新仓库
把平台差异全部收在 ``main.py`` 与 ``lib/targets.py``、``lib/push.py`` 的投递边界
上，``lib/`` 本身只依赖标准库、aiohttp 与 Pillow。测试套件因此不需要任何桩，
本文件把这个前提钉住，避免以后有人往 ``lib/`` 里塞宿主 SDK 的顶层导入。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parent
LIB = ROOT / "lib"

LIB_MODULES = sorted(path.stem for path in LIB.glob("*.py") if path.stem != "__init__")


def _read(module: str) -> str:
    return (LIB / f"{module}.py").read_text(encoding="utf-8")


def test_lib_package_has_modules():
    assert "config" in LIB_MODULES and "targets" in LIB_MODULES and "push" in LIB_MODULES


@pytest.mark.parametrize("module", LIB_MODULES)
def test_lib_module_does_not_import_astrbot(module):
    """``lib/`` 不得再依赖 AstrBot（文档里提到旧版本不算违规，导入才算）。"""
    for line in _read(module).splitlines():
        stripped = line.strip()
        if stripped.startswith(("import astrbot", "from astrbot")):
            raise AssertionError(f"lib/{module}.py 仍导入 AstrBot: {stripped}")


@pytest.mark.parametrize("module", LIB_MODULES)
def test_lib_module_has_no_top_level_host_sdk_import(module):
    """宿主 SDK 只允许在函数内延迟导入，模块级导入会让 lib 无法脱离宿主测试。"""
    for line in _read(module).splitlines():
        # 只看顶格语句：缩进行属于函数体内，延迟导入是允许的
        if line.startswith(("import langbot_plugin", "from langbot_plugin")):
            raise AssertionError(f"lib/{module}.py 在模块级导入了宿主 SDK: {line.strip()}")


def test_both_import_spellings_resolve():
    """conftest 同时支持 ``lib.*`` 与 ``langbot_plugin_voicehub.lib.*`` 两种写法。"""
    import lib.config as bare
    import langbot_plugin_voicehub.lib.config as packaged

    assert callable(bare.parse_umo) and callable(packaged.parse_umo)
    sample = "aiocqhttp:FriendMessage:1"
    assert bare.parse_umo(sample) == packaged.parse_umo(sample)
    assert bare.VoiceHubConfig.from_mapping({}).pull_interval_seconds == packaged.VoiceHubConfig.from_mapping({}).pull_interval_seconds


def test_lib_imports_without_host_sdk():
    """屏蔽 ``langbot_plugin`` 后整套 lib 仍应导入成功（本套件能裸跑的前提）。"""
    code = (
        "import sys; sys.modules['langbot_plugin'] = None\n"
        "import importlib\n"
        f"for name in {LIB_MODULES!r}:\n"
        "    importlib.import_module('langbot_plugin_voicehub.lib.' + name)\n"
        "print('ok')\n"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(WORKSPACE), env.get("PYTHONPATH", "")]).rstrip(os.pathsep)
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(ROOT),
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


def test_push_service_builds_chain_through_lazy_sdk_import():
    """延迟导入的位置本身是契约：``build_chain`` 在调用时才需要 SDK。"""
    from langbot_plugin_voicehub.lib.push import PushService

    text = _read("push")
    assert "    def build_chain" in text
    assert "        from langbot_plugin" in text
    assert callable(PushService.build_chain)
