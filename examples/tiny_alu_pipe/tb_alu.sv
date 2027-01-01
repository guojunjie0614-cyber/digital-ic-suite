module tb_alu;
  logic clk_i, rst_ni, in_valid_i, in_ready_o, out_valid_o, out_ready_i;
  logic [7:0] a_i, b_i;
  logic [15:0] c_i;
  logic [16:0] y_o;
  tiny_alu_pipe dut (.*);
  initial clk_i = 0;
  initial forever #5 clk_i = ~clk_i;
  int unsigned cycles, retired;
  always @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) begin
      cycles <= 0;
      retired <= 0;
    end else begin
      cycles <= cycles + 1;
      if (out_valid_o && out_ready_i) retired <= retired + 1;
    end
  end

`ifdef GLS_SAIF
  `include "native_saif.svh"
  `NATIVE_SAIF(tb_alu.dut)
`endif
  initial begin
    rst_ni = 0; in_valid_i = 0; out_ready_i = 0;
    @(negedge clk_i);
    #1;
`ifdef GLS_SAIF
    capture_start();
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
    @(negedge clk_i);
    #1;
`ifdef GLS_SAIF
    capture_stop();
`endif
    if (cycles != 6 || retired != 2) $fatal(1, "work count");
    $display("PASS: aligned addends case=alu cycles=%0d operations=%0d", cycles, retired);
    $finish;
  end
endmodule
