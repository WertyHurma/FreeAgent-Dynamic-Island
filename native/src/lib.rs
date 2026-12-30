use std::{ffi::{CStr,CString,c_char},net::{ToSocketAddrs,IpAddr},slice};
use serde_json::{Value,json};
use windows::{
    core::{Result,Error,HRESULT},
    Graphics::Imaging::{SoftwareBitmap,BitmapPixelFormat},
    Storage::Streams::DataWriter,
    Media::Ocr::OcrEngine,
    UI::Notifications::{Management::UserNotificationListener,NotificationKinds},
    Win32::{Foundation::POINT,UI::{WindowsAndMessaging::*,Accessibility::*},
    NetworkManagement::IpHelper::*,System::{Com::*,WinRT::*}}
};

fn fail(msg:&str)->Error {Error::new(HRESULT(0x80004005u32 as i32),msg)}
struct Apartment(bool);
impl Drop for Apartment {
    fn drop(&mut self){if self.0 {unsafe{RoUninitialize()}}}
}

fn recognize(bytes:&[u8],w:i32,h:i32)->Result<String>{
    if w<1 || h<1 || bytes.len()!=w as usize*h as usize*4 {return Err(fail("Invalid bitmap"))}
    let writer=DataWriter::new()?;
    writer.WriteBytes(bytes)?;
    let image=SoftwareBitmap::CreateCopyFromBuffer(&writer.DetachBuffer()?,BitmapPixelFormat::Bgra8,w,h)?;
    let engine=OcrEngine::TryCreateFromUserProfileLanguages()?;
    let result=engine.RecognizeAsync(&image)?.get()?;
    Ok(result.Lines()?.into_iter().filter_map(|line|line.Text().ok().map(|t|t.to_string())).collect::<Vec<_>>().join("\n"))
}

fn selected()->Result<String>{
    unsafe{
        let uia:IUIAutomation=CoCreateInstance(&CUIAutomation,None,CLSCTX_INPROC_SERVER)?;
        let focus=uia.GetFocusedElement()?;
        if focus.CurrentIsPassword()?.as_bool() {return Err(fail("Protected field"))}
        let pattern:IUIAutomationTextPattern=focus.GetCurrentPatternAs(UIA_TextPatternId)?;
        let ranges=pattern.GetSelection()?;
        let mut lines=Vec::new();
        for n in 0..ranges.Length()?.min(16) {
            lines.push(ranges.GetElement(n)?.GetText(16000)?.to_string());
        }
        Ok(lines.join("\n"))
    }
}

fn pin()->Result<bool>{
    unsafe{
        let mut point=POINT::default();
        GetCursorPos(&mut point)?;
        let hwnd=GetAncestor(WindowFromPoint(point),GA_ROOT);
        let mut pid=0;
        GetWindowThreadProcessId(hwnd,Some(&mut pid));
        if pid==0 || pid==std::process::id() || hwnd==GetShellWindow() || hwnd==GetDesktopWindow() {
            return Err(fail("Select a different window"))
        }
        let enable=(GetWindowLongW(hwnd,GWL_EXSTYLE) as u32 & WS_EX_TOPMOST.0)==0;
        SetWindowPos(hwnd,if enable {HWND_TOPMOST} else {HWND_NOTOPMOST},0,0,0,0,SWP_NOACTIVATE|SWP_NOMOVE|SWP_NOSIZE)?;
        Ok(enable)
    }
}

fn ping(host:&str)->Result<u32>{
    if host.len()>253 || !host.bytes().all(|c|c.is_ascii_alphanumeric() || c==b'.' || c==b'-') {return Err(fail("Invalid host"))}
    let ip=(host,0).to_socket_addrs().map_err(|_|fail("DNS"))?.find_map(|s|match s.ip(){IpAddr::V4(v)=>Some(v),_=>None}).ok_or_else(||fail("IPv4"))?;
    unsafe {
        let handle=IcmpCreateFile()?;
        let mut buffer=[0u64;32];
        let count=IcmpSendEcho(handle,u32::from_ne_bytes(ip.octets()),b"FreeAgent".as_ptr().cast(),9,None,buffer.as_mut_ptr().cast(),256,900);
        let _=IcmpCloseHandle(handle);
        let reply=&*buffer.as_ptr().cast::<ICMP_ECHO_REPLY>();
        if count>0 && reply.Status==0 {Ok(reply.RoundTripTime)} else {Err(fail("No response"))}
    }
}

fn popup_text(handle:u64, recheck:bool)->Result<String>{
    use windows::Win32::Foundation::HWND;
    unsafe {
        let hwnd=HWND(handle as *mut _);
        if !recheck && !IsWindowVisible(hwnd).as_bool(){return Ok(String::new())}
        let uia:IUIAutomation=CoCreateInstance(&CUIAutomation,None,CLSCTX_INPROC_SERVER)?;
        let root=uia.ElementFromHandle(hwnd)?;
        let elements=root.FindAll(TreeScope_Descendants,&uia.CreateTrueCondition()?)?;
        let mut fields = Vec::new();
        for i in 0..elements.Length()?.min(32) {
            let item=elements.GetElement(i)?;
            if item.CurrentControlType()?!=UIA_TextControlTypeId {continue}
            let text=item.CurrentName()?.to_string();
            if !text.trim().is_empty() {
                fields.push(text);
                if fields.len() == 3 { break; }
            }
        }
        if fields.len() == 3 {
            return Ok(format!("{} @ {}\n{}", fields[1], fields[0], fields[2]));
        }
        Ok(fields.join("\n"))
    }
}

