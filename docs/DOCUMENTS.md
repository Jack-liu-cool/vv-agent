# 文档 / 论文 / 图片 OCR（DOCUMENTS）

VV-Agent v3.2 起，聊天输入框旁多了**附件（回形针）按钮**：可以把 **PDF / Word / 文本 / CSV / 图片** 传进来，VV 先在本机解析成文本，再基于它总结、分析、问答。

**上传不是「传到网上」**：解析在本机完成，原始文件不落盘，只把提取出的文本存进 `memory/documents/`。只有当你使用**云端大脑**提问时，文档文本片段才会随提示词发给服务商（见第 8 节）。

---

## 1. 支持哪些文件

| 扩展名 | 类型 | 本机解析方式 | 说明 |
|---|---|---|---|
| `.txt` | 纯文本 | 标准库解码 | UTF-8 → GBK → GB18030 回退 |
| `.md` | Markdown | 标准库解码 | 按纯文本处理，不渲染样式 |
| `.csv` | 表格文本 | 标准库解码 | 按文本读取；不解析成电子表格 |
| `.pdf` | PDF | 随包 `pypdf`（`app/vendor/pypdf`） | 只提取**文本层**；扫描件没有文本层，需截图后按图片 OCR |
| `.docx` | Word | 随包 `python-docx` + `lxml`（`app/vendor/`） | 提取段落和表格文字；不处理图片、公式对象、页眉页脚 |
| `.png` / `.jpg` / `.jpeg` / `.bmp` | 图片 | Windows 离线 OCR（`tools/ocr_image.ps1`，Windows.Media.Ocr） | 不联网；需要 Windows 装有对应 OCR 语言包 |

不支持的类型（如 `.xlsx`、`.pptx`、`.doc`、`.gif`、`.webp`、可执行文件）会直接提示不支持。需要的话先用对应软件另存为 PDF / DOCX / 文本，或截图成 PNG。

---

## 2. 上传流程（以界面实际文案为准）

1. 在聊天输入框右侧，点**附件（回形针）按钮**；
   - 悬停提示：**「上传文档或图片（PDF / TXT / MD / CSV / DOCX / PNG / JPG / BMP）」**
   - 无障碍标签：**「上传文档或图片」**
2. 选择文件后，界面会显示「正在解析：文件名」，解析期间按钮忙；
3. 成功后输入框上方出现**当前文档卡片**：
   - 图标为扩展名（如 PDF / DOCX / PNG）；
   - 名称显示「已载入：文件名」；
   - 摘要显示「N 字 · 类型 · 发送时自动引用」；
4. 直接发消息提问，消息会自动带上当前文档的 `doc_id`；
5. 回答后可以点「保存分析结果为 .md」，把这次回答存成 Markdown；
6. 点卡片上的 `×` 可以移除当前文档；之后的消息不再引用它。

> 一次只能绑定**一个**当前文档。要分析另一份，重新上传或到「文档」库里切换。

---

## 3. 文档库

点输入框下方的 **「文档」** 链接（带数量角标）打开文档库：

- 列出上传过的文档：文件名、字数、类型、时间；
- 点一条（或点「设为当前」）即设为当前文档；
- 点「删除」会删除该文档的文本与元数据；如果它是当前文档，会一并取消引用；
- 文档库只列元数据；上传后当前文档在聊天里可直接预览/引用，列表接口不返回全文。

存储位置：

```text
memory/documents/
  doc-20261210-193000-1a2b3c4d.json   ← 元数据：文件名、类型、字数、时间
  doc-20261210-193000-1a2b3c4d.txt    ← 提取出的纯文本
```

- 文件用随机 **doc_id** 命名，原始文件名只用于展示，避免路径穿越；
- **原始文件（二进制）不保存**，只保存提取后的文本；
- 图片 OCR 的临时图片在解析完成后删除；`memory/documents/` 里超过 1 天的 `_tmp_*` 残留会在启动时清理；
- 删除文档（界面或手动删 `memory/documents/`）不可恢复。

