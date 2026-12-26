#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 tomolab
"""README の処理の流れの図(docs/pipeline.svg、docs/pipeline.en.svg)を作る。

  python3 tools/gen_pipeline_svg.py
"""
import os
from html import escape

W, X, PW = 880, 30, 820
FONT = "'Hiragino Sans','Noto Sans CJK JP','Noto Sans JP','Yu Gothic',Meiryo,'Segoe UI',Helvetica,Arial,sans-serif"
# (見出し, 補足, 色, [処理の箱(改行は |)], 次へ渡すデータ)
JA = ("Airspy Mini から TS までの処理の流れ", [
    ("Airspy Mini", "libairspy から直接読む", "#5b6472", [], "実数 int16、6 Msps"),
    ("前段", "GNU Radio。狭い帯域だけを取り出す(数値は 6MHz 幅の場合)", "#1f6feb",
     ["fs/4 ずらす", "1/3 に間引く|(2 Msps)", "32/63 に変換|(1.016 Msps)"], "複素、1.016 Msps"),
    ("OFDM 受信", "numpy。セグメント 0 だけを処理。放送の設定は自動で判別", "#b35900",
     ["同期|(GI を判別)", "1024 点 FFT", "TMCC で|設定を判別", "チャネル|推定", "軟判定", "デインター|リーブ"], "ビットごとの確からしさ"),
    ("誤り訂正", "ビタビは GNU Radio、RS は gr-isdbt、ほかは numpy", "#1a7f37",
     ["ビットデイン|ターリーブ", "ビタビ復号|(軟判定)", "バイトデイン|ターリーブ", "エネルギー|逆拡散", "RS 復号"], "188 バイトのパケット"),
    ("TS ファイル", "映像 H.264、音声 HE-AAC、字幕", "#5b6472", [], None)])
EN = ("Processing flow from the Airspy Mini to the TS file", [
    ("Airspy Mini", "read directly through libairspy", "#5b6472", [], "real int16, 6 Msps"),
    ("Front end", "GNU Radio: extracts only the narrow band (figures for 6 MHz channels)", "#1f6feb",
     ["Shift by fs/4", "Decimate by 3|(2 Msps)", "Resample 32/63|(1.016 Msps)"], "complex, 1.016 Msps"),
    ("OFDM receiver", "numpy: segment 0 only, broadcast settings detected automatically", "#b35900",
     ["Sync|(detects GI)", "1024-point|FFT", "TMCC|(settings)", "Channel|estimation", "Soft|decision", "Deinterleaver"], "soft bits (certainty of each bit)"),
    ("Error correction", "Viterbi: GNU Radio, RS: gr-isdbt, the rest: numpy", "#1a7f37",
     ["Bit|deinterleaver", "Viterbi|(soft)", "Byte|deinterleaver", "Energy|descrambler", "RS decoder"], "188-byte packets"),
    ("TS file", "H.264 video, HE-AAC audio, captions", "#5b6472", [], None)])


def make(title, stages, path):
    o, y = [], 24
    for name, sub, col, steps, out in stages:
        h = 122 if steps else 50
        o.append(f'<rect x="{X}" y="{y}" width="{PW}" height="{h}" rx="8" fill="#fff" stroke="{col}" stroke-width="1.5"/>')
        o.append(f'<text x="{X+18}" y="{y+31}"><tspan font-size="18" font-weight="700" fill="{col}">{escape(name)}</tspan>'
                 f'<tspan dx="14" font-size="14" fill="#57606a">{escape(sub)}</tspan></text>')
        if steps:
            gap, n = 24, len(steps)
            w = (PW - 36 - gap * (n - 1)) / n
            for i, s in enumerate(steps):
                bx, by, bh = X + 18 + i * (w + gap), y + 48, 56
                o.append(f'<rect x="{bx:.1f}" y="{by}" width="{w:.1f}" height="{bh}" rx="5" fill="{col}" fill-opacity="0.1"/>')
                ls = s.split("|")
                for j, t in enumerate(ls):
                    ty = by + bh / 2 + 5 + (j - (len(ls) - 1) / 2) * 19
                    o.append(f'<text x="{bx+w/2:.1f}" y="{ty:.1f}" font-size="14" text-anchor="middle" fill="#1f2328">{escape(t)}</text>')
                if i < n - 1:
                    ax, ay = bx + w + 4, by + bh / 2
                    o.append(f'<path d="M{ax:.1f} {ay}h{gap-8}m-5 -4l5 4l-5 4" fill="none" stroke="{col}" stroke-width="1.5"/>')
        y += h
        if out:
            o.append(f'<path d="M{W/2} {y+4}v32m-6 -7l6 7l6 -7" fill="none" stroke="#57606a" stroke-width="2"/>')
            o.append(f'<text x="{W/2+16}" y="{y+25}" font-size="14" fill="#1f2328">{escape(out)}</text>')
            y += 40
    H = y + 24
    with open(path, "w", encoding="utf-8") as f:
        f.write(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" '
                f'font-family="{FONT}">\n<title>{escape(title)}</title>\n'
                f'<rect width="{W}" height="{H}" rx="10" fill="#f6f8fa"/>\n' + "\n".join(o) + "\n</svg>\n")


docs = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs")
make(*JA, os.path.join(docs, "pipeline.svg"))
make(*EN, os.path.join(docs, "pipeline.en.svg"))
