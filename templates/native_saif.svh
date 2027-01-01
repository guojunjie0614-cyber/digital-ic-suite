// Include in the testbench and declare `NATIVE_SAIF(tb.dut) at module scope.
// Start and stop at the SAME quiet phase between edges of a free-running clock.
// Keep reset/warmup outside. Compile only the mapped view with +define+GLS_SAIF.
`ifndef NATIVE_SAIF_SVH
`define NATIVE_SAIF_SVH
`ifdef GLS_SAIF
`define NATIVE_SAIF(DUT) \
  string saif_file; \
  initial begin \
    if (!$value$plusargs("SAIF_OUT=%s", saif_file)) $fatal(1, "Missing +SAIF_OUT"); \
    $set_gate_level_monitoring("on"); \
    $set_toggle_region(DUT); \
  end \
  task automatic capture_start; \
    $toggle_start; \
  endtask \
  task automatic capture_stop; \
    $toggle_stop; \
    $toggle_report(saif_file, 1.0e-12, `"DUT`"); \
  endtask
`else
`define NATIVE_SAIF(DUT) \
  task automatic capture_start; endtask \
  task automatic capture_stop; endtask
`endif
`endif
