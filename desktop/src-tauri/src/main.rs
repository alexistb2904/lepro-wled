#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::Mutex;
use std::thread;
use std::time::{Duration, Instant};

use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, RunEvent, Url, WebviewUrl, WebviewWindowBuilder, WindowEvent};

#[derive(Default)]
struct Server {
    child: Option<Child>,
    // The server stops by itself once this closes, even if this program crashes.
    input: Option<ChildStdin>,
    url: Option<Url>,
    leaving: bool,
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| show(app)))
        .manage(Mutex::new(Server::default()))
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .setup(|app| {
            WebviewWindowBuilder::new(app, "main", WebviewUrl::default())
                .title("lepro-wled")
                .inner_size(1180.0, 860.0)
                .min_inner_size(360.0, 480.0)
                .on_navigation(|url| {
                    url.scheme() == "tauri"
                        || matches!(url.host_str(), Some("127.0.0.1" | "tauri.localhost"))
                })
                .build()?;
            let open = MenuItem::with_id(app, "open", "Open", true, None::<&str>)?;
            let screen = MenuItem::with_id(
                app,
                "screen",
                "Follow the screen: on or off",
                true,
                None::<&str>,
            )?;
            let quit = MenuItem::with_id(app, "quit", "Quit", true, None::<&str>)?;
            TrayIconBuilder::new()
                .icon(app.default_window_icon().ok_or("no icon")?.clone())
                .tooltip("lepro-wled")
                .menu(&Menu::with_items(app, &[&open, &screen, &quit])?)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, event| match event.id().as_ref() {
                    "open" => show(app),
                    "screen" => follow(app),
                    _ => app.exit(0),
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        show(tray.app_handle());
                    }
                })
                .build(app)?;
            let app = app.handle().clone();
            thread::spawn(move || keep(&app));
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("the window could not be created")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                stop(app);
            }
        });
}

fn show(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

fn go(app: &AppHandle, url: Url) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.navigate(url);
    }
}

fn command(app: &AppHandle) -> Command {
    let name = if cfg!(windows) {
        "lepro-wled.exe"
    } else {
        "lepro-wled"
    };
    let folder: PathBuf = app.path().resource_dir().unwrap_or_default().join("server");
    let mut command = Command::new(folder.join(name));
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const NO_WINDOW: u32 = 0x0800_0000;
        command.creation_flags(NO_WINDOW);
    }
    command
}

fn follow(app: &AppHandle) {
    let state = app.state::<Mutex<Server>>();
    let Some(url) = state.lock().unwrap().url.clone() else {
        return;
    };
    let mut command = command(app);
    command
        .args(["screen", "toggle", "--url", url.as_str()])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    thread::spawn(move || command.status());
}

fn keep(app: &AppHandle) {
    let home = app
        .get_webview_window("main")
        .and_then(|window| window.url().ok());
    loop {
        let why = serve(app).unwrap_or_else(|error| error.to_string());
        let state = app.state::<Mutex<Server>>();
        {
            let mut server = state.lock().unwrap();
            server.url = None;
            if server.leaving {
                return;
            }
        }
        if let Some(mut page) = home.clone() {
            page.set_fragment(Some(&why));
            go(app, page);
        }
        thread::sleep(Duration::from_secs(5));
    }
}

fn serve(app: &AppHandle) -> std::io::Result<String> {
    let state = app.state::<Mutex<Server>>();
    let (output, mut errors) = {
        let mut server = state.lock().unwrap();
        if server.leaving {
            return Ok(String::new());
        }
        let mut child = command(app)
            .args(["serve", "--exit-with-input"])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()?;
        server.input = child.stdin.take();
        let pipes = (child.stdout.take(), child.stderr.take());
        server.child = Some(child);
        pipes
    };
    let told = thread::spawn(move || {
        let mut last = String::new();
        if let Some(errors) = errors.as_mut() {
            for line in BufReader::new(errors)
                .lines()
                .map_while(Result::ok)
                .filter(|line| !line.trim().is_empty())
            {
                last = line;
            }
        }
        last
    });
    if let Some(output) = output {
        for line in BufReader::new(output).lines().map_while(Result::ok) {
            if let Some(url) = line
                .strip_prefix("READY ")
                .and_then(|url| Url::parse(url).ok())
            {
                state.lock().unwrap().url = Some(url.clone());
                go(app, url);
            }
        }
    }
    let last = told.join().unwrap_or_default();
    // Taken out first, or the lock would hold back whoever quits meanwhile.
    let child = state.lock().unwrap().child.take();
    if let Some(mut child) = child {
        child.wait()?;
    }
    Ok(if last.is_empty() {
        "no reason was given".into()
    } else {
        last
    })
}

fn stop(app: &AppHandle) {
    let state = app.state::<Mutex<Server>>();
    {
        let mut server = state.lock().unwrap();
        server.leaving = true;
        server.input = None;
    }
    // The server puts the look of the strip back before it leaves.
    let began = Instant::now();
    while began.elapsed() < Duration::from_secs(6) {
        match state.lock().unwrap().child.as_mut().map(Child::try_wait) {
            Some(Ok(None)) => {}
            _ => return,
        }
        thread::sleep(Duration::from_millis(50));
    }
    if let Some(child) = state.lock().unwrap().child.as_mut() {
        let _ = child.kill();
    };
}
