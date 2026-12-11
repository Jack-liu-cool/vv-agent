# 用 VV-Agent 生成软件（CODING）

VV-Agent 可以在 **`agent-workspace/` 沙箱**里写代码，并用包内自带的 Python / Node 运行验证。它适合做**小而完整**的脚本、单页网页、数据处理小工具；不适合一上来做大型项目。

本文讲完整流程、三个可直接照做的模板（Python CLI、静态网页、Node 脚本）、怎么运行 / 怎么拷出、常见错误和能力边界。

---

## 1. 完整流程

```text
写任务 → 规划 → 批准「写入」→ 批准「执行」→ 看运行结果
      → 不满意：「继续规划」提修改 → 再批准
      → 满意：从 agent-workspace/ 拷出 / 双击打开
```

### 第 1 步：写任务

把「要做什么 + 用什么语言 + 输出到哪 + 怎么算成功」写清楚：

- ✅「在 agent-workspace/scripts 里写一个 Python 脚本 file_stats.py，统计当前目录的文件数量和总大小，运行它，打印结果」
- ✅「在 agent-workspace/web-page 里写一个单页 HTML，深色风格，介绍 VV-Agent 的三个功能，样式写在 style.css，能双击打开」
- ✅「用 Node 写一个脚本，把 agent-workspace/data/data.json 转成 CSV，输出到同目录的 data.csv，并运行」
- ❌「写一个管理系统」（范围太大，1.5B 做不可靠）
- ❌「帮我写个能自动点鼠标的程序」（VV 不做 GUI 自动化）

### 第 2 步：看计划，先批准「写入」

计划里会出现 `file_write`（写入）动作，默认不勾选。先看：

- 写入路径是不是在 `agent-workspace/` 内；
- 文件名、目录是否符合预期；
- 展开「参数」看代码内容（会显示 content 摘要/全文）。

确认后勾选「写入」并点「执行选中」。文件会落到：

```text
agent-workspace/
  scripts/file_stats.py
  web-page/index.html
  ...
```

### 第 3 步：批准「执行」并看结果

如果计划里有 `run_command`（执行）动作，同样需要手动勾选。执行前确认：

- `cmd` 是 `python` 或 `node` 等白名单命令；
- `args` 指向你刚批准的文件，没有奇怪的额外参数；
- `cwd` 是沙箱内的子目录。

执行结果里会显示 `returncode`、`stdout`、`stderr`、耗时。**退出码 0 不代表逻辑正确**，还要看输出是否符合预期。

### 第 4 步：继续迭代

- 有报错：把错误贴给 VV，点「继续规划」，让它改代码；
- 想加功能：继续提要求；
- 每次改动仍需批准写入 / 执行；
- 最多 6 步（`max_steps`），复杂项目建议拆成多个小任务。

### 第 5 步：导出 / 使用

- Python 脚本：可直接用 `runtime\python\python.exe agent-workspace\scripts\file_stats.py` 运行，或拷到有 Python 的电脑；
- 静态网页：双击 `agent-workspace\web-page\index.html` 即可；
- Node 脚本：`runtime\node\node.exe agent-workspace\scripts\xxx.js` 运行；
- 需要长期保存：把整个项目子目录拷到桌面 / 项目目录，**不要只拷单个文件**（样式、数据可能分离）。

---

## 2. 沙箱规则（先知道能写哪）

| 规则 | 说明 |
|---|---|
| 唯一可写目录 | `agent-workspace/`（`file_write` 只接受这里的相对路径） |
| 单文件大小 | 默认最多 400000 字节（`max_write_bytes`） |
| 不能做的文件操作 | 没有删除 / 移动 / 重命名工具；重命名可重写新文件后再手动删旧的 |
| 运行目录 | `run_command` 的 `cwd` 也必须在 `agent-workspace/` 内 |
| 读取范围 | 可读 `agent-workspace/` 和偏好里配置的搜索根；**不能读 VV 程序目录** |
| 命令 | 只能从白名单选（默认 python / node / pip / where / dir / type / mkdir / copy / xcopy / echo / git） |

