# VV-Agent

> 把《天才俱乐部》里的 VV，试着装进 U 盘。
>
> 一名学生的个人项目，不是产品；欢迎试用、提 Issue，也欢迎一起完善。

[English](README_EN.md) · 简体中文

---

## 这是什么

我是一名学生。看小说《天才俱乐部》的时候，书里有一个超级人工智能 **VV**——可以插在 U 盘里，随时使用。我看的时候觉得很厉害，就想做一个类似的。

但我不知道当前 AI 的能力是否合适，就大概让 **DeepSeek** 做了一款。我的时间、能力、金钱和电脑配置都有限，只能做成现在这个大概版本；不过感觉挺有趣的，就发布出来，不知道对大家有没有用。

也坦白说：它不算很正式的 AI，其实也算一个“套壳”，用的是前两年的大模型，目的是让更多普通电脑也能跑起来。

我搜索后才发现，已经有很多人做过把 AI 部署到 U 盘/移动固态的创意，也有现成的开源产品。我了解得太晚了，做完才知道；这个版本大概用了一天半做出来。

我感觉 AI 算力用公共的，和自己部署，是两个方向。希望以后真的能实现一种只属于单个个人、能适用于很多普通电脑配置、而且能像电影或小说里那样有各种功能的 AI。

> 与《天才俱乐部》及其作者没有关联；这是一个个人学习/兴趣项目。

![主界面](screenshots/main-ui.png)

## 功能

- **三种大脑模式**：本地模型 / 云端模型 / 联网模式，随时切换
- **本地模型**：Qwen3-4B-Instruct-2507 Q4_K_M，CPU / NVIDIA GPU（CUDA）均可
- **云端模型**：OpenAI 兼容接口，已适配 DeepSeek；API Key 用 Windows DPAPI 加密
- **联网模式**：天气（Open-Meteo）+ Bing 搜索摘要，回答附来源
- **任务树 + 每任务权限**：文件夹/子任务；工作区 / 完全权限 / 仅云端；无需“授权目录”
- **文件/办公**：PDF、Word、Excel、PPT、图片 OCR、RAW；Ctrl+V 粘贴截图/文件；附件跟随消息并保存在历史
- **数据分析**：Excel 统计、qPCR 导出文件整理、随机抽题、从桌面文件夹直接做 PPT
- **纠错记忆**：告诉它哪里错了，它会重做并记住，下次减少再犯
- **自我进化**：云端生成代码改动 → 沙箱检查 → 备份 → 可回滚；内置安全黑名单
- **隐私**：只监听 127.0.0.1；随机 token + Host 校验；提供“个人版”和“无记忆初始版”

## 三种大脑模式

![三种大脑模式](screenshots/three-modes.png)

| 模式 | 适合 | 网络/Key | 说明 |
|---|---|---|---|
| 本地模型（离线） | 隐私、断网、简单问答 | 不需要 | Qwen3-4B；GPU 约 36–38 token/s，CPU 约 7 token/s |
| 云端模型（联网） | 复杂推理、长文、正式输出 | API Key + 网络 | 更聪明；按服务商计费；Key 为 DPAPI 加密 |
| 联网模式 | 天气、实时搜索、简单问答 | 顶部「联网」开关 | 本地模型 + 联网工具；回答附来源 |

切换方式：顶部中间「本地 / 云端 / 联网」按钮 → 选择模式；不需要重启。

## 接入云端 API（以 DeepSeek 为例）

![云端 API 设置](screenshots/prefs-cloud-api.png)

1. 在 DeepSeek 开放平台创建 API Key（`sk-` 开头）。
2. 打开 VV 顶部「偏好」→ **Agent · 云端模型**。
3. 填写：
   - 接口根地址：`https://api.deepseek.com`
   - 模型：`deepseek-chat`
   - API Key：你的 Key（只写不回显）
4. 点「保存云端设置」，顶部大脑菜单里的云端会变成「已配置，可切换」。
5. 点顶部「本地」→ 选「云端模型」，发消息测试。

> 也支持其他 OpenAI 兼容服务（OpenAI、硅基流动、OpenRouter 等），根地址与模型名按服务商文档填写。

**安全说明**：Key 保存在本地 `secrets.json`，v3.7.0 起使用 Windows DPAPI 加密；换电脑/换 Windows 用户需要重新填写 Key。不要把「个人版」文件夹（含内存和 Key）发给别人；公开分享请用「初始版」。

