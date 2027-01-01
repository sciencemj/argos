//! Argos desktop app (PLAN Phase 12). Starts the Argos server (a PyInstaller folder in
//! Contents/Resources),
//! shows it in a window once it answers, and stays in the menu bar when the window is
//! closed so other devices, sync, jobs and notices keep working.

#[cfg(target_os = "macos")]
mod macos;
mod menu;
mod update;

use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::sync::Mutex;
use std::time::{Duration, Instant};

use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{
    AppHandle, Emitter, Manager, RunEvent, Url, Webview, WebviewUrl, WebviewWindow,
    WebviewWindowBuilder, WindowEvent,
};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, Shortcut, ShortcutState};
use tauri_plugin_notification::NotificationExt;
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

const PORT: u16 = 8000;
const QUICK_SHORTCUT: &str = "CommandOrControl+Shift+Space";
const START_TIMEOUT: Duration = Duration::from_secs(90);

/// The app that was in front when quick capture opened (its pid): closing quick capture
/// gives it the focus back — Argos' own window, or whatever the user was working in.
struct QuickFrom(Mutex<Option<i32>>);

/// The running server, so it can be stopped when the app quits.
struct Server(Mutex<Option<CommandChild>>);

fn base_url() -> String {
    format!("http://127.0.0.1:{PORT}")
}

/// Whether a window's page is one the Argos server serves (not the loading page).
fn on_app(url: &str, base: &str) -> bool {
    url.strip_prefix(base)
        .is_some_and(|rest| rest.starts_with('/'))
}

fn data_dir() -> PathBuf {
    if cfg!(test) {
        // A folder per test: never the user's own data, nor its language.
        let test = format!(
            "argos-{}-{:?}",
            std::process::id(),
            std::thread::current().id()
        );
        return std::env::temp_dir().join(test);
    }
    let home = std::env::var_os("HOME")
        .map(PathBuf::from)
        .unwrap_or_default();
    home.join("Library/Application Support/Argos")
}

/// The wording in the app's language, which the server keeps in this file (api.py) so that
/// it is known before the server is up. No file yet: Korean.
pub(crate) fn t<T>(ko: T, en: T) -> T {
    let saved = std::fs::read_to_string(data_dir().join("language"));
    if saved.is_ok_and(|language| language.trim() == "en") {
        en
    } else {
        ko
    }
}

/// Where the one-file server of Argos 0.2.3 and earlier unpacked itself (`_MEI…`
/// folders, ~200 MB each when a run did not exit cleanly). The server is a folder in the
/// app now and unpacks nothing, so whatever is left there goes.
fn remove_old_runtime() {
    let home = std::env::var_os("HOME")
        .map(PathBuf::from)
        .unwrap_or_default();
    let _ = std::fs::remove_dir_all(home.join("Library/Caches/Argos/runtime"));
}

/// The server program: `argos-server/argos-server` among the app's resources
/// (tauri.conf.json bundle.macOS.files). A debug build run from the checkout (`tauri dev`)
/// uses the folder `make app` built.
fn server_program(app: &AppHandle) -> Result<PathBuf, String> {
    let bundled = app
        .path()
        .resource_dir()
        .map(|dir| dir.join("argos-server/argos-server"));
    if let Ok(program) = &bundled {
        if program.is_file() {
            return Ok(program.clone());
        }
    }
    #[cfg(debug_assertions)]
    {
        let built = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("../build/dist/argos-server/argos-server");
        if built.is_file() {
            return Ok(built);
        }
    }
    let what = t("서버 파일을 찾지 못했어요", "Couldn't find the server file");
    Err(match bundled {
        Ok(program) => format!("{what}: {}", program.display()),
        Err(e) => format!("{what}: {e}"),
    })
}

/// Is an Argos server answering on the port? (a plain HTTP/1.0 GET, no client library)
fn argos_answers() -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], PORT));
    let Ok(mut stream) = TcpStream::connect_timeout(&addr, Duration::from_millis(500)) else {
        return false;
    };
    let _ = stream.set_read_timeout(Some(Duration::from_secs(3)));
    let request = "GET /api/v1/health HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n";
    if stream.write_all(request.as_bytes()).is_err() {
        return false;
    }
    let mut reply = String::new();
    let _ = stream.read_to_string(&mut reply);
    reply.starts_with("HTTP/1.1 200") && reply.contains("\"status\":\"ok\"")
}

