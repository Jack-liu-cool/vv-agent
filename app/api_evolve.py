# -*- coding: utf-8 -*-
"""自我进化 HTTP API（从 server.py 拆出，P1 第三步）。"""


def _srv():
    import server
    return server


class EvolveApiMixin:
    def _evolve_ready(self):
        if _srv().evolve is None:
            self._error(500, "进化引擎模块不可用（缺少 app/evolve.py）")
            return False
        return True

    def api_evolve_status(self):
        if not self._evolve_ready():
            return
        try:
            self._send_json(200, _srv().evolve.status())
        except Exception as e:
            self._error(500, "读取进化状态失败：{}".format(e))

    def api_evolve_history(self):
        if not self._evolve_ready():
            return
        from urllib.parse import parse_qs, urlparse
        q = parse_qs(urlparse(self.path).query)
        try:
            limit = int((q.get("limit") or ["20"])[0])
        except (TypeError, ValueError):
            limit = 20
        try:
            self._send_json(200, _srv().evolve.history(limit))
        except Exception as e:
            self._error(500, "读取进化历史失败：{}".format(e))

    def api_evolve_start(self):
        if not self._evolve_ready():
            return
        payload = self._read_json()
        requirement = str(payload.get("requirement") or "").strip() if isinstance(payload, dict) else ""
        try:
            result = _srv().evolve.start_job(requirement)
        except _srv().evolve.EvolveError as e:
            self._error(getattr(e, "status", 400), str(e))
            return
        except Exception as e:
            _srv().log("启动进化失败: {}\n{}".format(e, _srv().traceback.format_exc()))
            self._error(500, "启动进化失败：{}".format(e))
            return
        self._send_json(200, result)

    def api_evolve_rollback(self):
        if not self._evolve_ready():
            return
        payload = self._read_json()
        backup_id = ""
        if isinstance(payload, dict):
            backup_id = str(payload.get("backup_id") or payload.get("id") or "").strip()
        try:
            result = _srv().evolve.rollback(backup_id)
        except _srv().evolve.EvolveError as e:
            self._error(getattr(e, "status", 400), str(e))
            return
        except Exception as e:
            _srv().log("回滚失败: {}\n{}".format(e, _srv().traceback.format_exc()))
            self._error(500, "回滚失败：{}".format(e))
            return
        self._send_json(200, result)

    def api_evolve_cancel(self):
        if not self._evolve_ready():
            return
        try:
            result = _srv().evolve.cancel()
        except Exception as e:
            self._error(500, "取消失败：{}".format(e))
            return
        self._send_json(200, result)

    def api_evolve_restart(self):
        if not self._evolve_ready():
            return
        try:
            result = _srv().evolve.restart()
        except Exception as e:
            self._error(500, "重启失败：{}".format(e))
            return
        self._send_json(200, result)
        # 先把响应发出去，再优雅关闭当前 server（Electron 外壳会自动拉起；
        # 浏览器模式提示用户重新打开页面）
        _srv().threading.Timer(0.8, _srv()._srv()._evolve_restart_exit).start()

    # ---------- 核心：流式聊天 ----------
