#!/usr/bin/env python3
"""Unified iOS real-device connect, WDA keep-alive, browse, and screenshot CLI (Python 3 stdlib only)."""

from __future__ import annotations

import argparse
import base64
import binascii
import errno
import http.client
import json
import math
import os
import platform
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable


DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8100
DEFAULT_DEVELOPER_DIR = "/Applications/Xcode.app/Contents/Developer"
GO_IOS_INSTALL_CMD = "npm install -g --allow-scripts=go-ios go-ios"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

_LOCKED_STRONG_RE = re.compile(
    r"\b(?:device\s+is\s+locked|passcode|unlock\s+(?:the\s+)?device|screen\s+is\s+locked|springboard\s+is\s+locked)\b"
)
_LOCKED_WORD_RE = re.compile(r"\blocked\b")
_SESSION_INVALID_RE = re.compile(
    r"\b(?:invalid\s+session\s+id|session\s+does\s+not\s+exist|no\s+such\s+session|session\s+is\s+not\s+started)\b"
)


def is_macos() -> bool:
    return sys.platform == "darwin"


def is_local_host(host: str | None) -> bool:
    if not host:
        return False
    return host.strip().lower().strip("[]") in {"127.0.0.1", "localhost", "::1"}


def format_host_for_url(host: str) -> str:
    clean = host.strip().strip("[]")
    if ":" in clean:
        return f"[{clean}]"
    return clean


def redact_url(raw_url: str) -> str:
    try:
        parsed = urllib.parse.urlparse(raw_url)
    except ValueError:
        return "<invalid-url>"
    if not parsed.scheme or not parsed.hostname:
        return "<redacted-url>"
    host = format_host_for_url(parsed.hostname)
    try:
        port = parsed.port
    except ValueError:
        port = None
    netloc = f"{host}:{port}" if port is not None else host
    path = parsed.path or ""
    if path in ("", "/"):
        safe_path = ""
    elif path == "/status":
        safe_path = "/status"
    else:
        safe_path = "/<redacted>"
    return f"{parsed.scheme}://{netloc}{safe_path}"


def sanitize_text(text: str, raw_url: str = "") -> str:
    if not text:
        return ""
    out = text
    if raw_url:
        safe = redact_url(raw_url)
        out = out.replace(raw_url.rstrip("/"), safe).replace(raw_url, safe)
        try:
            parsed = urllib.parse.urlparse(raw_url)
            if parsed.path and parsed.path not in ("", "/", "/status"):
                p_clean = parsed.path.rstrip("/")
                if p_clean and p_clean != "/status":
                    out = out.replace(p_clean, "/<redacted>")
            if parsed.username:
                out = out.replace(parsed.username, "<user>")
            if parsed.password:
                out = out.replace(parsed.password, "<pass>")
            if parsed.query:
                out = out.replace(parsed.query, "<redacted>")
        except ValueError:
            pass
    # Strip embedded URL userinfo/query/fragment if echoed back by urllib/proxy errors
    out = re.sub(r"(https?://)([^/\s@]+)@([^\s/]+)", r"\1\3", out)
    out = re.sub(r"(https?://[^\s?#]+)\?[^\s#]*", r"\1?<redacted>", out)
    out = re.sub(r"(https?://[^\s#]+)#[^\s]*", r"\1#<redacted>", out)
    return out


def sanitize_obj(obj: Any, raw_url: str = "") -> Any:
    if isinstance(obj, str):
        return sanitize_text(obj, raw_url)
    if isinstance(obj, list):
        return [sanitize_obj(item, raw_url) for item in obj]
    if isinstance(obj, dict):
        return {k: sanitize_obj(v, raw_url) for k, v in obj.items()}
    return obj


def is_command_line_tools_only(developer_dir: str | None) -> bool:
    if not developer_dir:
        return False
    return "CommandLineTools" in developer_dir


def resolve_wda_target(args: argparse.Namespace) -> tuple[str, str, int, bool]:
    raw_url = getattr(args, "wda_url", None)
    if raw_url:
        normalized = raw_url.strip().rstrip("/")
        if "://" not in normalized:
            normalized = "http://" + normalized
        parsed = urllib.parse.urlparse(normalized)
        host = parsed.hostname or DEFAULT_HOST
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        return normalized, host, port, is_local_host(host)
    host = str(getattr(args, "host", DEFAULT_HOST)).strip().strip("[]")
    port = int(getattr(args, "port", DEFAULT_PORT))
    base_url = f"http://{format_host_for_url(host)}:{port}"
    return base_url, host, port, is_local_host(host)


def open_url(request: urllib.request.Request, url: str, timeout: float) -> Any:
    hostname = urllib.parse.urlparse(url).hostname
    if is_local_host(hostname):
        return _LOCAL_OPENER.open(request, timeout=timeout)
    return urllib.request.urlopen(request, timeout=timeout)


def tail_log(log_path: Path, lines: int = 8) -> list[str]:
    if not log_path.exists():
        return []
    try:
        content = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        return [line.strip() for line in content[-lines:] if line.strip()]
    except OSError:
        return []


def build_go_ios_hint(env: dict[str, str]) -> str:
    npm_bin = shutil.which("npm", path=env.get("PATH"))
    if npm_bin:
        return f"缺少 go-ios (ios 命令)，请执行：{GO_IOS_INSTALL_CMD}"
    return (
        "缺少 go-ios (ios 命令)，且未检测到 Node.js / npm；"
        f"请先安装 Node.js（如 brew install node），再执行：{GO_IOS_INSTALL_CMD}"
    )


def build_env(developer_dir: str | None = None) -> dict[str, str]:
    env = os.environ.copy()
    extra_paths = [
        str(Path.home() / ".npm-global" / "bin"),
        "/opt/homebrew/bin",
        "/usr/local/bin",
        str(Path.home() / ".local" / "bin"),
    ]
    current = env.get("PATH", "")
    env["PATH"] = ":".join([p for p in extra_paths if p] + ([current] if current else []))
    if developer_dir:
        env["DEVELOPER_DIR"] = developer_dir
    elif "DEVELOPER_DIR" not in env:
        candidates = [Path(DEFAULT_DEVELOPER_DIR)] + sorted(
            Path("/Applications").glob("Xcode*.app/Contents/Developer")
        )
        for cand in candidates:
            if cand.exists():
                env["DEVELOPER_DIR"] = str(cand)
                break
    return env


def run_cmd(cmd: list[str], env: dict[str, str], timeout: int = 15) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            cmd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
        )
        return proc.returncode, proc.stdout.strip()
    except subprocess.TimeoutExpired:
        return 124, f"timeout after {timeout}s"
    except FileNotFoundError as exc:
        return 127, str(exc)


def find_ios_bin(env: dict[str, str]) -> str | None:
    return shutil.which("ios", path=env.get("PATH"))


def get_forward_processes(port: int, device_port: int | None = None) -> list[dict[str, Any]]:
    rc, out = run_cmd(["ps", "-eo", "pid=,command="], os.environ.copy(), timeout=5)
    if rc != 0 or not out.strip():
        return []
    matches: list[dict[str, Any]] = []
    port_s = str(port)
    dev_port_s = str(device_port) if device_port is not None else None
    for line in out.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        parts = stripped.split(None, 1)
        if len(parts) < 2:
            continue
        pid_str, cmdline = parts
        try:
            pid = int(pid_str)
        except ValueError:
            continue
        try:
            tokens = shlex.split(cmdline)
        except ValueError:
            continue
        if len(tokens) < 4:
            continue
        if Path(tokens[0]).name != "ios":
            continue
        if tokens[1] != "forward" or tokens[2] != port_s:
            continue
        if dev_port_s is not None and tokens[3] != dev_port_s:
            continue
        udid: str | None = None
        i = 4
        while i < len(tokens):
            tok = tokens[i]
            if tok.startswith("--udid="):
                udid = tok.split("=", 1)[1].strip() or None
                break
            if tok == "--udid" and i + 1 < len(tokens):
                udid = tokens[i + 1].strip() or None
                break
            i += 1
        matches.append({"pid": pid, "udid": udid, "device_port": tokens[3], "cmd": cmdline})
    return matches


def is_tcp_port_free(host: str, port: int, timeout: float = 0.25) -> bool:
    clean_host = host.strip().strip("[]")
    try:
        with socket.create_connection((clean_host, port), timeout=timeout):
            return False
    except OSError as exc:
        return isinstance(exc, ConnectionRefusedError) or getattr(exc, "errno", None) == errno.ECONNREFUSED
def is_forward_running(port: int, udid: str | None = None, device_port: int | None = None) -> bool:
    procs = get_forward_processes(port, device_port=device_port)
    if not procs:
        return False
    if not udid:
        return True
    return any(p["udid"] == udid for p in procs)


def check_forward_udid_conflict(
    port: int,
    target_udid: str | None,
    device_port: int | None = None,
) -> dict[str, Any] | None:
    procs = get_forward_processes(port)
    if not procs or not target_udid:
        return None
    dev_port_s = str(device_port) if device_port is not None else None
    mismatched = [
        p
        for p in procs
        if p["udid"] != target_udid or (dev_port_s is not None and p.get("device_port") != dev_port_s)
    ]
    if not mismatched:
        return None
    found_udids = sorted({p["udid"] or "<unspecified>" for p in mismatched})
    found_ports = sorted({str(p.get("device_port") or "?") for p in mismatched})
    return {
        "conflict": True,
        "port": port,
        "device_port": device_port,
        "target_udid": target_udid,
        "found_udids": found_udids,
        "found_device_ports": found_ports,
        "pids": [p["pid"] for p in mismatched],
    }


def _connection_rank(conn_type: str) -> int:
    c = (conn_type or "").strip().lower()
    if c == "usb":
        return 0
    if c == "network":
        return 1
    return 2


def list_device_details_go_ios(ios_bin: str, env: dict[str, str]) -> list[dict[str, Any]]:
    rc, out = run_cmd([ios_bin, "list", "--details"], env, timeout=10)
    devices: list[dict[str, Any]] = []
    if rc == 0:
        for line in reversed(out.splitlines()):
            line = line.strip()
            if line.startswith("{") and "deviceList" in line:
                try:
                    raw_list = json.loads(line).get("deviceList", []) or []
                    if isinstance(raw_list, list):
                        for item in raw_list:
                            if isinstance(item, dict) and item.get("Udid"):
                                devices.append(
                                    {
                                        "Udid": str(item["Udid"]),
                                        "ConnectionType": str(item.get("ConnectionType") or "Unknown"),
                                        "ProductType": str(item.get("ProductType") or ""),
                                        "ProductVersion": str(item.get("ProductVersion") or ""),
                                    }
                                )
                            elif isinstance(item, str) and item.strip():
                                devices.append(
                                    {
                                        "Udid": item.strip(),
                                        "ConnectionType": "Unknown",
                                        "ProductType": "",
                                        "ProductVersion": "",
                                    }
                                )
                        break
                except json.JSONDecodeError:
                    pass
    if not devices:
        rc2, out2 = run_cmd([ios_bin, "list"], env, timeout=10)
        if rc2 == 0:
            for line in reversed(out2.splitlines()):
                line = line.strip()
                if line.startswith("{") and "deviceList" in line:
                    try:
                        raw_list = json.loads(line).get("deviceList", []) or []
                        if isinstance(raw_list, list):
                            for item in raw_list:
                                if isinstance(item, str) and item.strip():
                                    devices.append(
                                        {
                                            "Udid": item.strip(),
                                            "ConnectionType": "Unknown",
                                            "ProductType": "",
                                            "ProductVersion": "",
                                        }
                                    )
                            break
                    except json.JSONDecodeError:
                        pass
    # Deduplicate by Udid keeping the highest-priority connection type (USB > Network > Unknown)
    by_udid: dict[str, dict[str, Any]] = {}
    for dev in devices:
        uid = dev["Udid"]
        prev = by_udid.get(uid)
        if prev is None or _connection_rank(dev["ConnectionType"]) < _connection_rank(prev["ConnectionType"]):
            by_udid[uid] = dev
    return sorted(
        by_udid.values(),
        key=lambda d: (_connection_rank(d["ConnectionType"]), d["Udid"]),
    )


def list_devices_go_ios(ios_bin: str, env: dict[str, str]) -> list[str]:
    return [d["Udid"] for d in list_device_details_go_ios(ios_bin, env)]


def parse_ver_tuple(ver_str: str | None) -> tuple[int, ...]:
    if not ver_str:
        return ()
    nums = re.findall(r"\d+", str(ver_str))
    return tuple(int(n) for n in nums[:3])


