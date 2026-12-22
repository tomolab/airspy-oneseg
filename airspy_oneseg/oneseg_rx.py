# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 tomolab
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License as published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version. See the LICENSE file for details.
"""ワンセグ専用の狭帯域 OFDM 受信部(ISDB-T モード 3、セグメント 0 だけ)。

入力: 1.015873 Msps(= 512/63/8 MHz)の複素ベースバンド。チャンネル中心が 0Hz。
出力: シンボルごとのデータキャリア 384 本(等化済み、gr-isdbt tmcc_decoder の出力と同じ並び)と、
      フレーム先頭かどうか。後段は gr-isdbt の frequency_deinterleaver 以降をそのまま使う。

全帯域(8.127 Msps、8192 点 FFT)の代わりに 1/8 のレートで 1024 点 FFT を回す。
キャリア間隔は同じ(約 992Hz)なので、セグメント 0 の 432 本は FFT の中央 -216..+215 に乗る。
"""
import numpy as np

NFFT = 1024                  # 8192 / 8
GI = 128                     # ガード 1/8
NSYM = NFFT + GI             # 1152
SEG0_FIRST = 2592            # 全帯域キャリア番号でのセグメント 0 の先頭(物理位置 6 番目 × 432)
NCAR = 432
TMCC_LOCAL = np.array([101, 131, 286, 349])
AC_LOCAL = np.array([7, 89, 206, 209, 226, 244, 377, 407])
SYNC_W0 = np.array([int(c) for c in "0011010111101110"], np.int8)
SYNC_W1 = 1 - SYNC_W0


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


