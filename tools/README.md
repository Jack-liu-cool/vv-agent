# tools/ · VV-Plus 离线生成工具

本目录是 VV-Plus「工作台」的**离线生成引擎**，只用 Python 标准库实现，不需要安装任何第三方包、不联网。
用包内自带的 `runtime/python/python.exe`（3.11.9）直接运行即可：

```bat
runtime\python\python.exe tools\make_pptx.py --spec outline.json --out outbox\ppt\demo.pptx --theme vv-dark
runtime\python\python.exe tools\make_svg.py  --spec diagram.json --out outbox\image\demo.svg
```

| 文件 | 作用 |
|---|---|
| `make_pptx.py` | 从大纲 JSON 生成**可编辑**的 16:9 `.pptx`（纯标准库拼 OOXML） |
| `make_svg.py` | 从结构 JSON 生成流程图/示意图 `.svg`（纯标准库拼 SVG） |
| `themes.json` | 主题配色与字体（`vv-dark` / `clean-light` / `warm`） |
| `README.md` | 本文件 |

两个脚本都遵循同一套约定：

- 输入输出文件一律 **UTF-8**（读取时兼容 BOM）。
- 成功时向 **stdout 输出一行 JSON**（ASCII 安全，`json.loads` 可直接解析），失败时向 stderr 输出中文错误并以退出码 `1` 结束；参数错误由 argparse 以退出码 `2` 结束。
- 只依赖 Python 3.9+ 标准库（实测 3.11.9），Windows / macOS / Linux 均可运行；字体名不存在时由系统自动回退。

---

## 1. make_pptx.py

### 1.1 CLI

```bat
runtime\python\python.exe tools\make_pptx.py --spec <outline.json> --out <file.pptx> [--theme vv-dark] [--templates tools\themes.json]
```

| 参数 | 必填 | 说明 |
|---|---|---|
| `--spec` | 是 | 大纲 JSON 文件路径 |
| `--out` | 是 | 输出 `.pptx` 路径，父目录不存在会自动创建 |
| `--theme` | 否 | 主题名，默认取 outline 里的 `theme`，再回退 `vv-dark` |
| `--templates` | 否 | `themes.json` 路径，默认用本目录下的 `themes.json` |
| `--version` | 否 | 打印版本 |

成功输出示例：

```json
{"ok": true, "out": "<输出路径>", "file": "demo.pptx", "path": "outbox/ppt/demo.pptx", "slides": 5, "notes": 5, "theme": "vv-dark", "theme_name": "VV 深色科技", "size": 21705}
```

### 1.2 输入 outline.json

```json
{
  "title": "VV-Plus 进化工作台",
  "subtitle": "离线大模型 + 工作台 + 技能库",
  "theme": "vv-dark",
  "slides": [
    {
      "layout": "title",
      "title": "VV-Plus 进化工作台",
      "subtitle": "离线大模型 + 工作台 + 技能库",
      "notes": "开场白，先介绍一句话定位"
    },
    {
      "layout": "bullets",
      "title": "它解决什么问题",
      "bullets": ["断网也能用", "文件落在 outbox/", "数据不出盘"],
      "notes": "逐条念，重点强调离线"
    },
    {
      "layout": "section",
      "title": "工作台",
      "bullets": ["PPT", "示意图", "视频脚本"]
    },
    {
      "layout": "quote",
      "title": "工具不是替你做决定，而是把决定更快做出来。",
      "bullets": ["VV-Plus 设计原则"]
    },
    {
      "layout": "end",
      "title": "感谢观看",
      "bullets": ["插上移动固态即可开始"]
    }
  ]
}
```

字段说明：

- `layout`：`title` / `bullets` / `section` / `quote` / `two_col` / `end`，也接受常见别名
  （`cover`→title、`two-col`/`twocol`/`columns`→two_col、`thanks`/`closing`→end、中文「标题/要点/章节/引用/结尾」等）。
  未知取值回退为 `bullets`。
- `title`：页面标题；引用页里作为**引用正文**，`bullets[0]` 作为署名。
- `bullets`：字符串数组；也兼容 `points` / `items` / `content` 字段。数组元素可以是字符串，
  也可以是 `{"text": "..."}`。
- `notes`：演讲者备注，写入 `notesSlide`（PowerPoint 的「备注」窗格可见）。
- `subtitle`：仅标题页使用；缺省时用顶层 `subtitle`。
- 首尾自动处理：如果第一页不是 `title`，自动在最前面补一页标题；如果最后一页不是 `end`，
  自动在最后补一页结尾。因此页数 = 你给的 `slides` 数量（首尾已符合时不变）。

