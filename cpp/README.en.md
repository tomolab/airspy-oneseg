# C++ version (being tested)

[日本語](README.md)

This version is used in the same way as the Python version (`oneseg_record.py`) but does not need GNU Radio or gr-isdbt. It was tested by receiving 10 channels with an Airspy Mini: 16, 21–26 and 30 for 1 minute each, 32 (SNR about 8 dB) for 5 minutes, and 27 for 10 minutes. No packets were missing within any of the recordings. It uses about 6% of one core.

- Needs only FFTW (single precision), libairspy and a C++17 compiler
- Processing the same recording took about 1/4.5 of the Python version's CPU time (about 6 seconds for 120 seconds of signal on a Core i5-7500). Memory use is about 10 MB
- Resynchronizes automatically when sync is lost
- Supports the Airspy Mini and recorded files. Reading directly from an RTL-SDR is not supported yet (files recorded with `rtl_sdr` can be read with `--u8-file`)

```bash
cd cpp
make                                  # without libairspy: make AIRSPY=0 (files only)
make PREFIX="$CONDA_PREFIX"           # to use libraries in a conda environment
./oneseg_rx --serial 0x0123456789abcdef --ch 27 --seconds 60 -o ch27.ts
```

To test, run `python3 tools/test_signals.py --cpp` in the parent folder (add `--all` for every combination). Messages and comments are in Japanese.

## Differences from the Python version

There is no frequency conversion or resampling. The useful symbol is exactly 6048 samples long at 6 Msps real, so a 6048-point FFT is applied directly and only the central 432 carriers are used. Other inputs also give whole numbers.

| Input | Sample rate | FFT size |
|---|---|---|
| Airspy Mini (real), 6 / 7 / 8 MHz channels | 6 Msps | 6048 / 5184 / 4536 |
| RTL-SDR recording (complex) | 2.031746 Msps (6 MHz) | 2048 |
| Complex float32 file | 3 Msps | 3024 |

Everything else follows [Demodulation step by step](../docs/DEMODULATION.en.md). Timing and frequency are tracked with the phase of the pilots instead of the guard interval correlation.
