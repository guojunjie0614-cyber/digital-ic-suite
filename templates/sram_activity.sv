// Testbench only, one per observed 1RW port. Use the physical pins with
// polarity normalized here for macro energy. Keep sampling edges away from CLK.
// A request in sleep, unknown controls in use, or an ambiguous clock fails the run.
module sram_activity #(
  parameter string BANK = "weights"
) (
  input logic sampling_i, clk_i, req_i, write_i, sleep_i, shutdown_i
);
  timeunit 1ns;
  timeprecision 1ps;
  longint stamp, now_ps, awake_ps, sleep_ps, off_ps, reads, writes, edges, idle, bad;
  bit active;
  logic prior_clk;
  logic [1:0] mode;

  initial forever begin
    @(sampling_i or clk_i or sleep_i or shutdown_i);
    now_ps = longint'($realtime * 1000.0);
    if (!active && sampling_i === 1'b1) begin
      active = 1;
      awake_ps = 0; sleep_ps = 0; off_ps = 0;
      reads = 0; writes = 0; edges = 0; idle = 0; bad = 0;
    end else if (active) begin
      if (mode[1] === 1'b1)         off_ps   += now_ps - stamp;
      else if (mode === 2'b01)     sleep_ps += now_ps - stamp;
      else if (mode === 2'b00)     awake_ps += now_ps - stamp;
      else                         bad++;
      if (prior_clk === 1'b0 && clk_i === 1'b1) begin
        edges++;
        if (req_i === 1'b0) begin
          if (mode === 2'b00) idle++;
        end else if (req_i !== 1'b1 || mode !== 2'b00) bad++;
        else if (write_i === 1'b1) writes++;
        else if (write_i === 1'b0) reads++;
        else bad++;
      end
      if (sampling_i === 1'b0) begin
        $display("SRAMOBS %s %0d %0d %0d %0d %0d %0d %0d %0d",
                 BANK, awake_ps, sleep_ps, off_ps, reads, writes, edges, idle, bad);
        if (bad != 0) $fatal(1, "bad SRAM observations");
        active = 0;
      end
    end
    if (active && $isunknown(clk_i)) bad++;
    prior_clk = clk_i;
    mode = {shutdown_i, sleep_i};
    stamp = now_ps;
  end
endmodule
