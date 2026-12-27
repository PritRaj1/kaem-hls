`timescale 1ns / 1ps

module tb_axis2uart;
  localparam CLK_HZ = 100000000;
  localparam BAUD = 2000000;
  localparam NBEATS = 1;
  localparam DIV = CLK_HZ / BAUD;

  reg         aclk = 0;
  reg         aresetn = 0;
  reg  [31:0] s_axis_tdata = 0;
  reg         s_axis_tvalid = 0;
  wire        s_axis_tready;
  wire        txd;
  wire        done;

  axis2uart #(
      .CLK_HZ(CLK_HZ),
      .BAUD  (BAUD),
      .NBEATS(NBEATS)
  ) dut (
      .aclk         (aclk),
      .aresetn      (aresetn),
      .s_axis_tdata (s_axis_tdata),
      .s_axis_tvalid(s_axis_tvalid),
      .s_axis_tready(s_axis_tready),
      .txd          (txd),
      .done         (done)
  );

  always #5 aclk = ~aclk;  // 100 MHz

  task send_beat(input [31:0] word);
    begin
      @(posedge aclk);
      s_axis_tdata  <= word;
      s_axis_tvalid <= 1'b1;
      @(posedge aclk);
      while (!s_axis_tready) @(posedge aclk);
      s_axis_tvalid <= 1'b0;
    end
  endtask

  task recv_byte(output [7:0] b);
    integer i;
    begin
      @(negedge txd);
      repeat (DIV / 2) @(posedge aclk);
      if (txd !== 1'b0) $fatal(1, "Start bit error");
      for (i = 0; i < 8; i = i + 1) begin
        repeat (DIV) @(posedge aclk);
        b[i] = txd;
      end
      repeat (DIV) @(posedge aclk);
      if (txd !== 1'b1) $fatal(1, "Stop bit error");
    end
  endtask

  reg [7:0] b0, b1, b2, b3;

  initial begin
    repeat (5) @(posedge aclk);
    aresetn <= 1'b1;
    repeat (5) @(posedge aclk);

    fork
      send_beat(32'h3f800000);  // little-endian bytes: 00, 00, 80, 3f
      begin
        recv_byte(b0);
        recv_byte(b1);
        recv_byte(b2);
        recv_byte(b3);
        if ({b3, b2, b1, b0} !== 32'h3f800000) $fatal(1, "Got %02x %02x %02x %02x", b0, b1, b2, b3);
      end
    join

    @(posedge done);
    $display("PASS");
    $finish;
  end
endmodule
