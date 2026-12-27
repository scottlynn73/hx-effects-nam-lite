# DSP-to-ARM link and USB audio: findings

How the HX Effects' DSP reaches the ARM side over the 192 kHz I2S link, and how USB audio was turned on
(`tools/usbaudio_patch.py`, `tools/usbtap_patch.py`; build and use in `docs/usb-audio.md`). Offline work reads
the user's own git-ignored firmware files; nothing from any firmware is stored here. Comparisons with the HX Stomp
give addresses and behaviour only. Since 2026-12-27 the DSP tap lives in Block 2 (0xC6F00), not Block 3.

## Audio I/O: SPORT streams and the frame loop (2026-12-23)

- SPORT control words set at start-up (0x60928c..): receive on SPORT0 A+B, SPORT1 A, SPORT2 A; transmit on SPORT4 A+B,
  SPORT5 A. All I2S, 32-bit slots, samples 24-bit left-justified.
- Channel table at DM 0xE1492, 4 words an entry: chain pointer, count, modify, buffer. Entry order: SP2A rx, SP5A tx,
  SP0A rx, SP0B rx, SP1A rx, SP4A tx, SP4B tx. Ping-pong TCB pairs follow at 0xE14AE.. .
- SP0/SP1/SP4 halves are 32 words = 16 stereo samples a block. SP2A/SP5A halves are 128 words and were all zeros.
- Seen live (Pass Probe, volume -60): input noise on SP0A, SP0B, SP1A; the -60 dB output on SP4A (likely main out).
- Getter 0x17541F (channel 0..6 in R4) returns the half free for processing, read from the DMA index registers.
- Frame loop at 0x175584: fetches the 7 buffer pointers (DM 0xC4618..19, 0xC53DC..E0), runs the audio graph
  (0x173399), then `JUMP 0x175584` at 0x175640. That word is a hook point for a block-free output tap: copy SP4A's
  32 words a block to a DDR2 ring (~96k words/s stereo; 16-bit packed fits the listen push).

### DAI pin routing (offline: emulated the SRU setup at 0x6092ad..0x60967f)

Read-modify-write only, no branches, so the final register values are exact for every field it writes.
Signal-code tables are from the ADSP-2146x HRM as I remember them; the data-out codes fit exactly (three
consecutive codes for exactly the three transmitters), the PCG pin codes are the least certain part.

| Signal | Source / pin | Clock group |
|---|---|---|
| SP0A rx data | DAI_P18 in | PCG B |
| SP0B rx data | DAI_P19 in | PCG B |
| SP1A rx data | DAI_P06 in | PCG B |
| SP4A tx data | DAI_P01 out | PCG B |
| SP4B tx data | DAI_P02 out | PCG B |
| **SP2A rx data** | **DAI_P15 in** | **PCG A** |
| **SP5A tx data** | **DAI_P20 out** | **PCG A** |
| PCG clock/frame outputs | DAI_P04, P09 (= P17, same signal), P10, P11 | |

Clocks and frame syncs (SRU_CLK0/SRU_FS0 = 0x39D073BD): SPORT0, 1, 4 on PCG B; SPORT2, 5 on PCG A.
PCG setup at 0x175029: A = clock /4, frame /256; B = clock /16, frame /1024, both from the same external
source. Both give 64 bit clocks a frame (I2S, 2 x 32), so **the SPORT2/SPORT5 link runs at 4x the codec rate:
192 kHz stereo if the codecs run at 48 kHz** (49.152 MHz master clock). That matches its 128-word halves.

So there is a second, separate full-duplex 192 kHz stereo I2S link, both directions silent in normal use.
Candidates: the ARM's second I2S port (a USB-audio path as on other Helix units), a digital output part, or
nothing fitted. Next: continuity from DAI_P15, P20 and the PCG A pins to the ARM's pins (unit unplugged).

