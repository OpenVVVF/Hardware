# Chassis 2 TODOs

- [ ] Evaluate Belleville washers for vibration resistance on motorcycle-mounted inverter fasteners.
  - Context: Loctite 242 was added to the mechanical BOM for thread locking, but a high-vibration motorcycle environment may need Belleville washers or a stronger threadlocker (e.g., Loctite 243/272) on critical fasteners.
  - Decide before releasing the mechanical BOM / assembly docs.

- [x] Fix and finalize internal part numbers for the DC link module holders.
  - Height-based names: `HW-C2-DCLMH-35MM-PRINTED-B` and `HW-C2-DCLMH-30MM-PRINTED-A`.
  - Both are registered in `part_numbers.json` and wired into the capacitor
    package rules in `variants.yaml`.

- [x] Design actual DC link module holder geometry in FreeCAD.
  - The 200V and Rubycon 450V / 150 µF variants use 35.5 mm tall caps.
  - The Nichicon 450V / 68 µF variant uses shorter caps (~5 mm shorter).
  - Done for C2-DCDC-A: STEP/STL/holes.json/renders exported from the model into
    `Mechanical/Fab/HW-C2-DCLMH-30MM-PRINTED-A/` and
    `Mechanical/Fab/HW-C2-DCLMH-30MM-SPCR-PRINTED-A/`; `info.txt` filled in
    (Thickness_mm=31.50 for the 30 mm holder).
  - Standoff (94669A196 -> 94669A193) and cap-spacer swap rules are live in the
    `450v-30mm` capacitor rules in `variants.yaml` (also carried into its `dcdc` variants).
  - Thermal calcs will vary with aluminum heat-spreader plate thickness per capacitor package.

- [ ] DC/DC converter module (C2-DCDC-A) follow-ups.
  - Released as the `dcdc` build variant (`variants.yaml`); orderable outputs in
    `FabricationData/Builds/dcdc/`; full assembly model `Mechanical/DC-DC-Module.FCStd`
    (+ exported `DC-DC-Module.step`).
  - Prices still missing for the Hammond 195C100 chokes, Boyd 416201U00000G
    coldplates, TDK B25645A1328K003 film cap, and the new McMaster frame
    fasteners — set with `bom> price <pn> <usd>` or import a cart.

- [ ] Complete the rack chassis power and cooling layout.
  - Rear busbars and three bays of three busbar holders, including grounding and UL clearance review.
  - Fuses, contactors, and output capacitor components.
  - Fan shroud, confirmed airflow direction, and final fan count/layout.
  - Front connectors, LEDs, and possible display in the reserved blank center.
  - Mounting review: positively clamp each choke through its four slots; avoid heatsink fin sidewalls and shelf-rail bolt-head collisions, eliminate shallow blind tapping, and verify floor stiffness and vibration retention.
  - Airflow review: add a downward-turning left-bay duct, seal heatsink side/gap bypass paths, retain an upper choke-air path, and select fans using pressure/flow measurements.
  - Fabrication review: generate and check SendCutSend flat patterns, resolve rear solid busbar-mounting zones before releasing that panel, and verify lid radii and corner reliefs.
