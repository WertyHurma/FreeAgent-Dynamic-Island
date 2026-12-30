use super::{fail, json, Result, Value, Mutex};
use windows::Win32::{
    Foundation::{FILETIME, HWND, RECT},
    Graphics::Gdi::{GetMonitorInfoW, MonitorFromWindow, MONITORINFO, MONITOR_DEFAULTTONEAREST},
    System::{SystemInformation::{GlobalMemoryStatusEx, MEMORYSTATUSEX}, Threading::GetSystemTimes},
    UI::{WindowsAndMessaging::*, Input::KeyboardAndMouse::*},
};

unsafe fn fullscreen() -> bool {
    let fg = GetForegroundWindow();
    let mut r = RECT::default();
    let mut info = MONITORINFO { cbSize: size_of::<MONITORINFO>() as u32, ..Default::default() };
    if fg == GetShellWindow() || GetWindowRect(fg, &mut r).is_err()
        || !GetMonitorInfoW(MonitorFromWindow(fg, MONITOR_DEFAULTTONEAREST), &mut info).as_bool() {
        return false;
    }
    let m = info.rcMonitor;
    r.left <= m.left && r.top <= m.top && r.right >= m.right && r.bottom >= m.bottom
}

pub fn level(q: &Value) -> Result<Value> {
    let hwnd = HWND(q["hwnd"].as_u64().unwrap_or_default() as *mut _);
    unsafe {
        let mut pid = 0;
        GetWindowThreadProcessId(hwnd, Some(&mut pid));
        if pid != std::process::id() { return Err(fail("Unknown overlay")); }
        let old = GetWindowLongW(hwnd, GWL_EXSTYLE) as u32;
        let mask = (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TOPMOST).0;
        let restore = q["restore"].as_u64();
        let wanted = restore.unwrap_or(mask as u64) as u32 & mask;
        if old & mask != wanted || !q["tick"].as_bool().unwrap_or(false) || fullscreen() {
            SetWindowLongW(hwnd, GWL_EXSTYLE, ((old & !mask) | wanted) as i32);
            let z = if wanted & WS_EX_TOPMOST.0 != 0 { HWND_TOPMOST } else { HWND_NOTOPMOST };
            SetWindowPos(hwnd,z,0,0,0,0,SWP_NOACTIVATE|SWP_NOMOVE|SWP_NOSIZE|SWP_NOOWNERZORDER)?;
        }
        Ok(json!(old & mask))
    }
}

pub fn hotkey(q:&Value) -> Value {
    let slot = q["slot"].as_i64().unwrap_or_default() as i32;
    unsafe {
        json!(if let Some(vk) = q["vk"].as_u64() {
            RegisterHotKey(None,slot,HOT_KEY_MODIFIERS(q["mods"].as_u64().unwrap_or_default() as u32)|MOD_NOREPEAT,vk as u32).is_ok()
        } else { UnregisterHotKey(None,slot).is_ok() })
    }
}

pub fn metrics() -> Result<Value> {
    static PRIOR: Mutex<Option<(u64,u64)>> = Mutex::new(None);
    let mut mem = MEMORYSTATUSEX { dwLength:size_of::<MEMORYSTATUSEX>() as u32, ..Default::default() };
    let (mut idle,mut kernel,mut user) = (FILETIME::default(), FILETIME::default(), FILETIME::default());
    unsafe {
        GlobalMemoryStatusEx(&mut mem)?;
        GetSystemTimes(Some(&mut idle),Some(&mut kernel),Some(&mut user))?;
    }
    let ticks = |v:FILETIME| ((v.dwHighDateTime as u64)<<32) | v.dwLowDateTime as u64;
    let (total, idle) = (ticks(kernel)+ticks(user),ticks(idle));
    let cpu = PRIOR.lock().unwrap().replace((total,idle)).and_then(|(prior, off)| {
        let dt = total.saturating_sub(prior);
        (dt > 0).then(||100. * dt.saturating_sub(idle.saturating_sub(off)) as f64 / dt as f64)
    });
    Ok(json!([cpu,mem.ullTotalPhys-mem.ullAvailPhys,mem.ullTotalPhys]))
}

// NVML is optional. Resolve only the system driver, once per process.
pub fn gpu() -> Value {
    use windows::{core::{s,w}, Win32::System::LibraryLoader::*};
    type Handle = *mut std::ffi::c_void;
    type Index = unsafe extern "C" fn(u32,*mut Handle)->i32;
    type Load = unsafe extern "C" fn(Handle,*mut [u32;2])->i32;
    type Temp = unsafe extern "C" fn(Handle,u32,*mut u32)->i32;
    static API: std::sync::OnceLock<Option<(Index, Load, Temp)>> = std::sync::OnceLock::new();
    unsafe {
        let Some((index,load,temp)) = API.get_or_init(|| {
            let lib = LoadLibraryExW(w!("nvml.dll"),None,LOAD_LIBRARY_SEARCH_SYSTEM32).ok()?;
            let init: unsafe extern "C" fn()->i32 = std::mem::transmute(GetProcAddress(lib,s!("nvmlInit_v2"))?);
            if init()!=0 { return None; }
            Some((std::mem::transmute(GetProcAddress(lib,s!("nvmlDeviceGetHandleByIndex_v2"))?),
                std::mem::transmute(GetProcAddress(lib,s!("nvmlDeviceGetUtilizationRates"))?),
                std::mem::transmute(GetProcAddress(lib,s!("nvmlDeviceGetTemperature"))?)))
        }) else { return Value::Null };
        let mut device = std::ptr::null_mut();
        let mut usage = [0;2];
        let mut degrees = 0;
        if index(0,&mut device)==0 && load(device,&mut usage)==0 && temp(device,0,&mut degrees)==0 {
            return json!([usage[0],degrees]);
        }
        Value::Null
    }
}

