#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 tomolab
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License as published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version. See the LICENSE file for details.
"""TS の簡易検査: パケット数、同期バイト不正、TEI(誤り訂正できなかったパケット)、
連続性カウンタ(CC)の飛び、大きさ。

  python3 tools/tscheck.py out.ts [...]
"""
import sys

for f in sys.argv[1:]:
    d = open(f, "rb").read()
    n = len(d) // 188
    bad = tei = jumps = 0
    last = {}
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
        if pid == 0x1fff or not afc & 1:      # ヌルパケットとペイロードなしは数えない
            continue
        if pid in last and cc != (last[pid] + 1) & 15 and cc != last[pid]:
            jumps += 1
        last[pid] = cc
    print(f"{f}: packets {n} sync_bad {bad} TEI {tei} CC_jumps {jumps} size {len(d) // 1024}KB")
