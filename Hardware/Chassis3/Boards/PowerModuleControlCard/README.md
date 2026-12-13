# Power Module Control Card — Design Intent

This document describes the intended power-module control card and its place in the distributed fiber-controlled inverter architecture. It is a design plan, not a released schematic, production review, or functional-safety certification.

## 1. Purpose

The card is a reusable power-module controller for half-bridge, three-phase, six-phase, and related converter modules. It supports local standalone control and protection, with a fiber link to a later centralized controller.

The module uses two identical microcontroller configurations. Firmware roles, rather than different pin assignments, distinguish the control and safety MCUs.

## 2. Complete system architecture

### 2.1 Node roles

The architecture has two distinct controller levels.

**Central control module, planned separately:**

- Four H743-class MCUs with no external MCU flash or SDRAM
- One central FPGA connected to each MCU by an independent QSPI register/FIFO link
- Twelve point-to-point duplex UART fiber links to power modules
- Four independent fault/sync domains, each with a FltSyn In and FltSyn Out duplex link

**Power-module control card, described by this project:**

- Two identical `STM32H743IGT6` MCUs with independent QSPI links to the local ECP5 FPGA
- One duplex UART fiber link to the central FPGA
- FltSyn In and FltSyn Out duplex links for participation in one fault domain
- Local sensing, modulation, gate control, and independent shutdown capability

The **central FPGA** is the real-time fiber and fault-domain engine. The **local FPGA** is the real-time module interface, acquisition, PWM, and local protection engine. The MCUs compute and supervise, but are not required for the fastest hardware shutdown paths.

### 2.2 End-to-end data paths

Sensor data follows this path:

```text
Power-stage sensors
  → local FPGA acquisition/filtering
  → local UART transmitter
  → fiber
  → central FPGA UART receiver/FIFO
  → central H743 over QSPI
```

Commands follow the reverse path:

```text
Central H743 control algorithm
  → central FPGA command FIFO
  → fiber
  → local FPGA UART receiver
  → local modulation/PWM logic
  → gate drivers
```

Each central H743 can initially manage three UART links, keeping the raw per-MCU QSPI traffic bounded and allowing later redistribution. The central FPGA owns UART framing, timestamps, FIFOs, and deterministic fault response. The local FPGA owns local UART framing, timestamping, deterministic PWM, and local fault response.

### 2.3 Fault domains and fiber topology

There are at most 12 power-module UART links in the baseline central controller. These links are assigned to four fault domains by configuration; three modules per domain is only an average, not a fixed allocation.

Each domain is a bidirectional signal ring with independent UART spokes:

```text
Central FltSyn OUT.TX ──sync──> Module 1 FltSyn In.RX
Central FltSyn OUT.RX <─fault── Module 1 FltSyn In.TX

Module 1 FltSyn Out.TX ──sync──> Module 2 FltSyn In.RX
Module 1 FltSyn Out.RX <─fault── Module 2 FltSyn In.TX

Last module FltSyn Out.TX ──sync return──> Central FltSyn In.RX
Last module FltSyn Out.RX <─healthy-high fault── Central FltSyn In.TX
```

The central controller sources the healthy-high fault signal on `FltSyn In.TX` and monitors its return on `FltSyn Out.RX`. Each module actively forwards both signals. A module that is faulty, reset, or unpowered must fail open rather than forward a healthy-high fault.

Sync propagates in one direction and fault in the other. Sync forwarding is retimed by the local FPGA, so per-hop latency and jitter must be measured. Fault forwarding must include a hardware default-open path and cannot depend only on application software.

The default fault policy is to shut down the affected domain. Whether selected faults also require a global shutdown remains an explicit system-safety decision.

### 2.4 Aggregate bandwidth

Each module has a raw budget of 200 bytes per direction per 20 kHz cycle. Across all 12 modules, this is:

```text
12 × 200 bytes / 50 µs = 48 MB/s per direction, aggregate
```