DSP balls (ADSP-21469 data sheet Rev B, 324-ball CSP_BGA; standard and automotive tables agree): all 20 DAI
pins sit in one corner, rows R..V, columns 11..16. Mystery link: DAI_P15 = V12 (in), DAI_P20 = U11 (out).
PCG pins: P04 = U15, P09 = T14, P10 = R14, P11 = V13, P17 = T12. Codec data: P01 = T16, P02 = R16, P06 = R15,
P18 = R12, P19 = V11. CLKIN = U16.

### The same link on the HX Stomp, and the ARM end (offline, v3.80)

- Stomp DSP: SPORT control words and PCG A/B dividers are identical to the Effects. The routing differs in two
  places only: the Stomp also drives DAI_P03 (signal code 0x2C) and routes PCG B to one more peripheral
  (SRU 0x2435/0x2454). So SPORT2/SPORT5 on PCG A is the Stomp's USB-audio link, and the Effects DSP runs the same
  shared setup.
- ARM side, M0 image, identical in both: an audio-start routine (Stomp 0x200003CC, Effects 0x200007F4) is called
  unconditionally from M0 start-up (Stomp 0x2000077A, Effects 0x20000AFE). It sets pins P6_0 = 0x54, P3_1 = 0x51,
  P3_2 = 0x10, P6_2 = 0x53 and configures I2S0: DAI = 0x7FB, DAO = 0x87FB (32-bit stereo, slave, 32-bit half
  frame, TX muted at start), TXMODE = 6 (transmit shares the receive clock), RXMODE = 0. P3_0 stays at reset
  function 0, the I2S0 receive bit clock. The DSP is the clock master.
  (Correction to an earlier note: the Effects M0 *does* set pins to I2S functions, here.)
- On the Effects, the M4's DSP driver then sets P3_0 to SSP0_SCK, the clock of the ARM->DSP SPI link. That takes
  away the I2S0 bit clock both directions depend on. So on the Effects, the ARM end of the 192 kHz link cannot run
  as it does on the Stomp: the board most likely does not connect P3_0 to the DSP's PCG A clock (driving it as an
  SPI clock would fight the DSP otherwise). The data and frame-sync pins may or may not be wired.

### Live check on the Effects (registers read through the memory window, tools/memwin.py, 2026-12-23)

