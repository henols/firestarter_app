# M28F256 (Intel) — transcription of `Memory_Datasheets/48/M28F256-INTEL.pdf`

Manufacturer: Intel. Data sheet "M28F256", marked PRELIMINARY. Each page has the header "INTEL
CORP (UP/PRPHLS)" and the hand-written mark "T-46-13-27". The pin figure has the drawing number
271086-2. The printed page number is "6-" followed by the PDF page number.

Pages in this file: 1, 2, 5, 6, 9, 10, 13, 14, 17

## PDF page 1

Printed page 6-1.

M28F256 256K (32K x 8) CMOS FLASH MEMORY, Military. PRELIMINARY.

- Flash Electrical Chip-Erase
  - 1 Second Typical
- Quick-Pulse Programming™
  - 100 µs Typical Byte-Program
  - 4 Second Chip-Program
- 100 Erase/Program Cycles
- 200 ns Access Time
- 12.75V VPP
- Command Register Architecture for Microprocessor/Microcontroller Compatible Write Interface
- Low Power Consumption
  - 100 µA Maximum Standby Current
- ETOX™ Flash-Memory Technology
  - EPROM-Compatible Process Base
  - High-Volume Manufacturing Experience

Intel's M28F256 is a 256 kbit-wide CMOS flash-memory. It offers the most cost-effective and
reliable alternative for updatable non-volatile memory. The M28F256 adds electrical chip-erasure
and reprogramming to EPROM technology. Memory contents of the M28F256 can be erased and
reprogrammed: 1) in a socket; 2) in a PROM-programmer; 3) on-board during subassembly test; 4)
in-system during final test; and 5) in-system after-sale.

The M28F256 is targeted for alterable code-, data-storage applications where traditional EEPROM
functionality (byte erasure) is either not required or is not cost-effective. The M28F256 can also
be applied where EPROM ultraviolet erasure is impractical or too time consuming.

Figure: Figure 1. M28F256 Block Diagram (271086-1). VPP goes to the ERASE VOLTAGE SWITCH (to the
array source), the PGM VOLTAGE SWITCH and the STATE CONTROL / COMMAND REGISTER. /WE goes to the
STATE CONTROL / COMMAND REGISTER. /CE and /OE go to the CHIP ENABLE OUTPUT ENABLE LOGIC; /CE also
goes to the command register. A0-A14 go to the ADDRESS LATCH (STB), then the Y-DECODER and the
X-DECODER. DQ0-DQ7 go through the INPUT/OUTPUT BUFFERS and the DATA LATCH (STB) to the Y-GATING
and the 262,144 BIT CELL MATRIX. VCC and VSS are power inputs.

December 1989. Order Number: 271086-003.

## PDF page 2

Printed page 6-2.

Figure: Figure 2. MD28F256 Pin Configuration (271086-2).

| Pin | Signal | Signal | Pin |
|---|---|---|---|
| 1 | VPP | VCC | 32 |
| 2 | NC | /WE | 31 |
| 3 | NC | NC | 30 |
| 4 | A12 | A14 | 29 |
| 5 | A7 | A13 | 28 |
| 6 | A6 | A8 | 27 |
| 7 | A5 | A9 | 26 |
| 8 | A4 | A11 | 25 |
| 9 | A3 | /OE | 24 |
| 10 | A2 | A10 | 23 |
| 11 | A1 | /CE | 22 |
| 12 | A0 | DQ7 | 21 |
| 13 | DQ0 | DQ6 | 20 |
| 14 | DQ1 | DQ5 | 19 |
| 15 | DQ2 | DQ4 | 18 |
| 16 | VSS | DQ3 | 17 |

Table 1. Pin Description

| Symbol | Type | Name and Function |
|---|---|---|
| A0-A14 | INPUT | ADDRESS INPUTS for memory addresses. Addresses are internally latched during a write cycle. |
| DQ0-DQ7 | INPUT/OUTPUT | DATA INPUT/OUTPUT: Inputs data during memory write cycles; outputs data during memory read cycles. The data pins are active high and float to tri-state OFF when the chip is deselected or the outputs are disabled. Data is internally latched during a write cycle. |
| /CE | INPUT | CHIP ENABLE: Activates the device's control logic, input buffers, decoders and sense amplifiers. /CE is active low; /CE high deselects the memory device and reduces power consumption to standby levels. |
| /OE | INPUT | OUTPUT ENABLE: Gates the devices output through the data buffers during a read cycle. /OE is active low. |
| /WE | INPUT | WRITE ENABLE: Controls writes to the control register and the array. Write enable is active low. Addresses are latched on the falling edge and data is latched on the rising edge of the /WE pulse. Note: With VPP = VPPL, memory contents cannot be altered. |
| VPP | | ERASE/PROGRAM POWER SUPPLY for writing the command register, erasing the entire array, or programming bytes in the array. |
| VCC | | DEVICE POWER SUPPLY (5V ±5%) |
| VSS | | GROUND |
| NC | | NO INTERNAL CONNECTION to device. Pin may be driven or left floating. |

