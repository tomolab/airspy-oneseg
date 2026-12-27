# C++ 版(試験中)

[English](README.en.md)

Python 版(`oneseg_record.py`)と同じ使い方で、GNU Radio と gr-isdbt を使わずに動く版です。Airspy Mini で 10 局を受信して確かめました(16・21〜26・30 ch を 1 分ずつ、SN 比 約 8 dB の 32 ch を 5 分、27 ch を 10 分)。どの局も、途中で欠けたパケットは 0 でした。CPU の計算量は 1 コアの約 6% です。

- 必要なのは FFTW(単精度)と libairspy、C++17 のコンパイラだけです
- 同じ記録データの処理にかかる CPU 時間は、Python 版の約 1/4.5 でした(Core i5-7500 で、120 秒ぶんを約 6 秒)。メモリは約 10 MB です
- 同期が外れたとき、自動で取り直します
- Airspy Mini と記録ファイルに対応しています。RTL-SDR から直接読むことには、まだ対応していません(`rtl_sdr` で記録したファイルは `--u8-file` で読めます)

```bash
cd cpp
make                                  # libairspy がなければ make AIRSPY=0(ファイルの処理だけ)
make PREFIX="$CONDA_PREFIX"           # conda の環境に入れたライブラリを使うとき
./oneseg_rx --serial 0x0123456789abcdef --ch 27 --seconds 60 -o ch27.ts
```

試験は、1 つ上のフォルダで `python3 tools/test_signals.py --cpp`(`--all` で全部の組み合わせ)です。

## Python 版との違い

周波数の変換とレートの変換をしません。有効シンボル長が、6 Msps の実数ではちょうど 6048 サンプルになるので、そのまま 6048 点の FFT にかけて、中央の 432 本だけを取り出します。ほかの入力でも同じように整数になります。

| 入力 | サンプルレート | FFT の点数 |
|---|---|---|
| Airspy Mini(実数)、6 / 7 / 8 MHz 幅 | 6 Msps | 6048 / 5184 / 4536 |
| RTL-SDR の記録(複素) | 2.031746 Msps(6 MHz 幅) | 2048 |
| 複素 float32 のファイル | 3 Msps | 3024 |

ほかの計算は [復調の手順](../docs/DEMODULATION.md) と同じです。タイミングと周波数の追従には、ガードの相関ではなく、パイロットの位相を使います。
