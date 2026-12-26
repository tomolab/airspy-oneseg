# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 tomolab
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License as published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version. See the LICENSE file for details.
"""軟判定ビタビ復号の前後の処理。

SoftFramer(前): 軟判定の値(ビットごとの確からしさ)を、ビタビ復号器に渡す形に並べ直す。
ビットデインターリーブ → デパンクチャ(送られなかったビットに「不明」を入れる)→ 重なりのある窓に切る。
値は 8 ビット符号なし: 0 = 確かに 0、128 = 不明、255 = 確かに 1(GNU Radio の fec.cc_decoder の入力と同じ)。

Packetizer(後): バイトデインターリーブとエネルギー逆拡散をして、204 バイトのパケットにする。
"""
import numpy as np

UNKNOWN = 128
# 符号化率ごとのパンクチャ(X1 Y1 X2 Y2 … の順。1 = 送る)。番号は TMCC と同じ
PUNCTURE = {0: [1, 1], 1: [1, 1, 0, 1], 2: [1, 1, 0, 1, 1, 0], 3: [1, 1, 0, 1, 1, 0, 0, 1, 1, 0],
            4: [1, 1, 0, 1, 0, 1, 0, 1, 1, 0, 0, 1, 1, 0]}
FRAME = 204                  # 1 フレームのシンボル数
VIT_KEEP = 2016              # 1 つの窓から使う復号結果 [ビット](8 の倍数)
VIT_OVERLAP = 144            # 窓の前後に重ねる長さ [ビット]
VIT_WINDOW = VIT_KEEP + 2 * VIT_OVERLAP


class SoftFramer:
    """OneSegRx2 の出力(行 = シンボル)を受け取り、ビタビ復号器に入れる窓を返す。

    出力は、フレームの先頭から始まり、必ず 1 フレーム = 204 シンボルぶんになる(同期がずれたときは「不明」で
    埋めるか余りを捨てる)。このためビタビの出力では、フレームの先頭が決まった間隔で並ぶ。"""

    def __init__(self, bits, rate):
        self.nb = bits
        self.punc = np.nonzero(PUNCTURE[rate])[0]
        self.np_ = len(PUNCTURE[rate])
        coded = FRAME * 384 * bits                                   # 1 フレームの符号化ビット数
        self.packets = coded // len(self.punc) * self.np_ // 2 // (8 * 204)     # 1 フレームのパケット数
        self.delay = [120 // (bits - 1) * (bits - 1 - i) for i in range(bits)]  # ビットごとの遅延 [キャリア]
        self.hist = np.full((120, bits), UNKNOWN, np.uint8)
        self.rows = None                                             # 今のフレームで出した行数(None: 始まる前)
        self.pend = np.full(2 * VIT_OVERLAP, UNKNOWN, np.uint8)      # まだ窓にしていない値

    def _push(self, soft):
        x = np.concatenate([self.hist, soft.reshape(-1, self.nb)])
        n = len(x) - 120
        self.hist = x[n:]
        y = np.empty((n, self.nb), np.uint8)
        for i, d in enumerate(self.delay):
            y[:, i] = x[120 - d:120 - d + n, i]
        y = y.reshape(-1, len(self.punc))
        z = np.full((len(y), self.np_), UNKNOWN, np.uint8)
        z[:, self.punc] = y
        self.pend = np.concatenate([self.pend, z.reshape(-1)])

    def feed(self, soft, fb):
        """soft: (n, 384, ビット数) uint8、fb: フレームの先頭の行番号 → 窓をつないだ uint8 の列"""
        marks = [(0, False)] * (not fb or fb[0] > 0) + [(f, True) for f in fb]
        for (a, first), b in zip(marks, [m[0] for m in marks[1:]] + [len(soft)]):
            if first:                                      # フレームの先頭
                if self.rows is not None and self.rows < FRAME:
                    self._push(np.full((FRAME - self.rows, 384, self.nb), UNKNOWN, np.uint8))
                self.rows = 0
            if self.rows is None:
                continue
            n = min(b - a, FRAME - self.rows)
            if n > 0:
                self._push(soft[a:a + n])
                self.rows += n
        return self._windows()

    def _windows(self):
        m = (len(self.pend) - 4 * VIT_OVERLAP) // (2 * VIT_KEEP)
        if m <= 0:
            return np.zeros(0, np.uint8)
        idx = 2 * VIT_KEEP * np.arange(m)[:, None] + np.arange(2 * VIT_WINDOW)
        out = self.pend[idx].reshape(-1)
        self.pend = self.pend[2 * VIT_KEEP * m:]
        return out

    def finish(self):
        """残りを「不明」で埋めて出し切る"""
        self.pend = np.concatenate([self.pend, np.full(2 * (VIT_KEEP + VIT_OVERLAP), UNKNOWN, np.uint8)])
        return self._windows()


def _dispersal(packets):
    """1 フレームぶんのエネルギー拡散の乱数(x^15+x^14+1)。同期バイトの位置(最後)では進めるだけで使わない"""
    reg, out = 0xa9, np.empty(packets * 204, np.uint8)
    for i in range(len(out)):
        v = 0
        for _ in range(8):
            fb = ((reg >> 13) ^ (reg >> 14)) & 1
            reg = ((reg << 1) | fb) & 0x7fff
            v = (v << 1) | fb
        out[i] = v
    out = out.reshape(packets, 204)
    out[:, 203] = 0
    return out


class Packetizer:
    """ビタビの出力(フレームの先頭から始まるバイト列)→ 204 バイトのパケット(先頭が同期バイト、RS 復号の前)"""

    def __init__(self, packets):
        self.prbs = _dispersal(packets)
        self.n = 0
        self.hist = np.zeros((11, 204), np.uint8)
        self.back = 11 - np.arange(204) % 12         # バイトごとの遅延 [パケット]

    def feed(self, x):
        """x: (n, 204) uint8 → (n, 204) uint8"""
        n = len(x)
        h = np.concatenate([self.hist, x])
        self.hist = h[n:]
        y = h[np.arange(n)[:, None] + 11 - self.back[None, :], np.arange(204)[None, :]]
        y ^= self.prbs[(self.n + np.arange(n)) % len(self.prbs)]
        self.n += n
        return np.roll(y, 1, axis=1)                 # 最後にある同期バイトを先頭へ
