// One driver, one C ABI and one indirect call loop for every implementation.
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "bench_expected.h"

typedef uint64_t U;
typedef U Op(U, U, const uint8_t *, U);
enum { MIX, PACKET, SUM, FUNCTIONS };
#define DECLARE(prefix) extern Op prefix##_mix, prefix##_packet, prefix##_sum
DECLARE(swt);
DECLARE(hand);
DECLARE(c);
DECLARE(rust);
extern Op c_simd, rust_simd;
#ifdef BENCH_DOT
extern Op c_dot, rust_dot;
#endif
extern const uint32_t hand_lengths[FUNCTIONS];

static const char *names[] = {"mix", "packet", "sum"};
static const struct {
    const char *name;
    Op *fn[FUNCTIONS];
} implementations[] = {
    {"sweat", {swt_mix, swt_packet, swt_sum}},
    {"asm", {hand_mix, hand_packet, hand_sum}},
    {"clang", {c_mix, c_packet, c_sum}},
    {"rust", {rust_mix, rust_packet, rust_sum}},
    {"clang_simd", {NULL, NULL, c_simd}},
    {"rust_simd", {NULL, NULL, rust_simd}},
#ifdef BENCH_DOT
    {"clang_dot", {NULL, NULL, c_dot}},
    {"rust_dot_asm", {NULL, NULL, rust_dot}},
#endif
};
#define COUNT(a) (sizeof(a) / sizeof((a)[0]))
static uint8_t data[1 << 20] __attribute__((aligned(128)));
static volatile U sink;
static uint32_t seed = 317;

static uint32_t next(void) {
    seed = seed * 1664525u + 1013904223u;
    return seed;
}

static U random_word(void) {
    U hi = next();
    return (hi << 32) | next();
}

static U now(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC_RAW, &t)) {
        perror("clock_gettime");
        exit(2);
    }
    return (U)t.tv_sec * 1000000000 + t.tv_nsec;
}

static void verify_bytes(void) {
    const uint8_t *expected[] = {expected_mix, expected_packet, expected_sum};
    const size_t lengths[] = {sizeof expected_mix, sizeof expected_packet, sizeof expected_sum};
    for (int id = 0; id < FUNCTIONS; id++) {
        const void *actual = (const void *)implementations[0].fn[id];
        const void *reference = (const void *)implementations[1].fn[id];
        if (memcmp(actual, expected[id], lengths[id])) {
            fprintf(stderr, "Linked %s differs from the original SWT image\n", names[id]);
            exit(3);
        }
        // Never compare bytes of a neighboring function or alignment padding.
        int same = lengths[id] == hand_lengths[id] && !memcmp(actual, reference, lengths[id]);
        printf("identity %s %zu %" PRIu32 " %d\n", names[id], lengths[id], hand_lengths[id], same);
    }
}

static U reference_packet(U a, U b, const uint8_t *p) {
    return a + b * ((p[0] >> 5) | (p[1] << 3) | ((p[2] & 1) << 11));
}

static U reference_sum(const uint8_t *p, U n) {
    // Independent scalar oracle for checking both vector and compiler loops.
    const volatile uint8_t *v = p;
    U sum = 0;
    for (U i = 0; i < n; i++)
        sum += v[i];
    return sum;
}

static U checks[FUNCTIONS];

static void verify_case(int id, U a, U b, const uint8_t *p, U n, U expected) {
    for (size_t j = 0; j < COUNT(implementations); j++) {
        Op *fn = implementations[j].fn[id];
        if (fn == NULL)
            continue;
        U actual = fn(a, b, p, n);
        if (actual != expected) {
            fprintf(stderr, "%s %s offset %td n=%" PRIu64 " got=%" PRIu64 " want=%" PRIu64 "\n",
                    names[id], implementations[j].name, p - data, n, actual, expected);
            exit(4);
        }
    }
    checks[id]++;
}

static void verify_all(void) {
    const U edges[] = {0, 1, 15, 16, 31, 32, 63, 64, 127, 128, 1024,
                       8191, 8192, 8193, 65535, 65536, 65537, sizeof data};
    for (size_t i = 0; i < COUNT(edges); i++)
        verify_case(SUM, 1, 23, data, edges[i], 0);
    memset(data, 255, sizeof data);
    for (size_t i = 0; i < COUNT(edges); i++)
        verify_case(SUM, 1, 23, data, edges[i], 255 * edges[i]);
    for (size_t i = 0; i < sizeof data; i++)
        data[i] = next() >> 24;

    // Every possible misalignment for AVX2. Cover several full blocks and all
    // tail lengths of both 64- and 128-byte loops, including zero.
    for (size_t offset = 0; offset < 32; offset++) {
        U total = 0;
        for (size_t n = 0; n < 512; n++) {
            verify_case(SUM, 1, 23, data + offset, n, total);
            total += data[offset + n];
        }
    }
    for (size_t i = 0; i < COUNT(edges); i++)
        verify_case(SUM, 1, 23, data, edges[i], reference_sum(data, edges[i]));
    for (size_t i = 0; i < 128; i++) {
        const U n = 8192 + i;
        verify_case(SUM, 1, 23, data + 1, n, reference_sum(data + 1, n));
    }
    for (size_t i = 0; i < 1000; i++) {
        U a = random_word();
        U b = random_word();
        const uint8_t *p = data + i;
        verify_case(MIX, a, b, p, 4, a * b + b);
        verify_case(PACKET, a, b, p, 4, reference_packet(a, b, p));
    }
    for (int i = 0; i < FUNCTIONS; i++)
        printf("checked %s %" PRIu64 "\n", names[i], checks[i]);
}

static U sample(Op *op, U n, U count) {
    U x = 1;
    U start = now();
    for (U i = 0; i < count; i++)
        x = op(x, 23, data, n);
    U end = now();
    sink = x;
    return end - start;
}

static void measure(int id, U n, U count, int trials) {
    U expected = 1;
    if (id == SUM) {
        expected = reference_sum(data, n);
    } else {
        for (U i = 0; i < count; i++)
            expected = id == MIX ? expected * 23 + 23 : reference_packet(expected, 23, data);
    }

    for (int round = -3; round < trials; round++) {
        size_t order[COUNT(implementations)];
        size_t len = 0;
        for (size_t i = 0; i < COUNT(implementations); i++)
            if (implementations[i].fn[id])
                order[len++] = i;
        for (size_t j = len - 1; j > 0; j--) {
            size_t t = next() % (j + 1);
            size_t tmp = order[t];
            order[t] = order[j];
            order[j] = tmp;
        }
        for (size_t q = 0; q < len; q++) {
            size_t i = order[q];
            U elapsed = sample(implementations[i].fn[id], n, count);
            if (expected != sink || !elapsed) {
                fprintf(stderr, "Invalid trial %s %s round %d\n",
                        names[id], implementations[i].name, round);
                exit(5);
            }
            if (round >= 0)
                printf("%s %" PRIu64 " %s %d %" PRIu64 " %" PRIu64 "\n", names[id], n,
                       implementations[i].name, round, count, elapsed);
        }
    }
}

int main(int argc, char **argv) {
    int trials = argc == 2 ? atoi(argv[1]) : 17;
    if (trials != 0 && (trials < 5 || trials > 101))
        return 2;
    verify_bytes();
    verify_all();
    if (trials) {
        measure(MIX, 4, 4000000, trials);
        measure(PACKET, 4, 4000000, trials);
        measure(SUM, 1024, 131072, trials);
        measure(SUM, sizeof data, 128, trials);
    }
    return 0;
}
