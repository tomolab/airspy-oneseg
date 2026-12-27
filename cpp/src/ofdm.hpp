// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 tomolab
// ワンセグ(ISDB-T モード 3、中央の 1 セグメント)の OFDM 復調。
//
// レート変換もフィルターも使わない。サンプルに周波数の補正を掛けたものをそのまま FFT し、中央の 432 本だけを取り出す。
// 有効シンボル長(6MHz 幅で 1.008 ms)がちょうど整数のサンプル数になるレートなら、どれでも使える。
#pragma once
#include <cmath>
#include <complex>
#include <cstdio>
#include <deque>
#include <functional>
#include <string>
#include <vector>
#include <fftw3.h>
#include "fec.hpp"
#include "input.hpp"
#include "tables.h"

using cf = std::complex<float>;
using cd = std::complex<double>;

constexpr int CARRIERS = 432;              // 1 セグメントのキャリア数
constexpr int GRID = CARRIERS / 3;         // SP が 4 シンボルで埋める位置(3 本おき)の数
constexpr int PILOTS = GRID / 4;           // 1 シンボルの SP の数
constexpr float PILOT_POWER = 16 / 9.f;    // SP の電力(データの平均は 1)
constexpr float ERROR_FLOOR = 2e-3f;       // 信号に比例する誤差(−27dB)
constexpr float SOFT_SCALE = 5.f;          // 対数尤度比 → int8 の目盛り

// チャネル推定の平滑化(新しい SP の重み)。並行して計算し、次の SP の予測がいちばん当たるものを使う。
// 止まっていれば小さい値、動いていて伝送路が速く変わるときは大きい値が選ばれる
constexpr int NALPHA = 3;
constexpr float ALPHA[NALPHA] = {0.2f, 0.5f, 1.0f};

// 復調した 1 シンボル、または設定の知らせ
struct Symbol {
    bool is_config = false, frame_start = false;
    LayerParams params;
    std::vector<int8_t> soft;
};

class Receiver {
public:
    long symbols = 0, frames = 0, slips = 0, reacquired = 0;
    double snr = 0;                        // 最後に測った SN 比 [dB]

    // real: 実数のサンプルか。rate: サンプルレート。guard: 1/n の n(0 なら自動)。bandwidth: チャンネルの幅 [MHz]
    Receiver(bool real, double rate, double center_hz, int bandwidth, int guard, bool quiet, std::function<void(Symbol &&)> sink)
        : real_(real), rate_(rate), center_(center_hz), want_guard_(guard), quiet_(quiet), sink_(sink) {
        const double exact = rate * 1.008e-3 * 6 / bandwidth;
        n_ = (int)lround(exact);
        if (std::abs(exact - n_) > 1e-3 || n_ < 1024)
            throw std::runtime_error("このサンプルレートでは、有効シンボル長が整数のサンプル数になりません");
        // 実数では、チャンネルの中心が fs/4 に来る。−fs/4 側の像を使うと、複素で受けたときと同じ向きになる
        mid_ = real ? -n_ / 4 : 0;
        shift_ = real ? -0.25 : 0;
        fft_ = fftwf_alloc_complex(n_);
        plan_ = fftwf_plan_dft_1d(n_, fft_, fft_, FFTW_FORWARD, FFTW_MEASURE);
        make_pilots();
        make_carrier_maps();
    }
    ~Receiver() {
        fftwf_destroy_plan(plan_);
        fftwf_free(fft_);
    }

    void run(Input &in) {
        size_t skip = 0;
        double searched = 0;                                       // 信号が見つからないまま探した時間 [秒]
        while (true) {
            while (available() < skip + acquire_length())
                if (!in.more(buf_)) return;
            discard(skip);
            size_t window;
            int sp;
            if (!acquire(window, sp)) {                            // 信号なし: 先へ進んでやり直す。長く続くときは間を空ける
                skip = searched < 2 ? 4 * (size_t)n_ : (size_t)(0.1 * rate_);
                searched += skip / rate_;
                continue;
            }
            skip = 0;
            searched = 0;
            if (!track(in, window, sp)) return;
            reacquired++;
            log("[sync] 同期が外れた → 捕捉からやり直す");
        }
    }

private:
    void log(const std::string &m) const {
        if (!quiet_) fprintf(stderr, "%s\n", m.c_str());
    }