With three modules per central H743, the raw traffic per central MCU is:

```text
3 × 200 bytes / 50 µs = 12 MB/s per direction
```

These totals exclude UART and QSPI overhead. Frame sizes, FIFO depths, DMA behavior, and worst-case central processing time must be validated against these rates.

## 3. Core hardware

| Function | Selected part | Intent |
|---|---|---|
| Control MCU | `STM32H743IGT6`, LQFP-176 | Modulation, communications, encoder processing, application control |
| Safety MCU | `STM32H743IGT6`, LQFP-176 | Independent monitoring and shutdown |
| FPGA | `LFE5U-25F-6TG144`, TQFP-144 | PWM, fault handling, sigma-delta capture, fiber interfaces, configuration and interlocks |
| FRAM | `CY15B102Q-SXET`, one per MCU | Local nonvolatile logs, configuration, and safety state |
| Fiber transceivers | 3× `FE50MLNR` | One UART duplex link plus FltSyn In and FltSyn Out duplex links |
| Mezzanine | 2× 80-position ERM8/ERF8 pairs | Expansion and inter-board connections, 18 mm stack |
| Main logic regulators | 3× `LMZ14203TZ-ADJ_NOPB` | 12 V input to 3.3 V, 2.5 V, and 1.1 V rails |

There is no external MCU boot flash or SDRAM. Both STM32s use their internal flash and RAM. Each has a separate SPI FRAM.

## 4. MCU and FPGA interconnect

### Independent QSPI links

Each MCU has an independent QSPI connection to the FPGA. These are not shared multi-master buses. The FPGA exposes register and FIFO interfaces for packet traffic, status, timestamps, and control.

Each MCU also has FPGA IRQ/status access.

### Shared FPGA configuration access

Both MCUs can configure the FPGA through its configuration SPI interface. Only one MCU may drive the bus at a time:

- Both MCU SCK outputs connect to FPGA SCK.
- Both MCU MOSI outputs connect to FPGA SI.
- FPGA SO connects to both MCU MISO inputs.
- The inactive MCU places SCK, MOSI, and chip-select in high-Z input mode.
- Series resistance or a mux may be added to limit damage from an accidental dual-master condition.

`PROGRAMN` is shared and driven with open-drain/high-Z outputs, allowing either MCU to hold or pulse it. `INITN` and `DONE` are visible to both MCUs. JTAG remains available for recovery. `PROGRAMN` is not the sole shutdown mechanism.

The final configuration-flash strategy remains open: direct slave-SPI configuration is the baseline, while a configuration flash can be added for a golden or autonomous-boot image.

## 5. Gate-drive and protection architecture

### Outputs and faults

- 24 PWM outputs for 12 complementary gate channels
- 12 gate-driver fault inputs
- Smaller converter types leave unused channels unpopulated or unused in firmware
- No full set of 24 gate-readback channels in the first revision; one or two experimental readback channels may be provided as an option

### Independent shutdown paths

The control MCU, safety MCU, and FPGA each receive fault and sync information and can independently request shutdown.

Three active-high gate-enable lines go to an AND function on the gate-driver board:

```text
RESET_N = CONTROL_MCU_EN & SAFETY_MCU_EN & FPGA_GATE_EN
```

Any low, unpowered, reset, disconnected, or unconfigured controller must prevent operation. Enable inputs and `RESET_N` have fail-safe pull-downs. The AND behavior is used only where the driver reset is active-low; equivalent logic is required for other reset polarities.

Two independent gate-supply enable/feedback pairs provide a second shutdown mechanism. The control MCU owns `C_GATE_SUP1_EN`; the safety MCU owns `S_GATE_SUP2_EN`, and both monitor the feedback signals. Gate-supply removal must not be the only fast protection path. Driver UVLO and gate pull-downs are still required.

