# airspy-oneseg

[日本語](README.md)

A tool that receives 1seg (ISDB-T partial reception, the mobile service of Japanese digital terrestrial TV) with an Airspy Mini and saves it as a transport stream (`.ts`) file. Written in C++.

- **Light**: about 6–18% of one core (depending on clock speed and other conditions) and about 10 MB of memory, measured on a Core i5-7500
- **Receives weak signals better**: uses soft-decision error correction ([how much better](docs/TECHNICAL.en.md#compared-with-hard-decision))
- **Few requirements**: only the FFTW and libairspy libraries. GNU Radio is not used
- **Does not open the wrong Airspy**: the device is opened by serial number, and you can list serial numbers that must never be opened

Built with [Claude Code](https://claude.com/claude-code).

## Two versions

| Branch | Contents |
|---|---|
| `main` (this page) | C++ version |
| [`python`](https://github.com/tomolab/airspy-oneseg/tree/python) | The earlier Python version, which uses GNU Radio and gr-isdbt. Only this version can receive directly from an RTL-SDR (experimental) |

On December 27, 2026, `main` was changed from the Python version to the C++ version. If you were using `oneseg_record.py`, `git switch python` brings the earlier version back. The options of the C++ version are almost the same.

## How it works

![Processing flow from the Airspy Mini to the TS file: the received samples go straight into an FFT, the central 432 carriers are taken, the channel is estimated and soft decisions are made, and Viterbi and RS decoding correct errors](docs/pipeline.en.svg)

The receiver's samples go straight into an FFT, with no resampling and no filter, and only the carriers of the central segment are used.

- [Demodulation step by step](docs/DEMODULATION.en.md): the calculations from radio signal to TS, with links to standards and papers
- [Technical notes](docs/TECHNICAL.en.md): design reasons, ways to reduce the load, and measurements
- [Source code layout](cpp/README.en.md)

## Requirements

- Airspy Mini (Airspy R2 is untested) and a UHF antenna
- Linux (tested on Ubuntu 20.04)
- A C++17 compiler (tested with g++ 11.5 and 15.3) and make
- FFTW 3 (single precision, `fftw3f`)
- libairspy (tested with 1.0.10)
- Python 3 and numpy (only for the tests in `tools/`, not for reception)

## Installation

This example uses conda-forge libraries and leaves system packages untouched.

```bash
# Create the environment (assuming Miniforge or similar is installed)
mamba create -n oneseg -c conda-forge cxx-compiler make fftw libairspy python numpy
mamba activate oneseg

git clone https://github.com/tomolab/airspy-oneseg.git
cd airspy-oneseg
make -C cpp PREFIX="$CONDA_PREFIX"
```

This creates `cpp/oneseg_rx`. If the development files of FFTW and libairspy are installed on the system, `PREFIX` is not needed. Without libairspy, `make -C cpp AIRSPY=0` builds a program that processes files only.

The build uses instructions specific to the CPU it runs on (`-march=native`), so rebuild it on each machine.

Set up USB permissions (udev rules) as described in the libairspy documentation.

## Usage

```bash
# Find the serial number with airspy_info or similar
./cpp/oneseg_rx --serial 0x0123456789abcdef --ch 27 --seconds 60 -o ch27.ts

# Without --seconds, it records until you press Ctrl-C
./cpp/oneseg_rx --serial 0x0123456789abcdef --ch 27 -o ch27.ts

# Check the recorded TS (number of lost packets, continuity counter jumps, etc.)
python3 tools/tscheck.py ch27.ts
```

| Option | Meaning |
|---|---|
| `--serial` | Airspy serial number (hex, required). The `ONESEG_SERIAL` environment variable also works |
| `--ch` / `--freq` | UHF channel (13–62 in Japan), or center frequency in Hz |
| `-o` / `--output` | Output TS file (required) |
| `--region` | Channel numbering for `--ch`: `jp` (Japan, default) or `americas` (Latin America etc.; channel 14 is the same frequency as channel 13 in Japan) |
| `--bandwidth` | Channel width: 6 / 7 / 8 MHz (default 6; use `--freq` for other than 6) |
| `--gi` | Guard interval. Default `auto` (detected automatically) |
| `--seconds` | Recording length. If omitted, records until SIGINT / SIGTERM |
| `--lna` `--mix` `--vga` | Gains (default 10 / 10 / 8; AGC is not used) |
| `--raw-file` | Read a file of Airspy real int16 samples (6 Msps) |
| `--iq-file` `--iq-rate` | Read a complex float32 IQ file (channel center at 0 Hz, 3 Msps by default) |
| `--u8-file` | Read a complex uint8 file (recorded by `rtl_sdr` with an RTL-SDR) |
| `-q` | Do not print sync messages |

`--ch` or `--freq` is needed for files too. It is used to work out the crystal error from the frequency offset.

The channel center frequency is 473.142857 + (ch − 13) × 6 MHz (557.142857 MHz for channel 27).

Program messages and code comments are in Japanese.

### What is printed at the end

```
終了: 60.5 秒, CPU 3.5 秒, 3002 KB → ch22.ts, フレーム 258(同期語の誤り 0、同期の取り直し 0)
パケット: 正常 16356(うち訂正 0)、直せず捨てた 0、SN 比 28.8 dB
```

The first line gives the elapsed time, CPU time, output size, number of frames, sync word errors and resynchronizations. The second gives the packets:

- **直せず捨てた** (discarded): packets that error correction could not repair. 0 means nothing is missing
- **うち訂正** (corrected): packets that had errors but were repaired. A large number means there is little margin left
- **同期の取り直し** (resynchronizations, first line): how often sync was lost during reception and acquired again. Data are lost in between

The last value is the SNR. If samples were dropped in libairspy or in this program, their number is shown as well.

If data stop arriving during reception, for example because the Airspy was unplugged, the program waits up to about 5 seconds, prints an error and ends with exit code 1. What was received until then is kept. This was checked by simulating the loss of data; actually pulling the USB plug has not been tested.

### Environment variables

| Variable | Meaning |
|---|---|
| `ONESEG_SERIAL` | Serial number used when `--serial` is omitted |
| `ONESEG_PROTECT_SERIALS` | Serial numbers never to open (hex, comma-separated). List any Airspy used for something else |

### Playback

The saved file is a 1seg TS with H.264 video and HE-AAC audio. It plays in ffplay, VLC and similar players. ARIB captions are also included in the TS.

### Outside Japan (experimental)

Broadcasts that use ISDB-T mode 3 with partial reception (1seg), as in Japan, are expected to work. The guard interval, modulation (QPSK / 16QAM), code rate and time interleaving are detected from the received signal.

```bash
# Latin America and other 6 MHz regions where channel 14 is 470-476 MHz
./cpp/oneseg_rx --serial 0x0123456789abcdef --region americas --ch 27 -o out.ts

# 8 MHz regions: give the center frequency in Hz
./cpp/oneseg_rx --serial 0x0123456789abcdef --bandwidth 8 --freq 586e6 -o out.ts
```

**This has not been tested with real broadcasts outside Japan**, only with computed test signals (see "Test signals" below). Actual frequencies depend on the country and station, so check local information. It does not work in DVB-T, ATSC or DTMB countries.

Reports from other countries, or information about short IQ files readable with `--iq-file`, are welcome.

### RTL-SDR (experimental)

The C++ version cannot open an RTL-SDR directly, but it can process a file recorded with `rtl_sdr`.

```bash
rtl_sdr -f 557142857 -s 2031746 -n 121904760 ch27.u8          # channel 27 for 60 seconds
./cpp/oneseg_rx --ch 27 --u8-file ch27.u8 -o ch27.ts
```

Use a sample rate of 2031746 sps for 6 MHz channels. To receive directly, use the [`python` branch](https://github.com/tomolab/airspy-oneseg/tree/python).

**This has not been tested with a real RTL-SDR yet**, only with computed signals.

## Test results

Reception of real broadcasts with an Airspy Mini:

| Channel | Duration | Packets | Missing within the recording | SNR | Gains (LNA / MIX / VGA) |
|---|---|---|---|---|---|
| 21–26 | 1 min each | 16,349–16,402 | 0 on all | 29–33 dB | 10 / 10 / 8 |
| 27 | 10 min | 165,759 | 0 | 36 dB | 10 / 10 / 8 |
| 16 | 1 min | 16,402 | 0 | 24 dB | 12 / 12 / 9 |
| 30 (out-of-area station) | 1 min | 16,356 | 0 | 22 dB | 14 / 14 / 11 |
| 32 (out-of-area station, very weak) | 5 min | 82,793 | 0 (about 40% of packets needed correction) | 8 dB | 14 / 15 / 13 |

"Missing within the recording" is the number `tools/tscheck.py` computes from the clock reference in the broadcast.

Channel 27 was also received for 81 minutes without a break: out of 1.35 million packets, none were discarded as uncorrectable, and there were no resynchronizations. For this test the losses were checked with the receiver's own counts. The SNR shown at the end was 24 dB, lower than in the 10-minute run. The displayed value is the one just before the end, and the reason it was lower is not known. Runs longer than 81 minutes have not been tested.

A 5-minute recording of channel 16 gave the same output with the C++ and Python versions.

The location is in Tokyo with Tokyo Skytree in direct view. Reception conditions there are good, so results may differ farther from the transmitter or without line of sight.

After these tests, only the handling of the end of a recording was corrected. Before, the program tried to decode a last packet that had only partly arrived, which could add 1 to the discarded count. The corrected version was checked with recorded data by varying the stopping time in 120 steps, and by receiving channels 27 and 32 again for 1 minute each. The discarded count was 0 in every case.

### Environment

| Item | Details |
|---|---|
| Receiver | Airspy Mini (firmware v1.0.0-rc10-0-g946184a) |
| Connection | USB 2.0 (480 Mbps), not through a hub |
| Antenna | UHF Yagi antenna on the roof, no booster. Its cable is combined with an FM antenna and shared with a second receiver and other equipment (the splitter arrangement and its loss are not known) |
| Location | in Tokyo, with Tokyo Skytree in direct view |
| Date | around noon on December 27, 2026 |
| CPU | Intel Core i5-7500 (4 cores, 4 threads, up to 3.8 GHz, 6 MB L3), intel_pstate powersave governor |
| Memory | 16 GB |
| OS | Ubuntu 20.04.6 LTS, Linux 5.15.0-139-generic |
| Compiler | g++ 11.5.0 |
| Libraries | from conda-forge: FFTW 3.3.11, libairspy 1.0.10, libusb 1.0.30 |

To get the same versions, specify them in the installation command, as in `fftw=3.3.11 libairspy=1.0.10 libusb=1.0.30`. The commands used were:

```bash
./cpp/oneseg_rx --serial <serial number> --ch 27 --seconds 600 -o ch27.ts                             # channels 21-27 (default gains)
./cpp/oneseg_rx --serial <serial number> --ch 16 --seconds 60 --lna 12 --mix 12 --vga 9 -o ch16.ts
./cpp/oneseg_rx --serial <serial number> --ch 30 --seconds 60 --lna 14 --mix 14 --vga 11 -o ch30.ts
./cpp/oneseg_rx --serial <serial number> --ch 32 --seconds 300 --lna 14 --mix 15 --vga 13 -o ch32.ts
python3 tools/tscheck.py ch27.ts ch16.ts ch30.ts ch32.ts                                              # count lost packets
```

Good gains depend on the location and antenna.

To try the same samples repeatedly, record them with `airspy_rx`, which comes with libairspy (12 MB per second).

```bash
airspy_rx -s 0x<serial number> -f 557.142857 -a 3000000 -t 3 -l 10 -m 10 -v 8 -n 60000000 -r ch27.raw   # 10 seconds
./cpp/oneseg_rx --ch 27 --raw-file ch27.raw -o ch27.ts
```

`-t 3` selects the unconverted real samples. With `-p 1` they are transferred in packed form, but the file format is the same.

### Test signals

A test computes signals with various broadcast settings and compares the received TS with the original byte by byte. It uses neither an Airspy nor radio waves.

```bash
python3 tools/test_signals.py          # main combinations (30)
python3 tools/test_signals.py --all    # every guard interval x code rate x interleaving x modulation (160)
```

All of them matched. The edges at the start and end of the signal are not compared.

The generator (tools/gen_test_signal.py) is written from the standard without using gr-isdbt's transmitter blocks. The alignment between packets and the start of a frame, however, was matched to real Japanese broadcasts, on the assumption that it is the same for other settings.

### CPU load

Receiving channel 27 for 10 minutes used 34.8 seconds of CPU time, about 6% of one core. Processing the same recording takes about 1/4.5 of the CPU time of the Python version. The 81-minute run used 862 seconds, about 18%. When the CPU is mostly idle and its clock drops, the same work takes a larger share, so the difference is probably mainly due to clock speed (the clock was not measured during reception). The load also depends on the processor, so take it only as a guide. Small boards such as the Raspberry Pi have not been tested.

On a channel without a signal the program searches continuously for the first 2 seconds, using about 60% of one core. After that it searches every 0.1 seconds, and the load falls to about 2% when measured with a file of noise. Receiving the empty channel 40 with the Airspy for 30 seconds averaged about 13%, including the first 2 seconds.

### Counting lost packets

Packets that cannot be corrected are discarded without setting the TEI flag, so TEI in the output says nothing about reception quality. `tools/tscheck.py` therefore computes the number of lost packets from the clock reference in the broadcast. This is only correct for the TS as received: if a service was extracted or null packets were removed, the removed packets are counted as lost too.

## Limitations

- Only mode 3 is supported (modes 1 and 2 cannot be received)
- Only QPSK and 16QAM are supported for 1seg
- If the broadcast settings change during reception, the tool only reports it and does not switch
- The Airspy sample rate is fixed at 3 Msps (6 Msps real)
- An RTL-SDR cannot be opened directly
- Full-seg (the remaining 12 segments) is not handled

## Notes

- Recorded TS files contain broadcast content as is. Use them privately, within the limits of copyright law
- Do not redistribute received broadcasts over the internet or elsewhere

## How this was made

This tool was built with [Claude Code](https://claude.com/claude-code), Anthropic's AI coding tool. Claude Code wrote the code, tests and documentation under the author's direction and review. Operation with real broadcasts was checked in the author's environment (see "Test results").

## License

Copyright (C) 2026 tomolab

GPL v3 or later (GPL-3.0-or-later, same as gr-isdbt). See [LICENSE](LICENSE).

- The function that generates the pilot values (`make_pilots` in cpp/src/ofdm.hpp) and the tables such as frequency interleaving (cpp/src/tables.h) are based on the gr-isdbt source code
- FFTW and libairspy are not included in this repository. Install them separately under their own licenses

## Acknowledgments

- [gr-isdbt](https://github.com/git-artes/gr-isdbt) (ARTES, Universidad de la República, Uruguay) and its forks [tildearrow/gr-isdbt](https://github.com/tildearrow/gr-isdbt) and [Iwancof/gr-isdbt](https://github.com/Iwancof/gr-isdbt). The Python version used its blocks directly, and the C++ version also draws on its source code
- [Iwancof/HackRFOneSegTuner](https://github.com/Iwancof/HackRFOneSegTuner), a project that receives 1seg with a HackRF, was the starting point of this work (no code from it is included)