    // ---------- 表の準備 ----------
    // gr-isdbt の ofdm_synchronization_impl.cc の generate_prbs() をもとにした
    // (Copyright 2015-2021 Universidad de la Republica, Uruguay、GPL v3 以降)
    void make_pilots() {                                           // x^11 + x^9 + 1。全帯域の左端から始まる
        int reg = 2047;
        for (int k = 0; k < 6 * CARRIERS + CARRIERS; k++) {
            if (k >= 6 * CARRIERS) pilot_[k - 6 * CARRIERS] = 4 / 3.f * (1 - 2 * (reg & 1));
            reg = (reg >> 1) | ((((reg >> 2) ^ reg) & 1) << 10);
        }
    }
    // 軟判定の並び → キャリア番号。周波数デインターリーブを兼ねる
    void make_carrier_maps() {
        for (int p = 0; p < 4; p++) {                              // p: SP の位置(シンボル番号 mod 4)
            std::vector<char> is_data(CARRIERS, 1);
            for (int k = 3 * p; k < CARRIERS; k += 12) is_data[k] = 0;
            for (int k : TMCC_C) is_data[k] = 0;
            for (int k : AC_C) is_data[k] = 0;
            std::vector<int> data;
            for (int k = 0; k < CARRIERS; k++)
                if (is_data[k]) data.push_back(k);
            for (int c = 0; c < 384; c++) map_[p].push_back(data[PERM[c]]);
        }
    }

    // ---------- サンプルの置き場 ----------
    size_t available() const { return real_ ? buf_.size() : buf_.size() / 2; }
    void discard(size_t samples) { buf_.erase(buf_.begin(), buf_.begin() + samples * (real_ ? 1 : 2)); }

    // buf の start 番目から N 点に e^{-j2π(phase + freq·i)} を掛けて FFT する(位相の単位は周)
    void transform(size_t start, double phase, double freq) {
        constexpr int L = 8, BLOCK = 512;                          // 8 本並べて回し、512 点ごとに正確な値に戻す
        const cd step = std::polar(1.0, -2 * M_PI * freq), jump = std::polar(1.0, -2 * M_PI * freq * L);
        const float jr = jump.real(), ji = jump.imag();
        for (int b = 0; b < n_; b += BLOCK) {
            float r[L], i[L];
            cd w = std::polar(1.0, -2 * M_PI * (phase + freq * b));
            for (int k = 0; k < L; k++, w *= step) r[k] = w.real(), i[k] = w.imag();
            const int len = std::min(BLOCK, n_ - b);
            const float *x = &buf_[(start + b) * (real_ ? 1 : 2)];
            float *o = (float *)(fft_ + b);
            for (int k = 0; k < len; k += L) {
                if (real_)
                    for (int m = 0; m < L; m++) o[2 * (k + m)] = x[k + m] * r[m], o[2 * (k + m) + 1] = x[k + m] * i[m];
                else
                    for (int m = 0; m < L; m++) {
                        const float a = x[2 * (k + m)], c = x[2 * (k + m) + 1];
                        o[2 * (k + m)] = a * r[m] - c * i[m];
                        o[2 * (k + m) + 1] = a * i[m] + c * r[m];
                    }
                for (int m = 0; m < L; m++) {
                    const float t = r[m] * jr - i[m] * ji;
                    i[m] = r[m] * ji + i[m] * jr;
                    r[m] = t;
                }
            }
        }
        fftwf_execute(plan_);
    }
    int bin(int k) const { return ((mid_ - CARRIERS / 2 + k) % n_ + n_) % n_; }

