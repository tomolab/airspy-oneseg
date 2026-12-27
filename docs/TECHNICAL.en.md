# Technical notes

[日本語](TECHNICAL.md)

For the calculations in order, see [Demodulation step by step](DEMODULATION.en.md).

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

These are the values used in Japan. In other countries the guard interval, code rate, time interleaving and channel width may differ.

## Why there is no resampling

A full-band demodulator usually runs an 8192-point FFT at 8.127 Msps (512/63 MHz). For 1seg alone the rate can be cut to 1/8, 1.016 Msps, which is what the [Python version](https://github.com/tomolab/airspy-oneseg/tree/python) did.

The C++ version works at the receiver's own sample rate. The useful symbol lasts 1.008 ms, so with a suitable rate it is exactly a whole number of samples.

| Input | Sample rate | FFT size for 6 / 7 / 8 MHz channels |
|---|---|---|
| Airspy Mini (real) | 6 Msps | 6048 / 5184 / 4536 |
| RTL-SDR recording (complex) | 2.031746 Msps (6 MHz; 1.777778 and 2.031746 Msps for 7 and 8 MHz) | 2048 / 1536 / 1536 |
| Complex float32 file | 3 Msps (can be changed with `--iq-rate`) | 3024 / 2592 / 2268 |

The FFT becomes 6 times larger, but resampling disappears entirely. 6048 = 2⁵ × 3³ × 7 has only small prime factors, so FFTW computes it quickly. All that is needed is the frequency correction (two multiplications per sample) and one FFT per symbol.

Neighboring segments are separated by the FFT without any filter. They matter only in acquisition, which uses the waveform itself, so a filter is applied only there.

## Sample format from the Airspy Mini

libairspy's IQ output does DC removal, an fs/4 shift and a half-band filter in floating point inside the library, which costs CPU on its own. This tool instead requests `AIRSPY_SAMPLE_INT16_REAL`, the unconverted real samples (6 Msps real when 3 Msps is set).

Samples arrive in libairspy's thread and are passed to the main thread through a queue, so reception does not stop when computation falls behind. Samples that do not fit in the queue are discarded, and their number is shown at the end.

When the Airspy is unplugged, nothing is reported to the queue; data simply stop arriving. The main thread therefore waits in steps of 0.5 seconds, checking each time for Ctrl-C and `airspy_is_streaming()`. If streaming has stopped, or no data arrive for 5 seconds, it ends with an error.

## Acquisition and tracking

- **Acquisition** is done once at the start. The guard interval correlation is accumulated over 24 symbols
- **While no signal is found**, the search advances 4 symbols at a time. After 2 seconds of signal without success it advances 0.1 seconds at a time, because acquisition costs more than normal reception and would use about 60% of one core if run continuously. A signal that starts later may be found about 0.1 seconds later
- **Tracking** uses the phase of the SPs, not the guard interval correlation as the Python version did. This needs no correlation and no filter for it, and the same calculation as the channel estimate gives the phase, frequency and timing errors all at once
- If the **TMCC sync word** is not found within 11 frames, or fails to match in 5 frames in a row during reception, the receiver goes back to acquisition
- The **FFT window** is placed about 24 μs early (about 16 μs for 1/32), inside the guard interval, to avoid the effect of delayed echoes

The formulas are in steps 2 to 4 of [Demodulation step by step](DEMODULATION.en.md).

## Making it fast

- **Frequency correction**: the rotation is computed for 8 samples side by side and reset to the exact value every 512 samples. This avoids computing trigonometric functions each time, and errors do not build up
- **Viterbi decoding**: the 64 states are computed in 16-bit integers and left to the compiler's automatic vectorization. No processor-specific instructions are written by hand
- **Reordering**: tables combining the frequency interleaving with the positions of the data carriers are prepared in advance for each of the 4 SP positions
- **Only the carriers needed**: after the FFT, only 432 of the 6048 points are processed

## Deinterleaving and error correction

- **Soft decision**: instead of deciding each bit as 0 or 1, how certain it is (a log-likelihood ratio) is passed on as an integer from −100 to +100, 2 per carrier for QPSK and 4 for 16QAM
- **Time deinterleaving**: the delay of carrier k is I × (95 − (5k mod 96)) symbols (I=4 in Japan)
- **Viterbi decoding**: the stream is cut into windows that overlap by 144 bits on each side; each window is decoded independently and the overlap is discarded
- **Packet boundaries**: frame starts come at a fixed interval, so counting alone gives the boundaries without searching for sync bytes. The same goes for resetting the pseudo-random sequence of the energy dispersal
- **RS decoding**: checks first whether there are any errors, and finds their positions and values only if there are

### Compared with hard decision

Older Python versions (before December 26, 2026) decided each equalized value as 0 or 1 at once (hard decision) and used gr-isdbt blocks for error correction. The table compares the share of packets received correctly, using computed signals (guard interval 1/8, 12 frames). Packets that cannot appear until the deinterleavers have filled after start-up are left out.

| Condition | SNR | Hard decision | Soft decision (C++) |
|---|---|---|---|
| QPSK 2/3, noise only | 5 dB | 0% | 93% |
| same | 6 dB | 0% | 100% |
| same | 10 dB | 100% | 100% |
| 16QAM 1/2, noise only | 9 dB | 0% | 100% |
| same | 12 dB | 49% | 100% |
| QPSK 2/3, −3 dB echo delayed by about 100 μs | 10 dB | 0% | 100% |
| same | 14 dB | 27% | 100% |
| QPSK 2/3, moving (20 Hz fading) | 14 dB | 1% | 100% |
| same | 18 dB | 79% | 100% |

For QPSK 2/3 the required SNR dropped by about 4 dB. SNR is per carrier. Each figure is the average of 5 runs with different random noise and fading. The hard-decision column was measured when the soft-decision Python version was made.

The soft-decision Python version gave almost the same figures as the C++ version (94% for QPSK 2/3 at 5 dB, at least 99.9% for the others).

## Why the first samples are discarded

Right after streaming starts, the Airspy output takes a while to settle. A strong station is acquired anyway, but on a weak station acquisition could pick the wrong integer frequency offset from these unsettled samples and then never reach frame sync. The receiver therefore discards the first 0.5 seconds before acquisition.

## Channel width

For 7 MHz or 8 MHz channels, the carrier spacing scales by 7/6 or 8/6 and the useful symbol length by the inverse. The sample rate stays the same and the FFT size changes. With 8 MHz channels the symbol including its guard interval may not be a whole number of samples, so the window position is tracked with a fraction.

## Crystal error

The crystal of an RTL-SDR, for example, can be off by tens of ppm. This changes not only the tuned frequency but also the sample rate. Both come from the same crystal, so measuring the frequency offset during acquisition also gives the error of the sample spacing. Correct reception was confirmed with test signals shifted by ±20 ppm.

## CPU load comparison

CPU use when receiving 1seg in real time on the same machine (Core i5-7500, power-saving governor). 100% is one core.

| Method | CPU use |
|---|---|
| Full band with gr-isdbt (8.127 Msps, the HackRFOneSegTuner setup) | 141–150% |
| Python version (soft decision), average over 10 minutes | 82% |
| **C++ version (soft decision), average over 10 minutes** | **6%** |

Processing the same recorded file without pauses took about 6 seconds of CPU time per 120 seconds of signal with the C++ version and about 27 seconds with the Python version, a factor of about 4.5. Why the gap is wider in real-time reception has not been studied in detail. With the Python version, the CPU clock dropping between bursts of work and the passing of data between GNU Radio blocks probably play a part.

Memory use was about 10 MB with the C++ version and about 100 MB with the Python version.

The figures vary with the machine and its state, so read them as a rough comparison.
