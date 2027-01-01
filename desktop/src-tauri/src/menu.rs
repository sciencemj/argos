//! The Mac's menu bar, and what its items and the tray's do. The page does its part
//! (desktop.ts): it gets `argos:navigate` with a path or `argos:command` with an item's id,
//! and tells which of its panels are on screen (`menu_state`).
//!
//! Shortcuts the page handles itself (⌘K, ⌘\, ⌥⌘\, ⌘=, ⌘-, ⌘0) act once: the web view gets a
//! key before the menu does, and a key the page used (preventDefault) goes no further.

use tauri::menu::{
    AboutMetadata, Menu, MenuEvent, MenuItem, PredefinedMenuItem, Submenu, HELP_SUBMENU_ID,
    WINDOW_SUBMENU_ID,
};
use tauri::{AppHandle, Emitter, Manager, Window, Wry};

use crate::{base_url, close_quick, on_app, open_external, show_main, t, toggle_quick, update};

const REPOSITORY: &str = "https://github.com/sciencemj/argos";

/// An item whose title says what it will do: show its panel, or hide it.
struct Switch {
    item: MenuItem<Wry>,
    show: &'static str,
    hide: &'static str,
}

impl Switch {
    fn new(
        app: &AppHandle,
        id: &str,
        keys: &str,
        show: &'static str,
        hide: &'static str,
    ) -> tauri::Result<Self> {
        let item = MenuItem::with_id(app, id, show, true, Some(keys))?;
        Ok(Switch { item, show, hide })
    }

    fn set(&self, shown: bool) {
        let _ = self
            .item
            .set_text(if shown { self.hide } else { self.show });
    }
}

pub struct Switches {
    sidebar: Switch,
    browser: Switch,
    full_screen: PredefinedMenuItem<Wry>,
}

/// Sets the menu bar. `check` and `quick` are the tray's own items: they say and do the same
/// in both places. The wording is the language the app started in, as the tray's.
pub fn set(app: &AppHandle, check: &MenuItem<Wry>, quick: &MenuItem<Wry>) -> tauri::Result<()> {
    let item =
        |id: &str, text: &str, keys: Option<&str>| MenuItem::with_id(app, id, text, true, keys);
    let line = || PredefinedMenuItem::separator(app);
    let switches = Switches {
        sidebar: Switch::new(
            app,
            "sidebar",
            "Cmd+Backslash",
            t("사이드바 펼치기", "Show Sidebar"),
            t("사이드바 접기", "Hide Sidebar"),
        )?,
        browser: Switch::new(
            app,
            "browser",
            "Alt+Cmd+Backslash",
            t("브라우저 열기", "Show Browser"),
            t("브라우저 접기", "Hide Browser"),
        )?,
        full_screen: PredefinedMenuItem::fullscreen(app, Some(full_screen_title(false)))?,
    };
    let about = AboutMetadata {
        name: Some(app.package_info().name.clone()),
        version: Some(app.package_info().version.to_string()),
        ..Default::default()
    };

    let argos = Submenu::with_items(
        app,
        "Argos",
        true,
        &[
            &PredefinedMenuItem::about(app, Some(t("Argos에 관하여", "About Argos")), Some(about))?,
            &line()?,
            &item("/settings", t("설정…", "Settings…"), Some("Cmd+Comma"))?,
            check,
            &line()?,
            &PredefinedMenuItem::services(app, Some(t("서비스", "Services")))?,
            &line()?,
            &PredefinedMenuItem::hide(app, Some(t("Argos 가리기", "Hide Argos")))?,
            &PredefinedMenuItem::hide_others(app, Some(t("기타 가리기", "Hide Others")))?,
            &PredefinedMenuItem::show_all(app, Some(t("모두 보기", "Show All")))?,
            &line()?,
            &PredefinedMenuItem::quit(app, Some(t("Argos 종료", "Quit Argos")))?,
        ],
    )?;
    let file = Submenu::with_items(
        app,
        t("파일", "File"),
        true,
        &[
            &item("new-chat", t("새 대화", "New Conversation"), Some("Cmd+N"))?,
            quick,
            &line()?,
            &PredefinedMenuItem::close_window(app, Some(t("윈도우 닫기", "Close Window")))?,
        ],
    )?;
    let edit = Submenu::with_items(
        app,
        t("편집", "Edit"),
        true,
        &[
            &PredefinedMenuItem::undo(app, Some(t("실행 취소", "Undo")))?,
            &PredefinedMenuItem::redo(app, Some(t("실행 복귀", "Redo")))?,
            &line()?,
            &PredefinedMenuItem::cut(app, Some(t("오려두기", "Cut")))?,
            &PredefinedMenuItem::copy(app, Some(t("복사하기", "Copy")))?,
            &PredefinedMenuItem::paste(app, Some(t("붙여넣기", "Paste")))?,
            &PredefinedMenuItem::select_all(app, Some(t("전체 선택", "Select All")))?,
            &line()?,
            // Where the guideline has Find; the View menu is for how windows look.
            &item("search", t("검색·명령", "Search or Command"), Some("Cmd+K"))?,
        ],
    )?;
    let view = Submenu::with_items(
        app,
        t("보기", "View"),
        true,
        &[
            &switches.sidebar.item,
            &switches.browser.item,
            &line()?,
            &item("zoom-in", t("확대", "Zoom In"), Some("Cmd+Equal"))?,
            &item("zoom-out", t("축소", "Zoom Out"), Some("Cmd+Minus"))?,
            &item("zoom-reset", t("실제 크기", "Actual Size"), Some("Cmd+0"))?,
            &line()?,
            &switches.full_screen,
        ],
    )?;
    let go = Submenu::with_items(
        app,
        t("이동", "Go"),
        true,
        &[
            &item("/today", t("오늘", "Today"), Some("Cmd+1"))?,
            &item("/activity", t("활동", "Activity"), Some("Cmd+2"))?,
            &item("/review", t("주간 회고", "Weekly Review"), Some("Cmd+3"))?,
            &item("/approvals", t("승인 대기", "Approvals"), Some("Cmd+4"))?,
        ],
    )?;
    let window = Submenu::with_id_and_items(
        app,
        WINDOW_SUBMENU_ID,
        t("윈도우", "Window"),
        true,
        &[
            &PredefinedMenuItem::minimize(app, Some(t("최소화", "Minimize")))?,
            &PredefinedMenuItem::maximize(app, Some(t("확대/축소", "Zoom")))?,
            &line()?,
            &PredefinedMenuItem::bring_all_to_front(
                app,
                Some(t("모두 앞으로 가져오기", "Bring All to Front")),
            )?,
        ],
    )?;
    let help = Submenu::with_id_and_items(
        app,
        HELP_SUBMENU_ID,
        t("도움말", "Help"),
        true,
        &[
            &item("help", t("Argos 도움말", "Argos Help"), None)?,
            &line()?,
            &item("releases", t("릴리스 노트", "Release Notes"), None)?,
        ],
    )?;

    app.set_menu(Menu::with_items(
        app,
        &[&argos, &file, &edit, &view, &go, &window, &help],
    )?)?;
    app.manage(switches);
    Ok(())
}

