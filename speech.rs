//! Offline Vosk streaming. Only the worker touches recognizer and model handles.
use super::fail;
use serde_json::{json, Value};
use std::{
    ffi::{c_char, c_void, CStr, CString},
    path::Path,
    sync::{mpsc::{sync_channel, Receiver, SyncSender}, Arc, Mutex},
};
use windows::{core::{Result, HSTRING, PCSTR}, Win32::System::LibraryLoader::{
    GetProcAddress, LoadLibraryExW, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR, LOAD_LIBRARY_SEARCH_SYSTEM32,
}};

type Handle = *mut c_void;
type ReadResult = unsafe extern "C" fn(Handle) -> *const c_char;

#[derive(Default)]
struct State {
    committed: String,
    partial: String,
    ready: bool,
    done: bool,
    message: Option<String>,
}

impl State {
    fn update(&mut self, value: &Value, complete: bool) {
        if complete {
            let text = value["text"].as_str().unwrap_or("").trim();
            if !text.is_empty() {
                if !self.committed.is_empty() { self.committed.push(' '); }
                self.committed.push_str(text);
            }
            self.partial.clear();
        } else {
            self.partial = value["partial"].as_str().unwrap_or("").trim().to_owned();
        }
    }

    fn snapshot(&self) -> Value {
        let text = format!("{} {}", self.committed, self.partial);
        json!({"text": text.trim(), "ready": self.ready, "done": self.done, "message": self.message})
    }
}

struct Session {
    tx: Option<SyncSender<Vec<u8>>>,
    state: Arc<Mutex<State>>,
}

static SESSION: Mutex<Option<Session>> = Mutex::new(None);

pub fn dispatch(action: &str, root: &str, audio: &[u8]) -> Result<Value> {
    let mut slot = SESSION.lock().unwrap();
    if action == "speech_cancel" {
        *slot = None;
        return Ok(Value::Null);
    }
    if action == "speech_start" {
        if slot.is_some() { return Err(fail("Диктовка уже запущена")); }
        let (tx, rx) = sync_channel(100);
        let state = Arc::new(Mutex::new(State::default()));
        let worker = state.clone();
        let root = root.to_owned();
        std::thread::spawn(move || {
            let result = run(Path::new(&root), rx, &worker);
            let mut state = worker.lock().unwrap();
            state.message = result.err().map(|e| e.to_string());
            state.done = true;
        });
        *slot = Some(Session { tx: Some(tx), state });
        return Ok(Value::Null);
    }
    let session = slot.as_mut().ok_or_else(|| fail("Диктовка остановлена"))?;
    if let Some(tx) = &session.tx {
        if !audio.is_empty() && matches!(tx.try_send(audio.to_vec()), Err(std::sync::mpsc::TrySendError::Full(_))) {
            return Err(fail("Не удалось обработать поток с микрофона"));
        }
    }
    if action == "speech_stop" {
        session.tx.take(); // Drain queued audio before getting the final result.
    }
    let snapshot = session.state.lock().unwrap().snapshot();
    if snapshot["done"] == true { *slot = None; }
    Ok(snapshot)
}

struct Resource(Handle, unsafe extern "C" fn(Handle));
impl Drop for Resource {
    fn drop(&mut self) { unsafe { (self.1)(self.0) } }
}

fn run(root: &Path, rx: Receiver<Vec<u8>>, state: &Mutex<State>) -> Result<()> {
    let dll = root.join("vosk").join("libvosk.dll");
    let path = CString::new(root.join("model").to_string_lossy().as_bytes())
        .map_err(|_| fail("Неверный путь к модели Vosk"))?;
    // Resolve only the bundled DLL and its adjacent dependencies.
    unsafe {
        let library = LoadLibraryExW(&HSTRING::from(dll.as_os_str()), None,
            LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32)
            .map_err(|e| fail(&format!("Не удалось загрузить библиотеку Vosk: {e}")))?;
        struct Library(windows::Win32::Foundation::HMODULE);
        impl Drop for Library {
            fn drop(&mut self) { unsafe { let _ = windows::Win32::Foundation::FreeLibrary(self.0); } }
        }
        let _guard = Library(library);
        macro_rules! function {
            ($name:literal, $signature:ty) => {{
                let ptr = GetProcAddress(library, PCSTR(concat!("vosk_", $name, "\0").as_ptr()))
                    .ok_or_else(|| fail("Несовместимая версия Vosk"))?;
                std::mem::transmute::<unsafe extern "system" fn() -> isize, $signature>(ptr)
            }};
        }
        let make_model = function!("model_new", unsafe extern "C" fn(*const c_char) -> Handle);
        let free_model = function!("model_free", unsafe extern "C" fn(Handle));
        let make_rec = function!("recognizer_new", unsafe extern "C" fn(Handle, f32) -> Handle);
        let free_rec = function!("recognizer_free", unsafe extern "C" fn(Handle));
        let accept = function!("recognizer_accept_waveform", unsafe extern "C" fn(Handle,*const u8,i32)->i32);
        let partial = function!("recognizer_partial_result", ReadResult);
        let result = function!("recognizer_result", ReadResult);
        let finish = function!("recognizer_final_result", ReadResult);
        let model = make_model(path.as_ptr());
        if model.is_null() { return Err(fail("Не удалось открыть русскую модель Vosk")); }
        let _model = Resource(model, free_model);
        let rec = make_rec(model, 16000.0);
        if rec.is_null() { return Err(fail("Не удалось запустить Vosk")); }
        let _rec = Resource(rec, free_rec);
        let publish = |reader: ReadResult, complete| -> Result<()> {
            let ptr = reader(rec);
            if ptr.is_null() { return Err(fail("Нет ответа от Vosk")); }
            let value = serde_json::from_slice(CStr::from_ptr(ptr).to_bytes())
                .map_err(|_| fail("Ошибка результата Vosk"))?;
            state.lock().unwrap().update(&value, complete);
            Ok(())
        };
        state.lock().unwrap().ready = true;
        for chunk in rx {
            match accept(rec, chunk.as_ptr(), chunk.len() as i32) {
                0 => publish(partial, false)?,
                1 => publish(result, true)?,
                _ => return Err(fail("Ошибка распознавания речи")),
            }
        }
        publish(finish, true)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn partial_replaces_only_unconfirmed_words() {
        let mut s = State::default();
        s.update(&json!({"text":"добрый день"}), true);
        s.update(&json!({"partial":"как"}), false);
        s.update(&json!({"partial":"как дела"}), false);
        assert_eq!(s.snapshot()["text"], "добрый день как дела");
        s.update(&json!({"text":"как дела"}), true);
        assert_eq!(s.snapshot()["text"], "добрый день как дела");
    }
}