    // ---------- 捕捉 ----------
    static constexpr int ACQ_SYMBOLS = 24;
    size_t acquire_length() const { return (ACQ_SYMBOLS + 10) * (size_t)(n_ + n_ / 4); }

    // シンボルの位置(window: 最初の FFT 窓の先頭)、ガードの長さ、周波数ずれ、SP の位置 sp を求める
    bool acquire(size_t &window, int &sp) {
        // ガードの相関は、中央のセグメントだけを通した信号で取る。隣のセグメントは、実数の入力では
        // 折り返して重なり、周波数ずれを誤らせる。約 1 Msps に間引く
        const int dec = std::max(1, (int)lround(n_ / 1024.0)), taps = 8 * dec + 1;
        std::vector<float> h(taps);
        float gain = 0;
        for (int i = 0; i < taps; i++) {
            double t = i - taps / 2, x = 2 * 330.0 / n_ * t;       // 遮断は中心から 330 本
            h[i] = (t == 0 ? 1 : sin(M_PI * x) / (M_PI * x)) * (0.54 + 0.46 * cos(2 * M_PI * t / taps));
            gain += h[i];
        }
        const size_t total = ((ACQ_SYMBOLS + 2) * (size_t)(n_ + n_ / 4) - taps) / dec;
        std::vector<cf> z(total);
        for (size_t m = 0; m < total; m++) {
            float re = 0, im = 0;
            if (real_) {
                static const float cr[4] = {1, 0, -1, 0}, ci[4] = {0, 1, 0, -1};      // fs/4 ずらす
                for (int i = 0; i < taps; i++) {
                    const size_t a = m * dec + i;
                    re += h[i] * buf_[a] * cr[a & 3];
                    im += h[i] * buf_[a] * ci[a & 3];
                }
            } else {
                for (int i = 0; i < taps; i++) re += h[i] * buf_[2 * (m * dec + i)], im += h[i] * buf_[2 * (m * dec + i) + 1];
            }
            z[m] = cf(re, im) / gain;
        }
        // z での有効シンボル長。割り切れないとき(端数)は、線形補間で合わせる
        const double nz = (double)n_ / dec;
        const int whole = (int)nz;
        const float part = nz - whole;
        std::vector<cd> sum(total - whole - 1);                    // 相関の累積和
        std::vector<double> energy(sum.size());
        cd c = 0;
        double e = 0;
        for (size_t i = 0; i < sum.size(); i++) {
            sum[i] = c;
            energy[i] = e;
            const cf later = z[i + whole] * (1 - part) + z[i + whole + 1] * part;
            c += cd(z[i] * std::conj(later));
            e += 0.5 * (std::norm(z[i]) + std::norm(later));
        }
        double best = 0, frac = 0;
        double start = 0;
        for (int guard : {4, 8, 16, 32}) {
            if (want_guard_ && guard != want_guard_) continue;
            const double gz = nz / guard, sz = nz + gz;
            const int gi = std::max(1, (int)gz);
            for (int t = 0; t < (int)sz; t++) {
                cd p = 0;
                double w = 0;
                for (int s = 0; s < ACQ_SYMBOLS; s++) {
                    const size_t a = (size_t)(t + s * sz + 0.5);
                    if (a + gi >= sum.size()) break;
                    p += sum[a + gi] - sum[a];
                    w += energy[a + gi] - energy[a];
                }
                const double metric = std::abs(p) / (w + 1e-20);
                if (metric > best) best = metric, start = t, guard_ = guard, frac = -std::arg(p) / (2 * M_PI);
            }
        }
        if (best < 0.3) return false;
        s_ = n_ + (double)n_ / guard_;                             // 幅が 8MHz のときなどは端数になる
        advance_ = guard_ == 32 ? n_ / 64 : n_ * 3 / 128;          // 窓をガードの中へ前倒しする量
        window = (size_t)(start * dec) + taps / 2 + n_ / guard_ - advance_;

        // 整数の周波数ずれと SP の位置を、既知のパイロットとの相関で探す
        std::vector<cf> bins(8 * (size_t)n_);
        for (int s = 0; s < 8; s++) {
            const size_t a = window + lround(s * s_);
            transform(a, (shift_ + frac / n_) * a, frac / n_);
            for (int b = 0; b < n_; b++) bins[s * (size_t)n_ + b] = cf(fft_[b][0], fft_[b][1]);
        }
        double top = 0;
        int offset = 0;
        for (int d = -80; d <= 80; d++)
            for (int p = 0; p < 4; p++) {
                double score = 0;
                for (int s = 0; s < 8; s++) {
                    cf prev = 0, acc = 0;
                    for (int k = 3 * ((p + s) % 4); k < CARRIERS; k += 12) {
                        const cf v = bins[s * (size_t)n_ + bin(k + d)] * pilot_[k];
                        acc += v * std::conj(prev);
                        prev = v;
                    }
                    score += std::abs(acc);
                }
                if (score > top) top = score, offset = d, sp = p;
            }
        freq_ = (frac + offset) / n_;
        const double hz = freq_ * rate_;
        // 局部発振とサンプルレートは同じ水晶から作られているので、周波数ずれから標本化のずれも分かる
        clock_error_ = -hz / center_;
        char m[160];
        snprintf(m, sizeof m, "[acq] GI 1/%d、確かさ %.2f、周波数ずれ %+.0f Hz、SP の位置 %d", guard_, best, hz, sp);
        log(m);
        return true;
    }

