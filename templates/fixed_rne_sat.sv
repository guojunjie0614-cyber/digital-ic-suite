// Signed fixed point -> signed integer. Remove SHIFT fractional bits by
// round-to-nearest, ties-to-even, then clamp. 0 <= SHIFT < IN_W, 1 <= OUT_W <= IN_W.
module fixed_rne_sat #(
  parameter int IN_W = 18,
  parameter int OUT_W = 8,
  parameter int SHIFT = 4
) (
  input  logic signed [IN_W-1:0]  value_i,
  output logic signed [OUT_W-1:0] value_o
);
  localparam logic signed [OUT_W-1:0] HI = {1'b0, {(OUT_W-1){1'b1}}};
  localparam logic signed [OUT_W-1:0] LO = {1'b1, {(OUT_W-1){1'b0}}};
  localparam logic signed [IN_W:0] HI_WIDE = {{(IN_W+1-OUT_W){1'b0}}, HI};
  localparam logic signed [IN_W:0] LO_WIDE = {{(IN_W+1-OUT_W){1'b1}}, LO};
  logic signed [IN_W:0] floor_value, rounded;
  logic increment;

  // Arithmetic shift is floor division even for negative inputs. The discarded
  // low bits are the nonnegative remainder. At exactly half, increment an odd floor.
  assign floor_value = $signed({value_i[IN_W-1], value_i}) >>> SHIFT;
  if (SHIFT == 0) begin : g_exact
    assign increment = 1'b0;
  end else if (SHIFT == 1) begin : g_one
    assign increment = value_i[0] && floor_value[0];
  end else begin : g_many
    wire [SHIFT-1:0] remainder = SHIFT'($unsigned(value_i));
    assign increment = remainder[SHIFT-1] && ((|remainder[SHIFT-2:0]) || floor_value[0]);
  end
  assign rounded = floor_value + $signed({{IN_W{1'b0}}, increment});
  always_comb begin
    if (rounded > HI_WIDE)      value_o = HI;
    else if (rounded < LO_WIDE) value_o = LO;
    else                        value_o = OUT_W'(rounded);
  end
endmodule
