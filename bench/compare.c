// Separate translation unit. Every entry has Sweat's four-argument ABI.
#include <stdint.h>
#if defined(__aarch64__)
#include <arm_neon.h>
#elif defined(__x86_64__)
#include <immintrin.h>
#endif

typedef uint64_t U;

U c_mix(U a, U b, const uint8_t *p, U n) { return a * b + b; }

U c_packet(U a, U b, const uint8_t *p, U n) {
    uint32_t word;
    __builtin_memcpy(&word, p, 4);
    return ((word >> 5) & 4095) * b + a;
}

static inline U remaining(const uint8_t *p, U n) {
    U total = 0;
    for (U i = 0; i < n; i++)
        total += p[i];
    return total;
}

U c_sum(U a, U b, const uint8_t *p, U n) { return remaining(p, n); }

#if defined(__aarch64__)
// Four independent NEON pairwise sums. Widen every 128 iterations so even
// all 255s fit the u16 lanes (128 * 2 * 255 = 65280).
U c_simd(U a, U b, const uint8_t *p, U n) {
    U total = 0;
    while (n >= 64) {
        uint16x8_t s0 = vdupq_n_u16(0), s1 = s0, s2 = s0, s3 = s0;
        U blocks = n / 64 < 128 ? n / 64 : 128;
        n -= blocks * 64;
        do {
            s0 = vpadalq_u8(s0, vld1q_u8(p));
            s1 = vpadalq_u8(s1, vld1q_u8(p + 16));
            s2 = vpadalq_u8(s2, vld1q_u8(p + 32));
            s3 = vpadalq_u8(s3, vld1q_u8(p + 48));
            p += 64;
        } while (--blocks);
        uint32x4_t lo = vpadalq_u16(vpaddlq_u16(s0), s1);
        uint32x4_t hi = vpadalq_u16(vpaddlq_u16(s2), s3);
        total += vaddlvq_u32(vaddq_u32(lo, hi));
    }
    return total + remaining(p, n);
}

#ifdef BENCH_DOT
// The full Sweat input window is at most 8 MiB. Its worst possible byte
// sum is 2,139,095,040, so even the combined 32-bit lanes cannot wrap.
U c_dot(U a, U b, const uint8_t *p, U n) {
    uint8x16_t ones = vdupq_n_u8(1);
    uint32x4_t s0 = vdupq_n_u32(0), s1 = s0, s2 = s0, s3 = s0;
    for (; n >= 64; n -= 64, p += 64) {
        s0 = vdotq_u32(s0, vld1q_u8(p), ones);
        s1 = vdotq_u32(s1, vld1q_u8(p + 16), ones);
        s2 = vdotq_u32(s2, vld1q_u8(p + 32), ones);
        s3 = vdotq_u32(s3, vld1q_u8(p + 48), ones);
    }
    U total = vaddlvq_u32(vaddq_u32(vaddq_u32(s0, s1), vaddq_u32(s2, s3)));
    return total + remaining(p, n);
}
#endif

#elif defined(__x86_64__)
// Sum unsigned absolute byte differences against zero into 64-bit lanes.
#ifdef BENCH_AVX2
typedef __m256i Vec;
#define LOAD _mm256_loadu_si256
#define SAD _mm256_sad_epu8
#define ADD _mm256_add_epi64
#define ZERO _mm256_setzero_si256
#else
typedef __m128i Vec;
#define LOAD _mm_loadu_si128
#define SAD _mm_sad_epu8
#define ADD _mm_add_epi64
#define ZERO _mm_setzero_si128
#endif

U c_simd(U a, U b, const uint8_t *p, U n) {
    Vec zero = ZERO(), s0 = zero, s1 = zero, s2 = zero, s3 = zero;
    const U width = sizeof(Vec);
    for (; n >= 4 * width; n -= 4 * width, p += 4 * width) {
        s0 = ADD(s0, SAD(LOAD((const Vec *)p), zero));
        s1 = ADD(s1, SAD(LOAD((const Vec *)(p + width)), zero));
        s2 = ADD(s2, SAD(LOAD((const Vec *)(p + 2 * width)), zero));
        s3 = ADD(s3, SAD(LOAD((const Vec *)(p + 3 * width)), zero));
    }
    Vec lanes = ADD(ADD(s0, s1), ADD(s2, s3));
#ifdef BENCH_AVX2
    __m128i halves = _mm_add_epi64(_mm256_castsi256_si128(lanes), _mm256_extracti128_si256(lanes, 1));
#else
    __m128i halves = lanes;
#endif
    U total = _mm_cvtsi128_si64(_mm_add_epi64(halves, _mm_srli_si128(halves, 8)));
    return total + remaining(p, n);
}
#endif
