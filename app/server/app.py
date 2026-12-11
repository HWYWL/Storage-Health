#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Storage-Health HTTP 服务（纯 Python 标准库）。

环境变量：
    APP_SOCK        监听的 Unix Socket 路径（由飞牛统一网关转发）
    APP_PREFIX      网关路径前缀，如 /app/com-yi-storage
    APP_WWW_DIR     静态页面目录
    APP_DATA_DIR    数据目录（历史曲线）
    APP_VERSION     版本号

接口：
    GET  /api/health          整体健康快照
    GET  /api/disk?name=sda   单盘详情（SMART 属性表 + 原始输出）
    GET  /api/logs            最近日志
    GET  /api/config          运行环境信息
    POST /api/refresh         强制重新扫描
    POST /api/selftest        启动 / 中止 SMART 自检
    POST /api/install-smartctl 安装 smartmontools
"""

import json
import os
import re
import socketserver
import sys
import time
import traceback
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, unquote, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import health  # noqa: E402

APP_VERSION = os.environ.get("APP_VERSION") or "1.0.4"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WWW_DIR = os.environ.get("APP_WWW_DIR") or os.path.join(os.path.dirname(BASE_DIR), "www")
# 统一网关模式：服务只监听 Unix Socket，由飞牛 fnOS 先校验用户登录态，
# 再把请求转发进来。不再监听任何 TCP 端口，因此不存在免鉴权暴露。
SOCK_PATH = os.environ.get("APP_SOCK") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.sock")
GATEWAY_PREFIX = (os.environ.get("APP_PREFIX") or "/app/com-yi-storage").rstrip("/")
MAX_BODY = 1024 * 1024

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}

DISK_NAME_RE = re.compile(r"^[a-z0-9]+$")


def log(*args):
    print("[%s]" % time.strftime("%Y-%m-%d %H:%M:%S"), *args, flush=True)


# Windows 等非 Unix 平台没有 Unix Stream Server（仅本地调试导入时用到），
# 用 TCP 版本占位；实际运行环境 fnOS 一定走 Unix Socket。
_UnixStreamServer = getattr(socketserver, "ThreadingUnixStreamServer", None) \
    or socketserver.ThreadingTCPServer


class UnixHTTPServer(_UnixStreamServer):
    """只监听 Unix Socket 的 HTTP 服务，供飞牛统一网关转发。"""
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128

    def get_request(self):
        request, _ = super().get_request()
        # BaseHTTPRequestHandler 需要一个可索引的客户端地址
        return request, ("unix", 0)


class Handler(BaseHTTPRequestHandler):
    server_version = "Storage-Health/" + APP_VERSION
    sys_version = ""
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        message = fmt % args if args else fmt
        if re.match(r'^\S+ "(GET|POST) ', message) and '" 2' not in message and '" 3' not in message:
            return
        log("%s %s" % (self.address_string(), message))

    # -------------------------------------------------------------- 基础输出

    def _send(self, code, body, content_type, extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except Exception:  # noqa: BLE001
                pass

    def _json(self, payload, code=200):
        self._send(code, json.dumps(payload, ensure_ascii=False), "application/json; charset=utf-8")

    def _error(self, code, message):
        self._json({"ok": False, "error": message}, code)

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        length = min(length, MAX_BODY)
        try:
            raw = self.rfile.read(length)
        except Exception:  # noqa: BLE001
            return {}
        try:
            data = json.loads(raw.decode("utf-8", "replace") or "{}")
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}

    def _disk_name(self, value):
        name = (value or "").strip()
        if not DISK_NAME_RE.match(name):
            return ""
        return name

    def _same_origin(self):
        """写操作只接受同源请求，作为网关鉴权之外的纵深防御（CSRF）。"""
        origin = self.headers.get("Origin") or ""
        if not origin:
            return True
        host = (self.headers.get("Host") or "").strip().lower()
        return (urlparse(origin).netloc or "").strip().lower() == host

    # -------------------------------------------------------------- 鉴权

    def _strip_prefix(self):
        """统一网关转发时会带上 /app/<name> 前缀，这里剥掉后再路由。"""
        prefix = GATEWAY_PREFIX
        if prefix and self.path.startswith(prefix):
            rest = self.path[len(prefix):]
            if not rest:
                rest = "/"
            elif not rest.startswith("/"):
                rest = "/" + rest
            self.path = rest

    def _require_login(self):
        """网关已校验会话；没有该 Header 说明请求绕过了网关，直接拒绝。"""
        uid = (self.headers.get("X-Trim-Userid") or "").strip()
        if not uid:
            self.close_connection = True
            self._error(403, "未登录或登录状态已失效，请从飞牛 fnOS 桌面打开本应用")
            return False
        return True

    def _require_admin(self):
        """读盘 SMART、触发自检属于敏感操作，仅管理员可用。"""
        if not self._require_login():
            return False
        if (self.headers.get("X-Trim-Isadmin") or "").strip().lower() != "true":
            self.close_connection = True
            self._error(403, "该操作需要管理员权限")
            return False
        return True

    # -------------------------------------------------------------- 路由

    def do_GET(self):
        self._strip_prefix()
        if not self._require_login():
            return
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path.startswith("/api/"):
                return self._api_get(path, parse_qs(parsed.query or ""))
            return self._serve_static(path)
        except Exception as exc:  # noqa: BLE001
            log("GET %s 处理失败：%s" % (path, exc))
            log(traceback.format_exc())
            return self._error(500, "服务内部错误：%s" % exc)

    def do_HEAD(self):
        return self.do_GET()

    def do_POST(self):
        self._strip_prefix()
        if not self._require_admin():
            return
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            payload = self._read_json() if path.startswith("/api/") else {}
            if path == "/api/refresh":
                data = health.snapshot(force=True)
                return self._json(data)
            if path == "/api/selftest":
                if not self._same_origin():
                    return self._error(403, "拒绝跨站请求")
                name = self._disk_name(payload.get("name"))
                if not name:
                    return self._error(400, "缺少磁盘标识")
                return self._json(health.run_selftest(name, payload.get("action") or "short"))
            if path == "/api/install-smartctl":
                if not self._same_origin():
                    return self._error(403, "拒绝跨站请求")
                return self._json(health.install_smartmontools())
            return self._error(404, "接口不存在")
        except Exception as exc:  # noqa: BLE001
            log("POST %s 处理失败：%s" % (path, exc))
            log(traceback.format_exc())
            return self._error(500, "服务内部错误：%s" % exc)

    def _api_get(self, path, query):
        if path == "/api/health":
            return self._json(health.snapshot(force=False))
        if path == "/api/disk":
            name = self._disk_name((query.get("name") or [""])[0])
            if not name:
                return self._error(400, "缺少磁盘标识")
            return self._json(health.disk_detail(name))
        if path == "/api/logs":
            return self._json({"ok": True, "lines": health.logs()})
        if path == "/api/config":
            environment = health.snapshot(force=False).get("environment") or {}
            return self._json({
                "ok": True,
                "version": APP_VERSION,
                "transport": "unix",
                "sock": SOCK_PATH,
                "prefix": GATEWAY_PREFIX,
                "www_dir": WWW_DIR,
                "data_dir": health.DATA_DIR,
                "environment": environment,
            })
        return self._error(404, "接口不存在")

    def _serve_static(self, path):
        rel = unquote(path).lstrip("/") or "index.html"
        if rel.endswith("/"):
            rel += "index.html"
        root = os.path.normpath(WWW_DIR)
        full = os.path.normpath(os.path.join(root, rel))
        if not (full == root or full.startswith(root + os.sep)):
            return self._error(403, "禁止访问")
        if not os.path.isfile(full):
            if "." not in os.path.basename(rel):
                fallback = os.path.join(root, "index.html")
                if os.path.isfile(fallback):
                    full = fallback
                else:
                    return self._error(404, "页面不存在")
            else:
                return self._error(404, "文件不存在")
        ext = os.path.splitext(full)[1].lower()
        try:
            with open(full, "rb") as fp:
                body = fp.read()
        except OSError:
            return self._error(500, "读取文件失败")
        return self._send(200, body, CONTENT_TYPES.get(ext, "application/octet-stream"))


def main():
    sock_dir = os.path.dirname(SOCK_PATH)
    if sock_dir:
        os.makedirs(sock_dir, exist_ok=True)
    try:
        os.unlink(SOCK_PATH)
    except OSError:
        pass
    log("Storage-Health %s 启动：unix:%s prefix=%s （静态目录 %s）"
        % (APP_VERSION, SOCK_PATH, GATEWAY_PREFIX, WWW_DIR))
    server = UnixHTTPServer(SOCK_PATH, Handler)
    try:
        os.chmod(SOCK_PATH, 0o660)
    except OSError:
        pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log("收到中断信号，退出")
    finally:
        server.server_close()
        try:
            os.unlink(SOCK_PATH)
        except OSError:
            pass


if __name__ == "__main__":
    main()
