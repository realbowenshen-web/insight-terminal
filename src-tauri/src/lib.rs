use std::sync::Mutex;

use tauri::Manager;
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

/// 本机服务的子进程句柄：应用退出时显式 kill，避免 17877 端口残留占用。
struct ServerChild(Mutex<Option<CommandChild>>);

pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_process::init())
        .setup(|app| {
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
                                        println!("[insight-server] {}", String::from_utf8_lossy(&line));
                                    }
                                    CommandEvent::Terminated(p) => {
                                        eprintln!("[insight-server] 退出: {:?}", p);
                                    }
                                    _ => {}
                                }
                            }
                        });
                    }
                    Err(e) => eprintln!("[insight-server] 启动失败: {e}"),
                },
                Err(e) => eprintln!("[insight-server] 找不到 sidecar: {e}"),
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
