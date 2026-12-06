"""lcdc 的行为测试台：RGBHV 时序计数、彩条 TPG、OSD 硬件叠加、8080 MCU 写脉冲与特性门控、IRQ_SET。"""
import json
import pathlib
import sys

out = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else ".")
out.mkdir(parents=True, exist_ok=True)
cfg = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
label = cfg.get("label", "")
k = cfg.get("knobs", {})
rb = int(k.get("rgbBits", 16))
mcu = bool(k.get("mcu8080", True))
osd = bool(k.get("osd", True))
cap_val = (rb << 2) | (int(osd) << 1) | int(mcu)
mask_rgb = (1 << rb) - 1
bg_val = 0x123456 & mask_rgb
osd_val = 0xABCDEF & mask_rgb

osd_seq = ""
if osd:
    osd_seq = f'''
    // 3. Hardware OSD overlay box check: [1..2, 1..1] -> osd_color
    wr(8'h00, 32'h0000_0000);
    wr(8'h18, 32'h0003_0000);
    wr(8'h0C, 32'h0012_3456);
    wr(8'h10, 32'h0101_0201); // x0=1, x1=2, y0=1, y1=1
    wr(8'h14, 32'h00AB_CDEF);
    action osdHits <= 0; bgHits <= 0; endaction
    wr(8'h00, 32'h0000_000B); // en=1, irq_en=1, osd_en=1
    rd(8'h18);
    while ((rv & 32'h10000) == 0) action
      rd(8'h18);
    endaction
    chk("osd_hits", zeroExtend(pack(osdHits)), 2);
    chk("bg_hits", zeroExtend(pack(bgHits)), 10);
    '''

if mcu:
    mcu_seq = f'''
    // 4. 8080 MCU write FSM check
    wr(8'h00, 32'h0000_0000);
    wr(8'h18, 32'h0003_0000);
    wr(8'h0C, 32'h0055_AA33);
    action wrPulses <= 0; endaction
    wr(8'h00, 32'h0000_0073); // mcu_go=1, mcu_dc=1, mcu_mode=1, irq_en=1, en=1
    rd(8'h18);
    while ((rv & 32'h20000) == 0) action
      rd(8'h18);
    endaction
    chk("mcu_wr_pulses", zeroExtend(pack(wrPulses)), 1);
    chk("mcu_rgb", zeroExtend(lastMcuRgb), 32'h{0x55AA33 & mask_rgb:08X});
    chk("mcu_dc_pin", zeroExtend(lastMcuDc), 1);
    '''
else:
    mcu_seq = '''
    // 4. mcu8080=False hardware gating check
    wr(8'h00, 32'h0000_0000);
    wr(8'h18, 32'h0003_0000);
    action wrPulses <= 0; endaction
    wr(8'h00, 32'h0000_0073);
    delay(10);
    rd(8'h18);
    chk("mcu_gated_pulses", zeroExtend(pack(wrPulses)), 0);
    chk("mcu_gated_done", (rv >> 17) & 1, 0);
    '''

