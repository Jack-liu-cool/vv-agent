# 部署与迁移（DEPLOY）

VV-Agent 是**绿色便携软件**：没有安装包、不写注册表、不建服务、不改系统设置。整个文件夹拷到哪里，就在哪里运行。

v3.1 起默认以**原生桌面窗口**打开（Electron），不再依赖浏览器；`start-browser.bat` 是备用网页模式，数据完全共用。

> 下文出现的 `C:\Users\你的用户名\Desktop\VV-Agent` 和 `E:\VV-Agent` 只是**示例路径**，用来演示「桌面」和「U 盘」。你实际用 `C:\Users\你的用户名\Desktop\VV-Agent`、`F:\VV-Agent` 或任意位置都可以，换成你自己的真实路径即可。

---

## 1. 部署前先看：放哪里、不放哪里

### 1.1 推荐位置

| 位置 | 示例 | 适合 |
|---|---|---|
| **桌面** | `C:\Users\你的用户名\Desktop\VV-Agent` | 固定在一台电脑上常用，双击方便 |
| **D 盘 / 其他数据盘** | `D:\VV-Agent` | 长期使用，不占系统盘 |
| **U 盘 / 移动固态** | `E:\VV-Agent` | 随身携带、换电脑用；移动固态速度更好 |

### 1.2 不要放的位置

| 位置 | 原因 |
|---|---|
| **「文档」Documents / 「图片」Pictures** | Windows「受控文件夹访问」会拦截程序写 `memory/`、`runtime/electron-data/`、`agent-workspace/`，导致启动失败或无法保存 |
| **Program Files / Program Files (x86)** | 需要管理员权限才能写入 |
| **OneDrive / 网盘同步目录** | 同步冲突、文件被锁定，记忆 / 审计可能被上传到云盘 |
| **C 盘根目录 / 系统目录** | 权限问题，不好管理 |
| **路径特别长 / 含特殊符号** | 个别工具对路径敏感，尽量英文 + 短横线 |

### 1.3 空间与格式

- 预留 **2 GB 以上**空间（模型约 1.1 GB + Electron / Node / Python 运行时 + 文档库 + 进化备份 + 生成文件）；
- U 盘推荐 **exFAT**；FAT32 有单文件 4 GB 限制，以后换大模型可能放不下；NTFS 也能用但日志写得多；
- 不需要管理员权限，普通用户即可运行。

---

## 2. 桌面部署（示例）

### 第 1 步：复制整个文件夹

把**完整的 `VV-Agent` 文件夹**复制到桌面，例如：

```text
C:\Users\你的用户名\Desktop\VV-Agent\
```

必须包含这些内容（缺一不可）：

```text
VV-Agent/
  启动 VV-Agent.bat      ← 双击打开原生窗口
  start-browser.bat      ← 备用网页模式
  start.bat / stop.bat
  app/                    ← 后端与界面（含 doc_extract.py / vendor 文档解析组件）
  app-electron/           ← 原生窗口外壳（main.js / package.json）
  runtime/
    electron/             ← 内置 Electron（electron.exe）
    electron-data/        ← 原生窗口便携数据（首次启动生成）
    python/  node/  llama/
  models/                 ← 模型文件（.gguf）
  memory/documents/       ← 上传文档的解析文本（首次上传后生成）
  memory/evolution.jsonl  ← 自我进化历史
  evolution/              ← 进化沙箱 + backups/<job_id>/ 备份（首次进化后生成）
  agent-workspace/  memory/  skills/  outbox/  tools/  train/
  docs/                   ← 文档（含 EVOLUTION.md；EVOLUTION-LOG.md 首次进化后生成）
```

> `tools/` 里除 PPTX / SVG 生成器外，还有 `ocr_image.ps1`（图片离线 OCR）与 `photoshop_auto.ps1`（Photoshop 2020 COM 组图）；不装 Photoshop 也能正常用 VV，只影响手动 PS 脚本。

> 不要只拷启动文件，也不要从压缩包里「只拖出来一部分」。

### 第 2 步：双击 `启动 VV-Agent.bat`

- Windows 默认隐藏扩展名，它就是一个 `.bat` 启动文件；如果包里没有这个文件，双击 `start.bat` 也会优先进原生窗口；
- SmartScreen 弹「已保护你的电脑」：点「更多信息」→「仍要运行」；
- 杀毒软件拦截：把整个 `VV-Agent` 文件夹加入信任（见第 6 节）。

