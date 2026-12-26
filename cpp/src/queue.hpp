// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 tomolab
// スレッドの間でデータを受け渡す、長さに上限のあるキュー
#pragma once
#include <condition_variable>
#include <deque>
#include <mutex>

template <class T>
class Queue {
public:
    explicit Queue(size_t capacity) : cap_(capacity) {}

    // 空きができるまで待って入れる
    void push(T v) {
        std::unique_lock<std::mutex> l(m_);
        not_full_.wait(l, [&] { return q_.size() < cap_; });
        q_.push_back(std::move(v));
        not_empty_.notify_one();
    }
    // いっぱいなら待たずに false を返す
    bool try_push(T v) {
        std::lock_guard<std::mutex> l(m_);
        if (q_.size() >= cap_) return false;
        q_.push_back(std::move(v));
        not_empty_.notify_one();
        return true;
    }
    // 閉じられて空になったら false を返す
    bool pop(T &v) {
        std::unique_lock<std::mutex> l(m_);
        not_empty_.wait(l, [&] { return !q_.empty() || closed_; });
        if (q_.empty()) return false;
        v = std::move(q_.front());
        q_.pop_front();
        not_full_.notify_one();
        return true;
    }
    void close() {
        std::lock_guard<std::mutex> l(m_);
        closed_ = true;
        not_empty_.notify_all();
    }

private:
    std::mutex m_;
    std::condition_variable not_empty_, not_full_;
    std::deque<T> q_;
    size_t cap_;
    bool closed_ = false;
};
