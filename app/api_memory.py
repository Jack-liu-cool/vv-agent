# -*- coding: utf-8 -*-
"""记忆/历史 HTTP API（从 server.py 拆出，P1 第二步）。"""


def _srv():
    import server
    return server


class MemoryApiMixin:
    def api_memory(self):
        self._send_json(200, {
            "profile": _srv().MEM.profile(),
            "stats": _srv().MEM.stats(),
            "facts": list(reversed(_srv().MEM.facts()))[:200],
        })

    def api_history(self):
        from urllib.parse import parse_qs, urlparse
        q = parse_qs(urlparse(self.path).query)
        sid = (q.get("session") or [""])[0]
        if not sid:
            self._send_json(200, {"session": "", "messages": []})
            return
        msgs = _srv().MEM.history(sid, limit=40)
        self._send_json(200, {"session": sid, "messages": msgs})

    # ---------- v3.2：文档 / 论文 / 图片 OCR ----------