### 第 3 步：等原生窗口

启动器会拉起包内 Electron；主进程再启动内嵌 Python 服务并等模型加载：

- 普通硬盘：首次 **10~60 秒**；
- 普通 U 盘：可能更久；
- 移动固态：通常更快；
- 最多等 **120 秒**，超时会弹「VV-Agent 启动失败」并提示日志目录。

窗口出现后标题是 `VV-Agent`，**没有浏览器地址栏**。

### 第 4 步：开始用

看到聊天界面即成功。顶部有「大脑」「联网」「工作台」「Agent」「找文件」「偏好」等入口。

关闭：直接关窗口（会结束服务和模型进程），或 `stop.bat` 兜底。

### 备用：网页模式

如果原生窗口打不开，双击 `start-browser.bat`：

- 用包内 Python 启动同一套服务；
- 浏览器打开本机界面；
- 数据完全共用，只是外观变成网页标签页；
- 关闭时注意：关浏览器标签不等于退出，还要关命令行窗口或用 `stop.bat`。

---

## 3. U 盘 / 移动固态部署（示例）

### 第 1 步：格式化（可选）

新 U 盘建议格式化为 **exFAT**。

### 第 2 步：复制整个文件夹

把 `VV-Agent` 整个文件夹复制到 U 盘根目录，例如：

```text
E:\VV-Agent\
```

### 第 3 步：安全弹出再使用

复制完成后「安全删除硬件」弹出 U 盘，再插到目标电脑。不要在复制未完成时拔盘。

### 第 4 步：在目标电脑启动

双击 `启动 VV-Agent.bat`（盘符可能不同）。首次同样要等模型加载。

注意事项：

- U 盘读取慢会拖慢启动和模型加载，移动固态体验更好；
- 运行中不要拔 U 盘，先关闭窗口；
- 换电脑后盘符变化**不用改配置**，所有路径相对包根；
- Electron 的缓存 / localStorage 在包内 `runtime/electron-data/`，不写 `%APPDATA%`，换机跟着走。

---

## 4. 首次启动会发生什么

1. `启动 VV-Agent.bat` → `start.bat`（检测 Electron 运行时；缺失则回退网页模式）→ 包内 `runtime/electron/electron.exe` 启动 `app-electron/main.js`；
2. 主进程用 `runtime/python/python.exe app/server.py` 拉起内嵌服务（隐藏窗口，cwd=包根）；
3. 服务启动 llama-server，加载 `models/` 里的 `.gguf`；
4. 主进程轮询 `runtime/url.txt` / `runtime/token.txt`，带 `X-VV-Token` 请求 `/api/status`，确认就绪；
5. 创建 1280×820 原生窗口（最小 960×640），加载 `127.0.0.1` 界面；
6. Agent 的文件索引线程开始后台扫描搜索根（首次可能几分钟）；
7. 本版出厂默认**云端大脑（DeepSeek 已配置）**；想离线，打开窗口后点顶部「大脑」→「本地模型（离线）」；PDF / DOCX / 图片解析组件随包附带，首次上传时自动使用。

日志：

- `runtime/logs/electron-main.log`：原生外壳启动 / 握手 / 开窗 / 关窗 / 拦截导航；
- `runtime/logs/vv.log`：内嵌服务；
- `runtime/logs/llama-server.log`：模型进程。

如果窗口没出现，先看 `electron-main.log`。

---

## 5. 关闭、重启与数据位置

### 5.1 正常关闭

1. 关闭 `VV-Agent` 窗口（推荐：会结束 Python 服务 + llama-server 整棵进程树）；
2. 或双击 `stop.bat` 兜底（按路径匹配结束 electron / python / llama-server）。

### 5.2 关不掉怎么办

- 任务管理器结束 `electron.exe` / `python.exe` / `llama-server.exe`（注意不要结束系统里其他同名程序）；
- 再双击 `stop.bat`；
- 最后才考虑重启电脑。

### 5.3 数据都在哪

