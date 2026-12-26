// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 tomolab
// ワンセグ(ISDB-T 部分受信)を受信して TS に保存する。Python 版(oneseg_record.py)と同じ使い方の C++ 版。
//   受信機またはファイル → OFDM 復調・軟判定 → 誤り訂正 → TS
#include <chrono>
#include <csignal>
#include <cstdlib>
#include <cstring>
#include <memory>
#include <string>
#include <time.h>
#include "ofdm.hpp"

std::atomic<bool> g_stop{false};

static double cpu_seconds() {
    timespec t;
    clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &t);
    return t.tv_sec + t.tv_nsec * 1e-9;
}

static const char *USAGE =
    "使い方: oneseg_rx --serial X --ch N -o 出力.ts [オプション]\n"
    "  --serial X          Airspy のシリアル番号(16 進、必須)。環境変数 ONESEG_SERIAL でもよい\n"
    "  --ch N / --freq Hz  UHF チャンネル、または中心周波数\n"
    "  --region jp|americas  --ch の番号の付け方(既定 jp: 13〜62、americas: 14〜69)\n"
    "  --bandwidth 6|7|8   チャンネルの幅 [MHz](既定 6)\n"
    "  --gi auto|1/4|1/8|1/16|1/32  ガードインターバル(既定 auto)\n"
    "  --seconds S         録る秒数。省くと Ctrl-C まで\n"
    "  --lna/--mix/--vga N ゲイン(既定 10 / 10 / 8)\n"
    "  --raw-file F        試験用: Airspy の実数 int16(6 Msps)のファイルを読む\n"
    "  --iq-file F         試験用: 複素 float32 のファイルを読む(--iq-rate、既定 3e6)\n"
    "  --u8-file F         試験用: 複素 uint8 のファイルを読む(rtl_sdr の記録。6MHz 幅なら 2031746 sps)\n"
    "  -q                  同期などの表示を出さない\n";

static bool is_protected(uint64_t serial) {                        // ONESEG_PROTECT_SERIALS(カンマ区切り)にあるか
    const char *p = getenv("ONESEG_PROTECT_SERIALS");
    while (p && *p) {
        char *end;
        const uint64_t v = strtoull(p, &end, 16);
        if (end != p && v == serial) return true;
        p = strchr(end, ',');
        if (p) p++;
    }
    return false;
}

