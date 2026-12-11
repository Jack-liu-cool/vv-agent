# VV 模型与 GPU 说明（v3.7.0）

- 本地模型：`models\Qwen3-4B-Instruct-2507-Q4_K_M.gguf`（2.33GB）
- 备用模型：`models\vv-qwen2.5-1.5b-instruct-q4_k_m.gguf`（1.07GB，低配兜底）
- 运行时：`runtime\llama` 为 **llama.cpp b13146 CUDA 12.4**
- 配置：`gpu_layers=99`、`parallel=1`、`ctx_size=4096`
- 实测：启动约 4 秒；本地首句约 6.6 秒、第二句约 2.7 秒；生成约 36–38 token/s；显存约 3.1GB/4GB

## 显存不够怎么办

把 `config.json` 里的 `gpu_layers` 改成 `0`，重启 VV 即回 CPU 推理（约 7 token/s）。

## 换电脑

CUDA 运行时和模型都在文件夹内；新电脑需有 NVIDIA 显卡 + 驱动。没有显卡时把 `gpu_layers` 改成 0 即可用 CPU。

## 回滚

开发工坊 `runtime\llama-b13132-cpu-backup` / `llama-b13146-cpu-backup` 保留了 CPU runtime；需要时可复制回 `runtime\llama`。