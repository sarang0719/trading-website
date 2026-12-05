import React from "react";
import { PlusCircle, MinusCircle } from "lucide-react";
import { cn } from "@/lib/utils";

interface TradingOrderPanelProps {
  user: any;
  tradeAmount: number;
  setTradeAmount: (n: number) => void;
  autoTradeEnabled: boolean;
  isAdmin: boolean;
  timeframe: string;
  setTimeframe: (tf: string) => void;
  setTradeDuration: (secs: number) => void;
  stableBankDir: "BUY" | "SELL";
  aiVerdict?: "BUY" | "SELL" | "NO TRADE";
  aiConfidence?: number;
  probBuy?: number;
  probSell?: number;
  buyPressurePct?: number;
  sellPressurePct?: number;
  signalSwitchBanner?: { from: "BUY" | "SELL"; to: "BUY" | "SELL"; at: number } | null;
  marketRegime?: string;
  feedMismatchNote?: string;
  prediction: any;
  placeTradePending: boolean;
  handlePlaceTrade: (side: "BUY" | "SELL") => void;
  fmtUsd: (n?: number) => string;
}

export const TradingOrderPanel: React.FC<TradingOrderPanelProps> = ({
  user,
  tradeAmount,
  setTradeAmount,
  autoTradeEnabled,
  isAdmin,
  timeframe,
  setTimeframe,
  setTradeDuration,
  stableBankDir,
  aiVerdict,
  aiConfidence,
  probBuy,
  probSell,
  buyPressurePct,
  sellPressurePct,
  signalSwitchBanner,
  marketRegime,
  feedMismatchNote,
  prediction: _prediction,
  placeTradePending,
  handlePlaceTrade,
  fmtUsd,
}) => {
  const verdict = aiVerdict ?? (stableBankDir === "BUY" ? "BUY" : "SELL");
  const isCall = verdict === "BUY";
  const isPut = verdict === "SELL";
  const isWait = verdict === "NO TRADE";
  return (
    <div className="p-4 border-b border-border/20">
      {/* Amount Input */}
      <div className="mb-4">
        <div className="flex items-center justify-between mb-1.5">
          <label className="text-[11px] font-bold text-muted-foreground uppercase block">
            Investment Amount ($)
          </label>
          <div
            className={cn(
              "text-[10px] font-black px-2 py-0.5 rounded flex items-center gap-1 uppercase tracking-tighter",
              user?.tradeMode === "REAL"
                ? "bg-primary/10 text-primary"
                : "bg-violet-500/10 text-violet-400"
            )}
          >
            {user?.tradeMode ?? "DEMO"}:{" "}
            <span>
              $
              {user?.tradeMode === "REAL"
                ? user?.walletBalance || "0.00"
                : user?.demoBalance || "10000.00"}
            </span>
          </div>
        </div>
        <div className="flex bg-background rounded-xl overflow-hidden border border-border/10 transition-colors focus-within:border-primary/50">
          <button
            disabled={autoTradeEnabled && !isAdmin}
            onClick={() => setTradeAmount(Math.max(1, tradeAmount - 10))}
            className="w-10 hover:bg-white/5 flex items-center justify-center text-muted-foreground disabled:opacity-30 disabled:cursor-not-allowed"
          >
            <MinusCircle className="w-4 h-4" />
          </button>
          <input
            type="number"
            value={tradeAmount}
            disabled={autoTradeEnabled && !isAdmin}
            onChange={(e) => setTradeAmount(Number(e.target.value))}
            className="flex-1 min-w-0 bg-transparent text-center font-bold text-lg outline-none disabled:opacity-60 disabled:cursor-not-allowed"
          />
          <button
            disabled={autoTradeEnabled && !isAdmin}
            onClick={() => setTradeAmount(tradeAmount + 10)}
            className="w-10 hover:bg-white/5 flex items-center justify-center text-muted-foreground disabled:opacity-30 disabled:cursor-not-allowed"
          >
            <PlusCircle className="w-4 h-4" />
          </button>
        </div>
      </div>

      {/* Time / Duration — controls BOTH chart candle timeframe + trade expiry */}
      <div className="mb-5">
        <label className="text-[11px] font-bold text-muted-foreground uppercase mb-1.5 block">
          Candle Timeframe
        </label>
        <div className="grid grid-cols-3 gap-2">
          {[
            { label: "1m", tf: "1m", secs: 60 },
            { label: "5m", tf: "5m", secs: 300 },
            { label: "15m", tf: "15m", secs: 900 },
          ].map((d) => (
            <button
              disabled={autoTradeEnabled && !isAdmin}
              key={d.tf}
              onClick={() => {
                if (autoTradeEnabled && !isAdmin) return;
                setTimeframe(d.tf);
                setTradeDuration(d.secs);
              }}
              className={cn(
                "py-2 rounded-lg text-xs font-bold transition-all border disabled:opacity-50 disabled:cursor-not-allowed",
                timeframe === d.tf
                  ? "bg-primary/20 text-primary border-primary/50 shadow-sm"
                  : "bg-background text-muted-foreground border-transparent hover:bg-white/5"
              )}
            >
              {d.label}
            </button>
          ))}
        </div>
        <p className="text-[9px] text-muted-foreground mt-1.5 px-0.5">
          Chart shows{" "}
          <span className="text-foreground font-semibold">{timeframe}</span>{" "}
          candles · trade closes at next candle
        </p>
      </div>

      {/* Payout Expectation */}
      <div className="flex items-center justify-between px-1 mb-4">
        <span className="text-xs text-muted-foreground font-semibold">
          Payout (85%)
        </span>
        <span className="text-lg font-bold text-emerald-400">
          +{fmtUsd(tradeAmount * 0.85)}
        </span>
      </div>

      {/* CLEAR AI VERDICT STRIP (CONTINUOUS INTRA-CANDLE MONITORING) */}
      <div
        className={cn(
          "mb-3 rounded-xl border px-3 py-2 text-[11px]",
          isCall
            ? "bg-emerald-500/10 border-emerald-500/30 text-emerald-300"
            : isPut
              ? "bg-rose-500/10 border-rose-500/30 text-rose-300"
              : "bg-amber-500/10 border-amber-500/30 text-amber-300"
        )}
      >
        <div className="flex items-center justify-between gap-2 mb-1">
          <span className="inline-flex items-center gap-1.5 text-[9px] font-black uppercase tracking-wider px-1.5 py-0.5 rounded bg-black/30 text-emerald-300">
            <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-ping" />
            LIVE INTRA-CANDLE
          </span>
          {signalSwitchBanner && Date.now() - signalSwitchBanner.at < 25000 && (
            <span className="text-[9px] font-black uppercase px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300 border border-amber-400/30">
              ⚡ SWITCHED: {signalSwitchBanner.from === "BUY" ? "UP" : "DOWN"} →{" "}
              {signalSwitchBanner.to === "BUY" ? "UP" : "DOWN"}
            </span>
          )}
        </div>
        <div className="flex items-center justify-between font-bold">
          <span>
            {isCall
              ? "▲ AI CALL (UP)"
              : isPut
                ? "▼ AI PUT (DOWN)"
                : "⚖️ AI: NO TRADE / WAIT"}
          </span>
          <span className="font-mono">
            {typeof aiConfidence === "number" ? `${aiConfidence.toFixed(1)}%` : "—"}
          </span>
        </div>
        {(typeof probBuy === "number" || typeof probSell === "number" || marketRegime) && (
          <div className="mt-1 flex items-center justify-between text-[10px] opacity-85 font-mono">
            <span>
              UP {typeof probBuy === "number" ? `${probBuy.toFixed(1)}%` : "—"} · DN{" "}
              {typeof probSell === "number" ? `${probSell.toFixed(1)}%` : "—"}
            </span>
            {marketRegime && <span className="uppercase">{marketRegime}</span>}
          </div>
        )}
        {typeof buyPressurePct === "number" && typeof sellPressurePct === "number" && (
          <div className="mt-1.5">
            <div className="flex justify-between text-[9px] font-mono opacity-80 mb-0.5">
              <span>Buy Flow {buyPressurePct.toFixed(0)}%</span>
              <span>Sell Flow {sellPressurePct.toFixed(0)}%</span>
            </div>
            <div className="h-1.5 w-full rounded-full overflow-hidden bg-rose-500/40 flex">
              <div
                className="h-full bg-emerald-400 transition-all duration-300"
                style={{ width: `${Math.min(100, Math.max(0, buyPressurePct))}%` }}
              />
            </div>
          </div>
        )}
        {feedMismatchNote && (
          <div className="mt-1 text-[9px] text-amber-200/80 leading-tight">
            {feedMismatchNote}
          </div>
        )}
      </div>

      {/* BIG UP / DOWN BUTTONS WITH AI RECOMMENDATIONS */}
      <div className="flex flex-col gap-2 relative">
        <button
          disabled={placeTradePending}
          onClick={() => handlePlaceTrade("BUY")}
          className={cn(
            "group relative h-14 rounded-xl font-bold text-white uppercase overflow-hidden transition-all",
            isCall
              ? "bg-[#0eb977] hover:bg-[#12c481] shadow-[0_0_25px_rgba(16,185,129,0.4)] ring-2 ring-emerald-400 ring-offset-2 ring-offset-background"
              : isWait
                ? "bg-[#0eb977]/80 hover:bg-[#0eb977]"
                : "bg-[#0eb977]/60 hover:bg-[#0eb977] opacity-80"
          )}
        >
          <div className="flex items-center justify-between px-6 z-10 relative">
            <div className="flex flex-col items-start">
              <span className="text-lg flex items-center gap-2">
                Up
                {isCall && (
                  <span className="text-[9px] bg-black/50 px-2 py-0.5 rounded-full text-emerald-300 font-black border border-emerald-400/50 flex items-center gap-1 animate-pulse">
                    🔥 AI CALL (UP)
                  </span>
                )}
              </span>
            </div>
            <div className="flex flex-col items-end">
              <span className="text-sm font-black">+{fmtUsd(tradeAmount * 1.85)}</span>
            </div>
          </div>
        </button>

        <button
          disabled={placeTradePending}
          onClick={() => handlePlaceTrade("SELL")}
          className={cn(
            "group relative h-14 rounded-xl font-bold text-white uppercase overflow-hidden transition-all",
            isPut
              ? "bg-[#f43f5e] hover:bg-[#fb4b68] shadow-[0_0_25px_rgba(244,63,94,0.4)] ring-2 ring-rose-400 ring-offset-2 ring-offset-background"
              : isWait
                ? "bg-[#f43f5e]/80 hover:bg-[#f43f5e]"
                : "bg-[#f43f5e]/60 hover:bg-[#f43f5e] opacity-80"
          )}
        >
          <div className="flex items-center justify-between px-6 z-10 relative">
            <div className="flex flex-col items-start">
              <span className="text-lg flex items-center gap-2">
                Down
                {isPut && (
                  <span className="text-[9px] bg-black/50 px-2 py-0.5 rounded-full text-rose-300 font-black border border-rose-400/50 flex items-center gap-1 animate-pulse">
                    ⚡ AI PUT (DOWN)
                  </span>
                )}
              </span>
            </div>
            <div className="flex flex-col items-end">
              <span className="text-sm font-black">+{fmtUsd(tradeAmount * 1.85)}</span>
            </div>
          </div>
        </button>
      </div>
    </div>
  );
};

export default TradingOrderPanel;