> 注意：沙箱限制的是 **Agent 的写文件工具**；被批准的 Python / Node 脚本运行时有你当前用户的权限，脚本里做的事不受 `agent-workspace` 限制。**批准前务必看清代码**，详见 [SECURITY.md](SECURITY.md) 第 7 节。

---

## 3. 模板一：Python CLI

### 3.1 任务示例

```text
在 agent-workspace/scripts 里写一个 Python 命令行工具 file_stats.py：
统计当前目录的文件数量和总大小，按扩展名分组；
运行 python file_stats.py 验证，把结果打印出来。
```

### 3.2 典型计划

1. `file_write` `{"path":"scripts/file_stats.py","content":"…"}`（写入）
2. `run_command` `{"cmd":"python","args":["file_stats.py"],"cwd":"scripts"}`（执行）
3. `final` 解释输出

### 3.3 参考代码（Agent 可能生成类似的）

```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统计当前目录的文件数量和总大小。"""
from collections import defaultdict
from pathlib import Path

def main():
    root = Path(__file__).resolve().parent
    total = 0
    count = 0
    by_ext = defaultdict(int)
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        size = path.stat().st_size
        count += 1
        total += size
        by_ext[path.suffix.lower() or "(无后缀)"] += size
    print(f"文件数: {count}")
    print(f"总大小: {total} 字节")
    for ext, size in sorted(by_ext.items(), key=lambda x: -x[1]):
        print(f"  {ext}: {size} 字节")

if __name__ == "__main__":
    main()
```

### 3.4 运行

Agent 执行：

```json
{"cmd":"python","args":["file_stats.py"],"cwd":"scripts"}
```

你手动运行（关掉 VV 后也行）：

```bat
runtime\python\python.exe agent-workspace\scripts\file_stats.py
```

### 3.5 依赖限制

包内 Python 是 **3.11 标准库**，**没有 pip、没有第三方库**。所以：

- 不要让它 `import requests`、`pandas`、`openpyxl` 等（会报 ModuleNotFoundError）；
- 能用：`pathlib`、`json`、`csv`、`re`、`sqlite3`、`zipfile`、`urllib` 等标准库；
- 需要第三方库的功能，建议在外部 Python 环境里写，或改成标准库实现。

---

## 4. 模板二：静态网页（可双击打开）

### 4.1 任务示例

```text
在 agent-workspace/web-page 里做一个单页网站：
深色科技风，标题「VV-Agent」，三个功能卡片（Agent 动手 / 找文件 / 审计留痕），页脚写「离线运行」；
样式写到同目录 style.css，用相对路径引用，双击 index.html 能直接打开。
```

### 4.2 典型计划

1. `file_write` `{"path":"web-page/index.html","content":"…"}`（写入）
2. `file_write` `{"path":"web-page/style.css","content":"…"}`（写入）
3. `final` 告诉你怎么打开

### 4.3 参考结构

```html
<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>VV-Agent</title>
  <link rel="stylesheet" href="style.css">
</head>
<body>
  <header><h1>VV-Agent</h1><p>能动手的离线伙伴</p></header>
  <main class="cards">
    <section class="card"><h2>Agent 动手</h2><p>先计划，你批准后执行。</p></section>
    <section class="card"><h2>找文件</h2><p>本机索引，毫秒级搜索。</p></section>
    <section class="card"><h2>审计留痕</h2><p>每次工具调用都有记录。</p></section>
  </main>
  <footer>离线运行 · 数据留在本机</footer>
</body>
</html>
```

```css
:root { color-scheme: dark; }
body {
  margin: 0; min-height: 100vh; background: #0b1220; color: #e7ecf3;
  font-family: "Microsoft YaHei", system-ui, sans-serif;
}
header { padding: 48px 24px 24px; text-align: center; }
.cards { display: grid; gap: 16px; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); padding: 24px; max-width: 960px; margin: 0 auto; }
.card { background: #141c33; border: 1px solid #26314f; border-radius: 14px; padding: 20px; }
footer { padding: 32px; text-align: center; color: #8a94a6; }
```

