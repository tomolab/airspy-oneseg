#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 tomolab
"""docs/DEMODULATION.md の図(docs/fig_*.svg と docs/fig_*.en.svg)を作る。

  python3 tools/gen_demod_figs.py
"""
import os
import random
from html import escape

FONT = "'Hiragino Sans','Noto Sans CJK JP','Noto Sans JP','Yu Gothic',Meiryo,'Segoe UI',Helvetica,Arial,sans-serif"
INK, SUB, BLUE, ORANGE, GREEN, RED, GRAY = "#1f2328", "#57606a", "#1f6feb", "#b35900", "#1a7f37", "#cf222e", "#d0d7de"
DOCS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs")


class Fig:
    def __init__(self, w, h, title):
        self.w, self.h, self.title, self.o = w, h, title, []

    def text(self, x, y, s, size=14, col=INK, anchor="start", bold=False):
        self.o.append(f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{col}" text-anchor="{anchor}"'
                      + (' font-weight="700"' if bold else "") + f'>{escape(s)}</text>')

    def rect(self, x, y, w, h, fill="#fff", stroke="none", op=1, rx=0, sw=1.5):
        self.o.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{rx}" fill="{fill}" '
                      f'fill-opacity="{op}" stroke="{stroke}" stroke-width="{sw}"/>')

    def line(self, x1, y1, x2, y2, col=SUB, w=1.5, dash=""):
        self.o.append(f'<path d="M{x1:.1f} {y1:.1f}L{x2:.1f} {y2:.1f}" stroke="{col}" stroke-width="{w}" fill="none"'
                      + (f' stroke-dasharray="{dash}"' if dash else "") + "/>")

    def arrow(self, x1, y1, x2, y2, col=SUB, w=1.8):
        d = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
        ux, uy = (x2 - x1) / d, (y2 - y1) / d
        self.line(x1, y1, x2, y2, col, w)
        a = (x2 - 8 * ux - 4.5 * uy, y2 - 8 * uy + 4.5 * ux)
        b = (x2 - 8 * ux + 4.5 * uy, y2 - 8 * uy - 4.5 * ux)
        self.o.append(f'<path d="M{a[0]:.1f} {a[1]:.1f}L{x2:.1f} {y2:.1f}L{b[0]:.1f} {b[1]:.1f}" stroke="{col}" '
                      f'stroke-width="{w}" fill="none"/>')

    def dot(self, x, y, r, col, op=1, stroke="none"):
        self.o.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{col}" fill-opacity="{op}" stroke="{stroke}"/>')

    def save(self, name):
        with open(os.path.join(DOCS, name), "w", encoding="utf-8") as f:
            f.write(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" width="{self.w}" '
                    f'height="{self.h}" role="img" font-family="{FONT}">\n<title>{escape(self.title)}</title>\n'
                    f'<rect width="{self.w}" height="{self.h}" rx="10" fill="#f6f8fa"/>\n' + "\n".join(self.o) + "\n</svg>\n")


