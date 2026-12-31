use std::ffi::{CStr, c_char};

unsafe extern "C" {
    fn gordan_vec_sort(data: *mut i64, len: usize) -> *const c_char;
    fn gordan_vec_binary_search(
        data: *const i64,
        len: usize,
        key: i64,
        out: *mut i64,
    ) -> *const c_char;
}

fn main() -> Result<(), String> {
    let mut values = [5_i64, -8, 12, 5, 1];
    let mut first = 0;
    // The slice remains live across each call. The second call only reads
    // the sorted array and writes a separate result. Errors are borrowed.
    unsafe {
        let mut error = gordan_vec_sort(values.as_mut_ptr(), values.len());
        if error.is_null() {
            error = gordan_vec_binary_search(values.as_ptr(), values.len(), 5, &mut first);
        }
        if !error.is_null() {
            return Err(CStr::from_ptr(error).to_string_lossy().into_owned());
        }
    }
    for (index, x) in values.iter().enumerate() {
        if index > 0 {
            print!(" ");
        }
        print!("{x}");
    }
    println!("\n{first}");
    Ok(())
}
