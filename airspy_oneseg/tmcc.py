# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 tomolab
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License as published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version. See the LICENSE file for details.
"""TMCC(204 ビット)の誤り検査と、階層 A の設定の読み取り。モード 3 用。"""
from dataclasses import dataclass

# 差集合巡回符号 (273,191) を短縮した (184,102) の生成多項式。B20〜B121 が情報、B122〜B203 がパリティ
_G = sum(1 << e for e in (82, 77, 76, 71, 67, 66, 56, 52, 48, 40, 36, 34, 24, 22, 18, 10, 4, 0))
MODS = {0: "DQPSK", 1: "QPSK", 2: "16QAM", 3: "64QAM"}
RATES = {0: "1/2", 1: "2/3", 2: "3/4", 3: "5/6", 4: "7/8"}
INTERLEAVE = {0: 0, 1: 1, 2: 2, 3: 4}          # モード 3 での時間インターリーブ I


def tmcc_remainder(bits):
    """bits(先頭が最高次)を生成多項式で割った余り"""
    r = 0
    for b in bits:
        r = (r << 1) | b
        if r >> 82:
            r ^= _G
    return r


def tmcc_parity(info):
    """情報 102 ビット → パリティ 82 ビット"""
    r = tmcc_remainder(list(info) + [0] * 82)
    return [(r >> (81 - i)) & 1 for i in range(82)]


def tmcc_parity_ok(b):
    return tmcc_remainder(b[20:204]) == 0


@dataclass(frozen=True)
class TmccParams:
    partial: int       # 部分受信(ワンセグ)があるか
    mod: int           # 変調の番号
    rate: int          # 符号化率の番号(gr-isdbt の viterbi_decoder と同じ)
    il: int            # 時間インターリーブの番号
    segments: int      # 階層 A のセグメント数

    @property
    def bits(self):
        return {1: 2, 2: 4}.get(self.mod, 2)

    @property
    def interleave(self):
        return INTERLEAVE.get(self.il, 4)

    def unsupported(self):
        """受信できない設定なら理由を返す"""
        if not self.partial or self.segments != 1:
            return "この放送には部分受信(ワンセグ)がありません"
        if self.mod not in (1, 2):
            return f"変調 {MODS.get(self.mod, self.mod)} には対応していません"
        if self.rate not in RATES or self.il not in INTERLEAVE:
            return "TMCC の値が不正です"
        return None

    def __str__(self):
        return (f"partial={self.partial} layerA: {MODS.get(self.mod, '?')} {RATES.get(self.rate, '?')} "
                f"I={INTERLEAVE.get(self.il, '?')} seg={self.segments}")


def parse_tmcc(b):
    def v(a, n):
        x = 0
        for i in range(a, a + n):
            x = (x << 1) | int(b[i])
        return x
    return TmccParams(v(27, 1), v(28, 3), v(31, 3), v(34, 3), v(37, 4))