def flow(en):
    T = [("RS 符号を付ける", "RS 復号", "Add RS code", "RS decoding", "12"),
         ("エネルギー拡散", "エネルギー逆拡散", "Energy dispersal", "Undo energy dispersal", "11"),
         ("バイトインターリーブ", "バイトデインターリーブ", "Byte interleaving", "Byte deinterleaving", "10"),
         ("畳み込み符号化", "ビタビ復号", "Convolutional coding", "Viterbi decoding", "8, 9"),
         ("ビットを信号点に割り当て", "軟判定", "Map bits to points", "Soft decision", "6"),
         ("時間・周波数の並べ替え", "並べ替えを戻す", "Time / freq. interleaving", "Undo interleaving", "7"),
         ("パイロット・TMCC を加える", "伝送路の推定・TMCC の読み取り", "Add pilots and TMCC", "Channel estimate, read TMCC", "4, 5"),
         ("逆 FFT、ガードを付ける", "同期、ガードを外して FFT", "Inverse FFT, add guard", "Sync, remove guard, FFT", "2, 3")]
    f = Fig(880, 640, "Transmitter and receiver mirror each other" if en else "送信側の処理と、それを逆の順に戻す受信側の処理")
    f.text(210, 38, "Transmitter (broadcaster)" if en else "送信側(放送局)", 17, BLUE, "middle", True)
    f.text(670, 38, "Receiver (this tool)" if en else "受信側(このツール)", 17, GREEN, "middle", True)
    f.text(210, 64, "TS packets" if en else "TS のパケット", 14, SUB, "middle")
    f.text(670, 64, "TS packets" if en else "TS のパケット", 14, SUB, "middle")
    for i, t in enumerate(T):
        y = 90 + i * 58
        f.rect(70, y, 280, 38, BLUE, op=0.1, rx=5)
        f.rect(530, y, 280, 38, GREEN, op=0.1, rx=5)
        f.text(210, y + 24, t[2] if en else t[0], 14, INK, "middle")
        f.text(670, y + 24, t[3] if en else t[1], 14, INK, "middle")
        f.line(358, y + 19, 522, y + 19, GRAY, 1.5, "4 4")
        f.rect(395, y + 7, 90, 24, "#f6f8fa")
        f.text(440, y + 24, ("step " if en else "手順 ") + t[4].replace(", ", "・" if not en else ", "), 13, SUB, "middle")
        f.arrow(210, y - 18, 210, y - 3, BLUE)
        f.arrow(670, y - 3, 670, y - 18, GREEN)
    y = 90 + 8 * 58
    f.arrow(210, y - 18, 210, y + 20, BLUE)
    f.arrow(670, y + 20, 670, y - 18, GREEN)
    f.rect(70, y + 24, 740, 40, ORANGE, op=0.12, rx=5)
    f.text(440, y + 49, "Radio channel: noise, echoes, frequency offset   (step 1 picks out the band)" if en
           else "電波の通り道: 雑音、反射波、周波数のずれ(手順 1 で必要な帯域だけを取り出す)", 14, INK, "middle")
    return f


def guard(en):
    f = Fig(880, 330, "Guard interval correlation" if en else "ガードインターバルの相関で、シンボルの境目を見つける")
    x0, G, N = 40, 60, 330
    for s in range(2):
        x = x0 + s * (G + N)
        f.rect(x, 50, G, 46, ORANGE, "#fff", 0.35)
        f.rect(x + G, 50, N, 46, BLUE, "#fff", 0.12)
        f.rect(x + G + N - G, 50, G, 46, ORANGE, "#fff", 0.35)
        f.text(x + G / 2, 78, "guard" if en else "ガード", 13, INK, "middle")
        f.text(x + G + (N - G) / 2, 78, "useful symbol" if en else "有効シンボル", 13, INK, "middle")
        f.o.append(f'<path d="M{x+G+N-G/2} 46C{x+G+N-G/2} 12 {x+G/2} 12 {x+G/2} 42" stroke="{ORANGE}" stroke-width="1.8" fill="none"/>')
        f.o.append(f'<path d="M{x+G/2-4.5} 34L{x+G/2} 42L{x+G/2+4.5} 34" stroke="{ORANGE}" stroke-width="1.8" fill="none"/>')
        f.text(x + G + N / 2 - G / 2, 38, "copy" if en else "同じ波形の写し", 13, ORANGE, "middle")
    f.text(40, 142, "|P(n)|: how well a stretch of length G matches the stretch N samples later" if en
           else "|P(n)|: 長さ G の区間と、N サンプル後の区間がどれだけ似ているか", 14)
    base = 270
    f.line(x0, base, x0 + 2 * (G + N) + 20, base, SUB)
    pts = []
    for i in range(0, 2 * (G + N) + 1, 2):
        d = min(abs(i - c) for c in (0, G + N, 2 * (G + N)))
        pts.append((x0 + i, base - max(0, 1 - d / G) * 100 - 3 - 2 * ((i * 7919) % 13) / 13))
    f.o.append(f'<path d="M' + "L".join(f"{x:.1f} {y:.1f}" for x, y in pts) + f'" stroke="{BLUE}" stroke-width="2" fill="none"/>')
    for c in (0, G + N):
        f.line(x0 + c, 156, x0 + c, base, RED, 1.3, "5 4")
        f.text(x0 + c + 8, base + 22, "start of a symbol" if en else "シンボルの先頭", 13, RED)
    for i, t in enumerate(("The phase of P at the peak", "gives the frequency offset") if en
                          else ("山の頂上での P の位相から、", "周波数のずれが分かる")):
        f.text(x0 + G + N + 80, 190 + 20 * i, t, 13, SUB)
    f.text(40, 315, "N = 1024 samples, G = 128 samples (the guard is drawn wider than it is)" if en
           else "N = 1024 サンプル、G = 128 サンプル(図ではガードを実際より長く描いています)", 12, SUB)
    return f


