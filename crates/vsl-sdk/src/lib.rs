//! Panic-free C ABI exports for VSL SDK.

use std::ffi::{CStr, CString};
use std::os::raw::c_char;
use std::panic::catch_unwind;
use vsl_types::Rational;
use vsl_vir::{compile_summary, to_vir_json};

pub const VSL_OK: i32 = 0;
pub const VSL_ERR_UTF8: i32 = 1;
pub const VSL_ERR_NULL_PTR: i32 = 2;
pub const VSL_ERR_COMPILE: i32 = 3;
pub const VSL_ERR_INTERNAL: i32 = 4;

#[repr(C)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct VslRational {
    pub num: i64,
    pub den: i64,
}

#[no_mangle]
pub extern "C" fn vsl_frame_time(frame_index: u64, fps: VslRational) -> VslRational {
    catch_unwind(|| {
        match Rational::checked_new(fps.num, fps.den).and_then(|r| Rational::checked_frame_time(frame_index, r)) {
            Some(r) => VslRational { num: r.num, den: r.den },
            None => VslRational { num: 0, den: 1 },
        }
    })
    .unwrap_or(VslRational { num: 0, den: 1 })
}

/// Compile a NUL-terminated UTF-8 VSL source string to a heap-allocated JSON VIR string.
///
/// # Safety
/// - `utf8_source` must be either null or a valid pointer to a NUL-terminated C string.
/// - `out_status` must be either null or a valid, aligned, writable pointer to an `i32`.
/// - Any non-null returned pointer must be freed once via [`vsl_free_string`].
#[no_mangle]
pub unsafe extern "C" fn vsl_compile_to_vir_json(utf8_source: *const c_char, out_status: *mut i32) -> *mut c_char {
    if utf8_source.is_null() {
        if !out_status.is_null() {
            *out_status = VSL_ERR_NULL_PTR;
        }
        return std::ptr::null_mut();
    }
    let src = match CStr::from_ptr(utf8_source).to_str() {
        Ok(s) => s,
        Err(_) => {
            if !out_status.is_null() {
                *out_status = VSL_ERR_UTF8;
            }
            return std::ptr::null_mut();
        }
    };
    match catch_unwind(|| compile_summary(src)) {
        Ok(Ok(sum)) => match CString::new(to_vir_json(&sum)) {
            Ok(cstr) => {
                if !out_status.is_null() {
                    *out_status = VSL_OK;
                }
                cstr.into_raw()
            }
            Err(_) => {
                if !out_status.is_null() {
                    *out_status = VSL_ERR_INTERNAL;
                }
                std::ptr::null_mut()
            }
        },
        Ok(Err(_)) => {
            if !out_status.is_null() {
                *out_status = VSL_ERR_COMPILE;
            }
            std::ptr::null_mut()
        }
        Err(_) => {
            if !out_status.is_null() {
                *out_status = VSL_ERR_INTERNAL;
            }
            std::ptr::null_mut()
        }
    }
}

/// Free a C string previously returned by [`vsl_compile_to_vir_json`].
///
/// # Safety
/// - `ptr` must be either null or a pointer returned by [`vsl_compile_to_vir_json`] that has not yet been freed.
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

        // Zero or negative fps must return {0, 1} safely instead of panicking across FFI
        let bad_t = vsl_frame_time(10, VslRational { num: 0, den: 0 });
        assert_eq!(bad_t, VslRational { num: 0, den: 1 });

        let src = CString::new("@version 0.3; video sdk_demo { fps: 24; duration: 2s; scene s1 { start: 0s; duration: 2s; } }").unwrap();
        let mut status: i32 = -1;
        unsafe {
            let out = vsl_compile_to_vir_json(src.as_ptr(), &mut status);
            assert_eq!(status, VSL_OK);
            assert!(!out.is_null());
            let json = CStr::from_ptr(out).to_str().unwrap().to_string();
            vsl_free_string(out);
            assert!(json.contains("\"id\":\"sdk_demo\""));
            assert!(json.contains("\"frameCount\":48"));

            let null_out = vsl_compile_to_vir_json(std::ptr::null(), &mut status);
            assert_eq!(status, VSL_ERR_NULL_PTR);
            assert!(null_out.is_null());
        }
    }
}
