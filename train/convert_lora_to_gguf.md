# 把训练好的 LoRA 转成 GGUF，装回 U 盘

本文承接 `train/train_lora.py`：你在另一台带显卡的电脑上训练完，得到 `train/out/vv-lora/` 这个 LoRA adapter。现在要让它真正在 U 盘里的 VV 上生效。

有两条路线，选一条即可：

| 路线 | 得到什么 | 体积 | 回滚 | 适合 |
|---|---|---|---|---|
| **A. LoRA 转 GGUF**（推荐） | 一个小的 `vv-lora-q8_0.gguf` | 约 30~80 MB | 删掉/改名即可 | 想保留原模型、随时切换 |
| **B. 合并进主模型** | 一个新的完整 GGUF 模型 | 约 1.1 GB（Q4_K_M） | 换回旧模型文件 | 想少一个文件、彻底融合 |

两条路线都**不需要**把 `train/` 目录留在 U 盘上；训练产物拿走、`train/out/` 也可以清空。

---

## 路线 A：LoRA → GGUF（推荐）

### A1. 准备 llama.cpp 源码

需要 llama.cpp 源码里的 `convert_lora_to_gguf.py`（不是 exe，是一个 Python 脚本）。任意较新版本都支持：

```bash
git clone https://github.com/ggml-org/llama.cpp
cd llama.cpp
```

没有 git 也可以去 GitHub 页面下载 ZIP 解压。国内网络慢的话，用镜像：

```bash
git clone https://gitclone.com/github.com/ggml-org/llama.cpp
```

安装转换脚本需要的 Python 依赖（在 llama.cpp 目录里）：

```bash
pip install -r requirements/requirements-convert_hf_to_gguf.txt
```

如果这个文件不存在，就手动装：

```bash
pip install gguf numpy torch
```

### A2. 把 adapter 拷过去

把 U 盘里的 `train/out/vv-lora/` 整个文件夹复制到 llama.cpp 源码目录下，改名为 `adapters/vv-lora`（放在哪里都行，下面命令按这个位置写）：

```text
llama.cpp/
  adapters/
    vv-lora/
      adapter_config.json
      adapter_model.safetensors
      tokenizer.json
      ...
```

> `adapter_config.json` 里记录了基础模型名 `Qwen/Qwen2.5-1.5B-Instruct`，转换脚本要靠它认模型结构，**不要改**。

### A3. 执行转换（转成 q8_0）

在 llama.cpp 源码目录里执行：

```bash
python convert_lora_to_gguf.py adapters/vv-lora ^
  --base-model-id Qwen/Qwen2.5-1.5B-Instruct ^
  --outtype q8_0 ^
  --outfile vv-lora-q8_0.gguf
```

- `--outtype q8_0`：LoRA 权重用 8bit 量化，体积小、精度足够，这是给 1.5B 模型做 persona/风格微调最划算的格式。
- `--base-model-id`：如果 `adapter_config.json` 里已经有 `base_model_name_or_path`，这个参数可以省略；报错提示缺基础模型信息时再加上。
- 老版本的脚本可能没有 `q8_0`，改用 `--outtype f16`（体积约翻倍，仍只有一百多 MB）。
- 注意：在 **Windows 的命令提示符**里换行符用 `^`；在 PowerShell / Git Bash 里用 `\` 或直接写成一行。

成功后会得到 `vv-lora-q8_0.gguf`。

### A4. 放回 U 盘

```text
VV-USB\
  models\
    vv-qwen2.5-1.5b-instruct-q4_k_m.gguf   ← 原模型（不动）
    vv-lora-q8_0.gguf                      ← 新加的 LoRA
```

把 `vv-lora-q8_0.gguf` 复制进 U 盘的 `models\` 目录。

### A5. 在 config.json 里登记

用记事本打开 U 盘根目录的 `config.json`，把 `lora` 字段从空字符串改掉：

```json
{
  "model": "models/vv-qwen2.5-1.5b-instruct-q4_k_m.gguf",
  "lora": "models/vv-lora-q8_0.gguf"
}
```

- 路径必须是**相对 `VV-USB/` 根目录**的路径，且用 `/`，不要写盘符（换电脑后盘符会变）。
- `config.json` 里本来就有 `"lora": ""` 这一行（空字符串 = 不加载 LoRA），把路径填进去即可；VV 的后端启动时会把该路径作为 `llama-server` 的 `--lora` 参数加载。
- 当前版本固定以 1.0 的强度加载 LoRA，没有单独的强度开关。如果觉得人格变化太夸张，就在训练时把 `--lora-alpha` 调小（比如 16）重新训练，而不是去改配置。
- 改完保存 → 双击 `start.bat` 重新启动 VV。启动日志 `runtime/logs/llama-server.log` 里出现加载 LoRA 的记录，就说明成功了。

> 不走界面时也可以手动验证（在 `VV-USB` 根目录执行）：
>
> ```bat
> runtime\llama\llama-server.exe -m models\vv-qwen2.5-1.5b-instruct-q4_k_m.gguf --lora models\vv-lora-q8_0.gguf -c 4096
> ```
>
> 然后浏览器打开它打印的地址，问一个只有你的数据里才有的话题，看看 VV 有没有变得更像你。

### A6. 不想要了怎么回滚

1. 把 `config.json` 里的 `"lora"` 那一行删掉（或改成 `""`）。
2. 重启 VV —— 立刻回到原版人格。
3. LoRA 文件可以留在 U 盘，也可以删掉，不影响主模型。

---

## 路线 B：把 LoRA 合并进主模型

如果你希望只留一个模型文件、不依赖 `--lora` 参数，就在训练电脑上先合并成完整模型，再转 GGUF。

### B1. 合并（HF 格式）

在训练电脑上（`train/out/vv-lora` 所在目录的上一级）新建一个 `merge_lora.py`：

```python
# merge_lora.py —— 把 LoRA 合并进基础模型，输出一个完整的 HF 模型
import sys
import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer

