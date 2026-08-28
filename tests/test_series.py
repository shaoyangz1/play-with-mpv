#!/usr/bin/env python3
"""play-with-mvp 点播/番剧模块纯函数单元测试:标准库 unittest,零依赖、不触网。

覆盖:番剧地址解析、选集(集号/latest/正片优先/回退)、mp4/DASH 提流、派发路由。
触网部分(parse 的 HTTP)不在范围。

    uv run -m unittest tests.test_series
"""
import argparse
import unittest
from unittest import mock

from live import common
from series import cli, serve, sites
from series.sites import bilibili as bgm


class TestResolveId(unittest.TestCase):
    def test_ep_and_ss(self):
        self.assertEqual(bgm.resolve_id("https://www.bilibili.com/bangumi/play/ep123456"), ("ep", 123456))
        self.assertEqual(bgm.resolve_id("https://www.bilibili.com/bangumi/play/ss28229"), ("ss", 28229))

    def test_non_bangumi_raises(self):
        with self.assertRaises(RuntimeError):
            bgm.resolve_id("https://www.bilibili.com/video/BV1xx")


class TestPickEpisode(unittest.TestCase):
    def test_ep_exact(self):
        season = {"episodes": [{"id": 1, "cid": 11}, {"id": 2, "cid": 22}]}
        self.assertEqual(bgm._pick_episode(season, "ep", 2)["cid"], 22)

    def test_ss_first(self):
        season = {"episodes": [{"id": 1, "cid": 11}, {"id": 2, "cid": 22}]}
        self.assertEqual(bgm._pick_episode(season, "ss", 28229)["cid"], 11)

    def test_by_number(self):
        season = {"episodes": [{"id": 1, "cid": 11}, {"id": 2, "cid": 22}, {"id": 3, "cid": 33}]}
        self.assertEqual(bgm._pick_episode(season, "ss", 0, episode=2)["cid"], 22)

    def test_by_title_number(self):
        # 列表位置≠正片集号时(混入重制版),按 ep.title 集号匹配优先
        season = {"episodes": [
            {"title": "1重制版", "cid": 1}, {"title": "1", "cid": 10},
            {"title": "2", "cid": 20}, {"title": "3", "cid": 30}]}
        self.assertEqual(bgm._pick_episode(season, "ss", 0, episode=2)["cid"], 20)

    def test_prefers_full_over_pv(self):
        # 同集号有 44s 看点 + 正片时,取时长最长(正片)
        season = {"episodes": [
            {"title": "185", "duration": 44000, "cid": 1},
            {"title": "185", "duration": 1241000, "cid": 2}]}
        self.assertEqual(bgm._pick_episode(season, "ss", 0, episode=185)["cid"], 2)

    def test_title_miss_falls_back_to_index(self):
        season = {"episodes": [{"title": "预告", "cid": 1}, {"title": "正片", "cid": 2}]}
        self.assertEqual(bgm._pick_episode(season, "ss", 0, episode=2)["cid"], 2)

    def test_number_overrides_ep_id(self):
        season = {"episodes": [{"id": 100, "cid": 11}, {"id": 200, "cid": 22}]}
        self.assertEqual(bgm._pick_episode(season, "ep", 100, episode=2)["cid"], 22)

    def test_out_of_range(self):
        season = {"episodes": [{"id": 1, "cid": 11}]}
        self.assertEqual(bgm._pick_episode(season, "ss", 0, episode=5), {})

    def test_latest(self):
        season = {"episodes": [{"id": 1, "cid": 11}, {"id": 2, "cid": 22}, {"id": 3, "cid": 33}]}
        self.assertEqual(bgm._pick_episode(season, "ss", 0, episode="latest")["cid"], 33)

    def test_empty(self):
        self.assertEqual(bgm._pick_episode({"episodes": []}, "ss", 1), {})


