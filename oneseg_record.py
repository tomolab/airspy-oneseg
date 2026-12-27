#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 tomolab
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License as published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version. See the LICENSE file for details.
"""Airspy Mini(または RTL-SDR)でワンセグ(ISDB-T 部分受信、セグメント 0)を受信し、TS に保存する。

  python3 oneseg_record.py --serial 0x0123456789abcdef --ch 27 --seconds 60 -o ch27.ts

流れ:
  libairspy(実数 int16、6 Msps)→ fs/4 ずらして 1/3 に間引く(2 Msps)→ 32/63 に変換(1.016 Msps)
  → OneSegRx2(1024 点 FFT でセグメント 0 だけを同期・チャネル推定・TMCC 同期・デインターリーブ・軟判定)
  → SoftFramer(ビットデインターリーブ・デパンクチャ)→ GNU Radio の軟判定ビタビ(fec.cc_decoder)
  → Packetizer(バイトデインターリーブ・エネルギー逆拡散)→ gr-isdbt の reed_solomon_dec_isdbt → TS

- ガードインターバル・変調・符号化率・時間インターリーブは自動で判別する
- Airspy はシリアル番号で開く(airspy_open_sn)。番号を省くことはできない
- ONESEG_PROTECT_SERIALS(カンマ区切り)に書いたシリアルは開かない
- --source rtlsdr で RTL-SDR を使う(複素 uint8、2.03 Msps → 1/2 → 1.016 Msps)。水晶のずれは放送波で測って補正する
- --raw-file / --iq-file / --u8-file で、受信機 の代わりにファイルを読む(試験用)
"""
import os
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")  # numpy でスレッドを増やさない
import argparse, queue, resource, signal, sys, threading, time
from fractions import Fraction
import numpy as np
from gnuradio import gr, blocks, fec, filter as gr_filter
from gnuradio.fft import window as gr_window
from gnuradio import isdbt

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "airspy_oneseg"))
from oneseg_rx import Acquisition
from oneseg_rx2 import OneSegRx2
from oneseg_soft import SoftFramer, Packetizer, VIT_KEEP, VIT_OVERLAP, VIT_WINDOW

MIN_CHUNK = 8 * 1152           # まとめて処理する最小の長さ(約 9ms)
CH_BASE = {"jp": (13, 62), "americas": (14, 69)}   # 473.142857 MHz のチャンネル番号と、最後の番号
SETTLE_S = 0.5                 # 受信開始直後のこの秒数は捨てる

ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("--serial",
                help="受信機のシリアル番号。Airspy は 16 進で必須(環境変数 ONESEG_SERIAL でもよい)。"
                     "RTL-SDR は 1 台だけなら省ける(環境変数 ONESEG_RTL_SERIAL でもよい)")
ap.add_argument("--source", choices=["airspy", "rtlsdr"], default="airspy", help="受信機(既定 airspy)")
g = ap.add_mutually_exclusive_group(required=True)
g.add_argument("--ch", type=int, help="UHF チャンネル(日本は 13〜62)")
g.add_argument("--freq", type=float, help="中心周波数 [Hz](--ch の代わり)")
ap.add_argument("--region", choices=list(CH_BASE), default="jp",
                help="--ch の番号の付け方。jp: 日本(13ch = 473.142857 MHz、既定)、"
                     "americas: 中南米など(14ch = 473.142857 MHz)")
ap.add_argument("--bandwidth", type=int, choices=[6, 7, 8], default=6, help="チャンネルの幅 [MHz](既定 6)")
ap.add_argument("--gi", default="auto", choices=["auto", "1/4", "1/8", "1/16", "1/32"],
                help="ガードインターバル(既定 auto: 自動で判別)")
ap.add_argument("--seconds", type=float, help="録る秒数。省くと Ctrl-C(SIGINT/SIGTERM)まで")
ap.add_argument("--lna", type=int, default=10, help="LNA ゲイン 0〜14(既定 10)")
ap.add_argument("--mix", type=int, default=10, help="ミキサーゲイン 0〜15(既定 10)")
ap.add_argument("--vga", type=int, default=8, help="VGA ゲイン 0〜15(既定 8)")
ap.add_argument("--rtl-gain", default="auto", help="RTL-SDR のゲイン [dB](既定 auto)")
ap.add_argument("--ppm", default="auto", help="RTL-SDR の水晶のずれ [ppm](既定 auto: 放送波で測る)")
ap.add_argument("--raw-file", help="試験用: Airspy の実数 int16(6 Msps)を記録したファイルを読む")
ap.add_argument("--iq-file", help="試験用: 複素 float32 の IQ ファイル(--iq-rate、チャンネル中心が 0Hz)を読む")
ap.add_argument("--u8-file", help="試験用: rtl_sdr で記録したファイル(複素 uint8、6MHz 幅なら 2031746 sps)を読む")
ap.add_argument("--iq-rate", type=float, default=3e6, help="--iq-file のサンプルレート(既定 3e6)")
ap.add_argument("-q", "--quiet", action="store_true", help="同期などの表示を出さない")
ap.add_argument("-o", "--output", required=True, help="出力する TS ファイル")
a = ap.parse_args()

