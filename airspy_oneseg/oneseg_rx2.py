# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 tomolab
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License as published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version. See the LICENSE file for details.
"""ワンセグ専用の狭帯域 OFDM 受信部 v2(まとめて処理する軽量版)。

oneseg_rx.py(v1)と同じ処理を、B シンボルずつ numpy でまとめて行う。
さらに後段の frequency_deinterleaver → time_deinterleaver → symbol_demapper(QPSK)も中で行い、
gr-isdbt の bit_deinterleaver にそのまま渡せる 384 バイト/シンボルを出す。

入力: 1.015873 Msps(512/63/8 MHz)の複素ベースバンド。チャンネル中心が 0Hz。
"""
import os
import numpy as np
from oneseg_rx import (NFFT, GI, NSYM, NCAR, TMCC_LOCAL, AC_LOCAL, PILOT, BIN, BIN_SIGNED,
                       SP_POS, DATA_POS, H_GRID, SYNC_W0, OneSegRx)

SYNC0 = int("".join(map(str, SYNC_W0)), 2)
SYNC1 = int("".join(map(str, 1 - SYNC_W0)), 2)
MASK16 = (1 << 16) - 1

# 周波数方向の補間(3 本おきの 144 点 → 432 本)を行列で
_W = np.zeros((len(H_GRID), NCAR), np.float32)
for k in range(NCAR):
    j = min(k // 3, len(H_GRID) - 1)
    if k >= H_GRID[-1] or j + 1 >= len(H_GRID):
        _W[len(H_GRID) - 1, k] = 1.0
    else:
        w = (k - H_GRID[j]) / 3.0
        _W[j, k] = 1 - w
        _W[j + 1, k] = w
INTERP_W = _W
# 行列の掛け算は OpenBLAS が複数スレッドを起こして重いので、添字と重みで直接補間する
_K = np.arange(NCAR)
INTERP_J0 = np.minimum(_K // 3, len(H_GRID) - 1)
INTERP_J1 = np.minimum(INTERP_J0 + 1, len(H_GRID) - 1)
INTERP_WT = np.where(INTERP_J0 == INTERP_J1, 0.0, (_K - H_GRID[INTERP_J0]) / 3.0).astype(np.float32)
# SP 位相 p のときの SP 位置(局所番号)が H_GRID の何番目か
SP_GRID_IDX = [SP_POS[p] // 3 for p in range(4)]
DATA_POS_ARR = np.stack(DATA_POS)             # (4, 384)
TMCC_BIN = BIN[TMCC_LOCAL]

PERM = np.load(os.path.join(os.path.dirname(os.path.abspath(__file__)), "freq_deint_perm_seg0.npy"))


class OneSegRx2:
    def __init__(self, B=16, I=4, adv=24, verbose=True, log=print):
        self.B = B
        self.adv = adv
        self.verbose = verbose
        self.log = log
        self.acq = OneSegRx(adv=adv, verbose=verbose, log=log)   # 捕捉は v1 の処理を使う
        self.state = "acq"
        self.buf = np.zeros(0, np.complex64)
        self.buf_start = 0
        # NCO: 補正量を変えたときだけ回転の表を作り直す
        self.cfo_applied = 0.0
        self.resid_s = 0.0
        self.since_cfo = 0
        self.nco_phase = 0.0
        self._rot_cfo = None
        self._rot = None
        self.terr = 0.0
        # チャネル推定: SP の 4 クラス × 36 本(H_GRID 上の 144 点)
        self.Hgrid = np.zeros(len(H_GRID), np.complex64)
        self.Hfilled = np.zeros(len(H_GRID), bool)
        self.prev_tmcc = None
        self.tmcc_reg = 0          # 直近のビット(新しいものが最下位)
        self.tmcc_n = 0
        self.frame_idx = None
        self.n_sym = 0
        self.stats = dict(frames=0, frame_miss=0, cfo_updates=0, rot_rebuild=0)
        # 後段(セグメント 0 だけ)
        mi = (5 * np.arange(384)) % 96
        self.delay = I * (95 - mi)
        self.L = int(self.delay.max()) + 1
        self.ring = np.zeros((self.L, 384), np.complex64)
        self.t = 0
        self.cols = np.arange(384)
        self.tmcc_bits = []        # 表示用(フレーム同期時の 204 ビット)

    # ---------- 入力と NCO ----------
    def _rotate(self, x):
        n = len(x)
        if self._rot_cfo != self.cfo_applied or self._rot is None or len(self._rot) < n:
            self.stats["rot_rebuild"] += 1
            m = max(n, 1 << 15)
            self._rot = np.exp(-2j * np.pi * self.cfo_applied * np.arange(m)).astype(np.complex64)
            self._rot_cfo = self.cfo_applied
        y = x * self._rot[:n] * np.complex64(np.exp(-1j * self.nco_phase))
        self.nco_phase = (self.nco_phase + 2 * np.pi * self.cfo_applied * n) % (2 * np.pi)
        return y

    def feed(self, x):
        """サンプルを入れ、(bits (n,384) uint8, frame_begin のシンボル番号のリスト) を返す"""
        x = np.asarray(x, np.complex64)
        outs, fbs, base = [], [], 0
        if self.state == "acq":
            # 捕捉は v1 の _acquire だけを使う(v1 の feed は捕捉後に追従まで進めてしまうので使わない)。
            # 捕捉前は v1 の補正量が 0 なので、そのまま足せばよい
            a = self.acq
            a.buf = np.concatenate([a.buf, x])
            while a.state == "acq":
                if not a._acquire():
                    break
            if a.state != "track":
                a._trim()
                return np.zeros((0, 384), np.uint8), []
            # 捕捉が済んだ: v1 の状態を引き継ぐ(バッファー・NCO・窓・SP 位相)
            self.buf, self.buf_start = a.buf, a.buf_start
            self.cfo_applied = a.cfo
            self.nco_phase = a.nco_phase
            self.win = a.win
            self.sp_phase = a.sp_phase
            self.state = "track"
            x = np.zeros(0, np.complex64)
        self.buf = np.concatenate([self.buf, self._rotate(x)])
        while True:
            r = self._batch()
            if r is None:
                break
            bits, fb = r
            fbs.extend(base + i for i in fb)
            base += len(bits)
            outs.append(bits)
        cut = int(self.win - 2 * NSYM - self.buf_start)
        if cut > 0:
            self.buf = self.buf[cut:]
            self.buf_start += cut
        if outs:
            return np.concatenate(outs), fbs
        return np.zeros((0, 384), np.uint8), []

    # ---------- B シンボルまとめて ----------
    def _batch(self):
        B = self.B
        w0 = self.win - self.buf_start
        if w0 - (GI - self.adv) - 12 < 0:
            # 捕捉直後でガード先頭の前が足りない: 1 シンボル飛ばす
            self.win += NSYM
            self.sp_phase = (self.sp_phase + 1) % 4
            return np.zeros((0, 384), np.uint8), []
        if w0 + (B - 1) * NSYM + NFFT + GI + 16 > len(self.buf):
            return None
        starts = w0 + NSYM * np.arange(B)                       # 各シンボルの FFT 窓の先頭
        # タイミングと周波数の残差: 各シンボルのガード先頭 ±12 で CP 相関
        gi = starts - (GI - self.adv)
        off = np.arange(-12, 13)
        # prod[b, n] = buf[gi+n] * conj(buf[gi+n+NFFT]),  n = -12 .. GI+12
        nn = np.arange(-12, GI + 12)
        idx = gi[:, None] + nn[None, :]
        prod = self.buf[idx] * np.conj(self.buf[idx + NFFT])
        cs = np.concatenate([np.zeros((B, 1), np.complex64), np.cumsum(prod, axis=1)], axis=1)
        P = cs[:, GI:GI + len(off)] - cs[:, :len(off)]          # (B, 25)
        Pm = np.abs(P).sum(0)
        k = int(np.argmax(Pm))
        err = off[k]
        resid = -np.angle(P[:, k].sum()) / (2 * np.pi)          # キャリア間隔単位
        # 周波数: 推定値を平滑化し、0.002 キャリア以上ずれたら補正量を変える
        self.resid_s = 0.7 * self.resid_s + 0.3 * resid
        # 補正量を変えると回転の表を作り直すので、変えるのは多くても約 2 秒に 1 回(110 バッチ = 1760 シンボル)
        self.since_cfo += 1
        if abs(self.resid_s) > 0.002 and self.since_cfo >= 110:
            self.cfo_applied += 0.5 * self.resid_s / NFFT
            self.resid_s = 0.0
            self.since_cfo = 0
            self.stats["cfo_updates"] += 1
        # タイミング: バッチごとに最大 1 サンプル動かす(次のバッチから)
        self.terr = 0.7 * self.terr + 0.3 * err
        shift = 1 if self.terr > 1.5 else (-1 if self.terr < -1.5 else 0)

        X = np.fft.fft(self.buf[starts[:, None] + np.arange(NFFT)[None, :]], axis=1)[:, BIN]   # (B, 432)
        p = (self.sp_phase + np.arange(B)) % 4

        # TMCC ビット(各シンボルで 4 本の多数決)
        T = X[:, TMCC_LOCAL]
        prevT = np.vstack([self.prev_tmcc[None, :] if self.prev_tmcc is not None else T[:1], T[:-1]])
        v = np.sign(np.real(T * np.conj(prevT))).sum(1)
        tbits = (v < 0).astype(np.int64)
        first_valid = 0 if self.prev_tmcc is not None else 1
        self.prev_tmcc = T[-1]

        # チャネル推定(SP の保持)と等化
        bits_out = []
        fb = []
        Hs = []
        Hg = self.Hgrid.copy()
        filled = self.Hfilled.copy()
        for b in range(B):
            sp = SP_POS[p[b]]
            Hg[SP_GRID_IDX[p[b]]] = X[b, sp] / PILOT[sp]
            filled[SP_GRID_IDX[p[b]]] = True
            Hs.append(Hg.copy())
        self.Hgrid, self.Hfilled = Hg, filled
        Hs = np.array(Hs)                                       # (B, 144)
        Hf = Hs[:, INTERP_J0] * (1 - INTERP_WT) + Hs[:, INTERP_J1] * INTERP_WT   # (B, 432)

        # フレーム同期(TMCC の同期語)とシンボルごとの出力可否
        keep = np.zeros(B, bool)
        fix_phase = None
        for b in range(B):
            self.n_sym += 1
            if b >= first_valid:
                self.tmcc_reg = ((self.tmcc_reg << 1) | int(tbits[b])) & ((1 << 204) - 1)
                self.tmcc_n += 1
            frame_end = False
            if self.tmcc_n >= 204:
                w = (self.tmcc_reg >> (204 - 17)) & MASK16    # 204 ビット中の 2〜17 番目(B1..B16)
                if w == SYNC0 or w == SYNC1:
                    frame_end = True
            if self.frame_idx is not None:
                self.frame_idx += 1
                if self.frame_idx == 204:
                    self.frame_idx = 0
                    fb.append(int(keep.sum()))
            if frame_end:
                if self.frame_idx is None:
                    self.tmcc_bits = [(self.tmcc_reg >> (203 - i)) & 1 for i in range(204)]
                    if self.verbose:
                        self.log(f"[sync] TMCC フレーム同期 (symbol {self.n_sym})")
                        self._tmcc_info()
                    self.frame_idx = 203
                    self.stats["frames"] += 1
                    if (p[b] + 1) % 4 != 0:
                        fix_phase = (b, 0)
                    continue
                if self.frame_idx != 203:
                    self.stats["frame_miss"] += 1
                    if self.verbose:
                        self.log(f"[sync] フレーム位置がずれた ({self.frame_idx}) → 合わせ直す")
                    self.frame_idx = 203
                self.stats["frames"] += 1
                if (p[b] + 1) % 4 != 0:
                    fix_phase = (b, 0)
            if self.frame_idx is not None and self.Hfilled.all():
                keep[b] = True

        # 次のバッチの準備
        self.sp_phase = int((p[-1] + 1) % 4)
        if fix_phase is not None:
            b, ph = fix_phase
            if self.verbose:
                self.log(f"[sync] SP 位相の食い違い → 合わせ直す")
            self.sp_phase = (ph + (B - 1 - b)) % 4
        self.win += B * NSYM
        if shift:
            self.terr -= shift
            self.win += shift
            self.Hgrid *= np.exp(1j * 2 * np.pi * BIN_SIGNED[H_GRID] * shift / NFFT).astype(np.complex64)

        sel = np.nonzero(keep)[0]
        if len(sel) == 0:
            return np.zeros((0, 384), np.uint8), []
        dp = DATA_POS_ARR[p[sel]]                               # (n, 384)
        rows = np.arange(len(sel))[:, None]
        Y = X[sel][rows, dp] / Hf[sel][rows, dp]
        # 後段: 周波数デインターリーブ → 時間デインターリーブ → QPSK 判定
        Yp = Y[:, PERM]
        out = np.empty((len(sel), 384), np.uint8)
        for j in range(len(sel)):
            self.ring[self.t % self.L] = Yp[j]
            z = self.ring[(self.t - self.delay) % self.L, self.cols]
            out[j] = ((z.real < 0).astype(np.uint8) << 1) | (z.imag < 0)
            self.t += 1
        return out, fb

    def _tmcc_info(self):
        b = self.tmcc_bits

        def bits(a, n):
            v = 0
            for i in range(a, a + n):
                v = (v << 1) | b[i]
            return v
        mod = {0: "DQPSK", 1: "QPSK", 2: "16QAM", 3: "64QAM", 7: "unused"}
        cr = {0: "1/2", 1: "2/3", 2: "3/4", 3: "5/6", 4: "7/8", 7: "unused"}
        self.log(f"[tmcc] partial={bits(27,1)} layerA: {mod.get(bits(28,3),'?')} {cr.get(bits(31,3),'?')} "
                 f"TI={bits(34,3)} seg={bits(37,4)}")
