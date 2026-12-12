# 技术方案：字幕工具交互优化（主窗口 + 校对工作台）

> 需求来源：`tasks/adhoc-ux-interaction/requirements.md`（16 项验收条目，评审 2 轮收敛）

## 方案概述

保持「单文件内联 HTML + pywebview JS API」架构不变，分三层落地：

1. **主窗口**（`webui/index.html`）：补齐队列重试、危险操作确认、快捷键、日志错误角标、ffmpeg 环境警示、任务栏闪烁、按行预览缓存；关闭窗口时对运行中任务做拦截与等待。
2. **校对工作台**（`webui/review.html` + `subgen/review.py`）：未保存保护（dirty 同步到后端、closing 拦截三选一、切换会话由主窗口确认）、合成视频真实进度（`audio.burn` 改 Popen 解析 `-progress`，ReviewApi 暴露状态供前端 500ms 轮询）、批量纠错入口、字幕搜索、右栏两行布局。
3. **后端桥接**（`subgen/gui.py`、`subgen/gui_main.py`、`subgen/audio.py`）：新增任务状态查询/等待、任务栏闪烁、严格 reveal、burn 进度回调。所有新增 API 均为增量、默认参数兼容旧调用。

## 常规处理约定（无需决策）

- 所有确认框用自绘 modal（复用两窗口已有的 mask/modal 样式），不用系统原生对话框（pywebview 原生确认只有两选一）。
- R1 重试前先校验源文件存在（新增 `GuiApi.file_exists` 或复用 `probe`），不存在则 toast 并 return，不启动任务。
- 预览缓存挂在队列行对象上（`f.preview`），`showPreview` 优先读行数据，全局 `S.preview` 保留兜底；新一轮任务只清空被重跑行的缓存。
- P3 用独立错误计数器（只计 `err`），不受 `LOG_MAX=2000` 截断影响。
- P4 只以「ffmpeg 缺失」为警示条件；`get_env` 增加 `ok`/`error` 字段，前端按「正常 / 缺 ffmpeg / 检测失败」三态渲染（检测失败允许启动）。
- P2 判据：`document.visibilityState !== 'visible' || !document.hasFocus()` 双条件；非 Windows 或 API 失败静默降级。
- P5 打开目录前先 `isfile` 判定；合成失败只展示错误、不展示输出路径。
- burn 进度用 `Popen` + `-progress pipe:1 -nostats`（放 base 命令最前；stderr 独立线程读取防管道阻塞），`out_time_us`/`out_time_ms` 统一按微秒（1e6）换算，解析失败退化为已用时。
- E5 搜索只过滤当前编辑轨，大小写不敏感包含匹配；`Ctrl+F` 聚焦；`Esc` 清空并退出搜索。
- `set_review_dirty` 120ms 防抖聚合。
- 数据量级：队列 ≤ 数十行、单轨字幕 ≤ 数千条，前端 O(n) 过滤与行内缓存可接受；进度状态与角标 O(1)；不新增第三方依赖（ctypes/winsound 均为标准库）。

## 关键决策

### 决策 1：工作台合成进度用「状态轮询」而非事件队列
- **选择**：方案 A —— `ReviewApi` 维护渲染状态字典（`stage / pct / elapsed / ok / error / path`），`review.html` 合成期间每 500ms 调 `render_progress()`；`render_video` 保持同步调用不变。**`render_video` 第一行就把状态置为 `running(生成字幕)`，所有 return（含找不到视频/无字幕内容等早退）前统一落 `error`/`done`**，避免轮询读到上一次合成的陈旧快照。
- **理由**：工作台当前没有任何事件通道；状态轮询不引入 `eval` 与跨线程 JS 注入，失败降级简单（停轮询即可），实现面最小。
- **放弃方案 B（复刻主窗口 `_emit`/`poll_events` + eval）的原因**：主窗口那套是为处理线程与 UI 线程隔离设计的，代价是纯字符串 eval；合成进度是单一可变状态的只读快照，事件队列属于过度设计。
- **放弃方案 C（后端 evaluate_js 主动推）的原因**：`gui.py` 的 `_emit` 注释已记录该路径在后台线程会死锁/静默失败，属已知坑。

