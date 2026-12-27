# Source code layout

[日本語](README.md)

See the [README](../README.en.md) for building and usage, and [Demodulation step by step](../docs/DEMODULATION.en.md) for the calculations. Messages and comments are in Japanese.

| File | Contents |
|---|---|
| `src/main.cpp` | Option parsing, overall assembly, the report at the end |
| `src/input.hpp` | Sample input: the Airspy Mini and three kinds of files |
| `src/ofdm.hpp` | Acquisition, tracking, channel estimation, TMCC, soft decision (`Receiver`) |
| `src/fec.hpp` | From time deinterleaving to RS decoding (`Layer`, `Viterbi`, `ReedSolomon`) |
| `src/tables.h` | TMCC and AC positions, frequency interleaving table |
| `src/queue.hpp` | Queue that passes samples from the receiver thread to the computing thread |

All computation runs in the main thread. Only receiving samples from the device runs in libairspy's threads.

## make settings

| Setting | Meaning |
|---|---|
| `PREFIX=/path` | Use `include` and `lib` under this path (a conda environment, for example) |
| `AIRSPY=0` | Build without libairspy; only files can be processed |
| `CXX=...` | Use another compiler |
| `CXXFLAGS=...` | Change optimization and other flags (default `-O3 -march=native -ffast-math -Wall`) |

## Testing

Run `python3 tools/test_signals.py` in the parent folder (`--all` for 160 combinations). After changing the program, also use recordings of real broadcasts to check that reception of weak signals has not become worse. [Easy mistakes](../docs/DEMODULATION.en.md#easy-mistakes) explains why.
