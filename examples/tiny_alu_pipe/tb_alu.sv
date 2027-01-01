module tb_alu;
  logic clk_i, rst_ni, in_valid_i, in_ready_o, out_valid_o, out_ready_i;
  logic [7:0] a_i, b_i;
  logic [15:0] c_i;
  logic [16:0] y_o;
  tiny_alu_pipe dut (.*);
  initial clk_i = 0;
  initial forever #5 clk_i = ~clk_i;
  // Define GLS_SAIF only for VCS with the mapped DUT. Leave reset out of the window.
`ifdef GLS_SAIF
  string saif_file;
`endif
  initial begin
`ifdef GLS_SAIF
    if (!$value$plusargs("SAIF_OUT=%s", saif_file)) $fatal(1, "Missing +SAIF_OUT");
    $set_gate_level_monitoring("on");
    $set_toggle_region(tb_alu.dut);
`endif
    rst_ni = 0; in_valid_i = 0; out_ready_i = 0;
    @(negedge clk_i);
`ifdef GLS_SAIF
    // Keep both boundaries between clock transitions for six complete periods.
    #1;
    $toggle_start;
`endif
    rst_ni = 1; in_valid_i = 1; a_i = 2; b_i = 3; c_i = 7;
    @(posedge clk_i); if (in_ready_o !== 1'b1 || out_valid_o !== 1'b0) $fatal(1, "first input");
    @(negedge clk_i); a_i = 255; b_i = 255; c_i = 1024;
    @(posedge clk_i); if (in_ready_o !== 1'b1 || out_valid_o !== 1'b0) $fatal(1, "second input");
    @(negedge clk_i); in_valid_i = 0; c_i = 0;
    @(posedge clk_i); if (out_valid_o !== 1'b1 || y_o !== 17'd13 || in_ready_o !== 1'b0) $fatal(1, "stall");
    @(negedge clk_i); out_ready_i = 1;
    @(posedge clk_i); if (out_valid_o !== 1'b1 || y_o !== 17'd13) $fatal(1, "first result");
    @(posedge clk_i); if (out_valid_o !== 1'b1 || y_o !== 17'd66049) $fatal(1, "second result");
    @(posedge clk_i); if (out_valid_o !== 1'b0) $fatal(1, "extra result");
`ifdef GLS_SAIF
    @(negedge clk_i);
    #1;
    $toggle_stop;
    $toggle_report(saif_file, 1.0e-12, "tb_alu.dut");
`endif
    $display("PASS: aligned addends");
    $finish;
  end
endmodule
