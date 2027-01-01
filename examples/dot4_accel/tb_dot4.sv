module tb_dot4;
  logic clk_i, rst_ni, valid_i, ready_o, write_i, valid_o, ready_i;
  logic [2:0] addr_i;
  logic [31:0] vector_i;
  logic signed [7:0] result_o;
  logic sampling, expect_ready, expect_valid;
  logic [7:0] expect_result;
  integer fd, cycles, operations, requests, writes;
  string name, data_dir;
  dot4_accel dut (.*);
  initial clk_i = 0;
  initial forever #5 clk_i = ~clk_i;

  // For a hard memory supply a monitor bound to the actual mapped macro pins.
`ifdef PROJECT_SRAM_PROBE
  `include "sram_probe.svh"
`else
  // Logical access counts in the portable view.
  sram_activity #(.BANK("weights")) u_activity (
    .clk_i, .sampling_i(sampling), .req_i(valid_i && ready_o), .write_i,
    .sleep_i(1'b0), .shutdown_i(1'b0)
  );
`endif

`ifdef GLS_SAIF
  `include "native_saif.svh"
  `NATIVE_SAIF(tb_dot4.dut)
`endif

  initial begin
    if (!$value$plusargs("CASE=%s", name)) $fatal(1, "missing +CASE");
    if (!$value$plusargs("DATA_DIR=%s", data_dir)) $fatal(1, "missing +DATA_DIR");
    fd = $fopen({data_dir, "/", name, ".txt"}, "r");
    if (fd == 0) $fatal(1, "cannot open stimulus");
    if ($fscanf(fd, "%d", cycles) != 1 || cycles < 1) $fatal(1, "missing length");
    rst_ni = 0; sampling = 0; valid_i = 0; write_i = 0; ready_i = 0;
    addr_i = 0; vector_i = 0; operations = 0; requests = 0; writes = 0;
    repeat (2) @(negedge clk_i);
    rst_ni = 1;
    #1;
    sampling = 1;
`ifdef GLS_SAIF
    capture_start();
`endif
    for (int c = 0; c < cycles; c++) begin
      #1;
      if ($fscanf(fd, "%d %d %d %h %d %d %d %h", valid_i, write_i, addr_i, vector_i,
                  ready_i, expect_ready, expect_valid, expect_result) != 8)
        $fatal(1, "bad vector at cycle %0d", c);
      @(posedge clk_i);
      if (ready_o !== expect_ready || valid_o !== expect_valid)
        $fatal(1, "cycle %0d handshake ready=%b valid=%b expected=%b/%b",
               c, ready_o, valid_o, expect_ready, expect_valid);
      if (expect_valid && result_o !== expect_result)
        $fatal(1, "cycle %0d result=%h expected=%h", c, result_o, expect_result);
      if (valid_i && ready_o) begin
        if (write_i) writes++;
        else requests++;
      end
      if (valid_o && ready_i) operations++;
      @(negedge clk_i);
      #1;
    end
`ifdef GLS_SAIF
    capture_stop();
`endif
    sampling = 0;
    #1;
    $fclose(fd);
    if (valid_o !== 1'b0 || operations != 64 || requests != operations || writes != 9)
      $fatal(1, "work count or drain mismatch");
    $display("PASS case=%s cycles=%0d operations=%0d", name, cycles, operations);
    $finish;
  end
endmodule