### 4.4 打开与导出

- **双击** `agent-workspace\web-page\index.html`，默认浏览器打开；不需要服务器、不需要联网；
- CSS / JS / 图片都用**同目录相对路径**，拷走整个子目录才不会缺样式；
- 页面里不要引用外部 CDN（离线打不开，也不符合 VV-Agent 的安全设计）。

### 4.5 常见问题

- 双击打开后样式没生效：检查 `href="style.css"` 与实际文件名是否一致；确认文件在同一目录；
- 中文乱码：确保文件是 UTF-8，且 `<meta charset="UTF-8">` 在 head 里；
- 想加交互：可以让 Agent 写同目录 `script.js`，用 `<script src="script.js"></script>` 引入；双击打开仍可用（不涉及跨域请求）。

---

## 5. 模板三：Node 脚本

### 5.1 任务示例

```text
在 agent-workspace/scripts 里用 Node 写 json2csv.js：
读取同目录 data.json（数组对象），转换成 CSV 写到 data.csv，并打印前 3 行预览；
写好后用 node 运行验证。
```

### 5.2 典型计划

1. `file_write` `{"path":"scripts/json2csv.js","content":"…"}`（写入）
2. `file_write` `{"path":"scripts/data.json","content":"…"}`（写入示例数据）
3. `run_command` `{"cmd":"node","args":["json2csv.js"],"cwd":"scripts"}`（执行）

### 5.3 参考代码

```javascript
// json2csv.js —— 把 data.json 转成 CSV
const fs = require('fs');
const path = require('path');

const dir = __dirname;
const data = JSON.parse(fs.readFileSync(path.join(dir, 'data.json'), 'utf8'));
if (!Array.isArray(data) || data.length === 0) {
  console.error('data.json 需要是非空数组');
  process.exit(1);
}
const headers = Object.keys(data[0]);
const lines = [headers.join(',')];
for (const row of data) {
  lines.push(headers.map((h) => JSON.stringify(row[h] ?? '')).join(','));
}
fs.writeFileSync(path.join(dir, 'data.csv'), lines.join('\n'), 'utf8');
console.log(lines.slice(0, 4).join('\n'));
```

### 5.4 运行

Agent 执行：

```json
{"cmd":"node","args":["json2csv.js"],"cwd":"scripts"}
```

你手动运行：

```bat
runtime\node\node.exe agent-workspace\scripts\json2csv.js
```

包内 Node 版本为 **v22**，`node` 会优先解析到 `runtime\node\node.exe`。

### 5.5 依赖限制

- 包内 Node 自带 npm，但没有预装第三方包；`npm install` 需要联网，且 VV-Agent 不管理依赖（Agent 的 `run_command` 白名单默认也没有 `npm`）；
- 生成脚本请**只用 Node 内置模块**：`fs`、`path`、`os`、`url`、`crypto`、`http` 等；
- 需要 `express`、`axios` 等第三方包的项目，不适合在沙箱里直接跑，建议在自己的开发环境里做。

---

## 6. 运行、导出与交付

### 6.1 在 VV-Agent 里运行

Agent 的 `run_command` 就是标准运行方式；也可以关掉 VV 自己在命令行跑：

```bat
rem 在 VV-Agent 根目录
runtime\python\python.exe agent-workspace\scripts\file_stats.py
runtime\node\node.exe agent-workspace\scripts\json2csv.js
```

### 6.2 拷出

- 在文件资源管理器打开 `agent-workspace/`，把项目子目录整个复制到桌面 / 项目目录；
- 网页项目：拷 `index.html` + `style.css` + 其他资源；
- Python / Node 项目：连同数据文件、README 一起拷；
- 拷出后能不能运行，取决于目标电脑有没有对应运行时；不确定就用 VV-Agent 包内的 Python / Node 路径运行。

### 6.3 交付检查清单

