// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 tomolab
// サンプルの入力。ファイルと Airspy。どちらも、呼ばれるたびに float の列の後ろへ足す
// (実数は 1 個、複素は 2 個で 1 サンプル)。
#pragma once
#include <algorithm>
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <stdexcept>
#include <string>
#include <vector>
#include "queue.hpp"
#ifdef WITH_AIRSPY
#include <libairspy/airspy.h>
#endif

extern std::atomic<bool> g_stop;       // Ctrl-C で true になる

struct Input {
    virtual bool more(std::vector<float> &buf) = 0;     // 終わりなら false
    virtual ~Input() {}
};

enum class Format { S16, F32, U8 };                     // 実数 int16、複素 float32、複素 uint8

class FileInput : public Input {
public:
    // count: 読む値の数(複素は 1 サンプルで 2 個)。0 なら最後まで
    FileInput(const std::string &path, Format format, long count)
        : f_(fopen(path.c_str(), "rb")), format_(format), left_(count > 0 ? count : 1L << 60) {
        if (!f_) throw std::runtime_error(path + " を開けません");
    }
    ~FileInput() override { fclose(f_); }
    bool more(std::vector<float> &buf) override {
        size_t n = std::min(left_, 65536L), o = buf.size(), got;
        if (g_stop || n == 0) return false;
        buf.resize(o + n);
        if (format_ == Format::F32) {
            got = fread(&buf[o], 4, n, f_);
        } else if (format_ == Format::S16) {
            int16_t t[65536];
            got = fread(t, 2, n, f_);
            for (size_t i = 0; i < got; i++) buf[o + i] = t[i] * (1 / 2048.f);
        } else {
            uint8_t t[65536];
            got = fread(t, 1, n, f_);
            for (size_t i = 0; i < got; i++) buf[o + i] = (t[i] - 127.5f) * (1 / 127.5f);
        }
        buf.resize(o + got);
        left_ -= got;
        return got > 0;
    }

private:
    FILE *f_;
    Format format_;
    long left_;
};

#ifdef WITH_AIRSPY
// Airspy から変換前の実数サンプル(6 Msps)を受け取る。ライブラリの IQ 変換は使わない。
// シリアル番号で開く。「最初に見つかった 1 台」は開かない。
class AirspyInput : public Input {
public:
    static constexpr double RATE = 6e6;                 // 実数でのサンプルレート
    static constexpr double WAIT = 0.5, TIMEOUT = 5;    // データを待つ区切りと、あきらめるまでの時間 [秒]

    AirspyInput(uint64_t serial, double freq, int lna, int mix, int vga, double seconds, bool quiet) : quiet_(quiet) {
        check(airspy_open_sn(&dev_, serial), "open");
        check(airspy_set_sample_type(dev_, AIRSPY_SAMPLE_INT16_REAL), "sample_type");
        check(airspy_set_samplerate(dev_, 3000000), "samplerate");         // 複素での値で指定する
        check(airspy_set_freq(dev_, (uint32_t)(freq + 0.5)), "freq");
        check(airspy_set_lna_agc(dev_, 0), "lna_agc");
        check(airspy_set_mixer_agc(dev_, 0), "mixer_agc");
        check(airspy_set_lna_gain(dev_, lna), "lna");
        check(airspy_set_mixer_gain(dev_, mix), "mix");
        check(airspy_set_vga_gain(dev_, vga), "vga");
        skip_ = (size_t)(RATE / 2);                                        // 始めの 0.5 秒は安定しないので捨てる
        left_ = seconds > 0 ? (long)(seconds * RATE) : 1L << 60;
        check(airspy_start_rx(dev_, callback, this), "start_rx");
    }
    ~AirspyInput() override {
        airspy_stop_rx(dev_);
        airspy_close(dev_);
        if (!quiet_ || dropped_ || discarded_)
            fprintf(stderr, "airspy: libairspy の取りこぼし %llu、受け取り側で捨てた %llu サンプル\n",
                    (unsigned long long)dropped_, (unsigned long long)discarded_);
    }
    bool more(std::vector<float> &buf) override {
        std::vector<int16_t> t;
        // 受信機が抜けると、何の知らせもなくデータが来なくなる。短く区切って待ち、Ctrl-C と途絶を確かめる
        for (double waited = 0;; waited += WAIT) {
            if (g_stop || left_ <= 0) return false;
            if (q_.pop_for(t, WAIT)) break;
            if (airspy_is_streaming(dev_) != AIRSPY_TRUE || waited + WAIT >= TIMEOUT)
                throw std::runtime_error("Airspy からデータが来なくなりました(抜けていないか確かめてください)");
        }
        size_t i = std::min<size_t>(skip_, t.size()), n = t.size() - i, o = buf.size();
        skip_ -= i;
        buf.resize(o + n);
        for (size_t k = 0; k < n; k++) buf[o + k] = t[i + k] * (1 / 2048.f);
        left_ -= n;
        return true;
    }

private:
    static int callback(airspy_transfer *t) {
        auto *self = (AirspyInput *)t->ctx;
        auto *p = (const int16_t *)t->samples;
        self->dropped_ += t->dropped_samples;
        if (!self->q_.try_push(std::vector<int16_t>(p, p + t->sample_count))) self->discarded_ += t->sample_count;
        return 0;
    }
    void check(int r, const char *what) {
        if (r == AIRSPY_SUCCESS) return;
        if (dev_) airspy_close(dev_);
        throw std::runtime_error(std::string("airspy ") + what + " 失敗: " + airspy_error_name((airspy_error)r));
    }
    airspy_device *dev_ = nullptr;
    Queue<std::vector<int16_t>> q_{200};
    std::atomic<uint64_t> dropped_{0}, discarded_{0};
    size_t skip_;
    long left_;
    bool quiet_;
};
#endif
