// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 tomolab
// 軟判定の値から TS のパケットを取り出す(時間デインターリーブ以降)。
// 軟判定の値は int8 で、正なら 0、負なら 1、絶対値が確からしさ、0 は不明。
#pragma once
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <vector>

// ---------- ビタビ復号 ----------
// 拘束長 7、生成多項式 171・133(8 進)。窓ごとに独立に復号し、前後の重なりは捨てる。
// 状態は直近の 6 ビットで、新しいビットが最上位。特別な命令は使わず、コンパイラの自動ベクトル化に任せる。
class Viterbi {
public:
    static constexpr int KEEP = 2016, OVERLAP = 144, WINDOW = KEEP + 2 * OVERLAP;     // [ビット]

    Viterbi() : decisions_(WINDOW) {
        for (int j = 0; j < 32; j++) {
            int reg = 2 * j;                                       // 入力 0、前の状態 2j のときのレジスタ
            sign_x_[j] = __builtin_parity(reg & 0171) ? -1 : 1;
            sign_y_[j] = __builtin_parity(reg & 0133) ? -1 : 1;
        }
    }
    // soft: X, Y の順に 2×WINDOW 個 → 中央の KEEP ビット(1 要素 1 ビット)
    void run(const int8_t *soft, uint8_t *out) {
        int16_t score[64] = {0}, next[64], bm[32];
        for (int i = 0; i < WINDOW; i++) {
            const int16_t x = soft[2 * i], y = soft[2 * i + 1];
            uint8_t *d = decisions_[i].from;
            for (int j = 0; j < 32; j++) bm[j] = sign_x_[j] * x + sign_y_[j] * y;
            // 前状態 2j+1 のときと入力 1 のときは、X・Y とも反転する(両多項式の両端の係数が 1)
            for (int j = 0; j < 32; j++) {
                int16_t a = score[2 * j] + bm[j], b = score[2 * j + 1] - bm[j];
                next[j] = b > a ? b : a;
                d[j] = b > a;
            }
            for (int j = 0; j < 32; j++) {
                int16_t a = score[2 * j] - bm[j], b = score[2 * j + 1] + bm[j];
                next[j + 32] = b > a ? b : a;
                d[j + 32] = b > a;
            }
            const int16_t base = next[0];                          // あふれないように、毎回そろえる
            for (int j = 0; j < 64; j++) score[j] = next[j] - base;
        }
        // いちばん点数の高い状態から、来た道を逆にたどる
        int s = 0;
        for (int j = 1; j < 64; j++)
            if (score[j] > score[s]) s = j;
        for (int i = WINDOW - 1; i >= OVERLAP; i--) {
            if (i < OVERLAP + KEEP) out[i - OVERLAP] = s >> 5;
            s = ((s & 31) << 1) | decisions_[i].from[s];
        }
    }

private:
    struct Step { uint8_t from[64]; };
    int16_t sign_x_[32], sign_y_[32];
    std::vector<Step> decisions_;                                  // 各時刻で、各状態がどちらの前状態から来たか
};

