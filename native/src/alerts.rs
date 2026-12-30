use super::{UserNotificationListener as Listener, NotificationKinds, Mutex, Duration, Result, Value, json};
use std::{collections::HashSet, sync::mpsc::{self, Receiver, SyncSender}, thread};
use windows::{
    Foundation::TypedEventHandler,
    UI::Notifications::{KnownNotificationBindings, UserNotificationChangedEventArgs,
        Management::UserNotificationListenerAccessStatus as Access},
    Win32::System::Com::{CoInitializeEx, CoUninitialize, COINIT_MULTITHREADED},
};

struct Watch {
    stop: mpsc::Sender<()>,
    pending: Receiver<Value>,
}
static WATCH: Mutex<Option<Watch>> = Mutex::new(None);
// Retain the original activation target while the card remains in session history.
struct Card {
    id: u32,
    stamp: i64,
    app: &'static str,
    launch: Option<String>,
    aumid: String,
}
static HELD: Mutex<Vec<Card>> = Mutex::new(Vec::new());

fn handler(app: &str) -> Option<(&'static str, windows::core::GUID)> {
    // Desktop AUMIDs and System.AppUserModel.ToastActivatorCLSID on the app shortcuts.
    use windows::core::GUID;
    match app {
        "Telegram" => Some(("Telegram.TelegramDesktop", GUID::from_u128(0xf11932d3_6110_4bbc_9b02_b2ec07a1bd19))),
        "Discord" => Some(("com.squirrel.Discord.Discord", GUID::from_u128(0x286af235_e8fd_4de8_a35b_73de8316cd71))),
        _ => None,
    }
}

fn default_action(app: &str, launch: &str) -> bool {
    if launch.is_empty() || launch.contains(char::from(0)) { return false; }
    if app != "Telegram" { return true; }
    let params: Vec<_> = launch.split('&').collect();
    if params.iter().any(|p| p.starts_with("action=")) {
        return params.iter().filter(|p| p.starts_with("action=")).all(|p| *p == "action=open");
    }
    params.iter().any(|p| p.strip_prefix("peer=").is_some_and(|id| id.parse::<i64>().is_ok()))
}

fn launch_args(app: &str, aumid: &str, title: &str, message: &str) -> Option<String> {
    use windows::{core::HSTRING, UI::Notifications::ToastNotificationManager};
    let (expected, _) = handler(app)?;
    if !expected.eq_ignore_ascii_case(aumid) || title.is_empty() { return None; }
    let history = ToastNotificationManager::History().ok()?.GetHistoryWithId(&HSTRING::from(aumid)).ok()?;
    let mut found = None;
    for toast in history {
        let Ok(xml) = toast.Content() else { continue };
        let Ok(nodes) = xml.GetElementsByTagName(&HSTRING::from("text")) else { continue };
        let (sender, body) = notification_text(nodes.into_iter()
            .filter_map(|n| n.InnerText().ok()).map(|s| s.to_string()));
        if sender != title || body != message { continue; }
        // Only the default action on the root toast, never buttons, URLs in
        // messages, or a guessed recipient. Ambiguous matches are discarded.
        let launch = xml.DocumentElement().ok()?.GetAttribute(&HSTRING::from("launch")).ok()?.to_string();
        if !default_action(app, &launch) { return None; }
        if found.as_ref().is_some_and(|prior| prior != &launch) { return None; }
        found = Some(launch);
    }
    found
}