## PDF page 5

Printed page 6-5.

Table 2. M28F256 Bus Operations

| Mode | Operation | VPP (1) | A0 | A9 | /CE | /OE | /WE | DQ0-DQ7 |
|---|---|---|---|---|---|---|---|---|
| READ-ONLY | Read | VPPL | A0 | A9 | VIL | VIL | VIH | Data Out |
| READ-ONLY | Output Disable | VPPL | X (7) | X (7) | VIL | VIH | VIH | Tri-State |
| READ-ONLY | Standby | VPPL | X (7) | X (7) | VIH | X (7) | X (7) | Tri-State |
| READ-ONLY | inteligent ID Manufacturer (2) | VPPL | VIL | VID (3) | VIL | VIL | VIH | Data = 89H |
| READ-ONLY | inteligent ID Device (2) | VPPL | VIH | VID (3) | VIL | VIL | VIH | Data = B2H |
| READ/WRITE | Read | VPPH | A0 | A9 | VIL | VIL | VIH | Data Out (4) |
| READ/WRITE | Output Disable | VPPH | X (7) | X (7) | VIL | VIH | VIH | Tri-State |
| READ/WRITE | Standby (5) | VPPH | X (7) | X (7) | VIH | X (7) | X (7) | Tri-State |
| READ/WRITE | Write | VPPH | A0 | A9 | VIL | VIH | VIL | Data In (6) |

NOTES:

1. VPPL may be ground, a no-connect with a resistor tied to ground, or ≤ VCC + 2.0V. VPPH is the
   programming voltage specified for the device. Refer to D.C. Characteristics. When VPP = VPPL
   memory contents can be read but not written or erased.
2. Manufacturer and device codes may also be accessed via a command register write sequence. Refer
   to Table 3. Device code B2H requires VPPH = 12.75V ±0.25V.
3. 11.5V ≤ VID ≤ 13.0V.
4. Read operations with VPP = VPPH may access array data or the inteligent ID.
5. With VPP at high voltage, the standby current equals ICC + IPP (standby).
6. Refer to Table 3 for valid Data-In during a write operation.
7. X can be VIL or VIH.

[Left column:] the contents of the register default to the read command, making the M28F256 a
read-only memory. Memory contents cannot be altered.

Or, the system designer may choose to "hardwire" VPP, making the high voltage supply constantly
available. In this instance, all operations are performed in conjunction with the command
register. The M28F256 is designed to accommodate either design practice, and to encourage
optimization of the processor-memory interface.

BUS OPERATIONS

Read

The M28F256 has two control functions, both of which must be logically active, to obtain data at
the outputs. Chip-Enable (/CE) is the power control and should be used for device selection.
Output-Enable (/OE) is the output control and should be used to gate data from the output pins,
independent of device selection. Figure 7 illustrates read timing waveforms.

The read-only operation accesses array data when VPP is low (VPPL). When VPP is high (VPPH), the
read operation can be used to access array data, to output the inteligent Identifier codes, and to
access data for program/erase verification.

[Right column:] Output Disable

With Output-Enable at a logic-high level (VIH), output from the device is disabled. Output pins
are placed in a high-impedance state.

Standby

With Chip-Enable at a logic-high level, the standby operation disables most of the M28F256's
circuitry and substantially reduces device power consumption. The outputs are placed in a
high-impedance state, independent of the Output-Enable signal. If the M28F256 is deselected during
erasure, programming, or program/erase verification, the device draws active current until the
operation is terminated.

inteligent Identifier

The inteligent Identifier operation outputs the manufacturer code (89H) and device code (B2H).
Programming equipment automatically matches the device with its proper erase and programming
algorithms.

## PDF page 6

Printed page 6-6.

[Left column:] With Chip-Enable and Output-Enable at a logic low level, raising A9 to high voltage
activates the operation. Data read from locations 0000H and 0001H represent the manufacturer's
code and the device code, respectively.

The manufacturer- and device-codes can also be read via the command register, for instances where
the M28F256 is erased and reprogrammed in the target system. Following a write of 80H to the
command register, a read from address location 0000H outputs the manufacturer code (89H). A read
from address 0001H outputs the device code (B2H).

Write