// ---------- リード・ソロモン復号 (204,188) ----------
// GF(256) の原始多項式 x^8+x^4+x^3+x^2+1、生成多項式の根は α^0〜α^15。8 バイトまで直せる
class ReedSolomon {
public:
    ReedSolomon() {
        int x = 1;
        for (int i = 0; i < 255; i++) {
            exp_[i] = exp_[i + 255] = x;
            log_[x] = i;
            x <<= 1;
            if (x & 256) x ^= 0x11d;
        }
        exp_[510] = exp_[511] = 0;
        log_[0] = 0;
        for (int i = 0; i < 16; i++)
            for (int s = 0; s < 256; s++) times_[i][s] = s ? exp_[(log_[s] + i) % 255] : 0;
    }
    // 204 バイトをその場で直す。直したバイト数を返す。直せなければ -1
    int decode(uint8_t *d) const {
        uint8_t syn[16] = {0};
        for (int j = 0; j < 204; j++)
            for (int i = 0; i < 16; i++) syn[i] = times_[i][syn[i]] ^ d[j];
        int nonzero = 0;
        for (int i = 0; i < 16; i++) nonzero |= syn[i];
        if (!nonzero) return 0;

        // Berlekamp–Massey 法で、誤り位置多項式 c を求める
        uint8_t c[17] = {1}, prev[17] = {1}, tmp[17], b = 1;
        int len = 0, shift = 1;
        for (int n = 0; n < 16; n++) {
            uint8_t e = syn[n];
            for (int i = 1; i <= len; i++) e ^= mul(c[i], syn[n - i]);
            if (!e) { shift++; continue; }
            uint8_t k = mul(e, exp_[255 - log_[b]]);
            memcpy(tmp, c, 17);
            for (int i = 0; i + shift < 17; i++) c[i + shift] ^= mul(k, prev[i]);
            if (2 * len <= n) {
                len = n + 1 - len;
                memcpy(prev, tmp, 17);
                b = e;
                shift = 1;
            } else {
                shift++;
            }
        }
        if (len > 8) return -1;

        // Forney 法で誤りの値を求める。位置は 204 か所を総当たりで調べる
        uint8_t omega[16] = {0};
        for (int i = 0; i < 16; i++)
            for (int j = 0; j <= i && j <= len; j++) omega[i] ^= mul(c[j], syn[i - j]);
        int count = 0, pos[8];
        uint8_t val[8];
        for (int p = 0; p < 204; p++) {
            int xi = (255 - p) % 255;
            uint8_t sum = 0, odd = 0, o = 0;
            for (int i = 0; i <= len; i++)
                if (c[i]) {
                    uint8_t v = exp_[(log_[c[i]] + i * xi) % 255];
                    sum ^= v;
                    if (i & 1) odd ^= v;
                }
            if (sum) continue;
            if (count >= 8 || !odd) return -1;
            for (int i = 0; i < 16; i++)
                if (omega[i]) o ^= exp_[(log_[omega[i]] + i * xi) % 255];
            pos[count] = 203 - p;
            val[count++] = mul(o, exp_[255 - log_[odd]]);
        }
        if (count != len) return -1;
        for (int i = 0; i < count; i++) d[pos[i]] ^= val[i];
        return count;
    }

private:
    uint8_t mul(uint8_t a, uint8_t b) const { return a && b ? exp_[log_[a] + log_[b]] : 0; }
    uint8_t exp_[512], log_[256], times_[16][256];
};

// 階層の設定(TMCC から読む)
struct LayerParams {
    int segments = 0, bits = 0, rate = 0, interleave = 0;      // bits: キャリアあたりのビット数
};

// ---------- 時間デインターリーブから TS まで ----------
class Layer {
public:
    long ok = 0, corrected = 0, bad = 0;                       // パケットの数

    Layer(const LayerParams &prm, FILE *out)
        : nc_(384 * prm.segments), nb_(prm.bits), out_(out), bit_step_(120 / (prm.bits - 1)) {
        // 送るビットの順(X1 Y1 X2 Y2 …。0 は送らない)
        static const std::vector<uint8_t> puncture[5] = {
            {1, 1}, {1, 1, 0, 1}, {1, 1, 0, 1, 1, 0}, {1, 1, 0, 1, 1, 0, 0, 1, 1, 0},
            {1, 1, 0, 1, 0, 1, 0, 1, 1, 0, 0, 1, 1, 0}};
        punc_ = puncture[prm.rate];
        for (uint8_t p : punc_) sent_ += p;
        packets_ = 204 * nc_ * nb_ / sent_ * (int)punc_.size() / 2 / (204 * 8);
        rows_ = 95 * prm.interleave + 1;
        ring_.assign((size_t)rows_ * nc_ * nb_, 0);
        for (int c = 0; c < nc_; c++) delay_.push_back(prm.interleave * (95 - (5 * (c % 384)) % 96));
        row_.assign((nc_ + 120) * nb_, 0);
        window_.assign(2 * Viterbi::OVERLAP, 0);
        bits_.resize(Viterbi::KEEP);
        past_.assign(12 * 204, 0);
        // デインターリーバーが埋まるまでに出てくるパケットの数(時間 + バイト)
        fill_ = 11 + (95L * prm.interleave * packets_ + 203) / 204 + 1;
        // エネルギー拡散の乱数 1 フレームぶん。同期バイトのところは進めるだけ
        int reg = 0xa9;
        for (int i = 0; i < packets_ * 204; i++) {
            int v = 0;
            for (int k = 0; k < 8; k++) {
                int fb = ((reg >> 13) ^ (reg >> 14)) & 1;
                reg = ((reg << 1) | fb) & 0x7fff;
                v = v << 1 | fb;
            }
            prbs_.push_back(i % 204 == 203 ? 0 : v);
        }
    }

