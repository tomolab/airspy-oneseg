#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 tomolab
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License as published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version. See the LICENSE file for details.
"""ワンセグの試験信号(ISDB-T モード 3、セグメント 0)を計算で作り、ファイルに書く。電波は出さない。

  python3 tools/gen_test_signal.py --gi 1/16 --rate 1/2 --interleave 2 -o test.cf32

gr-isdbt の送信ブロックは使わず、規格(ARIB STD-B31)の処理を numpy で書いている。
周波数インターリーブの並べ替えの表(freq_deint_perm_seg0.npy)は、gr-isdbt から取り出して規格書と照らし合わせたもの。
セグメント 0 の両側には、隣のセグメントの代わりに乱数で変調したキャリアを置く。
"""
import argparse
import os
import sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
NC = 432                                   # 1 セグメントのキャリア数(モード 3)
TMCC_C = [101, 131, 286, 349]
AC_C = [7, 89, 206, 209, 226, 244, 377, 407]
RATES = ["1/2", "2/3", "3/4", "5/6", "7/8"]
PUNCT = [("1", "1"), ("10", "11"), ("101", "110"), ("10101", "11010"), ("1000101", "1111010")]
TSP_QPSK = [48, 64, 72, 80, 84]            # 1 フレームの TSP 数(QPSK。16QAM は 2 倍)
SYNC = [int(c) for c in "0011010111101110"]
FFT = 4096                                 # 全帯域(8192 点)の半分のレートで作る
# TMCC の差集合巡回符号 (273,191) を短縮した (184,102) の生成多項式
TMCC_G = sum(1 << e for e in (82, 77, 76, 71, 67, 66, 56, 52, 48, 40, 36, 34, 24, 22, 18, 10, 4, 0))


def rs_encode(p):
    """(n, 188) → (n, 204)。短縮 RS(204,188)、GF(256) の原始多項式 0x11d、根は α^0〜α^15"""
    exp = np.zeros(512, int)
    x = 1
    for i in range(255):
        exp[i] = x
        x = (x << 1) ^ (0x11d if x & 0x80 else 0)
    exp[255:510] = exp[:255]
    log = np.zeros(256, int)
    log[exp[:255]] = np.arange(255)

    def mul(a, b):
        return np.where((a == 0) | (b == 0), 0, exp[log[a] + log[b]])
    g = np.array([1])
    for i in range(16):
        g = np.append(g, 0) ^ np.append(0, mul(g, exp[i]))
    r = np.zeros((len(p), 16), int)
    for k in range(188):
        fb = p[:, k].astype(int) ^ r[:, 0]
        r = np.concatenate([r[:, 1:], np.zeros((len(p), 1), int)], 1) ^ mul(fb[:, None], g[None, 1:])
    return np.concatenate([p, r.astype(np.uint8)], 1)


def prbs15(n):
    """エネルギー拡散の PRBS(x^15 + x^14 + 1)を n バイト"""
    reg = [1, 0, 0, 1, 0, 1, 0, 1, 0, 0, 0, 0, 0, 0, 0]
    out = np.zeros(n * 8, np.uint8)
    for i in range(n * 8):
        b = reg[13] ^ reg[14]
        out[i] = b
        reg = [b] + reg[:14]
    return np.packbits(out)


def delay(x, d):
    return np.concatenate([np.zeros((d,) + x.shape[1:], x.dtype), x[:len(x) - d]]) if d else x


def make_ts(n, seed):
    """番号と乱数の入った TS パケット n 個(PID 0x100)"""
    p = np.random.default_rng(seed).integers(0, 256, (n, 188), dtype=np.uint8)
    i = np.arange(n)
    p[:, 0], p[:, 1], p[:, 2], p[:, 3] = 0x47, 0x01, 0x00, 0x10 | (i & 15)
    for k in range(4):
        p[:, 4 + k] = (i >> (24 - 8 * k)) & 255
    return p


def channel_code(ts, nf, rate, nb):
    """TS → 判定前のシンボル値(nf×204, 384)の複素数"""
    ntsp = TSP_QPSK[rate] * nb // 2
    pk = rs_encode(ts)
    pk = np.concatenate([pk[:, 1:], pk[:, :1]], 1)             # 同期バイトの次から数える
    pr = prbs15(ntsp * 204).reshape(ntsp, 204)
    pr[:, 203] = 0                                             # 同期バイトは拡散しない(PRBS は進める)
    pk ^= np.tile(pr, (nf, 1))
    s = delay(pk, ntsp - 11).reshape(-1, 12)                   # 送受のインターリーブと合わせて 1 フレーム
    s = np.stack([delay(s[:, b], 17 * b) for b in range(12)], 1).ravel()
    u = np.concatenate([np.zeros(6, np.uint8), np.unpackbits(s)])

    def conv(taps):
        y = np.zeros(len(u) - 6, np.uint8)
        for d in range(7):
            if (taps >> (6 - d)) & 1:
                y ^= u[6 - d:len(u) - d]
        return y
    xy = np.stack([conv(0o171), conv(0o133)], 1)
    px, py = PUNCT[rate]
    keep = np.array([[int(a), int(b)] for a, b in zip(px, py)], bool)
    c = xy.reshape(-1, len(px), 2)[:, keep].ravel()
    b = c.reshape(-1, nb)
    # ビットインターリーブの遅れは送受でちょうど 1 フレームにする。実際の放送(日本、2/3)を調べると、復号後の
    # パケットの区切りは OFDM フレームの先頭と一致していて、2 シンボルの遅れは残っていない
    b = delay(b, 204 * 384 - 120)
    dl = [0, 120] if nb == 2 else [0, 40, 80, 120]
    b = np.stack([delay(b[:, k], dl[k]) for k in range(nb)], 1).astype(float)
    sg = 1 - 2 * b
    if nb == 2:
        z = (sg[:, 0] + 1j * sg[:, 1]) / np.sqrt(2)
    else:
        z = (sg[:, 0] * (3 - 2 * b[:, 2]) + 1j * sg[:, 1] * (3 - 2 * b[:, 3])) / np.sqrt(10)
    return z.reshape(nf * 204, 384)