pub fn due(q:&Value) -> Value {
    let now = q["now"].as_i64().unwrap_or_default();
    json!(q["times"].as_array().into_iter().flatten().enumerate()
        .filter_map(|(i,t)| t.as_i64().filter(|v| *v<=now).map(|_|i)).collect::<Vec<_>>())
}

// Extract structured properties. Qt handles TZID, local DST and recurrence arithmetic.
pub fn calendar(bytes:&[u8]) -> Result<Value> {
    if bytes.len()>8*1024*1024 {return Err(fail("Calendar too large"));}
    let text=std::str::from_utf8(bytes).map_err(|_|fail("Calendar encoding"))?;
    let text=text.trim_start_matches('\u{feff}').replace("\r\n","\n").replace("\n ","").replace("\n\t","");
    if !text.contains("BEGIN:VCALENDAR") || !text.contains("END:VCALENDAR") {return Err(fail("Calendar format"));}
    let mut events=vec![];
    let mut current=None;
    for line in text.lines() {
        match line {
            "BEGIN:VEVENT"=>current=Some(json!({})),
            "END:VEVENT"=>if let Some(event)=current.take() {
                if events.len()>=20000 {return Err(fail("Calendar too large"));}
                if event["STATUS"][0]!="CANCELLED" {events.push(event);}
            },
            _=>if let Some(event)=current.as_mut() {
                let Some((prop,value))=line.split_once(':') else {continue};
                let mut parts=prop.split(';');
                let key=parts.next().unwrap();
                if !matches!(key,"SUMMARY"|"DTSTART"|"RRULE"|"STATUS"|"EXDATE"){continue}
                let params:serde_json::Map<String,Value>=parts.filter_map(|p|p.split_once('='))
                    .map(|(k,v)|(k.to_owned(),json!(v))).collect();
                if key=="EXDATE" {
                    if event[key].is_null(){event[key]=json!([]);}
                    event[key].as_array_mut().unwrap().push(json!([value,params]));
                } else {event[key]=json!([value,params]);}
            }
        }
    }
    Ok(Value::Array(events))
}

#[test]
fn scheduled_and_folded() {
    assert_eq!(due(&json!({"now":3,"times":[null,3,4,1]})),json!([1,3]));
    let data=b"BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nSUMMARY:Hello\r\n world\r\nEND:VEVENT\r\nEND:VCALENDAR";
    assert_eq!(calendar(data).unwrap()[0]["SUMMARY"][0],"Helloworld");
}


// Avoid psutil lookups on every FPS timer tick. Java and Unity require
// additional checks in the cached Python classifier.
pub fn game(q:&Value) -> Result<Value> {
    use windows::{core::PWSTR, Win32::{Foundation::CloseHandle, System::Threading::*}};
    let mut pid=0;
    let mut buf=[0u16;32768];
    let mut len=buf.len() as u32;
    unsafe {
        GetWindowThreadProcessId(GetForegroundWindow(),Some(&mut pid));
        if pid == 0 || pid == std::process::id() {return Ok(json!(0));}
        let process=OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION,false,pid)?;
        let result=QueryFullProcessImageNameW(process,PROCESS_NAME_WIN32,PWSTR(buf.as_mut_ptr()),&mut len);
        let _=CloseHandle(process);
        result?;
    }
    let path=String::from_utf16_lossy(&buf[..len as usize]).to_lowercase();
    let file=path.rsplit('\\').next().unwrap_or_default();
    let name=file.strip_suffix(".exe").unwrap_or(file);
    let known=q["arg"].as_str().unwrap_or_default().split(',').any(|entry|{
        let entry=entry.trim();
        entry.strip_suffix(".exe").unwrap_or(entry)==name
    });
    let packaged=["-win64-shipping","-wingdk-shipping","_gtaprocess"].iter().any(|suffix|name.ends_with(suffix));
    if known || packaged {return Ok(json!(pid));}
    if ["launcher","crash","helper","webview","editor","setup","updater","wallpaper","anticheat"]
        .iter().any(|part|name.contains(part)) {return Ok(json!(0));}
    if path.split('\\').any(|part|matches!(part,"steamapps"|"xboxgames"|"gog games"|"epic games"|"riot games"|"battlestate games"|"ubisoft game launcher"))
        && !matches!(name,"steam"|"riotclientux"|"upc"|"uplay"|"unrealengine") {
        return Ok(json!(pid));
    }
    Ok(json!({"check":pid}))
}
