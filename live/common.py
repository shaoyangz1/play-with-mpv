#!/usr/bin/env python3
"""平台无关的公共工具:HTTP、清晰度选择、mpv 播放参数、m3u 生成。

各平台解析模块(如 huya.py)与派发层(sites.py)共用这里的东西。
"""
import gzip
import hashlib
import os
import shutil
import sys
import urllib.request

# 完整 reconnect 开关(含 reconnect_at_eof)。很多平台的 flv 会周期性正常关闭连接(EOF),
# 只设 reconnect_streamed 不够,mpv 会当播放结束退出。
RECONNECT = ("reconnect=1,reconnect_streamed=1,reconnect_at_eof=1,"
             "reconnect_on_network_error=1,reconnect_delay_max=5")

# 通用桌面 UA,平台没特别要求时用它
DEFAULT_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
              "(KHTML, like Gecko) Version/17.3.1 Safari/605.1.15")


def mpv_executable() -> str:
    """找到系统播放器 mpv，避开虚拟环境中可能存在的同名脚本。"""
    found = shutil.which("mpv")
    if not found:
        raise RuntimeError("找不到 mpv 播放器，请先安装 mpv（Windows 可执行 `scoop install mpv`）")

    venv_bin = os.path.realpath(os.path.dirname(sys.executable))
    if os.path.realpath(os.path.dirname(found)) != venv_bin:
        return found

    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if not entry or os.path.realpath(entry) == venv_bin:
            continue
        candidate = shutil.which("mpv", path=entry)
        if candidate and os.path.realpath(os.path.dirname(candidate)) != venv_bin:
            return candidate
    raise RuntimeError("项目命令名占用了 mpv，未找到系统播放器；请安装 mpv 并确保它在 PATH 中")


def _gunzip(raw: bytes) -> bytes:
    """部分接口即使未在头里声明也返回 gzip(magic 1f 8b),透明解压。"""
    if raw[:2] == b"\x1f\x8b":
        return gzip.decompress(raw)
    return raw


def http_get(url, headers=None, timeout=15, data=None):
    """data 为 None 时 GET,否则 POST(bytes body);返回已透明解压的原始字节。"""
    req = urllib.request.Request(url, data=data, headers=headers or {})
    return _gunzip(urllib.request.urlopen(req, timeout=timeout).read())


def md5(s: str) -> str:
    return hashlib.md5(s.encode()).hexdigest()


def pick(info: dict, quality: str = None):
    """选清晰度:quality 为 None 取最高(原画优先,quality==0 视为原画);
    否则按显示名或码率匹配。返回 (名称, stream)。"""
    streams = info["streams"]
    if not streams:
        return None, None
    if quality:
        for name, s in streams.items():
            if quality == name or quality == str(s["quality"]):
                return name, s
    name = max(streams, key=lambda k: (streams[k]["quality"] == 0, streams[k]["quality"]))
    return name, streams[name]


def m3u_content(title: str, stream: dict) -> str:
    """多线路 m3u 播放列表(卡住可切备用线路);#EXTINF 名即 mpv 播放列表里的条目名。"""
    out = ["#EXTM3U"]
    urls = [stream["url"]] + stream["backups"]
    for i, u in enumerate(urls):
        out.append(f"#EXTINF:-1 ,{title}" + ("" if i == 0 else f" - 备用{i}"))
        out.append(u)
    return "\n".join(out)
