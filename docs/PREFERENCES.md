# 偏好设置说明（preferences.json）

VV-Plus 的「偏好」回答一个问题：**每次生成时，默认按什么来？** 比如 PPT 用什么主题、默认几页、文件放哪、在线生图用哪个 API、聊天用什么语气。

偏好保存在包根目录的 **`preferences.json`**。你可以：

- 在界面顶部「偏好」面板里改（推荐，自动写文件）；
- 用记事本直接改 `preferences.json`（进阶，注意 JSON 语法）；
- 备份 / 拷到另一台电脑 / 恢复默认。

---

## 1. 默认文件长这样

```json
{
  "output_dir": "outbox",
  "language": "zh-CN",
  "ppt": {
    "theme": "vv-dark",
    "default_pages": 8,
    "style_hint": "简洁、少字、结论先行、适合中文汇报"
  },
  "image": {
    "style_hint": "",
    "online_api": {
      "enabled": false,
      "base_url": "",
      "api_key": "",
      "model": ""
    }
  },
  "video": {
    "duration_default": 30,
    "style_hint": "节奏快、口语化、有钩子"
  },
  "chat": {
    "tone": "简洁直接"
  }
}
```

> 如果这个文件被删掉 / 写坏，VV 会按内置默认值工作，并在下次保存偏好时重新生成。默认值就是上面这份。

---

## 2. 字段逐项说明

### 2.1 顶层

| 字段 | 类型 | 默认值 | 作用 | 注意 |
|---|---|---|---|---|
| `output_dir` | 字符串 | `"outbox"` | 记录输出目录偏好（默认 `outbox`） | 当前版本生成物**固定写入包内 `outbox/`**；改这里不会改变实际落点，建议保持默认。别写盘符或 `..`，换电脑会失效 |
| `language` | 字符串 | `"zh-CN"` | 界面 / 生成内容的语言偏好 | 目前固定中文最稳；改英文不保证模型产出质量 |

### 2.2 `ppt`（做 PPT 的默认值）

| 字段 | 类型 | 默认值 | 作用 |
|---|---|---|---|
| `ppt.theme` | 字符串 | `"vv-dark"` | 默认主题：`vv-dark`（深底青紫）/ `clean-light`（白底蓝灰）/ `warm`（米白橙棕） |
| `ppt.default_pages` | 整数 | `8` | 默认页数，建议 4~12；超过 12 页单页容易塞不下 |
| `ppt.style_hint` | 字符串 | `"简洁、少字、结论先行、适合中文汇报"` | 注入 PPT 大纲生成的风格提示，写一句话即可 |

### 2.3 `image`（画图的默认值）

| 字段 | 类型 | 默认值 | 作用 |
|---|---|---|---|
| `image.style_hint` | 字符串 | `""` | 在线生图 / 画图的默认风格提示，如「扁平插画、暖色调」 |
| `image.online_api.enabled` | 布尔 | `false` | 是否启用在线生图；`false` 时只能用离线示意图 |
| `image.online_api.base_url` | 字符串 | `""` | 接口根地址，填到域名（或路径前缀），如 `https://api.openai.com`；**不要**带 `/v1` 或 `/v1/images/generations` |
| `image.online_api.api_key` | 字符串 | `""` | 服务商密钥，**明文保存**，注意保密 |
| `image.online_api.model` | 字符串 | `""` | 图片模型名，按服务商文档填 |

在线生图的完整配置步骤、请求路径和风险见 [MEDIA.md](MEDIA.md) 第 3 节。**没配置时不要去点「在线生图」**，会提示未配置，这是预期行为。

### 2.4 `video`（写视频脚本的默认值）

| 字段 | 类型 | 默认值 | 作用 |
|---|---|---|---|
| `video.duration_default` | 整数 | `30` | 默认视频时长（秒），可选 15 / 30 / 45 / 60 / 90 |
| `video.style_hint` | 字符串 | `"节奏快、口语化、有钩子"` | 脚本风格提示，如「正式、产品发布」「轻松、知识科普」 |

提醒：视频**只生成脚本**，不渲染视频，见 [MEDIA.md](MEDIA.md) 第 4 节。

### 2.5 `chat`（聊天语气）

| 字段 | 类型 | 默认值 | 作用 |
|---|---|---|---|
| `chat.tone` | 字符串 | `"简洁直接"` | 聊天语气偏好，会压缩成一段文字注入 system prompt；如「毒舌一点」「温柔耐心」「像同事一样」 |

注意：真正决定人格的是 `memory/profile.md`（见 [MEMORY.md](MEMORY.md)），`chat.tone` 只是锦上添花的语气补充；两者冲突时，人格文件的影响更大。

---

## 3. 怎么改

### 3.1 用界面改（推荐）

1. 点顶部「偏好」；
2. 改主题、页数、风格、输出目录、在线生图 API 等；
3. 点保存，写入 `preferences.json`；
4. 下一次生成任务就按新偏好来。

界面保存会做基本校验，不容易写坏 JSON。

### 3.2 手动改文件

适合批量改、或界面里没有暴露的字段：

