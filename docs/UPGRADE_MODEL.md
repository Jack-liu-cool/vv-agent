# 给 VV 换一个更强的模型

VV 默认自带 **Qwen2.5-1.5B-Instruct（Q4_K_M 量化）**：小而快，适合在普通电脑的 CPU 上跑。如果你想要更聪明的回答，可以换更大的模型——代价是**更慢、更占内存**。

本文告诉你怎么挑、去哪下、怎么换、怎么换回来。

> 先认清一件事：VV 是**纯 CPU 推理**（没有显卡加速，因为要在任何电脑上随插随用）。模型越大，CPU 上越慢。换模型是在「聪明」和「速度」之间做选择。
>
> VV-Plus 与 VV-USB 使用同一套 `runtime/` 和模型格式，本文的换法在两个版本里都适用；换模型**不会**影响记忆、技能、偏好和已生成的文件。

---

## 1. 换模型前先确认三件事

1. **格式必须是 GGUF**（文件名以 `.gguf` 结尾）。`safetensors`、`AWQ`、`GPTQ`、`fp16` 原模型都不能直接用。
2. **模型架构要被 llama.cpp 支持**。VV 自带的 llama.cpp 是较新的版本（1.1.1 系列，2026 年构建），支持 Qwen2.5、Qwen3、Llama 3.x、Gemma 3 等主流架构。
3. **必须是「Instruct / 对话」版本**，不要用 base（基座）模型——base 模型不会听指令，只会接话。

---

## 2. 推荐模型与资源对照

### 2.1 推荐清单

| 模型 | 适合场景 | 说明 |
|---|---|---|
| **Qwen2.5-1.5B-Instruct**（自带） | 日常聊天、随手小助手 | 快、稳，能力有限 |
| **Qwen2.5-3B-Instruct** | 想要明显更聪明一点，但还能接受变慢 | **性价比最高的升级**，大多数 8 GB 内存电脑能跑 |
| **Qwen2.5-7B-Instruct** | 认真当助手用，写代码、长回答 | 需要 16 GB 以上内存，速度明显下降 |
| **Qwen2.5-Coder-1.5B / 7B-Instruct** | 主要用来写代码 | 代码强，生活聊天一般 |
| **Qwen3-4B / Qwen3-8B** | 想要最新的推理能力 | 默认「先思考再回答」，会先输出一段推理，首字变慢；建议先用 Qwen2.5 系列 |
| **Qwen2.5-14B / Qwen3-14B** | 32 GB 内存的台式机 | 能用，但 CPU 上慢到只能偶尔问一句 |

### 2.2 体积 / 内存 / 速度对照（Q4_K_M 量化）

| 模型 | GGUF 体积 | 建议内存（含系统和上下文） | CPU 生成速度（约） | 适合的电脑 |
|---|---|---|---|---|
| Qwen2.5-0.5B | ~0.4 GB | 4 GB | 30~60 字/秒 | 很老的电脑、应急 |
| **Qwen2.5-1.5B（自带）** | **~1.1 GB** | **8 GB** | **10~25 字/秒** | 几乎所有电脑 |
| Qwen2.5-3B | ~1.9 GB | 8~12 GB | 5~12 字/秒 | 主流笔记本 |
| Qwen3-4B | ~2.5 GB | 12 GB | 4~10 字/秒 | 主流笔记本 |
| Qwen2.5-7B / Qwen3-8B | ~4.4~4.7 GB | 16~24 GB | 2~5 字/秒 | 游戏本 / 台式机 |
| Qwen2.5-14B | ~9 GB | 32 GB | 1~2 字/秒 | 高配台式机 |

几点说明：

- **速度取决于 CPU 核心数、内存频率和模型大小**，上表是「4 线程、普通 DDR4 内存」的大致估计，你的机器可能更快或更慢。
- **内存是硬门槛**：内存不够时不是变慢，而是直接加载失败、系统卡死。买/换之前先看「任务管理器 → 性能 → 内存」。
- 当前 VV 版本**不用显卡**（`llama-server` 以 `-ngl 0` 启动），所以显卡显存不参与。如果你想自己改代码让它用显卡（把 `-ngl 0` 改成 `-ngl 99`），那显存 ≈ 模型体积 + 1~2 GB 上下文缓存。
- 分卷模型：有些大模型会被切成 `xxx-00001-of-00002.gguf` 这样的多个文件，**必须全部下载、按原文件名放在同一目录**，VV 只要指向第一个文件即可。

---

## 3. 下载模型

### 3.1 ModelScope（国内推荐，速度快）

先装命令行工具（在训练电脑或任意电脑上装都行，只下载不训练的话普通 Python 环境即可）：

```bash
pip install modelscope
```

下载 3B 模型（示例）：

```bash
modelscope download --model Qwen/Qwen2.5-3B-Instruct-GGUF --local_dir models-src
```

或者直接在浏览器打开模型主页 → 「模型文件」→ 找到 `qwen2.5-3b-instruct-q4_k_m.gguf` 点下载：

- 3B：https://modelscope.cn/models/Qwen/Qwen2.5-3B-Instruct-GGUF
- 7B：https://modelscope.cn/models/Qwen/Qwen2.5-7B-Instruct-GGUF
- 0.5B：https://modelscope.cn/models/Qwen/Qwen2.5-0.5B-Instruct-GGUF

**只要 Q4_K_M 这一个文件**（几十 MB 的 mmproj 文件不要，我们不做图片）。

> 网络慢的话，用「下载器」断点续传，或者晚上挂着下。一个 3B 的 Q4_K_M 约 1.9 GB，7B 约 4.4 GB。