Read with the CPU through a RAM-only memory-window handler (no flash). Pin mux: P3_0 = 0x24 (function 4,
SSP0_SCK: the DSP SPI clock), P3_1 = 0x51, P3_2 = 0x10, P6_0 = 0x54, P6_2 = 0x53 (the M0 audio start's values).
I2S0: DAO = 0x87FB and DAI = 0x7FB, both with STOP and RESET set (TX also muted); STATE = 0x7, both FIFOs empty.
Clocks are on (CCU1 0x40051218 = 1, BASE_APB1_CLK from PLL1). So on the Effects I2S0 is configured by the shared
start-up code and then never started, and its bit-clock pin is the SPI clock. The 192 kHz DSP link has no
partner on the ARM here. (Caution: a block read that included the write-only TXFIFO at 0x400A2008 hung the USB
core; read single registers the firmware itself reads.)

**Correction (same day).** The pin functions above came from a badly extracted pin table. Decoded from a clean
extraction (pdftotext -raw, LPC435x data sheet Rev 5.4), the live pin values give I2S0 a complete 4-pin interface
that does not use P3_0: P6_0 = f4 I2S0_RX_SCK (bit clock in), P3_1 = f1 I2S0_RX_WS (frame sync in), P3_2 = f0
I2S0_TX_SDA (data out), P6_2 = f3 I2S0_RX_SDA (data in); TXMODE = 6 makes transmit use the receive clock. P3_0 being
SSP0_SCK therefore does not take I2S0's clock away. What is known: I2S0 is configured and stopped on the Effects.
What is not known: whether P6_0, P3_1, P3_2, P6_2 are wired to the DSP's DAI pins on this board. A safe test: start
I2S0 receive only (DAI STOP and RESET cleared) and see whether its FIFO fills, which needs a clock on P6_0.

**Receive test (live, 2026-12-23):** with I2S0's interrupt off (M0 NVIC ISER = 0x902) and no DMA, DAI was set
from 0x7FB to 0x7E3 (STOP and RESET cleared; slave mode) for 0.1 s, then put back. The receive FIFO went from 0 to
8 (full) within 16 ms and stayed full. A slave receiver only shifts data in on an external bit clock and frame
sync, so a clock reaches P6_0 / P3_1 on the Effects board. Most likely the DSP's PCG A pair (the 192 kHz link).
Not yet shown: that the clock is PCG A rather than the codec clock (stop PCG A from the DSP and repeat), or
that the data pins (P3_2 out, P6_2 in) are wired.

**Clock and data tests (hb16 image, 2026-12-23):**
- Clock: stopping PCG A on the DSP (DM(0x24C0) = 0x100 via the heartbeat write command) left the ARM I2S0 receive
  FIFO empty after a reset; restoring 0xC0000100 filled it again. The ARM's I2S0 bit clock is the DSP's PCG A.
- DSP -> ARM data: a pattern written into SPORT5A's transmit halves (0xC47A0, 0xC4820; nothing else writes them)
  arrived in the ARM's I2S0 RXFIFO (0x400A200C): 10 of 24 reads were pattern words 0x5A00xx00. Buffers cleared
  afterwards. So DAI_P20 -> P6_2 (I2S0_RX_SDA) is wired, with clock and frame sync.
- ARM -> DSP: 8 words in the TX FIFO drain in microseconds and underrun to zeros, so the SPORT2A buffers read
  30 ms later showed only zeros. Inconclusive; needs a continuous source (e.g. P3_2 as GPIO and the DSP reading
  its DAI pin state) or a running ARM TX loop.
- Note: hotpatch.Dsp.write did not change the IOP register 0x24C0; the heartbeat write command (op 1) did.
- ARM -> DSP data: P3_2 switched to GPIO5[9] (SCU 0x14, DIR5 bit 9) and held high, then low: all 256 words of
  SPORT2A's receive halves (0xC4620, 0xC46A0) read 0xFFFFFFFF, then 0, twice each way; pin restored (SCU 0x10).
  So P3_2 -> DAI_P15 is wired. (0x24B8 read 0 throughout: not the DAI pin-status register.)

**Result: the 192 kHz full-duplex I2S link between the DSP (SPORT2A in, SPORT5A out, PCG A) and the ARM's I2S0
(P6_0 clock, P3_1 frame sync, P6_2 data in, P3_2 data out) is fully wired on the HX Effects**, as on the HX Stomp,
where it carries USB audio. The Effects firmware configures it at start-up and never starts it.

## USB audio on the Effects: Stomp vs Effects USB core (offline, 2026-12-23)

Both units run the same USB core on the ARM's M0 (same device stack, same source files; the Effects build keeps
its assert file names: usbAudio.c, appAudio.c, usbMidi.c, usbBulk.c, usbEcom.c, appUSB.c).

**Descriptors (high-speed configuration):**

| | Stomp (PID 0x4246) | Effects (PID 0x4245) |
|---|---|---|
| IF0 | vendor bulk 0x81/0x01 (HX Edit) | same |
| Audio control | IF1, UAC2 (class 01/01/20), clock source, 8-ch terminals | IF1, UAC1 header only (for MIDI) |
| Audio streaming | IF2 alt1: iso OUT 0x03, IF3 alt1: iso IN 0x83 (async), 224 B every 125 us, 8 ch, 4-byte slots, 24 bit | none |
| MIDI | IF4, bulk 0x02/0x82 | IF2, same endpoints |
| HID | IF5, interrupt **0x84** | IF3, interrupt **0x83** |
| IAD | interfaces 1-4 | interfaces 1-2 |

8 channels x 48 kHz each way: exactly the 192 kHz stereo DSP link (SPORT2A in, SPORT5A out).