fn port_taken() -> bool {
    TcpStream::connect_timeout(
        &SocketAddr::from(([127, 0, 0, 1], PORT)),
        Duration::from_millis(300),
    )
    .is_ok()
}

/// Shows a line on the start page (bundled index.html) while the server starts.
fn status(app: &AppHandle, text: &str, failed: bool) {
    eprintln!("argos: {text}");
    if let Some(window) = app.get_webview_window("main") {
        let text = serde_json::to_string(text).unwrap_or_default();
        let _ = window.eval(format!(
            "window.setStatus && window.setStatus({text}, {failed})"
        ));
    }
}

fn the_app_bundle() -> Option<PathBuf> {
    // …/Argos.app/Contents/MacOS/argos-desktop → …/Argos.app
    let exe = std::env::current_exe().ok()?;
    let bundle = exe.parent()?.parent()?.parent()?;
    (bundle.extension()? == "app").then(|| bundle.to_path_buf())
}

fn start_server(app: &AppHandle) -> Result<(), String> {
    if argos_answers() {
        // Another Argos (a previous run, or `make dev` on the old port) already serves.
        return Ok(());
    }
    if port_taken() {
        return Err(t(
            format!("포트 {PORT}을 다른 프로그램이 쓰고 있어요. 그 프로그램을 끄고 Argos를 다시 열어 주세요."),
            format!("Another program is using port {PORT}. Quit that program, then open Argos again."),
        ));
    }
    let program = server_program(app)?;
    remove_old_runtime();
    let mut command = app
        .shell()
        .command(program)
        .env("ARGOS_DATA_DIR", data_dir())
        .env("ARGOS_PORT", PORT.to_string())
        .env("ARGOS_PARENT_PID", std::process::id().to_string());
    if let Some(bundle) = the_app_bundle() {
        command = command.env("ARGOS_DESKTOP_APP", bundle);
    }
    let (mut events, child) = command.spawn().map_err(|e| {
        t(
            format!("서버를 시작하지 못했어요: {e}"),
            format!("Couldn't start the server: {e}"),
        )
    })?;
    app.state::<Server>().0.lock().unwrap().replace(child);

    let handle = app.clone();
    tauri::async_runtime::spawn(async move {
        let mut reason: Option<String> = None; // why the server could not start, if it said
        while let Some(event) = events.recv().await {
            match event {
                CommandEvent::Stderr(line) => {
                    if let Some(text) = startup_error(&String::from_utf8_lossy(&line)) {
                        reason = Some(text.to_owned());
                    }
                }
                CommandEvent::Terminated(done) => {
                    handle.state::<Server>().0.lock().unwrap().take();
                    let log = data_dir().join("logs/server.log");
                    let message = exit_message(reason.as_deref(), done.code, &log);
                    status(&handle, &message, true);
                    show_main(&handle, None);
                }
                _ => {}
            }
        }
    });
    Ok(())
}

/// The server's one-line reason for not starting (desktop.py `startup_errors`).
fn startup_error(line: &str) -> Option<&str> {
    line.trim().strip_prefix("ARGOS_STARTUP_ERROR: ")
}

fn exit_message(reason: Option<&str>, code: Option<i32>, log: &std::path::Path) -> String {
    let log = log.display();
    match reason {
        Some(reason) => t(
            format!("{reason} 기록: {log}"),
            format!("{reason} Log: {log}"),
        ),
        None => t(
            format!("서버가 멈췄어요 (코드 {code:?}). 기록: {log}"),
            format!("The server stopped (code {code:?}). Log: {log}"),
        ),
    }
}

/// How long the server gets to shut down before it is killed. Uvicorn closes the port
/// first; the app's shutdown (jobs, syncs, the MLX model, the database) runs after that.
const STOP_TIMEOUT: Duration = Duration::from_secs(8);

/// Is the process still there? (`kill -0`; the shell plugin reaps its child when it
/// exits, so a finished server does not linger as a zombie.)
fn process_alive(pid: u32) -> bool {
    std::process::Command::new("/bin/kill")
        .args(["-0", &pid.to_string()])
        .stderr(std::process::Stdio::null())
        .status()
        .is_ok_and(|done| done.success())
}

