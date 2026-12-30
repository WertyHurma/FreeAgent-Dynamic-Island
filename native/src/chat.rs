//! Fallback for notifications without an app activation argument. Only inspect
//! chat rows in the foreground messenger, and verify search focus before keyboard fallback.
use windows::{core::{Result, VARIANT}, Win32::{
    Foundation::HWND, System::Com::{CoCreateInstance, CLSCTX_INPROC_SERVER},
    UI::{Accessibility::*, WindowsAndMessaging::GetForegroundWindow},
}};

fn normalized(s: &str) -> String {
    s.split_whitespace().collect::<Vec<_>>().join(" ").to_lowercase()
}

fn name_matches(label: &str, sender: &str) -> bool {
    let label = normalized(label);
    let label = label.trim_start_matches('#').trim_start();
    let label = ["unread, ", "не прочитано, ", "непрочитано, "].iter()
        .find_map(|prefix|label.strip_prefix(prefix)).unwrap_or(label);
    label == sender || label.strip_prefix(sender).is_some_and(|tail|
        [", ", " — ", " · ", ": "].iter().any(|sep| tail.starts_with(sep)))
}

pub fn select(handle: u64, app: &str, sender: &str, message: &str) -> Result<bool> {
    let hwnd = HWND(handle as *mut _);
    let sender = normalized(sender);
    let message = normalized(message);
    if sender.is_empty() || !matches!(app, "Discord" | "Telegram") { return Ok(false); }
    unsafe {
        if GetForegroundWindow() != hwnd { return Ok(false); }
        let uia: IUIAutomation = CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER)?;
        let root = uia.ElementFromHandle(hwnd)?;
        let kind = if app == "Telegram" { UIA_ListItemControlTypeId } else { UIA_HyperlinkControlTypeId };
        let rows = root.FindAll(TreeScope_Descendants,
            &uia.CreatePropertyCondition(UIA_ControlTypePropertyId, &VARIANT::from(kind.0))?)?;
        let mut candidates = Vec::new();
        for i in 0..rows.Length()? {
            let row = rows.GetElement(i)?;
            let label = row.CurrentName().unwrap_or_default().to_string();
            if !name_matches(&label, &sender) { continue; }
            let exact = !message.is_empty() && normalized(&label).contains(&message);
            if app == "Telegram" {
                let id = row.CurrentAutomationId().unwrap_or_default().to_string();
                let class = row.CurrentClassName().unwrap_or_default().to_string();
                // Some Qt versions expose only a generic ListItem. Require both
                // the complete title and message preview for that fallback.
                if !id.contains("Dialogs::") && !class.contains("Dialogs::")
                    && !(exact && message.chars().count() >= 4 && normalized(&label) != sender) { continue; }
            } else {
                // Ignore links in the message stream, including user-posted URLs.
                let class = row.CurrentClassName().unwrap_or_default().to_string();
                let id = row.CurrentAutomationId().unwrap_or_default().to_string();
                if !class.contains("linkButton") && !class.contains("channelLink")
                    && !id.contains("private-channels") && !id.contains("channels___") { continue; }
            }
            candidates.push((row, exact));
        }
        if candidates.len() > 1 { candidates.retain(|(_, exact)| *exact); }
        if candidates.len() != 1 || GetForegroundWindow() != hwnd { return Ok(false); }
        let row = &candidates[0].0;
        if !name_matches(&row.CurrentName()?.to_string(), &sender) { return Ok(false); }
        if let Ok(invoke) = row.GetCurrentPatternAs::<IUIAutomationInvokePattern>(UIA_InvokePatternId) {
            invoke.Invoke()?;
        } else if let Ok(select) = row.GetCurrentPatternAs::<IUIAutomationSelectionItemPattern>(UIA_SelectionItemPatternId) {
            select.Select()?;
        } else {
            return Ok(false);
        }
    }
    Ok(true)
}

#[test]
fn match_complete_chat_names() {
    assert!(name_matches("Анна, Привет", "анна"));
    assert!(name_matches("# новости, канал", "новости"));
    assert!(!name_matches("Анна Петрова, Привет", "анна"));
    assert!(!name_matches("Павел, Анна", "анна"));
}

// Do not paste into a conversation or press Enter on a message draft.
pub fn search_focus(handle: u64, app: &str, query: &str) -> Result<bool> {
    let hwnd = HWND(handle as *mut _);
    unsafe {
        if GetForegroundWindow() != hwnd { return Ok(false); }
        let uia: IUIAutomation = CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER)?;
        let mut field = uia.GetFocusedElement()?;
        // Electron reports the root document as focused while its modal
        // quick switcher owns keyboard input. Match the visible modal only.
        if app == "Discord" && field.CurrentControlType()? != UIA_ComboBoxControlTypeId {
            let root = uia.ElementFromHandle(hwnd)?;
            let combos = root.FindAll(TreeScope_Descendants,
                &uia.CreatePropertyCondition(UIA_ControlTypePropertyId, &VARIANT::from(UIA_ComboBoxControlTypeId.0))?)?;
            for i in 0..combos.Length()? {
                let candidate = combos.GetElement(i)?;
                let name = normalized(&candidate.CurrentName()?.to_string());
                if !candidate.CurrentIsOffscreen()?.as_bool() && (name.contains("quick switch") || name.contains("быстрое переключение")) {
                    field = candidate;
                    break;
                }
            }
        }
        let kind = field.CurrentControlType()?;
        if field.CurrentIsPassword()?.as_bool() || !(kind == UIA_EditControlTypeId ||
            (app == "Discord" && kind == UIA_ComboBoxControlTypeId)) {
            return Ok(false);
        }
        let label = normalized(&format!("{} {} {} {}",field.CurrentName()?,field.CurrentAutomationId()?,
            field.CurrentClassName()?,field.CurrentHelpText()?));
        let rect = field.CurrentBoundingRectangle()?;
        let root = uia.ElementFromHandle(hwnd)?.CurrentBoundingRectangle()?;
        let top_left = app == "Telegram" && rect.top >= root.top && rect.top < root.top + (root.bottom-root.top)/3
            && rect.left < root.left + (root.right-root.left)/2;
        if !top_left && !["search","поиск","quick switch","quickswitch","переключ","куда вы хотите","where would"]
            .iter().any(|key|label.contains(key)) { return Ok(false); }
        if !query.is_empty() {
            let value = if let Ok(p) = field.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId) {
                p.CurrentValue()?.to_string()
            } else {
                field.GetCurrentPatternAs::<IUIAutomationTextPattern>(UIA_TextPatternId)?
                    .DocumentRange()?.GetText(512)?.to_string()
            };
            if normalized(&value) != normalized(query) { return Ok(false); }
        }
        Ok(GetForegroundWindow() == hwnd)
    }
}