| 内容 | 位置 | 说明 |
|---|---|---|
| 原生窗口数据 | `runtime/electron-data/` | 缓存 / localStorage / GPU 缓存，便携 |
| 记忆 / 事实 / 反思 | `memory/` | 纯文本，可备份、可删 |
| 上传文档的解析文本 | `memory/documents/` | 只存文本 + 元数据，原始文件不保存；删除即清文档库 |
| 自我进化历史 | `memory/evolution.jsonl` / `docs/EVOLUTION-LOG.md` | 需求、状态、改动文件、时间 |
| 进化沙箱与备份 | `evolution/sandbox/`、`evolution/backups/<job_id>/` | 失败/调试副本与回滚备份；会占空间 |
| Agent 审计 | `memory/agent-audit.jsonl` | 每次工具调用留痕 |
| Agent 笔记 | `memory/learned/` | 联网整理保存的资料 |
| 文件索引 | `memory/file-index.db` | 只存元数据，可删（会重建） |
| Agent 生成文件 | `agent-workspace/` | 代码、网页、数据 |
| 工作台生成物 | `outbox/` | PPT / 图片 / 视频脚本 |
| 技能 | `skills/` | 每个技能一个目录 |
| 偏好 | `preferences.json` | 主题、大脑、Agent、联网、云端设置 |
| 云端 Key | `secrets.json` | 明文，注意保密 |
| 本次令牌 / 地址 | `runtime/token.txt` / `runtime/url.txt` | 临时握手文件，每次运行重写 |
| 日志 | `runtime/logs/` | electron-main.log / vv.log / llama-server.log |
| 模型 | `models/*.gguf` | 可替换 |

---

## 6. 受控文件夹访问与杀毒软件（两个大坑）

### 6.1 Windows「受控文件夹访问 / 勒索软件防护」

**症状：**

- 双击后弹「VV-Agent 启动失败」，日志里提示无法写入程序目录 / 记忆文件；
- 或窗口能开但保存偏好、记忆、Agent 文件失败；
- 常见报错：`[VV] 无法写入程序目录（常见原因：Windows「受控文件夹访问」拦截…）`。

**原因：**

Windows Defender 的「受控文件夹访问」默认保护「文档」「图片」「视频」「桌面」等目录，只允许受信任程序写入。VV-Agent 是绿色程序，会被当成「未知程序」拦截，导致写不了 `memory/`、`memory/documents/`、`runtime/electron-data/`、`agent-workspace/`。

**处理：**

1. 把整个 `VV-Agent` 文件夹移到**桌面、D 盘、U 盘、移动固态**等位置（推荐，最简单）；
2. 或打开「Windows 安全中心 → 病毒和威胁防护 → 管理勒索软件防护 → 受控文件夹访问 → 允许应用通过」；
3. 或临时关闭受控文件夹访问（不推荐长期关闭）；
4. 确认有写权限后重新启动。

> 桌面有时也在受控范围内（取决于系统设置）。如果桌面也报错，换到 D 盘或 U 盘最稳。

### 6.2 杀毒软件 / SmartScreen 误报

VV-Agent 内置的 `electron.exe`、`python.exe`、`node.exe`、`llama-server.exe`、启动脚本都没有数字签名，容易被误报：

