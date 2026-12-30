use crate::fail;
use serde_json::{json, Value};
use std::{
    fs, os::windows::fs::MetadataExt, path::PathBuf,
    sync::{Mutex, atomic::{AtomicBool, Ordering}},
};
use windows::core::Result;
use url::Url;
use scraper::{Html, Selector, ElementRef};

const SITES: &[(&[&str], &str)] = &[
    (&["youtube", "ютуб"], "https://www.youtube.com"),
    (&["vk", "вк", "вконтакте"], "https://vk.com"),
    (&["rutube", "рутуб"], "https://rutube.ru"),
    (&["twitch", "твич"], "https://www.twitch.tv"),
    (&["telegram", "тг"], "https://web.telegram.org"),
    (&["github", "гитхаб"], "https://github.com"),
    (&["yandex", "яндекс"], "https://ya.ru"),
    (&["google", "гугл"], "https://www.google.com"),
    (&["kinopoisk", "кинопоиск"], "https://www.kinopoisk.ru"),
    (&["steam", "стим"], "https://store.steampowered.com"),
    (&["ozon", "озон"], "https://www.ozon.ru"),
    (&["wildberries", "вб"], "https://www.wildberries.ru"),
    (&["gosuslugi", "госуслуги"], "https://www.gosuslugi.ru"),
];

pub fn official_site(target: &str) -> Option<String> {
    let target = target.trim().trim_matches('"').trim();
    let name = target.trim_end_matches('/').to_lowercase();
    let parsed = Url::parse(target).ok();
    for &(aliases, home) in SITES {
        let host = home.trim_start_matches("https://");
        let bare = host.trim_start_matches("www.");
        if aliases.contains(&name.as_str()) || name == host || name == bare {
            return Some(home.into());
        }
        if let Some(url) = &parsed {
            if url.scheme() == "https" && url.port().is_none() && url.username().is_empty()
                && url.password().is_none() && matches!(url.domain(), Some(d) if d == host || d == bare)
            {
                return Some(url.to_string());
            }
        }
    }
    None
}

fn destination(href: &str) -> Option<Url> {
    let base = Url::parse("https://html.duckduckgo.com/").ok()?;
    let mut url = base.join(href).ok()?;
    if matches!(url.domain(), Some("duckduckgo.com" | "html.duckduckgo.com" | "www.duckduckgo.com")) {
        let (_, target) = url.query_pairs().find(|(key, _)| key == "uddg")?;
        url = Url::parse(&target).ok()?;
    }
    (url.scheme() == "https" && url.domain().is_some() && url.username().is_empty()
        && url.password().is_none() && url.port().is_none()).then_some(url)
}

fn search_results(html: &str) -> Value {
    let doc = Html::parse_document(html);
    let blocks = Selector::parse(".result:not(.result--ad)").unwrap();
    let links = Selector::parse("a.result__a").unwrap();
    let snippets = Selector::parse(".result__snippet").unwrap();
    let text = |e: ElementRef| e.text().collect::<String>().split_whitespace()
        .collect::<Vec<_>>().join(" ").chars().take(500).collect::<String>();
    let mut seen = std::collections::HashSet::new();
    Value::Array(doc.select(&blocks).filter_map(|block| {
        let link = block.select(&links).next()?;
        let url = destination(link.attr("href")?)?.to_string();
        if !seen.insert(url.clone()) { return None; }
        let snippet = block.select(&snippets).next().map(text).unwrap_or_default();
        Some(json!({"title":text(link), "url":url, "snippet":snippet}))
    }).take(5).collect())
}