### 决策 2：`audio.burn` 用 Popen + `-progress pipe:1` 采集进度
- **选择**：新增可选参数 `progress_cb`；命中时把 `-progress pipe:1 -nostats` 追加到 base 命令最前（`-i` 之前，避免两段 attempts 拼接时位置歧义），主线程逐行读 stdout 解析 `out_time_us` / `out_time_ms`（**两者单位都是微秒，统一按 1e6 换算**），按 `out_time / 总时长` 折算百分比；stderr 由独立线程收集尾部 600 字符用于失败诊断；未传 `progress_cb` 或解析失败时退回现有 `subprocess.run` 行为语义（仍走 Popen，但忽略进度）。
- **理由**：`-progress` 是 ffmpeg 官方稳定接口；`out_time_us` 在 h264/hevc、NVENC/CPU 回退下都有效，与编码器无关。
- **放弃「解析 `-stats` stderr」的原因**：输出非机器可读、受 `-loglevel` 影响、随版本变化。
- **放弃「估算/假进度」的原因**：需求 P1 明确要求真实进度；用户已否决「只显示已用时」的降级选项。
- **兼容性**：NVENC 失败 → CPU 回退的两段式 `attempts` 逻辑保留，进度在每段内重置为 0 并重新累计（阶段标签标注「CPU 回退」）。

### 决策 3：未保存保护采用「dirty 同步 + closing 拦截 + 前端三选一」
- **选择**：
  - `review.html` 在每次内容变更（逐句编辑、时间轴拖拽、拆分/合并、批量纠错、撤销/重做、设置起止时间）后调用 `api.set_review_dirty(true)`（**120ms 防抖聚合**，避免每次按键都跨线程调用）；保存成功后置 `false`。后端持有一个布尔（聚合任意轨 `_dirty`）。
  - `review.py` 注册 `w.events.closing`：**closing 回调在 UI 线程内联执行，回调内只允许置标志并 `return False`**；弹窗通过 `threading.Thread` 调 `evaluate_js("window.showCloseGuard && window.showCloseGuard()")`（关闭被取消后 UI 线程恢复泵消息，避免同步 `evaluate_js` 自锁死锁）。前端三选一（保存并关闭 / 放弃 / 取消）：「保存并关闭」由前端逐轨调 `save_subtitle`，全部成功后调 `api.force_close_review()` 销毁窗口；任一失败则逐轨提示并保持窗口。**`force_close_review()` 必须先置 `_force_closing=True` 再 `destroy()`**，closing 回调见到该标志直接放行（否则「放弃」分支的 dirty 或防抖未落地的「保存并关闭」会被再次否决、窗口关不掉）。
  - 切换会话：`open_review` 复用分支**在 `prepare()` 之前**先判 Python 侧 dirty 标志；dirty 时原样返回 `{"ok": false, "need_confirm": true}` 且**不改写 `_INIT`**（否则取消后波形/合成会指向新视频），由主窗口弹确认，确认后带 `force=True` 重入并执行 `prepare()`。
- **理由**：三选一只有自绘 UI 能做（pywebview 原生确认仅两选一）；dirty 同步到后端让「关窗」与「切换」都走同一判据，且避免跨线程查询前端状态。
- **放弃「自动保存草稿」的原因**：静默写文件改变用户磁盘内容，且多轨写入存在部分失败风险，与 R2 的「确认」语义不符。
- **放弃「前端 beforeunload」的原因**：pywebview/WebView2 下不可靠，且无法自定义三选一。

### 决策 4：主窗口危险操作统一自绘确认 modal
- **选择**：在 `index.html` 增加通用 `confirmDialog({title, message, okText, danger}) -> Promise<boolean>`，复用现有 `mask/modal` 样式；R3 清空队列、R4 恢复默认、R5 关闭拦截（停止并退出 / 取消）共用。
- **理由**：样式一致、可带危险色、可支持多文案；不依赖原生对话框能力。
- **放弃系统原生 confirm 的原因**：pywebview 原生确认框只有两按钮且不可控文案，R5 需要「停止任务并退出」这种明确动作。

### 决策 5：R5 关闭等待语义
- **选择**：`GuiApi.cancel_and_wait(timeout=10)`：置取消标志 → `join` 任务线程（daemon）带 10 秒超时 → 返回 `{ok, timed_out}`；主窗口 closing 回调与 R2 同理——只置标志并 `return False`，弹窗由子线程 `evaluate_js` 触发；确认后 `cancel_and_wait(10)` → `api.quit_app()` 销毁窗口。**closing 回调维护 `_quitting` 标志：`quit_app()` 先置位再 `destroy()`，回调见到 `_quitting` 直接放行**，避免超时分支被再次否决。超时仍关闭，并在 `gui_error.log` 写一条记录。
- **理由**：满足「等待任务真正结束（带超时）」；10 秒覆盖常见 ffmpeg 收尾，长任务允许强制退出。
- **放弃「无限等待」的原因**：用户可能遇到卡死的子进程，不能关不掉窗口。

