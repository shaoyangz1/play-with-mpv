#!/usr/bin/env python3
"""play-with-mvp 直播命令入口。

    uv run python live_cli.py <直播间地址> [选项]

详见 `uv run python live_cli.py --help`。点播用 series_cli.py。
"""
from live.cli import main

raise SystemExit(main())
