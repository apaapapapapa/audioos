//! Experimental read hints only. Never form a pointer beyond this recording.
pub const SUPPORTED: bool = cfg!(any(target_arch = "x86_64", target_arch = "aarch64"));

#[inline]
pub fn next(data: &[u8], end: usize, block: usize) {
    for chunk in data[end..].chunks(64).take(block.div_ceil(64)) {
        // SAFETY: each nonempty chunk borrows a live, immutable PCM allocation.
        // Only issue a load hint. No sample, memory order or cursor is changed.
        #[cfg(target_arch = "x86_64")]
        unsafe {
            use std::arch::x86_64::{_MM_HINT_T0, _mm_prefetch};
            _mm_prefetch::<_MM_HINT_T0>(chunk.as_ptr().cast());
        }
        #[cfg(target_arch = "aarch64")]
        unsafe {
            std::arch::asm!(
                "prfm pldl1keep, [{addr}]",
                addr = in(reg) chunk.as_ptr(),
                options(nostack, readonly, preserves_flags)
            );
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tail_and_exact_end_are_safe() {
        let data = [42; 105];
        for end in [0, 1, 40, 104, 105] {
            next(&data, end, 64);
            next(&data, end, 8192);
        }
        assert_eq!(data, [42; 105]);
    }
}
