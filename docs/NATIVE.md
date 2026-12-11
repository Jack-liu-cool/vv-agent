# 原生窗口架构（NATIVE）

VV-Agent v3.1 改成了**原生桌面软件窗口**：双击根目录的 **`启动 VV-Agent.bat`**（Windows 默认隐藏扩展名，实际是一个 `.bat` 启动文件），会出现一个独立的 `VV-Agent` 窗口，没有浏览器地址栏、没有标签页、没有浏览器插件。

它内部仍然是「本机 Python 服务 + 本机模型」：Electron 只负责窗口，业务和模型都在包内离线运行。本文说明它是怎么起来的、窗口关掉后发生了什么、日志在哪、出问题怎么回退。

---

## 1. 为什么用原生窗口

| | 原生窗口（本版默认） | 网页模式（备用） |
|---|---|---|
| 打开方式 | 双击 `启动 VV-Agent.bat` | 双击 `start-browser.bat` |
| 外观 | 独立软件窗口，无地址栏 / 标签页 | 你熟悉的浏览器标签页 |
| 浏览器插件 / 扩展 | 不加载 | 会加载 |
| 关闭行为 | 关窗口 = 结束服务 + 模型进程 | 关浏览器标签不等于退出，要另外关命令行窗口 |
| 适合 | 日常使用 | 原生窗口打不开时的回退、或你偏好浏览器 |

> 原生窗口不是「把网页套个壳」：它由包内 `runtime/electron/electron.exe` 驱动，主进程 `app-electron/main.js` 负责拉起内嵌 Python 服务，再加载本机 `127.0.0.1` 上的界面。

---

## 2. 启动流程

```text
双击 启动 VV-Agent.bat
   → start.bat（检测 runtime/electron 与 app-electron → 走原生；否则回退网页模式）
   → runtime\electron\electron.exe app-electron
      → Electron 主进程 app-electron\main.js
         → 用 runtime\python\python.exe 启动 app\server.py（隐藏窗口，cwd=包根）
         → 轮询 runtime\url.txt（服务地址）和 runtime\token.txt（本次令牌）
         → 带 X-VV-Token 请求 http://127.0.0.1:端口/api/status
         → 等 ready=true（模型加载完成）
         → 创建 1280×820 原生窗口，加载该地址
```

细节：

1. **先设便携数据目录**：`runtime/electron-data/`，用于窗口缓存、localStorage、GPU 缓存，**不写 `%APPDATA%`**，整包换电脑可以带走；
2. **拉起内嵌服务**：`runtime/python/python.exe app/server.py`，工作目录是包根，窗口隐藏；服务只在 `127.0.0.1` 上监听；
3. **握手**：每 300ms 读一次 `runtime/url.txt` 与 `runtime/token.txt`，最多等 **120 秒**；服务端自己最多等模型 180 秒，所以极慢的 U 盘可能先触发外壳超时，建议换移动固态 / 本地硬盘，或改用网页模式；
4. **探活**：带本次 `X-VV-Token` 请求 `/api/status`，`ready=true` 才认为模型就绪（本地模型已加载；若本地模型失败但云端大脑已配置，也可能就绪并直接用云端）；
5. **开窗**：1280×820（最小 960×640），背景 `#0b0f17`，标题固定为 `VV-Agent`，隐藏菜单栏；
6. **加载界面**：只加载本机服务地址，不加载任何公网地址。

启动慢是正常的：第一次要读约 1.1 GB 的模型，普通硬盘 10~60 秒，U 盘可能更久；移动固态通常更快。

---

## 3. 窗口特性

- **没有浏览器地址栏 / 标签页 / 书签栏 / 扩展**；
- 窗口标题固定 `VV-Agent`（页面里的 `<title>` 不会覆盖它）；
- 菜单栏隐藏（应用菜单已移除），界面里自带「关闭 VV」入口；
- 深色背景，避免加载时白屏闪一下；
- **不能打开新窗口**：页面里的 `window.open` 一律被拒绝；
- **不能跳去外部网站**：只允许在 `http://127.0.0.1:` / `http://localhost:` 内导航，其他地址会被拦截；
- **不加载 webview**；
- **不授权网页权限**：摄像头、麦克风、通知、剪贴板读取等请求一律拒绝；
- 渲染进程安全选项：`contextIsolation: true`、`nodeIntegration: false`、`sandbox: true`，界面拿不到 Node 能力。

---

## 4. 关闭窗口 = 完全退出

关闭窗口时，主进程会：

1. 执行 `taskkill /PID <python进程> /T /F`，结束 **Python 服务 + 它拉起的 llama-server 模型进程** 整棵进程树；
2. `app.quit()` 退出 Electron；
3. 有「只杀一次」的保护，不会重复执行。

所以：

- 关窗口后**不会残留后台 python / llama-server 进程**；
- 可以安全拔 U 盘 / 移动固态；
- 下次启动会重新拉起服务、重新生成 `url.txt` / `token.txt` 和 API 令牌。

> 和网页模式的差别：网页模式下关浏览器标签不会结束服务，还要关命令行窗口；原生窗口关掉就是全关。

---

## 5. 单实例

第二次双击 `启动 VV-Agent.bat` 不会启动第二份服务：

- 应用用单实例锁（`app.requestSingleInstanceLock()`）；
- 第二次启动会把已有窗口唤到前台（最小化时恢复），然后自己退出；
- 不会出现两个窗口抢端口 / 抢模型文件 / 抢索引库的情况。