The architecture is intended to support a formal safety case, but SIL/ASIL compliance requires independent actuation, timing evidence, FMEA/FMEDA, dependent-failure analysis, and fault-injection testing.

## 6. Distributed fiber architecture

### Power module

Each power module has three duplex LC transceivers:

1. **UART:** dedicated point-to-point controller/module data link.
2. **FltSyn In:** receives sync from the upstream node and sends fault upstream.
3. **FltSyn Out:** sends sync downstream and receives fault from downstream.

### Central controller, planned separately

The later central controller has four H743-class MCUs connected to the central FPGA by QSPI. It supports:

- 12 point-to-point duplex UART fiber links
- Four independent fault/sync domains
- Four FltSyn In and four FltSyn Out duplex links, for 20 transceivers total

Each fault domain may contain a different collection of power modules. Modules are protocol-compatible regardless of their power-stage topology.

## 7. UART traffic and timing

The target is **40 Mbaud** over `FE50MLNR`, which is rated for DC–50 MBd.

At 40 Mbaud with 8N1 framing, each module has a raw budget of:

```text
40,000,000 / 10 = 4,000,000 bytes/second per direction
4,000,000 × 50 µs = 200 bytes per direction per 20 kHz cycle
```

The intended traffic is:

- Sensor and status frames from each module at greater than 20 kHz
- Gate-duty and modulation commands to each module at 20 kHz or higher
- Sequence numbers, timestamps, CRCs, and explicit error/status fields

Every link needs stale-frame detection and a defined safe action for missing, late, corrupt, or out-of-order packets. A previous duty cycle must not remain active indefinitely after communication is lost.

The 40 Mbaud link is within the transceiver rating, but timing margin is limited. Pulse-width distortion, receiver jitter, cable length, and the complete optical timing budget require validation.

## 8. Sync and fault rings

Sync and fault travel in opposite directions over the two optical paths of the FltSyn In/Out transceivers.

For each domain:

- The controller sends sync to the first module.
- Each module forwards sync to the next module.
- The last module returns sync to the controller.
- A healthy-high fault signal travels in the opposite direction.
- Any module can interrupt the healthy-high fault signal to shut down the entire domain.

A broken fiber, unpowered module, local fault, or broken ring must produce a defined fault state. Fault/sync inputs are monitored independently by the central FPGA, both module STM32s, and the module FPGA.

A returned sync pulse measures total loop delay. Estimating per-module clock offset and drift additionally requires module timestamps exchanged over UART; the returned pulse alone does not identify individual node drift.

Fault-chain self-tests are required, including deliberately interrupting the healthy-high signal and verifying detection. A permanently stuck healthy-high fault line cannot be detected by static monitoring alone.

## 9. Sensing and local I/O

- At least 12 sigma-delta inputs with a shared buffered modulator clock
- Sin/cos encoder signals use two sigma-delta channels
- Separate encoder index input if provided by the selected encoder
- Two fan PWM outputs and two fan tach input-capture channels
- Eight DIN and eight separate DOUT signals per MCU
- Two full-speed USB device ports, one per MCU
- Two FDCAN controllers per MCU, broken out as logic-level TX/RX
- CAN transceivers and isolation are located off-board
- SPI1 for shared FPGA configuration, also broken out on J2; SPI3 for expansion; SPI2 for FRAM
- USART1 for expansion
- I2C1 for expansion
- Eight additional expansion GPIOs, `EXP_GPIO0` through `EXP_GPIO7`
- `CFG_CSN` and `EXP_SPI3_CS`
- `CONTROL_MCU_EN`, `GATE_SUP1_EN`, `GATE_SUP1_FB`, `GATE_SUP2_EN`, `GATE_SUP2_FB`
- `FLTSYN_SYNC_MON` and `FLTSYN_FAULT_N_MON`
- SWDIO, SWCLK, and SWO debug breakout