- **SmartScreen**：点「更多信息」→「仍要运行」；
- **杀毒软件**：把整个 `VV-Agent` 文件夹加入信任区 / 排除项；不要为了运行直接关闭所有防护；
- 介意的话，可以把程序上传 [virustotal.com](https://www.virustotal.com) 自查；
- 如果文件被杀软隔离，恢复后重新加入排除，否则 `runtime/` 会缺文件导致启动失败。

### 6.3 端口被占用

不用管：VV 会自动换空闲端口，`runtime/url.txt` 会写入新地址，原生窗口会加载新地址。浏览器模式则看窗口里打印的地址。

---

## 7. 迁移到新电脑 / 新硬盘

### 7.1 步骤

1. **先关闭 VV-Agent 窗口**（避免复制到一半的文件）；
2. 把整个 `VV-Agent` 文件夹复制到新电脑 / 新硬盘；
3. 双击 `启动 VV-Agent.bat`；
4. 所有数据（记忆、技能、偏好、Agent 生成物、审计、密钥、Electron 数据、**上传文档的解析文本**）都在包内，直接跟着走；
5. 盘符变了不用改配置——所有路径相对包根推导。

### 7.2 迁移后检查

- 聊天记忆是否还在（`memory/` 拷全了吗）；
- 偏好 / 大脑设置是否还在（`preferences.json`）；
- 云端模型是否显示「已配置」（`secrets.json` 拷了吗）；
- Electron 窗口能否打开（`runtime/electron/`、`app-electron/` 是否完整）；
- Agent 文件索引是否需要重新扫描（搜索根变化时等后台重建）；
- `agent-workspace/` 里的项目是否完整；
- 上传过的文档是否还在（`memory/documents/` 拷全了吗）；
- 进化历史与备份是否还在（`memory/evolution.jsonl`、`evolution/`）；如果不打算迁移进化备份，可单独排除。

### 7.3 只想要部分数据

| 想带走 | 拷什么 |
|---|---|
| 记忆 | `memory/` |
| 上传文档解析文本 | `memory/documents/` |
| 自我进化历史 | `memory/evolution.jsonl`、`docs/EVOLUTION-LOG.md` |
| 进化备份 / 沙箱 | `evolution/`（可选，可能较大） |
| 技能 | `skills/` |
| 偏好 | `preferences.json` |
| 云端密钥 | `secrets.json`（注意安全） |
| Agent 代码 | `agent-workspace/` |
| 工作台成品 | `outbox/` |
| 原生窗口数据 | `runtime/electron-data/`（可选，只是缓存 / localStorage） |

可以只拷需要的部分到新包的同名位置。

---

## 8. 彻底卸载

VV-Agent 没有安装程序，卸载很简单：

1. 关闭 VV-Agent 窗口；
2. （建议）到服务商后台**作废云端 API Key**；
3. 删除整个 `VV-Agent` 文件夹；
4. 浏览器里可以删除 `127.0.0.1:端口` 的书签 / 历史（如果用过网页模式，可选）；
5. 没有注册表项、没有系统服务、没有计划任务、没有开机自启需要清理。

> 原生窗口的 Electron 数据在包内 `runtime/electron-data/`，删除文件夹即清掉；正常不写 `%APPDATA%`（除非包内目录不可写，Electron 退回默认目录，可看 `electron-main.log`）。
> 删之前确认 `agent-workspace/`、`memory/`、`outbox/`、`evolution/` 里没有想保留的东西；删除后不可恢复。
> 启用过云端大脑的，记得作废 Key——只删本地文件不会让服务商那边的 Key 失效。

---

## 9. 常见问题

**Q：双击 `启动 VV-Agent.bat` 没窗口 / 一闪而过？**
看有没有弹「VV-Agent 启动失败」错误框；再看 `runtime/logs/electron-main.log`。常见原因：文件夹没拷全（缺 `runtime/electron/` 或 `app-electron/`）、模型缺失、杀软隔离、受控文件夹、U 盘太慢超过 120 秒。可先用 `start-browser.bat` 验证服务本身。

**Q：窗口打不开，但网页模式能用？**
说明服务 / 模型正常，问题在 Electron 外壳。检查 `runtime/electron/electron.exe`、`app-electron/main.js` 是否存在、是否被杀软隔离；看 `electron-main.log`。也可以继续用网页模式。

**Q：原生窗口和网页模式有什么区别？**
原生窗口没有地址栏 / 标签页 / 插件，关窗即退出；网页模式用默认浏览器，数据完全共用。

**Q：页面提示「未授权：请求来源或令牌无效」？**
用窗口里的最新地址刷新；重启后令牌会变，旧页面需要刷新；VV 只接受本机页面 + 本次令牌。

**Q：能不能放在「文档」「图片」里？**
不建议。受控文件夹访问会拦截写入。放桌面 / D 盘 / U 盘。

**Q：U 盘用什么格式？**
推荐 exFAT；FAT32 有 4 GB 单文件限制；NTFS 可用但日志写得多。

**Q：换电脑后盘符变了要改配置吗？**
不用，所有路径相对包根。但 `preferences.json` 里 Agent 的 `search_roots` 如果写死了盘符（如 `D:\`、`E:\`），换盘符后要相应调整，或删掉不存在的根。

**Q：本版默认是云端还是本地？**
本版出厂默认**云端大脑（已配置 DeepSeek）**，聊天会联网；想离线 / 处理敏感文件，点顶部「大脑」→「本地模型（离线）」。文档解析本身始终在本机完成，只有用云端大脑分析时文档片段才会发服务商。

**Q：上传 PDF / Word / 图片失败？**
单文件上限 20MB；支持 PDF / TXT / MD / CSV / DOCX / PNG / JPG / BMP。PDF 扫描件没有文本，需要截图后按图片 OCR；组件缺失（`app/vendor/pypdf`、`app/vendor/docx`、`tools/ocr_image.ps1`）请重新解压完整包。详见 [DOCUMENTS.md](DOCUMENTS.md)。

**Q：图片 OCR 不准 / 没结果？**
需要 Windows OCR 语言包；图片模糊、旋转、手写、复杂表格都会影响准确率，建议换清晰图片并人工复核。

**Q：Photoshop 脚本能用吗？**
`tools/photoshop_auto.ps1` 需要本机安装 Photoshop 2020 且 COM 自动化未被拦截；启动慢、可能被安全策略挡。失败时会生成 `.jsx`，可在 Photoshop → 文件 → 脚本 → 浏览里手动运行。没装 PS 就用不了，不影响 VV 其他功能。

**Q：VV 能帮我剪映 / 生成视频吗？**
不能。本机没装剪映，VV-Agent 不能操控剪映 / PR / GUI；工作台只写脚本和分镜。成片可走 DSH 侧 DrawAI（可导出剪映工程）、必剪 / Premiere（如已安装）或外部素材工具。

**Q：自我进化改完代码怎么生效 / 怎么回滚？**
Electron 下点「重启生效」会自动恢复窗口；浏览器模式需要手动重开页面 / 服务。回滚在进化面板「查看历史」里选记录，从 `evolution/backups/<job_id>/` 恢复，再重启。详见 [EVOLUTION.md](EVOLUTION.md)。

**Q：进化备份会占多大空间？**
每次应用前备份改动文件到 `evolution/backups/<job_id>/`，大小取决于改动；长期使用可定期清理旧备份（清理后无法回滚对应版本），重要数据请另外做外部备份。

**Q：完全断网时点「云端模型」会怎样？**
云端聊天会报「云端模型调用失败：…；可在「偏好」里改回本地模型」；**不会自动回退本地**；到顶部「大脑」切回「本地模型」即可离线使用。注意：顶部「联网」开关只控制 Agent 联网工具，不影响云端大脑（云端需要能访问服务商）。

**Q：能同时开两个 VV-Agent 吗？**
不能。第二次启动会唤醒已有窗口并退出（单实例锁），不会起第二份服务。

**Q：能装在手机 / Mac / 平板上吗？**
不能，面向 Windows x64。

**Q：卸载后还有残留吗？**
除了你主动放到别处的文件，删除整个文件夹即可；无注册表 / 系统目录写入。云端 Key 记得作废。

**Q：首次启动很慢正常吗？**
正常。模型 1.1 GB，从 U 盘读更慢；移动固态和本地硬盘快很多。超过 120 秒原生窗口会报超时，可换更快硬盘或用网页模式。

**Q：Agent 的文件索引在建，能先用吗？**
能。聊天、工作台、原生窗口不受影响；「找文件」和 Agent 的文件搜索要等索引增长后才准。

---

## 10. 部署检查清单

- [ ] 整个 `VV-Agent` 文件夹完整（不是只拷部分）；
- [ ] 放在桌面 / D 盘 / U 盘，不在文档 / 图片 / Program Files；
- [ ] `runtime/electron/electron.exe`、`app-electron/main.js` 存在；
- [ ] `runtime/python/python.exe`、`runtime/node/node.exe`、`runtime/llama/llama-server.exe` 都在；
- [ ] `models/` 里有 `.gguf` 模型；
- [ ] 双击 `启动 VV-Agent.bat` 能出现原生窗口（无地址栏）；
- [ ] SmartScreen / 杀软已放行；
- [ ] 能正常聊天、能问「我桌面上有什么」；
- [ ] 能上传 PDF / DOCX / 图片并让 VV 总结（首次会用到 `app/vendor` / `tools/ocr_image.ps1`）；
- [ ] 顶部大脑默认云端（DeepSeek 已配置）；需要离线时能切到本地；
- [ ] 进化面板能打开；第一次进化前已做外部备份；
- [ ] 关窗后服务 / 模型进程结束（任务管理器确认）；
- [ ] 需要联网 / 云端时再配置，用完可关 / 切回本地；
- [ ] 迁移前关闭窗口，整包拷贝。

---

## 11. 相关文档

- [NATIVE.md](NATIVE.md) —— 原生窗口架构与日志
- [DOCUMENTS.md](DOCUMENTS.md) —— 文档 / 论文 / 图片 OCR 上传与限制
- [EVOLUTION.md](EVOLUTION.md) —— 自我进化、备份回滚、重启
- [AGENT.md](AGENT.md) —— Agent 用法、大脑选择与示例
- [SECURITY.md](SECURITY.md) —— 安全机制、验证方法、一键收手
- [CODING.md](CODING.md) —— 生成代码与运行
- [README.md](../README.md) —— 总览与能力边界
