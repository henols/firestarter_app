# M2732A — transcription of `Memory_Datasheets/47/M2732A_INTEL.pdf`

Intel, "M2732A 32K (4K x 8) UV Erasable PROM", Military. October 1986, order number 271007-001.
PDF page 1 is printed page 7-8.

Pages in this file: 1, 2, 4, 5, 6

## PDF page 1

Printed page 7-8.

Title: M2732A 32K (4K x 8) UV ERASABLE PROM. Subtitle: Military.

### Features

- 250 ns (M2732A-25) maximum access time ... HMOS-E technology.
- Compatible to high speed 5 MHz MiAPX 86/10 MPU ... zero wait state.
- Military temperature range: −55 °C to +125 °C (TC).
- Industry standard pinout ... JEDEC approved.
- Two line control.
- Low standby current ... 35 mA max.

### Description

The Intel M2732A is a 5V only, 32,768 bit ultraviolet erasable and electrically programmable
read-only memory (EPROM). The standard M2732A's access time is 450 ns with speed selection
(M2732A-25) available at 250 ns. The access time is compatible to high performance
microprocessors, such as the 5 MHz MiAPX 86/10. In these systems, the M2732A allows the
microprocessor to operate without the addition of WAIT states.

An important M2732A feature is the separate output control, Output Enable (/OE), from the Chip
Enable control (/CE). The /OE control eliminates bus contention in multiple bus microprocessor
systems. Intel's Application Note AP-72 describes the microprocessor system implementation of the
/OE and /CE controls on Intel's EPROMs. AP-72 is available from Intel's Literature Department.

The M2732A has a standby mode which reduces the power dissipation without increasing access time.
The maximum active current is 115 mA, while the maximum standby current is only 35 mA, a 66%
saving. The standby mode is achieved by applying a TTL-high signal to the /CE input.

The M2732A is fabricated with HMOS-E technology, Intel's high speed N-channel MOS Silicon Gate
Technology.

*HMOS is a patented process of Intel Corporation.

### Figure 1. Block Diagram

Figure: block diagram (271007-1). VCC, GND and VPP supply inputs. /OE and /CE go to the "/OE and
/CE logic", which controls the output buffers. A0–A11 address inputs go to the Y decoder and the
X decoder. The Y decoder drives Y-gating. The X decoder drives the 32,768-bit cell matrix. The
output buffers drive data outputs O0–O7.

### Mode Selection

| Mode | /CE (18) | /OE/VPP (20) | VCC (24) | Outputs (9–11, 13–17) |
|---|---|---|---|---|
| Read | VIL | VIL | +5 | DOUT |
| Standby | VIH | Don't Care | +5 | High Z |
| Program | VIL | VPP | +5 | DIN |
| Program Verify | VIL | VIL | +5 | DOUT |
| Program Inhibit | VIH | VPP | +5 | High Z |

### Figure 2. Configuration

Figure: 24-pin DIP pin configuration (271007-2).

| Pin | Signal | Signal | Pin |
|---|---|---|---|
| 1 | A7 | VCC | 24 |
| 2 | A6 | A8 | 23 |
| 3 | A5 | A9 | 22 |
| 4 | A4 | A11 | 21 |
| 5 | A3 | /OE/VPP | 20 |
| 6 | A2 | A10 | 19 |
| 7 | A1 | /CE | 18 |
| 8 | A0 | O7 | 17 |
| 9 | O0 | O6 | 16 |
| 10 | O1 | O5 | 15 |
| 11 | O2 | O4 | 14 |
| 12 | GND | O3 | 13 |

### Pin Names

| Pin | Name |
|---|---|
| A0–A11 | Addresses |
| /CE | Chip Enable |
| /OE | Output Enable |
| O0–O7 | Outputs |

## PDF page 2

Printed page 7-9.

### Absolute Maximum Ratings*

