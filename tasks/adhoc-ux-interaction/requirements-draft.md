# 需求分析草稿：项目交互优化（全面体检）

- 任务：adhoc-ux-interaction
- 分支：feature/adhoc-ux-interaction
- 创建时间：2026-12-11 11:09

## 原始需求

> 分析当前项目，优化用户交互

## 澄清问答记录

### 第一轮（方向确认）

| 问题 | 用户回答 |
|---|---|
| 优化重点区域 | 全面体检再挑 |
| 问题类型（多选） | 操作效率、容错与恢复、上手与引导、信息层级、**异常提醒，进度透明**（用户补充） |
| 规模预期 | 接受较大改版 |
| 使用者 | 只有我自己 |

### 第二轮（体检清单选型）

主 session 通读 `webui/index.html`（2210 行）、`webui/review.html`（2048 行）、
`subgen/gui.py`、`subgen/gui_main.py` 后输出 17 项体检清单，用户全选 16 项：

| 编号 | 项 | 类别 |
|---|---|---|
| R1 | 失败任务重试 | 容错 |
| R2 | 校对工作台防丢改动 | 容错 |
| P1 | 合成视频真实进度 | 进度透明 |
| E1 | 主窗口快捷键 | 效率 |
| R3 | 清空队列确认 | 容错 |
| R4 | 恢复默认设置确认 | 容错 |
| R5 | 运行中关闭主窗口确认 | 容错 |
| R6 | 批量纠错入口（当前不可达） | 容错/功能可达 |
| P2 | 任务完成窗口外提醒 | 提醒 |
| P3 | 日志错误角标 | 提醒 |
| P4 | 环境常驻警示（ffmpeg 等） | 提醒/上手 |
| P5 | 合成后打开目录 | 效率 |
| E2 | 预览入口显性化 | 效率 |
| E3 | 删除死按钮（设置齿轮） | 信息层级 |
| E5 | 工作台字幕搜索 | 效率 |
| I1 | 工作台右栏头部精简 | 信息层级 |

未选的 P3 项（本次不做）：E4 速度切换快捷键、E6 工作台打开输出目录（由 P5 覆盖）、
I2 设置分组权重、I3 队列行操作区（由 E2 部分覆盖）、O1 首次启动引导。

### 规模判定

L（标准需求）。理由：16 项跨两个前端窗口与 pywebview 后端窗口生命周期、
ffmpeg 进度上报（前后端事件协议）、需要多处技术决策（关窗拦截方式、
进度事件通道、快捷键冲突处理），确认走 requirements → tech-design →
code-implement → integration-test 完整链路。

## 体检证据索引（供实现与评审）

- 死按钮：`webui/index.html:380`（btnSettings 全文件零绑定）
- 失败不可重试：`webui/index.html:1000`（仅 done 渲染重生成按钮）、`:1074`（updateRunBtn 排除 fail）
- 隐藏双击预览：`webui/index.html:1064-1070`
- 仅有 Esc 快捷键：`webui/index.html:2025-2027`
- 清空无确认：`webui/index.html:2155-2160`
- 恢复默认无确认：`webui/index.html:1536-1545`
- 日志隐藏无错误提示：`webui/index.html:920-928`
- ffmpeg 缺失仅启动 toast：`webui/index.html:2174-2176`
- 工作台无关窗拦截 / 无 beforeunload：`webui/review.html` 全文
- dirty 按轨保存：`webui/review.html:700-712`
- 合成无进度：`webui/review.html:1465-1493`
- 批量纠错对话框孤立：`webui/review.html:631-644`（无触发按钮、无 JS 绑定）
- 右栏头部拥挤：`webui/review.html:214-217`
- 主窗口 confirm_close=False：`subgen/gui_main.py:162`
- 事件队列机制：`subgen/gui.py:482-519`（_emit / poll_events）
