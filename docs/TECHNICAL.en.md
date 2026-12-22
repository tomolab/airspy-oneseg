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

These are the values used in Japan. In other countries the guard interval, code rate, time interleaving and channel width may differ.
| Channel center frequency | 473.142857 + (ch − 13) × 6 MHz |

## Why narrowband processing works

A full-band demodulator runs an 8192-point FFT at 8.127 Msps (512/63 MHz). If the rate is cut to 1/8, 1.015873 Msps, while keeping the carrier spacing, the FFT becomes 1024 points, the guard 128 samples and one symbol 1152 samples. The 432 carriers of segment 0 land unchanged in the middle of the FFT (bins −216 to +215).

At 1.016 Msps, signals from neighboring segments alias into the band. The components that alias onto segment 0 (±216 kHz) are those near 1.016 MHz ± 216 kHz in the original spectrum. A short resampling filter, passing ±300 kHz and stopping above 750 kHz, is therefore enough.

## Front end (Airspy Mini → 1.016 Msps)

libairspy's IQ output does DC removal, an fs/4 shift and a half-band filter in floating point inside the library, which costs CPU on its own. This tool instead requests `AIRSPY_SAMPLE_INT16_REAL`, the unconverted real samples (6 Msps real when 3 Msps is set), and extracts only the narrow band it needs.

1. The wanted channel sits at fs/4 (1.5 MHz) in the real samples. `freq_xlating_fir_filter_fcf` moves the image on the −fs/4 side to 0 Hz and decimates by 3 at the same time (15 taps, 2 Msps). Using the −fs/4 image gives the same spectral orientation as IQ reception
2. `rational_resampler_ccf` resamples by 32/63 to 1.016 Msps

## Front end (RTL-SDR → 1.016 Msps)

An RTL-SDR delivers complex uint8 samples. The sample rate is set to exactly twice the rate needed, 2.031746 Msps (1.5 times for 7 and 8 MHz channels), and reduced to 1.016 Msps by a simple ratio.

The crystal of an RTL-SDR can be off by tens of ppm. This changes not only the tuned frequency but also the sample rate, and beyond about 54 ppm the drift outruns the timing tracker, which moves one sample per batch at most. The local oscillator and the sample rate come from the same crystal, so running acquisition on 0.1 second of samples at start-up and measuring the frequency offset gives the crystal error. Setting it in librtlsdr corrects both.

## OFDM receiver (airspy_oneseg/oneseg_rx.py, oneseg_rx2.py)

Written in numpy only. Acquisition is done by oneseg_rx.py, tracking and demodulation by oneseg_rx2.py (16 symbols at a time), and TMCC parsing by tmcc.py.

### Acquisition

1. **Symbol timing and fractional frequency offset**: the correlation between the guard interval and the end of the useful symbol (CP correlation) is accumulated over 16 symbols, and the position and phase of the peak are taken. This is done for guard intervals 1/4, 1/8, 1/16 and 1/32, and the one with the best metric is chosen. If the metric is below 0.3, the receiver treats it as no signal and moves on
2. **Integer frequency offset and SP phase**: 8 symbols are transformed with the FFT. For every carrier offset from −80 to +80 and each of the 4 scattered-pilot (SP) phases, the receiver multiplies by the known pilot values, correlates neighboring SPs, and picks the best combination
3. **Frame sync**: TMCC (4 carriers, DBPSK) is decided by majority vote. When the 16-bit sync word is found among the 204 bits, the frame start is known. Only a TMCC word that passes the parity check (shortened difference-set cyclic code) is used, and the modulation, code rate and time interleaving are taken from it. The error-correction part is built once these are known. If no frame sync is found within 10 frames, the receiver goes back to acquisition

### Tracking

- **Timing**: for each symbol, CP correlation is taken within ±12 samples of the guard start. The error is smoothed, and when it exceeds 1.5 samples the FFT window moves by one sample. The stored channel estimates are phase-corrected when the window moves
- **Frequency**: the residual offset comes from the phase of the CP correlation. It is smoothed and corrected when it exceeds 0.002 carrier. Changing the correction rebuilds the rotation table, so it changes at most about once every 2 seconds
- **FFT window**: placed 24 samples early (16 for 1/32), inside the guard interval, to avoid the effect of delayed echoes

### Equalization

SPs appear every 12 carriers and shift by 3 carriers each symbol, so 4 symbols fill every third carrier position. The latest estimate at each position is kept and linearly interpolated across frequency to get a channel estimate for all 432 carriers. Data carriers are divided by it.

### Deinterleaving and demapping

In gr-isdbt, frequency deinterleaving → time deinterleaving → symbol demapping run on 13-segment vectors. This tool does them inside the receiver, on the 384 carriers of segment 0 only.

- **Frequency deinterleaving**: uses a permutation table (airspy_oneseg/freq_deint_perm_seg0.npy). The table was extracted by passing index numbers through gr-isdbt's frequency_deinterleaver and can be regenerated with `tools/gen_perm.py`
- **Time deinterleaving**: the delay of carrier k is I × (95 − (5k mod 96)) symbols (I=4 in Japan)
- **Demapping**: hard decision to 2 bits for QPSK, 4 bits for 16QAM

The output has the same layout as gr-isdbt's symbol_demapper, so bit_deinterleaver and everything after it are gr-isdbt blocks used as is. With random data, the output was confirmed to match gr-isdbt's three blocks bit for bit.

## Why the first samples are discarded

Right after streaming starts, the Airspy output takes a while to settle. A strong station is acquired anyway, but on a weak station acquisition could pick the wrong integer frequency offset from these unsettled samples and then never reach frame sync. The receiver therefore discards the first 0.5 seconds before acquisition.

## Channel width

For 7 MHz or 8 MHz channels, the carrier spacing and the rates scale by 7/6 or 8/6. With `--bandwidth`, the output rate and the front-end filter frequencies scale by the same ratio. The OFDM receiver counts in samples, so it works unchanged.

## CPU load comparison

CPU use when receiving 1seg in real time on the same machine (Core i5-7500, clock lowered by a power-saving governor):

| Method | CPU use |
|---|---|
| Full band with gr-isdbt (8.127 Msps, the HackRFOneSegTuner setup) | 141–150% |
| Narrowband, IQ via SoapySDR + gr-osmosdr | 59% |
| Narrowband, real samples straight from libairspy (this tool) | 46% |

These are from short runs. In longer runs this tool averaged about 0.8 core. The figures vary with the machine and its state, so read them as a rough comparison.