def pilots(en):
    f = Fig(880, 360, "Scattered pilot positions" if en else "SP(分散パイロット)の位置")
    x0, y0, dx, dy = 130, 70, 19.5, 26
    f.text(x0, 32, "Carrier number k →" if en else "キャリア番号 k →", 14)
    f.text(24, 54, "Symbol l ↓" if en else "シンボル l ↓", 14)
    for k in range(0, 37, 3):
        f.text(x0 + k * dx, 54, str(k), 12, SUB, "middle")
    for l in range(8):
        f.text(100, y0 + l * dy + 5, str(l), 12, SUB, "middle")
        for k in range(37):
            sp = k % 12 == 3 * (l % 4)
            f.dot(x0 + k * dx, y0 + l * dy, 7 if sp else 4, ORANGE if sp else "#8c959f", 1 if sp else 0.35)
    y = y0 + 8 * dy + 22
    f.text(24, y + 5, "4 symbols" if en else "4 シンボルで", 13)
    for k in range(37):
        on = k % 3 == 0
        f.dot(x0 + k * dx, y, 7 if on else 4, GREEN if on else "#fff", 1, "none" if on else "#8c959f")
    f.dot(134, 330, 7, ORANGE)
    f.text(148, 335, "SP: known value" if en else "SP(値が決まっている)", 13)
    f.dot(320, 330, 4, "#8c959f", 0.5)
    f.text(332, 335, "data etc." if en else "データなど", 13)
    f.dot(430, 330, 7, GREEN)
    f.text(444, 335, "every third carrier is known; the rest are interpolated" if en
           else "3 本おきに特性が分かる。間は補間で埋める", 13)
    return f


def soft(en):
    f = Fig(880, 440, "Soft decision for QPSK" if en else "QPSK の軟判定: 強いキャリアと弱いキャリア")
    rnd = random.Random(3)
    for p, (name, sd, col) in enumerate(((("Strong carrier" if en else "強いキャリア"), 0.16, GREEN),
                                         (("Weak carrier" if en else "弱いキャリア"), 0.55, RED))):
        cx, cy, u = 230 + p * 420, 190, 82
        f.text(cx, 34, name, 16, col, "middle", True)
        f.text(cx, 56, ("noise is small compared with the signal" if p == 0 else "noise is as large as the signal") if en
               else ("信号に比べて雑音が小さい" if p == 0 else "雑音が信号と同じくらい大きい"), 13, SUB, "middle")
        f.rect(cx - 125, cy - 115, 250, 230, "#fff", GRAY, rx=4)
        f.line(cx - 125, cy, cx + 125, cy, GRAY)
        f.line(cx, cy - 115, cx, cy + 115, GRAY)
        for i in range(160):
            a, b = rnd.choice((-1, 1)), rnd.choice((-1, 1))
            x, y = cx + u * (a * 0.8 + rnd.gauss(0, sd)), cy - u * (b * 0.8 + rnd.gauss(0, sd))
            if abs(x - cx) < 121 and abs(y - cy) < 111:
                f.dot(x, y, 2.6, BLUE, 0.45)
        px = cx + u * 0.35
        f.dot(px, cy - u * 0.8, 6, "none", 1, INK)
        f.text(px, cy - u * 0.8 - 12, "Y", 14, INK, "middle", True)
        y = 340
        f.text(cx - 125, y - 10, "Value for bit b0 of the same point Y" if en else "同じ点 Y の、ビット b0 の値", 13)
        for i in range(50):
            t = i / 49
            f.rect(cx - 125 + i * 5, y, 5.2, 16, BLUE if t < 0.5 else ORANGE, op=0.06 + 0.75 * abs(2 * t - 1))
        v = 0.06 if p == 0 else 0.42
        f.line(cx - 125 + 250 * v, y - 5, cx - 125 + 250 * v, y + 21, INK, 3)
        for t, s in ((0, "0"), (0.5, "128"), (1, "255")):
            f.text(cx - 125 + 250 * t, y + 38, s, 12, SUB, "middle")
        f.text(cx, y + 62, ("almost certainly 0" if p == 0 else "perhaps 0, but not reliable") if en
               else ("ほぼ確かに 0" if p == 0 else "0 かもしれないが、当てにならない"), 14, col, "middle", True)
    f.text(440, 428, "Hard decision would treat both simply as 0" if en else "硬判定では、どちらも同じ「0」になってしまう", 13, SUB, "middle")
    return f