- Temperature under bias: −55 °C to +135 °C.
- Storage temperature: −65 °C to +150 °C.
- All input or output voltages with respect to ground: +6V to −0.3V.
- VPP supply voltage with respect to ground during programming: +22V to −0.3V.

NOTICE: This is a production data sheet. The specifications are subject to change without
notice.

*WARNING: Stressing the device beyond the "Absolute Maximum Ratings" may cause permanent damage.
These are stress ratings only. Operation beyond the "Operating Conditions" is not recommended and
extended exposure beyond the "Operating Conditions" may affect device reliability.

### D.C. and A.C. Operating Conditions During Read

| | M2732A-25 | M2732A-45 |
|---|---|---|
| Operating temperature range (TC) | −55 °C to +125 °C | −55 °C to +125 °C |
| VCC power supply | 5V ±10% | 5V ±10% |

### Read Operation — D.C. Characteristics

| Symbol | Parameter | Min | Typ (1) | Max | Unit | Test Conditions |
|---|---|---|---|---|---|---|
| IIL | Input Load Current | | | 10 | µA | VIN = 5.5V |
| ILO | Output Leakage Current | | | 10 | µA | VOUT = 5.5V |
| ICC1 | VCC Current (Standby) | | | 35 | mA | /CE = VIH, /OE = VIL |
| ICC2 | VCC Current (Active) | | | 115 | mA | /OE = /CE = VIL |
| VIL | Input Low Voltage | −0.1 | | 0.8 | V | |
| VIH | Input High Voltage | 2.0 | | VCC + 1 | V | |
| VOL | Output Low Voltage | | | 0.45 | V | IOL = 2.1 mA |
| VOH | Output High Voltage | 2.4 | | | V | IOH ±400 µA |

NOTE: 1. Typical values are for TC = 25 °C and nominal supply voltages.

### A.C. Characteristics

| Symbol | Parameter | M2732A-25 Min | M2732A-25 Max | M2732A-45 Min | M2732A-45 Max | Unit | Test Conditions |
|---|---|---|---|---|---|---|---|
| tACC | Address to Output Delay | | 250 | | 450 | ns | /CE = /OE = VIL |
| tCE | /CE to Output Delay | | 250 | | 450 | ns | /OE = VIL |
| tOE | Output Enable to Output Delay | 10 | 100 | 10 | 150 | ns | /CE = VIL |
| tDF (2) | Output Enable High to Output Float | 0 | 90 | 0 | 130 | ns | /CE = VIL |
| tOH (2) | Output Hold from Addresses, /CE or /OE Whichever Occurred First | 0 | | 0 | | ns | /CE = /OE = VIL |

The Typ columns are empty. The text of note (2) is not on this page.

## PDF page 4

Printed page 7-11.

### Device Operation

The five modes of operation of the M2732A are listed in Table 1. A single 5V power supply is
required in the read mode. All inputs are TTL levels except for /OE/VPP during programming. In the
program mode the /OE/VPP input is pulsed from a TTL level to 21V.

#### Table 1. Mode Selection

| Mode | /CE (18) | /OE/VPP (20) | VCC (24) | Outputs (9–11, 13–17) |
|---|---|---|---|---|
| Read | VIL | VIL | +5 | DOUT |
| Standby | VIH | Don't Care | +5 | High Z |
| Program | VIL | VPP | +5 | DIN |
| Program Verify | VIL | VIL | +5 | DOUT |
| Program Inhibit | VIH | VPP | +5 | High Z |

### Read Mode

The M2732A has two control functions, both of which must be logically satisfied in order to
obtain data at the outputs. Chip Enable (/CE) is the power control and should be used for device
selection. Output Enable (/OE) is the output control and should be used to gate data to the output
pins, independent of device selection. Assuming that addresses are stable, address access time
(tACC) is equal to the delay from /CE to output (tCE). Data is available at the outputs after the
falling edge of /OE, assuming that /CE has been low and addresses have been stable for at least
tACC−tOE.

### Standby Mode

