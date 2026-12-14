"""验证模型解析与离线降级：

  [1] 裸名 faster-whisper-large-v3 能解析成正确仓库（截图里的报错根因）
  [2] 断网时本地已有完整模型仍能加载，不再抛"网络不通"
  [3] 多端点重试：镜像挂掉会自动切官方源
  [4] 完全无缓存且无网络时给出可操作的错误信息
"""

from __future__ import annotations

import os
import sys
import tempfile

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

from subgen import models  # noqa: E402

FAILS: list[str] = []


def chk(name: str, cond, detail: str = ""):
    ok = bool(cond)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f"   {detail}"))
    if not ok:
        FAILS.append(name)


def main() -> int:
    print("=" * 64)
    print("模型解析 / 离线缓存降级 · 验证")
    print("=" * 64)

    # [1] 裸名解析
    print("\n[1] 裸名 -> HF 仓库")
    cases = {
        "faster-whisper-large-v3": "Systran/faster-whisper-large-v3",
        "large-v3": "Systran/faster-whisper-large-v3",
        "large": "Systran/faster-whisper-large-v3",
        "faster-whisper-large-v3-turbo": "deepdml/faster-whisper-large-v3-turbo-ct2",
        "faster-whisper-medium": "Systran/faster-whisper-medium",
        "faster-whisper-small": "Systran/faster-whisper-small",
        "faster-whisper-base": "Systran/faster-whisper-base",
    }
    for raw, want in cases.items():
        got = models.resolve_model(raw)
        chk(f"{raw}", got == want, f"期望 {want}，实际 {got}")
    chk("本地路径原样保留",
        models.resolve_model(r"D:\models\whisper") == r"D:\models\whisper")

    # [2] 断网 + 本地缓存
    print("\n[2] 断网时的本地缓存降级")
    cached_root = os.path.join(APP, "models")
    repo = models.resolve_model("faster-whisper-large-v3")
    cached = os.path.join(cached_root, models.model_dir_name(repo))
    if models._valid_model_dir(cached):
        old = os.environ.get("HF_ENDPOINT")
        os.environ["HF_ENDPOINT"] = "http://127.0.0.1:9"   # 不可达端口
        try:
            got = models.ensure_model(repo, cache_dir=cached_root,
                                      mirror=False, verbose=False)
            chk("断网仍返回本地模型目录", os.path.abspath(got) == os.path.abspath(cached), got)
            chk("返回的 model.bin 有效", models._valid_model_dir(got))
        except Exception as e:
            chk("断网仍返回本地模型目录", False, f"{type(e).__name__}: {e}")
        finally:
            if old is None:
                os.environ.pop("HF_ENDPOINT", None)
            else:
                os.environ["HF_ENDPOINT"] = old
    else:
        print("  SKIP  本机无 large-v3 缓存（缺素材不等于代码有问题）")

    # [3] 多端点重试（不依赖真实网络：直接验证函数会依次尝试）
    print("\n[3] 多端点重试")
    calls: list[str] = []
    original = models._list_repo_files

    def fake_list(r, ep):
        calls.append(ep)
        return [("config.json", 100)] if ep.endswith("huggingface.co") else []

    models._list_repo_files = fake_list
    try:
        got = models._list_repo_files_multi("x/y", "https://bad.example")
        chk("镜像失败后尝试官方源", len(calls) >= 2, str(calls))
        chk("返回官方源结果", got == [("config.json", 100)], str(got))
    finally:
        models._list_repo_files = original

    # [4] 无缓存 + 无网络 -> 可操作错误
    print("\n[4] 无缓存且断网时的错误提示")
    with tempfile.TemporaryDirectory() as d:
        original_multi = models._list_repo_files_multi
        models._list_repo_files_multi = lambda *_a, **_kw: []   # 强制拿不到清单
        try:
            models.ensure_model("Systran/faster-whisper-base", cache_dir=d,
                                mirror=False, verbose=False)
            chk("应抛出错误", False, "没有抛错")
        except RuntimeError as e:
            msg = str(e)
            chk("错误含仓库名", "faster-whisper-base" in msg, msg[:120])
            chk("错误含缓存目录提示", "本地也没有可用模型" in msg, msg[:120])
            chk("错误含网络提示", "网络不通" in msg, msg[:120])
        except Exception as e:
            chk("应抛出 RuntimeError", False, f"{type(e).__name__}: {e}")
        finally:
            models._list_repo_files_multi = original_multi

    print("\n" + "=" * 64)
    if FAILS:
        print(f"失败 {len(FAILS)} 项：{', '.join(FAILS)}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