def interleave(en):
    f = Fig(880, 390, "Time deinterleaving spreads a burst of errors" if en else "時間デインターリーブで、まとまった乱れが散らばる")
    W, H, SPAN, n = 340, 250, 560, 64
    for p in range(2):
        x0, y0 = 60 + p * 430, 70
        f.text(x0 + W / 2, 36, (("Received: a short burst" if p == 0 else "After deinterleaving: spread out") if en
                                else ("受信したまま: 短いあいだに集中した乱れ" if p == 0 else "並べ替えを戻したあと: 散らばる")), 15,
               RED if p == 0 else GREEN, "middle", True)
        f.rect(x0, y0, W, H, "#fff", GRAY)
        for i in range(n):
            c = i * 6 + 1                                  # 384 本のうち 64 本を描く
            d = 4 * (95 - (5 * c) % 96) if p else 0
            f.rect(x0 + (60 + d) * W / SPAN, y0 + i * H / n + 0.4, 40 * W / SPAN, H / n - 0.8, RED, op=0.75)
        f.text(x0 + W / 2, y0 + H + 24, "time (symbols) →" if en else "時間(シンボル)→", 13, SUB, "middle")
        f.o.append(f'<text transform="translate({x0-14} {y0+H/2}) rotate(-90)" font-size="13" fill="{SUB}" text-anchor="middle">'
                   + ("carrier" if en else "キャリア") + "</text>")
    f.arrow(410, 195, 450, 195, SUB, 2.2)
    f.text(440, 376, "A 40-symbol burst (about 45 ms), I = 4. One in six of the 384 carriers is drawn" if en
           else "40 シンボル(約 45 ミリ秒)の乱れ、I = 4 の例。384 本のうち 6 本に 1 本を描いています", 13, SUB, "middle")
    return f


def window(en):
    f = Fig(880, 270, "Overlapping Viterbi windows" if en else "ビタビ復号の窓の重ね方")
    K, O, x0 = 200, 34, 90
    f.text(40, 34, "The stream is decoded in overlapping windows; only the middle of each is used" if en
           else "長い信号を、前後に重ねた窓に切って復号し、まん中だけを使う", 15, INK, "start", True)
    for i in range(3):
        x, y = x0 + i * K, 60 + i * 44
        f.rect(x - O, y, O, 30, RED, "#fff", 0.25)
        f.rect(x, y, K, 30, GREEN, "#fff", 0.3)
        f.rect(x + K, y, O, 30, RED, "#fff", 0.25)
        f.text(x + K / 2, y + 20, ("window %d" if en else "窓 %d") % (i + 1), 13, INK, "middle")
        for e in (x, x + K):
            f.line(e, y + 30, e, 200, GRAY, 1.2, "4 4")
    f.rect(x0, 200, 3 * K, 24, GREEN, "#fff", 0.55)
    f.text(x0 + 1.5 * K, 217, "decoded bits, joined" if en else "つなぎ合わせた復号結果", 13, INK, "middle")
    f.rect(90, 240, 14, 14, GREEN, op=0.3)
    f.text(110, 252, "used: 2016 bits" if en else "使う部分 2016 ビット", 13)
    f.rect(290, 240, 14, 14, RED, op=0.25)
    f.text(310, 252, "discarded: 144 bits on each side (not enough context, more errors)" if en
           else "捨てる部分 前後 144 ビットずつ(前後の情報が足りず、誤りやすい)", 13)
    return f


for name, fn in (("flow", flow), ("guard", guard), ("pilots", pilots), ("soft", soft), ("interleave", interleave), ("window", window)):
    fn(False).save(f"fig_{name}.svg")
    fn(True).save(f"fig_{name}.en.svg")