    // ---------- 追従と復調 ----------
    struct State {
        std::vector<cf> y = std::vector<cf>(CARRIERS);             // FFT の出力(補正済み)
        cf grid[NALPHA][GRID] = {};                                // 3 本おきのチャネル推定値(平滑化の 3 通り)
        float error[NALPHA] = {};                                  // それぞれの予測の誤差
        int use = NALPHA - 1;                                      // いま使っているもの
        float noise = 0;                                           // 雑音の電力
        double pos = 0, nco = 0, phase = 0;                        // 窓の先頭(端数あり)、そこでの位相、位相の揺れ
    };

    // 入力が終わったら false、同期が外れたら true
    bool track(Input &in, size_t window, int sp) {
        State st;
        st.pos = window;
        st.nco = (shift_ + freq_) * window;
        cf prev_tmcc[4] = {};
        std::deque<int> bits;                                      // 直近 204 個の TMCC のビット
        int frame_pos = -1, missed = 0, bad_words = 0;
        long waited = 0;
        bool sending = false;
        for (long n = 0;; n++, symbols++) {
            const long a = lround(st.pos);
            while (available() < (size_t)(a + 2 * n_))
                if (!in.more(buf_)) return false;
            transform(a, st.nco + (shift_ + freq_) * (a - st.pos), freq_);
            extract(st, (st.pos - a) / n_);
            if (n < 4) {
                for (int g = sp; g < GRID; g += 4)
                    for (auto &h : st.grid) h[g] = st.y[3 * g] / pilot_[3 * g];
            } else {
                update_channel(st, sp, n);
            }

            // TMCC: 4 本の差動復調の結果を足す(強いキャリアほど重く数えられる)
            float v = 0;
            for (int i = 0; i < 4; i++) {
                const cf t = st.y[TMCC_C[i]];
                v += (t * std::conj(prev_tmcc[i])).real();
                prev_tmcc[i] = t;
            }
            bits.push_back(v < 0);
            if (bits.size() > 204) bits.pop_front();
            waited++;
            if (frame_pos >= 0) frame_pos = (frame_pos + 1) % 204;
            const bool frame_start = frame_pos == 0;
            if (waited > 204) {
                const int e = sync_errors(bits);
                if (frame_pos < 0) {
                    if (e == 0 && sp == 3 && configure(bits, bad_words)) {     // フレームの最後では SP の位置が 3
                        log("[sync] TMCC フレーム同期");
                        frame_pos = 203;
                        frames++;
                    } else if (waited > 204 * 11) {
                        return true;
                    }
                } else if (frame_pos == 203) {
                    if (e <= 2) {
                        missed = 0;
                        frames++;
                        warn_if_changed(bits);
                    } else {
                        slips++;
                        if (++missed >= 5) return true;
                    }
                }
            }
            if (frame_start) sending = true;
            if (sending) send(st, sp, frame_start);

            sp = (sp + 1) % 4;
            const double step = s_ * (1 + clock_error_);
            st.pos += step;
            st.nco += (shift_ + freq_) * step;
            if (st.pos > 16.0 * s_) {
                const size_t c = (size_t)(st.pos - 2 * s_);
                discard(c);
                st.pos -= c;
            }
        }
    }

