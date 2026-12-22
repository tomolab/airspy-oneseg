# airspy-oneseg

Airspy Mini で日本の地上デジタル放送のワンセグ(ISDB-T 部分受信)を受信し、TS ファイルに保存するツールです。

ワンセグはチャンネルの中央 約 430kHz だけを使っています。このツールはその部分だけを狭い帯域で処理するので、6MHz 全体を復調する方法と比べて CPU の負荷が小さくなります。

- CPU の負荷が小さく、Core i5-7500 での実測は 0.3〜0.9 コア(10 分以上の試験の平均は約 0.8 コア)です。負荷はマシンや、そのときの状態によって変わります
- Airspy Mini を libairspy から直接読みます(SoapySDR や gr-osmosdr は使いません)
- Airspy はシリアル番号で開きます。ほかの用途で使っている Airspy を誤って開かないよう、開かないシリアルを指定することもできます

[English](README.en.md)

## しくみ

```
Airspy Mini(実数 int16、6 Msps)
  → fs/4 ずらして 1/3 に間引く(2 Msps)→ 32/63 に変換(1.016 Msps)
  → セグメント 0 だけの OFDM 受信(1024 点 FFT。同期・等化・TMCC・デインターリーブ・QPSK 判定)
  → gr-isdbt(ビットデインターリーブ → ビタビ → バイトデインターリーブ → エネルギー逆拡散 → RS 復号)
  → TS(188 バイトのパケット)
```

全帯域を処理する場合は 8.127 Msps で 8192 点 FFT を回しますが、キャリア間隔(約 992Hz)はそのままにして 1/8 のレート・1024 点 FFT にしています。詳しくは [docs/TECHNICAL.md](docs/TECHNICAL.md) を見てください。

## 必要なもの