### 3.2 hf-mirror（Hugging Face 国内镜像）

```bash
pip install huggingface_hub
set HF_ENDPOINT=https://hf-mirror.com
huggingface-cli download Qwen/Qwen2.5-3B-Instruct-GGUF qwen2.5-3b-instruct-q4_k_m.gguf --local-dir models-src
```

（Linux/macOS 用 `export HF_ENDPOINT=https://hf-mirror.com`。）

hf-mirror 也支持直接浏览器下载：把 `huggingface.co` 换成 `hf-mirror.com` 即可。

---

## 4. 替换步骤

### 第 1 步：关闭 VV

点界面里的「关闭 VV」，或双击 `stop.bat`。**不要在运行中换模型文件**。

### 第 2 步：把新模型放进 `models\`

```text
models/
  vv-qwen2.5-1.5b-instruct-q4_k_m.gguf     ← 旧模型，先留着
  qwen2.5-3b-instruct-q4_k_m.gguf          ← 新模型
```

**文件名要求：**

- 用英文字母、数字、短横线、下划线、点；
- 不要有中文、空格、括号（虽然大多能用，但省得遇到路径问题）；
- 保持 `.gguf` 后缀；
- 分卷文件必须全部在同一目录。

### 第 3 步：改 `config.json`

用记事本打开根目录的 `config.json`，把 `model` 字段改成新模型的**相对路径**：

```json
{
  "model": "models/qwen2.5-3b-instruct-q4_k_m.gguf",
  "lora": "",
  "threads": 4,
  "ctx_size": 4096
}
```

注意：

- **路径用 `/`，相对 `VV-Plus/` 根目录，不要写盘符**（换电脑后盘符会变）。
- **把 `lora` 清空**：旧 LoRA 是在 1.5B 上训的，换个基座模型就完全不兼容，加载会报错。换完模型想再微调，用新模型重新训练（见 `docs/TRAIN.md`）。
- `threads`：填你 CPU 的**物理核心数**（不是线程数），一般 4~8。太大反而慢。
- `ctx_size`：上下文长度，默认 4096。大模型别超过 8192，内存会吃紧。

### 第 4 步：启动并观察

双击 `start.bat`。第一次加载新模型会慢一些（从移动固态 / 硬盘读 2~4 GB，约 10~60 秒），之后正常。

打开 `runtime/logs/llama-server.log` 检查，出现 `model loaded`、没有 `error` 字样就是成功了。

### 第 5 步：验货

问几个问题试试：

- 「你好，介绍一下你自己」——看是否正常中文对话；
- 「用三句话解释什么是递归」——看回答质量和速度；
- 聊长一点，看会不会越答越乱（小模型上下文长了容易崩）。

如果启动失败或疯狂乱码，回滚（下一节）。

### 第 6 步：测一下速度（可选）

VV 自带 `llama-bench`，可以测模型在你机器上的真实速度：

```bat
cd runtime\llama
llama-bench.exe -m ..\..\models\qwen2.5-3b-instruct-q4_k_m.gguf -p 64 -n 64
```

输出里的 `t/s` 就是每秒 token 数（大概等于每秒字数）。

---

## 5. 回滚：换回原来的模型

1. 关闭 VV；
2. 把 `config.json` 的 `model` 改回原来的路径：

   ```json
   "model": "models/vv-qwen2.5-1.5b-instruct-q4_k_m.gguf"
   ```

3. 重启 VV。

旧模型文件没删就一定能回去。所以**换模型前不要急着删旧文件**，先确认新模型好用。

如果你把新模型命名成和旧模型一样的文件名直接覆盖了，那就只能重新下载旧模型——这也是为什么建议**新模型用新文件名、旧文件先留着**。

---

## 6. 常见问题

**Q：换了 7B 之后 VV 特别慢，正常吗？**
正常。CPU 上 7B Q4 大约 2~5 字/秒，说一段话要等十几秒。这就是 VV 默认用 1.5B 的原因。

**Q：启动报错 `unknown model architecture` / `failed to load model`？**
三种可能：① 文件下载不完整（对比一下大小）；② 文件不是 GGUF 或架构不被支持；③ 分卷文件没下全。看 `runtime/logs/llama-server.log` 里的具体错误。

**Q：能不能用 `.safetensors` 模型？**
不能直接放进去。要先转成 GGUF（用 llama.cpp 的 `convert_hf_to_gguf.py`，见 `train/convert_lora_to_gguf.md` 的路线 B）。

**Q：换模型后记忆还在吗？**
在。记忆在 `memory/`，和模型文件无关。换模型不影响记忆，但新模型的说话风格会变。

**Q：换模型后还能用之前的 LoRA 吗？**
不能。LoRA 绑定基础模型，换基座必须重新训练。

**Q：移动固态 / U 盘装得下吗？**
1.5B 约 1.1 GB，3B 约 1.9 GB，7B 约 4.4 GB。看你的盘容量，建议至少留 1 GB 余量（别忘 `outbox/` 里还有生成文件）。

**Q：能同时放好几个模型吗？**
可以。都放进 `models\`，改 `config.json` 的 `model` 字段切换，一次只加载一个。注意每个都要占硬盘空间。

**Q：有没有必要为了换模型去换台好电脑？**
如果只是聊天，1.5B 够用；如果你主要用它做正经工作，**换个 3B 或 7B 模型比微调 1.5B 划算得多**。但换模型不会让 VV 更"懂你"——那要靠记忆和微调。