**Code still present on the Effects (and called):**
- usbAudio init (Effects 0x20003228, Stomp 0x200042a8, 88% alike) runs at startup from the shared audio-start
  routine: registers endpoints 0x83 and 0x03, two 224-byte buffers each, 8 channels.
- I2S0 driver (setup, start/stop, IRQ handler; Effects 0x200043f4..0x20004566 vs Stomp 0x20000a44..0x20000bb6,
  80-98% alike). M0 vector 44 (I2S) points at it on both.
- The USB interrupt path that reads I2S0 (Effects 0x2000174a, Stomp 0x20002b28, 88% alike).
- Sample-rate handling with 48000/44100/96000 constants (Effects 0x20003088, Stomp 0x20003f94).
- App event handler that calls the audio start/stop functions (Effects 0x20000904, Stomp 0x200004c4, 98% alike).

**What the Effects changed:**
1. Config descriptor: audio interfaces removed (157 B vs 304 B). Pointer passed to the stack init at
   Effects literal 0x20000b60 (loaded at 0x20000aca). No hard-coded length.
2. HID endpoint moved from 0x84 to 0x83 (Effects movs at 0x20003f6a, 0x20004040, 0x200040be), which now clashes
   with the audio IN endpoint the audio init still registers.
3. Interface numbers shifted (MIDI 4 -> 2, HID 5 -> 3), e.g. the MIDI and HID interface checks compare with 4 and 5 on the Stomp, 2 and 3 on the Effects.
4. The M0's I2S0 is never started (no host ever selects the streaming alt setting); the M0 I2S interrupt is off.

**Minimum change list for USB audio (hypothesis):**
- M0: point the stack at a descriptor in the Stomp's interface layout (304 B; usbaudio_patch.py writes it out from
  the UAC2 spec, no Stomp bytes; needs free M0 RAM: image ends 0x2000667c, stack top
  0x2000c000), move HID back to 0x84, restore interface numbers 4/5 for MIDI/HID (or renumber the audio interfaces
  to fit after them), and check the UAC2 class requests (clock source GET CUR/RANGE) are answered.
- DSP: copy the wanted signal into SPORT5A transmit halves (PC record) and take SPORT2A receive halves (PC play)
  from the frame loop (hook 0x175640). Ours to write.
- PC: Windows' built-in UAC2 driver should bind the audio function of a composite device; check whether the
  installed Line 6 driver claims PID 0x4245.

**Follow-up checks (offline, same day):**
- Audio class requests: still handled on the Effects. The usbAudio init registers the class-request hook
  (stack function 0x2000280c, type 1 = class) with handler 0x20003088 (Stomp 0x20003f94, same logic): clock
  source entity 0x10, sample-frequency control, 48000/44100/96000. Endpoint handlers are registered per endpoint
  (0x20002860); HID registering 0x83 later overwrites the audio IN handler on the Effects.
- Start/stop trigger: the app's USB event callback (Effects 0x20000900, Stomp 0x200004c0) is passed to the stack
  init next to the descriptor pointers (Effects literal 0x20000b6c). On event 2 it calls appAudio start
  (0x20000850 -> usbAudio start 0x20003330) or stop (0x2000087c -> 0x200035a8); identical on both. So the M0's
  only gate is the descriptor (plus the HID endpoint clash).
- Main ARM app (M4): the Effects still carries the shared Helix strings for "USB In 1/2 Trim/Destination" and
  "Re-amp Src (USB 7/8)", which the Effects menus don't show. Nothing found that gates the M0's USB audio; DSP
  routing is ours to write, so the M4 need not change for a first test.
- Windows: the installed Line 6 audio driver (oem3.inf, 2.00.0.0) binds only the Stomp's audio function
  (VID_0E41&PID_4246&MI_01). Nothing binds PID 0x4245's audio, so Windows' built-in UAC2 driver would take it
  (WASAPI, no ASIO).

## USB audio working on the Effects (live, 2026-12-23)