/// What an item does. Tauri hands every menu event to one handler, the tray's too.
pub fn clicked(app: &AppHandle, event: MenuEvent) {
    match event.id().as_ref() {
        "open" => show_main(app, None),
        "quick" => toggle_quick(app),
        "logs" => {
            let _ = std::process::Command::new("/usr/bin/open")
                .arg(crate::data_dir().join("logs"))
                .spawn();
        }
        "update" => update::check_or_restart(app),
        "quit" => app.exit(0),
        "help" => open_page(t("blob/main/README.ko.md", "blob/main/README.md")),
        "releases" => open_page("releases"),
        path if path.starts_with('/') => ask_page(app, "argos:navigate", path),
        command => ask_page(app, "argos:command", command),
    }
}

/// A page of the repository, in the default browser.
fn open_page(path: &str) {
    if let Err(e) = open_external(format!("{REPOSITORY}/{path}")) {
        eprintln!("argos: {e}");
    }
}

/// Shows the main window and hands its page what the item asks. The start page (the server is
/// not up yet) has nothing to answer with: then the window is all there is to show.
fn ask_page(app: &AppHandle, event: &str, payload: &str) {
    if app
        .get_webview_window("quick")
        .is_some_and(|quick| quick.is_visible().unwrap_or(false))
    {
        close_quick(app);
    }
    show_main(app, None);
    let Some(main) = app.get_webview_window("main") else {
        return;
    };
    if main
        .url()
        .is_ok_and(|url| on_app(url.as_str(), &base_url()))
    {
        let _ = main.emit(event, payload);
    }
}

fn full_screen_title(on: bool) -> &'static str {
    if on {
        t("전체 화면 종료", "Exit Full Screen")
    } else {
        t("전체 화면 시작", "Enter Full Screen")
    }
}

/// The main window changed its size, which is also how it enters and leaves full screen.
/// macOS does not rename the item by itself.
pub fn resized(window: &Window) {
    if let (Some(switches), Ok(on)) = (window.try_state::<Switches>(), window.is_fullscreen()) {
        let _ = switches.full_screen.set_text(full_screen_title(on));
    }
}

/// What the page has on screen; `browser` is none while there is no browser to show.
#[tauri::command]
pub fn menu_state(app: AppHandle, sidebar: bool, browser: Option<bool>) {
    let switches = app.state::<Switches>();
    switches.sidebar.set(sidebar);
    switches.browser.set(browser == Some(true));
    let _ = switches.browser.item.set_enabled(browser.is_some());
}