### 决策 6：P2 任务结束提醒 = 仅任务栏闪烁
- **选择**：`GuiApi.flash_taskbar()` 用 `ctypes` 调 `FlashWindowEx`，按窗口标题枚举 HWND（复用 `gui_main._raise_window` 的枚举方式）；前端在 `onJobDone` 时若 `!document.hasFocus()` 且非 `cancelled` 调用；非 Windows 或调用失败静默降级。
- **理由**：单人使用，闪烁打扰最小且足以在切走时注意到；不抢焦点。
- **放弃「提示音/窗口置前」的原因**：用户明确选择仅闪烁。

### 决策 7：E1 键位与冲突处理
- **选择**：`Ctrl+O` 添加文件、`Ctrl+Enter` 开始生成、`Esc` 运行中停止（预览弹层打开时优先关弹层）。判定 `isTypingTarget()`：焦点在 `input/textarea/select/[contenteditable]` 时不触发；`Ctrl+Enter` 在 `S.running` 或无待办时无动作。
- **理由**：符合用户选择；与浏览器/输入法常用键不冲突（Ctrl+Enter 不是默认提交键）。
- **放弃 F5 的原因**：F5 在 WebView 中可能触发页面重载，风险更高。

### 决策 8：右栏头部两行分组 + 搜索框
- **选择**：第一行放标题、统计、当前编辑轨 chip；第二行放筛选（全部/已改）、搜索框、样式与合成按钮。搜索为「包含匹配、大小写不敏感」，与筛选叠加，显示匹配计数；`Ctrl+F` 聚焦、`Esc` 清空。
- **理由**：用户选定两行分组；信息与操作分离后窄窗口不再挤压。
- **放弃「单行 + 更多菜单」的原因**：搜索和筛选属于高频操作，收进菜单反而降低效率。

## 时序图

### 合成进度（P1）

```mermaid
sequenceDiagram
    participant U as 用户
    participant H as review.html
    participant P as ReviewApi
    participant F as FFmpeg.burn

    U->>H: 点「按此样式合成视频」
    H->>H: 按钮禁用，启动 500ms 轮询
    H->>P: render_video(style, cues, "", tracks)
    P->>P: 写 ASS；render_state = running(生成字幕)
    P->>F: burn(video, ass, out, progress_cb)
    loop ffmpeg -progress pipe:1
        F-->>P: out_time_us 行
        P->>P: pct = out_time/total（clamp 0.99）
    end
    loop 每 500ms
        H->>P: render_progress()
        P-->>H: {stage, pct, elapsed, ok}
        H->>H: 更新阶段/百分比/已用时
    end
    F-->>P: 返回码 0 / 非 0
    P->>P: render_state = done(path) / error(msg)
    H->>P: render_progress()（收尾一次）
    P-->>H: {ok, path, error}
    H->>H: 成功：显示路径 + 「打开输出目录」；失败：显示错误，恢复按钮
```

### 关窗保护（R2）

```mermaid
sequenceDiagram
    participant U as 用户
    participant W as 工作台窗口
    participant R as ReviewApi
    participant M as 主窗口

    U->>W: 点关闭
    W->>R: events.closing
    alt dirty = true
        R->>W: return False（阻止关闭）
        R-->>W: 子线程 evaluate_js showCloseGuard()
        W->>U: 三选一：保存并关闭 / 放弃 / 取消
        U->>W: 保存并关闭
        W->>R: 对每个 _dirty 轨 save_subtitle()
        alt 全部成功
            W->>R: force_close_review()
            R->>R: 置 _force_closing=True
            R->>W: destroy()
        else 任一失败
            W->>U: 逐轨错误提示，窗口保持
        end
    else dirty = false
        R->>W: 允许关闭
    end

    Note over M,R: 切换会话：主窗口调 open_review → dirty 时返回 need_confirm → 主窗口确认后 force=True 重入
```

### 运行中关闭主窗口（R5）

```mermaid
sequenceDiagram
    participant U as 用户
    participant M as 主窗口
    participant G as GuiApi
    U->>M: 点关闭（任务运行中）
    M->>G: events.closing
    G->>G: job_running() = true
    G->>M: return False；子线程 evaluate_js showCloseConfirm()
    M->>U: 确认：停止任务并退出 / 取消
    alt 确认
        U->>M: 停止任务并退出
        M->>G: cancel_and_wait(10)
        G->>G: cancel.set() + join(job, 10s)
        G-->>M: {ok, timed_out}
        M->>G: quit_app()
        G->>G: 置 _quitting=True 再 destroy()
        G->>M: window.destroy()
    else 取消
        U->>M: 取消
        Note over M,G: 窗口保持，任务继续
    end
```