### 1.3 生成效果

- 幻灯片尺寸固定 **16:9：12192000 × 6858000 EMU（13.333in × 7.5in）**。
- 所有文字都是**可编辑文本框**（`p:sp + a:txBody`），不是图片；在 PowerPoint / WPS 里可直接改字、改字号、改颜色。
- 每种版式有固定视觉结构：标题页（大标题 + 强调条 + 装饰圆环）、章节页（PART 编号 + 大标题 + 半透明大号页码）、
  要点页（标题 + 强调下划线 + 带项目符号的要点列表）、双栏页（左右两栏 + 中缝分隔线）、引用页（大引号 + 引用正文 + 署名）、结尾页（居中大标题 + 一句话）。
- **自动字号**：按容器宽高、文本长度（中文≈1em、英文≈0.56em）估算换行行数，从候选字号里挑能放下的最大值；
  要点列表字号在 22pt ~ 10pt 之间自动收缩，8 行以内正常显示，行数越多字越小，避免溢出。
- **页码与页脚**：内容页底部显示 `n / N` 与 `VV-Plus · 演化工坊`（标题页/结尾页不显示页码）。
- **演讲者备注**：每个有 `notes` 的页面都会生成 `notesSlide`；普通页面没有备注时不生成备注页。
- 主题配色同时写进 `theme`、`slideMaster`、`slideLayout`、`notesMaster`，并给每页写入背景色，保证在没装模板的机器上打开也不跑版。

> 兼容性说明：OOXML 里备注母版必须引用**独立的 theme 部件**（本工具生成 `theme2.xml` 给 `notesMaster`）。
> 如果让备注母版和幻灯片母版共用同一个 theme，PowerPoint 会报「文件已损坏」（已实测）。
> 修改生成逻辑时请保留这一结构。

### 1.4 内部结构（便于排查）

```
[Content_Types].xml
_rels/.rels
docProps/{core,app}.xml
ppt/presentation.xml + _rels
ppt/theme/theme1.xml（幻灯片）、theme2.xml（备注）
ppt/slideMasters/slideMaster1.xml + _rels
ppt/slideLayouts/slideLayout1.xml + _rels
ppt/notesMasters/notesMaster1.xml + _rels
ppt/slides/slideN.xml + _rels
ppt/notesSlides/notesSlideN.xml + _rels
ppt/{presProps,viewProps,tableStyles}.xml
```

---

## 2. make_svg.py

### 2.1 CLI

```bat
runtime\python\python.exe tools\make_svg.py --spec <diagram.json> --out <file.svg> [--theme vv-dark] [--templates tools\themes.json]
```

参数与 `make_pptx.py` 相同（`--theme` 默认取 diagram 里的 `theme`，再回退 `vv-dark`）。成功输出示例：

```json
{"ok": true, "out": "<输出路径>", "file": "diagram.svg", "path": "outbox/image/diagram.svg", "width": 1280, "height": 720, "nodes": 7, "edges": 8, "theme": "vv-dark", "theme_name": "VV 深色科技", "size": 6535}
```

### 2.2 输入 diagram.json

```json
{
  "title": "VV-Plus 工作台数据流",
  "theme": "vv-dark",
  "width": 1280,
  "height": 720,
  "nodes": [
    {"id": "user",  "shape": "rect",    "text": "用户输入",          "x": 40,  "y": 300, "w": 180, "h": 80},
    {"id": "chat",  "shape": "rect",    "text": "本地对话\n1.5B 模型", "x": 280, "y": 290, "w": 200, "h": 100, "color": "#22D3EE"},
    {"id": "route", "shape": "diamond", "text": "任务类型",          "x": 540, "y": 270, "w": 220, "h": 140},
    {"id": "svg",   "shape": "circle",  "text": "示意图",            "x": 860, "y": 300, "w": 160, "h": 160}
  ],
  "edges": [
    {"from": "user",  "to": "chat",  "label": "提问",   "style": "arrow"},
    {"from": "chat",  "to": "route", "label": "识别",   "style": "arrow"},
    {"from": "route", "to": "svg",   "label": "画图",   "style": "arrow"}
  ]
}
```