def tmcc_parity(info):
    """情報 102 ビット → パリティ 82 ビット"""
    r = 0
    for b in list(info) + [0] * 82:
        r = (r << 1) | b
        if r >> 82:
            r ^= TMCC_G
    return [(r >> (81 - i)) & 1 for i in range(82)]


def tmcc_word(frame, mod, rate, il):
    def f(v, n):
        return [(v >> (n - 1 - i)) & 1 for i in range(n)]
    layer = f(mod, 3) + f(rate, 3) + f(il, 3) + f(1, 4)
    layer_b = f(3, 3) + f(2, 3) + f(2, 3) + f(12, 4)
    cur = layer + layer_b + [1] * 13
    info = [0, 0] + [1] * 4 + [0] + [1] + cur + [1] + cur + [1] * 3 + [1] * 12
    info = (info + [1] * 102)[:102]
    w = SYNC if frame % 2 == 0 else [1 - x for x in SYNC]
    return [0] + w + [1, 1, 1] + info + tmcc_parity(info)


def pilots():
    """全帯域のパイロットの PRBS(x^11 + x^9 + 1)。w[k] = w[k-9] ^ w[k-11]、最初の 11 個は 1"""
    w = np.ones(5617, int)
    for k in range(11, 5617):
        w[k] = w[k - 9] ^ w[k - 11]
    return (4 / 3 * (1 - 2 * w))[2592:2592 + NC]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--gi", default="1/8", choices=["1/4", "1/8", "1/16", "1/32"])
    ap.add_argument("--rate", default="2/3", choices=RATES)
    ap.add_argument("--mod", default="QPSK", choices=["QPSK", "16QAM"])
    ap.add_argument("--interleave", type=int, default=4, choices=[0, 1, 2, 4])
    ap.add_argument("--bandwidth", type=int, default=6, choices=[6, 7, 8])
    ap.add_argument("--frames", type=int, default=12, help="OFDM フレームの数")
    ap.add_argument("--cfo", type=float, default=2000.0, help="周波数ずれ [Hz]")
    ap.add_argument("--snr", type=float, default=20.0, help="信号と雑音の比 [dB]")
    ap.add_argument("--echo", type=float, default=0.5, help="遅れて届く波の強さ(振幅比)")
    ap.add_argument("--echo-us", type=float, default=8.0, help="その遅れ [μs]")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--raw", action="store_true", help="Airspy と同じ実数 int16(6 Msps)で書く(--raw-file 用)")
    ap.add_argument("--u8", action="store_true", help="RTL-SDR と同じ複素 uint8 で書く(--u8-file 用)")
    ap.add_argument("--ppm", type=float, default=0.0, help="受信機の水晶のずれ [ppm](557MHz での周波数ずれも加える)")
    ap.add_argument("--ts", help="元の TS も書く")
    ap.add_argument("-o", "--output", required=True)
    a = ap.parse_args()
    rng = np.random.default_rng(a.seed + 1000)
    nb = 2 if a.mod == "QPSK" else 4
    rate, nf = RATES.index(a.rate), a.frames
    ts = make_ts(nf * TSP_QPSK[rate] * nb // 2, a.seed)
    if a.ts:
        ts.tofile(a.ts)
    z = channel_code(ts, nf, rate, nb)

    # 時間インターリーブ(送受で 1 フレームまたは 2 フレーム)→ 周波数インターリーブ
    I = a.interleave
    z = delay(z, {0: 0, 1: 109, 2: 14, 4: 28}[I])
    z = np.stack([delay(z[:, i], I * ((5 * i) % 96)) for i in range(384)], 1)
    perm = np.load(os.path.join(HERE, "freq_deint_perm_seg0.npy"))
    y = np.empty_like(z)
    y[:, perm] = z

    # OFDM フレーム
    ns, pv = nf * 204, pilots()
    seg = np.zeros((ns, NC), complex)
    bits = np.array([tmcc_word(f, nb // 2, rate, {0: 0, 1: 1, 2: 2, 4: 3}[I]) for f in range(nf)])
    dbpsk = 1 - 2 * (np.cumsum(bits, 1) % 2)                   # 先頭のビット(0)が基準
    ac = np.cumsum(rng.integers(0, 2, (nf, 204, 8)), 1) % 2
    ctl = np.zeros(NC, bool)
    ctl[TMCC_C + AC_C] = True
    for l in range(ns):
        sp = np.arange(3 * (l % 4), NC, 12)
        dat = ~ctl
        dat[sp] = False
        seg[l, dat] = y[l]
        seg[l, sp] = pv[sp]
        seg[l, TMCC_C] = pv[TMCC_C] * dbpsk[l // 204, l % 204]
        seg[l, AC_C] = pv[AC_C] * (1 - 2 * ac[l // 204, l % 204])
    X = np.zeros((ns, FFT), complex)
    k = np.arange(-1800, 1801)
    X[:, k % FFT] = (rng.choice([-1, 1], (ns, len(k))) + 1j * rng.choice([-1, 1], (ns, len(k)))) / np.sqrt(2)
    X[:, np.arange(-216, 216) % FFT] = seg
    t = np.fft.ifft(X, axis=1) * FFT / np.sqrt(len(k))         # 平均電力 1
    G = FFT // int(a.gi[2:])
    x = np.concatenate([t[:, -G:], t], 1).ravel()

    # 伝送路: 遅延波、周波数ずれ、雑音。前後に雑音だけの区間を付ける
    fs = 512e6 * a.bandwidth / 6 / 126                         # 6MHz: 4.063 Msps
    d = int(round(a.echo_us * 1e-6 * fs))
    x = x + a.echo * np.exp(2j) * delay(x, d)
    x = np.concatenate([np.zeros(12345), x, np.zeros(FFT * 40)])
    x *= np.exp(2j * np.pi * a.cfo / fs * np.arange(len(x)))
    # 雑音は信号のある帯域(3601 本)での比。作る帯域は 4096 本ぶん
    sd = np.sqrt((1 + a.echo ** 2) * FFT / len(k) / 10 ** (a.snr / 10) / 2)
    x += sd * (rng.standard_normal(len(x)) + 1j * rng.standard_normal(len(x)))
    if a.ppm:
        # 水晶が速い → サンプルが細かくなり、局部発振が上がるので信号は下にずれる
        t = np.arange(int((len(x) - 4) * (1 + min(0, a.ppm * 1e-6)))) / (1 + a.ppm * 1e-6) + 1
        i0 = t.astype(int)
        w = t - i0
        p0, p1, p2, p3 = (x[i0 + k] for k in (-1, 0, 1, 2))      # 4 点の 3 次補間
        x = p1 + 0.5 * w * (p2 - p0 + w * (2 * p0 - 5 * p1 + 4 * p2 - p3 + w * (3 * (p1 - p2) + p3 - p0)))
        x *= np.exp(-2j * np.pi * 557.142857e6 * a.ppm * 1e-6 / fs * np.arange(len(x)))
    if a.u8:
        num, den = (1, 2) if a.bandwidth == 6 else (3, 8)      # fs → RTL-SDR のレート
        n = len(x) // 65536 * 65536                             # 素因数の大きい長さの FFT は遅い
        F, m = np.fft.fft(x[:n]), n * num // den
        h = int(m * 0.45)
        Y = np.zeros(m, complex)
        Y[:h], Y[-h:] = F[:h], F[-h:]
        u = np.fft.ifft(Y) * m / n
        u = u / np.sqrt(np.mean(np.abs(u) ** 2)) * 30          # 振幅は 8bit の 1/4 ほど
        v = np.stack([u.real, u.imag], 1).ravel() + 127.5
        np.clip(np.round(v), 0, 255).astype(np.uint8).tofile(a.output)
        fs *= num / den
    elif a.raw:
        num, den = {6: (189, 128), 7: (81, 64), 8: (567, 512)}[a.bandwidth]    # fs → 6 Msps
        x = x[:len(x) // 512 * 512]
        F, n = np.fft.fft(x), len(x)
        m = n * num // den
        Y = np.zeros(m, complex)
        h = int(n * min(0.5, 1.45e6 / fs))                     # ±1.45MHz だけ残す
        Y[:h], Y[-h:] = F[:h], F[-h:]
        u = np.fft.ifft(Y) * m / n
        r = np.real(u * np.tile([1, -1j, -1, 1j], m // 4 + 1)[:m])
        np.round(r * 400).astype(np.int16).tofile(a.output)
        fs = 6e6
    else:
        (x * 0.1).astype(np.complex64).tofile(a.output)
    print(f"{a.output}: {a.bandwidth}MHz GI {a.gi} {a.mod} {a.rate} I={I}、{nf} フレーム、TS {len(ts)} パケット、"
          f"{'u8' if a.u8 else '実数' if a.raw else 'IQ'} {fs:.2f} sps", file=sys.stderr)


if __name__ == "__main__":
    main()
