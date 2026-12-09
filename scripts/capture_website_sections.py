#!/usr/bin/env python3
# -*- coding: utf-8 -*-

#Copyright (c) 2026 Szymon Wolarz
#Licensed under the MIT License. See LICENSE file in the project root for full license information.

"""
Helper for capturing crisp before/after PNG screenshots of BadWords website sections
using local headless Chrome/Chromium via pure-stdlib Chrome DevTools Protocol (CDP),
or pairing pre-rendered PNG directories for scripts/release_dashboard.py.
"""

from __future__ import annotations

import argparse
import base64
import functools
import http.server
import json
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


DEFAULT_SECTIONS: List[Dict[str, Any]] = [
    {
        "id": "home_hero",
        "title": "Home - Hero & Release Summary",
        "page": "/",
        "selector": ".section-hero",
        "pad": 16,
        "width": 1440,
        "height": 900,
    },
    {
        "id": "home_features",
        "title": "Home - Feature Showcase",
        "page": "/",
        "selector": ".section-features",
        "pad": 16,
        "width": 1440,
        "height": 900,
    },
    {
        "id": "changelog_latest",
        "title": "Changelog - Latest Release Card",
        "page": "/changelog",
        "selector": "#changelogList > article:first-child",
        "pad": 16,
        "width": 1440,
        "height": 900,
    },
]


def find_chrome_binary() -> Optional[str]:
    env_bin = os.environ.get("CHROME_BIN", "").strip()
    if env_bin and os.path.isfile(env_bin):
        return env_bin
    for name in ("google-chrome", "chromium", "chromium-browser", "chrome"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _resolve_static_path(root: Path, url_path: str) -> Optional[Path]:
    clean = urllib.parse.unquote(url_path.split("?", 1)[0].split("#", 1)[0])
    rel = clean.lstrip("/")
    root_res = root.resolve()
    candidates = []
    if not rel:
        candidates.append(root_res / "index.html")
    else:
        direct = (root_res / rel).resolve()
        candidates.append(direct)
        candidates.append((root_res / rel / "index.html").resolve())
        if not rel.endswith(".html"):
            candidates.append((root_res / f"{rel}.html").resolve())
    for cand in candidates:
        try:
            cand.relative_to(root_res)
        except ValueError:
            continue
        if cand.is_file():
            return cand
    return None


class _WebsiteStaticHandler(http.server.BaseHTTPRequestHandler):
    website_root: Path = Path(".")

    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_GET(self) -> None:
        target = _resolve_static_path(self.website_root, self.path)
        if target is None:
            self.send_error(404, "Not Found")
            return
        ext = target.suffix.lower()
        ctype = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".svg": "image/svg+xml",
            ".png": "image/png",
            ".webp": "image/webp",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".ico": "image/x-icon",
            ".json": "application/json",
            ".webmanifest": "application/manifest+json",
            ".xml": "application/xml",
        }.get(ext, "application/octet-stream")
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)


