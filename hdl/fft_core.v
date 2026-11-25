// Memory-based radix-2 FFT core: one butterfly unit reused for every butterfly.
//
// Mirrors fourier.fixed_point.fft_fixed() exactly (same schedule, same rounding).
//
// Protocol (one frame at a time):
//   1. LOAD    stream N samples in natural order on in_valid / in_re / in_im.
//              Each sample is written to its bit-reversed address, so the
//              bit-reversal permutation costs no cycles: it is just wiring.
//   2. COMPUTE log2(N) stages x N/2 butterflies, each taking:
//                READ  - both RAM ports and the twiddle ROM fetch their operands
//                MUL   - (PIPELINE=1 only) the products are registered
//                WRITE - the butterfly result goes back to the same two addresses
//   3. UNLOAD  N results stream out in natural order on out_valid / out_re / out_im,
//              then the core is ready for the next frame.
//
// PIPELINE = 0: 2 clocks per butterfly, long critical path (RAM -> multiply -> add -> RAM).
// PIPELINE = 1: 3 clocks per butterfly, path split at the multiplier outputs.
//
// Result = FFT(input) / N in Q1.15. Needs LOGN >= 2.
// Cycles per frame: N (load) + (2 + PIPELINE) * N/2 * log2(N) (compute) + N + 1 (unload).
`default_nettype none

module fft_core #(
    parameter LOGN = 10,
    parameter W = 16,
    parameter PIPELINE = 0,
    parameter TWIDDLE_FILE = "twiddle.hex"
) (
    input  wire                clk,
    input  wire                rst,
    input  wire                in_valid,
    input  wire signed [W-1:0] in_re,
    input  wire signed [W-1:0] in_im,
    output wire                in_ready,
    output reg                 out_valid,
    output wire signed [W-1:0] out_re,
    output wire signed [W-1:0] out_im,
    output reg                 done
);
    localparam N = 1 << LOGN;
    localparam SW = $clog2(LOGN + 1);  // width of the stage counter

    localparam S_LOAD   = 3'd0;
    localparam S_READ   = 3'd1;
    localparam S_MUL    = 3'd2;
    localparam S_WRITE  = 3'd3;
    localparam S_UNLOAD = 3'd4;

    reg [2:0]      state;
    reg [LOGN-1:0] count;     // sample index during LOAD / UNLOAD
    reg [SW-1:0]   stage;     // 0 .. LOGN-1
    reg [LOGN-2:0] bfly;      // butterfly index within a stage, 0 .. N/2-1

    // Phase flags (also read by the testbench for cycle accounting).
    wire is_loading   = (state == S_LOAD);
    wire is_computing = (state == S_READ) || (state == S_MUL) || (state == S_WRITE);
    wire is_unloading = (state == S_UNLOAD);

    // ---- butterfly addressing (same formulas as fixed_point.butterfly_schedule) ----
    wire [LOGN-1:0] b_ext = {1'b0, bfly};
    wire [LOGN-1:0] half  = {{(LOGN-1){1'b0}}, 1'b1} << stage;
    wire [LOGN-1:0] mask  = half - 1'b1;
    wire [LOGN-1:0] top   = ((b_ext & ~mask) << 1) | (b_ext & mask);
    wire [LOGN-1:0] bot   = top | half;
    wire [LOGN-2:0] tw_addr = (bfly & mask[LOGN-2:0]) << (LOGN - 1 - stage);

    wire [LOGN-1:0] count_rev;
    genvar i;
    generate
        for (i = 0; i < LOGN; i = i + 1) begin : bitrev
            assign count_rev[i] = count[LOGN-1-i];
        end
    endgenerate

    // ---- datapath ----
    // Addresses stay on top/bot for the whole READ..WRITE sequence, so the RAM
    // and ROM output registers keep presenting the same operands every clock.
    wire [2*W-1:0] dout_a, dout_b, tw;
    wire signed [W-1:0] xr, xi, yr, yi;

    butterfly #(.W(W), .PIPELINE(PIPELINE)) bf (
        .clk(clk),
        .ar(dout_a[2*W-1:W]), .ai(dout_a[W-1:0]),
        .br(dout_b[2*W-1:W]), .bi(dout_b[W-1:0]),
        .wr(tw[2*W-1:W]),     .wi(tw[W-1:0]),
        .xr(xr), .xi(xi), .yr(yr), .yi(yi)
    );

    wire loading = is_loading && in_valid;
    wire writing = (state == S_WRITE);

    dpram #(.DW(2*W), .AW(LOGN)) ram (
        .clk(clk),
        .we_a(loading || writing),
        .addr_a(is_loading ? count_rev : is_unloading ? count : top),
        .din_a(is_loading ? {in_re, in_im} : {xr, xi}),
        .dout_a(dout_a),
        .we_b(writing),
        .addr_b(bot),
        .din_b({yr, yi}),
        .dout_b(dout_b)
    );

    rom #(.DW(2*W), .AW(LOGN-1), .INIT_FILE(TWIDDLE_FILE)) twiddles (
        .clk(clk), .addr(tw_addr), .dout(tw)
    );

    assign in_ready = is_loading;
    assign out_re = dout_a[2*W-1:W];
    assign out_im = dout_a[W-1:0];

    // ---- control ----
    always @(posedge clk) begin
        if (rst) begin
            state     <= S_LOAD;
            count     <= 0;
            stage     <= 0;
            bfly      <= 0;
            out_valid <= 1'b0;
            done      <= 1'b0;
        end else begin
            // RAM reads have 1 clock of latency, so out_valid trails the read address.
            out_valid <= is_unloading;
            done      <= 1'b0;
            case (state)
                S_LOAD: if (in_valid) begin
                    count <= count + 1'b1;
                    if (count == N - 1) begin
                        state <= S_READ;
                        stage <= 0;
                        bfly  <= 0;
                    end
                end
                S_READ: state <= PIPELINE ? S_MUL : S_WRITE;
                S_MUL:  state <= S_WRITE;
                S_WRITE: begin
                    state <= S_READ;
                    bfly  <= bfly + 1'b1;
                    if (bfly == N / 2 - 1) begin
                        if (stage == LOGN - 1) begin
                            state <= S_UNLOAD;
                            count <= 0;
                        end else begin
                            stage <= stage + 1'b1;
                        end
                    end
                end
                S_UNLOAD: begin
                    count <= count + 1'b1;
                    if (count == N - 1) begin
                        state <= S_LOAD;
                        count <= 0;
                        done  <= 1'b1;
                    end
                end
                default: state <= S_LOAD;
            endcase
        end
    end
endmodule

`default_nettype wire