- `shape`：`rect`（圆角矩形）/ `circle`（圆/椭圆）/ `diamond`（菱形）；也兼容 `box`、`ellipse`、`decision` 及中文「矩形/圆/菱形」。
- `x` / `y` / `w` / `h`：像素坐标与尺寸；`w`/`h` 缺省为 200×80。
  **任意节点缺少 `x` 或 `y` 时，整张图自动布局**（按连线做最长路径分层，左→右分列、垂直居中；无连线时最多 3 列网格）。
- `color`：节点填充色（`#RRGGBB`）；不填时按主题色循环自动配色，文字颜色自动取可读对比色。
- `edges`：`from` / `to` 是节点 id；`style` 为 `arrow`（默认，带箭头）或 `line`（无箭头）；`label` 可选。
- `width` / `height`：画布尺寸，默认 **1280×720**；内容超出时会自动扩大，不会裁切。
- 标题画在左上角，底部右下角有 `VV-Plus · 示意图` 水印。

### 2.3 生成效果

- 圆角矩形 / 圆 / 菱形，节点带柔和阴影；深色主题带点阵网格背景。
- 连线自动计算与节点轮廓的交点（矩形取边、圆取椭圆交点、菱形取菱形边），箭头使用 SVG `marker`。
- 节点文字居中，超长自动换行并按节点形状收缩字号（圆/菱形可用文字区域更小），中文正常。
- 竖向显示效果在浏览器 `<img>` / Edge / Chrome / Firefox 中一致；不依赖外部字体文件和网络。

---

## 3. 主题 themes.json

```json
{
  "vv-dark":      {"name": "VV 深色科技", "bg": "#0B1220", "fg": "#E7ECF3", "muted": "#8A94A6", "primary": "#22D3EE", "accent": "#A78BFA", "font": "Microsoft YaHei", "surface": "#141C33", "line": "#26314F"},
  "clean-light":  {"name": "清爽浅色",   "bg": "#FFFFFF", "fg": "#1F2937", "muted": "#64748B", "primary": "#2563EB", "accent": "#0EA5E9", "font": "Microsoft YaHei", "surface": "#F1F5F9", "line": "#CBD5E1"},
  "warm":         {"name": "暖调米白",   "bg": "#FBF3E7", "fg": "#3D2C1E", "muted": "#8A7357", "primary": "#C2410C", "accent": "#B45309", "font": "Microsoft YaHei", "surface": "#F3E5D0", "line": "#E2CDB0"}
}
```

| 字段 | 用途 |
|---|---|
| `name` | 主题显示名 |
| `bg` | 背景色 |
| `fg` | 正文/标题色 |
| `muted` | 次要文字、页脚、连线标签色 |
| `primary` | 主强调色（强调条、项目符号、箭头、页码数字） |
| `accent` | 辅助强调色（装饰圆、引用记号） |
| `font` | 字体名（PPTX 写入 latin/ea/cs 三处；SVG 写入 font-family） |
| `surface` / `line` | 可选：卡片底色 / 分隔线色；缺省时由 bg+fg 自动混合 |

- 增删主题直接改 `themes.json`，两个脚本会自动读取；也支持包一层 `{"themes": {...}}` 的写法。
- 主题名不存在时打印警告并回退 `vv-dark`，不会中断生成。
- 中文 Windows 自带 `Microsoft YaHei`；在 macOS/Linux 上 PowerPoint/SVG 会自动回退到系统无衬线字体。

---

## 4. 在 VV-Plus 后端里怎么调用

后端 `app/server.py` 用子进程调用这两个脚本，不需要 import、也不动用户环境。
对应 CONTRACT §3.2 的两个接口：

| 接口 | 调用的工具 | 建议输出位置 |
|---|---|---|
| `POST /api/tools/ppt/render` | `make_pptx.py` | `outbox/ppt/<标题>-<时间>.pptx` |
| `POST /api/tools/image`（`kind=diagram`） | `make_svg.py` | `outbox/image/图-<时间>.svg` |

参考实现（stdlib `subprocess`，Windows 下注意 `encoding="utf-8"`）：