---

## 4. 怎么问

上传并设为当前文档后，像聊天一样提问：

- 「总结这份文档的三条核心结论」
- 「这篇论文的研究方法和局限分别是什么？」
- 「把第 2 节的步骤整理成清单」
- 「这份合同里有哪些付款节点？列成表格」
- 「用通俗的话解释这份报告第 3 页」
- 「对照文档内容，回答：作者为什么选择本地模型？」

VV 会把当前文档文本拼进系统提示词，要求模型「据此分析/总结/回答」。回答后可保存为 `.md` 留档。

---

## 5. 上下文限制（为什么长文档要分段）

模型上下文有限，文档不会整篇塞进去：

| 大脑 | 文档文本预算 | 说明 |
|---|---|---|
| **本地 1.5B** | 默认约 **2048 字** | 取 `ctx_size` 的一半（默认 `ctx_size=4096`，`max(1200, min(15000, ctx_size*0.5))`） |
| **云端** | 最多约 **15000 字** | 云端上下文更大，但仍会截断 |

- 每份上传文件解析出的文本最多保留 **200000 字符**，超出会截断并标记 `truncated`；
- 带文档提问时，聊天历史会收敛到最近 **4 条**，避免挤占文档预算；
- 文档超长时，建议**分章节提问**（「先总结第 1~2 节，再总结第 3 节」）或先让 VV 做分段摘要；
- 文档实际按先后顺序截取前 N 字，不是语义检索；超长文档的后半部分可能不在上下文中。

---

## 6. 图片 OCR（本机离线）

### 6.1 用聊天上传图片

支持 `.png` / `.jpg` / `.jpeg` / `.bmp`：

1. 点附件按钮选图片；
2. 本机调用 `tools/ocr_image.ps1`（Windows.Media.Ocr）识别文字；
3. 识别结果作为文档文本，进入当前文档卡片；
4. 可以继续让 VV 总结、提取待办、整理表格。

### 6.2 OCR 的原理与限制

- 使用 **Windows 自带的离线 OCR 引擎**，不联网、不装第三方 OCR；
- 默认语言 `zh-Hans-CN`；如果系统没有中文 OCR 包，会尝试用户配置语言，仍失败则提示没有 OCR 引擎；
- 小图会自动放大（约 1.5~2 倍）再识别，提高小字准确率；
- 会清理 Windows OCR 在汉字之间插入的多余空格；
- **准确率依赖**：图片清晰度、字号、旋转角度、字体、语言包、背景干扰；
- **容易出错**：手写、艺术字、低分辨率、模糊、透视变形、复杂表格、多栏排版、竖排文字；
- OCR 结果**务必人工复核**，尤其是数字、金额、日期、人名；
- 单次 OCR 超时 **120 秒**；图片过大/过复杂可能失败；
- 只识别**图片里的文字**，不识别图表含义、图形、公式（公式可能变成乱码）；
- 扫描版 PDF 不会自动 OCR：请把页面截图或导出为图片，再按图片上传。

### 6.3 手动跑 OCR 脚本

```bat
powershell -NoProfile -ExecutionPolicy Bypass -File tools\ocr_image.ps1 -Path outbox\image\截图.png -Out memory\documents\ocr.txt
```

| 参数 | 说明 |
|---|---|
| `-Path` | 输入图片（必填） |
| `-Out` | 输出 UTF-8 文本（必填） |
| `-Language` | OCR 语言标签，默认 `zh-Hans-CN`；例如 `en-US` |
| `-Scale` | 0=自动（默认），1=不缩放，>1=指定放大倍数 |
| `-KeepTemp` | 保留放大用的临时图片（调试） |
| `-NoCleanup` | 不清理汉字间空格（调试） |

成功时 stdout 输出一行 JSON：`{"ok":true,"out":"...","chars":123,"lines":12,"language":"zh-Hans-CN","scale":2}`；失败退出码 1，错误写到 stderr。

---