def find_installed_wda_apps(ios_bin: str, udid: str, env: dict[str, str], timeout: int = 8) -> dict[str, Any]:
    rc, out = run_cmd([ios_bin, "apps", f"--udid={udid}"], env, timeout=timeout)
    if rc != 0:
        return {"status": "failed", "apps": [], "error": f"ios apps 退出码 {rc}"}
    if not out or not out.strip():
        return {"status": "failed", "apps": [], "error": "ios apps 返回为空"}
    apps: Any = None
    lines = out.splitlines()
    for i, line in enumerate(lines):
        if line.lstrip().startswith("["):
            candidate_text = "\n".join(lines[i:])
            try:
                apps = json.loads(candidate_text)
                break
            except json.JSONDecodeError:
                try:
                    apps = json.loads(line.strip())
                    break
                except json.JSONDecodeError:
                    continue
    if not isinstance(apps, list):
        return {"status": "failed", "apps": [], "error": "ios apps 输出不是合法 JSON 数组"}
    found: set[str] = set()
    for item in apps:
        if not isinstance(item, dict):
            continue
        bid = str(item.get("CFBundleIdentifier") or "").strip()
        if not bid:
            continue
        bid_l = bid.lower()
        # Match actual WebDriverAgentRunner bundles only (avoid generic AppUITests.xctrunner or unrelated apps).
        if "webdriveragentrunner" in bid_l:
            found.add(bid)
    return {"status": "ok", "apps": sorted(found), "error": ""}


def _format_no_xcode_wake_advice(installed_wda_apps: list[str], target_udid: str | None) -> str:
    udid_arg = target_udid or "<UDID>"
    if len(installed_wda_apps) > 1:
        return (
            f"检测到多个疑似 WDA Runner（{', '.join(installed_wda_apps)}），请先确认要使用的那一个 Bundle ID，"
            f"再免 Xcode 执行 `ios tunnel start --userspace --udid={udid_arg}` 与 "
            "`ios runwda --bundleid=<选中ID> --testrunnerbundleid=<选中ID> "
            f"--xctestconfig=WebDriverAgentRunner.xctest --udid={udid_arg}`"
            "（签名是否过期需启动时验证；对外分享排障日志前请脱敏 UDID 与个人 Bundle ID）。"
        )
    app_id = installed_wda_apps[0]
    return (
        f"免 Xcode 临时唤醒（检测到手机装有 WDA：{app_id}，签名是否过期需启动时验证；免 sudo 方案已在 Intel macOS 15.8.3 + iOS 26.6.1 实测可行）："
        f"先在独立终端运行 `ios tunnel start --userspace --udid={udid_arg}`，"
        f"再运行 `ios runwda --bundleid={app_id} --testrunnerbundleid={app_id} "
        f"--xctestconfig=WebDriverAgentRunner.xctest --udid={udid_arg}`，"
        "随后执行本工具 `ensure` / `doctor`（对外分享诊断结果前请脱敏 UDID 与个人 Bundle ID）。"
    )


def _min_xcode_and_macos_for_ios(ios_v: tuple[int, ...]) -> tuple[tuple[int, int] | None, tuple[int, int] | None, bool]:
    """Return (min_xcode_major_minor, min_macos_major_minor, apple_silicon_only) for known iOS bands."""
    if not ios_v:
        return None, None, False
    major = ios_v[0]
    minor = ios_v[1] if len(ios_v) > 1 else 0
    if major >= 27:
        return (27, 0), (26, 6), True
    if major == 26 and minor >= 6:
        return (26, 6), (26, 2), True
    if major == 26 and minor >= 4:
        return (26, 4), (26, 2), False
    if major == 26:
        return (26, 0), (15, 6), False
    if major == 18:
        return (16, 0), (14, 5), False
    return None, None, False


def assess_host_compatibility(
    host_arch: str,
    macos_version: str,
    xcode_version: str | None,
    dev_dir: str | None,
    target_ios_version: str | None,
    installed_wda_apps: list[str],
    target_udid: str | None = None,
    wda_probe_status: str = "ok",
) -> dict[str, Any]:
    arch_l = (host_arch or "").strip().lower()
    is_intel = arch_l in {"x86_64", "i386"}
    mac_v = parse_ver_tuple(macos_version)
    ios_v = parse_ver_tuple(target_ios_version)
    xc_v = parse_ver_tuple(xcode_version)
    has_full_xcode = bool(xcode_version and xc_v)

    shared_mac_advice = (
        "团队共享方案（推荐）：在已安装匹配版本 Xcode 的 Apple Silicon Mac 上挂载真机并启动 WDA，"
        "本机直接通过 `--wda-url http://<测试机IP>:8100` 远程浏览与截图，完全免装 Xcode。"
    )
    upgrade_hw_advice = (
        "单机长期方案：如需在本机独立编译签名与每 7 天续签 WDA，请改用 Apple Silicon（M 系列）+ 匹配新版 macOS 的 Mac。"
    )

    if not ios_v:
        advice = []
        if installed_wda_apps:
            advice.append(_format_no_xcode_wake_advice(installed_wda_apps, target_udid))
        advice.append(shared_mac_advice)
        return {
            "status": "unknown",
            "compatible": None,
            "blocker": "",
            "do_not_install_xcode": False,
            "summary": "暂未获取到目标真机 iOS 版本，无法评估宿主机与 Xcode 是否兼容；请先完成 go-ios 安装与 USB 设备探测，暂不建议直接安装 Xcode。",
            "advice": advice,
        }

    min_xc, min_mac, arm_only = _min_xcode_and_macos_for_ios(ios_v)
    xc_mm = (xc_v[0], xc_v[1] if len(xc_v) > 1 else 0) if has_full_xcode else None
    mac_mm = (mac_v[0], mac_v[1] if len(mac_v) > 1 else 0) if mac_v else None
    missing_matching_xcode = (not has_full_xcode) or (min_xc is not None and xc_mm is not None and xc_mm < min_xc)

    # Rule 1: Intel Mac trying to satisfy an Apple-Silicon-only Xcode requirement
    if is_intel and arm_only and missing_matching_xcode:
        advice = []
        if installed_wda_apps:
            advice.append(_format_no_xcode_wake_advice(installed_wda_apps, target_udid))
        elif wda_probe_status == "failed":
            advice.append("暂未能读取手机已装 WDA 列表；若手机此前已装过未过期的 WebDriverAgentRunner，仍可尝试免 Xcode 的 `go-ios` 方案唤醒。")
        advice.append(shared_mac_advice)
        advice.append(upgrade_hw_advice)
        return {
            "status": "incompatible",
            "compatible": False,
            "blocker": "host_incompatible_with_ios",
            "do_not_install_xcode": True,
            "summary": (
                f"当前本机为 Intel ({host_arch}) + macOS {macos_version or '未知'}，而目标真机为 iOS {target_ios_version}。"
                f"驱动该版本所需的 Xcode {min_xc[0]}.{min_xc[1]}+ 已要求 Apple Silicon / macOS {min_mac[0]}.{min_mac[1]}+，"
                "App Store 最新版无法安装，请勿盲目下载 10GB+ 不兼容的旧版 Xcode。"
            ),
            "advice": advice,
        }

    # Rule 2: macOS version below minimum required by target iOS's matching Xcode
    if min_mac is not None and mac_mm is not None and mac_mm < min_mac and missing_matching_xcode:
        advice = []
        if installed_wda_apps:
            advice.append(_format_no_xcode_wake_advice(installed_wda_apps, target_udid))
        elif wda_probe_status == "failed":
            advice.append("暂未能读取手机已装 WDA 列表；若手机此前已装过未过期的 WebDriverAgentRunner，仍可尝试免 Xcode 的 `go-ios` 方案唤醒。")
        advice.append(shared_mac_advice)
        advice.append(f"若需本机独立编译签名，请先评估升级 macOS 至 {min_mac[0]}.{min_mac[1]}+（当前：{macos_version}），避免直接安装不兼容的 Xcode。")
        return {
            "status": "incompatible",
            "compatible": False,
            "blocker": "host_incompatible_with_ios",
            "do_not_install_xcode": True,
            "summary": (
                f"本机 macOS {macos_version} 低于驱动 iOS {target_ios_version} 所需 Xcode（{min_xc[0]}.{min_xc[1]}+）的最低系统要求（macOS {min_mac[0]}.{min_mac[1]}+），"
                "直接去 App Store 安装会受阻或版本不匹配；请勿盲目下载不兼容的旧版 Xcode。"
            ),
            "advice": advice,
        }

    # Rule 3: Full Xcode installed but below mapped minimum version for target iOS
    if has_full_xcode and min_xc is not None and xc_mm is not None and xc_mm < min_xc:
        advice = []
        if installed_wda_apps:
            advice.append(_format_no_xcode_wake_advice(installed_wda_apps, target_udid))
        advice.append(
            f"目标真机 iOS {target_ios_version} 需 Xcode {min_xc[0]}.{min_xc[1]}+；"
            "如本机装有多份 Xcode，请用 `--developer-dir` 切换，否则建议升级 Xcode 或改连团队共享测试机。"
        )
        return {
            "status": "mismatch",
            "compatible": False,
            "blocker": "xcode_ios_version_mismatch",
            "do_not_install_xcode": False,
            "summary": f"本机已安装 {xcode_version}，低于目标真机 iOS {target_ios_version} 所需的最低版本（Xcode {min_xc[0]}.{min_xc[1]}+）。",
            "advice": advice,
        }

    # Rule 4: Host lacks full Xcode (CLT-only or none), and wasn't flagged incompatible
    if not has_full_xcode:
        advice = []
        if installed_wda_apps:
            advice.append(_format_no_xcode_wake_advice(installed_wda_apps, target_udid))
        if min_xc is None:
            return {
                "status": "unknown",
                "compatible": None,
                "blocker": "",
                "do_not_install_xcode": False,
                "summary": f"未检测到完整版 Xcode，且当前版本表未覆盖 iOS {target_ios_version}；请先确认对应 Xcode 支持矩阵后再决定是否安装。",
                "advice": advice + [shared_mac_advice],
            }
        if is_command_line_tools_only(dev_dir):
            summary = "仅检测到 Command Line Tools，缺少完整版 Xcode；本机架构与系统兼容，可按需安装完整版 Xcode。"
        else:
            summary = "未检测到完整版 Xcode；本机架构与系统兼容，可按需安装完整版 Xcode。"
        return {
            "status": "compatible",
            "compatible": True,
            "blocker": "",
            "do_not_install_xcode": False,
            "summary": summary,
            "advice": advice,
        }

    return {
        "status": "compatible" if min_xc is not None else "unknown",
        "compatible": True if min_xc is not None else None,
        "blocker": "",
        "do_not_install_xcode": False,
        "summary": f"宿主机环境兼容（{xcode_version}）。" if min_xc is not None else f"已检测到 {xcode_version}，但当前版本表未覆盖 iOS {target_ios_version}。",
        "advice": [],
    }


def format_device_list(devices: list[dict[str, Any]]) -> str:
    if not devices:
        return "无"
    parts = []
    for d in devices:
        extra = [x for x in (d.get("ConnectionType"), d.get("ProductType"), d.get("ProductVersion")) if x]
        parts.append(f"{d['Udid']} ({'/'.join(extra)})" if extra else d["Udid"])
    return "、".join(parts)


def get_codesign_count(env: dict[str, str]) -> int:
    rc, out = run_cmd(["security", "find-identity", "-v", "-p", "codesigning"], env, timeout=10)
    if rc != 0:
        return 0
    m = re.search(r"(\d+)\s+valid identities found", out)
    return int(m.group(1)) if m else 0


