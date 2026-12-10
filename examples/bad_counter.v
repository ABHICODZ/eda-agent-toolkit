// Seeded with violations for the lint / repair demo.
module counter_mux (
    input  wire       clk,
    input  wire       rst_n,
    input  wire [1:0] sel,
    input  wire [3:0] a, b, c,
    output reg  [3:0] count,
    output reg  [3:0] y
);
    // BAD: blocking assignment in a clocked block
    always @(posedge clk) begin
        if (!rst_n)
            count = 4'd0;
        else
            count = count + 4'd1;
    end

    // BAD: explicit sensitivity list + nonblocking in combinational logic
    always @(sel or a or b) begin
        y <= a;
        if (sel == 2'd1) y <= b;
    end

    // BAD: case without default (cannot be auto-fixed safely)
    reg [3:0] z;
    always @(*) begin
        case (sel)
            2'd0: z = a;
            2'd1: z = b;
            2'd2: z = c;
        endcase
    end
endmodule
