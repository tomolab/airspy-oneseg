# airspy-oneseg

Airspy Mini で日本の地上デジタル放送のワンセグ(ISDB-T 部分受信)を受信し、TS ファイルに保存するツールです。C++ で書いています。

- **軽い**: Core i5-7500 での実測で、CPU の使用量は 1 コアの約 6%、メモリは約 10 MB です
- **弱い電波でも受信しやすい**: 誤り訂正に軟判定を使います([どれくらい違うか](docs/TECHNICAL.md#硬判定との比較))
- **必要なものが少ない**: ライブラリは FFTW と libairspy だけです。GNU Radio は使いません
- **ほかの Airspy を誤って開かない**: シリアル番号で指定して開きます。開かないシリアル番号を決めておくこともできます

[Claude Code](https://claude.com/claude-code) を使って作りました。

[English](README.en.md)

## 2 つの版

| ブランチ | 内容 |
|---|---|
| `main`(このページ) | C++ 版 |
| [`python`](https://github.com/tomolab/airspy-oneseg/tree/python) | 以前の Python 版(GNU Radio と gr-isdbt を使用)。RTL-SDR からの受信(試験的)は、この版だけが対応しています |

2026 年 12 月 27 日に、`main` を Python 版から C++ 版に入れ替えました。`oneseg_record.py` を使っていた場合は、`git switch python` で以前の版に切り替えられます。C++ 版のオプションは Python 版とほぼ同じです。

## しくみ

![Airspy Mini から TS までの処理の流れ: 受け取ったサンプルをそのまま FFT して中央の 432 本を取り出し、伝送路の推定と軟判定をして、ビタビ復号と RS 復号で誤りを直して TS にする](docs/pipeline.svg)

受信機のサンプルを、レートの変換やフィルターを通さずにそのまま FFT にかけ、中央の 1 セグメントのキャリアだけを取り出します。

- [復調の手順](docs/DEMODULATION.md): 電波から TS を取り出すまでの計算を順に説明。規格や論文へのリンクもあります
- [技術メモ](docs/TECHNICAL.md): 作り方の理由、処理を軽くする工夫、測定結果
- [ソースコードの構成](cpp/README.md)

## 必要なもの

- Airspy Mini(Airspy R2 は未確認)と UHF アンテナ
- Linux(Ubuntu 20.04 で確認)
- C++17 のコンパイラ(g++ 11.5 と 15.3 で確認)と make
- FFTW 3(単精度の `fftw3f`)
- libairspy(1.0.10 で確認)
- Python 3 と numpy(`tools/` の試験を使うときだけ。受信には要りません)

## インストール

conda-forge のライブラリを使い、システムのパッケージに手を加えずに入れる例です。

```bash
# 環境を作る(Miniforge などが入っているとして)
mamba create -n oneseg -c conda-forge cxx-compiler make fftw libairspy python numpy
mamba activate oneseg

git clone https://github.com/tomolab/airspy-oneseg.git
cd airspy-oneseg
make -C cpp PREFIX="$CONDA_PREFIX"
```

`cpp/oneseg_rx` ができます。FFTW と libairspy の開発用ファイルがシステムに入っていれば、`PREFIX` は要りません。libairspy がなければ `make -C cpp AIRSPY=0` で、ファイルの処理だけができるプログラムを作れます。

ビルドした機械の CPU に合わせた命令を使うので(`-march=native`)、別の機械で使うときはそこでビルドし直してください。

USB の権限(udev ルール)は libairspy の説明に従って設定してください。

## 使い方

```bash
# シリアル番号は airspy_info などで確かめる
./cpp/oneseg_rx --serial 0x0123456789abcdef --ch 27 --seconds 60 -o ch27.ts

# --seconds を省くと Ctrl-C で止めるまで録る
./cpp/oneseg_rx --serial 0x0123456789abcdef --ch 27 -o ch27.ts

# 録れた TS を確かめる(欠けたパケットの数 lost、連続性カウンタの飛びなど)
python3 tools/tscheck.py ch27.ts
```

| オプション | 意味 |
|---|---|
| `--serial` | Airspy のシリアル番号(16 進、必須)。環境変数 `ONESEG_SERIAL` でもよい |
| `--ch` / `--freq` | UHF チャンネル(日本は 13〜62)、または中心周波数 [Hz] |
| `-o` / `--output` | 出力する TS ファイル(必須) |
| `--region` | `--ch` の番号の付け方。`jp`(日本、既定)か `americas`(中南米など。14ch が日本の 13ch と同じ周波数) |
| `--bandwidth` | チャンネルの幅 6 / 7 / 8 [MHz](既定 6。6 以外では `--freq` を使う) |
| `--gi` | ガードインターバル。既定は `auto`(自動で判別) |
| `--seconds` | 録る秒数。省くと SIGINT / SIGTERM まで |
| `--lna` `--mix` `--vga` | ゲイン(既定 10 / 10 / 8。AGC は使わない) |
| `--raw-file` | Airspy の実数 int16(6 Msps)のファイルを読む |
| `--iq-file` `--iq-rate` | 複素 float32 の IQ ファイル(チャンネル中心が 0Hz、既定 3 Msps)を読む |
| `--u8-file` | 複素 uint8 のファイル(RTL-SDR の `rtl_sdr` の記録)を読む |
| `-q` | 同期などの表示を出さない |

ファイルを読むときも `--ch` か `--freq` が必要です。周波数のずれから水晶のずれを求めるのに使います。

チャンネルの中心周波数は 473.142857 + (ch − 13) × 6 MHz です(27ch なら 557.142857 MHz)。

### 終わったときの表示

```
終了: 60.5 秒, CPU 3.5 秒, 3002 KB → ch22.ts, フレーム 258(同期語の誤り 0、同期の取り直し 0)
パケット: 正常 16356(うち訂正 0)、直せず捨てた 0、SN 比 28.8 dB
```

- **直せず捨てた**: 誤り訂正で直しきれなかったパケットの数です。0 なら欠けはありません
- **うち訂正**: 誤りがあったものの、直せたパケットの数です。多いときは余裕が少ない状態です
- **同期の取り直し**: 受信の途中で同期が外れ、始めからやり直した回数です。外れているあいだの分は失われます

libairspy や受け取り側でサンプルの取りこぼしがあったときは、その数も表示します。

受信中に Airspy が抜けるなどしてデータが来なくなると、最長で約 5 秒待ってからエラーを表示し、終了コード 1 で終わります。それまでに受けた分は保存されます。この動きは、データが途絶えた状態を模擬して確かめたもので、実際に USB を抜く試験はしていません。

### 環境変数

| 変数 | 意味 |
|---|---|
| `ONESEG_SERIAL` | `--serial` を省いたときに使うシリアル番号 |
| `ONESEG_PROTECT_SERIALS` | 開かないシリアル番号(16 進、カンマ区切り)。ほかの用途で使っている Airspy を書いておく |

### 再生

保存した TS は、映像 H.264・音声 HE-AAC のワンセグの TS です。ffplay や VLC などで再生できます。字幕(ARIB 字幕)も TS に入っています。

### 日本以外の国(試験的)

日本と同じ ISDB-T のモード 3 で、部分受信(ワンセグ)のある放送なら受信できる見込みです。ガードインターバル・変調(QPSK / 16QAM)・符号化率・時間インターリーブは、受信した信号から自動で判別します。

```bash
# 中南米など、6MHz 幅で 14ch = 470〜476MHz の地域
./cpp/oneseg_rx --serial 0x0123456789abcdef --region americas --ch 27 -o out.ts

# 8MHz 幅の地域。中心周波数を Hz で指定する
./cpp/oneseg_rx --serial 0x0123456789abcdef --bandwidth 8 --freq 586e6 -o out.ts
```

**海外の実際の放送では確かめていません。**計算で作った試験信号だけで確かめています(下の「試験信号」)。実際の周波数は国や局によって違うので、現地の情報を見てください。DVB-T、ATSC、DTMB の国では使えません。

現地で試した結果や、`--iq-file` で読める短い IQ ファイルの情報があると助かります。

### RTL-SDR(試験的)

C++ 版は RTL-SDR を直接には開けません。`rtl_sdr` でいったんファイルに記録すれば処理できます。

```bash
rtl_sdr -f 557142857 -s 2031746 -n 121904760 ch27.u8          # 27ch を 60 秒
./cpp/oneseg_rx --ch 27 --u8-file ch27.u8 -o ch27.ts
```

サンプルレートは 6 MHz 幅なら 2031746 sps にしてください。直接受信したいときは [`python` ブランチ](https://github.com/tomolab/airspy-oneseg/tree/python)を使います。

**RTL-SDR の実機ではまだ確かめていません。**計算で作った信号だけで確かめています。

## 確かめたこと

Airspy Mini で、実際の放送を受信した結果です。

| チャンネル | 時間 | パケット | 途中の欠け | SN 比 | ゲイン(LNA / MIX / VGA) |
|---|---|---|---|---|---|
| 21〜26 | 1 分ずつ | 16,349〜16,402 | すべて 0 | 29〜33 dB | 10 / 10 / 8 |
| 27 | 10 分 | 165,759 | 0 | 36 dB | 10 / 10 / 8 |
| 16 | 1 分 | 16,402 | 0 | 24 dB | 12 / 12 / 9 |
| 30(県外の局) | 1 分 | 16,356 | 0 | 22 dB | 14 / 14 / 11 |
| 32(県外の局、電波がとても弱い) | 5 分 | 82,793 | 0(約 40% のパケットで訂正が必要) | 8 dB | 14 / 15 / 13 |

「途中の欠け」は、`tools/tscheck.py` が放送の時刻情報から計算した数です。10 分より長い受信は、C++ 版ではまだ試していません。

16ch の 5 分間の記録を C++ 版と Python 版で処理した出力は、同じ内容でした。

受信した場所は、東京都内の、東京スカイツリーを目視できる場所です。電波の条件がよいので、送信所から遠い場所や見通せない場所では、結果が変わることがあります。

表の試験のあとで、録画を止めたときの処理だけを直しました。以前は、途中までしか届いていない最後のパケットも復号しようとして、「直せず捨てた」に 1 個数えることがありました。直した版は、記録したデータで止める時刻を 120 通りに変えて確かめ、27ch と 32ch も 1 分ずつ受信し直しました。どれも「直せず捨てた」は 0 でした。

### 実験環境

| 項目 | 内容 |
|---|---|
| 受信機 | Airspy Mini(ファームウェア v1.0.0-rc10-0-g946184a) |
| 受信機の接続 | USB 2.0(480 Mbps)、ハブを介さない |
| アンテナ | 屋根の上の UHF 用八木アンテナ。ブースターなし。FM のアンテナとまとめた線を、もう 1 台の受信機などと分けて使用(分配の構成と損失は未確認) |
| 受信場所 | 東京都内の、東京スカイツリーを目視できる場所 |
| 日時 | 2026 年 12 月 27 日 昼 |
| CPU | Intel Core i5-7500(4 コア 4 スレッド、最大 3.8 GHz、L3 6 MB)。周波数の制御は intel_pstate の powersave |
| メモリ | 16 GB |
| OS | Ubuntu 20.04.6 LTS、Linux 5.15.0-139-generic |
| コンパイラ | g++ 11.5.0 |
| ライブラリ | conda-forge の FFTW 3.3.11、libairspy 1.0.10、libusb 1.0.30 |

同じ版をそろえるには、「インストール」のコマンドで `fftw=3.3.11 libairspy=1.0.10 libusb=1.0.30` のように指定します。受信のコマンドは次のとおりです。

```bash
./cpp/oneseg_rx --serial <シリアル番号> --ch 27 --seconds 600 -o ch27.ts                              # 21〜27ch(既定のゲイン)
./cpp/oneseg_rx --serial <シリアル番号> --ch 16 --seconds 60 --lna 12 --mix 12 --vga 9 -o ch16.ts
./cpp/oneseg_rx --serial <シリアル番号> --ch 30 --seconds 60 --lna 14 --mix 14 --vga 11 -o ch30.ts
./cpp/oneseg_rx --serial <シリアル番号> --ch 32 --seconds 300 --lna 14 --mix 15 --vga 13 -o ch32.ts
python3 tools/tscheck.py ch27.ts ch16.ts ch30.ts ch32.ts                                              # 欠けの数を調べる
```

よいゲインは、場所とアンテナによって違います。

同じサンプルで何度も試すには、libairspy に付いている `airspy_rx` で記録します(1 秒あたり 12 MB)。

```bash
airspy_rx -s 0x<シリアル番号> -f 557.142857 -a 3000000 -t 3 -l 10 -m 10 -v 8 -n 60000000 -r ch27.raw   # 10 秒
./cpp/oneseg_rx --ch 27 --raw-file ch27.raw -o ch27.ts
```

`-t 3` は変換前の実数のサンプルです。`-p 1` を付けると詰めた形式で受け取りますが、ファイルの形式は同じです。

### 試験信号

いろいろな放送の設定の信号を計算で作り、受信した TS を元の TS と 1 バイトずつ比べる試験があります。Airspy も電波も使いません。

```bash
python3 tools/test_signals.py          # 主な組み合わせ(30 通り)
python3 tools/test_signals.py --all    # ガードインターバル × 符号化率 × 時間インターリーブ × 変調のすべて(160 通り)
```

どちらもすべて一致しました。信号の始まりと終わりの境目は比べていません。

信号を作る部分(tools/gen_test_signal.py)は、gr-isdbt の送信ブロックを使わずに規格から書いています。ただし、パケットの区切りとフレームの先頭の関係は、日本の実際の放送を調べて合わせました。ほかの設定でも同じだという前提で作っています。

### CPU の負荷

27ch の 10 分の受信で、使った CPU 時間は 34.8 秒(1 コアの約 6%)でした。同じ記録の処理にかかる CPU 時間は、Python 版の約 1/4.5 です。CPU の種類やそのときのクロックで変わるので、目安として見てください。Raspberry Pi などの小型機では試していません。

信号の無いチャンネルでは、始めの 2 秒は休みなく同期を探すので 1 コアの 6 割ほどを使います。そのあとは 0.1 秒おきに探し、約 2% に下がります(雑音のファイルで測った値)。

### 欠けの数え方

誤り訂正しきれなかったパケットは、印(TEI)を付けずに捨てます。出力した TS だけからは TEI で受信の良し悪しが分からないので、`tools/tscheck.py` は放送の時刻情報から欠けた数(lost)を計算します。この数は、受信したままの TS でだけ正しく出ます。局を取り出したりヌルパケットを除いたりした TS では、除いた分も欠けに数えてしまいます。

## 制限

- モード 3 だけに対応しています(モード 1・2 は受信できません)
- ワンセグの変調は QPSK と 16QAM だけに対応しています
- 受信中に放送の設定が変わっても切り替えません(知らせる表示だけ出します)
- Airspy のサンプルレートは 3 Msps(実数 6 Msps)に固定しています
- RTL-SDR を直接には開けません
- フルセグ(残りの 12 セグメント)は扱いません

## 注意

- 録った TS には放送の内容がそのまま入っています。著作権法の範囲で、私的に使ってください
- 受信した放送をインターネットなどで配ることはしないでください

## 開発について

このツールは、[Claude Code](https://claude.com/claude-code)(Anthropic の AI コーディングツール)を使って作りました。コード、試験、ドキュメントは、作者の指示と確認のもとで Claude Code が書いています。実際の放送での動作は、作者の環境で確かめました(「確かめたこと」を見てください)。

## ライセンス

Copyright (C) 2026 tomolab

GPL v3 以降(GPL-3.0-or-later、gr-isdbt と同じ)。[LICENSE](LICENSE) を見てください。

- パイロット信号の値を作る関数(cpp/src/ofdm.hpp の `make_pilots`)と、周波数の並べ替えなどの表(cpp/src/tables.h)は、gr-isdbt のソースをもとにしています
- FFTW と libairspy はこのリポジトリに含めていません。それぞれのライセンスに従って別に入れてください

## 謝辞

- [gr-isdbt](https://github.com/git-artes/gr-isdbt)(ARTES、ウルグアイ共和国大学)と、その派生の [tildearrow/gr-isdbt](https://github.com/tildearrow/gr-isdbt)、[Iwancof/gr-isdbt](https://github.com/Iwancof/gr-isdbt)。Python 版ではブロックを直接使い、C++ 版でもソースを参考にしました
- [Iwancof/HackRFOneSegTuner](https://github.com/Iwancof/HackRFOneSegTuner)。HackRF でワンセグを受信するこのプロジェクトを出発点にしました(コードは含んでいません)
