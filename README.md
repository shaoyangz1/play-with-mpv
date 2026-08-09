# Play with MPV

用 **IINA/mpv** 播放直播与 B 站番剧的 Tauri 桌面客户端。直播流在 Rust 后端完成解析，并通过本地 FLV 代理自动重签、拼接时间戳，让播放器获得稳定的 localhost 地址。

## 功能

- 直播：虎牙、抖音、斗鱼、哔哩哔哩
- 点播：B 站番剧/影视，支持 DASH 音视频分轨
- 直播断流自愈：上游 EOF 后重新解析并续传
- 桌面界面：解析地址、选集、最近输入、追剧清单，以及 B 站 Cookie 导入
- 外部播放器：macOS 默认 IINA，Windows/Linux 使用 mpv

## 项目结构

这是一个 Rust workspace：

```text
Cargo.toml
crates/
  mpv-core/       直播/点播解析、B 站登录、清晰度选择与追剧数据
  mpv-server/     本地 FLV 转流代理与时间戳拼接
  mpv-tauri/      Tauri 2 桌面客户端和静态前端
    dist/         无需 Node.js 构建的 HTML/CSS/JavaScript 前端
```

## 运行依赖

客户端会启动外部播放器，本身不内嵌视频解码器。

- macOS：[IINA](https://iina.io/) 或 [mpv](https://mpv.io/)
  ```bash
  brew install --cask iina
  # 或
  brew install mpv
  ```
- Windows：[mpv](https://mpv.io/)
  ```powershell
  scoop install mpv
  ```
- Linux：使用系统包管理器安装 mpv

## Windows 构建环境

构建 Tauri 客户端需要：

1. [Rustup](https://rustup.rs/) 与稳定版 MSVC 工具链
2. Visual Studio 2022 Build Tools：
   - Desktop development with C++
   - MSVC C++ build tools
   - Windows 10/11 SDK
3. Microsoft Edge WebView2 Runtime（Windows 11 通常自带）
4. Tauri CLI 2

可在 PowerShell 中安装：

```powershell
winget install --id Rustlang.Rustup -e
winget install --id Microsoft.VisualStudio.2022.BuildTools -e `
  --override "--wait --passive --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
rustup default stable-msvc
cargo install tauri-cli --version "^2" --locked
```

安装 Rustup 后如果当前终端还找不到 `cargo`，请重新打开终端。

## 开发运行

前端是 `crates/mpv-tauri/dist/index.html`，没有 npm、pnpm 或 Node.js 构建步骤。开发模式配置的地址是 `http://localhost:5173`，需要先启动静态文件服务器。

终端一：

```bash
cd crates/mpv-tauri/dist
python -m http.server 5173
```

终端二：

```bash
cd crates/mpv-tauri
cargo tauri dev
```

也可以使用任何能把 `dist` 目录服务在 5173 端口的静态服务器。

## 构建客户端

在 Tauri crate 目录运行：

```bash
cd crates/mpv-tauri
cargo tauri build
```

构建结果位于 workspace 根目录：

```text
target/release/mpv-tauri.exe          # Windows 可执行文件
```

当前 `tauri.conf.json` 没有启用安装包输出，因此默认构建只生成可执行文件。如需 MSI 或 NSIS 安装包，需要先在 `bundle` 配置中启用对应目标。

如果只需要 release 可执行文件，也可以直接使用 Cargo：

```bash
cargo build --release -p mpv-tauri
```

## B 站登录

桌面客户端顶部会显示 B 站登录状态。点击“导入 Cookie”，粘贴浏览器中已登录 B 站账号的 Cookie（至少包含 `SESSDATA`，通常也包含 `bili_jct` 和 `DedeUserID`）并保存。凭据保存在：

```text
%APPDATA%\play-with-mpv\.cookie\bilibili       # Windows
~/Library/Application Support/play-with-mpv/.cookie/bilibili  # macOS
```

之后 B 站直播解析、番剧信息、会员播放地址以及交给播放器的 CDN 请求都会自动带上该 Cookie。Cookie 不会显示在状态栏或日志中。

## 单独运行代理

`mpv-server` 也可以不经过桌面客户端独立运行：

```bash
cargo run -p mpv-server -- <房间地址> [端口] [清晰度] [宽限秒数]
```

示例：

```bash
cargo run -p mpv-server -- https://www.huya.com/lpl 8787 "" 180
```

代理地址为 `http://127.0.0.1:8787/live.flv`。

## 测试与检查

```bash
cargo test --workspace
cargo check --workspace
```

提交前应确保 workspace 测试全部通过。

## 免责声明

仅供个人学习与自用播放，请遵守各平台服务条款，勿用于商业或侵权用途。