## 7. 手动跑 Photoshop 自动组图（进阶）

`tools/photoshop_auto.ps1` 通过 **Photoshop 2020 COM**（`Photoshop.Application`）按 JSON 排版图片和文字，导出 PNG（可选 PSD）。脚本用 Windows PowerShell 5.1（`powershell.exe`）运行。

### 7.1 命令

```bat
powershell -NoProfile -ExecutionPolicy Bypass -File tools\photoshop_auto.ps1 -Spec layout.json -Out outbox\image\layout.png
powershell -NoProfile -ExecutionPolicy Bypass -File tools\photoshop_auto.ps1 -Spec layout.json -Out outbox\image\layout.png -Psd outbox\image\layout.psd
powershell -NoProfile -ExecutionPolicy Bypass -File tools\photoshop_auto.ps1 -Spec layout.json -Out outbox\image\layout.png -DryRunJsx
```

### 7.2 `layout.json`

```json
{
  "width": 1600,
  "height": 1000,
  "background": "#0b0f17",
  "title": "VV-Agent",
  "images": [
    {"path": "assets/cover.png", "x": 40, "y": 140, "w": 480, "h": 300},
    {"path": "assets/chart.png", "x": 560, "y": 140, "w": 480, "h": 300}
  ],
  "texts": [
    {"text": "离线 · 安全 · 能动手", "x": 40, "y": 60, "size": 28, "color": "#8ab4ff"}
  ]
}
```

- `background` 支持 `#RRGGBB` / `white` / `black` / `transparent`；
- 图层顺序：背景 → images（数组顺序）→ texts（数组顺序）；
- `w/h <= 0` 保持图片原始尺寸；`x/y` 为左上角；
- 相对图片路径先按 spec 文件所在目录解析，再按当前目录；
- `title` 可选，固定画在左上角、字号 48。

### 7.3 参数与行为

| 参数 | 说明 |
|---|---|
| `-Spec` | JSON 路径（必填） |
| `-Out` | 输出 PNG（必填，非 `.png` 会自动补） |
| `-Psd` | 可选，同时保存 PSD |
| `-DryRunJsx` | 只生成 .jsx，不启动 Photoshop |
| `-TimeoutSec` | 等待 / 执行上限，默认 240 秒 |
| `-KeepPhotoshop` / `-QuitPhotoshop` | 结束后是否退出 Photoshop（默认只退出由脚本启动的实例） |

### 7.4 限制与回退

- **必须本机已安装 Adobe Photoshop 2020**，且 COM 自动化没有被安全策略 / 组策略 / 杀软拦截；没装 PS 的电脑不可用；
- 启动 Photoshop 本身很慢（几十秒），脚本默认等待 240 秒；
- 成功时输出 JSON（`ok/out/psd/jsx/images/texts/width/height/elapsedSec`）；
- COM 不可用或执行失败时退出码非 0，并在输出旁生成同名 **`.jsx`**；可以打开 Photoshop → 文件 → 脚本 → 浏览，手动运行该 `.jsx`；
- 生成的 PSD 保留图层，PNG 为拼合结果；
- **VV-Agent 界面不会自动调用这个脚本**，需要你自己在命令行运行；
- 不要用它处理未经授权的图片 / 版权素材。

---

## 8. 隐私：文档到底存在哪、发给谁

### 8.1 本机

- 上传 / 解析 / OCR 全在本机完成，不需要网络；
- 原始文件不落盘，只写 `memory/documents/*.txt` 和 `*.json`；
- 文档库、分析结果都在本机，跟随整个文件夹迁移；
- 删除文档会删对应文本与元数据。

### 8.2 云端大脑

如果你当前是**云端大脑**（本版默认 DeepSeek）：

- 提问时，系统提示词会包含：人格、相关记忆、偏好、技能、聊天历史、本机实时查询结果，以及**当前文档文本片段**（最多约 15000 字）；
- 这些内容会发给你配置的服务商（默认 DeepSeek）；
- 服务商可能保留 / 分析这些数据；**敏感文档请先切回本地大脑**；
- 切本地后，文档分析在本机完成，文档不出本机（但仍可能因你开启 Agent 联网工具而出站，那是另一条路径）。

