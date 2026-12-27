# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 tomolab
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License as published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version. See the LICENSE file for details.
"""libairspy を ctypes で直接使い、変換前の実数サンプル(INT16_REAL)を受け取る。

Soapy・osmosdr を通さず、libairspy の IQ 変換(直流除去 + fs/4 シフト + ハーフバンド FIR、浮動小数点)も使わない。
目的の周波数は実数サンプルの fs/4(rate=3e6 指定なら実数 6 Msps で 1.5MHz)に来る。

安全のため:
- シリアル番号の指定は必須。airspy_open_sn だけを使う(airspy_open は「最初の1台」を開くので使わない)
- 環境変数 ONESEG_PROTECT_SERIALS(カンマ区切り)に書いたシリアルの Airspy は開かない
  (ほかの用途で使っている Airspy を誤って開かないため)

ライブラリは ONESEG_LIBAIRSPY(libairspy.so のパス)、なければ標準の場所から探す。
"""
import ctypes as C
import ctypes.util
import os
import queue
import numpy as np

AIRSPY_SAMPLE_INT16_REAL = 3


def parse_serial(s):
    """'0x0123456789ABCDEF' や '0123456789abcdef' を整数にする"""
    if isinstance(s, int):
        return s
    return int(s.strip().lower().removeprefix("0x"), 16)


def protected_serials():
    v = os.environ.get("ONESEG_PROTECT_SERIALS", "")
    return {parse_serial(x) for x in v.split(",") if x.strip()}


class _Transfer(C.Structure):
    _fields_ = [("device", C.c_void_p), ("ctx", C.c_void_p), ("samples", C.c_void_p),
                ("sample_count", C.c_int), ("dropped_samples", C.c_uint64), ("sample_type", C.c_int)]


_CB = C.CFUNCTYPE(C.c_int, C.POINTER(_Transfer))


def _lib():
    path = os.environ.get("ONESEG_LIBAIRSPY") or ctypes.util.find_library("airspy") or "libairspy.so.0"
    return C.CDLL(path)


class AirspyRaw:
    def __init__(self, serial, freq_hz, rate=3e6, lna=10, mix=10, vga=8, qmax=200):
        serial = parse_serial(serial)
        if serial in protected_serials():
            raise RuntimeError(f"シリアル {serial:016x} は ONESEG_PROTECT_SERIALS で保護されています")
        self.L = L = _lib()
        L.airspy_open_sn.argtypes = [C.POINTER(C.c_void_p), C.c_uint64]
        for name, args in [("airspy_set_sample_type", [C.c_void_p, C.c_int]),
                           ("airspy_set_samplerate", [C.c_void_p, C.c_uint32]),
                           ("airspy_set_freq", [C.c_void_p, C.c_uint32]),
                           ("airspy_set_lna_gain", [C.c_void_p, C.c_uint8]),
                           ("airspy_set_mixer_gain", [C.c_void_p, C.c_uint8]),
                           ("airspy_set_vga_gain", [C.c_void_p, C.c_uint8]),
                           ("airspy_set_lna_agc", [C.c_void_p, C.c_uint8]),
                           ("airspy_set_mixer_agc", [C.c_void_p, C.c_uint8]),
                           ("airspy_start_rx", [C.c_void_p, _CB, C.c_void_p]),
                           ("airspy_stop_rx", [C.c_void_p]),
                           ("airspy_is_streaming", [C.c_void_p]),
                           ("airspy_close", [C.c_void_p])]:
            getattr(L, name).argtypes = args
            getattr(L, name).restype = C.c_int
        self.dev = C.c_void_p()
        r = L.airspy_open_sn(C.byref(self.dev), C.c_uint64(serial))
        if r != 0:
            raise RuntimeError(f"airspy_open_sn({serial:016x}) 失敗: {r}")
        self.serial = serial
        self._chk(L.airspy_set_sample_type(self.dev, AIRSPY_SAMPLE_INT16_REAL), "sample_type")
        self._chk(L.airspy_set_samplerate(self.dev, int(rate)), "samplerate")
        self._chk(L.airspy_set_freq(self.dev, int(round(freq_hz))), "freq")
        self._chk(L.airspy_set_lna_agc(self.dev, 0), "lna_agc")
        self._chk(L.airspy_set_mixer_agc(self.dev, 0), "mixer_agc")
        self._chk(L.airspy_set_lna_gain(self.dev, lna), "lna")
        self._chk(L.airspy_set_mixer_gain(self.dev, mix), "mix")
        self._chk(L.airspy_set_vga_gain(self.dev, vga), "vga")
        self.q = queue.Queue(maxsize=qmax)
        self.dropped = 0          # libairspy が落とした数
        self.qdrop = 0            # 受け取り側が追いつかず捨てた数
        self._cb = _CB(self._callback)   # 参照を保持(GC で消えないように)
        self.streaming = False

    def _chk(self, r, what):
        if r != 0:
            self.close()
            raise RuntimeError(f"airspy {what} 失敗: {r}")

    def _callback(self, tp):
        t = tp.contents
        n = t.sample_count
        if t.dropped_samples:
            self.dropped += t.dropped_samples
        a = np.ctypeslib.as_array(C.cast(t.samples, C.POINTER(C.c_int16)), shape=(n,)).copy()
        try:
            self.q.put_nowait(a)
        except queue.Full:
            self.qdrop += n
        return 0

    def start(self):
        self._chk(self.L.airspy_start_rx(self.dev, self._cb, None), "start_rx")
        self.streaming = True

    def read(self, timeout=1.0):
        return self.q.get(timeout=timeout)

    def is_streaming(self):
        return self.L.airspy_is_streaming(self.dev) == 1      # AIRSPY_TRUE

    def stop(self):
        if self.streaming:
            self.L.airspy_stop_rx(self.dev)
            self.streaming = False

    def close(self):
        self.stop()
        if self.dev:
            self.L.airspy_close(self.dev)
            self.dev = C.c_void_p()