mod alerts;
mod desktop;
mod chat;
mod focus;
mod agent_actions;
mod speech;

fn api_url(endpoint:&str)->String{
    let base=endpoint.trim().trim_end_matches('/');
    if base.ends_with("/chat/completions") || base.ends_with("/api/chat"){base.into()}
    else if base.ends_with("/v1"){format!("{base}/chat/completions")}
    else{format!("{base}/v1/chat/completions")}
}

use std::{process::{Command,Stdio,Child},os::windows::process::CommandExt,
    io::{BufReader,BufRead},sync::{Mutex,OnceLock},time::{Instant,Duration},thread};

static CAPTURE:Mutex<Option<Child>>=Mutex::new(None);
static FRAME:OnceLock<Mutex<Option<(u32,Instant,f64)>>> = OnceLock::new();

fn foreground()->u32 {
    unsafe{let mut pid=0;GetWindowThreadProcessId(GetForegroundWindow(),Some(&mut pid));pid}
}

fn start_frames(tool:&str, target:u32)->Result<bool>{
    if target==0 || target!=foreground(){return Err(fail("No active game"))}
    let mut slot=CAPTURE.lock().unwrap();
    if slot.is_some(){return Ok(true)}
    let mut child=Command::new(tool).args(["--output_stdout","--no_console_stats","--no_track_display",
        "--no_track_input","--no_track_gpu","--v1_metrics","--process_id",&target.to_string(),"--session_name",
        &format!("FreeAgent{}",std::process::id())])
        .stdout(Stdio::piped()).stderr(Stdio::null()).creation_flags(0x08000000)
        .spawn().map_err(|_|fail("PresentMon missing"))?;
    let output=child.stdout.take().unwrap();
    *slot=Some(child);
    let sample=FRAME.get_or_init(||Mutex::new(None));
    thread::spawn(move||{
        let mut columns=None;
        let mut last=Instant::now();
        let pid=target;
        let mut samples=std::collections::HashMap::<String,(u32,f64)>::new();
        let mut chain=None;
        for bytes in BufReader::new(output).split(b'\n').map_while(|l|l.ok()){
            let line=String::from_utf8_lossy(&bytes);
            let fields:Vec<_>=line.trim().split(',').map(|s|s.trim().trim_matches('"')).collect();
            if columns.is_none() {
                chain=fields.iter().position(|s|s.eq_ignore_ascii_case("SwapChainAddress"));
                columns=fields.iter().position(|s|s.eq_ignore_ascii_case("ProcessID"))
                    .zip(fields.iter().position(|s|s.eq_ignore_ascii_case("MsBetweenPresents") || s.eq_ignore_ascii_case("FrameTime")));
                continue
            }
            if last.elapsed()>Duration::from_millis(650) {
                if let Some((count,total))=samples.values().max_by_key(|s|s.0) {
                    *sample.lock().unwrap()=Some((pid,Instant::now(),1000.*(*count as f64)/total));
                }
                samples.clear();
                last=Instant::now();
            }
            if let Some((id,ms))=columns {
                if fields.get(id).and_then(|v|v.parse::<u32>().ok())!=Some(pid){continue}
                if let Some(delta)=fields.get(ms).and_then(|v|v.parse::<f64>().ok()){
                    if delta>0. && delta<2000. {
                        let key=chain.and_then(|i|fields.get(i)).copied().unwrap_or("");
                        let v=samples.entry(key.into()).or_default();
                        v.0+=1;v.1+=delta;
                    }
                }
            }
        }
    });
    Ok(true)
}

fn fps()->Result<Value>{
    let mut guard=CAPTURE.lock().unwrap();
    if let Some(proc)=guard.as_mut(){
        if let Ok(Some(_))=proc.try_wait(){return Err(fail("PresentMon stopped"))}
    }
    if let Some(frame)=FRAME.get(){
        if let Some((pid,at,value))=*frame.lock().unwrap() {
            if at.elapsed()<Duration::from_secs(3) && pid==foreground(){return Ok(json!(value.round() as u32))}
        }
    }
    Ok(Value::Null)
}

fn stop_frames(){
    if let Some(frame)=FRAME.get(){*frame.lock().unwrap()=None;}
    if let Some(mut child)=CAPTURE.lock().unwrap().take(){let _=child.kill();let _=child.wait();}
}

