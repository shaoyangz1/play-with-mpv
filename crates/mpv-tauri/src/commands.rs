//! Tauri Command 实现：解析房间、启动代理、打开播放器、追剧管理。

use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::sync::Arc;
use tauri::State;
use tokio::sync::oneshot;

use crate::AppState;

/// 房间/番剧元信息。
#[derive(Debug, Serialize)]
pub struct RoomMeta {
    pub rid: String,
    pub nick: Option<String>,
    pub title: Option<String>,
    pub living: bool,
    pub platform: String,
}

/// 追剧条目。
#[derive(Debug, Serialize, Deserialize, Clone)]
pub struct WatchEntry {
    pub url: String,
    pub nick: String,
    pub total: usize,
}

/// 解析房间信息（输入 URL → 返回元数据，不启动播放）。
#[tauri::command]
pub async fn parse_room(state: State<'_, Arc<AppState>>, url: String) -> Result<RoomMeta, String> {
    let info = mpv_core::platforms::parse(&state.client, &url)
        .await
        .map_err(|e| format!("解析失败: {e}"))?;

    Ok(RoomMeta {
        rid: info.rid,
        nick: info.nick,
        title: info.title,
        living: info.living,
        platform: "live".into(),
    })
}

/// 启动本地 FLV 代理，返回端口号。
#[tauri::command]
pub async fn start_proxy(
    state: State<'_, Arc<AppState>>,
    url: String,
    quality: Option<String>,
) -> Result<u16, String> {
    if let Some(shutdown) = state.proxy_shutdown.lock().await.take() {
        let _ = shutdown.send(());
    }
    let port = find_free_port().await;
    let room = url;
    let (shutdown_tx, shutdown_rx) = oneshot::channel();
    let (error_tx, mut error_rx) = oneshot::channel();

    let state_clone = state.inner().clone();
    tokio::spawn(async move {
        if let Err(error) = mpv_server::run_with_shutdown(room, port, quality, 0, async move {
            let _ = shutdown_rx.await;
        })
        .await
        {
            let _ = error_tx.send(error.to_string());
        }
    });

    // 等待代理就绪
    for _ in 0..30 {
        match reqwest::get(format!("http://127.0.0.1:{port}/__ping__")).await {
            Ok(_) => {
                let mut p = state_clone.proxy_port.lock().await;
                *p = port;
                *state_clone.proxy_shutdown.lock().await = Some(shutdown_tx);
                return Ok(port);
            }
            Err(_) => {
                if let Ok(error) = error_rx.try_recv() {
                    return Err(format!("代理启动失败: {error}"));
                }
                tokio::time::sleep(std::time::Duration::from_millis(100)).await;
            }
        }
    }
    let _ = shutdown_tx.send(());
    Err("代理启动超时".into())
}

/// 关闭本地代理。
#[tauri::command]
pub async fn stop_proxy(state: State<'_, Arc<AppState>>) -> Result<(), String> {
    if let Some(shutdown) = state.proxy_shutdown.lock().await.take() {
        let _ = shutdown.send(());
    }
    let mut port = state.proxy_port.lock().await;
    *port = 0;
    Ok(())
}

/// 调用系统播放器打开流地址。
#[cfg(target_os = "macos")]
#[tauri::command]
pub async fn open_player(
    url: String,
    source_url: Option<String>,
    title: String,
    audio: Option<String>,
    _headers: Option<HashMap<String, String>>,
    reconnect: bool,
) -> Result<(), String> {
    use std::process::Command;

    let headers = mpv_core::series::play_headers(source_url.as_deref().unwrap_or(&url));
    let iina_url =
        mpv_core::common::iina_url(&title, &url, Some(&headers), audio.as_deref(), reconnect);
    Command::new("open")
        .args(["-a", "IINA", &iina_url])
        .spawn()
        .map_err(|e| format!("无法启动 IINA: {e}"))?;
    Ok(())
}

