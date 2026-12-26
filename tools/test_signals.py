#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 tomolab
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License as published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version. See the LICENSE file for details.
"""いろいろな放送の設定の試験信号を作って受信し、元の TS と 1 バイトずつ比べる(電波も Airspy も使わない)。

  python3 tools/test_signals.py            # 主な組み合わせ
  python3 tools/test_signals.py --all      # GI × 符号化率 × 時間インターリーブ × 変調のすべて
  python3 tools/test_signals.py --cpp      # C++ 版(cpp/oneseg_rx)を試す。--all と一緒に使える
"""
import itertools, os, subprocess, sys, tempfile
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
CPP = "--cpp" in sys.argv
REC = [os.path.join(HERE, "..", "cpp", "oneseg_rx")] if CPP else [sys.executable, "-I", os.path.join(HERE, "..", "oneseg_record.py")]
GEN = os.path.join(HERE, "gen_test_signal.py")
GIS, RATES, ILS = ["1/4", "1/8", "1/16", "1/32"], ["1/2", "2/3", "3/4", "5/6", "7/8"], [0, 1, 2, 4]


def run(gi="1/8", rate="2/3", il=4, mod="QPSK", bw=6, raw=False, u8=False, extra=()):
    """(合ったか, 説明)"""
    if mod == "16QAM" and rate in ("5/6", "7/8"):
        extra = ("--snr", "30", *extra)       # 雑音に弱い設定(既定の 20dB では訂正しきれないことがある)
    with tempfile.TemporaryDirectory() as d:
        sig, ts, out = (os.path.join(d, n) for n in ("sig", "in.ts", "out.ts"))
        subprocess.run([sys.executable, "-I", GEN, "--gi", gi, "--rate", rate, "--interleave", str(il), "--mod", mod,
                        "--bandwidth", str(bw), "--ts", ts, "-o", sig, *(["--raw"] if raw else ["--u8"] if u8 else []), *extra],
                       check=True, capture_output=True)
        fs = 512e6 * bw / 6 / 126
        inp = ["--raw-file", sig] if raw else ["--u8-file", sig] if u8 else ["--iq-file", sig, "--iq-rate", repr(fs)]
        try:
            r = subprocess.run([*REC, "--freq", "500e6", "--bandwidth", str(bw), *inp, "-o", out],
                               capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            return False, "時間切れ"
        tmcc = [l for l in r.stderr.splitlines() if l.startswith(("[tmcc]", "[acq] GI"))]
        if r.returncode or not os.path.exists(out):
            return False, f"受信できず {tmcc} {r.stderr.strip().splitlines()[-1:]}"
        src = np.fromfile(ts, np.uint8).reshape(-1, 188)
        rx = np.fromfile(out, np.uint8)
        rx = rx[:len(rx) // 188 * 188].reshape(-1, 188)
        # 番号(4〜7 バイト目)で元のパケットと対応させる。受信開始直後の、デインターリーバーが埋まるまでは数えない
        no = (rx[:, 4:8].astype(np.int64) * [1 << 24, 1 << 16, 1 << 8, 1]).sum(1)
        good = np.array([k < len(src) and bool((rx[i] == src[k]).all()) for i, k in enumerate(no)], bool)
        if not good.any():
            return False, f"正しいパケットなし(出力 {len(rx)})"
        i0 = int(np.argmax(good))
        n = len(rx) - i0
        # 信号が終わる境目(その後は雑音)にかかる最後の約 2 シンボルぶんは判定に使わない
        per_frame = len(src) / 12
        body = no[i0:][no[i0:] < no[good].max() - int(np.ceil(per_frame * 2 / 204)) - 1]
        lost = int(body[-1] - body[0] + 1 - len(body)) if len(body) else -1
        ok = bool(good[i0:].all()) and lost == 0 and n > 5 * per_frame
        return ok, f"{int(good[i0:].sum())}/{n} パケット一致(元 {len(src)})、抜け {lost}"


def main():
    if "--all" in sys.argv:
        cases = [dict(gi=g, rate=r, il=i, mod=m) for m, g, r, i in itertools.product(["QPSK", "16QAM"], GIS, RATES, ILS)]
    else:
        cases = ([dict(gi=g) for g in GIS] + [dict(rate=r) for r in RATES] + [dict(il=i) for i in ILS]
                 + [dict(gi="1/16", rate="1/2", il=2), dict(mod="16QAM", rate="1/2")]
                 + [dict(bw=b, raw=w) for b in (6, 7, 8) for w in (False, True)]
                 + [dict(gi="1/16", bw=8, raw=True)]
                 + [dict(bw=b, u8=True) for b in (6, 7, 8)]
                 # 弱い信号(軟判定でないと受からない)
                 + [dict(extra=("--snr", "7")), dict(mod="16QAM", rate="1/2", extra=("--snr", "10"))]
                 + [dict(extra=("--snr", "12", "--echo", "0.7", "--echo-us", "100"))]
                 + [dict(u8=True, extra=("--ppm", p)) for p in ("20", "-20")])
    bad = 0
    for c in cases:
        ok, msg = run(**c)
        bad += not ok
        print("OK " if ok else "NG ", " ".join(f"{k}={v}" for k, v in c.items()), "|", msg, flush=True)
    print(f"{len(cases)} 通り中 {len(cases) - bad} 通り成功")
    sys.exit(bool(bad))


if __name__ == "__main__":
    main()
