// One 1RW coefficient store, four signed int8 lanes, RNE / 16, saturate to int8.
// write_i loads one vector of weights. A read consumes x and returns a dot product.
// Global stall trades input elasticity for a short ready path and simple alignment.
module dot4_accel #(
  parameter int ADDR_W = 3,
`ifdef CAPTURE_IDLE
  parameter bit HOLD_IDLE = 1'b0
`else
  parameter bit HOLD_IDLE = 1'b1
`endif
) (
  input  logic              clk_i,
  input  logic              rst_ni,
  input  logic              valid_i,
  output logic              ready_o,
  input  logic              write_i,
  input  logic [ADDR_W-1:0] addr_i,
  input  logic [31:0]       vector_i,
  output logic              valid_o,
  input  logic              ready_i,
  output logic signed [7:0] result_o
);
  logic advance, fire, read_fire, read_valid_q;
  logic [31:0] x_q, weights;
  logic signed [17:0] sum;

  assign advance = !valid_o || ready_i;
  assign ready_o = rst_ni && advance;
  assign fire = valid_i && ready_o;
  assign read_fire = fire && !write_i;

  // The portable store synthesizes to logic. A project implementation must supply
  // the same one-cycle contract, cell model, timing library and binding check.
`ifdef PROJECT_SRAM
  project_sram_1rw u_store (
`else
  prim_sram_1rw_wrap #(.DEPTH(1 << ADDR_W), .DATA_W(32)) u_store (
`endif
    .clk_i, .req_i(fire), .we_i(write_i), .addr_i, .wdata_i(vector_i), .rdata_o(weights)
  );

  always_ff @(posedge clk_i) begin
    if (!rst_ni)      read_valid_q <= 1'b0;
    else if (advance) read_valid_q <= read_fire;
    if (read_fire || (!HOLD_IDLE && advance)) x_q <= vector_i;
  end

  dot4_mac_pipe u_mac (
    .clk_i, .rst_ni, .advance_i(advance), .valid_i(read_valid_q),
    .x_i(x_q), .weight_i(weights), .valid_o, .sum_o(sum)
  );
  fixed_rne_sat #(.IN_W(18), .OUT_W(8), .SHIFT(4)) u_quant (
    .value_i(sum), .value_o(result_o)
  );
endmodule
