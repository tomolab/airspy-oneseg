#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 tomolab
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License as published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version. See the LICENSE file for details.
"""TS の簡易検査: パケット数、欠けたパケット数、同期バイト不正、TEI、連続性カウンタ(CC)の飛び、大きさ。

oneseg_rx は、誤り訂正しきれなかったパケットを印(TEI)を付けずに捨てる。そのため TEI は受信の良し悪しの
目安にならない。欠けた数(lost)は、放送の時刻情報(PCR)の進みと 1 フレームのパケット数から計算する。
受信したままの TS で使うこと。局を取り出したりヌルパケットを除いたりした TS では、除いた分も lost に数えてしまう。
日本以外の設定の放送では --gi と --tsp(1 フレームのパケット数。QPSK 2/3 なら 64)を指定する。

  python3 tools/tscheck.py out.ts [...]
"""
import argparse

ap = argparse.ArgumentParser(description="TS の簡易検査")
ap.add_argument("files", nargs="+")
ap.add_argument("--gi", type=int, default=8, help="ガードインターバル 1/n の n(既定 8)")
ap.add_argument("--tsp", type=int, default=64, help="1 フレームのパケット数(既定 64: QPSK 2/3)")
ap.add_argument("--bandwidth", type=int, default=6, help="チャンネルの幅 [MHz]")
a = ap.parse_args()
FS = 512e6 / 504 * a.bandwidth / 6
RATE = a.tsp * FS / (204 * (1024 + 1024 // a.gi))      # パケット/秒

for f in a.files:
    d = open(f, "rb").read()
    n = len(d) // 188
    bad = tei = jumps = 0
    last = {}
    first_pcr = last_pcr = None
    for i in range(n):
        p = d[i * 188:(i + 1) * 188]
        if p[0] != 0x47:
            bad += 1
            continue
        if p[1] & 0x80:
            tei += 1
            continue
        pid = ((p[1] & 0x1f) << 8) | p[2]
        afc = (p[3] >> 4) & 3
        cc = p[3] & 15
        if afc & 2 and p[4] >= 7 and p[5] & 16:
            t = ((p[6] << 25) | (p[7] << 17) | (p[8] << 9) | (p[9] << 1) | (p[10] >> 7)) / 90000
            if first_pcr is None:
                first_pcr = (i, t, pid)
            if pid == first_pcr[2]:
                last_pcr = (i, t)
        if pid == 0x1fff or not afc & 1:      # ヌルパケットとペイロードなしは数えない
            continue
        if pid in last and cc != (last[pid] + 1) & 15 and cc != last[pid]:
            jumps += 1
        last[pid] = cc
    lost = "?"
    if last_pcr and last_pcr[0] > first_pcr[0]:
        lost = round((last_pcr[1] - first_pcr[1]) % (2 ** 33 / 90000) * RATE) - (last_pcr[0] - first_pcr[0])
    print(f"{f}: packets {n} lost {lost} sync_bad {bad} TEI {tei} CC_jumps {jumps} size {len(d) // 1024}KB")
