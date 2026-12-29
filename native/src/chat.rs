//! Fallback for notifications without an app activation argument. Only inspect
//! chat rows in the foreground messenger, never type or send a search query.
use windows::{core::{Result, VARIANT}, Win32::{
    Foundation::HWND, System::Com::{CoCreateInstance, CLSCTX_INPROC_SERVER},
    UI::{Accessibility::*, WindowsAndMessaging::GetForegroundWindow},
}};

fn normalized(s: &str) -> String {
    s.split_whitespace().collect::<Vec<_>>().join(" ").to_lowercase()
}

fn name_matches(label: &str, sender: &str) -> bool {
    let label = normalized(label);
    label == sender || label.strip_prefix(sender).is_some_and(|tail| tail.starts_with(", "))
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
            if app == "Telegram" {
                let id = row.CurrentAutomationId().unwrap_or_default().to_string();
                let class = row.CurrentClassName().unwrap_or_default().to_string();
                if !id.contains("Dialogs::") && !class.contains("Dialogs::") { continue; }
            } else {
                // Ignore links in the message stream, including user-posted URLs.
                let class = row.CurrentClassName().unwrap_or_default().to_string();
                let id = row.CurrentAutomationId().unwrap_or_default().to_string();
                if !class.contains("linkButton") && !class.contains("channelLink")
                    && !id.contains("private-channels") { continue; }
            }
            let exact = !message.is_empty() && normalized(&label).contains(&message);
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
    assert!(!name_matches("Анна Петрова, Привет", "анна"));
    assert!(!name_matches("Павел, Анна", "анна"));
}