FILE_MODE = bool(a.iq_file or a.raw_file or a.u8_file)
RAW_RATE = 3e6                 # airspy_set_samplerate に渡す値(実数では 6 Msps)

if a.seconds is not None and a.seconds <= 0:
    sys.exit("--seconds は正の数で")
if a.ch is not None:
    if a.bandwidth != 6:
        sys.exit("--ch は 6MHz 幅の地域だけです。--bandwidth を変えるときは --freq で指定してください")
    lo, hi = CH_BASE[a.region]
    if not lo <= a.ch <= hi:
        sys.exit(f"--ch は {lo}〜{hi}(--region {a.region})")
    freq = 473.142857e6 + (a.ch - lo) * 6e6
else:
    freq = a.freq

BW = a.bandwidth / 6           # 帯域幅の比。レートとフィルターの周波数はこれに比例する
FS_OUT = Fraction(512_000_000 * a.bandwidth, 63 * 8 * 6)   # 6MHz: 1.015873 Msps(全帯域の 1/8)

# RTL-SDR のレート。FS_OUT と簡単な比になり、安定して受けられる 2.4 Msps 以下にする
RTL_RATE = float(FS_OUT * (2 if a.bandwidth == 6 else Fraction(3, 2)))

serial = rtl_gain = None
if a.source == "rtlsdr" and not FILE_MODE:
    from rtlsdr_raw import RtlSdr
    try:
        rtl_gain = None if a.rtl_gain == "auto" else float(a.rtl_gain)
        rtl_ppm = None if a.ppm == "auto" else int(a.ppm)
    except ValueError:
        sys.exit("--rtl-gain は auto か dB の数、--ppm は auto か整数で")
elif not FILE_MODE:
    from airspy_raw import AirspyRaw, parse_serial, protected_serials
    a.serial = a.serial or os.environ.get("ONESEG_SERIAL")
    if not a.serial:
        sys.exit("--serial(または ONESEG_SERIAL)で Airspy のシリアル番号を指定してください")
    try:
        serial = parse_serial(a.serial)
    except ValueError:
        sys.exit(f"シリアル番号が読めません: {a.serial}")
    if serial in protected_serials():
        sys.exit(f"シリアル {serial:016x} は ONESEG_PROTECT_SERIALS で保護されています")


def log(m):
    if not a.quiet:
        print(m, file=sys.stderr, flush=True)