#[cfg(not(target_os = "macos"))]
fn find_mpv() -> Option<std::path::PathBuf> {
    use std::path::PathBuf;

    if let Ok(output) = std::process::Command::new("where.exe")
        .arg("mpv.exe")
        .output()
    {
        if output.status.success() {
            if let Some(path) = String::from_utf8_lossy(&output.stdout).lines().next() {
                let path = PathBuf::from(path.trim());
                if path.is_file() {
                    return Some(path);
                }
            }
        }
    }

    if let Ok(user_profile) = std::env::var("USERPROFILE") {
        let path = PathBuf::from(user_profile)
            .join("scoop")
            .join("apps")
            .join("mpv")
            .join("current")
            .join("mpv.exe");
        if path.is_file() {
            return Some(path);
        }
    }

    if let Ok(local_app_data) = std::env::var("LOCALAPPDATA") {
        let path = PathBuf::from(local_app_data)
            .join("Microsoft")
            .join("WinGet")
            .join("Links")
            .join("mpv.exe");
        if path.is_file() {
            return Some(path);
        }
    }

    if let Ok(program_files) = std::env::var("ProgramFiles") {
        let path = PathBuf::from(program_files)
            .join("MPV Player")
            .join("mpv.exe");
        if path.is_file() {
            return Some(path);
        }
    }

    None
}

#[cfg(target_os = "windows")]
fn find_scoop() -> Option<std::path::PathBuf> {
    use std::path::PathBuf;

    if let Ok(output) = std::process::Command::new("where.exe")
        .arg("scoop.cmd")
        .output()
    {
        if output.status.success() {
            if let Some(path) = String::from_utf8_lossy(&output.stdout).lines().next() {
                let path = PathBuf::from(path.trim());
                if path.is_file() {
                    return Some(path);
                }
            }
        }
    }
    std::env::var("USERPROFILE").ok().and_then(|profile| {
        let path = PathBuf::from(profile)
            .join("scoop")
            .join("shims")
            .join("scoop.cmd");
        path.is_file().then_some(path)
    })
}

#[cfg(target_os = "windows")]
fn find_winget() -> Option<std::path::PathBuf> {
    use std::path::PathBuf;

    if let Ok(output) = std::process::Command::new("where.exe")
        .arg("winget.exe")
        .output()
    {
        if output.status.success() {
            if let Some(path) = String::from_utf8_lossy(&output.stdout).lines().next() {
                let path = PathBuf::from(path.trim());
                if path.is_file() {
                    return Some(path);
                }
            }
        }
    }
    std::env::var("LOCALAPPDATA")
        .ok()
        .and_then(|local_app_data| {
            let path = PathBuf::from(local_app_data)
                .join("Microsoft")
                .join("WindowsApps")
                .join("winget.exe");
            path.is_file().then_some(path)
        })
}

#[derive(Debug, Serialize)]
pub struct PlayerStatus {
    pub found: bool,
    pub path: Option<String>,
    pub version: Option<String>,
    pub scoop_found: bool,
    pub winget_found: bool,
}

#[cfg(target_os = "windows")]
#[tauri::command]
pub fn mpv_status() -> Result<PlayerStatus, String> {
    let Some(path) = find_mpv() else {
        return Ok(PlayerStatus {
            found: false,
            path: None,
            version: None,
            scoop_found: find_scoop().is_some(),
            winget_found: find_winget().is_some(),
        });
    };
    let output = std::process::Command::new(&path)
        .arg("--version")
        .output()
        .map_err(|e| format!("无法执行 mpv（{}）: {e}", path.display()))?;
    if !output.status.success() {
        return Err(format!("mpv 检测失败: {}", output.status));
    }
    let version = String::from_utf8_lossy(&output.stdout)
        .lines()
        .next()
        .map(str::to_string);
    Ok(PlayerStatus {
        found: true,
        path: Some(path.display().to_string()),
        version,
        scoop_found: find_scoop().is_some(),
        winget_found: find_winget().is_some(),
    })
}