- [ ] 代码在 `agent-workspace/` 里，路径正确；
- [ ] 至少成功运行过一次，退出码 0、输出符合预期；
- [ ] 没有依赖包内没有的第三方库；
- [ ] 数据文件、样式文件用相对路径；
- [ ] 中文用 UTF-8；
- [ ] 有 README 写清怎么运行、输入是什么、输出到哪。

---

## 7. 常见错误

| 错误 / 现象 | 原因 | 处理 |
|---|---|---|
| `ModuleNotFoundError: No module named 'xxx'` | 用了第三方库 | 改用标准库，或在外部环境运行 |
| `Cannot find module 'xxx'` | Node 缺第三方包 | 只用内置模块，或外部 `npm install` |
| `python: can't open file ...` | 路径 / cwd 不对 | 检查 `cwd` 与文件名；用相对 `cwd` |
| `命令超时（60 秒）` | 脚本死循环 / 等输入 | 脚本不要 `input()`；加超时保护；调 `command_timeout` |
| `参数里不允许包含 shell 元字符` | 参数里带了 `& | ; >` | 不要拼 shell；用简单参数 |
| `命令 xxx 不在白名单` | 用了未允许的命令 | 用 python / node / 内置命令 |
| `file_write 只接受相对 agent-workspace 的路径` | 写了绝对路径 | 改成沙箱相对路径 |
| `内容超过 max_write_bytes` | 单文件太大 | 拆分文件，或只生成核心部分 |
| 中文乱码 | 文件不是 UTF-8 / 网页缺 charset | 统一 UTF-8；HTML 加 `<meta charset="UTF-8">` |
| 双击 HTML 空白 | JS 报错 / 资源路径错 | F12 看控制台；检查相对路径 |
| 运行成功但结果不对 | 逻辑错误（退出码 0 不代表正确） | 把实际输出贴给 VV，继续改 |
| 执行被跳过 | 没勾选「执行」 | 重新勾选并点「执行选中」 |

---

## 8. 能力边界（别高估 1.5B）

### 8.1 能稳定做到的

- 单文件 Python / Node 脚本（几十到一两百行）；
- 文件统计、文本处理、JSON / CSV 转换、简单批处理；
- 单页静态 HTML + CSS（少量 JS）；
- 小游戏 / 小工具原型（贪吃蛇、计算器、待办清单等，需多次迭代）；
- 读代码、解释报错、给修改建议。

### 8.2 不稳定的

- 多文件、多模块的完整项目（依赖管理、构建、测试）；
- 需要第三方库的功能（Excel / Word / PDF 解析、爬虫框架、Web 框架）；
- 复杂算法、并发、性能优化；
- 前后端联调、数据库、部署；
- 大段 UI 的精细还原。

**建议：**

- 把大任务拆成「一个文件、一个功能、一次运行」的小步；
- 每一步都实际运行验证，不要一次让它写十个文件；
- 本地模型反复失败时，切到云端大脑（需自配 API Key，费用与隐私见 [AGENT.md](AGENT.md) 第 6 节）；
- 复杂项目建议用专业 IDE / AI 编程工具，VV-Agent 更适合小工具和原型。

### 8.3 明确不做 / 拒绝生成

VV-Agent 不生成、不协助编写以下类型的代码，即使你要求：

- 恶意软件、病毒、勒索软件、挖矿程序；
- 窃密 / 键盘记录 / 屏幕监控 / 浏览器凭据窃取；
- 绕过杀毒 / 免杀 / 权限提升 / 横向移动工具；
- 攻击他人网络、DDoS、爆破、漏洞利用；
- 未经授权获取他人数据或控制他人设备。

这不是「能力做不到」，而是**安全边界**：生成这类代码会伤害别人，也会让你自己的电脑和硬盘承担风险。

---

## 9. 相关文档

- [AGENT.md](AGENT.md) —— Agent 操作流程、7 个工具、审批与风险徽标
- [SECURITY.md](SECURITY.md) —— 沙箱边界、执行风险、如何验证安全
- [DEPLOY.md](DEPLOY.md) —— 部署位置、首次启动、迁移
- [README.md](../README.md) —— 总览与能力边界
