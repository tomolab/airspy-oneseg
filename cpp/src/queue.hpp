// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 tomolab
// スレッドの間でデータを受け渡す、長さに上限のあるキュー
#pragma once
#include <chrono>
#include <condition_variable>
#include <deque>
#include <mutex>

template <class T>
class Queue {
public:
    explicit Queue(size_t capacity) : cap_(capacity) {}

    // いっぱいなら待たずに false を返す
    bool try_push(T v) {
        std::lock_guard<std::mutex> l(m_);
        if (q_.size() >= cap_) return false;
        q_.push_back(std::move(v));
        not_empty_.notify_one();
        return true;
    }
    // seconds 秒待っても入らなければ false を返す
    bool pop_for(T &v, double seconds) {
        std::unique_lock<std::mutex> l(m_);
        if (!not_empty_.wait_for(l, std::chrono::duration<double>(seconds), [&] { return !q_.empty(); })) return false;
        v = std::move(q_.front());
        q_.pop_front();
        return true;
    }

private:
    std::mutex m_;
    std::condition_variable not_empty_;
    std::deque<T> q_;
    size_t cap_;
};