#[cfg(all(not(target_os = "macos"), not(target_os = "windows")))]
#[tauri::command]
pub fn mpv_status() -> Result<PlayerStatus, String> {
    let Some(path) = find_mpv() else {
        return Ok(PlayerStatus {
            found: false,
            path: None,
            version: None,
            scoop_found: false,
            winget_found: false,
        });
    };
    let output = std::process::Command::new(&path)
        .arg("--version")
        .output()
        .map_err(|e| format!("无法执行 mpv（{}）: {e}", path.display()))?;
    if !output.status.success() {
        return Err(format!("mpv 检测失败: {}", output.status));
    }
    Ok(PlayerStatus {
        found: true,
        path: Some(path.display().to_string()),
        version: String::from_utf8_lossy(&output.stdout)
            .lines()
            .next()
            .map(str::to_string),
        scoop_found: false,
        winget_found: false,
    })
}

#[cfg(target_os = "macos")]
#[tauri::command]
pub fn mpv_status() -> Result<PlayerStatus, String> {
    Ok(PlayerStatus {
        found: true,
        path: Some("IINA".into()),
        version: Some("macOS 默认播放器".into()),
        scoop_found: false,
        winget_found: false,
    })
}

#[cfg(target_os = "windows")]
#[tauri::command]
pub async fn install_mpv() -> Result<(), String> {
    let mut command = if let Some(scoop) = find_scoop() {
        let mut command = tokio::process::Command::new("cmd.exe");
        command.args([
            "/D",
            "/S",
            "/C",
            &format!("\"{}\" install mpv", scoop.display()),
        ]);
        command
    } else if let Some(winget) = find_winget() {
        let mut command = tokio::process::Command::new(winget);
        command.args([
            "install",
            "--id",
            "shinchiro.mpv",
            "--exact",
            "--silent",
            "--accept-package-agreements",
            "--accept-source-agreements",
            "--disable-interactivity",
        ]);
        command
    } else {
        return Err(
            "未找到 Scoop 或 Winget。请手动安装 mpv，并确保 mpv.exe 已加入系统 PATH".into(),
        );
    };
    let output = tokio::time::timeout(std::time::Duration::from_secs(600), command.output())
        .await
        .map_err(|_| "安装超时（10 分钟）；请检查网络后重试".to_string())?
        .map_err(|e| format!("无法启动 mpv 安装程序: {e}"))?;
    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr).trim().to_string();
        let stdout = String::from_utf8_lossy(&output.stdout).trim().to_string();
        let detail = if stderr.is_empty() { stdout } else { stderr };
        return Err(format!("安装失败（{}）: {}", output.status, detail));
    }
    if find_mpv().is_none() {
        return Err("安装命令已完成，但仍未找到 mpv.exe；请重新打开客户端后检测".into());
    }
    Ok(())
}

#[cfg(not(target_os = "windows"))]
#[tauri::command]
pub async fn install_mpv() -> Result<(), String> {
    Err("一键安装目前仅支持 Windows".into())
}

#[cfg(not(target_os = "macos"))]
#[tauri::command]
pub async fn open_player(
    url: String,
    source_url: Option<String>,
    title: String,
    audio: Option<String>,
    _headers: Option<HashMap<String, String>>,
    reconnect: bool,
) -> Result<(), String> {
    use std::process::Command;

    let mut args = vec![
        format!("--force-media-title={title}"),
        "--ytdl=no".to_string(),
    ];
    if reconnect {
        args.push(format!("--stream-lavf-o={}", mpv_core::common::RECONNECT));
    }
    let headers = mpv_core::series::play_headers(source_url.as_deref().unwrap_or(&url));
    if let Some(referer) = headers.get("Referer") {
        args.push(format!("--referrer={referer}"));
    }
    if let Some(user_agent) = headers.get("User-Agent") {
        args.push(format!("--user-agent={user_agent}"));
    }
    if let Some(cookie) = headers.get("Cookie") {
        args.push(format!("--http-header-fields=Cookie: {cookie}"));
    }
    if let Some(a) = &audio {
        args.push(format!("--audio-file={a}"));
    }
    args.push(url);

    let mpv = find_mpv().ok_or_else(|| {
        "找不到 mpv.exe；请先执行 `scoop install mpv`，或把 mpv 加入系统 PATH".to_string()
    })?;
    let mut child = Command::new(&mpv)
        .args(&args)
        .spawn()
        .map_err(|e| format!("无法启动 mpv（{}）: {e}", mpv.display()))?;
    tokio::time::sleep(std::time::Duration::from_millis(400)).await;
    if let Some(status) = child
        .try_wait()
        .map_err(|e| format!("无法检查 mpv 状态: {e}"))?
    {
        return Err(format!("mpv 启动后立即退出: {status}"));
    }
    Ok(())
}