### 8.3 验证

- 顶部大脑显示「本地」时，文档分析不应有外网请求；
- 显示「云端」时，聊天/文档分析会出站；
- 看 `memory/documents/` 确认只有文本和元数据，没有原始文件；
- 需要彻底清除：关窗后删 `memory/documents/`（以及 `secrets.json` 如果不再用云脑）。

---

## 9. 常见问题 / 失败排查

| 现象 | 原因 | 处理 |
|---|---|---|
| 「不支持的文件类型」 | 扩展名不在支持列表 | 转成 PDF / DOCX / TXT / 图片 |
| 「文件超过 20MB 限制」 | 服务端硬限制 20MB | 压缩、拆分或转文本；界面提示若显示 25MB，以 20MB 为准 |
| 「PDF 解析组件缺失」 | `app/vendor/pypdf` 缺失 | 重新解压完整运行包；或先把 PDF 另存为 TXT |
| 「DOCX 解析组件缺失」 | `app/vendor/docx` 或 `lxml` 缺失 | 重新解压完整包；或另存为 TXT |
| 「图片 OCR 组件缺失」 | `tools/ocr_image.ps1` 缺失 | 重新解压完整包 |
| 「PDF 中没有可提取的文本」 | 扫描件 / 纯图片 PDF | 截图后按图片上传 OCR |
| 「PDF 已加密」 | 需要密码 | 用有权限的阅读器另存为无密码 PDF |
| 「图片中没有识别到文字」 | 图片无文字 / 太模糊 / 语言包缺失 | 换清晰图片；安装 Windows OCR 语言包 |
| OCR 识别乱 / 错字多 | 图片质量 / 手写 / 复杂版式 | 提高清晰度、摆正方向、放大字号后重试；人工校对 |
| 「文档解析失败」 | 文件损坏 / 格式异常 | 换文件或另存后重试 |
| 上传后回答没引用文档 | 当前文档被移除 / 换过 | 重新上传或到「文档」库设为当前 |
| 长文档后半段答不上 | 上下文截断 | 分段提问 / 先分段摘要 |
| 「正在解析」很久 | PDF/图片较大、OCR 慢 | 等待；超时 120 秒会报错 |
| 「VV 还在苏醒」 | 本地模型未就绪 | 等窗口就绪再上传（上传本身不依赖模型，但界面会拦） |
| PS 脚本 COM 失败 | 未安装 PS / 被策略拦截 | 用生成的 .jsx 手动在 Photoshop 运行；或换用其他工具 |

---

## 10. 手动作业：从文档到成品

- **总结 / 分析**：上传 → 提问 → 保存分析结果为 `.md`；
- **论文精读**：按章节分段上传/提问，记录关键结论；
- **图片转文字**：截图 → 附件上传 OCR → 人工校对 → 再让 VV 整理；
- **组图 / 海报**：准备图片和 `layout.json` → 手动跑 Photoshop 脚本 → 输出 PNG / PSD；
- **PPT**：工作台生成 PPTX，或把文档结论复制到 PPT 大纲；
- **视频**：VV 只能写脚本 / 分镜，成片需要 DSH 侧 DrawAI、必剪 / Premiere 或外部工具（详见 README 第九节）。

---

## 11. 相关文档

- [README.md](../README.md) —— 总览与快速上手
- [AGENT.md](AGENT.md) —— Agent 用法（文档分析走聊天，不走 Agent 工具）
- [SECURITY.md](SECURITY.md) —— 云端隐私、数据出站、验证方法
- [DEPLOY.md](DEPLOY.md) —— 部署、迁移、受控文件夹、杀软
- [NATIVE.md](NATIVE.md) —— 原生窗口、日志、关闭即退出
- [PREFERENCES.md](PREFERENCES.md) —— 偏好字段（工作台部分）