- Airspy Mini(Airspy R2 は未確認)と UHF アンテナ
- Linux(Ubuntu 20.04 で確認)
- Python 3.10 以上、numpy
- GNU Radio 3.10
- gr-isdbt(後段のブロックだけを使います)。確認したのは [Iwancof/gr-isdbt](https://github.com/Iwancof/gr-isdbt) の 40a23e8 です。ほかの版は試していません
- libairspy 1.0.10 以上

## インストールの例(conda-forge)

システムのパッケージに手を加えずに、conda の環境の中に全部入れる例です。

```bash
# 環境を作る(Miniforge などが入っているとして)
mamba create -n oneseg -c conda-forge python=3.12 gnuradio-core libairspy numpy \
    cmake make cxx-compiler pkg-config pybind11 libboost-devel
mamba activate oneseg

# gr-isdbt を環境の中にビルドして入れる
git clone https://github.com/Iwancof/gr-isdbt.git
cd gr-isdbt && git checkout 40a23e8
mkdir build && cd build
cmake -DCMAKE_INSTALL_PREFIX="$CONDA_PREFIX" ..
make -j"$(nproc)" && make install
cd ../..

git clone https://github.com/tomolab/airspy-oneseg.git
cd airspy-oneseg
```

USB の権限(udev ルール)は libairspy の説明に従って設定してください。

## 使い方

```bash
# シリアル番号は airspy_info などで確かめる
python3 oneseg_record.py --serial 0x0123456789abcdef --ch 27 --seconds 60 -o ch27.ts

# --seconds を省くと Ctrl-C で止めるまで録る
python3 oneseg_record.py --serial 0x0123456789abcdef --ch 27 -o ch27.ts

# 録れた TS を確かめる(誤り訂正できなかったパケット数 TEI、連続性カウンタの飛びなど)
python3 tools/tscheck.py ch27.ts
```

主なオプション:

| オプション | 意味 |
|---|---|
| `--serial` | Airspy のシリアル番号(16 進)。環境変数 `ONESEG_SERIAL` でもよい |
| `--ch` / `--freq` | UHF チャンネル(13〜62)、または中心周波数 [Hz] |
| `--seconds` | 録る秒数。省くと SIGINT / SIGTERM まで |
| `--lna` `--mix` `--vga` | ゲイン(既定 10 / 10 / 8。AGC は使わない) |
| `--raw-file` | 試験用: Airspy の実数 int16(6 Msps)のファイルを読む |
| `--iq-file` `--iq-rate` | 試験用: 複素 float32 の IQ ファイル(チャンネル中心が 0Hz)を読む |
| `-q` | 同期などの表示を出さない |

チャンネルの中心周波数は 473.142857 + (ch − 13) × 6 MHz です(27ch なら 557.142857 MHz)。

### 環境変数

| 変数 | 意味 |
|---|---|
| `ONESEG_SERIAL` | `--serial` を省いたときに使うシリアル番号 |
| `ONESEG_PROTECT_SERIALS` | 開かないシリアル番号(カンマ区切り)。ほかの録音などで使っている Airspy を書いておく |
| `ONESEG_LIBAIRSPY` | 使う libairspy.so のパス。省くと標準の場所から探す |

### 再生

保存した TS は、映像 H.264・音声 HE-AAC のワンセグの TS です。ffplay や VLC などで再生できます。字幕(ARIB 字幕)も TS に入っています。

## 確かめたこと

受信環境: 東京都内の、東京スカイツリーを目視できる場所。Airspy Mini と UHF アンテナで確かめました。電波の条件がよい場所なので、送信所から遠い場所や見通せない場所では、結果が変わることがあります。

| 試験 | 結果 |
|---|---|
| 21〜27ch の各局 10 分 | すべて TEI 0、フレームのずれ 0 |
| 16ch(信号が弱い局)1 分 × 3 回 | すべて TEI 0 |
| 1 分の録画を 20 回くり返す | すべて正常 |
| 27ch 2 時間 | 31122 フレーム、ずれ 0、TEI 0、連続性カウンタの飛び 0 |

CPU の負荷は、CPU の種類やそのときのクロックによって変わります。次の値は 1 台のマシンでの実測で、目安です。Raspberry Pi などの小型機では試していません。

Core i5-7500(省電力の設定、ほかの処理も動いている状態)で、CPU は 2 時間の試験の平均が 0.77 コア、16ch 10 分の試験の平均も 0.77 コアでした。条件のよいときは約 0.3 コアまで下がります。メモリ(RSS)は約 100MB でした。

上の表は、公開用に整理する前の版での結果です。整理した版では、16ch を 10 分(2593 フレーム)、27ch を 20〜30 秒受信し、TEI 0・フレームのずれ 0 を確かめました。

## 制限

- モード 3・ガードインターバル 1/8 だけに対応しています(日本の地上デジタル放送はすべてこの設定です)
- ワンセグの階層 A が QPSK・符号化率 2/3・時間インターリーブ I=4 であることを前提にしています(日本のワンセグの標準的な設定)
- Airspy のサンプルレートは 3 Msps(実数 6 Msps)に固定しています
- フルセグ(残りの 12 セグメント)は扱いません

## 注意

- 録った TS には放送の内容がそのまま入っています。著作権法の範囲で、私的に使ってください
- 受信した放送をインターネットなどで配ることはしないでください

## ライセンス

Copyright (C) 2026 tomolab

GPL v3 以降(GPL-3.0-or-later、gr-isdbt と同じ)。[LICENSE](LICENSE) を見てください。

- パイロット信号の値を作る関数(airspy_oneseg/oneseg_rx.py の `_pilot_values`)は、gr-isdbt の C++ のコードを Python に書き直したものです
- gr-isdbt、GNU Radio、libairspy はこのリポジトリに含めていません。それぞれのライセンスに従って別に入れてください

## 謝辞

- [gr-isdbt](https://github.com/git-artes/gr-isdbt)(ARTES、ウルグアイ共和国大学)と、その派生の [tildearrow/gr-isdbt](https://github.com/tildearrow/gr-isdbt)、[Iwancof/gr-isdbt](https://github.com/Iwancof/gr-isdbt)。後段の誤り訂正にこのブロックを使っています
- [Iwancof/HackRFOneSegTuner](https://github.com/Iwancof/HackRFOneSegTuner)。HackRF でワンセグを受信するこのプロジェクトを出発点にしました(コードは含んでいません)