The two CAN transmit outputs are never tied together. Each MCU has independent CAN TX/RX logic signals and can have its own transceiver on a shared bus.

Unused FPGA user I/O and spare MCU GPIO are broken out where practical. Configuration, power, and dedicated programming/debug pins remain dedicated.

## 10. Clocking

A 25 MHz oscillator and clock fanout buffer supply both MCUs and the FPGA rather than cascading clocks through MCUs.

The FPGA generates the sigma-delta modulator clock where required, followed by suitable fanout buffering. Twelve modulators must not be driven directly from a single unbuffered FPGA output.

Both MCUs use external-clock HSE bypass mode and retain internal-oscillator fallback. The current shared IOC targets:

- 480 MHz CPU
- 240 MHz HCLK

## 11. Power and protection components

The nominal input is 12 V. Three `LMZ14203` buck modules generate:

- 3.3 V for MCUs, FRAM, fiber transceivers, and logic I/O
- 2.5 V for FPGA auxiliary supply
- 1.1 V for FPGA core supply

The 12 V gate-driver supply path and its feedback are handled separately from these logic rails. A final current budget and thermal review are still required.

External-signal protection uses leaded components:

- `PESD5V0L5UY,115` for general external GPIO
- `USBLC6-2SC6` for full-speed USB ports

Protection devices belong close to their connectors with short transient-return paths. High-speed signals need a capacitance review before final placement.

## 12. Mezzanine and mechanics

Each card uses two 80-position connectors:

- Baseboard: `ERM8-040-09.0-L-DV-K-TR`
- Control card: `ERF8-040-09.0-L-DV-K-TR`

The `09.0 + 09.0` lead styles produce an **18 mm mated stack height**, allowing bottom-side components within connector keepout limits.

Four corner **M2.5 × 18 mm** standoffs carry the mechanical load. The connectors are not the sole mechanical support. Metal standoffs require an explicit signal-ground/chassis decision.

One connector group is intended for current/high-speed signals and the other for future expansion and lower-speed I/O. A separate general-purpose debug header carries the signals that do not fit on the two mezzanine connectors: both USART1 interfaces, both I2C1 interfaces, `FPGA_SPARE0-7`, `ENC_IDX`, and `GATE_RBK1/2`.

## 13. Firmware structure

One shared `PowerModuleMCU.ioc` is the hardware configuration source for both MCUs. Firmware projects can copy it into independently named control and safety builds while keeping the pinmux identical. Both PF13 and PF15 are configured as outputs by the shared IOC, but only the role-owned gate-supply enable is connected: U1 uses PF13 for `C_GATE_SUP1_EN`, while U2 uses PF15 for `S_GATE_SUP2_EN`. The unused role pin is explicitly no-connect on each schematic and must not be treated as a second physical enable by firmware.

Current IOC coverage includes:

- QSPI
- FDCAN1 and FDCAN2
- USB full-speed device mode
- SPI1, SPI2, and SPI3
- I2C1 and USART1
- Two fan PWM outputs and two tach inputs
- Eight DIN and eight DOUT
- Eight expansion GPIOs and SPI3 chip-select
- FRAM chip-select, write-protect, and hold
- FPGA program/status/control GPIOs
- SWD and SWO

The FPGA is responsible for deterministic PWM, fault handling, sigma-delta capture, UART/FIFO traffic, and interlocks. Software protocol definitions and the FPGA register map are separate work items.

## 14. Decisions still required

Before schematic completion or production review, select and verify:

