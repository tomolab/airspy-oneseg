# ソースコードの構成

[English](README.en.md)

ビルドと使い方は [README](../README.md)、計算の内容は [復調の手順](../docs/DEMODULATION.md) にあります。

| ファイル | 内容 |
|---|---|
| `src/main.cpp` | オプションの読み取り、全体の組み立て、終わったときの表示 |
| `src/input.hpp` | サンプルの入力。Airspy Mini と、3 種類のファイル |
| `src/ofdm.hpp` | 捕捉、追従、伝送路の推定、TMCC、軟判定(`Receiver`) |
| `src/fec.hpp` | 時間デインターリーブから RS 復号まで(`Layer`、`Viterbi`、`ReedSolomon`) |
| `src/tables.h` | TMCC と AC の位置、周波数の並べ替えの表 |
| `src/queue.hpp` | 受信機のスレッドから計算のスレッドへサンプルを渡す待ち行列 |

計算はメインのスレッド 1 本で行います。受信機からの受け取りだけが、libairspy のスレッドで動きます。

## make の指定

| 指定 | 意味 |
|---|---|
| `PREFIX=/path` | その下の `include` と `lib` を使う(conda の環境など) |
| `AIRSPY=0` | libairspy なしでビルドする。ファイルの処理だけができる |
| `CXX=...` | コンパイラを変える |
| `CXXFLAGS=...` | 最適化などの指定を変える(既定は `-O3 -march=native -ffast-math -Wall`) |

## 試験

1 つ上のフォルダで `python3 tools/test_signals.py` を実行します(`--all` で 160 通り)。プログラムを変えたら、実際の放送の記録でも、弱い信号での受信のしやすさが落ちていないかを確かめてください。理由は[実装で間違えやすいところ](../docs/DEMODULATION.md#実装で間違えやすいところ)にあります。
