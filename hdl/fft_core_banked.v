// Banked, pipelined radix-2 FFT core: P = 2^LOGP butterflies start every clock.
//
// Same arithmetic, butterflies and interface as fft_core, so it is bit-exact with
// fourier.fixed_point.fft_fixed() too. What changes is the memory and the order:
//
//   The N samples are split over B = 2P banks. With BW = LOGP + 1 bank bits:
//       bank  = XOR of the address's BW-bit digits
//       index = address >> BW
//   Each clock, P butterflies of the same stage form a group. In stage s the group
//   varies BW consecutive address bits that include bit s (the window starts at
//   w0 = min(s, LOGN-1-LOGP)). Folding maps those BW bits onto all BW bank bits,
//   so a group's 2P operands always sit in 2P different banks. Each bank is a
//   simple dual-port RAM (one read port, one write port), so every clock the banks
//   deliver all operands of a new group AND accept all results of an older one.
//   fourier.hardware.banked_schedule() is the same schedule in Python.
//   LOGP = 0 is the single-unit core: two banks split by address parity.
//
// Pipeline (one group enters per clock, results written LAT = 5 clocks after issue):
//   gen    - per-unit addresses, banks (one-hot) and twiddle addresses, registered
//   issue  - read addresses routed to their banks; each unit has a twiddle ROM copy
//   fetch  - RAM outputs routed to each unit's a and b and registered
//   mul    - the four products are registered          } butterfly with
//   round  - t = b*w is summed, rounded and registered  } PIPELINE = 2
//   add    - a +/- t, halve, saturate, results registered
//   write  - every result is routed back to its bank
// Exactly one operand matches each bank, so all routing is one-hot AND-OR logic.
// The values that depend only on the stage (masks, shifts) are kept in registers
// that step along with the stage counter, which keeps barrel shifters out of the
// address path.
//
// Hazards: a read must not reach an address with a write still in flight. Inside a
// stage that never happens (each address is used once per stage). Across stage
// boundaries it depends on N; small FFTs need DRAIN idle clocks after each stage.
// The last stage always gets at least one (DRAIN_LAST), because the issue of its
// last group and the first unload read would otherwise need the read ports in the
// same clock. DRAIN comes from fourier.hardware.banked_drain(). In simulation,
// checkers stop with "HAZARD" if a read meets an in-flight write, and with
// "BANK CONFLICT" if two operands of a group share a bank.
//
// Result = FFT(input) / N in Q1.15. Needs N >= 4P.
// Cycles per frame: N (load)
//                 + log2(N) * (N/(2P) + DRAIN) + DRAIN_LAST - DRAIN (compute)
//                 + N + 1 (unload)
`default_nettype none

module fft_core_banked #(
    parameter LOGN = 10,
    parameter LOGP = 0,                   // P = 2^LOGP butterfly units
    parameter W = 16,
    parameter DRAIN = 5,                  // idle clocks after each stage (0 .. 7)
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
    localparam N    = 1 << LOGN;
    localparam P    = 1 << LOGP;
    localparam B    = 2 * P;              // banks
    localparam BW   = LOGP + 1;           // bank number width
    localparam IW   = LOGN - BW;          // address width inside one bank
    localparam GW   = LOGN - 1 - LOGP;    // group counter width
    localparam G    = N / (2 * P);        // groups per stage
    localparam WMAX = LOGN - 1 - LOGP;    // highest window start
    localparam SW   = $clog2(LOGN + 1);   // width of the stage counter
    localparam DW   = 2 * W;              // one complex sample {re, im}
    localparam LAT  = 5;                  // clocks from issue to write-back
                                          // (fourier.hardware.BANKED_LATENCY)
    localparam DRAIN_LAST = (DRAIN > 0) ? DRAIN : 1;

    localparam S_LOAD    = 2'd0;
    localparam S_COMPUTE = 2'd1;
    localparam S_DRAIN   = 2'd2;
    localparam S_UNLOAD  = 2'd3;

    reg [1:0]      state;
    reg [LOGN-1:0] count;     // sample index during LOAD / UNLOAD
    reg [SW-1:0]   stage;     // 0 .. LOGN-1
    reg [GW-1:0]   grp;       // group index within a stage, 0 .. G-1
    reg [2:0]      drain;     // clocks spent in S_DRAIN

    // Phase flags (also read by the testbench for cycle accounting).
    wire is_loading   = (state == S_LOAD);
    wire is_computing = (state == S_COMPUTE) || (state == S_DRAIN);
    wire is_unloading = (state == S_UNLOAD);
    wire last_grp     = (grp == G - 1);
    wire last_stage   = (stage == LOGN - 1);
    wire [2:0] drain_target = last_stage ? DRAIN_LAST[2:0] : DRAIN[2:0];

    // FSM events that move the stage-dependent registers.
    wire start_compute = is_loading && in_valid && (count == N - 1);
    wire next_stage    = !last_stage &&
                         ((state == S_COMPUTE && last_grp && DRAIN == 0) ||
                          (state == S_DRAIN && drain == drain_target - 1));

    // bank = XOR of the BW-bit digits of an address
    function [BW-1:0] fold;
        input [LOGN-1:0] a;
        integer q;
        begin
            fold = {BW{1'b0}};
            for (q = 0; q < LOGN; q = q + 1)
                fold[q % BW] = fold[q % BW] ^ a[q];
        end
    endfunction

    function [B-1:0] onehot;
        input [BW-1:0] bank;
        begin
            onehot = {{(B-1){1'b0}}, 1'b1} << bank;
        end
    endfunction

    wire [LOGN-1:0] count_rev;
    genvar i, u;
    generate
        for (i = 0; i < LOGN; i = i + 1) begin : bitrev
            assign count_rev[i] = count[LOGN-1-i];
        end
    endgenerate

    // ---- stage-dependent registers (all valid for the current `stage`) ----
    reg [LOGN-1:0]     half;                  // 1 << stage
    reg [LOGN-1:0]     mask;                  // half - 1
    reg [LOGN-2:0]     low;                   // (1 << w0) - 1
    reg [SW-1:0]       twsh;                  // LOGN - 1 - stage
    reg [P*(LOGN-1)-1:0] ush;                 // unit u << w0, at [u*(LOGN-1) +: LOGN-1]

    integer x;
    always @(posedge clk) begin
        if (start_compute) begin
            half <= {{(LOGN-1){1'b0}}, 1'b1};
            mask <= {LOGN{1'b0}};
            low  <= {(LOGN-1){1'b0}};
            twsh <= LOGN - 1;
            for (x = 0; x < P; x = x + 1)
                ush[x*(LOGN-1) +: LOGN-1] <= x;
        end else if (next_stage) begin
            half <= half << 1;
            mask <= {mask[LOGN-2:0], 1'b1};
            twsh <= twsh - 1'b1;
            if (stage < WMAX) begin             // the window moves up with the stage
                low <= (low << 1) | 1'b1;
                for (x = 0; x < P; x = x + 1)
                    ush[x*(LOGN-1) +: LOGN-1] <= ush[x*(LOGN-1) +: LOGN-1] << 1;
            end
        end
    end

    // ---- gen: per-unit butterfly addressing, registered ----
    // Flat vectors, unit u at [u*width +: width].
    reg  [P*LOGN-1:0]     g_top, g_bot;    // issue stage: full addresses
    reg  [P*(LOGN-1)-1:0] g_tw;
    reg  [P*B-1:0]        g_bt, g_bb;      // their banks, one-hot
    reg                   g_valid;         // a group is being issued this clock

    generate
        for (u = 0; u < P; u = u + 1) begin : gen_addr
            wire [LOGN-2:0] g_ext = grp;
            // butterfly index: the group number with the unit number inserted at w0
            wire [LOGN-2:0] bf    = ((g_ext & ~low) << LOGP) | ush[u*(LOGN-1) +: LOGN-1] | (g_ext & low);
            wire [LOGN-1:0] b_ext = {1'b0, bf};
            wire [LOGN-1:0] top   = ((b_ext & ~mask) << 1) | (b_ext & mask);
            wire [LOGN-1:0] bot   = top | half;
            always @(posedge clk) begin
                g_top[u*LOGN +: LOGN]      <= top;
                g_bot[u*LOGN +: LOGN]      <= bot;
                g_tw[u*(LOGN-1) +: LOGN-1] <= (bf & mask[LOGN-2:0]) << twsh;
                g_bt[u*B +: B]             <= onehot(fold(top));
                g_bb[u*B +: B]             <= onehot(fold(bot));
            end
        end
    endgenerate

    always @(posedge clk) begin
        if (rst) g_valid <= 1'b0;
        else     g_valid <= (state == S_COMPUTE);
    end

    // ---- pipeline bookkeeping: valid bit, banks and write indexes per unit ----
    reg [LAT:1]    v;                         // v[k]: a group is k clocks past issue
    reg [P*B-1:0]  d_bt [1:LAT];
    reg [P*B-1:0]  d_bb [1:LAT];
    reg [P*IW-1:0] d_ti [1:LAT];
    reg [P*IW-1:0] d_bi [1:LAT];

    integer k, j;
    always @(posedge clk) begin
        if (rst) v <= 0;
        else     v <= {v[LAT-1:1], g_valid};
        d_bt[1] <= g_bt;
        d_bb[1] <= g_bb;
        for (x = 0; x < P; x = x + 1) begin
            d_ti[1][x*IW +: IW] <= g_top[x*LOGN + BW +: IW];
            d_bi[1][x*IW +: IW] <= g_bot[x*LOGN + BW +: IW];
        end
        for (k = 2; k <= LAT; k = k + 1) begin
            d_bt[k] <= d_bt[k-1];
            d_bb[k] <= d_bb[k-1];
            d_ti[k] <= d_ti[k-1];
            d_bi[k] <= d_bi[k-1];
        end
    end

    // ---- memories ----
    wire [B*DW-1:0] rd;                       // bank j's read data at [j*DW +: DW]
    wire [P*DW-1:0] tw;                       // unit u's twiddle
    reg  [B*IW-1:0] raddr, waddr;
    reg  [B-1:0]    we;
    reg  [B*DW-1:0] din;
    reg  [P*DW-1:0] x3, y3;                   // butterfly results, registered

    wire [B-1:0] load_bank = onehot(fold(count_rev));
    wire [P*B-1:0] w_bt = d_bt[LAT];
    wire [P*B-1:0] w_bb = d_bb[LAT];
    wire [P*IW-1:0] w_ti = d_ti[LAT];
    wire [P*IW-1:0] w_bi = d_bi[LAT];

    always @(*) begin
        raddr = {B*IW{1'b0}};
        waddr = {B*IW{1'b0}};
        din   = {B*DW{1'b0}};
        we    = {B{1'b0}};
        for (j = 0; j < B; j = j + 1) begin
            // Reads: results in natural order while unloading, else each operand's
            // index goes to the bank that holds it.
            if (is_unloading) begin
                raddr[j*IW +: IW] = count[LOGN-1:BW];
            end else begin
                for (x = 0; x < P; x = x + 1)
                    raddr[j*IW +: IW] = raddr[j*IW +: IW]
                                      | ({IW{g_bt[x*B + j]}} & g_top[x*LOGN + BW +: IW])
                                      | ({IW{g_bb[x*B + j]}} & g_bot[x*LOGN + BW +: IW]);
            end

            // Writes: incoming samples at their bit-reversed address, or results.
            if (is_loading) begin
                we[j]             = in_valid && load_bank[j];
                waddr[j*IW +: IW] = count_rev[LOGN-1:BW];
                din[j*DW +: DW]   = {in_re, in_im};
            end else begin
                we[j] = v[LAT];
                for (x = 0; x < P; x = x + 1) begin
                    waddr[j*IW +: IW] = waddr[j*IW +: IW]
                                      | ({IW{w_bt[x*B + j]}} & w_ti[x*IW +: IW])
                                      | ({IW{w_bb[x*B + j]}} & w_bi[x*IW +: IW]);
                    din[j*DW +: DW]   = din[j*DW +: DW]
                                      | ({DW{w_bt[x*B + j]}} & x3[x*DW +: DW])
                                      | ({DW{w_bb[x*B + j]}} & y3[x*DW +: DW]);
                end
            end
        end
    end

    generate
        for (i = 0; i < B; i = i + 1) begin : banks
            sdpram #(.DW(DW), .AW(IW)) bank (
                .clk(clk), .we(we[i]), .waddr(waddr[i*IW +: IW]), .din(din[i*DW +: DW]),
                .raddr(raddr[i*IW +: IW]), .dout(rd[i*DW +: DW])
            );
        end
    endgenerate

    // ---- datapath, one copy per unit ----
    reg [P*DW-1:0] a1, b1, w1, a2, a3;        // a waits two clocks while t = b*w is formed

    generate
        for (u = 0; u < P; u = u + 1) begin : unit
            rom #(.DW(DW), .AW(LOGN-1), .INIT_FILE(TWIDDLE_FILE)) twiddles (
                .clk(clk), .addr(g_tw[u*(LOGN-1) +: LOGN-1]), .dout(tw[u*DW +: DW])
            );

            // fetch: pick this unit's operands out of the banks and register them,
            // together with the twiddle. This also keeps the block RAM's slow
            // clock-to-out away from the multipliers.
            reg [DW-1:0] sel_a, sel_b;
            integer jj;
            always @(*) begin
                sel_a = {DW{1'b0}};
                sel_b = {DW{1'b0}};
                for (jj = 0; jj < B; jj = jj + 1) begin
                    sel_a = sel_a | ({DW{d_bt[1][u*B + jj]}} & rd[jj*DW +: DW]);
                    sel_b = sel_b | ({DW{d_bb[1][u*B + jj]}} & rd[jj*DW +: DW]);
                end
            end

            always @(posedge clk) begin
                a1[u*DW +: DW] <= sel_a;
                b1[u*DW +: DW] <= sel_b;
                w1[u*DW +: DW] <= tw[u*DW +: DW];
                a2[u*DW +: DW] <= a1[u*DW +: DW];
                a3[u*DW +: DW] <= a2[u*DW +: DW];
            end

            // mul, round, add: butterfly registers its products and then t
            // internally (PIPELINE = 2), so its outputs combine t from (b1, w1)
            // with a3 from the same butterfly.
            wire signed [W-1:0] xr, xi, yr, yi;
            butterfly #(.W(W), .PIPELINE(2)) bf (
                .clk(clk),
                .ar(a3[u*DW + W +: W]), .ai(a3[u*DW +: W]),
                .br(b1[u*DW + W +: W]), .bi(b1[u*DW +: W]),
                .wr(w1[u*DW + W +: W]), .wi(w1[u*DW +: W]),
                .xr(xr), .xi(xi), .yr(yr), .yi(yi)
            );

            always @(posedge clk) begin
                x3[u*DW +: DW] <= {xr, xi};
                y3[u*DW +: DW] <= {yr, yi};
            end
        end
    endgenerate

    // ---- output ----
    reg [BW-1:0] out_bank;                    // which bank the last unload read came from
    wire [DW-1:0] out_word = rd[out_bank * DW +: DW];
    assign in_ready = is_loading;
    assign out_re = out_word[DW-1:W];
    assign out_im = out_word[W-1:0];

    // ---- control ----
    always @(posedge clk) begin
        if (rst) begin
            state     <= S_LOAD;
            count     <= 0;
            stage     <= 0;
            grp       <= 0;
            drain     <= 0;
            out_valid <= 1'b0;
            out_bank  <= {BW{1'b0}};
            done      <= 1'b0;
        end else begin
            // RAM reads have 1 clock of latency, so out_valid trails the read address.
            out_valid <= is_unloading;
            out_bank  <= fold(count);
            done      <= 1'b0;
            case (state)
                S_LOAD: if (in_valid) begin
                    count <= count + 1'b1;
                    if (count == N - 1) begin
                        state <= S_COMPUTE;
                        stage <= 0;
                        grp   <= 0;
                    end
                end
                S_COMPUTE: begin
                    grp <= grp + 1'b1;            // wraps to 0 after the last group
                    if (last_grp) begin
                        if (last_stage || DRAIN != 0) begin
                            state <= S_DRAIN;
                            drain <= 0;
                        end else begin
                            stage <= stage + 1'b1;
                        end
                    end
                end
                S_DRAIN: begin
                    drain <= drain + 1'b1;
                    if (drain == drain_target - 1) begin
                        if (last_stage) begin
                            state <= S_UNLOAD;
                            count <= 0;
                        end else begin
                            state <= S_COMPUTE;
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
            endcase
        end
    end

`ifndef SYNTHESIS
    // ---- simulation-only checkers ----
    // A group issued k clocks ago (v[k], k = 1..LAT) writes on this clock edge or
    // later, so reading one of its addresses now would return stale or undefined data.
    reg [P*LOGN-1:0] chk_top [1:LAT];
    reg [P*LOGN-1:0] chk_bot [1:LAT];
    reg [B-1:0]      seen;
    integer m, y, z;
    always @(posedge clk) begin
        chk_top[1] <= g_top;
        chk_bot[1] <= g_bot;
        for (m = 2; m <= LAT; m = m + 1) begin
            chk_top[m] <= chk_top[m-1];
            chk_bot[m] <= chk_bot[m-1];
        end
        if (!rst && g_valid) begin
            // 2P one-hot banks cover all 2P banks exactly when no two are equal.
            seen = {B{1'b0}};
            for (y = 0; y < P; y = y + 1)
                seen = seen | g_bt[y*B +: B] | g_bb[y*B +: B];
            if (seen != {B{1'b1}})
                begin $display("BANK CONFLICT stage %0d group %0d", stage, grp); $finish; end
        end
        if (!rst) begin
            for (m = 1; m <= LAT; m = m + 1) begin
                if (v[m]) begin
                    for (z = 0; z < P; z = z + 1) begin
                        for (y = 0; y < P; y = y + 1) begin
                            if (g_valid && (g_top[y*LOGN +: LOGN] == chk_top[m][z*LOGN +: LOGN] ||
                                            g_top[y*LOGN +: LOGN] == chk_bot[m][z*LOGN +: LOGN] ||
                                            g_bot[y*LOGN +: LOGN] == chk_top[m][z*LOGN +: LOGN] ||
                                            g_bot[y*LOGN +: LOGN] == chk_bot[m][z*LOGN +: LOGN]))
                                begin $display("HAZARD a group reads an address still being written"); $finish; end
                        end
                        if (is_unloading && (count == chk_top[m][z*LOGN +: LOGN] || count == chk_bot[m][z*LOGN +: LOGN]))
                            begin $display("HAZARD unload reads address %0d still being written", count); $finish; end
                    end
                end
            end
        end
    end
`endif
endmodule

`default_nettype wire
