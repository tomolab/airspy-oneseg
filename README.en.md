# airspy-oneseg (Python version)

> **This is the earlier Python version.** The current one is the [C++ version (`main` branch)](https://github.com/tomolab/airspy-oneseg), which does not need GNU Radio and uses far less CPU. Use this Python version to receive directly from an RTL-SDR (experimental).

[日本語](README.md)

A tool that receives 1seg (ISDB-T partial reception, the mobile service of Japanese digital terrestrial TV) with an Airspy Mini and saves it as a transport stream (`.ts`) file.

1seg occupies only the central ~430 kHz of a 6 MHz channel. This tool processes just that narrow band, so it needs far less CPU than demodulating the whole 6 MHz channel.

- Low CPU load: 0.5–0.9 core measured on a Core i5-7500 (about 0.8 core on average in a 10-minute run). The load varies with the machine and its state at the time
- Soft-decision error correction for better reception of weak signals ([how much better](docs/TECHNICAL.en.md#compared-with-hard-decision))
- Reads the Airspy Mini directly through libairspy (no SoapySDR or gr-osmosdr)
- Opens the Airspy by serial number. You can also list serial numbers that must never be opened, so an Airspy used by another application is not grabbed by mistake

Built with [Claude Code](https://claude.com/claude-code).

## How it works

![Processing flow from the Airspy Mini to the TS file: the front end converts to 1.016 Msps, the OFDM receiver handles segment 0 only and detects the broadcast settings, and soft-decision Viterbi and RS decoding correct errors](docs/pipeline.en.svg)

A full-band receiver runs an 8192-point FFT at 8.127 Msps. Keeping the carrier spacing (about 992 Hz) unchanged, this tool runs at 1/8 of that rate with a 1024-point FFT. 

- [Demodulation step by step](docs/DEMODULATION.en.md): the calculations from radio signal to TS, with links to standards and papers
- [Technical notes](docs/TECHNICAL.en.md): design reasons, ways to reduce the load, and measurements

## Requirements

- Airspy Mini (Airspy R2 is untested) and a UHF antenna
- Linux (tested on Ubuntu 20.04)
- Python 3.10 or later, numpy
- GNU Radio 3.10 with gr-fec (included in gnuradio-core on conda-forge)
- gr-isdbt (only its RS decoder block is used). Tested with [Iwancof/gr-isdbt](https://github.com/Iwancof/gr-isdbt) at commit 40a23e8; other versions have not been tried
- libairspy 1.0.10 or later

## Installation example (conda-forge)

This installs everything inside a conda environment, leaving system packages untouched.

```bash
# Create the environment (assuming Miniforge or similar is installed)
mamba create -n oneseg -c conda-forge python=3.12 gnuradio-core libairspy numpy \
    cmake make cxx-compiler pkg-config pybind11 libboost-devel
mamba activate oneseg

# Build gr-isdbt and install it into the environment
git clone https://github.com/Iwancof/gr-isdbt.git
cd gr-isdbt && git checkout 40a23e8
mkdir build && cd build
cmake -DCMAKE_INSTALL_PREFIX="$CONDA_PREFIX" ..
make -j"$(nproc)" && make install
cd ../..

git clone -b python https://github.com/tomolab/airspy-oneseg.git
cd airspy-oneseg
```

Set up USB permissions (udev rules) as described in the libairspy documentation.

## Usage

```bash
# Find the serial number with airspy_info or similar
python3 oneseg_record.py --serial 0x0123456789abcdef --ch 27 --seconds 60 -o ch27.ts

# Without --seconds, it records until you press Ctrl-C
python3 oneseg_record.py --serial 0x0123456789abcdef --ch 27 -o ch27.ts

# Check the recorded TS (number of lost packets, continuity counter jumps, etc.)
python3 tools/tscheck.py ch27.ts
```

Main options:

| Option | Meaning |
|---|---|
| `--serial` | Receiver serial number. Required for an Airspy, in hex (the `ONESEG_SERIAL` environment variable also works). Can be omitted if there is only one RTL-SDR |
| `--ch` / `--freq` | UHF channel (13–62 in Japan), or center frequency in Hz |
| `--source` | Receiver: `airspy` (default) or `rtlsdr` |
| `--region` | Channel numbering for `--ch`: `jp` (Japan, default) or `americas` (Latin America etc.; channel 14 is the same frequency as channel 13 in Japan) |
| `--bandwidth` | Channel width: 6 / 7 / 8 MHz (default 6; use `--freq` for other than 6) |
| `--gi` | Guard interval. Default `auto` (detected automatically) |
| `--seconds` | Recording length. If omitted, records until SIGINT / SIGTERM |
| `--lna` `--mix` `--vga` | Gains (default 10 / 10 / 8; AGC is not used) |
| `--raw-file` | For testing: read a file of Airspy real int16 samples (6 Msps) |
| `--iq-file` `--iq-rate` | For testing: read a complex float32 IQ file (channel center at 0 Hz) |
| `-q` | Do not print sync messages |

If data stop arriving during reception, for example because the Airspy was unplugged, the program waits about 5 to 8 seconds, prints an error and ends with exit code 1. What was received until then is kept. This was checked by simulating the loss of data; actually pulling the USB plug has not been tested.

The channel center frequency is 473.142857 + (ch − 13) × 6 MHz (557.142857 MHz for channel 27).

Program messages and code comments are in Japanese.

### RTL-SDR (experimental)

Inexpensive RTL2832U-based receivers (RTL-SDR) can be used instead of the Airspy Mini. librtlsdr is required (`rtl-sdr` on conda-forge).

```bash
python3 oneseg_record.py --source rtlsdr --ch 27 --seconds 60 -o ch27.ts
```

- With a single RTL-SDR, `--serial` is not needed. With two or more, give the serial number shown by `rtl_test` or similar
- Gain is automatic. A value in dB can be given, for example `--rtl-gain 30`
- The crystal error is measured from the broadcast at start-up and corrected automatically. It can also be set with `--ppm`

**This has not been tested with real hardware yet**, only with computed signals and with a broadcast captured by an Airspy and converted to 8 bits. Reports of success or failure in Issues are welcome.

On Linux, the kernel's TV driver (dvb_usb_rtl28xxu) may claim the RTL-SDR first, so that it cannot be opened. In that case, disable the driver as described in the librtlsdr documentation.

### Outside Japan (experimental)

Broadcasts that use ISDB-T mode 3 with partial reception (1seg), as in Japan, are expected to work. The guard interval, modulation (QPSK / 16QAM), code rate and time interleaving are detected from the received signal.

```bash
# Latin America and other 6 MHz regions where channel 14 is 470-476 MHz
python3 oneseg_record.py --serial 0x0123456789abcdef --region americas --ch 27 -o out.ts

# 8 MHz regions: give the center frequency in Hz
python3 oneseg_record.py --serial 0x0123456789abcdef --bandwidth 8 --freq 586e6 -o out.ts
```

**This has not been tested with real broadcasts outside Japan**, only with computed test signals (see "Test results"). Actual frequencies depend on the country and station, so check local information. It does not work in DVB-T, ATSC or DTMB countries.

Reports from other countries, or information about short IQ files readable with `--iq-file`, are welcome.

### Environment variables

| Variable | Meaning |
|---|---|
| `ONESEG_SERIAL` | Serial number used when `--serial` is omitted |
| `ONESEG_PROTECT_SERIALS` | Serial numbers never to open (comma-separated). List any Airspy used for other recording |
| `ONESEG_LIBAIRSPY` | Path to libairspy.so. If omitted, the standard locations are searched |
| `ONESEG_RTL_SERIAL` | RTL-SDR serial number used when `--serial` is omitted |
| `ONESEG_PROTECT_RTL_SERIALS` | RTL-SDR serial numbers never to open (comma-separated) |
| `ONESEG_LIBRTLSDR` | Path to librtlsdr.so. If omitted, the standard locations are searched |

### Playback

The saved file is a 1seg TS with H.264 video and HE-AAC audio. It plays in ffplay, VLC and similar players. ARIB captions are also included in the TS.

## Test results

Reception environment: a location in Tokyo with Tokyo Skytree in direct view, using an Airspy Mini and a UHF antenna. Reception conditions there are good, so results may differ farther from the transmitter or without line of sight.

| Test | Result |
|---|---|
| Channels 21–27 (1 minute each for 21–26, 10 minutes for 27) | No lost packets on all |
| Channels 16 and 30 (weaker signals), 1 minute each | No lost packets on either |
| Channel 32 (out-of-area station, very weak), 5 minutes | No lost packets. The earlier hard-decision version could hardly receive it at all |

Higher gains were used on channels 16, 30 and 32 (`--lna 14 --mix 15 --vga 13` on channel 32).

The earlier hard-decision version went through longer tests, including 2 hours on channel 27 and 10 minutes on each of channels 21–27, with no lost packets. The current version has not been run for longer than 10 minutes. A 5-minute capture of channel 16 was processed with both versions, and the contents matched (the current version starts slightly earlier and ends slightly later).

### Environment

The results in the table were obtained in this environment.

| Item | Details |
|---|---|
| Receiver | Airspy Mini (firmware v1.0.0-rc10-0-g946184a) |
| Connection | USB 2.0 (480 Mbps), not through a hub |
| Antenna | UHF Yagi antenna on the roof, no booster. Its cable is combined with an FM antenna and shared with a second receiver and other equipment (the splitter arrangement and its loss are not known) |
| Location | in Tokyo, with Tokyo Skytree in direct view |
| Date | evening of December 26, 2026 |
| CPU | Intel Core i5-7500 (4 cores, 4 threads, up to 3.8 GHz, 6 MB L3), intel_pstate powersave governor |
| Memory | 16 GB |
| OS | Ubuntu 20.04.6 LTS, Linux 5.15.0-139-generic |
| Software | from conda-forge: Python 3.12.16, numpy 2.5.5, GNU Radio 3.10.12.0 (gnuradio-core), volk 3.3.0, libairspy 1.0.10, libusb 1.0.30 |
| gr-isdbt | [Iwancof/gr-isdbt](https://github.com/Iwancof/gr-isdbt) at 40a23e8 |

To get the same versions, specify them in the installation example, as in `python=3.12.16 numpy=2.5.5 gnuradio-core=3.10.12.0 libairspy=1.0.10`. The commands used were:

```bash
python3 oneseg_record.py --serial <serial number> --ch 27 --seconds 600 -o ch27.ts                             # channels 21-27 (default gains)
python3 oneseg_record.py --serial <serial number> --ch 16 --seconds 60 --lna 12 --mix 12 --vga 9 -o ch16.ts
python3 oneseg_record.py --serial <serial number> --ch 30 --seconds 60 --lna 14 --mix 14 --vga 11 -o ch30.ts
python3 oneseg_record.py --serial <serial number> --ch 32 --seconds 300 --lna 14 --mix 15 --vga 13 -o ch32.ts
python3 tools/tscheck.py ch27.ts ch16.ts ch30.ts ch32.ts                                                   # count lost packets
```

Good gains depend on the location and antenna.

### Test signals

A test computes signals with various broadcast settings and compares the received TS with the original byte by byte. It uses neither an Airspy nor radio waves.

```bash
python3 tools/test_signals.py          # main combinations
python3 tools/test_signals.py --all    # every guard interval x code rate x interleaving x modulation
```

The generator (tools/gen_test_signal.py) is written from the standard without using gr-isdbt's transmitter blocks. The alignment between packets and the start of a frame, however, was matched to real Japanese broadcasts, on the assumption that it is the same for other settings.

### CPU load

CPU load depends on the processor and its clock speed at the time. The figures below were measured on a single machine and are only a guide. Small boards such as the Raspberry Pi have not been tested.

On a Core i5-7500 (power-saving governor, other work running), CPU use was 0.5–0.9 core in runs of 1 to 10 minutes, averaging 0.82 core over 10 minutes on channel 27. Processing the same capture takes about 20% more CPU time than with the earlier hard-decision version. Memory (RSS) was about 100 MB.

On a channel without a signal the program searches continuously for about the first 2 seconds, then about every 0.1 seconds. With a file of noise processed at real-time speed, CPU use fell from 0.46 core, when it searched continuously, to 0.30 core (0.32 core for normal reception under the same conditions). Most of the rest goes into receiving the samples and narrowing the band.

gr-isdbt silently discards packets it cannot correct, without setting the TEI flag, so TEI says nothing about reception quality. `tools/tscheck.py` therefore computes the number of lost packets from the clock reference in the broadcast. This is only correct for the TS as received: if a service was extracted or null packets were removed, the removed packets are counted as lost too.

## Limitations

- Only mode 3 is supported (modes 1 and 2 cannot be received)
- Only QPSK and 16QAM are supported for 1seg
- If the broadcast settings change during reception, the tool only reports it and does not switch
- The Airspy sample rate is fixed at 3 Msps (6 Msps real)
- Full-seg (the remaining 12 segments) is not handled

## Notes

- Recorded TS files contain broadcast content as is. Use them privately, within the limits of copyright law
- Do not redistribute received broadcasts over the internet or elsewhere

## How this was made

This tool was built with [Claude Code](https://claude.com/claude-code), Anthropic's AI coding tool. Claude Code wrote the code, tests and documentation under the author's direction and review. Operation with real broadcasts was checked in the author's environment (see "Test results").

## License

Copyright (C) 2026 tomolab

GPL v3 or later (GPL-3.0-or-later, same as gr-isdbt). See [LICENSE](LICENSE).

- The function that generates the pilot values (`_pilot_values` in airspy_oneseg/oneseg_rx.py) is a Python port of gr-isdbt C++ code
- gr-isdbt, GNU Radio and libairspy are not included in this repository. Install them separately under their own licenses

## Acknowledgments

- [gr-isdbt](https://github.com/git-artes/gr-isdbt) (ARTES, Universidad de la República, Uruguay) and its forks [tildearrow/gr-isdbt](https://github.com/tildearrow/gr-isdbt) and [Iwancof/gr-isdbt](https://github.com/Iwancof/gr-isdbt). Its RS decoder block is used for error correction. Earlier versions also used its Viterbi decoder and other blocks
- [Iwancof/HackRFOneSegTuner](https://github.com/Iwancof/HackRFOneSegTuner), a project that receives 1seg with a HackRF, was the starting point of this work (no code from it is included)