int main(int argc, char **argv) try {
    std::string out, raw, iq, u8, region = "jp", gi = "auto", serial = getenv("ONESEG_SERIAL") ? getenv("ONESEG_SERIAL") : "";
    int ch = 0, bandwidth = 6, lna = 10, mix = 10, vga = 8;
    double seconds = 0, freq = 0, iq_rate = 3e6;
    bool quiet = false;
    for (int i = 1; i < argc; i++) {
        const std::string a = argv[i];
        if (a == "-h" || a == "--help") {
            fputs(USAGE, stdout);
            return 0;
        }
        if (a == "-q" || a == "--quiet") {
            quiet = true;
            continue;
        }
        if (i + 1 >= argc) throw std::runtime_error(a + " の値がありません");
        const std::string v = argv[++i];
        if (a == "--serial") serial = v;
        else if (a == "--ch") ch = std::stoi(v);
        else if (a == "--freq") freq = std::stod(v);
        else if (a == "--region") region = v;
        else if (a == "--bandwidth") bandwidth = std::stoi(v);
        else if (a == "--gi") gi = v;
        else if (a == "--seconds") seconds = std::stod(v);
        else if (a == "--lna") lna = std::stoi(v);
        else if (a == "--mix") mix = std::stoi(v);
        else if (a == "--vga") vga = std::stoi(v);
        else if (a == "--raw-file") raw = v;
        else if (a == "--iq-file") iq = v;
        else if (a == "--iq-rate") iq_rate = std::stod(v);
        else if (a == "--u8-file") u8 = v;
        else if (a == "-o" || a == "--output") out = v;
        else throw std::runtime_error("知らないオプション: " + a);
    }
    if (out.empty() || (ch == 0) == (freq == 0)) {
        fputs(USAGE, stderr);
        return 2;
    }
    if (region != "jp" && region != "americas") throw std::runtime_error("--region は jp か americas です");
    if (bandwidth < 6 || bandwidth > 8) throw std::runtime_error("--bandwidth は 6、7、8 です");
    if (ch) {
        const int lo = region == "jp" ? 13 : 14, hi = region == "jp" ? 62 : 69;
        if (ch < lo || ch > hi) throw std::runtime_error("--ch は " + std::to_string(lo) + "〜" + std::to_string(hi) + " です");
        if (bandwidth != 6) throw std::runtime_error("--ch は 6MHz 幅の地域だけです。--freq で指定してください");
        freq = 473.142857e6 + (ch - lo) * 6e6;
    }
    int guard = 0;
    if (gi != "auto") {
        guard = gi == "1/4" ? 4 : gi == "1/8" ? 8 : gi == "1/16" ? 16 : gi == "1/32" ? 32 : -1;
        if (guard < 0) throw std::runtime_error("--gi は auto、1/4、1/8、1/16、1/32 のどれかです");
    }
    signal(SIGINT, [](int) { g_stop = true; });
    signal(SIGTERM, [](int) { g_stop = true; });

    const bool file = !raw.empty() || !iq.empty() || !u8.empty(), real = iq.empty() && u8.empty();
    const double rate = !iq.empty() ? iq_rate : !u8.empty() ? 512e6 * bandwidth / 6 / 63 / (bandwidth == 6 ? 4 : 16 / 3.0) : 6e6;
    FILE *f = fopen(out.c_str(), "wb");
    if (!f) throw std::runtime_error(out + " に書けません");

    std::unique_ptr<Layer> layer;
    struct { long ok = 0, corrected = 0, bad = 0; } total;
    auto finish = [&] {
        if (!layer) return;
        layer->finish();
        total.ok += layer->ok, total.corrected += layer->corrected, total.bad += layer->bad;
        layer.reset();
    };
    // FFT の準備に時間がかかるので、受信を始める前に作る
    Receiver rx(real, rate, freq, bandwidth, guard, quiet, [&](Symbol &&s) {
        if (s.is_config) {                                         // 同期を取り直したときも、ここから新しく始める
            finish();
            layer.reset(new Layer(s.params, f));
        } else {
            layer->symbol(s.soft.data());
        }
    });
    std::unique_ptr<Input> in;
    if (file) {
        const Format format = !iq.empty() ? Format::F32 : !u8.empty() ? Format::U8 : Format::S16;
        in.reset(new FileInput(!iq.empty() ? iq : !u8.empty() ? u8 : raw, format, (long)(seconds * rate) * (real ? 1 : 2)));
    } else {
#ifdef WITH_AIRSPY
        if (serial.empty()) throw std::runtime_error("--serial(または ONESEG_SERIAL)で Airspy のシリアル番号を指定してください");
        const uint64_t id = std::stoull(serial, nullptr, 16);
        if (is_protected(id)) throw std::runtime_error("このシリアル番号は ONESEG_PROTECT_SERIALS で保護されています");
        in.reset(new AirspyInput(id, freq, lna, mix, vga, seconds, quiet));
#else
        (void)lna, (void)mix, (void)vga, (void)is_protected;
        throw std::runtime_error("Airspy に対応せずにビルドされています");
#endif
    }
    const auto t0 = std::chrono::steady_clock::now();
    const double cpu0 = cpu_seconds();
    std::string error;
    try {
        rx.run(*in);
    } catch (const std::exception &e) {
        error = e.what();
    }
    in.reset();
    finish();
    fclose(f);
    fprintf(stderr, "終了: %.1f 秒, CPU %.1f 秒, %ld KB → %s, フレーム %ld(同期語の誤り %ld、同期の取り直し %ld)\n",
            std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count(), cpu_seconds() - cpu0, total.ok * 188 / 1024,
            out.c_str(), rx.frames, rx.slips, rx.reacquired);
    fprintf(stderr, "パケット: 正常 %ld(うち訂正 %ld)、直せず捨てた %ld、SN 比 %.1f dB\n", total.ok, total.corrected, total.bad, rx.snr);
    if (!error.empty()) throw std::runtime_error(error);
    if (rx.frames == 0) throw std::runtime_error("ワンセグの信号に同期できませんでした");
    return 0;
} catch (const std::invalid_argument &) {
    fprintf(stderr, "エラー: オプションの値が数として読めません\n");
    return 1;
} catch (const std::exception &e) {
    fprintf(stderr, "エラー: %s\n", e.what());
    return 1;
}