class TestStreams(unittest.TestCase):
    def test_from_play_mp4(self):
        play = {"quality": 80, "durl": [{"url": "http://x/v.mp4", "backup_url": ["http://y/v.mp4"]}]}
        s = bgm._streams_from_play(play)
        self.assertEqual(s["1080P"], {"quality": 80, "url": "http://x/v.mp4", "backups": ["http://y/v.mp4"]})

    def test_from_play_empty(self):
        self.assertEqual(bgm._streams_from_play({"durl": []}), {})

    def test_from_dash(self):
        dash = {
            "video": [
                {"id": 120, "codecs": "hev1", "baseUrl": "http://v/4k_h265", "backupUrl": ["http://v2/h265"]},
                {"id": 120, "codecs": "avc1", "baseUrl": "http://v/4k_h264", "backupUrl": ["http://v2/4k"]},
                {"id": 80, "codecs": "avc1", "baseUrl": "http://v/1080", "backup_url": []},
            ],
            "audio": [
                {"id": 30232, "bandwidth": 132000, "baseUrl": "http://a/mid"},
                {"id": 30280, "bandwidth": 192000, "baseUrl": "http://a/hi"},
            ],
        }
        s = bgm._streams_from_dash(dash)
        # 最高档 4K，同 qn 优先 H.264(avc1)，音轨取最高码率
        self.assertEqual(s["4K"]["quality"], 120)
        self.assertEqual(s["4K"]["url"], "http://v/4k_h264")
        self.assertEqual(s["4K"]["audio"], "http://a/hi")
        self.assertEqual(s["4K"]["backups"], ["http://v2/4k"])
        self.assertEqual(s["1080P"]["url"], "http://v/1080")

    def test_from_dash_empty(self):
        self.assertEqual(bgm._streams_from_dash({"video": [], "audio": []}), {})


class TestEpisodeArg(unittest.TestCase):
    def test_parsing(self):
        self.assertEqual(cli._episode_arg("latest"), "latest")
        self.assertEqual(cli._episode_arg("7"), 7)
        for bad in ("abc", "0", "-1"):
            with self.assertRaises(argparse.ArgumentTypeError):
                cli._episode_arg(bad)


class TestPlayerArgs(unittest.TestCase):
    def test_mpv_vod_waits_and_enables_audio_without_eof_reconnect(self):
        with (
            mock.patch.object(common, "mpv_executable", return_value="mpv"),
            mock.patch.object(cli.subprocess, "run") as run,
            mock.patch.object(cli.sys, "platform", "win32"),
        ):
            cli._open_mpv(
                "https://cdn/video.m4s",
                "标题",
                {"Referer": "https://www.bilibili.com/", "User-Agent": "UA"},
                "https://cdn/audio.m4s",
            )

        args = run.call_args.args[0]
        self.assertEqual(run.call_args.kwargs, {"check": False})
        self.assertFalse(any(x.startswith("--stream-lavf-o=") for x in args))
        self.assertIn("--audio-file=https://cdn/audio.m4s", args)
        self.assertIn("--audio=auto", args)
        self.assertIn("--mute=no", args)
        self.assertIn("--audio-device=auto", args)


