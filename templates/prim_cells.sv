// Reusable front-end RTL primitive building blocks & inline SVA macros.
// Copy needed primitives or split into one-module-per-file in production projects.
/* verilator lint_off DECLFILENAME */

`ifndef PRIM_ASSERT_MACROS_DEFINED
`define PRIM_ASSERT_MACROS_DEFINED

`ifndef SYNTHESIS
`define ASSERT(__name, __prop, __clk, __rst_n) \
  always @(posedge (__clk)) begin \
    if ((__rst_n) === 1'b1) begin \
      __name: assert (__prop) else $fatal(1, "ASSERT FAILED [%s] @ %0t", `"__name`", $time); \
    end \
  end

`define ASSERT_NEVER(__name, __cond, __clk, __rst_n) \
  `ASSERT(__name, !(__cond), __clk, __rst_n)

`define ASSERT_KNOWN(__name, __sig, __clk, __rst_n) \
  `ASSERT(__name, !$isunknown(__sig), __clk, __rst_n)

`define ASSERT_ONEHOT0(__name, __sig, __clk, __rst_n) \
  `ASSERT(__name, $onehot0(__sig), __clk, __rst_n)
`else
`define ASSERT(__name, __prop, __clk, __rst_n)
`define ASSERT_NEVER(__name, __cond, __clk, __rst_n)
`define ASSERT_KNOWN(__name, __sig, __clk, __rst_n)
`define ASSERT_ONEHOT0(__name, __sig, __clk, __rst_n)
`endif

`endif

// 1. Single-bit 2-stage CDC synchronizer (strictly 1-bit; drive d_i from a flop).
//    For multi-bit data, use an async Gray-code FIFO or req/ack handshake instead.
module prim_flop_2sync #(
  parameter logic RESET_VAL = 1'b0
) (
  input  logic clk_i,
  input  logic rst_ni,
  input  logic d_i,
  output logic q_o
);
  (* ASYNC_REG = "TRUE", dont_touch = "true" *) logic sync_q0;
  (* ASYNC_REG = "TRUE", dont_touch = "true" *) logic sync_q1;

  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) begin
      sync_q0 <= RESET_VAL;
      sync_q1 <= RESET_VAL;
    end else begin
      sync_q0 <= d_i;
      sync_q1 <= sync_q0;
    end
  end

  assign q_o = sync_q1;
endmodule

// 2. Async-assert, sync-deassert reset synchronizer (STAGES >= 2).
module prim_rst_sync #(
  parameter int unsigned STAGES = 2
) (
  input  logic clk_i,
  input  logic rst_ni,
  output logic rst_no
);
  localparam int unsigned EFF_STAGES = (STAGES < 2) ? 2 : STAGES;
  (* ASYNC_REG = "TRUE", dont_touch = "true" *) logic [EFF_STAGES-1:0] rst_sync_q;

  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) rst_sync_q <= '0;
    else         rst_sync_q <= {rst_sync_q[EFF_STAGES-2:0], 1'b1};
  end

  assign rst_no = rst_sync_q[EFF_STAGES-1];
endmodule

// 3. Behavioral glitch-free Integrated Clock Gating (ICG) wrapper.
//    Prefer DC automatic -gate_clock inference; swap body with foundry ICG cell if instantiated explicitly.
module prim_icg (
  input  logic clk_i,
  input  logic en_i,
  output logic gclk_o
);
  logic en_lat_q;

  always_latch begin
    if (!clk_i) en_lat_q = en_i;
  end

  assign gclk_o = clk_i & en_lat_q;
endmodule

// 4. Zero-bubble 2-slot Skid Buffer (cuts BOTH forward valid/data and backward ready comb paths).
//    Holds up to 2 beats: sustains II=1 continuous flow, absorbs sudden 1-cycle stall without loss,
//    and drains continuously without bubbles while in_ready_o stays registered.
module prim_skid_buf #(
  parameter int unsigned DATA_W = 32
) (
  input  logic              clk_i,
  input  logic              rst_ni,
  input  logic              in_valid_i,
  output logic              in_ready_o,
  input  logic [DATA_W-1:0] in_data_i,
  output logic              out_valid_o,
  input  logic              out_ready_i,
  output logic [DATA_W-1:0] out_data_o
);
  logic              out_valid_q;
  logic              skid_valid_q;
  logic [DATA_W-1:0] out_data_q;
  logic [DATA_W-1:0] skid_data_q;
  logic              in_fire;
  logic              out_fire;

  assign in_ready_o  = ~skid_valid_q;
  assign out_valid_o = out_valid_q;
  assign out_data_o  = out_data_q;

  assign in_fire  = in_valid_i  && in_ready_o;
  assign out_fire = out_valid_q && out_ready_i;

  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) begin
      out_valid_q  <= 1'b0;
      skid_valid_q <= 1'b0;
    end else if (skid_valid_q) begin
      if (out_fire) begin
        skid_valid_q <= 1'b0;
      end
    end else if (out_valid_q) begin
      if (out_fire) begin
        out_valid_q <= in_fire;
      end else if (in_fire) begin
        skid_valid_q <= 1'b1;
      end
    end else if (in_fire) begin
      out_valid_q <= 1'b1;
    end
  end

  // Reset-free datapath storage flops: valid-qualified downstream and ICG-friendly.
  always_ff @(posedge clk_i) begin
    if (skid_valid_q) begin
      if (out_fire) begin
        out_data_q <= skid_data_q;
      end
    end else if (out_valid_q) begin
      if (out_fire && in_fire) begin
        out_data_q <= in_data_i;
      end else if (!out_fire && in_fire) begin
        skid_data_q <= in_data_i;
      end
    end else if (in_fire) begin
      out_data_q <= in_data_i;
    end
  end
endmodule

// 5. Synchronous 1RW SRAM wrapper (DEPTH >= 2, 1-cycle read latency; swap body for foundry macro).
module prim_sram_1rw_wrap #(
  parameter int unsigned DEPTH  = 256,
  parameter int unsigned DATA_W = 32,
  localparam int unsigned ADDR_W = (DEPTH > 1) ? $clog2(DEPTH) : 1
) (
  input  logic              clk_i,
  input  logic              req_i,
  input  logic              we_i,
  input  logic [ADDR_W-1:0] addr_i,
  input  logic [DATA_W-1:0] wdata_i,
  output logic [DATA_W-1:0] rdata_o
);
  logic [DATA_W-1:0] mem [0:DEPTH-1];

  always_ff @(posedge clk_i) begin
    if (req_i) begin
      if (we_i) begin
        mem[addr_i] <= wdata_i;
      end else begin
        rdata_o <= mem[addr_i];
      end
    end
  end

`ifndef SYNTHESIS
  always @(posedge clk_i) begin
    if (req_i === 1'b1) begin
      assert (!$isunknown(addr_i) && (int'(addr_i) < DEPTH))
        else $fatal(1, "prim_sram_1rw_wrap addr_i=%0d out of range DEPTH=%0d", addr_i, DEPTH);
    end
  end
`endif
endmodule
/* verilator lint_on DECLFILENAME */