The M2732A has a standby mode which reduces the active power current by 66%, from 115 mA to 35 mA.
The M2732A is placed in the standby mode by applying a TTL high signal to the /CE input. When in
standby mode, the outputs are in a high impedance state, independent of the /OE input.

### Output OR-Tieing

Because EPROMs are usually used in larger memory arrays, Intel has provided a 2 line control
function that accommodates this use of multiple memory connection. The two line control function
allows for:

a) the lowest possible memory power dissipation, and
b) complete assurance that output bus contention will not occur.

To use these two control lines most efficiently, it is recommended that /CE (pin 18) be decoded and
used as the primary device selecting function, while /OE (pin 20) be made a common connection to
all devices in the array and connected to the READ line from the system control bus. This ensures
that all deselected memory devices are in their low power standby mode and that the outputs pins
are only active when data is desired from a particular memory device.

### Programming

Programming is the same as Intel's M2732 except for the programming voltage. In the program mode
the M2732A /OE/VPP input is pulsed from a TTL low level to 21V (25V for the M2732). **Exceeding
21.5V will damage the M2732A.**

Initially, and after each erasure, all bits of the M2732A are in the "1" state. Data is introduced
by selectively programming "0's" into the desired bit locations. Although only "0's" will be
programmed, both "1's" and "0's" can be present in the data word. The only way to change a "0" to
a "1" is by ultraviolet light erasure.

The M2732A is in the programming mode when the /OE/VPP input is at 21V. It is required that a
0.1 µF capacitor be placed across /OE/VPP and ground to suppress spurious voltage transients which
may damage the device. The data to be programmed is applied 8 bits in parallel to the data output
pins. The levels required for the address and data inputs are TTL.

When the address and data are stable, a 50 ms, active low, TTL program pulse is applied to the /CE
input. A program pulse must be applied at each address location to be programmed. You can program
any location at any time—either individually, sequentially, or at random. The program pulse has a
maximum width of 55 ms. The M2732A must not be programmed with a DC signal applied to the /CE
input.

Programming of the multiple M2732As in parallel with the same data can be easily accomplished due
to the simplicity of the programming requirements. Like inputs of the paralleled M2732As may be
connected together when they are programmed with the same data. A low level TTL pulse applied to
the /CE input programs the paralleled M2732As.

## PDF page 5

Printed page 7-12.

### Program Inhibit

Programming of multiple M2732As in parallel with different data is also easily accomplished.
Except for /CE, all like inputs (including /OE) of the parallel M2732As may be common. A TTL level
program pulse applied to a M2732A's /CE input with /OE/VPP at 21V will program that M2732A. A high
level /CE input inhibits the other M2732As from being programmed.

### Program Verify

A verify should be performed on the programmed bits to determine that they were correctly
programmed. The verify is accomplished with /OE/VPP and /CE at VIL. Data should be verified tDV
after the falling edge of /CE.

### Erasure Characteristics

The erasure characteristics of the M2732A are such that erasure begins to occur when exposed to
light with wavelengths shorter than approximately 4000 Angstroms (Å). It should be noted that
sunlight and certain types of fluorescent lamps have wavelengths in the 3000–4000 Å range. Data
shows that constant exposure to room level fluorescent lighting could erase the typical M2732A in
approximately 3 years, while it would take approximately 1 week to cause erasure when exposed to
direct sunlight. If the M2732A is to be exposed to these types of lighting conditions for extended
periods of time, opaque labels should be placed over the M2732A window to prevent unintentional
erasure.

The recommended erasure procedure for the M2732A is exposure to shortwave ultraviolet light which
has a wavelength of 2537 Angstroms (Å). The integrated dose (i.e., UV intensity × exposure time)
for erasure should be a minimum of 15 W-sec/cm². The erasure time with this dosage is
approximately 15 to 20 minutes using an ultraviolet lamp with 12000 µW/cm² power rating. The
M2732A should be placed within 1 inch of the lamp tubes during erasure. Some lamps have a filter
on their tubes which should be removed before erasure.