class _WebsitePreviewServer:
    """Minimal static HTTP server for local website rendering in headless Chrome."""

    def __init__(self, website_dir: Path):
        self.website_dir = Path(website_dir).resolve()
        handler_cls = type(
            "_BoundStaticHandler",
            (_WebsiteStaticHandler,),
            {"website_root": self.website_dir},
        )
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __enter__(self) -> "_WebsitePreviewServer":
        self._thread.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class _MinimalCdpClient:
    """Tiny RFC 6455 WebSocket client for Chrome DevTools Protocol using Python stdlib only."""

    def __init__(self, ws_url: str, timeout: float = 20.0):
        parsed = urllib.parse.urlparse(ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("WebSocket handshake closed unexpectedly")
            buf += chunk
        status_line = buf.split(b"\r\n", 1)[0].decode("ascii", errors="replace")
        if "101" not in status_line:
            raise RuntimeError(f"WebSocket upgrade failed: {status_line}")
        self._extra = buf.split(b"\r\n\r\n", 1)[1]
        self._msg_id = 0

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass

    def _recv_exact(self, n: int) -> bytes:
        chunks = []
        if self._extra:
            take = self._extra[:n]
            chunks.append(take)
            self._extra = self._extra[n:]
            n -= len(take)
        while n > 0:
            chunk = self.sock.recv(n)
            if not chunk:
                raise RuntimeError("WebSocket connection closed while reading frame")
            chunks.append(chunk)
            n -= len(chunk)
        return b"".join(chunks)

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        mask = os.urandom(4)
        length = len(payload)
        header = bytearray([0x80 | (opcode & 0x0F)])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def _recv_message(self) -> Dict[str, Any]:
        parts: List[bytes] = []
        while True:
            b1, b2 = self._recv_exact(2)
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8))[0]
            mask_key = self._recv_exact(4) if masked else None
            payload = self._recv_exact(length)
            if mask_key:
                payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
            if opcode == 0x8:
                raise RuntimeError("WebSocket closed by browser")
            if opcode == 0x9:
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:
                continue
            parts.append(payload)
            if fin:
                break
        return json.loads(b"".join(parts).decode("utf-8"))

    def call(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        self._msg_id += 1
        cid = self._msg_id
        msg = json.dumps({"id": cid, "method": method, "params": params or {}})
        self._send_frame(0x1, msg.encode("utf-8"))
        while True:
            data = self._recv_message()
            if data.get("id") == cid:
                if "error" in data:
                    raise RuntimeError(f"CDP {method} error: {data['error']}")
                return data.get("result") or {}


def _launch_headless_chrome(chrome_bin: str, profile_dir: Path) -> Tuple[subprocess.Popen, int]:
    cmd = [
        chrome_bin,
        "--headless=new",
        "--no-sandbox",
        "--disable-gpu",
        "--disable-dev-shm-usage",
        "--hide-scrollbars",
        "--remote-debugging-port=0",
        f"--user-data-dir={profile_dir}",
        "about:blank",
    ]
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    port_file = profile_dir / "DevToolsActivePort"
    deadline = time.monotonic() + 12.0
    port = 0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"Headless Chrome exited early with code {proc.returncode}")
        if port_file.is_file():
            lines = port_file.read_text(encoding="utf-8", errors="replace").splitlines()
            if lines and lines[0].strip().isdigit():
                port = int(lines[0].strip())
                break
        time.sleep(0.05)
    if not port:
        proc.terminate()
        raise RuntimeError("Timed out waiting for Chrome DevToolsActivePort")
    return proc, port


def _wait_for_page_ws(port: int, timeout: float = 10.0) -> str:
    deadline = time.monotonic() + timeout
    url = f"http://127.0.0.1:{port}/json/list"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2.0) as resp:
                targets = json.loads(resp.read().decode("utf-8"))
                for t in targets:
                    if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                        return t["webSocketDebuggerUrl"]
        except Exception:
            pass
        time.sleep(0.08)
    raise RuntimeError("Timed out waiting for Chrome page target")