base = "Qwen/Qwen2.5-1.5B-Instruct"   # 训练时用的 base model，本地目录也可以
adapter = "train/out/vv-lora"
out = "train/out/vv-merged"

print("loading base model ...")
model = AutoModelForCausalLM.from_pretrained(base, torch_dtype=torch.float16, device_map="cpu")
print("applying adapter ...")
model = PeftModel.from_pretrained(model, adapter)
model = model.merge_and_unload()
model.save_pretrained(out, safe_serialization=True)
AutoTokenizer.from_pretrained(adapter).save_pretrained(out)
print("merged model saved to", out)
```

执行：

```bash
python merge_lora.py
```

> 合并后是 fp16 完整模型，约 3.1 GB，硬盘留出 6~8 GB 余量。显存不够也没关系，这段脚本用 CPU 合并，慢一点而已。

### B2. 转成 GGUF

仍然是 llama.cpp，用 `convert_hf_to_gguf.py`：

```bash
python convert_hf_to_gguf.py train/out/vv-merged --outtype q8_0 --outfile vv-merged-f16.gguf
```

然后量化到 Q4_K_M（llama.cpp 编译出 `llama-quantize` 后执行）：

```bash
llama-quantize vv-merged-f16.gguf vv-qwen2.5-1.5b-instruct-q4_k_m.gguf Q4_K_M
```

（Windows 上就是 `llama-quantize.exe`，在 llama.cpp 的 build 目录里找。）

### B3. 替换 U 盘里的模型

1. 先备份旧模型：把 `models/vv-qwen2.5-1.5b-instruct-q4_k_m.gguf` 改名为 `vv-qwen2.5-1.5b-instruct-q4_k_m.gguf.bak`（**先备份，再替换**）。
2. 把新量化的 `.gguf` 放进 `models\`，文件名保持一致（`vv-qwen2.5-1.5b-instruct-q4_k_m.gguf`），这样 `config.json` 不用改。
3. 双击 `start.bat` 试聊。满意后再删 `.bak`；不满意就把 `.bak` 改回来。

> 注意：路线 B 训练次数多了会「越练越偏」，且不可叠加回滚（每次都是新模型）。**建议先走路线 A**，满意再考虑合并。

---

## 附：基础模型从 ModelScope 下载

`train/train_lora.py --base-model` 可以直接给模型名让它自动下载；国内访问 Hugging Face 慢，用 ModelScope 更稳（模型主页：https://modelscope.cn/models/Qwen/Qwen2.5-1.5B-Instruct ）。

**方式一：modelscope 命令行（推荐）**

```bash
pip install modelscope
modelscope download --model Qwen/Qwen2.5-1.5B-Instruct --local_dir Qwen2.5-1.5B-Instruct
```

**方式二：git clone（需要安装 git-lfs）**

```bash
git lfs install
git clone https://modelscope.cn/models/Qwen/Qwen2.5-1.5B-Instruct.git
```

下载完成后，给训练脚本指定本地目录：

```bash
python train/train_lora.py --base-model Qwen2.5-1.5B-Instruct --4bit
```

> 这是 **HF 格式**的原始模型（约 3.1 GB，safetensors），只给训练用，不要放进 U 盘的 `models\`；U 盘里的 `.gguf` 是给 llama.cpp 用的另一套格式。

**不要**用 `huggingface-cli download` 硬等，网络慢时很容易断；ModelScope 在国内通常几十 MB/s。

---

## 常见问题

- **转换报 `KeyError` / 找不到 base model**：`adapter_config.json` 里必须能读到 `Qwen/Qwen2.5-1.5B-Instruct`；用 `--base-model-id` 显式指定。
- **脚本报 `q8_0` 不支持**：升级 llama.cpp 到较新版本，或改用 `--outtype f16`。
- **放回 U 盘后 VV 没变化**：检查 `config.json` 里 `lora` 路径有没有拼错、有没有写盘符；看 `runtime/logs/llama-server.log` 有没有 LoRA 加载失败的信息。
- **启动变慢**：LoRA 文件很小，影响可以忽略；如果明显变慢，多半是模型文件本身的问题。
- **想同时保留多套人格**：把多个 LoRA 都放进 `models\`，改 `config.json` 的 `lora` 字段切换，一次只加载一个。