pub fn activate(id: u32, app: &str, stamp: Option<i64>) -> Result<bool> {
    use windows::{core::HSTRING, Win32::{System::Com::{CoAllowSetForegroundWindow, CoCreateInstance, CLSCTX_LOCAL_SERVER},
        UI::Notifications::INotificationActivationCallback}};
    let Some((aumid, clsid)) = handler(app) else { return Ok(false) };
    let target = HELD.lock().unwrap().iter().find(|c| c.id == id && c.app == app
        && stamp.is_none_or(|t| t == c.stamp) && c.aumid.eq_ignore_ascii_case(aumid))
        .map(|c| (c.stamp, c.launch.clone()));
    let target_was_held = target.is_some();
    // A card can outlive the listener. Only recover a live target if its
    // timestamp, ID and messenger identity all match the original.
    let Some((created, mut args)) = target.or_else(|| stamp.map(|t| (t,None))) else {return Ok(false)};
    // The listener can fire before toast history is populated. Retry from
    // the original live WinRT notification, never from a recycled ID.
    if args.is_none() {
        let listener = Listener::Current()?;
        let item = listener.GetNotification(id)?;
        if item.CreationTime()?.UniversalTime != created ||
            !item.AppInfo()?.AppUserModelId()?.to_string().eq_ignore_ascii_case(aumid) {
            return Ok(false);
        }
        let texts = item.Notification()?.Visual()?.GetBinding(&KnownNotificationBindings::ToastGeneric()?)?.GetTextElements()?;
        let (title, message) = notification_text(texts.into_iter().filter_map(|t| t.Text().ok()).map(|s| s.to_string()));
        args = launch_args(app, aumid, &title, &message);
        if let Some(card) = HELD.lock().unwrap().iter_mut().find(|c| c.id == id && c.stamp == created && c.app == app) {
            card.launch = args.clone();
        }
        if target_was_held && args.is_some() && listener.GetNotification(id).and_then(|n| n.CreationTime()).is_ok_and(|t| t.UniversalTime == created) {
            let _ = listener.RemoveNotification(id);
        }
    }
    let Some(args) = args else { return Ok(false) };
    unsafe {
        let callback: INotificationActivationCallback = CoCreateInstance(&clsid, None, CLSCTX_LOCAL_SERVER)?;
        let _ = CoAllowSetForegroundWindow(&callback, None);
        callback.Activate(&HSTRING::from(aumid), &HSTRING::from(args), &[])?;
    }
    Ok(true)
}

pub fn dismiss(id: Option<u32>, stamp: Option<i64>) {
    HELD.lock().unwrap().retain(|entry| {
        !id.is_none_or(|target| target == entry.id) || !stamp.is_none_or(|t| t == entry.stamp)
    });
}

// None while muted. Otherwise ignore delayed WinRT events created before resume.
static RESUMED: Mutex<Option<i64>> = Mutex::new(Some(0));

pub fn set_dnd(enabled: bool) -> Value {
    let mut resumed = RESUMED.lock().unwrap();
    if enabled == resumed.is_none() { return Value::Null; }
    *resumed = (!enabled).then(|| {
        let elapsed = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap_or_default();
        116444736000000000 + (elapsed.as_nanos() / 100) as i64
    });

    Value::Null
}

fn notification_text(texts: impl Iterator<Item = String>) -> (String, String) {
    let mut fields = texts.map(|s| s.trim().to_owned()).filter(|s| !s.is_empty());
    let title = fields.next().unwrap_or_default();
    (title, fields.collect::<Vec<_>>().join(" "))
}

fn is_new<T: Copy + Eq + std::hash::Hash>(id: T, current: &mut HashSet<T>, seen: &Option<HashSet<T>>) -> bool {
    current.insert(id) && seen.as_ref().is_some_and(|previous| !previous.contains(&id))
}

pub fn stop() {
    if let Some(watch) = WATCH.lock().unwrap().take() {
        let _ = watch.stop.send(());
    }
    HELD.lock().unwrap().clear();
}

pub fn start() {
    stop();
    let (tx, rx) = mpsc::sync_channel(64);
    let (stop, stopped) = mpsc::channel();
    *WATCH.lock().unwrap() = Some(Watch { stop, pending: rx });
    thread::spawn(move || {
        let com = unsafe { CoInitializeEx(None, COINIT_MULTITHREADED) };
        let result = listen(&tx, stopped);
        if let Err(e) = result {
            let _ = tx.try_send(json!({"access":format!("Unavailable ({:?})", e.code())}));
        }
        if com.is_ok() { unsafe { CoUninitialize() } }
    });
}

pub fn drain() -> Value {
    match WATCH.lock().unwrap().as_ref() {
        Some(watch) => Value::Array(watch.pending.try_iter().collect()),
        None => json!([]),
    }
}

fn messenger(identity: &str) -> Option<&'static str> {
    let identity = identity.to_lowercase();
    if ["discord","дискорд"].iter().any(|k| identity.contains(k)) { Some("Discord") }
    else if ["telegram","телеграм","unigram","ayugram"].iter().any(|k| identity.contains(k)) { Some("Telegram") }
    else { None }
}

