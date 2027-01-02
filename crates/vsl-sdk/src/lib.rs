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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn c_abi_frame_time_and_compile_roundtrip() {
        let t = vsl_frame_time(30, VslRational { num: 30000, den: 1001 });
        assert_eq!(t.num, 1001);
        assert_eq!(t.den, 1000);

        let src = CString::new("@version 0.3; video sdk_demo { fps: 24; duration: 2s; scene s1 { start: 0s; duration: 2s; } }").unwrap();
        let mut status: i32 = -1;
        unsafe {
            let out = vsl_compile_to_vir_json(src.as_ptr(), &mut status);
            assert_eq!(status, 0);
            assert!(!out.is_null());
            let json = CStr::from_ptr(out).to_str().unwrap().to_string();
            vsl_free_string(out);
            assert!(json.contains("\"id\":\"sdk_demo\""));
            assert!(json.contains("\"frameCount\":48"));

            let null_out = vsl_compile_to_vir_json(std::ptr::null(), &mut status);
            assert_eq!(status, 2);
            assert!(null_out.is_null());
        }
    }
}
