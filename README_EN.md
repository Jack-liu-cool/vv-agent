# VV-Agent

> Trying to put VV from *The Genius Club* on a USB drive.
>
> A student's personal project — not a product. Feedback and issues are welcome.

[简体中文](README.md) · English

---

## What is this?

I am a student. While reading *The Genius Club*, I met **VV** — a super AI that could live on a USB drive and be used anytime. I thought it was amazing and wanted to build something similar.

But I was not sure whether current AI capability was suitable, so I roughly asked **DeepSeek** to make one. My time, skills, budget and hardware are limited, so this is only an approximate version; but it was fun, so I published it and I don't know whether it is useful to anyone.

To be honest: it is not a very formal AI — it is basically a wrapper/shell around models from the previous two years, aimed at running on more ordinary PCs.

After searching, I found many people already had the idea of putting AI on a USB drive/portable SSD, and there are existing open-source products. I learned this too late — only after finishing; this version took about one and a half days.

I feel that using public AI compute versus self-hosting are two different directions. I hope a future truly personal AI can exist — belonging to one person, running on ordinary hardware, and having the kinds of capabilities seen in films and novels.

> Not affiliated with *The Genius Club* or its author. Personal learning/hobby project.

![Main window](screenshots/main-ui.png)

## Features

- **Three brain modes**: local / cloud / online, switch at any time
- **Local model**: Qwen3-4B-Instruct-2507 Q4_K_M; CPU or NVIDIA GPU (CUDA)
- **Cloud model**: OpenAI-compatible APIs, DeepSeek tested; API key encrypted with Windows DPAPI
- **Online mode**: weather (Open-Meteo) + Bing search snippets with sources
- **Task tree + per-task permissions**: Workspace / Full / Cloud-only; no separate "authorize folder" step
- **Files & office**: PDF, Word, Excel, PPT, image OCR, RAW; Ctrl+V paste; attachments stay with messages and history
- **Data tasks**: Excel stats, qPCR export cleanup, random exam picking, PPT from a desktop folder
- **Correction memory**: tell it what was wrong; it redoes the action and remembers corrections
- **Self-evolution**: cloud-generated patches → sandbox checks → backup → rollback; protected-change blacklist
- **Privacy**: binds 127.0.0.1 only; random token + Host validation; "personal" and "clean initial" builds

## Three brain modes

![Three brain modes](screenshots/three-modes.png)

| Mode | Best for | Network / key | Notes |
|---|---|---|---|
| Local (offline) | Privacy, offline, simple Q&A | Not required | Qwen3-4B; ~36–38 tok/s on GPU, ~7 tok/s on CPU |
| Cloud (online) | Complex reasoning, long docs, polished output | API key + network | Smarter; billed by provider; key DPAPI-encrypted |
| Online mode | Weather, live search, simple Q&A | Top "联网" switch | Local model + web tools; answers include sources |

Switch via the "本地 / 云端 / 联网" button at the top center; no restart needed.

## Connecting a cloud API (DeepSeek example)

![Cloud API settings](screenshots/prefs-cloud-api.png)

1. Create a DeepSeek API key (starts with `sk-`).
2. Open **Preferences → Agent · Cloud model** in VV.
3. Fill in:
   - Base URL: `https://api.deepseek.com`
   - Model: `deepseek-chat`
   - API Key: your key (write-only)
4. Click "保存云端设置". The cloud item becomes "已配置，可切换".
5. Open the brain menu → choose "云端模型" → send a test message.

> Other OpenAI-compatible providers (OpenAI, SiliconFlow, OpenRouter, etc.) work too; use their base URL and model name.

**Security**: the key is stored locally in `secrets.json`, encrypted with Windows DPAPI since v3.7.0. Moving to another PC/Windows user requires re-entering the key. Never share the personal build (contains memory and secrets); use the clean initial build for distribution.

Full illustrated manuals:
- 中文: `manuals/VV-Agent-v3.7.0-使用说明书-中文.docx`
- English: `manuals/VV-Agent-v3.7.0-User-Manual-EN.docx`

## Quick start

### Option A: use the full portable build (recommended for users)

The full build is about 5 GB (Python/Node/llama.cpp/model). Because of GitHub repository and release asset size limits, **this source repository does not include runtime, models, or app/vendor**.

Get the full build by:
1. copying the `VV-Agent-初始版` folder from the publisher's USB drive/portable SSD (clean, no personal data); or
2. downloading the four parts `VV-Agent-v3.7.0-Portable.zip.001~004` plus `join-parts.bat` from Releases, joining them, then extracting.

First start takes about 4–20 seconds. Without an NVIDIA GPU, CPU works; see below.

### Option B: run from source (developers)

Requires Windows 10/11, Python 3.11, Node.js, llama.cpp, GGUF models, and `app/vendor/` (third-party libraries). Copy `runtime/`, `models/` and `app/vendor/` from the full portable build, then run `runtime\python\python.exe app\server.py`.

### GPU / CPU

- `gpu_layers=99` by default (CUDA);
- Without an NVIDIA GPU or if VRAM is tight: set `gpu_layers` to `0` and restart to use CPU;
- Qwen3-4B Q4_K_M is about 2.33 GB; on a GTX 1650 4GB, VRAM use is about 3.1 GB.

## Repository layout

```
app/            Python backend + UI + API modules
  api_files.py   file/document HTTP API
  api_memory.py  memory/history API
  api_evolve.py  evolution API
  cloud_client.py cloud model proxy
tools/          helper scripts
train/          dataset export and LoRA training scripts (optional)
docs/           development/security/memory/evolution docs
manuals/        Chinese and English Word manuals
screenshots/    README screenshots
config.example.json
```

## Known limitations

- A **student's personal project**; stability, compatibility and performance are limited.
- The local model is a 4B model; complex reasoning is weaker than cloud. Use cloud for long/hard tasks.
- Windows only (current build).
- OCR on tables can contain errors; upload Excel for exact numbers.
- Cloud APIs require your own paid key; this project provides none.
- Self-evolution modifies code; **back up first** and try it in the development copy.
- The full build is ~5 GB and does not fit in a normal GitHub repository.

## Privacy and security

- Server binds `127.0.0.1` only; API requests require a random token and Host validation.
- API key is encrypted with Windows DPAPI; `secrets.json` is not plaintext.
- The initial build contains no memory, chats, keys or file index; suitable for public download.
- The personal build contains your chats/memory; **do not publish it**.
- Full permission allows reading/writing the whole PC; use only in trusted tasks.
- Cloud mode sends chat/document content to your configured provider; use local mode for sensitive content.

## Tests

28 standard-library `unittest` tests (task permissions/path traversal, corrections, document extraction, evolution blacklist, DPAPI, cloud config, server symbol dependencies):

```bat
VV-Agent-开发版\runtime\python\python.exe -m unittest discover -s tests -v
```

## Credits

- Inspired by VV in *The Genius Club*;
- Thanks to DeepSeek for coding help;
- Thanks to Qwen3-4B-Instruct-2507 (Apache-2.0), llama.cpp (MIT), Python, Electron and other open-source projects;
- Thanks to everyone who tries it and files an issue.

## License

- Code: MIT License (see `LICENSE`)
- Documentation/manuals: CC BY 4.0 suggested
- Third-party components: see `THIRD_PARTY_NOTICES.md`

## Feedback

Please open a GitHub Issue with: symptoms, reproduction steps, screenshots, Windows version, whether an NVIDIA GPU is used, and which mode (local/cloud/online). Time is limited, but I will try to reply.
