// Radix-2 decimation-in-time butterfly, Q1.15 fixed point.
//
//   x = (a + b*w) / 2
//   y = (a - b*w) / 2
//
// Bit-exact with fourier.fixed_point.butterfly(): exact products, round-half-up
// on both the >>15 and the >>1, saturation to 16 bits on the outputs.
//
// PIPELINE = 0: purely combinational (clk unused).
// PIPELINE = 1: the four products are registered, splitting the path into
//               "multiply" and "add/round/saturate" halves. The outputs then
//               belong to the b and w presented one clock earlier, while a is
//               used as it is now. fft_core holds its operands steady for both
//               clocks, so this needs no other change.
// PIPELINE = 2: additionally registers the rounded product t = b*w, so the
//               outputs belong to the b and w presented two clocks earlier (a is
//               still used as it is now). Used by fft_core_banked.
`default_nettype none

module butterfly #(
    parameter W = 16,
    parameter PIPELINE = 0
) (
    input  wire                clk,
    input  wire signed [W-1:0] ar, ai,
    input  wire signed [W-1:0] br, bi,
    input  wire signed [W-1:0] wr, wi,
    output wire signed [W-1:0] xr, xi,
    output wire signed [W-1:0] yr, yi
);
    localparam FRAC = W - 1;
    localparam signed [W+2:0] MAXV = (1 <<< (W - 1)) - 1;
    localparam signed [W+2:0] MINV = -(1 <<< (W - 1));

    // Complex multiply t = b * w. Each product is 2W bits; their sum needs one more.
    wire signed [2*W-1:0] m_rr = br * wr;
    wire signed [2*W-1:0] m_ii = bi * wi;
    wire signed [2*W-1:0] m_ri = br * wi;
    wire signed [2*W-1:0] m_ir = bi * wr;

    wire signed [2*W-1:0] p_rr, p_ii, p_ri, p_ir;
    generate
        if (PIPELINE) begin : g_pipe
            // Synthesis can absorb these into the DSP blocks' own output registers.
            reg signed [2*W-1:0] r_rr, r_ii, r_ri, r_ir;
            always @(posedge clk) begin
                r_rr <= m_rr;
                r_ii <= m_ii;
                r_ri <= m_ri;
                r_ir <= m_ir;
            end
            assign p_rr = r_rr;
            assign p_ii = r_ii;
            assign p_ri = r_ri;
            assign p_ir = r_ir;
        end else begin : g_comb
            assign p_rr = m_rr;
            assign p_ii = m_ii;
            assign p_ri = m_ri;
            assign p_ir = m_ir;
        end
    endgenerate

    wire signed [2*W:0] sum_r = p_rr - p_ii + (1 <<< (FRAC - 1));
    wire signed [2*W:0] sum_i = p_ri + p_ir + (1 <<< (FRAC - 1));

    // Back to Q1.15 scale. |t| can slightly exceed 1.0, so keep 3 guard bits.
    wire signed [W+2:0] tr_c = sum_r >>> FRAC;
    wire signed [W+2:0] ti_c = sum_i >>> FRAC;

    wire signed [W+2:0] tr, ti;
    generate
        if (PIPELINE >= 2) begin : g_pipe_t
            reg signed [W+2:0] r_tr, r_ti;
            always @(posedge clk) begin
                r_tr <= tr_c;
                r_ti <= ti_c;
            end
            assign tr = r_tr;
            assign ti = r_ti;
        end else begin : g_comb_t
            assign tr = tr_c;
            assign ti = ti_c;
        end
    endgenerate

    wire signed [W+2:0] sr = (ar + tr + 1) >>> 1;
    wire signed [W+2:0] si = (ai + ti + 1) >>> 1;
    wire signed [W+2:0] dr = (ar - tr + 1) >>> 1;
    wire signed [W+2:0] di = (ai - ti + 1) >>> 1;

    function signed [W-1:0] sat;
        input signed [W+2:0] v;
        begin
            if (v > MAXV)      sat = MAXV[W-1:0];
            else if (v < MINV) sat = MINV[W-1:0];
            else               sat = v[W-1:0];
        end
    endfunction

    assign xr = sat(sr);
    assign xi = sat(si);
    assign yr = sat(dr);
    assign yi = sat(di);
endmodule

`default_nettype wire
