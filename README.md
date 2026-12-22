# OpenVVVF Hardware

> Hardware designs live here. Documentation, safety analyses, assembly guides, and test evidence are published at [docs.openvvvf.org](https://docs.openvvvf.org/). Firmware, RTE Studio, node codegen, and telemetry tools live in [OpenVVVF/RTE](https://github.com/OpenVVVF/RTE).

An open-source, high-power voltage-source inverter (VSI) for 3-phase AC drives. The design centres on a dual-MCU control board with an independent safety coprocessor, fully isolated gate drives and sensing, dual isolated CAN buses, and a control stack configurable through node-based codegen tools.

> **A note on the name:** *VVVF* stands for Variable Voltage Variable Frequency — it describes the output, not the control strategy. This platform supports vector control (FOC), arbitrary modulation schemes, and control schemes expressed through the node-based codegen tools.

Chassis Size 2 (C2) has analytical ratings of **465 A continuous (330 A RMS)** and **600 A peak for 60 s (424 A RMS)**, using the IEC 61800-2 overload convention. A 2018 Zero DSR road test produced brief transients above that analytical peak rating; rated continuous and 60-second duty validation remain open. The C2 family spans **150 V, 200 V, and 400 V DC-link classes** according to the installed capacitors. This repository's current build uses the 200 V aluminium-electrolytic bank; the 400 V class uses 450 V capacitors and an appropriate IO/control-power variant.

This project is being developed in Dr. Keith Corzine's Smart Power Lab at the University of California, Santa Cruz.

![Size 2 Inverter CAD Rendering](Size2.png)

![Front view of the Size 2 inverter during assembly](C2-Front-HW-Inprogress.jpg)
![Side view of the Size 2 inverter during assembly](C2-Side-HW-Inprogress.jpg)
*C2 prototype during assembly.*

## Real-Motorcycle Road Test

The control board has been road-tested on a **2018 Zero DSR**. A logged run covered **14.4 miles in 34.9 minutes** using the `foc_demo` graph, exercising motoring and regenerative braking. Brief phase-current transients reached **630 A RMS (≈890 A peak)**, above the 600 A analytical peak rating. Telemetry includes throttle, road speed, q-axis current command and measurement, DC-link power, battery energy, pack voltage, and state of charge.

![Zero DSR road-run telemetry showing speed, throttle, DC-link power, and q-axis current](Zero-DSR-Ride-Overview.png)
*Ride overview: display speed and throttle, motoring/regen DC-link power, and q-axis current tracking.*

The energy log records **1,321 Wh net from the pack**, equivalent to **92 Wh/mi** for this ride.

![Zero DSR road-run battery current, energy, pack voltage, and state of charge](Zero-DSR-Energy-Battery.png)
*Battery current, motoring/regen energy, pack voltage, and state of charge during the road run.*

## Platform Scalability

The control board is largely independent of the power stage. It can interface with user-supplied gate-drive stages, while gate-driver and sensing-divider changes adapt it to other voltage classes. Chassis variants include:

| Variant | Voltage Class | Rating | Status |
|---|---|---|---|
| Chassis Size 2 | 150 / 200 / 400 V class, selected by DC-link capacitors | 465 A continuous / 600 A peak, 60 s | Implemented; bench, road, thermal, and safety testing ongoing |
| Chassis Size 2 DC/DC module (C2-DCDC-A) | 400 V class (450 V capacitors) | 15 kW DC/DC converter | Released (orderable BOMs) |
| Chassis Size 3 | Up to 1200 V (capacitor-dependent) | 1400 A | In development |

The **C2-DCDC-A** release reuses the C2 PCBs and power stage as a 15 kW microgrid DC/DC converter, adding DC filter chokes, cold plates, a film DC-link capacitor, and a sheet-metal cabinet. Its assembly model is `Hardware/Chassis2/Mechanical/DC-DC-Module.FCStd`; orderable BOMs, pricing, and fabrication files are generated under `Hardware/Chassis2/FabricationData/Builds/dcdc/`.

Semiconductor ratings are selected with margin for the target DC bus: C2 uses 600 V IGBTs for the 150–400 V range, while higher-voltage classes use 1200 V or 1700 V parts as appropriate.

## Hardware Architecture

### Power Stage
- **3-phase 2-level IGBT bridge**: three Mitsubishi CM600DY half-bridge modules in a 62 mm package. The recommended C2 device is the **CM600DY-13T** (600 V) for the 150–400 V classes; the **CM600DY-24T** (1200 V) is electrically and mechanically compatible.
- **Phase current**: analytical ratings of 465 A continuous (330 A RMS) and 600 A peak for 60 s (424 A RMS), with rolling 10-minute RMS current ≤330 A during peak-duty operation. Testing includes bidirectional 200 A q-axis holds, 300 A q-axis continuous regen, and brief 630 A RMS phase-current transients on the DSR.
- **DC bus voltage**: 150 / 200 / 400 V class, selected by the installed DC-link capacitors.
- **Gate drivers**: six onsemi NCV57100 isolated IGBT gate drivers (one per switch, AEC-Q100 automotive-qualified)
  - Reinforced isolation: >5 kV<sub>rms</sub> (UL1577), 1424 V<sub>PK</sub> / 1000 V<sub>rms</sub> working voltage (VDE 0884-11)
  - DESAT short-circuit detection with soft turn-off; separate OUTH/OUTL outputs and active Miller clamp
  - Cross-wired complementary inputs on each half-bridge provide hardware shoot-through lockout
  - Wired-OR FLT and RDY signals; common DRIVER_RESET line
- **Gate drive power**: six Murata MGJ2D121509MPC-R7 isolated DC/DC converters, each producing +15 V / −9 V from 12 V
  - **1oo2 power kill**: series BTS462T switches controlled independently by the main MCU and coprocessor. Either can remove gate-drive power and force SSO through driver UVLO. Feedback from both switch nodes lets each MCU verify the other's path.

### DC Link
- **Capacitor bank (current build)**: 60&times; Nichicon UCS2D331MHD 330 &micro;F / 200 V aluminium electrolytics in parallel &rarr; 19.8 mF total, 200 V class. The 400 V-class power-stage conversion uses 60&times; Nichicon UCS2W680MHD 68 &micro;F / 450 V parts (4.08 mF total) and 5 mm shorter standoffs (63 mm &rarr; 58 mm). Select the IO/control-power variant appropriate to the installation (see Control Electronics).
- **Filter board**: 6&times; 10 &micro;F / 1000 V metallized polypropylene film capacitors (absorb high-frequency ripple and clamp switching voltage spikes, reducing RMS ripple current in the electrolytics) + 12&times; 0.25 &micro;F / 900 V TDK CeraLink low-inductance ceramics at the module terminals + 18&times; 2.2 nF class-Y safety capacitors to chassis for common-mode / bearing-current (EDM) suppression
- **Busbar-style construction**: all power connections are M6 bolted mounting holes; the mounting hardware sits at bus potential — observe high-voltage precautions during assembly
- **No onboard bleeder**: the bank has no discharge resistor and remains at bus voltage for hours after power-down (discharge only via M&Omega;-scale parasitic paths). Verify bus voltage with a meter and discharge through a power resistor before any service.
- **Capacitor cooling**: the capacitor bank is thermally coupled to a 6.35 mm (1/4 in) aluminium heat-spreader plate (rev B; thickened from 3.18 mm rev A), itself mounted to the heatsink via six 63 mm aluminium standoffs (13 mm OD, three go-return pairs in parallel - the rods also carry the DC-link current between the film board and the capacitor bank). The thermal path is sized for a 40 W ripple-current heat load: ~35 &deg;C total temperature rise with thermal paste (&asymp;75 &deg;C plate temperature at a 40 &deg;C heatsink base). Full analysis: [DC Link Thermal Analysis](https://docs.openvvvf.org/Hardware/Power-Stages/C2/Design-Documents/DC-Link-Thermal/) in OpenVVVF/Documentation. Use aluminium standoffs only — steel is not acceptable in this thermal path.
- **Precharge**: onboard high-side relay on the IO board with a user-supplied external resistor — size the resistor so precharge current stays below 2 A (input fuse limit)

### Current Sensing
- **Four Tamura LA37S600S05KM hall-effect current transducers** (3 phase + DC link)
  - &plusmn;1200 A sensing range, centered at 2.5 V output
  - Separate reference signal per sensor for fault detection
  - ~70 mA/LSB quantization at 16-bit (&asymp;300 mA effective resolution after oversampling/decimation); overall accuracy is dominated by the sensor's &plusmn;1.8% specification
  - Analog ground kept separate and bonded at the STM32 for noise reduction

### Voltage Sensing
- **MAX22530AWE+ 12-bit isolated ADC** with 4 channels
  - Measures DC bus voltage and all three phase voltages (U, V, W)
  - 1001:1 high-voltage divider per channel (4&times; 250 k&Omega; nominal series + 1 k&Omega; shunt, zener-clamped) &rarr; measurable range to ~1.8 kV full-scale, ~0.44 V/LSB referred to the bus (continuous bus limited to ~800 V by the fitted divider resistors; higher-voltage builds need HV-rated divider parts)
  - ~&plusmn;1 V measurement accuracy at a 140 V operating point with calibration (divider tolerance dominates at higher bus voltages)
  - SPI interface to STM32; isolation provided by the ADC's internal reinforced barrier

### Communication
- **Dual isolated CAN bus**: ISO1042BDWVR isolated CAN FD transceivers (70 V bus fault protection)
  - Two transceivers per bus (four total): the main MCU and the safety coprocessor each have an independent, galvanically isolated transceiver on both buses, so the coprocessor can snoop and cross-check all bus traffic
  - Per-bus isolated 5 V supply with firmware-switchable power; jumper-selectable 120 &Omega; termination
  - CAN1: Battery Management System (BMS) and IO board harness
  - CAN2: display/dash, charger(s), diagnostic tools
- **Expansion module connector (J2, IO board)**: plug-in expansion header carrying MD_FIBER_TX/RX/SYNC, +5 V, +12 V, and GND for future add-on modules. Planned modules include:
  - **Fiber IO multidrive module** — distributed-drive coordination for 5+ phase motors, parallel power stages with current sharing and load balancing, or tightly synchronized multi-drive systems with hardware PWM sync between drives
  - **Fiber-optic gate-drive module** — isolated PWM signaling directly to gate drivers
  - **WiFi/Bluetooth module** — wireless telemetry and configuration
  - **Resolver interface module** — resolver position feedback (native inputs support sin/cos encoder or Hall effect only)
- **BMS heartbeat**: 5-second timeout (HARA FSR-17; BMS external to this system; firmware implementation in progress)

### Control Electronics — Dual-MCU Architecture
- **STM32H723ZG** main MCU (550 MHz Cortex-M7)
  - ECC-protected RAM, 1 MB flash
  - FDCAN1 + FDCAN2, TIM1 advanced-control PWM, 16-bit ADCs
  - Runs FOC motor control, sensor acquisition, CAN communication, safe state management
  - GATE_DRIVE_PWR1_ENABLE — gate drive power kill Path 2a
  - CY15B102Q-SXET 256 KB SPI FRAM (GPIO-controlled write-protect) for fault logs, configuration, hour meter, odometer
- **STM32G474RCTx** safety coprocessor (170 MHz Cortex-M4+FPU)
  - 8 MHz crystal; powered from the shared 3.3 V rail generated by the RD7-12S033R DC/DC converter
  - FDCAN2 + FDCAN3 (independent transceivers on both CAN buses for snooping/cross-check)
  - Independent ADC access to all current sensors, temperatures, encoder, gate drive feedback
  - Monitors all 6 PWM output pairs (high/low) for deadtime violations, stuck-on, stuck-off
  - GATE_DRIVE_PWR2_ENABLE — gate drive power kill Path 2b (1oo2 with main MCU)
  - Challenge-response watchdog with main MCU via inter-MCU UART
  - Bidirectional NRST and mutual BOOT0 control — either MCU can reset or bootloader-force the other; own SWD and native USB debug ports
- **Rail supervision**: TI TPS389006-Q1 6-channel window supervisor with I2C-programmable thresholds (TI Functional Safety-Compliant component, supporting designs up to SIL 3 / ASIL D per TI)
  - Monitors the 3.3 V, 5 V, 12 V, and sensor 5 V rails plus both gate-drive power feedbacks; thresholds are I2C-configured by the main MCU at boot
  - On any rail fault — including brownout of the 3.3 V rail shared by both MCUs — it asserts DRIVER_RESET **directly**, forcing all NCV57100 outputs off while bypassing both MCUs. The actuation path is hardware-only: an independent mitigation for the shared-rail common-cause failure mode
- **Isolated digital inputs**: 8&times; ISO1212 24&ndash;60 V isolated input channels (2 populated in the current build, routed to the coprocessor) for e-stop, limit switches, and user inputs
- **Control power**: two IO-board variants support different installations
  - **Automotive**: Cincon EC7BW-110S12 railway-grade DC/DC powered directly from a 43&ndash;160 V traction battery, with 12 V / 1.67 A output; EN 50155 compliant with external circuitry (per Cincon), 1500 V I/O isolation
  - **Industrial**: external 24 or 48 VDC control-power input; higher-voltage traction packs use this variant instead of feeding the automotive converter above 160 V
  - The 12 V rail supplies 3.3 V (RD7-12S033R), isolated 5 V (RKE-1205S), and firmware-switched auxiliary/CAN power
- **Fail-safe default**: Six-switch-open (SSO) &mdash; all IGBTs off

### Throttle Input
- Dual redundant 5 k&Omega; potentiometers + end-travel limit switch (via isolated digital input)
- 0&ndash;5 V output scaled to 0&ndash;3.3 V via resistor dividers
- Both MCUs read throttle independently; discrepancy &gt;5% triggers safe state

### Safe State Entry — Six Redundant SSO Pathways

1. **TIM1_BKIN hardware break** (<100 ns): gate-driver FLT clears the main MCU's PWM outputs.
2. **Coprocessor watchdog reset** (~100 ms): challenge/response failure resets the main MCU through NRST.
3. **Shared 3.3 V rail loss** (passive): loss of NCV57100 VDD activates the drivers' internal pull-downs.
4. **Gate-driver reset** (<1 µs actuation): either MCU or the TPS389006-Q1 rail supervisor asserts DRIVER_RESET.
5. **1oo2 gate-drive power disable**: either MCU opens its BTS462T switch, removing gate-drive power and causing UVLO.
6. **Independent coprocessor trigger** (<10 µs): the coprocessor removes gate-drive power and asserts RESET.

HARA Core v5.10 numbers these as Path 1, Path 5, Path 3, Path 4, Paths 2a/2b, and Path 6, respectively.

### Protection Coverage

- **Overcurrent**: ADC analog watchdogs in both STM32s independently monitor every current channel. Regular overcurrent detection is bounded at 100 ms; either MCU can then assert SSO within one PWM period (~100 µs). NCV57100 DESAT handles hard shorts in <2 µs. Unpopulated LM397 comparator provisions remain in the schematic.
- **Supervision**: dual watchdogs, wired-OR gate-driver faults to both MCUs, and direct rail-supervisor gate-driver reset provide overlapping coverage.
- **HVIL**: presence signalling is planned on the IO board.
- **Target ASIL D**: ASIL B(D) + ASIL B(D) decomposition; the ISO 26262-9 dependent-failure analysis remains open.

## Motor Control

Field-Oriented Control (FOC) runs at the PWM switching frequency. **SPWM, SVPWM, and synchronous modulation are implemented and tested**, with synchronous modulation exercised on an induction machine. Additional schemes in development include ARSVPWM, SHEPWM, RCFM, RSPWM, N-Pulse variants, and RSVM.

The modulation framework is being developed for live CAN-controlled scheme switching, automatic speed/torque-region selection with hysteresis, and bumpless crossfade with di/dt gating. Model Predictive Control (MPC) is also planned.

## Functional Safety and Security

ASIL ratings are targets derived from the HARA, not compliance claims; no formal ISO 26262 compliance audit has been performed. The dual-MCU architecture targets ASIL D for SG-01 and SG-13 through ASIL B(D) + ASIL B(D) decomposition.

Security follows a **user-sovereignty** model: no vendor lock-in, anti-user OTP/DRM, or encrypted bootloaders with unreplaceable keys. Protections target remote CAN bus attacks, not the legitimate hardware owner. Physical access = user is root.

## Project Status

The [Testing and Validation dashboard](https://docs.openvvvf.org/Safety-and-Compliance/Testing/) indexes **25 draft hardware test reports**. The [HARA Test Coverage Checklist](https://docs.openvvvf.org/Safety-and-Compliance/Testing/Test-Coverage-Checklist/) maps evidence to safety goals and records remaining gaps.

### C2 Hardware and Validation

| Milestone | Status |
|---|---|
| Design and assembly | C2 is assembled and under active validation; a [16-chapter assembly guide](https://docs.openvvvf.org/Hardware/Power-Stages/C2/Assembly-Guide/) is available |
| Calibration and bring-up | PMSM and induction-motor resistance/inductance calibration validated; induction-motor 1-hour no-load, 180 V bring-up, and 20-minute reversal tests completed |
| Real-motorcycle testing | 2018 Zero DSR road run completed with motoring/regen telemetry; brief phase-current transients reached 630 A RMS |
| Continuous power and thermal testing | 200 A q-axis regen for 54.7 minutes and motoring for 42 minutes; 300 A q-axis regen for 22.9 minutes at 11.7 kW |
| High-current regen | 450 A q-axis / 13 kW for 78 seconds, ending in the intended ~80 °C inverter overtemperature trip |
| Rated continuous and 60-second duty | Analytical ratings; full rated-duty validation remains open |
| High-voltage variant | Continuous-duty thermal evidence covers the 200 V class; the 450 V-capacitor-variant campaign is planned |
| Environmental and type testing | Deferred pending environmental, vibration, EMC, ESD, and ingress facilities |

### Firmware and Host Tools

| Milestone | Status |
|---|---|
| RTE Studio | In use for FOC demo-firmware flashing, guided motor calibration, telemetry, and tuning |
| Drivers and communication | ADC, PWM, CAN, and GPIO drivers and the communication protocol are implemented and exercised in bench testing |
| FOC and modulation | Exercised in motoring, regen, locked-rotor, reversal, induction-machine, and motorcycle testing |
| Fault handling | Several main-MCU protection chains are validated; other FSRs and independent coprocessor paths remain open |
| Power-on self-test | Partial; boot CRC-32 and generated-code fault cases remain implementation gaps |

### Safety and Fault-Injection Validation

Six draft C2 safety reports document executed fault-injection campaigns, firmware fixes, and retesting:

- **SSO paths**: four of six have low-bus evidence, including ADC-watchdog break, gate-power kill Path 2a, and reset Path 4. Coprocessor and rail-loss paths remain open.
- **Over-torque**: the main-MCU chain trips at 55.0 A against a 50 A limit, three times repeatably, with SSO in ≈0.6 ms. Coprocessor cross-check remains open.
- **Rotor-feedback loss**: hard sin/cos disconnect at −2,190 RPM produces SSO in the µs–10 ms range. Some degraded-mode timing remains open.
- **DC-link OV/UV**: warning, derate, and critical transitions validated at 49 V; critical faults reach SSO well within 50 ms. High-voltage operation remains open.
- **DESAT / gate-driver FLT**: real 100 V faults verified latched PWM break and SSO after missing MCU interrupt plumbing was fixed. Scope-timed latency and coprocessor FLT monitoring remain open.
- **Overtemperature**: high-current gate cuts demonstrated by ~80 °C trips. Specified derate, capacitor-channel SSO, module-cap thresholds, and 1oo2 voting still require validation.

The separate [Fault Injection Test Plan](https://docs.openvvvf.org/Safety-and-Compliance/Testing/Fault-Injection-Test-Plan/) v1.2 defines **80 component/system/integration tests** plus 12 deferred environmental stubs. Its formal matrix remains at **Defined**, with none marked Executed or Verified; the six campaigns above are tracked as individual reports.

### Safety Documentation

| Deliverable | Status |
|---|---|
| HARA Core and Motorcycle Application Profile | Complete, Rev. 5.10 and Rev. 1.8 respectively |
| TARA | Rev. 1.4 is WIP and pending a full rewrite |
| Software and architecture manuals | Being rewritten and split by audience |
| Technical Safety Concept and component-level FMEA | Not started |
| DFA and hardware architectural metrics | DFA (LIMIT-08) remains the P0 gap for substantiating ASIL D; FMEDA/SPFM/LFM are not yet available |

## Getting Started

### For Users

The BOM, Gerbers, and manufacturing files are in `Hardware/Chassis2/`. Follow the [C2 Assembly Guide](https://docs.openvvvf.org/Hardware/Power-Stages/C2/Assembly-Guide/), including its review checks and initial low-voltage testing procedure.

This design involves potentially lethal voltages and currents. The DC link has no onboard bleeder and can remain energized for hours after power-down. Verify with a meter and discharge through a power resistor before service. Assembly and testing require appropriate training, equipment, and procedures.

**Prerequisites:**
- Traction battery or DC source matching the selected C2 voltage class
- 3-phase motor with supported position feedback; native inputs support sin/cos encoder or Hall sensors
- CAN BMS when required by the integration's safety profile
- Control power appropriate to the IO variant: 43&ndash;160 V input for automotive, or 24/48 VDC for industrial
- CAN interface for configuration with RTE Studio

### For Contributors

The project uses **KiCad** for electronics, **FreeCAD** for mechanical design, and **STM32CubeIDE / GCC ARM** for firmware in [OpenVVVF/RTE](https://github.com/OpenVVVF/RTE). Maintain existing design conventions, include relevant design and documentation updates, and update the HARA when changing hazard controls.

## License

Hardware designs are released under the **CERN Open Hardware Licence Version 2, Weakly Reciprocal (CERN-OHL-W)**. See `LICENSE`.

## Sponsors

Thanks to **[Mouser Electronics](https://mouser.com)**, **[Mitsubishi Electric](https://www.mitsubishielectric.com/semiconductors/powerdevices/)**, and **[SendCutSend](https://sendcutsend.com/)** for supporting the project.

---

*This project involves high voltages and currents that can cause serious injury or death. Do not attempt to build, test, or operate this equipment without proper training, safety equipment, and procedures. The authors and contributors accept no liability for any injury, damage, or loss resulting from the use of this design.*