    // 最後に、窓に満たない残りを「不明」で埋めて出し切る。埋めた部分にかかるパケットは作らない
    void finish() {
        rest_ = (long)(window_.size() - used_) / 2 - Viterbi::OVERLAP;
        window_.resize(window_.size() + 2 * (Viterbi::KEEP + Viterbi::OVERLAP), 0);
        decode();
    }

    // 1 シンボルぶんの軟判定の値(周波数デインターリーブ済み、nc×nb 個)を入れる。最初はフレームの先頭から始める
    void symbol(const int8_t *soft) {
        time_deinterleave(soft);
        bit_deinterleave_and_depuncture();
        decode();
        if (used_ > 1 << 16) {
            window_.erase(window_.begin(), window_.begin() + used_);
            used_ = 0;
        }
    }

private:
    void decode() {
        while (window_.size() - used_ >= 2 * (size_t)Viterbi::WINDOW) {
            viterbi_.run(&window_[used_], bits_.data());
            used_ += 2 * Viterbi::KEEP;
            collect_bytes();
        }
    }
    void time_deinterleave(const int8_t *soft) {
        int now = t_++ % rows_;
        memcpy(&ring_[(size_t)now * nc_ * nb_], soft, nc_ * nb_);
        memmove(row_.data(), &row_[nc_ * nb_], 120 * nb_);          // 前のシンボルの最後の 120 キャリアを残す
        int8_t *o = &row_[120 * nb_];
        for (int c = 0; c < nc_; c++) {
            int r = now - delay_[c];
            if (r < 0) r += rows_;
            memcpy(o + c * nb_, &ring_[((size_t)r * nc_ + c) * nb_], nb_);
        }
    }
    void bit_deinterleave_and_depuncture() {
        size_t base = window_.size(), p = 0;
        window_.resize(base + (size_t)nc_ * nb_ / sent_ * punc_.size());
        int8_t *z = &window_[base];
        int from[6];                                               // 先のビットほど大きく遅らせてそろえる
        for (int i = 0; i < nb_; i++) from[i] = (120 - bit_step_ * (nb_ - 1 - i)) * nb_ + i;
        auto skip = [&] {
            while (!punc_[p]) { *z++ = 0; p = (p + 1) % punc_.size(); }
        };
        for (int c = 0; c < nc_; c++)
            for (int i = 0; i < nb_; i++) {
                skip();
                *z++ = row_[c * nb_ + from[i]];
                if (++p == punc_.size()) p = 0;
            }
        while (p) { *z++ = 0; p = (p + 1) % punc_.size(); }        // 型の最後が「送らない」のとき
    }
    void collect_bytes() {
        for (size_t i = 0; i < bits_.size(); i += 8) {
            if (rest_ >= 0 && (rest_ -= 8) < 0) { rest_ = 0; return; }
            int v = 0;
            for (int k = 0; k < 8; k++) v = v << 1 | bits_[i + k];
            packet_[nbyte_] = v;
            if (++nbyte_ == 204) {
                nbyte_ = 0;
                packet();
            }
        }
    }
    void packet() {
        memcpy(&past_[(count_ % 12) * 204], packet_, 204);
        const uint8_t *r = &prbs_[(count_ % packets_) * 204];
        uint8_t d[204];
        for (int j = 0; j < 204; j++) {                            // バイトデインターリーブと逆拡散
            long k = count_ - (11 - j % 12);
            d[(j + 1) % 204] = (k < 0 ? 0 : past_[(k % 12) * 204 + j]) ^ r[j];     // 同期バイトを先頭へ
        }
        if (count_++ < fill_) return;
        int e = rs_.decode(d);
        if (e < 0) {
            bad++;                                                 // 直せなかったパケットは捨てる(Python 版と同じ)
            return;
        }
        ok++;
        corrected += e > 0;
        fwrite(d, 188, 1, out_);
    }

    int nc_, nb_;                                                  // キャリア数、キャリアあたりのビット数
    FILE *out_;
    int bit_step_, sent_ = 0, packets_;                            // packets_: 1 フレームのパケット数
    std::vector<uint8_t> punc_;
    int rows_;                                                     // 時間デインターリーブで覚える行数
    std::vector<int8_t> ring_, row_, window_;
    std::vector<int> delay_;
    size_t used_ = 0;
    long t_ = 0, count_ = 0, fill_;
    Viterbi viterbi_;
    ReedSolomon rs_;
    std::vector<uint8_t> bits_, past_, prbs_;
    uint8_t packet_[204];
    int nbyte_ = 0;
    long rest_ = -1;                                               // 終わるときの、本物のデータの残り [ビット]。-1 なら途中
};
