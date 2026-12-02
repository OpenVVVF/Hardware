# SECC ControlBoard — Design Review Status

Full five-area review completed 2026-09-10 (schematics + netlist + CubeMX cross-check).
ESP32 MCU link fixed and re-verified 2026-09-11. ESP32 WiFi feature itself is intentionally deferred.

**CubeMX project:** `/home/tliao/Desktop/CCS_CUBEMX/CCS_CUBEMX.ioc` (STM32H723ZGT6, NUCLEO-H723ZG mounted as module U1).
**KiCad project:** this directory, root `ControlBoard.kicad_sch`. Sheet hierarchy verified clean (11 sheets).
Logic ground = PE-referenced (`AC_EARTH`/`GND_A` merged) — intentional, do not "fix" without discussion.

## Open issues (fix list)

### Critical
1. **J4 (USB-B) pin 1 VBUS tied to `+3.3V_A`** — plugging in a USB host drives 5 V onto the 3.3 V rail. Fix: J4.1 → no-connect (self-powered device), or divider to an ESP32 GPIO for attach detect. J4.4 GND and J4.2/J4.3 (D−/D+ → ESP_USB_DM/DP) are correct; MH1/MH2 shield tabs floating (tie to GND/chassis).
2. **CP_FEEDBACK zener clamp kills CP state detection** — CPDriver Z5+Z6 (SZMMSZ4678T1G 1.8 V, series) clamps the divider output at ~±2.5 V, collapsing states A (+9 V→2.74 V) and B (+6 V→2.38 V). Fix: 2.7–3.0 V zeners, or remove clamp (R32=100k already limits injection).
3. **No AC input protection** — J9 mains feeds IRM-60 modules (U8/U9) directly. IRM-60 datasheet requires external fuse. Add: ~3.15 A T-fuse in L, MOV across L–N; consider NTC/X2.
4. **3.3 V rail undersized** — PS6 (RD7-12S033R, 3 W ≈ 0.91 A) vs worst-case ~0.85–1.0 A (Nucleo + RED-BEET-E modem bursts + MAX22530 + 2× ISO1042 + NCD57100). Upsize to ≥2 A.
5. **Contactor/pump VBUS unsourced on-board** — `+CONTACTOR_VBUS`/`+PWM_VBUS` imported on J2.5/J2.2 only; meanwhile `+24V_A` (U9, 60 W) is exported on J2.6 with no on-board load. Wire +24V_A to both buses (0 Ω links keep the option) or document the external harness bridge.

### Major
6. **No PP (proximity pilot) sensing / no lock actuator driver** anywhere — confirm fixed-cable intent or add channels (reserve MCU pins now).
7. **CCSModem zero-cross network misdimensioned** — C53+C54=200 nF with R40=39 kΩ → fc≈20 Hz vs 100 Hz ZC (edges smeared); R39 single 1210 820 kΩ on mains (needs 2 series for voltage rating); C51 should be X2-rated. Verify against RED-BEET-E app note.
8. **FDCAN1 dead stubs** — labels on U1 PA11/PA12 + root sheet pins, no transceiver/routing; IOC still enables FDCAN1 @2 Mbit. Delete from both schematic and ioc, or add a third CAN transceiver. Also: no SWD header on carrier (flashing only via Nucleo ST-LINK).
9. **Firmware/out-of-sync** — `STM32CubeMX/Src/Sensors/adc_backend.c` uses hspi1 for the MAX22530 (it's on SPI2: PA9/PC2/PC3, CS PF2), reads V_DC_BUS from ch1 (actually AIN4), references hadc3 (not enabled), encoder channels don't exist; CubeMX-generated files uncommitted. Regenerate + commit after ioc changes.
10. **SPI1 at 48 Mbit/s for RED-BEET-E** — likely exceeds QCA7005-class SPI slave max; check datasheet, drop prescaler.

### Minor
- HV divider resistors (VoltageSenseInputStage, 4×250 kΩ 1210): ~250 V each at 1 kV bus — use HV-rated parts / more sections; check J8 creepage.
- NCD57100 READY (IC4.12) open-drain, no pull-up → add 10 kΩ. PROFET inputs (PC13, PF1, PA0) float during reset → 10 kΩ pull-downs; consider moving main contactor off PC13 (weak-drive domain).
- C58 10 nF on CP_FEEDBACK → fc≈1.3 kHz vs 1 kHz PWM; reduce to ~1 nF.
- No decoupling at RED-BEET-E VCC (U6.8) → add 100 nF + 10 µF. Check RESETN pull.
- CP TVS D2 (PJGBLC12C) undersized for a cabled pin → 600 W-class part; voltage-rate C56/C57 (≥630 V).
- CAN: single 120 Ω termination reachable only via connector shorting (J5/J7 pins 5–6) → prefer split termination + DNP footprints; no TVS on CANH/CANL (PESD1CAN-class cheap insurance); RKE-1205 outputs want 10–22 µF bulk.
- No cap on +24V_A at U9/J2 (47–100 µF + 100 nF).
- ADC: firmware must use long sample times (≈6.7 kΩ source on VDivNet channels); HV channels use only ~55% of 1.8 V FS at 1 kV (optional rescale); 1.8 V zener leakage ~1% at full bus — note in accuracy budget.
- Clocks: IOC runs from HSI64→192 MHz (not HSE); consistent, just don't switch to HSE blindly (needs powered ST-LINK MCO).
- ESP32 sheet: re-add no-connect flags on U10 IO3/IO4 (2 ERC warnings).
- Cosmetics: dangling `+5V_ISENSE_A` label (root), "Transciever" typo, hier-pin direction fields, `AC_EARTH` naming hazard.

## Verified correct (don't re-review)
CP driver topology (1 kΩ R30, sense tap placement, NCD57100 hookup), PLC coupling (74941502 + 2×2.7 nF), MAX22530 pinout + isolation fence (no HV↔LV tie outside IC2), LT3080 4.99 V setpoint, both CAN instances distinct w/ correct FDCAN pinmux (FDCAN2=PB12/13→IC3/J5, FDCAN3=PF6/7→IC6/J7), all 35 MCU pins match IOC, PROFET symbol/footprint, ESP32-C3 strapping + MCU link (SPI3 PC10/PC11/PB2 + CS PC12, UART6 PC6/PC7 crossed correctly, EN PE10, BOOT PE11, J4 data lines), full sheet hierarchy.

## Tooling
KiCad MCP server is configured for this repo (`.kimi-code/mcp.json`, gitignored); tools appear as `mcp__kicad__*`, live-syncs with open KiCad 10.0.3 via IPC. Fresh netlist/ERC: `flatpak run --command=kicad-cli org.kicad.KiCad sch export netlist|sch erc` (write outputs into the project dir, flatpak can't write /tmp).