def start_forward(ios_bin: str, port: int, udid: str, env: dict[str, str], device_port: int = DEFAULT_PORT) -> dict[str, Any]:
    if is_forward_running(port, udid=udid, device_port=device_port):
        return {"started": False, "already_running": True, "alive": True}
    log_path = Path(f"/tmp/wda_forward_{port}.log")
    with log_path.open("ab") as logf:
        proc = subprocess.Popen(
            [ios_bin, "forward", str(port), str(device_port), f"--udid={udid}"],
            env=env,
            stdout=logf,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    time.sleep(1.5)
    exit_code = proc.poll()
    alive = exit_code is None
    info: dict[str, Any] = {
        "started": True,
        "already_running": False,
        "pid": proc.pid,
        "alive": alive,
        "log": str(log_path),
        "_proc": proc,
    }
    if not alive:
        info["exit_code"] = exit_code
        info["log_tail"] = tail_log(log_path)
    return info


class WDAError(RuntimeError):
    """Structured WDA error with localized message, blocker code, and actionable hint."""

    def __init__(
        self,
        message: str,
        hint: str = "",
        detail: str = "",
        status_code: int | None = None,
        session_invalid: bool = False,
        blocker: str = "",
        conn_refused: bool = False,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.detail = detail
        self.status_code = status_code
        self.session_invalid = session_invalid
        self.blocker = blocker
        self.conn_refused = conn_refused


def _is_connection_refused(exc: BaseException) -> bool:
    if isinstance(exc, ConnectionRefusedError):
        return True
    if isinstance(exc, OSError) and getattr(exc, "errno", None) == errno.ECONNREFUSED:
        return True
    if isinstance(exc, urllib.error.URLError) and isinstance(getattr(exc, "reason", None), BaseException):
        return _is_connection_refused(exc.reason)
    return False


def format_connection_hint(wda_url: str, is_local: bool = True) -> str:
    safe_url = redact_url(wda_url)
    if not is_local:
        return (
            f"请确认远端 WDA 服务（{safe_url}）已启动、端口已放行防火墙，"
            "且当前机器与目标 Mac 网络可达。排查完毕后可先执行 doctor 复核。"
        )
    return (
        "请确认：1) macOS 已通过 USB 连接 iPhone 并解锁屏幕；"
        "2) 真机上的 WebDriverAgent 已运行（若未装好或已过期请先运行 doctor 查看本机兼容性与务实建议，勿盲目安装不兼容 Xcode）；"
        "3) 本机 8100 端口转发已开启（可直接执行 ensure 自动拉起 go-ios 转发，或先运行 doctor 体检）。"
        f"若连接共享测试机，请用 --wda-url 指定远端地址（当前：{safe_url}）。"
    )


def parse_wda_http_error(exc: urllib.error.HTTPError, wda_url: str, is_local: bool = True) -> WDAError:
    body = ""
    try:
        body = exc.read().decode("utf-8", errors="replace")
    except Exception:
        body = ""
    wda_err = ""
    wda_msg = ""
    try:
        payload = json.loads(body) if body else {}
        if isinstance(payload, dict):
            val = payload.get("value")
            if isinstance(val, dict):
                wda_err = str(val.get("error") or "").strip()
                wda_msg = str(val.get("message") or "").strip()
    except json.JSONDecodeError:
        pass
    raw_detail = wda_msg or wda_err or body.strip() or str(exc)
    detail = sanitize_text(raw_detail, wda_url)[:300]
    err_lower = wda_err.lower()
    structured_text = f"{wda_err} {wda_msg}".lower()
    combined = f"{wda_err} {wda_msg} {body[:500]}".lower()

    if _LOCKED_STRONG_RE.search(combined) or (
        err_lower in {"unknown error", "session not created"} and _LOCKED_WORD_RE.search(structured_text)
    ):
        return WDAError(
            message="iPhone 可能处于锁屏状态，无法执行界面操作",
            hint="请先手动点亮并解锁 iPhone 屏幕，再重新执行命令。",
            detail=detail,
            status_code=exc.code,
            blocker="device_locked",
        )
    if err_lower == "invalid session id" or _SESSION_INVALID_RE.search(structured_text):
        return WDAError(
            message="WDA 会话已失效且自动重建失败",
            hint="请确认 WDA 服务仍在运行，或先执行 doctor 自检后重试。",
            detail=detail,
            status_code=exc.code,
            session_invalid=True,
            blocker="session_invalid",
        )
    return WDAError(
        message=f"WDA 接口返回异常（HTTP {exc.code}）",
        hint=format_connection_hint(wda_url, is_local=is_local),
        detail=detail,
        status_code=exc.code,
    )


def parse_window_size(res: dict[str, Any], raw_url: str = "") -> tuple[int, int]:
    val = res.get("value")
    if not isinstance(val, dict):
        raise WDAError(
            message="WDA 未返回有效的屏幕尺寸",
            hint="请确认手机已解锁且 WDA 会话正常，再执行 doctor 自检。",
            detail=sanitize_text(str(res), raw_url)[:200],
            blocker="invalid_window_size",
        )
    raw_w = val.get("width")
    raw_h = val.get("height")
    if isinstance(raw_w, bool) or isinstance(raw_h, bool) or raw_w is None or raw_h is None:
        raise WDAError(
            message="WDA 返回的屏幕尺寸字段缺失或无效",
            hint="请确认手机已解锁且 WDA 会话正常，再执行 doctor 自检。",
            detail=sanitize_text(str(val), raw_url)[:200],
            blocker="invalid_window_size",
        )
    try:
        fw = float(raw_w)
        fh = float(raw_h)
        if not (math.isfinite(fw) and math.isfinite(fh)):
            raise ValueError("non-finite window size")
        w = int(fw)
        h = int(fh)
    except (TypeError, ValueError, OverflowError) as exc:
        raise WDAError(
            message="WDA 返回的屏幕尺寸无法解析为有限正整数",
            hint="请确认手机已解锁且 WDA 会话正常，再执行 doctor 自检。",
            detail=sanitize_text(str(val), raw_url)[:200],
            blocker="invalid_window_size",
        ) from exc
    if w <= 0 or h <= 0:
        raise WDAError(
            message=f"WDA 返回了无效的屏幕尺寸（{w}×{h}）",
            hint="请确认手机已解锁且处于正常界面后重试。",
            detail=sanitize_text(str(val), raw_url)[:200],
            blocker="invalid_window_size",
        )
    return w, h


def probe_wda_status(base_url: str, timeout: float = 3.0) -> dict[str, Any]:
    raw_url = f"{base_url.rstrip('/')}/status"
    safe_url = redact_url(raw_url)
    try:
        req = urllib.request.Request(raw_url, method="GET")
        with open_url(req, raw_url, timeout=timeout) as resp:
            raw_body = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw_body)
        if not isinstance(data, dict):
            return {
                "url": safe_url,
                "reachable": False,
                "ready": False,
                "error": "WDA /status 返回的不是合法 JSON 对象",
            }
        val = data.get("value") if isinstance(data.get("value"), dict) else {}
        ready = bool(val.get("ready")) or val.get("state") == "success"
        return {
            "url": safe_url,
            "reachable": True,
            "ready": ready,
            "session_id": data.get("sessionId"),
            "os": sanitize_obj(val.get("os", {}), base_url),
            "device": sanitize_obj(val.get("device"), base_url),
            "ios": sanitize_obj(val.get("ios", {}), base_url),
            "message": sanitize_text(str(val.get("message") or ""), base_url) if val.get("message") is not None else None,
        }
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError, json.JSONDecodeError) as exc:
        return {
            "url": safe_url,
            "reachable": False,
            "ready": False,
            "error": sanitize_text(str(exc), base_url),
        }


def _strip_proc(info: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in info.items() if k != "_proc"}


def ensure_local_wda(
    host: str,
    port: int,
    udid: str | None = None,
    developer_dir: str | None = None,
    retries: int = 6,
    timeout: float = 3.0,
    base_url: str | None = None,
    device_port: int = DEFAULT_PORT,
) -> tuple[int, dict[str, Any]]:
    resolved_url = (base_url or f"http://{format_host_for_url(host)}:{port}").rstrip("/")
    local_target = is_local_host(host)
    probe_timeout = min(max(timeout, 0.1), 3.0)

    if not local_target and udid:
        return 7, {
            "ok": False,
            "blocker": "udid_unverifiable",
            "target_udid": udid,
            "hint": (
                f"远端共享 WDA（{redact_url(resolved_url)}）无法在本地校验 --udid {udid} 对应的设备身份；"
                "请确认远端测试机归属后去掉 --udid 重试，或在挂载真机的 Mac 本机执行。"
            ),
        }

    devices: list[dict[str, Any]] = []
    target_udid = udid
    env: dict[str, str] | None = None
    ios_bin: str | None = None

    if local_target and is_macos():
        env = build_env(developer_dir)
        ios_bin = find_ios_bin(env)
        if ios_bin:
            devices = list_device_details_go_ios(ios_bin, env)
            udids = [d["Udid"] for d in devices]
            if not target_udid and udids:
                target_udid = udids[0]
        if target_udid:
            conflict = check_forward_udid_conflict(port, target_udid, device_port=device_port)
            if conflict:
                found = "、".join(conflict["found_udids"])
                found_ports = "、".join(conflict["found_device_ports"])
                return 7, {
                    "ok": False,
                    "blocker": "udid_mismatch",
                    "target_udid": target_udid,
                    "conflict": conflict,
                    "hint": (
                        f"端口 {port} 当前已转发到其他设备或手机端口（UDID: {found}，手机端口: {found_ports}，PID: {conflict['pids']}），"
                        f"与目标（UDID: {target_udid}，手机端口: {device_port}）不一致。请先停止旧转发进程，或使用 --port 8101 --device-port {device_port}。"
                    ),
                }
            # Decouple port ownership check from WDA /status ready state.
            procs = get_forward_processes(port, device_port=device_port)
            if not any(p["udid"] == target_udid for p in procs) and not is_tcp_port_free(host, port):
                return 7, {
                    "ok": False,
                    "blocker": "udid_mismatch",
                    "target_udid": target_udid,
                    "hint": (
                        f"端口 {port}（{host}）已被未知服务占用，且未检测到匹配目标设备 {target_udid}（手机端口 {device_port}）的 go-ios 转发进程，"
                        f"无法确认设备归属。请停止未知转发后重新运行 ensure，或使用 --port 8101 --device-port {device_port}。"
                    ),
                }
        elif not is_tcp_port_free(host, port):
            return 7, {
                "ok": False,
                "blocker": "udid_mismatch",
                "hint": (
                    f"未检测到在线设备，但端口 {port}（{host}）已有未知服务占用，无法确认归属设备或手机端口 {device_port}。"
                    f"请停止旧转发进程，或使用 --port 8101 --device-port {device_port}。"
                ),
            }

    wda_status = probe_wda_status(resolved_url, timeout=probe_timeout)
    if wda_status["ready"]:
        return 0, {"ok": True, "action": "already_ready", "target_udid": target_udid, "wda": wda_status}

    if not local_target:
        return 4, {
            "ok": False,
            "blocker": "remote_wda_unreachable",
            "wda": wda_status,
            "hint": format_connection_hint(resolved_url, is_local=False),
        }

    if not is_macos():
        return 5, {
            "ok": False,
            "blocker": "unsupported_os",
            "platform": sys.platform,
            "hint": (
                "本地 USB 真机保活仅支持 macOS（依赖完整版 Xcode、devicectl 与 macOS 钥匙串签名）。"
                "当前系统为非 macOS，请改用 Mac 宿主机，或通过 --wda-url 连接已就绪的远端共享 WDA 服务。"
            ),
        }

    if env is None:
        env = build_env(developer_dir)
    if ios_bin is None:
        ios_bin = find_ios_bin(env)
    if not ios_bin:
        return 2, {
            "ok": False,
            "blocker": "go_ios_missing",
            "npm_available": shutil.which("npm", path=env.get("PATH")) is not None,
            "hint": build_go_ios_hint(env),
        }

    if not devices:
        devices = list_device_details_go_ios(ios_bin, env)
    udids = [d["Udid"] for d in devices]
    if udid:
        if udid not in udids:
            return 3, {
                "ok": False,
                "blocker": "device_not_found",
                "target_udid": udid,
                "devices": devices,
                "hint": f"未检测到指定的设备 UDID（{udid}）。当前在线设备：{format_device_list(devices)}。",
            }
        target_udid = udid
    else:
        target_udid = udids[0] if udids else None

    if not target_udid:
        return 3, {
            "ok": False,
            "blocker": "device_not_found",
            "hint": "未检测到 USB iPhone，请检查数据线连接并解锁屏幕点击「信任此电脑」。",
        }

    conflict = check_forward_udid_conflict(port, target_udid, device_port=device_port)
    if conflict:
        found = "、".join(conflict["found_udids"])
        found_ports = "、".join(conflict["found_device_ports"])
        return 7, {
            "ok": False,
            "blocker": "udid_mismatch",
            "target_udid": target_udid,
            "conflict": conflict,
            "hint": (
                f"端口 {port} 当前已转发到其他设备或手机端口（UDID: {found}，手机端口: {found_ports}，PID: {conflict['pids']}），"
                f"与目标（UDID: {target_udid}，手机端口: {device_port}）不一致。请先停止旧转发进程，或改用 --port 8101 --device-port {device_port}。"
            ),
        }
    procs_before_start = get_forward_processes(port, device_port=device_port)
    if not any(p["udid"] == target_udid for p in procs_before_start) and not is_tcp_port_free(host, port):
        return 7, {
            "ok": False,
            "blocker": "udid_mismatch",
            "target_udid": target_udid,
            "hint": (
                f"端口 {port}（{host}）已被未知服务占用，且未检测到匹配目标设备 {target_udid}（手机端口 {device_port}）的 go-ios 转发进程，"
                f"无法确认设备归属。请停止未知转发后重新运行 ensure，或使用 --port 8101 --device-port {device_port}。"
            ),
        }

    fwd = start_forward(ios_bin, port, target_udid, env, device_port=device_port)
    proc = fwd.get("_proc")
    fwd_clean = _strip_proc(fwd)
    if not fwd_clean.get("alive", True):
        return 6, {
            "ok": False,
            "blocker": "forward_exited",
            "target_udid": target_udid,
            "forward": fwd_clean,
            "hint": (
                f"go-ios 端口转发启动后立即退出（exit_code={fwd_clean.get('exit_code')}）。"
                f"请检查端口 {port} 是否被占用或设备连接异常，详见转发日志 {fwd_clean.get('log')}。"
            ),
        }

    log_path = Path(fwd_clean.get("log", f"/tmp/wda_forward_{port}.log"))

    def _check_fwd_alive() -> tuple[int, dict[str, Any]] | None:
        if proc is not None:
            exit_code = proc.poll()
            if exit_code is not None:
                fwd_clean["alive"] = False
                fwd_clean["exit_code"] = exit_code
                fwd_clean["log_tail"] = tail_log(log_path)
                return 6, {
                    "ok": False,
                    "blocker": "forward_exited",
                    "target_udid": target_udid,
                    "forward": fwd_clean,
                    "hint": (
                        f"go-ios 端口转发已退出（exit_code={exit_code}）。"
                        f"请检查端口 {port} 冲突或 USB 连接状态，详见日志 {log_path}。"
                    ),
                }
        elif not is_forward_running(port, udid=target_udid, device_port=device_port):
            fwd_clean["alive"] = False
            fwd_clean["log_tail"] = tail_log(log_path)
            return 6, {
                "ok": False,
                "blocker": "forward_exited",
                "target_udid": target_udid,
                "forward": fwd_clean,
                "hint": (
                    f"复用的 go-ios 端口转发进程在探活期间已退出（端口 {port} → {device_port}）。"
                    f"请检查 USB 连接状态，详见日志 {log_path}。"
                ),
            }
        return None

    for _ in range(max(1, retries)):
        dead = _check_fwd_alive()
        if dead is not None:
            return dead
        wda_status = probe_wda_status(resolved_url, timeout=probe_timeout)
        if wda_status["ready"]:
            return 0, {
                "ok": True,
                "action": "forward_started_and_ready" if fwd_clean.get("started") else "ready_after_retry",
                "target_udid": target_udid,
                "forward": fwd_clean,
                "wda": wda_status,
            }
        time.sleep(1.5)

    dead = _check_fwd_alive()
    if dead is not None:
        return dead

    if not fwd_clean.get("log_tail"):
        fwd_clean["log_tail"] = tail_log(log_path)
    return 4, {
        "ok": False,
        "blocker": "wda_not_responding",
        "target_udid": target_udid,
        "forward": fwd_clean,
        "wda": wda_status,
        "hint": (
            "端口转发已启动但手机端 WDA 未响应：请先运行 `doctor` 查看本机兼容评估与手机已装 WDA 状态——"
            "1) 若手机已装未过期的 WebDriverAgentRunner，可用免 Xcode 的 `ios tunnel start --userspace` + `ios runwda` 唤醒；"
            "2) 若本机兼容 Xcode，请在 Xcode 对 WebDriverAgentRunner 执行一次 `Product → Test`；"
            "3) 若本机不兼容，请勿盲目装旧版 Xcode，改用 `--wda-url` 连接团队共享测试机（详见 references/setup.md）。"
        ),
    }


