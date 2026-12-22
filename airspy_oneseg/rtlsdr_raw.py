# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 tomolab
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License as published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version. See the LICENSE file for details.
"""librtlsdr を ctypes で直接使い、RTL-SDR の複素サンプル(uint8 の I, Q)を受け取る。

- 1 台だけつながっていれば番号の指定はいらない。2 台以上ならシリアル番号が必要
- 環境変数 ONESEG_PROTECT_RTL_SERIALS(カンマ区切り)に書いたシリアルの RTL-SDR は開かない
- ライブラリは ONESEG_LIBRTLSDR(librtlsdr.so のパス)、なければ標準の場所から探す
"""
import ctypes as C
import ctypes.util
import os
import queue
import threading
import numpy as np

_CB = C.CFUNCTYPE(None, C.POINTER(C.c_ubyte), C.c_uint32, C.c_void_p)
BUF_LEN = 1 << 17              # 1 回に受け取るバイト数(2 Msps で約 32ms)


def _lib():
    path = os.environ.get("ONESEG_LIBRTLSDR") or ctypes.util.find_library("rtlsdr") or "librtlsdr.so.0"
    try:
        L = C.CDLL(path)
    except OSError as e:
        raise RuntimeError(f"librtlsdr を読み込めません({e})。ONESEG_LIBRTLSDR で場所を指定してください")
    dev, u32, i = C.c_void_p, C.c_uint32, C.c_int
    for name, res, args in [
            ("get_device_count", u32, []),
            ("get_device_usb_strings", i, [u32, C.c_char_p, C.c_char_p, C.c_char_p]),
            ("open", i, [C.POINTER(dev), u32]), ("close", i, [dev]),
            ("set_center_freq", i, [dev, u32]), ("set_freq_correction", i, [dev, i]),
            ("set_sample_rate", i, [dev, u32]), ("get_sample_rate", u32, [dev]),
            ("set_tuner_gain_mode", i, [dev, i]), ("get_tuner_gains", i, [dev, C.POINTER(i)]),
            ("set_tuner_gain", i, [dev, i]), ("set_agc_mode", i, [dev, i]),
            ("reset_buffer", i, [dev]), ("cancel_async", i, [dev]),
            ("read_async", i, [dev, _CB, C.c_void_p, u32, u32])]:
        f = getattr(L, "rtlsdr_" + name)
        f.restype, f.argtypes = res, args
    return L


def list_devices(L=None):
    """[(番号, シリアル, 名前)]"""
    L = L or _lib()
    out = []
    for i in range(L.rtlsdr_get_device_count()):
        m, p, s = (C.create_string_buffer(256) for _ in range(3))
        ok = L.rtlsdr_get_device_usb_strings(i, m, p, s) == 0
        out.append((i, s.value.decode("utf-8", "replace") if ok else None,
                    f"{m.value.decode('utf-8', 'replace')} {p.value.decode('utf-8', 'replace')}".strip()))
    return out


def to_complex(b):
    """uint8 の I, Q, I, Q ... → complex64"""
    return ((b.astype(np.float32) - 127.5) / 127.5).view(np.complex64)