class TestServe(unittest.TestCase):
    def test_hls_cmd_headers_before_each_input(self):
        # -headers 是 per-input 选项,必须放在每个 -i 之前,否则音轨输入拉流 403
        with mock.patch.object(serve, "ffmpeg", return_value="ffmpeg"):
            cmd = serve.ffmpeg_hls_cmd(
                "https://cdn/v.m4s", "https://cdn/a.m4s",
                {"Referer": "https://www.bilibili.com/"}, "/tmp/out")

        self.assertEqual(cmd[0], "ffmpeg")
        i0, i1 = cmd.index("-i"), cmd.index("-i", cmd.index("-i") + 1)
        self.assertEqual(cmd[i0 - 2], "-headers")   # 视频输入前有 headers
        self.assertEqual(cmd[i1 - 2], "-headers")   # 音频输入前有 headers
        self.assertIn("-reconnect", cmd)
        self.assertIn("-reconnect_on_network_error", cmd)
        self.assertNotIn("-reconnect_at_eof", cmd)
        self.assertIn("https://cdn/v.m4s", cmd)
        self.assertIn("https://cdn/a.m4s", cmd)
        self.assertIn("index.m3u8", cmd[-1])
        self.assertIn("-c", cmd)
        self.assertIn("copy", cmd)

    def test_hls_cmd_omits_headers_when_none(self):
        with mock.patch.object(serve, "ffmpeg", return_value="ffmpeg"):
            cmd = serve.ffmpeg_hls_cmd("v.m4s", "a.m4s", {}, "/tmp/out")
        self.assertNotIn("-headers", cmd)
        self.assertIn("-reconnect", cmd)

    def test_lan_ip_is_a_valid_ipv4(self):
        ip = serve.lan_ip()
        parts = ip.split(".")
        self.assertEqual(len(parts), 4)
        self.assertTrue(all(p.isdigit() and 0 <= int(p) <= 255 for p in parts))

    def test_download_and_merge_commands_separate_remote_inputs(self):
        with mock.patch.object(serve, "ffmpeg", return_value="ffmpeg"):
            download = serve.ffmpeg_download_cmd(
                "https://cdn/video.m4s", {"Referer": "https://www.bilibili.com/"}, "video.m4s")
            merge = serve.ffmpeg_merge_cmd("video.m4s", "audio.m4s", "out.mp4.part")

        self.assertIn("-xerror", download)
        self.assertIn("-reconnect_on_http_error", download)
        self.assertIn("-f", download)
        self.assertEqual(download[download.index("-f") + 1], "mp4")
        self.assertEqual(download[-1], "video.m4s")
        self.assertNotIn("https://cdn/video.m4s", merge)
        self.assertIn("-shortest", merge)
        self.assertEqual(merge[merge.index("-f") + 1], "mp4")
        self.assertEqual(merge[-1], "out.mp4.part")

    def test_probe_complete_reads_packets_with_ffmpeg(self):
        with (
            mock.patch.object(serve, "ffmpeg", return_value="ffmpeg"),
            mock.patch.object(serve.os.path, "isfile", return_value=True),
            mock.patch.object(serve.os.path, "getsize", return_value=1024),
            mock.patch.object(serve.subprocess, "run") as run,
        ):
            run.return_value.returncode = 0
            self.assertTrue(serve.probe_complete("video.m4s"))
        args = run.call_args.args[0]
        self.assertIn("-xerror", args)
        self.assertEqual(args[-3:], ["-f", "null", "-"])

    def test_mp4_cmd_single_stream_when_no_audio(self):
        # 无音轨(mp4 回退)时只取单条输入,不额外带 -i
        with mock.patch.object(serve, "ffmpeg", return_value="ffmpeg"):
            cmd = serve.ffmpeg_mp4_cmd("v.mp4", None, {}, "out.mp4")
        self.assertEqual(cmd.count("-i"), 1)
        self.assertIn("out.mp4", cmd[-1])
        self.assertIn("+faststart", cmd)
        self.assertNotIn("-headers", cmd)
        self.assertIn("-reconnect", cmd)

    def test_mp4_cmd_headers_before_each_input(self):
        with mock.patch.object(serve, "ffmpeg", return_value="ffmpeg"):
            cmd = serve.ffmpeg_mp4_cmd(
                "v.m4s", "a.m4s", {"Referer": "https://www.bilibili.com/"}, "out.mp4")
        self.assertEqual(cmd.count("-i"), 2)
        i0, i1 = cmd.index("-i"), cmd.index("-i", cmd.index("-i") + 1)
        self.assertEqual(cmd[i0 - 2], "-headers")
        self.assertEqual(cmd[i1 - 2], "-headers")


class TestSafeName(unittest.TestCase):
    def test_strips_path_separators_and_illegal(self):
        self.assertEqual(cli._safe_name('凡人修仙传 187 "慕兰之战"'), '凡人修仙传 187 慕兰之战')
        self.assertEqual(cli._safe_name("a/b\\c:d*e?f<g>h|i"), "abcdefghi")

    def test_empty_falls_back(self):
        self.assertEqual(cli._safe_name("///"), "download")


class TestDispatch(unittest.TestCase):
    def test_routes_to_bilibili(self):
        self.assertIs(sites.get_site("https://www.bilibili.com/bangumi/play/ep1"), bgm)

    def test_play_headers_referer(self):
        self.assertEqual(sites.play_headers("https://www.bilibili.com/bangumi/play/ep1")["Referer"],
                         "https://www.bilibili.com/")

    def test_unsupported_raises(self):
        with self.assertRaises(RuntimeError):
            sites.get_site("https://www.huya.com/lpl")


if __name__ == "__main__":
    unittest.main(verbosity=2)