完整图文说明（含三种模式、API 接入、任务权限、附件、纠错、进化、FAQ）：
- 中文：`manuals/VV-Agent-v3.7.0-使用说明书-中文.docx`
- English: `manuals/VV-Agent-v3.7.0-User-Manual-EN.docx`

## 快速开始

### 方式 A：直接使用完整便携版（推荐给普通用户）

完整包约 5 GB（含 Python/Node/llama.cpp/模型），因为 GitHub 对仓库和单个 Release 附件有大小限制，**本源码仓库不包含 runtime、models 和 app/vendor**。

获取完整包的方式：
1. 从发布者的 U 盘/移动固态复制「VV-Agent-初始版」文件夹（干净、无个人数据）；或
2. 在 Releases 下载 4 个分卷 `VV-Agent-v3.7.0-Portable.zip.001~004` + `join-parts.bat`，先运行 join-parts.bat 合并，再解压运行。

首次启动约 4–20 秒；没有 NVIDIA 显卡时可用 CPU（设置见下）。

### 方式 B：从源码运行（开发者）

需要：Windows 10/11、Python 3.11、Node.js、llama.cpp、模型 GGUF，以及 `app/vendor/` 第三方库。

1. 从完整便携版中复制 `runtime/`、`models/`、`app/vendor/` 到本仓库对应位置；
2. 安装 Python/Node 依赖（完整包已内嵌，源码方式需自行准备）；
3. 修改 `config.example.json` 为 `config.json`，按实际路径设置模型；
4. 运行 `runtime\python\python.exe app\server.py`，或使用 `启动 VV-Agent.bat`。

### GPU / CPU

- 默认 `config.json` 中 `gpu_layers=99`（CUDA）；
- 没有 NVIDIA 显卡或显存不足：把 `gpu_layers` 改成 `0`，重启即用 CPU；
- Qwen3-4B Q4_K_M 约 2.33 GB；GTX 1650 4GB 实测显存约 3.1GB。

## 目录结构（源码仓库）

```
app/             Python 后端 + UI + 各 API 模块
  api_files.py   文件/文档 HTTP API
  api_memory.py  记忆/历史 API
  api_evolve.py  进化 API
  cloud_client.py 云端模型代理
tools/           辅助脚本
train/           数据导出与 LoRA 训练脚本（可选）
docs/            开发/安全/记忆/进化等文档
manuals/         中英文 Word 说明书
screenshots/     README 截图
config.example.json
```

## 已知限制（先说清楚）

- 这是一个**学生个人项目**，不是成熟产品；稳定性、兼容性、性能都有限。
- 本地模型是 4B 小模型，复杂推理不如云端；长文/难题建议切云端。
- 仅支持 Windows（当前发布包）。
- OCR 表格识别可能有个别错字/错位；精确计算请上传 Excel。
- 云端 API 需要自己付费购买；本项目不提供 Key。
- 自我进化会修改代码，**请先备份**，并优先在开发版尝试。
- 完整包较大（约 5GB），不适合直接塞进 GitHub 仓库。

## 隐私与安全

- 服务只监听 `127.0.0.1`，不对外开端口；API 请求需要随机 token 并校验 Host。
- API Key 使用 Windows DPAPI 加密；`secrets.json` 不是明文。
- 「初始版」不含任何记忆、聊天、Key 或文件索引，适合公开下载。
- 「个人版」包含你的聊天/记忆，**不要整个打包公开**。
- 完全权限会允许读写整台电脑，请只在信任的任务里使用。
- 云端模式会把对话/文档内容发给你配置的服务商；敏感内容请用本地模式。

## 测试

仓库包含 28 个标准库 `unittest`（任务权限/路径穿越、纠错、文档解析、进化黑名单、DPAPI、cloud 配置、server 符号依赖）：

```bat
VV-Agent-开发版\runtime\python\python.exe -m unittest discover -s tests -v
```

## 致谢

- 灵感来自小说《天才俱乐部》里的 VV；
- 感谢 DeepSeek 帮助写代码；
- 感谢 Qwen（Qwen3-4B-Instruct-2507，Apache-2.0）、llama.cpp（MIT）、Python、Electron 等开源项目；
- 感谢每一个愿意试玩、提 Issue 的人。

## License

- 代码：MIT License（见 `LICENSE`）
- 文档/说明书：建议 CC BY 4.0
- 第三方组件：见 `THIRD_PARTY_NOTICES.md`

## 反馈

欢迎在 GitHub Issues 里描述：现象、复现步骤、截图、Windows 版本、是否有 NVIDIA GPU、用的是本地/云端/联网模式。个人时间有限，但会尽量回复。