Device erasure and programming are accomplished via the command register, when high voltage is
applied to the VPP pin. The contents of the register serve as input to the internal state-machine.
The state-machine outputs dictate the function of the device.

The command register itself does not occupy an addressable memory location. The register is a
latch used to store the command, along with address and data information needed to execute the
command.

[Right column:] The command register is written by bringing Write-Enable to a logic-low level
(VIL), while Chip-Enable is low. Addresses are latched on the falling edge of Write-Enable, while
data is latched on the rising edge of the Write-Enable pulse. Standard microprocessor write timings
are used.

The three high-order register bits (R7, R6, R5) encode the control functions. All other register
bits, R4 to R0, must be zero. The only exception is the reset command, when FFH is written to the
register. Register bits R7-R0 correspond to data inputs D7-D0.

Refer to A.C. Write Characteristics and the Erase/Programming Waveforms for specific timing
parameters.

COMMAND DEFINITIONS

When low voltage is applied to the VPP pin, the contents of the command register default to 00H,
enabling read-only operations.

Placing high voltage on the VPP pin enables read/write operations. Device operations are selected
by writing specific data patterns into the command register. Table 3 defines these M28F256
register commands.

Table 3. Command Definitions

| Command | Bus Cycles Req'd | First Bus Cycle: Operation (1) | Address (2) | Data (3) | Second Bus Cycle: Operation (1) | Address (2) | Data (3) |
|---|---|---|---|---|---|---|---|
| Read Memory | 1 | Write | X | 00H | | | |
| Read inteligent ID (4) | 1 | Write | X | 80H | Read | IA | ID |
| Set-up Erase/Erase (5) | 2 | Write | X | 20H | Write | X | 20H |
| Erase Verify (5) | 2 | Write | EA | A0H | Read | X | EVD |
| Set-up Program/Program (6) | 2 | Write | X | 40H | Write | PA | PD |
| Program Verify (6) | 2 | Write | X | C0H | Read | X | PVD |
| Reset (7) | 2 | Write | X | FFH | Write | X | FFH |

The "Read inteligent ID" row prints 1 in the "Bus Cycles Req'd" column and also gives a second bus
cycle. Both are transcribed as printed. Table 3 has no 90H command.

NOTES:

1. Bus operations are defined in Table 2.
2. IA = Identifier address: 00H for manufacturer code, 01H for device code.
   EA = Address of memory location to be read during erase verify.
   PA = Address of memory location to be programmed.
   Addresses are latched on the falling edge of the Write-Enable pulse.
3. ID = Data read from location IA during device identification (Mfr = 89H, Device = B2H).
   EVD = Data read from location EA during erase verify.
   PD = Data to be programmed at location PA. Data is latched on the rising edge of Write-Enable.
   PVD = Data read from location PA during program verify. PA is latched on the Program command.
4. Following the Read inteligent ID command, two read operations access manufacturer and device
   codes.
5. Figure 6 illustrates the Quick-Erase Algorithm.
6. Figure 5 illustrates the Quick-Pulse Programming Algorithm.
7. The second bus cycle must be followed by the desired command register write.

## PDF page 9

Printed page 6-9.

Figure: Figure 5. M28F256 Quick-Pulse Programming Algorithm (271086-5).

Flowchart:

1. Start Programming.
2. Apply VPPH [1].
3. PLSCNT = 0.
4. WRITE Set-up Program Cmd.
5. Write Program Cmd (A/D).
6. Time Out 100 µs.
7. Write Program Verify Cmd.
8. Time Out 6 µs.
9. Read Data from Device.
10. Verify Data? N: Inc PLSCNT = 25? N: go to step 4. Y: Apply VPPL [1], then Program Error.
    Y: Last Address? N: Increment Address, go to step 3. Y: Write Read Cmd, Apply VPPL [1], then
    Programming Completed.

| Bus Operation | Command | Comments |
|---|---|---|
| Standby | | Wait for VPP Ramp to VPPH (1) |
| | | Initialize Pulse-Count |
| Write | Set-up Program | Data = 40H |
| Write | Program | Valid Address/Data |
| Standby | | Duration of Program Operation (tWHWH1) |
| Write | Program (2) Verify | Data = C0H; Stops Program Operation |
| Standby | | tWHGL |
| Read | | Read Byte to Verify Programming |
| Standby | | Compare Data Output to Data Expected |
| Write | Read | Data = 00H, Resets the Register for Read Operations |
| Standby | | Wait for VPP Ramp to VPPL (1) |

NOTES:

1. See D.C. Characteristics for value of VPPH. The VPP power supply can be hard-wired to the device
   or switchable. When VPP is switched, VPPL may be ground, no-connect with a resistor tied to
   ground, or less than VCC + 2.0V. Refer to Principles of Operation.