## 测试策略

- **外部依赖隔离**：
  - `audio.burn` 的进度解析抽成纯函数 `parse_progress_line(line) -> Optional[float]`（秒），单测直接喂假行（`out_time_us=1500000`、`out_time_ms=1500000`——**两个字段单位都是微秒，期望值同为 1.5 秒**、`progress=continue/end`、乱码/空行），不启动 ffmpeg。
  - `render_video` 的状态机测试**整体替换 `subgen.audio.FFmpeg` 为假类**（提供 `video_size` / `burn` / `last_encoder` / `last_codec` / `out_size`），并伪造 `_INIT["videoPath"]` 指向临时文件；`review.py` 里 `FFmpeg` 是函数内 import，补丁点必须是 `subgen.audio.FFmpeg`，否则静默无效。手动调用 `progress_cb` 验证 `render_progress()` 的阶段/百分比/错误字段与收尾清理。
  - `cancel_and_wait` 用假线程（sleep + 检查取消标志）验证正常结束与超时两条路径。
  - `reveal_strict` 直接构造临时目录内存在/不存在的文件验证返回。
- **测试数据构造**：状态机/进度/守卫类单测用伪造临时文件（`_INIT["videoPath"]` 指向 tmp 文件）与 2-3 条 cue 的最小 SRT，不依赖 `samples/`；真实媒体素材（`tests/_fixtures.require_media`）仅用于可选的 E2E 脚本；不依赖网络与模型下载。
- **异步场景验证**：进度轮询为前端定时器 + 后端状态快照，后端单测覆盖状态快照的正确性；前端轮询行为在集成测试阶段用应用内手动清单验证（项目无 JS 测试框架）。
- **前端行为**：项目无构建/JS 测试工具，主窗口与工作台的交互项（快捷键、确认框、角标、闪烁、搜索、布局）在集成测试阶段以「启动应用 → 按 test-cases.md 清单逐项操作」验证；可自动化的 API 行为（dirty、force close、need_confirm、render_progress、reveal_strict）写成 `tests/verify_*.py` 脚本随 patch 落地。
- **数据量级评估**：队列项 ≤ 数十（内存按行缓存预览，单文件 cue 数百~数千，合计可接受）；单轨搜索 O(n)，n ≤ 数千，输入即时过滤可承受（必要时 120ms 防抖）；进度状态与错误角标 O(1)；日志仍受 `LOG_MAX=2000` 限制，角标用独立计数器。
- **回归风险**：`audio.burn` 是主流程合成入口，patch6 需回归「单轨/多轨、NVENC/CPU 回退、h264/hevc、降采样」四组既有路径。

## 实现步骤

- [x] patch1: 主窗口队列修复 —— E3 删除死按钮（`btnSettings`）、E2 预览显性化 + 按行预览缓存（`f.preview`，run 只清被重跑行）、R1 失败行「重试」+ `updateRunBtn` 放行 fail + 重试前文件存在校验 | 文件：`webui/index.html`、`subgen/gui.py`（`file_exists`） | review: 需要 ⚠️
      产出：index.html 队列交互（预览/重试按钮、行级预览缓存、动态按钮、toast 转义）+ GuiApi.file_exists + tests/verify_file_exists.py
      AI review: ✅（首轮 2I+1M、复审 2M 均采纳修复）| 人工 review: ✅
- [x] patch2: 主窗口危险操作确认与快捷键 —— 通用 `confirmDialog` modal、R3 清空队列确认、R4 恢复默认确认、E1 `Ctrl+O`/`Ctrl+Enter`/`Esc` + `isTypingTarget` 判定 | 文件：`webui/index.html` | review: 需要 ⚠️
      产出：通用确认弹层（重入保护）、R3/R4 确认、全局快捷键与优先级、boot 幂等与 API 就绪判定
      AI review: ✅（首轮 1I+2M、复审 1I+1M 均采纳修复）| 人工 review: ✅