```python
import json, subprocess, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # VV-Plus 包根
PYTHON = ROOT / "runtime" / "python" / "python.exe"
TOOLS = ROOT / "tools"


def render_pptx(outline: dict, theme: str, out_path: Path) -> dict:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                     encoding="utf-8", dir=str(ROOT / "outbox")) as fh:
        json.dump(outline, fh, ensure_ascii=False)
        spec = fh.name
    try:
        proc = subprocess.run(
            [str(PYTHON), str(TOOLS / "make_pptx.py"),
             "--spec", spec, "--out", str(out_path), "--theme", theme],
            cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60,
        )
    finally:
        Path(spec).unlink(missing_ok=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "make_pptx 生成失败")
    return json.loads(proc.stdout.strip().splitlines()[-1])


def render_svg(diagram: dict, out_path: Path) -> dict:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                     encoding="utf-8", dir=str(ROOT / "outbox")) as fh:
        json.dump(diagram, fh, ensure_ascii=False)
        spec = fh.name
    try:
        proc = subprocess.run(
            [str(PYTHON), str(TOOLS / "make_svg.py"), "--spec", spec, "--out", str(out_path)],
            cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60,
        )
    finally:
        Path(spec).unlink(missing_ok=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "make_svg 生成失败")
    return json.loads(proc.stdout.strip().splitlines()[-1])
```

要点：

- 一律用 `[python, script, ...]` 列表传参，**不要 `shell=True`**，路径用 `Path(__file__)` 推导，禁止写死本机绝对路径。
- 生成的临时 spec 建议放在 `outbox/` 下并及时删除；输出路径必须落在 `outbox/` 内（`GET /outbox/...` 静态下载只允许该目录）。
- stdout 只有一行 ASCII 安全 JSON；模型/前端只需要读 `ok`、`file`、`path`、`size`。
- 失败时读 stderr 中文提示，前端转成友好 toast（例如「大纲为空」「主题不存在」）。

---

## 5. 示例与验证

`outbox/_samples/` 里放了现成示例（可直接打开检查）：

| 文件 | 说明 |
|---|---|
| `outline-5p-vv-dark.json` → `sample-deck-vv-dark-5p.pptx` | vv-dark，5 页：title/bullets/section/quote/end，含备注 |
| `outline-6p-warm.json` → `sample-deck-warm-6p.pptx` | warm，6 页：含 two_col + 章节页/引用页，含备注 |
| `outline-4p-clean-light.json` → `sample-deck-clean-light-4p.pptx` | clean-light，4 页：title/bullets/two_col/end |
| `diagram-flow.json` → `diagram-flow.svg` | vv-dark，显式坐标的 7 节点数据流图 |
| `diagram-auto-warm.json` → `diagram-auto-warm.svg` | warm，缺 x/y 自动分层布局（圆形/菱形/矩形） |
| `validation-report.json` | 用 python-pptx 重新打开示例后自动生成的校验报告（页数/尺寸/文本/备注/XML 合法性/round-trip） |
| `_preview/*.png` | 用 PowerPoint 导出 PPT 页面、用 Edge 渲染 SVG 得到的实际效果截图（人工检查用，不参与运行） |

自测命令：

```bat
:: 1) 用包内 runtime 重新生成
runtime\python\python.exe tools\make_pptx.py --spec outbox\_samples\outline-5p-vv-dark.json --out outbox\_samples\check.pptx

:: 2) 用任意装有 python-pptx 的 Python 3 解释器重新打开，校验页数与文本
python -c "from pptx import Presentation; p=Presentation(r'outbox\_samples\sample-deck-vv-dark-5p.pptx'); print(len(p.slides)); [print(sh.text) for s in p.slides for sh in s.shapes if sh.has_text_frame]"

:: 3) 纯标准库语法检查
runtime\python\python.exe -m py_compile tools\make_pptx.py tools\make_svg.py

:: 4) 有 PowerPoint 的机器可用 COM 打开并导出 PNG 做人工检查（可选）
```

已知限制：

- 不支持图片、表格、图表、SmartArt、动画、切换效果；只做「文字 + 基本装饰形状」的商务演示。
- 备注页只写入文字，不自定义备注页排版。
- 自动字号下限 10pt；要点多到单栏字号会小于 12pt 时，会自动降级成**双栏**继续排版，尽量避免溢出；
  但如果单页要点极多或单条极长（例如 12 条 × 120 字），仍可能超出页面，建议后端生成大纲时
  限制每页 ≤ 8 条、每条 ≤ 40 字。
- SVG 连线是直线（不做折线/曲线绕行），复杂拓扑可能出现线与线交叉；需要更复杂布局时建议由模型给出显式坐标。
- 生成物视觉依赖系统字体：Windows 默认 `Microsoft YaHei`；WPS 可正常打开 `.pptx` 和 `.svg`。
