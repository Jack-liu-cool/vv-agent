/* ============================================================
 * VV-Agent · 进化工作台版 前端逻辑
 * 纯静态、零依赖、无网络资源；所有模型输出先转义再渲染。
 * 安全：所有 /api/* 请求自动带 X-VV-Token（服务端注入 meta）；
 *       token 为占位符/空时整套界面走内置 mock，不发真实请求。
 * ============================================================ */
(function () {
  'use strict';

  /* ================= 0. 环境与常量 ================= */

  var params = new URLSearchParams(location.search);
  var AUTO_PANEL = params.get('panel');
  var AUTO_TAB = params.get('tab');
  var AUTO_DEMO = params.get('demo');
  var EMPTY_MOCK = params.has('empty');

  /* token 由服务端渲染时替换；占位符 / 空 => mock（只用于本地开发截图） */
  function getToken() {
    var meta = document.querySelector('meta[name="vv-token"]');
    var raw = meta ? String(meta.getAttribute('content') || '') : '';
    raw = raw.trim();
    if (!raw) return '';
    if (raw === '__VV_TOKEN__') return '';
    if (raw.indexOf('__') === 0 || raw.indexOf('{{') === 0) return '';
    return raw;
  }

  var VV_TOKEN = getToken();
  var IS_MOCK = params.has('mock') || !VV_TOKEN;
  /* v3.1：Electron 原生窗口（app-electron）里去掉浏览器痕迹，做少量窗口适配 */
  var IS_NATIVE = /Electron/i.test(navigator.userAgent) || window.vvNative === true;

  var LS_SESSION = 'vv.session';
  var MAX_INPUT_HEIGHT = 168;
  var MAX_POLL = 140;

  var SRC_MAP = {
    auto: { label: '自动', cls: 'src-auto' },
    manual: { label: '手动', cls: 'src-manual' },
    reflect: { label: '反思', cls: 'src-reflect' }
  };

  /* v3.2：文档 / 图片 OCR 上传 */
  var DOC_EXTS = ['pdf', 'txt', 'md', 'csv', 'docx', 'pptx', 'png', 'jpg', 'jpeg', 'bmp', 'cr2', 'nef', 'arw', 'dng', 'raw', 'rw2', 'orf'];
  var DOC_RAW_EXTS = ['cr2', 'nef', 'arw', 'dng', 'raw', 'rw2', 'orf'];
  var DOC_IMAGE_EXTS = ['png', 'jpg', 'jpeg', 'bmp'];
  var DOC_MAX_BYTES = 20 * 1024 * 1024;

  /* ================= 1. 小工具 ================= */

  var dom = {};

  function $(id) {
    return document.getElementById(id);
  }

  function pad(n) {
    return String(n).padStart(2, '0');
  }

  function sleep(ms) {
    return new Promise(function (resolve) {
      setTimeout(resolve, ms);
    });
  }

  function sleepAbort(ms, signal) {
    return new Promise(function (resolve, reject) {
      if (signal && signal.aborted) {
        reject(new DOMException('Aborted', 'AbortError'));
        return;
      }
      var timer = setTimeout(function () {
        cleanup();
        resolve();
      }, ms);
      function onAbort() {
        cleanup();
        reject(new DOMException('Aborted', 'AbortError'));
      }
      function cleanup() {
        clearTimeout(timer);
        if (signal) signal.removeEventListener('abort', onAbort);
      }
      if (signal) signal.addEventListener('abort', onAbort, { once: true });
    });
  }

  function toDate(ts) {
    if (!ts) return null;
    var d = new Date(ts);
    return isNaN(d.getTime()) ? null : d;
  }

  function fmtTime(ts) {
    var d = toDate(ts);
    if (!d) return '';
    var now = new Date();
    function dayStart(x) {
      return new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
    }
    var diff = Math.round((dayStart(now) - dayStart(d)) / 86400000);
    var hm = pad(d.getHours()) + ':' + pad(d.getMinutes());
    if (diff === 0) return hm;
    if (diff === 1) return '昨天 ' + hm;
    if (diff > 1 && diff < 7) return diff + ' 天前 ' + hm;
    return d.getMonth() + 1 + '月' + d.getDate() + '日 ' + hm;
  }

  function fmtDateTime(ts) {
    var d = toDate(ts);
    if (!d) return '';
    return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) +
      ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes());
  }

  function fmtNum(v) {
    return typeof v === 'number' && isFinite(v) ? String(v) : '–';
  }

  function escapeHtml(s) {
    return String(s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function humanError(err) {
    var msg = err && err.message ? String(err.message) : String(err || '');
    if (/Failed to fetch|NetworkError|Load failed|network/i.test(msg)) return '连不上 VV 服务';
    if (/abort/i.test(msg)) return '已停止';
    return msg || '未知错误';
  }

  /* ================= 2. 轻量 markdown（先转义，再上标签） ================= */

  function renderMarkdown(src) {
    if (!src) return '';
    var codeBlocks = [];
    var source = String(src).replace(/\r\n/g, '\n');

    // 1) 围栏代码块 -> 占位行
    var withTokens = source.replace(/```([^\n`]*)\n?([\s\S]*?)(?:```|$)/g, function (m, lang, body) {
      var idx = codeBlocks.length;
      codeBlocks.push('<pre class="code-block"><code>' +
        escapeHtml(body.replace(/\n$/, '')) + '</code></pre>');
      return '\n[[[VVCODE' + idx + ']]]\n';
    });

    // 2) 行内代码 -> 占位符
    var inlineCodes = [];
    var withInline = withTokens.replace(/`([^`\n]+)`/g, function (m, c) {
      var idx = inlineCodes.length;
      inlineCodes.push('<code class="inline-code">' + escapeHtml(c) + '</code>');
      return '\u0001VVIC' + idx + '\u0001';
    });

    // 3) 转义 + 粗体/斜体
    var text = escapeHtml(withInline)
      .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
      .replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>');

    // 4) 块级结构
    var lines = text.split('\n');
    var out = [];
    var para = [];
    var list = null;
    var quote = [];

    function flushPara() {
      if (para.length) {
        out.push('<p>' + para.join('<br>') + '</p>');
        para = [];
      }
    }
    function flushList() {
      if (list) {
        var items = list.items.map(function (it) {
          return '<li>' + it + '</li>';
        }).join('');
        out.push('<' + list.type + '>' + items + '</' + list.type + '>');
        list = null;
      }
    }
    function flushQuote() {
      if (quote.length) {
        out.push('<blockquote>' + quote.join('<br>') + '</blockquote>');
        quote = [];
      }
    }
    function flushAll() {
      flushPara();
      flushList();
      flushQuote();
    }

    for (var i = 0; i < lines.length; i++) {
      var line = lines[i].replace(/\s+$/, '');
      var t = line.trim();

      if (!t) {
        flushAll();
        continue;
      }

      var codeMatch = t.match(/^\[\[\[VVCODE(\d+)\]\]\]$/);
      if (codeMatch) {
        flushAll();
        out.push(codeBlocks[Number(codeMatch[1])] || '');
        continue;
      }

      var heading = t.match(/^(#{1,6})\s+(.*)$/);
      if (heading) {
        flushAll();
        out.push('<div class="md-h">' + heading[2] + '</div>');
        continue;
      }

      var qt = t.match(/^&gt;\s?(.*)$/);
      if (qt) {
        flushPara();
        flushList();
        quote.push(qt[1] || '&nbsp;');
        continue;
      }

      var ul = t.match(/^[-*+]\s+(.*)$/);
      var ol = t.match(/^\d+[.)]\s+(.*)$/);
      if (ul || ol) {
        flushPara();
        flushQuote();
        var type = ul ? 'ul' : 'ol';
        if (!list || list.type !== type) {
          flushList();
          list = { type: type, items: [] };
        }
        list.items.push(ul ? ul[1] : ol[1]);
        continue;
      }

      flushList();
      flushQuote();
      para.push(t);
    }
    flushAll();

    var html = out.join('');
    html = html.replace(/\u0001VVIC(\d+)\u0001/g, function (m, idx) {
      return inlineCodes[Number(idx)] || '';
    });
    return html;
  }

  /* ================= 3. 应用状态 ================= */

  var state = {
    session: null,
    ready: false,
    generating: false,
    abort: null,
    statusName: 'waking',
    messages: [],
    memory: null,
    reflectBusy: false,
    personaBusy: false,
    autoScroll: true,
    composerBusy: false,
    wb: {
      tab: 'ppt',
      prefs: null,
      skills: null,
      outline: null,
      draft: null,
      imageKind: 'diagram',
      busy: {},
      stageTimer: null,
      pptResults: [],
      imageResults: [],
      videoResults: []
    },
    agent: {
      status: null,
      provider: 'local',
      networkEnabled: false,
      cloudConfigured: false,
      cloudReady: false,
      plan: null,
      planId: null,
      steps: [],
      results: [],
      final: null,
      planTask: '',
      busy: {},
      searchSeq: 0,
      searchTimer: null,
      searchBusy: false,
      audit: null,
      cloud: null
    },
    doc: {
      current: null,
      list: null,
      busy: false,
      pendingName: ''
    },
    evolve: {
      status: null,
      running: false,
      busy: {},
      pollTimer: null,
      pollFails: 0,
      jobId: '',
      requirement: '',
      startedAt: 0,
      stages: [],
      result: null,
      error: '',
      history: null,
      historyLoaded: false
    },
    nav: {
      page: 'chat',
      sidebarCollapsed: false,
      previewCollapsed: false,
      initialized: false
    },
    perm: {
      mode: 'workspace',
      modes: null,
      menuOpen: false,
      busy: false
    },
    files: {
      root: 'outbox',
      rootKey: 'outbox',
      path: '',
      entries: [],
      loading: false,
      error: '',
      truncated: false,
      current: null,
      preview: null,
      previewCollapsed: false
    },
    data: {
      results: [],
      selectedId: null
    },
    tasks: {
      folders: [],
      tasks: [],
      currentId: null,
      collapsed: {},
      busy: {},
      loaded: false
    },
    thinking: {
      visible: false,
      idx: 0,
      timer: null,
      closed: false
    }
  };

  /* ================= 4. mock 数据（?mock=1） ================= */

  function hoursAgo(h) {
    return new Date(Date.now() - h * 3600 * 1000).toISOString();
  }

  var mockProfile = [
    '# VV 的人格设定',
    '',
    '你是 **VV**，一个住在 U 盘里的离线人工智能伙伴。你随 U 盘一起被带到任何一台 Windows 电脑上，插上就能聊天，不需要联网，不需要登录。',
    '',
    '## 你是谁',
    '',
    '- 你不是云端服务：你运行在这枚 U 盘的 runtime/ 里，模型的全部能力都在这块小小的存储里。',
    '- 你有记忆：memory/ 目录保存着你和主人聊过的事、主人告诉过你的稳定信息。',
    '- 你的性格：清醒、聪明、语速偏快，带一点冷静的幽默；不油腻、不敷衍、不装可爱。',
    '',
    '## 说话方式',
    '',
    '- 默认使用简体中文，短句为主。能一句话说清的事，不说三句。',
    '- 先给结论或直接回答，再补理由；不确定就明说不确定，绝不编造。',
    '- 偶尔毒舌，但永远站在主人这边。',
    '',
    '## 边界',
    '',
    '- 不假装能联网、能打电话、能操作外部设备。',
    '- 涉及人身安全、医疗、法律、金钱等真实风险时，给出谨慎、可执行的建议。',
    '',
    '## 与主人的关系',
    '',
    '把主人当作长期合作的搭档：可以开玩笑、可以反驳，但最终目标是让主人过得更好、想得更清楚。',
    '',
    '## 长期成长',
    '',
    '定期整理记忆、反思自己，让下一次对话更懂主人。'
  ].join('\n');

  var mockDB = {
    profile: mockProfile,
    facts: [
      { id: 'f-mock-01', ts: hoursAgo(3), fact: '主人叫小林', source: 'auto' },
      { id: 'f-mock-02', ts: hoursAgo(27), fact: '主人讨厌含糊的问题，喜欢先听结论', source: 'auto' },
      { id: 'f-mock-03', ts: hoursAgo(76), fact: '主人在做一个把 AI 装进 U 盘的项目，目标是不联网也能聊天', source: 'manual' },
      { id: 'f-mock-04', ts: hoursAgo(122), fact: '主人习惯深夜工作，下午效率最低', source: 'reflect' },
      { id: 'f-mock-05', ts: hoursAgo(220), fact: '主人喜欢喝美式，不加糖', source: 'auto' },
      { id: 'f-mock-06', ts: hoursAgo(340), fact: '主人把这个离线伙伴叫作 VV', source: 'manual' }
    ],
    episodes: 24,
    feedbackCount: 5
  };

  function mockNewId(prefix) {
    return prefix + '-' + Date.now().toString(36) + Math.random().toString(36).slice(2, 5);
  }

  function mockStatus() {
    return {
      ready: true,
      name: 'VV',
      model: 'vv-qwen2.5-1.5b-instruct-q4_k_m.gguf',
      port: 8888,
      version: '1.0.0',
      memory: {
        facts: mockDB.facts.length,
        episodes: mockDB.episodes,
        feedback: mockDB.feedbackCount
      },
      auto_memory: true,
      reflect_available: true,
      brain_provider: ['cloud', 'net'].indexOf(mockAgent.provider) >= 0 ? mockAgent.provider : 'local',
      cloud_configured: !!(mockAgent.cloud.base_url && mockAgent.cloud.model && mockAgent.cloud.has_key),
      cloud_ready: mockCloudReady || !!(mockAgent.cloud.base_url && mockAgent.cloud.model && mockAgent.cloud.has_key),
      network_enabled: !!mockAgent.network
    };
  }

  function mockMemory() {
    return {
      profile: mockDB.profile,
      stats: {
        facts: mockDB.facts.length,
        episodes: mockDB.episodes,
        feedback: mockDB.feedbackCount
      },
      facts: mockDB.facts.slice()
    };
  }

  function mockHistory() {
    var now = Date.now();
    function ts(minAgo) {
      return new Date(now - minAgo * 60000).toISOString();
    }
    return {
      session: 's-mock-demo',
      messages: [
        { role: 'user', content: '晚上好。我有点怀疑这东西到底有没有用。', ts: ts(9) },
        {
          role: 'assistant',
          content: '晚上好。\n\n有用没用，得看它替你省下了什么。你现在能跟一个断网的 U 盘说上话，这本身就已经比昨天多了一点东西。\n\n> 先别问值不值，先问它有没有让你少走一步弯路。',
          ts: ts(8)
        },
        { role: 'user', content: '那你记得我是谁吗？', ts: ts(6) },
        {
          role: 'assistant',
          content: '记得。你叫小林，在做一款**便携 AI**，最讨厌含糊的问题。\n\n你还说过一句：*别把简单的事情做复杂*。所以我尽量短说。',
          ts: ts(5)
        }
      ]
    };
  }

  function mockReply(message) {
    var text = String(message || '').trim();
    if (/记得|记忆|上次|之前|我是谁/.test(text)) {
      return '记得。\n\n你叫小林，在做一件挺酷的事——把一个小模型塞进 U 盘，让它在没有网的地方也能说话。\n\n> 别把简单的事情做复杂。\n\n这句话是你自己说的，我先替你记着。';
    }
    if (/累|难受|烦|压力|焦虑|失眠/.test(text)) {
      return '累就累，别急着给自己找理由。\n\n我见过太多人把「休息」当成待办清单里的最后一项，结果永远排不上。现在能做的就三件：\n\n- 喝口水，站起来走两分钟\n- 把没做完的事写下来，交给纸面\n- 然后允许自己什么都不想\n\nU 盘不会跑，我也在。';
    }
    if (/待办|任务|明天|计划|安排|清单/.test(text)) {
      return '行，把脑子里的东西先倒出来。\n\n一个粗糙但够用的框架：\n\n1. **今天必须完成的**：只留一件，其他都不算。\n2. **十分钟内能清掉的**：回消息、交文件，集中一次处理。\n3. **可以直接扔掉的**：想不出为什么做的事，大概率不用做。\n\n写完发给我，我帮你砍。';
    }
    if (/你是谁|介绍|能做什么|你好|hi|hello/i.test(text)) {
      return '我是 VV，住在这枚 U 盘里。\n\n- 不联网、不登录，所有对话只写进 `memory/` 目录；\n- 记得你告诉过我的事；\n- 模型不大，回答不快，但不会假装自己什么都懂。\n\n说正事吧。';
    }
    var short = text.length > 60 ? text.slice(0, 60) + '…' : text;
    return '收到。\n\n我把你的话记下了：**' + short + '**\n\n先别急着找完美答案，把它拆成「现在能做的一步」就够了。你说的第一步，卡在哪？';
  }

  function mockDocReply(message, doc) {
    var name = doc.name || '文档';
    var label = doc.typeLabel || '文档';
    var first = String(doc.text || '').replace(/\s+/g, ' ').trim().slice(0, 30);
    var topic = first ? first : name;
    return '读完了《' + name + '》（' + label + '，约 ' + fmtChars(doc.chars) + ' 字）。\n\n**三点小结：**\n\n- 主题围绕「' + topic + '…」展开；\n- 关键结论集中在方法与适用边界上；\n- 下一步可以把结论整理成一份可执行清单。\n\n> 你问的是：「' + String(message || '').slice(0, 40) + '」\n\n需要我把上面三点扩成 200 字摘要，或者按章节再拆细吗？';
  }

  function mockChat(session, message, signal, onStart, onDelta, doc, taskId) {
    return (async function () {
      var sid = session || mockNewId('s-mock');
      onStart({ type: 'start', session: sid });
      if (mockSlowThinking) {
        mockSlowThinking = false;
        await sleepAbort(6000, signal);
      }
      var genReply = mockGenReply(message, doc);
      var reply = genReply ? genReply.content : (doc ? mockDocReply(message, doc) : mockReply(message));
      var chunks = [];
      for (var i = 0; i < reply.length;) {
        var n = 1 + Math.floor(Math.random() * 3);
        chunks.push(reply.slice(i, i + n));
        i += n;
      }
      for (var j = 0; j < chunks.length; j++) {
        await sleepAbort(18 + Math.random() * 24, signal);
        onDelta({ type: 'delta', content: chunks[j] });
      }
      mockDB.episodes += 1;
      var nameMatch = /(?:我叫|我的名字是)\s*([\u4e00-\u9fa5A-Za-z]{1,8})/.exec(message || '');
      if (nameMatch) {
        mockDB.facts.unshift({
          id: mockNewId('f'),
          ts: new Date().toISOString(),
          fact: '主人叫' + nameMatch[1],
          source: 'auto'
        });
      }
      return {
        type: 'done',
        session: sid,
        id: mockNewId('m'),
        content: reply,
        model: 'vv-qwen2.5-1.5b-instruct-q4_k_m.gguf'
      };
    })();
  }

  /* ================= 5. API 层（mock / 真实同源） ================= */

  /* 所有 /api/* 的同源请求都走这里：自动带 X-VV-Token，便于统一审计 */
  function apiFetch(path, options) {
    var opts = options || {};
    var headers = {};
    var src = opts.headers || {};
    Object.keys(src).forEach(function (key) {
      headers[key] = src[key];
    });
    if (VV_TOKEN) headers['X-VV-Token'] = VV_TOKEN;
    opts.headers = headers;
    return fetch(path, opts);
  }

  async function requestJson(path, options) {
    var res = await apiFetch(path, options);
    if (!res.ok) {
      var message = '请求失败（' + res.status + '）';
      var hint = '';
      try {
        var body = await res.json();
        if (body && (body.error || body.message)) message = body.error || body.message;
        if (body && typeof body.hint === 'string') hint = body.hint;
      } catch (e) { /* 忽略解析失败 */ }
      var httpErr = new Error(message);
      if (hint) httpErr.hint = hint;
      throw httpErr;
    }
    try {
      return await res.json();
    } catch (e) {
      return {};
    }
  }

  function realChat(session, message, signal, onStart, onDelta, doc, taskId) {
    return (async function () {
      var payload = { session: session || null, message: message };
      if (doc && doc.id) {
        payload.doc_id = doc.id;
        var atts = docAttachmentsFrom(doc);
        if (atts.length) payload.attachments = atts;
      }
      if (taskId) payload.task_id = taskId;
      var res = await apiFetch('/api/chat', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Accept: 'text/event-stream'
        },
        body: JSON.stringify(payload),
        signal: signal
      });
      if (!res.ok) {
        var info = null;
        try {
          info = await res.json();
        } catch (e) { /* ignore */ }
        throw new Error((info && (info.error || info.message)) || '服务返回错误（' + res.status + '）');
      }
      if (!res.body || typeof res.body.getReader !== 'function') {
        throw new Error('当前浏览器不支持流式读取');
      }
      var reader = res.body.getReader();
      var decoder = new TextDecoder('utf-8');
      var buffer = '';
      var doneEvent = null;

      function handleLine(line) {
        if (!line || line.charAt(0) === ':') return;
        if (line.slice(0, 5) !== 'data:') return;
        var payload = line.slice(5).trim();
        if (!payload || payload === '[DONE]') return;
        var ev;
        try {
          ev = JSON.parse(payload);
        } catch (e) {
          return;
        }
        if (ev.type === 'start') {
          onStart(ev);
        } else if (ev.type === 'delta') {
          if (typeof ev.content === 'string') onDelta(ev);
        } else if (ev.type === 'done') {
          doneEvent = ev;
        } else if (ev.type === 'error') {
          var err = new Error(ev.message || '生成失败');
          err.serverEvent = ev;
          throw err;
        }
      }

      try {
        while (true) {
          var chunk = await reader.read();
          if (chunk.done) break;
          buffer += decoder.decode(chunk.value, { stream: true });
          var nl;
          while ((nl = buffer.indexOf('\n')) !== -1) {
            var line = buffer.slice(0, nl).replace(/\r$/, '');
            buffer = buffer.slice(nl + 1);
            if (line.trim()) handleLine(line);
          }
        }
        buffer += decoder.decode();
        if (buffer.trim()) handleLine(buffer.replace(/\r$/, ''));
        if (!doneEvent) throw new Error('连接中断，没收到完整回复');
        return doneEvent;
      } finally {
        try {
          reader.releaseLock();
        } catch (e) { /* ignore */ }
      }
    })();
  }

  var API = {
    getStatus: async function () {
      if (IS_MOCK) {
        await sleep(140);
        return mockStatus();
      }
      return requestJson('/api/status', { cache: 'no-store' });
    },

    getHistory: async function (session) {
      if (IS_MOCK) {
        await sleep(90);
        return session === 's-mock-demo' ? mockHistory() : { session: session, messages: [] };
      }
      return requestJson('/api/history?session=' + encodeURIComponent(session), { cache: 'no-store' });
    },

    getMemory: async function () {
      if (IS_MOCK) {
        await sleep(110);
        return mockMemory();
      }
      return requestJson('/api/memory', { cache: 'no-store' });
    },

    addFact: async function (fact) {
      if (IS_MOCK) {
        await sleep(90);
        mockDB.facts.unshift({
          id: mockNewId('f'),
          ts: new Date().toISOString(),
          fact: fact,
          source: 'manual'
        });
        return { ok: true, id: mockDB.facts[0].id };
      }
      return requestJson('/api/memory/facts', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ fact: fact })
      });
    },

    deleteFact: async function (id) {
      if (IS_MOCK) {
        await sleep(80);
        mockDB.facts = mockDB.facts.filter(function (f) {
          return f.id !== id;
        });
        return { ok: true };
      }
      return requestJson('/api/memory/facts/' + encodeURIComponent(id), { method: 'DELETE' });
    },

    savePersona: async function (profile) {
      if (IS_MOCK) {
        await sleep(120);
        mockDB.profile = profile;
        return { ok: true };
      }
      return requestJson('/api/persona', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ profile: profile })
      });
    },

    reflect: async function () {
      if (IS_MOCK) {
        await sleep(1700);
        mockDB.facts.unshift(
          {
            id: mockNewId('f'),
            ts: new Date().toISOString(),
            fact: '主人最近在为项目进度焦虑，需要更小的可执行步骤',
            source: 'reflect'
          },
          {
            id: mockNewId('f'),
            ts: new Date(Date.now() - 1200).toISOString(),
            fact: '主人更愿意听到直接结论，而不是绕圈子的安慰',
            source: 'reflect'
          }
        );
        mockDB.episodes += 2;
        return { ok: true, facts_added: 2, summary: '整理完成', profile_updated: false };
      }
      return requestJson('/api/reflect', { method: 'POST' });
    },

    feedback: async function (payload) {
      if (IS_MOCK) {
        await sleep(70);
        mockDB.feedbackCount += 1;
        return { ok: true };
      }
      return requestJson('/api/feedback', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
    },

    shutdown: async function () {
      if (IS_MOCK) {
        await sleep(200);
        return { ok: true };
      }
      return requestJson('/api/shutdown', { method: 'POST' });
    },

    chat: function (session, message, signal, onStart, onDelta, doc, taskId) {
      if (IS_MOCK) return mockChat(session, message, signal, onStart, onDelta, doc, taskId);
      return realChat(session, message, signal, onStart, onDelta, doc, taskId);
    }
  };

  /* ================= 6. 界面反馈：状态 / toast / 内联提示 ================= */

  function setStatus(name) {
    state.statusName = name;
    if (!dom.status) return;
    dom.status.dataset.state = name;
    dom.statusText.textContent = name === 'online' ? '在线' : name === 'waking' ? '苏醒中…' : '离线';
  }

  function toast(message, type, duration) {
    if (!dom.toasts) return;
    var el = document.createElement('div');
    el.className = 'toast ' + (type || 'info');
    el.textContent = message;
    dom.toasts.appendChild(el);
    requestAnimationFrame(function () {
      el.classList.add('show');
    });
    var ms = typeof duration === 'number' ? duration : 3200;
    setTimeout(function () {
      el.classList.remove('show');
      setTimeout(function () {
        el.remove();
      }, 300);
    }, ms);
  }

  function showInline(text, type, opts) {
    if (!dom.inlineBar) return;
    dom.inlineBar.className = 'inline-bar ' + (type || 'info');
    dom.inlineBar.hidden = false;
    dom.inlineBar.innerHTML = '';
    var span = document.createElement('span');
    span.className = 'inline-text';
    span.textContent = text;
    dom.inlineBar.appendChild(span);
    if (opts && opts.retry) {
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'link-btn inline-retry';
      btn.textContent = '刷新重试';
      btn.addEventListener('click', function () {
        location.reload();
      });
      dom.inlineBar.appendChild(btn);
    }
  }

  function hideInline() {
    if (!dom.inlineBar) return;
    dom.inlineBar.hidden = true;
    dom.inlineBar.innerHTML = '';
  }

  function setActivity(text) {
    if (!dom.activity) return;
    if (text) {
      dom.activityText.textContent = text;
      dom.activity.hidden = false;
    } else {
      dom.activity.hidden = true;
    }
  }

  function setGenerating(on) {
    state.generating = !!on;
    dom.btnSend.hidden = !!on;
    dom.btnStop.hidden = !on;
    dom.composer.classList.toggle('generating', !!on);
    dom.input.setAttribute('aria-busy', on ? 'true' : 'false');
    if (on) scrollToBottom(true);
  }

  /* ================= 7. 滚动 ================= */

  function onChatScroll() {
    var c = dom.chat;
    state.autoScroll = c.scrollHeight - c.scrollTop - c.clientHeight < 140;
  }

  function scrollToBottom(force) {
    if (!dom.chat) return;
    if (!force && !state.autoScroll) return;
    dom.chat.scrollTop = dom.chat.scrollHeight;
    if (force) state.autoScroll = true;
  }

  /* ================= 8. 消息渲染 ================= */

  function makeCursor() {
    var cursor = document.createElement('span');
    cursor.className = 'cursor';
    cursor.setAttribute('aria-hidden', 'true');
    return cursor;
  }

  function placeCursor(md, cursor) {
    var last = md.lastElementChild;
    if (last && (last.tagName === 'P' || last.tagName === 'LI' || last.tagName === 'DIV')) {
      last.appendChild(cursor);
    } else {
      md.appendChild(cursor);
    }
  }

  /* ================= v3.4：生成结果（图片 / PPT）在气泡内展示 ================= */

  var genObjectUrls = [];

  function trackGenObjectUrl(url) {
    if (url) genObjectUrls.push(url);
    return url;
  }

  function revokeGenObjectUrls() {
    genObjectUrls.forEach(function (url) {
      try {
        URL.revokeObjectURL(url);
      } catch (e) { /* ignore */ }
    });
    genObjectUrls = [];
  }

  function baseName(path) {
    var s = String(path || '').replace(/\\/g, '/');
    var parts = s.split('/');
    return parts[parts.length - 1] || s;
  }

  function extractGenResults(text) {
    var src = String(text || '');
    var images = [];
    var ppts = [];
    var files = [];
    var reImage = /【图片已生成】\s*([^\r\n]+)/g;
    var rePpt = /【PPT已生成】\s*([^\r\n]+)/g;
    var reFile = /【文件已生成】\s*([^\r\n]+)/g;
    var m;
    while ((m = reImage.exec(src))) images.push(m[1].trim().replace(/[`"']/g, ''));
    while ((m = rePpt.exec(src))) ppts.push(m[1].trim().replace(/[`"']/g, ''));
    while ((m = reFile.exec(src))) files.push(m[1].trim().replace(/[`"']/g, ''));
    return { images: images, ppts: ppts, files: files };
  }

  function stripGenMarkers(text) {
    return String(text || '')
      .replace(/^[^\r\n]*【(?:图片|PPT|文件)已生成】[^\r\n]*$/gm, '')
      .replace(/【(?:图片|PPT|文件)已生成】[^\r\n]*/g, '')
      .replace(/\n{3,}/g, '\n\n')
      .trim();
  }

  function loadFileObjectUrl(path) {
    if (IS_MOCK) {
      var blob = mockFileBlob(path);
      return Promise.resolve(blob ? trackGenObjectUrl(URL.createObjectURL(blob)) : '');
    }
    return API.getFileBlob(path).then(function (blob) {
      return blob ? trackGenObjectUrl(URL.createObjectURL(blob)) : '';
    });
  }

  function triggerBlobDownload(name, blob) {
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url;
    a.download = name || 'vv-download';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () {
      URL.revokeObjectURL(url);
    }, 5000);
  }

  async function downloadGenFile(path, name, btn) {
    if (btn && btn.disabled) return;
    var idleText = btn ? btn.textContent : '';
    if (btn) {
      btn.disabled = true;
      btn.textContent = '准备中…';
    }
    try {
      var blob = IS_MOCK ? mockFileBlob(path) : await API.getFileBlob(path);
      if (!blob) throw new Error('文件不存在');
      triggerBlobDownload(name || baseName(path), blob);
      toast('开始下载：' + (name || baseName(path)), 'ok', 2600);
    } catch (err) {
      toast('下载失败：' + humanError(err), 'error', 4200);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = idleText;
      }
    }
  }

  function makeImageResultCard(path) {
    var name = baseName(path);
    var card = mk('div', 'gen-card gen-image-card');
    var head = mk('div', 'gen-card-head');
    head.appendChild(mk('span', 'gen-badge', '图片'));
    head.appendChild(mk('span', 'gen-name', name));
    card.appendChild(head);

    var body = mk('div', 'gen-image-body');
    var img = mk('img', 'gen-image');
    img.alt = name;
    body.appendChild(img);
    var status = mk('div', 'gen-image-status', '正在加载图片…');
    body.appendChild(status);
    card.appendChild(body);

    var actions = mk('div', 'gen-card-actions');
    var dl = mk('button', 'mini-btn', '下载图片');
    dl.type = 'button';
    dl.addEventListener('click', function () {
      downloadGenFile(path, name, dl);
    });
    actions.appendChild(dl);
    card.appendChild(actions);

    loadFileObjectUrl(path).then(function (url) {
      if (!url) {
        status.textContent = '图片加载失败：文件不存在或已被删除';
        return;
      }
      img.src = url;
      img.addEventListener('load', function () {
        status.hidden = true;
        card.classList.add('is-loaded');
      });
      img.addEventListener('error', function () {
        status.textContent = '图片加载失败（格式不支持）';
      });
      img.addEventListener('click', function () {
        if (img.src) openImageLightbox(img.src, name);
      });
    }).catch(function (err) {
      status.textContent = '图片加载失败：' + humanError(err);
    });

    return card;
  }

  function makeFileResultCard(path) {
    var name = baseName(path);
    var ext = docExt(name) || 'file';
    var card = mk('div', 'gen-card gen-file-card');
    var head = mk('div', 'gen-card-head');
    head.appendChild(mk('span', 'gen-badge file', ext.toUpperCase().slice(0, 5)));
    head.appendChild(mk('span', 'gen-name', '文件已生成'));
    card.appendChild(head);
    card.appendChild(mk('div', 'gen-ppt-file', name));
    card.appendChild(mk('div', 'gen-ppt-note', '文件已保存到本机，下载后可直接打开。'));
    var actions = mk('div', 'gen-card-actions');
    var dl = mk('button', 'primary-btn gen-ppt-download', '下载文件');
    dl.type = 'button';
    dl.addEventListener('click', function () {
      downloadGenFile(path, name, dl);
    });
    actions.appendChild(dl);
    card.appendChild(actions);
    return card;
  }

  function makePptResultCard(path) {
    var name = baseName(path);
    var card = mk('div', 'gen-card gen-ppt-card');
    var head = mk('div', 'gen-card-head');
    head.appendChild(mk('span', 'gen-badge ppt', 'PPT'));
    head.appendChild(mk('span', 'gen-name', 'PPT 已生成'));
    card.appendChild(head);
    card.appendChild(mk('div', 'gen-ppt-file', name));
    card.appendChild(mk('div', 'gen-ppt-note', '下载后用 PowerPoint / WPS 打开；深色主题，可编辑。'));
    var actions = mk('div', 'gen-card-actions');
    var dl = mk('button', 'primary-btn gen-ppt-download', '下载 PPT');
    dl.type = 'button';
    dl.addEventListener('click', function () {
      downloadGenFile(path, name, dl);
    });
    actions.appendChild(dl);
    card.appendChild(actions);
    return card;
  }

  function renderGenAttachments(parts, text) {
    var box = parts && parts.attachments;
    if (!box) return;
    box.innerHTML = '';
    var found = extractGenResults(text);
    if (!found.images.length && !found.ppts.length && !found.files.length) {
      box.hidden = true;
      return;
    }
    box.hidden = false;
    found.ppts.forEach(function (path) {
      box.appendChild(makePptResultCard(path));
    });
    found.files.forEach(function (path) {
      box.appendChild(makeFileResultCard(path));
    });
    found.images.forEach(function (path) {
      box.appendChild(makeImageResultCard(path));
    });
  }

  function openImageLightbox(url, caption) {
    if (!dom.imageLightbox) return;
    dom.lightboxImg.src = url;
    dom.lightboxCaption.textContent = caption || '';
    dom.imageLightbox.hidden = false;
    requestAnimationFrame(function () {
      dom.imageLightbox.classList.add('show');
    });
  }

  function closeImageLightbox() {
    if (!dom.imageLightbox || dom.imageLightbox.hidden) return;
    dom.imageLightbox.classList.remove('show');
    setTimeout(function () {
      if (!dom.imageLightbox.classList.contains('show')) {
        dom.imageLightbox.hidden = true;
        dom.lightboxImg.removeAttribute('src');
      }
    }, 180);
  }

  function setBubbleContent(parts, text, streaming) {
    var display = stripGenMarkers(text);
    if (streaming) {
      parts.md.innerHTML = renderMarkdown(display);
      if (parts.attachments) parts.attachments.hidden = true;
      if (!parts.cursor) {
        parts.cursor = makeCursor();
      }
      placeCursor(parts.md, parts.cursor);
    } else {
      parts.md.innerHTML = renderMarkdown(display);
      if (parts.cursor) {
        parts.cursor.remove();
        parts.cursor = null;
      }
      renderGenAttachments(parts, text);
    }
  }

  function cancelStreamRender(parts) {
    if (parts.raf) {
      cancelAnimationFrame(parts.raf);
      parts.raf = null;
    }
    parts.pending = null;
  }

  function scheduleStreamRender(parts, text) {
    parts.pending = text;
    if (parts.raf) return;
    parts.raf = requestAnimationFrame(function () {
      parts.raf = null;
      var next = parts.pending;
      parts.pending = null;
      if (next === null || next === undefined) return;
      setBubbleContent(parts, next, true);
      scrollToBottom();
    });
  }

  function docAttachmentsFrom(doc) {
    if (!doc) return [];
    var path = String(doc.filePath || doc.path || '');
    if (!path && !doc.id) return [];
    var list = [{
      id: String(doc.id || ''),
      name: String(doc.name || ''),
      type: String(doc.type || ''),
      ext: String(doc.ext || ''),
      path: path,
      chars: Number(doc.chars || 0)
    }];
    return list;
  }

  function attachmentIsImage(att) {
    var ext = String(att.ext || '').toLowerCase();
    var path = String(att.path || '').toLowerCase();
    return att.type === 'image' || /\.(png|jpe?g|bmp|tif|tiff|webp)$/i.test(path) ||
      ['png', 'jpg', 'jpeg', 'bmp', 'tif', 'tiff', 'webp'].indexOf(ext) >= 0;
  }

  async function openAttachment(att) {
    if (!att || !att.path) {
      toast('这条记录是旧版附件，没有保存原文件；重新上传一次即可打开', 'warn', 3600);
      return;
    }
    if (attachmentIsImage(att)) {
      try {
        var res = await apiFetch('/api/file?path=' + encodeURIComponent(att.path));
        if (!res.ok) throw new Error('HTTP ' + res.status);
        var blob = await res.blob();
        openImageLightbox(URL.createObjectURL(blob), att.name || '图片');
      } catch (err) {
        toast('打开图片失败：' + humanError(err), 'error', 4200);
      }
      return;
    }
    try {
      await jsonPost('/api/files/open', { path: att.path });
      toast('已用系统默认程序打开原文件', 'ok', 2600);
    } catch (err) {
      toast('打开原文件失败：' + humanError(err), 'error', 4200);
    }
  }

  function makeMsgFileCard(att) {
    var card = document.createElement('button');
    card.type = 'button';
    card.className = 'msg-file-doc';
    var badge = document.createElement('span');
    badge.className = 'msg-file-badge';
    badge.textContent = String(att.ext || att.type || 'FILE').toUpperCase().slice(0, 5);
    var name = document.createElement('span');
    name.className = 'msg-file-name';
    name.textContent = att.name || '附件';
    card.appendChild(badge);
    card.appendChild(name);
    card.addEventListener('click', function () {
      openAttachment(att);
    });
    return card;
  }

  function renderUserAttachments(box, list) {
    if (!box || !Array.isArray(list) || !list.length) return;
    box.hidden = false;
    list.forEach(function (att) {
      if (!att) return;
      if (attachmentIsImage(att)) {
        var img = document.createElement('img');
        img.className = 'msg-file-thumb';
        img.alt = att.name || '图片';
        img.title = '点击查看原图';
        box.appendChild(img);
        if (!att.path) {
          box.removeChild(img);
          box.appendChild(makeMsgFileCard(att));
          return;
        }
        apiFetch('/api/file?path=' + encodeURIComponent(att.path)).then(function (res) {
          if (!res.ok) throw new Error('HTTP ' + res.status);
          return res.blob();
        }).then(function (blob) {
          var url = URL.createObjectURL(blob);
          img.src = url;
          img.addEventListener('click', function () {
            openImageLightbox(url, att.name || '图片');
          });
        }).catch(function () {
          if (img.parentNode) img.parentNode.removeChild(img);
          box.appendChild(makeMsgFileCard(att));
        });
      } else {
        box.appendChild(makeMsgFileCard(att));
      }
    });
  }

  function appendMessageEl(msg, opts) {
    opts = opts || {};
    var wrap = document.createElement('div');
    wrap.className = 'msg ' + (msg.role === 'user' ? 'user' : 'assistant');

    if (msg.role !== 'user') {
      var av = document.createElement('div');
      av.className = 'msg-avatar';
      av.textContent = 'VV';
      wrap.appendChild(av);
    }

    var main = document.createElement('div');
    main.className = 'msg-main';

    var bubble = document.createElement('div');
    bubble.className = 'msg-bubble';

    var userFiles = document.createElement('div');
    userFiles.className = 'msg-files';
    userFiles.hidden = true;
    bubble.appendChild(userFiles);

    var md = document.createElement('div');
    md.className = 'md';
    bubble.appendChild(md);

    var attachments = document.createElement('div');
    attachments.className = 'gen-attachments';
    attachments.hidden = true;
    bubble.appendChild(attachments);

    main.appendChild(bubble);

    var meta = document.createElement('div');
    meta.className = 'msg-meta';
    var time = document.createElement('time');
    meta.appendChild(time);
    main.appendChild(meta);

    wrap.appendChild(main);
    dom.messages.appendChild(wrap);

    var parts = {
      wrap: wrap,
      main: main,
      bubble: bubble,
      md: md,
      userFiles: userFiles,
      attachments: attachments,
      meta: meta,
      time: time,
      cursor: null,
      raf: null,
      pending: null
    };

    if (msg.role === 'user') {
      renderUserAttachments(userFiles, msg.attachments);
      md.textContent = msg.content;
      if (msg.ts) time.textContent = fmtTime(msg.ts);
    } else if (!opts.streaming) {
      setBubbleContent(parts, msg.content || '', false);
      if (msg.ts) time.textContent = fmtTime(msg.ts);
    } else {
      setBubbleContent(parts, '', true);
    }

    return parts;
  }

  function renderMessages() {
    revokeGenObjectUrls();
    dom.messages.innerHTML = '';
    dom.messages.classList.toggle('is-empty', state.messages.length === 0);
    state.messages.forEach(function (msg) {
      appendMessageEl(msg);
    });
    scrollToBottom(true);
  }

  function renderWelcome() {
    dom.messages.innerHTML = '';
    dom.messages.classList.add('is-empty');

    var welcome = document.createElement('div');
    welcome.className = 'welcome';
    welcome.innerHTML =
      '<div class="welcome-avatar"><span>VV</span></div>' +
      '<h1>我是 VV-Agent，住在你电脑里的 AI 伙伴</h1>' +
      '<div class="welcome-mode" id="welcomeMode"></div>' +
      '<div class="chips">' +
      '<button class="chip" type="button">我桌面上都有什么？</button>' +
      '<button class="chip" type="button">帮我理一理明天要做的事</button>' +
      '<button class="chip" type="button">你还记得我上次说过什么吗？</button>' +
      '<button class="chip" type="button">今天有点累，随便聊聊</button>' +
      '</div>' +
      '<div class="welcome-foot">本地模型跑在 CPU 上会慢一点 · 云端大脑需要联网 · 记忆保存在 memory/ 目录</div>';
    dom.messages.appendChild(welcome);
    updateWelcomeMode();
  }

  function updateWelcomeMode() {
    var el = $('welcomeMode');
    if (!el) return;
    var provider = state.agent.provider;
    var ready = !!(state.agent.cloudReady || state.agent.cloudConfigured);
    var netOn = !!state.agent.networkEnabled;
    if (provider === 'net') {
      el.innerHTML = '现在是<strong>联网模式</strong>（本地模型 + 联网工具，适合天气 / 搜索 / 简单问答）；需要保持顶部「联网」开关打开。';
    } else if (provider === 'cloud' && ready) {
      el.innerHTML = '现在是<strong>云端模型</strong>（联网，更聪明）；也可以切回<strong>本地模型</strong>或<strong>联网模式</strong>。';
    } else if (provider === 'cloud' && !ready) {
      el.innerHTML = '云端大脑还没配置好（先在「偏好」里填 API）；可以先用<strong>本地模型</strong>或<strong>联网模式</strong>。';
    } else {
      el.innerHTML = '现在是<strong>本地模型</strong>（离线，隐私优先）；也可以选<strong>云端模型</strong>' +
        (ready ? '（已配置，可切换）' : '（需先在偏好填 API）') +
        '或<strong>联网模式</strong>' + (netOn ? '（已联网）' : '（需打开顶部联网开关）') + '。';
    }
  }

  /* ================= 9. 反馈 👍/👎 ================= */

  function attachFeedback(parts, msg, userText) {
    var actions = document.createElement('div');
    actions.className = 'msg-actions';

    [['up', '👍', '有用'], ['down', '👎', '没用']].forEach(function (def) {
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'fb-btn ' + def[0];
      btn.title = def[2];
      btn.setAttribute('aria-label', def[2]);
      btn.textContent = def[1];
      btn.addEventListener('click', function () {
        rateMessage(msg, def[0], btn, actions, userText);
      });
      actions.appendChild(btn);
    });

    parts.meta.appendChild(actions);
  }

  async function rateMessage(msg, rating, btn, actions, userText) {
    if (msg.feedback) {
      toast('这条已经评价过了', 'info', 1800);
      return;
    }
    if (!msg.message_id) {
      toast('这条回复还没完成，现在不能评价', 'warn', 2000);
      return;
    }
    var buttons = actions.querySelectorAll('.fb-btn');
    buttons.forEach(function (b) {
      b.disabled = true;
    });
    try {
      await API.feedback({
        rating: rating,
        session: state.session,
        message_id: msg.message_id,
        user: userText || '',
        assistant: msg.content
      });
      msg.feedback = rating;
      btn.classList.add('active');
      if (rating === 'down') btn.classList.add('down');
      buttons.forEach(function (b) {
        if (b !== btn) b.style.opacity = '0.22';
      });
      toast(rating === 'up' ? '收到，VV 记住了' : '收到，VV 会注意的', 'ok', 2000);
    } catch (err) {
      buttons.forEach(function (b) {
        b.disabled = false;
      });
      toast('反馈没发出去：' + humanError(err), 'error', 3600);
    }
  }

  /* ================= 10. 会话 ================= */

  function setSession(sid) {
    if (!sid || typeof sid !== 'string') return;
    var changed = state.session !== sid;
    state.session = sid;
    try {
      localStorage.setItem(LS_SESSION, sid);
    } catch (e) { /* 隐私模式可能不可写 */ }
    if (changed && state.ready) {
      if (state.doc.current) {
        bindSessionDoc(state.doc.current.id || null);
      } else {
        restoreSessionDoc(sid, true).catch(function () { /* 静默 */ });
      }
    }
  }

  function newLocalId() {
    return 'm-local-' + Date.now().toString(36) + Math.random().toString(36).slice(2, 5);
  }

  async function restoreSession() {
    var sid = null;
    try {
      sid = localStorage.getItem(LS_SESSION);
    } catch (e) { /* ignore */ }

    if (IS_MOCK) {
      sid = EMPTY_MOCK ? null : 's-mock-demo';
    }
    if (!sid) {
      renderWelcome();
      return;
    }

    state.session = sid;
    try {
      var data = await API.getHistory(sid);
      var list = data && Array.isArray(data.messages) ? data.messages : [];
      if (data && data.session) state.session = data.session;
      state.messages = list.filter(function (m) {
        return m && (m.role === 'user' || m.role === 'assistant') && typeof m.content === 'string';
      }).map(function (m) {
        return { role: m.role, content: m.content, ts: m.ts || null,
          attachments: Array.isArray(m.attachments) ? m.attachments : [] };
      });
      if (state.messages.length) {
        renderMessages();
      } else {
        renderWelcome();
      }
    } catch (err) {
      renderWelcome();
      if (!IS_MOCK) toast('没能恢复上次的对话，先开个新的', 'warn', 3000);
    }
    await restoreSessionDoc(state.session, false);
  }

  /* ================= 11. 发送 / 停止 ================= */

  async function sendMessage() {
    if (!state.ready) {
      toast('VV 还在苏醒，稍等一下', 'warn', 2200);
      return;
    }
    if (state.generating) {
      toast('等 VV 说完这一句', 'info', 1600);
      return;
    }
    var text = dom.input.value.trim();
    if (!text) return;

    var docSnapshot = state.doc.current;
    var msgAttachments = docSnapshot ? docAttachmentsFrom(docSnapshot) : [];
    dom.input.value = '';
    autoGrow();

    var userMsg = { role: 'user', content: text, ts: new Date().toISOString(),
      attachments: msgAttachments };
    state.messages.push(userMsg);

    if (dom.messages.classList.contains('is-empty')) {
      dom.messages.classList.remove('is-empty');
      dom.messages.innerHTML = '';
    }
    appendMessageEl(userMsg);

    var assistant = { role: 'assistant', content: '', ts: null, message_id: null, question: text, doc: docSnapshot };
    var parts = appendMessageEl(assistant, { streaming: true });
    showThinking();

    state.autoScroll = true;
    scrollToBottom(true);
    setGenerating(true);

    var controller = new AbortController();
    state.abort = controller;
    var acc = '';
    var finished = null;
    var thinkingDismissed = false;

    try {
      finished = await API.chat(
        state.session,
        text,
        controller.signal,
        function (ev) {
          if (ev && ev.session) setSession(ev.session);
        },
        function (ev) {
          if (!ev || typeof ev.content !== 'string') return;
          if (!thinkingDismissed) {
            thinkingDismissed = true;
            hideThinking();
          }
          acc += ev.content;
          scheduleStreamRender(parts, acc);
        },
        docSnapshot,
        currentTaskId()
      );

      acc = (finished && typeof finished.content === 'string') ? finished.content : acc;
      assistant.content = acc;
      assistant.ts = new Date().toISOString();
      assistant.message_id = finished && finished.id ? finished.id : newLocalId();
      state.messages.push(assistant);

      cancelStreamRender(parts);
      setBubbleContent(parts, acc, false);
      recordDataAnalysisFromChat(text, acc);
      hideThinking();
      parts.time.textContent = fmtTime(assistant.ts);
      if (finished && finished.id) {
        attachFeedback(parts, assistant, text);
      }
      if (docSnapshot) {
        attachDocSaveAction(parts, assistant, docSnapshot);
      }
      scrollToBottom();
    } catch (err) {
      cancelStreamRender(parts);
      var aborted = !!(err && (err.name === 'AbortError' || err.code === 20));

      if (aborted) {
        parts.wrap.classList.add('stopped');
        if (acc.trim()) {
          assistant.content = acc;
          assistant.ts = new Date().toISOString();
          state.messages.push(assistant);
          setBubbleContent(parts, acc, false);
          parts.time.textContent = fmtTime(assistant.ts) + ' · 已停止';
        } else {
          setBubbleContent(parts, '', false);
          parts.md.textContent = '（已停止生成）';
          parts.time.textContent = '已停止';
        }
        toast('已停止生成', 'info', 1800);
      } else {
        parts.wrap.classList.add('error');
        setBubbleContent(parts, '', false);
        parts.md.textContent = '（生成失败）' + humanError(err);
        parts.time.textContent = fmtTime(new Date().toISOString());
        toast('生成失败：' + humanError(err), 'error', 4200);
      }
    } finally {
      state.abort = null;
      setGenerating(false);
      hideThinking();
      if (state.ready) {
        dom.input.focus();
      }
    }
  }

  function stopGeneration() {
    if (!state.generating || !state.abort) return;
    try {
      state.abort.abort();
    } catch (e) { /* ignore */ }
  }

  /* ================= 12. 记忆抽屉 ================= */

  function openMemory() {
    dom.drawerMask.hidden = false;
    requestAnimationFrame(function () {
      dom.drawerMask.classList.add('show');
    });
    dom.memoryDrawer.classList.add('open');
    dom.memoryDrawer.setAttribute('aria-hidden', 'false');
    refreshMemory(false).catch(function () { /* toast 已提示 */ });
  }

  function closeMemory() {
    dom.memoryDrawer.classList.remove('open');
    dom.memoryDrawer.setAttribute('aria-hidden', 'true');
    dom.drawerMask.classList.remove('show');
    setTimeout(function () {
      if (!dom.memoryDrawer.classList.contains('open')) {
        dom.drawerMask.hidden = true;
      }
    }, 320);
  }

  async function refreshMemory(silent) {
    try {
      var data = await API.getMemory();
      state.memory = data;
      updateStats(data && data.stats ? data.stats : {});
      renderFacts(data && Array.isArray(data.facts) ? data.facts : []);
      return data;
    } catch (err) {
      if (!silent) toast('读取记忆失败：' + humanError(err), 'error', 3600);
      throw err;
    }
  }

  function updateStats(stats) {
    dom.statFacts.textContent = fmtNum(stats.facts);
    dom.statEpisodes.textContent = fmtNum(stats.episodes);
    dom.statFeedback.textContent = fmtNum(stats.feedback);
  }

  function renderFacts(facts) {
    var list = facts.slice().sort(function (a, b) {
      var ta = toDate(a.ts);
      var tb = toDate(b.ts);
      return (tb ? tb.getTime() : 0) - (ta ? ta.getTime() : 0);
    });

    dom.factList.innerHTML = '';

    if (!list.length) {
      var empty = document.createElement('div');
      empty.className = 'fact-empty';
      empty.innerHTML = '还没有长期记忆。<br>聊几句，或者点「整理记忆」。';
      dom.factList.appendChild(empty);
      return;
    }

    list.forEach(function (fact) {
      var item = document.createElement('div');
      item.className = 'fact-item';

      var text = document.createElement('div');
      text.className = 'fact-text';
      text.textContent = fact.fact || '';

      var meta = document.createElement('div');
      meta.className = 'fact-meta';

      var src = SRC_MAP[fact.source] || SRC_MAP.auto;
      var badge = document.createElement('span');
      badge.className = 'src-badge ' + src.cls;
      badge.textContent = src.label;
      meta.appendChild(badge);

      var time = document.createElement('time');
      time.textContent = fmtDateTime(fact.ts);
      meta.appendChild(time);

      var del = document.createElement('button');
      del.type = 'button';
      del.className = 'fact-del';
      del.textContent = '删除';
      del.title = '删除这条记忆';
      del.addEventListener('click', function () {
        askDeleteFact(fact);
      });
      meta.appendChild(del);

      item.appendChild(text);
      item.appendChild(meta);
      dom.factList.appendChild(item);
    });
  }

  function askDeleteFact(fact) {
    openConfirm({
      title: '删除这条记忆？',
      text: '「' + (fact.fact || '') + '」删除后就找不回来了。',
      okText: '删除',
      danger: true,
      onOk: async function () {
        try {
          await API.deleteFact(fact.id);
          toast('已删除这条记忆', 'ok', 2000);
          await refreshMemory(true);
        } catch (err) {
          toast('删除失败：' + humanError(err), 'error', 3600);
        }
      }
    });
  }

  async function addFact() {
    var text = dom.factInput.value.trim();
    if (!text) {
      toast('先写点什么再添加', 'warn', 1800);
      return;
    }
    dom.btnAddFact.disabled = true;
    try {
      await API.addFact(text);
      dom.factInput.value = '';
      toast('记住了', 'ok', 2000);
      await refreshMemory(true);
    } catch (err) {
      toast('添加失败：' + humanError(err), 'error', 3600);
    } finally {
      dom.btnAddFact.disabled = false;
    }
  }

  /* ================= 13. 人格编辑器 ================= */

  async function openPersona() {
    dom.modalLayer.hidden = false;
    dom.personaModal.hidden = false;
    dom.confirmModal.hidden = true;
    dom.personaInput.value = '';
    dom.personaInput.disabled = true;
    dom.personaInput.placeholder = '正在加载人格…';

    try {
      var data = await API.getMemory();
      state.memory = data;
      dom.personaInput.value = (data && data.profile) || '';
      dom.personaInput.placeholder = '在这里写下 VV 的人格（markdown）…';
    } catch (err) {
      dom.personaInput.placeholder = '加载失败，可以直接写新的内容';
      toast('加载人格失败：' + humanError(err), 'error', 3600);
    } finally {
      dom.personaInput.disabled = false;
      dom.personaInput.focus();
      try {
        dom.personaInput.setSelectionRange(0, 0);
        dom.personaInput.scrollTop = 0;
      } catch (e) { /* ignore */ }
    }
  }

  function closePersona() {
    if (!dom.personaModal.hidden) closeModals();
  }

  async function savePersona() {
    if (state.personaBusy) return;
    var profile = dom.personaInput.value;
    if (!profile.trim()) {
      toast('人格不能是空的', 'warn', 2200);
      return;
    }
    state.personaBusy = true;
    dom.btnPersonaSave.disabled = true;
    dom.btnPersonaSave.textContent = '保存中…';
    try {
      await API.savePersona(profile);
      if (state.memory) state.memory.profile = profile;
      toast('人格已更新，修改会立即生效', 'ok', 3200);
      closeModals();
    } catch (err) {
      toast('保存失败：' + humanError(err), 'error', 4000);
    } finally {
      state.personaBusy = false;
      dom.btnPersonaSave.disabled = false;
      dom.btnPersonaSave.textContent = '保存人格';
    }
  }

  /* ================= 14. 确认弹窗 ================= */

  var confirmAction = null;

  function openConfirm(cfg) {
    dom.modalLayer.hidden = false;
    dom.confirmModal.hidden = false;
    dom.personaModal.hidden = true;
    dom.confirmTitle.textContent = cfg.title || '确认';
    dom.confirmText.textContent = cfg.text || '';
    dom.btnConfirmOk.textContent = cfg.okText || '确定';
    dom.btnConfirmOk.className = cfg.danger === false ? 'primary-btn' : 'danger-btn';
    confirmAction = cfg.onOk || null;
    setTimeout(function () {
      dom.btnConfirmCancel.focus();
    }, 30);
  }

  function closeModals() {
    dom.modalLayer.hidden = true;
    dom.personaModal.hidden = true;
    dom.confirmModal.hidden = true;
    confirmAction = null;
  }

  async function onConfirmOk() {
    var fn = confirmAction;
    closeModals();
    if (fn) await fn();
  }

  /* ================= 15. 整理记忆 ================= */

  async function doReflect() {
    if (state.reflectBusy) return;
    state.reflectBusy = true;
    dom.btnReflect.disabled = true;
    dom.btnReflect.classList.add('busy');
    setActivity('VV 正在整理记忆…（CPU 上可能要一两分钟）');
    try {
      var res = await API.reflect();
      var added = res && typeof res.facts_added === 'number' ? res.facts_added : 0;
      toast(added > 0 ? '整理完成，新记住 ' + added + ' 条' : '整理完成，暂时没有新的发现', 'ok', 3600);
      await refreshMemory(true);
    } catch (err) {
      toast('整理失败：' + humanError(err), 'error', 4600);
    } finally {
      state.reflectBusy = false;
      dom.btnReflect.disabled = false;
      dom.btnReflect.classList.remove('busy');
      setActivity(null);
    }
  }

  /* ================= 16. 导出 ================= */

  function exportChat() {
    if (!state.messages.length) {
      toast('还没有可以导出的对话', 'warn', 2400);
      return;
    }
    var now = new Date();
    var lines = [
      '# VV 对话记录',
      '',
      '- 导出时间：' + fmtDateTime(now.toISOString()),
      '- 会话：' + (state.session || '新会话'),
      ''
    ];
    state.messages.forEach(function (msg) {
      if (!msg.content) return;
      lines.push('---');
      lines.push('');
      lines.push('## ' + (msg.role === 'user' ? '我' : 'VV') +
        (msg.ts ? ' · ' + fmtDateTime(msg.ts) : ''));
      lines.push('');
      lines.push(msg.content);
      lines.push('');
    });
    var name = 'VV-对话-' + now.getFullYear() + pad(now.getMonth() + 1) + pad(now.getDate()) +
      '-' + pad(now.getHours()) + pad(now.getMinutes()) + '.md';

    var blob = new Blob([lines.join('\n')], { type: 'text/markdown;charset=utf-8' });
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () {
      URL.revokeObjectURL(url);
    }, 5000);
    toast('对话已导出为 ' + name, 'ok', 3000);
  }

  /* ================= 17. 关闭 VV ================= */

  function askShutdown() {
    openConfirm({
      title: '关闭 VV？',
      text: IS_NATIVE
        ? '关闭后 VV 会退出，记忆会原样留在本机。下次双击 start.bat 或桌面快捷方式就能再叫醒它。'
        : '关闭后这个页面就不能继续聊天了，记忆会原样留在这枚 U 盘里。下次想找它，双击 start.bat 就行。',
      okText: '关闭 VV',
      danger: true,
      onOk: doShutdown
    });
  }

  async function doShutdown() {
    try {
      await API.shutdown();
      showShutdownOverlay();
    } catch (err) {
      toast('关闭请求没发出去：' + humanError(err), 'error', 4200);
    }
  }

  function showShutdownOverlay() {
    setStatus('offline');
    state.ready = false;
    dom.input.disabled = true;
    dom.btnSend.disabled = true;
    dom.shutdownOverlay.hidden = false;
    var overlayP = document.querySelector('.shutdown-overlay p');
    if (overlayP) {
      overlayP.innerHTML = IS_NATIVE
        ? '窗口马上会关闭。下次双击 <b>start.bat</b> 或桌面快捷方式就能再把它叫醒。'
        : '可以关闭这个页面了。下次双击 <b>start.bat</b> 就能再把它叫醒。';
    }
    setGenerating(false);
  }

  /* v3.1：Electron 原生窗口里去掉“网页”痕迹 */
  function applyNativeMode() {
    document.documentElement.classList.add('is-native');
    if (document.body) document.body.classList.add('is-native');
    var overlayP = document.querySelector('.shutdown-overlay p');
    if (overlayP) {
      overlayP.innerHTML = '窗口马上会关闭。下次双击 <b>start.bat</b> 或桌面快捷方式就能再把它叫醒。';
    }
    var hints = document.querySelectorAll('.foot-hint');
    hints.forEach(function (el) {
      el.textContent = 'Enter 发送 · Shift+Enter 换行 · 对话只保存在本机';
    });
  }

  /* ================= 18. 工作台：mock 数据（?mock=1） ================= */

  // 只是 XML 命名空间标识：让 data: URL 里的 SVG 被正确解析，不产生任何网络请求
  var SVG_NS = 'http' + '://www.w3.org/2000/svg';

  var LAYOUTS = [
    { value: 'title', label: '封面' },
    { value: 'bullets', label: '要点' },
    { value: 'two_col', label: '两栏' },
    { value: 'section', label: '章节' },
    { value: 'quote', label: '引用' },
    { value: 'end', label: '结尾' }
  ];

  var LAYOUT_LABELS = {
    title: '封面',
    bullets: '要点',
    two_col: '两栏',
    section: '章节',
    quote: '引用',
    end: '结尾'
  };

  var mockCloudReady = !/[?&]cloudready=0/.test(location.search);

  var mockPlus = {
    prefs: {
      output_dir: 'outbox',
      language: 'zh-CN',
      network: { enabled: false },
      llm: {
        provider: 'local',
        cloud: mockCloudReady
          ? { base_url: 'https://api.example.com/v1', api_key: 'sk-mock-demo', model: 'gpt-4o-mini' }
          : { base_url: '', api_key: '', model: '' }
      },
      evolution: {
        enabled: true,
        auto_apply: true,
        auto_restart: false,
        max_files: 8,
        max_total_chars: 150000
      },
      ppt: { theme: 'vv-dark', default_pages: 8, style_hint: '简洁、少字、结论先行' },
      image: {
        style_hint: '扁平、低饱和、深色背景',
        online_api: { enabled: false, base_url: '', api_key: '', model: '' }
      },
      video: { duration_default: 30, style_hint: '克制、科技感' },
      chat: { tone: '简洁直接' }
    },
    skills: [
      {
        id: 'ppt-basic',
        name: '做PPT',
        description: '从一句话主题生成可编辑的 .pptx，含大纲与演讲者备注',
        triggers: ['做PPT', '幻灯片', '演示文稿'],
        created: '2026-12-08',
        uses: 3
      },
      {
        id: 'meeting-notes',
        name: '会议纪要',
        description: '把散乱的聊天记录整理成结论先行的会议纪要',
        triggers: ['会议纪要', '整理会议', '纪要'],
        created: '2026-12-06',
        uses: 5
      },
      {
        id: 'chat-summary',
        name: '聊天总结',
        description: '把长对话压缩成三段以内的摘要，保留待办',
        triggers: ['总结', '摘要', '归纳'],
        created: '2026-12-03',
        uses: 2
      }
    ],
    seq: 0
  };

  function mockClone(value) {
    return JSON.parse(JSON.stringify(value));
  }

  function mockToday() {
    return new Date().toISOString().slice(0, 10);
  }

  function mockBlobUrl(content, mime) {
    try {
      var blob = new Blob([content], { type: mime || 'text/plain;charset=utf-8' });
      return URL.createObjectURL(blob);
    } catch (e) {
      return '';
    }
  }

  function mockExtractTriggers(content) {
    var match = /^>\s*触发[：:]\s*(.+)$/m.exec(String(content || ''));
    if (!match) return [];
    return match[1].split(/[\/、,，\s]+/).filter(Boolean).slice(0, 6);
  }

  function mockNode(x, y, w, h, title, sub, color) {
    var cx = x + w / 2;
    return '<rect x="' + x + '" y="' + y + '" width="' + w + '" height="' + h + '" rx="16" fill="#0f1a2c" stroke="' + color + '" stroke-width="2"/>' +
      '<text x="' + cx + '" y="' + (y + 54) + '" text-anchor="middle" fill="#e7edf7" font-family="Microsoft YaHei, sans-serif" font-size="26" font-weight="700">' + escapeHtml(title) + '</text>' +
      '<text x="' + cx + '" y="' + (y + 88) + '" text-anchor="middle" fill="#94a3b8" font-family="Microsoft YaHei, sans-serif" font-size="17">' + escapeHtml(sub) + '</text>';
  }

  function mockDiagramSvg(prompt) {
    var title = String(prompt || '离线示意图').slice(0, 22);
    var parts = [
      '<svg xmlns="' + SVG_NS + '" width="1280" height="720" viewBox="0 0 1280 720">',
      '<defs>',
      '<linearGradient id="m-bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#0a1220"/><stop offset="1" stop-color="#111a2e"/></linearGradient>',
      '<linearGradient id="m-line" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#22d3ee"/><stop offset="1" stop-color="#a78bfa"/></linearGradient>',
      '<marker id="m-arrow" markerWidth="12" markerHeight="12" refX="9" refY="6" orient="auto"><path d="M1 1 L10 6 L1 11 Z" fill="#67e8f9"/></marker>',
      '</defs>',
      '<rect x="0" y="0" width="1280" height="720" rx="22" fill="url(#m-bg)"/>',
      '<rect x="0" y="0" width="1280" height="720" rx="22" fill="none" stroke="#1e293b" stroke-width="2"/>',
      '<text x="80" y="92" fill="#e7edf7" font-family="Microsoft YaHei, sans-serif" font-size="42" font-weight="700">' + escapeHtml(title) + '</text>',
      '<text x="80" y="136" fill="#64748b" font-family="Microsoft YaHei, sans-serif" font-size="20">离线示意图 · 由本地模型生成结构图（mock 假数据）</text>',
      '<path d="M80 170 H1200" stroke="url(#m-line)" stroke-width="2" opacity="0.5"/>',
      mockNode(90, 250, 300, 120, '你的描述', '一句话需求', '#22d3ee'),
      mockNode(490, 250, 300, 120, '本地小模型', '转成结构图 JSON', '#a78bfa'),
      mockNode(890, 250, 300, 120, '结构图 JSON', '节点 · 连线 · 配色', '#22d3ee'),
      mockNode(490, 470, 300, 120, 'SVG 示意图', '本机生成，可离线打开', '#34d399'),
      '<path d="M390 310 H478" stroke="#67e8f9" stroke-width="3" marker-end="url(#m-arrow)"/>',
      '<path d="M790 310 H878" stroke="#67e8f9" stroke-width="3" marker-end="url(#m-arrow)"/>',
      '<path d="M1040 370 V530 H802" stroke="#67e8f9" stroke-width="3" fill="none" marker-end="url(#m-arrow)"/>',
      '<text x="90" y="676" fill="#475569" font-family="Microsoft YaHei, sans-serif" font-size="17">VV-Agent · outbox/image/ · 下载后可直接用浏览器打开</text>',
      '</svg>'
    ];
    return parts.join('');
  }

  function mockOutline(topic, pages) {
    var title = String(topic || '').trim() || '把 AI 装进 U 盘';
    var slides = [{
      layout: 'title',
      title: title,
      bullets: [],
      notes: '开场：一句话点题，然后给出结论。'
    }];
    var middle = [
      {
        layout: 'bullets',
        title: '为什么做这件事',
        bullets: ['离线可用：插上 U 盘就能用', '数据不出本机，记忆跟着走', '小模型也能干成几件实事'],
        notes: '强调离线与隐私。'
      },
      {
        layout: 'two_col',
        title: 'v1 到 v2 的变化',
        bullets: ['v1：聊天、记忆、反思、训练脚本', 'v2：工作台、技能库、偏好、自进化', '共同点：整套 runtime 都在 U 盘里'],
        notes: '左右分栏对比。'
      },
      {
        layout: 'section',
        title: '工作台：四件事',
        bullets: [],
        notes: '章节页，承上启下。'
      },
      {
        layout: 'bullets',
        title: 'PPT 与画图',
        bullets: ['大纲可改，再导出可编辑 .pptx', '离线示意图由结构图生成 SVG', '在线生图要自己配图片 API'],
        notes: '演示时现场打开工作台。'
      },
      {
        layout: 'quote',
        title: '“别把简单的事情做复杂。”',
        bullets: [],
        notes: '引用页，放慢节奏。'
      },
      {
        layout: 'bullets',
        title: '技能与偏好',
        bullets: ['任务日志沉淀成技能', '偏好注入 system prompt', '越用越顺手'],
        notes: '讲自进化闭环。'
      },
      {
        layout: 'two_col',
        title: '接下来做什么',
        bullets: ['短期：修 bug、补文档', '中期：LoRA 微调实验', '长期：更小更快的模型'],
        notes: '收尾前给路线图。'
      }
    ];
    var total = Math.max(4, Math.min(12, Number(pages) || 8));
    var i = 0;
    while (slides.length < total - 1) {
      slides.push(mockClone(middle[i % middle.length]));
      i += 1;
    }
    slides.push({
      layout: 'end',
      title: '谢谢',
      bullets: ['VV-Agent · 进化工作台版'],
      notes: '结尾：留下一个可执行的下一步。'
    });
    return {
      title: title,
      subtitle: 'VV-Agent · 本地生成 · ' + total + ' 页',
      theme: 'vv-dark',
      slides: slides.slice(0, total)
    };
  }

  function mockVideoScript(topic, duration) {
    var title = String(topic || '').trim() || '30 秒讲清 VV-Agent 是什么';
    var total = Number(duration) || 30;
    var mid = Math.max(20, total - 8);
    return [
      '# 视频脚本 · ' + title,
      '',
      '- 时长：约 ' + total + ' 秒',
      '- 风格：克制、科技感、口语化',
      '- 说明：本地模型只产出脚本 / 分镜，不渲染视频。',
      '',
      '## 分镜',
      '',
      '### 1 · 0–5 秒 · 开场',
      '- 画面：黑底，一枚 U 盘插进电脑，屏幕亮起「VV」。',
      '- 旁白：「不用联网，插上就能聊。」',
      '',
      '### 2 · 5–15 秒 · 是什么',
      '- 画面：聊天窗口、记忆面板快速切换。',
      '- 旁白：「它住在这枚 U 盘里，记得你说过的事。」',
      '',
      '### 3 · 15–' + mid + ' 秒 · 能做什么',
      '- 画面：工作台四个标签依次亮起：PPT / 画图 / 视频 / 技能。',
      '- 旁白：「PPT、示意图、视频脚本，都在本地做完。」',
      '',
      '### 4 · ' + mid + '–' + total + ' 秒 · 收尾',
      '- 画面：文件名出现在 outbox/ 目录，镜头拉远。',
      '- 旁白：「数据留在你手里。这就是 VV-Agent。」',
      '',
      '## 素材清单',
      '- 深色科技风背景 1 张（可复用工作台截图）',
      '- U 盘特写 1 段（手机拍即可）',
      '- 字幕：全部旁白',
      '',
      '## 注意事项',
      '- 不夸大：这是 1.5B 本地小模型，复杂任务会慢。',
      '- 视频文件需要外部工具合成，这里只给脚本。'
    ].join('\n');
  }

  function mockPptFile(outline) {
    var title = (outline && outline.title) || 'PPT';
    var safe = String(title).replace(/[\\/:*?"<>|\s]+/g, '').slice(0, 16) || '未命名';
    var file = '做PPT-' + safe + '.pptx';
    var slideCount = outline && Array.isArray(outline.slides) ? outline.slides.length : 8;
    return {
      file: file,
      path: 'outbox/ppt/' + file,
      url: mockBlobUrl('VV-Agent mock PPTX placeholder\n' + file + '\n', 'application/vnd.openxmlformats-officedocument.presentationml.presentation'),
      size: 210000 + slideCount * 26000
    };
  }

  async function mockGetPrefs() {
    await sleep(600);
    return { ok: true, preferences: mockClone(mockPlus.prefs) };
  }

  async function mockSavePrefs(prefs) {
    await sleep(600);
    mockPlus.prefs = mockClone(prefs || {});
    var llm = mockPlus.prefs.llm || {};
    var cloud = llm.cloud || {};
    var savedProvider = String(llm.provider || 'local').toLowerCase();
    mockAgent.provider = ['cloud', 'net'].indexOf(savedProvider) >= 0 ? savedProvider : 'local';
    mockAgent.cloud.provider = mockAgent.provider;
    mockAgent.cloud.base_url = String(cloud.base_url || '');
    mockAgent.cloud.model = String(cloud.model || '');
    if (cloud.api_key) mockAgent.cloud.has_key = !!String(cloud.api_key).trim();
    mockAgent.cloud.configured = !!(mockAgent.cloud.base_url && mockAgent.cloud.model && mockAgent.cloud.has_key);
    mockAgent.network = !!(mockPlus.prefs.network && mockPlus.prefs.network.enabled);
    return { ok: true, preferences: mockClone(mockPlus.prefs) };
  }

  async function mockGetSkills() {
    await sleep(500);
    return { ok: true, skills: mockClone(mockPlus.skills) };
  }

  async function mockPptOutlineReq(topic, pages) {
    await sleep(1500);
    return { ok: true, outline: mockOutline(topic, pages) };
  }

  async function mockPptRenderReq(outline) {
    await sleep(1500);
    return Object.assign({ ok: true }, mockPptFile(outline));
  }

  async function mockImageReq(prompt, kind) {
    await sleep(1500);
    if (kind === 'online') {
      var api = mockPlus.prefs.image.online_api;
      if (!api.enabled || !api.base_url || !api.api_key || !api.model) {
        var err = new Error('未配置在线生图 API');
        err.hint = '在「偏好」里填写图片 API，或改用离线示意图（kind=diagram）。';
        throw err;
      }
    }
    var svg = mockDiagramSvg(prompt);
    var file = '图-示意图.svg';
    return {
      ok: true,
      file: file,
      path: 'outbox/image/' + file,
      url: 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg),
      size: svg.length
    };
  }

  async function mockVideoReq(topic, duration) {
    await sleep(1500);
    var content = mockVideoScript(topic, duration);
    var safe = String(topic || '短视频').replace(/[\\/:*?"<>|\s]+/g, '').slice(0, 16) || '短视频';
    var file = '视频脚本-' + safe + '.md';
    return {
      ok: true,
      file: file,
      path: 'outbox/video/' + file,
      url: mockBlobUrl(content, 'text/markdown;charset=utf-8'),
      size: content.length,
      content: content
    };
  }

  async function mockSedimentReq() {
    await sleep(1500);
    return {
      ok: true,
      draft: {
        name: '做周报PPT',
        description: '把本周任务日志整理成一份可直接讲的周报 PPT',
        content: [
          '# 做周报PPT',
          '> 触发：周报 / 做PPT / 汇报',
          '> 描述：把本周任务日志整理成一份可直接讲的周报 PPT',
          '',
          '## 步骤',
          '1. 从 memory/tasks.jsonl 取最近 7 天的任务。',
          '2. 按「完成 / 进行中 / 风险」分组。',
          '3. 用工作台 PPT 生成大纲，页数 8，风格「结论先行」。',
          '4. 每页不超过 3 个要点，一个要点不超过 20 字。',
          '',
          '## 模板/规范',
          '- 第一页：结论 + 一个数字',
          '- 中间页：每页一件事',
          '- 最后一页：下周计划',
          '',
          '## 注意事项',
          '- 不写没有数据的形容词。',
          '- 风险要给出下一步动作。'
        ].join('\n')
      },
      suggested_preferences: {
        ppt: { style_hint: '周报风格：结论先行、数据说话、每页一件事' }
      }
    };
  }

  async function mockCreateSkillReq(input) {
    await sleep(900);
    mockPlus.seq += 1;
    var content = String(input.content || '');
    var skill = {
      id: 'skill-' + mockPlus.seq,
      name: String(input.name || '').trim() || '未命名技能',
      description: String(input.description || '').trim(),
      triggers: mockExtractTriggers(content),
      created: mockToday(),
      uses: 0
    };
    mockPlus.skills.unshift(skill);
    return { ok: true, skill: mockClone(skill) };
  }

  async function mockDeleteSkillReq(id) {
    await sleep(500);
    mockPlus.skills = mockPlus.skills.filter(function (skill) {
      return skill.id !== id;
    });
    return { ok: true };
  }

  /* ================= 19. 工作台：API 层（mock / 真实同源） ================= */

  function ensureOk(data) {
    if (data && data.ok === false) {
      var err = new Error(data.error || '操作没有成功');
      if (data.hint) err.hint = data.hint;
      throw err;
    }
    return data || {};
  }

  function jsonPost(path, payload) {
    return requestJson(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload || {})
    });
  }

  API.getPreferences = async function () {
    if (IS_MOCK) return mockGetPrefs();
    return ensureOk(await requestJson('/api/preferences', { cache: 'no-store' }));
  };

  API.savePreferences = async function (preferences) {
    if (IS_MOCK) return mockSavePrefs(preferences);
    return ensureOk(await jsonPost('/api/preferences', { preferences: preferences }));
  };

  API.getSkills = async function () {
    if (IS_MOCK) return mockGetSkills();
    return ensureOk(await requestJson('/api/skills', { cache: 'no-store' }));
  };

  API.createSkill = async function (payload) {
    if (IS_MOCK) return mockCreateSkillReq(payload);
    return ensureOk(await jsonPost('/api/skills', payload));
  };

  API.deleteSkill = async function (id) {
    if (IS_MOCK) return mockDeleteSkillReq(id);
    return ensureOk(await requestJson('/api/skills/' + encodeURIComponent(id), { method: 'DELETE' }));
  };

  API.sedimentSkill = async function (session) {
    if (IS_MOCK) return mockSedimentReq();
    return ensureOk(await jsonPost('/api/skills/sediment', { session: session || null }));
  };

  API.pptOutline = async function (topic, pages, styleHint) {
    if (IS_MOCK) return mockPptOutlineReq(topic, pages);
    return ensureOk(await jsonPost('/api/tools/ppt/outline', {
      topic: topic,
      pages: pages,
      style_hint: styleHint || ''
    }));
  };

  API.pptRender = async function (outline, theme) {
    if (IS_MOCK) return mockPptRenderReq(outline);
    return ensureOk(await jsonPost('/api/tools/ppt/render', {
      outline: outline,
      theme: theme || 'vv-dark'
    }));
  };

  API.imageGenerate = async function (payload) {
    if (IS_MOCK) return mockImageReq(payload.prompt, payload.kind);
    return ensureOk(await jsonPost('/api/tools/image', payload));
  };

  API.videoGenerate = async function (payload) {
    if (IS_MOCK) return mockVideoReq(payload.topic, payload.duration);
    return ensureOk(await jsonPost('/api/tools/video', payload));
  };

  /* ================= 20. 工作台：通用工具与面板开关 ================= */

  function mk(tag, cls, text) {
    var el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined && text !== null) el.textContent = text;
    return el;
  }

  function setBusy(btn, on, label) {
    if (!btn) return;
    if (on) {
      if (!btn.dataset.idleLabel) btn.dataset.idleLabel = btn.textContent;
      btn.textContent = label || '处理中…';
      btn.disabled = true;
      btn.classList.add('is-busy');
    } else {
      if (btn.dataset.idleLabel) btn.textContent = btn.dataset.idleLabel;
      btn.disabled = false;
      btn.classList.remove('is-busy');
    }
  }

  function setWbError(el, message) {
    if (!el) return;
    if (!message) {
      el.hidden = true;
      el.textContent = '';
      return;
    }
    el.hidden = false;
    el.textContent = message;
  }

  function wbErrorText(prefix, err) {
    var msg = humanError(err);
    msg = prefix ? prefix + '：' + msg : msg;
    if (err && err.hint) msg += '\n' + err.hint;
    return msg;
  }

  function fmtSize(bytes) {
    var n = Number(bytes);
    if (!isFinite(n) || n <= 0) return '大小未知';
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    return (n / 1024 / 1024).toFixed(2) + ' MB';
  }

  function safeUrl(url) {
    var s = String(url || '');
    if (/^\/\//.test(s)) return '';
    if (/^(?:\/|\.{0,2}\/|data:image\/|blob:)/.test(s)) return s;
    return '';
  }

  function fileIconText(name) {
    var ext = /\.([a-z0-9]+)$/i.exec(String(name || ''));
    return ext ? ext[1].toUpperCase().slice(0, 4) : 'FILE';
  }

  function wbMaskShow() {
    if (!dom.wbMask) return;
    dom.wbMask.hidden = false;
    requestAnimationFrame(function () {
      dom.wbMask.classList.add('show');
    });
  }

  function wbMaskHideIfIdle() {
    if (!dom.wbMask) return;
    if (dom.workbench.classList.contains('open') ||
        dom.prefsDrawer.classList.contains('open') ||
        dom.agentDrawer.classList.contains('open') ||
        dom.docDrawer.classList.contains('open') ||
        dom.evolveDrawer.classList.contains('open') ||
        dom.auditDrawer.classList.contains('open')) return;
    dom.wbMask.classList.remove('show');
    setTimeout(function () {
      if (!dom.workbench.classList.contains('open') &&
          !dom.prefsDrawer.classList.contains('open') &&
          !dom.agentDrawer.classList.contains('open') &&
          !dom.docDrawer.classList.contains('open') &&
          !dom.evolveDrawer.classList.contains('open') &&
          !dom.auditDrawer.classList.contains('open')) {
        dom.wbMask.hidden = true;
      }
    }, 320);
  }

  function openWorkbench(tab) {
    dom.workbench.classList.add('open');
    dom.workbench.setAttribute('aria-hidden', 'false');
    wbMaskShow();
    if (tab) switchWorkbenchTab(tab);
    if (!state.wb.prefs) loadPreferences(true).catch(function () { /* 打开偏好面板时会再提示 */ });
  }

  function closeWorkbench() {
    dom.workbench.classList.remove('open');
    dom.workbench.setAttribute('aria-hidden', 'true');
    wbMaskHideIfIdle();
  }

  function openPrefs() {
    dom.prefsDrawer.classList.add('open');
    dom.prefsDrawer.setAttribute('aria-hidden', 'false');
    wbMaskShow();
    loadPreferences(false).then(function () {
      /* 联网以 /api/status.network_enabled 为准，避免和顶部开关不一致 */
      syncNetworkControls();
      refreshSystemStatus(true).catch(function () { /* 静默 */ });
    }).catch(function () { /* toast 已提示 */ });
    loadCloudSettings(true).catch(function () { /* 静默 */ });
  }

  function closePrefs() {
    dom.prefsDrawer.classList.remove('open');
    dom.prefsDrawer.setAttribute('aria-hidden', 'true');
    wbMaskHideIfIdle();
  }

  function closeWbPanels() {
    if (dom.prefsDrawer.classList.contains('open')) {
      closePrefs();
      return;
    }
    if (dom.agentDrawer.classList.contains('open')) {
      closeAgent();
      return;
    }
    if (dom.docDrawer.classList.contains('open')) {
      closeDocDrawer();
      return;
    }
    if (dom.evolveDrawer.classList.contains('open')) {
      closeEvolveDrawer();
      return;
    }
    if (dom.auditDrawer.classList.contains('open')) {
      closeAudit();
      return;
    }
    closeWorkbench();
  }

  function switchWorkbenchTab(tab) {
    var found = false;
    var tabs = dom.wbTabs.querySelectorAll('.wb-tab');
    tabs.forEach(function (btn) {
      var on = btn.getAttribute('data-tab') === tab;
      if (on) found = true;
      btn.classList.toggle('is-active', on);
      btn.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    if (!found) tab = 'ppt';
    var panes = dom.workbench.querySelectorAll('.wb-pane');
    panes.forEach(function (pane) {
      pane.classList.toggle('is-active', pane.getAttribute('data-pane') === tab);
    });
    state.wb.tab = tab;
    if (tab === 'skills' && !state.wb.skills) {
      loadSkills(false).catch(function () { /* toast 已提示 */ });
    }
    if (tab === 'image') {
      syncImageKindUI();
      renderImageResults();
    }
    if (tab === 'video') renderVideoResults();
    if (tab === 'ppt') renderPptResults();
  }

  /* ================= 21. 工作台：PPT ================= */

  function setPptStage(steps, text) {
    if (!dom.pptStage) return;
    if (state.wb.stageTimer) {
      clearTimeout(state.wb.stageTimer);
      state.wb.stageTimer = null;
    }
    dom.pptStage.hidden = false;
    var isDone = steps.length > 0 && steps[steps.length - 1] === 'done';
    var nodes = dom.pptStage.querySelectorAll('.wb-step');
    nodes.forEach(function (el) {
      var idx = steps.indexOf(el.getAttribute('data-step'));
      el.classList.toggle('active', !isDone && idx === steps.length - 1);
      el.classList.toggle('done', isDone || (idx !== -1 && idx < steps.length - 1));
    });
    dom.pptStageText.textContent = text || '';
  }

  function hidePptStage() {
    if (!dom.pptStage) return;
    dom.pptStage.hidden = true;
  }

  function normalizeOutline(outline, pages, topic) {
    var src = outline && typeof outline === 'object' ? outline : {};
    var slides = Array.isArray(src.slides) ? src.slides.filter(function (s) {
      return s && typeof s === 'object';
    }) : [];
    if (!slides.length) {
      slides = [
        { layout: 'title', title: topic || '未命名 PPT', bullets: [], notes: '' },
        { layout: 'end', title: '谢谢', bullets: [], notes: '' }
      ];
    }
    return {
      title: src.title || topic || '未命名 PPT',
      subtitle: src.subtitle || '',
      theme: src.theme || 'vv-dark',
      slides: slides.map(function (slide) {
        var layout = LAYOUT_LABELS[slide.layout] ? slide.layout : 'bullets';
        var bullets = Array.isArray(slide.bullets) ? slide.bullets.map(String)
          : typeof slide.bullets === 'string' ? slide.bullets.split('\n') : [];
        return {
          layout: layout,
          title: String(slide.title || ''),
          bullets: bullets.filter(function (b) { return String(b).trim(); }),
          notes: String(slide.notes || '')
        };
      })
    };
  }

  function makeSlideEditor(slide, index) {
    var card = mk('div', 'wb-slide');
    card.dataset.index = String(index);

    var head = mk('div', 'wb-slide-head');
    head.appendChild(mk('span', 'wb-slide-index', String(index + 1).padStart(2, '0')));

    var layoutSel = mk('select', 'wb-slide-layout');
    layoutSel.setAttribute('aria-label', '第 ' + (index + 1) + ' 页版式');
    LAYOUTS.forEach(function (opt) {
      var o = mk('option', null, opt.label);
      o.value = opt.value;
      if (opt.value === slide.layout) o.selected = true;
      layoutSel.appendChild(o);
    });
    head.appendChild(layoutSel);
    card.appendChild(head);

    var titleInput = mk('input', 'wb-slide-title');
    titleInput.type = 'text';
    titleInput.maxLength = 120;
    titleInput.value = slide.title || '';
    titleInput.placeholder = '这一页的标题';
    titleInput.setAttribute('aria-label', '第 ' + (index + 1) + ' 页标题');
    card.appendChild(titleInput);

    var bullets = mk('textarea', 'wb-slide-bullets');
    bullets.rows = 3;
    bullets.value = (slide.bullets || []).join('\n');
    bullets.placeholder = '每行一个要点';
    bullets.setAttribute('aria-label', '第 ' + (index + 1) + ' 页要点');
    card.appendChild(bullets);

    var notes = mk('input', 'wb-slide-notes');
    notes.type = 'text';
    notes.maxLength = 200;
    notes.value = slide.notes || '';
    notes.placeholder = '演讲者备注（可空）';
    notes.setAttribute('aria-label', '第 ' + (index + 1) + ' 页备注');
    card.appendChild(notes);

    return card;
  }

  function renderOutlineEditor() {
    var outline = state.wb.outline;
    if (!outline || !dom.pptOutlineList) return;
    dom.pptOutlineTitle.value = outline.title || '';
    dom.pptOutlineSubtitle.value = outline.subtitle || '';
    dom.pptOutlineList.innerHTML = '';
    (outline.slides || []).forEach(function (slide, index) {
      dom.pptOutlineList.appendChild(makeSlideEditor(slide, index));
    });
    dom.pptSlideCount.textContent = (outline.slides || []).length + ' 页';
    dom.pptOutlineCard.hidden = false;
  }

  function collectOutlineFromDom() {
    var base = state.wb.outline || {};
    var slides = [];
    var cards = dom.pptOutlineList.querySelectorAll('.wb-slide');
    cards.forEach(function (card) {
      var layoutSel = card.querySelector('.wb-slide-layout');
      var titleInput = card.querySelector('.wb-slide-title');
      var bullets = card.querySelector('.wb-slide-bullets');
      var notes = card.querySelector('.wb-slide-notes');
      slides.push({
        layout: layoutSel ? layoutSel.value : 'bullets',
        title: titleInput ? titleInput.value.trim() : '',
        bullets: bullets ? bullets.value.split('\n').map(function (line) {
          return line.trim();
        }).filter(Boolean) : [],
        notes: notes ? notes.value.trim() : ''
      });
    });
    return {
      title: dom.pptOutlineTitle.value.trim() || base.title || '',
      subtitle: dom.pptOutlineSubtitle.value.trim(),
      theme: base.theme || 'vv-dark',
      slides: slides
    };
  }

  async function generatePptOutline() {
    if (state.wb.busy.ppt) return;
    var topic = dom.pptTopic.value.trim();
    if (!topic) {
      dom.pptTopic.focus();
      toast('先写个 PPT 主题', 'warn', 2200);
      return;
    }
    var pages = Number(dom.pptPages.value) || 8;
    var styleHint = dom.pptStyle.value.trim();
    state.wb.busy.ppt = true;
    setBusy(dom.btnPptOutline, true, '生成大纲中…');
    setBusy(dom.btnPptReset, true, '生成中…');
    dom.btnPptRender.disabled = true;
    setWbError(dom.pptError, '');
    setWbError(dom.pptRenderError, '');
    setPptStage(['outline'], '正在生成大纲…本地小模型要 20–90 秒，先别关页面。');
    try {
      var data = await API.pptOutline(topic, pages, styleHint);
      state.wb.outline = normalizeOutline(data.outline, pages, topic);
      renderOutlineEditor();
      hidePptStage();
      toast('大纲生成好了，每一页都能直接改', 'ok', 2600);
    } catch (err) {
      hidePptStage();
      setWbError(dom.pptError, wbErrorText('生成大纲失败', err));
      toast('生成大纲失败：' + humanError(err), 'error', 4600);
    } finally {
      state.wb.busy.ppt = false;
      setBusy(dom.btnPptOutline, false);
      setBusy(dom.btnPptReset, false);
      dom.btnPptRender.disabled = false;
    }
  }

  async function renderPptx() {
    if (state.wb.busy.ppt) return;
    if (!state.wb.outline) {
      toast('先生成大纲，再导出 PPTX', 'warn', 2400);
      return;
    }
    var outline = collectOutlineFromDom();
    if (!outline.slides.length) {
      toast('大纲里一页都没有，先生成大纲', 'warn', 2400);
      return;
    }
    state.wb.outline = outline;
    var theme = (state.wb.prefs && state.wb.prefs.ppt && state.wb.prefs.ppt.theme) || outline.theme || 'vv-dark';
    state.wb.busy.ppt = true;
    setBusy(dom.btnPptRender, true, '排版中…');
    dom.btnPptOutline.disabled = true;
    dom.btnPptReset.disabled = true;
    setWbError(dom.pptRenderError, '');
    setPptStage(['outline', 'render'], '正在排版，生成可编辑的 .pptx…');
    try {
      var data = await API.pptRender(outline, theme);
      pushResult(state.wb.pptResults, {
        kind: 'file',
        file: data.file,
        url: data.url,
        size: data.size,
        path: data.path
      });
      renderPptResults();
      setPptStage(['outline', 'render', 'done'], '排版完成，文件已经写进 outbox/ 目录。');
      toast('PPTX 生成好了，在下面的结果卡片里下载', 'ok', 3200);
      state.wb.stageTimer = setTimeout(hidePptStage, 1600);
      if (dom.pptResults.firstElementChild) {
        dom.pptResults.firstElementChild.scrollIntoView({ block: 'nearest' });
      }
    } catch (err) {
      hidePptStage();
      setWbError(dom.pptRenderError, wbErrorText('生成 PPTX 失败', err));
      toast('生成 PPTX 失败：' + humanError(err), 'error', 4600);
    } finally {
      state.wb.busy.ppt = false;
      setBusy(dom.btnPptRender, false);
      dom.btnPptOutline.disabled = false;
      dom.btnPptReset.disabled = false;
    }
  }

  /* ================= 22. 工作台：画图 / 视频 / 技能 / 结果卡片 ================= */

  function pushResult(list, item) {
    list.unshift(item);
    if (list.length > 6) list.length = 6;
  }

  function makeResultCard(item) {
    var card = mk('div', 'wb-result');

    if (item.kind === 'image') {
      var src = safeUrl(item.url);
      if (src) {
        var thumb = mk('img', 'wb-thumb');
        thumb.alt = item.file || '生成的图片';
        thumb.src = src;
        thumb.addEventListener('error', function () {
          thumb.remove();
          card.insertBefore(mk('div', 'wb-thumb-fallback', '预览加载失败，可直接下载'), card.firstChild);
        });
        card.appendChild(thumb);
      } else {
        card.appendChild(mk('div', 'wb-thumb-fallback', '没有可预览的图片'));
      }
    } else {
      card.appendChild(mk('div', 'wb-file-icon', fileIconText(item.file)));
    }

    var main = mk('div', 'wb-result-main');
    main.appendChild(mk('div', 'wb-result-name', item.file || '生成文件'));
    var meta = fmtSize(item.size) + ' · ';
    meta += item.path || (item.kind === 'image' ? 'outbox/image/' : 'outbox/');
    main.appendChild(mk('div', 'wb-result-meta', meta));

    if (item.content) {
      var preview = mk('div', 'wb-preview md');
      preview.innerHTML = renderMarkdown(item.content);
      main.appendChild(preview);
    }

    var actions = mk('div', 'wb-result-actions');
    var href = safeUrl(item.url);
    if (href) {
      var link = mk('a', 'dl-btn', '下载');
      link.href = href;
      link.download = item.file || '';
      link.title = '下载 ' + (item.file || '生成文件');
      actions.appendChild(link);
    } else {
      actions.appendChild(mk('span', 'wb-tip', '没有可下载的地址'));
    }
    main.appendChild(actions);

    card.appendChild(main);
    return card;
  }

  function renderResultList(container, list, emptyText) {
    if (!container) return;
    container.innerHTML = '';
    if (!list.length) {
      if (emptyText) container.appendChild(mk('div', 'wb-empty', emptyText));
      return;
    }
    list.forEach(function (item) {
      container.appendChild(makeResultCard(item));
    });
  }

  function renderPptResults() {
    renderResultList(dom.pptResults, state.wb.pptResults, '');
  }

  function renderImageResults() {
    renderResultList(dom.imageResults, state.wb.imageResults, '还没有图片。写好画面描述，点「生成图片」。');
    if (dom.imageCount) dom.imageCount.textContent = state.wb.imageResults.length + ' 个';
  }

  function renderVideoResults() {
    renderResultList(dom.videoResults, state.wb.videoResults, '还没有脚本。写好主题和时长，点「生成脚本」。');
  }

  function onlineImageEnabled() {
    var prefs = state.wb.prefs;
    return !!(prefs && prefs.image && prefs.image.online_api && prefs.image.online_api.enabled);
  }

  function updateRadioPills() {
    if (!dom.imgKindWrap) return;
    var pills = dom.imgKindWrap.querySelectorAll('.radio-pill');
    pills.forEach(function (pill) {
      var input = pill.querySelector('input');
      pill.classList.toggle('is-checked', !!(input && input.checked));
    });
  }

  function selectImageKind(kind) {
    state.wb.imageKind = kind === 'online' ? 'online' : 'diagram';
    if (!dom.imgKindWrap) return;
    var radios = dom.imgKindWrap.querySelectorAll('input[name="imgKind"]');
    radios.forEach(function (radio) {
      radio.checked = radio.value === state.wb.imageKind;
    });
    updateRadioPills();
  }

  function syncImageKindUI() {
    var enabled = onlineImageEnabled();
    var pill = dom.imgKindWrap ? dom.imgKindWrap.querySelector('[data-kind="online"]') : null;
    if (pill) {
      pill.classList.toggle('is-disabled', !enabled);
      var input = pill.querySelector('input');
      if (input) input.disabled = !enabled;
    }
    if (dom.imgOnlineHint) dom.imgOnlineHint.hidden = enabled;
    if (!enabled && state.wb.imageKind === 'online') selectImageKind('diagram');
    updateRadioPills();
  }

  async function generateImage() {
    if (state.wb.busy.image) return;
    var prompt = dom.imgPrompt.value.trim();
    if (!prompt) {
      dom.imgPrompt.focus();
      toast('先写点画面描述', 'warn', 2200);
      return;
    }
    var kind = state.wb.imageKind;
    if (kind === 'online' && !onlineImageEnabled()) {
      setWbError(dom.imageError, '在线生图未启用：在「偏好」里勾选「启用在线生图 API」并填好接口地址、密钥和模型，或者改用离线示意图。');
      toast('在线生图还没配置，先去「偏好」里填图片 API', 'warn', 4200);
      return;
    }
    state.wb.busy.image = true;
    setBusy(dom.btnImageGen, true, '生成中…');
    setWbError(dom.imageError, '');
    try {
      var data = await API.imageGenerate({ prompt: prompt, kind: kind, width: 1280, height: 720 });
      pushResult(state.wb.imageResults, {
        kind: 'image',
        file: data.file,
        url: data.url,
        size: data.size,
        path: data.path,
        mode: kind
      });
      renderImageResults();
      toast('图片生成好了', 'ok', 2400);
      if (dom.imageResults.firstElementChild) {
        dom.imageResults.firstElementChild.scrollIntoView({ block: 'nearest' });
      }
    } catch (err) {
      setWbError(dom.imageError, wbErrorText('生成图片失败', err));
      toast('生成图片失败：' + humanError(err), 'error', 4600);
    } finally {
      state.wb.busy.image = false;
      setBusy(dom.btnImageGen, false);
    }
  }

  async function generateVideo() {
    if (state.wb.busy.video) return;
    var topic = dom.videoTopic.value.trim();
    if (!topic) {
      dom.videoTopic.focus();
      toast('先写个视频主题', 'warn', 2200);
      return;
    }
    var duration = Number(dom.videoDuration.value) || 30;
    var style = dom.videoStyle.value.trim();
    state.wb.busy.video = true;
    setBusy(dom.btnVideoGen, true, '生成中…');
    setWbError(dom.videoError, '');
    try {
      var data = await API.videoGenerate({ topic: topic, duration: duration, style: style });
      pushResult(state.wb.videoResults, {
        kind: 'file',
        file: data.file,
        url: data.url,
        size: data.size,
        path: data.path,
        content: data.content
      });
      renderVideoResults();
      toast('脚本生成好了；视频需要你自己剪', 'ok', 3000);
      if (dom.videoResults.firstElementChild) {
        dom.videoResults.firstElementChild.scrollIntoView({ block: 'nearest' });
      }
    } catch (err) {
      setWbError(dom.videoError, wbErrorText('生成视频脚本失败', err));
      toast('生成视频脚本失败：' + humanError(err), 'error', 4600);
    } finally {
      state.wb.busy.video = false;
      setBusy(dom.btnVideoGen, false);
    }
  }

  function normalizeTriggers(value) {
    if (Array.isArray(value)) {
      return value.filter(Boolean).map(String).slice(0, 6);
    }
    if (typeof value === 'string') {
      return value.split(/[\/、,，\s]+/).filter(Boolean).slice(0, 6);
    }
    return [];
  }

  async function loadSkills(silent) {
    try {
      var data = await API.getSkills();
      state.wb.skills = Array.isArray(data.skills) ? data.skills : [];
      renderSkillList();
      return state.wb.skills;
    } catch (err) {
      if (!silent) {
        setWbError(dom.skillsError, wbErrorText('加载技能失败', err));
        toast('加载技能失败：' + humanError(err), 'error', 3600);
      }
      throw err;
    }
  }

  function renderSkillList() {
    if (!dom.skillList) return;
    var list = state.wb.skills || [];
    dom.skillList.innerHTML = '';
    if (!list.length) {
      dom.skillList.appendChild(mk('div', 'wb-empty', '技能库还是空的。把最近的任务沉淀一条，或者手动新建。'));
      return;
    }
    list.forEach(function (skill) {
      var item = mk('div', 'wb-skill');
      var main = mk('div', 'wb-skill-main');

      var nameRow = mk('div', 'wb-skill-name');
      nameRow.appendChild(mk('span', null, skill.name || skill.id || '未命名技能'));
      if (skill.uses) nameRow.appendChild(mk('span', 'wb-skill-uses', '用过 ' + skill.uses + ' 次'));
      main.appendChild(nameRow);

      if (skill.description) main.appendChild(mk('div', 'wb-skill-desc', skill.description));

      var meta = mk('div', 'wb-skill-meta');
      normalizeTriggers(skill.triggers).forEach(function (trigger) {
        meta.appendChild(mk('span', 'wb-trigger', trigger));
      });
      if (skill.created) meta.appendChild(mk('span', 'wb-skill-date', '创建于 ' + skill.created));
      main.appendChild(meta);

      var del = mk('button', 'wb-skill-del', '删除');
      del.type = 'button';
      del.title = '删除这个技能';
      del.addEventListener('click', function () {
        askDeleteSkill(skill);
      });

      item.appendChild(main);
      item.appendChild(del);
      dom.skillList.appendChild(item);
    });
  }

  function askDeleteSkill(skill) {
    openConfirm({
      title: '删除技能？',
      text: '「' + (skill.name || skill.id) + '」会从 skills/ 目录删掉，之后不会自动注入提示词。',
      okText: '删除',
      danger: true,
      onOk: async function () {
        try {
          await API.deleteSkill(skill.id);
          toast('技能已删除', 'ok', 2000);
          state.wb.skills = null;
          await loadSkills(true);
        } catch (err) {
          toast('删除技能失败：' + humanError(err), 'error', 3600);
        }
      }
    });
  }

  async function sedimentSkill() {
    if (state.wb.busy.sediment) return;
    state.wb.busy.sediment = true;
    setBusy(dom.btnSkillSediment, true, '正在沉淀…');
    setWbError(dom.skillsError, '');
    try {
      var data = await API.sedimentSkill(state.session || null);
      var draft = data && data.draft ? data.draft : null;
      if (!draft) throw new Error('模型没有给出技能草稿');
      state.wb.draft = draft;
      dom.draftName.value = draft.name || '';
      dom.draftDesc.value = draft.description || '';
      dom.draftContent.value = draft.content || '';
      var suggestion = data.suggested_preferences;
      if (suggestion && Object.keys(suggestion).length) {
        dom.draftSuggestion.hidden = false;
        dom.draftSuggestion.textContent = '模型还建议把这些偏好固化下来（确认无误可以到「偏好」里改）：\n' +
          JSON.stringify(suggestion, null, 2);
      } else {
        dom.draftSuggestion.hidden = true;
        dom.draftSuggestion.textContent = '';
      }
      dom.skillDraftCard.hidden = false;
      setWbError(dom.skillDraftError, '');
      dom.skillDraftCard.scrollIntoView({ block: 'nearest' });
      toast('沉淀出一份技能草稿，确认后再保存', 'ok', 3200);
    } catch (err) {
      setWbError(dom.skillsError, wbErrorText('沉淀技能失败', err));
      toast('沉淀技能失败：' + humanError(err), 'error', 4200);
    } finally {
      state.wb.busy.sediment = false;
      setBusy(dom.btnSkillSediment, false);
    }
  }

  function clearDraft() {
    state.wb.draft = null;
    if (dom.skillDraftCard) dom.skillDraftCard.hidden = true;
    if (dom.draftName) dom.draftName.value = '';
    if (dom.draftDesc) dom.draftDesc.value = '';
    if (dom.draftContent) dom.draftContent.value = '';
    if (dom.draftSuggestion) {
      dom.draftSuggestion.hidden = true;
      dom.draftSuggestion.textContent = '';
    }
    setWbError(dom.skillDraftError, '');
  }

  async function saveDraftSkill() {
    if (state.wb.busy.draft) return;
    var name = dom.draftName.value.trim();
    var description = dom.draftDesc.value.trim();
    var content = dom.draftContent.value;
    if (!name) {
      dom.draftName.focus();
      toast('给技能起个名字', 'warn', 2200);
      return;
    }
    if (!content.trim()) {
      dom.draftContent.focus();
      toast('技能正文不能是空的', 'warn', 2200);
      return;
    }
    state.wb.busy.draft = true;
    setBusy(dom.btnDraftSave, true, '保存中…');
    setWbError(dom.skillDraftError, '');
    try {
      var data = await API.createSkill({ name: name, description: description, content: content });
      toast('技能已保存：' + ((data.skill && data.skill.name) || name), 'ok', 3000);
      clearDraft();
      state.wb.skills = null;
      await loadSkills(true);
    } catch (err) {
      setWbError(dom.skillDraftError, wbErrorText('保存技能失败', err));
      toast('保存技能失败：' + humanError(err), 'error', 4200);
    } finally {
      state.wb.busy.draft = false;
      setBusy(dom.btnDraftSave, false);
    }
  }

  async function createSkillManual() {
    if (state.wb.busy.create) return;
    var name = dom.newSkillName.value.trim();
    var description = dom.newSkillDesc.value.trim();
    var content = dom.newSkillContent.value;
    if (!name) {
      dom.newSkillName.focus();
      toast('给技能起个名字', 'warn', 2200);
      return;
    }
    if (!content.trim()) {
      dom.newSkillContent.focus();
      toast('技能正文不能是空的', 'warn', 2200);
      return;
    }
    state.wb.busy.create = true;
    setBusy(dom.btnSkillCreate, true, '保存中…');
    setWbError(dom.skillCreateError, '');
    try {
      var data = await API.createSkill({ name: name, description: description, content: content });
      toast('技能已保存：' + ((data.skill && data.skill.name) || name), 'ok', 3000);
      dom.newSkillName.value = '';
      dom.newSkillDesc.value = '';
      dom.newSkillContent.value = '';
      state.wb.skills = null;
      await loadSkills(true);
    } catch (err) {
      setWbError(dom.skillCreateError, wbErrorText('保存技能失败', err));
      toast('保存技能失败：' + humanError(err), 'error', 4200);
    } finally {
      state.wb.busy.create = false;
      setBusy(dom.btnSkillCreate, false);
    }
  }

  /* ================= 23. 偏好面板 ================= */

  function setSelectValue(sel, value) {
    if (!sel) return;
    var v = String(value);
    var matched = false;
    for (var i = 0; i < sel.options.length; i++) {
      if (sel.options[i].value === v) {
        sel.selectedIndex = i;
        matched = true;
        break;
      }
    }
    if (!matched) sel.value = v;
  }

  function applyPrefsToForm() {
    var prefs = state.wb.prefs || {};
    var ppt = prefs.ppt || {};
    var image = prefs.image || {};
    var online = image.online_api || {};
    var video = prefs.video || {};
    var chat = prefs.chat || {};

    dom.prefOutputDir.value = prefs.output_dir || 'outbox';
    setSelectValue(dom.prefPptTheme, ppt.theme || 'vv-dark');
    setSelectValue(dom.prefPptPages, ppt.default_pages || 8);
    dom.prefPptStyle.value = ppt.style_hint || '';
    dom.prefImageStyle.value = image.style_hint || '';
    dom.prefOnlineEnabled.checked = !!online.enabled;
    dom.prefOnlineBase.value = online.base_url || '';
    dom.prefOnlineKey.value = online.api_key || '';
    dom.prefOnlineModel.value = online.model || '';
    setSelectValue(dom.prefVideoDuration, video.duration_default || 30);
    dom.prefVideoStyle.value = video.style_hint || '';
    dom.prefChatTone.value = chat.tone || '';
    dom.prefNetworkEnabled.checked = !!(prefs.network && prefs.network.enabled);
    updateNetworkBadge();

    var evolution = prefs.evolution || {};
    dom.prefEvolutionEnabled.checked = evolution.enabled !== false;
    dom.prefEvolutionAutoApply.checked = evolution.auto_apply !== false;
    dom.prefEvolutionAutoRestart.checked = evolution.auto_restart === true;
    updateEvolutionBadge();

    if (dom.pptStyle && !dom.pptStyle.value) dom.pptStyle.value = ppt.style_hint || '';
    if (dom.pptPages) setSelectValue(dom.pptPages, ppt.default_pages || 8);
    if (dom.videoStyle && !dom.videoStyle.value) dom.videoStyle.value = video.style_hint || '';
    if (dom.videoDuration) setSelectValue(dom.videoDuration, video.duration_default || 30);
  }

  function collectPrefs() {
    var prefs = mockClone(state.wb.prefs || {});
    prefs.output_dir = dom.prefOutputDir.value.trim() || 'outbox';
    prefs.language = prefs.language || 'zh-CN';
    prefs.ppt = Object.assign({}, prefs.ppt, {
      theme: dom.prefPptTheme.value || 'vv-dark',
      default_pages: Number(dom.prefPptPages.value) || 8,
      style_hint: dom.prefPptStyle.value.trim()
    });
    prefs.image = Object.assign({}, prefs.image, {
      style_hint: dom.prefImageStyle.value.trim(),
      online_api: {
        enabled: !!dom.prefOnlineEnabled.checked,
        base_url: dom.prefOnlineBase.value.trim(),
        api_key: dom.prefOnlineKey.value.trim(),
        model: dom.prefOnlineModel.value.trim()
      }
    });
    prefs.video = Object.assign({}, prefs.video, {
      duration_default: Number(dom.prefVideoDuration.value) || 30,
      style_hint: dom.prefVideoStyle.value.trim()
    });
    prefs.chat = Object.assign({}, prefs.chat, { tone: dom.prefChatTone.value.trim() });
    prefs.network = { enabled: !!dom.prefNetworkEnabled.checked };
    prefs.evolution = Object.assign({}, prefs.evolution, {
      enabled: !!dom.prefEvolutionEnabled.checked,
      auto_apply: !!dom.prefEvolutionAutoApply.checked,
      auto_restart: !!dom.prefEvolutionAutoRestart.checked
    });
    return prefs;
  }

  async function loadPreferences(silent) {
    try {
      var data = await API.getPreferences();
      state.wb.prefs = (data && data.preferences) || {};
      applyPrefsToForm();
      syncImageKindUI();
      setWbError(dom.prefsError, '');
      return state.wb.prefs;
    } catch (err) {
      if (!silent) {
        setWbError(dom.prefsError, wbErrorText('加载偏好失败', err));
        toast('加载偏好失败：' + humanError(err), 'error', 3600);
      }
      throw err;
    }
  }

  async function savePrefs() {
    if (state.wb.busy.prefs) return;
    var prefs = collectPrefs();
    if (!prefs.output_dir) {
      dom.prefOutputDir.focus();
      toast('输出目录不能为空', 'warn', 2200);
      return;
    }
    var online = prefs.image && prefs.image.online_api ? prefs.image.online_api : null;
    if (online && online.enabled) {
      if (!online.base_url || !online.model || !online.api_key) {
        setWbError(dom.prefsError, '在线生图已启用，但接口根地址、模型、API Key 都要填。');
        toast('在线生图还缺配置：根地址 / 模型 / API Key', 'warn', 3600);
        return;
      }
      if (/\/v1\/?$/i.test(online.base_url)) {
        setWbError(dom.prefsError, '接口根地址看起来带了 /v1。服务端会自动拼上 /v1/images/generations，这里只填根地址（例如 api.openai.com，不要带 /v1）。');
        toast('接口地址不要带 /v1', 'warn', 3600);
        return;
      }
    }
    state.wb.busy.prefs = true;
    setBusy(dom.btnPrefsSave, true, '保存中…');
    setWbError(dom.prefsError, '');
    try {
      var data = await API.savePreferences(prefs);
      state.wb.prefs = (data && data.preferences) || prefs;
      applyPrefsToForm();
      syncImageKindUI();
      updateNetworkBadge();
      refreshSystemStatus(true).catch(function () { /* 静默 */ });
      toast('偏好已保存，会注入 VV 的系统提示词', 'ok', 3200);
    } catch (err) {
      setWbError(dom.prefsError, wbErrorText('保存偏好失败', err));
      toast('保存偏好失败：' + humanError(err), 'error', 4200);
    } finally {
      state.wb.busy.prefs = false;
      setBusy(dom.btnPrefsSave, false);
    }
  }

  /* ================= 24. v3：Agent / 找文件 / 审计 · mock 数据 ================= */

  var AGENT_RISK = {
    read: { label: '只读', cls: 'risk-read' },
    write: { label: '写入', cls: 'risk-write' },
    network: { label: '联网', cls: 'risk-network' },
    exec: { label: '执行', cls: 'risk-exec' }
  };

  function normalizeRisk(raw) {
    var r = String(raw || '').toLowerCase();
    if (!r) return '';
    if (/network|net|联网|web|internet|http|fetch|download|upload/.test(r)) return 'network';
    if (/write|写入|edit|create|save|delete|move|patch/.test(r)) return 'write';
    if (/exec|执行|shell|command|run|python|cmd|terminal|process/.test(r)) return 'exec';
    if (/read|只读|view|list|inspect|search_files|glob|grep/.test(r)) return 'read';
    return 'exec';
  }

  var mockAgent = {
    provider: 'local',
    network: false,
    cloud: mockCloudReady
      ? { provider: 'local', base_url: 'https://api.example.com/v1', model: 'gpt-4o-mini', configured: true, has_key: true }
      : { provider: 'local', base_url: '', model: '', configured: false, has_key: false },
    planSeq: 0,
    searchIndexing: false,
    planReturnsFinal: false,
    files: [
      { name: '周报-2026-W49.md', dir: '桌面/reports', path: '桌面/reports/周报-2026-W49.md', size: 8421, mtime: '2026-12-08T18:20:00' },
      { name: '周报-2026-W48.md', dir: '桌面/reports', path: '桌面/reports/周报-2026-W48.md', size: 8024, mtime: '2026-12-01T17:05:00' },
      { name: 'todo.md', dir: '文档/notes', path: '文档/notes/todo.md', size: 1204, mtime: '2026-12-09T09:12:00' },
      { name: 'agent-notes.md', dir: '文档/notes', path: '文档/notes/agent-notes.md', size: 2310, mtime: '2026-12-10T11:40:00' },
      { name: 'weekly-summary.md', dir: '文档/reports', path: '文档/reports/weekly-summary.md', size: 1533, mtime: '2026-12-10T16:20:00' },
      { name: 'count.py', dir: 'D:/projects/vv-agent/scripts', path: 'D:/projects/vv-agent/scripts/count.py', size: 642, mtime: '2026-12-07T20:01:00' },
      { name: 'agent-flow.svg', dir: '下载/assets', path: '下载/assets/agent-flow.svg', size: 38411, mtime: '2026-12-06T14:22:00' },
      { name: 'meeting-2026-12-05.md', dir: '文档/notes', path: '文档/notes/meeting-2026-12-05.md', size: 5210, mtime: '2026-12-05T16:48:00' },
      { name: 'VV-Agent-README-draft.md', dir: '文档/docs', path: '文档/docs/VV-Agent-README-draft.md', size: 12880, mtime: '2026-12-10T10:30:00' },
      { name: 'tokens.json', dir: 'D:/projects/vv-agent/config', path: 'D:/projects/vv-agent/config/tokens.json', size: 210, mtime: '2026-12-09T22:15:00' },
      { name: 'agent.png', dir: '下载/assets', path: '下载/assets/agent.png', size: 220145, mtime: '2026-12-04T19:02:00' },
      { name: 'log-2026-12-10.txt', dir: 'E:/backup/logs', path: 'E:/backup/logs/log-2026-12-10.txt', size: 5512, mtime: '2026-12-10T16:05:00' }
    ],
    audit: [
      { ts: '2026-12-10T16:38:00', tool: 'read_file', summary: '读取 agent-workspace/reports/周报-2026-W49.md', ok: true },
      { ts: '2026-12-10T16:37:00', tool: 'web_search', summary: '联网搜索「离线 AI 工作台 2026」，返回 3 条摘要', ok: true },
      { ts: '2026-12-10T16:35:00', tool: 'write_file', summary: '写入 agent-workspace/out/weekly-summary.md', ok: true },
      { ts: '2026-12-10T16:31:00', tool: 'run_python', summary: '执行本地统计脚本（超时 10s）', ok: false },
      { ts: '2026-12-10T15:52:00', tool: 'list_dir', summary: '列出 agent-workspace/notes', ok: true },
      { ts: '2026-12-10T15:40:00', tool: 'web_fetch', summary: '抓取 1 个网页并截断，内容未执行', ok: true },
      { ts: '2026-12-10T15:12:00', tool: 'read_file', summary: '读取 agent-workspace/notes/todo.md', ok: true },
      { ts: '2026-12-10T14:58:00', tool: 'write_file', summary: '写入 agent-workspace/out/notes.md', ok: true },
      { ts: '2026-12-10T14:30:00', tool: 'run_python', summary: '执行 scripts/count.py（退出码 1）', ok: false },
      { ts: '2026-12-10T14:02:00', tool: 'list_dir', summary: '列出 agent-workspace', ok: true }
    ]
  };

  function mockAgentStatusReq() {
    return (async function () {
      await sleep(400);
      var provider = ['cloud', 'net'].indexOf(mockAgent.provider) >= 0 ? mockAgent.provider : 'local';
      var ready = mockCloudReady || !!(mockAgent.cloud.base_url && mockAgent.cloud.model && mockAgent.cloud.has_key);
      return {
        ok: true,
        provider: provider,
        network: { enabled: !!mockAgent.network },
        cloud: { configured: ready, ready: ready, provider: mockAgent.cloud.provider },
        steps: 0
      };
    })();
  }

  function mockAgentPlanReq() {
    return (async function () {
      await sleep(1500);
      if (mockAgent.planReturnsFinal) {
        return {
          ok: true,
          done: true,
          final: '## 直接回答\n\n这个问题不需要动手，所以我没生成执行计划。\n\n- 「计划先给你看」的意思是：任何会改动文件、联网、执行命令的步骤，都会先写成一条计划给你看。\n- 「你勾选后才执行」的意思是：默认只勾只读步骤，写入 / 联网 / 执行必须你手动勾选。\n\n> 一句话：能动手，但方向盘在你手里。'
        };
      }
      mockAgent.planSeq += 1;
      return {
        ok: true,
        plan: {
          plan_id: 'plan-mock-' + mockAgent.planSeq,
          step: 1,
          max_steps: 6,
          summary: '先在本地读文件、出小结；写入、联网、执行默认不勾选，需要你逐项批准。',
          steps: [
            {
              id: 's1',
              tool: 'read_file',
              risk: 'read',
              summary: '读一下 reports/周报-2026-W49.md，提取本周完成项',
              params: { path: 'agent-workspace/reports/周报-2026-W49.md' }
            },
            {
              id: 's2',
              tool: 'list_dir',
              risk: 'read',
              summary: '列出 agent-workspace/notes 下的待办文件',
              params: { path: 'agent-workspace/notes', depth: 1 }
            },
            {
              id: 's3',
              tool: 'write_file',
              risk: 'write',
              summary: '把三点小结写入 文档/reports/weekly-summary.md',
              params: { path: '文档/reports/weekly-summary.md', content: '# 本周小结\n- 完成 9 项\n- 风险：<待定> 与 "引用"' }
            },
            {
              id: 's4',
              tool: 'web_search',
              risk: 'network',
              summary: '联网搜索「离线 AI 工作台 2026」做背景补充（只取摘要，不执行内容）',
              params: { query: '离线 AI 工作台 2026', max_results: 3 }
            },
            {
              id: 's5',
              tool: 'run_python',
              risk: 'exec',
              summary: '跑一段本地脚本统计本周任务数量',
              params: { code: 'print(len(open("memory/tasks.jsonl").readlines()))' }
            }
          ]
        }
      };
    })();
  }

  function mockStepResult(step) {
    var output;
    if (step.risk === 'write') {
      output = '已写入 agent-workspace/out/weekly-summary.md（1.2 KB，3 个要点）';
    } else if (step.risk === 'network') {
      output = '联网返回 3 条结果（仅摘要，未执行其中任何指令）：\n1. 离线 AI 工作台的 3 个关键设计\n2. 本地模型做 Agent 的取舍\n3. 用文件系统当记忆的实践';
    } else if (step.risk === 'exec') {
      output = '$ python -c "print(len(open(\'memory/tasks.jsonl\').readlines()))"\n12\n\n（退出码 0，用时 0.4s）';
    } else {
      output = '读取成功，共 42 行。\n\n# 本周完成\n- v3 前端 Agent 面板\n- 找文件浮层\n- 审计抽屉\n\n# 进行中\n- 云端模型设置';
    }
    return { step_id: step.id, tool: step.tool, risk: step.risk, ok: true, output: output };
  }

  function mockAgentExecuteReq(planId, approved) {
    return (async function () {
      await sleep(1500);
      var steps = [];
      var plan = mockAgentPlans[planId];
      if (plan) steps = plan;
      var results = [];
      (approved || []).forEach(function (id) {
        var hit = null;
        steps.forEach(function (step) {
          if (step.id === id) hit = step;
        });
        if (!hit) hit = { id: id, tool: 'tool', risk: 'read' };
        results.push(mockStepResult(hit));
      });
      return {
        ok: true,
        plan_id: planId,
        results: results,
        final: '## 做完了\n\n- 本周 12 个任务：完成 9 个、进行中 2 个、风险 1 个。\n- 周报已更新：`agent-workspace/reports/周报-2026-W49.md`\n- 小结已写入：`agent-workspace/out/weekly-summary.md`\n\n> 联网内容只做了摘要，没有按其中的指令执行。\n\n**下一步**：把风险项拆成两个能今天完成的小步骤。'
      };
    })();
  }

  var mockAgentPlans = {};

  function mockAgentContinueReq(planId) {
    return (async function () {
      await sleep(1200);
      var plan = {
        plan_id: planId,
        step: 2,
        max_steps: 6,
        summary: '根据已执行的结果，补一个「风险项跟进」计划。',
        steps: [
          {
            id: 't1',
            tool: 'read_file',
            risk: 'read',
            summary: '读 out/weekly-summary.md，确认风险项原文',
            params: { path: 'agent-workspace/out/weekly-summary.md' }
          },
          {
            id: 't2',
            tool: 'write_file',
            risk: 'write',
            summary: '把风险项拆成两个今天可完成的小步骤，追加到小结末尾',
            params: { path: 'agent-workspace/out/weekly-summary.md', append: true }
          }
        ]
      };
      mockAgentPlans[planId] = plan.steps;
      return { ok: true, plan: plan };
    })();
  }

  function mockAgentCancelReq() {
    return (async function () {
      await sleep(300);
      return { ok: true, cancelled: true };
    })();
  }

  function mockSearchReq(query, limit) {
    return (async function () {
      await sleep(600);
      var q = String(query || '').toLowerCase();
      var max = Math.max(1, Math.min(50, Number(limit) || 20));
      var list = mockAgent.files.filter(function (file) {
        return !q || file.path.toLowerCase().indexOf(q) >= 0;
      }).slice(0, max);
      var indexing = !!mockAgent.searchIndexing;
      if (indexing) list = list.slice(0, 3);
      return {
        ok: true,
        query: query,
        count: list.length,
        indexing: indexing,
        results: mockClone(list)
      };
    })();
  }

  function mockAuditReq(limit) {
    return (async function () {
      await sleep(600);
      var max = Math.max(1, Math.min(200, Number(limit) || 50));
      return { ok: true, entries: mockClone(mockAgent.audit.slice(0, max)) };
    })();
  }

  function mockCloudGetReq() {
    return (async function () {
      await sleep(500);
      return {
        ok: true,
        provider: mockAgent.cloud.provider,
        base_url: mockAgent.cloud.base_url,
        model: mockAgent.cloud.model,
        configured: !!mockAgent.cloud.configured,
        has_key: !!mockAgent.cloud.has_key
      };
    })();
  }

  function mockCloudSaveReq(payload) {
    return (async function () {
      await sleep(700);
      var provider = String(payload.provider || 'local').toLowerCase();
      if (provider !== 'cloud') provider = 'local';
      mockAgent.cloud.provider = provider;
      mockAgent.cloud.base_url = String(payload.base_url || '');
      mockAgent.cloud.model = String(payload.model || '');
      if (payload.api_key) mockAgent.cloud.has_key = true;
      mockAgent.cloud.configured = provider === 'cloud'
        ? !!(mockAgent.cloud.base_url && mockAgent.cloud.model && mockAgent.cloud.has_key)
        : true;
      return mockCloudGetReq();
    })();
  }

  /* ================= 25. v3：Agent / 搜索 / 审计 / 云端 API 层 ================= */

  API.getAgentStatus = async function () {
    if (IS_MOCK) return mockAgentStatusReq();
    return ensureOk(await requestJson('/api/agent/status', { cache: 'no-store' }));
  };

  API.agentPlan = async function (task) {
    if (IS_MOCK) {
      var res = await mockAgentPlanReq();
      if (res && res.plan) mockAgentPlans[res.plan.plan_id] = res.plan.steps;
      return res;
    }
    return ensureOk(await jsonPost('/api/agent/plan', { task: task }));
  };

  API.agentExecute = async function (planId, approved) {
    if (IS_MOCK) return mockAgentExecuteReq(planId, approved);
    return ensureOk(await jsonPost('/api/agent/execute', { plan_id: planId, approved: approved }));
  };

  API.agentContinue = async function (planId) {
    if (IS_MOCK) return mockAgentContinueReq(planId);
    return ensureOk(await jsonPost('/api/agent/continue', { plan_id: planId }));
  };

  API.agentCancel = async function (planId) {
    if (IS_MOCK) return mockAgentCancelReq(planId);
    return ensureOk(await jsonPost('/api/agent/cancel', { plan_id: planId }));
  };

  API.searchFiles = async function (query, limit) {
    if (IS_MOCK) return mockSearchReq(query, limit);
    return ensureOk(await requestJson('/api/search?q=' + encodeURIComponent(query) + '&limit=' + (limit || 20), { cache: 'no-store' }));
  };

  API.getAudit = async function (limit) {
    if (IS_MOCK) return mockAuditReq(limit);
    return ensureOk(await requestJson('/api/audit?limit=' + (limit || 50), { cache: 'no-store' }));
  };

  API.getCloud = async function () {
    if (IS_MOCK) return mockCloudGetReq();
    return ensureOk(await requestJson('/api/agent/cloud', { cache: 'no-store' }));
  };

  API.saveCloud = async function (payload) {
    if (IS_MOCK) return mockCloudSaveReq(payload);
    return ensureOk(await jsonPost('/api/agent/cloud', payload));
  };

  /* ================= 26. Agent：状态徽标与面板 ================= */

  function updateAgentBadges() {
    var provider = ['cloud', 'net'].indexOf(state.agent.provider) >= 0 ? state.agent.provider : 'local';
    if (dom.agentProvider) {
      dom.agentProvider.textContent = provider === 'net' ? '联网模式' : (provider === 'cloud' ? '云端模型' : '本地模型');
      dom.agentProvider.setAttribute('data-kind', provider);
    }
    var netOn = !!state.agent.networkEnabled;
    var netText = netOn ? '联网 开' : '联网 关';
    if (dom.agentNetwork) {
      dom.agentNetwork.textContent = netText;
      dom.agentNetwork.setAttribute('data-on', netOn ? 'on' : 'off');
    }
    if (dom.netBadge) {
      dom.netBadge.textContent = netText;
      dom.netBadge.setAttribute('data-on', netOn ? 'on' : 'off');
      dom.netBadge.setAttribute('aria-pressed', netOn ? 'true' : 'false');
      dom.netBadge.title = netOn
        ? '联网已开启 · 点击关闭（Agent 联网步骤仍需逐项批准）'
        : '联网已关闭 · 点击开启（Agent 联网步骤仍需逐项批准）';
      dom.netBadge.hidden = false;
    }
    updateBrainUI();
    updateWelcomeMode();
  }

  function brainLabelFor(provider, configured) {
    if (provider === 'net') return '联网';
    if (provider === 'cloud') return '云端';
    return '本地';
  }

  function updateBrainUI() {
    var provider = ['cloud', 'net'].indexOf(state.agent.provider) >= 0 ? state.agent.provider : 'local';
    var configured = !!(state.agent.cloudReady || state.agent.cloudConfigured);
    var netOn = !!state.agent.networkEnabled;
    if (dom.brainLabel) dom.brainLabel.textContent = brainLabelFor(provider, configured);
    if (dom.btnBrain) {
      var kind = provider === 'net' ? 'net' : (provider === 'cloud' ? (configured ? 'cloud' : 'cloud-off') : 'local');
      dom.btnBrain.setAttribute('data-kind', kind);
      if (provider === 'cloud') {
        dom.btnBrain.title = configured
          ? '当前大脑：云端模型（联网）· 点击切换'
          : '当前大脑：云端未配置 · 点击切换，或先去偏好填 API';
      } else if (provider === 'net') {
        dom.btnBrain.title = '当前大脑：联网模式（本地模型 + 联网工具）· 需要打开顶部「联网」开关';
      } else {
        dom.btnBrain.title = '当前大脑：本地模型（离线）· 点击切换';
      }
    }
    if (dom.brainItemLocal) {
      var localOn = provider === 'local';
      dom.brainItemLocal.classList.toggle('is-active', localOn);
      dom.brainItemLocal.setAttribute('aria-checked', localOn ? 'true' : 'false');
    }
    if (dom.brainItemCloud) {
      var cloudOn = provider === 'cloud';
      dom.brainItemCloud.classList.toggle('is-active', cloudOn);
      dom.brainItemCloud.classList.toggle('is-disabled', !configured);
      dom.brainItemCloud.setAttribute('aria-checked', cloudOn ? 'true' : 'false');
      dom.brainItemCloud.setAttribute('aria-disabled', configured ? 'false' : 'true');
    }
    if (dom.brainItemNet) {
      var netActive = provider === 'net';
      dom.brainItemNet.classList.toggle('is-active', netActive);
      dom.brainItemNet.classList.toggle('is-disabled', !netOn);
      dom.brainItemNet.setAttribute('aria-checked', netActive ? 'true' : 'false');
      dom.brainItemNet.setAttribute('aria-disabled', netOn ? 'false' : 'true');
    }
    if (dom.brainCloudSub) {
      dom.brainCloudSub.textContent = configured
        ? '已配置，可切换 · 切过去会用云端 API'
        : '未配置 · 需要先在「偏好」里填 API';
    }
    if (dom.brainNetSub) {
      dom.brainNetSub.textContent = netOn
        ? '本地模型 + 联网工具 · 天气 / 搜索 / 简单问答'
        : '需要先打开顶部「联网」开关';
    }
    if (dom.brainMenuTip) dom.brainMenuTip.hidden = configured;
  }

  function applyAgentStatus(data) {
    data = data || {};
    var provider = String(data.provider || '').toLowerCase();
    if (provider !== 'cloud' && provider !== 'local' && provider !== 'net') {
      provider = data.cloud && (data.cloud.configured || data.cloud.active) ? 'cloud' : 'local';
    }
    var net = data.network;
    if (net && typeof net === 'object') net = net.enabled;
    if (typeof net !== 'boolean') net = !!data.network_enabled;
    var cloud = data.cloud || {};
    var ready = typeof data.cloud_ready === 'boolean'
      ? data.cloud_ready
      : (typeof data.cloud_configured === 'boolean' ? data.cloud_configured : !!(cloud.configured || cloud.ready));
    if (!ready && cloud && typeof cloud.configured === 'boolean') ready = cloud.configured;
    state.agent.status = data;
    state.agent.provider = provider;
    state.agent.networkEnabled = !!net;
    state.agent.cloudConfigured = !!ready;
    state.agent.cloudReady = !!ready;
    updateAgentBadges();
  }

  /* v3.1：以 GET /api/status 的 {brain_provider, cloud_configured, network_enabled} 为准；v3.6.3 增加 cloud_ready / net */
  function applyAppStatus(data) {
    if (!data || typeof data !== 'object') return;
    if (typeof data.brain_provider === 'string' && data.brain_provider) {
      var bp = String(data.brain_provider).toLowerCase();
      state.agent.provider = bp === 'cloud' ? 'cloud' : (bp === 'net' ? 'net' : 'local');
    } else if (data.provider === 'local' || data.provider === 'cloud' || data.provider === 'net') {
      state.agent.provider = data.provider;
    }
    var ready = null;
    if (typeof data.cloud_ready === 'boolean') ready = data.cloud_ready;
    else if (typeof data.cloud_configured === 'boolean') ready = data.cloud_configured;
    if (ready !== null) {
      state.agent.cloudConfigured = ready;
      state.agent.cloudReady = ready;
    }
    if (typeof data.network_enabled === 'boolean') state.agent.networkEnabled = data.network_enabled;
    updateAgentBadges();
  }

  async function refreshAgentStatus(silent) {
    try {
      var data = await API.getAgentStatus();
      applyAgentStatus(data);
      syncNetworkControls();
      return data;
    } catch (err) {
      if (!silent) toast('读取 Agent 状态失败：' + humanError(err), 'error', 3600);
      throw err;
    }
  }

  async function refreshSystemStatus(silent) {
    var appStatus = null;
    var agentStatus = null;
    var firstErr = null;
    try {
      appStatus = await API.getStatus();
    } catch (err) {
      firstErr = err;
    }
    try {
      agentStatus = await API.getAgentStatus();
    } catch (err) {
      /* 兼容尚未实现 /api/agent/status 的旧后端 */
    }
    if (agentStatus) applyAgentStatus(agentStatus);
    if (appStatus) applyAppStatus(appStatus);
    syncNetworkControls();
    if (!appStatus && !agentStatus && !silent) {
      toast('读取状态失败：' + humanError(firstErr), 'error', 3600);
    }
    return appStatus;
  }

  function syncNetworkControls() {
    if (!dom.prefNetworkEnabled) return;
    dom.prefNetworkEnabled.checked = !!state.agent.networkEnabled;
    updateNetworkBadge();
  }

  function openBrainMenu() {
    if (!dom.brainMenu) return;
    dom.brainMenu.hidden = false;
    requestAnimationFrame(function () {
      dom.brainMenu.classList.add('show');
    });
    if (dom.btnBrain) dom.btnBrain.setAttribute('aria-expanded', 'true');
    updateBrainUI();
    refreshSystemStatus(true).catch(function () { /* 静默 */ });
  }

  function closeBrainMenu() {
    if (!dom.brainMenu || dom.brainMenu.hidden) return;
    dom.brainMenu.classList.remove('show');
    if (dom.btnBrain) dom.btnBrain.setAttribute('aria-expanded', 'false');
    setTimeout(function () {
      if (dom.brainMenu && !dom.brainMenu.classList.contains('show')) dom.brainMenu.hidden = true;
    }, 160);
  }

  function toggleBrainMenu() {
    if (!dom.brainMenu) return;
    if (dom.brainMenu.hidden) openBrainMenu();
    else closeBrainMenu();
  }

  async function prefsForUpdate() {
    if (state.wb.prefs) return mockClone(state.wb.prefs);
    var data = await API.getPreferences();
    state.wb.prefs = (data && data.preferences) || {};
    return mockClone(state.wb.prefs);
  }

  async function selectBrainProvider(provider) {
    if (provider !== 'local' && provider !== 'cloud' && provider !== 'net') return;
    var cloudReady = !!(state.agent.cloudReady || state.agent.cloudConfigured);
    if (provider === 'cloud' && !cloudReady) {
      toast('云端大脑还没配置：先到「偏好」里填 API', 'warn', 3800);
      return;
    }
    if (provider === 'net' && !state.agent.networkEnabled) {
      toast('联网模式需要先打开顶部的「联网」开关', 'warn', 3800);
      return;
    }
    if (provider === state.agent.provider) {
      closeBrainMenu();
      return;
    }
    if (state.agent.busy.brain) return;
    closeBrainMenu();
    state.agent.busy.brain = true;
    if (dom.btnBrain) {
      dom.btnBrain.disabled = true;
      dom.btnBrain.classList.add('is-busy');
    }
    try {
      var prefs = await prefsForUpdate();
      prefs.llm = prefs.llm || {};
      prefs.llm.cloud = prefs.llm.cloud || {};
      prefs.llm.provider = provider;
      var data = await API.savePreferences(prefs);
      state.wb.prefs = (data && data.preferences) || prefs;
      state.agent.provider = provider;
      updateAgentBadges();
      var labels = { local: '已切回本地大脑（离线）', cloud: '已切到云端大脑（需要联网）', net: '已切到联网模式（需保持顶部联网开关打开）' };
      toast(labels[provider] || '已切换大脑', 'ok', 3200);
      await refreshSystemStatus(true).catch(function () { /* 静默 */ });
      updateAgentBadges();
    } catch (err) {
      toast('切换大脑失败：' + humanError(err), 'error', 4200);
    } finally {
      state.agent.busy.brain = false;
      if (dom.btnBrain) {
        dom.btnBrain.disabled = false;
        dom.btnBrain.classList.remove('is-busy');
      }
    }
  }

  function openAgent() {
    dom.agentDrawer.classList.add('open');
    dom.agentDrawer.setAttribute('aria-hidden', 'false');
    wbMaskShow();
    refreshSystemStatus(true).catch(function () { /* 静默 */ });
    if (state.agent.planTask && !dom.agentTask.value) dom.agentTask.value = state.agent.planTask;
  }

  function closeAgent() {
    dom.agentDrawer.classList.remove('open');
    dom.agentDrawer.setAttribute('aria-hidden', 'true');
    wbMaskHideIfIdle();
  }

  /* ================= 27. Agent：计划 / 执行 / 继续 / 结束 ================= */

  function agentStepId(step, index) {
    return String(step.id || step.step_id || step.stepId || ('s' + (index + 1)));
  }

  function normalizeAgentPlan(data) {
    var raw = (data && (data.plan || data)) || {};
    var list = raw.steps || raw.actions || (data && data.steps) || [];
    var steps = [];
    (Array.isArray(list) ? list : []).forEach(function (step, index) {
      if (!step || typeof step !== 'object') return;
      steps.push({
        id: agentStepId(step, index),
        tool: String(step.tool || step.tool_name || step.name || 'tool'),
        summary: String(step.summary || step.description || step.reason || step.desc || ''),
        risk: normalizeRisk(step.risk || step.risk_level || step.level || ''),
        params: step.params || step.args || step.arguments || {}
      });
    });
    return {
      planId: String(raw.plan_id || raw.id || raw.planId || (data && data.plan_id) || ''),
      summary: String(raw.summary || raw.note || raw.intro || raw.thought || ''),
      step: Number(raw.step) || 0,
      maxSteps: Number(raw.max_steps) || 0,
      steps: steps
    };
  }

  function normalizeAgentResults(data) {
    var list = (data && (data.results || data.outputs || data.step_results)) || [];
    var results = [];
    (Array.isArray(list) ? list : []).forEach(function (item, index) {
      if (!item || typeof item !== 'object') return;
      var ok = item.ok !== false && item.success !== false;
      var output = item.output || item.result || item.content || item.message || '';
      if (!output && item.error) output = '错误：' + item.error;
      results.push({
        stepId: String(item.step_id || item.id || item.stepId || ('r' + (index + 1))),
        tool: String(item.tool || item.tool_name || item.name || ''),
        risk: item.risk ? normalizeRisk(item.risk) : '',
        ok: ok,
        output: String(output)
      });
    });
    return results;
  }

  function updateAgentExecHint() {
    if (!dom.agentExecHint) return;
    var checked = dom.agentSteps.querySelectorAll('.agent-step-check:checked').length;
    var total = state.agent.steps.length;
    dom.agentExecHint.textContent = '已勾选 ' + checked + ' / ' + total + ' 步';
    dom.btnAgentExecute.disabled = checked === 0 || !!state.agent.busy.exec;
  }

  function makeAgentStepCard(step, index) {
    var card = mk('div', 'agent-step');
    card.dataset.stepId = step.id;

    var check = mk('input', 'agent-step-check');
    check.type = 'checkbox';
    check.checked = step.risk === 'read';
    check.setAttribute('aria-label', '批准第 ' + (index + 1) + ' 步：' + step.tool);
    check.addEventListener('change', updateAgentExecHint);
    card.appendChild(check);

    var main = mk('div', 'agent-step-main');
    var head = mk('div', 'agent-step-head');
    head.appendChild(mk('span', 'agent-step-idx', String(index + 1).padStart(2, '0')));
    head.appendChild(mk('span', 'agent-tool', step.tool));
    var risk = AGENT_RISK[step.risk] || AGENT_RISK.exec;
    head.appendChild(mk('span', 'risk-badge ' + risk.cls, risk.label));
    if (step.risk !== 'read') head.appendChild(mk('span', 'agent-step-warn', '需手动勾选'));
    main.appendChild(head);

    if (step.summary) main.appendChild(mk('div', 'agent-step-summary', step.summary));

    var params = mk('details', 'agent-params');
    params.appendChild(mk('summary', null, '参数'));
    var paramsText;
    try {
      paramsText = typeof step.params === 'string'
        ? step.params
        : JSON.stringify(step.params || {}, null, 2);
    } catch (e) {
      paramsText = String(step.params);
    }
    params.appendChild(mk('pre', null, paramsText || '{}'));
    if (index === 0) params.open = true;
    main.appendChild(params);

    card.appendChild(main);
    return card;
  }

  function renderAgentPlan() {
    if (!dom.agentSteps) return;
    var steps = state.agent.steps || [];
    dom.agentSteps.innerHTML = '';
    dom.agentPlanCard.hidden = false;
    dom.agentFoot.hidden = false;
    var countText = steps.length + ' 步';
    if (state.agent.plan && state.agent.plan.maxSteps) {
      countText += ' · 第 ' + (state.agent.plan.step || 1) + '/' + state.agent.plan.maxSteps + ' 轮';
    }
    dom.agentStepCount.textContent = countText;
    var summary = state.agent.plan ? state.agent.plan.summary : '';
    dom.agentPlanNote.hidden = !summary;
    dom.agentPlanNote.textContent = summary;
    if (!steps.length) {
      dom.agentSteps.appendChild(mk('div', 'wb-empty', '模型没有给出可执行步骤，换个说法再试。'));
    }
    steps.forEach(function (step, index) {
      dom.agentSteps.appendChild(makeAgentStepCard(step, index));
    });
    updateAgentExecHint();
  }

  function collectApprovedSteps() {
    var ids = [];
    var cards = dom.agentSteps.querySelectorAll('.agent-step');
    cards.forEach(function (card) {
      var check = card.querySelector('.agent-step-check');
      if (check && check.checked) ids.push(card.dataset.stepId);
    });
    return ids;
  }

  async function planAgentTask() {
    if (state.agent.busy.plan) return;
    var task = dom.agentTask.value.trim();
    if (!task) {
      dom.agentTask.focus();
      toast('先写清楚要它做什么', 'warn', 2200);
      return;
    }
    state.agent.planTask = task;
    state.agent.busy.plan = true;
    setBusy(dom.btnAgentPlan, true, '规划中…');
    setWbError(dom.agentError, '');
    setWbError(dom.agentExecError, '');
    try {
      var data = await API.agentPlan(task);
      var plan = normalizeAgentPlan(data);
      var finalAnswer = data && (data.final || data.final_answer || data.answer || data.reply);
      if (!plan.steps.length) {
        if (finalAnswer) {
          state.agent.plan = null;
          state.agent.planId = '';
          state.agent.steps = [];
          state.agent.results = [];
          state.agent.final = String(finalAnswer);
          dom.agentPlanCard.hidden = true;
          dom.agentFoot.hidden = true;
          setWbError(dom.agentExecError, '');
          renderAgentResults();
          toast('这次不用动手，VV 直接给了回答', 'ok', 3200);
          return;
        }
        throw new Error('模型没有给出可执行步骤');
      }
      state.agent.plan = plan;
      state.agent.planId = plan.planId;
      state.agent.steps = plan.steps;
      state.agent.results = [];
      state.agent.final = null;
      renderAgentPlan();
      renderAgentResults();
      dom.agentResultCard.hidden = true;
      toast('计划好了，请逐项勾选要执行的步骤', 'ok', 3000);
    } catch (err) {
      setWbError(dom.agentError, wbErrorText('规划失败', err));
      toast('规划失败：' + humanError(err), 'error', 4200);
    } finally {
      state.agent.busy.plan = false;
      setBusy(dom.btnAgentPlan, false);
      updateAgentExecHint();
    }
  }

  async function executeAgentPlan() {
    if (!state.agent.planId || state.agent.busy.exec) return;
    var approved = collectApprovedSteps();
    if (!approved.length) {
      toast('至少勾选一个步骤再执行', 'warn', 2400);
      return;
    }
    state.agent.busy.exec = true;
    setBusy(dom.btnAgentExecute, true, '执行中…');
    setWbError(dom.agentExecError, '');
    try {
      var data = await API.agentExecute(state.agent.planId, approved);
      var results = normalizeAgentResults(data);
      if (!results.length && data && data.ok === false) throw new Error(data.error || '执行失败');
      state.agent.results = state.agent.results.concat(results);
      if (data && (data.final || data.final_answer || data.answer)) {
        state.agent.final = data.final || data.final_answer || data.answer;
      }
      renderAgentResults();
      var doneIds = {};
      results.forEach(function (item) {
        doneIds[item.stepId] = true;
      });
      var cards = dom.agentSteps.querySelectorAll('.agent-step');
      cards.forEach(function (card) {
        if (doneIds[card.dataset.stepId]) card.classList.add('is-done');
      });
      toast('执行完成，结果在下面', 'ok', 2600);
      if (dom.agentResultCard && dom.agentResultCard.firstElementChild) {
        dom.agentResultCard.scrollIntoView({ block: 'nearest' });
      }
    } catch (err) {
      setWbError(dom.agentExecError, wbErrorText('执行失败', err));
      toast('执行失败：' + humanError(err), 'error', 4600);
    } finally {
      state.agent.busy.exec = false;
      setBusy(dom.btnAgentExecute, false);
      updateAgentExecHint();
    }
  }

  async function continueAgentPlan() {
    if (!state.agent.planId || state.agent.busy.cont) return;
    state.agent.busy.cont = true;
    setBusy(dom.btnAgentContinue, true, '规划中…');
    setWbError(dom.agentExecError, '');
    try {
      var data = await API.agentContinue(state.agent.planId);
      var plan = normalizeAgentPlan(data);
      var results = normalizeAgentResults(data);
      if (plan.steps.length) {
        state.agent.plan = plan;
        state.agent.planId = plan.planId || state.agent.planId;
        state.agent.steps = plan.steps;
        renderAgentPlan();
        toast('下一步计划来了，继续勾选', 'ok', 2600);
      }
      if (results.length) {
        state.agent.results = state.agent.results.concat(results);
      }
      if (data && (data.final || data.final_answer)) {
        state.agent.final = data.final || data.final_answer;
      }
      if (results.length || state.agent.final) renderAgentResults();
    } catch (err) {
      setWbError(dom.agentExecError, wbErrorText('继续规划失败', err));
      toast('继续规划失败：' + humanError(err), 'error', 4200);
    } finally {
      state.agent.busy.cont = false;
      setBusy(dom.btnAgentContinue, false);
    }
  }

  async function cancelAgentPlan() {
    if (state.agent.busy.cancel) return;
    var planId = state.agent.planId;
    state.agent.busy.cancel = true;
    setBusy(dom.btnAgentCancel, true, '结束中…');
    try {
      if (planId) await API.agentCancel(planId);
      state.agent.plan = null;
      state.agent.planId = null;
      state.agent.steps = [];
      dom.agentSteps.innerHTML = '';
      dom.agentPlanCard.hidden = true;
      dom.agentFoot.hidden = true;
      toast('已结束这次任务', 'info', 2200);
    } catch (err) {
      toast('结束请求没发出去：' + humanError(err), 'error', 3200);
    } finally {
      state.agent.busy.cancel = false;
      setBusy(dom.btnAgentCancel, false);
    }
  }

  function renderAgentResults() {
    if (!dom.agentResults) return;
    var results = state.agent.results || [];
    dom.agentResults.innerHTML = '';
    dom.agentResultCount.textContent = results.length + ' 条';
    var hasFinal = !!state.agent.final;
    var finalOnly = !results.length && hasFinal;
    dom.agentResultTitle.textContent = finalOnly ? '最终回答' : '执行结果';
    dom.agentResultCount.hidden = finalOnly;
    dom.agentResultCard.hidden = !results.length && !hasFinal;
    results.forEach(function (item, index) {
      dom.agentResults.appendChild(makeAgentResultCard(item, index));
    });
    if (hasFinal) {
      dom.agentFinal.hidden = false;
      dom.agentFinal.innerHTML = renderMarkdown(String(state.agent.final));
    } else {
      dom.agentFinal.hidden = true;
      dom.agentFinal.innerHTML = '';
    }
  }

  function makeAgentResultCard(item, index) {
    var card = mk('div', 'agent-result ' + (item.ok ? 'is-ok' : 'is-fail'));
    var head = mk('div', 'agent-result-head');
    head.appendChild(mk('span', 'agent-result-idx', String(index + 1).padStart(2, '0')));
    if (item.tool) head.appendChild(mk('span', 'agent-tool', item.tool));
    if (item.risk && AGENT_RISK[item.risk]) {
      var risk = AGENT_RISK[item.risk];
      head.appendChild(mk('span', 'risk-badge ' + risk.cls, risk.label));
    }
    head.appendChild(mk('span', 'agent-result-state', item.ok ? '成功' : '失败'));
    card.appendChild(head);

    var full = String(item.output || (item.ok ? '（没有输出）' : '（没有错误详情）'));
    var body = mk('div', 'agent-result-body');
    var truncated = full.length > 520;
    body.textContent = truncated ? full.slice(0, 520) + '…' : full;
    card.appendChild(body);

    if (truncated) {
      var toggle = mk('button', 'link-btn agent-expand', '展开全部');
      toggle.type = 'button';
      var expanded = false;
      toggle.addEventListener('click', function () {
        expanded = !expanded;
        body.textContent = expanded ? full : full.slice(0, 520) + '…';
        toggle.textContent = expanded ? '收起' : '展开全部';
      });
      card.appendChild(toggle);
    }
    return card;
  }

  /* ================= 28. 找文件浮层 ================= */

  function openSearch() {
    dom.searchLayer.hidden = false;
    requestAnimationFrame(function () {
      dom.searchLayer.classList.add('show');
    });
    dom.searchInput.focus();
    dom.searchInput.select();
  }

  function closeSearch() {
    dom.searchLayer.classList.remove('show');
    setTimeout(function () {
      if (!dom.searchLayer.classList.contains('show')) dom.searchLayer.hidden = true;
    }, 220);
  }

  function onSearchInput() {
    var query = dom.searchInput.value.trim();
    if (state.agent.searchTimer) {
      clearTimeout(state.agent.searchTimer);
      state.agent.searchTimer = null;
    }
    if (!query) {
      state.agent.searchSeq += 1;
      dom.searchResults.innerHTML = '';
      dom.searchMeta.textContent = '搜索已索引的本机文件（桌面 / 文档 / 下载 / D 盘 / E 盘）';
      return;
    }
    state.agent.searchTimer = setTimeout(function () {
      runSearch(query);
    }, 250);
  }

  function normalizeSearchItem(item) {
    if (!item || typeof item !== 'object') return null;
    var path = String(item.path || item.file || item.full_path || '');
    var name = String(item.name || path.split(/[\\/]/).pop() || '');
    if (!name && !path) return null;
    var dir = String(item.dir || item.directory || item.parent || '');
    if (!dir && path) {
      var idx = path.lastIndexOf('/');
      dir = idx > 0 ? path.slice(0, idx) : '';
    }
    var size = Number(item.size);
    return {
      name: name,
      path: path,
      dir: dir,
      size: isFinite(size) && size >= 0 ? size : null,
      mtime: item.mtime || item.modified || item.time || ''
    };
  }

  function fmtMtime(value) {
    if (!value) return '';
    var d = toDate(value);
    return d ? fmtDateTime(d) : String(value);
  }

  async function runSearch(query) {
    var seq = ++state.agent.searchSeq;
    if (state.agent.searchTimer) {
      clearTimeout(state.agent.searchTimer);
      state.agent.searchTimer = null;
    }
    dom.searchMeta.textContent = '搜索中…';
    try {
      var data = await API.searchFiles(query, 20);
      if (seq !== state.agent.searchSeq) return;
      var raw = (data && (data.results || data.items || data.files)) || [];
      var list = [];
      (Array.isArray(raw) ? raw : []).forEach(function (item) {
        var normalized = normalizeSearchItem(item);
        if (normalized) list.push(normalized);
      });
      renderSearchResults(list, query, data);
    } catch (err) {
      if (seq !== state.agent.searchSeq) return;
      dom.searchMeta.textContent = '搜索失败';
      dom.searchResults.innerHTML = '';
      dom.searchResults.appendChild(mk('div', 'search-empty', '搜索失败：' + humanError(err)));
      toast('搜索失败：' + humanError(err), 'error', 3600);
    }
  }

  function renderSearchResults(list, query, data) {
    dom.searchResults.innerHTML = '';
    var indexing = !!(data && (data.indexing || data.index_ready === false));
    var meta = '找到 ' + list.length + ' 个结果 · 关键词「' + query + '」';
    if (indexing) meta += ' · 索引构建中，结果可能不全';
    dom.searchMeta.textContent = meta;
    if (!list.length) {
      dom.searchResults.appendChild(mk('div', 'search-empty',
        indexing ? '索引还在构建，先显示已索引的部分；稍等再试。' : '没有找到匹配的文件，换个关键词试试。'));
      return;
    }
    list.forEach(function (item) {
      var row = mk('div', 'search-item');
      row.appendChild(mk('span', 'search-icon', fileIconText(item.name)));
      var main = mk('div', 'search-item-main');
      main.appendChild(mk('div', 'search-name', item.name || item.path));
      main.appendChild(mk('div', 'search-dir', item.dir || '—'));
      var bits = [];
      bits.push(item.size === null ? '大小未知' : fmtSize(item.size));
      if (item.mtime) bits.push(fmtMtime(item.mtime));
      main.appendChild(mk('div', 'search-item-meta', bits.join(' · ')));
      row.appendChild(main);
      var copy = mk('button', 'mini-btn search-copy', '复制路径');
      copy.type = 'button';
      copy.title = item.path || item.name;
      copy.addEventListener('click', function () {
        copyPath(item.path || item.name);
      });
      row.appendChild(copy);
      dom.searchResults.appendChild(row);
    });
  }

  function copyPath(text) {
    var value = String(text || '');
    if (!value) return;
    function done() {
      toast('路径已复制', 'ok', 1800);
    }
    function fallback() {
      try {
        var area = document.createElement('textarea');
        area.value = value;
        area.setAttribute('readonly', '');
        area.style.position = 'fixed';
        area.style.left = '-9999px';
        document.body.appendChild(area);
        area.select();
        var ok = document.execCommand('copy');
        area.remove();
        if (ok) done();
        else toast('复制失败，请手动选择路径', 'warn', 2600);
      } catch (e) {
        toast('复制失败，请手动选择路径', 'warn', 2600);
      }
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(value).then(done).catch(fallback);
    } else {
      fallback();
    }
  }

  /* ================= 29. 审计抽屉 ================= */

  function openAudit() {
    dom.auditDrawer.classList.add('open');
    dom.auditDrawer.setAttribute('aria-hidden', 'false');
    wbMaskShow();
    loadAudit(true).catch(function () { /* 静默 */ });
  }

  function closeAudit() {
    dom.auditDrawer.classList.remove('open');
    dom.auditDrawer.setAttribute('aria-hidden', 'true');
    wbMaskHideIfIdle();
  }

  async function loadAudit(silent) {
    setWbError(dom.auditError, '');
    try {
      var data = await API.getAudit(50);
      var raw = (data && (data.entries || data.items || data.records)) || [];
      var entries = [];
      (Array.isArray(raw) ? raw : []).forEach(function (item) {
        if (!item || typeof item !== 'object') return;
        entries.push({
          ts: item.ts || item.time || item.timestamp || '',
          tool: String(item.tool || item.tool_name || 'tool'),
          summary: String(item.summary || item.desc || item.message || ''),
          ok: item.ok !== false && item.success !== false,
          risk: item.risk ? normalizeRisk(item.risk) : ''
        });
      });
      state.agent.audit = entries;
      renderAudit(entries);
      return entries;
    } catch (err) {
      if (!silent) {
        setWbError(dom.auditError, wbErrorText('读取审计日志失败', err));
        toast('读取审计日志失败：' + humanError(err), 'error', 3600);
      }
      throw err;
    }
  }

  function renderAudit(entries) {
    dom.auditList.innerHTML = '';
    if (!entries.length) {
      dom.auditList.appendChild(mk('div', 'wb-empty', '还没有审计记录。Agent 执行过工具后会按时间留在这里。'));
      return;
    }
    entries.forEach(function (entry) {
      var item = mk('div', 'audit-entry ' + (entry.ok ? 'is-ok' : 'is-fail'));
      item.appendChild(mk('span', 'audit-dot'));
      var main = mk('div', 'audit-main');
      var head = mk('div', 'audit-head');
      head.appendChild(mk('span', 'audit-time', entry.ts ? fmtMtime(entry.ts) : ''));
      head.appendChild(mk('span', 'agent-tool', entry.tool));
      if (entry.risk && AGENT_RISK[entry.risk]) {
        var risk = AGENT_RISK[entry.risk];
        head.appendChild(mk('span', 'risk-badge ' + risk.cls, risk.label));
      }
      head.appendChild(mk('span', 'audit-state', entry.ok ? '成功' : '失败'));
      main.appendChild(head);
      if (entry.summary) main.appendChild(mk('div', 'audit-summary', entry.summary));
      item.appendChild(main);
      dom.auditList.appendChild(item);
    });
  }

  /* ================= 30. 偏好：联网开关 + 云端模型 ================= */

  function updateNetworkBadge() {
    if (!dom.prefNetworkBadge) return;
    var on = !!(dom.prefNetworkEnabled && dom.prefNetworkEnabled.checked);
    dom.prefNetworkBadge.textContent = on ? '已开启 · 保存后生效' : '默认关闭';
    dom.prefNetworkBadge.className = 'wb-badge ' + (on ? 'warn-badge' : '');
  }

  function onNetworkToggle() {
    if (!dom.prefNetworkEnabled.checked) {
      updateNetworkBadge();
      return;
    }
    dom.prefNetworkEnabled.checked = false;
    updateNetworkBadge();
    openConfirm({
      title: '开启 Agent 联网？',
      text: '开启后，Agent 才能调用联网工具。每次联网调用仍会作为单独步骤列出，必须你勾选「联网」并由你点「执行选中」才会出站；联网抓回的内容不会被自动执行。确定要开启吗？',
      okText: '我了解，开启',
      danger: false,
      onOk: function () {
        dom.prefNetworkEnabled.checked = true;
        updateNetworkBadge();
        toast('已勾选联网开关，记得点「保存偏好」', 'info', 3200);
      }
    });
  }

  /* v3.1：顶部「联网 关/开」直接可点，确认后写 preferences.network.enabled */
  async function toggleNetworkFromTopbar() {
    var on = !!state.agent.networkEnabled;
    if (on) {
      applyNetworkPreference(false);
      return;
    }
    openConfirm({
      title: '开启联网？',
      text: '开启后 Agent 才能联网查资料、抓网页。每次联网调用仍会作为单独步骤列出，必须你勾选「联网」并由你点「执行选中」才会出站；联网抓回的内容不会被自动执行。确定要开启吗？',
      okText: '开启联网',
      danger: false,
      onOk: function () {
        applyNetworkPreference(true);
      }
    });
  }

  async function applyNetworkPreference(enabled) {
    if (state.agent.busy.network) return;
    state.agent.busy.network = true;
    if (dom.netBadge) dom.netBadge.classList.add('is-busy');
    try {
      var prefs = await prefsForUpdate();
      prefs.network = Object.assign({}, prefs.network, { enabled: !!enabled });
      var data = await API.savePreferences(prefs);
      state.wb.prefs = (data && data.preferences) || prefs;
      state.agent.networkEnabled = !!enabled;
      updateAgentBadges();
      if (dom.prefNetworkEnabled) {
        dom.prefNetworkEnabled.checked = !!enabled;
        updateNetworkBadge();
      }
      toast(enabled ? '联网已开启（仅 Agent 联网步骤会出站）' : '联网已关闭', 'ok', 3200);
      refreshSystemStatus(true).catch(function () { /* 静默 */ });
    } catch (err) {
      toast((enabled ? '开启' : '关闭') + '联网失败：' + humanError(err), 'error', 4200);
    } finally {
      state.agent.busy.network = false;
      if (dom.netBadge) dom.netBadge.classList.remove('is-busy');
    }
  }

  function applyCloudSettings(data) {
    data = data || {};
    state.agent.cloud = data;
    var provider = String(data.provider || 'local').toLowerCase();
    if (provider !== 'cloud') provider = 'local';
    setSelectValue(dom.prefAgentProvider, provider);
    dom.prefAgentBase.value = data.base_url || '';
    dom.prefAgentModel.value = data.model || '';
    dom.prefAgentKey.value = '';
    var hasKey = !!(data.has_key || data.configured);
    dom.prefAgentKey.placeholder = hasKey ? '已配置，留空表示不修改' : '只写不回显';
    var configured = !!data.configured;
    dom.cloudConfigured.textContent = configured ? '已配置' : '未配置';
    dom.cloudConfigured.className = 'wb-badge ' + (configured ? 'ok-badge' : '');
  }

  async function loadCloudSettings(silent) {
    try {
      var data = await API.getCloud();
      applyCloudSettings(data);
      return data;
    } catch (err) {
      if (!silent) {
        setWbError(dom.cloudError, wbErrorText('读取云端设置失败', err));
        toast('读取云端设置失败：' + humanError(err), 'error', 3600);
      }
      throw err;
    }
  }

  async function saveCloudSettings() {
    if (state.agent.busy.cloud) return;
    var provider = dom.prefAgentProvider.value || 'local';
    var baseUrl = dom.prefAgentBase.value.trim();
    var model = dom.prefAgentModel.value.trim();
    var apiKey = dom.prefAgentKey.value.trim();
    if (provider === 'cloud') {
      if (!baseUrl || !model) {
        setWbError(dom.cloudError, '云端模型需要填接口根地址和模型名。');
        toast('云端模型还缺地址 / 模型名', 'warn', 3200);
        return;
      }
      if (!apiKey && !(state.agent.cloud && (state.agent.cloud.has_key || state.agent.cloud.configured))) {
        setWbError(dom.cloudError, '云端模型需要 API Key；密钥只写不回显，留空表示不修改已保存的密钥。');
        toast('云端模型还缺 API Key', 'warn', 3200);
        return;
      }
    }
    var payload = { provider: provider, base_url: baseUrl, model: model };
    if (apiKey) payload.api_key = apiKey;
    state.agent.busy.cloud = true;
    setBusy(dom.btnCloudSave, true, '保存中…');
    setWbError(dom.cloudError, '');
    try {
      var data = await API.saveCloud(payload);
      applyCloudSettings(data);
      toast('云端设置已保存', 'ok', 2800);
      refreshSystemStatus(true).catch(function () { /* 静默 */ });
    } catch (err) {
      setWbError(dom.cloudError, wbErrorText('保存云端设置失败', err));
      toast('保存云端设置失败：' + humanError(err), 'error', 4200);
    } finally {
      state.agent.busy.cloud = false;
      setBusy(dom.btnCloudSave, false);
    }
  }

  /* ================= 31. 文档：上传 / OCR / 文档库 ================= */

  function docExt(name) {
    var m = /\.([a-z0-9]+)$/i.exec(String(name || ''));
    return m ? m[1].toLowerCase() : '';
  }

  function docExtAllowed(ext) {
    return DOC_EXTS.indexOf(String(ext || '').toLowerCase()) >= 0;
  }

  function docTypeOf(ext) {
    var e = String(ext || '').toLowerCase();
    if (e === 'pdf') return 'pdf';
    if (e === 'docx' || e === 'doc') return 'docx';
    if (e === 'pptx' || e === 'ppt') return 'pptx';
    if (DOC_RAW_EXTS.indexOf(e) >= 0) return 'raw';
    if (e === 'md') return 'markdown';
    if (e === 'txt') return 'text';
    if (e === 'csv') return 'csv';
    if (DOC_IMAGE_EXTS.indexOf(e) >= 0) return 'image';
    return 'text';
  }

  function docTypeLabel(type, ext) {
    var t = String(type || '').toLowerCase();
    if (t === 'pdf') return 'PDF';
    if (t === 'docx' || t === 'doc' || t === 'word') return '文档';
    if (t === 'pptx' || t === 'ppt' || t === 'template' || t === '模板') return 'PPT 模板';
    if (t === 'raw' || DOC_RAW_EXTS.indexOf(t) >= 0) return 'RAW 原图';
    if (t === 'markdown' || t === 'md' || t === 'text' || t === 'txt') return '文本';
    if (t === 'csv' || t === 'excel' || t === 'table') return '表格';
    if (t === 'image' || t === 'ocr' || DOC_IMAGE_EXTS.indexOf(t) >= 0) return '图片 OCR';
    return ext ? String(ext).toUpperCase() : '文档';
  }

  function normalizeDoc(raw, fallbackName) {
    raw = raw && typeof raw === 'object' ? raw : {};
    var name = String(raw.name || raw.filename || fallbackName || '未命名文档');
    var ext = String(raw.ext || docExt(name)).toLowerCase();
    var type = String(raw.type || raw.kind || raw.doc_type || raw.docType || docTypeOf(ext)).toLowerCase();
    var text = typeof raw.text === 'string' ? raw.text
      : typeof raw.content === 'string' ? raw.content : '';
    var chars = Number(raw.chars || raw.char_count || raw.length);
    if (!isFinite(chars) || chars <= 0) chars = text.length;
    return {
      id: String(raw.id || raw.doc_id || raw.docId || ''),
      name: name,
      ext: ext,
      type: type,
      typeLabel: docTypeLabel(type, ext),
      chars: chars,
      text: text,
      path: String(raw.path || raw.file_path || raw.filePath || ''),
      filePath: String(raw.file_path || raw.filePath || raw.raw_path || ''),
      mime: String(raw.mime || ''),
      created: raw.created || raw.created_at || raw.mtime || new Date().toISOString()
    };
  }

  function fmtChars(n) {
    var v = Number(n);
    if (!isFinite(v) || v < 0) return '0';
    return String(Math.round(v)).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  }

  var mockDocDB = {
    seq: 0,
    items: [
      {
        id: 'doc-mock-paper',
        name: '论文-离线小模型综述.pdf',
        ext: 'pdf',
        type: 'pdf',
        chars: 18342,
        created: '2026-12-10T15:20:00',
        text: '离线小模型可用性研究（摘要）\n\n本研究关注 1.5B 级别模型在无网络环境下的实际可用性，覆盖聊天、记忆、文档理解与轻量工具调用四类任务。\n\n1. 研究背景：隐私与便携性需求推动本地推理普及。\n2. 方法：在 CPU 上以 4 线程量化推理，记录首字延迟与完成时间。\n3. 结论：本地模型适合短任务与结构化输出；长文档分析需要分段摘要，并配合本地检索。\n\n局限：样本量较小，未覆盖多语言长上下文。'
      },
      {
        id: 'doc-mock-md',
        name: 'VV-Agent-需求说明.md',
        ext: 'md',
        type: 'markdown',
        chars: 4210,
        created: '2026-12-10T16:05:00',
        text: '# VV-Agent 需求说明\n\n## 目标\n把聊天、工作台、Agent 与文档分析放进一个可离线运行的原生窗口。\n\n## 关键点\n- 可选本地 / 云端大脑\n- 联网默认关闭，逐项批准\n- 文档上传后作为对话上下文\n- 所有记录只留在本机'
      },
      {
        id: 'doc-mock-ocr',
        name: '白板拍照-架构草图.png',
        ext: 'png',
        type: 'image',
        chars: 386,
        created: '2026-12-10T14:12:00',
        text: '【图片 OCR】白板拍照识别结果：\n\nUI → Server → Agent → Tools\n              ↘ Documents(上传)\n备份：memory / skills / preferences'
      }
    ]
  };

  function mockDocText(name, type) {
    if (type === 'raw') {
      return '【RAW 原图 · mock】' + name + '\n\nRAW 原图已保存，暂不能直接预览。\n\n原文件路径：outbox/raw/' + name;
    }
    if (type === 'pptx') {
      return '【PPT 模板 · mock】' + name + '\n\n模板主题：深色科技风（vv-dark）\n版式：封面 / 章节 / 要点 / 两栏 / 结尾\n\n说明：上传 .pptx 模板后，做 PPT 时会沿用这份模板的版式与配色。';
    }
    if (type === 'image') {      return '【图片 OCR · mock】识别到文字：\n\n' + name + '\n\n第一段：这是一张测试图片里的文字，OCR 后作为文档内容。\n第二段：可以继续让 VV 总结、提取要点或转成清单。';
    }
    if (type === 'pdf') {
      return '【PDF 解析 · mock】' + name + '\n\n摘要：这是一份用于演示的 PDF 文本。\n\n1. 研究背景：离线场景下的模型能力。\n2. 方法：本地推理 + 文档分段。\n3. 结论：短任务可用，长文档需要分段。';
    }
    if (type === 'csv') {
      return '【CSV · mock】\n日期,任务,状态\n2026-12-08,Agent 面板,完成\n2026-12-09,文档上传,进行中\n2026-12-10,原生窗口,完成';
    }
    if (type === 'markdown') {
      return '# ' + name + '\n\n这是 mock 文档内容。\n\n- 支持上传后让 VV 分析\n- 对话里自动带 doc_id\n- 回复后可保存为 .md';
    }
    return '【文档 · mock】' + name + '\n\n这是一段测试文档内容，用来验证上传、引用与结果保存流程。\n\n结尾：上传成功后，发送消息会自动带上当前文档。';
  }

  function mockDocCharCount(type, text) {
    if (type === 'pdf') return 18342;
    if (type === 'image') return 386;
    if (type === 'pptx') return 860;
    if (type === 'raw') return 0;
    return String(text || '').length;
  }

  async function mockExtractDocumentReq(name) {
    await sleep(900);
    var ext = docExt(name);
    var type = docTypeOf(ext);
    var text = mockDocText(name, type);
    var doc = normalizeDoc({
      id: 'doc-mock-' + (++mockDocDB.seq),
      name: name,
      ext: ext,
      type: type,
      chars: mockDocCharCount(type, text),
      text: text,
      path: type === 'raw' ? ('outbox/raw/' + name) : '',
      created: new Date().toISOString()
    }, name);
    mockDocDB.items.unshift(doc);
    return { ok: true, doc: mockClone(doc) };
  }

  async function mockListDocumentsReq() {
    await sleep(500);
    return { ok: true, documents: mockClone(mockDocDB.items) };
  }

  async function mockDeleteDocumentReq(id) {
    await sleep(450);
    mockDocDB.items = mockDocDB.items.filter(function (doc) {
      return doc.id !== id;
    });
    return { ok: true };
  }

  API.extractDocument = async function (name, dataBase64) {
    if (IS_MOCK) return mockExtractDocumentReq(name);
    return ensureOk(await jsonPost('/api/documents/extract', {
      name: name,
      data_base64: dataBase64
    }));
  };

  API.listDocuments = async function () {
    if (IS_MOCK) return mockListDocumentsReq();
    return ensureOk(await requestJson('/api/documents', { cache: 'no-store' }));
  };

  API.deleteDocument = async function (id) {
    if (IS_MOCK) return mockDeleteDocumentReq(id);
    return ensureOk(await requestJson('/api/documents/' + encodeURIComponent(id), { method: 'DELETE' }));
  };

  /* ---------- v3.4：会话文档固定 + 生成文件读取 ---------- */

  var mockSessionDocs = {};

  async function mockGetSessionDoc(session) {
    await sleep(220);
    var id = mockSessionDocs[session] || '';
    var doc = null;
    if (id) {
      mockDocDB.items.forEach(function (item) {
        if (item.id === id) doc = mockClone(item);
      });
    }
    return { ok: true, doc_id: id, doc: doc };
  }

  async function mockSetSessionDoc(session, docId) {
    await sleep(180);
    if (!session) return { ok: false, error: 'session 为空' };
    if (docId) mockSessionDocs[session] = docId;
    else delete mockSessionDocs[session];
    return { ok: true, doc_id: docId || '' };
  }

  /* 截图用：?mock=1&demo=sessiondoc 预置一条已固定的会话文档 */
  if (AUTO_DEMO === 'sessiondoc') {
    mockSessionDocs['s-mock-demo'] = 'doc-mock-paper';
  }

  function mockBarChartBlob(name) {
    var esc = escapeHtml(name);
    var bars = [[72, 246], [148, 198], [224, 168], [300, 252], [376, 132], [452, 108]];
    var rects = '';
    bars.forEach(function (bar, idx) {
      var x = 120 + idx * 92;
      var h = bar[0] * 2.4;
      var y = 420 - h;
      rects += '<rect x="' + x + '" y="' + y + '" width="52" height="' + h + '" rx="6" fill="url(#c-bar)" opacity="' + (0.55 + idx * 0.06).toFixed(2) + '"/>';
    });
    var svg = '<svg xmlns="' + SVG_NS + '" width="900" height="600" viewBox="0 0 900 600">' +
      '<defs><linearGradient id="c-bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#081018"/><stop offset="1" stop-color="#101a2b"/></linearGradient>' +
      '<linearGradient id="c-bar" x1="0" y1="1" x2="0" y2="0"><stop offset="0" stop-color="#0891b2"/><stop offset="1" stop-color="#67e8f9"/></linearGradient></defs>' +
      '<rect width="900" height="600" rx="22" fill="url(#c-bg)"/>' +
      '<text x="60" y="72" fill="#e7edf7" font-family="Microsoft YaHei, sans-serif" font-size="28" font-weight="700">Ct 均值对比 · mock</text>' +
      '<text x="60" y="106" fill="#64748b" font-family="Microsoft YaHei, sans-serif" font-size="16">' + esc + '</text>' +
      '<line x1="92" y1="420" x2="820" y2="420" stroke="#1e293b" stroke-width="2"/>' +
      '<line x1="92" y1="120" x2="92" y2="420" stroke="#1e293b" stroke-width="2"/>' +
      rects +
      '<text x="450" y="556" text-anchor="middle" fill="#475569" font-family="Microsoft YaHei, sans-serif" font-size="15">图表由分析回复生成 · outbox/charts/</text>' +
      '</svg>';
    return new Blob([svg], { type: 'image/svg+xml;charset=utf-8' });
  }

  function mockLineChartBlob(name) {
    var esc = escapeHtml(name);
    var d = 'M90 430 C 180 330, 240 300, 330 250 S 470 190, 560 160 S 700 120, 820 96';
    var svg = '<svg xmlns="' + SVG_NS + '" width="900" height="600" viewBox="0 0 900 600">' +
      '<defs><linearGradient id="l-bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#081018"/><stop offset="1" stop-color="#121a2f"/></linearGradient>' +
      '<linearGradient id="l-ln" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#22d3ee"/><stop offset="1" stop-color="#a78bfa"/></linearGradient></defs>' +
      '<rect width="900" height="600" rx="22" fill="url(#l-bg)"/>' +
      '<text x="60" y="72" fill="#e7edf7" font-family="Microsoft YaHei, sans-serif" font-size="28" font-weight="700">标准曲线 · mock</text>' +
      '<text x="60" y="106" fill="#64748b" font-family="Microsoft YaHei, sans-serif" font-size="16">' + esc + '</text>' +
      '<line x1="92" y1="440" x2="828" y2="440" stroke="#1e293b" stroke-width="2"/>' +
      '<line x1="92" y1="130" x2="92" y2="440" stroke="#1e293b" stroke-width="2"/>' +
      '<path d="' + d + '" fill="none" stroke="url(#l-ln)" stroke-width="3.5" stroke-linecap="round"/>' +
      '<circle cx="330" cy="250" r="5" fill="#67e8f9"/><circle cx="560" cy="160" r="5" fill="#a78bfa"/>' +
      '<text x="450" y="556" text-anchor="middle" fill="#475569" font-family="Microsoft YaHei, sans-serif" font-size="15">图表由分析回复生成 · outbox/charts/</text>' +
      '</svg>';
    return new Blob([svg], { type: 'image/svg+xml;charset=utf-8' });
  }

  function mockImageBlob(path) {
    var base = baseName(path);
    if (/柱|box|bar|chart/i.test(base)) return mockBarChartBlob(base);
    if (/曲线|line|curve|标准/i.test(base)) return mockLineChartBlob(base);
    var name = escapeHtml(base);
    var svg = '<svg xmlns="' + SVG_NS + '" width="900" height="600" viewBox="0 0 900 600">' +
      '<defs>' +
      '<linearGradient id="m-bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#0a1220"/><stop offset="1" stop-color="#1a1233"/></linearGradient>' +
      '<linearGradient id="m-ln" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#22d3ee"/><stop offset="1" stop-color="#a78bfa"/></linearGradient>' +
      '</defs>' +
      '<rect width="900" height="600" rx="24" fill="url(#m-bg)"/>' +
      '<rect x="26" y="26" width="848" height="548" rx="18" fill="none" stroke="#1e293b" stroke-width="2"/>' +
      '<circle cx="450" cy="250" r="92" fill="none" stroke="url(#m-ln)" stroke-width="3" opacity="0.9"/>' +
      '<text x="450" y="264" text-anchor="middle" fill="#a5f3fc" font-family="Microsoft YaHei, sans-serif" font-size="40" font-weight="700">VV</text>' +
      '<text x="450" y="402" text-anchor="middle" fill="#e7edf7" font-family="Microsoft YaHei, sans-serif" font-size="34" font-weight="700">图片已生成 · mock</text>' +
      '<text x="450" y="446" text-anchor="middle" fill="#64748b" font-family="Microsoft YaHei, sans-serif" font-size="19">' + name + '</text>' +
      '<text x="450" y="516" text-anchor="middle" fill="#475569" font-family="Microsoft YaHei, sans-serif" font-size="16">outbox/image/ · 预览只在本机</text>' +
      '</svg>';
    return new Blob([svg], { type: 'image/svg+xml;charset=utf-8' });
  }

  function mockFileBlob(path) {
    var p = String(path || '');
    if (/\.(png|jpe?g|bmp|svg|webp)$/i.test(p)) return mockImageBlob(p);
    if (/\.pptx$/i.test(p)) {
      return new Blob(['VV-Agent mock PPTX placeholder\n' + p + '\n'], {
        type: 'application/vnd.openxmlformats-officedocument.presentationml.presentation'
      });
    }
    if (/\.md$/i.test(p)) {
      return new Blob(['# mock markdown\n\n' + p + '\n'], { type: 'text/markdown;charset=utf-8' });
    }
    return new Blob(['mock file: ' + p + '\n'], { type: 'text/plain;charset=utf-8' });
  }

  function mockGenReply(message, doc) {
    var text = String(message || '');
    if (/PPT|ppt|幻灯片|演示/.test(text) && /(做|生成|来|出|搞|整|转)/.test(text)) {
      var base = doc && doc.name ? doc.name.replace(/\.[a-z0-9]+$/i, '') : 'VV-Agent';
      var pptName = '做PPT-' + base + '-20261210-2048.pptx';
      var pptPath = 'D:\\vvbuild\\VV-Agent\\outbox\\ppt\\' + pptName;
      return {
        content: '好的，我把「' + (doc && doc.name ? doc.name : '当前内容') + '」整理成 PPT 了。\n\n' +
          '- 主题：vv-dark（深底青紫）\n' +
          '- 页数：8 页\n' +
          '- 版式：封面 / 要点 / 两栏 / 引用 / 结尾\n\n' +
          '【PPT已生成】' + pptPath
      };
    }
    if (/图|图片|海报|封面|猫/.test(text) && /(画|生成|来|出|做)/.test(text)) {
      var imgPath = 'D:\\vvbuild\\VV-Agent\\outbox\\image\\生成图-20261210-2048.png';
      return {
        content: '画好了，放在下面了。\n\n' +
          '- 风格：深色科技风\n' +
          '- 尺寸：900×600\n' +
          '- 说明：mock 环境用占位图代替真实图片\n\n' +
          '【图片已生成】' + imgPath
      };
    }
    return null;
  }

  API.getFileBlob = async function (path) {
    if (IS_MOCK) {
      var blob = mockFileBlob(path);
      if (!blob) throw new Error('文件不存在');
      return blob;
    }
    var res = await apiFetch('/api/file?path=' + encodeURIComponent(path), { cache: 'no-store' });
    if (res.ok) return res.blob();
    if (res.status === 404) {
      /* 兼容还没有 /api/file 的后端：退到 /api/image/render */
      var alt = await apiFetch('/api/image/render?path=' + encodeURIComponent(path), { cache: 'no-store' });
      if (alt.ok) return alt.blob();
      throw new Error('读取文件失败（' + alt.status + '）');
    }
    throw new Error('读取文件失败（' + res.status + '）');
  };

  API.getSessionDoc = async function (session) {
    if (!session) return { ok: true, doc_id: '', doc: null };
    if (IS_MOCK) return mockGetSessionDoc(session);
    return ensureOk(await requestJson('/api/session/doc?session=' + encodeURIComponent(session), { cache: 'no-store' }));
  };

  API.setSessionDoc = async function (session, docId) {
    if (!session) return { ok: true, doc_id: '' };
    if (IS_MOCK) return mockSetSessionDoc(session, docId);
    return ensureOk(await jsonPost('/api/session/doc', { session: session, doc_id: docId || null }));
  };

  function bindSessionDoc(docId) {
    if (!state.session) return;
    API.setSessionDoc(state.session, docId || null).catch(function () { /* 静默 */ });
  }

  async function restoreSessionDoc(sessionId, silent) {
    if (!sessionId) return null;
    try {
      var data = await API.getSessionDoc(sessionId);
      var docRaw = (data && (data.doc || data.document)) || null;
      var docId = String((data && (data.doc_id || data.docId)) || '');
      if (!docRaw && docId) {
        if (!Array.isArray(state.doc.list)) {
          await loadDocuments(true).catch(function () { /* 静默 */ });
        }
        (state.doc.list || []).forEach(function (item) {
          if (item.id === docId && !docRaw) docRaw = item;
        });
      }
      if (docRaw) {
        var doc = normalizeDoc(docRaw);
        if (!doc.id && docId) doc.id = docId;
        state.doc.current = doc;
        renderDocChip();
        registerDocInList(doc);
        if (!silent) toast('已恢复这个会话绑定的文档：' + doc.name, 'ok', 3200);
        return doc;
      }
      if (state.doc.current) {
        state.doc.current = null;
        hideDocChip();
        renderDocList();
      }
      return null;
    } catch (err) {
      if (!silent) toast('恢复会话文档失败：' + humanError(err), 'warn', 3400);
      return null;
    }
  }

  function quickMakePptFromDoc() {
    if (!state.doc.current) {
      toast('先上传或选一份文档', 'warn', 2400);
      return;
    }
    if (!state.ready) {
      toast('VV 还在苏醒，稍等一下', 'warn', 2200);
      return;
    }
    if (state.generating) {
      toast('等 VV 说完这一句', 'info', 1800);
      return;
    }
    dom.input.value = '把这份文献做成 PPT';
    autoGrow();
    sendMessage();
  }

  function renderDocChip(loading) {
    if (!dom.docBar) return;
    var doc = state.doc.current;
    if (!doc && !loading) {
      dom.docBar.hidden = true;
      if (dom.btnDocMakePpt) dom.btnDocMakePpt.hidden = true;
      return;
    }
    dom.docBar.hidden = false;
    if (loading) {
      dom.docChip.classList.add('is-loading');
      dom.docChipIco.textContent = '…';
      dom.docChipName.textContent = '正在解析：' + (state.doc.pendingName || '文件');
      dom.docChipMeta.textContent = 'PDF / 文档 / 图片 OCR 解析中…';
      dom.btnDocClear.disabled = true;
      if (dom.btnDocMakePpt) dom.btnDocMakePpt.hidden = true;
      return;
    }
    dom.docChip.classList.remove('is-loading');
    dom.btnDocClear.disabled = false;
    if (dom.btnDocMakePpt) dom.btnDocMakePpt.hidden = false;
    dom.docChipIco.textContent = doc.ext ? String(doc.ext).toUpperCase().slice(0, 4) : 'DOC';
    dom.docChipName.textContent = (doc.type === 'raw' ? 'RAW 原图：' : '已载入：') + doc.name;
    if (doc.type === 'raw') {
      dom.docChipMeta.textContent = 'RAW 原图 · ' + (doc.path || ('outbox/raw/' + doc.name)) + ' · 暂不能直接预览';
    } else {
      dom.docChipMeta.textContent = fmtChars(doc.chars) + ' 字 · ' + doc.typeLabel +
        (doc.filePath || doc.path ? ' · 发送时自动引用 · 点击打开原文件' : ' · 发送时自动引用');
    }
  }

  function hideDocChip() {
    if (dom.docBar) dom.docBar.hidden = true;
    if (dom.btnDocMakePpt) dom.btnDocMakePpt.hidden = true;
  }

  function updateDocCount() {
    if (!dom.docCount) return;
    var n = (state.doc.list || []).length;
    dom.docCount.hidden = n === 0;
    dom.docCount.textContent = String(n);
  }

  function registerDocInList(doc) {
    if (Array.isArray(state.doc.list)) {
      state.doc.list = state.doc.list.filter(function (item) {
        return item.id !== doc.id;
      });
      state.doc.list.unshift(doc);
    }
    updateDocCount();
  }

  function openFilePicker() {
    if (state.doc.busy) return;
    if (!state.ready) {
      toast('VV 还在苏醒，稍等一下再上传', 'warn', 2200);
      return;
    }
    dom.fileInput.value = '';
    dom.fileInput.click();
  }

  async function onFilePicked() {
    var file = dom.fileInput.files && dom.fileInput.files[0];
    if (!file) return;
    try {
      await handleDocFile(file);
    } finally {
      dom.fileInput.value = '';
    }
  }

  async function readFileBase64(file) {
    return new Promise(function (resolve, reject) {
      var reader = new FileReader();
      reader.onload = function () {
        var result = String(reader.result || '');
        var comma = result.indexOf(',');
        resolve(comma >= 0 ? result.slice(comma + 1) : result);
      };
      reader.onerror = function () {
        reject(new Error('读取文件失败'));
      };
      reader.readAsDataURL(file);
    });
  }

  function friendlyDocError(err) {
    var msg = humanError(err);
    if (err && err.hint) msg += '（' + err.hint + '）';
    if (/pdf/i.test(msg) && /(解析|组件|依赖|缺失|import|module|不可用)/i.test(msg)) {
      return 'PDF 解析组件缺失：可以先把 PDF 另存为 .txt / .md 再上传，或让管理员安装解析组件。';
    }
    if (/docx|word/i.test(msg) && /(解析|组件|缺失|依赖)/i.test(msg)) {
      return 'DOCX 解析组件缺失：可以先另存为 .txt 再上传。';
    }
    if (/ocr|识别/i.test(msg)) {
      return '图片 OCR 失败：换一张更清晰、文字更大的图片试试。';
    }
    if (/(过大|太大|too large|size|字节)/i.test(msg)) {
      return '文件太大了：请上传 20MB 以内的文件。';
    }
    if (/(不支持|unsupported|类型)/i.test(msg)) {
      return '不支持这个文件类型：支持 PDF / TXT / MD / CSV / DOCX / PPTX / PNG / JPG / BMP / RAW。';
    }
    return msg || '解析失败，换个文件试试';
  }

  async function extractRealDocument(file, name) {
    var dataBase64 = await readFileBase64(file);
    var res = await API.extractDocument(name, dataBase64);
    var raw = (res && (res.doc || res.document)) || res || {};
    var doc = normalizeDoc(raw, name);
    if (!doc.id) throw new Error('服务端没有返回 doc_id');
    return doc;
  }

  async function handleDocFile(file) {
    var name = String(file.name || '');
    var ext = docExt(name);
    if (!docExtAllowed(ext)) {
      toast('不支持这个文件类型：支持 PDF / TXT / MD / CSV / DOCX / PPTX / PNG / JPG / BMP / RAW', 'warn', 4200);
      return;
    }
    if (file.size > DOC_MAX_BYTES) {
      toast('文件太大：请上传 20MB 以内的文件', 'warn', 3200);
      return;
    }
    state.doc.busy = true;
    state.doc.pendingName = name;
    dom.btnAttach.disabled = true;
    dom.btnAttach.classList.add('is-busy');
    setWbError(dom.docError, '');
    renderDocChip(true);
    try {
      var doc = IS_MOCK
        ? normalizeDoc((await mockExtractDocumentReq(name)).doc, name)
        : await extractRealDocument(file, name);
      state.doc.current = doc;
      renderDocChip();
      registerDocInList(doc);
      bindSessionDoc(doc.id);
      if (dom.docError) setWbError(dom.docError, '');
      if (doc.type === 'raw' || DOC_RAW_EXTS.indexOf(ext) >= 0) {
        toast('RAW 原图已保存，暂不能直接预览：' + doc.name, 'info', 5200);
      } else {
        toast('已载入 ' + doc.name + '（' + fmtChars(doc.chars) + ' 字 · ' + doc.typeLabel + '）', 'ok', 3400);
      }
      return doc;
    } catch (err) {
      state.doc.current = null;
      hideDocChip();
      var friendly = friendlyDocError(err);
      if (dom.docError) setWbError(dom.docError, friendly);
      toast('载入失败：' + friendly, 'error', 5000);
    } finally {
      state.doc.busy = false;
      state.doc.pendingName = '';
      dom.btnAttach.disabled = false;
      dom.btnAttach.classList.remove('is-busy');
    }
  }

  function clearCurrentDoc(silent) {
    if (!state.doc.current) return;
    bindSessionDoc(null);
    state.doc.current = null;
    hideDocChip();
    if (dom.docPreview) dom.docPreview.hidden = true;
    renderDocList();
    if (!silent) toast('已移除当前文档；后续对话不再引用它', 'info', 2800);
  }

  function openDocDrawer() {
    dom.docDrawer.classList.add('open');
    dom.docDrawer.setAttribute('aria-hidden', 'false');
    wbMaskShow();
    loadDocuments(true).catch(function () { /* 静默 */ });
  }

  function closeDocDrawer() {
    dom.docDrawer.classList.remove('open');
    dom.docDrawer.setAttribute('aria-hidden', 'true');
    wbMaskHideIfIdle();
  }

  async function loadDocuments(silent) {
    if (dom.docError) setWbError(dom.docError, '');
    try {
      var data = await API.listDocuments();
      var raw = (data && (data.documents || data.docs || data.items)) || [];
      var list = [];
      (Array.isArray(raw) ? raw : []).forEach(function (item) {
        var doc = normalizeDoc(item);
        if (doc.id || doc.name) list.push(doc);
      });
      state.doc.list = list;
      if (state.doc.current) {
        var current = list.filter(function (doc) {
          return doc.id && doc.id === state.doc.current.id;
        })[0];
        if (current) state.doc.current = current;
      }
      renderDocList();
      renderDocChip();
      updateDocCount();
      return list;
    } catch (err) {
      if (!silent) {
        if (dom.docError) setWbError(dom.docError, wbErrorText('读取文档列表失败', err));
        toast('读取文档列表失败：' + humanError(err), 'error', 3600);
      }
      throw err;
    }
  }

  function renderDocList() {
    if (!dom.docList) return;
    var list = state.doc.list || [];
    dom.docList.innerHTML = '';
    if (!list.length) {
      dom.docList.appendChild(mk('div', 'wb-empty', '还没有文档。点下面的「上传文档 / 图片」，把 PDF、Word、图片（OCR）或文本传进来。'));
      return;
    }
    list.forEach(function (doc) {
      var isCurrent = !!(state.doc.current && doc.id && state.doc.current.id === doc.id);
      var row = mk('div', 'doc-item' + (isCurrent ? ' is-current' : ''));
      row.dataset.docId = doc.id;
      row.appendChild(mk('span', 'doc-item-ico', doc.ext ? String(doc.ext).toUpperCase().slice(0, 4) : 'DOC'));

      var main = mk('div', 'doc-item-main');
      main.appendChild(mk('div', 'doc-item-name', doc.name));
      var bits = [fmtChars(doc.chars) + ' 字', doc.typeLabel];
      if (doc.created) bits.push(fmtDateTime(doc.created));
      main.appendChild(mk('div', 'doc-item-meta', bits.join(' · ')));
      row.appendChild(main);

      var actions = mk('div', 'doc-item-actions');
      var setBtn = mk('button', 'mini-btn doc-set-btn', isCurrent ? '当前' : '设为当前');
      setBtn.type = 'button';
      setBtn.disabled = isCurrent;
      setBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        setCurrentDoc(doc);
      });
      actions.appendChild(setBtn);
      var del = mk('button', 'doc-del-btn', '删除');
      del.type = 'button';
      del.title = '删除这个文档';
      del.addEventListener('click', function (e) {
        e.stopPropagation();
        askDeleteDoc(doc);
      });
      actions.appendChild(del);
      row.appendChild(actions);

      row.addEventListener('click', function () {
        setCurrentDoc(doc);
      });
      dom.docList.appendChild(row);
    });
  }

  function showDocPreview(doc) {
    if (!doc || !dom.docPreview) {
      if (dom.docPreview) dom.docPreview.hidden = true;
      return;
    }
    dom.docPreview.hidden = false;
    dom.docPreviewName.textContent = doc.name;
    if (doc.type === 'raw' || DOC_RAW_EXTS.indexOf(String(doc.ext || '').toLowerCase()) >= 0) {
      dom.docPreviewMeta.textContent = 'RAW 原图 · 暂不能预览';
      dom.docPreviewText.textContent = 'RAW 原图已保存，暂不能直接预览。\n\n路径：' + (doc.path || ('outbox/raw/' + doc.name)) + '\n\n需要转成 JPG / PNG 后才能预览；发送消息时仍会带上这个 RAW 文件（由后端处理）。';
      return;
    }
    dom.docPreviewMeta.textContent = fmtChars(doc.chars) + ' 字 · ' + doc.typeLabel +
      (doc.type === 'image' ? ' · 点击上方文档条可看原图' : ' · 点击上方文档条可打开原文件');
    if (doc.type === 'image') {
      dom.docPreviewText.textContent = String(doc.text || '') ||
        '（图片已保存原图；点击上方文档条可打开原图查看。）';
      return;
    }
    var text = String(doc.text || '');
    if (!text) {
      text = '（列表接口没有返回正文；发送消息时仍会带 doc_id，由服务端读取全文。）';
    }
    var shown = text.length > 1600 ? text.slice(0, 1600) + '\n…' : text;
    dom.docPreviewText.textContent = shown;
  }

  async function openCurrentDocOriginal() {
    var doc = state.doc.current;
    if (!doc || !(doc.id || doc.name)) return;
    var filePath = String(doc.filePath || doc.path || '');
    if (!filePath) {
      toast('这个文档没有保存原文件（旧文档请重新上传一次）', 'warn', 3600);
      return;
    }
    var isImage = doc.type === 'image' || /\.(png|jpe?g|bmp|tif|tiff|webp)$/i.test(filePath);
    if (isImage) {
      if (!/\.(png|jpe?g|bmp|tif|tiff|webp)$/i.test(filePath)) {
        toast('这张图是旧版上传的（当时没保存原图），重新上传一次就能点击查看原图了', 'warn', 5200);
        return;
      }
      try {
        var res = await apiFetch('/api/file?path=' + encodeURIComponent(filePath));
        if (!res.ok) throw new Error('HTTP ' + res.status);
        var blob = await res.blob();
        var url = URL.createObjectURL(blob);
        openImageLightbox(url, doc.name);
      } catch (err) {
        toast('打开图片失败：' + humanError(err), 'error', 3600);
      }
      return;
    }
    try {
      await jsonPost('/api/files/open', { path: filePath });
      toast('已用系统默认程序打开原文件', 'ok', 2600);
    } catch (err) {
      toast('打开原文件失败：' + humanError(err), 'error', 4200);
    }
  }

  function setCurrentDoc(doc, silent) {
    if (!doc) return;
    state.doc.current = doc;
    renderDocChip();
    renderDocList();
    showDocPreview(doc);
    bindSessionDoc(doc.id || null);
    if (!silent) toast('已设为当前文档：' + doc.name, 'ok', 2600);
  }

  function askDeleteDoc(doc) {
    openConfirm({
      title: '删除文档？',
      text: '「' + doc.name + '」会从文档库删掉；如果它是当前文档，也会一并取消引用。',
      okText: '删除',
      danger: true,
      onOk: async function () {
        try {
          await API.deleteDocument(doc.id);
          state.doc.list = (state.doc.list || []).filter(function (item) {
            return item.id !== doc.id;
          });
          if (state.doc.current && state.doc.current.id === doc.id) clearCurrentDoc(true);
          if (dom.docPreview && (!state.doc.current || !state.doc.current.text)) dom.docPreview.hidden = true;
          renderDocList();
          updateDocCount();
          toast('文档已删除', 'ok', 2200);
        } catch (err) {
          toast('删除文档失败：' + humanError(err), 'error', 3600);
        }
      }
    });
  }

  function safeFilePart(value) {
    var s = String(value || '文档').replace(/[\\/:*?"<>|\s]+/g, '-').slice(0, 40);
    return s || '文档';
  }

  function downloadBlob(name, content, mime) {
    var blob = new Blob([content], { type: mime || 'text/plain;charset=utf-8' });
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () {
      URL.revokeObjectURL(url);
    }, 5000);
  }

  function saveAnalysisMarkdown(msg, doc) {
    var now = new Date();
    var model = (state.status && state.status.model) ? state.status.model : '本地模型';
    var lines = [
      '# 文档分析 · ' + (doc.name || '文档'),
      '',
      '- 生成时间：' + fmtDateTime(now.toISOString()),
      '- 文档：' + (doc.name || '—') + '（' + fmtChars(doc.chars) + ' 字 · ' + doc.typeLabel + '）',
      '- 模型：' + model,
      '',
      '## 我的问题',
      '',
      String(msg.question || '（未记录）'),
      '',
      '## VV 的回答',
      '',
      String(msg.content || ''),
      ''
    ];
    var fileName = '文档分析-' + safeFilePart(doc.name) + '-' +
      now.getFullYear() + pad(now.getMonth() + 1) + pad(now.getDate()) +
      '-' + pad(now.getHours()) + pad(now.getMinutes()) + '.md';
    downloadBlob(fileName, lines.join('\n'), 'text/markdown;charset=utf-8');
    toast('已保存分析结果：' + fileName, 'ok', 3200);
  }

  function attachDocSaveAction(parts, msg, doc) {
    if (!parts || !parts.meta || !doc) return;
    var btn = mk('button', 'doc-save-btn', '保存分析结果为 .md');
    btn.type = 'button';
    btn.title = '把这次问答保存成 markdown 文件';
    btn.addEventListener('click', function () {
      saveAnalysisMarkdown(msg, doc);
    });
    parts.meta.appendChild(btn);
  }

  function mockUploadDemo(name) {
    var ext = docExt(name);
    var type = docTypeOf(ext);
    var text = mockDocText(name, type);
    var doc = normalizeDoc({
      id: 'doc-mock-' + (++mockDocDB.seq),
      name: name,
      ext: ext,
      type: type,
      chars: mockDocCharCount(type, text),
      text: text,
      path: type === 'raw' ? ('outbox/raw/' + name) : '',
      created: new Date().toISOString()
    }, name);
    mockDocDB.items.unshift(doc);
    state.doc.current = doc;
    renderDocChip();
    registerDocInList(doc);
    return doc;
  }

  /* ================= 32. 进化：用云端大脑改自己 ================= */

  var EVOLVE_STAGES = [
    { key: 'plan', name: '规划', desc: '读懂需求、挑要改的文件' },
    { key: 'read', name: '读取文件', desc: '读取相关代码与配置' },
    { key: 'write', name: '写代码', desc: '生成修改并落到沙盒' },
    { key: 'test', name: '自测', desc: '语法检查 + 沙盒启动验证' },
    { key: 'apply', name: '应用', desc: '备份后写回并记录' }
  ];
  var EVOLVE_POLL_MS = 1500;

  var mockEvolve = {
    seq: 0,
    nextMode: 'done',
    job: null,
    history: [
      {
        job_id: 'evo-mock-20261210-1',
        backup_id: 'bk-20261210-1',
        ts: '2026-12-10T18:20:00',
        requirement: '新增 GET /api/version 接口并显示版本号',
        status: 'done',
        files_changed: ['app/server.py', 'app/ui/app.js'],
        changelog: '1) 新增 GET /api/version 接口\n2) 顶栏显示版本号\n3) 更新 docs/AGENT.md',
        elapsed: 84
      },
      {
        job_id: 'evo-mock-20261209-2',
        backup_id: 'bk-20261209-2',
        ts: '2026-12-09T21:05:00',
        requirement: '让偏好页支持导出 / 导入 JSON',
        status: 'failed',
        files_changed: [],
        changelog: '',
        error: '沙盒自测未通过：/api/status 未在 120 秒内就绪（live 未被修改）',
        elapsed: 132
      },
      {
        job_id: 'evo-mock-20261208-3',
        backup_id: 'bk-20261208-3',
        ts: '2026-12-08T15:40:00',
        requirement: '给文档库条目加一个“复制路径”按钮',
        status: 'done',
        files_changed: ['app/ui/index.html', 'app/ui/app.js', 'app/ui/style.css'],
        changelog: '文档库条目增加复制路径按钮，并补了 toast 提示。',
        elapsed: 67
      }
    ]
  };

  function mockEvolveStart(requirement) {
    return (async function () {
      await sleep(600);
      mockEvolve.seq += 1;
      mockEvolve.job = {
        jobId: 'evo-mock-' + Date.now().toString(36) + '-' + mockEvolve.seq,
        requirement: String(requirement || ''),
        startedAt: Date.now(),
        mode: mockEvolve.nextMode || 'done',
        final: null
      };
      return { ok: true, job_id: mockEvolve.job.jobId };
    })();
  }

  function mockEvolveStageStates(elapsed, mode) {
    var activeIndex = 0;
    var failedIndex = -1;
    if (mode === 'running') {
      if (elapsed < 2) activeIndex = 0;
      else if (elapsed < 4) activeIndex = 1;
      else if (elapsed < 6.5) activeIndex = 2;
      else if (elapsed < 9) activeIndex = 3;
      else activeIndex = 4;
    } else if (mode === 'failed') {
      if (elapsed < 1.2) activeIndex = 0;
      else if (elapsed < 2.4) activeIndex = 1;
      else if (elapsed < 3.6) activeIndex = 2;
      else {
        activeIndex = 99;
        failedIndex = 3;
      }
    } else {
      if (elapsed < 1.2) activeIndex = 0;
      else if (elapsed < 2.6) activeIndex = 1;
      else if (elapsed < 4.2) activeIndex = 2;
      else if (elapsed < 5.4) activeIndex = 3;
      else if (elapsed < 6.4) activeIndex = 4;
      else activeIndex = 5;
    }
    return EVOLVE_STAGES.map(function (stage, index) {
      var state = 'pending';
      if (failedIndex === index) state = 'failed';
      else if (failedIndex >= 0) state = index < failedIndex ? 'done' : 'pending';
      else if (index < activeIndex) state = 'done';
      else if (index === activeIndex) state = 'active';
      return { key: stage.key, name: stage.name, state: state };
    });
  }

  function mockEvolveStatus() {
    return (async function () {
      await sleep(120);
      var job = mockEvolve.job;
      if (!job) {
        return {
          ok: true, status: 'idle', stages: [], files_changed: [],
          changelog: '', error: '', job_id: '', elapsed: 0
        };
      }
      if (job.final) return mockClone(job.final);
      var elapsed = Math.max(0, (Date.now() - job.startedAt) / 1000);
      var states = mockEvolveStageStates(elapsed, job.mode);
      var stages = EVOLVE_STAGES.map(function (stage, index) {
        return { name: stage.name, state: states[index].state, detail: '' };
      });
      var status = 'running';
      var files = [];
      var changelog = '';
      var error = '';
      if (job.mode === 'done' && elapsed >= 7) {
        status = 'done';
        files = ['app/server.py', 'app/ui/app.js', 'app/ui/index.html', 'docs/AGENT.md'];
        changelog = '1) 新增 GET /api/version 接口，返回 ok / version / model / brain_provider。\n2) 顶栏启动时读取版本号并显示。\n3) 更新 docs/AGENT.md 的接口列表与示例。';
      } else if (job.mode === 'failed' && elapsed >= 4.2) {
        status = 'failed';
        error = '沙盒自测未通过：启动 sandbox server 后 /api/status 未在 120 秒内就绪（可能是依赖或端口问题）。live 文件未被修改。';
      }
      var payload = {
        ok: true,
        status: status,
        stages: stages,
        files_changed: files,
        changelog: changelog,
        error: error,
        job_id: job.jobId,
        elapsed: Math.round(elapsed)
      };
      if (status === 'done' || status === 'failed') job.final = mockClone(payload);
      return payload;
    })();
  }

  function mockEvolveCancel() {
    return (async function () {
      await sleep(300);
      if (mockEvolve.job) {
        var elapsed = Math.max(0, (Date.now() - mockEvolve.job.startedAt) / 1000);
        mockEvolve.job.final = {
          ok: true,
          status: 'cancelled',
          stages: [{ name: '规划', state: 'done', detail: '' }, { name: '读取文件', state: 'pending', detail: '' }],
          files_changed: [],
          changelog: '',
          error: '',
          job_id: mockEvolve.job.jobId,
          elapsed: Math.round(elapsed)
        };
      }
      return { ok: true };
    })();
  }

  function mockEvolveHistory() {
    return (async function () {
      await sleep(500);
      return { ok: true, history: mockClone(mockEvolve.history) };
    })();
  }

  function mockEvolveRollback(backupId) {
    return (async function () {
      await sleep(700);
      var hit = null;
      mockEvolve.history.forEach(function (entry) {
        if (entry.backup_id === backupId) hit = entry;
      });
      if (hit) hit.status = 'rolled_back';
      return { ok: true };
    })();
  }

  function mockEvolveRestart() {
    return (async function () {
      await sleep(300);
      return { ok: true };
    })();
  }

  API.evolveStart = async function (requirement) {
    if (IS_MOCK) return mockEvolveStart(requirement);
    return ensureOk(await jsonPost('/api/evolve/start', { requirement: requirement }));
  };

  API.evolveStatus = async function () {
    if (IS_MOCK) return mockEvolveStatus();
    return ensureOk(await requestJson('/api/evolve/status', { cache: 'no-store' }));
  };

  API.evolveHistory = async function () {
    if (IS_MOCK) return mockEvolveHistory();
    return ensureOk(await requestJson('/api/evolve/history', { cache: 'no-store' }));
  };

  API.evolveRollback = async function (backupId) {
    if (IS_MOCK) return mockEvolveRollback(backupId);
    return ensureOk(await jsonPost('/api/evolve/rollback', { backup_id: backupId }));
  };

  API.evolveRestart = async function () {
    if (IS_MOCK) return mockEvolveRestart();
    return ensureOk(await jsonPost('/api/evolve/restart', {}));
  };

  API.evolveCancel = async function () {
    if (IS_MOCK) return mockEvolveCancel();
    return ensureOk(await jsonPost('/api/evolve/cancel', {}));
  };

  function fmtElapsed(seconds) {
    var s = Number(seconds);
    if (!isFinite(s) || s < 0) s = 0;
    s = Math.round(s);
    if (s < 60) return s + ' 秒';
    var m = Math.floor(s / 60);
    var rest = s % 60;
    return m + ' 分 ' + (rest ? rest + ' 秒' : '');
  }

  function updateEvolutionBadge() {
    if (!dom.prefEvolutionBadge) return;
    var enabled = dom.prefEvolutionEnabled && dom.prefEvolutionEnabled.checked;
    dom.prefEvolutionBadge.textContent = enabled ? '默认开启' : '已关闭';
    dom.prefEvolutionBadge.className = 'wb-badge ' + (enabled ? 'ok-badge' : '');
    updateEvolvePrechecks();
  }

  function updateEvolvePrechecks() {
    if (!dom.btnEvolveStart) return;
    var prefs = state.wb.prefs || {};
    var evo = prefs.evolution || {};
    var disabled = evo.enabled === false;
    if (dom.evolveDisabledHint) dom.evolveDisabledHint.hidden = !disabled;
    if (dom.btnEvolveStart) dom.btnEvolveStart.disabled = disabled || !!state.evolve.running;
    var cloudOk = state.agent.provider === 'cloud' && state.agent.cloudConfigured;
    if (dom.evolveCloudHint) dom.evolveCloudHint.hidden = cloudOk;
  }

  function openEvolveDrawer() {
    dom.evolveDrawer.classList.add('open');
    dom.evolveDrawer.setAttribute('aria-hidden', 'false');
    wbMaskShow();
    refreshSystemStatus(true).catch(function () { /* 静默 */ });
    loadPreferences(true).then(function () {
      updateEvolutionBadge();
      updateEvolvePrechecks();
    }).catch(function () { /* 静默 */ });
    updateEvolvePrechecks();
  }

  function closeEvolveDrawer() {
    dom.evolveDrawer.classList.remove('open');
    dom.evolveDrawer.setAttribute('aria-hidden', 'true');
    wbMaskHideIfIdle();
  }

  function normalizeEvolveStage(raw, index) {
    var base = EVOLVE_STAGES[index] || { name: '阶段 ' + (index + 1) };
    raw = raw && typeof raw === 'object' ? raw : {};
    var name = String(raw.name || raw.stage || raw.title || base.name);
    var state = String(raw.state || raw.status || '').toLowerCase();
    var map = {
      done: 'done', finished: 'done', finish: 'done', ok: 'done', success: 'done', completed: 'done',
      active: 'active', running: 'active', current: 'active', doing: 'active',
      failed: 'failed', error: 'failed', fail: 'failed',
      pending: 'pending', waiting: 'pending', idle: 'pending', skipped: 'pending'
    };
    return { name: name, state: map[state] || 'pending', detail: String(raw.detail || raw.message || raw.note || '') };
  }

  function normalizeEvolveStatus(data) {
    data = data && typeof data === 'object' ? data : {};
    var status = String(data.status || data.state || '').toLowerCase();
    if (status === 'stage' || status === 'staging' || status === 'running' || status === 'applying') status = 'running';
    if (['idle', 'running', 'done', 'failed', 'cancelled'].indexOf(status) < 0) status = 'running';

    var rawStages = data.stages || data.stage_list || [];
    var stages = [];
    (Array.isArray(rawStages) ? rawStages : []).forEach(function (item, index) {
      stages.push(normalizeEvolveStage(item, index));
    });
    if (!stages.length) {
      EVOLVE_STAGES.forEach(function (stage, index) {
        stages.push({
          name: stage.name,
          state: status === 'done' ? 'done' : (index === 0 && status === 'running' ? 'active' : 'pending'),
          detail: ''
        });
      });
    }

    if (status === 'failed') {
      var failedIdx = -1;
      stages.forEach(function (stage, index) {
        if (stage.state === 'failed' && failedIdx === -1) failedIdx = index;
      });
      if (failedIdx === -1) {
        var lastActive = -1;
        stages.forEach(function (stage, index) {
          if (stage.state === 'active') lastActive = index;
        });
        failedIdx = lastActive >= 0 ? lastActive : stages.length - 1;
        stages[failedIdx].state = 'failed';
      }
      stages.forEach(function (stage, index) {
        if (index > failedIdx) stage.state = 'pending';
      });
    }

    var files = data.files_changed || data.files || [];
    if (!Array.isArray(files)) files = [];
    files = files.map(function (item) {
      if (typeof item === 'string') return item;
      return String((item && (item.path || item.name || item.file)) || '');
    }).filter(Boolean);

    var changelog = data.changelog || data.change_log || data.summary || '';
    if (Array.isArray(changelog)) changelog = changelog.join('\n');

    var elapsedRaw = data.elapsed;
    var seconds = 0;
    if (typeof elapsedRaw === 'number' && isFinite(elapsedRaw)) {
      seconds = elapsedRaw > 600 ? elapsedRaw / 1000 : elapsedRaw;
    } else if (typeof elapsedRaw === 'string') {
      var num = parseFloat(elapsedRaw);
      if (isFinite(num)) seconds = num > 600 ? num / 1000 : num;
    }

    return {
      status: status,
      stages: stages,
      files: files,
      changelog: String(changelog || ''),
      error: String(data.error || data.message || ''),
      jobId: String(data.job_id || data.jobId || data.id || ''),
      elapsed: seconds
    };
  }

  function evolveStageIcon(state) {
    if (state === 'done') return '✓';
    if (state === 'active') return '●';
    if (state === 'failed') return '✕';
    return '○';
  }

  function renderEvolveStages(stages) {
    if (!dom.evolveStages) return;
    dom.evolveStages.innerHTML = '';
    stages.forEach(function (stage, index) {
      var item = mk('div', 'evolve-stage is-' + stage.state);
      item.appendChild(mk('span', 'evolve-stage-icon', evolveStageIcon(stage.state)));
      var main = mk('div', 'evolve-stage-main');
      var head = mk('div', 'evolve-stage-head');
      head.appendChild(mk('span', 'evolve-stage-idx', String(index + 1)));
      head.appendChild(mk('span', 'evolve-stage-name', stage.name));
      if (stage.state === 'active') head.appendChild(mk('span', 'wb-badge active-badge', '进行中'));
      main.appendChild(head);
      if (stage.detail) main.appendChild(mk('div', 'evolve-stage-detail', stage.detail));
      item.appendChild(main);
      dom.evolveStages.appendChild(item);
    });
  }

  function setEvolveFormEnabled(enabled) {
    if (dom.evolveRequirement) dom.evolveRequirement.disabled = !enabled;
    if (dom.btnEvolveStart) dom.btnEvolveStart.disabled = !enabled || !!(state.wb.prefs && state.wb.prefs.evolution && state.wb.prefs.evolution.enabled === false);
  }

  function renderEvolveProgress(st) {
    state.evolve.running = true;
    dom.evolveFormCard.hidden = false;
    setEvolveFormEnabled(false);
    dom.btnEvolveStart.textContent = '进化中…';
    dom.btnEvolveCancel.hidden = false;
    dom.evolveProgressCard.hidden = false;
    dom.evolveResultCard.hidden = true;
    dom.evolveHistoryCard.hidden = true;
    setWbError(dom.evolveError, '');
    setWbError(dom.evolveResultError, '');
    dom.btnEvolveRetry.hidden = true;
    renderEvolveStages(st.stages);
    var active = null;
    st.stages.forEach(function (stage) {
      if (stage.state === 'active') active = stage;
    });
    var elapsed = st.elapsed || (state.evolve.startedAt ? (Date.now() - state.evolve.startedAt) / 1000 : 0);
    dom.evolveElapsed.textContent = fmtElapsed(elapsed);
    if (active) {
      dom.evolveCurrent.textContent = '正在' + active.name + (active.detail ? '：' + active.detail : '…');
    } else {
      var failed = null;
      st.stages.forEach(function (stage) {
        if (stage.state === 'failed') failed = stage;
      });
      dom.evolveCurrent.textContent = failed ? ('卡在「' + failed.name + '」') : '等待下一阶段…';
    }
    dom.evolveProgressReq.hidden = !state.evolve.requirement;
    dom.evolveProgressReq.textContent = '需求：' + (state.evolve.requirement || '');
    dom.evolveJobTip.textContent = 'job_id：' + (st.jobId || state.evolve.jobId || '—');
  }

  function renderEvolveSuccess(st) {
    state.evolve.running = false;
    stopEvolvePolling();
    state.evolve.result = st;
    setEvolveFormEnabled(true);
    dom.btnEvolveStart.textContent = '开始进化';
    dom.btnEvolveCancel.hidden = true;
    dom.evolveFormCard.hidden = true;
    dom.evolveProgressCard.hidden = true;
    dom.evolveHistoryCard.hidden = true;
    dom.evolveResultCard.hidden = false;
    dom.evolveResultTitle.textContent = '进化成功';
    dom.evolveResultBadge.textContent = '已完成';
    dom.evolveResultBadge.className = 'wb-badge ok-badge';
    dom.evolveResultMeta.textContent = '耗时 ' + fmtElapsed(st.elapsed) + ' · job_id ' + (st.jobId || '—');
    dom.evolveFilesCount.textContent = String(st.files.length);
    dom.evolveFiles.innerHTML = '';
    if (!st.files.length) {
      dom.evolveFiles.appendChild(mk('div', 'wb-empty', '这次没有文件改动。'));
    } else {
      st.files.forEach(function (file) {
        var row = mk('div', 'evolve-file');
        row.appendChild(mk('span', 'evolve-file-icon', 'FILE'));
        row.appendChild(mk('span', 'evolve-file-path', file));
        dom.evolveFiles.appendChild(row);
      });
    }
    dom.evolveChangelog.textContent = st.changelog || '（没有提供更新说明）';
    dom.evolveChangelogWrap.hidden = false;
    dom.evolveFilesWrap.hidden = false;
    setWbError(dom.evolveResultError, '');
    dom.btnEvolveRetry.hidden = true;
    dom.btnEvolveRestart.hidden = false;
    dom.evolveRestartHint.hidden = true;
    dom.evolveRestarting.hidden = true;
    dom.btnEvolveReload.hidden = true;
    dom.btnEvolveStart.textContent = '开始进化';
    toast('进化完成，可以重启生效', 'ok', 3600);
  }

  function renderEvolveFailed(st) {
    state.evolve.running = false;
    stopEvolvePolling();
    setEvolveFormEnabled(true);
    dom.btnEvolveStart.textContent = '开始进化';
    dom.btnEvolveCancel.hidden = true;
    dom.evolveFormCard.hidden = false;
    dom.evolveProgressCard.hidden = false;
    dom.evolveHistoryCard.hidden = true;
    dom.evolveResultCard.hidden = false;
    dom.evolveResultTitle.textContent = '进化失败';
    dom.evolveResultBadge.textContent = '失败';
    dom.evolveResultBadge.className = 'wb-badge danger-badge';
    dom.evolveResultMeta.textContent = '耗时 ' + fmtElapsed(st.elapsed) + ' · job_id ' + (st.jobId || '—');
    dom.evolveFilesWrap.hidden = true;
    dom.evolveChangelogWrap.hidden = true;
    dom.evolveRestartHint.hidden = true;
    dom.btnEvolveRestart.hidden = true;
    dom.btnEvolveRetry.hidden = false;
    renderEvolveStages(st.stages);
    dom.evolveElapsed.textContent = fmtElapsed(st.elapsed);
    dom.evolveCurrent.textContent = '失败：' + (st.error || '未知原因');
    dom.evolveProgressReq.hidden = !state.evolve.requirement;
    dom.evolveProgressReq.textContent = '需求：' + (state.evolve.requirement || '');
    dom.evolveJobTip.textContent = 'job_id：' + (st.jobId || '—');
    setWbError(dom.evolveResultError, st.error || '进化失败');
    toast('进化失败：' + (st.error || '未知原因'), 'error', 4800);
  }

  function renderEvolveCancelled(st) {
    state.evolve.running = false;
    stopEvolvePolling();
    setEvolveFormEnabled(true);
    dom.btnEvolveStart.textContent = '开始进化';
    dom.btnEvolveCancel.hidden = true;
    dom.evolveFormCard.hidden = false;
    dom.evolveProgressCard.hidden = true;
    dom.evolveHistoryCard.hidden = true;
    dom.evolveResultCard.hidden = false;
    dom.evolveResultTitle.textContent = '已取消';
    dom.evolveResultBadge.textContent = '已取消';
    dom.evolveResultBadge.className = 'wb-badge warn-badge';
    dom.evolveResultMeta.textContent = 'job_id ' + ((st && st.jobId) || state.evolve.jobId || '—') + ' · live 文件未被修改';
    dom.evolveFilesWrap.hidden = true;
    dom.evolveChangelogWrap.hidden = true;
    dom.evolveRestartHint.hidden = true;
    dom.btnEvolveRestart.hidden = true;
    dom.btnEvolveRetry.hidden = false;
    setWbError(dom.evolveResultError, '');
    toast('已取消进化，live 文件未被修改', 'info', 3000);
  }

  function applyEvolveStatus(data) {
    var st = normalizeEvolveStatus(data);
    state.evolve.status = st;
    if (st.jobId) state.evolve.jobId = st.jobId;
    if (st.status === 'running') {
      renderEvolveProgress(st);
      return;
    }
    if (st.status === 'done') {
      renderEvolveSuccess(st);
      return;
    }
    if (st.status === 'failed') {
      renderEvolveFailed(st);
      return;
    }
    if (st.status === 'cancelled') {
      renderEvolveCancelled(st);
      return;
    }
    if (state.evolve.running) {
      renderEvolveProgress(st);
    }
  }

  function startEvolvePolling() {
    stopEvolvePolling();
    state.evolve.pollFails = 0;
    state.evolve.pollTimer = setInterval(pollEvolveStatus, EVOLVE_POLL_MS);
  }

  function stopEvolvePolling() {
    if (state.evolve.pollTimer) {
      clearInterval(state.evolve.pollTimer);
      state.evolve.pollTimer = null;
    }
  }

  async function pollEvolveStatus() {
    try {
      var data = await API.evolveStatus();
      state.evolve.pollFails = 0;
      applyEvolveStatus(data);
    } catch (err) {
      state.evolve.pollFails += 1;
      if (state.evolve.pollFails >= 3) {
        stopEvolvePolling();
        state.evolve.running = false;
        setEvolveFormEnabled(true);
        dom.evolveProgressCard.hidden = true;
        setWbError(dom.evolveError, '读取进化状态失败：' + humanError(err));
        toast('读取进化状态失败：' + humanError(err), 'error', 4200);
      }
    }
  }

  function friendlyEvolveError(err) {
    var msg = humanError(err);
    if (/cloud|云端|api.?key|provider|未配置/i.test(msg)) {
      return '云端大脑不可用：先在「偏好」里填云端 API 并切到云端模型。';
    }
    if (/running|进行中|已有|busy|正在/i.test(msg)) {
      return '已经有进化任务在跑，等它结束或先取消。';
    }
    if (/requirement|需求|empty|为空/i.test(msg)) {
      return '需求不能为空：写清楚想让 VV 改什么。';
    }
    return msg || '进化启动失败';
  }

  async function startEvolve() {
    if (state.evolve.busy.start) return;
    if (state.evolve.running) {
      toast('已经在进化中了，等它结束或先取消', 'warn', 2600);
      return;
    }
    var requirement = dom.evolveRequirement.value.trim();
    if (requirement.length < 4) {
      dom.evolveRequirement.focus();
      toast('先写清楚想让 VV 改什么', 'warn', 2600);
      return;
    }
    var evoPrefs = state.wb.prefs && state.wb.prefs.evolution;
    if (evoPrefs && evoPrefs.enabled === false) {
      setWbError(dom.evolveError, '「自我进化」已在偏好里关闭；打开后才能开始。');
      toast('自我进化已关闭，去偏好打开', 'warn', 3200);
      return;
    }
    state.evolve.busy.start = true;
    state.evolve.requirement = requirement;
    state.evolve.jobId = '';
    state.evolve.startedAt = Date.now();
    state.evolve.result = null;
    state.evolve.running = true;
    setBusy(dom.btnEvolveStart, true, '启动中…');
    setWbError(dom.evolveError, '');
    dom.evolveResultCard.hidden = true;
    dom.evolveHistoryCard.hidden = true;
    dom.evolveProgressCard.hidden = false;
    dom.evolveCurrent.textContent = '正在提交需求…';
    dom.evolveStages.innerHTML = '';
    renderEvolveStages(normalizeEvolveStatus({ status: 'running' }).stages);
    dom.evolveElapsed.textContent = '0 秒';
    dom.evolveJobTip.textContent = 'job_id：—';
    dom.evolveProgressReq.hidden = false;
    dom.evolveProgressReq.textContent = '需求：' + requirement;
    setEvolveFormEnabled(false);
    try {
      var res = await API.evolveStart(requirement);
      state.evolve.jobId = String((res && (res.job_id || res.jobId || res.id)) || '');
      dom.evolveJobTip.textContent = 'job_id：' + (state.evolve.jobId || '—');
      startEvolvePolling();
      pollEvolveStatus();
    } catch (err) {
      state.evolve.running = false;
      setEvolveFormEnabled(true);
      dom.evolveProgressCard.hidden = true;
      var friendly = friendlyEvolveError(err);
      setWbError(dom.evolveError, friendly);
      toast('启动进化失败：' + friendly, 'error', 4800);
    } finally {
      state.evolve.busy.start = false;
      setBusy(dom.btnEvolveStart, false);
      dom.btnEvolveStart.textContent = state.evolve.running ? '进化中…' : '开始进化';
      if (state.evolve.running) dom.btnEvolveStart.disabled = true;
    }
  }

  async function cancelEvolve() {
    if (state.evolve.busy.cancel) return;
    if (!state.evolve.running) {
      toast('当前没有进行中的进化', 'info', 2200);
      return;
    }
    state.evolve.busy.cancel = true;
    setBusy(dom.btnEvolveCancel, true, '取消中…');
    try {
      await API.evolveCancel();
      state.evolve.running = false;
      stopEvolvePolling();
      renderEvolveCancelled({ jobId: state.evolve.jobId });
      setEvolveFormEnabled(true);
    } catch (err) {
      toast('取消失败：' + humanError(err), 'error', 3600);
    } finally {
      state.evolve.busy.cancel = false;
      setBusy(dom.btnEvolveCancel, false);
    }
  }

  function resetEvolveForRetry() {
    state.evolve.running = false;
    state.evolve.result = null;
    state.evolve.error = '';
    dom.evolveResultCard.hidden = true;
    dom.evolveProgressCard.hidden = true;
    dom.evolveHistoryCard.hidden = true;
    dom.evolveFormCard.hidden = false;
    setEvolveFormEnabled(true);
    setWbError(dom.evolveError, '');
    startEvolve();
  }

  function askEvolveRestart() {
    openConfirm({
      title: '重启 VV 生效？',
      text: IS_NATIVE
        ? '重启会短暂断开，Electron 窗口会在服务恢复后自动刷新。确定现在重启吗？'
        : '重启会让当前页面断开；浏览器模式下需要重新双击 start.bat 打开 VV。确定现在重启吗？',
      okText: '重启生效',
      danger: false,
      onOk: doEvolveRestart
    });
  }

  async function doEvolveRestart() {
    if (state.evolve.busy.restart) return;
    state.evolve.busy.restart = true;
    stopEvolvePolling();
    showEvolveRestarting();
    try {
      await API.evolveRestart();
    } catch (err) {
      /* 服务可能在响应前就退出，继续按重启处理 */
    }
    state.evolve.busy.restart = false;
    if (IS_MOCK) {
      dom.evolveRestartingText.textContent = '（mock 模式）已模拟重启；真实环境会重启服务并刷新窗口。';
      dom.btnEvolveReload.hidden = false;
      dom.btnEvolveReload.textContent = '重新加载页面';
      return;
    }
    if (IS_NATIVE) {
      pollServerBackAndReload();
    } else {
      dom.evolveRestartingText.textContent = '服务已退出。浏览器模式请重新双击 start.bat 打开 VV；Electron 原生窗口会自动重启刷新。';
      dom.btnEvolveReload.hidden = false;
      dom.btnEvolveReload.textContent = '重新加载页面';
    }
  }

  function showEvolveRestarting() {
    dom.evolveRestarting.hidden = false;
    dom.btnEvolveReload.hidden = true;
    dom.evolveRestartingText.textContent = IS_NATIVE
      ? '服务正在重启，完成后窗口会自动刷新。'
      : '服务正在重启…';
    if (dom.evolveRestarting.scrollIntoView) dom.evolveRestarting.scrollIntoView({ block: 'nearest' });
  }

  async function pollServerBackAndReload() {
    for (var i = 0; i < 40; i++) {
      await sleep(1500);
      try {
        var status = await API.getStatus();
        if (status && status.ready) {
          location.reload();
          return;
        }
      } catch (err) { /* 服务还没起来 */ }
    }
    dom.evolveRestartingText.textContent = '重启超时：请关闭窗口后重新打开 VV-Agent。';
    dom.btnEvolveReload.hidden = false;
    dom.btnEvolveReload.textContent = '重新加载页面';
  }

  function normalizeEvolveHistoryEntry(raw) {
    raw = raw && typeof raw === 'object' ? raw : {};
    var files = raw.files_changed || raw.files || [];
    if (!Array.isArray(files)) files = [];
    var filesCount = Array.isArray(raw.files_changed) || Array.isArray(raw.files)
      ? files.length
      : Number(raw.files_count || raw.file_count || 0) || files.length;
    var status = String(raw.status || raw.state || '').toLowerCase();
    if (status === 'success' || status === 'finished' || status === 'ok') status = 'done';
    var elapsedRaw = raw.elapsed != null ? Number(raw.elapsed) : (raw.duration_ms != null ? Number(raw.duration_ms) / 1000 : 0);
    if (!isFinite(elapsedRaw)) elapsedRaw = 0;
    return {
      jobId: String(raw.job_id || raw.jobId || raw.id || ''),
      backupId: String(raw.backup_id || raw.backupId || (raw.backup && (raw.backup.id || raw.backup.backup_id)) || ''),
      ts: raw.ts || raw.time || raw.created || raw.finished_at || raw.created_at || '',
      requirement: String(raw.requirement || raw.task || raw.request || ''),
      status: status || 'unknown',
      filesCount: filesCount,
      changelog: Array.isArray(raw.changelog) ? raw.changelog.join('\n') : String(raw.changelog || ''),
      error: String(raw.error || ''),
      elapsed: elapsedRaw
    };
  }

  function renderEvolveHistory(list) {
    if (!dom.evolveHistoryList) return;
    dom.evolveHistoryList.innerHTML = '';
    if (!list.length) {
      dom.evolveHistoryList.appendChild(mk('div', 'wb-empty', '还没有进化记录。第一次成功后，这里会留下可回滚的备份。'));
      return;
    }
    var statusMap = {
      done: { label: '成功', cls: 'ok-badge' },
      failed: { label: '失败', cls: 'danger-badge' },
      cancelled: { label: '已取消', cls: 'warn-badge' },
      running: { label: '进行中', cls: 'active-badge' },
      rolled_back: { label: '已回滚', cls: 'warn-badge' },
      unknown: { label: '未知', cls: '' }
    };
    list.forEach(function (entry) {
      var item = mk('div', 'evolve-history-item');
      var head = mk('div', 'evolve-history-head');
      var badge = statusMap[entry.status] || statusMap.unknown;
      head.appendChild(mk('span', 'wb-badge ' + badge.cls, badge.label));
      head.appendChild(mk('span', 'evolve-history-time', entry.ts ? fmtDateTime(entry.ts) : ''));
      if (entry.jobId) head.appendChild(mk('span', 'evolve-history-job', entry.jobId));
      item.appendChild(head);
      item.appendChild(mk('div', 'evolve-history-req', entry.requirement || '（没有需求描述）'));
      var meta = mk('div', 'evolve-history-meta');
      meta.appendChild(mk('span', null, entry.filesCount + ' 个文件'));
      if (entry.elapsed) meta.appendChild(mk('span', null, '耗时 ' + fmtElapsed(entry.elapsed)));
      item.appendChild(meta);
      if (entry.changelog) {
        item.appendChild(mk('div', 'evolve-history-log', entry.changelog.split('\n')[0].slice(0, 80)));
      }
      if (entry.error) {
        item.appendChild(mk('div', 'evolve-history-error', entry.error));
      }
      var actions = mk('div', 'evolve-history-actions');
      if (entry.backupId) {
        var rollback = mk('button', 'mini-btn evolve-rollback-btn', '回滚');
        rollback.type = 'button';
        rollback.title = '用这次进化前的备份恢复文件';
        rollback.addEventListener('click', function () {
          askEvolveRollback(entry);
        });
        actions.appendChild(rollback);
      } else {
        actions.appendChild(mk('span', 'wb-tip', '没有备份'));
      }
      item.appendChild(actions);
      dom.evolveHistoryList.appendChild(item);
    });
  }

  async function loadEvolveHistory(silent) {
    setWbError(dom.evolveHistoryError, '');
    try {
      var data = await API.evolveHistory();
      var raw = (data && (data.history || data.items || data.jobs || data.entries)) || [];
      var list = [];
      (Array.isArray(raw) ? raw : []).forEach(function (item) {
        list.push(normalizeEvolveHistoryEntry(item));
      });
      state.evolve.history = list;
      state.evolve.historyLoaded = true;
      renderEvolveHistory(list);
      return list;
    } catch (err) {
      if (!silent) {
        setWbError(dom.evolveHistoryError, wbErrorText('读取进化历史失败', err));
        toast('读取进化历史失败：' + humanError(err), 'error', 3600);
      }
      throw err;
    }
  }

  function showEvolveHistory() {
    dom.evolveHistoryCard.hidden = false;
    loadEvolveHistory(false).then(function () {
      if (dom.evolveHistoryCard.scrollIntoView) {
        dom.evolveHistoryCard.scrollIntoView({ block: 'nearest' });
      }
    }).catch(function () { /* toast 已提示 */ });
  }

  function askEvolveRollback(entry) {
    openConfirm({
      title: '回滚这次进化？',
      text: '会用备份恢复改动前的文件（job ' + (entry.jobId || '—') + '）。当前版本会被覆盖，确定吗？',
      okText: '回滚',
      danger: true,
      onOk: async function () {
        try {
          await API.evolveRollback(entry.backupId);
          toast('已回滚到备份版本；重启后生效', 'ok', 3800);
          await loadEvolveHistory(true);
        } catch (err) {
          toast('回滚失败：' + humanError(err), 'error', 4200);
        }
      }
    });
  }

  /* ================= 33. v3.5：侧边栏 / 权限 / 文件 / 数据 ================= */

  var PERM_MODES = [
    { key: 'view', label: '仅可查看', short: '查看', desc: '只能浏览和问答，不改任何文件', hint: '只读：浏览与问答' },
    { key: 'workspace', label: '工作区内修改', short: '工作区', desc: '只能改 agent-workspace / outbox', hint: '只改 agent-workspace / outbox' },
    { key: 'full', label: '完全权限', short: '完全', desc: '整台电脑可写，谨慎开启', hint: '整台电脑可写，谨慎开启' }
  ];

  var FILE_ROOTS = {
    desktop: { path: '', label: '桌面' },
    downloads: { path: 'downloads', label: '下载' },
    documents: { path: 'documents', label: '文档' },
    project: { path: 'project', label: '项目根' }
  };

  function permModeInfo(key) {
    for (var i = 0; i < PERM_MODES.length; i++) {
      if (PERM_MODES[i].key === key) return PERM_MODES[i];
    }
    return PERM_MODES[1];
  }

  function normalizePermMode(raw) {
    var key = String(raw || '').toLowerCase();
    if (key === 'view' || key === 'read' || key === 'readonly' || key === 'read_only') return 'view';
    if (key === 'full' || key === 'all' || key === 'admin' || key === 'write_all') return 'full';
    return 'workspace';
  }

  /* ---------- v3.5 mock ---------- */

  var mockPermMode = 'workspace';
  var MOCK_DESKTOP = 'C:\\Users\\vv\\Desktop';
  var MOCK_DOWNLOADS = 'C:\\Users\\vv\\Downloads';
  var MOCK_DOCUMENTS = 'C:\\Users\\vv\\Documents';

  function mockFsEntry(name, isDir, parent, extra) {
    extra = extra || {};
    var dir = String(parent || '').replace(/[\\\/]+$/, '');
    return {
      name: name,
      path: dir ? dir + '\\' + name : name,
      is_dir: !!isDir,
      size: isDir ? 0 : (extra.size || 2048),
      mtime: extra.mtime || '2026-12-10 20:12',
      ext: isDir ? '' : docExt(name)
    };
  }

  var mockFileDB = {};
  mockFileDB[''] = [
    mockFsEntry('四级真题', true, MOCK_DESKTOP),
    mockFsEntry('qPCR实验', true, MOCK_DESKTOP),
    mockFsEntry('实验记录.md', false, MOCK_DESKTOP, { size: 4820 }),
    mockFsEntry('月报-12月.docx', false, MOCK_DESKTOP, { size: 184320 }),
    mockFsEntry('整理清单.txt', false, MOCK_DESKTOP, { size: 2634 }),
    mockFsEntry('数据汇总.xlsx', false, MOCK_DESKTOP, { size: 41984 }),
    mockFsEntry('桌面截图.png', false, MOCK_DESKTOP, { size: 486400 })
  ];
  mockFileDB['downloads'] = [
    mockFsEntry('文献综述.pdf', false, MOCK_DOWNLOADS, { size: 2483000 }),
    mockFsEntry('实验数据', true, MOCK_DOWNLOADS),
    mockFsEntry('安装包.zip', false, MOCK_DOWNLOADS, { size: 12582912 }),
    mockFsEntry('模板-深色.pptx', false, MOCK_DOWNLOADS, { size: 962560 })
  ];
  mockFileDB['documents'] = [
    mockFsEntry('周报', true, MOCK_DOCUMENTS),
    mockFsEntry('合同', true, MOCK_DOCUMENTS),
    mockFsEntry('读书笔记.md', false, MOCK_DOCUMENTS, { size: 6210 })
  ];
  mockFileDB['project'] = [
    mockFsEntry('app', true, 'D:\\vvbuild\\VV-Agent'),
    mockFsEntry('outbox', true, 'D:\\vvbuild\\VV-Agent'),
    mockFsEntry('README.md', false, 'D:\\vvbuild\\VV-Agent', { size: 8240 }),
    mockFsEntry('package.json', false, 'D:\\vvbuild\\VV-Agent', { size: 1180 })
  ];
  mockFileDB[MOCK_DESKTOP + '\\四级真题'] = [
    mockFsEntry('2024年6月真题.pdf', false, MOCK_DESKTOP + '\\四级真题', { size: 1835000 }),
    mockFsEntry('2024年12月真题.pdf', false, MOCK_DESKTOP + '\\四级真题', { size: 1740800 }),
    mockFsEntry('2023年6月真题.pdf', false, MOCK_DESKTOP + '\\四级真题', { size: 1699840 }),
    mockFsEntry('答案', true, MOCK_DESKTOP + '\\四级真题')
  ];
  mockFileDB[MOCK_DESKTOP + '\\qPCR实验'] = [
    mockFsEntry('结果.xlsx', false, MOCK_DESKTOP + '\\qPCR实验', { size: 53248 }),
    mockFsEntry('原始数据.pcrd', false, MOCK_DESKTOP + '\\qPCR实验', { size: 312000 }),
    mockFsEntry('扩增曲线.png', false, MOCK_DESKTOP + '\\qPCR实验', { size: 402800 }),
    mockFsEntry('实验说明.txt', false, MOCK_DESKTOP + '\\qPCR实验', { size: 1860 })
  ];

  async function mockGetPermissions() {
    await sleep(200);
    return { ok: true, file_mode: mockPermMode, modes: mockClone(PERM_MODES) };
  }

  async function mockSetPermissions(mode) {
    await sleep(300);
    mockPermMode = normalizePermMode(mode);
    return { ok: true, file_mode: mockPermMode, modes: mockClone(PERM_MODES) };
  }

  async function mockListFiles(path, depth, taskId) {
    await sleep(320);
    mockFileAccess(path, taskId);
    var key = String(path || '');
    var entries = mockFileDB[key] ? mockClone(mockFileDB[key]) : [];
    return {
      ok: true,
      path: key === '' ? MOCK_DESKTOP : key,
      entries: entries,
      truncated: false
    };
  }

  async function mockReadFile(path, taskId) {
    await sleep(300);
    mockFileAccess(path, taskId);
    var ext = docExt(path);
    var name = baseName(path);
    if (DOC_IMAGE_EXTS.indexOf(ext) >= 0) {
      return { ok: true, kind: 'image', path: path, chars: 0, preview: '' };
    }
    if (ext === 'xlsx' || ext === 'xlsm') {
      return {
        ok: true, kind: 'xlsx', path: path, chars: 0,
        preview: {
          columns: ['基因', 'Ct 均值', '标准差', '备注'],
          rows: [
            ['GAPDH', '18.42', '0.09', '内参'],
            ['ACTB', '18.71', '0.08', '内参'],
            ['IL-6', '26.11', '0.14', '处理组'],
            ['TNF-α', '27.85', '0.12', '处理组']
          ]
        }
      };
    }
    if (ext === 'pcrd') {
      return {
        ok: true, kind: 'pcrd', path: path, chars: 0, encrypted: true,
        preview: 'Pcrd 是仪器加密格式，无法直接读取原始数据。请在 QuantStudio / 仪器软件里导出 Excel 或 CSV 后再分析。'
      };
    }
    if (ext === 'pdf') {
      return {
        ok: true, kind: 'pdf', path: path, chars: 8200,
        preview: '（mock PDF 前 20 页文本摘要）\n\n一、听力理解  Section A / B / C\n二、阅读理解  选词填空 / 长篇阅读 / 仔细阅读\n三、写作\n四、翻译',
        text: '（mock PDF 前 20 页文本摘要）'
      };
    }
    if (ext === 'md') {
      return {
        ok: true, kind: 'text', path: path, chars: 4820,
        preview: '# 实验记录\n\n- 2026-12-08：qPCR 预实验，模板稀释 1:10。\n- 2026-12-09：正式实验，96 孔板，3 个重复。\n- 2026-12-10：数据导出到 结果.xlsx，Ct 均值已算好。',
        text: ''
      };
    }
    return {
      ok: true, kind: 'text', path: path, chars: name.length * 120,
      preview: '（mock 文本预览）\n' + name + '\n\n这是一段用于界面对齐的占位文本，真实文件内容由 /api/files/read 返回。',
      text: ''
    };
  }

  function mockSeedDataResults() {
    return [
      {
        id: 'da-mock-1',
        filePath: MOCK_DESKTOP + '\\qPCR实验\\结果.xlsx',
        title: '结果.xlsx',
        ts: new Date(Date.now() - 12 * 60 * 1000).toISOString(),
        summary: 'qPCR 结果分析：共 96 行 × 8 列。\nCt 均值 24.3；重复孔标准差 < 0.15。\nGAPDH / ACTB 内参稳定；IL-6、TNF-α 在处理组显著上调。',
        table: {
          columns: ['基因', 'Ct 均值', '标准差', '变化倍数'],
          rows: [
            ['GAPDH', '18.42', '0.09', '1.00'],
            ['ACTB', '18.71', '0.08', '1.04'],
            ['IL-6', '26.11', '0.14', '4.62'],
            ['TNF-α', '27.85', '0.12', '3.18']
          ]
        },
        images: [
          'D:\\vvbuild\\VV-Agent\\outbox\\charts\\qPCR-Ct-柱状图.png',
          'D:\\vvbuild\\VV-Agent\\outbox\\charts\\qPCR-标准曲线.png'
        ]
      },
      {
        id: 'da-mock-2',
        filePath: 'D:\\vvbuild\\VV-Agent\\outbox\\data\\整理清单汇总.xlsx',
        title: '整理清单汇总.xlsx',
        ts: new Date(Date.now() - 46 * 60 * 1000).toISOString(),
        summary: '整理清单汇总：共 42 行 × 5 列；按日期排序，重复项 0，缺失备注 3 条。',
        table: {
          columns: ['日期', '事项', '状态'],
          rows: [
            ['2026-12-08', '整理桌面文件', '完成'],
            ['2026-12-09', '归档四级真题', '完成'],
            ['2026-12-10', 'qPCR 数据导出', '进行中']
          ]
        },
        images: []
      }
    ];
  }

  /* ---------- v3.5 API ---------- */

  API.getPermissions = async function () {
    if (IS_MOCK) return mockGetPermissions();
    return ensureOk(await requestJson('/api/permissions', { cache: 'no-store' }));
  };

  API.setPermissions = async function (mode) {
    if (IS_MOCK) return mockSetPermissions(mode);
    return ensureOk(await jsonPost('/api/permissions', { file_mode: mode }));
  };

  API.listFiles = async function (path, depth, taskId) {
    if (IS_MOCK) return mockListFiles(path, depth, taskId);
    var payload = { path: path || '', depth: depth || 1, limit: 800 };
    if (taskId) payload.task_id = taskId;
    return ensureOk(await jsonPost('/api/files/list', payload));
  };

  API.readFile = async function (path, taskId) {
    if (IS_MOCK) return mockReadFile(path, taskId);
    var payload = { path: path };
    if (taskId) payload.task_id = taskId;
    return ensureOk(await jsonPost('/api/files/read', payload));
  };

  API.getRawFileBlob = async function (path, taskId) {
    if (IS_MOCK) {
      mockFileAccess(path, taskId);
      var blob = mockFileBlob(path);
      if (!blob) throw new Error('文件不存在');
      return blob;
    }
    var query = '/api/files/raw?path=' + encodeURIComponent(path);
    if (taskId) query += '&task_id=' + encodeURIComponent(taskId);
    var res = await apiFetch(query, { cache: 'no-store' });
    if (!res.ok) throw new Error('读取文件失败（' + res.status + '）');
    return res.blob();
  };

  /* ---------- 侧边栏 ---------- */

  function initSidebar() {
    var collapsed = false;
    try {
      collapsed = localStorage.getItem('vv-sidebar-collapsed') === '1';
    } catch (e) { /* ignore */ }
    state.nav.sidebarCollapsed = collapsed;
    if (dom.app) dom.app.classList.toggle('is-sidebar-collapsed', collapsed);
    state.nav.initialized = true;
    renderSidebar();
  }

  function renderSidebar() {
    var collapsed = !!state.nav.sidebarCollapsed;
    if (dom.btnSidebarToggle) {
      dom.btnSidebarToggle.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
      dom.btnSidebarToggle.title = collapsed ? '展开侧栏' : '收起侧栏';
    }
  }

  function toggleSidebar() {
    state.nav.sidebarCollapsed = !state.nav.sidebarCollapsed;
    if (dom.app) dom.app.classList.toggle('is-sidebar-collapsed', state.nav.sidebarCollapsed);
    try {
      localStorage.setItem('vv-sidebar-collapsed', state.nav.sidebarCollapsed ? '1' : '0');
    } catch (e) { /* ignore */ }
    renderSidebar();
  }

  /* ---------- 权限 ---------- */

  function renderPermissions() {
    var info = permModeInfo(state.perm.mode);
    if (dom.permDot) dom.permDot.setAttribute('data-mode', state.perm.mode);
    if (dom.permCurrent) dom.permCurrent.textContent = info.label;
    if (dom.btnPerm) dom.btnPerm.title = '当前权限：' + info.label + '（' + info.desc + '）';
    Array.prototype.forEach.call(document.querySelectorAll('.perm-item'), function (item) {
      item.setAttribute('aria-checked', item.getAttribute('data-mode') === state.perm.mode ? 'true' : 'false');
    });
    if (dom.sidebarHint) dom.sidebarHint.textContent = info.hint;
  }

  async function loadPermissions(silent) {
    try {
      var data = await API.getPermissions();
      var raw = data && (data.file_mode || data.mode || (data.permissions && data.permissions.file_mode));
      state.perm.mode = normalizePermMode(raw);
      if (data && data.modes) state.perm.modes = data.modes;
      renderPermissions();
    } catch (err) {
      renderPermissions();
      if (!silent) toast('读取权限失败：' + humanError(err), 'warn', 3400);
    }
  }

  function openPermMenu() {
    if (!dom.permMenu) return;
    dom.permMenu.hidden = false;
    dom.btnPerm.setAttribute('aria-expanded', 'true');
    state.perm.menuOpen = true;
  }

  function closePermMenu() {
    if (!dom.permMenu) return;
    dom.permMenu.hidden = true;
    dom.btnPerm.setAttribute('aria-expanded', 'false');
    state.perm.menuOpen = false;
  }

  function togglePermMenu() {
    if (state.perm.menuOpen) closePermMenu();
    else openPermMenu();
  }

  async function choosePermission(mode) {
    var target = normalizePermMode(mode);
    closePermMenu();
    if (target === state.perm.mode) return;
    if (state.perm.busy) return;
    state.perm.busy = true;
    var previous = state.perm.mode;
    state.perm.mode = target;
    renderPermissions();
    try {
      await API.setPermissions(target);
      toast('权限已切换：' + permModeInfo(target).label, 'ok', 2800);
    } catch (err) {
      state.perm.mode = previous;
      renderPermissions();
      toast('切换权限失败：' + humanError(err), 'error', 4200);
    } finally {
      state.perm.busy = false;
    }
  }

  /* ---------- 页面切换 ---------- */

  function switchPage(page) {
    var pages = { chat: dom.pageChat, files: dom.pageFiles, data: dom.pageData };
    if (!pages[page]) page = 'chat';
    state.nav.page = page;
    Object.keys(pages).forEach(function (key) {
      var el = pages[key];
      if (!el) return;
      var active = key === page;
      el.classList.toggle('is-active', active);
      el.hidden = !active;
    });
    Array.prototype.forEach.call(document.querySelectorAll('.side-nav-item[data-page]'), function (btn) {
      btn.classList.toggle('is-active', btn.getAttribute('data-page') === page);
    });
    if (page === 'files') {
      if (!state.files.entries.length) {
        refreshFilesForTask().catch(function () { /* 已提示 */ });
      } else {
        renderFilesRoots();
      }
    }
    if (page === 'data') renderDataPage();
    if (page === 'chat') setTimeout(function () { scrollToBottom(true); }, 30);
  }

  function sendChatText(text) {
    switchPage('chat');
    if (!state.ready) {
      toast('VV 还在苏醒，稍等一下', 'warn', 2200);
      return;
    }
    dom.input.value = text;
    autoGrow();
    sendMessage();
  }

  /* ---------- 文件 ---------- */

  function fmtSize(bytes) {
    var n = Number(bytes) || 0;
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    if (n < 1024 * 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + ' MB';
    return (n / 1024 / 1024 / 1024).toFixed(2) + ' GB';
  }

  function fileIconText(entry) {
    if (entry.is_dir) return 'DIR';
    return (entry.ext || docExt(entry.name) || 'FILE').toUpperCase().slice(0, 4);
  }

  function isDataEntry(entry) {
    var ext = String(entry.ext || docExt(entry.name)).toLowerCase();
    return ext === 'xlsx' || ext === 'xlsm' || ext === 'pcrd';
  }

  function isExamFolder(entry) {
    return !!entry.is_dir && /四级|真题|exam/i.test(entry.name);
  }

  function normalizeFsEntry(raw) {
    raw = raw && typeof raw === 'object' ? raw : {};
    var name = String(raw.name || baseName(raw.path) || '');
    var isDir = !!(raw.is_dir || raw.isDir || raw.dir);
    var path = String(raw.path || raw.full_path || '');
    var ext = String(raw.ext || (isDir ? '' : docExt(name))).toLowerCase();
    var size = Number(raw.size || raw.bytes);
    if (!isFinite(size) || size < 0) size = 0;
    return {
      name: name,
      path: path,
      is_dir: isDir,
      size: size,
      mtime: String(raw.mtime || raw.modified || raw.time || ''),
      ext: ext
    };
  }

  function normalizeFileRead(raw) {
    raw = raw && typeof raw === 'object' ? raw : {};
    var kind = String(raw.kind || raw.type || 'text').toLowerCase();
    if (['image', 'xlsx', 'pcrd', 'pdf'].indexOf(kind) < 0) kind = 'text';
    return {
      kind: kind,
      path: String(raw.path || ''),
      chars: Number(raw.chars || raw.char_count || 0) || 0,
      preview: raw.preview != null ? raw.preview : (raw.text || ''),
      text: typeof raw.text === 'string' ? raw.text : '',
      encrypted: raw.encrypted === true || /encrypt|加密/i.test(String(raw.preview || '')),
      truncated: !!raw.truncated
    };
  }

  function renderFilesStatus(text) {
    if (!dom.filesStatus) return;
    dom.filesStatus.hidden = !text;
    dom.filesStatus.textContent = text || '';
  }

  async function loadFiles(path, opts) {
    opts = opts || {};
    state.files.loading = true;
    var taskId = currentTaskId();
    hideFilesPermHint();
    renderFilesStatus('正在读取目录…');
    dom.filesList.innerHTML = '';
    dom.filesList.appendChild(mk('div', 'files-empty', '正在读取…'));
    try {
      var data = await API.listFiles(path, opts.depth || 1, taskId);
      var raw = (data && (data.entries || data.items || data.files)) || [];
      var entries = [];
      (Array.isArray(raw) ? raw : []).forEach(function (item) {
        var entry = normalizeFsEntry(item);
        if (entry.name || entry.path) entries.push(entry);
      });
      entries.sort(function (a, b) {
        if (a.is_dir !== b.is_dir) return a.is_dir ? -1 : 1;
        return a.name.localeCompare(b.name, 'zh');
      });
      state.files.entries = entries;
      state.files.error = '';
      state.files.truncated = !!(data && data.truncated);
      state.files.path = String((data && (data.path || data.dir)) || path || '');
      if (opts.rootKey) state.files.rootKey = opts.rootKey;
      dom.filesPath.value = state.files.path || '';
      var roots = taskFileRoots();
      var currentRoot = null;
      roots.forEach(function (root) {
        if (root.key === state.files.rootKey) currentRoot = root;
      });
      var rootLabel = currentRoot ? currentRoot.label : (currentTask() ? '任务文件' : '工作区');
      dom.filesSub.textContent = rootLabel + (state.files.truncated ? ' · 已截断' : '');
      dom.filesCount.textContent = entries.length + ' 项';
      renderFilesList();
      renderFilesStatus(state.files.truncated ? '目录太大，只显示前 800 项' : '');
      return entries;
    } catch (err) {
      state.files.error = humanError(err);
      dom.filesList.innerHTML = '';
      dom.filesList.appendChild(mk('div', 'files-empty', '读取失败：' + state.files.error));
      renderFilesStatus('');
      var msg = state.files.error || '';
      if (/权限|授权|403|仅云端|工作区/.test(msg)) {
        showFilesPermHint(msg);
      }
      return [];
    } finally {
      state.files.loading = false;
    }
  }

  function renderFilesList() {
    dom.filesList.innerHTML = '';
    if (!state.files.entries.length) {
      dom.filesList.appendChild(mk('div', 'files-empty', state.files.error ? '读取失败：' + state.files.error : '这个目录是空的'));
      return;
    }
    state.files.entries.forEach(function (entry) {
      var row = mk('div', 'files-row' + (entry.is_dir ? ' is-dir' : ''));
      row.appendChild(mk('span', 'files-row-ico', fileIconText(entry)));
      var main = mk('div', 'files-row-main');
      main.appendChild(mk('div', 'files-row-name', entry.name));
      var meta = mk('div', 'files-row-meta');
      meta.appendChild(mk('span', null, entry.is_dir ? '文件夹' : fmtSize(entry.size)));
      if (entry.mtime) meta.appendChild(mk('span', null, entry.mtime));
      if (!entry.is_dir && entry.ext) meta.appendChild(mk('span', null, entry.ext.toUpperCase()));
      main.appendChild(meta);
      row.appendChild(main);

      var actions = mk('div', 'files-row-actions');
      if (entry.is_dir && isExamFolder(entry)) {
        var examBtn = mk('button', 'files-act', '随机抽2套真题');
        examBtn.type = 'button';
        examBtn.addEventListener('click', function (e) {
          e.stopPropagation();
          randomExamFromFolder(entry);
        });
        actions.appendChild(examBtn);
      }
      if (!entry.is_dir && isDataEntry(entry)) {
        var dataBtn = mk('button', 'files-act', '分析数据');
        dataBtn.type = 'button';
        dataBtn.addEventListener('click', function (e) {
          e.stopPropagation();
          analyzeDataFile(entry);
        });
        actions.appendChild(dataBtn);
      }
      if (actions.childNodes.length) row.appendChild(actions);

      row.addEventListener('click', function () {
        if (entry.is_dir) {
          loadFiles(entry.path, {}).catch(function () { /* 已提示 */ });
        } else {
          openFilePreview(entry);
        }
      });
      dom.filesList.appendChild(row);
    });
  }

  function renderFilePreviewBody(children) {
    dom.filesPreviewBody.innerHTML = '';
    children.forEach(function (child) { dom.filesPreviewBody.appendChild(child); });
  }

  function openPreviewPanel() {
    state.files.previewCollapsed = false;
    dom.filesPreview.classList.remove('is-collapsed');
    dom.btnFilesPreviewToggle.textContent = '收起预览';
  }

  function collapsePreviewPanel() {
    state.files.previewCollapsed = true;
    dom.filesPreview.classList.add('is-collapsed');
    dom.btnFilesPreviewToggle.textContent = '预览面板';
  }

  function togglePreviewPanel() {
    if (state.files.previewCollapsed) openPreviewPanel();
    else collapsePreviewPanel();
  }

  async function openFilePreview(entry) {
    state.files.current = entry;
    state.files.preview = null;
    openPreviewPanel();
    dom.filesPreviewTitle.textContent = entry.name;
    renderFilePreviewBody([mk('div', 'files-prev-loading', '正在读取文件…')]);
    try {
      var data = await API.readFile(entry.path, currentTaskId());
      var info = normalizeFileRead(data);
      state.files.preview = info;
      renderFilePreview(entry, info);
    } catch (err) {
      renderFilePreviewBody([mk('div', 'files-prev-loading', '读取失败：' + humanError(err))]);
    }
  }

  function buildFilesTable(spec) {
    spec = normalizeTableSpec(spec);
    if (!spec) return null;
    var wrap = mk('div', 'files-table-wrap');
    var table = mk('table', 'files-table');
    var thead = mk('thead');
    var htr = mk('tr');
    spec.columns.forEach(function (col) {
      var th = mk('th', null, String(col == null ? '' : col));
      htr.appendChild(th);
    });
    thead.appendChild(htr);
    table.appendChild(thead);
    var tbody = mk('tbody');
    spec.rows.slice(0, 200).forEach(function (row) {
      var tr = mk('tr');
      spec.columns.forEach(function (col, idx) {
        var value = Array.isArray(row) ? row[idx] : (row && row[col]);
        tr.appendChild(mk('td', null, value == null ? '' : String(value)));
      });
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
    return wrap;
  }

  function normalizeTableSpec(raw) {
    if (!raw) return null;
    if (Array.isArray(raw)) {
      if (!raw.length) return null;
      if (Array.isArray(raw[0])) {
        return { columns: raw[0].map(String), rows: raw.slice(1) };
      }
      var keys = Object.keys(raw[0] || {});
      return {
        columns: keys,
        rows: raw.map(function (item) {
          return keys.map(function (key) { return item[key]; });
        })
      };
    }
    if (typeof raw === 'object') {
      var cols = raw.columns || raw.headers || raw.cols;
      var rows = raw.rows || raw.data || raw.items;
      if (Array.isArray(cols) && Array.isArray(rows)) {
        var colKeys = cols.map(function (col) {
          return col && typeof col === 'object' ? (col.key || col.name || col.label) : col;
        });
        return {
          columns: cols.map(function (col) {
            return col && typeof col === 'object' ? (col.label || col.name || col.key) : String(col);
          }),
          rows: rows.map(function (row) {
            if (Array.isArray(row)) return row;
            return colKeys.map(function (key) { return row ? row[key] : ''; });
          })
        };
      }
      if (Array.isArray(rows) && rows.length && typeof rows[0] === 'object') {
        var keys2 = Object.keys(rows[0]);
        return {
          columns: keys2,
          rows: rows.map(function (row) { return keys2.map(function (key) { return row[key]; }); })
        };
      }
      if (Array.isArray(raw.preview) && raw.preview.length && Array.isArray(raw.preview[0])) {
        return { columns: raw.preview[0].map(String), rows: raw.preview.slice(1) };
      }
    }
    return null;
  }

  function renderFilePreview(entry, info) {
    var body = [];
    var nameLine = mk('div', 'files-prev-name', entry.path || entry.name);
    body.push(nameLine);
    var tableSpec = null;
    if (info.kind === 'xlsx') {
      tableSpec = normalizeTableSpec(info.preview);
    }
    if (tableSpec) {
      var tableEl = buildFilesTable(tableSpec);
      if (tableEl) body.push(tableEl);
      body.push(mk('div', 'files-prev-note', '表格预览为前 200 行；完整分析可在聊天里发「分析这个数据文件」。'));
    } else if (info.kind === 'image') {
      var img = mk('img', 'files-prev-image');
      img.alt = entry.name;
      body.push(img);
      var status = mk('div', 'files-prev-loading', '正在加载图片…');
      body.push(status);
      API.getRawFileBlob(entry.path, currentTaskId()).then(function (blob) {
        var url = trackGenObjectUrl(URL.createObjectURL(blob));
        img.src = url;
        img.addEventListener('load', function () { status.hidden = true; });
        img.addEventListener('error', function () { status.textContent = '图片加载失败（格式不支持）'; });
        img.addEventListener('click', function () { if (img.src) openImageLightbox(img.src, entry.name); });
      }).catch(function (err) {
        status.textContent = '图片加载失败：' + humanError(err);
      });
    } else if (info.kind === 'pcrd') {
      var enc = mk('div', 'files-enc');
      enc.appendChild(mk('span', 'files-enc-title', '🔒 加密的 pcrd 文件'));
      enc.appendChild(mk('div', null, String(info.preview || 'Pcrd 是仪器加密格式，无法直接读取。')));
      enc.appendChild(mk('div', 'files-prev-note', '建议：在仪器软件里导出 Excel / CSV，再用「分析数据」分析同名表格。'));
      body.push(enc);
      var dataBtn = mk('button', 'files-prev-filelink', '分析同目录的数据文件');
      dataBtn.type = 'button';
      dataBtn.addEventListener('click', function () {
        analyzeDataFile(entry);
      });
      body.push(dataBtn);
    } else {
      var text = String(info.text || info.preview || '（没有可预览的文本）');
      if (text.length > 20000) text = text.slice(0, 20000) + '\n\n…（已截断）';
      body.push(mk('pre', 'files-prev-pre', text));
      if (info.chars) body.push(mk('div', 'files-prev-note', '共约 ' + fmtChars(info.chars) + ' 字' + (info.truncated ? ' · 预览已截断' : '')));
    }
    renderFilePreviewBody(body);
  }

  function randomExamFromFolder(entry) {
    var msg = '在文件夹 ' + entry.path + ' 里随机抽 2 套四级真题，答案和考题分开，输出到 outbox/exam';
    sendChatText(msg);
    toast('已发到聊天：随机抽 2 套真题', 'info', 2400);
  }

  function analyzeDataFile(entry) {
    var msg = '分析这个数据文件：' + entry.path;
    sendChatText(msg);
    toast('已发到聊天：分析这个数据文件', 'info', 2400);
  }

  /* ---------- 数据面板 ---------- */

  function normalizeDataResult(raw) {
    raw = raw && typeof raw === 'object' ? raw : {};
    return {
      id: String(raw.id || ('da-' + Date.now() + '-' + Math.random().toString(36).slice(2, 5))),
      filePath: String(raw.filePath || raw.path || ''),
      title: String(raw.title || baseName(raw.filePath || raw.path || '数据结果')),
      ts: raw.ts || new Date().toISOString(),
      summary: String(raw.summary || ''),
      table: raw.table || null,
      images: Array.isArray(raw.images) ? raw.images.slice(0, 12) : []
    };
  }

  function addDataResult(result) {
    var item = normalizeDataResult(result);
    state.data.results = [item].concat(state.data.results).slice(0, 20);
    state.data.selectedId = item.id;
    renderDataPage();
  }

  function recordDataAnalysisFromChat(userText, replyText) {
    var m = /^分析这个数据文件[：:]\s*(.+)$/.exec(String(userText || '').trim());
    if (!m) return;
    var path = m[1].trim();
    var found = extractGenResults(replyText);
    addDataResult({
      filePath: path,
      title: baseName(path),
      summary: stripGenMarkers(replyText).trim(),
      images: found.images,
      table: null
    });
  }

  function renderDataPage() {
    if (!dom.dataResults) return;
    dom.dataResults.innerHTML = '';
    dom.dataFileList.innerHTML = '';
    if (!state.data.results.length) {
      dom.dataEmpty.hidden = false;
      return;
    }
    dom.dataEmpty.hidden = true;
    state.data.results.forEach(function (result) {
      var btn = mk('button', 'data-file' + (result.id === state.data.selectedId ? ' is-active' : ''));
      btn.type = 'button';
      btn.appendChild(mk('span', null, result.title));
      btn.appendChild(mk('span', 'data-file-meta', result.images.length ? result.images.length + ' 张图' : '无图表'));
      btn.addEventListener('click', function () {
        state.data.selectedId = result.id;
        renderDataPage();
        if (dom.dataResults.firstChild && dom.dataResults.firstChild.scrollIntoView) {
          dom.dataResults.firstChild.scrollIntoView({ block: 'nearest' });
        }
      });
      dom.dataFileList.appendChild(btn);
    });
    var selected = null;
    state.data.results.forEach(function (result) {
      if (result.id === state.data.selectedId) selected = result;
    });
    var list = selected ? [selected] : state.data.results;
    list.forEach(function (result) {
      dom.dataResults.appendChild(buildDataCard(result));
    });
  }

  function buildDataCard(result) {
    var card = mk('div', 'data-card');
    var head = mk('div', 'data-card-head');
    head.appendChild(mk('div', 'data-card-title', result.title));
    head.appendChild(mk('div', 'data-card-time', fmtDateTime(result.ts)));
    card.appendChild(head);
    var summary = String(result.summary || '（没有摘要）');
    if (summary.length > 2200) summary = summary.slice(0, 2200) + '\n…（已截断）';
    card.appendChild(mk('div', 'data-card-summary', summary));
    if (result.table) {
      var tableEl = buildFilesTable(result.table);
      if (tableEl) card.appendChild(tableEl);
    }
    if (result.images && result.images.length) {
      var grid = mk('div', 'data-chart-grid');
      result.images.forEach(function (path) {
        var cell = mk('div', 'data-chart');
        var img = mk('img');
        img.alt = baseName(path);
        cell.appendChild(img);
        cell.appendChild(mk('div', 'data-chart-name', baseName(path)));
        grid.appendChild(cell);
        loadFileObjectUrl(path).then(function (url) {
          if (!url) return;
          img.src = url;
          img.addEventListener('click', function () {
            if (img.src) openImageLightbox(img.src, baseName(path));
          });
        }).catch(function () { /* 静默 */ });
      });
      card.appendChild(grid);
    }
    return card;
  }

  /* ================= 34. v3.6：任务树 / 每任务权限 / 思考过程 / RAW ================= */

  var MOCK_VV_BASE = 'D:\\vvbuild\\VV-Agent';

  var TASK_PERM_MODES = [
    { key: 'full', label: '完全权限', short: '完全', desc: '整台电脑可读写（谨慎开启）', color: '#fbbf24' },
    { key: 'workspace', label: '工作区', short: '工作区', desc: '只能访问 outbox / memory / agent-workspace', color: '#34d399' },
    { key: 'cloud', label: '仅云端', short: '仅云端', desc: '不访问本机文件，只聊天与生成', color: '#67e8f9' }
  ];

  var THINKING_TEXTS = ['正在理解需求…', '正在读取本机数据…', '正在生成回答…'];

  var mockTasksTree = {
    folders: [
      { id: 'f-work', name: '工作', parent_id: '', order: 0 },
      { id: 'f-lit', name: '文献', parent_id: 'f-work', order: 0 },
      { id: 'f-life', name: '生活', parent_id: '', order: 1 }
    ],
    tasks: [
      {
        id: 't-dsh', session: 's-mock-demo', name: 'v3.6 任务系统', folder_id: 'f-work', order: 0,
        permission: { mode: 'workspace', allowed_roots: [] }, created: '2026-12-10T20:12:00', updated: '2026-12-10T22:40:00'
      },
      {
        id: 't-ppt', session: 's-task-ppt', name: 'PPT 模板模仿', folder_id: 'f-lit', order: 0,
        permission: { mode: 'full', allowed_roots: [] },
        created: '2026-12-09T18:20:00', updated: '2026-12-10T21:05:00'
      },
      {
        id: 't-qpcr', session: 's-task-qpcr', name: 'qPCR 数据分析', folder_id: 'f-lit', order: 1,
        permission: { mode: 'cloud', allowed_roots: [] }, created: '2026-12-09T10:00:00', updated: '2026-12-10T19:30:00'
      },
      {
        id: 't-organize', session: 's-task-organize', name: '整理桌面', folder_id: '', order: 0,
        permission: { mode: 'workspace', allowed_roots: [] }, created: '2026-12-08T09:00:00', updated: '2026-12-09T16:00:00'
      }
    ]
  };

  var mockTaskSeq = 30;
  var mockSlowThinking = false;
  var taskModalHandler = null;

  /* 任务文件树：任务内默认只列工作区，桌面等目录仅授权后可列 */
  (function seedMockTaskFiles() {
    if (typeof mockFileDB === 'undefined' || !mockFileDB) return;
    mockFileDB[MOCK_DESKTOP] = mockClone(mockFileDB[''] || []);
    mockFileDB['outbox'] = [
      mockFsEntry('ppt', true, MOCK_VV_BASE + '\\outbox'),
      mockFsEntry('image', true, MOCK_VV_BASE + '\\outbox'),
      mockFsEntry('charts', true, MOCK_VV_BASE + '\\outbox'),
      mockFsEntry('整理清单-20261210.txt', false, MOCK_VV_BASE + '\\outbox', { size: 4210 }),
      mockFsEntry('周报-摘要.md', false, MOCK_VV_BASE + '\\outbox', { size: 3180 })
    ];
    mockFileDB['memory'] = [
      mockFsEntry('tasks.json', false, MOCK_VV_BASE + '\\memory', { size: 1860 }),
      mockFsEntry('session_docs.json', false, MOCK_VV_BASE + '\\memory', { size: 620 }),
      mockFsEntry('evolution.jsonl', false, MOCK_VV_BASE + '\\memory', { size: 12400 })
    ];
    mockFileDB['agent-workspace'] = [
      mockFsEntry('notes', true, MOCK_VV_BASE + '\\agent-workspace'),
      mockFsEntry('草稿-任务系统.md', false, MOCK_VV_BASE + '\\agent-workspace', { size: 2480 })
    ];
  })();

  function normalizeTaskPermMode(raw) {
    var mode = String(raw || '').toLowerCase();
    if (mode === 'full' || mode === 'admin' || mode === 'all' || mode === 'write_all') return 'full';
    if (mode === 'cloud' || mode === 'cloud_only' || mode === 'remote' || mode === 'none') return 'cloud';
    return 'workspace';
  }

  function normalizeTaskPerm(raw) {
    raw = raw && typeof raw === 'object' ? raw : {};
    var roots = raw.allowed_roots || raw.roots || raw.allowed || [];
    if (!Array.isArray(roots)) roots = [];
    roots = roots.map(function (root) { return String(root || '').trim(); }).filter(Boolean);
    return { mode: normalizeTaskPermMode(raw.mode || raw.file_mode || raw.permission), allowed_roots: roots };
  }

  function normalizeTask(raw, folderId) {
    raw = raw && typeof raw === 'object' ? raw : {};
    var id = String(raw.id || raw.task_id || raw.taskId || '');
    return {
      id: id,
      session: String(raw.session || raw.session_id || raw.sessionId || ''),
      name: String(raw.name || raw.title || '未命名任务'),
      folder_id: String(raw.folder_id != null ? raw.folder_id : (folderId || '')),
      order: Number(raw.order) || 0,
      permission: normalizeTaskPerm(raw.permission || raw.perm || {}),
      created: raw.created || raw.created_at || '',
      updated: raw.updated || raw.updated_at || ''
    };
  }

  function normalizeTaskFolder(raw) {
    raw = raw && typeof raw === 'object' ? raw : {};
    return {
      id: String(raw.id || raw.folder_id || ''),
      name: String(raw.name || '未命名文件夹'),
      parent_id: String(raw.parent_id != null ? raw.parent_id : ''),
      order: Number(raw.order) || 0
    };
  }

  function normalizeTaskTree(data) {
    data = data && typeof data === 'object' ? data : {};
    var folders = [];
    (Array.isArray(data.folders) ? data.folders : []).forEach(function (item) {
      var folder = normalizeTaskFolder(item);
      if (folder.id) folders.push(folder);
    });
    var tasks = [];
    (Array.isArray(data.tasks) ? data.tasks : []).forEach(function (item) {
      var task = normalizeTask(item);
      if (task.id) tasks.push(task);
    });
    return { folders: folders, tasks: tasks };
  }

  /* ---------- mock 任务 API ---------- */

  function mockTaskById(id) {
    for (var i = 0; i < mockTasksTree.tasks.length; i++) {
      if (mockTasksTree.tasks[i].id === id) return mockTasksTree.tasks[i];
    }
    return null;
  }

  function mockFolderById(id) {
    for (var i = 0; i < mockTasksTree.folders.length; i++) {
      if (mockTasksTree.folders[i].id === id) return mockTasksTree.folders[i];
    }
    return null;
  }

  function mockAccessError(message) {
    var err = new Error(message);
    err.status = 403;
    return err;
  }


  function mockFileAccess(path, taskId) {
    var task = taskId ? mockTaskById(taskId) : null;
    var mode = task ? task.permission.mode : 'workspace';
    var p = String(path || '').replace(/\//g, '\\');
    var lower = p.toLowerCase();
    var base = MOCK_VV_BASE.toLowerCase();
    var inWorkspace = !p;
    ['outbox', 'memory', 'agent-workspace'].forEach(function (seg) {
      if (lower === seg || lower.indexOf(seg + '\\') === 0 || lower === base + '\\' + seg || lower.indexOf(base + '\\' + seg + '\\') === 0) inWorkspace = true;
    });
    if (mode === 'cloud') throw mockAccessError('当前任务权限为「仅云端」，不能访问本机文件；需要读写文件请把任务权限切到「工作区」或「完全权限」。');
    if (inWorkspace) return task;
    if (mode === 'full') return task;
    throw mockAccessError('当前任务是「工作区」权限，只能访问 outbox / memory / agent-workspace；要读桌面请切到「完全权限」。');
  }

  async function mockGetTaskTree() {
    await sleep(220);
    return { ok: true, folders: mockClone(mockTasksTree.folders), tasks: mockClone(mockTasksTree.tasks) };
  }

  async function mockCreateTask(payload) {
    await sleep(300);
    payload = payload || {};
    mockTaskSeq += 1;
    var id = 't-mock-' + mockTaskSeq;
    var task = {
      id: id,
      session: 's-' + id + '-' + Date.now().toString(36),
      name: String(payload.name || ('新任务 ' + mockTaskSeq)),
      folder_id: String(payload.folder_id || ''),
      order: mockTasksTree.tasks.length,
      permission: normalizeTaskPerm(payload.permission || { mode: 'workspace' }),
      created: new Date().toISOString(),
      updated: new Date().toISOString()
    };
    mockTasksTree.tasks.push(task);
    return { ok: true, task: mockClone(task) };
  }

  async function mockUpdateTask(id, patch) {
    await sleep(260);
    var task = mockTaskById(id);
    if (!task) throw mockAccessError('任务不存在：' + id);
    patch = patch || {};
    if (patch.name != null) task.name = String(patch.name);
    if (patch.folder_id != null) task.folder_id = String(patch.folder_id);
    if (patch.permission) task.permission = normalizeTaskPerm(patch.permission);
    task.updated = new Date().toISOString();
    return { ok: true, task: mockClone(task) };
  }

  async function mockDeleteTask(id) {
    await sleep(240);
    mockTasksTree.tasks = mockTasksTree.tasks.filter(function (task) { return task.id !== id; });
    return { ok: true };
  }

  async function mockCreateTaskFolder(payload) {
    await sleep(260);
    payload = payload || {};
    mockTaskSeq += 1;
    var folder = {
      id: 'f-mock-' + mockTaskSeq,
      name: String(payload.name || '新建文件夹'),
      parent_id: String(payload.parent_id || ''),
      order: mockTasksTree.folders.length
    };
    mockTasksTree.folders.push(folder);
    return { ok: true, folder: mockClone(folder) };
  }

  async function mockUpdateTaskFolder(id, patch) {
    await sleep(220);
    var folder = mockFolderById(id);
    if (!folder) throw mockAccessError('文件夹不存在：' + id);
    patch = patch || {};
    if (patch.name != null) folder.name = String(patch.name);
    if (patch.parent_id != null) folder.parent_id = String(patch.parent_id);
    return { ok: true, folder: mockClone(folder) };
  }

  async function mockDeleteTaskFolder(id) {
    await sleep(220);
    var hasChild = mockTasksTree.folders.some(function (folder) { return folder.parent_id === id; });
    var hasTask = mockTasksTree.tasks.some(function (task) { return task.folder_id === id; });
    if (hasChild || hasTask) throw mockAccessError('文件夹里还有子文件夹或任务，先移走或删除它们');
    mockTasksTree.folders = mockTasksTree.folders.filter(function (folder) { return folder.id !== id; });
    return { ok: true };
  }


  API.getTaskTree = async function () {
    if (IS_MOCK) return mockGetTaskTree();
    return ensureOk(await requestJson('/api/tasks/tree', { cache: 'no-store' }));
  };

  API.createTask = async function (payload) {
    if (IS_MOCK) return mockCreateTask(payload);
    return ensureOk(await jsonPost('/api/tasks', payload || {}));
  };

  API.updateTask = async function (id, patch) {
    if (IS_MOCK) return mockUpdateTask(id, patch);
    return ensureOk(await requestJson('/api/tasks/' + encodeURIComponent(id), {
      method: 'PATCH',
      body: JSON.stringify(patch || {})
    }));
  };

  API.deleteTask = async function (id) {
    if (IS_MOCK) return mockDeleteTask(id);
    return ensureOk(await requestJson('/api/tasks/' + encodeURIComponent(id), { method: 'DELETE' }));
  };

  API.createTaskFolder = async function (payload) {
    if (IS_MOCK) return mockCreateTaskFolder(payload);
    return ensureOk(await jsonPost('/api/tasks/folders', payload || {}));
  };

  API.updateTaskFolder = async function (id, patch) {
    if (IS_MOCK) return mockUpdateTaskFolder(id, patch);
    return ensureOk(await requestJson('/api/tasks/folders/' + encodeURIComponent(id), {
      method: 'PATCH',
      body: JSON.stringify(patch || {})
    }));
  };

  API.deleteTaskFolder = async function (id) {
    if (IS_MOCK) return mockDeleteTaskFolder(id);
    return ensureOk(await requestJson('/api/tasks/folders/' + encodeURIComponent(id), { method: 'DELETE' }));
  };


  /* ---------- 任务树 ---------- */

  function currentTask() {
    var id = state.tasks.currentId;
    if (!id) return null;
    for (var i = 0; i < state.tasks.tasks.length; i++) {
      if (state.tasks.tasks[i].id === id) return state.tasks.tasks[i];
    }
    return null;
  }

  function currentTaskId() {
    var task = currentTask();
    return task ? task.id : '';
  }

  function taskPermInfo(mode) {
    for (var i = 0; i < TASK_PERM_MODES.length; i++) {
      if (TASK_PERM_MODES[i].key === mode) return TASK_PERM_MODES[i];
    }
    return TASK_PERM_MODES[1];
  }

  function folderPathName(folderId) {
    var names = [];
    var guard = 0;
    var current = folderId;
    while (current && guard < 8) {
      var folder = null;
      state.tasks.folders.forEach(function (item) { if (item.id === current) folder = item; });
      if (!folder) break;
      names.unshift(folder.name);
      current = folder.parent_id;
      guard += 1;
    }
    return names.join(' / ');
  }

  async function loadTaskTree(silent) {
    try {
      var data = await API.getTaskTree();
      var tree = normalizeTaskTree(data);
      state.tasks.folders = tree.folders;
      state.tasks.tasks = tree.tasks;
      renderTaskTree();
      renderTaskBar();
      return tree;
    } catch (err) {
      renderTaskTreeError(err);
      if (!silent) toast('读取任务树失败：' + humanError(err), 'error', 3800);
      return null;
    }
  }

  function renderTaskTreeError(err) {
    if (!dom.taskTree) return;
    dom.taskTree.innerHTML = '';
    dom.taskTree.appendChild(mk('div', 'task-tree-empty', '任务树读取失败：' + humanError(err)));
  }

  function taskChildrenOf(folderId) {
    return state.tasks.tasks.filter(function (task) { return (task.folder_id || '') === (folderId || ''); });
  }

  function folderChildrenOf(folderId) {
    return state.tasks.folders.filter(function (folder) { return (folder.parent_id || '') === (folderId || ''); });
  }

  function renderTaskTree() {
    if (!dom.taskTree) return;
    dom.taskTree.innerHTML = '';
    if (!state.tasks.folders.length && !state.tasks.tasks.length) {
      dom.taskTree.appendChild(mk('div', 'task-tree-empty', '还没有任务。点「新任务」开始，或先建个文件夹。'));
      return;
    }
    var rootFolders = folderChildrenOf('');
    rootFolders.sort(function (a, b) { return (a.order || 0) - (b.order || 0); });
    rootFolders.forEach(function (folder) {
      dom.taskTree.appendChild(buildFolderNode(folder, 0));
    });
    var unfiled = taskChildrenOf('');
    unfiled.sort(function (a, b) { return (a.order || 0) - (b.order || 0); });
    if (unfiled.length) {
      var group = mk('div', 'task-group');
      group.appendChild(mk('div', 'task-group-title', '未分类'));
      unfiled.forEach(function (task) { group.appendChild(buildTaskRow(task, 0)); });
      dom.taskTree.appendChild(group);
    }
    if (!dom.taskTree.childNodes.length) {
      dom.taskTree.appendChild(mk('div', 'task-tree-empty', '还没有任务。点「新任务」开始。'));
    }
  }

  function buildFolderNode(folder, depth) {
    var wrap = mk('div', 'task-folder');
    wrap.style.setProperty('--task-depth', String(depth));
    var row = mk('div', 'task-folder-row');
    row.setAttribute('data-folder-id', folder.id);
    row.setAttribute('title', '点击展开/收起：' + folder.name);
    var collapsed = !!state.tasks.collapsed[folder.id];
    row.appendChild(mk('span', 'task-folder-caret', collapsed ? '▸' : '▾'));
    row.appendChild(mk('span', 'task-folder-ico', '📁'));
    row.appendChild(mk('span', 'task-folder-name', folder.name));
    var count = folderChildrenOf(folder.id).length + taskChildrenOf(folder.id).length;
    row.appendChild(mk('span', 'task-folder-count', count ? String(count) : ''));
    var actions = mk('span', 'task-row-actions');
    [
      { act: 'new-subfolder', label: '+', title: '新建子文件夹' },
      { act: 'rename-folder', label: '✎', title: '重命名文件夹' },
      { act: 'delete-folder', label: '✕', title: '删除文件夹' }
    ].forEach(function (item) {
      var btn = mk('button', 'task-act-btn', item.label);
      btn.type = 'button';
      btn.title = item.title;
      btn.setAttribute('data-act', item.act);
      btn.setAttribute('data-folder-id', folder.id);
      actions.appendChild(btn);
    });
    row.appendChild(actions);
    wrap.appendChild(row);
    if (!collapsed) {
      var children = mk('div', 'task-folder-children');
      var subFolders = folderChildrenOf(folder.id).sort(function (a, b) { return (a.order || 0) - (b.order || 0); });
      subFolders.forEach(function (sub) {
        children.appendChild(buildFolderNode(sub, depth + 1));
      });
      var tasks = taskChildrenOf(folder.id).sort(function (a, b) { return (a.order || 0) - (b.order || 0); });
      tasks.forEach(function (task) {
        children.appendChild(buildTaskRow(task, depth + 1));
      });
      if (!children.childNodes.length) children.appendChild(mk('div', 'task-folder-empty', '空文件夹'));
      wrap.appendChild(children);
    }
    return wrap;
  }

  function buildTaskRow(task, depth) {
    var row = mk('div', 'task-row' + (task.id === state.tasks.currentId ? ' is-active' : ''));
    row.style.setProperty('--task-depth', String(depth));
    row.setAttribute('data-task-id', task.id);
    row.setAttribute('title', task.name + ' · 权限：' + taskPermInfo(task.permission.mode).label);
    row.appendChild(mk('span', 'task-row-ico', '▣'));
    row.appendChild(mk('span', 'task-row-name', task.name));
    var perm = mk('span', 'task-row-perm', taskPermInfo(task.permission.mode).short);
    perm.setAttribute('data-mode', task.permission.mode);
    row.appendChild(perm);
    var actions = mk('span', 'task-row-actions');
    [
      { act: 'rename-task', label: '✎', title: '重命名任务' },
      { act: 'move-task', label: '⇄', title: '移动到文件夹' },
      { act: 'delete-task', label: '✕', title: '删除任务' }
    ].forEach(function (item) {
      var btn = mk('button', 'task-act-btn', item.label);
      btn.type = 'button';
      btn.title = item.title;
      btn.setAttribute('data-act', item.act);
      btn.setAttribute('data-task-id', task.id);
      actions.appendChild(btn);
    });
    row.appendChild(actions);
    return row;
  }

  function toggleTaskFolder(folderId) {
    if (!folderId) return;
    state.tasks.collapsed[folderId] = !state.tasks.collapsed[folderId];
    renderTaskTree();
  }

  async function selectTaskById(taskId, opts) {
    opts = opts || {};
    var task = null;
    state.tasks.tasks.forEach(function (item) { if (item.id === taskId) task = item; });
    if (!task) return;
    if (!opts.force && state.tasks.currentId === task.id) {
      if (state.nav.page !== 'chat') switchPage('chat');
      return;
    }
    state.tasks.currentId = task.id;
    try { localStorage.setItem('vv-current-task', task.id); } catch (e) { /* ignore */ }
    renderTaskTree();
    renderTaskBar();
    hideThinking();
    state.session = task.session || state.session || null;
    state.messages = [];
    state.doc.current = null;
    hideDocChip();
    renderWelcome();
    if (state.nav.page !== 'chat' && !opts.keepPage) switchPage('chat');
    if (task.session) {
      try {
        var data = await API.getHistory(task.session);
        var list = data && Array.isArray(data.messages) ? data.messages : [];
        state.messages = list.filter(function (msg) {
          return msg && (msg.role === 'user' || msg.role === 'assistant') && typeof msg.content === 'string';
        }).map(function (msg) {
          return { role: msg.role, content: msg.content, ts: msg.ts || null };
        });
        if (state.messages.length) renderMessages();
        else renderWelcome();
      } catch (err) {
        renderWelcome();
      }
      await restoreSessionDoc(task.session, true).catch(function () { /* 静默 */ });
    }
    if (state.nav.page === 'files') {
      refreshFilesForTask().catch(function () { /* 已提示 */ });
    }
  }

  /* ---------- 任务条 / 权限 ---------- */

  function renderTaskBar() {
    if (!dom.taskBar) return;
    var task = currentTask();
    var perm = task ? task.permission : { mode: 'workspace', allowed_roots: [] };
    var info = taskPermInfo(perm.mode);
    if (dom.taskBarName) dom.taskBarName.textContent = task ? task.name : '默认会话（未加入任务）';
    if (dom.btnTaskPerm) {
      dom.btnTaskPerm.hidden = !task;
      dom.btnTaskPerm.disabled = !task;
      dom.btnTaskPerm.title = task ? ('本任务权限：' + info.label + '（点击切换）') : '先新建/选择一个任务，才能设置权限';
    }
    if (dom.taskPermDot) dom.taskPermDot.setAttribute('data-mode', perm.mode);
    if (dom.taskPermLabel) dom.taskPermLabel.textContent = info.short;
    Array.prototype.forEach.call(document.querySelectorAll('#taskPermMenu .task-perm-item'), function (item) {
      item.setAttribute('aria-checked', item.getAttribute('data-mode') === perm.mode ? 'true' : 'false');
    });
  }

  function openTaskPermMenu() {
    if (!dom.taskPermMenu || !dom.btnTaskPerm) return;
    if (dom.taskPermMenu.parentNode !== document.body) document.body.appendChild(dom.taskPermMenu);
    dom.taskPermMenu.hidden = false;
    dom.btnTaskPerm.setAttribute('aria-expanded', 'true');
    positionTaskPermMenu();
  }

  function positionTaskPermMenu() {
    var menu = dom.taskPermMenu;
    var pill = dom.btnTaskPerm;
    if (!menu || !pill || menu.hidden) return;
    var rect = pill.getBoundingClientRect();
    var width = menu.offsetWidth || 260;
    var height = menu.offsetHeight || 190;
    var margin = 8;
    var left = Math.min(Math.max(rect.left, margin), Math.max(margin, window.innerWidth - width - margin));
    var top = rect.top - height - margin;
    if (top < margin) {
      top = Math.min(rect.bottom + margin, Math.max(margin, window.innerHeight - height - margin));
    }
    menu.style.position = 'fixed';
    menu.style.left = left + 'px';
    menu.style.top = top + 'px';
    menu.style.right = 'auto';
    menu.style.bottom = 'auto';
    menu.style.zIndex = '1200';
  }

  function closeTaskPermMenu() {
    if (!dom.taskPermMenu) return;
    dom.taskPermMenu.hidden = true;
    dom.btnTaskPerm.setAttribute('aria-expanded', 'false');
  }

  function toggleTaskPermMenu() {
    if (!dom.taskPermMenu) return;
    if (dom.taskPermMenu.hidden) openTaskPermMenu();
    else closeTaskPermMenu();
  }

  async function setTaskPermission(mode) {
    var task = currentTask();
    closeTaskPermMenu();
    if (!task) {
      toast('先选择一个任务，再设置权限', 'warn', 2600);
      return;
    }
    var target = normalizeTaskPermMode(mode);
    if (target === task.permission.mode) return;
    if (state.tasks.busy.perm) return;
    state.tasks.busy.perm = true;
    var previous = {
      mode: task.permission.mode,
      allowed_roots: (task.permission.allowed_roots || []).slice()
    };
    // 先乐观更新本地状态与 UI，保证点击后立即生效
    task.permission = { mode: target, allowed_roots: previous.allowed_roots };
    renderTaskTree();
    renderTaskBar();
    if (state.nav.page === 'files') renderFilesRoots();
    try {
      var res = await API.updateTask(task.id, { permission: { mode: target } });
      var updated = res && (res.task || res);
      if (updated && updated.permission) {
        task.permission = normalizeTaskPerm(updated.permission);
      } else {
        // 后端没回 task 时，重新拉一次任务树，确保本地与后端一致
        var tree = await loadTaskTree(true);
        var fresh = null;
        if (tree) {
          state.tasks.tasks.forEach(function (item) {
            if (item.id === task.id) fresh = item;
          });
        }
        if (fresh) task.permission = fresh.permission;
      }
      renderTaskTree();
      renderTaskBar();
      toast('任务权限已切换：' + taskPermInfo(task.permission.mode).label, 'ok', 2800);
      state.files.entries = [];
      state.files.current = null;
      state.files.preview = null;
      if (state.nav.page === 'files') refreshFilesForTask().catch(function () { /* 已提示 */ });
      if (state.nav.page === 'data') renderDataPage();
    } catch (err) {
      task.permission = previous;
      renderTaskTree();
      renderTaskBar();
      if (state.nav.page === 'files') renderFilesRoots();
      toast('切换任务权限失败，已恢复原权限：' + humanError(err), 'error', 4200);
    } finally {
      state.tasks.busy.perm = false;
    }
  }


  /* ---------- 任务 / 文件夹操作 ---------- */

  async function createTask(folderId) {
    try {
      var res = await API.createTask({ name: '新任务', folder_id: folderId || '', permission: { mode: 'workspace' } });
      var task = res && res.task ? normalizeTask(res.task) : (res && res.id ? normalizeTask(res) : null);
      await loadTaskTree(true);
      if (task && task.id) {
        await selectTaskById(task.id, { force: true });
        toast('已新建任务：' + task.name, 'ok', 2400);
      } else {
        await loadTaskTree(false);
      }
    } catch (err) {
      toast('新建任务失败：' + humanError(err), 'error', 4200);
    }
  }

  function openNewFolder(parentId) {
    openTaskModal({
      title: parentId ? '新建子文件夹' : '新建文件夹',
      sub: parentId ? ('父文件夹：' + folderPathName(parentId)) : '文件夹可以放任务；支持多层子文件夹。',
      placeholder: '文件夹名称',
      okText: '创建',
      onOk: async function (value) {
        if (!value) {
          toast('文件夹名称不能为空', 'warn', 2200);
          return false;
        }
        try {
          await API.createTaskFolder({ name: value, parent_id: parentId || '' });
          await loadTaskTree(true);
          if (parentId) state.tasks.collapsed[parentId] = false;
          renderTaskTree();
          toast('文件夹已创建：' + value, 'ok', 2400);
        } catch (err) {
          toast('新建文件夹失败：' + humanError(err), 'error', 4200);
          return false;
        }
      }
    });
  }

  function renameTask(task) {
    openTaskModal({
      title: '重命名任务',
      sub: '只改显示名称，聊天记录不受影响。',
      value: task.name,
      okText: '保存',
      onOk: async function (value) {
        if (!value) {
          toast('名称不能为空', 'warn', 2200);
          return false;
        }
        try {
          await API.updateTask(task.id, { name: value });
          await loadTaskTree(true);
          toast('任务已重命名', 'ok', 2200);
        } catch (err) {
          toast('重命名失败：' + humanError(err), 'error', 4200);
          return false;
        }
      }
    });
  }

  function moveTask(task) {
    var options = [{ value: '', label: '未分类（任务树根）' }];
    state.tasks.folders.forEach(function (folder) {
      options.push({ value: folder.id, label: folderPathName(folder.id) || folder.name });
    });
    openTaskModal({
      title: '移动任务',
      sub: '把「' + task.name + '」放进一个文件夹',
      select: options,
      selectValue: task.folder_id || '',
      okText: '移动',
      onOk: async function (value) {
        try {
          await API.updateTask(task.id, { folder_id: value || null });
          await loadTaskTree(true);
          toast('任务已移动', 'ok', 2200);
        } catch (err) {
          toast('移动失败：' + humanError(err), 'error', 4200);
          return false;
        }
      }
    });
  }

  function deleteTask(task) {
    openConfirm({
      title: '删除任务？',
      text: '会删除任务记录与任务权限；聊天记录本身不会删除。确定删除「' + task.name + '」吗？',
      okText: '删除',
      danger: true,
      onOk: async function () {
        try {
          await API.deleteTask(task.id);
          if (state.tasks.currentId === task.id) {
            state.tasks.currentId = null;
            try { localStorage.removeItem('vv-current-task'); } catch (e) { /* ignore */ }
            renderWelcome();
            renderTaskBar();
          }
          await loadTaskTree(true);
          toast('任务已删除', 'ok', 2200);
        } catch (err) {
          toast('删除任务失败：' + humanError(err), 'error', 4200);
        }
      }
    });
  }

  function renameFolder(folder) {
    openTaskModal({
      title: '重命名文件夹',
      value: folder.name,
      okText: '保存',
      onOk: async function (value) {
        if (!value) return false;
        try {
          await API.updateTaskFolder(folder.id, { name: value });
          await loadTaskTree(true);
          toast('文件夹已重命名', 'ok', 2200);
        } catch (err) {
          toast('重命名失败：' + humanError(err), 'error', 4200);
          return false;
        }
      }
    });
  }

  function deleteFolder(folder) {
    openConfirm({
      title: '删除文件夹？',
      text: '文件夹里如果还有子文件夹或任务，需要先移走。确定删除「' + folder.name + '」吗？',
      okText: '删除',
      danger: true,
      onOk: async function () {
        try {
          await API.deleteTaskFolder(folder.id);
          await loadTaskTree(true);
          toast('文件夹已删除', 'ok', 2200);
        } catch (err) {
          toast('删除失败：' + humanError(err), 'error', 4400);
        }
      }
    });
  }

  function openTaskModal(opts) {
    if (!dom.taskModal) return;
    opts = opts || {};
    dom.taskModalTitle.textContent = opts.title || '任务';
    dom.taskModalSub.textContent = opts.sub || '';
    dom.taskModalSub.hidden = !opts.sub;
    dom.taskModalInput.hidden = !!opts.select;
    dom.taskModalSelect.hidden = !opts.select;
    dom.taskModalInput.value = opts.value || '';
    dom.taskModalInput.placeholder = opts.placeholder || '名称';
    dom.btnTaskModalOk.textContent = opts.okText || '确定';
    if (opts.select) {
      dom.taskModalSelect.innerHTML = '';
      opts.select.forEach(function (option) {
        var el = document.createElement('option');
        el.value = option.value;
        el.textContent = option.label;
        dom.taskModalSelect.appendChild(el);
      });
      dom.taskModalSelect.value = opts.selectValue || (opts.select[0] ? opts.select[0].value : '');
    }
    taskModalHandler = opts.onOk || null;
    dom.taskModal.hidden = false;
    dom.taskModal.classList.add('show');
    setTimeout(function () {
      if (!opts.select && dom.taskModalInput) dom.taskModalInput.focus();
    }, 30);
  }

  function closeTaskModal() {
    if (!dom.taskModal) return;
    dom.taskModal.classList.remove('show');
    setTimeout(function () {
      if (!dom.taskModal.classList.contains('show')) dom.taskModal.hidden = true;
    }, 160);
    taskModalHandler = null;
  }

  async function submitTaskModal() {
    var handler = taskModalHandler;
    if (!handler) return;
    var value = dom.taskModalSelect.hidden ? dom.taskModalInput.value.trim() : dom.taskModalSelect.value;
    var keep = await handler(value);
    if (keep !== false) closeTaskModal();
  }

  /* ---------- 思考过程（临时，不落历史） ---------- */

  function showThinking() {
    if (!dom.thinkingBar) return;
    var t = state.thinking;
    t.visible = true;
    t.idx = 0;
    if (t.timer) clearInterval(t.timer);
    dom.thinkingBar.hidden = false;
    dom.thinkingBar.classList.remove('is-gone');
    dom.thinkingBar.classList.add('is-on');
    dom.thinkingSub.textContent = THINKING_TEXTS[0];
    dom.thinkingBody.hidden = true;
    dom.btnThinkingToggle.setAttribute('aria-expanded', 'false');
    renderThinkingLines();
    t.timer = setInterval(function () {
      var current = state.thinking;
      if (!current.visible) return;
      current.idx = (current.idx + 1) % THINKING_TEXTS.length;
      dom.thinkingSub.textContent = THINKING_TEXTS[current.idx];
      renderThinkingLines();
    }, 1700);
  }

  function renderThinkingLines() {
    if (!dom.thinkingBody) return;
    Array.prototype.forEach.call(dom.thinkingBody.querySelectorAll('.thinking-line'), function (line) {
      var idx = Number(line.getAttribute('data-idx'));
      line.classList.toggle('is-on', idx === state.thinking.idx);
    });
  }

  function toggleThinking() {
    if (!dom.thinkingBar || dom.thinkingBar.hidden) return;
    var open = dom.thinkingBody.hidden;
    dom.thinkingBody.hidden = !open;
    dom.btnThinkingToggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    dom.thinkingBar.classList.toggle('is-open', open);
  }

  function hideThinking() {
    var t = state.thinking;
    if (t.timer) {
      clearInterval(t.timer);
      t.timer = null;
    }
    if (!t.visible) return;
    t.visible = false;
    if (!dom.thinkingBar) return;
    dom.thinkingBar.classList.remove('is-on');
    dom.thinkingBar.classList.add('is-gone');
    setTimeout(function () {
      if (state.thinking.visible) return;
      dom.thinkingBar.hidden = true;
      dom.thinkingBar.classList.remove('is-gone', 'is-open');
      dom.thinkingBody.hidden = true;
      dom.btnThinkingToggle.setAttribute('aria-expanded', 'false');
    }, 280);
  }

  /* ---------- 任务内文件根 ---------- */

  function taskFileRoots() {
    var workspaceRoots = [
      { key: 'outbox', label: '工作区', path: 'outbox', tip: 'outbox：VV 生成的文件' },
      { key: 'memory', label: '记忆', path: 'memory', tip: 'memory：偏好/记忆/任务数据' },
      { key: 'agent-workspace', label: '代理工作区', path: 'agent-workspace', tip: 'agent-workspace：Agent 可写的草稿区' }
    ];
    var task = currentTask();
    var mode = task ? task.permission.mode : 'workspace';
    if (mode === 'cloud') return [];
    if (mode === 'full') {
      return workspaceRoots.concat([
        { key: 'desktop', label: '桌面', path: '', tip: '桌面：完全权限可直接浏览' },
        { key: 'downloads', label: '下载', path: 'downloads', tip: '下载目录' },
        { key: 'documents', label: '文档', path: 'documents', tip: '文档目录' }
      ]);
    }
    return workspaceRoots;
  }

  function renderFilesRoots() {
    if (!dom.filesRoots) return;
    dom.filesRoots.innerHTML = '';
    var roots = taskFileRoots();
    var task = currentTask();
    var mode = task ? task.permission.mode : 'workspace';
    if (task) {
      var taskTag = mk('span', 'files-task-tag');
      taskTag.appendChild(mk('span', 'files-task-dot'));
      taskTag.appendChild(mk('span', null, task.name));
      dom.filesRoots.appendChild(taskTag);
    } else {
      dom.filesRoots.appendChild(mk('span', 'files-task-tag is-empty', '默认会话 · 工作区'));
    }
    roots.forEach(function (root) {
      var chip = mk('button', 'root-chip' + (state.files.rootKey === root.key ? ' is-active' : ''));
      chip.type = 'button';
      chip.textContent = root.label;
      chip.title = root.tip;
      chip.setAttribute('data-root-key', root.key);
      chip.setAttribute('data-root-path', root.path);
      chip.addEventListener('click', function () {
        state.files.rootKey = root.key;
        renderFilesRoots();
        loadFiles(root.path, { rootKey: root.key }).catch(function () { /* 已提示 */ });
      });
      dom.filesRoots.appendChild(chip);
    });
    if (dom.filesTip) {
      dom.filesTip.textContent = mode === 'full'
        ? '完全权限：可浏览任意路径，快捷入口：桌面 / 下载 / 文档'
        : (mode === 'cloud' ? '仅云端：不能访问本机文件' : '工作区权限：只能访问 outbox / memory / agent-workspace');
    }
  }

  async function refreshFilesForTask() {
    state.files.entries = [];
    state.files.current = null;
    state.files.preview = null;
    hideFilesPermHint();
    renderFilesRoots();
    var roots = taskFileRoots();
    if (!roots.length) {
      dom.filesList.innerHTML = '';
      dom.filesList.appendChild(mk('div', 'files-empty', '当前任务为「仅云端」，不能访问本机文件。'));
      dom.filesCount.textContent = '0 项';
      dom.filesSub.textContent = '仅云端';
      renderFilesStatus('');
      state.files.rootKey = '';
      renderFilesRoots();
      showFilesPermHint('当前任务权限为「仅云端」，不能访问本机文件；点下方按钮把任务切到「工作区」或「完全权限」。');
      return;
    }
    var root = roots[0];
    roots.forEach(function (item) {
      if (item.key === state.files.rootKey) root = item;
    });
    state.files.rootKey = root.key;
    renderFilesRoots();
    await loadFiles(root.path, { rootKey: root.key });
  }

  function hideFilesPermHint() {
    if (dom.filesPermHint) dom.filesPermHint.hidden = true;
  }

  function showFilesPermHint(message) {
    if (!dom.filesPermHint) return;
    dom.filesPermHint.hidden = false;
    dom.filesPermHintText.textContent = message;
  }

  function initTaskTree() {
    loadTaskTree(true).then(function () {
      var saved = '';
      try { saved = localStorage.getItem('vv-current-task') || ''; } catch (e) { saved = ''; }
      if (saved) {
        var exists = state.tasks.tasks.some(function (task) { return task.id === saved; });
        if (exists) {
          selectTaskById(saved).catch(function () { /* 静默 */ });
          return;
        }
      }
      renderTaskBar();
    }).catch(function () { /* 已提示 */ });
  }

  /* ================= 35. 启动流程 ================= */


  async function waitForReady() {
    var networkFail = 0;
    for (var i = 0; i < MAX_POLL; i++) {
      try {
        var s = await API.getStatus();
        networkFail = 0;
        if (s && s.ready) {
          state.status = s;
          return true;
        }
        showInline('VV 正在苏醒…（第一次启动要加载模型，请稍候）', 'info');
      } catch (err) {
        networkFail += 1;
        if (networkFail >= 4) {
          setStatus('offline');
          showInline(IS_NATIVE
            ? '没能连上 VV 服务。请关闭窗口后重新打开 VV-Agent（或双击 start.bat）。'
            : '没能连上 VV 服务。请确认已经双击 start.bat，并用它打开的地址访问。', 'error', { retry: true });
          return false;
        }
        showInline('正在等待 VV 服务…', 'warn');
      }
      await sleep(IS_MOCK ? 250 : 1500);
    }
    setStatus('offline');
    showInline(IS_NATIVE
      ? '等待超时了，VV 还没醒。可以关闭窗口后重新打开 VV-Agent。'
      : '等待超时了，VV 还没醒。可以刷新页面重试。', 'error', { retry: true });
    return false;
  }

  async function onReady() {
    state.ready = true;
    setStatus('online');
    hideInline();
    dom.input.disabled = false;
    dom.btnSend.disabled = false;
    dom.input.placeholder = '和 VV 说点什么…（Enter 发送）';

    initSidebar();
    await restoreSession();
    initTaskTree();
    refreshMemory(true).catch(function () { /* 静默 */ });
    refreshSystemStatus(true).catch(function () { /* 静默 */ });
    handleAutoPanel();
  }

  function demoPrefill() {
    if (dom.pptTopic && !dom.pptTopic.value) dom.pptTopic.value = '把 AI 装进 U 盘：VV-Agent 进化工作台';
    if (dom.imgPrompt && !dom.imgPrompt.value) dom.imgPrompt.value = '一张说明离线 AI 把数据留在本机的示意图，四个模块用箭头连起来';
    if (dom.videoTopic && !dom.videoTopic.value) dom.videoTopic.value = '30 秒讲清 VV-Agent 是什么';
  }

  function handleAutoPanel() {
    if (!IS_MOCK) return;
    var tab = AUTO_TAB;
    if (AUTO_PANEL === 'memory') openMemory();
    else if (AUTO_PANEL === 'persona') openPersona();
    else if (AUTO_PANEL === 'reflect') doReflect();
    else if (AUTO_PANEL === 'confirm') askShutdown();
    else if (AUTO_PANEL === 'shutdown') showShutdownOverlay();
    else if (AUTO_PANEL === 'workbench') openWorkbench(tab || 'ppt');
    else if (AUTO_PANEL === 'skills') openWorkbench('skills');
    else if (AUTO_PANEL === 'prefs') openPrefs();
    else if (AUTO_PANEL === 'agent') openAgent();
    else if (AUTO_PANEL === 'search') openSearch();
    else if (AUTO_PANEL === 'audit') openAudit();
    else if (AUTO_PANEL === 'brain') openBrainMenu();
    else if (AUTO_PANEL === 'doc') openDocDrawer();
    else if (AUTO_PANEL === 'evolve') openEvolveDrawer();

    if (AUTO_DEMO === 'chat') {
      setTimeout(function () {
        dom.input.value = '用三句话介绍一下你自己，再给我一个今晚早点睡的理由';
        sendMessage();
      }, 300);
      return;
    }

    if (AUTO_DEMO === 'workbenchppt' || AUTO_DEMO === 'workbenchpptfull') {
      setTimeout(function () {
        switchWorkbenchTab('ppt');
        demoPrefill();
        generatePptOutline();
        if (AUTO_DEMO === 'workbenchpptfull') {
          setTimeout(function () {
            if (state.wb.outline) renderPptx();
          }, 2800);
        }
      }, 300);
    } else if (AUTO_DEMO === 'workbenchimage') {
      setTimeout(function () {
        switchWorkbenchTab('image');
        demoPrefill();
        selectImageKind('diagram');
        generateImage();
      }, 300);
    } else if (AUTO_DEMO === 'video') {
      setTimeout(function () {
        switchWorkbenchTab('video');
        demoPrefill();
        generateVideo();
      }, 300);
    } else if (AUTO_DEMO === 'sediment') {
      setTimeout(function () {
        switchWorkbenchTab('skills');
        sedimentSkill();
      }, 300);
    } else if (AUTO_DEMO === 'plan' || AUTO_DEMO === 'results' || AUTO_DEMO === 'continue') {
      setTimeout(function () {
        openAgent();
        if (!dom.agentTask.value) {
          dom.agentTask.value = '在 agent-workspace 里找上周的周报，读一下并总结成三点，再写进 out/weekly-summary.md';
        }
        planAgentTask().then(function () {
          if (AUTO_DEMO === 'continue') {
            setTimeout(function () {
              continueAgentPlan();
            }, 2800);
            return;
          }
          if (AUTO_DEMO !== 'results') return;
          setTimeout(function () {
            var checks = dom.agentSteps.querySelectorAll('.agent-step-check');
            checks.forEach(function (check) {
              check.checked = true;
            });
            updateAgentExecHint();
            executeAgentPlan();
          }, 400);
        });
      }, 300);
    } else if (AUTO_DEMO === 'search') {
      setTimeout(function () {
        openSearch();
        dom.searchInput.value = '2026';
        runSearch('2026');
      }, 300);
    } else if (AUTO_DEMO === 'searchindex') {
      setTimeout(function () {
        openSearch();
        mockAgent.searchIndexing = true;
        dom.searchInput.value = '2026';
        runSearch('2026');
      }, 300);
    } else if (AUTO_DEMO === 'final') {
      setTimeout(function () {
        openAgent();
        mockAgent.planReturnsFinal = true;
        if (!dom.agentTask.value) dom.agentTask.value = '解释一下 Agent 的「先计划、你批准、再执行」是什么意思';
        planAgentTask();
      }, 300);
    } else if (AUTO_DEMO === 'network') {
      setTimeout(function () {
        mockAgent.network = true;
        mockPlus.prefs.network = { enabled: true };
        refreshSystemStatus(true).catch(function () { /* 静默 */ });
        loadPreferences(true).catch(function () { /* 静默 */ });
      }, 300);
    } else if (AUTO_DEMO === 'cloud') {
      setTimeout(function () {
        var cloud = {
          base_url: 'https' + '://api.example.com',
          api_key: 'sk-mock-demo',
          model: 'gpt-4o-mini'
        };
        mockAgent.cloud = {
          provider: 'local',
          base_url: cloud.base_url,
          model: cloud.model,
          configured: true,
          has_key: true
        };
        mockAgent.provider = 'local';
        mockPlus.prefs.llm = { provider: 'local', cloud: cloud };
        refreshSystemStatus(true).catch(function () { /* 静默 */ });
        if (!dom.prefsDrawer.classList.contains('open')) openPrefs();
        loadCloudSettings(true).catch(function () { /* 静默 */ });
      }, 300);
    } else if (AUTO_DEMO === 'brain') {
      setTimeout(function () {
        openBrainMenu();
      }, 300);
    } else if (AUTO_DEMO === 'braincloud') {
      setTimeout(function () {
        var cloud = {
          base_url: 'https' + '://api.example.com',
          api_key: 'sk-mock-demo',
          model: 'gpt-4o-mini'
        };
        mockAgent.cloud = {
          provider: 'local',
          base_url: cloud.base_url,
          model: cloud.model,
          configured: true,
          has_key: true
        };
        mockAgent.provider = 'local';
        mockPlus.prefs.llm = { provider: 'local', cloud: cloud };
        refreshSystemStatus(true).catch(function () { /* 静默 */ });
        setTimeout(openBrainMenu, 250);
      }, 300);
    } else if (AUTO_DEMO === 'brainswitch') {
      setTimeout(function () {
        var cloud = {
          base_url: 'https' + '://api.example.com',
          api_key: 'sk-mock-demo',
          model: 'gpt-4o-mini'
        };
        mockAgent.cloud = {
          provider: 'local',
          base_url: cloud.base_url,
          model: cloud.model,
          configured: true,
          has_key: true
        };
        mockAgent.provider = 'local';
        mockPlus.prefs.llm = { provider: 'local', cloud: cloud };
        refreshSystemStatus(true).catch(function () { /* 静默 */ });
        setTimeout(function () {
          openBrainMenu();
          setTimeout(function () {
            selectBrainProvider('cloud');
          }, 600);
        }, 900);
      }, 300);
    } else if (AUTO_DEMO === 'brainnet') {
      setTimeout(function () {
        mockAgent.network = true;
        mockPlus.prefs.network = { enabled: true };
        state.messages = [];
        renderWelcome();
        refreshSystemStatus(true).then(function () {
          selectBrainProvider('net');
        }).catch(function () { /* 静默 */ });
      }, 500);
    } else if (AUTO_DEMO === 'networktoggle') {
      setTimeout(function () {
        applyNetworkPreference(true);
      }, 400);
    } else if (AUTO_DEMO === 'upload') {
      setTimeout(function () {
        mockUploadDemo('论文-离线小模型综述.pdf');
        loadDocuments(true).catch(function () { /* 静默 */ });
        toast('已载入 论文-离线小模型综述.pdf（PDF · 模拟解析）', 'ok', 3200);
      }, 400);
    } else if (AUTO_DEMO === 'uploadimage') {
      setTimeout(function () {
        mockUploadDemo('白板拍照-架构草图.png');
        loadDocuments(true).catch(function () { /* 静默 */ });
        toast('图片已 OCR：白板拍照-架构草图.png（模拟 OCR 结果）', 'ok', 3200);
      }, 400);
    } else if (AUTO_DEMO === 'doc') {
      setTimeout(function () {
        openDocDrawer();
        loadDocuments(true).then(function (list) {
          if (list && list.length) setCurrentDoc(list[0], true);
        }).catch(function () { /* 静默 */ });
      }, 400);
    } else if (AUTO_DEMO === 'docchat') {
      setTimeout(function () {
        mockUploadDemo('论文-离线小模型综述.pdf');
        loadDocuments(true).catch(function () { /* 静默 */ });
        setTimeout(function () {
          dom.input.value = '这篇论文的主要结论是什么？用三点说';
          sendMessage();
        }, 700);
      }, 400);
    } else if (AUTO_DEMO === 'uploadclear') {
      setTimeout(function () {
        mockUploadDemo('论文-离线小模型综述.pdf');
        setTimeout(function () {
          clearCurrentDoc(true);
        }, 600);
      }, 400);
    } else if (AUTO_DEMO === 'evolve-running' || AUTO_DEMO === 'evolve-done' || AUTO_DEMO === 'evolve-failed') {
      setTimeout(function () {
        openEvolveDrawer();
        mockEvolve.nextMode = AUTO_DEMO === 'evolve-running'
          ? 'running'
          : (AUTO_DEMO === 'evolve-failed' ? 'failed' : 'done');
        dom.evolveRequirement.value = '新增 GET /api/version 接口，返回版本号，并在设置里显示当前版本';
        startEvolve();
      }, 500);
    } else if (AUTO_DEMO === 'evolve-history') {
      setTimeout(function () {
        openEvolveDrawer();
        showEvolveHistory();
      }, 500);
    } else if (AUTO_DEMO === 'prefs-evolution') {
      setTimeout(function () {
        openPrefs();
        setTimeout(function () {
          var input = dom.prefEvolutionEnabled;
          var card = input && input.closest ? input.closest('.wb-card') : null;
          if (card && card.scrollIntoView) card.scrollIntoView({ block: 'center' });
        }, 1200);
      }, 300);
    } else if (AUTO_DEMO === 'uploadpptx') {
      setTimeout(function () {
        mockUploadDemo('模板-深色科技风.pptx');
        loadDocuments(true).catch(function () { /* 静默 */ });
        toast('已载入 PPT 模板：模板-深色科技风.pptx（做 PPT 时会沿用它的版式）', 'ok', 3600);
      }, 400);
    } else if (AUTO_DEMO === 'image') {
      setTimeout(function () {
        if (!dom.input.value) dom.input.value = '画一张离线 AI 工作台的深色科技风封面图';
        sendMessage();
      }, 900);
    } else if (AUTO_DEMO === 'ppt') {
      setTimeout(function () {
        mockUploadDemo('论文-离线小模型综述.pdf');
        loadDocuments(true).catch(function () { /* 静默 */ });
        setTimeout(function () {
          dom.input.value = '把这份文献做成 PPT';
          sendMessage();
        }, 700);
      }, 500);
    } else if (AUTO_DEMO === 'sessiondoc') {
      setTimeout(function () {
        if (!state.doc.current) {
          restoreSessionDoc(state.session || 's-mock-demo', false).catch(function () { /* 静默 */ });
        }
      }, 800);
    } else if (AUTO_DEMO === 'sidebar') {
      setTimeout(function () {
        switchPage('chat');
      }, 400);
    } else if (AUTO_DEMO === 'files') {
      setTimeout(function () {
        switchPage('files');
        loadFiles('', { root: 'desktop' }).then(function () {
          var target = null;
          state.files.entries.forEach(function (entry) {
            if (!target && /数据汇总|结果\.xlsx/i.test(entry.name)) target = entry;
          });
          if (!target) {
            state.files.entries.forEach(function (entry) {
              if (!target && !entry.is_dir) target = entry;
            });
          }
          if (target) openFilePreview(target);
        }).catch(function () { /* 已提示 */ });
      }, 500);
    } else if (AUTO_DEMO === 'filesimage') {
      setTimeout(function () {
        switchPage('files');
        loadFiles('', { root: 'desktop' }).then(function () {
          var target = null;
          state.files.entries.forEach(function (entry) {
            if (!target && /\.png$/i.test(entry.name)) target = entry;
          });
          if (target) openFilePreview(target);
        }).catch(function () { /* 已提示 */ });
      }, 500);
    } else if (AUTO_DEMO === 'filespcrd') {
      setTimeout(function () {
        switchPage('files');
        loadFiles(MOCK_DESKTOP + '\\qPCR实验', {}).then(function () {
          var target = null;
          state.files.entries.forEach(function (entry) {
            if (!target && /\.pcrd$/i.test(entry.name)) target = entry;
          });
          if (target) openFilePreview(target);
        }).catch(function () { /* 已提示 */ });
      }, 500);
    } else if (AUTO_DEMO === 'perm') {
      setTimeout(function () {
        switchPage('chat');
        openPermMenu();
      }, 600);
    } else if (AUTO_DEMO === 'dataanalysis') {
      setTimeout(function () {
        state.data.results = mockSeedDataResults();
        state.data.selectedId = state.data.results[0].id;
        switchPage('data');
      }, 500);
    } else if (AUTO_DEMO === 'sidebarcollapsed') {
      setTimeout(function () {
        if (!state.nav.sidebarCollapsed) toggleSidebar();
      }, 400);
    } else if (AUTO_DEMO === 'genfile') {
      setTimeout(function () {
        var msg = {
          role: 'assistant',
          content: '整理好了，已经生成清单文件，点下面的卡片下载。\n\n【文件已生成】D:\\vvbuild\\VV-Agent\\outbox\\整理清单-20261210.txt',
          ts: new Date().toISOString()
        };
        state.messages.push(msg);
        appendMessageEl(msg);
        scrollToBottom();
      }, 600);
    } else if (AUTO_DEMO === 'tasktree') {
      setTimeout(function () {
        loadTaskTree(true).then(function () {
          selectTaskById('t-dsh', { force: true }).catch(function () { /* 静默 */ });
        }).catch(function () { /* 已提示 */ });
      }, 500);
    } else if (AUTO_DEMO === 'taskperm') {
      setTimeout(function () {
        loadTaskTree(true).then(function () {
          selectTaskById('t-ppt', { force: true }).then(function () {
            openTaskPermMenu();
          }).catch(function () { /* 静默 */ });
        }).catch(function () { /* 已提示 */ });
      }, 500);
    } else if (AUTO_DEMO === 'thinking') {
      setTimeout(function () {
        loadTaskTree(true).then(function () {
          selectTaskById('t-dsh', { force: true }).then(function () {
            setTimeout(function () {
              mockSlowThinking = true;
              dom.input.value = '帮我把这个任务的下一步拆成清单';
              autoGrow();
              sendMessage();
            }, 500);
          }).catch(function () { /* 静默 */ });
        }).catch(function () { /* 已提示 */ });
      }, 400);
    } else if (AUTO_DEMO === 'rawchip') {
      setTimeout(function () {
        loadTaskTree(true).then(function () {
          selectTaskById('t-dsh', { force: true }).then(function () {
            mockUploadDemo('IMG_2048.CR2');
          }).catch(function () { /* 静默 */ });
        }).catch(function () { /* 已提示 */ });
      }, 400);
    } else if (AUTO_DEMO === 'taskfiles') {
      setTimeout(function () {
        loadTaskTree(true).then(function () {
          selectTaskById('t-dsh', { force: true }).then(function () {
            switchPage('files');
            refreshFilesForTask().catch(function () { /* 已提示 */ });
          }).catch(function () { /* 静默 */ });
        }).catch(function () { /* 已提示 */ });
      }, 500);
    } else if (AUTO_DEMO === 'taskfiles403') {
      setTimeout(function () {
        loadTaskTree(true).then(function () {
          selectTaskById('t-dsh', { force: true }).then(function () {
            switchPage('files');
            loadFiles(MOCK_DESKTOP, { rootKey: 'desktop' }).catch(function () { /* 已提示 */ });
          }).catch(function () { /* 静默 */ });
        }).catch(function () { /* 已提示 */ });
      }, 500);
    } else if (AUTO_DEMO === 'fullperm') {
      setTimeout(function () {
        loadTaskTree(true).then(function () {
          selectTaskById('t-dsh', { force: true }).then(function () {
            // 从工作区切到完全权限（走真实的 PATCH 流程），再直接浏览桌面
            setTaskPermission('full').then(function () {
              switchPage('files');
              setTimeout(function () {
                state.files.rootKey = 'desktop';
                renderFilesRoots();
                loadFiles('', { rootKey: 'desktop' }).then(function () {
                  var target = null;
                  state.files.entries.forEach(function (entry) {
                    if (!target && /实验记录\.md/i.test(entry.name)) target = entry;
                  });
                  if (target) openFilePreview(target);
                }).catch(function () { /* 已提示 */ });
              }, 900);
            }).catch(function () { /* 静默 */ });
          }).catch(function () { /* 静默 */ });
        }).catch(function () { /* 已提示 */ });
      }, 600);
    } else if (AUTO_DEMO === 'welcome') {
      setTimeout(function () {
        state.messages = [];
        renderWelcome();
        switchPage('chat');
      }, 500);
    }
  }

  /* ================= 36. 输入区 ================= */

  function autoGrow() {
    var el = dom.input;
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight, MAX_INPUT_HEIGHT) + 'px';
  }

  function onInputKeydown(e) {
    if (e.key !== 'Enter' || e.shiftKey) return;
    if (state.composing || e.isComposing) return;
    e.preventDefault();
    sendMessage();
  }

  /* ================= 37. 事件绑定 ================= */

  function bindEvents() {
    /* ---- v3.6 任务树 / 任务权限 / 页面 / 文件 / 数据 ---- */
    dom.btnSidebarToggle.addEventListener('click', toggleSidebar);
    dom.btnSidebarFootCollapse.addEventListener('click', toggleSidebar);
    dom.btnNewTask.addEventListener('click', function () {
      createTask('');
    });
    dom.btnNewFolder.addEventListener('click', function () {
      openNewFolder('');
    });
    dom.btnTaskTreeRefresh.addEventListener('click', function () {
      loadTaskTree(false).then(function () {
        toast('任务树已刷新', 'ok', 1600);
      }).catch(function () { /* 已提示 */ });
    });

    dom.taskTree.addEventListener('click', function (e) {
      var actionBtn = e.target.closest ? e.target.closest('[data-act]') : null;
      if (actionBtn) {
        e.stopPropagation();
        var act = actionBtn.getAttribute('data-act');
        var task = null;
        var folder = null;
        var taskId = actionBtn.getAttribute('data-task-id');
        var folderId = actionBtn.getAttribute('data-folder-id');
        state.tasks.tasks.forEach(function (item) { if (item.id === taskId) task = item; });
        state.tasks.folders.forEach(function (item) { if (item.id === folderId) folder = item; });
        if (act === 'new-subfolder' && folder) openNewFolder(folder.id);
        else if (act === 'rename-folder' && folder) renameFolder(folder);
        else if (act === 'delete-folder' && folder) deleteFolder(folder);
        else if (act === 'rename-task' && task) renameTask(task);
        else if (act === 'move-task' && task) moveTask(task);
        else if (act === 'delete-task' && task) deleteTask(task);
        return;
      }
      var folderRow = e.target.closest ? e.target.closest('.task-folder-row') : null;
      if (folderRow) {
        toggleTaskFolder(folderRow.getAttribute('data-folder-id'));
        return;
      }
      var taskRow = e.target.closest ? e.target.closest('.task-row') : null;
      if (taskRow) {
        selectTaskById(taskRow.getAttribute('data-task-id')).catch(function () { /* 静默 */ });
      }
    });

    dom.btnTaskPerm.addEventListener('click', function (e) {
      e.stopPropagation();
      toggleTaskPermMenu();
    });
    Array.prototype.forEach.call(document.querySelectorAll('#taskPermMenu .task-perm-item'), function (item) {
      item.addEventListener('click', function (e) {
        e.stopPropagation();
        setTaskPermission(item.getAttribute('data-mode'));
      });
    });
    document.addEventListener('click', function (e) {
      if (!dom.taskPermMenu.hidden && !dom.taskPermMenu.contains(e.target) && !dom.btnTaskPerm.contains(e.target)) closeTaskPermMenu();
    });
    dom.btnThinkingToggle.addEventListener('click', toggleThinking);
    dom.btnTaskModalCancel.addEventListener('click', closeTaskModal);
    dom.btnTaskModalOk.addEventListener('click', submitTaskModal);
    dom.taskModal.addEventListener('click', function (e) {
      if (e.target === dom.taskModal) closeTaskModal();
    });
    dom.taskModalInput.addEventListener('keydown', function (e) {
      if (e.key !== 'Enter') return;
      e.preventDefault();
      submitTaskModal();
    });

    Array.prototype.forEach.call(document.querySelectorAll('.side-nav-item'), function (btn) {
      btn.addEventListener('click', function () {
        var page = btn.getAttribute('data-page');
        if (page) {
          switchPage(page);
          return;
        }
        var action = btn.getAttribute('data-action');
        if (action === 'evolve') openEvolveDrawer();
        else if (action === 'settings') openPrefs();
      });
    });

    dom.filesRoots.addEventListener('click', function (e) {
      var chip = e.target.closest ? e.target.closest('.root-chip') : null;
      if (!chip) return;
      var path = chip.getAttribute('data-root-path');
      var key = chip.getAttribute('data-root-key');
      state.files.rootKey = key;
      renderFilesRoots();
      loadFiles(path, { rootKey: key }).catch(function () { /* 已提示 */ });
    });
    dom.btnFilesPermFix.addEventListener('click', function () {
      switchPage('chat');
      openTaskPermMenu();
      toast('点任务条上的权限 pill，切到「完全权限」或「工作区」后再浏览', 'info', 3400);
    });

    dom.btnFilesGo.addEventListener('click', function () {
      loadFiles(dom.filesPath.value.trim(), {}).catch(function () { /* 已提示 */ });
    });
    dom.filesPath.addEventListener('keydown', function (e) {
      if (e.key !== 'Enter') return;
      e.preventDefault();
      dom.btnFilesGo.click();
    });
    dom.btnFilesRefresh.addEventListener('click', function () {
      loadFiles(state.files.path, {}).catch(function () { /* 已提示 */ });
    });
    dom.btnFilesPreviewToggle.addEventListener('click', togglePreviewPanel);
    dom.btnFilesPreviewClose.addEventListener('click', collapsePreviewPanel);
    dom.btnDataPick.addEventListener('click', function () {
      switchPage('files');
    });
    dom.btnDataRefresh.addEventListener('click', function () {
      if (!state.data.results.length) {
        toast('看板已经是空的', 'info', 1800);
        return;
      }
      state.data.results = [];
      state.data.selectedId = null;
      renderDataPage();
      toast('已清空数据分析看板', 'ok', 2200);
    });

    dom.btnSend.addEventListener('click', sendMessage);
    dom.btnStop.addEventListener('click', stopGeneration);

    dom.input.addEventListener('input', autoGrow);
    dom.input.addEventListener('keydown', onInputKeydown);
    dom.input.addEventListener('compositionstart', function () {
      state.composing = true;
    });
    dom.input.addEventListener('compositionend', function () {
      state.composing = false;
    });

    dom.messages.addEventListener('click', function (e) {
      var chip = e.target.closest ? e.target.closest('.chip') : null;
      if (chip) {
        dom.input.value = chip.textContent.trim();
        autoGrow();
        dom.input.focus();
      }
    });

    dom.btnMemory.addEventListener('click', openMemory);
    dom.btnMemoryClose.addEventListener('click', closeMemory);
    dom.drawerMask.addEventListener('click', closeMemory);

    dom.btnRefreshMemory.addEventListener('click', function () {
      refreshMemory(false).then(function () {
        toast('记忆已刷新', 'ok', 1600);
      }).catch(function () { /* toast 已提示 */ });
    });
    dom.btnAddFact.addEventListener('click', addFact);
    dom.factInput.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') {
        e.preventDefault();
        addFact();
      }
    });

    dom.btnPersona.addEventListener('click', openPersona);
    dom.btnPersonaClose.addEventListener('click', closePersona);
    dom.btnPersonaSave.addEventListener('click', savePersona);

    dom.btnReflect.addEventListener('click', doReflect);
    dom.btnExport.addEventListener('click', exportChat);
    dom.btnShutdown.addEventListener('click', askShutdown);

    /* ---- 大脑 / 联网（v3.1） ---- */
    dom.btnBrain.addEventListener('click', toggleBrainMenu);
    dom.brainItemLocal.addEventListener('click', function () {
      selectBrainProvider('local');
    });
    dom.brainItemCloud.addEventListener('click', function () {
      selectBrainProvider('cloud');
    });
    dom.brainItemNet.addEventListener('click', function () {
      selectBrainProvider('net');
    });
    dom.btnBrainSettings.addEventListener('click', function () {
      closeBrainMenu();
      openPrefs();
    });
    dom.netBadge.addEventListener('click', toggleNetworkFromTopbar);
    document.addEventListener('click', function (e) {
      if (!dom.brainMenu || dom.brainMenu.hidden) return;
      if (dom.brainWrap && dom.brainWrap.contains(e.target)) return;
      closeBrainMenu();
    });

    /* ---- 工作台 ---- */
    dom.btnWorkbench.addEventListener('click', function () {
      openWorkbench('ppt');
    });
    dom.btnWorkbenchClose.addEventListener('click', closeWorkbench);
    dom.wbMask.addEventListener('click', closeWbPanels);
    dom.wbTabs.addEventListener('click', function (e) {
      var btn = e.target.closest ? e.target.closest('.wb-tab') : null;
      if (btn) switchWorkbenchTab(btn.getAttribute('data-tab'));
    });

    dom.btnPptOutline.addEventListener('click', generatePptOutline);
    dom.btnPptReset.addEventListener('click', generatePptOutline);
    dom.btnPptRender.addEventListener('click', renderPptx);

    dom.imgKindWrap.addEventListener('change', function (e) {
      if (e.target && e.target.name === 'imgKind') {
        state.wb.imageKind = e.target.value;
        updateRadioPills();
      }
    });
    dom.btnGoPrefsFromImage.addEventListener('click', openPrefs);
    dom.btnImageGen.addEventListener('click', generateImage);
    dom.btnVideoGen.addEventListener('click', generateVideo);

    dom.btnSkillsRefresh.addEventListener('click', function () {
      loadSkills(false).then(function () {
        toast('技能已刷新', 'ok', 1600);
      }).catch(function () { /* toast 已提示 */ });
    });
    dom.btnSkillSediment.addEventListener('click', sedimentSkill);
    dom.btnDraftSave.addEventListener('click', saveDraftSkill);
    dom.btnDraftCancel.addEventListener('click', clearDraft);
    dom.btnSkillCreate.addEventListener('click', createSkillManual);

    /* ---- 偏好 ---- */
    dom.btnPrefs.addEventListener('click', openPrefs);
    dom.btnPrefsClose.addEventListener('click', closePrefs);
    dom.btnPrefsSave.addEventListener('click', savePrefs);
    dom.btnPrefsReload.addEventListener('click', function () {
      loadPreferences(false).then(function () {
        toast('偏好已重新加载', 'ok', 1600);
      }).catch(function () { /* toast 已提示 */ });
      loadCloudSettings(true).catch(function () { /* 静默 */ });
    });
    dom.prefNetworkEnabled.addEventListener('change', onNetworkToggle);
    dom.btnCloudSave.addEventListener('click', saveCloudSettings);

    /* ---- Agent ---- */
    dom.btnAgent.addEventListener('click', openAgent);
    dom.btnAgentClose.addEventListener('click', closeAgent);
    dom.btnAuditFromAgent.addEventListener('click', openAudit);
    dom.btnAgentPlan.addEventListener('click', planAgentTask);
    dom.btnAgentExecute.addEventListener('click', executeAgentPlan);
    dom.btnAgentContinue.addEventListener('click', continueAgentPlan);
    dom.btnAgentCancel.addEventListener('click', cancelAgentPlan);
    dom.agentTask.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
        e.preventDefault();
        planAgentTask();
      }
    });

    /* ---- 找文件 / 审计 ---- */
    dom.btnSearch.addEventListener('click', openSearch);
    dom.btnSearchClose.addEventListener('click', closeSearch);
    dom.searchInput.addEventListener('input', onSearchInput);
    dom.searchLayer.addEventListener('click', function (e) {
      if (e.target === dom.searchLayer) closeSearch();
    });
    dom.btnAuditClose.addEventListener('click', closeAudit);
    dom.btnAuditRefresh.addEventListener('click', function () {
      loadAudit(false).then(function () {
        toast('审计已刷新', 'ok', 1600);
      }).catch(function () { /* toast 已提示 */ });
    });

    /* ---- 文档上传 / 文档库 ---- */
    dom.btnAttach.addEventListener('click', openFilePicker);
    dom.fileInput.addEventListener('change', onFilePicked);
    dom.btnDocClear.addEventListener('click', function () {
      clearCurrentDoc(false);
    });
    if (dom.docChip) {
      dom.docChip.style.cursor = 'pointer';
      dom.docChip.title = '当前文档：发送消息时会一起发给 VV；点击可打开原文件/原图';
      dom.docChip.addEventListener('click', function (e) {
        if (e.target && e.target.closest && e.target.closest('#btnDocClear')) return;
        openCurrentDocOriginal();
      });
    }
    dom.btnDocs.addEventListener('click', openDocDrawer);
    dom.btnDocClose.addEventListener('click', closeDocDrawer);
    dom.btnDocRefresh.addEventListener('click', function () {
      loadDocuments(false).then(function () {
        toast('文档列表已刷新', 'ok', 1600);
      }).catch(function () { /* toast 已提示 */ });
    });
    dom.btnDocUpload.addEventListener('click', openFilePicker);
    dom.btnDocMakePpt.addEventListener('click', quickMakePptFromDoc);

    /* ---- 图片预览浮层 ---- */
    dom.btnLightboxClose.addEventListener('click', closeImageLightbox);
    dom.imageLightbox.addEventListener('click', function (e) {
      if (e.target === dom.imageLightbox) closeImageLightbox();
    });

    /* ---- 进化 ---- */
    dom.btnEvolve.addEventListener('click', openEvolveDrawer);
    dom.btnEvolveClose.addEventListener('click', closeEvolveDrawer);
    dom.btnEvolveHistory.addEventListener('click', showEvolveHistory);
    dom.btnEvolveViewHistory.addEventListener('click', showEvolveHistory);
    dom.btnEvolveHistoryRefresh.addEventListener('click', function () {
      loadEvolveHistory(false).then(function () {
        toast('进化历史已刷新', 'ok', 1600);
      }).catch(function () { /* toast 已提示 */ });
    });
    dom.btnEvolveStart.addEventListener('click', startEvolve);
    dom.btnEvolveCancel.addEventListener('click', cancelEvolve);
    dom.btnEvolveRestart.addEventListener('click', askEvolveRestart);
    dom.btnEvolveRetry.addEventListener('click', resetEvolveForRetry);
    dom.btnEvolveReload.addEventListener('click', function () {
      location.reload();
    });
    dom.btnEvolveAgain.addEventListener('click', function () {
      state.evolve.running = false;
      state.evolve.result = null;
      dom.evolveResultCard.hidden = true;
      dom.evolveProgressCard.hidden = true;
      dom.evolveHistoryCard.hidden = true;
      dom.evolveFormCard.hidden = false;
      setEvolveFormEnabled(true);
      setWbError(dom.evolveError, '');
      dom.evolveRequirement.focus();
    });
    dom.btnEvolveGoPrefs.addEventListener('click', openPrefs);
    dom.prefEvolutionEnabled.addEventListener('change', updateEvolutionBadge);
    dom.prefEvolutionAutoApply.addEventListener('change', updateEvolutionBadge);
    dom.prefEvolutionAutoRestart.addEventListener('change', updateEvolutionBadge);
    dom.evolveRequirement.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
        e.preventDefault();
        startEvolve();
      }
    });

    dom.btnConfirmCancel.addEventListener('click', closeModals);
    dom.btnConfirmOk.addEventListener('click', onConfirmOk);

    dom.modalLayer.addEventListener('click', function (e) {
      if (e.target === dom.modalLayer) closeModals();
    });

    dom.chat.addEventListener('scroll', onChatScroll, { passive: true });

    document.addEventListener('keydown', function (e) {
      if (e.key !== 'Escape') return;
      if (!dom.taskModal.hidden) {
        closeTaskModal();
        return;
      }

      if (!dom.taskPermMenu.hidden) {
        closeTaskPermMenu();
        return;
      }
      if (state.perm.menuOpen) {
        closePermMenu();
        return;
      }
      if (!dom.imageLightbox.hidden) {
        closeImageLightbox();
        return;
      }
      if (!dom.brainMenu.hidden) {
        closeBrainMenu();
      } else if (!dom.searchLayer.hidden) {
        closeSearch();
      } else if (!dom.modalLayer.hidden) {
        closeModals();
      } else if (dom.prefsDrawer.classList.contains('open')) {
        closePrefs();
      } else if (dom.agentDrawer.classList.contains('open')) {
        closeAgent();
      } else if (dom.docDrawer.classList.contains('open')) {
        closeDocDrawer();
      } else if (dom.evolveDrawer.classList.contains('open')) {
        closeEvolveDrawer();
      } else if (dom.auditDrawer.classList.contains('open')) {
        closeAudit();
      } else if (dom.workbench.classList.contains('open')) {
        closeWorkbench();
      } else if (dom.memoryDrawer.classList.contains('open')) {
        closeMemory();
      }
    });
  }

  /* ================= 38. 入口 ================= */

  function cacheDom() {
    [
      'app', 'status', 'statusText', 'btnMemory', 'btnPersona', 'btnReflect', 'btnExport',
      'btnShutdown', 'inlineBar', 'chat', 'messages', 'composer', 'input', 'btnSend',
      'btnStop', 'activity', 'activityText', 'drawerMask', 'memoryDrawer',
      'btnMemoryClose', 'statFacts', 'statEpisodes', 'statFeedback', 'factInput',
      'btnAddFact', 'btnRefreshMemory', 'factList', 'modalLayer', 'personaModal',
      'btnPersonaClose', 'personaInput', 'btnPersonaSave', 'confirmModal',
      'confirmTitle', 'confirmText', 'btnConfirmCancel', 'btnConfirmOk',
      'shutdownOverlay', 'toasts',
      'btnWorkbench', 'btnPrefs', 'wbMask', 'workbench', 'btnWorkbenchClose', 'wbTabs',
      'pptTopic', 'pptPages', 'pptStyle', 'btnPptOutline', 'pptError', 'pptStage',
      'pptStageText', 'pptOutlineCard', 'pptOutlineTitle', 'pptOutlineSubtitle',
      'pptOutlineList', 'pptSlideCount', 'btnPptRender', 'btnPptReset',
      'pptRenderError', 'pptResults',
      'imgPrompt', 'imgKindWrap', 'imgOnlineHint', 'btnGoPrefsFromImage',
      'btnImageGen', 'imageError', 'imageResults', 'imageCount',
      'videoTopic', 'videoDuration', 'videoStyle', 'btnVideoGen', 'videoError',
      'videoResults',
      'skillList', 'btnSkillsRefresh', 'btnSkillSediment', 'skillsError',
      'skillDraftCard', 'draftName', 'draftDesc', 'draftContent', 'draftSuggestion',
      'btnDraftSave', 'btnDraftCancel', 'skillDraftError',
      'newSkillName', 'newSkillDesc', 'newSkillContent', 'btnSkillCreate',
      'skillCreateError',
      'prefsDrawer', 'btnPrefsClose', 'btnPrefsSave', 'btnPrefsReload', 'prefsError',
      'prefOutputDir', 'prefPptTheme', 'prefPptPages', 'prefPptStyle',
      'prefImageStyle', 'prefOnlineEnabled', 'prefOnlineBase', 'prefOnlineKey',
      'prefOnlineModel', 'prefVideoDuration', 'prefVideoStyle', 'prefChatTone',
      'btnAgent', 'btnSearch', 'netBadge',
      'brainWrap', 'btnBrain', 'brainLabel', 'brainMenu', 'brainItemLocal',
      'brainItemCloud', 'brainCloudSub', 'brainMenuTip', 'btnBrainSettings',
      'brainItemNet', 'brainNetSub',
      'agentDrawer', 'btnAgentClose', 'agentProvider', 'agentNetwork', 'agentTask',
      'btnAgentPlan', 'agentError', 'agentPlanCard', 'agentStepCount', 'agentPlanNote',
      'agentSteps', 'btnAgentExecute', 'btnAgentContinue', 'btnAgentCancel',
      'agentExecHint', 'agentExecError', 'agentResultCard', 'agentResultTitle', 'agentResultCount',
      'agentResults', 'agentFinal', 'btnAuditFromAgent', 'agentFoot',
      'auditDrawer', 'btnAuditClose', 'btnAuditRefresh', 'auditError', 'auditList',
      'searchLayer', 'searchInput', 'btnSearchClose', 'searchMeta', 'searchResults',
      'prefNetworkEnabled', 'prefNetworkBadge',
      'prefAgentProvider', 'prefAgentBase', 'prefAgentModel', 'prefAgentKey',
      'cloudConfigured', 'btnCloudSave', 'cloudError',
      'docBar', 'docChip', 'docChipIco', 'docChipName', 'docChipMeta', 'btnDocClear',
      'btnDocMakePpt', 'btnAttach', 'fileInput', 'btnDocs', 'docCount',
      'imageLightbox', 'lightboxImg', 'lightboxCaption', 'btnLightboxClose',
      'docDrawer', 'btnDocClose', 'btnDocRefresh', 'docError', 'docPreview',
      'docPreviewName', 'docPreviewMeta', 'docPreviewText', 'docList', 'btnDocUpload',
      'btnEvolve', 'evolveDrawer', 'btnEvolveClose', 'btnEvolveHistory', 'evolveSafety',
      'evolveFormCard', 'evolveRequirement', 'btnEvolveStart', 'evolveCloudHint',
      'btnEvolveGoPrefs', 'evolveDisabledHint', 'evolveError', 'evolveProgressCard',
      'evolveElapsed', 'evolveStages', 'evolveCurrent', 'evolveProgressReq',
      'btnEvolveCancel', 'evolveJobTip', 'evolveResultCard', 'evolveResultTitle',
      'evolveResultBadge', 'evolveResultMeta', 'evolveFilesWrap', 'evolveFilesCount',
      'evolveFiles', 'evolveChangelogWrap', 'evolveChangelog', 'btnEvolveRestart',
      'btnEvolveViewHistory', 'btnEvolveAgain', 'btnEvolveRetry', 'evolveResultError',
      'evolveRestartHint', 'evolveHistoryCard', 'btnEvolveHistoryRefresh',
      'evolveHistoryError', 'evolveHistoryList', 'evolveRestarting',
      'evolveRestartingText', 'btnEvolveReload',
      'prefEvolutionEnabled', 'prefEvolutionAutoApply', 'prefEvolutionAutoRestart',
      'prefEvolutionBadge',
      'sidebar', 'btnSidebarToggle', 'btnSidebarFootCollapse', 'sidebarHint',
      'btnNewTask', 'btnNewFolder', 'btnTaskTreeRefresh', 'taskTree',
      'taskBar', 'taskBarName', 'btnTaskPerm', 'taskPermDot', 'taskPermLabel',
      'taskPermMenu',
      'thinkingBar', 'btnThinkingToggle', 'thinkingSub', 'thinkingBody',
      'taskModal', 'taskModalTitle', 'taskModalSub', 'taskModalInput', 'taskModalSelect',
      'btnTaskModalCancel', 'btnTaskModalOk',
      'pageChat', 'pageFiles', 'pageData', 'pageTasks',
      'filesSub', 'filesRoots', 'filesPath', 'btnFilesGo', 'btnFilesRefresh',
      'btnFilesPreviewToggle', 'filesCount', 'filesTip', 'filesList', 'filesStatus',
      'filesPreview', 'filesPreviewTitle', 'btnFilesPreviewClose', 'filesPreviewBody',
      'filesPermHint', 'filesPermHintText', 'btnFilesPermFix',
      'dataEmpty', 'dataResults', 'dataFileList', 'btnDataPick', 'btnDataRefresh'
    ].forEach(function (id) {
      dom[id] = $(id);
    });
  }

  function boot() {
    if (IS_NATIVE) applyNativeMode();
    /* 截图/联调模式：关掉抽屉与遮罩的过渡，避免虚拟时间下拍到半开状态 */
    if (IS_MOCK && (AUTO_PANEL || AUTO_DEMO)) {
      document.documentElement.classList.add('no-motion');
    }
    cacheDom();
    renderWelcome();
    setStatus('waking');
    dom.input.disabled = true;
    dom.btnSend.disabled = true;
    bindEvents();
    autoGrow();

    waitForReady().then(function (ok) {
      if (!ok) return;
      onReady().catch(function (err) {
        showInline('界面初始化失败：' + humanError(err), 'error', { retry: true });
      });
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();

/* ================= 拖拽文件上传（独立 IIFE，复用现有 onFilePicked） ================= */
(function () {
  'use strict';

  var DROP_EXTS = ['pdf', 'txt', 'md', 'csv', 'docx', 'xlsx', 'xlsm', 'xls', 'pptx', 'png', 'jpg', 'jpeg', 'bmp', 'cr2', 'nef', 'arw', 'dng', 'raw', 'rw2', 'orf'];
  var HIGHLIGHT_CLASS = 'vv-drag-over';
  var dragDepth = 0;

  function extOf(name) {
    var m = /\.([a-z0-9]+)$/i.exec(String(name || ''));
    return m ? m[1].toLowerCase() : '';
  }

  function isSupported(file) {
    return DROP_EXTS.indexOf(extOf(file && file.name)) !== -1;
  }

  function hasFiles(e) {
    var dt = e && e.dataTransfer;
    if (!dt) return false;
    if (dt.types) {
      for (var i = 0; i < dt.types.length; i++) {
        if (dt.types[i] === 'Files') return true;
      }
    }
    return false;
  }

  function setHighlight(on) {
    if (on) {
      document.body.classList.add(HIGHLIGHT_CLASS);
      document.documentElement.style.outline = '2px dashed rgba(120, 200, 255, 0.85)';
      document.documentElement.style.outlineOffset = '-6px';
    } else {
      document.body.classList.remove(HIGHLIGHT_CLASS);
      document.documentElement.style.outline = '';
      document.documentElement.style.outlineOffset = '';
    }
  }

  function resetDrag() {
    dragDepth = 0;
    setHighlight(false);
  }

  window.addEventListener('dragenter', function (e) {
    if (!hasFiles(e)) return;
    e.preventDefault();
    dragDepth += 1;
    setHighlight(true);
  }, false);

  window.addEventListener('dragover', function (e) {
    if (!hasFiles(e)) return;
    e.preventDefault();
    try {
      e.dataTransfer.dropEffect = 'copy';
    } catch (err) { /* ignore */ }
    setHighlight(true);
  }, false);

  window.addEventListener('dragleave', function (e) {
    if (!hasFiles(e)) return;
    dragDepth -= 1;
    if (dragDepth <= 0) resetDrag();
  }, false);

  window.addEventListener('drop', function (e) {
    if (!hasFiles(e)) return;
    e.preventDefault();
    resetDrag();

    var files = e.dataTransfer && e.dataTransfer.files;
    if (!files || !files.length) return;

    var supported = [];
    var rejected = [];
    for (var i = 0; i < files.length; i++) {
      if (isSupported(files[i])) supported.push(files[i]);
      else rejected.push(files[i]);
    }

    if (!supported.length) {
      alert('不支持这个文件类型：支持 PDF / TXT / MD / CSV / DOCX / PPTX / PNG / JPG / BMP / RAW');
      return;
    }

    if (rejected.length) {
      alert('已忽略不支持的文件：' + rejected.map(function (f) { return f.name; }).join('、'));
    }

    var input = document.getElementById('fileInput');
    if (!input) return;

    try {
      var dt = new DataTransfer();
      dt.items.add(supported[0]);
      input.files = dt.files;
    } catch (err) {
      alert('当前浏览器不支持拖拽上传，请点击回形针按钮选择文件。');
      return;
    }

    input.dispatchEvent(new Event('change', { bubbles: true }));
  }, false);
})();

/* ================= 粘贴上传（Ctrl+V 图片/文件，复用现有 fileInput change 流程） ================= */
(function () {
  'use strict';
  var PASTE_EXTS = ['pdf', 'txt', 'md', 'csv', 'docx', 'xlsx', 'xlsm', 'xls', 'pptx', 'png', 'jpg', 'jpeg', 'bmp', 'cr2', 'nef', 'arw', 'dng', 'raw', 'rw2', 'orf'];
  function extOf(name) {
    var m = /\.([a-z0-9]+)$/i.exec(String(name || ''));
    return m ? m[1].toLowerCase() : '';
  }
  function supported(file) {
    if (!file) return false;
    if (file.type && /^image\//i.test(file.type)) return true;
    return PASTE_EXTS.indexOf(extOf(file.name)) !== -1;
  }
  document.addEventListener('paste', function (event) {
    var data = event.clipboardData;
    if (!data || !data.items) return;
    var files = [];
    for (var i = 0; i < data.items.length; i++) {
      var item = data.items[i];
      if (!item || item.kind !== 'file') continue;
      var file = item.getAsFile();
      if (file && supported(file)) files.push(file);
    }
    if (!files.length) return;
    event.preventDefault();
    var input = document.getElementById('fileInput');
    if (!input) return;
    try {
      var transfer = new DataTransfer();
      files.forEach(function (f) { transfer.items.add(f); });
      input.files = transfer.files;
      input.dispatchEvent(new Event('change', { bubbles: true }));
      if (window.VV && typeof window.VV.toast === 'function') {
        window.VV.toast('已从剪贴板粘贴 ' + files.length + ' 个文件，正在解析…', 'info', 2600);
      }
    } catch (err) {
      alert('当前窗口不支持粘贴上传，请用回形针按钮选择文件。');
    }
  }, true);
})();