2. Program Verify is only performed after byte programming. A final read/compare may be performed
   (optional) after the register is written with the Read command.

## PDF page 10

Printed page 6-10.

Figure: Figure 6. M28F256 Quick-Erase Algorithm (271086-6).

Flowchart:

1. Start Erasure.
2. Apply VPPH [1].
3. Program All Bytes to 00H.
4. TEW = 10 ms, CUMTEW = 0, PLSCNT = 0.
5. Write Erase Set-up Cmd.
6. Write Erase Cmd.
7. Time Out TEW.
8. Write Erase Verify Cmd.
9. Time Out 6 µs.
10. Read Data from Device.
11. Data = FFH? N: Calculate Next Pulse TEW, then Inc PLSCNT 80. N: go to step 5. Y: Apply
    VPPL [1], then Erase Error. Y: Last Address? N: Increment Address, go to step 8. Y: Write Read
    Cmd, Apply VPPL [1], then Erasure Completed.

The pulse-count box prints "Inc PLSCNT 80" with no "=" and no "?". It has the N and Y exits of a
decision box.

| Bus Operation | Command | Comments |
|---|---|---|
| Standby | | Wait for VPP Ramp to VPPH (1) |
| | | Use Quick-Pulse Programming Algorithm (Figure 5) |
| | | Initialize: Erase Time, Cum. Erase Time, Pulse-Count |
| Write | Set-up Erase | Data = 20H |
| Write | Erase | Data = 20H |
| Standby | | Duration of Erase Operation (tWHWH2) |
| Write | Erase (2) Verify | Addr = Byte to Verify; Data = A0H; Stops Erase Operation |
| Standby | | tWHGL |
| Read | | Read Byte to Verify Erasure |
| Standby | | Compare Output to FFH; CUMTEW = CUMTEW + TEW; TEW = Truncated Integer Divide INT(CUMTEW/8) |
| Write | Read | Data = 00H, Resets the Register for Read Operations |
| Standby | | Wait for VPP Ramp to VPPL (1) |

NOTES:

1. See D.C. Characteristics for value of VPPH. The VPP power supply can be hard-wired to the device
   or switchable. When VPP is switched, VPPL may be ground, no-connect with a resistor tied to
   ground, or less than VCC + 2.0V. Refer to Principles of Operation.
2. Erase Verify is performed only after chip-erasure. A final read/compare may be performed
   (optional) after the register is written with the read command.

## PDF page 13

Printed page 6-13.

D.C. CHARACTERISTICS — TTL/NMOS COMPATIBLE (Continued)

| Symbol | Parameter | Min | Max | Unit | Comments |
|---|---|---|---|---|---|
| IPP1 | VPP Read Current | | 200 | µA | VPP = VPPH |
| IPP2 | VPP Programming Current | | 30 | mA | VPP = VPPH, Programming in Progress |
| IPP3 | VPP Erase Current | | 30 | mA | VPP = VPPH, Erasure in Progress |
| VIL | Input Low Voltage | -0.5 | 0.8 | V | |
| VIH | Input High Voltage | 2.0 | VCC + 0.5 | V | |
| VOL | Output Low Voltage | | 0.45 | V | IOL = 2.1 mA, VCC = VCC Min |
| VOH1 | Output High Voltage | 2.4 | | V | IOH = -2.5 mA, VCC = VCC Min |
| VID | A9 inteligent Identifer Voltage | 11.50 | 13.00 | V | A9 = VID |
| IID | A9 inteligent Identifier Current | | 500 | µA | A9 = VID |
| VPPL | VPP during Read-Only Operations | 0.00 | VCC + 2.0V | V | NOTE: Erase/Program are Inhibited when VPP = VPPL |
| VPPH | VPP during Read/Write Operations | 12.50 | 13.00 | V | |

D.C. CHARACTERISTICS — CMOS COMPATIBLE (Over Specified Operating Conditions)

| Symbol | Parameter | Min | Max | Unit | Comments |
|---|---|---|---|---|---|
| ILI | Input Leakage Current | | ±1.0 | µA | VCC = VCC Max, VIN = VCC or VSS |
| ILO | Output Leakage Current | | ±1.0 | µA | VCC = VCC Max, VOUT = VCC or VSS |
| ICCS | VCC Standby Current | | 100 | µA | VCC = VCC Max, /CE = VIH |
| ICC1 | VCC Active Read Current | | 30 | mA | VCC = VCC Max, /CE = VIL, f = 6 MHz, IOUT = 0 mA |
| ICC2 | VCC Programming Current | | 30 | mA | /CE = VIL, Programming in Progress |
| ICC3 | VCC Erase Current | | 30 | mA | /CE = VIL, Erasure in Progress |
| IPPS | VPP Leakage Current | | 1.0 | µA | VPP = VPPL |