fn shutdown_timer(seconds:u64)->Result<bool>{
    if seconds>86400{return Err(fail("Out of range"))}
    let mut cmd=Command::new(std::path::PathBuf::from(std::env::var_os("SystemRoot").unwrap()).join("System32/shutdown.exe"));
    if seconds==0 {cmd.arg("/a");} else {cmd.args(["/s","/t",&seconds.to_string()]);}
    Ok(cmd.creation_flags(0x08000000).status().map_err(|_|fail("Shutdown failed"))?.success())
}

fn dispatch(q:Value, bytes:&[u8])->Result<Value>{
    let _apartment=Apartment(unsafe{RoInitialize(RO_INIT_MULTITHREADED)}.is_ok());
    let arg=q["arg"].as_str().unwrap_or("");
    Ok(match q["action"].as_str().unwrap_or("") {
        action @ ("speech_start" | "speech_poll" | "speech_stop" | "speech_cancel") => speech::dispatch(action,arg,bytes)?,
        "agent_parse"=>agent_actions::parse(arg)?,
        "web_search"=>agent_actions::web_search(arg)?,
        "official_site"=>json!(agent_actions::official_site(arg)),
        "focus_start"=>json!(focus::enable()?),
        "focus_stop"=>{focus::release()?; Value::Null},
        "focus_current"=>json!(focus::current()?),
        "dnd"=>alerts::set_dnd(q["enabled"].as_bool().ok_or_else(||fail("Expected bool"))?),
        "agent_find"=>agent_actions::find(arg)?,
        "agent_cancel"=>agent_actions::cancel(),
        "frames"=>json!(start_frames(arg,q["pid"].as_u64().unwrap_or(0) as u32)?),
        "fps"=>fps()?,
        "stop_frames"=>{stop_frames();json!(true)},
        "shutdown"=>json!(shutdown_timer(q["seconds"].as_u64().unwrap_or(u64::MAX))?),
        "ocr"=>json!(recognize(bytes,q["w"].as_i64().unwrap_or_default() as i32,q["h"].as_i64().unwrap_or_default() as i32)?),
        "pin"=>json!(pin()?),
        "selection"=>json!(selected()?),
        "url"=>json!(api_url(arg)),
        "ping"=>json!(ping(arg)?),
        "foreground"=>unsafe{let mut pid=0;GetWindowThreadProcessId(GetForegroundWindow(),Some(&mut pid));json!(pid)},
        "alerts_start"=>{alerts::start();json!(true)},
        "alerts"=>alerts::drain(),
        "notice_first"=>json!(alerts::first_in_burst(&q)),
        "notice_activate"=>json!(alerts::activate(q["id"].as_u64().unwrap_or_default() as u32, arg, q["stamp"].as_i64())?),
        "chat_search_focus"=>json!(chat::search_focus(q["hwnd"].as_u64().unwrap_or_default(), q["app"].as_str().unwrap_or_default(), arg)?),
        "select_chat"=>json!(chat::select(q["hwnd"].as_u64().unwrap_or_default(),
            q["app"].as_str().unwrap_or_default(), arg, q["message"].as_str().unwrap_or_default())?),
        "notice_dismiss"=>{alerts::dismiss(q["id"].as_u64().map(|id| id as u32), q["stamp"].as_i64()); Value::Null},
        "alerts_stop"=>{alerts::stop();json!(true)},
        "popup_text"=>json!(popup_text(q["hwnd"].as_u64().unwrap_or_default(),q["recheck"].as_bool().unwrap_or(false))?),
        "notice_level"=>desktop::level(&q)?,
        "game"=>desktop::game(&q)?,
        "metrics"=>desktop::metrics()?,
        "gpu"=>desktop::gpu(),
        "hotkey"=>desktop::hotkey(&q),
        "calendar"=>desktop::calendar(bytes)?,
        "due"=>desktop::due(&q),
        "rates"=>{
            let elapsed=q["elapsed"].as_f64().unwrap_or(1.).max(0.001);
            json!(["down","up"].map(|key| q[key].as_f64().unwrap_or_default().max(0.)*8./1e6/elapsed))
        },
        _=>return Err(fail("Unknown action"))
    })
}

#[no_mangle]
pub unsafe extern "C" fn freeagent_call(input:*const c_char, data:*const u8, size:usize)->*mut c_char {
    let output=std::panic::catch_unwind(||{
        let bytes=if data.is_null(){&[]}else{slice::from_raw_parts(data,size)};
        let q=serde_json::from_slice(CStr::from_ptr(input).to_bytes()).unwrap_or_default();
        match dispatch(q,bytes){Ok(value)=>json!({"ok":value}),Err(e)=>json!({"error":e.to_string()})}
    }).unwrap_or_else(|_|json!({"error":"Native operation failed"}));
    CString::new(output.to_string()).unwrap().into_raw()
}
#[no_mangle]
pub unsafe extern "C" fn freeagent_release(output:*mut c_char){
    if !output.is_null(){drop(CString::from_raw(output))}
}

#[test]
fn urls(){
    assert_eq!(api_url("https://gigachat.devices.sberbank.ru/api/v1/"),"https://gigachat.devices.sberbank.ru/api/v1/chat/completions");
    assert_eq!(api_url("https://example.com/api/chat"),"https://example.com/api/chat");
}

