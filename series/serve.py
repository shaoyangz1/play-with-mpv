#!/usr/bin/env python3
"""点播的 ffmpeg 工具 + HLS 转推:把 DASH 音视频分轨合并成单条流。

两条路径共用同一套 ffmpeg 合并逻辑(`-c copy` 无损,音视频分轨):
- `ffmpeg_mp4_cmd`  合并输出单个 mp4 文件(--download 用);
- `ffmpeg_hls_cmd`  合并切成 HLS 分片(#EXT-X-PLAYLIST-TYPE:EVENT),再由 `serve`
  静态服务给手机/局域网 mpv 播放。

依赖 ffmpeg;解析复用 series.sites,不依赖直播的 FLV 逻辑。
"""
import functools
import os
import shutil
import socket
import subprocess
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer


def ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if not found:
        raise RuntimeError("未找到 ffmpeg,该功能需要它(可 brew install ffmpeg)")
    return found


def lan_ip() -> str:
    """取本机局域网 IP(给手机访问用);UDP connect 不真正发包,只取默认路由出口 IP。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"
    finally:
        s.close()


def _headers_block(headers: dict) -> str:
    return "".join(f"{k}: {v}\r\n" for k, v in (headers or {}).items())


def _ffmpeg_inputs(video: str, audio: str | None, headers: dict) -> list[str]:
    """构建 ffmpeg 输入参数段:`-headers` 是 per-input 选项,必须放在每个 `-i` 之前,
    否则第二个输入(音轨)拉流 403。audio 为 None 时只取单条流(mp4 回退)。"""
    cmd = []
    block = _headers_block(headers)
    for src in ([video, audio] if audio else [video]):
        # B 站 CDN 偶尔会提前关闭 TLS 连接,让 ffmpeg 在 EOF/网络错误后重连。
        cmd += ["-reconnect", "1", "-reconnect_streamed", "1",
                "-reconnect_on_network_error", "1",
                "-reconnect_on_http_error", "4xx,5xx",
                "-reconnect_delay_max", "5"]
        if block:
            cmd += ["-headers", block]
        cmd += ["-i", src]
    return cmd


def ffmpeg_download_cmd(src: str, headers: dict, outfile: str) -> list[str]:
    """下载单条 DASH 轨道;错误检测后才允许进入合并阶段。"""
    cmd = [ffmpeg(), "-hide_banner", "-loglevel", "warning", "-y", "-xerror"]
    cmd += _ffmpeg_inputs(src, None, headers)
    cmd += ["-map", "0:0", "-c", "copy", "-f", "mp4", outfile]
    return cmd


def ffmpeg_merge_cmd(video_file: str, audio_file: str | None, outfile: str) -> list[str]:
    """只合并已落盘并校验过的本地轨道。"""
    cmd = [ffmpeg(), "-hide_banner", "-loglevel", "warning", "-y",
           "-i", video_file]
    if audio_file:
        cmd += ["-i", audio_file, "-map", "0:v:0", "-map", "1:a:0", "-shortest"]
    else:
        cmd += ["-map", "0:0"]
    cmd += ["-c", "copy", "-movflags", "+faststart", "-f", "mp4", outfile]
    return cmd


def probe_complete(path: str) -> bool:
    """让 ffmpeg 完整读取所有数据包;截断、损坏或空文件均视为失败。"""
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        return False
    result = subprocess.run(
        [ffmpeg(), "-hide_banner", "-v", "error", "-xerror", "-i", path,
         "-map", "0:0", "-c", "copy", "-f", "null", "-"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    return result.returncode == 0


def ffmpeg_mp4_cmd(video: str, audio: str | None, headers: dict, outfile: str) -> list[str]:
    """兼容旧调用:直接读取远端轨道并合并;下载流程改用落盘校验路径。"""
    cmd = [ffmpeg(), "-hide_banner", "-y"]
    cmd += _ffmpeg_inputs(video, audio, headers)
    cmd += ["-map", "0:v:0"]
    if audio:
        cmd += ["-map", "1:a:0", "-shortest"]
    cmd += ["-c", "copy", "-movflags", "+faststart", "-f", "mp4", outfile]
    return cmd


def ffmpeg_hls_cmd(video: str, audio: str, headers: dict, outdir: str) -> list[str]:
    """构造 ffmpeg 命令:合并视频+音频、`-c copy` 无损切成 HLS(event 边转边播)。"""
    cmd = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-y"]
    cmd += _ffmpeg_inputs(video, audio, headers)
    cmd += ["-c", "copy",
            "-f", "hls", "-hls_time", "6", "-hls_list_size", "0",
            "-hls_playlist_type", "event",
            "-hls_segment_filename", os.path.join(outdir, "seg_%04d.ts"),
            os.path.join(outdir, "index.m3u8")]
    return cmd


class _Handler(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map,
                      ".m3u8": "application/vnd.apple.mpegurl", ".ts": "video/mp2t"}

    def log_message(self, *a):
        pass

    def copyfile(self, source, outputfile):
        """吞掉客户端提前断开(手机 seek 时常见):只读异常,不是服务端故障。"""
        try:
            super().copyfile(source, outputfile)
        except (BrokenPipeError, ConnectionResetError):
            pass


def serve(outdir: str, port: int):
    """在 0.0.0.0:port 静态服务 outdir 下的 HLS 分片,阻塞直到 Ctrl+C。"""
    httpd = ThreadingHTTPServer(("0.0.0.0", port),
                                functools.partial(_Handler, directory=outdir))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n收到 Ctrl+C,关闭点播代理。", flush=True)
    finally:
        httpd.server_close()