fn scan(listener: &Listener, seen: &mut Option<HashSet<(u32,i64)>>, tx: &SyncSender<Value>) -> Result<()> {
    let items = listener.GetNotificationsAsync(NotificationKinds::Toast)?.get()?;
    let mut current = HashSet::new();
    let template = KnownNotificationBindings::ToastGeneric()?;
    let mut fresh = Vec::new();
    for item in items {
        let (Ok(id), Ok(time)) = (item.Id(), item.CreationTime()) else { continue };
        if is_new((id,time.UniversalTime), &mut current, seen) {
            fresh.push((time.UniversalTime,id,item));
        }
    }
    fresh.sort_by_key(|(stamp,_,_)| *stamp);
    for (stamp,id,item) in fresh {
        let Ok(info) = item.AppInfo() else { continue };
        let name = info.DisplayInfo().and_then(|d| d.DisplayName()).unwrap_or_default();
        let aumid = info.AppUserModelId().unwrap_or_default().to_string();
        let identity = format!("{name} {aumid}");
        let Some(app) = messenger(&identity) else { continue };
        // Claim the ID before any UI work. Never touch pre-existing or unrelated toasts.
        let resumed = *RESUMED.lock().unwrap();
        let visible = resumed.is_some_and(|since| since == 0 ||
            item.CreationTime().is_ok_and(|t| t.UniversalTime > since));
        let fields = item.Notification().and_then(|n| n.Visual())
            .and_then(|v| v.GetBinding(&template)).and_then(|b| b.GetTextElements())
            .map(|texts| texts.into_iter().filter_map(|t| t.Text().ok()).map(|s| s.to_string()).collect::<Vec<_>>())
            .unwrap_or_default();
        let (title, message) = notification_text(fields.iter().cloned());
        let launch = launch_args(app, &aumid, &title, &message);
        let cached = launch.is_some() || !handler(app).is_some_and(|(id,_)|id.eq_ignore_ascii_case(&aumid));
        let (title, message) = display_fields(&fields, title, message);
        let mut held = HELD.lock().unwrap();
        let silent = !visible || *RESUMED.lock().unwrap() != resumed;
        if tx.try_send(json!([id,app,title,message,silent,stamp])).is_ok() {
            held.push(Card { id, stamp, app, launch, aumid });
            drop(held);
            // Keep a live target if the history lookup has not succeeded yet.
            if (cached || silent) && listener.GetNotification(id).and_then(|n| n.CreationTime()).is_ok_and(|t| t.UniversalTime == stamp) {
                let _ = listener.RemoveNotification(id);
            }
        } else {
            current.remove(&(id,stamp));
        }
    }
    *seen = Some(current);
    Ok(())
}

fn listen(tx: &SyncSender<Value>, stopped: Receiver<()>) -> Result<()> {
    let listener = Listener::Current()?;
    let access = listener.RequestAccessAsync().and_then(|r| r.get())
        .or_else(|_| listener.GetAccessStatus())?;
    let allowed = access == Access::Allowed;
    let status = if allowed {"Allowed"} else if access == Access::Denied {"Denied"} else {"Unspecified"};
    let _ = tx.try_send(json!({"access":status}));
    if !allowed { return Ok(()) }
    let (wake, events) = mpsc::sync_channel(1);
    let handler = TypedEventHandler::<Listener, UserNotificationChangedEventArgs>::new(move |_,_| {
        let _ = wake.try_send(());
        Ok(())
    });
    let token = listener.NotificationChanged(&handler).ok();
    let mut seen = None;
    while matches!(stopped.try_recv(), Err(mpsc::TryRecvError::Empty)) {
        let _ = scan(&listener, &mut seen, tx);
        let _ = events.recv_timeout(Duration::from_millis(650));
    }
    if let Some(token) = token { let _ = listener.RemoveNotificationChanged(token); }
    Ok(())
}

#[test]
fn application_names() {
    assert_eq!(messenger("Telegram.Desktop"),Some("Telegram"));
    assert_eq!(messenger("Telegram.TelegramDesktop"),Some("Telegram"));
    assert_eq!(messenger("AyuGram"),Some("Telegram"));
    assert_eq!(messenger("Телеграм"),Some("Telegram"));
    assert_eq!(messenger("com.squirrel.Discord"),Some("Discord"));
    assert_eq!(messenger("ДИСКОРД"),Some("Discord"));
    assert_eq!(messenger("Explorer"),None);
}

