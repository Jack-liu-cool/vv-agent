# VV-Agent v3.7.0 Release Notes

发布日期：2026-12-11

## 重点

- **本地模型升级**：Qwen3-4B-Instruct-2507 Q4_K_M（约 2.33GB）
- **GPU 支持**：llama.cpp b13146 CUDA 12.4，GTX 1650 实测启动约 4 秒、生成约 36–38 token/s、显存约 3.1GB/4GB
- **CPU 兜底**：`gpu_layers=0` 即回 CPU（约 7 token/s）
- **三种大脑模式**：本地 / 云端 / 联网（天气 + Bing 搜索）
- **DPAPI 加密 secrets.json**：旧明文自动迁移；换电脑需重填 Key
- **附件跟随消息**：图片缩略图/文件卡片保存进历史，点击可查看原图/打开原文件
- **server.py 拆分**：`cloud_client.py`、`api_files.py`、`api_memory.py`、`api_evolve.py`
- **28 个 unittest** 全过；自我进化增加鉴权/路径/密钥/安全代码变更黑名单
- **说明书**：中文 / English Word 版本，含三种模式、API 接入、权限、附件、FAQ

## 兼容性

- Windows 10/11 x64
- 有 NVIDIA GPU 时自动/手动 CUDA；无 GPU 可 CPU
- 云端模型需要 OpenAI 兼容 API（DeepSeek 已测试）

## 已知限制

- 4B 小模型，复杂推理不如云端
- OCR 表格可能有个别错误；精确数字请上传 Excel
- 仅 Windows
- 完整便携包约 5GB，不适合普通 GitHub 仓库；源码仓库不含 runtime/models/vendor