pub fn web_search(query: &str) -> Result<Value> {
    use std::{io::Read, time::Duration};
    let response = ureq::get("https://html.duckduckgo.com/html/")
        .query("q", query.trim())
        .set("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
        .timeout(Duration::from_secs(6))
        .call().map_err(|_| fail("DuckDuckGo недоступен"))?;
    let mut html = String::new();
    response.into_reader().take(2_000_000).read_to_string(&mut html)?;
    Ok(search_results(&html))
}

#[link(name = "kernel32")]
extern "system" {
    fn GetLogicalDrives() -> u32;
    fn GetDriveTypeW(root: *const u16) -> u32;
}

// Brackets inside PowerShell type literals, array indices and quoted strings
// belong to the argument. Never execute an unterminated tag.
pub fn parse(mut input: &str) -> Result<Value> {
    let mut visible = String::new();
    let mut actions = Vec::new();
    while let Some(start) = input.find("[CMD:") {
        visible.push_str(&input[..start]);
        input = &input[start + 5..];
        let mut depth = 1;
        let mut quote = None;
        let mut escaped = false;
        let mut end = None;
        for (i, c) in input.char_indices() {
            if input.starts_with("PS:") {
                if escaped { escaped = false; continue; }
                if c == '\x60' && quote != Some('\'') { escaped = true; continue; }
                if let Some(q) = quote {
                    if c == q { quote = None; }
                    continue;
                }
                if c == '"' || c == '\'' { quote = Some(c); continue; }
            }
            if c == '[' { depth += 1; }
            if c == ']' {
                depth -= 1;
                if depth == 0 { end = Some(i); break; }
            }
        }
        let end = end.ok_or_else(|| fail("Незакрытая команда помощника"))?;
        let body = &input[..end];
        let (op, arg) = body.split_once(':').unwrap_or((body, ""));
        if !matches!(op, "LAUNCH" | "WEB_SEARCH" | "FIND" | "OPEN_PATH" | "KILL" | "WINDOW" |
            "VOL" | "MEDIA" | "CLIPBOARD" | "SCREENSHOT" | "POWER" | "TIMER" | "NOTE" | "PS")
            || (op == "SCREENSHOT" && body != op)
            || (op != "SCREENSHOT" && arg.trim().is_empty())
        {
            return Err(fail("Некорректная команда помощника"));
        }
        let site = if op == "LAUNCH" { official_site(arg) } else { None };
        actions.push(json!([op, site.as_deref().unwrap_or(arg)]));
        input = &input[end+1..];
    }
    visible.push_str(input);
    Ok(json!({"text":visible.trim(), "actions":actions}))
}

static CANCEL: AtomicBool = AtomicBool::new(false);

pub fn cancel() -> Value {
    CANCEL.store(true, Ordering::Relaxed);
    Value::Null
}

fn disks() -> Vec<PathBuf> {
    let mask = unsafe { GetLogicalDrives() };
    (0..26).filter(|i| mask & (1 << i) != 0).filter_map(|i| {
        let root = format!("{}:\\", (b'A' + i) as char);
        let wide: Vec<_> = root.encode_utf16().chain([0]).collect();
        matches!(unsafe { GetDriveTypeW(wide.as_ptr()) }, 2 | 3 | 6).then(|| root.into())
    }).collect()
}

fn walk(mut stack: Vec<PathBuf>, needle: &str, hits: &Mutex<Vec<PathBuf>>, full: &AtomicBool,
        mut distribute: Option<&mut [Vec<PathBuf>]>) {
    let mut index = 0;
    while let Some(dir) = stack.pop() {
        let Ok(entries) = fs::read_dir(dir) else { continue };
        for entry in entries.flatten() {
            if full.load(Ordering::Relaxed) || CANCEL.load(Ordering::Relaxed) { return; }
            let name = entry.file_name().to_string_lossy().to_lowercase();
            if matches!(name.as_str(), "windows" | "$recycle.bin" | "system volume information"
                | "winsxs" | "node_modules") { continue; }
            let Ok(meta) = entry.metadata() else { continue };
            if meta.file_attributes() & 0x400 != 0 { continue; } // Junctions and other reparse points
            if name.contains(needle) {
                let mut out = hits.lock().unwrap();
                if out.len() < 15 { out.push(entry.path()); }
                if out.len() == 15 { full.store(true, Ordering::Relaxed); return; }
            }
            if meta.is_dir() {
                if let Some(buckets) = distribute.as_deref_mut() {
                    buckets[index].push(entry.path());
                    index = (index + 1) % buckets.len();
                } else {
                    stack.push(entry.path());
                }
            }
        }
    }
}

pub fn find(arg: &str) -> Result<Value> {
    let needle = arg.trim().to_lowercase();
    if needle.is_empty() { return Err(fail("Введите имя для поиска")); }
    CANCEL.store(false, Ordering::Relaxed);
    let hits = Mutex::new(Vec::new());
    let full = AtomicBool::new(false);
    std::thread::scope(|scope| {
        for root in disks() {
            let (n, h, f) = (&needle, &hits, &full);
            scope.spawn(move || {
                let mut buckets = vec![Vec::new(); 4];
                walk(vec![root], n, h, f, Some(&mut buckets));
                std::thread::scope(|workers| {
                    for dirs in buckets {
                        workers.spawn(move || walk(dirs, n, h, f, None));
                    }
                });
            });
        }
    });
    let mut result = hits.into_inner().unwrap();
    result.sort_by_key(|p| p.file_name().unwrap_or_default().to_string_lossy().to_lowercase() != needle);
    Ok(json!(result.iter().map(|p| p.to_string_lossy()).collect::<Vec<_>>()))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn sites_and_search() {
        for &(aliases, url) in SITES {
            for alias in aliases {
                let tag = format!("[CMD:LAUNCH: {} ]", alias.to_uppercase());
                assert_eq!(parse(&tag).unwrap()["actions"][0][1], url);
            }
        }
        assert!(official_site("https://youtube.com.example.org/@fake").is_none());
        assert!(official_site("https://youtube.com@evil.example").is_none());
        assert_eq!(parse("[CMD:WEB_SEARCH:youtube канал Rust]").unwrap()["actions"][0][1], "youtube канал Rust");
        let mut html = String::from("<div class='result'><a class='result__a' href='javascript:void(0)'>bad</a></div>");
        for i in 0..7 {
            html += &format!("<div class='result'><a class='result__a' href='//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.youtube.com%2F%40test{i}&amp;rut=xyz'>A &amp; B</a><a class='result__snippet'>Hello <b>world</b></a></div>");
        }
        let rows = search_results(&html);
        assert_eq!(rows.as_array().unwrap().len(), 5);
        assert_eq!(rows[0], json!({"title":"A & B","url":"https://www.youtube.com/@test0","snippet":"Hello world"}));
    }
    #[test]
    fn search_filters_and_caps_results() {
        let root = std::env::temp_dir().join(format!("freeagent-test-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        fs::create_dir(root.join("node_modules")).unwrap();
        fs::write(root.join("node_modules/ИСКАТЬ"), "").unwrap();
        let hits = Mutex::new(Vec::new());
        let full = AtomicBool::new(false);
        walk(vec![root.clone()], "искать", &hits, &full, None);
        assert!(hits.lock().unwrap().is_empty());
        for i in 0..20 { fs::write(root.join(format!("ИСКАТЬ{i}")), "").unwrap(); }
        walk(vec![root.clone()], "искать", &hits, &full, None);
        assert_eq!(hits.lock().unwrap().len(), 15);
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn tags_preserve_arguments() {
        let p = parse("Да [CMD:PS:[int]$a[0] + ']'][CMD:OPEN_PATH:D:\\Мои файлы]").unwrap();
        assert_eq!(p["text"], "Да");
        assert_eq!(p["actions"][0][1], "[int]$a[0] + ']'");
        assert_eq!(p["actions"][1][1], "D:\\Мои файлы");
        assert!(parse("[CMD:PS:broken").is_err());
    }
}