class OneSegBlock(gr.sync_block):
    """複素ストリーム(FS_OUT)を復調し、セグメント 0 の軟判定の値をキューに入れる"""

    def __init__(self):
        gr.sync_block.__init__(self, name="oneseg_narrow_rx", in_sig=[np.complex64], out_sig=None)
        self.set_output_multiple(MIN_CHUNK)     # 小さな塊で何度も呼ばれないように
        self.q = queue.SimpleQueue()
        self.params = None
        self.rx = OneSegRx2(gi=None if a.gi == "auto" else int(a.gi[2:]), log=log, verbose=not a.quiet,
                            on_params=self._on_params)

    def _on_params(self, prm):
        self.params = prm

    def work(self, input_items, output_items):
        inp = input_items[0][:65536 // MIN_CHUNK * MIN_CHUNK]
        soft, fb = self.rx.feed(inp)
        if len(soft):
            self.q.put((soft, fb))
        return len(inp)


class SoftSource(gr.sync_block):
    """キューの軟判定の値を、ビタビ復号器に入れる窓の列にして出す。None が来たら終わる"""

    def __init__(self, q, framer):
        gr.sync_block.__init__(self, name="oneseg_soft_source", in_sig=None, out_sig=[np.uint8])
        self.set_output_multiple(2 * VIT_WINDOW)
        self.q, self.framer = q, framer
        self.left, self.done = np.zeros(0, np.uint8), False

    def work(self, input_items, output_items):
        out = output_items[0]
        if len(self.left) == 0:
            if self.done:
                return -1            # WORK_DONE
            try:
                item = self.q.get(timeout=0.5)
            except queue.Empty:
                return 0
            self.done = item is None
            self.left = self.framer.finish() if self.done else self.framer.feed(*item)
        n = min(len(out), len(self.left))
        out[:n] = self.left[:n]
        self.left = self.left[n:]
        return n


class PacketBlock(gr.sync_block):
    """ビタビの出力のバイト列(204 バイトずつ)を、RS 復号に渡すパケットにする"""

    def __init__(self, packets):
        gr.sync_block.__init__(self, name="oneseg_packets", in_sig=[(np.uint8, 204)], out_sig=[(np.uint8, 204)])
        self.p = Packetizer(packets)

    def work(self, input_items, output_items):
        n = len(output_items[0])
        output_items[0][:] = self.p.feed(input_items[0][:n])
        return n


def make_backend(q, prm):
    """誤り訂正の部分。TMCC で変調と符号化率が分かってから作る"""
    bt = gr.top_block()
    framer = SoftFramer(prm.bits, prm.rate)
    src = SoftSource(q, framer)
    # 窓ごとに独立に復号し、前後の重なりを捨てる。生成多項式は 171/133(8 進)をビット逆順で書いたもの
    vit = fec.cc_decoder.make(VIT_WINDOW, 7, 2, [79, 109], -1, -1, fec.CC_TRUNCATED, False)
    pk = PacketBlock(framer.packets)
    rsdec = isdbt.reed_solomon_dec_isdbt()
    bt.connect(src, fec.decoder(vit, gr.sizeof_char, gr.sizeof_char),
               blocks.keep_m_in_n(gr.sizeof_char, VIT_KEEP, VIT_WINDOW, VIT_OVERLAP), blocks.pack_k_bits_bb(8),
               blocks.stream_to_vector(gr.sizeof_char, 204), pk, rsdec,
               blocks.vector_to_stream(gr.sizeof_char, 188), blocks.file_sink(gr.sizeof_char, a.output, False))
    bt.connect((rsdec, 1), blocks.null_sink(gr.sizeof_float))
    bt.keep = (src, vit, pk)        # Python から参照を持っておかないと消える
    return bt


class AirspyRawSource(gr.sync_block):
    """AirspyRaw のキューから実数 int16 を出すソース"""

    def __init__(self, dev, skip=0):
        gr.sync_block.__init__(self, name="airspy_raw_source", in_sig=None, out_sig=[np.int16])
        self.dev = dev
        self.left = np.zeros(0, np.int16)
        self.skip = skip     # 受信開始直後は出力が落ち着かないので捨てる(弱い局で同期を誤る)
        self.empty = 0       # 続けてデータが来なかった回数
        self.lost = False

    def work(self, input_items, output_items):
        out = output_items[0]
        while len(self.left) == 0:
            try:
                self.left = self.dev.read(timeout=0.5)
            except queue.Empty:
                # Airspy が抜けると、何の知らせもなくデータが来なくなる
                self.empty += 1
                if self.empty < 10 and self.dev.is_streaming():
                    return 0
                self.lost = not stopping
                return -1                # 終わりにする
            self.empty = 0
            if self.skip > 0:
                k = min(self.skip, len(self.left))
                self.skip -= k
                self.left = self.left[k:]
        n = min(len(out), len(self.left))
        out[:n] = self.left[:n]
        self.left = self.left[n:]
        return n


class RtlSource(gr.sync_block):
    """RtlSdr のキューから複素サンプルを出すソース"""

    def __init__(self, dev, skip=0):
        gr.sync_block.__init__(self, name="rtlsdr_source", in_sig=None, out_sig=[np.complex64])
        self.dev = dev
        self.left = np.zeros(0, np.complex64)
        self.skip = skip

    def work(self, input_items, output_items):
        out = output_items[0]
        while len(self.left) == 0:
            try:
                self.left = self.dev.read(timeout=0.5)
            except queue.Empty:
                return 0
            except RuntimeError as e:
                print(e, file=sys.stderr, flush=True)
                return -1                # 終わりにする
            k = min(self.skip, len(self.left))
            self.skip -= k
            self.left = self.left[k:]
        n = min(len(out), len(self.left))
        out[:n] = self.left[:n]
        self.left = self.left[n:]
        return n


def measure_offset(dev):
    """短く受信して、放送波の周波数ずれ [Hz] を測る。信号が見つからなければ None"""
    dev.start()
    try:
        skip, n, got = int(dev.rate * SETTLE_S), int(dev.rate * 0.1), []
        while n > 0:
            x = dev.read(timeout=2.0)
            k = min(skip, len(x))
            skip -= k
            got.append(x[k:])
            n -= len(x) - k
    except queue.Empty:
        raise RuntimeError("RTL-SDR からデータが来ません")
    finally:
        dev.stop()
    m, snk = gr.top_block(), blocks.vector_sink_c()
    m.connect(blocks.vector_source_c(np.concatenate(got), False), lowpass_resampler(dev.rate)[0], snk)
    m.run()
    acq = Acquisition(gi=None if a.gi == "auto" else int(a.gi[2:]), verbose=False)
    acq.buf = np.array(snk.data(), np.complex64)[100:]
    while True:
        ok = acq.acquire()
        if ok is None:
            return None
        if ok:
            return acq.cfo * float(FS_OUT)


def calibrate(dev):
    """水晶のずれを放送波で測って補正する。水晶は局部発振とサンプルレートの両方の元なので、周波数ずれから両方が分かる"""
    for _ in range(3):
        off = measure_offset(dev)
        if off is None:
            log("[ppm] 信号が見つからないので、水晶のずれは補正しない")
            dev.set_ppm(0)
            return
        d = int(round(-off / freq * 1e6))
        log(f"[ppm] 周波数ずれ {off:+.0f} Hz → 補正 {dev.ppm + d:+d} ppm")
        if d == 0:
            return
        dev.set_ppm(dev.ppm + d)
        if abs(d) <= 1:
            return


def lowpass_resampler(fs_in):
    """fs_in → FS_OUT(6MHz なら 1.016 Msps)。セグメント 0(6MHz なら ±216kHz)に折り返す成分だけを落とす短いフィルター"""
    r = (FS_OUT / Fraction(int(round(fs_in)))).limit_denominator(1000)
    fs_up = fs_in * r.numerator
    taps = gr_filter.firdes.low_pass(r.numerator, fs_up, 525e3 * BW, 450e3 * BW, gr_window.WIN_HAMMING)
    return gr_filter.rational_resampler_ccf(r.numerator, r.denominator, taps), r, len(taps)


tb = gr.top_block()
dev = None
if a.iq_file:
    src = blocks.file_source(gr.sizeof_gr_complex, a.iq_file, False)
    front = [src]
    if a.seconds:
        front.append(blocks.head(gr.sizeof_gr_complex, int(a.iq_rate * a.seconds)))
    rs, r, nt = lowpass_resampler(a.iq_rate)
    front.append(rs)
    src_desc = f"IQ ファイル {a.iq_file}"
elif a.u8_file or (a.source == "rtlsdr" and not a.raw_file):
    if a.u8_file:
        front = [blocks.file_source(gr.sizeof_char, a.u8_file, False), blocks.uchar_to_float(),
                 blocks.add_const_ff(-127.5), blocks.multiply_const_ff(1 / 127.5),
                 blocks.stream_to_vector(gr.sizeof_float, 2), blocks.copy(gr.sizeof_gr_complex)]
        src_desc = f"u8 ファイル {a.u8_file}"
    else:
        try:
            dev = RtlSdr(freq, RTL_RATE, a.serial or os.environ.get("ONESEG_RTL_SERIAL"), rtl_gain, rtl_ppm or 0)
            if rtl_ppm is None:
                calibrate(dev)
        except RuntimeError as e:
            if dev is not None:
                dev.close()
            sys.exit(str(e))
        front = [RtlSource(dev, skip=int(RTL_RATE * SETTLE_S))]
        src_desc = (f"RTL-SDR {dev.serial}[{dev.name}], gain {'auto' if dev.gain is None else dev.gain}, "
                    f"{dev.ppm:+d} ppm")
    if a.seconds:
        front.append(blocks.head(gr.sizeof_gr_complex, int(RTL_RATE * a.seconds)))
    front[-1].set_min_output_buffer(1 << 21)       # 約 1 秒ぶん
    rs, r, nt = lowpass_resampler(RTL_RATE)
    front.append(rs)
    log(f"前段: 複素 {RTL_RATE/1e6:.6f} Msps → {r.numerator}/{r.denominator}({nt} taps)→ {float(FS_OUT)/1e6:.6f} Msps")
else:
    fs_real = 2 * RAW_RATE
    if a.raw_file:
        src = blocks.file_source(gr.sizeof_short, a.raw_file, False)
        src_desc = f"raw ファイル {a.raw_file}"
    else:
        dev = AirspyRaw(serial, freq, rate=RAW_RATE, lna=a.lna, mix=a.mix, vga=a.vga)
        src = AirspyRawSource(dev, skip=int(fs_real * SETTLE_S))
        src_desc = f"Airspy {serial:016x}, gain {a.lna}/{a.mix}/{a.vga}"
    front = [src]
    if a.seconds:
        h = blocks.head(gr.sizeof_short, int(fs_real * a.seconds))
        h.set_min_output_buffer(1 << 23)       # 約 1.4 秒ぶん
        front.append(h)
    else:
        src.set_min_output_buffer(1 << 23)
    s2f = blocks.short_to_float(1, 32768.0)
    decim1 = 3
    fs1 = fs_real / decim1
    # fs/4 ずらした後、鏡像の端が fs1 で折り返してセグメント 0 に来ないよう fs1-350kHz より外を落とす
    pass1, stop1 = 300e3 * BW, fs1 - 350e3 * BW
    taps1 = gr_filter.firdes.low_pass(1.0, fs_real, (pass1 + stop1) / 2, stop1 - pass1, gr_window.WIN_BLACKMAN)
    # 目的の信号は実数サンプルの +fs/4 にある。-fs/4 側の像を 0Hz に移すと IQ と同じ向きになる
    xl = gr_filter.freq_xlating_fir_filter_fcf(decim1, taps1, -fs_real / 4, fs_real)
    rs, r, nt = lowpass_resampler(fs1)
    front += [s2f, xl, rs]
    log(f"前段: 実数 {fs_real/1e6:g} Msps → fs/4 シフト・{len(taps1)} taps・1/{decim1} → "
        f"{fs1/1e6:g} Msps → {r.numerator}/{r.denominator}({nt} taps)→ {float(FS_OUT)/1e6:.6f} Msps")

dur = f"{a.seconds:g} 秒" if a.seconds else "Ctrl-C まで"
log(f"{freq/1e6:.6f} MHz, {src_desc}, {dur} → {a.output}")
rs.set_min_output_buffer(1 << 16)
rx = OneSegBlock()
tb.connect(*front, rx)

stopping = False


def stop(sig, frm):
    global stopping
    if not stopping:
        stopping = True
        print("\n止めています...", file=sys.stderr)
        tb.stop()


signal.signal(signal.SIGINT, stop)
signal.signal(signal.SIGTERM, stop)

r0 = resource.getrusage(resource.RUSAGE_SELF)
t0 = time.time()
backend = error = None
try:
    if dev is not None:
        dev.start()
    tb.start()
    waiter = threading.Thread(target=tb.wait, daemon=True)
    waiter.start()
    while waiter.is_alive() or (rx.params and not backend and not error):
        waiter.join(0.05 if not backend else 0.5)
        if rx.params and not backend and not error:
            error = rx.params.unsupported()
            if error:
                tb.stop()
            else:
                backend = make_backend(rx.q, rx.params)
                backend.start()
finally:
    if dev is not None:
        dev.close()
        if a.source == "airspy":
            log(f"airspy: libairspy の取りこぼし {dev.dropped}、受け取り側で捨てた {dev.qdrop} サンプル")
        else:
            log(f"rtlsdr: 受け取り側で捨てた {dev.qdrop} サンプル")
    if backend:
        rx.q.put(None)
        backend.wait()
wall = time.time() - t0
r1 = resource.getrusage(resource.RUSAGE_SELF)
cpu = (r1.ru_utime - r0.ru_utime) + (r1.ru_stime - r0.ru_stime)
lost = dev is not None and a.source == "airspy" and src.lost
if error:
    sys.exit(f"受信できません: {error}({rx.params})")
sz = os.path.getsize(a.output) if backend else 0
st = rx.rx.stats
print(f"終了: {wall:.1f} 秒, CPU {cpu:.1f} 秒, {sz/1024:.0f} KB → {a.output}, "
      f"フレーム {st['frames']}(ずれ {st['frame_miss']})", file=sys.stderr)
if lost:
    sys.exit("Airspy からデータが来なくなりました(抜けていないか確かめてください)")
if st["frames"] == 0:
    sys.exit("ワンセグの信号に同期できませんでした")
