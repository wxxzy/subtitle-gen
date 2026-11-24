# samples/ —— 测试素材

需要跑端到端测试时，把任意一个短视频或音频放到这里。

支持格式：mp4 / mkv / mov / wav / m4a / mp3

建议用 **5~60 秒**、有清晰人声的片段 —— 太长的会让测试跑很久。

下列测试会自动在这里找素材，找不到就优雅跳过（不算失败）：

- `tests/verify_progress_lifecycle.py`
- `tests/verify_e2e_gui.py`
- `tests/verify_review.py`

也可以不改目录，直接用环境变量指定：

```bash
# macOS / Linux
export SUBGEN_TEST_VIDEO=/path/to/video.mp4

# Windows
set SUBGEN_TEST_VIDEO=C:/path/to/video.mp4
```

> 素材文件本身不会提交到 git（可能涉及版权，且体积大）。