class OneSegRx:
    def __init__(self, adv=24, verbose=True, log=print):
        self.adv = adv            # FFT 窓をガードの中へ前倒しする量(サンプル)
        self.verbose = verbose
        self.log = log
        self.buf = np.zeros(0, np.complex64)
        self.buf_start = 0        # buf[0] の絶対サンプル番号
        # NCO(周波数補正)
        self.cfo = 0.0            # サイクル/サンプル(補正する量)
        self.nco_phase = 0.0
        self.raw = np.zeros(0, np.complex64)   # まだ補正していない入力
        self.state = "acq"
        self.g = None             # 次のシンボルのガード先頭(絶対サンプル番号、実数)
        self.win = None           # 次の FFT 窓の先頭(絶対、整数)
        self.sp_phase = 0
        self.H = np.zeros(NCAR, np.complex64)
        self.H_filled = np.zeros(NCAR, bool)
        self.prev_tmcc = None
        self.tmcc_bits = []
        self.frame_idx = None     # フレーム内のシンボル番号(同期後)
        self.since_frame = 0
        self.n_sym = 0
        self.stats = dict(frames=0, frame_miss=0, resync=0)

    # ---------- 入力 ----------
    def feed(self, x):
        """サンプルを入れ、出力できたシンボル [(data384, frame_begin, info)] を返す。"""
        x = np.asarray(x, np.complex64)
        n = np.arange(len(x))
        rot = np.exp(-1j * (self.nco_phase + 2 * np.pi * self.cfo * n)).astype(np.complex64)
        self.nco_phase = (self.nco_phase + 2 * np.pi * self.cfo * len(x)) % (2 * np.pi)
        self.buf = np.concatenate([self.buf, x * rot])
        out = []
        while True:
            if self.state == "acq":
                if not self._acquire():
                    break
                continue
            r = self._symbol()
            if r is None:
                break
            if r is not False:
                out.append(r)
        self._trim()
        return out

    def _trim(self):
        keep_from = (self.win - 2 * NSYM) if self.win is not None else (self.buf_start + len(self.buf) - 20 * NSYM)
        cut = int(keep_from - self.buf_start)
        if cut > 0:
            self.buf = self.buf[cut:]
            self.buf_start += cut

    def _set_cfo(self, new_cfo, rebuffer=True):
        """NCO の補正量を変える。rebuffer=True ならバッファーにある分も補正し直す(捕捉時だけ)。"""
        d = new_cfo - self.cfo
        if d == 0:
            return
        if not rebuffer:
            self.cfo = new_cfo
            return
        end = self.buf_start + len(self.buf)
        n = np.arange(self.buf_start, end) - end      # 最後のサンプルで位相 0(連続性を保つ)
        self.buf = self.buf * np.exp(-1j * 2 * np.pi * d * n).astype(np.complex64)
        self.cfo = new_cfo

    # ---------- CP 相関 ----------
    @staticmethod
    def _cp_corr(seg):
        """seg の各位置 n について sum_{m<GI} seg[n+m] conj(seg[n+m+NFFT]) と電力"""
        prod = seg[:-NFFT] * np.conj(seg[NFFT:])
        cs = np.concatenate([[0], np.cumsum(prod)])
        P = cs[GI:] - cs[:-GI]
        e = np.abs(seg) ** 2
        ce = np.concatenate([[0], np.cumsum(e)])
        E = (ce[GI:len(ce) - NFFT] - ce[:len(ce) - NFFT - GI]) + (ce[GI + NFFT:] - ce[NFFT:len(ce) - GI])
        return P, E

    # ---------- 捕捉 ----------
    def _acquire(self):
        K = 16
        need = K * NSYM + NFFT + GI
        if len(self.buf) < need + 8 * NSYM:
            return False
        seg = self.buf[:need]
        P, E = self._cp_corr(seg)
        Pf = P[:K * NSYM].reshape(K, NSYM).sum(0)
        Ef = E[:K * NSYM].reshape(K, NSYM).sum(0)
        m = np.abs(Pf) / (0.5 * Ef + 1e-12)
        t0 = int(np.argmax(m))
        frac = -np.angle(Pf[t0]) / (2 * np.pi)      # キャリア間隔単位
        if self.verbose:
            self.log(f"[acq] timing {t0}, metric {m[t0]:.2f}, frac CFO {frac:+.3f} carriers")
        if m[t0] < 0.3:
            # 信号なし。少し進めてやり直し
            self.buf = self.buf[NSYM * 4:]
            self.buf_start += NSYM * 4
            return True
        self._set_cfo(self.cfo + frac / NFFT)
        # 整数周波数ずれと SP の位相を探す
        g0 = self.buf_start + t0
        Xs = []
        for s_ in range(8):
            w = g0 + s_ * NSYM + GI - self.adv - self.buf_start
            Xs.append(np.fft.fft(self.buf[w:w + NFFT]))
        best = None
        for d in range(-80, 81):
            score = np.zeros(4)
            for s_, X in enumerate(Xs):
                for p in range(4):
                    pos = SP_POS[(p + s_) % 4]
                    Z = X[(BIN[pos] + d) % NFFT] * PILOT[pos]
                    score[p] += np.abs(np.sum(Z[:-1] * np.conj(Z[1:])))
            p = int(np.argmax(score))
            if best is None or score[p] > best[0]:
                best = (score[p], d, p, score.copy())
        _, d, p, sc = best
        if self.verbose:
            self.log(f"[acq] integer CFO {d:+d} carriers, SP phase {p}, scores {np.round(sc, 1)}")
        self._set_cfo(self.cfo + d / NFFT)
        self.g = float(g0)
        self.win = g0 + GI - self.adv
        self.sp_phase = p
        self.H[:] = 0
        self.H_filled[:] = False
        self.prev_tmcc = None
        self.tmcc_bits = []
        self.frame_idx = None
        self.state = "track"
        return True

    # ---------- 1 シンボル ----------
    def _symbol(self):
        w = self.win - self.buf_start
        if w + NFFT + 4 * GI + 16 > len(self.buf):
            return None
        # タイミング追従: ガード先頭のまわり ±12 で CP 相関
        gi_start = w - (GI - self.adv)
        lo = gi_start - 12
        if lo < 0:
            lo = 0
        seg = self.buf[lo:gi_start + 13 + NFFT + GI]
        P, E = self._cp_corr(seg)
        k = int(np.argmax(np.abs(P)))
        err = (lo + k) - gi_start             # 正ならシンボルが後ろにずれている
        resid = -np.angle(P[k]) / (2 * np.pi)
        # 周波数: 残差を少しずつ足す
        self._set_cfo(self.cfo + 0.05 * resid / NFFT, rebuffer=False)
        # 窓: 誤差を平滑化し、2 サンプル以上ずれたら 1 サンプル動かす
        self.terr = 0.9 * getattr(self, "terr", 0.0) + 0.1 * err
        shift = 0
        if self.terr > 1.5:
            shift = 1
        elif self.terr < -1.5:
            shift = -1
        if shift:
            self.terr -= shift
            self.win += shift
            w += shift
            # 窓を s サンプル遅らせると X[b] に e^{+j2πbs/N} がかかるので、保存中のチャネル推定も合わせる
            self.H *= np.exp(1j * 2 * np.pi * BIN_SIGNED * shift / NFFT).astype(np.complex64)

        X = np.fft.fft(self.buf[w:w + NFFT])[BIN]
        p = self.sp_phase
        sp = SP_POS[p]
        self.H[sp] = X[sp] / PILOT[sp]
        self.H_filled[sp] = True
        self.win += NSYM
        self.sp_phase = (p + 1) % 4
        self.n_sym += 1

        # TMCC(DBPSK)。4 本の多数決
        t = X[TMCC_LOCAL]
        bit = None
        if self.prev_tmcc is not None:
            v = np.real(t * np.conj(self.prev_tmcc))
            bit = 0 if np.sum(np.sign(v)) >= 0 else 1
        self.prev_tmcc = t
        if bit is not None:
            self.tmcc_bits.append(bit)
            if len(self.tmcc_bits) > 204:
                del self.tmcc_bits[0]
        frame_end = False
        if len(self.tmcc_bits) == 204:
            b = np.array(self.tmcc_bits[1:17], np.int8)
            if np.array_equal(b, SYNC_W0) or np.array_equal(b, SYNC_W1):
                frame_end = True

        if not self.H_filled[H_GRID].all():
            return False
        # 周波数方向の補間(3 本おき → 全キャリア)
        Hg = self.H[H_GRID]
        Hf = np.interp(np.arange(NCAR), H_GRID, Hg.real) + 1j * np.interp(np.arange(NCAR), H_GRID, Hg.imag)

        info = None
        frame_begin = False
        if self.frame_idx is not None:
            self.frame_idx += 1
            if self.frame_idx == 204:
                self.frame_idx = 0
                frame_begin = True
        if frame_end:
            if self.frame_idx is None:
                if self.verbose:
                    self.log(f"[sync] TMCC フレーム同期 (symbol {self.n_sym})")
                info = self._tmcc_info()
                self.frame_idx = 203
                self.stats["frames"] += 1
                self.sp_phase = 0
                return False          # 同期前のシンボルは出さない(次のシンボルからフレーム先頭)
            if self.frame_idx != 203:
                self.stats["frame_miss"] += 1
                if self.verbose:
                    self.log(f"[sync] フレーム位置がずれた ({self.frame_idx}) → 合わせ直す")
                self.frame_idx = 203
            self.stats["frames"] += 1
            if self.sp_phase != 0:
                if self.verbose:
                    self.log(f"[sync] SP 位相の食い違い {self.sp_phase} → 0 に")
                self.sp_phase = 0
        if self.frame_idx is None:
            return False
        dp = DATA_POS[p]
        Y = X[dp] / Hf[dp]
        return (Y.astype(np.complex64), frame_begin, info)

    def _tmcc_info(self):
        b = self.tmcc_bits      # b[0] は差動の基準。b[1:17] 同期語、b[17:20] セグメント形式 ...
        def bits(a, n):
            v = 0
            for i in range(a, a + n):
                v = (v << 1) | b[i]
            return v
        # ARIB STD-B31 の TMCC 情報(現在の伝送パラメータ): B20..B21 系統, ... 層 A は B28..B40
        mod = {0: "DQPSK", 1: "QPSK", 2: "16QAM", 3: "64QAM", 7: "unused"}
        cr = {0: "1/2", 1: "2/3", 2: "3/4", 3: "5/6", 4: "7/8", 7: "unused"}
        s = dict(partial=bits(27, 1), modA=mod.get(bits(28, 3), "?"), crA=cr.get(bits(31, 3), "?"),
                 tiA=bits(34, 3), segA=bits(37, 4))
        if self.verbose:
            self.log(f"[tmcc] partial={s['partial']} layerA: {s['modA']} {s['crA']} TI={s['tiA']} seg={s['segA']}")
        return s


class Seg0Backend:
    """gr-isdbt の frequency_deinterleaver(oneseg) → time_deinterleaver → symbol_demapper(QPSK) を
    セグメント 0 の 384 本だけで行う。出力は symbol_demapper の出力ポート 0 の先頭 384 バイトと同じ。"""

    def __init__(self, I=4):
        import os
        self.perm = np.load(os.path.join(os.path.dirname(os.path.abspath(__file__)), "freq_deint_perm_seg0.npy"))
        mi = (5 * np.arange(384)) % 96
        self.delay = I * (95 - mi)
        self.L = int(self.delay.max()) + 1
        self.ring = np.zeros((self.L, 384), np.complex64)
        self.t = 0
        self.cols = np.arange(384)

    def process(self, Y):
        """Y: (n, 384) complex → (n, 384) uint8"""
        out = np.empty(Y.shape, np.uint8)
        for j in range(Y.shape[0]):
            self.ring[self.t % self.L] = Y[j][self.perm]
            z = self.ring[(self.t - self.delay) % self.L, self.cols]
            out[j] = ((z.real < 0).astype(np.uint8) << 1) | (z.imag < 0)
            self.t += 1
        return out