- [x] patch3: 主窗口提醒与透明 —— P3 日志错误角标（独立计数器）、P4 顶栏常驻环境警示 chip（`get_env` 三态：正常/缺 ffmpeg/检测失败）+ 禁用开始、P2 `GuiApi.flash_taskbar()`（ctypes，按标题枚举 HWND，失败静默） | 文件：`webui/index.html`、`subgen/gui.py` | review: 需要 ⚠️
      产出：index.html 日志错误角标 + 环境三态 chip（8s 超时、设置恢复独立 try）+ onJobDone 闪烁调用；GuiApi.get_env 三态与 FlashWindowEx 封装；tests/verify_env_warn.py
      AI review: ✅（首轮 2I+4M、复审 1I+1M 均采纳修复）| 人工 review: ✅
- [x] patch4: 运行中关闭主窗口确认 —— R5 `events.closing` 拦截（回调只置标志 + 子线程 `evaluate_js`）、`_quitting` 放行标志、`GuiApi.job_running()`、`cancel_and_wait(10)`、`quit_app()`、前端 `showCloseConfirm()` | 文件：`webui/index.html`、`subgen/gui.py`、`subgen/gui_main.py` | review: 需要 ⚠️
      产出：gui_main closing 拦截 + GuiApi 关闭守门/取消等待/quit_app + index.html 超时/失败二次确认 + tests/verify_close_guard.py
      AI review: ✅（首轮 2I+4M、复审 4M 均采纳修复）| 人工 review: ✅
- [x] patch5a: 工作台防丢（后端与工作台侧）—— R2 `set_review_dirty` 同步（120ms 防抖）、`events.closing` 子线程弹三选一、逐轨 `save_subtitle` + `force_close_review`（`_force_closing` 先置位再 destroy）、切换会话在 `prepare()` 前判 dirty 并返回 `need_confirm` | 文件：`webui/review.html`、`subgen/review.py`、`subgen/gui.py` | review: 需要 ⚠️
      产出：review.py dirty 旗标/closing 守门/弹窗失败兜底/force_close 回滚/need_confirm + gui.py force 透传 + review.html 三选一弹层与逐轨保存（15s 超时）+ index.html need_confirm 提示 + tests/verify_review_guard.py
      AI review: ✅（首轮 4I+3M、复审 4 项、用户拍板补 3 项，均采纳修复；轮次上限后按用户决定完成修复，未再复审）| 人工 review: ✅
- [x] patch5b: 主窗口确认接入 —— 「切换会话会丢弃未保存修改」确认 modal，确认后带 `force=True` 重入 `open_review`（覆盖 openReview / openStylePreview 两个入口） | 文件：`webui/index.html` | review: 需要 ⚠️
      产出：openReviewWithConfirm（need_confirm → 确认框带目标文件名 → force 重入）+ 切换链路 in-flight 防重入 + confirmDialog onPreempt 区分抢占 + 两个入口统一接入
      AI review: ✅（首轮 3M、复审 2 项均采纳；复审后的修复因用户禁用 subagent 改由主 session 自检）| 人工 review: ✅
- [x] patch6: 合成进度与打开目录 —— P1 `audio.burn` Popen + `-progress pipe:1 -nostats`（base 最前）+ `progress_cb` + 纯函数解析（us/ms 统一 1e6）、`render_video` 入口置 running、`ReviewApi.render_progress()` 状态、review.html 500ms 轮询与降级；P5 `reveal_strict` + 成功后的「打开输出目录」 | 文件：`subgen/audio.py`、`subgen/review.py`、`webui/review.html` | review: 需要 ⚠️
      产出：audio.progress_seconds/percents 纯函数 + burn 可选进度路径（无回调保持原 run 路径，CPU 回退标注）；review.py 渲染状态与 render_progress/reveal_strict；review.html 轮询、降级与打开输出目录；tests/verify_render_progress.py
      AI review: 自检 ✅（用户已禁用 subagent；发现 CPU 回退阶段缺失并修复）| 人工 review: ✅
- [x] patch7: 工作台交互 —— R6 批量纠错入口 + 替换计数/置 dirty/可撤销、E5 搜索框 + `isTyping` 屏蔽播放快捷键、I1 右栏两行分组 | 文件：`webui/review.html` | review: 需要 ⚠️
      产出：右栏两行头部（信息/操作）、搜索框（匹配计数 / Ctrl+F / Esc / 输入控件屏蔽播放快捷键）、批量纠错入口与整体撤销、Ctrl+Z 不再拦截输入框
      AI review: 自检 ✅（用户已禁用 subagent）| 人工 review: ✅

> patch 依赖顺序：patch1→2→3→4 互不冲突（同文件顺序落地）；patch5a→5b→6 按序（5a/6 都改 `review.py`，5b 在主窗口接入 5a 的 need_confirm）；patch7 依赖 patch5a 的 `markDirty`。