/// Polls `alive` until it says no (true) or `timeout` passes (false).
fn wait_until_gone(mut alive: impl FnMut() -> bool, timeout: Duration, every: Duration) -> bool {
    let started = Instant::now();
    loop {
        if !alive() {
            return true;
        }
        if started.elapsed() >= timeout {
            return false;
        }
        std::thread::sleep(every);
    }
}

/// Asks the server to stop (SIGTERM lets uvicorn finish writes and close the database)
/// and waits for the process to exit; only a server still running after STOP_TIMEOUT is
/// killed.
pub(crate) fn stop_server(app: &AppHandle) {
    let Some(child) = app.state::<Server>().0.lock().unwrap().take() else {
        return;
    };
    let pid = child.pid();
    let _ = std::process::Command::new("/bin/kill")
        .args(["-TERM", &pid.to_string()])
        .status();
    let exited = wait_until_gone(
        || process_alive(pid),
        STOP_TIMEOUT,
        Duration::from_millis(100),
    );
    if !exited {
        let _ = child.kill();
    }
}

/// Waits for the server, then points both windows at it.
fn open_when_ready(app: AppHandle) {
    std::thread::spawn(move || {
        let started = Instant::now();
        while !argos_answers() {
            if started.elapsed() > START_TIMEOUT {
                status(
                    &app,
                    t(
                        "서버가 제때 시작되지 않았어요. 기록을 확인해 주세요.",
                        "The server took too long to start. Check the log.",
                    ),
                    true,
                );
                return;
            }
            let stopped = app.state::<Server>().0.lock().unwrap().is_none();
            if stopped && started.elapsed() > Duration::from_secs(2) {
                return; // it stopped; the termination handler already said so
            }
            std::thread::sleep(Duration::from_millis(300));
        }
        // Let the welcome on the start page finish (the dog hops in and says hello).
        let shown = Duration::from_millis(2600);
        if let Some(rest) = shown.checked_sub(started.elapsed()) {
            std::thread::sleep(rest);
        }
        let base = base_url();
        if let Some(main) = app.get_webview_window("main") {
            if let Ok(url) = Url::parse(&format!("{base}/")) {
                let _ = main.navigate(url);
            }
        }
        if let Some(quick) = app.get_webview_window("quick") {
            if let Ok(url) = Url::parse(&format!("{base}/quick")) {
                let _ = quick.navigate(url);
            }
        }
    });
}

#[cfg(target_os = "macos")]
fn dock_icon(app: &AppHandle, visible: bool) {
    use tauri::ActivationPolicy;
    let policy = if visible {
        ActivationPolicy::Regular
    } else {
        ActivationPolicy::Accessory
    };
    let _ = app.set_activation_policy(policy);
}

#[cfg(not(target_os = "macos"))]
fn dock_icon(_app: &AppHandle, _visible: bool) {}

fn show_main(app: &AppHandle, path: Option<&str>) {
    let Some(window) = app.get_webview_window("main") else {
        return;
    };
    if let Some(path) = path {
        let base = base_url();
        let showing_app = window.url().is_ok_and(|url| on_app(url.as_str(), &base));
        if showing_app {
            // Route inside the page (main.tsx): a reload would drop what lives only in
            // memory, such as a private chat.
            let _ = window.emit("argos:navigate", path);
        } else if let Ok(url) = Url::parse(&format!("{base}{path}")) {
            let _ = window.navigate(url);
        }
    }
    dock_icon(app, true);
    let _ = window.unminimize();
    let _ = window.show();
    let _ = window.set_focus();
}

fn toggle_quick(app: &AppHandle) {
    let Some(quick) = app.get_webview_window("quick") else {
        return;
    };
    if quick.is_visible().unwrap_or(false) {
        close_quick(app);
    } else {
        #[cfg(target_os = "macos")]
        let front = macos::frontmost_pid();
        #[cfg(not(target_os = "macos"))]
        let front = None;
        *app.state::<QuickFrom>().0.lock().unwrap() = front;
        let _ = quick.center();
        let _ = quick.show();
        let _ = quick.set_focus();
        // The page replays its entrance (quickMotion.ts QUICK_SHOW_EVENT).
        let _ = quick.eval("window.dispatchEvent(new Event('argos:quick-show'))");
    }
}