def capture_url_regions(
    targets: List[Dict[str, Any]],
    chrome_bin: Optional[str] = None,
) -> List[Path]:
    """
    Captures screenshots for a list of targets:
    [{"url": "http://...", "out": Path(...), "selector": ".hero" (optional), "pad": 12, "width": 1440, "height": 900, "full_page": False}]
    """
    resolved_chrome = chrome_bin or find_chrome_binary()
    if not resolved_chrome:
        raise RuntimeError(
            "Headless Chrome/Chromium binary not found. Install google-chrome/chromium or provide pre-rendered PNGs."
        )

    saved: List[Path] = []
    with tempfile.TemporaryDirectory(prefix="bw_chrome_cap_") as tmpdir:
        proc, port = _launch_headless_chrome(resolved_chrome, Path(tmpdir))
        client: Optional[_MinimalCdpClient] = None
        try:
            ws_url = _wait_for_page_ws(port)
            client = _MinimalCdpClient(ws_url, timeout=25.0)
            client.call("Page.enable")
            client.call("Runtime.enable")

            for spec in targets:
                width = int(spec.get("width", 1440))
                height = int(spec.get("height", 900))
                dpr = float(spec.get("scale", 1.0))
                client.call(
                    "Emulation.setDeviceMetricsOverride",
                    {
                        "width": width,
                        "height": height,
                        "deviceScaleFactor": dpr,
                        "mobile": False,
                    },
                )
                client.call("Page.navigate", {"url": spec["url"]})

                # Wait for DOM + fonts + images
                ready_expr = """
                (async () => {
                  const deadline = Date.now() + 8000;
                  while (document.readyState !== 'complete' && Date.now() < deadline) {
                    await new Promise(r => setTimeout(r, 40));
                  }
                  if (document.fonts && document.fonts.ready) {
                    try { await Promise.race([document.fonts.ready, new Promise(r => setTimeout(r, 1500))]); } catch (_) {}
                  }
                  const imgs = Array.from(document.images || []);
                  await Promise.all(imgs.map(img => {
                    if (img.complete) return Promise.resolve();
                    return new Promise(res => {
                      img.addEventListener('load', res, { once: true });
                      img.addEventListener('error', res, { once: true });
                      setTimeout(res, 2000);
                    });
                  }));
                  await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
                  return true;
                })()
                """
                client.call(
                    "Runtime.evaluate",
                    {"expression": ready_expr, "awaitPromise": True, "returnByValue": True},
                )

                shot_params: Dict[str, Any] = {"format": "png", "fromSurface": True}
                selector = str(spec.get("selector") or "").strip()
                pad = int(spec.get("pad", 0))
                full_page = bool(spec.get("full_page", False))

                if selector:
                    rect_expr = (
                        "(() => {"
                        f"const el = document.querySelector({json.dumps(selector)});"
                        "if (!el) return null;"
                        "const r = el.getBoundingClientRect();"
                        "const docW = Math.max(document.documentElement.clientWidth, document.documentElement.scrollWidth || 0);"
                        "return {x: r.left + window.scrollX, y: r.top + window.scrollY, w: r.width, h: r.height, docW: docW};"
                        "})()"
                    )
                    res = client.call(
                        "Runtime.evaluate",
                        {"expression": rect_expr, "returnByValue": True},
                    )
                    val = (res.get("result") or {}).get("value")
                    if not val or val.get("w", 0) <= 0 or val.get("h", 0) <= 0:
                        raise RuntimeError(f"Selector {selector!r} not found or empty on {spec['url']}")
                    clip_x = max(0.0, float(val["x"]) - pad)
                    clip_y = max(0.0, float(val["y"]) - pad)
                    doc_w = max(float(width), float(val.get("docW") or width))
                    raw_w = float(val["w"]) + (2 * pad if float(val["x"]) > 0 else pad)
                    clip_w = max(1.0, min(doc_w - clip_x, raw_w))
                    clip_h = max(1.0, float(val["h"]) + 2 * pad)
                    shot_params["captureBeyondViewport"] = True
                    shot_params["clip"] = {
                        "x": clip_x,
                        "y": clip_y,
                        "width": clip_w,
                        "height": clip_h,
                        "scale": 1,
                    }
                elif full_page:
                    dim_res = client.call(
                        "Runtime.evaluate",
                        {
                            "expression": "({w: document.documentElement.scrollWidth, h: document.documentElement.scrollHeight})",
                            "returnByValue": True,
                        },
                    )
                    dims = (dim_res.get("result") or {}).get("value") or {"w": width, "h": height}
                    shot_params["captureBeyondViewport"] = True
                    shot_params["clip"] = {
                        "x": 0,
                        "y": 0,
                        "width": float(dims.get("w", width)),
                        "height": float(dims.get("h", height)),
                        "scale": 1,
                    }

                shot = client.call("Page.captureScreenshot", shot_params)
                png_bytes = base64.b64decode(shot["data"])
                out_path = Path(spec["out"]).resolve()
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(png_bytes)
                saved.append(out_path)
        finally:
            if client is not None:
                client.close()
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
    return saved