Built with `tools/usbaudio_patch.py` (USB core) and `tools/usbtap_patch.py` (DSP), flashed on the everyday image.
Windows' own UAC2 driver (`usbaudio2`) binds it: "Microphone (HX Effects)" and "Speakers (HX Effects)", 8 channels,
48 kHz, 24 bits in 4-byte slots. Discord and other shared-mode apps record the main out.

**USB core (M0) changes, `usbaudio_patch.py`:**
- High-speed configuration written out from the USB Audio 2.0 and USB-MIDI specifications (no bytes from the
  Stomp's firmware), in the Stomp's interface layout: vendor IF0, UAC2 AC IF1, OUT stream IF2, IN stream IF3,
  MIDI IF4, the Effects' HID as IF5 (endpoint 0x84). It sits in free RAM after the USB core's image.
- Own AC topology (clock 0x10; IT 0x20 USB streaming -> OT 0x21 speaker; IT 0x30 microphone -> OT 0x40 USB
  streaming). The Stomp's single path makes Windows refuse the device (event 35).
- OUT endpoint declared adaptive: an asynchronous OUT without a feedback endpoint fails (event 37, Code 10).
- Channel mask 0x3 (channels 1-2 = front left/right). With mask 0, Windows' shared-mode mix drops every channel
  (exact silence in 2-channel apps).
- The audio class handler (0x20003634) started streaming only on SET_INTERFACE of IF2 (playback) alternate 1. A
  one-branch patch at 0x20003656 makes IF3 (recording) alternate != 0 start it too, so opening only the mic works.
  (Line 6's own driver starts the Stomp with vendor request bRequest 2, wValue 1; that request also works here.)

**What the USB core needs from the link:** the I2S interrupt (0x20004560) syncs on the first word with bit 0 set,
counts 8 words a frame, and calls the error callback when slot 0 lacks bit 0. That callback posts a stream reset.
So the DSP must set bit 0 of slot 0 in every frame and must fill every buffer it sends.

**DSP side, `usbtap_patch.py`:** every SPORT DMA chain is three buffers (TCBs at 0xE1495..):

| Stream | Buffers | Words |
|---|---|---|
| SP2A link from the ARM | 0xC4620, 0xC46A0, 0xC4720 | 128 |
| SP5A link to the ARM | 0xC47A0, 0xC4820, 0xC48A0 | 128 |
| SP0A / SP0B inputs | 0xC4920.. / 0xC4980.. | 32 |
| SP4A / SP4B outputs | 0xC4A40.. / 0xC4AA0.. | 32 |

An unfilled third link buffer sent zeros, failed the marker check and reset the stream about 1,000 times a second;
that was the last bug. The tap hooks the frame loop's first instruction (0x175584, once per 16-sample block, 3,000
times a second; the loop's last jump at 0x175640 runs only about 24 times a second). Each block it copies the last
finished output and input buffers into the link buffer the DMA just finished:

| USB channel | Source |
|---|---|
| 1-2 | out A (SP4A) = main out: follows the input at exactly the preset's gain, correlation 0.993 |
| 3-4 | out B (SP4B) |
| 5-6 | input SP0A: guitar, and the same signal +24.2 dB (a dual-gain converter; it clips) |
| 7-8 | input SP0B (identical to SP0A on this unit) |

**PC side:** WASAPI shared mode gives the mic as 2 channels (the main out). For all 8 channels, record in exclusive
mode: `tools/wasapi_cap.c` (build with w64devkit gcc). `tools/usb_monitor.py` plays the mic to another output device.
Windows reports about 22 ms for the shared-mode input; the USB core's own buffering is a few milliseconds.

**Tools used to find the stream resets:** `tools/i2sirq_count.py` (I2S interrupts and FIFO level at entry: no
words lost) and `tools/uareset_count.py` (which site calls the error callback and the event post 0x200007ec).

**Not done:** playback from the PC into the DSP (SP2A buffers are filled; nothing mixes them in yet).