#[test]
fn muted_ids_do_not_replay() {
    let mut baseline = HashSet::new();
    assert!(!is_new(1, &mut baseline, &None));
    let mut muted = HashSet::new();
    set_dnd(true);
    assert!(RESUMED.lock().unwrap().is_none());
    assert!(is_new(2, &mut muted, &Some(baseline)));
    set_dnd(false);
    assert!(RESUMED.lock().unwrap().unwrap() > 0);
    let mut after = HashSet::new();
    let seen = Some(muted);
    assert!(!is_new(2, &mut after, &seen));
    assert!(is_new(3, &mut after, &seen));
}

#[test]
#[ignore = "Creates silent local test notifications on a Windows desktop"]
fn desktop_activation_data() -> Result<()> {
    use windows::{core::HSTRING, Data::Xml::Dom::XmlDocument, UI::Notifications::{ToastNotification, ToastNotificationManager}};
    let _apartment = super::Apartment(unsafe { super::RoInitialize(super::RO_INIT_MULTITHREADED) }.is_ok());
    for app in ["Discord", "Telegram"] {
        let (id, _) = handler(app).unwrap();
        let notifier = ToastNotificationManager::CreateToastNotifierWithId(&HSTRING::from(id))?;
        let xml = XmlDocument::new()?;
        xml.LoadXml(&HSTRING::from(r#"<toast launch="action=open&amp;test=1"><visual><binding template="ToastGeneric"><text>FreeAgent local test</text><text>Preview</text></binding></visual><audio silent="true"/></toast>"#))?;
        let toast = ToastNotification::CreateToastNotification(&xml)?;
        toast.SetTag(&HSTRING::from("FreeAgentTest"))?;
        toast.SetSuppressPopup(true)?;
        notifier.Show(&toast)?;
        thread::sleep(Duration::from_millis(650));
        let result = launch_args(app, id, "FreeAgent local test", "Preview");
        let other = launch_args(app, id, "FreeAgent local test", "Different");
        let _ = notifier.Hide(&toast);
        assert_eq!(result.as_deref(), Some("action=open&test=1"));
        assert!(other.is_none());
    }
    Ok(())
}

#[test]
fn notification_fields() {
    let fields = [" ", " Alice ", "Hello", "", "world"].into_iter().map(str::to_owned);
    assert_eq!(notification_text(fields), ("Alice".into(), "Hello world".into()));
    assert_eq!(notification_text(["Bob".to_owned()].into_iter()), ("Bob".into(), String::new()));
}

// One sliding quiet interval across both messengers, scoped to the controller.
pub fn first_in_burst(q: &Value) -> bool {
    !q["busy"].as_bool().unwrap_or(true) && q["elapsed"].as_f64().unwrap_or_default() >= 4.0
}

#[test]
fn burst_gate() {
    assert!(first_in_burst(&json!({"busy":false,"elapsed":5})));
    assert!(!first_in_burst(&json!({"busy":true,"elapsed":7})));
    assert!(!first_in_burst(&json!({"busy":false,"elapsed":0.1})));
}

fn display_fields(fields: &[String], title: String, message: String) -> (String,String) {
    if let [group, sender, body] = fields {
        let sender = sender.trim().trim_end_matches(':');
        if !group.trim().is_empty() && !sender.is_empty() && !body.trim().is_empty()
            && !title.contains(" @ ") && !title.contains(" #") {
            return (format!("{sender} @ {}",group.trim()),body.trim().into());
        }
    }
    (title,message)
}

#[test]
fn toast_targets() {
    assert!(default_action("Telegram","session=123&action=open&peer=77"));
    assert!(default_action("Telegram","peer=77&msg=5"));
    assert!(!default_action("Telegram","action=reply&peer=77"));
    assert!(!default_action("Telegram","action=open&action=reply"));
    let fields = ["Группа".into(),"Автор:".into(),"Привет".into()];
    assert_eq!(display_fields(&fields,String::new(),String::new()),("Автор @ Группа".into(),"Привет".into()));
}