def resolve_safe_output_path(out_dir: Path, rel_file: Any) -> Path:
    if not isinstance(rel_file, str) or not rel_file.strip():
        raise ValueError("计划中的 file 字段必须为非空相对路径字符串")
    raw = rel_file.strip()
    if "\x00" in raw:
        raise ValueError("计划中的 file 字段包含非法空字符")
    if raw.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", raw):
        raise ValueError(f"禁止使用绝对路径输出文件：{raw}")
    parts = re.split(r"[/\\]+", raw)
    if any(p == ".." for p in parts):
        raise ValueError(f"禁止使用上级目录跳转路径（..）：{raw}")
    rel_path = Path(*[p for p in parts if p and p != "."])
    if not rel_path.parts:
        raise ValueError(f"无效的输出文件路径：{raw}")

    base = out_dir.resolve()
    manifest_resolved = (base / "manifest.json").resolve()
    if out_dir.is_symlink():
        raise ValueError("输出目录不允许为符号链接")
    if rel_path.parts[0].lower() == "manifest.json":
        raise ValueError("禁止将步骤输出文件命名为 manifest.json（不区分大小写）或放在其子目录下，以免冲突覆盖回执")

    current = base
    for part in rel_path.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"禁止通过符号链接写入输出文件：{raw}")
    resolved = current.resolve()
    if not resolved.is_relative_to(base) or resolved == base:
        raise ValueError(f"输出路径超出允许目录范围：{raw}")
    if resolved == manifest_resolved or (resolved.parent == base and resolved.name.lower() == "manifest.json"):
        raise ValueError("禁止将步骤输出文件命名为 manifest.json（以免覆盖回执）")
    return resolved


def atomic_write_bytes_safe(
    out_dir: Path,
    target_path: Path,
    data: bytes,
    check_out_dir_symlink: bool = True,
) -> None:
    if check_out_dir_symlink and out_dir.is_symlink():
        raise ValueError("输出目录不允许为符号链接，拒绝写入")
    if target_path.is_symlink():
        raise ValueError(f"目标文件为符号链接，拒绝覆盖写入：{target_path.name}")
    if target_path.is_dir():
        raise ValueError(f"目标路径被目录占用，无法写入：{target_path.name}")
    base = out_dir.resolve()
    target_path.parent.mkdir(parents=True, exist_ok=True)
    parent_resolved = target_path.parent.resolve()
    if not parent_resolved.is_relative_to(base):
        raise ValueError("目标父目录超出允许范围，拒绝写入")
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_kitt_", dir=str(parent_resolved))
    try:
        view = memoryview(data)
        total = 0
        while total < len(data):
            written = os.write(fd, view[total:])
            if written <= 0:
                raise OSError("写入文件返回 0 字节，可能磁盘已满")
            total += written
        os.fsync(fd)
        os.close(fd)
        fd = -1
        # Re-check directory/symlink right before atomic rename; rename breaks any pre-existing hard link safely.
        if (check_out_dir_symlink and out_dir.is_symlink()) or target_path.is_symlink() or target_path.is_dir():
            raise ValueError(f"目标路径状态异常，拒绝覆盖写入：{target_path.name}")
        os.replace(tmp_name, str(target_path))
        tmp_name = ""
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def write_manifest_safe(out_dir: Path, manifest: dict[str, Any]) -> Path:
    manifest_path = out_dir / "manifest.json"
    payload = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    atomic_write_bytes_safe(out_dir, manifest_path, payload)
    return manifest_path


