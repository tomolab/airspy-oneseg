# airspy-oneseg(Python 版)

> **これは以前の Python 版です。** 今の版は、GNU Radio が要らず CPU の負荷も小さい [C++ 版(`main` ブランチ)](https://github.com/tomolab/airspy-oneseg)です。RTL-SDR から直接受信する(試験的)ときは、この Python 版を使ってください。

Airspy Mini で日本の地上デジタル放送のワンセグ(ISDB-T 部分受信)を受信し、TS ファイルに保存するツールです。

ワンセグはチャンネルの中央 約 430kHz だけを使っています。このツールはその部分だけを狭い帯域で処理するので、6MHz 全体を復調する方法と比べて CPU の負荷が小さくなります。

- CPU の負荷が小さく、Core i5-7500 での実測は 0.5〜0.9 コア(10 分の試験の平均は約 0.8 コア)です。負荷はマシンや、そのときの状態によって変わります
- 軟判定の誤り訂正で、弱い電波でも受信しやすくしています([どれくらい違うか](docs/TECHNICAL.md#硬判定との比較))
- Airspy Mini を libairspy から直接読みます(SoapySDR や gr-osmosdr は使いません)
- Airspy はシリアル番号で開きます。ほかの用途で使っている Airspy を誤って開かないよう、開かないシリアルを指定することもできます

[Claude Code](https://claude.com/claude-code) を使って作りました。

[English](README.en.md)

## しくみ

![Airspy Mini から TS までの処理の流れ: 前段で 1.016 Msps に変換し、OFDM 受信でセグメント 0 だけを処理して放送の設定も判別し、軟判定ビタビ復号と RS 復号で誤り訂正して TS にする](docs/pipeline.svg)

全帯域を処理する場合は 8.127 Msps で 8192 点 FFT を回しますが、キャリア間隔(約 992Hz)はそのままにして 1/8 のレート・1024 点 FFT にしています。

- [復調の手順](docs/DEMODULATION.md): 電波から TS を取り出すまでの計算を順に説明。規格や論文へのリンクもあります
- [技術メモ](docs/TECHNICAL.md): 作り方の理由、処理を軽くする工夫、測定結果

## 必要なもの

- Airspy Mini(Airspy R2 は未確認)と UHF アンテナ
- Linux(Ubuntu 20.04 で確認)
- Python 3.10 以上、numpy
- GNU Radio 3.10(gr-fec を含むもの。conda-forge の gnuradio-core には入っています)
- gr-isdbt(RS 復号のブロックだけを使います)。確認したのは [Iwancof/gr-isdbt](https://github.com/Iwancof/gr-isdbt) の 40a23e8 です。ほかの版は試していません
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

git clone -b python https://github.com/tomolab/airspy-oneseg.git
cd airspy-oneseg
```

USB の権限(udev ルール)は libairspy の説明に従って設定してください。

## 使い方

```bash
# シリアル番号は airspy_info などで確かめる
python3 oneseg_record.py --serial 0x0123456789abcdef --ch 27 --seconds 60 -o ch27.ts

# --seconds を省くと Ctrl-C で止めるまで録る
python3 oneseg_record.py --serial 0x0123456789abcdef --ch 27 -o ch27.ts

# 録れた TS を確かめる(欠けたパケットの数 lost、連続性カウンタの飛びなど)
python3 tools/tscheck.py ch27.ts
```

主なオプション:

| オプション | 意味 |
|---|---|
| `--serial` | 受信機のシリアル番号。Airspy は 16 進で必須(環境変数 `ONESEG_SERIAL` でもよい)。RTL-SDR は 1 台だけなら省ける |
| `--ch` / `--freq` | UHF チャンネル(日本は 13〜62)、または中心周波数 [Hz] |
| `--source` | 受信機。`airspy`(既定)か `rtlsdr` |
| `--region` | `--ch` の番号の付け方。`jp`(日本、既定)か `americas`(中南米など。14ch が日本の 13ch と同じ周波数) |
| `--bandwidth` | チャンネルの幅 6 / 7 / 8 [MHz](既定 6。6 以外では `--freq` を使う) |
| `--gi` | ガードインターバル。既定は `auto`(自動で判別) |
| `--seconds` | 録る秒数。省くと SIGINT / SIGTERM まで |
| `--lna` `--mix` `--vga` | ゲイン(既定 10 / 10 / 8。AGC は使わない) |
| `--raw-file` | 試験用: Airspy の実数 int16(6 Msps)のファイルを読む |
| `--iq-file` `--iq-rate` | 試験用: 複素 float32 の IQ ファイル(チャンネル中心が 0Hz)を読む |
| `-q` | 同期などの表示を出さない |

受信中に Airspy が抜けるなどしてデータが来なくなると、5〜8 秒ほど待ってからエラーを表示し、終了コード 1 で終わります。それまでに受けた分は保存されます。データが途絶えた状態を模擬して確かめたもので、実際に USB を抜く試験はしていません。

チャンネルの中心周波数は 473.142857 + (ch − 13) × 6 MHz です(27ch なら 557.142857 MHz)。

### RTL-SDR(試験的)

Airspy Mini の代わりに、RTL2832U を使った安価な受信機(RTL-SDR)でも受信できるようにしています。librtlsdr が必要です(conda-forge なら `rtl-sdr`)。

```bash
python3 oneseg_record.py --source rtlsdr --ch 27 --seconds 60 -o ch27.ts
```

- RTL-SDR が 1 台だけなら `--serial` はいりません。2 台以上あるときは、`rtl_test` などで見えるシリアル番号を指定します
- ゲインは自動です。`--rtl-gain 30` のように dB で指定することもできます
- 水晶のずれは、受信を始めるときに放送波を使って測り、自動で補正します。`--ppm` で指定することもできます

**実機ではまだ確かめていません。**計算で作った信号と、Airspy で記録した放送を 8bit に変えたデータだけで確かめています。動いた、動かなかったという結果を Issues で教えてもらえると助かります。

Linux では、RTL-SDR をつなぐとテレビ用のカーネルドライバ(dvb_usb_rtl28xxu)が先に使ってしまい、開けないことがあります。その場合は、librtlsdr の説明に従ってこのドライバを無効にしてください。

### 日本以外の国(試験的)

日本と同じ ISDB-T のモード 3 で、部分受信(ワンセグ)のある放送なら受信できる見込みです。ガードインターバル・変調(QPSK / 16QAM)・符号化率・時間インターリーブは、受信した信号から自動で判別します。

```bash
# 中南米など、6MHz 幅で 14ch = 470〜476MHz の地域
python3 oneseg_record.py --serial 0x0123456789abcdef --region americas --ch 27 -o out.ts

# 8MHz 幅の地域。中心周波数を Hz で指定する
python3 oneseg_record.py --serial 0x0123456789abcdef --bandwidth 8 --freq 586e6 -o out.ts
```

**海外の実際の放送では確かめていません。**計算で作った試験信号だけで確かめています(下の「確かめたこと」)。実際の周波数は国や局によって違うので、現地の情報を見てください。DVB-T、ATSC、DTMB の国では使えません。

現地で試した結果や、`--iq-file` で読める短い IQ ファイルの情報があると助かります。

### 環境変数

| 変数 | 意味 |
|---|---|
| `ONESEG_SERIAL` | `--serial` を省いたときに使うシリアル番号 |
| `ONESEG_PROTECT_SERIALS` | 開かないシリアル番号(カンマ区切り)。ほかの録音などで使っている Airspy を書いておく |
| `ONESEG_LIBAIRSPY` | 使う libairspy.so のパス。省くと標準の場所から探す |
| `ONESEG_RTL_SERIAL` | RTL-SDR で `--serial` を省いたときに使うシリアル番号 |
| `ONESEG_PROTECT_RTL_SERIALS` | 開かない RTL-SDR のシリアル番号(カンマ区切り) |
| `ONESEG_LIBRTLSDR` | 使う librtlsdr.so のパス。省くと標準の場所から探す |

### 再生

保存した TS は、映像 H.264・音声 HE-AAC のワンセグの TS です。ffplay や VLC などで再生できます。字幕(ARIB 字幕)も TS に入っています。

## 確かめたこと

受信環境: 東京都内の、東京スカイツリーを目視できる場所。Airspy Mini と UHF アンテナで確かめました。電波の条件がよい場所なので、送信所から遠い場所や見通せない場所では、結果が変わることがあります。

| 試験 | 結果 |
|---|---|
| 21〜27ch(21〜26ch は 1 分ずつ、27ch は 10 分) | すべてパケットの欠け 0 |
| 16ch・30ch(信号が弱めの局)1 分ずつ | どちらもパケットの欠け 0 |
| 32ch(県外の局で、信号がとても弱い)5 分 | パケットの欠け 0。以前の版(硬判定)では、ほとんど受信できませんでした |

16ch・30ch・32ch ではゲインを上げています(32ch は `--lna 14 --mix 15 --vga 13`)。

以前の版(硬判定)では、27ch の 2 時間連続や、21〜27ch の各局 10 分などの長い試験をして、欠け 0 でした。今の版では 10 分より長い受信は試していません。16ch の 5 分間の記録を両方の版で処理し、以前の版の出力と同じ内容になる(先頭と末尾は今の版のほうが少し長い)ことを確かめています。

### 実験環境

表の結果は、次の環境で得たものです。

| 項目 | 内容 |
|---|---|
| 受信機 | Airspy Mini(ファームウェア v1.0.0-rc10-0-g946184a) |
| 受信機の接続 | USB 2.0(480 Mbps)、ハブを介さない |
| アンテナ | 屋根の上の UHF 用八木アンテナ。ブースターなし。FM のアンテナとまとめた線を、もう 1 台の受信機などと分けて使用(分配の構成と損失は未確認) |
| 受信場所 | 東京都内の、東京スカイツリーを目視できる場所 |
| 日時 | 2026 年 12 月 26 日 夕方〜夜 |
| CPU | Intel Core i5-7500(4 コア 4 スレッド、最大 3.8 GHz、L3 6 MB)。周波数の制御は intel_pstate の powersave |
| メモリ | 16 GB |
| OS | Ubuntu 20.04.6 LTS、Linux 5.15.0-139-generic |
| ソフト | conda-forge の Python 3.12.16、numpy 2.5.5、GNU Radio 3.10.12.0(gnuradio-core)、volk 3.3.0、libairspy 1.0.10、libusb 1.0.30 |
| gr-isdbt | [Iwancof/gr-isdbt](https://github.com/Iwancof/gr-isdbt) 40a23e8 |

同じ版をそろえるには、「インストールの例」のコマンドで `python=3.12.16 numpy=2.5.5 gnuradio-core=3.10.12.0 libairspy=1.0.10` のように版を指定します。受信のコマンドは次のとおりです。

```bash
python3 oneseg_record.py --serial <シリアル番号> --ch 27 --seconds 600 -o ch27.ts                              # 21〜27ch(既定のゲイン)
python3 oneseg_record.py --serial <シリアル番号> --ch 16 --seconds 60 --lna 12 --mix 12 --vga 9 -o ch16.ts
python3 oneseg_record.py --serial <シリアル番号> --ch 30 --seconds 60 --lna 14 --mix 14 --vga 11 -o ch30.ts
python3 oneseg_record.py --serial <シリアル番号> --ch 32 --seconds 300 --lna 14 --mix 15 --vga 13 -o ch32.ts
python3 tools/tscheck.py ch27.ts ch16.ts ch30.ts ch32.ts                                                    # 欠けの数を調べる
```

よいゲインは、場所とアンテナによって違います。

### 試験信号

いろいろな放送の設定の信号を計算で作り、受信した TS を元の TS と 1 バイトずつ比べる試験があります。Airspy も電波も使いません。

```bash
python3 tools/test_signals.py          # 主な組み合わせ
python3 tools/test_signals.py --all    # ガードインターバル × 符号化率 × 時間インターリーブ × 変調のすべて
```

信号を作る部分(tools/gen_test_signal.py)は、gr-isdbt の送信ブロックを使わずに規格から書いています。ただし、パケットの区切りとフレームの先頭の関係は、日本の実際の放送を調べて合わせました。ほかの設定でも同じだという前提で作っています。

### CPU の負荷

CPU の負荷は、CPU の種類やそのときのクロックによって変わります。次の値は 1 台のマシンでの実測で、目安です。Raspberry Pi などの小型機では試していません。

Core i5-7500(省電力の設定、ほかの処理も動いている状態)で、CPU は 1〜10 分の試験で 0.5〜0.9 コア、27ch 10 分の平均は 0.82 コアでした。同じ記録データを処理したときの CPU 時間は、以前の版(硬判定)より約 2 割増えています。メモリ(RSS)は約 100MB でした。

信号の無いチャンネルでは、始めの約 2 秒は休みなく信号を探し、そのあとは約 0.1 秒おきに探します。雑音のファイルを実時間の速さで処理したときの CPU は、休みなく探していた以前の 0.46 コアから 0.30 コアに下がりました(同じ条件で普通に受信しているときは 0.32 コア)。残りは、おもにサンプルを受け取って帯域を絞る処理の負荷です。

gr-isdbt は、誤り訂正しきれなかったパケットを印(TEI)を付けずに捨てます。TEI では受信の良し悪しが分からないので、`tools/tscheck.py` は放送の時刻情報から欠けた数(lost)を計算します。この数は、受信したままの TS でだけ正しく出ます。局を取り出したりヌルパケットを除いたりした TS では、除いた分も欠けに数えてしまいます。

## 制限

- モード 3 だけに対応しています(モード 1・2 は受信できません)
- ワンセグの変調は QPSK と 16QAM だけに対応しています
- 受信中に放送の設定が変わっても切り替えません(知らせる表示だけ出します)
- Airspy のサンプルレートは 3 Msps(実数 6 Msps)に固定しています
- フルセグ(残りの 12 セグメント)は扱いません

## 注意

- 録った TS には放送の内容がそのまま入っています。著作権法の範囲で、私的に使ってください
- 受信した放送をインターネットなどで配ることはしないでください

## 開発について

このツールは、[Claude Code](https://claude.com/claude-code)(Anthropic の AI コーディングツール)を使って作りました。コード、試験、ドキュメントは、作者の指示と確認のもとで Claude Code が書いています。実際の放送での動作は、作者の環境で確かめました(「確かめたこと」を見てください)。

## ライセンス

Copyright (C) 2026 tomolab

GPL v3 以降(GPL-3.0-or-later、gr-isdbt と同じ)。[LICENSE](LICENSE) を見てください。

- パイロット信号の値を作る関数(airspy_oneseg/oneseg_rx.py の `_pilot_values`)は、gr-isdbt の C++ のコードを Python に書き直したものです
- gr-isdbt、GNU Radio、libairspy はこのリポジトリに含めていません。それぞれのライセンスに従って別に入れてください

## 謝辞

- [gr-isdbt](https://github.com/git-artes/gr-isdbt)(ARTES、ウルグアイ共和国大学)と、その派生の [tildearrow/gr-isdbt](https://github.com/tildearrow/gr-isdbt)、[Iwancof/gr-isdbt](https://github.com/Iwancof/gr-isdbt)。誤り訂正の RS 復号にこのブロックを使っています。以前の版では、ビタビ復号などのブロックも使っていました
- [Iwancof/HackRFOneSegTuner](https://github.com/Iwancof/HackRFOneSegTuner)。HackRF でワンセグを受信するこのプロジェクトを出発点にしました(コードは含んでいません)