/// Marks the page `data-solid` while the Mac's "Reduce transparency" is on (glass.css):
/// WebKit does not know the media query for it.
#[cfg(target_os = "macos")]
fn follow_transparency(page: &Webview) {
    let solid = macos::reduces_transparency();
    let _ = page.eval(format!(
        "document.documentElement.toggleAttribute('data-solid', {solid})"
    ));
}

#[cfg(not(target_os = "macos"))]
fn follow_transparency(_page: &Webview) {}

/// Hides quick capture only (the main window stays where it was) and gives the focus
/// back to the app that had it: Argos' window, or the other app the user was in.
fn close_quick(app: &AppHandle) {
    let Some(quick) = app.get_webview_window("quick") else {
        return;
    };
    let _ = quick.hide();
    let front = app.state::<QuickFrom>().0.lock().unwrap().take();
    match front {
        Some(pid) if pid == std::process::id() as i32 => {
            if let Some(main) = app.get_webview_window("main") {
                if main.is_visible().unwrap_or(false) {
                    let _ = main.set_focus();
                }
            }
        }
        #[cfg(target_os = "macos")]
        Some(pid) => {
            macos::activate(pid);
        }
        _ => {}
    }
}

fn quick_window(app: &AppHandle) -> tauri::Result<WebviewWindow> {
    WebviewWindowBuilder::new(app, "quick", WebviewUrl::App("index.html".into()))
        .title(t("Argos 빠른 입력", "Argos quick entry"))
        .inner_size(560.0, 132.0)
        .resizable(false)
        .decorations(false)
        .transparent(true) // the page draws a rounded card; the corners stay see-through
        .shadow(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .visible(false)
        .center()
        .disable_drag_drop_handler() // file drops reach the page (knowledge uploads)
        .build()
}

// --- commands the Argos pages call (desktop.ts) -------------------------------------------

#[tauri::command]
fn notify(app: AppHandle, title: String, body: String) {
    let _ = app.notification().builder().title(title).body(body).show();
}

#[tauri::command]
fn hide_quick(app: AppHandle) {
    close_quick(&app);
}

#[tauri::command]
fn open_main(app: AppHandle, path: String) {
    let path = if path.starts_with('/') {
        path
    } else {
        format!("/{path}")
    };
    if let Some(quick) = app.get_webview_window("quick") {
        let _ = quick.hide(); // opened from quick capture: that window goes away
    }
    show_main(&app, Some(&path));
}

/// A link the user chose to open (from model output or web content, so not trusted): only
/// http(s) with a host and mailto with an address, as the parsed (normalized) URL.
fn external_link(raw: &str) -> Option<Url> {
    let url = Url::parse(raw.trim()).ok()?;
    let ok = match url.scheme() {
        "http" | "https" => url.host_str().is_some_and(|h| !h.is_empty()),
        "mailto" => !url.path().is_empty(),
        _ => false,
    };
    ok.then_some(url)
}

/// Opens a link in the default browser (or mail app), never in an Argos window.
#[tauri::command]
fn open_external(url: String) -> Result<(), String> {
    let url = external_link(&url)
        .ok_or_else(|| t("이 주소는 열 수 없어요.", "Can't open this address."))?;
    std::process::Command::new("/usr/bin/open")
        .arg(url.as_str())
        .spawn()
        .map(|_| ())
        .map_err(|e| e.to_string())
}

/// The last step of "Argos 완전 삭제" (settings), after the server has removed what it
/// installed elsewhere (agent MCP entries and skills, start at login, Keychain items):
/// stops the server and moves the app, its caches and — when asked — the data to the
/// Trash, so a mistake can still be undone from there. Then quits.
#[tauri::command]
fn uninstall(app: AppHandle, delete_data: bool) -> Result<(), String> {
    stop_server(&app);
    let home = std::env::var_os("HOME")
        .map(PathBuf::from)
        .unwrap_or_default();
    let id = app.config().identifier.clone();
    let mut paths = vec![
        home.join("Library/Caches").join(&id),
        home.join("Library/WebKit").join(&id),
        home.join("Library/HTTPStorages").join(&id),
        home.join("Library/Application Support").join(&id),
        home.join("Library/Saved Application State")
            .join(format!("{id}.savedState")),
        home.join("Library/Preferences").join(format!("{id}.plist")),
    ];
    if delete_data {
        paths.push(data_dir());
    }
    if let Some(bundle) = the_app_bundle() {
        paths.push(bundle);
    }
    let mut failed = Vec::new();
    for path in paths {
        #[cfg(target_os = "macos")]
        if let Err(e) = macos::trash(&path) {
            failed.push(e);
        }
        #[cfg(not(target_os = "macos"))]
        let _ = &path;
    }
    if !failed.is_empty() {
        return Err(failed.join("\n"));
    }
    app.exit(0);
    Ok(())
}

pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            show_main(app, None); // opened again: bring the window back
        }))
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, _shortcut, event| {
                    if event.state() == ShortcutState::Pressed {
                        toggle_quick(app);
                    }
                })
                .build(),
        )
        .manage(Server(Mutex::new(None)))
        .manage(QuickFrom(Mutex::new(None)))
        .invoke_handler(tauri::generate_handler![
            notify,
            hide_quick,
            open_main,
            open_external,
            update::update_status,
            update::check_update,
            update::restart_to_update,
            menu::menu_state,
            uninstall
        ])
        .on_menu_event(menu::clicked)
        // As the page starts to load, so before it draws anything.
        .on_page_load(|page, _| follow_transparency(page))
        // For the start page (web/index.html), which shows before the server is up.
        .append_invoke_initialization_script(t("", "window.argosEnglish = true;"))
        .setup(|app| {
            let handle = app.handle().clone();
            quick_window(&handle)?;

            let open = MenuItem::with_id(
                app,
                "open",
                t("Argos 열기", "Open Argos"),
                true,
                None::<&str>,
            )?;
            let quick = MenuItem::with_id(
                app,
                "quick",
                t("빠른 입력  ⌘⇧Space", "Quick Entry  ⌘⇧Space"),
                true,
                None::<&str>,
            )?;
            let logs = MenuItem::with_id(
                app,
                "logs",
                t("기록 폴더 열기", "Open Log Folder"),
                true,
                None::<&str>,
            )?;
            let check = MenuItem::with_id(
                app,
                "update",
                t("업데이트 확인", "Check for Updates"),
                true,
                None::<&str>,
            )?;
            app.manage(update::Updates::new(app.package_info().version.to_string()));
            app.state::<update::Updates>()
                .menu_item
                .lock()
                .unwrap()
                .replace(check.clone());
            let quit = MenuItem::with_id(
                app,
                "quit",
                t("Argos 종료", "Quit Argos"),
                true,
                None::<&str>,
            )?;
            let separator = PredefinedMenuItem::separator(app)?;
            menu::set(&handle, &check, &quick)?;
            let menu = Menu::with_items(app, &[&open, &quick, &separator, &check, &logs, &quit])?;
            let tray_icon = tauri::image::Image::from_bytes(include_bytes!("../icons/tray.png"))?;
            TrayIconBuilder::with_id("argos")
                .icon(tray_icon)
                .icon_as_template(true)
                .tooltip("Argos")
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        show_main(tray.app_handle(), None);
                    }
                })
                .build(app)?;

            match QUICK_SHORTCUT.parse::<Shortcut>() {
                Ok(shortcut) => {
                    if let Err(e) = app.global_shortcut().register(shortcut) {
                        eprintln!("quick-capture shortcut unavailable: {e}");
                    }
                }
                Err(e) => eprintln!("bad shortcut: {e}"),
            }

            update::start(handle.clone());
            if let Err(message) = start_server(&handle) {
                status(&handle, &message, true);
            } else {
                open_when_ready(handle);
            }
            Ok(())
        })
        .on_window_event(|window, event| match event {
            WindowEvent::Resized(_) if window.label() == "main" => menu::resized(window),
            // The setting is changed in another app: coming back is when to look again.
            WindowEvent::Focused(true) => {
                if let Some(page) = window.app_handle().get_webview_window(window.label()) {
                    follow_transparency(page.as_ref());
                }
            }
            WindowEvent::CloseRequested { api, .. } => {
                // Closing hides: the server keeps serving the iPad, sync and notices.
                api.prevent_close();
                let _ = window.hide();
                if window.label() == "main" {
                    dock_icon(window.app_handle(), false);
                }
            }
            _ => {}
        })
        .build(tauri::generate_context!())
        .expect("error while building the Argos app");

    app.run(|app, event| match event {
        RunEvent::Exit => stop_server(app),
        #[cfg(target_os = "macos")]
        RunEvent::Reopen { .. } => show_main(app, None), // Dock icon clicked
        _ => {}
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn on_app_only_for_pages_of_the_argos_server() {
        let base = "http://127.0.0.1:8000";
        assert!(on_app("http://127.0.0.1:8000/c/x", base));
        assert!(on_app("http://127.0.0.1:8000/", base));
        assert!(!on_app("tauri://localhost/index.html", base));
        assert!(!on_app("http://127.0.0.1:80001/", base));
    }

    #[test]
    fn startup_error_line_is_picked_out_of_stderr() {
        assert_eq!(
            startup_error(
                "ARGOS_STARTUP_ERROR: 이 데이터는 더 새 버전의 Argos에서 만들어졌어요.\n"
            ),
            Some("이 데이터는 더 새 버전의 Argos에서 만들어졌어요.")
        );
        assert_eq!(startup_error("Traceback (most recent call last):"), None);
    }

    #[test]
    fn stopping_waits_for_the_process_not_the_port() {
        // A server that closed its port but is still shutting down is waited for.
        let mut checks = 0;
        let gone = wait_until_gone(
            || {
                checks += 1;
                checks < 4
            },
            Duration::from_secs(5),
            Duration::from_millis(1),
        );
        assert!(gone);
        assert_eq!(checks, 4);
        // One that never exits is given up on (then killed) after the timeout.
        let started = Instant::now();
        assert!(!wait_until_gone(
            || true,
            Duration::from_millis(30),
            Duration::from_millis(5)
        ));
        assert!(started.elapsed() >= Duration::from_millis(30));
    }

    #[test]
    fn only_web_and_mail_links_open_outside() {
        for good in [
            "https://example.com/a?b=c#d",
            "http://127.0.0.1:8000/api/v1/images/x",
            " https://example.com ",
            "mailto:someone@example.com",
        ] {
            assert!(external_link(good).is_some(), "{good}");
        }
        for bad in [
            "file:///etc/passwd",
            "javascript:alert(1)",
            "argos://open",
            "x-apple.systempreferences:com.apple.preference.security",
            "/Users/me/secret.txt",
            "~/secret",
            "-a Calculator",
            "https://",
            "mailto:",
            "data:text/html,hi",
            "",
        ] {
            assert!(external_link(bad).is_none(), "{bad}");
        }
        // What is handed on is the parsed URL: spaces and quotes come out encoded.
        assert_eq!(
            external_link("https://example.com/a b\"c")
                .unwrap()
                .as_str(),
            "https://example.com/a%20b%22c"
        );
    }

    #[test]
    fn a_process_is_alive_until_it_exits() {
        let mut child = std::process::Command::new("/bin/sleep")
            .arg("30")
            .spawn()
            .unwrap();
        let pid = child.id();
        assert!(process_alive(pid));
        child.kill().unwrap();
        child.wait().unwrap(); // reaped, as the shell plugin does
        assert!(!process_alive(pid));
    }

    #[test]
    fn exit_message_prefers_the_servers_reason() {
        let log = std::path::Path::new("/tmp/server.log");
        assert_eq!(
            exit_message(Some("업데이트해 주세요."), Some(1), log),
            "업데이트해 주세요. 기록: /tmp/server.log"
        );
        assert_eq!(
            exit_message(None, Some(1), log),
            "서버가 멈췄어요 (코드 Some(1)). 기록: /tmp/server.log"
        );
    }

    #[test]
    fn wording_follows_the_language_file() {
        let log = std::path::Path::new("/tmp/server.log");
        let file = data_dir().join("language");
        assert_eq!(t("열기", "Open"), "열기"); // no file yet
        std::fs::create_dir_all(data_dir()).unwrap();
        std::fs::write(&file, "en").unwrap();
        let english = [
            exit_message(Some("Update Argos."), Some(1), log),
            exit_message(None, None, log),
        ];
        std::fs::write(&file, "ko").unwrap();
        let korean = t("열기", "Open");
        std::fs::remove_dir_all(data_dir()).unwrap();
        assert_eq!(
            english,
            [
                "Update Argos. Log: /tmp/server.log",
                "The server stopped (code None). Log: /tmp/server.log"
            ]
        );
        assert_eq!(korean, "열기");
    }
}