class WDAClient:
    def __init__(
        self,
        base_url: str = f"http://{DEFAULT_HOST}:{DEFAULT_PORT}",
        timeout: float = 20.0,
        auto_ensure_fn: Callable[[], None] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.safe_url = redact_url(self.base_url)
        self.timeout = max(0.1, float(timeout))
        self.session_id: str | None = None
        self.auto_ensure_fn = auto_ensure_fn
        self._in_auto_ensure = False
        self._is_local = is_local_host(urllib.parse.urlparse(self.base_url).hostname)

    def _run_with_auto_ensure(
        self,
        fn: Callable[[], Any],
        allow_on_any_disconnect: bool = True,
    ) -> Any:
        try:
            return fn()
        except WDAError as exc:
            can_retry_disconnect = allow_on_any_disconnect or exc.conn_refused
            if (
                exc.status_code is not None
                or exc.blocker != "wda_unreachable"
                or not can_retry_disconnect
                or self.auto_ensure_fn is None
                or self._in_auto_ensure
            ):
                raise
            self._in_auto_ensure = True
            try:
                self.auto_ensure_fn()
                return fn()
            finally:
                self._in_auto_ensure = False

    def req(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        url = self.base_url + path
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        eff_timeout = self.timeout if timeout is None else max(0.1, float(timeout))
        try:
            with open_url(request, url, timeout=eff_timeout) as resp:
                raw_text = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            raise parse_wda_http_error(exc, self.base_url, is_local=self._is_local) from exc
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
            raise WDAError(
                message=f"无法连接到 WDA 服务（{self.safe_url}）",
                hint=format_connection_hint(self.base_url, is_local=self._is_local),
                detail=sanitize_text(str(exc), self.base_url),
                blocker="wda_unreachable",
                conn_refused=_is_connection_refused(exc),
            ) from exc

        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise WDAError(
                message=f"WDA 返回了非 JSON 响应（{self.safe_url}）",
                hint="请确认目标地址确实是 WDA HTTP 服务（而非办公代理或错误端口）。",
                detail=sanitize_text(raw_text, self.base_url).strip()[:200],
                blocker="invalid_wda_response",
            ) from exc
        if not isinstance(payload, dict):
            raise WDAError(
                message=f"WDA 返回了非预期的数据结构（{self.safe_url}）",
                hint="请确认目标地址确实是 WDA HTTP 服务。",
                detail=sanitize_text(str(payload), self.base_url)[:200],
                blocker="invalid_wda_response",
            )
        return payload

    def req_with_session(
        self,
        method: str,
        path_template: str,
        body: dict[str, Any] | None = None,
        timeout: float | None = None,
        bundle_id: str | None = None,
        idempotent: bool = False,
    ) -> dict[str, Any]:
        # Only replay non-idempotent actions (tap/swipe/activate) on ConnectionRefused (never sent).
        def _do() -> dict[str, Any]:
            sid = self.ensure_session(bundle_id=bundle_id, allow_auto_ensure=False)
            try:
                return self.req(method, path_template.format(sid=sid), body=body, timeout=timeout)
            except WDAError as exc:
                if not exc.session_invalid:
                    raise
                self.session_id = None
                new_sid = self.ensure_session(bundle_id=bundle_id, force_new=True, allow_auto_ensure=False)
                return self.req(method, path_template.format(sid=new_sid), body=body, timeout=timeout)

        return self._run_with_auto_ensure(_do, allow_on_any_disconnect=idempotent)

    def status(self) -> dict[str, Any]:
        return self.req("GET", "/status", timeout=min(self.timeout, 5.0))

    def ensure_session(
        self,
        bundle_id: str | None = None,
        force_new: bool = False,
        allow_auto_ensure: bool = True,
    ) -> str:
        if self.session_id and not force_new:
            return self.session_id

        def _do() -> str:
            if not force_new:
                st = self.status()
                sid = st.get("sessionId")
                if sid:
                    self.session_id = str(sid)
                    return self.session_id
            caps: dict[str, Any] = {}
            if bundle_id:
                caps["bundleId"] = bundle_id
            res = self.req("POST", "/session", {"capabilities": {"alwaysMatch": caps}})
            sid = res.get("sessionId") or (
                res.get("value").get("sessionId") if isinstance(res.get("value"), dict) else None
            )
            if not sid:
                raise WDAError(
                    message="创建 WDA 会话失败",
                    hint="请先执行 doctor 自检确认 WDA 与真机屏幕状态正常。",
                    detail=sanitize_text(str(res), self.base_url)[:300],
                )
            self.session_id = str(sid)
            return self.session_id

        if not allow_auto_ensure:
            return str(_do())
        return str(self._run_with_auto_ensure(_do, allow_on_any_disconnect=True))

    def activate_app(self, bundle_id: str) -> None:
        self.req_with_session(
            "POST",
            "/session/{sid}/wda/apps/activate",
            {"bundleId": bundle_id},
            bundle_id=bundle_id,
            idempotent=False,
        )

    def window_size(self) -> tuple[int, int]:
        res = self.req_with_session("GET", "/session/{sid}/window/size", idempotent=True)
        return parse_window_size(res, raw_url=self.base_url)

    def source_xml(self) -> str:
        res = self.req_with_session("GET", "/session/{sid}/source", idempotent=True)
        val = res.get("value")
        if not isinstance(val, str) or not val.strip():
            raise WDAError(
                message="WDA 未返回有效的页面元素树 XML",
                hint="请确认手机已解锁且目标 App 处于前台，再重试 source。",
                detail=sanitize_text(str(res), self.base_url)[:200],
                blocker="invalid_xml",
            )
        return val

    def screenshot_bytes(self) -> bytes:
        res = self._run_with_auto_ensure(lambda: self.req("GET", "/screenshot"), allow_on_any_disconnect=True)
        b64 = res.get("value")
        if not isinstance(b64, str) or not b64.strip():
            raise WDAError(
                message="WDA 未返回有效截图数据",
                hint="请确认手机已解锁且处于亮屏状态，再重试 screenshot。",
                detail=sanitize_text(str(res), self.base_url)[:200],
                blocker="invalid_screenshot",
            )
        clean_b64 = "".join(b64.split())
        try:
            raw = base64.b64decode(clean_b64, validate=True)
        except (binascii.Error, ValueError, TypeError) as exc:
            raise WDAError(
                message="WDA 返回的截图 Base64 数据损坏",
                hint="请确认手机屏幕正常并重新截图。",
                detail=sanitize_text(str(exc), self.base_url),
                blocker="invalid_screenshot",
            ) from exc
        if len(raw) < len(PNG_SIGNATURE) or not raw.startswith(PNG_SIGNATURE):
            raise WDAError(
                message="WDA 返回的截图不是合法 PNG 图片",
                hint="请确认手机已解锁且 WDA 服务版本正常。",
                detail=f"bytes={len(raw)}",
                blocker="invalid_screenshot",
            )
        return raw

    def tap_xy(self, x: float, y: float) -> None:
        fx = float(x)
        fy = float(y)
        if not (math.isfinite(fx) and math.isfinite(fy)):
            raise ValueError(f"点击坐标必须为有限数值：x={x}, y={y}")
        self.req_with_session(
            "POST",
            "/session/{sid}/actions",
            {
                "actions": [
                    {
                        "type": "pointer",
                        "id": "finger1",
                        "parameters": {"pointerType": "touch"},
                        "actions": [
                            {"type": "pointerMove", "duration": 0, "x": int(round(fx)), "y": int(round(fy))},
                            {"type": "pointerDown", "button": 0},
                            {"type": "pause", "duration": 80},
                            {"type": "pointerUp", "button": 0},
                        ],
                    }
                ]
            },
        )

    def swipe_direction(self, direction: str) -> dict[str, int]:
        w, h = self.window_size()
        cx, cy = w // 2, h // 2
        if direction == "up":
            fx, fy, tx, ty = cx, int(h * 0.72), cx, int(h * 0.28)
        elif direction == "down":
            fx, fy, tx, ty = cx, int(h * 0.30), cx, int(h * 0.74)
        elif direction == "left":
            fx, fy, tx, ty = int(w * 0.82), cy, int(w * 0.18), cy
        elif direction == "right":
            fx, fy, tx, ty = int(w * 0.18), cy, int(w * 0.82), cy
        else:
            raise ValueError(f"不支持的滑动方向：{direction}")
        self.req_with_session(
            "POST",
            "/session/{sid}/wda/dragfromtoforduration",
            {"fromX": fx, "fromY": fy, "toX": tx, "toY": ty, "duration": 0.35},
        )
        return {"fromX": fx, "fromY": fy, "toX": tx, "toY": ty}


def parse_elements(xml_text: str) -> list[dict[str, Any]]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise WDAError(
            message="页面元素树 XML 解析失败",
            hint="请重试 source；若持续失败，请确认手机未处于过渡动画或重启 WDA。",
            detail=str(exc),
            blocker="invalid_xml",
        ) from exc
    items: list[dict[str, Any]] = []
    for elem in root.iter():
        a = elem.attrib
        visible = a.get("visible", "true") != "false"
        if not visible:
            continue
        label = (a.get("label") or "").strip()
        name = (a.get("name") or "").strip()
        if not label and not name:
            continue
        try:
            fx = float(a.get("x", "0"))
            fy = float(a.get("y", "0"))
            fw = float(a.get("width", "0"))
            fh = float(a.get("height", "0"))
            if not (math.isfinite(fx) and math.isfinite(fy) and math.isfinite(fw) and math.isfinite(fh)):
                continue
            x = int(fx)
            y = int(fy)
            w = int(fw)
            h = int(fh)
        except (ValueError, TypeError, OverflowError):
            continue
        if w <= 0 or h <= 0:
            continue
        items.append(
            {
                "type": elem.tag,
                "label": label,
                "name": name,
                "x": x,
                "y": y,
                "width": w,
                "height": h,
                "cx": x + w / 2.0,
                "cy": y + h / 2.0,
            }
        )
    return items


def find_element(
    xml_text: str,
    target: str,
    exact: bool = False,
    prefer_bottom: bool = False,
    window_height: int | None = None,
) -> dict[str, Any] | None:
    if not isinstance(target, str) or not target.strip():
        raise ValueError("目标标签 label 不能为空")
    needle = target.strip()
    elems = parse_elements(xml_text)

    def _matches(e: dict[str, Any]) -> bool:
        lbl = e["label"]
        nm = e["name"]
        if exact:
            return (bool(lbl) and lbl == needle) or (bool(nm) and nm == needle)
        return (bool(lbl) and needle in lbl) or (bool(nm) and needle in nm)

    if prefer_bottom:
        bottom_threshold = (window_height * 0.78) if (window_height and window_height > 0) else 720.0
        bottom_hits = [e for e in elems if e["cy"] >= bottom_threshold and _matches(e)]
        if bottom_hits:
            return sorted(bottom_hits, key=lambda d: (-d["cy"], d["width"] * d["height"]))[0]

    hits = [e for e in elems if _matches(e)]
    if not hits:
        return None
    hits.sort(
        key=lambda d: (
            0 if ((bool(d["label"]) and d["label"] == needle) or (bool(d["name"]) and d["name"] == needle)) else 1,
            d["width"] * d["height"],
        )
    )
    return hits[0]


def make_auto_ensure_fn(args: argparse.Namespace, base_url: str, host: str, port: int, is_local: bool) -> Callable[[], None] | None:
    no_auto = bool(getattr(args, "no_auto_ensure", False))
    force_auto = bool(getattr(args, "auto_ensure", False))
    should_enable = (not no_auto) and (force_auto or (is_local and port == DEFAULT_PORT and is_macos()))
    if not should_enable:
        return None

    timeout_val = float(getattr(args, "timeout", 20.0))
    retries = 2 if timeout_val <= 5.0 else 6
    probe_timeout = min(max(timeout_val, 0.1), 3.0)

    def _ensure() -> None:
        pinned = getattr(args, "_pinned_udid", None) or getattr(args, "udid", None)
        rc, res = ensure_local_wda(
            host=host,
            port=port,
            udid=pinned,
            developer_dir=getattr(args, "developer_dir", None),
            retries=retries,
            timeout=probe_timeout,
            base_url=base_url,
            device_port=int(getattr(args, "device_port", DEFAULT_PORT)),
        )
        if rc != 0 or not res.get("ok"):
            blocker = str(res.get("blocker") or "")
            hint = str(res.get("hint") or format_connection_hint(base_url, is_local=is_local))
            fwd = res.get("forward") if isinstance(res.get("forward"), dict) else {}
            detail_parts: list[str] = []
            if blocker:
                detail_parts.append(f"blocker={blocker}")
            if fwd.get("log_tail"):
                detail_parts.append(" | ".join(str(x) for x in fwd["log_tail"][-3:]))
            raise WDAError(
                message=f"自动保活 WDA 失败（{blocker or 'unknown'}）",
                hint=sanitize_text(hint, base_url),
                detail=sanitize_text(" ; ".join(detail_parts), base_url),
                blocker=blocker,
            )
        if res.get("target_udid") and not getattr(args, "_pinned_udid", None):
            args._pinned_udid = str(res["target_udid"])

    return _ensure


def ensure_local_udid_guard(
    args: argparse.Namespace,
    port: int,
    is_local: bool,
    allow_missing_forward: bool = False,
    host: str | None = None,
) -> None:
    device_port = int(getattr(args, "device_port", DEFAULT_PORT))
    explicit_udid = getattr(args, "udid", None)
    probe_host = (host or str(getattr(args, "host", DEFAULT_HOST))).strip()
    if not is_local:
        if explicit_udid:
            raise WDAError(
                message="远端共享 WDA 模式下无法校验指定的 --udid",
                hint="请确认远端测试机归属后去掉 --udid 重试，或在挂载真机的 Mac 本机执行。",
                detail=f"target_udid={explicit_udid}",
                blocker="udid_unverifiable",
            )
        return
    if not is_macos():
        return

    pinned = getattr(args, "_pinned_udid", None) or explicit_udid
    if pinned:
        conflict = check_forward_udid_conflict(port, pinned, device_port=device_port)
        if conflict:
            found = "、".join(conflict["found_udids"])
            found_ports = "、".join(conflict["found_device_ports"])
            raise WDAError(
                message=f"端口 {port} 当前转发目标与指定的 --udid / --device-port 不一致",
                hint=(
                    f"当前端口 {port} 已转发到 UDID={found}、手机端口={found_ports}（PID: {conflict['pids']}），"
                    f"与目标 UDID={pinned}、手机端口={device_port} 不一致。请停止旧转发进程，或改用 --port 8101 --device-port {device_port}。"
                ),
                detail=f"target_udid={pinned}, found_udids={conflict['found_udids']}, found_device_ports={conflict['found_device_ports']}",
                blocker="udid_mismatch",
            )
        procs = get_forward_processes(port, device_port=device_port)
        if not any(p["udid"] == pinned for p in procs):
            if allow_missing_forward and not procs:
                if not is_tcp_port_free(probe_host, port):
                    raise WDAError(
                        message=f"端口 {port}（{probe_host}）已被占用或无法确认为空闲，无法确认设备归属（期望 --udid {pinned}）",
                        hint=f"请停止占用 {port} 端口的其他进程，或改用 --port 8101 --device-port {device_port}。",
                        detail=f"target_udid={pinned}, host={probe_host}, port={port}, port_free=False",
                        blocker="udid_mismatch",
                    )
                # Port is explicitly confirmed free (ECONNREFUSED): allow auto-ensure to recover the exact pinned UDID.
                return
            raise WDAError(
                message=f"未检测到端口 {port} → {device_port} 上匹配 --udid {pinned} 的转发进程",
                hint=f"请先运行 --udid {pinned} --port {port} --device-port {device_port} ensure 拉起匹配转发，避免误操作其他设备。",
                detail=f"target_udid={pinned}, port={port}, device_port={device_port}",
                blocker="udid_mismatch",
            )
    else:
        env = build_env(getattr(args, "developer_dir", None))
        ios_bin = find_ios_bin(env)
        if ios_bin:
            devices = list_device_details_go_ios(ios_bin, env)
            if devices:
                preferred = devices[0]["Udid"]
                conflict = check_forward_udid_conflict(port, preferred, device_port=device_port)
                if conflict:
                    found = "、".join(conflict["found_udids"])
                    found_ports = "、".join(conflict["found_device_ports"])
                    raise WDAError(
                        message=f"端口 {port} 当前转发目标（{found} / 手机端口 {found_ports}）与 USB 优先设备（{preferred}）不一致",
                        hint=f"请显式传入 --udid {found} 确认要操作该设备，或停止旧转发后执行 ensure 切换到 {preferred}。",
                        detail=f"preferred={preferred}, found_udids={conflict['found_udids']}",
                        blocker="udid_mismatch",
                    )
                procs = get_forward_processes(port, device_port=device_port)
                if not any(p["udid"] == preferred for p in procs):
                    if allow_missing_forward and not procs and is_tcp_port_free(probe_host, port):
                        args._pinned_udid = preferred
                        return
                    raise WDAError(
                        message=f"端口 {port}（{probe_host}）未检测到匹配目标设备 {preferred}（手机端口 {device_port}）的 go-ios 转发进程，无法确认设备归属",
                        hint=f"请先停止旧转发进程，或运行 --udid {preferred} --port {port} --device-port {device_port} ensure 拉起匹配转发。",
                        detail=f"preferred={preferred}, host={probe_host}, port={port}, device_port={device_port}",
                        blocker="udid_mismatch",
                    )
                args._pinned_udid = preferred
                return
        if not is_tcp_port_free(probe_host, port):
            raise WDAError(
                message=f"未检测到在线设备，但端口 {port}（{probe_host}）已有未知服务占用，无法确认设备归属",
                hint=f"请确认设备已连接且转发归属清晰，或停止占用 {port} 端口的未知进程（如使用共享机请改传远端 --wda-url）。",
                detail=f"host={probe_host}, port={port}, devices=0",
                blocker="udid_mismatch",
            )


def format_doctor_text(report: dict[str, Any]) -> str:
    status_label = "就绪" if report["ok"] else "未就绪"
    lines = [
        f"iOS 真机全链路体检：{status_label}",
        f"- 目标 WDA：{report.get('wdaUrl')}",
        f"- Python：{report.get('python')}",
        f"- 平台：{report.get('platform')}",
    ]
    tc = report.get("toolchain")
    if isinstance(tc, dict):
        host_desc = f"{report.get('platform')} / {tc.get('host_arch') or '未知架构'}"
        if tc.get("macos_version"):
            host_desc += f" / macOS {tc['macos_version']}"
        lines.append(f"- 宿主机：{host_desc}")
        lines.append(f"- Xcode：{tc.get('xcode_version') or '未就绪'} ({tc.get('developer_dir') or '未检测到'})")
        lines.append(f"- go-ios：{tc.get('go_ios_bin') or '未安装'} (npm: {'已安装' if tc.get('npm_available') else '未安装'})")
        target_udid = tc.get("target_udid")
        if target_udid:
            ios_ver = tc.get("target_ios_version") or "未知"
            wda_probe_status = tc.get("wda_probe_status")
            wda_apps = tc.get("installed_wda_apps")
            if wda_probe_status == "failed":
                wda_desc = f"探测失败（{tc.get('wda_probe_error') or '未知原因'}）"
            elif isinstance(wda_apps, list) and wda_apps:
                wda_desc = f"{', '.join(wda_apps)}（签名状态启动时确认）"
            elif wda_apps == []:
                wda_desc = "未检测到"
            else:
                wda_desc = "未探测（跳过应用枚举）"
            lines.append(f"- 目标真机：{target_udid}（iOS {ios_ver}，已装 WDA：{wda_desc}）")
        else:
            lines.append("- 目标设备 UDID：未检测到")
        lines.extend(
            [
                f"- 在线设备列表：{format_device_list(tc.get('devices') or [])}",
                f"- 有效签名证书数：{tc.get('codesign_valid_count')}",
                f"- 端口转发：{'运行中' if tc.get('forward_running') else '未运行'}",
            ]
        )
        compat = tc.get("compatibility")
        if isinstance(compat, dict) and compat.get("summary"):
            lines.append(f"- 兼容评估：{compat['summary']}")
    for chk in report.get("checks", []):
        if chk.get("name") in {"wda_status", "wda_session"}:
            if chk.get("ok"):
                lines.append(f"- {chk.get('name')}：{chk.get('message')}")
            else:
                lines.append(f"- {chk.get('name')}：失败（{chk.get('error')}）")
    if report.get("blocker"):
        lines.append(f"\n主阻塞码：{report['blocker']}")
    blockers = report.get("blockers") or []
    hints = report.get("hints") or []
    if blockers:
        lines.append("\n阻塞项：")
        for idx, item in enumerate(blockers, start=1):
            lines.append(f"{idx}. {item}")
    extra_hints = [h for h in hints if h not in blockers]
    if extra_hints:
        lines.append("\n处理建议：")
        for idx, item in enumerate(extra_hints, start=1):
            lines.append(f"{idx}. {item}")
    if not report["ok"]:
        lines.append("\n首次配置指引：references/setup.md；常见报错排查：references/troubleshooting.md。")
    return "\n".join(lines)


def format_ensure_text(res: dict[str, Any]) -> str:
    if res.get("ok"):
        return f"WDA 已就绪（动作：{res.get('action')}，地址：{res.get('wda', {}).get('url')}）"
    lines = [
        f"WDA 未就绪（blocker：{res.get('blocker')}）",
        f"建议：{res.get('hint')}",
    ]
    fwd = res.get("forward") if isinstance(res.get("forward"), dict) else {}
    if fwd.get("log"):
        lines.append(f"转发日志：{fwd['log']}")
    if fwd.get("log_tail"):
        lines.append("日志末尾：")
        for line in fwd["log_tail"]:
            lines.append(f"  {line}")
    return "\n".join(lines)


def cmd_doctor(args: argparse.Namespace, client: WDAClient, base_url: str, host: str, port: int, is_local: bool) -> int:
    safe_url = redact_url(base_url)
    checks: list[dict[str, Any]] = []
    hints: list[str] = []
    blockers: list[str] = []
    toolchain: dict[str, Any] | None = None
    main_blocker = ""

    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    python_ok = sys.version_info >= (3, 9)
    checks.append(
        {
            "name": "python",
            "ok": python_ok,
            "version": py_ver,
            "message": f"Python {py_ver} 可用" if python_ok else f"Python 版本过低（{py_ver}），需要 3.9 及以上",
        }
    )
    if not python_ok:
        msg = "请安装或切换到 Python 3.9 及以上版本后重试。"
        hints.append(msg)
        blockers.append(msg)

    local_macos = is_local and is_macos()
    if is_macos():
        checks.append({"name": "platform", "ok": True, "platform": sys.platform, "message": "当前为 macOS 环境"})
    elif is_local:
        main_blocker = "unsupported_os"
        plat_msg = (
            "kitt-ios-device 本地 USB 真机模式仅支持 macOS（依赖完整版 Xcode、devicectl 与 macOS 钥匙串签名）。"
            "请改用 Mac 宿主机，或通过 --wda-url 连接已就绪的远端共享 WDA 服务。"
        )
        checks.append({"name": "platform", "ok": False, "platform": sys.platform, "blocker": "unsupported_os", "message": plat_msg})
        hints.append(plat_msg)
        blockers.append(plat_msg)
    else:
        plat_hint = "当前非 macOS 系统，将按远端共享 WDA 模式执行只读体检。"
        checks.append({"name": "platform", "ok": True, "warning": True, "platform": sys.platform, "message": plat_hint})
        hints.append(plat_hint)

    device_port = int(getattr(args, "device_port", DEFAULT_PORT))
    toolchain_blockers: list[str] = []
    forward_mismatch_msg = ""
    tc_env: dict[str, str] | None = None
    tc_ios_bin: str | None = None
    tc_dev_dir: str | None = None
    tc_xcode_ver: str | None = None
    tc_rc_xb = 1
    tc_target_udid: str | None = None
    tc_target_ios_ver: str | None = None
    tc_devices: list[dict[str, Any]] = []
    tc_codesign_count = 0
    tc_forward_alive = False
    tc_fwd_procs: list[dict[str, Any]] = []
    tc_npm_available = False
    tc_rc_dc = 1
    tc_dc_list = ""
    tc_conflict: dict[str, Any] | None = None
    host_arch = platform.machine()
    macos_version = platform.mac_ver()[0] if is_macos() else ""

    if local_macos:
        tc_env = build_env(args.developer_dir)
        tc_ios_bin = find_ios_bin(tc_env)
        tc_npm_available = shutil.which("npm", path=tc_env.get("PATH")) is not None
        tc_dev_dir = tc_env.get("DEVELOPER_DIR")
        if not tc_dev_dir:
            rc_xs, xs_path = run_cmd(["xcode-select", "-p"], tc_env, timeout=5)
            if rc_xs == 0 and xs_path:
                tc_dev_dir = xs_path.splitlines()[0].strip()
        tc_rc_xb, xb_ver = run_cmd(["xcodebuild", "-version"], tc_env, timeout=10)
        tc_xcode_ver = xb_ver.splitlines()[0] if tc_rc_xb == 0 and xb_ver else None
        tc_rc_dc, tc_dc_list = run_cmd(["xcrun", "devicectl", "list", "devices"], tc_env, timeout=15)
        tc_devices = list_device_details_go_ios(tc_ios_bin, tc_env) if tc_ios_bin else []
        udids = [d["Udid"] for d in tc_devices]
        tc_target_udid = args.udid or (udids[0] if udids else None)
        if tc_target_udid:
            for d in tc_devices:
                if d["Udid"] == tc_target_udid:
                    tc_target_ios_ver = d.get("ProductVersion") or None
                    break
        tc_codesign_count = get_codesign_count(tc_env)
        tc_fwd_procs = get_forward_processes(port)
        tc_forward_alive = bool(tc_fwd_procs) and (
            any(
                p.get("device_port") == str(device_port) and (not tc_target_udid or p["udid"] == tc_target_udid)
                for p in tc_fwd_procs
            )
        )
        tc_conflict = check_forward_udid_conflict(port, tc_target_udid, device_port=device_port) if tc_target_udid else None

        toolchain = {
            "host_arch": host_arch,
            "macos_version": macos_version,
            "developer_dir": tc_dev_dir,
            "xcode_version": tc_xcode_ver,
            "npm_available": tc_npm_available,
            "go_ios_bin": tc_ios_bin,
            "devices": tc_devices,
            "udids": udids,
            "target_udid": tc_target_udid,
            "target_ios_version": tc_target_ios_ver,
            "codesign_valid_count": tc_codesign_count,
            "forward_running": tc_forward_alive,
            "forward_processes": [{"pid": p["pid"], "udid": p["udid"], "device_port": p.get("device_port")} for p in tc_fwd_procs],
            "devicectl_available": tc_rc_dc == 0,
            "devicectl_summary": tc_dc_list.splitlines()[:8] if tc_rc_dc == 0 else [tc_dc_list],
        }
    elif not is_local and args.udid:
        main_blocker = "udid_unverifiable"
        msg = f"远端共享 WDA 模式下无法校验指定的 --udid {args.udid}；请去掉 --udid 重试，或在挂载真机的 Mac 本机执行。"
        blockers.append(msg)
        hints.append(msg)

    wda_status_ok = False
    wda_session_ok = False
    status_sid: str | None = None
    if not (is_local and not is_macos()):
        try:
            st = client.status()
            val = st.get("value") if isinstance(st.get("value"), dict) else {}
            ready = bool(val.get("ready")) or val.get("state") == "success"
            os_info = val.get("os") if isinstance(val.get("os"), dict) else {}
            ios_info = val.get("ios") if isinstance(val.get("ios"), dict) else {}
            raw_sid = st.get("sessionId")
            status_sid = str(raw_sid) if raw_sid else None
            if ready:
                wda_status_ok = True
                checks.append(
                    {
                        "name": "wda_status",
                        "ok": True,
                        "ready": True,
                        "sessionId": status_sid,
                        "os": {"name": os_info.get("name"), "version": os_info.get("version")},
                        "ios": ios_info,
                        "message": f"WDA 服务就绪（{safe_url}）",
                    }
                )
            else:
                err_msg = "WDA 服务可达但尚未 ready"
                hint = format_connection_hint(base_url, is_local=is_local)
                checks.append({"name": "wda_status", "ok": False, "ready": False, "error": err_msg, "detail": sanitize_text(str(val), base_url)[:300]})
                hints.append(hint)
                blockers.append(err_msg)
                if not main_blocker:
                    main_blocker = "wda_not_ready"
        except WDAError as exc:
            checks.append({"name": "wda_status", "ok": False, "error": exc.message, "detail": exc.detail})
            hint = exc.hint or format_connection_hint(base_url, is_local=is_local)
            if hint not in hints:
                hints.append(hint)
            blockers.append(exc.message)
            if not main_blocker:
                main_blocker = exc.blocker or "wda_unreachable"

    # Strictly read-only session inspection: NEVER send POST /session during doctor.
    if wda_status_ok:
        if not status_sid:
            wda_session_ok = True
            checks.append(
                {
                    "name": "wda_session",
                    "ok": True,
                    "readOnly": True,
                    "sessionId": None,
                    "message": "WDA 已就绪，当前尚无活跃会话（只读体检未创建会话，执行 open 等操作时会自动建立）",
                }
            )
        else:
            try:
                res = client.req("GET", f"/session/{status_sid}/window/size")
                w, h = parse_window_size(res, raw_url=base_url)
                wda_session_ok = True
                checks.append(
                    {
                        "name": "wda_session",
                        "ok": True,
                        "readOnly": True,
                        "sessionId": status_sid,
                        "windowSize": {"width": w, "height": h},
                        "message": f"真机会话正常（屏幕逻辑尺寸 {w}×{h}）",
                    }
                )
            except WDAError as exc:
                if exc.session_invalid:
                    wda_session_ok = True
                    msg = "WDA 已就绪，旧会话已过期（只读体检未重建，执行操作时会自动重建）"
                    checks.append(
                        {
                            "name": "wda_session",
                            "ok": True,
                            "warning": True,
                            "readOnly": True,
                            "sessionId": status_sid,
                            "message": msg,
                        }
                    )
                    if msg not in hints:
                        hints.append(msg)
                else:
                    checks.append({"name": "wda_session", "ok": False, "error": exc.message, "detail": exc.detail})
                    if exc.hint and exc.hint not in hints:
                        hints.append(exc.hint)
                    blockers.append(exc.message)
                    if not main_blocker:
                        main_blocker = exc.blocker or "wda_session_error"

    if local_macos and toolchain is not None:
        wda_probe: dict[str, Any] = {"status": "skipped", "apps": None, "error": ""}
        if tc_ios_bin and tc_target_udid and not wda_status_ok and tc_env is not None:
            wda_probe = find_installed_wda_apps(tc_ios_bin, tc_target_udid, tc_env)
        installed_wda_apps = wda_probe["apps"]
        compat = assess_host_compatibility(
            host_arch=host_arch,
            macos_version=macos_version,
            xcode_version=tc_xcode_ver,
            dev_dir=tc_dev_dir,
            target_ios_version=tc_target_ios_ver,
            installed_wda_apps=installed_wda_apps or [],
            target_udid=tc_target_udid,
            wda_probe_status=wda_probe["status"],
        )
        toolchain["wda_probe_status"] = wda_probe["status"]
        toolchain["wda_probe_error"] = wda_probe["error"]
        toolchain["installed_wda_apps"] = installed_wda_apps
        toolchain["compatibility"] = compat

        if not wda_status_ok:
            if compat["do_not_install_xcode"] or compat["status"] == "unknown":
                if compat["do_not_install_xcode"] and compat["summary"] not in toolchain_blockers:
                    toolchain_blockers.append(compat["summary"])
                elif compat["status"] == "unknown" and compat["summary"] not in hints:
                    hints.append(compat["summary"])
                for adv in compat["advice"]:
                    if adv not in hints:
                        hints.append(adv)
            elif tc_rc_xb != 0:
                if compat["advice"]:
                    for adv in compat["advice"]:
                        if adv not in hints:
                            hints.append(adv)
                if is_command_line_tools_only(tc_dev_dir):
                    toolchain_blockers.append(
                        "仅检测到 Command Line Tools，缺少完整版 Xcode；本机环境兼容，"
                        "如需编译签名或续签 WDA，请安装完整版 Xcode 并下载对应 iOS 平台包。"
                    )
                else:
                    toolchain_blockers.append(
                        "Xcode 未就绪或 DEVELOPER_DIR 无效；如需编译签名或续签 WDA，请安装完整版 Xcode"
                        "（并在 Settings → Platforms 下载匹配真机 iOS 版本的平台包）。"
                    )
            elif compat["blocker"] == "xcode_ios_version_mismatch":
                toolchain_blockers.append(compat["summary"])
                for adv in compat["advice"]:
                    if adv not in hints:
                        hints.append(adv)

        if not tc_ios_bin and tc_env is not None:
            toolchain_blockers.append(build_go_ios_hint(tc_env))
        if args.udid and args.udid not in toolchain["udids"]:
            toolchain_blockers.append(
                f"未检测到指定的设备 UDID（{args.udid}）；当前在线设备：{format_device_list(tc_devices)}。"
            )
        elif not tc_target_udid:
            toolchain_blockers.append("未检测到 USB 连接的 iPhone（请使用数据线连接、解锁屏幕并点击「信任此电脑」）")
        if (
            not wda_status_ok
            and tc_codesign_count == 0
            and not compat["do_not_install_xcode"]
            and compat["status"] == "compatible"
        ):
            cert_msg = "本机无有效 Apple Development 签名证书（仅首次编译或 7 天续签时需在 Xcode → Settings → Accounts 登录 Apple ID 配置自动签名）"
            if installed_wda_apps:
                if cert_msg not in hints:
                    hints.append(cert_msg)
            else:
                toolchain_blockers.append(cert_msg)
        if tc_conflict:
            found = "、".join(tc_conflict["found_udids"])
            found_ports = "、".join(tc_conflict["found_device_ports"])
            forward_mismatch_msg = (
                f"端口 {port} 当前转发目标（UDID: {found}，手机端口: {found_ports}，PID: {tc_conflict['pids']}）"
                f"与目标（UDID: {tc_target_udid}，手机端口: {device_port}）不一致"
                f"（请停止旧转发或改用 --port 8101 --device-port {device_port}，避免操作错误手机）"
            )
            toolchain_blockers.append(forward_mismatch_msg)
        elif not tc_forward_alive:
            toolchain_blockers.append(f"端口转发 ios forward {port} {device_port} 未运行（可执行 ensure 自动拉起）")

    if local_macos and toolchain and toolchain.get("target_udid") and not forward_mismatch_msg:
        doc_target_udid = str(toolchain["target_udid"])
        procs_match = get_forward_processes(port, device_port=device_port)
        if not any(p["udid"] == doc_target_udid for p in procs_match) and not is_tcp_port_free(host, port):
            forward_mismatch_msg = (
                f"端口 {port}（{host}）已被未知服务占用，且未检测到匹配目标设备 {doc_target_udid}（手机端口 {device_port}）的 go-ios 转发进程，"
                f"无法确认设备归属（请停止未知转发或改用 --port 8101 --device-port {device_port}）"
            )

    if forward_mismatch_msg:
        if forward_mismatch_msg not in blockers:
            blockers.insert(0, forward_mismatch_msg)
        main_blocker = "udid_mismatch"
    elif (
        local_macos
        and toolchain is not None
        and not wda_status_ok
        and tc_forward_alive
        and main_blocker in ("", "wda_unreachable")
        and isinstance(toolchain.get("compatibility"), dict)
        and toolchain["compatibility"].get("blocker")
    ):
        main_blocker = str(toolchain["compatibility"]["blocker"])

    overall_ok = (
        python_ok
        and wda_status_ok
        and wda_session_ok
        and not forward_mismatch_msg
        and main_blocker != "udid_unverifiable"
    )
    if (
        overall_ok
        and local_macos
        and toolchain is not None
        and isinstance(toolchain.get("compatibility"), dict)
        and toolchain["compatibility"].get("compatible") is False
    ):
        note = f"当前 WDA 已就绪可用；后续若 7 天签名过期需重签：{toolchain['compatibility']['summary']}"
        if note not in hints:
            hints.append(note)

    for item in toolchain_blockers:
        if overall_ok:
            continue
        if item not in blockers:
            blockers.append(item)
        if item not in hints:
            hints.append(item)

    report: dict[str, Any] = {
        "ok": overall_ok,
        "wdaUrl": safe_url,
        "platform": sys.platform,
        "python": py_ver,
        "checks": checks,
        "hints": hints,
        "blockers": blockers,
    }
    if main_blocker and not overall_ok:
        report["blocker"] = main_blocker
    if toolchain is not None:
        report["toolchain"] = toolchain
    report = sanitize_obj(report, base_url)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_doctor_text(report))
    return 0 if overall_ok else 1


def cmd_ensure(args: argparse.Namespace, _client: WDAClient, base_url: str, host: str, port: int, _is_local: bool) -> int:
    rc, res = ensure_local_wda(
        host=host,
        port=port,
        udid=args.udid,
        developer_dir=args.developer_dir,
        retries=args.retries,
        timeout=min(max(args.timeout, 0.1), 3.0),
        base_url=base_url,
        device_port=args.device_port,
    )
    res = sanitize_obj(res, base_url)
    print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else format_ensure_text(res))
    return rc