    // FFT の出力からキャリアを取り出し、窓の位置の端数と、これまでの位相の揺れを戻す
    void extract(State &st, double fraction) const {
        const float g = 1 / sqrtf(n_);
        cd w = std::polar(1.0, -2 * M_PI * fraction * (CARRIERS / 2) - st.phase);
        const cd step = std::polar(1.0, 2 * M_PI * fraction);
        for (int k = 0; k < CARRIERS; k++, w *= step) {
            const int b = bin(k);
            const float r = w.real() * g, i = w.imag() * g;
            st.y[k] = cf(fft_[b][0] * r - fft_[b][1] * i, fft_[b][0] * i + fft_[b][1] * r);
        }
    }

    // 新しい SP で、位相・タイミング・周波数の補正とチャネル推定を更新する
    void update_channel(State &st, int sp, long n) {
        cf pilot[PILOTS];
        for (int i = 0; i < PILOTS; i++) pilot[i] = st.y[3 * (sp + 4 * i)] / pilot_[3 * (sp + 4 * i)];

        // 両隣の推定値から作った予測と比べて、全体の位相 common と、キャリア 1 本あたりの傾き slope を測る。
        // 同じ位置の古い値と比べると、4 組の SP の間で位相差がたまっても気づけない
        const cf *h = st.grid[st.use];
        cf u = 0, diff[PILOTS], sum = 0;
        float size = 0;
        for (int g = 1; g < GRID; g++) u += h[g] * std::conj(h[g - 1]);
        u /= std::max(std::abs(u), 1e-20f);                        // 隣り合う位置の平均の位相差(遅延の中心)
        for (int i = 1; i < PILOTS - 1; i++) {
            const int g = sp + 4 * i;
            diff[i] = pilot[i] * std::conj((h[g - 1] * u + h[g + 1] * std::conj(u)) * .5f);
            sum += diff[i];
            size += std::abs(diff[i]);
        }
        // パイロットの向きがそろっている度合い(0〜1)。電波が落ち込んで雑音だけになったときに、周波数と窓を動かさない
        const float trust = std::max(0.f, 2 * std::abs(sum) / std::max(size, 1e-20f) - 1);
        // 1 回に回す量には上限を付ける。SP は 4 シンボルで一巡するので、1 シンボルに 90° ずつ回る状態は 360° で元に戻り、
        // 正しい状態と見分けがつかない。電波が落ち込んだあとに、この誤った状態(約 220 Hz のずれ)へ入るのを防ぐ
        const double common = std::max(-0.6, std::min(0.6, (double)std::arg(sum)));
        const cf back = std::polar(1.f, (float)-common);
        double num = 0, den = 0;
        for (int i = 1; i < PILOTS - 1; i++) {
            const float k = 3 * (sp + 4 * i) - CARRIERS / 2;
            const cf d = diff[i] * back;
            num += d.imag() * k;
            den += std::abs(d) * k * k;
        }
        const double slope = num / std::max(den, 1e-20);
        for (cf &v : st.y) v *= back;
        for (cf &v : pilot) v *= back;
        st.phase += common;
        freq_ += 0.02 * trust * common / (2 * M_PI * s_);                  // 続くずれは、少しずつ周波数の補正へ移す
        const double limit = n_ / 2048.0;                          // 傾きは窓の位置のずれ。1 回に動かす量は小さく抑える
        const double shift = trust * std::max(-limit, std::min(limit, 0.05 * slope * n_ / (2 * M_PI)));
        st.pos -= shift;
        st.nco -= (shift_ + freq_) * shift;
        clock_error_ -= 0.002 * shift / s_;

        const float beta = n < 160 ? .1f : .015f;                  // 誤差の平均の速さ。始めは早く落ち着かせる
        for (int a = 0; a < NALPHA; a++) {
            float e2 = 0;
            for (int i = 0; i < PILOTS; i++) {
                cf &v = st.grid[a][sp + 4 * i];
                const cf e = pilot[i] - v;
                e2 += std::norm(e);
                v += ALPHA[a] * e;
            }
            st.error[a] += beta * (e2 / PILOTS - st.error[a]);
        }
        st.use = std::min_element(st.error, st.error + NALPHA) - st.error;
        // 予測の誤差には、新しい SP の雑音と、平滑化した推定値に残る雑音の両方が入っている
        st.noise = st.error[st.use] * PILOT_POWER * (1 - ALPHA[st.use] / 2);
    }