txt = f'''package Lcdc{label}Tb;

import StmtFSM::*;
import RegIf::*;
import Lcdc::*;

(* synthesize *)
module mkLcdc{label}Tb(Empty);
  LcdcIfc#(8, 32, {rb}) dut <- mkLcdc(LcdcCfg {{
    mcu8080: {str(mcu).title()},
    osd: {str(osd).title()}
  }});

  Reg#(UInt#(16)) deCnt     <- mkReg(0);
  Reg#(UInt#(16)) hsPulses  <- mkReg(0);
  Reg#(UInt#(16)) vsPulses  <- mkReg(0);
  Reg#(Bit#(1))   prevHs    <- mkReg(1);
  Reg#(Bit#(1))   prevVs    <- mkReg(1);
  Reg#(Bit#(1))   prevWrn   <- mkReg(1);
  Reg#(UInt#(16)) wrPulses  <- mkReg(0);
  Reg#(Bit#({rb})) lastMcuRgb <- mkReg(0);
  Reg#(Bit#(1))   lastMcuDc <- mkReg(0);
  Reg#(UInt#(16)) osdHits   <- mkReg(0);
  Reg#(UInt#(16)) bgHits    <- mkReg(0);
  Reg#(Bit#(32))  tpgSum    <- mkReg(0);

  rule mon;
    if (dut.disp.de == 1) begin
      deCnt <= deCnt + 1;
      tpgSum <= tpgSum + zeroExtend(dut.disp.rgb);
      if (dut.disp.rgb == {rb}'h{osd_val:X}) osdHits <= osdHits + 1;
      if (dut.disp.rgb == {rb}'h{bg_val:X})  bgHits  <= bgHits + 1;
    end
    if (prevHs == 1 && dut.disp.hsync == 0) hsPulses <= hsPulses + 1;
    if (prevVs == 1 && dut.disp.vsync == 0) vsPulses <= vsPulses + 1;
    if (prevWrn == 1 && dut.disp.mcu_wrn == 0 && dut.disp.mcu_csn == 0) begin
      wrPulses   <= wrPulses + 1;
      lastMcuRgb <= dut.disp.rgb;
      lastMcuDc  <= dut.disp.mcu_dc;
    end
    prevHs  <= dut.disp.hsync;
    prevVs  <= dut.disp.vsync;
    prevWrn <= dut.disp.mcu_wrn;
  endrule

  Reg#(Bit#(32)) rv  <- mkReg(0);
  Reg#(Bool)     bad <- mkReg(False);
  Reg#(Bit#(32)) cyc <- mkReg(0);

  function Action wr(Bit#(8) a, Bit#(32) v) = action
    let _ <- dut.regs.access(RegReq {{ addr: a, write: True, wdata: v, wstrb: 4'hF }});
  endaction;
  function Action rd(Bit#(8) a) = action
    let x <- dut.regs.access(RegReq {{ addr: a, write: False, wdata: 0, wstrb: 4'hF }});
    rv <= x.rdata;
  endaction;
  function Action chk(String what, Bit#(32) got, Bit#(32) want) = action
    if (got != want) begin
      $display("FAIL %s: got %08h want %08h", what, got, want);
      bad <= True;
    end
  endaction;

  Stmt test = seq
    rd(8'hF4); chk("arch_id", rv, 32'h0500_0004);
    rd(8'hF8); chk("cap", rv, 32'h{cap_val:08X});
    rd(8'hFC); chk("version", rv, 32'h0001_0000);

    // 1. RGBHV exact timing: 4x3 active, hfp=1/hsync=2/hbp=1, vfp=1/vsync=1/vbp=1
    wr(8'h04, 32'h0102_0104);
    wr(8'h08, 32'h0101_0103);
    wr(8'h0C, 32'h0012_3456);
    action deCnt <= 0; hsPulses <= 0; vsPulses <= 0; endaction
    wr(8'h00, 32'h0000_0003); // en=1, irq_en=1
    rd(8'h18);
    while ((rv & 32'h10000) == 0) action
      rd(8'h18);
    endaction
    delay(21); // finish vbp hsync without wrapping into frame 2 active
    wr(8'h00, 32'h0000_0000);
    chk("de_cnt", zeroExtend(pack(deCnt)), 12);
    chk("hs_pulses", zeroExtend(pack(hsPulses)), 6);
    chk("vs_pulses", zeroExtend(pack(vsPulses)), 1);

    // 2. Color-bar TPG variation check
    wr(8'h18, 32'h0003_0000);
    tpgSum <= 0;
    wr(8'h00, 32'h0000_0007); // tpg_en=1
    rd(8'h18);
    while ((rv & 32'h10000) == 0) action
      rd(8'h18);
    endaction
    chk("tpg_nonzero", zeroExtend(pack(tpgSum != 0)), 1);
{osd_seq}{mcu_seq}
    // 5. IRQ_SET + irq_en=0 masking
    wr(8'h00, 32'h0000_0000);
    wr(8'h18, 32'h0003_0000);
    chk("irq low", zeroExtend(pack(dut.irq)), 0);
    wr(8'h1C, 1);
    delay(1);
    chk("irq masked", zeroExtend(pack(dut.irq)), 0);
    wr(8'h00, 32'h0000_0002);
    chk("irq high", zeroExtend(pack(dut.irq)), 1);
    wr(8'h18, 32'h0003_0000);
    chk("irq cleared", zeroExtend(pack(dut.irq)), 0);
  endseq;

  FSM fsm <- mkFSM(test);
  Reg#(Bool) started <- mkReg(False);

  rule go (!started);
    started <= True;
    fsm.start;
  endrule

  rule tick;
    cyc <= cyc + 1;
    if (cyc > 200000) begin
      $display("TIMEOUT");
      $finish(1);
    end
  endrule

  rule fin (started && fsm.done);
    if (bad) $display("FAILED");
    else $display("PASS lcdc rb={rb} mcu={mcu} osd={osd}");
    $finish(bad ? 1 : 0);
  endrule
endmodule

endpackage
'''
(out / f"Lcdc{label}Tb.bsv").write_text(txt, encoding="utf-8")
print(f"  lcdc 行为测试台就位：rb={rb} mcu={mcu} osd={osd}")
