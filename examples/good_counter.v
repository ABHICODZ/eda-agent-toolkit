module counter_ok (
    input  wire       clk,
    input  wire       rst_n,
    input  wire [1:0] sel,
    input  wire [3:0] a, b,
    output reg  [3:0] count,
    output reg  [3:0] y
);
    always @(posedge clk) begin
        if (!rst_n)
            count <= 4'd0;
        else
            count <= count + 4'd1;
    end

    always @(*) begin
        y = a;
        if (sel == 2'd1) y = b;
    end
endmodule