- Sigma-delta modulator and analog front end
- CAN transceivers and isolation
- USB connectors and detailed protection
- Fan driver and tach input circuitry
- Gate-supply switches and feedback scaling
- Final regulator current and thermal budgets
- Configuration-flash/golden-image strategy
- Final FPGA and connector pin maps
- Board outline, connector positions, and bottom-side component keepouts
- Fault-detection latency and fault-injection test procedures
- Configuration-SPI reset owner, arbitration, handoff procedure, and mandatory contention protection
- Central-controller FPGA configuration and recovery strategy
- Fault-domain allocation and which faults also require a global shutdown
- Sync retiming budget and the two-way timestamp/delay model for per-node drift estimation
- Frame schemas, payload limits, stale-frame timeout, and the required safe action
- Gate-enable heartbeat/watchdog behavior and gate-supply GPIO mapping
- 12 V input protection, rail sequencing, and DIN/DOUT voltage and isolation requirements
- Metal-standoff grounding and connector-current derating

## 15. Current project files

The schematic is a 28-page US Letter landscape hierarchy. Cross-sheet signals use hierarchical labels and sheet pins; conventional power symbols remain global. No signal `global_label` objects remain.

- `PowerModuleControlCard.kicad_sch`: root and seven subsystem parents
- `ControlMCU.kicad_sch` plus `ControlMCU-Core`, `ControlMCU-Support`, and `ControlMCU-FRAM`
- `SafetyMCU.kicad_sch` plus `SafetyMCU-Core`, `SafetyMCU-Support`, and `SafetyMCU-FRAM`
- `FPGA.kicad_sch` plus six functional FPGA child sheets
- `Clock.kicad_sch`
- `Power.kicad_sch` plus `Power_3V3`, `Power_2V5`, and `Power_1V1`
- `Expansion.kicad_sch` plus `Expansion_J1`, `Expansion_J2`, and `Expansion_ESD_USB`
- `Debug.kicad_sch` plus `Debug_SWD_JTAG` and `Debug_Aux_IO`
- `PowerModuleControlCard.kicad_pro`, `PowerModuleControlCard.kicad_pcb`, `sym-lib-table`, and `fp-lib-table`
- `../../Firmware/PowerModuleControlCard/PowerModuleMCU/PowerModuleMCU.ioc`

## 16. Audit status and unresolved configuration issues

The 2026-12-03 review verified the hierarchy with KiCad 10.0.8 netlist export, ERC, and a 28-page PDF render. All 153 physical components load, and ERC reports no errors. The pin-level netlist was compared against the pre-conversion design; intentional repairs include grounding J1/J2 weld tabs, marking unused MCU pins no-connect, and explicitly connecting the regulator EN-divider and input-rail flag pins. Off-grid geometry and cached symbol/footprint library warnings remain for a separate cleanup.

The shared IOC was audited but not changed. Resolve these firmware configuration issues before relying on generated code:

- USB FS is shown with a 480 MHz kernel clock, not the required 48 MHz source.
- SPI1/2/3 are each shown at 240 Mbit/s; this is invalid for the FRAM and inappropriate for FPGA configuration and expansion without deliberate timing limits.
- FDCAN1/2 nominal timing is shown as 10 Mbit/s with only three time quanta per bit and must be re-derived.
- TIM3 channel 2 / `FAN_TACH1` lacks the intended input-capture mode.
- `EXP_GPIO0-7` are configured as outputs in the IOC but carried as bidirectional hardware ports; freeze the intended direction policy.
- The shared IOC configures both gate-supply enable outputs on both MCU roles, while each card role connects only one.

The schematic audit also confirmed these open hardware items, consistent with the decision list above:

- R300-R305 and R314-R317 are DNP, so the default population leaves MCU FPGA-configuration and `PROGRAMN` paths open; CFG0-2 straps are also DNP and need a selected population.
- `SD_MCLK` still lacks the required modulator-clock fanout buffer.
- A hardware default-open FltSyn forwarding path is not yet implemented.
- `UART_TXD/RXD` are shared between U11 and J1 under a population-only mutual-exclusion rule; enforce this in the BOM/variant and review signal integrity and contention.
- Configuration-SPI arbitration, gate-enable heartbeat behavior, rail sequencing, gate-supply current, and final decoupling remain release blockers rather than silently resolved design decisions.