### Programming — D.C. Programming Characteristics (1)

TC = 25 °C ±5 °C; VCC = 5V ±5%; VPP = 21V ±0.5V.

| Symbol | Parameter | Min | Typ | Max | Unit | Test Conditions |
|---|---|---|---|---|---|---|
| ILI | Input Current (All Inputs) | | | 10 | µA | VIN = VIL or VIH |
| VOL | Output Low Voltage During Verify | | | 0.45 | V | IOL = 2.1 mA |
| VOH | Output High Voltage During Verify | 2.4 | | | V | IOH = −400 µA |
| ICC | VCC Supply Current | | 85 | 125 | mA | |
| VIL | Input Low Level (All Inputs) | −0.1 | | 0.8 | V | |
| VIH | Input High Level (All Inputs Except /OE/VPP) | 2.0 | | VCC + 1 | V | |
| IPP | VPP Supply Current | | | 35 | mA | /CE = VIL, /OE = VPP |

NOTE: 1. When programming the M2732A, a 0.1 µF capacitor is required across /OE/VPP and ground to
suppress spurious voltage transients which may damage the device.

## PDF page 6

Printed page 7-13.

### A.C. Programming Characteristics

TC = 25 °C ±5 °C; VCC = 5V ±5%; VPP = 21V ±0.5V.

| Symbol | Parameter | Min | Typ | Max | Unit | Test Conditions* |
|---|---|---|---|---|---|---|
| tAS | Address Setup Time | 2 | | | µs | |
| tOES | /OE Setup Time | 2 | | | µs | |
| tDS | Data Setup Time | 2 | | | µs | |
| tAH | Address Hold Time | 0 | | | µs | |
| tOEH | OE Hold Time | 2 | | | µs | |
| tDH | Data Hold Time | 2 | | | µs | |
| tDF | Chip Enable to Output Float Delay | 0 | | 130 | ns | |
| tDV | Data Valid from /CE | | | 1 | µs | /CE = VIL, /OE = VIL |
| tPW | /CE Pulse Width During Programming | 45 | 50 | 55 | ms | |
| tPRT | /OE Pulse Rise Time During Programming | 50 | | | ns | |
| tVR | VPP Recovery Time | 2 | | | µs | |

### *A.C. Test Conditions

- Input rise and fall times (10% to 90%): 20 ns.
- Input pulse levels: 0.45V to 2.4V.
- Input timing reference level: 1.0V and 2.0V.
- Output timing reference level: 0.8V and 2.0V.

### Programming Waveforms

Figure: programming waveforms (271007-4). One address N, first PROGRAM, then PROGRAM VERIFY.

- ADDRESSES: address N becomes valid at the start of PROGRAM and stays valid to the end of PROGRAM
  VERIFY.
- tAS (2): from address valid to the falling edge of /CE.
- DATA: DATA IN STABLE ADD N during PROGRAM. tDS (2) from data stable to the falling edge of /CE.
  tDH (2) from the rising edge of /CE to the end of the data. Then Hi Z. During PROGRAM VERIFY,
  DATA OUT VALID ADD N, tDV (1) after the falling edge of /CE. tDF (0.13) MAX from the rising edge
  of /CE to output float.
- /OE/VPP: rises from VIL to VPP with rise time tPRT (0.05). tOES (2) from VPP to the falling edge
  of /CE. tOEH (2) from the rising edge of /CE to the fall of /OE/VPP. /OE/VPP then stays at VIL
  through PROGRAM VERIFY.
- /CE: low for tPW (45 ms) during PROGRAM. tVR (2) from /OE/VPP at VIL to the falling edge of /CE
  for PROGRAM VERIFY.
- tAH (0): from the rising edge of /CE at the end of PROGRAM VERIFY to the address change.

NOTES:
1. All times shown in ( ) are minimum and in µs unless otherwise specified.
2. The input timing reference level is 1V for a VIL and 2V for a VIH.
