#![no_std]

#[cfg(target_arch = "aarch64")]
use core::arch::aarch64::*;

#[no_mangle]
pub extern "C" fn rust_mix(a: u64, b: u64, _p: *const u8, _n: u64) -> u64 {
    a.wrapping_mul(b).wrapping_add(b)
}

#[no_mangle]
pub unsafe extern "C" fn rust_packet(a: u64, b: u64, p: *const u8, _n: u64) -> u64 {
    let v = u32::from_le(p.cast::<u32>().read_unaligned());
    u64::from((v >> 5) & 4095).wrapping_mul(b).wrapping_add(a)
}

#[inline(always)]
unsafe fn remaining(p: *const u8, n: u64) -> u64 {
    core::slice::from_raw_parts(p, n as usize)
        .iter()
        .map(|&v| u64::from(v))
        .sum()
}

#[no_mangle]
pub unsafe extern "C" fn rust_sum(_a: u64, _b: u64, p: *const u8, n: u64) -> u64 {
    remaining(p, n)
}

#[cfg(target_arch = "aarch64")]
#[no_mangle]
pub unsafe extern "C" fn rust_simd(_a: u64, _b: u64, mut p: *const u8, mut n: u64) -> u64 {
    let mut total = 0;
    while n >= 64 {
        // At most 128 pairs of bytes per u16 lane before widening.
        let mut s = [vdupq_n_u16(0); 4];
        let count = (n / 64).min(128);
        n -= count * 64;
        for _ in 0..count {
            for (i, acc) in s.iter_mut().enumerate() {
                *acc = vpadalq_u8(*acc, vld1q_u8(p.add(i * 16)));
            }
            p = p.add(64);
        }
        let lo = vpadalq_u16(vpaddlq_u16(s[0]), s[1]);
        let hi = vpadalq_u16(vpaddlq_u16(s[2]), s[3]);
        total += vaddlvq_u32(vaddq_u32(lo, hi));
    }
    total + remaining(p, n)
}

#[cfg(bench_dot)]
#[inline(always)]
unsafe fn dot(mut acc: uint32x4_t, bytes: uint8x16_t, ones: uint8x16_t) -> uint32x4_t {
    // Older stable toolchains lack the vdotq_u32 intrinsic. Keep this explicit
    // assembly variant separately labelled from both pure Rust comparisons.
    core::arch::asm!(
        "udot {acc:v}.4s, {bytes:v}.16b, {ones:v}.16b",
        acc = inout(vreg) acc, bytes = in(vreg) bytes, ones = in(vreg) ones,
        options(pure, nomem, nostack, preserves_flags)
    );
    acc
}

#[cfg(bench_dot)]
#[no_mangle]
pub unsafe extern "C" fn rust_dot(_a: u64, _b: u64, mut p: *const u8, mut n: u64) -> u64 {
    let ones = vdupq_n_u8(1);
    let mut s = [vdupq_n_u32(0); 4];
    while n >= 64 {
        for (i, acc) in s.iter_mut().enumerate() {
            *acc = dot(*acc, vld1q_u8(p.add(i * 16)), ones);
        }
        p = p.add(64);
        n -= 64;
    }
    let lanes = vaddq_u32(vaddq_u32(s[0], s[1]), vaddq_u32(s[2], s[3]));
    vaddlvq_u32(lanes) + remaining(p, n)
}

#[cfg(target_arch = "x86_64")]
#[no_mangle]
pub unsafe extern "C" fn rust_simd(_a: u64, _b: u64, mut p: *const u8, mut n: u64) -> u64 {
    use core::arch::x86_64::*;
    #[cfg(not(bench_avx2))]
    use core::arch::x86_64::{
        __m128i as V, _mm_add_epi64 as add, _mm_loadu_si128 as load, _mm_sad_epu8 as sad,
        _mm_setzero_si128 as zero,
    };
    #[cfg(bench_avx2)]
    use core::arch::x86_64::{
        __m256i as V, _mm256_add_epi64 as add, _mm256_loadu_si256 as load, _mm256_sad_epu8 as sad,
        _mm256_setzero_si256 as zero,
    };

    let width = core::mem::size_of::<V>();
    let mut s = [zero(); 4];
    while n >= (4 * width) as u64 {
        for (i, acc) in s.iter_mut().enumerate() {
            *acc = add(*acc, sad(load(p.add(i * width).cast()), zero()));
        }
        p = p.add(4 * width);
        n -= (4 * width) as u64;
    }
    let lanes = add(add(s[0], s[1]), add(s[2], s[3]));
    #[cfg(bench_avx2)]
    let lanes = _mm_add_epi64(
        _mm256_castsi256_si128(lanes),
        _mm256_extracti128_si256::<1>(lanes),
    );
    let total = _mm_cvtsi128_si64(_mm_add_epi64(lanes, _mm_srli_si128::<8>(lanes))) as u64;
    total + remaining(p, n)
}