---

## 6. 数据与日志位置

| 内容 | 位置 | 说明 |
|---|---|---|
| Electron 用户数据 | `runtime/electron-data/` | 窗口缓存、localStorage、GPU 缓存；便携，正常不写 `%APPDATA%`（极端不可写时 Electron 会退回默认目录，见日志） |
| 原生外壳日志 | `runtime/logs/electron-main.log` | 启动、握手、开窗、关窗、拦截导航等 |
| 内嵌服务日志 | `runtime/logs/vv.log` | 服务启动、端口、错误等 |
| 模型进程日志 | `runtime/logs/llama-server.log` | llama-server 的输出 |
| 界面地址（临时） | `runtime/url.txt` | 每次运行重写，形如 `http://127.0.0.1:8888/` |
| 本次令牌（临时） | `runtime/token.txt` | 每次运行重写，供外壳探活 |

业务数据不在 Electron 里，仍在原来的包内目录：

- 记忆 / 审计 / 索引 / 笔记：`memory/`
- Agent 生成的代码：`agent-workspace/`
- 工作台成品：`outbox/`
- 技能：`skills/`
- 偏好 / 云端 Key：`preferences.json` / `secrets.json`

---

## 7. 启动失败会怎样

- 主进程会在 **120 秒**内等待服务就绪；超时或 Python 启动失败时，弹出错误框「VV-Agent 启动失败」，并提示日志目录 `runtime\logs`；
- 看 `runtime\logs\electron-main.log` 确认是「服务没起来」「模型加载失败」还是「握手超时」；
- 看 `runtime\logs\vv.log` / `llama-server.log` 确认服务与模型层原因；
- 常见原因：文件没拷全、模型缺失、放在「文档 / 图片」等受控文件夹、杀毒软件隔离了 `electron.exe` / `python.exe` / `llama-server.exe`、U 盘太慢导致 120 秒超时。

如果原生窗口起不来，用**备用网页模式**：

```text
双击 start-browser.bat
```

它会直接用包内 Python 启动服务（和网页版相同），浏览器打开 `127.0.0.1` 界面；数据完全共用。

---

## 8. 原生窗口与安全

- 窗口加载的界面仍然只来自 `127.0.0.1`，服务仍然只监听本机；
- 页面不能跳转外网、不能开新窗口、不能加载 webview、不能申请敏感权限；
- 渲染进程无 Node 权限（`nodeIntegration: false` + `contextIsolation: true` + `sandbox: true`）；
- API 仍然要求本次启动的随机 `X-VV-Token`，Host / Origin 校验、CSP、安全响应头全部保留；
- 令牌只用于主进程启动时探活，不写进 `main.js`、不发给外部；
- 关闭窗口会结束内嵌服务与模型，减少后台常驻面。

> 原生窗口减少了「浏览器插件 / 地址栏钓鱼 / 误开别的网页」这类风险，但它**不改变** Agent 的审批、沙箱和联网政策——那些规则仍然按 [SECURITY.md](SECURITY.md) 执行。

---

## 9. 常见问题

**Q：双击 `启动 VV-Agent.bat` 没窗口，只有错误框？**
先看错误框里的文字，再到 `runtime/logs/electron-main.log` 找原因；随后看 `vv.log` / `llama-server.log`。最常见是文件没拷全、杀软拦截、受控文件夹、U 盘太慢。

**Q：为什么没有浏览器地址栏？**
这正是原生窗口的设计：它不是浏览器，而是独立桌面软件。需要网页时用 `start-browser.bat`。

**Q：窗口白屏 / 一直转圈？**
说明窗口开了但服务/模型没就绪或界面加载失败。查看 `runtime/logs/electron-main.log` 是否显示「加载界面失败」，以及 `runtime/url.txt` 里地址是否可访问。也可能是模型仍在加载（首次 10~60 秒，U 盘更久）。

**Q：关窗口后还有 python / llama-server 在跑吗？**
正常不会：主进程会结束整棵进程树。若仍有残留，双击 `stop.bat` 兜底。

**Q：能同时开两个窗口吗？**
不能。第二次启动会唤醒已有窗口，然后自己退出。

**Q：U 盘换电脑后路径变了，窗口还能开吗？**
能。所有路径相对包根，Electron 数据在包内 `runtime/electron-data/`，不依赖盘符。只有 `preferences.json` 里 Agent 的搜索根如果写死了盘符，需要相应调整。

**Q：原生窗口和网页模式的数据是同一份吗？**
是。两者都读写同一个包内的 `memory/`、`preferences.json`、`agent-workspace/` 等，可以随时切换。

**Q：卸载要删哪些？**
关闭窗口后删除整个 `VV-Agent` 文件夹即可；Electron 数据也在包内，不会残留到 `%APPDATA%`（除非极端情况下包内目录不可写，Electron 退回默认目录，见日志）。

---

## 10. 相关文档

- [README.md](../README.md) —— 总览、启动、FAQ
- [DEPLOY.md](DEPLOY.md) —— 桌面 / U 盘部署、首次启动、迁移、卸载
- [SECURITY.md](SECURITY.md) —— 安全机制与验证
- [AGENT.md](AGENT.md) —— Agent 用法与大脑选择
- [PREFERENCES.md](PREFERENCES.md) —— 偏好字段
