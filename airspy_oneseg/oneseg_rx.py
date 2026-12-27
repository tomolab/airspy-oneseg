# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 tomolab
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License as published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version. See the LICENSE file for details.
"""ワンセグ専用の狭帯域 OFDM 受信部(ISDB-T モード 3、セグメント 0 だけ)の定数と捕捉。

入力: 1.015873 Msps(= 512/63/8 MHz。帯域幅 8MHz の国では 8/6 倍)の複素ベースバンド。チャンネル中心が 0Hz。
捕捉では、ガードインターバルの長さ・シンボルの位置・周波数ずれ・SP の位相を求める。
捕捉後の追従と復調は oneseg_rx2.py が行う。

全帯域(8192 点 FFT)の代わりに 1/8 のレートで 1024 点 FFT を回す。キャリア間隔は同じなので、
セグメント 0 の 432 本は FFT の中央 -216..+215 に乗る。
"""
import numpy as np

NFFT = 1024                  # 8192 / 8
GI_ALL = {4: 256, 8: 128, 16: 64, 32: 32}    # ガードインターバル 1/n → サンプル数
SEG0_FIRST = 2592            # 全帯域キャリア番号でのセグメント 0 の先頭(物理位置 6 番目 × 432)
NCAR = 432
TMCC_LOCAL = np.array([101, 131, 286, 349])
AC_LOCAL = np.array([7, 89, 206, 209, 226, 244, 377, 407])
SYNC_W0 = np.array([int(c) for c in "0011010111101110"], np.int8)


def _pilot_values():
    """全帯域のキャリア 0 から続く PRBS(x^11+x^9+1、初期値すべて 1)。値は ±4/3。

    gr-isdbt の ofdm_synchronization_impl.cc の generate_prbs() を Python に書き直したもの
    (Copyright 2015-2021 Federico La Rocca, Pablo Belzarena, Gabriel Gomez Sena, Pablo Flores Guridi,
     Victor Gonzalez Barbone, Universidad de la Republica, Uruguay。GPL v3 以降)。"""
    reg = (1 << 11) - 1
    vals = np.empty(5617, np.float32)
    for k in range(5617):
        aux = reg & 1
        nb = ((reg >> 2) ^ reg) & 1
        reg = (reg >> 1) | (nb << 10)
        vals[k] = 4 * 2 * (0.5 - aux) / 3
    return vals[SEG0_FIRST:SEG0_FIRST + NCAR]


PILOT = _pilot_values()                       # セグメント 0 の 432 本ぶん
BIN = (np.arange(NCAR) - 216) % NFFT          # 局所キャリア番号 → FFT のビン
BIN_SIGNED = np.arange(NCAR) - 216


def _sp_positions(p):
    return np.arange(3 * p, NCAR, 12)


def _data_positions(p):
    mask = np.ones(NCAR, bool)
    mask[_sp_positions(p)] = False
    mask[TMCC_LOCAL] = False
    mask[AC_LOCAL] = False
    idx = np.nonzero(mask)[0]
    assert len(idx) == 384, len(idx)
    return idx


DATA_POS = [_data_positions(p) for p in range(4)]
SP_POS = [_sp_positions(p) for p in range(4)]
H_GRID = np.arange(0, NCAR, 3)                # SP が 4 シンボルで埋める位置(3 本おき)


