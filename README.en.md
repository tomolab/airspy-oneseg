# airspy-oneseg

[日本語](README.md)

A tool that receives 1seg (ISDB-T partial reception, the mobile service of Japanese digital terrestrial TV) with an Airspy Mini and saves it as a transport stream (`.ts`) file.

1seg occupies only the central ~430 kHz of a 6 MHz channel. This tool processes just that narrow band, so it needs far less CPU than demodulating the whole 6 MHz channel.

- Low CPU load: 0.3–0.9 core measured on a Core i5-7500 (about 0.8 core on average in runs of 10 minutes or longer). The load varies with the machine and its state at the time
- Reads the Airspy Mini directly through libairspy (no SoapySDR or gr-osmosdr)
- Opens the Airspy by serial number. You can also list serial numbers that must never be opened, so an Airspy used by another application is not grabbed by mistake

Built with [Claude Code](https://claude.com/claude-code).

## How it works

![Processing flow from the Airspy Mini to the TS file: the front end converts to 1.016 Msps, the OFDM receiver handles segment 0 only and detects the broadcast settings, and gr-isdbt does error correction](docs/pipeline.en.svg)

A full-band receiver runs an 8192-point FFT at 8.127 Msps. Keeping the carrier spacing (about 992 Hz) unchanged, this tool runs at 1/8 of that rate with a 1024-point FFT. See [docs/TECHNICAL.en.md](docs/TECHNICAL.en.md) for details.

## Requirements

- Airspy Mini (Airspy R2 is untested) and a UHF antenna
- Linux (tested on Ubuntu 20.04)
- Python 3.10 or later, numpy
- GNU Radio 3.10
- gr-isdbt (only its back-end blocks are used). Tested with [Iwancof/gr-isdbt](https://github.com/Iwancof/gr-isdbt) at commit 40a23e8; other versions have not been tried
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

git clone https://github.com/tomolab/airspy-oneseg.git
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
| Channels 21–27, 10 minutes each | No lost packets and no frame slips on all |
| Channel 16 (weak signal), 1 minute × 3 | No lost packets on all |
| 1-minute recording repeated 20 times | All OK |
| Channel 27, 2 hours | 31122 frames, no slips, no lost packets |

### Test signals

A test computes signals with various broadcast settings and compares the received TS with the original byte by byte. It uses neither an Airspy nor radio waves.

```bash
python3 tools/test_signals.py          # main combinations
python3 tools/test_signals.py --all    # every guard interval x code rate x interleaving x modulation
```

The generator (tools/gen_test_signal.py) is written from the standard without using gr-isdbt's transmitter blocks. The alignment between packets and the start of a frame, however, was matched to real Japanese broadcasts, on the assumption that it is the same for other settings.

### CPU load

CPU load depends on the processor and its clock speed at the time. The figures below were measured on a single machine and are only a guide. Small boards such as the Raspberry Pi have not been tested.

On a Core i5-7500 (power-saving governor, other work running), CPU use averaged 0.77 core in the 2-hour run and also 0.77 core in the 10-minute channel 16 run. Under favorable conditions it dropped to about 0.3 core. Memory (RSS) was about 100 MB.

The table above was measured with the version before it was cleaned up for publication. The current version, which detects the settings automatically, received channels 21–27 for 20 seconds to 5 minutes each with no lost packets. On channel 16, which is weak, one of two 5-minute runs lost nothing and the other lost 7 of about 82,800 packets. The 5-minute capture without losses was also processed with the version before automatic detection, and the output was identical.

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

- [gr-isdbt](https://github.com/git-artes/gr-isdbt) (ARTES, Universidad de la República, Uruguay) and its forks [tildearrow/gr-isdbt](https://github.com/tildearrow/gr-isdbt) and [Iwancof/gr-isdbt](https://github.com/Iwancof/gr-isdbt). Their blocks are used for the error-correction back end
- [Iwancof/HackRFOneSegTuner](https://github.com/Iwancof/HackRFOneSegTuner), a project that receives 1seg with a HackRF, was the starting point of this work (no code from it is included)
