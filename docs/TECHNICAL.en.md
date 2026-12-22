# Technical notes

[日本語](TECHNICAL.md)

## The 1seg signal

Japanese digital terrestrial TV (ISDB-T) divides a 6 MHz channel into 13 segments. 1seg is the central segment (segment 0, partial reception).

| Item | Value |
|---|---|
| Mode | 3 (8192-point FFT over the full band, 5617 active carriers) |
| Guard interval | 1/8 |
| Carrier spacing | about 992 Hz (250/63 kHz ÷ 4) |
| Carriers in segment 0 | 432 (384 data, 36 SP, 4 TMCC, 8 AC) |
| 1seg (layer A) modulation | QPSK, convolutional code rate 2/3, time interleaving I=4 |
| Channel center frequency | 473.142857 + (ch − 13) × 6 MHz |

## Why narrowband processing works

A full-band demodulator runs an 8192-point FFT at 8.127 Msps (512/63 MHz). If the rate is cut to 1/8, 1.015873 Msps, while keeping the carrier spacing, the FFT becomes 1024 points, the guard 128 samples and one symbol 1152 samples. The 432 carriers of segment 0 land unchanged in the middle of the FFT (bins −216 to +215).

At 1.016 Msps, signals from neighboring segments alias into the band. The components that alias onto segment 0 (±216 kHz) are those near 1.016 MHz ± 216 kHz in the original spectrum. A short resampling filter, passing ±300 kHz and stopping above 750 kHz, is therefore enough.

## Front end (Airspy Mini → 1.016 Msps)

libairspy's IQ output does DC removal, an fs/4 shift and a half-band filter in floating point inside the library, which costs CPU on its own. This tool instead requests `AIRSPY_SAMPLE_INT16_REAL`, the unconverted real samples (6 Msps real when 3 Msps is set), and extracts only the narrow band it needs.

1. The wanted channel sits at fs/4 (1.5 MHz) in the real samples. `freq_xlating_fir_filter_fcf` moves the image on the −fs/4 side to 0 Hz and decimates by 3 at the same time (15 taps, 2 Msps). Using the −fs/4 image gives the same spectral orientation as IQ reception
2. `rational_resampler_ccf` resamples by 32/63 to 1.016 Msps

## OFDM receiver (airspy_oneseg/oneseg_rx.py, oneseg_rx2.py)

Written in numpy only. Acquisition is done by oneseg_rx.py (a symbol-at-a-time version); tracking after acquisition is done by oneseg_rx2.py, which processes 16 symbols at a time.

### Acquisition

1. **Symbol timing and fractional frequency offset**: the correlation between the guard interval and the end of the useful symbol (CP correlation) is accumulated over 16 symbols, and the position and phase of the peak are taken. If the metric is below 0.3, the receiver treats it as no signal and moves on
2. **Integer frequency offset and SP phase**: 8 symbols are transformed with the FFT. For every carrier offset from −80 to +80 and each of the 4 scattered-pilot (SP) phases, the receiver multiplies by the known pilot values, correlates neighboring SPs, and picks the best combination
3. **Frame sync**: TMCC (4 carriers, DBPSK) is decided by majority vote. When the 16-bit sync word is found among the 204 bits, the frame start is known. The TMCC contents (partial reception, modulation, code rate, interleaving length) are logged

### Tracking

- **Timing**: for each symbol, CP correlation is taken within ±12 samples of the guard start. The error is smoothed, and when it exceeds 1.5 samples the FFT window moves by one sample. The stored channel estimates are phase-corrected when the window moves
- **Frequency**: the residual offset comes from the phase of the CP correlation. It is smoothed and corrected when it exceeds 0.002 carrier. Changing the correction rebuilds the rotation table, so it changes at most about once every 2 seconds
- **FFT window**: placed 24 samples early, inside the guard interval, to avoid the effect of delayed echoes

### Equalization

SPs appear every 12 carriers and shift by 3 carriers each symbol, so 4 symbols fill every third carrier position. The latest estimate at each position is kept and linearly interpolated across frequency to get a channel estimate for all 432 carriers. Data carriers are divided by it.

### Deinterleaving and demapping

In gr-isdbt, frequency deinterleaving → time deinterleaving → symbol demapping run on 13-segment vectors. This tool does them inside the receiver, on the 384 carriers of segment 0 only.

- **Frequency deinterleaving**: uses a permutation table (airspy_oneseg/freq_deint_perm_seg0.npy). The table was extracted by passing index numbers through gr-isdbt's frequency_deinterleaver and can be regenerated with `tools/gen_perm.py`
- **Time deinterleaving**: the delay of carrier k is I × (95 − (5k mod 96)) symbols (I=4)
- **QPSK demapping**: hard decision to 2 bits

The output has the same layout as gr-isdbt's symbol_demapper, so bit_deinterleaver and everything after it are gr-isdbt blocks used as is. With random data, the output was confirmed to match gr-isdbt's three blocks bit for bit.

## Why the first samples are discarded

Right after streaming starts, the Airspy output takes a while to settle. A strong station is acquired anyway, but on a weak station acquisition could pick the wrong integer frequency offset from these unsettled samples and then never reach frame sync. The receiver therefore discards the first 0.5 seconds before acquisition.

## CPU load comparison

CPU use when receiving 1seg in real time on the same machine (Core i5-7500, clock lowered by a power-saving governor):

| Method | CPU use |
|---|---|
| Full band with gr-isdbt (8.127 Msps, the HackRFOneSegTuner setup) | 141–150% |
| Narrowband, IQ via SoapySDR + gr-osmosdr | 59% |
| Narrowband, real samples straight from libairspy (this tool) | 46% |

These are from short runs. In longer runs this tool averaged about 0.8 core. The figures vary with the machine and its state, so read them as a rough comparison.
