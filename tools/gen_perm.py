#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 tomolab
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License as published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version. See the LICENSE file for details.
"""airspy_oneseg/freq_deint_perm_seg0.npy(セグメント 0 の周波数デインターリーブの並べ替え表)を作り直す。

gr-isdbt の frequency_deinterleaver(部分受信あり、モード 3)に番号を流して、出てきた順番を取り出す。

  python3 tools/gen_perm.py            # 作って既存の表と比べる
  python3 tools/gen_perm.py --write    # 書き込む
"""
import os, sys
import numpy as np
from gnuradio import gr, blocks, isdbt

V = 13 * 384
x = np.zeros((4, V), np.complex64)
x[:, :384] = np.arange(384) + 1
tb = gr.top_block()
snk = blocks.vector_sink_c(V)
tb.connect(blocks.vector_source_c(x.ravel(), False, V), isdbt.frequency_deinterleaver(True, 3), snk)
tb.run()
perm = np.array(snk.data()).reshape(-1, V)[0, :384].real.astype(np.int64) - 1
assert sorted(perm) == list(range(384))
path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "airspy_oneseg", "freq_deint_perm_seg0.npy")
if "--write" in sys.argv:
    np.save(path, perm)
    print("書き込みました:", os.path.normpath(path))
else:
    old = np.load(path)
    print("既存の表と同じ" if np.array_equal(old, perm) else "既存の表と違います")