class RtlSdr:
    def __init__(self, freq_hz, rate, serial=None, gain=None, ppm=0, qmax=200):
        """gain: dB(None なら自動)。ppm: 水晶のずれの補正"""
        self.dev = C.c_void_p()
        self.thread = None
        self.L = L = _lib()
        devs = list_devices(L)
        if not devs:
            raise RuntimeError("RTL-SDR が見つかりません")
        names = "、".join(f"{s or '(読めない)'}[{n}]" for _, s, n in devs)
        if serial is not None:
            devs = [d for d in devs if d[1] == serial]
            if not devs:
                raise RuntimeError(f"シリアル {serial} の RTL-SDR が見つかりません。あるもの: {names}")
        if len(devs) > 1:
            raise RuntimeError("RTL-SDR を 1 台に絞れません。--serial で指定してください"
                               f"(同じ番号のものは rtl_eeprom -s で番号を変えられます): {names}")
        index, self.serial, self.name = devs[0]
        prot = {x.strip() for x in os.environ.get("ONESEG_PROTECT_RTL_SERIALS", "").split(",") if x.strip()}
        if prot and (self.serial is None or self.serial in prot):
            raise RuntimeError(f"RTL-SDR {self.serial} は ONESEG_PROTECT_RTL_SERIALS で保護されているか、番号を読めません")
        r = L.rtlsdr_open(C.byref(self.dev), index)
        if r != 0:
            self.dev = C.c_void_p()
            hint = {-3: "。USB の権限(udev ルール)を確かめてください",
                    -6: "。ほかのプログラムか、カーネルのテレビ用ドライバ(dvb_usb_rtl28xxu)が使っています"}.get(r, "")
            raise RuntimeError(f"RTL-SDR を開けません({r}){hint}")
        self.freq = int(round(freq_hz))
        self._chk(L.rtlsdr_set_sample_rate(self.dev, int(round(rate))), "sample_rate")
        self.rate = L.rtlsdr_get_sample_rate(self.dev)
        self._chk(L.rtlsdr_set_agc_mode(self.dev, 0), "agc_mode")
        self._set_gain(gain)
        self.ppm = 0
        self._chk(L.rtlsdr_set_center_freq(self.dev, self.freq), "center_freq")
        self.set_ppm(ppm)
        self.q = queue.Queue(maxsize=qmax)
        self.qdrop = 0                   # 受け取り側が追いつかず捨てたサンプル数
        self.error = None
        self._stop = False
        self._cb = _CB(self._callback)   # 参照を保持(GC で消えないように)

    def _chk(self, r, what):
        if r != 0:
            self.close()
            raise RuntimeError(f"RTL-SDR の {what} の設定に失敗({r})")

    def _set_gain(self, gain):
        L = self.L
        self._chk(L.rtlsdr_set_tuner_gain_mode(self.dev, 0 if gain is None else 1), "gain_mode")
        self.gain = None
        if gain is not None:
            n = L.rtlsdr_get_tuner_gains(self.dev, None)
            if n <= 0:
                self._chk(-1, "gain")
            g = (C.c_int * n)()
            L.rtlsdr_get_tuner_gains(self.dev, g)
            v = min(g, key=lambda x: abs(x - gain * 10))     # 使える値のうち一番近いもの
            self._chk(L.rtlsdr_set_tuner_gain(self.dev, v), "gain")
            self.gain = v / 10

    def set_ppm(self, ppm):
        """受信していないときに呼ぶ。同じ値を設定すると librtlsdr は -2 を返すので、そのときは呼ばない"""
        if ppm != self.ppm:
            self._chk(self.L.rtlsdr_set_freq_correction(self.dev, int(ppm)), "freq_correction")
            self.ppm = int(ppm)

    def _callback(self, buf, n, ctx):
        if self._stop:
            return
        a = np.ctypeslib.as_array(buf, shape=(n,)).copy()
        try:
            self.q.put_nowait(a)
        except queue.Full:
            self.qdrop += n // 2

    def _run(self):
        r = self.L.rtlsdr_read_async(self.dev, self._cb, None, 0, BUF_LEN)
        if not self._stop:
            self.error = f"RTL-SDR からの読み込みが止まりました({r})。USB の接続を確かめてください"

    def start(self):
        self._stop = False
        self._chk(self.L.rtlsdr_reset_buffer(self.dev), "reset_buffer")
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def read(self, timeout=1.0):
        """complex64 の配列。来なければ queue.Empty、読み込みが止まっていれば RuntimeError"""
        try:
            return to_complex(self.q.get(timeout=timeout))
        except queue.Empty:
            if self.error:
                raise RuntimeError(self.error)
            raise

    def stop(self):
        if self.thread:
            self._stop = True
            while self.thread.is_alive():      # 始まる直前の cancel は効かないので、終わるまでくり返す
                self.L.rtlsdr_cancel_async(self.dev)
                self.thread.join(0.1)
            self.thread = None
            while not self.q.empty():
                self.q.get_nowait()

    def close(self):
        self.stop()
        if self.dev:
            self.L.rtlsdr_close(self.dev)
            self.dev = C.c_void_p()