/// 获取番剧分集列表。
#[tauri::command]
pub async fn get_series_info(
    state: State<'_, Arc<AppState>>,
    url: String,
) -> Result<serde_json::Value, String> {
    let info = mpv_core::series::get_season_info(&state.client, &url)
        .await
        .map_err(|e| format!("解析失败: {e}"))?;

    let episodes: Vec<serde_json::Value> = info
        .episodes
        .iter()
        .map(|e| {
            serde_json::json!({
                "id": e.id,
                "cid": e.cid,
                "bvid": e.bvid,
                "title": e.title,
                "long_title": e.long_title,
                "duration": e.duration,
            })
        })
        .collect();

    Ok(serde_json::json!({
        "kind": info.kind,
        "num": info.num,
        "nick": info.nick,
        "episodes": episodes,
        "season_id": info.season_id,
    }))
}

/// 解析番剧指定集播放流。
#[tauri::command]
pub async fn parse_series_episode(
    state: State<'_, Arc<AppState>>,
    url: String,
    episode: Option<String>,
) -> Result<serde_json::Value, String> {
    let info = mpv_core::series::parse(&state.client, &url, episode.as_deref())
        .await
        .map_err(|e| format!("解析失败: {e}"))?;

    let streams: Vec<serde_json::Value> = info
        .streams
        .iter()
        .map(|(name, s)| {
            serde_json::json!({
                "name": name,
                "quality": s.quality,
                "url": s.url,
                "backups": s.backups,
                "audio": s.audio,
            })
        })
        .collect();

    Ok(serde_json::json!({
        "rid": info.rid,
        "nick": info.nick,
        "title": info.title,
        "living": info.living,
        "streams": streams,
        "episode_count": info.episode_count,
        "season_id": info.season_id,
    }))
}

/// 查询 B 站登录凭据是否存在。
#[tauri::command]
pub fn bilibili_login_status() -> bool {
    mpv_core::auth::bilibili::has_cookie()
}

/// 导入 B 站导出的 Cookie 字符串。
#[tauri::command]
pub fn bilibili_import_cookie(cookie: String) -> Result<(), String> {
    let cookie = cookie.trim();
    if cookie.is_empty() {
        return Err("Cookie 为空".into());
    }
    mpv_core::auth::bilibili::save_cookie(cookie).map_err(|e| format!("保存 Cookie 失败: {e}"))
}
/// 追剧清单：列出所有。
#[tauri::command]
pub async fn watchlist_list() -> Result<Vec<WatchEntry>, String> {
    mpv_core::series::watchlist::load()
        .map(|entries| {
            entries
                .into_iter()
                .map(|entry| WatchEntry {
                    url: entry.url,
                    nick: entry.nick,
                    total: entry.total,
                })
                .collect()
        })
        .map_err(|e| format!("读取失败: {e}"))
}

/// 追剧清单：添加。
#[tauri::command]
pub async fn watchlist_add(url: String, nick: String, total: usize) -> Result<(), String> {
    mpv_core::series::watchlist::add(&url, &nick, total).map_err(|e| format!("保存失败: {e}"))
}

/// 追剧清单：删除。
#[tauri::command]
pub async fn watchlist_remove(url: String) -> Result<(), String> {
    mpv_core::series::watchlist::remove(&url).map_err(|e| format!("删除失败: {e}"))
}

/// 找到本地可用端口。
async fn find_free_port() -> u16 {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    listener.local_addr().unwrap().port()
}