    // ---------- TMCC ----------
    static int field(const std::deque<int> &b, int first, int length) {
        int v = 0;
        for (int i = 0; i < length; i++) v = v << 1 | b[first + i];
        return v;
    }
    static int sync_errors(const std::deque<int> &b) {             // 同期語(反転したものも可)との違い
        const int v = field(b, 1, 16) ^ 0x35ee;
        return std::min(__builtin_popcount(v), 16 - __builtin_popcount(v));
    }
    // 差集合巡回符号 (273,191) を短縮した (184,102) の検査。B20〜B203 が生成多項式で割り切れるか
    static bool parity_ok(const std::deque<int> &b) {
        static const int g[] = {82, 77, 76, 71, 67, 66, 56, 52, 48, 40, 36, 34, 24, 22, 18, 10, 4, 0};
        std::vector<int> r(b.begin() + 20, b.end());
        for (int i = 0; i + 82 < (int)r.size(); i++)
            if (r[i])
                for (int e : g) r[i + 82 - e] ^= 1;
        for (int v : r)
            if (v) return false;
        return true;
    }
    static LayerParams parse(const std::deque<int> &b) {           // 階層 A の設定
        static const int bits[8] = {0, 2, 4, 6, 0, 0, 0, 0}, length[8] = {0, 1, 2, 4, -1, -1, -1, -1};
        LayerParams p;
        p.bits = bits[field(b, 28, 3)];
        p.rate = field(b, 31, 3);
        p.interleave = length[field(b, 34, 3)];
        p.segments = field(b, 37, 4);
        return p;
    }
    bool configure(const std::deque<int> &b, int &bad_words) {
        if (!parity_ok(b)) {                                       // 誤りのないものを 8 フレームまで待つ
            if (++bad_words < 8) return false;
            log("[tmcc] 誤りのない TMCC を受けられない。読めた値のまま進む");
        }
        Symbol s;
        s.is_config = true;
        s.params = params_ = parse(b);
        static const char *rate[8] = {"1/2", "2/3", "3/4", "5/6", "7/8", "?", "?", "?"};
        const char *mod = params_.bits == 2 ? "QPSK" : params_.bits == 4 ? "16QAM" : params_.bits == 6 ? "64QAM" : "?";
        char m[160];
        snprintf(m, sizeof m, "[tmcc] 部分受信 %s、%s %s I=%d", b[27] ? "あり" : "なし", mod, rate[params_.rate], params_.interleave);
        log(m);
        if (!b[27] || params_.segments != 1) throw std::runtime_error("この放送には部分受信(ワンセグ)がありません");
        if ((params_.bits != 2 && params_.bits != 4) || params_.rate > 4 || params_.interleave < 0)
            throw std::runtime_error("この放送の設定には対応していません");
        sink_(std::move(s));
        return true;
    }
    void warn_if_changed(const std::deque<int> &b) {
        if (warned_ || !parity_ok(b)) return;
        const LayerParams p = parse(b);
        if (p.bits == params_.bits && p.rate == params_.rate && p.interleave == params_.interleave && p.segments == params_.segments) return;
        warned_ = true;
        log("[tmcc] 放送の設定が変わった。受信をやり直してください");
    }

