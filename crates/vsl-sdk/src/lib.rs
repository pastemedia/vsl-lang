//! C ABI exports for VSL SDK.

use std::ffi::{CStr, CString};
use std::os::raw::c_char;
use vsl_types::Rational;
use vsl_vir::{compile_summary, to_vir_json};

#[repr(C)]
pub struct VslRational {
    pub num: i64,
    pub den: i64,
}

#[no_mangle]
pub extern "C" fn vsl_frame_time(frame_index: u64, fps: VslRational) -> VslRational {
    let r = Rational::frame_time(frame_index, Rational::new(fps.num, fps.den));
    VslRational { num: r.num, den: r.den }
}

#[no_mangle]
pub unsafe extern "C" fn vsl_compile_to_vir_json(utf8_source: *const c_char, out_status: *mut i32) -> *mut c_char {
    if utf8_source.is_null() {
        if !out_status.is_null() { *out_status = 2; }
        return std::ptr::null_mut();
    }
    let src = match CStr::from_ptr(utf8_source).to_str() {
        Ok(s) => s,
        Err(_) => {
            if !out_status.is_null() { *out_status = 1; }
            return std::ptr::null_mut();
        }
    };
    match compile_summary(src) {
        Ok(sum) => match CString::new(to_vir_json(&sum)) {
            Ok(cstr) => {
                if !out_status.is_null() { *out_status = 0; }
                cstr.into_raw()
            }
            Err(_) => {
                if !out_status.is_null() { *out_status = 4; }
                std::ptr::null_mut()
            }
        },
        Err(_) => {
            if !out_status.is_null() { *out_status = 3; }
            std::ptr::null_mut()
        }
    }
}

#[no_mangle]
pub unsafe extern "C" fn vsl_free_string(ptr: *mut c_char) {
    if !ptr.is_null() {
        drop(CString::from_raw(ptr));
    }
}