def cmd_status(args: argparse.Namespace, client: WDAClient, base_url: str, host: str, port: int, is_local: bool) -> int:
    ensure_local_udid_guard(args, port, is_local, allow_missing_forward=False, host=host)
    safe_url = redact_url(base_url)
    st = probe_wda_status(base_url, timeout=min(client.timeout, 5.0))
    if st["reachable"] and st["ready"]:
        payload = {
            "ok": True,
            "url": st["url"],
            "reachable": True,
            "ready": True,
            "sessionId": st.get("session_id"),
            "os": st.get("os"),
            "device": st.get("device"),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    if st["reachable"]:
        payload = {
            "ok": False,
            "url": st["url"],
            "reachable": True,
            "ready": False,
            "sessionId": st.get("session_id"),
            "error": "WDA 服务可达但尚未 ready",
            "hint": format_connection_hint(base_url, is_local=is_local),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1
    payload = {
        "ok": False,
        "url": st["url"],
        "reachable": False,
        "ready": False,
        "error": f"无法连接到 WDA 服务（{safe_url}）",
        "hint": format_connection_hint(base_url, is_local=is_local),
        "detail": st.get("error", ""),
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 1


def cmd_open(args: argparse.Namespace, client: WDAClient, _base_url: str, host: str, port: int, is_local: bool) -> int:
    ensure_local_udid_guard(args, port, is_local, allow_missing_forward=client.auto_ensure_fn is not None, host=host)
    client.activate_app(args.bundle_id)
    print(json.dumps({"ok": True, "bundleId": args.bundle_id, "sessionId": client.session_id}, ensure_ascii=False))
    return 0


def cmd_source(args: argparse.Namespace, client: WDAClient, _base_url: str, host: str, port: int, is_local: bool) -> int:
    ensure_local_udid_guard(args, port, is_local, allow_missing_forward=client.auto_ensure_fn is not None, host=host)
    xml_text = client.source_xml()
    elems = parse_elements(xml_text)
    if args.out:
        out_path = Path(args.out)
        atomic_write_bytes_safe(out_path.parent, out_path, xml_text.encode("utf-8"), check_out_dir_symlink=False)
    if args.summary:
        seen: list[str] = []
        for e in elems:
            txt = e["label"] or e["name"]
            if txt and txt not in seen:
                seen.append(txt)
        print(
            json.dumps(
                {"ok": True, "xmlBytes": len(xml_text.encode("utf-8")), "elementCount": len(elems), "labels": seen[:60]},
                ensure_ascii=False,
                indent=2,
            )
        )
    elif not args.out:
        print(xml_text)
    else:
        print(json.dumps({"ok": True, "out": str(args.out), "elementCount": len(elems)}, ensure_ascii=False))
    return 0


def cmd_tap(args: argparse.Namespace, client: WDAClient, _base_url: str, host: str, port: int, is_local: bool) -> int:
    ensure_local_udid_guard(args, port, is_local, allow_missing_forward=client.auto_ensure_fn is not None, host=host)
    if args.label is not None:
        if not args.label.strip():
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": "目标标签 --label 不能为空",
                        "hint": "请先执行 source --summary 查看当前页面真实可见标签后再传入非空 --label。",
                    },
                    ensure_ascii=False,
                )
            )
            return 2
        xml_text = client.source_xml()
        win_h: int | None = None
        if args.prefer_bottom:
            _, win_h = client.window_size()
        el = find_element(
            xml_text,
            args.label,
            exact=args.exact,
            prefer_bottom=args.prefer_bottom,
            window_height=win_h,
        )
        if not el:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "error": f"未在当前页面找到标签：{args.label}",
                        "hint": "请先执行 source --summary 查看当前页面真实可见标签，确认文案是否一致、是否需要去掉 --exact，或先 swipe 滚动后再试。",
                    },
                    ensure_ascii=False,
                )
            )
            return 2
        client.tap_xy(el["cx"], el["cy"])
        print(json.dumps({"ok": True, "tapped": el}, ensure_ascii=False))
        return 0
    if args.x is None or args.y is None:
        raise SystemExit("请提供 --label，或同时提供 --x 和 --y")
    client.tap_xy(args.x, args.y)
    print(json.dumps({"ok": True, "tapped": {"x": args.x, "y": args.y}}, ensure_ascii=False))
    return 0


