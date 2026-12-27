# 1seg demodulation step by step

[日本語](DEMODULATION.md)

This page follows the calculations from the received radio signal to the packets of the transport stream (TS). For design reasons and ways to reduce the load, see the [technical notes](TECHNICAL.en.md).

[B31 §3.x] is a section number in ARIB STD-B31 version 1.6-E2 (English). Other numbers refer to the [references](#references) at the end.

## Overview

The receiver undoes what the transmitter did, in reverse order.

![The eight transmitter steps side by side with the receiver steps that undo them in reverse order](fig_flow.en.svg)

The figure places each receiver step opposite its transmitter step. The program actually does step 6 (soft decision) first and reorders the resulting values in step 7. The result is the same either way. The names after → in the headings are the corresponding functions in the source code (`cpp/src/`).

| Transmitter (in this order) | Standard | Undone in |
|---|---|---|
| Add the RS code (204,188) | [B31 §3.3] | Step 12 |
| Energy dispersal (XOR with a pseudo-random sequence) | [B31 §3.5] | Step 11 |
| Byte interleaving (12 paths, units of 17 bytes) | [B31 §3.7] | Step 10 |
| Convolutional coding and puncturing | [B31 §3.8] | Steps 8 and 9 |
| Bit interleaving and mapping to QPSK, 16QAM, etc. | [B31 §3.9] | Steps 6 and 8 |
| Time interleaving | [B31 §3.11.1] | Step 7 |
| Frequency interleaving | [B31 §3.11.2] | Step 7 |
| Add pilots (SP) and control signals (TMCC, AC) | [B31 §3.12–3.13] | Steps 4 and 5 |
| Inverse FFT and guard interval | [B31 §3.14] | Steps 2 and 3 |

## Symbols and values

Values are for receiving Japanese broadcasts (6 MHz channels, guard interval 1/8) with an Airspy Mini.

| Symbol | Meaning | Value |
|---|---|---|
| fs | Sample rate | 6 Msps (real) |
| N | FFT size (useful symbol length) | 6048 (1.008 ms) |
| G | Guard interval length | 756 |
| S = N + G | Length of one symbol | 6804 (1.134 ms) |
| k | Carrier number within the segment | 0–431 |
| l | Symbol number | one frame is 204 symbols (about 231 ms) |
| X(l,k) | FFT output | |
| H(l,k) | Channel response | |
| σ² | Noise power per carrier | |

The 432 carriers of segment 0 are 384 data, 36 SP, 4 TMCC and 8 AC carriers.

| Type | Position (number within segment 0) |
|---|---|
| SP | k = 12n + 3 (l mod 4) |
| TMCC | 101, 131, 286, 349 |
| AC | 7, 89, 206, 209, 226, 244, 377, 407 |
| Data | all others |

## Step 1. Receive samples and correct the frequency (→ `AirspyInput`, `Receiver::transform`)

The Airspy Mini delivers real samples, before any conversion. The center of the wanted channel is at fs/4 (1.5 MHz). A real signal also has a mirrored image at −fs/4. With the Airspy Mini, using the −fs/4 side gives the same orientation as complex reception, with lower-frequency carriers at the bottom.

1seg needs only the central 430 kHz or so, but the rate is **not reduced and no filter is applied**. At 6 Msps the useful symbol is exactly 6048 samples, so a 6048-point FFT yields the 432 carriers directly. The FFT separates the carriers one by one and so takes the place of a filter.

A frequency offset Δf is removed by rotating the samples before the FFT.

    y(n) = x(n) · e^{−j2πΔf·n/fs}

The −fs/4 position itself is handled by reading the FFT output at an offset of −N/4. Because the window moves in steps of one sample, the phase calculation has to include −fs/4 as well as Δf (see item 2 of [Easy mistakes](#easy-mistakes)).

## Step 2. Synchronize (→ `Receiver::acquire`)

This is done once at the start. Only here, a filter (49 taps, cutoff at 330 carriers from the center) extracts about 1 Msps around the center and the samples are decimated by 6. In a real signal the neighboring segments overlap and would disturb the phase of the correlation. N and G in the formulas below are the lengths after decimation (1008 and 126).

**Symbol boundary and fractional frequency offset.** The guard interval is a copy of the end of the useful symbol, so the receiver correlates samples that are N apart and sums over G of them [1].

    P(n) = Σ_{m=0}^{G-1} x(n+m) · conj( x(n+m+N) )

The n that maximizes |P(n)| is the start of the guard interval. With a frequency offset Δf the phase advances by 2πΔfN/fs over N samples, so the offset follows from the phase of P.

    ε = −arg P(n) / 2π     (in units of the carrier spacing, −0.5 to +0.5)

![The guard is a copy of the end of the useful symbol, so the correlation peaks at the start of a symbol](fig_guard.en.svg)

To find weak signals, 24 symbols are accumulated. This is done for every candidate guard length (1/4, 1/8, 1/16, 1/32), and the one with the largest |P| relative to power is chosen. If that ratio is below 0.3, the receiver treats it as no signal and moves on. After 2 seconds without a signal it searches only every 0.1 seconds to reduce the load.

**Integer frequency offset and SP position.** The phase cannot reveal an offset of a whole number of carriers. The SP values are known (step 4), so for each candidate offset d (−80 to +80 carriers) and each of the 4 SP positions p, the receiver sums the correlation of neighboring SPs over 8 symbols and takes the best pair.

    score(d,p) = Σ_l | Σ_j Z(l,k_j) · conj( Z(l,k_{j+1}) ) |,  Z(l,k) = X(l,k+d) · W(k)

Because it uses products of neighbors, the phase of the channel does not need to be known.

**Crystal error.** The local oscillator and the sample rate of the receiver come from the same crystal, so dividing the frequency offset by the center frequency also gives the error of the sample spacing. The length of a symbol is corrected by this amount.

## Step 3. FFT (→ `Receiver::transform`, `extract`)

The N samples after the guard interval are transformed. The window is placed 141 samples (about 24 μs) early, inside the guard interval, or 94 samples when the guard interval is 1/32. Starting early only rotates each carrier's phase at a constant rate; that rotation becomes part of the channel response and disappears in step 4. Starting late would mix in the next symbol, so early is the safe side.

    X(l,k) = Σ_{n=0}^{N-1} y(l,n) · e^{−j2πkn/N}

The window position is tracked with a fraction. The FFT can start only at a whole sample, so the remaining fraction is corrected as a phase rotation of each carrier.

## Step 4. Estimate the channel from the SPs and track drifts (→ `Receiver::update_channel`)

Scattered pilots (SP) carry known values W(k) = ±4/3, given by a pseudo-random sequence with polynomial x¹¹ + x⁹ + 1 [B31 §3.13.1]. The sequence starts at the leftmost carrier of the full band with all bits set to 1. Dividing the received value by W(k) gives the response at that carrier.

    h(l,k) = X(l,k) / W(k)

SPs are 12 carriers apart and move by 3 carriers each symbol, so 4 symbols fill every third carrier.

![SP positions move by 3 carriers each symbol, so 4 symbols fill every third carrier](fig_pilots.en.svg)

For each new set of SPs:

1. **Compare with a prediction.** The value at each position is predicted from the average of the estimates at the **two neighboring positions**, and the phase difference from the actual h is measured. Delayed echoes rotate the phase from one position to the next, so the average rotation is measured and undone before averaging
2. **Align the overall phase.** The average phase difference is the phase shift of the whole symbol, which changes slightly every time because of jitter in the local oscillator. The signal is rotated to cancel it, by at most ±0.6 radians (about 34°) at a time (see item 3 of [Easy mistakes](#easy-mistakes))
3. **Track the frequency.** If the phase keeps moving in one direction, the frequency is off. 2% of each phase shift is moved into the frequency correction
4. **Track the timing.** A phase difference that grows in proportion to the carrier number means the window is off. 5% of it is applied to the next window position, and the crystal error is adjusted little by little
5. **Smooth.** `H ← H + α (h − H)`. A smaller α removes more noise but lags behind changes. α = 0.2, 0.5 and 1.0 are computed in parallel, and the one with the smallest average prediction error |h − H|² is used. A small α is chosen when the receiver is stationary, a large one when it is moving
6. **Estimate the noise power.** The prediction error contains the noise of the new SPs (1 times) and the noise left in the smoothed estimate (α/(2−α) times), 2/(2−α) in total. Hence `σ² = (16/9) · E|h − H|² · (1 − α/2)`, where 16/9 is the power of an SP
7. **Fill the gaps.** Third-order interpolation over 4 points turns every third carrier into H(l,k) for all 432 carriers

The corrections in items 3 and 4 are multiplied by how well the directions of the 36 SPs agree (0 to 1). This keeps the frequency and the window from wandering when a fade leaves only noise.

It matters that item 1 uses the **neighbors** and not the old estimate at the same position. SPs return to the same position every 4 symbols, so the estimates form four sets that are updated separately. If each set is compared only with itself, a phase difference building up between the sets does not show as an error: the pilots fit, yet the data are not restored correctly.

## Step 5. Read the TMCC (→ `sync_errors`, `parity_ok`, `parse`)

TMCC is a 204-bit signal carrying settings such as modulation and code rate. One bit is sent per symbol, the same bit on 4 carriers. It uses DBPSK, in which information is the difference from the previous symbol, so it can be read without knowing the channel [B31 §3.13.3, §3.15].

    v(l) = Re Σ_{k∈TMCC} X(l,k) · conj( X(l−1,k) ),  v < 0 means 1

- B1–B16 are the sync word (0011010111101110 and its inverse in alternate frames). Finding it fixes the start of the frame. The last symbol of a frame always has SP position l mod 4 = 3, and this is checked as well
- The information in B20–B121 is protected by the (184,102) code, shortened from the difference-set cyclic code (273,191). Words that pass the check are used. If the sync word matches but the check fails, the receiver waits for the next frame; after 8 failures it goes on with the values as read
- For layer A (1seg), B27 tells whether partial reception is present, B28–30 the modulation, B31–33 the code rate, B34–36 the time interleaving and B37–40 the number of segments

## Step 6. Compute the certainty of each bit (soft decision) (→ `Receiver::send`)

Dividing the received point X by the channel H restores its position, Y = X/H. On a carrier with small H, however, the noise is amplified too, so the same Y deserves less trust. Instead of deciding each bit as 0 or 1, the receiver computes a log-likelihood ratio (the log of the ratio between the probabilities of 0 and 1).

![A point received at the same position is almost certainly 0 on a strong carrier but unreliable on a weak one](fig_soft.en.svg)

For QPSK:

    LLR(b0) = 2√2 · Re( X · conj(H) ) / σ²
    LLR(b1) = 2√2 · Im( X · conj(H) ) / σ²

Positive means 0, negative means 1, and a larger magnitude means more certain. Using X·conj(H) instead of the division X/H makes values on weak carriers approach 0 (undecided) by themselves. Passing the strength of each carrier to the error correction in this way is widely used in COFDM reception [2][3].

16QAM adds bits for the amplitude (b2, b3). With u = Re(Y)·√10, which scales the constellation to its grid, and g = |H|²/σ², a good approximation is [2]:

    LLR(b0) ≈ 0.4 · g · u
    LLR(b2) ≈ 0.4 · g · ( |u| − 2 )

b1 and b3 are the same with Im(Y).

An error proportional to the signal, 0.2% (−27 dB) of the average |H|², is added to σ², so that the receiver is not overconfident on strong signals despite estimation errors. This figure is this tool's own choice, not part of the standard.

Finally the values are multiplied by 5 and converted to 8-bit integers from −100 to +100: +100 is certainly 0, 0 is unknown and −100 is certainly 1.

## Step 7. Undo frequency and time interleaving (→ `make_carrier_maps`, `time_deinterleave`)

Interleaving scrambles the order of transmission so that bursts of errors are spread out.

- **Frequency**: a permutation within the 384 carriers of segment 0, undone with the table in [B31 §3.11.2.2]. With partial reception, segment 0 is not mixed with other segments
- **Time**: the transmitter delays carrier i by I × (5i mod 96) symbols. Delaying it by I × (95 − (5i mod 96)) symbols in the receiver gives every carrier the same total delay

Japanese 1seg uses I = 4, so up to 380 symbols (about 0.43 seconds) are stored. This is one reason it takes time for the picture to appear.

![A burst concentrated in a short time is spread out in time by deinterleaving](fig_interleave.en.svg)

Even when the signal drops out briefly, the damaged bits end up scattered among good ones, which makes them easier to correct in Viterbi decoding.

## Step 8. Undo bit interleaving and fill in punctured bits (→ `bit_deinterleave_and_depuncture`)

- **Bit deinterleaving**: the transmitter delays b1 by 120 carriers for QPSK, and b1, b2, b3 by 40, 80, 120 carriers for 16QAM. The receiver delays the earlier bits instead, so that all line up
- **Depuncturing**: the mother code has rate 1/2 and makes two bits, X and Y, from each bit. Higher rates such as 2/3 leave some of them out. "Unknown" (0) is inserted at those positions to restore rate 1/2

| Code rate | Bits transmitted, in order |
|---|---|
| 1/2 | X1 Y1 |
| 2/3 | X1 Y1 Y2 |
| 3/4 | X1 Y1 Y2 X3 |
| 5/6 | X1 Y1 Y2 X3 Y4 X5 |
| 7/8 | X1 Y1 Y2 Y3 Y4 X5 Y6 X7 |

The pattern starts at the beginning of the frame.

## Step 9. Viterbi decoding (→ `Viterbi`)

This decodes the convolutional code with constraint length 7 and generator polynomials 171 and 133 (octal) [4][5]. It follows 64 states, determined by the last 6 bits, through time and keeps the paths that agree best with what was received. With soft decision, agreement is measured by the sum of certainties rather than by the number of matching bits.

The long stream is decoded in windows. Near the ends of a window there is too little context, so errors are more likely. Windows of 2304 bits therefore overlap by 144 bits on each side (about 20 times the constraint length), and only the central 2016 bits are used.

![The stream is decoded in overlapping windows and only the middle parts are joined](fig_window.en.svg)

## Step 10. Undo byte interleaving (→ `Layer::packet`)

Viterbi decoding errors come in bursts, while the RS code can correct only 8 bytes per packet, so the transmitter spreads the bytes. The receiver delays byte j of a packet (j = 0 is the byte after the sync byte) by 17 × (11 − (j mod 12)) × 12 bytes. The total delay becomes 11 packets for every byte.

## Step 11. Undo energy dispersal (→ `Layer::packet`)

To avoid long runs of 0s or 1s, the transmitter XORs the data with a pseudo-random sequence with polynomial x¹⁵ + x¹⁴ + 1. Applying the same XOR again restores the data. The sequence starts from 100101010000000 and is reset every frame. At the sync byte (0x47) the sequence advances but is not applied.

The number of packets per frame is `204 × 384 × (bits per carrier) × (code rate) ÷ (204 × 8)`, which is 64 for Japanese 1seg.

## Step 12. RS decoding (→ `ReedSolomon`)

Finally the Reed-Solomon code (204,188) corrects the remaining errors [6]. Its 16 check bytes allow up to 8 bytes to be corrected per packet. The error locator polynomial is found with the Berlekamp–Massey algorithm [7] and the error values with the Forney algorithm. Packets that cannot be corrected are discarded. The remaining 188 bytes are the TS packet.

The bit rate of Japanese 1seg is 64 packets × 188 bytes × 8 ÷ 0.231336 s ≈ 416 kbps.

## Finishing

When reception stops, some bits are left that do not fill a Viterbi window. The window is filled up with "unknown" and decoded, but no packet is made from the added bits.

If the sync word fails to match in 5 frames in a row, processing is finished in the same way and starts again from step 2.

## Easy mistakes

These mistakes were actually made while writing this program. Most of them were hard to notice because a strong signal could still be decoded.

1. **Comparing the phase of SPs at the same position** (step 4). The four sets of estimates drift apart: the pilots fit, yet errors in the data grow over time. Comparing with the neighboring positions prevents this
2. **Forgetting the phase of the center frequency with real samples** (step 1). The phase jumps by 90° each time the window moves by one sample. Decoding still works because step 4 cancels the jump every time, but the jump is mistaken for a frequency offset, the correction is thrown off and the SNR drops
3. **Settling into a state that rotates 90° per symbol** (step 4). SPs repeat every 4 symbols, and 90° × 4 = 360°, so this state cannot be told from the correct one. It corresponds to a frequency error of about 220 Hz and can be entered after a deep fade. Limiting the rotation per symbol prevents it
4. **Smoothing too much** (step 4). This helps a stationary receiver, but a moving one can no longer follow the channel and gets worse. Instead of one fixed α, the one that predicts best is chosen
5. **Preparing the FFT after reception has started.** Samples overflow while FFTW searches for a fast method. The preparation is done before the receiver is opened
6. **Decoding the incomplete end of a recording.** A packet that has only partly arrived is counted as one that could not be corrected. The count alone does not tell whether the signal or the program is at fault

What helped most in finding these was adding noise, echoes and fading to a signal and comparing with the previous version where decoding fails. A strong signal decoding correctly does not reveal lost performance.

## Check against the standard

These values in the code were compared with ARIB STD-B31 (version 1.6-E2).

| Item | Result |
|---|---|
| SP pseudo-random sequence (Table 3-16, mode 3 initial values) | all 13 segments match |
| Frequency interleaving table (mode 3) | all 384 entries match |
| TMCC and AC positions (mode 3, synchronous modulation) | all match |
| Initial value for energy dispersal, puncturing patterns, generator polynomials | match |
| Delays of time, bit and byte interleaving | match |

The relation between the start of a frame and the packet boundaries was confirmed with real Japanese broadcasts.

1.6-E2 is an old version. The code has not been compared with the latest version (in Japanese).

## References

**Standards**

- [B31] ARIB STD-B31, "Transmission System for Digital Terrestrial Television Broadcasting". [English version 1.6-E2 (PDF, ARIB website)](https://www.arib.or.jp/english/html/overview/doc/6-STD-B31v1_6-E2.pdf)
- [ITU-R BT.1306](https://www.itu.int/rec/R-REC-BT.1306): recommendation on error correction and modulation for digital terrestrial TV. ISDB-T is System C

**Papers**

1. J.-J. van de Beek, M. Sandell, P. O. Börjesson, "ML estimation of time and frequency offset in OFDM systems," IEEE Trans. Signal Processing, 45(7), 1997. [doi:10.1109/78.599949](https://doi.org/10.1109/78.599949) ([page at Lund University](https://lup.lub.lu.se/record/1055282)) — synchronization by guard interval correlation
2. F. Tosato, P. Bisaglia, "Simplified soft-output demapper for binary interleaved COFDM with application to HIPERLAN/2," IEEE ICC 2002. [doi:10.1109/ICC.2002.996940](https://doi.org/10.1109/ICC.2002.996940) — approximate soft decision for QAM
3. A. J. Awad, T. O'Farrell, "The Optimal Employment of CSI in COFDM-Based Receivers," London Communications Symposium 2004. [PDF](https://www.ee.ucl.ac.uk/lcs/previous/LCS2004/19.pdf) (free) — weighting soft decisions by carrier strength
4. A. J. Viterbi, "Error bounds for convolutional codes and an asymptotically optimum decoding algorithm," IEEE Trans. Information Theory, 13(2), 1967. [doi:10.1109/TIT.1967.1054010](https://doi.org/10.1109/TIT.1967.1054010)
5. G. D. Forney, Jr., "The Viterbi Algorithm: A Personal History," 2005. [arXiv:cs/0504020](https://arxiv.org/abs/cs/0504020) (free)
6. I. S. Reed, G. Solomon, "Polynomial Codes Over Certain Finite Fields," J. SIAM, 8(2), 1960. [doi:10.1137/0108018](https://doi.org/10.1137/0108018)
7. J. L. Massey, "Shift-register synthesis and BCH decoding," IEEE Trans. Information Theory, 15(1), 1969. [doi:10.1109/TIT.1969.1054260](https://doi.org/10.1109/TIT.1969.1054260) — finding error positions in RS decoding

**Software**

- [gr-isdbt](https://github.com/git-artes/gr-isdbt): F. Larroca et al., "gr-isdbt: An ISDB-T 1-segment receiver implementation on GNU Radio," CLEI 2015. [doi:10.1109/CLEI.2015.7360050](https://doi.org/10.1109/CLEI.2015.7360050)

**What was actually used while writing this tool** was mainly the gr-isdbt source code and the received signals themselves. The standard was used mostly to check values. The papers are listed as sources of the methods; this code is not an implementation of any particular paper. The phase alignment, the choice of α and the speed of each correction in step 4 were worked out by trying them on real signals.