def capture_website_sections(
    website_dir: Path,
    out_dir: Path,
    phase: str,
    sections: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """
    Captures `phase` ('before' or 'after') PNGs for each section spec into `out_dir`.
    Returns list of metadata dicts with saved PNG paths.
    """
    if phase not in ("before", "after"):
        raise ValueError("phase must be 'before' or 'after'")
    specs = sections or DEFAULT_SECTIONS
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    results: List[Dict[str, Any]] = []
    with _WebsitePreviewServer(website_dir) as srv:
        targets = []
        for spec in specs:
            sid = str(spec["id"])
            page = str(spec.get("page") or "/")
            if not page.startswith("/"):
                page = "/" + page
            out_file = out_dir / f"{sid}_{phase}.png"
            targets.append(
                {
                    "url": f"{srv.base_url}{page}",
                    "out": out_file,
                    "selector": spec.get("selector", ""),
                    "pad": spec.get("pad", 12),
                    "width": spec.get("width", 1440),
                    "height": spec.get("height", 900),
                    "full_page": spec.get("full_page", False),
                }
            )
            results.append(
                {
                    "id": sid,
                    "title": spec.get("title", sid),
                    "page": page,
                    "image_path": str(out_file),
                }
            )
        capture_url_regions(targets)
    return results


def pair_diff_directory(diff_dir: Path, preview_prefix: str = "/preview") -> List[Dict[str, Any]]:
    """
    Discovers `*_before.png` + `*_after.png` (or `before/*.png` + `after/*.png`) pairs
    inside `diff_dir` and returns ready-to-use `sections` entries for release_dashboard.py.
    """
    diff_dir = Path(diff_dir)
    if not diff_dir.is_dir():
        return []

    pairs: Dict[str, Dict[str, Path]] = {}
    for img_path in sorted(diff_dir.iterdir()):
        if not img_path.is_file() or img_path.suffix.lower() not in (".png", ".webp", ".jpg", ".jpeg"):
            continue
        stem = img_path.stem
        if stem.endswith("_before"):
            sid = stem[: -len("_before")]
            pairs.setdefault(sid, {})["before"] = img_path
        elif stem.endswith("_after"):
            sid = stem[: -len("_after")]
            pairs.setdefault(sid, {})["after"] = img_path

    before_sub = diff_dir / "before"
    after_sub = diff_dir / "after"
    if before_sub.is_dir() and after_sub.is_dir():
        for img_path in sorted(before_sub.iterdir()):
            if img_path.is_file() and img_path.suffix.lower() in (".png", ".webp", ".jpg", ".jpeg"):
                cand_after = after_sub / img_path.name
                if cand_after.is_file():
                    pairs.setdefault(img_path.stem, {})["before"] = img_path
                    pairs[img_path.stem]["after"] = cand_after

    meta_by_id = {s["id"]: s for s in DEFAULT_SECTIONS}
    sections: List[Dict[str, Any]] = []
    for sid, sides in pairs.items():
        if "before" not in sides or "after" not in sides:
            continue
        meta = meta_by_id.get(sid, {})
        page = str(meta.get("page") or "")
        page_url = f"{preview_prefix}{page}" if page else ""
        sections.append(
            {
                "id": sid,
                "title": meta.get("title") or sid.replace("_", " ").title(),
                "description": f"Section comparison: {sides['before'].name} vs {sides['after'].name}",
                "page_url": page_url,
                "before_image": str(sides["before"].resolve()),
                "after_image": str(sides["after"].resolve()),
                "before_label": "Before",
                "after_label": "After",
                "initial_split": 50,
            }
        )
    return sections


def main() -> None:
    parser = argparse.ArgumentParser(description="Capture website section before/after PNGs for release dashboard.")
    parser.add_argument("--website-dir", default="website", help="Path to website directory")
    parser.add_argument(
        "--out-dir",
        default=".dev_workspace/website_redesign_diff",
        help="Directory for captured *_before.png / *_after.png files",
    )
    parser.add_argument("--phase", choices=["before", "after"], required=True, help="Capture phase")
    parser.add_argument("--config", default="", help="Optional JSON file with custom sections array")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    website_dir = Path(args.website_dir)
    if not website_dir.is_absolute():
        website_dir = repo_root / website_dir
    out_dir = Path(args.out_dir)
    if not out_dir.is_absolute():
        out_dir = repo_root / out_dir

    custom_sections = None
    if args.config:
        cfg_path = Path(args.config)
        if not cfg_path.is_absolute():
            cfg_path = repo_root / cfg_path
        raw_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        custom_sections = raw_cfg.get("sections") if isinstance(raw_cfg, dict) else raw_cfg

    captured = capture_website_sections(website_dir, out_dir, args.phase, custom_sections)
    print(f"Captured {len(captured)} '{args.phase}' section(s) into {out_dir}:")
    for item in captured:
        print(f"  - {item['id']}: {item['image_path']}")


if __name__ == "__main__":
    main()
