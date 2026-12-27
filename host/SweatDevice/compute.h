#ifndef SWEAT_DEVICE_COMPUTE_H
#define SWEAT_DEVICE_COMPUTE_H

// Offline SWT5 word operations. The only memory visible to a program is the
// caller's byte window. The packed instruction table is read-only data.
#include <stdint.h>
#include <string.h>

namespace sweat {
namespace compute_detail {

// Stable opcode numbers from sweatkit/modules.py. Missing numbers include
// declarations, native fragments and operations that require 64-bit words.
enum Op : uint8_t {
  Lit = 13, Mov, Add, Sub, Mul, And, Or, Xor, AddI, SubI, Shl, Shr, Sar,
  Not, Neg, Rev16, Rev32,
  Zero8 = 31, Zero16, Sign8, Sign16, Sign32, Read, Write, At8, Put8,
  Jump, Jz, Jnz, Je, Jne, Jlt, Jge, Jslt, Jsge, Call, Ret, Nop, Fence,
  Udiv = 54, Umod, Madd, Ror, Extract, Sum8, Fadd, Fsub, Fmul, Fdiv,
  At16, At32, Put16 = 67, Put32
};

inline uint32_t load(const uint8_t *p, uint32_t n) {
  uint32_t v = 0;
  for (uint32_t i = 0; i < n; ++i)
    v |= uint32_t(p[i]) << (8 * i);
  return v;
}

inline void store(uint8_t *p, uint32_t n, uint32_t v) {
  for (uint32_t i = 0; i < n; ++i)
    p[i] = uint8_t(v >> (8 * i));
}

// The low two bits give the count of explicit input registers.
enum Shape : uint8_t { Destination = 4, Immediate = 8, Width = 16, Invalid = 255 };

inline uint8_t shape(uint8_t op) {
  switch (op) {
    case Lit: return Destination | Immediate;
    case Mov: case Not: case Neg: case Rev16: case Rev32:
    case Zero8: case Zero16: case Sign8: case Sign16: case Sign32:
    case At8: case At16: case At32:
      return Destination | 1;
    case Add: case Sub: case Mul: case And: case Or: case Xor: case Udiv: case Umod:
    case Fadd: case Fsub: case Fmul: case Fdiv:
      return Destination | 2;
    case Madd: return Destination | 3;
    case AddI: case SubI: case Shl: case Shr: case Sar: case Ror:
      return Destination | Immediate | 1;
    case Extract: return Destination | Immediate | Width | 1;
    case Read: return Destination | Immediate | Width;
    case Write: return Immediate | Width | 1;
    case Put8: case Put16: case Put32: return 2;
    case Jump: case Call: return Immediate;
    case Jz: case Jnz: return Immediate | 1;
    case Je: case Jne: case Jlt: case Jge: case Jslt: case Jsge: return Immediate | 2;
    case Ret: return 1;
    case Nop: case Fence: return 0;
    case Sum8: return Destination;
    default: return Invalid;
  }
}

struct Frame {
  uint16_t pc, first, end;
};

inline Frame entryFrame(const uint8_t *code, uint32_t pc) {
  Frame f = {uint16_t(pc), uint16_t(pc), uint16_t(load(code + 16 * pc + 12, 4))};
  return f;
}

inline uint32_t floating(uint8_t op, uint32_t x, uint32_t y) {
  static_assert(sizeof(float) == 4, "Sweat device arithmetic requires binary32");
  if (op == Fdiv && (y & 0x7fffffffu) == 0) {
    const uint32_t magnitude = x & 0x7fffffffu;
    if (!magnitude || magnitude > 0x7f800000u)
      return 0x7fc00000u;
    return 0x7f800000u | ((x ^ y) & 0x80000000u);
  }
  float a, b;
  memcpy(&a, &x, 4);
  memcpy(&b, &y, 4);
  const float v = op == Fadd ? a + b : op == Fsub ? a - b : op == Fmul ? a * b : a / b;
  uint32_t result;
  memcpy(&result, &v, 4);
  return result;
}

}  // namespace compute_detail

// Entry is an instruction index. This checks only the designated entry.
inline bool computeEntry(const uint8_t *code, uint32_t codeBytes, uint32_t entry) {
  using compute_detail::load;
  if (!code || codeBytes > 65536 || codeBytes % 16 || entry >= codeBytes / 16)
    return false;
  const uint8_t *p = code + entry * 16;
  const uint32_t end = load(p + 12, 4);
  return load(p + 6, 2) == entry && entry < end && end <= codeBytes / 16;
}

namespace compute_detail {

inline bool validStep(const uint8_t *code, uint32_t codeBytes, const Frame &f,
                      uint32_t span, const uint8_t *p, uint8_t format, uint32_t imm) {
  const uint8_t op = p[0], width = p[5];
  if (format == Invalid || load(p + 6, 2) != f.first || load(p + 12, 4) != f.end ||
      p[1] >= 6 || (!(format & Destination) && p[1]) ||
      (!(format & Width) && width) || (!(format & Immediate) && imm))
    return false;
  for (unsigned i = 0; i < 3; ++i)
    if (p[2 + i] > 6 || (i >= (format & 3u) && p[2 + i]))
      return false;
  if (f.pc + 1 == f.end && op != Jump && op != Ret)
    return false;
  if (op >= Jump && op <= Jsge)
    return f.first <= imm && imm < f.end;
  if (op == Call)
    return imm >= f.end && computeEntry(code, codeBytes, imm);
  if (op == Read || op == Write)
    return (width == 1 || width == 2 || width == 4) && imm % width == 0 &&
           width <= span && imm <= span - width;
  if (op == Extract)
    return imm < 32 && width > 0 && width <= 32 - imm;
  if (op == Shl || op == Shr || op == Sar || op == Ror)
    return imm < 32;
  if (op == AddI || op == SubI)
    return imm < 4096;
  return true;
}

}  // namespace compute_detail

// Linear structural preflight. Run once before starting a device stream.
// The encoder also checks definite assignment. Execution rechecks live reads.
inline bool validateCompute(const uint8_t *code, uint32_t codeBytes, uint32_t span) {
  using namespace compute_detail;
  if (span > 32768 || codeBytes > 65536 || codeBytes % 16 || (codeBytes && !code))
    return false;
  uint32_t pc = 0;
  while (pc < codeBytes / 16) {
    if (!computeEntry(code, codeBytes, pc))
      return false;
    Frame f = entryFrame(code, pc);
    for (; f.pc < f.end; ++f.pc) {
      const uint8_t *p = code + 16 * f.pc;
      if (!validStep(code, codeBytes, f, span, p, shape(p[0]), load(p + 8, 4)))
        return false;
    }
    pc = f.end;
  }
  return true;
}

// One bounded call. The caller shares remaining across the entire stream.
// A failed computation may have written earlier bytes in the scratch window.
inline bool compute(const uint8_t *code, uint32_t codeBytes, uint32_t entry,
                    uint32_t a, uint32_t b, uint8_t *memory, uint32_t span,
                    uint32_t &remaining, uint32_t &result) {
  using namespace compute_detail;
  if (!computeEntry(code, codeBytes, entry) || span > 32768 || (span && !memory) ||
      remaining > 200000)
    return false;
  Frame f = entryFrame(code, entry);
  Frame stack[63];  // 64 levels including the initial frame.
  unsigned depth = 0;
  uint32_t regs[7] = {a, b, 0, 0, 0, 0, span};
  unsigned live = 0x43;  // r0, r1, n
  while (remaining) {
    if (f.pc < f.first || f.pc >= f.end)
      return false;
    const uint8_t *p = code + 16 * f.pc;
    const uint8_t op = p[0], format = shape(op), width = p[5];
    const uint32_t imm = load(p + 8, 4);
    if (!validStep(code, codeBytes, f, span, p, format, imm))
      return false;
    for (unsigned i = 0; i < (format & 3u); ++i)
      if (!(live & (1u << p[i + 2])))
        return false;
    ++f.pc;
    --remaining;
    const uint32_t x = regs[p[2]], y = regs[p[3]], z = regs[p[4]];
    uint32_t v = 0;
    bool take = false;
    switch (op) {
      case Lit: v = imm; break;
      case Mov: case Sign32: v = x; break;
      case Add: v = x + y; break;
      case Sub: v = x - y; break;
      case Mul: v = x * y; break;
      case And: v = x & y; break;
      case Or: v = x | y; break;
      case Xor: v = x ^ y; break;
      case AddI: v = x + imm; break;
      case SubI: v = x - imm; break;
      case Shl: v = x << imm; break;
      case Shr: v = x >> imm; break;
      case Sar: v = x & 0x80000000u ? ~(~x >> imm) : x >> imm; break;
      case Not: v = ~x; break;
      case Neg: v = 0u - x; break;
      case Rev16: v = ((x & 255u) << 8) | ((x >> 8) & 255u); break;
      case Rev32:
        v = (x << 24) | ((x & 0xff00u) << 8) | ((x >> 8) & 0xff00u) | (x >> 24);
        break;
      case Zero8: v = x & 255u; break;
      case Zero16: v = x & 65535u; break;
      case Sign8: v = ((x & 255u) ^ 128u) - 128u; break;
      case Sign16: v = ((x & 65535u) ^ 32768u) - 32768u; break;
      case Read: v = load(memory + imm, width); break;
      case Write: store(memory + imm, width, x); break;
      case At8: case At16: case At32: {
        const uint32_t size = op == At8 ? 1 : op == At16 ? 2 : 4;
        if (x < span / size)
          v = load(memory + x * size, size);
        break;
      }
      case Put8: case Put16: case Put32: {
        const uint32_t size = op == Put8 ? 1 : op == Put16 ? 2 : 4;
        if (x < span / size)
          store(memory + x * size, size, y);
        break;
      }
      case Jump: take = true; break;
      case Jz: take = !x; break;
      case Jnz: take = x != 0; break;
      case Je: take = x == y; break;
      case Jne: take = x != y; break;
      case Jlt: take = x < y; break;
      case Jge: take = x >= y; break;
      case Jslt: take = (x ^ 0x80000000u) < (y ^ 0x80000000u); break;
      case Jsge: take = (x ^ 0x80000000u) >= (y ^ 0x80000000u); break;
      case Call:
        if ((live & 3u) != 3u || depth == 63)
          return false;
        stack[depth++] = f;
        f = entryFrame(code, imm);
        live = 0x43;
        continue;
      case Ret:
        if (!depth) {
          result = x;
          return true;
        }
        f = stack[--depth];
        regs[0] = x;
        live = 0x41;  // r1..r5 are invalid after return.
        continue;
      case Nop: case Fence: break;  // Single-threaded scratch memory only.
      case Udiv: v = y ? x / y : 0; break;
      case Umod: v = y ? x % y : x; break;
      case Madd: v = x * y + z; break;
      case Ror: v = (x >> imm) | (x << ((32u - imm) & 31u)); break;
      case Extract: v = (x >> imm) & (0xffffffffu >> (32u - width)); break;
      case Sum8: {
        const uint32_t cost = (span + 31) / 32;
        if (remaining < cost) {
          remaining = 0;
          return false;
        }
        remaining -= cost;
        for (uint32_t i = 0; i < span; ++i)
          v += memory[i];
        break;
      }
      case Fadd: case Fsub: case Fmul: case Fdiv: v = floating(op, x, y); break;
      default: return false;
    }
    if (take)
      f.pc = uint16_t(imm);
    if (format & Destination) {
      regs[p[1]] = v;
      live |= 1u << p[1];
    }
  }
  return false;
}

}  // namespace sweat
#endif
