package Lcdc;

import RegIf::*;
import LcdcRegs::*;

typedef struct {
  Bool mcu8080;
  Bool osd;
} LcdcCfg;

interface LcdcPins#(numeric type rgbBits);
  (* always_ready, result = "pclk" *)    method Bit#(1)       pclk;
  (* always_ready, result = "hsync" *)   method Bit#(1)       hsync;
  (* always_ready, result = "vsync" *)   method Bit#(1)       vsync;
  (* always_ready, result = "de" *)      method Bit#(1)       de;
  (* always_ready, result = "rgb" *)     method Bit#(rgbBits) rgb;
  (* always_ready, result = "mcu_csn" *) method Bit#(1)       mcu_csn;
  (* always_ready, result = "mcu_wrn" *) method Bit#(1)       mcu_wrn;
  (* always_ready, result = "mcu_dc" *)  method Bit#(1)       mcu_dc;
endinterface

interface LcdcIfc#(numeric type aw, numeric type dw, numeric type rgbBits);
  interface RegIf#(aw, dw)       regs;
  interface LcdcPins#(rgbBits)   disp;
  (* always_ready *) method Bool irq;
endinterface

module mkLcdc#(LcdcCfg cfg)(LcdcIfc#(aw, dw, rgbBits))
    provisos (Mul#(TDiv#(dw, 8), 8, dw), Add#(_a, 8, aw),
              Add#(_b, 1, dw), Add#(_c, 8, dw), Add#(_d, 24, dw), Add#(_e, 32, dw),
              Add#(_f, rgbBits, 24));

  LcdcRegsIfc#(aw, dw) r <- mkLcdcRegs;

  Reg#(UInt#(10))     hx       <- mkReg(0);
  Reg#(UInt#(10))     vy       <- mkReg(0);
  Reg#(Bit#(1))       pclkR    <- mkReg(0);
  Reg#(Bit#(1))       hsR      <- mkReg(1);
  Reg#(Bit#(1))       vsR      <- mkReg(1);
  Reg#(Bit#(1))       deR      <- mkReg(0);
  Reg#(Bit#(rgbBits)) rgbR     <- mkReg(0);
  Reg#(Bit#(8))       frameCnt <- mkReg(0);

  Reg#(Bool)          mcuBusy  <- mkReg(False);
  Reg#(UInt#(2))      mcuSt    <- mkReg(0);
  Reg#(Bit#(1))       mcuCsnR  <- mkReg(1);
  Reg#(Bit#(1))       mcuWrnR  <- mkReg(1);
  Reg#(Bit#(1))       mcuDcR   <- mkReg(0);

  Reg#(Bool)          vblankEv <- mkReg(False);
  Reg#(Bool)          mcuEv    <- mkReg(False);

  Reg#(Bool)          mcuPend[2] <- mkCReg(2, False);
  Reg#(Bool)          injPend[2] <- mkCReg(2, False);

  rule mark;
    if (r.ctrl_mcu_go_wr && r.ctrl_mcu_go_wr_val == 1) mcuPend[1] <= True;
    if (r.irq_set_wr     && r.irq_set_wr_val     == 1) injPend[1] <= True;
  endrule

  rule show;
    Bit#(8) rbBits = fromInteger(valueOf(rgbBits));
    r.sts_in_active_in(deR);
    r.sts_mcu_busy_in(pack(mcuBusy));
    r.sts_frame_cnt_in(frameCnt);
    if (vblankEv || injPend[0]) r.sts_vblank_set(1);
    if (mcuEv) r.sts_mcu_done_set(1);
    r.arch_id_in(32'h0500_0004);
    r.cap_in({22'b0, rbBits, pack(cfg.osd), pack(cfg.mcu8080)});
    r.version_in(32'h0001_0000);
  endrule

  rule step;
    Bool nVblank = False;
    Bool nMcu    = False;

    if (r.ctrl_en == 0) begin
      hx       <= 0;
      vy       <= 0;
      pclkR    <= 0;
      hsR      <= 1;
      vsR      <= 1;
      deR      <= 0;
      rgbR     <= 0;
      mcuBusy  <= False;
      mcuSt    <= 0;
      mcuCsnR  <= 1;
      mcuWrnR  <= 1;
    end else if (cfg.mcu8080 && r.ctrl_mcu_mode == 1) begin
      deR   <= 0;
      hsR   <= 1;
      vsR   <= 1;
      pclkR <= 0;
      if (!mcuBusy && mcuPend[0]) begin
        mcuBusy <= True;
        mcuSt   <= 1;
        mcuCsnR <= 0;
        mcuWrnR <= 1;
        mcuDcR  <= r.ctrl_mcu_dc;
        rgbR    <= truncate(r.bg_color);
      end else if (mcuBusy) begin
        case (mcuSt)
          1: begin mcuWrnR <= 0; mcuSt <= 2; end
          2: begin mcuWrnR <= 1; mcuSt <= 3; end
          default: begin
            mcuCsnR <= 1;
            mcuBusy <= False;
            mcuSt   <= 0;
            nMcu     = True;
          end
        endcase
      end
    end else begin
      mcuCsnR <= 1;
      mcuWrnR <= 1;
      mcuBusy <= False;
      pclkR   <= ~pclkR;

      UInt#(10) ha  = extend(unpack(r.htiming_hactive));
      UInt#(10) hfp = extend(unpack(r.htiming_hfp));
      UInt#(10) hs  = extend(unpack(r.htiming_hsync));
      UInt#(10) hbp = extend(unpack(r.htiming_hbp));
      UInt#(10) htot = ha + hfp + hs + hbp;

      UInt#(10) va  = extend(unpack(r.vtiming_vactive));
      UInt#(10) vfp = extend(unpack(r.vtiming_vfp));
      UInt#(10) vs  = extend(unpack(r.vtiming_vsync));
      UInt#(10) vbp = extend(unpack(r.vtiming_vbp));
      UInt#(10) vtot = va + vfp + vs + vbp;

      Bool act = (hx < ha) && (vy < va);
      deR <= pack(act);
      hsR <= pack(!((hx >= ha + hfp) && (hx < ha + hfp + hs)));
      vsR <= pack(!((vy >= va + vfp) && (vy < va + vfp + vs)));

      Bool inOsd = cfg.osd && (r.ctrl_osd_en == 1) &&
                   (hx >= extend(unpack(r.osd_rect_x0))) && (hx <= extend(unpack(r.osd_rect_x1))) &&
                   (vy >= extend(unpack(r.osd_rect_y0))) && (vy <= extend(unpack(r.osd_rect_y1)));
      Bit#(24) pix24 = 0;
      if (act) begin
        if (inOsd) pix24 = r.osd_color;
        else if (r.ctrl_tpg_en == 1) begin
          Bit#(8) xb = truncate(pack(hx));
          Bit#(8) yb = truncate(pack(vy));
          pix24 = {xb, yb, (xb ^ yb) | 8'hA5};
        end else begin
          pix24 = r.bg_color;
        end
      end
      rgbR <= truncate(pix24);

      if (hx + 1 >= htot) begin
        hx <= 0;
        if (vy + 1 == va) begin
          nVblank   = True;
          frameCnt <= frameCnt + 1;
        end
        if (vy + 1 >= vtot) vy <= 0;
        else vy <= vy + 1;
      end else begin
        hx <= hx + 1;
      end
    end

    vblankEv   <= nVblank;
    mcuEv      <= nMcu;
    mcuPend[0] <= False;
    injPend[0] <= False;
  endrule

  interface regs = r.regs;

  interface LcdcPins disp;
    method Bit#(1)       pclk    = pclkR;
    method Bit#(1)       hsync   = hsR;
    method Bit#(1)       vsync   = vsR;
    method Bit#(1)       de      = deR;
    method Bit#(rgbBits) rgb     = rgbR;
    method Bit#(1)       mcu_csn = mcuCsnR;
    method Bit#(1)       mcu_wrn = mcuWrnR;
    method Bit#(1)       mcu_dc  = mcuDcR;
  endinterface

  method Bool irq = (r.ctrl_irq_en == 1) && ((r.sts_vblank == 1) || (r.sts_mcu_done == 1));
endmodule

endpackage
