// Four signed 8x8 MAC lanes. One stage for products, one for a balanced sum.
// Inputs and partial results freeze together when advance_i is low.
module dot4_mac_pipe (
  input  logic               clk_i,
  input  logic               rst_ni,
  input  logic               advance_i,
  input  logic               valid_i,
  input  logic [31:0]        x_i,
  input  logic [31:0]        weight_i,
  output logic               valid_o,
  output logic signed [17:0] sum_o
);
  logic prod_valid_q;
  logic signed [15:0] product_q [0:3];
  logic signed [16:0] pair_01, pair_23;

  always_ff @(posedge clk_i) begin
    if (!rst_ni) begin
      prod_valid_q <= 1'b0;
      valid_o      <= 1'b0;
    end else if (advance_i) begin
      prod_valid_q <= valid_i;
      valid_o      <= prod_valid_q;
    end
  end

  for (genvar k = 0; k < 4; k++) begin : g_mul
    wire signed [7:0] x = $signed(x_i[k*8 +: 8]);
    wire signed [7:0] w = $signed(weight_i[k*8 +: 8]);
    always_ff @(posedge clk_i) begin
      if (advance_i && valid_i) product_q[k] <= x * w;
    end
  end

  // Four (-128)*(-128) products produce +65536, just outside signed 17 bits.
  assign pair_01 = product_q[0] + product_q[1];
  assign pair_23 = product_q[2] + product_q[3];
  always_ff @(posedge clk_i) begin
    if (advance_i && prod_valid_q) sum_o <= pair_01 + pair_23;
  end
endmodule