1. 先关闭 VV（避免它正在写文件时冲突）；
2. 用记事本 / VS Code 打开 `preferences.json`；
3. 改完保存为 **UTF-8（无 BOM）**；
4. 启动 VV，刷新页面（若没生效就重启一次）。

**JSON 语法三条铁律：**

- 字符串必须用**英文双引号** `"`，不能用中文引号；
- 最后一项后面**不能有逗号**；
- 中文内容没问题，但文件编码必须是 UTF-8。

改坏了怎么办：把本文第 1 节的默认内容整个复制回去，或删掉文件让 VV 重建。

### 3.3 用脚本改（可选）

如果你熟悉命令，可以用包内 Python 校验 / 美化 JSON（在 VV-Plus 根目录执行）：

```bat
runtime\python\python.exe -c "import json,io; p='preferences.json'; d=json.load(io.open(p,encoding='utf-8')); print(json.dumps(d,ensure_ascii=False,indent=2))"
```

能打印出格式化内容说明 JSON 合法；打印报错说明哪里写坏了。

---

## 4. 保存后什么时候生效

- 界面保存：一般**立即生效**（下一次生成 / 下一条聊天）；
- 手动改文件：重启 VV 后一定生效；不想重启的话，先刷新页面试试；
- 已经生成好的文件**不会**因为改偏好而变化——偏好只影响之后的任务。

---

## 5. 迁移到新电脑 / 新硬盘

偏好是纯文本、全部使用相对路径，**整包拷贝就跟着走**：

1. 把整个 `VV-Plus` 文件夹拷到新硬盘（含 `preferences.json`）；
2. 如果只迁移数据，把 `preferences.json` 放到新包的根目录；
3. 生成物固定在包内 `outbox/`，迁移时整个文件夹拷走即可，不需要改 `output_dir`。

注意事项：

| 事项 | 说明 |
|---|---|
| 盘符变化 | 不受影响，因为路径是相对的；**别手改成绝对路径** |
| 在线生图密钥 | 会一起迁移；如果新电脑是公用机，先清空 `api_key` |
| 主题文件 | `tools/themes.json` 要跟着包走，否则自定义主题会回退 |
| 与 VV-USB | 两个版本偏好不互通；需要就手动拷 `preferences.json` |
| 旧包备份 | 迁移前把旧 `preferences.json` 复制一份，方便对照 |

---

## 6. 安全与隐私

- `api_key` 是**明文**保存在 `preferences.json` 里的，拿到文件的人就能用你的额度；
- 不要把整个 `VV-Plus` 文件夹发到网盘 / 群聊 / 代码仓库；
- 截图发教程时，把 key 打码；
- 怀疑泄露：立刻去服务商后台作废该 key，再重新生成一个填进来；
- 借人前：把 `enabled` 关掉、`api_key` 清空。

---

## 7. 常见问题

**Q：改了偏好没反应？**
先确认保存成功（看 `preferences.json` 内容变没变）；手动改的话重启 VV；检查是不是改错了字段名（大小写敏感）。

**Q：`output_dir` 能改成别的目录吗？**
当前版本生成物**固定写入包内 `outbox/`**，改这个字段不会改变实际输出位置，建议保持默认 `"outbox"`。想换存放位置，生成后在文件管理器里把文件移走即可。也请用相对路径，不要写带盘符的绝对路径。

**Q：preferences.json 写坏了会怎样？**
VV 读不到偏好时会用内置默认值，不会崩溃；但你的自定义设置会暂时失效。用本文默认内容恢复即可。

**Q：在线生图 API 填了还是失败？**
按顺序检查：`enabled` 是否为 `true`；`base_url` 是否填到域名、有没有多写 `/v1` 或 `/v1/images/generations`；`api_key` 是否过期；`model` 是否拼对；服务商是否 OpenAI 兼容。详见 [MEDIA.md](MEDIA.md) 第 3 节。

**Q：怎么恢复默认偏好？**
把 `preferences.json` 换成第 1 节的默认内容，或删掉文件让 VV 重建。建议先把旧的备份成 `preferences.bak.json`。

**Q：偏好和 `config.json` 有什么区别？**
`config.json` 是**运行参数**（模型路径、端口、线程数、记忆条数），一般不用动；`preferences.json` 是**生成任务的习惯**（主题、页数、风格、输出、API）。两者互不影响。

**Q：技能沉淀时提示的「建议偏好」是什么？**
技能沉淀接口会返回一份 `suggested_preferences` 作为参考（当前版本通常就是你现在的 PPT 偏好）。它**不会自动写入** `preferences.json`，需要你按需到「偏好」里确认后保存。

---

## 8. 相关文档

- [WORKBENCH.md](WORKBENCH.md) —— 工作台里偏好面板怎么用
- [MEDIA.md](MEDIA.md) —— 在线生图 API 配置与风险
- [EVOLVE.md](EVOLVE.md) —— 偏好固化在自进化闭环里的位置
- [MEMORY.md](MEMORY.md) —— 人格文件 `profile.md` 与记忆
- [README.md](../README.md) —— 总览
