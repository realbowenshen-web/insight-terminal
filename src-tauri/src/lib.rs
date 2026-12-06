use std::sync::Mutex;

use tauri::Manager;
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;
use tauri_plugin_updater::UpdaterExt;

/// 本机服务的子进程句柄：应用退出时显式 kill，避免 17877 端口残留占用。
struct ServerChild(Mutex<Option<CommandChild>>);

/// `--self-check`：只查更新并下载+验签，不安装、不重启。
/// 用途：装机后确认「远端更新通道真的通」，以及远程排查客户机拿不到更新的原因。
fn spawn_self_check(app: &tauri::AppHandle) {
    let handle = app.clone();
    tauri::async_runtime::spawn(async move {
        println!("[self-check] begin");
        match handle.updater() {
            Ok(updater) => match updater.check().await {
                Ok(Some(update)) => {
                    println!("[self-check] available version = {}", update.version);
                    match update.download(|_chunk, _total| {}, || {}).await {
                        Ok(bytes) => println!(
                            "[self-check] OK: downloaded and signature-verified, {} bytes",
                            bytes.len()
                        ),
                        Err(e) => println!("[self-check] FAIL: download/verify: {e}"),
                    }
                }
                Ok(None) => println!("[self-check] up to date (no newer version)"),
                Err(e) => println!("[self-check] FAIL: check: {e}"),
            },
            Err(e) => println!("[self-check] FAIL: updater init: {e}"),
        }
        std::process::exit(0);
    });
}

pub fn run() {
    let want_self_check = std::env::args().any(|a| a == "--self-check");
    let mut builder = tauri::Builder::default();

    // 单实例：双击第二次不再起第二个 sidecar（否则两个服务抢 17877，第二个必然 bind 失败）。
    // 已在运行则把已有窗口提到前台后退出。
    builder = builder.plugin(tauri_plugin_single_instance::init(|app, _argv, _cwd| {
        if let Some(w) = app.get_webview_window("main") {
            let _ = w.unminimize();
            let _ = w.set_focus();
        }
    }));

    builder
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_process::init())
        .setup(move |app| {
            if want_self_check {
                spawn_self_check(app.handle());
                return Ok(());
            }
            // 启动 Python sidecar（打包时由 externalBin 放进应用包内）。
            // 起不来不阻塞窗口：前端会显示「本机服务未启动」，不伪装成正常。
            match app.shell().sidecar("insight-server") {
                Ok(cmd) => match cmd.spawn() {
                    Ok((mut rx, child)) => {
                        app.manage(ServerChild(Mutex::new(Some(child))));
                        tauri::async_runtime::spawn(async move {
                            while let Some(ev) = rx.recv().await {
                                match ev {
                                    CommandEvent::Stdout(line) | CommandEvent::Stderr(line) => {
                                        println!(
                                            "[insight-server] {}",
                                            String::from_utf8_lossy(&line)
                                        );
                                    }
                                    CommandEvent::Terminated(p) => {
                                        eprintln!("[insight-server] exited: {:?}", p);
                                    }
                                    _ => {}
                                }
                            }
                        });
                    }
                    Err(e) => eprintln!("[insight-server] spawn failed: {e}"),
                },
                Err(e) => eprintln!("[insight-server] sidecar not found: {e}"),
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building insight-terminal")
        .run(|app, event| {
            if let tauri::RunEvent::ExitRequested { .. } = event {
                if let Some(state) = app.try_state::<ServerChild>() {
                    if let Some(child) = state.0.lock().ok().and_then(|mut g| g.take()) {
                        let _ = child.kill();
                    }
                }
            }
        });
}
