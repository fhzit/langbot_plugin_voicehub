"""用户可见文案契约（lib/song.py 的 TEXT_*）。

这些字符串是用户在聊天里唯一能看到的东西，改动等于改界面。旧仓库把其中一部分
断言藏在 README 契约里；新仓库暂时没有 README，因此直接把文案本身钉住：

- 指令一律写成 ``/选歌``、``/点歌``，不再带旧前缀 ``/广播`` 或 ``/vh``；
- 参数说明统一用 ``-`` 写法（``-券码``、``-2`` 裸值），不再教 ``时段=``；
- 站点「仅点歌券投稿」时插件侧的前置拦截文案逐字固定。
"""

from __future__ import annotations

import pytest

from langbot_plugin_voicehub.lib import song

TEXT_CONSTANTS = {
    name: value
    for name, value in vars(song).items()
    if name.startswith("TEXT_") and isinstance(value, str)
}

LEGACY_PREFIXES = ("/广播", "/vh ")


def test_text_constants_are_discoverable():
    """至少要能枚举到文案常量，避免本文件的断言变成空转。"""
    assert len(TEXT_CONSTANTS) >= 20
    for required in ("TEXT_USAGE_PICK", "TEXT_PICK_INVALID", "TEXT_CARD_CODE_REQUIRED"):
        assert required in TEXT_CONSTANTS


@pytest.mark.parametrize("name", sorted(TEXT_CONSTANTS))
def test_user_facing_text_has_no_legacy_command_prefix(name):
    """旧前缀 /广播、/vh 已从指令面撤掉，文案里不得再出现。"""
    value = TEXT_CONSTANTS[name]
    for prefix in LEGACY_PREFIXES:
        assert prefix not in value, f"{name} 仍带旧前缀 {prefix}: {value}"


@pytest.mark.parametrize("name", sorted(TEXT_CONSTANTS))
def test_user_facing_text_uses_dash_syntax(name):
    """参数说明用 ``-`` 写法；不能在提示里教旧的 ``时段=`` 写法。"""
    value = TEXT_CONSTANTS[name]
    assert "时段=" not in value, f"{name} 仍在教旧的 `时段=` 写法: {value}"


def test_usage_pick_teaches_bare_coupon_and_note():
    """/选歌 用法必须给出裸券码与 -备注 的可照抄示例。"""
    text = song.TEXT_USAGE_PICK
    assert text.startswith("用法：/选歌 ")
    assert "-券码" in text and "-备注" in text and "-AB" in text
    assert "手动" in text and "-歌手" in text


def test_pick_invalid_explains_bare_values():
    text = song.TEXT_PICK_INVALID
    assert text.startswith("点歌参数不正确")
    assert "-ABCD1234" in text and "-2" in text
    assert "顺序无关" in text


def test_forced_cart_code_block_text_is_explicit():
    """站点强制点歌券时，插件前置拦截的文案必须说清「补券码后重新提交」。"""
    assert song.TEXT_CARD_CODE_REQUIRED == (
        "本站已启用仅点歌券投稿：请补充券码参数（如 -ABCD1234）后重新提交。"
    )


def test_resolve_hint_points_at_pick_without_group_prefix():
    assert song.TEXT_RESOLVE_OK_HINT.startswith("回复「/选歌 1」")
    assert song.TEXT_GROUP_ONLY.startswith("为避免刷屏")


def test_parse_failures_reuse_the_public_texts():
    """解析失败必须回落到上面的公开文案，而不是另造一句话。"""
    assert song.parse_pick_args("1 -时段")[1] == song.TEXT_PICK_INVALID
    assert song.parse_pick_args("1 -中文券码")[1] == song.TEXT_PICK_INVALID
