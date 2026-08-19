#!/usr/bin/env python3
"""play-with-mvp 点播(番剧/影视)命令入口。

    uv run python series_cli.py <番剧地址> [选项]

详见 `uv run python series_cli.py --help`。直播用 live_cli.py。
"""
from series.cli import main

raise SystemExit(main())