## PDF page 14

Printed page 6-14.

D.C. CHARACTERISTICS — CMOS COMPATIBLE (Continued)

| Symbol | Parameter | Min | Max | Unit | Comments |
|---|---|---|---|---|---|
| IPP1 | VPP Read Current | | 200 | µA | VPP = VPPH |
| IPP2 | VPP Programming Current | | 30 | mA | VPP = VPPH, Programming in Progress |
| IPP3 | VPP Erase Current | | 30 | mA | VPP = VPPH, Erasure in Progress |
| VIL | Input Low Voltage | -0.5 | 0.8 | V | |
| VIH | Input High Voltage | 0.7 VCC | VCC + 0.5 | V | |
| VOL | Output Low Voltage | | 0.45 | V | IOL = 2.1 mA, VCC = VCC Min |
| VOH1 | Output High Voltage | 0.85 VCC | | V | IOH = -2.5 mA, VCC = VCC Min |
| VOH2 | Output High Voltage | VCC - 0.4 | | V | IOH = -100 µA, VCC = VCC Min |
| VID | A9 inteligent Identifer Voltage | 11.50 | 13.00 | V | A9 = VID |
| IID | A9 inteligent Identifier Current | | 500 | µA | A9 = VID |
| VPPL | VPP during Read-Only Operations | 0.00 | VCC + 2.0V | V | NOTE: Erase/Programs are Inhibited when VPP = VPPL |
| VPPH | VPP during Read/Write Operations | 12.50 | 13.00 | V | |

CAPACITANCE TC = 25°C, f = 1.0 MHz

| Symbol | Parameter | Min | Max | Unit | Conditions |
|---|---|---|---|---|---|
| CIN | Address/Control Capacitance | | 6 | pF | VIN = 0V |
| COUT | Output Capacitance | | 12 | pF | VOUT = 0V |

A.C. TEST CONDITIONS

- Input Rise and Fall Times (10% to 90%): 10 ns
- Input Pulse Levels: VOL and VOH1
- Input Timing Reference Level: VIL and VIH
- Output Timing Reference Level: VIL and VIH

## PDF page 17

Printed page 6-17.

A.C. CHARACTERISTICS — Write/Erase/Program Operations (1)

| Symbol | Characteristic | M28F256-20 Min | M28F256-20 Max | M28F256-25 Min | M28F256-25 Max | Unit |
|---|---|---|---|---|---|---|
| tAVAV/tWC | Write Cycle Time | 200 | | 250 | | ns |
| tAVWL/tAS | Address Set-Up Time | 0 | | 0 | | ns |
| tWLAX/tAH | Address Hold Time | 75 | | 90 | | ns |
| tDVWH/tDS | Data Set-up Time | 50 | | 50 | | ns |
| tWHDX/tDH | Data Hold Time | 10 | | 10 | | ns |
| tWHGL | Write Recovery Time before Read | 6 | | 6 | | µs |
| tGHWL | Read Recovery Time before Write | 0 | | 0 | | µs |
| tELWL/tCS | Chip Enable Set-Up Time | 0 | | 0 | | ns |
| tWHEH/tCH | Chip Enable Hold Time | 0 | | 0 | | ns |
| tWLWH/tWP | Write Pulse Width | 60 | | 75 | | ns |
| tWHWL/tWPH | Write Pulse Width High | 60 | | 75 | | ns |
| tWHWH1 | Duration of Programming Operation | 95 | 150 | 95 | 150 | µs |
| tWHWH2 | Duration of Erase Operation | (2) | (2) + 5% | (2) | (2) + 5% | |
| tEHVP | Chip Enable Set-Up Time to VPP Ramp | 100 | | 100 | | ns |
| tVPEL | VPP Set-Up Time to Chip Enable Low | 100 | | 100 | | ns |

NOTES:

1. Read timing characteristics during read/write operations are the same as during read-only
   operations. Refer to A.C. Characteristics for Read-Only Operations.
2. The duration of each erase operation is variable and is calculated in the Quick-Erase
   Algorithm. The duration of the current erase operation is equal to the truncated value of
   cumulative erase time divided by eight (integer divide).
   TEW = Truncated Integer Divider (CUMTEW/8)
   The duration of the erase operation actually applied can exceed the calculated value by a
   maximum tolerance of 5%. Refer to Figure 6 for additional details.