def cmd_swipe(args: argparse.Namespace, client: WDAClient, _base_url: str, host: str, port: int, is_local: bool) -> int:
    ensure_local_udid_guard(args, port, is_local, allow_missing_forward=client.auto_ensure_fn is not None, host=host)
    coords = client.swipe_direction(args.direction)
    print(json.dumps({"ok": True, "direction": args.direction, "coords": coords}, ensure_ascii=False))
    return 0


def cmd_screenshot(args: argparse.Namespace, client: WDAClient, _base_url: str, host: str, port: int, is_local: bool) -> int:
    ensure_local_udid_guard(args, port, is_local, allow_missing_forward=client.auto_ensure_fn is not None, host=host)
    raw = client.screenshot_bytes()
    out_path = Path(args.out)
    atomic_write_bytes_safe(out_path.parent, out_path, raw, check_out_dir_symlink=False)
    print(json.dumps({"ok": True, "out": str(out_path), "bytes": len(raw)}, ensure_ascii=False))
    return 0


def cmd_run_plan(args: argparse.Namespace, client: WDAClient, base_url: str, host: str, port: int, is_local: bool) -> int:
    out_dir = Path(args.out_dir)
    if out_dir.is_symlink():
        print(json.dumps({"ok": False, "error": "输出目录不允许为符号链接，拒绝写入"}, ensure_ascii=False))
        return 1
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "manifest.json"
    results: list[dict[str, Any]] = []
    manifest: dict[str, Any] = {
        "name": "ios-device-plan",
        "bundleId": None,
        "ok": False,
        "steps": results,
    }
    manifest_write_err: str | None = None
    try:
        try:
            plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"无法读取或解析计划文件：{exc}") from exc
        if not isinstance(plan, dict):
            raise ValueError("计划文件顶层必须是 JSON 对象")

        manifest["name"] = plan.get("name", "ios-device-plan")
        default_bundle = plan.get("bundleId")
        manifest["bundleId"] = default_bundle
        steps = plan.get("steps")
        if not isinstance(steps, list) or len(steps) == 0:
            raise ValueError("计划 steps 必须为非空数组")

        first_is_ensure = isinstance(steps[0], dict) and steps[0].get("action") == "ensure"
        first_is_open = isinstance(steps[0], dict) and steps[0].get("action") == "open"
        bundle_activated = False

        if not first_is_ensure:
            ensure_local_udid_guard(args, port, is_local, allow_missing_forward=client.auto_ensure_fn is not None, host=host)

        if default_bundle and not first_is_ensure and not first_is_open:
            client.activate_app(str(default_bundle))
            bundle_activated = True

        for idx, step in enumerate(steps, start=1):
            if not isinstance(step, dict):
                results.append({"index": idx, "action": None, "ok": False, "error": "计划步骤必须为 JSON 对象"})
                break
            action = step.get("action")
            rec: dict[str, Any] = {"index": idx, "action": action, "ok": True}
            try:
                if action != "ensure":
                    ensure_local_udid_guard(args, port, is_local, allow_missing_forward=client.auto_ensure_fn is not None, host=host)
                if action == "ensure":
                    pinned = getattr(args, "_pinned_udid", None) or args.udid
                    rc, res = ensure_local_wda(
                        host=host,
                        port=port,
                        udid=pinned,
                        developer_dir=args.developer_dir,
                        retries=int(step.get("retries", 6)),
                        timeout=min(max(args.timeout, 0.1), 3.0),
                        base_url=base_url,
                        device_port=getattr(args, "device_port", DEFAULT_PORT),
                    )
                    if rc != 0 or not res.get("ok"):
                        blocker = str(res.get("blocker") or "")
                        raise WDAError(
                            message=f"WDA 保活失败（{blocker or 'unknown'}）",
                            hint=sanitize_text(str(res.get("hint") or ""), base_url),
                            detail=sanitize_text(str(res.get("wda") or ""), base_url),
                            blocker=blocker,
                        )
                    if res.get("target_udid") and not getattr(args, "_pinned_udid", None):
                        args._pinned_udid = str(res["target_udid"])
                    rec["result"] = res.get("action")
                    # Ensure top-level bundleId is actually activated if the next step does not open an app explicitly.
                    next_step = steps[idx] if idx < len(steps) else None
                    next_is_open = isinstance(next_step, dict) and next_step.get("action") == "open"
                    if default_bundle and not bundle_activated and not next_is_open:
                        client.activate_app(str(default_bundle))
                        bundle_activated = True
                        rec["activatedBundleId"] = str(default_bundle)
                elif action == "open":
                    bid = str(step.get("bundleId") or "").strip()
                    if not bid:
                        raise ValueError("open 步骤缺少非空 bundleId")
                    client.activate_app(bid)
                    bundle_activated = True
                    rec["bundleId"] = bid
                elif action == "wait":
                    sec = float(step.get("seconds", 1.0))
                    if sec < 0:
                        raise ValueError("wait 步骤的 seconds 不能为负数")
                    time.sleep(sec)
                    rec["seconds"] = sec
                elif action == "tap":
                    if "label" in step:
                        raw_label = step.get("label")
                        if not isinstance(raw_label, str) or not raw_label.strip():
                            raise ValueError("tap 步骤的 label 必须为非空字符串")
                        xml_text = client.source_xml()
                        prefer_bottom = bool(step.get("preferBottom", False))
                        win_h: int | None = None
                        if prefer_bottom:
                            _, win_h = client.window_size()
                        el = find_element(
                            xml_text,
                            raw_label,
                            exact=bool(step.get("exact", False)),
                            prefer_bottom=prefer_bottom,
                            window_height=win_h,
                        )
                        if not el:
                            if step.get("optional"):
                                rec["skipped"] = True
                                rec["reason"] = f"未在当前页面找到标签：{raw_label}"
                            else:
                                raise RuntimeError(f"未在当前页面找到标签：{raw_label}")
                        else:
                            client.tap_xy(el["cx"], el["cy"])
                            rec["tapped"] = el
                    else:
                        if "x" not in step or "y" not in step:
                            raise ValueError("tap 步骤必须提供非空 label 或同时提供 x 与 y")
                        client.tap_xy(float(step["x"]), float(step["y"]))
                        rec["tapped"] = {"x": step["x"], "y": step["y"]}
                elif action == "swipe":
                    direction = str(step.get("direction") or "")
                    rec["direction"] = direction
                    rec["coords"] = client.swipe_direction(direction)
                elif action == "screenshot":
                    fp = resolve_safe_output_path(out_dir, step.get("file"))
                    raw = client.screenshot_bytes()
                    fp = resolve_safe_output_path(out_dir, step.get("file"))
                    atomic_write_bytes_safe(out_dir, fp, raw)
                    rec["file"] = str(fp)
                    rec["bytes"] = len(raw)
                elif action == "source":
                    fp = resolve_safe_output_path(out_dir, step.get("file"))
                    xml_text = client.source_xml()
                    elems = parse_elements(xml_text)
                    fp = resolve_safe_output_path(out_dir, step.get("file"))
                    atomic_write_bytes_safe(out_dir, fp, xml_text.encode("utf-8"))
                    rec["file"] = str(fp)
                    rec["elementCount"] = len(elems)
                else:
                    raise ValueError(f"未知步骤类型：{action}")
            except WDAError as exc:
                rec["ok"] = False
                rec["error"] = exc.message
                if exc.blocker:
                    rec["blocker"] = exc.blocker
                if exc.hint:
                    rec["hint"] = exc.hint
                if exc.detail:
                    rec["detail"] = exc.detail
                results.append(rec)
                break
            except Exception as exc:
                rec["ok"] = False
                rec["error"] = sanitize_text(str(exc), base_url)
                results.append(rec)
                break
            results.append(rec)

        manifest["ok"] = bool(results) and all(r["ok"] for r in results)
    except WDAError as exc:
        manifest["ok"] = False
        manifest["error"] = sanitize_text(exc.message, base_url)
        if exc.blocker:
            manifest["blocker"] = exc.blocker
        if exc.hint:
            manifest["hint"] = sanitize_text(exc.hint, base_url)
        if exc.detail:
            manifest["detail"] = sanitize_text(exc.detail, base_url)
    except Exception as exc:
        manifest["ok"] = False
        manifest["error"] = sanitize_text(str(exc), base_url)
    finally:
        try:
            write_manifest_safe(out_dir, manifest)
        except (ValueError, OSError) as exc:
            manifest["ok"] = False
            manifest["error"] = sanitize_text(str(exc), base_url)
            manifest_write_err = sanitize_text(str(exc), base_url)

    if manifest_write_err is not None:
        print(json.dumps({"ok": False, "error": manifest_write_err}, ensure_ascii=False))
        return 1

    out_summary: dict[str, Any] = {
        "ok": manifest["ok"],
        "manifest": str(manifest_path),
        "steps": len(results),
    }
    if not manifest["ok"] and manifest.get("error"):
        out_summary["error"] = manifest["error"]
    print(json.dumps(out_summary, ensure_ascii=False))
    return 0 if manifest["ok"] else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Unified iOS real-device connect, WDA keep-alive, browse, and screenshot CLI"
    )
    parser.add_argument("--wda-url", default=None, help="Full WDA base URL (overrides --host/--port)")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--device-port", type=int, default=DEFAULT_PORT, help="Target WDA port on the iPhone (default 8100)")
    parser.add_argument("--udid", default=None)
    parser.add_argument("--developer-dir", default=None)
    parser.add_argument("--timeout", type=float, default=20.0)
    auto_group = parser.add_mutually_exclusive_group()
    auto_group.add_argument("--auto-ensure", action="store_true", help="Auto-start local go-ios forward if WDA is unreachable")
    auto_group.add_argument("--no-auto-ensure", action="store_true", help="Disable automatic local go-ios forward keep-alive")

    sub = parser.add_subparsers(dest="cmd", required=True)

    p_doc = sub.add_parser("doctor", help="Full read-only environment, USB device, and WDA diagnostics")
    p_doc.add_argument("--json", action="store_true")
    p_doc.set_defaults(func=cmd_doctor, read_only=True)

    p_ens = sub.add_parser("ensure", help="Ensure go-ios port forwarding and WDA readiness")
    p_ens.add_argument("--retries", type=int, default=6)
    p_ens.add_argument("--json", action="store_true")
    p_ens.set_defaults(func=cmd_ensure, read_only=True)

    p_st = sub.add_parser("status", help="Read-only probe of WDA /status endpoint")
    p_st.add_argument("--json", action="store_true")
    p_st.set_defaults(func=cmd_status, read_only=True)

    p_open = sub.add_parser("open", help="Activate an installed iOS app by bundle ID")
    p_open.add_argument("--bundle-id", required=True)
    p_open.set_defaults(func=cmd_open, read_only=False)

    p_src = sub.add_parser("source", help="Fetch current accessibility XML hierarchy")
    p_src.add_argument("--out", default=None)
    p_src.add_argument("--summary", action="store_true")
    p_src.set_defaults(func=cmd_source, read_only=False)

    p_tap = sub.add_parser("tap", help="Tap element by label or logical coordinates")
    p_tap.add_argument("--label", default=None)
    p_tap.add_argument("--exact", action="store_true")
    p_tap.add_argument("--prefer-bottom", action="store_true")
    p_tap.add_argument("--x", type=float, default=None)
    p_tap.add_argument("--y", type=float, default=None)
    p_tap.set_defaults(func=cmd_tap, read_only=False)

    p_sw = sub.add_parser("swipe", help="Swipe proportionally in a direction")
    p_sw.add_argument("--direction", choices=["up", "down", "left", "right"], required=True)
    p_sw.set_defaults(func=cmd_swipe, read_only=False)

    p_sc = sub.add_parser("screenshot", help="Capture full-screen PNG screenshot")
    p_sc.add_argument("--out", required=True)
    p_sc.set_defaults(func=cmd_screenshot, read_only=False)

    p_rp = sub.add_parser("run-plan", help="Execute a JSON browse plan and emit manifest.json")
    p_rp.add_argument("--plan", required=True)
    p_rp.add_argument("--out-dir", required=True)
    p_rp.set_defaults(func=cmd_run_plan, read_only=False)

    args = parser.parse_args()
    if not (math.isfinite(args.timeout) and args.timeout > 0):
        print(json.dumps({"ok": False, "error": f"--timeout 必须为有限正数（当前：{args.timeout}）"}, ensure_ascii=False))
        return 1
    base_url, host, port, is_local = resolve_wda_target(args)
    auto_ensure_fn = (
        None
        if getattr(args, "read_only", False)
        else make_auto_ensure_fn(args, base_url, host, port, is_local)
    )
    client = WDAClient(base_url=base_url, timeout=args.timeout, auto_ensure_fn=auto_ensure_fn)
    try:
        return int(args.func(args, client, base_url, host, port, is_local))
    except WDAError as exc:
        payload: dict[str, Any] = {
            "ok": False,
            "error": sanitize_text(exc.message, base_url),
            "hint": sanitize_text(exc.hint, base_url),
            "detail": sanitize_text(exc.detail, base_url),
        }
        if exc.blocker:
            payload["blocker"] = exc.blocker
        print(json.dumps(sanitize_obj(payload, base_url), ensure_ascii=False))
        return 1
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, RuntimeError, OSError, ValueError, OverflowError) as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": f"执行失败：{sanitize_text(str(exc), base_url)}",
                    "detail": sanitize_text(str(exc), base_url),
                },
                ensure_ascii=False,
            )
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