class Acquisition:
    """捕捉。feed() は使わず、buf に足して acquire() を呼ぶ(oneseg_rx2.OneSegRx2 が使う)"""

    def __init__(self, gi=None, verbose=True, log=print):
        self.gis = [gi] if gi else list(GI_ALL)     # 調べるガードインターバル(1/n の n)
        self.verbose = verbose
        self.log = log
        self.buf = np.zeros(0, np.complex64)
        self.buf_start = 0        # buf[0] の絶対サンプル番号
        self.cfo = 0.0            # サイクル/サンプル(補正する量)
        self.gi_n = None          # 見つかったガードインターバル(1/n の n)
        self.win = None           # 次の FFT 窓の先頭(絶対サンプル番号)
        self.sp_phase = 0
        self.skip = 0             # 次に調べる前に読み飛ばすサンプル数
        self.searched = 0         # 信号が見つからないまま進んだサンプル数

    def _shift(self, d):
        """buf の周波数を d ずらす(最後のサンプルの次で位相 0。あとに続く入力とつながる)"""
        n = np.arange(-len(self.buf), 0)
        self.buf = self.buf * np.exp(-2j * np.pi * d * n).astype(np.complex64)
        self.cfo += d

    @staticmethod
    def _cp_corr(seg, GI):
        """seg の各位置 n について sum_{m<GI} seg[n+m] conj(seg[n+m+NFFT]) と電力"""
        prod = seg[:-NFFT] * np.conj(seg[NFFT:])
        cs = np.concatenate([[0], np.cumsum(prod)])
        P = cs[GI:] - cs[:-GI]
        e = np.abs(seg) ** 2
        ce = np.concatenate([[0], np.cumsum(e)])
        E = (ce[GI:len(ce) - NFFT] - ce[:len(ce) - NFFT - GI]) + (ce[GI + NFFT:] - ce[NFFT:len(ce) - GI])
        return P, E

    def acquire(self):
        """True: 捕捉できた、False: 信号が見つからず先へ進めた、None: データが足りない"""
        K = 16
        nmax = NFFT + max(GI_ALL[n] for n in self.gis)
        k = min(self.skip, len(self.buf))
        self.buf = self.buf[k:]
        self.buf_start += k
        self.skip -= k
        if self.skip or len(self.buf) < (K + 9) * nmax:
            return None
        best = None
        for gn in self.gis:
            GI = GI_ALL[gn]
            NSYM = NFFT + GI
            P, E = self._cp_corr(self.buf[:(K + 1) * NSYM], GI)
            Pf = P[:K * NSYM].reshape(K, NSYM).sum(0)
            Ef = E[:K * NSYM].reshape(K, NSYM).sum(0)
            m = np.abs(Pf) / (0.5 * Ef + 1e-12)
            t0 = int(np.argmax(m))
            if best is None or m[t0] > best[0]:
                best = (m[t0], gn, t0, -np.angle(Pf[t0]) / (2 * np.pi))   # 最後はキャリア間隔単位のずれ
        metric, gn, t0, frac = best
        if self.verbose:
            self.log(f"[acq] GI 1/{gn}, timing {t0}, metric {metric:.2f}, frac CFO {frac:+.3f} carriers")
        GI = GI_ALL[gn]
        NSYM = NFFT + GI
        if metric < 0.3:
            # 信号なし。少し進めてやり直す。約 2 秒続いたら、負荷を下げるため約 0.1 秒おきに調べる
            self.skip = NSYM * 4 if self.searched < 2000 * NFFT else 100 * NFFT
            self.searched += self.skip
            return False
        self._shift(frac / NFFT)
        # 整数周波数ずれと SP の位相を探す
        adv = fft_advance(GI)
        w = t0 + GI - adv + NSYM * np.arange(8)
        Xs = np.fft.fft(self.buf[w[:, None] + np.arange(NFFT)[None, :]], axis=1)
        best = None
        for d in range(-80, 81):
            for p in range(4):
                score = 0.0
                for s_ in range(8):
                    pos = SP_POS[(p + s_) % 4]
                    Z = Xs[s_, (BIN[pos] + d) % NFFT] * PILOT[pos]
                    score += np.abs(np.sum(Z[:-1] * np.conj(Z[1:])))
                if best is None or score > best[0]:
                    best = (score, d, p)
        _, d, p = best
        if self.verbose:
            self.log(f"[acq] integer CFO {d:+d} carriers, SP phase {p}")
        self._shift(d / NFFT)
        self.gi_n = gn
        self.win = self.buf_start + t0 + GI - adv
        self.sp_phase = p
        return True


def fft_advance(GI):
    """FFT の窓をガードの中へ前倒しする量(サンプル)。1/16 以上では 24、1/32 では 16"""
    return min(24, GI // 2)