    // ---------- 軟判定 ----------
    void send(const State &st, int sp, bool start) {
        const cf *h = st.grid[st.use];
        cf channel[CARRIERS];                                      // 3 本おきから全キャリアへ(4 点の 3 次補間)
        const float c0 = -5 / 81.f, c1 = 60 / 81.f, c2 = 30 / 81.f, c3 = -4 / 81.f;
        float power = 0;
        for (int g = 0; g < GRID; g++) {
            const cf b = h[g], a = g ? h[g - 1] : 2.f * h[0] - h[1];
            const cf c = g + 1 < GRID ? h[g + 1] : 2.f * b - a, d = g + 2 < GRID ? h[g + 2] : 2.f * c - b;
            channel[3 * g] = b;
            channel[3 * g + 1] = a * c0 + b * c1 + c * c2 + d * c3;
            channel[3 * g + 2] = a * c3 + b * c2 + c * c1 + d * c0;
            power += std::norm(b);
        }
        power /= GRID;
        snr = 10 * log10(power / (st.noise + 1e-30));

        Symbol s;
        s.frame_start = start;
        s.soft.resize(384 * params_.bits);
        int8_t *o = s.soft.data();
        const bool qam16 = params_.bits == 4;
        const float weight = SOFT_SCALE * (qam16 ? 0.4f : 2.f) / (st.noise + ERROR_FLOOR * power + 1e-30f);
        const float root = qam16 ? sqrtf(10) : sqrtf(2);
        for (int k : map_[sp]) {
            // 等化で割る代わりに伝送路の共役を掛けて雑音で割る。弱いキャリアの値は 0(不明)に近づく
            const cf z = st.y[k] * std::conj(channel[k]) * (weight * root);
            o[0] = clip(z.real());
            o[1] = clip(z.imag());
            if (qam16) {
                const float g = 2 * std::norm(channel[k]) * weight;
                o[2] = clip(fabsf(z.real()) - g);
                o[3] = clip(fabsf(z.imag()) - g);
            }
            o += params_.bits;
        }
        sink_(std::move(s));
    }
    static int8_t clip(float v) { return (int8_t)std::max(-100.f, std::min(100.f, v)); }

    const bool real_;
    const double rate_, center_;
    const int want_guard_;
    const bool quiet_;
    std::function<void(Symbol &&)> sink_;
    int n_ = 0;                                // 有効シンボル長 [サンプル]
    double s_ = 0;                             // ガードを含むシンボル長 [サンプル]
    int guard_ = 8, advance_ = 0, mid_ = 0;    // mid_: チャンネルの中央の FFT のビン
    double shift_ = 0;                         // 同じ位置を周波数で表したもの [周/サンプル]。窓を動かしたときの位相に効く
    fftwf_complex *fft_;
    fftwf_plan plan_;
    float pilot_[CARRIERS];
    std::vector<int> map_[4];
    std::vector<float> buf_;
    double freq_ = 0, clock_error_ = 0;        // 周波数の補正 [周/サンプル]、標本化のずれ(比)
    LayerParams params_;
    bool warned_ = false;
};
