# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 tomolab
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License as published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version. See the LICENSE file for details.
"""ワンセグ専用の狭帯域 OFDM 受信部(捕捉後の追従と復調)。

B シンボルずつ numpy でまとめて処理する。周波数・時間デインターリーブと、軟判定(ビットごとの確からしさの計算)まで
行う。出力は 1 シンボルあたり 384 キャリア × ビット数(QPSK は 2、16QAM は 4)で、値の意味は oneseg_soft.py を参照。

ガードインターバルは捕捉のときに、変調(QPSK / 16QAM)・符号化率・時間インターリーブは TMCC から決める。

入力: 1.015873 Msps(512/63/8 MHz。帯域幅 8MHz の国では 8/6 倍)の複素ベースバンド。チャンネル中心が 0Hz。
"""
import os
import numpy as np
from oneseg_rx import (NFFT, GI_ALL, NCAR, TMCC_LOCAL, PILOT, BIN, BIN_SIGNED,
                       SP_POS, DATA_POS, H_GRID, SYNC_W0, Acquisition, fft_advance)
from tmcc import parse_tmcc, tmcc_parity_ok

SYNC0 = int("".join(map(str, SYNC_W0)), 2)
SYNC1 = int("".join(map(str, 1 - SYNC_W0)), 2)
MASK16 = (1 << 16) - 1

