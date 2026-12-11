# -*- coding: utf-8 -*-
"""文件/文档/会话文档 HTTP API（从 server.py 拆出，P1 第四步）。"""
import base64
import json
import os
import re
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse
import traceback as _traceback


def _srv():
    import server
    return server


class FilesApiMixin:
    def api_documents_extract(self):
        if _srv().doc_extract is None:
            self._error(500, "文档解析模块不可用（缺少 app/doc_extract.py）")
            return
        payload = self._read_json(max_bytes=30 * 1024 * 1024)
        if not isinstance(payload, dict):
            self._error(400, "请求体必须是 JSON 对象（文件上限 20MB）")
            return
        name = str(payload.get("name") or "document")
        data_b64 = payload.get("data_base64")
        if data_b64 is None:
            data_b64 = payload.get("data")
        if not isinstance(data_b64, str) or not data_b64.strip():
            self._error(400, "缺少文件内容 data_base64")
            return
        encoded = re.sub(r"\s+", "", data_b64.strip())
        if encoded.startswith("data:") and "," in encoded:
            encoded = encoded.split(",", 1)[1]
        try:
            raw = base64.b64decode(encoded, validate=True)
        except Exception:
            self._error(400, "文件内容不是有效的 base64")
            return
        if not raw:
            self._error(400, "文件内容为空")
            return
        if len(raw) > _srv().doc_extract.MAX_FILE_BYTES:
            self._error(413, "文件超过 20MB 限制（当前 {:.1f}MB）".format(
                len(raw) / 1024.0 / 1024.0))
            return
        try:
            result = _srv().doc_extract.extract(name, raw)
        except _srv().doc_extract.ExtractError as e:
            self._error(getattr(e, "status", 400), str(e))
            return
        except Exception as e:
            _srv().log("文档解析失败: {}\n{}".format(e, _srv().traceback.format_exc()))
            self._error(500, "文档解析失败：{}".format(e))
            return
        response = {"ok": True}
        response.update(result)
        self._send_json(200, response)

    def api_documents_list(self):
        if _srv().doc_extract is None:
            self._error(500, "文档解析模块不可用")
            return
        try:
            documents = _srv().doc_extract.list_documents()
        except Exception as e:
            self._error(500, "读取文档列表失败：{}".format(e))
            return
        self._send_json(200, {"ok": True, "documents": documents,
                              "items": documents, "count": len(documents)})

    def api_documents_delete(self, doc_id):
        if _srv().doc_extract is None:
            self._error(500, "文档解析模块不可用")
            return
        try:
            ok = _srv().doc_extract.delete_document(doc_id)
        except Exception as e:
            self._error(500, "删除文档失败：{}".format(e))
            return
        self._send_json(200, {"ok": bool(ok), "deleted": bool(ok), "doc_id": doc_id})

    # ---------- v3.4：会话文档 / 系统信息 / 图片 / 文件读取 ----------
    @staticmethod
    def _doc_public(doc):
        if not isinstance(doc, dict):
            return None
        keys = ("id", "doc_id", "name", "chars", "created", "type", "ext",
                "truncated", "is_template", "template_path")
        return {key: doc.get(key) for key in keys if key in doc}

    def api_session_doc_get(self):
        if _srv().assistant is None:
            self._error(500, "助手模块不可用（缺少 app/assistant.py）")
            return
        from urllib.parse import parse_qs, urlparse
        query = parse_qs(urlparse(self.path).query)
        session = str((query.get("session") or [""])[0] or "").strip()
        if not session:
            self._error(400, "session 不能为空")
            return
        try:
            state = _srv().assistant.get_session_doc(session)
        except Exception as e:
            self._error(500, "读取会话文档失败：{}".format(e))
            return
        doc = None
        if state.get("doc_id") and _srv().doc_extract is not None:
            try:
                doc = _srv().doc_extract.load_document(state["doc_id"])
            except Exception:
                doc = None
        self._send_json(200, {"ok": True, "session": session,
                              "doc_id": state.get("doc_id", ""),
                              "updated": state.get("updated", ""),
                              "doc": self._doc_public(doc)})

    def api_session_doc_set(self):
        if _srv().assistant is None:
            self._error(500, "助手模块不可用（缺少 app/assistant.py）")
            return
        payload = self._read_json()
        if not isinstance(payload, dict):
            self._error(400, "请求体必须是 JSON 对象")
            return
        session = str(payload.get("session") or "").strip()
        if not session:
            self._error(400, "session 不能为空")
            return
        doc_id = payload.get("doc_id")
        if doc_id is not None:
            doc_id = str(doc_id).strip()
        doc = None
        if doc_id and _srv().doc_extract is not None:
            try:
                doc = _srv().doc_extract.load_document(doc_id)
            except Exception:
                doc = None
            if not doc:
                self._error(404, "文档不存在或已过期：{}".format(doc_id[:80]))
                return
        try:
            state = _srv().assistant.bind_session_doc(session, doc_id or None)
        except Exception as e:
            self._error(500, "保存会话文档失败：{}".format(e))
            return
        self._send_json(200, {"ok": True, "session": session,
                              "doc_id": state.get("doc_id", ""),
                              "updated": state.get("updated", ""),
                              "doc": self._doc_public(doc)})

    def api_files_list(self):
        if _srv().files_api is None:
            self._error(500, "文件模块不可用（缺少 app/files_api.py）")
            return
        payload = self._read_json()
        if not isinstance(payload, dict):
            self._error(400, "请求体必须是 JSON 对象")
            return
        path = str(payload.get("path") or "")
        depth = payload.get("depth", 1)
        limit = payload.get("limit", 800)
        try:
            task = self._request_task(payload)
        except Exception as e:
            self._error(getattr(e, "status", 500), str(e))
            return
        if not self._gate_file_task(task, path, default_desktop=True):
            return
        try:
            result = _srv().files_api.list_files(path, depth=depth, limit=limit)
        except _srv().files_api.FilesApiError as e:
            self._error(getattr(e, "status", 400), str(e))
            return
        except Exception as e:
            _srv().log("文件列表失败: {}\n{}".format(e, _srv().traceback.format_exc()))
            self._error(500, "文件列表失败：{}".format(e))
            return
        result["ok"] = True
        self._send_json(200, result)

    def api_files_read(self):
        if _srv().files_api is None:
            self._error(500, "文件模块不可用（缺少 app/files_api.py）")
            return
        payload = self._read_json()
        if not isinstance(payload, dict):
            self._error(400, "请求体必须是 JSON 对象")
            return
        path = str(payload.get("path") or "").strip()
        if not path:
            self._error(400, "path 不能为空")
            return
        try:
            task = self._request_task(payload)
        except Exception as e:
            self._error(getattr(e, "status", 500), str(e))
            return
        if not self._gate_file_task(task, path):
            return
        try:
            result = _srv().files_api.read_file(path)
        except _srv().files_api.FilesApiError as e:
            self._error(getattr(e, "status", 400), str(e))
            return
        except Exception as e:
            _srv().log("读取文件失败: {}\n{}".format(e, _srv().traceback.format_exc()))
            self._error(500, "读取文件失败：{}".format(e))
            return
        result["ok"] = True
        self._send_json(200, result)

    def api_files_raw(self):
        if _srv().files_api is None:
            self._error(500, "文件模块不可用（缺少 app/files_api.py）")
            return
        from urllib.parse import parse_qs, unquote, urlparse
        query = parse_qs(urlparse(self.path).query)
        raw = (query.get("path") or [""])[0]
        raw = unquote(str(raw or "")).strip()
        if not raw:
            self._error(400, "缺少 path 参数")
            return
        try:
            task = self._task_for_files((query.get("task_id") or [""])[0],
                                        (query.get("session") or [""])[0])
        except Exception as e:
            self._error(getattr(e, "status", 500), str(e))
            return
        if not self._gate_file_task(task, raw):
            return
        try:
            data, mime, name = _srv().files_api.raw_file(raw)
        except _srv().files_api.FilesApiError as e:
            self._error(getattr(e, "status", 400), str(e))
            return
        except Exception as e:
            _srv().log("读取原始文件失败: {}\n{}".format(e, _srv().traceback.format_exc()))
            self._error(500, "读取文件失败：{}".format(e))
            return
        try:
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Disposition",
                             'inline; filename="{}"'.format(urllib.parse.quote(name)))
            self._common_headers()
            self.end_headers()
            self.wfile.write(data)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def api_files_open(self):
        """用系统默认程序打开已上传的原文件（只允许 memory/ 与 outbox/ 内）。"""
        payload = self._read_json()
        raw = str(payload.get("path") or "").strip()
        if not raw:
            self._error(400, "缺少 path 参数")
            return
        try:
            target = Path(raw).resolve() if os.path.isabs(raw) else (_srv().BASE / raw).resolve()
            roots = [(_srv().BASE / "memory").resolve(), (_srv().BASE / "outbox").resolve()]
            inside = False
            for root in roots:
                try:
                    target.relative_to(root)
                    inside = True
                    break
                except ValueError:
                    continue
            if not inside:
                self._error(403, "只能打开 memory/ 或 outbox/ 下的文件")
                return
            if not target.is_file():
                self._error(404, "文件不存在：{}".format(target))
                return
            if os.name != "nt" or not hasattr(os, "startfile"):
                self._error(501, "当前系统不支持自动打开文件")
                return
            os.startfile(str(target))
        except Exception as exc:
            _srv().log("打开原始文件失败: {}".format(exc))
            self._error(500, "打开文件失败：{}".format(exc))
            return
        self._send_json(200, {"ok": True, "path": str(target)})

    def api_raw_openers(self):
        if self._rawimage_error():
            return
        if _srv().files_api is None:
            self._error(500, "文件模块不可用（缺少 app/files_api.py）")
            return
        from urllib.parse import parse_qs, unquote, urlparse
        query = parse_qs(urlparse(self.path).query)
        raw = (query.get("path") or [""])[0]
        raw = unquote(str(raw or "")).strip()
        if not raw:
            self._error(400, "缺少 path 参数")
            return
        try:
            task = self._task_for_files((query.get("task_id") or [""])[0],
                                        (query.get("session") or [""])[0])
        except Exception as e:
            self._error(getattr(e, "status", 500), str(e))
            return
        if not self._gate_file_task(task, raw):
            return
        func = getattr(_srv().rawimage, "find_openers", None)
        if not callable(func):
            self._error(501, "_srv().rawimage 模块缺少 find_openers()")
            return
        try:
            result = func(raw)
        except Exception as e:
            _srv().log("读取 RAW 打开器失败: {}\n{}".format(e, _srv().traceback.format_exc()))
            self._error(500, "读取 RAW 打开器失败：{}".format(e))
            return
        payload = {"ok": True, "path": raw}
        if isinstance(result, dict):
            payload.update(result)
            if "openers" not in payload:
                payload["openers"] = []
        elif isinstance(result, list):
            payload["openers"] = result
        else:
            payload["openers"] = []
            payload["result"] = result
        self._send_json(200, payload)

    def api_raw_open(self):
        if self._rawimage_error():
            return
        if _srv().files_api is None:
            self._error(500, "文件模块不可用（缺少 app/files_api.py）")
            return
        payload = self._read_json()
        if not isinstance(payload, dict):
            self._error(400, "请求体必须是 JSON 对象")
            return
        raw = str(payload.get("path") or "").strip()
        opener = payload.get("opener")
        if not isinstance(opener, dict):
            opener = str(opener or "").strip()
        if not raw:
            self._error(400, "path 不能为空")
            return
        if not opener:
            self._error(400, "opener 不能为空")
            return
        try:
            task = self._request_task(payload)
        except Exception as e:
            self._error(getattr(e, "status", 500), str(e))
            return
        if not self._gate_file_task(task, raw):
            return
        func = getattr(_srv().rawimage, "open_with", None)
        if not callable(func):
            self._error(501, "_srv().rawimage 模块缺少 open_with()")
            return
        try:
            result = func(raw, opener, dry_run=bool(payload.get("dry_run")))
        except TypeError:
            try:
                result = func(raw, opener)
            except Exception as e:
                _srv().log("打开 RAW 失败: {}\n{}".format(e, _srv().traceback.format_exc()))
                self._error(500, "打开 RAW 失败：{}".format(e))
                return
        except Exception as e:
            _srv().log("打开 RAW 失败: {}\n{}".format(e, _srv().traceback.format_exc()))
            self._error(500, "打开 RAW 失败：{}".format(e))
            return
        response = {"ok": True, "path": raw, "opener": opener}
        if isinstance(result, dict):
            response.update(result)
        else:
            response["result"] = result
        self._send_json(200, response)

    def api_file(self):
        """带 token 读取 outbox/ 下的生成文件（图片/PPT），供前端 fetch blob 展示/下载。"""
        from urllib.parse import parse_qs, unquote, urlparse
        query = parse_qs(urlparse(self.path).query)
        raw = (query.get("path") or query.get("file") or [""])[0]
        raw = unquote(str(raw or "")).strip()
        if not raw:
            self._error(400, "缺少 path 参数")
            return
        try:
            candidate = Path(raw)
            if not candidate.is_absolute():
                candidate = _srv().BASE / raw
            resolved = candidate.resolve()
            allowed_roots = [(_srv().BASE / "outbox").resolve(), (_srv().BASE / "memory").resolve()]
            if not any(resolved == root or root in resolved.parents for root in allowed_roots):
                raise ValueError("not allowed")
        except Exception:
            self._error(403, "只允许读取 outbox/ 与 memory/ 下的文件")
            return
        if not resolved.is_file():
            self._error(404, "文件不存在")
            return
        mime_map = {
            ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".gif": "image/gif", ".webp": "image/webp", ".svg": "image/svg+xml",
            ".pdf": "application/pdf", ".txt": "text/plain; charset=utf-8",
            ".md": "text/plain; charset=utf-8", ".json": "application/json; charset=utf-8",
        }
        try:
            data = resolved.read_bytes()
        except Exception as e:
            self._error(500, "读取文件失败：{}".format(e))
            return
        try:
            self.send_response(200)
            self.send_header("Content-Type", mime_map.get(resolved.suffix.lower(),
                                                          "application/octet-stream"))
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Disposition",
                             'inline; filename="{}"'.format(
                                 urllib.parse.quote(resolved.name)))
            self._common_headers()
            self.end_headers()
            self.wfile.write(data)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass

    # ---------- v3.3：自主进化 ----------
