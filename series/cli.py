#!/usr/bin/env python3
"""play-with-mvp 点播命令入口(番剧/影视)。

    uv run python series_cli.py <番剧地址> [选项]

点播是完整文件、无断流问题:本机用 mpv 直连(音视频分轨靠 --audio-file 合并);
手机/局域网用 --serve 起本地 HLS 转推;--download 下载合并成单个 mp4。

选项:
    --quality Q     清晰度显示名或 qn(如 1080P / 4K / HDR / 112),默认最高
    --line K        选第 K 条线路(0 起),默认 0
    --title T       自定义播放器窗口标题,默认用分集标题
    --episode N     选集:第 N 集(1 起)或 latest(最新一集)
    --print         只解析打印各清晰度/线路地址,不打开播放器
    --serve         本地 HLS 转推:合并音视频,打印 m3u8 地址供手机/局域网 mpv 播放
    --port P        serve 模式端口,默认 8788
    --download      下载合并成单个 mp4 文件(--output 指定路径)
    --output O      下载输出路径,默认用分集标题命名存到当前目录
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

from live import common

from . import serve, sites

_WATCHLIST = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          ".series_watchlist")


def _open_mpv(url, title, headers, audio=None):
    args = [common.mpv_executable(), url, f"--force-media-title={title}", "--ytdl=no",
            "--audio=auto", "--mute=no"]
    if sys.platform == "win32":
        args.append("--audio-device=auto")
    if audio:                                        # DASH:独立音轨
        args.append(f"--audio-file={audio}")
    if headers.get("Referer"):
        args.append(f"--referrer={headers['Referer']}")
    if headers.get("User-Agent"):
        args.append(f"--user-agent={headers['User-Agent']}")
    subprocess.run(args, check=False)


def _episode_arg(s):
    """--episode 取值:正整数(第几集,1 起)或 'latest'(最新一集)。"""
    if s == "latest":
        return "latest"
    try:
        n = int(s)
    except ValueError:
        raise argparse.ArgumentTypeError("需为正整数或 latest")
    if n < 1:
        raise argparse.ArgumentTypeError("需 >= 1")
    return n


def main(argv: list[str] | None = None, *, prog: str = "mpv-series") -> int:
    av = argv or []
    # 子命令: add / list
    if av and av[0] in {"add", "list"}:
        return _watchlist_cmd(av, prog)

    ap = argparse.ArgumentParser(prog=prog)
    ap.add_argument("url", help="番剧/影视地址,如 https://www.bilibili.com/bangumi/play/ss28747 或 ep123")
    ap.add_argument("--quality", default=None)
    ap.add_argument("--line", type=int, default=0)
    ap.add_argument("--title", default=None)
    ap.add_argument("--episode", "--ep", type=_episode_arg, default=None, metavar="N|latest",
                    help="选集:第 N 集(1 起)或 latest(最新一集)")
    ap.add_argument("--print", dest="print_only", action="store_true",
                    help="只解析打印各清晰度/线路地址,不打开播放器")
    ap.add_argument("--serve", dest="serve", action="store_true",
                    help="本地 HLS 转推:合并音视频,打印 m3u8 地址供手机/局域网 mpv 播放")
    ap.add_argument("--port", type=int, default=8788,
                    help="serve 模式端口,默认 8788")
    ap.add_argument("--download", dest="download", action="store_true",
                    help="下载合并成单个 mp4 文件(--output 指定路径)")
    ap.add_argument("--output", "--out", dest="output", default=None,
                    help="下载输出路径,默认用分集标题命名存到当前目录")
    a = ap.parse_args(argv)
    try:
        return play(a.url, a)
    except KeyboardInterrupt:
        print("\n已退出")
        return 0


def _load_watchlist():
    if not os.path.exists(_WATCHLIST):
        return []
    try:
        with open(_WATCHLIST, "r", encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError:
        return []


def _save_watchlist(items):
    with open(_WATCHLIST, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)


def _watchlist_cmd(argv, prog):
    if argv[0] == "list":
        items = _load_watchlist()
        if not items:
            print("追剧列表为空。用 {0} add <番剧地址> 添加。".format(prog))
            return 0
        for i, it in enumerate(items, 1):
            print(f"  {i}. {it['nick']}（共 {it['total']} 集）\n     {it['url']}")
        return 0
    # add
    if len(argv) < 2:
        print("用法: {0} add <番剧地址>".format(prog))
        return 1
    url = argv[1]
    items = _load_watchlist()
    if any(it["url"] == url for it in items):
        print("已在追剧列表中。")
        return 0
    try:
        info = sites.get_season_info(url)
    except Exception as e:
        print(f"无法解析番剧: {e}")
        return 1
    eps = info["episodes"]
    total = max((int(e["title"]) for e in eps if e["title"].isdigit()), default=len(eps))
    items.append({"url": url, "nick": info["nick"], "total": total})
    _save_watchlist(items)
    print(f"已添加: {info['nick']}（共 {total} 集）")
    return 0


def _resolve(url, a, total=None):
    """解析一集,返回 (headers, url, title, audio) 或全是 None。"""
    info = sites.parse(url, episode=a.episode)
    headers = sites.play_headers(url)
    nick = info["nick"]
    if total and total > 1:
        nick += f"（共 {total} 集，当前第 {a.episode} 集）"
    print(f"番名 : {nick}")
    print(f"标题 : {info['title']}")
    if not info["living"]:
        print("未取到可播放内容(可能未上线或地区限制)。")
        return None, None, None, None

    name, stream = common.pick(info, a.quality)
    if stream is None:
        print("未取到可播放的流。")
        return None, None, None, None
    title = a.title or info.get("title") or info.get("nick")
    urls = [stream["url"]] + stream["backups"]
    url_pick = urls[a.line % len(urls)]
    audio = stream.get("audio")
    print(f"清晰度 : {name}")

    if a.print_only:
        for n, s in sorted(info["streams"].items(), key=lambda x: -x[1]["quality"]):
            print(f"\n[{n}] quality={s['quality']} 线路数={1 + len(s['backups'])}")
            for i, x in enumerate([s["url"]] + s["backups"]):
                print(f"  线路{i}: {x}")
            if s.get("audio"):
                print(f"  音轨 : {s['audio']}")
        return None, None, None, None

    return headers, url_pick, title, audio


def _serve(video, audio, headers, title, port):
    """ffmpeg 合并音视频 → HLS 分片 → 本地 HTTP 转推(供手机/局域网 mpv)。

    阻塞直到 Ctrl+C。点播是完整文件,无断流,ffmpeg `-c copy` 实时边转边播。"""
    if not audio:
        print("该清晰度无独立音轨(非 DASH 分轨),serve 转推需要音视频分轨。")
        return 1
    outdir = tempfile.mkdtemp(prefix="mpv-series-")
    proc = subprocess.Popen(serve.ffmpeg_hls_cmd(video, audio, headers, outdir))
    print(f"转推中:{title}")
    print(f"手机/局域网播放:http://{serve.lan_ip()}:{port}/index.m3u8")
    print(f"本机播放:http://127.0.0.1:{port}/index.m3u8")
    print("Ctrl+C 结束转推。")
    try:
        serve.serve(outdir, port)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(outdir, ignore_errors=True)
    return 0


def _safe_name(title: str) -> str:
    """把标题净化为安全文件名:去掉路径分隔与非法字符,空则回退。"""
    keep = "".join(c for c in title if c not in '/\\:*?"<>|' and ord(c) >= 32).strip()
    return keep or "download"


def _download(video, audio, headers, title, output):
    """分别下载 DASH 轨道并校验,最后无损合并为 mp4。

    CDN 中断时整轮重试会重新解析临时 URL，避免 ffmpeg 用残缺输入仍返回成功。
    """
    outfile = os.path.abspath(output or (_safe_name(title) + ".mp4"))
    parent = os.path.dirname(outfile)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmpdir = tempfile.mkdtemp(prefix="mpv-series-download-", dir=parent or None)
    video_file = os.path.join(tmpdir, "video.m4s")
    audio_file = os.path.join(tmpdir, "audio.m4s") if audio else None
    part_file = outfile + ".part"
    print(f"下载中:{title} → {outfile}")
    try:
        for label, src, dest in (("视频", video, video_file), ("音频", audio, audio_file)):
            if not src:
                continue
            print(f"  下载{label}轨道…")
            code = subprocess.call(serve.ffmpeg_download_cmd(src, headers, dest))
            if code or not serve.probe_complete(dest):
                print(f"{label}轨道下载不完整,本集将重新解析后重试。")
                return 75
        if os.path.exists(part_file):
            os.remove(part_file)
        code = subprocess.call(serve.ffmpeg_merge_cmd(video_file, audio_file, part_file))
        if code or not serve.probe_complete(part_file):
            print("合并后的文件校验失败。")
            return 1
        os.replace(part_file, outfile)
        return 0
    finally:
        if os.path.exists(part_file):
            os.remove(part_file)
        shutil.rmtree(tmpdir, ignore_errors=True)


def play(url, a):
    # 取分集列表
    season = sites.get_season_info(url)
    eps = season["episodes"]
    total = max(
        (int(e["title"]) for e in eps if e["title"].isdigit()),
        default=len(eps))

    # 未指定集数时:交互选择,回车默认最新
    interactive = False
    if not a.print_only:
        if a.episode is None:
            interactive = True
            if len(eps) > 1:
                print(f"番名 : {season['nick']}（共 {total} 集）")
                print(f"输入集数 1-{total},回车默认最新")
                try:
                    choice = input().strip()
                except (EOFError, KeyboardInterrupt):
                    print("\n已退出")
                    return 0
                if choice:
                    a.episode = int(choice)
                else:
                    a.episode = total
        elif a.episode == "latest":
            a.episode = total

    while True:
        headers, url_pick, title, audio = _resolve(url, a, total)
        if headers is None:
            return 1 if not a.print_only else 0
        if a.print_only:
            return 0

        if a.serve:
            return _serve(url_pick, audio, headers, title, a.port)

        if a.download:
            for attempt in range(1, 4):
                code = _download(url_pick, audio, headers, title, a.output)
                if code != 75:
                    return code
                if attempt < 3:
                    print(f"第 {attempt} 次下载不完整,重新解析播放地址后重试…")
                    headers, url_pick, title, audio = _resolve(url, a, total)
                    if headers is None:
                        return 1
            print("连续 3 次下载不完整,请稍后重试或更换清晰度。")
            return 1

        _open_mpv(url_pick, title, headers, audio)

        if not interactive:
            return 0

        # 找下一集,没有则退出
        nxt = a.episode + 1
        hits = [e for e in eps if str(e.get("title", "")).strip() == str(nxt)]
        if not hits:
            return 0

        print(f"\n继续播放下一集? [Y/n]", end="", flush=True)
        try:
            ans = input().strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\n已退出")
            return 0
        if ans and ans != "y":
            return 0
        a.episode = nxt


if __name__ == "__main__":
    raise SystemExit(main())