# 周波数方向の補間(3 本おきの 144 点 → 432 本)の添字と重み(行列の掛け算より軽い)
_K = np.arange(NCAR)
INTERP_J0 = np.minimum(_K // 3, len(H_GRID) - 1)
INTERP_J1 = np.minimum(INTERP_J0 + 1, len(H_GRID) - 1)
INTERP_WT = np.where(INTERP_J0 == INTERP_J1, 0.0, (_K - H_GRID[INTERP_J0]) / 3.0).astype(np.float32)
# SP 位相 p のときの SP 位置(局所番号)が H_GRID の何番目か
GRID = [slice(p, None, 4) for p in range(4)]
# SP 位相 p の位置のうち両隣があるものについて、左隣・右隣の位置と、SP の中での範囲
_A = [1 if p == 0 else 0 for p in range(4)]
_Z = [35 if p == 3 else 36 for p in range(4)]
LEFT = [slice(p + 4 * a - 1, p + 4 * z - 4, 4) for p, a, z in zip(range(4), _A, _Z)]
RIGHT = [slice(p + 4 * a + 1, p + 4 * z - 2, 4) for p, a, z in zip(range(4), _A, _Z)]
INNER = [slice(a, z) for a, z in zip(_A, _Z)]
PW = 16 / 9                                   # パイロットの電力(データの平均電力は 1)
# チャネル推定の平滑化(新しい SP の重み)。3 通りを並行して計算し、次の SP の予測がいちばん当たるものを使う。
# 止まっていれば小さい値(雑音が減る)、動いていて伝送路が速く変わるときは大きい値が選ばれる
H_ALPHA = np.array([0.2, 0.5, 1.0], np.float32)
SOFT_SCALE = 10.0                             # 対数尤度比 → 8 ビットの値の目盛り
DATA_POS_ARR = np.stack(DATA_POS)             # (4, 384)

PERM = np.load(os.path.join(os.path.dirname(os.path.abspath(__file__)), "freq_deint_perm_seg0.npy"))


class OneSegRx2:
    def __init__(self, B=16, gi=None, verbose=True, log=print, on_params=None):
        """gi: ガードインターバル 1/n の n(None なら自動)。on_params: 放送の設定が決まったときに呼ぶ関数"""
        self.B = B
        self.on_params = on_params
        self.params = None         # TMCC から読んだ設定(tmcc.TmccParams)
        self.tmcc_bad = 0
        self.warned = False
        self.verbose = verbose
        self.log = log
        self.gi = gi
        self.stats = dict(frames=0, frame_miss=0, cfo_updates=0, rot_rebuild=0, retry=0)
        self._reset()
        # 後段(セグメント 0 だけ)
        self.cols = np.arange(384)[None, :]
        self.tmcc_bits = []        # 表示用(フレーム同期時の 204 ビット)

    def _reset(self):
        """捕捉からやり直す状態にする"""
        self.acq = Acquisition(gi=self.gi, verbose=self.verbose, log=self.log)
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
        self.Hgrid = np.zeros((len(H_ALPHA), len(H_GRID)), np.complex64)     # 平滑化の 3 通りぶん
        self.h_err = None          # 3 通りそれぞれの予測の誤差
        self.h_sel = len(H_ALPHA) - 1
        self.Hfilled = np.zeros(len(H_GRID), bool)
        self.noise = None          # 雑音の電力(データキャリアの信号と同じ目盛り)
        self.prev_tmcc = None
        self.tmcc_reg = 0          # 直近のビット(新しいものが最下位)
        self.tmcc_n = 0
        self.frame_idx = None
        self.n_sym = 0

    def _set_params(self, prm):
        self.params = prm
        self.delay = prm.interleave * (95 - (5 * np.arange(384)) % 96)
        self.L = int(self.delay.max()) + 1
        # 時間デインターリーブ用。直近 L-1 シンボルの Re/Im の確からしさと、16QAM の境目(どちらも雑音の電力で割った値)
        self.ring = np.zeros((self.L - 1, 384), np.complex64)
        self.ring_th = np.zeros((self.L - 1, 384), np.float32)
        if self.on_params:
            self.on_params(prm)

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
        """サンプルを入れ、(軟判定の値 (n, 384, ビット数) uint8, フレームの先頭のシンボル番号のリスト) を返す"""
        x = np.asarray(x, np.complex64)
        outs, fbs, base = [], [], 0
        if self.state == "acq":
            a = self.acq
            a.buf = np.concatenate([a.buf, x])
            while True:
                ok = a.acquire()
                if ok is None:
                    return np.zeros((0, 384, 2), np.uint8), []
                if ok:
                    break
            # 捕捉が済んだ: バッファー・NCO・窓・SP 位相を引き継ぐ
            self.GI = GI_ALL[a.gi_n]
            self.NSYM = NFFT + self.GI
            self.adv = fft_advance(self.GI)
            self.buf, self.buf_start = a.buf, a.buf_start
            self.cfo_applied = a.cfo
            self.nco_phase = 0.0       # acquire() は続きの入力の先頭で位相 0 になるようにそろえている
            self.win = a.win
            self.sp_phase = a.sp_phase
            self.state = "track"
            x = np.zeros(0, np.complex64)
        self.buf = np.concatenate([self.buf, self._rotate(x)])
        while True:
            r = self._batch()
            if r is None:
                break
            soft, fb = r
            fbs.extend(base + i for i in fb)
            if len(soft):
                base += len(soft)
                outs.append(soft)
            if self.frame_idx is None and self.n_sym > 204 * 10:
                # 捕捉を誤ったらしい(10 フレームぶん待っても同期語が出ない): 捕捉からやり直す
                self.log("[sync] フレーム同期できない → 捕捉からやり直す")
                self.stats["retry"] += 1
                self._reset()
                return np.zeros((0, 384, 2), np.uint8), []
        cut = int(self.win - 2 * self.NSYM - self.buf_start)
        if cut > 0:
            self.buf = self.buf[cut:]
            self.buf_start += cut
        if outs:
            return np.concatenate(outs), fbs
        return np.zeros((0, 384, 2), np.uint8), []

    # ---------- B シンボルまとめて ----------
    def _batch(self):
        B, GI, NSYM = self.B, self.GI, self.NSYM
        w0 = self.win - self.buf_start
        if w0 - (GI - self.adv) - 12 < 0:
            # 捕捉直後でガード先頭の前が足りない: 1 シンボル飛ばす
            self.win += NSYM
            self.sp_phase = (self.sp_phase + 1) % 4
            return np.zeros((0, 384, 2), np.uint8), []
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

        # TMCC ビット(4 本の差動復調の結果を、強さの重みを付けて足す)
        T = X[:, TMCC_LOCAL]
        prevT = np.vstack([self.prev_tmcc[None, :] if self.prev_tmcc is not None else T[:1], T[:-1]])
        v = np.real(T * np.conj(prevT)).sum(1)
        tbits = (v < 0).astype(np.int64)
        first_valid = 0 if self.prev_tmcc is not None else 1
        self.prev_tmcc = T[-1]

        # チャネル推定: 新しい SP で、記号全体の位相の揺れを合わせてから平滑化する
        fb = []
        Hs = np.empty((B, *self.Hgrid.shape), np.complex64)
        Hg = self.Hgrid.copy()
        filled = self.Hfilled.copy()
        ready = bool(filled.all())
        nerr = []
        alpha = H_ALPHA[:, None]
        u = (np.conj(Hg[:, :-1]) * Hg[:, 1:]).sum(1)
        u /= np.maximum(np.abs(u), 1e-20)                  # 隣り合う位置の平均の位相差(ゆっくりしか変わらない)
        uc = np.conj(u)
        for b in range(B):
            q = p[b]
            h = X[b, SP_POS[q]] / PILOT[SP_POS[q]]
            if ready:
                # 位相の基準は隣の位置(別のシンボルで来た SP)から作る。同じ位置どうしで比べると、
                # 4 種類の SP の間の位相差が少しずつずれていっても気づけない
                hc = np.conj(h[INNER[q]])
                c = np.conj((Hg[:, LEFT[q]] @ hc) * u + (Hg[:, RIGHT[q]] @ hc) * uc)
                Hg *= (c / np.maximum(np.abs(c), 1e-20))[:, None]
                g = Hg[:, GRID[q]]                         # Hg の一部を指す(コピーではない)
                e = h - g
                nerr.append(np.einsum("ij,ij->i", e.real, e.real) + np.einsum("ij,ij->i", e.imag, e.imag))
                g += alpha * e
            else:
                Hg[:, GRID[q]] = h
                filled[GRID[q]] = True
                ready = bool(filled.all())
                if ready:
                    u = (np.conj(Hg[:, :-1]) * Hg[:, 1:]).sum(1)
                    u /= np.maximum(np.abs(u), 1e-20)
                    uc = np.conj(u)
            Hs[b] = Hg
        self.Hgrid, self.Hfilled = Hg, filled
        if nerr:
            n1 = np.mean(nerr, axis=0) / 36                # SP 1 本あたり
            self.h_err = n1 if self.h_err is None else 0.8 * self.h_err + 0.2 * n1
            self.h_sel = k = int(np.argmin(self.h_err))
            # 予測の誤差には、新しい SP の雑音と、平滑化した推定値に残る雑音の両方が入っている
            self.noise = float(self.h_err[k]) * PW * (1 - float(H_ALPHA[k]) / 2)
        Hs = Hs[:, self.h_sel]                                  # (B, 144)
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
                    if not self._read_tmcc():
                        continue
                    self.tmcc_bits = [(self.tmcc_reg >> (203 - i)) & 1 for i in range(204)]
                    if self.verbose:
                        self.log(f"[sync] TMCC フレーム同期 (symbol {self.n_sym})")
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
                self._check_tmcc_change()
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
            return np.zeros((0, 384, 2), np.uint8), []
        dp = DATA_POS_ARR[p[sel]]                               # (n, 384)
        rows = np.arange(len(sel))[:, None]
        H = Hf[sel][rows, dp][:, PERM]
        # 軟判定: 弱いキャリアほど 0(不明)に近づくように、等化で割らずに伝送路の共役を掛けて雑音の電力で割る
        g = np.abs(H) ** 2
        nv = (self.noise or 0.0) + 2e-3 * float(g.mean()) + 1e-30   # 雑音 + 信号に比例する誤差(-27dB)
        z = X[sel][rows, dp][:, PERM] * np.conj(H)
        qam16 = self.params.bits == 4
        z *= np.float32(SOFT_SCALE * (4 / np.sqrt(10) if qam16 else 2 * np.sqrt(2)) / nv)
        z = self._time_deint(z, "ring")
        if qam16:
            th = self._time_deint(np.float32(SOFT_SCALE * 0.8 / nv) * g, "ring_th")
            soft = np.stack([z.real, z.imag, np.abs(z.real) - th, np.abs(z.imag) - th], axis=2)
        else:
            soft = np.stack([z.real, z.imag], axis=2)
        return np.clip(np.rint(128 - soft), 0, 255).astype(np.uint8), fb

    def _time_deint(self, x, name):
        """キャリアごとに delay シンボル前の値を取り出す"""
        old = np.concatenate([getattr(self, name), x])
        setattr(self, name, old[len(x):])
        return old[np.arange(len(x))[:, None] + self.L - 1 - self.delay[None, :], self.cols]

    def _reg_bits(self):
        return [(self.tmcc_reg >> (203 - i)) & 1 for i in range(204)]

    def _read_tmcc(self):
        """最初のフレーム同期で TMCC を読み、設定を決める。誤りがあれば次のフレームまで待つ(8 フレームまで)"""
        b = self._reg_bits()
        if not tmcc_parity_ok(b):
            self.tmcc_bad += 1
            if self.tmcc_bad < 8:
                return False
            self.log("[tmcc] 誤りのない TMCC を受けられない。読めた値のまま進む")
        prm = parse_tmcc(b)
        if self.verbose:
            self.log(f"[tmcc] {prm}")
        self._set_params(prm)
        return True

    def _check_tmcc_change(self):
        """受信中に放送の設定が変わったら知らせる(切り替えには対応していない)"""
        if self.warned:
            return
        b = self._reg_bits()
        if tmcc_parity_ok(b) and parse_tmcc(b) != self.params:
            self.warned = True
            self.log(f"[tmcc] 放送の設定が変わった: {parse_tmcc(b)}。受信をやり直してください")
