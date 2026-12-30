//! QuietHoursSettings selects the profile. WNF only reports changes.
//! ABI: https://gist.github.com/riverar/085d98ffb1343e92225a10817109b2e3
use crate::fail;
use std::{ffi::c_void, sync::Mutex};
use windows::{
    core::{GUID, HRESULT, IUnknown, IUnknown_Vtbl, Interface, PWSTR, Result},
    Win32::System::Com::{CoCreateInstance, CoTaskMemFree, CLSCTX_LOCAL_SERVER},
};

const CLASS: GUID = GUID::from_u128(0xf53321fa_34f8_4b7f_b9a3_361877cb94cf);
const QUIET: &str = "Microsoft.QuietHoursProfile.AlarmsOnly";

#[repr(transparent)]
#[derive(Clone)]
struct Settings(IUnknown);

#[repr(C)]
struct SettingsTable {
    base: IUnknown_Vtbl,
    get: unsafe extern "system" fn(*mut c_void, *mut PWSTR) -> HRESULT,
    put: unsafe extern "system" fn(*mut c_void, PWSTR) -> HRESULT,
}

unsafe impl Interface for Settings {
    type Vtable = SettingsTable;
    const IID: GUID = GUID::from_u128(0x6bff4732_81ec_4ffb_ae67_b6c1bc29631f);
}

impl Settings {
    fn open() -> Result<Self> {
        unsafe { CoCreateInstance(&CLASS, None, CLSCTX_LOCAL_SERVER) }
    }

    fn selected(&self) -> Result<String> {
        unsafe {
            let mut value = PWSTR::null();
            (self.vtable().get)(self.as_raw(), &mut value).ok()?;
            if value.is_null() { return Err(fail("Windows не вернула профиль уведомлений")); }
            let name = value.to_string();
            CoTaskMemFree(Some(value.0.cast()));
            name.map_err(|_| fail("Профиль Windows не распознан"))
        }
    }

    fn select(&self, name: &str) -> Result<()> {
        let mut wide: Vec<u16> = name.encode_utf16().chain([0]).collect();
        unsafe { (self.vtable().put)(self.as_raw(), PWSTR(wide.as_mut_ptr())).ok() }
    }
}

// Keep only the name across calls, never an apartment-bound COM pointer.
struct ProfileGuard(String);
static SAVED: Mutex<Option<ProfileGuard>> = Mutex::new(None);

impl ProfileGuard {
    fn restore(&self) -> Result<()> {
        let settings = Settings::open()?;
        if settings.selected()? == QUIET {
            settings.select(&self.0)?;
        }
        Ok(())
    }
}

impl Drop for ProfileGuard {
    fn drop(&mut self) {
        if !self.0.is_empty() { let _ = self.restore(); }
    }
}

pub fn enable() -> Result<String> {
    let mut saved = SAVED.lock().unwrap();
    let settings = Settings::open()?;
    let current = settings.selected()?;
    if current.is_empty() { return Err(fail("Пустой профиль Windows")); }
    if current != QUIET {
        settings.select(QUIET)?;
        saved.get_or_insert_with(|| ProfileGuard(current));
    }
    settings.selected()
}

pub fn release() -> Result<()> {
    let mut saved = SAVED.lock().unwrap();
    if let Some(guard) = saved.as_mut() {
        guard.restore()?;
        guard.0.clear();
        *saved = None;
    }
    Ok(())
}

pub fn current() -> Result<String> { Settings::open()?.selected() }
