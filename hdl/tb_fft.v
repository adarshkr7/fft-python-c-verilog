// Testbench for fft_core / fft_core_banked, driven by fourier.hardware.simulate().
//
// Reads  input.hex   FRAMES * N packed samples {re[15:0], im[15:0]}
// Writes output.hex  FRAMES * N packed results, natural order
// Prints CYCLES ... with how many clocks each phase took (summed over frames).
`timescale 1ns / 1ps
`default_nettype none

module tb_fft;
    parameter LOGN = 10;
    parameter FRAMES = 1;
    parameter PIPELINE = 0;
    parameter DRAIN = 5;
    parameter LOGP = 0;
    localparam N = 1 << LOGN;
    localparam TOTAL = N * FRAMES;

    reg clk = 1'b0;
    reg rst = 1'b1;
    always #5 clk = ~clk;

    reg               in_valid = 1'b0;
    reg  signed [15:0] in_re = 0, in_im = 0;
    wire              in_ready, out_valid, done;
    wire signed [15:0] out_re, out_im;

    // Compile with -DBANKED to test fft_core_banked instead of fft_core.
`ifdef BANKED
    fft_core_banked #(.LOGN(LOGN), .LOGP(LOGP), .DRAIN(DRAIN)) dut (
`else
    fft_core #(.LOGN(LOGN), .PIPELINE(PIPELINE)) dut (
`endif
        .clk(clk), .rst(rst),
        .in_valid(in_valid), .in_re(in_re), .in_im(in_im), .in_ready(in_ready),
        .out_valid(out_valid), .out_re(out_re), .out_im(out_im), .done(done)
    );

    reg [31:0] stimulus [0:TOTAL-1];
    integer out_file;
    integer sent = 0, received = 0;
    integer load_cycles = 0, compute_cycles = 0, unload_cycles = 0, done_pulses = 0;

    // Stimulus: change inputs on the falling edge so they are stable at the rising edge.
    initial begin
        $readmemh("input.hex", stimulus);
        out_file = $fopen("output.hex", "w");
        repeat (3) @(negedge clk);
        rst = 1'b0;
        while (sent < TOTAL) begin
            @(negedge clk);
            if (in_ready) begin
                in_valid = 1'b1;
                {in_re, in_im} = stimulus[sent];
                sent = sent + 1;
            end else begin
                in_valid = 1'b0;
            end
        end
        @(negedge clk);
        in_valid = 1'b0;
    end

    // Results and cycle accounting, sampled mid-cycle.
    always @(negedge clk) begin
        if (!rst) begin
            if (dut.is_loading && in_valid) load_cycles = load_cycles + 1;
            if (dut.is_computing) compute_cycles = compute_cycles + 1;
            if (dut.is_unloading) unload_cycles = unload_cycles + 1;
            if (done) done_pulses = done_pulses + 1;
            if (out_valid) begin
                $fdisplay(out_file, "%h", {out_re, out_im});
                received = received + 1;
                if (received == TOTAL) begin
                    $fclose(out_file);
                    // +1 per frame: the last result appears one clock after its read.
                    $display("CYCLES frames=%0d load=%0d compute=%0d unload=%0d done=%0d",
                             FRAMES, load_cycles, compute_cycles, unload_cycles + FRAMES, done_pulses);
                    $finish;
                end
            end
        end
    end

    initial begin
        #(10 * FRAMES * (2 * N * LOGN + 4 * N + 100));
        $display("TIMEOUT sent=%0d received=%0d", sent, received);
        $finish;
    end
endmodule

`default_nettype wire
