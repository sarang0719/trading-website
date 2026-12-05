import { useEffect, useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import {
  Activity,
  AlertTriangle,
  BarChart3,
  BrainCircuit,
  CheckCircle2,
  Clock,
  Cpu,
  Play,
  RefreshCw,
  ShieldCheck,
  TrendingDown,
  TrendingUp,
} from "lucide-react";

type SupportedSymbol = "BTCUSDT" | "XAUUSD";
type SupportedTf = "1m" | "5m" | "15m" | "1h";

function fmtPx(val: number | null | undefined, sym: SupportedSymbol): string {
  if (val === null || val === undefined || Number.isNaN(val)) return "Unavailable";
  return val.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: sym === "XAUUSD" ? 2 : 2,
  });
}

function fmtPct(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(val)) return "—";
  return `${(val * 100).toFixed(1)}%`;
}

export default function HybridAiV2Panel({ initialSymbol = "BTCUSDT" }: { initialSymbol?: SupportedSymbol }) {
  const [symbol, setSymbol] = useState<SupportedSymbol>(initialSymbol);
  const [timeframe, setTimeframe] = useState<SupportedTf>("1m");
  const [latestSignal, setLatestSignal] = useState<any>(null);
  const [latestBacktest, setLatestBacktest] = useState<any>(null);
  const queryClient = useQueryClient();

  const marketStatusQuery = useQuery({
    queryKey: ["/api/v2/market/status"],
    queryFn: async () => {
      const r = await fetch("/api/v2/market/status");
      if (!r.ok) throw new Error("Failed to load market status");
      return r.json();
    },
    refetchInterval: 10000,
  });

  const btcQuoteQuery = useQuery({
    queryKey: ["/api/v2/market/latest", "BTCUSDT"],
    queryFn: async () => {
      const r = await fetch("/api/v2/market/latest?symbol=BTCUSDT");
      return r.json();
    },
    refetchInterval: 4000,
  });

  const xauQuoteQuery = useQuery({
    queryKey: ["/api/v2/market/latest", "XAUUSD"],
    queryFn: async () => {
      const r = await fetch("/api/v2/market/latest?symbol=XAUUSD");
      return r.json();
    },
    refetchInterval: 4000,
  });

  const latestPredQuery = useQuery({
    queryKey: ["/api/v2/prediction/latest", symbol, timeframe],
    queryFn: async () => {
      const r = await fetch(`/api/v2/prediction/latest?symbol=${symbol}&timeframe=${timeframe}`);
      return r.json();
    },
    refetchInterval: 10000,
  });

  const modelMetricsQuery = useQuery({
    queryKey: ["/api/v2/models/metrics", symbol],
    queryFn: async () => {
      const r = await fetch(`/api/v2/models/metrics?symbol=${symbol}`);
      return r.json();
    },
  });

  const paperPerfQuery = useQuery({
    queryKey: ["/api/v2/paper-trading/performance"],
    queryFn: async () => {
      const r = await fetch("/api/v2/paper-trading/performance");
      return r.json();
    },
    refetchInterval: 15000,
  });

  const paperSignalsQuery = useQuery({
    queryKey: ["/api/v2/paper-trading/signals"],
    queryFn: async () => {
      const r = await fetch("/api/v2/paper-trading/signals?limit=8");
      return r.json();
    },
    refetchInterval: 15000,
  });

  const backtestResultsQuery = useQuery({
    queryKey: ["/api/v2/backtest/results", symbol],
    queryFn: async () => {
      const r = await fetch(`/api/v2/backtest/results?symbol=${symbol}`);
      return r.json();
    },
  });

  useEffect(() => {
    if (latestPredQuery.data) {
      setLatestSignal(latestPredQuery.data);
    }
  }, [latestPredQuery.data]);

  // Listen to WebSocket real-time prediction_signal updates
  useEffect(() => {
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    let ws: WebSocket | null = null;
    try {
      ws = new WebSocket(`${proto}//${window.location.host}/ws`);
      ws.onopen = () => {
        ws?.send(JSON.stringify({ type: "subscribe", symbols: ["BTCUSDT", "XAUUSD"] }));
      };
      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          if (msg.type === "prediction_signal" && msg.data?.symbol === symbol && msg.data?.timeframe === timeframe) {
            setLatestSignal(msg.data);
          }
        } catch {}
      };
    } catch {}
    return () => {
      try { ws?.close(); } catch {}
    };
  }, [symbol, timeframe]);

  const generateMutation = useMutation({
    mutationFn: async () => {
      const r = await fetch("/api/v2/prediction/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ symbol, timeframe, record_paper_trade: true }),
      });
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || data.message || "Prediction generation failed");
      return data;
    },
    onSuccess: (data) => {
      setLatestSignal(data);
      queryClient.invalidateQueries({ queryKey: ["/api/v2/paper-trading/signals"] });
      queryClient.invalidateQueries({ queryKey: ["/api/v2/paper-trading/performance"] });
    },
  });

  const backtestMutation = useMutation({
    mutationFn: async () => {
      const r = await fetch("/api/v2/backtest/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ symbol, timeframe, limit: 1500 }),
      });
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || data.message || "Backtest failed");
      return data;
    },
    onSuccess: (data) => {
      setLatestBacktest(data);
      queryClient.invalidateQueries({ queryKey: ["/api/v2/backtest/results", symbol] });
    },
  });

  const sig = latestSignal?.signal || "NO TRADE";
  const probs = latestSignal?.probabilities || { buy: 0, sell: 0, no_trade: 1 };
  const models = latestSignal?.models || {};
  const latestRun = modelMetricsQuery.data?.runs?.[0];
  const testMetrics = latestRun?.test_metrics;
  const btToShow = latestBacktest || backtestResultsQuery.data?.results?.[0];
  const paperSummary = paperPerfQuery.data;

  return (
    <div className="glass rounded-3xl border border-border/60 p-5 sm:p-6 shadow-luxe space-y-6">
      {/* Header + Safety Badge */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 border-b border-border/30 pb-4">
        <div>
          <div className="flex items-center gap-2.5 flex-wrap">
            <BrainCircuit className="w-5 h-5 text-primary" />
            <h2 className="text-lg font-bold tracking-tight">HTC Hybrid AI Engine V2</h2>
            <span className="text-[10px] font-bold uppercase tracking-widest px-2.5 py-0.5 rounded-full bg-emerald-500/15 text-emerald-400 border border-emerald-500/30 flex items-center gap-1">
              <ShieldCheck className="w-3 h-3" /> Manual & Paper Only (Auto-Real Disabled)
            </span>
          </div>
          <p className="text-xs text-muted-foreground mt-1">
            XGBoost + LightGBM + PyTorch BiLSTM calibrated ensemble with triple-barrier cost-aware filtering.
          </p>
        </div>

        {/* Symbol & Timeframe Controls */}
        <div className="flex items-center flex-wrap gap-2">
          {(["BTCUSDT", "XAUUSD"] as SupportedSymbol[]).map((s) => (
            <Button
              key={s}
              size="sm"
              variant={symbol === s ? "default" : "outline"}
              onClick={() => setSymbol(s)}
              className="rounded-xl font-bold text-xs"
            >
              {s}
            </Button>
          ))}
          <div className="h-5 w-px bg-border/50 mx-1" />
          {(["1m", "5m", "15m", "1h"] as SupportedTf[]).map((tf) => (
            <Button
              key={tf}
              size="sm"
              variant={timeframe === tf ? "secondary" : "ghost"}
              onClick={() => setTimeframe(tf)}
              className={cn("rounded-xl font-mono text-xs px-2.5", timeframe === tf && "border border-primary/40 text-primary")}
            >
              {tf}
            </Button>
          ))}
        </div>
      </div>

      {/* Live Quotes & Data Source Status */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {[
          { sym: "BTCUSDT" as SupportedSymbol, q: btcQuoteQuery.data, st: marketStatusQuery.data?.markets?.BTCUSDT, label: "Binance BTCUSDT" },
          { sym: "XAUUSD" as SupportedSymbol, q: xauQuoteQuery.data, st: marketStatusQuery.data?.markets?.XAUUSD, label: "MT5 Broker XAUUSD" },
        ].map(({ sym, q, st, label }) => {
          const status = q?.status || st?.status || "UNAVAILABLE";
          const isLive = status === "LIVE";
          return (
            <div key={sym} className="bg-background/50 border border-border/40 rounded-2xl p-4 flex flex-col gap-2">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <span className="font-bold text-sm">{sym}</span>
                  <span className="text-[11px] text-muted-foreground">({label})</span>
                </div>
                <span
                  className={cn(
                    "text-[10px] font-bold px-2 py-0.5 rounded-full uppercase",
                    isLive ? "bg-emerald-500/15 text-emerald-400" : "bg-amber-500/15 text-amber-400",
                  )}
                >
                  {status}
                </span>
              </div>
              <div className="grid grid-cols-3 gap-2 text-xs font-mono">
                <div>
                  <div className="text-[10px] text-muted-foreground uppercase">Bid</div>
                  <div className="font-bold">{fmtPx(q?.bid, sym)}</div>
                </div>
                <div>
                  <div className="text-[10px] text-muted-foreground uppercase">Ask</div>
                  <div className="font-bold">{fmtPx(q?.ask, sym)}</div>
                </div>
                <div>
                  <div className="text-[10px] text-muted-foreground uppercase">Spread</div>
                  <div className="font-bold">{q?.spread != null ? q.spread : "Unavailable"}</div>
                </div>
              </div>
              <div className="text-[10px] text-muted-foreground flex items-center justify-between">
                <span>Timestamp: {q?.timestamp ? new Date(q.timestamp).toLocaleTimeString() : "—"}</span>
                {!isLive && q?.detail && <span className="text-amber-400 truncate max-w-[230px]">{q.detail}</span>}
              </div>
            </div>
          );
        })}
      </div>

      {/* Action Buttons + Ensemble Prediction Output */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <div className="lg:col-span-2 bg-background/50 border border-border/40 rounded-2xl p-4 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-[10px] uppercase tracking-widest text-muted-foreground">
                Selected Ensemble Output · {symbol} ({timeframe})
              </div>
              <div className="flex items-center gap-3 mt-1">
                <span
                  className={cn(
                    "text-2xl font-black tracking-tight flex items-center gap-1.5",
                    sig === "BUY" ? "text-emerald-400" : sig === "SELL" ? "text-rose-400" : "text-muted-foreground",
                  )}
                >
                  {sig === "BUY" && <TrendingUp className="w-6 h-6" />}
                  {sig === "SELL" && <TrendingDown className="w-6 h-6" />}
                  {sig}
                </span>
                {latestSignal?.market_regime && (
                  <span className="text-[11px] font-mono px-2.5 py-0.5 rounded-lg bg-secondary/60 border border-border/40">
                    Regime: {latestSignal.market_regime}
                  </span>
                )}
              </div>
            </div>

            <div className="flex items-center gap-2">
              <Button
                size="sm"
                onClick={() => generateMutation.mutate()}
                disabled={generateMutation.isPending}
                className="rounded-xl gap-1.5"
              >
                <RefreshCw className={cn("w-3.5 h-3.5", generateMutation.isPending && "animate-spin")} />
                Generate Signal
              </Button>
              <Button
                size="sm"
                variant="outline"
                onClick={() => backtestMutation.mutate()}
                disabled={backtestMutation.isPending}
                className="rounded-xl gap-1.5"
              >
                <Play className="w-3.5 h-3.5" />
                Run Backtest
              </Button>
            </div>
          </div>

          {generateMutation.isError && (
            <div className="text-xs text-amber-400 bg-amber-500/10 border border-amber-500/30 rounded-xl p-2.5 flex items-center gap-2">
              <AlertTriangle className="w-4 h-4 shrink-0" />
              <span>{(generateMutation.error as Error).message}</span>
            </div>
          )}

          {/* Calibrated Probabilities + Trade Levels */}
          <div className="grid grid-cols-3 sm:grid-cols-6 gap-2 text-xs">
            <div className="bg-card/60 rounded-xl p-2.5 border border-border/30">
              <div className="text-[10px] text-muted-foreground">BUY Prob</div>
              <div className="font-mono font-bold text-emerald-400">{fmtPct(probs.buy)}</div>
            </div>
            <div className="bg-card/60 rounded-xl p-2.5 border border-border/30">
              <div className="text-[10px] text-muted-foreground">SELL Prob</div>
              <div className="font-mono font-bold text-rose-400">{fmtPct(probs.sell)}</div>
            </div>
            <div className="bg-card/60 rounded-xl p-2.5 border border-border/30">
              <div className="text-[10px] text-muted-foreground">NO TRADE</div>
              <div className="font-mono font-bold">{fmtPct(probs.no_trade)}</div>
            </div>
            <div className="bg-card/60 rounded-xl p-2.5 border border-border/30">
              <div className="text-[10px] text-muted-foreground">Entry</div>
              <div className="font-mono font-bold">{latestSignal?.entry_price ?? "—"}</div>
            </div>
            <div className="bg-card/60 rounded-xl p-2.5 border border-border/30">
              <div className="text-[10px] text-muted-foreground">Stop Loss</div>
              <div className="font-mono font-bold text-rose-400">{latestSignal?.stop_loss ?? "—"}</div>
            </div>
            <div className="bg-card/60 rounded-xl p-2.5 border border-border/30">
              <div className="text-[10px] text-muted-foreground">Take Profit</div>
              <div className="font-mono font-bold text-emerald-400">{latestSignal?.take_profit ?? "—"}</div>
            </div>
          </div>

          {/* Individual Model Breakdown */}
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
            {(["xgboost", "lightgbm", "bilstm"] as const).map((mKey) => {
              const m = models[mKey];
              return (
                <div key={mKey} className="bg-card/40 rounded-xl p-3 border border-border/30 text-xs">
                  <div className="flex items-center justify-between mb-1">
                    <span className="font-bold uppercase tracking-wider text-[10px] text-muted-foreground flex items-center gap-1">
                      <Cpu className="w-3 h-3" /> {mKey}
                    </span>
                    <span className="font-bold">{m?.signal || "—"}</span>
                  </div>
                  {m?.probabilities ? (
                    <div className="text-[11px] font-mono text-muted-foreground">
                      B: {fmtPct(m.probabilities.buy)} · S: {fmtPct(m.probabilities.sell)} · NT: {fmtPct(m.probabilities.no_trade)}
                    </div>
                  ) : (
                    <div className="text-[11px] text-muted-foreground">Awaiting signal</div>
                  )}
                </div>
              );
            })}
          </div>

          {/* Explanation Reasons */}
          {Array.isArray(latestSignal?.reason) && latestSignal.reason.length > 0 && (
            <div className="text-xs text-muted-foreground space-y-1 pt-1">
              {latestSignal.reason.map((r: string, idx: number) => (
                <div key={idx} className="flex items-center gap-1.5">
                  <CheckCircle2 className="w-3.5 h-3.5 text-primary shrink-0" />
                  <span>{r}</span>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Model Performance, Backtest & Paper Trading Summary */}
        <div className="bg-background/50 border border-border/40 rounded-2xl p-4 space-y-4 text-xs">
          <div>
            <div className="font-bold uppercase tracking-wider text-[10px] text-muted-foreground mb-2 flex items-center gap-1.5">
              <BarChart3 className="w-3.5 h-3.5 text-primary" /> Untouched Test Performance ({symbol})
            </div>
            {testMetrics ? (
              <div className="grid grid-cols-2 gap-2 font-mono">
                <div>Overall Acc: <span className="font-bold">{fmtPct(testMetrics.overall_directional_accuracy)}</span></div>
                <div>Selected Acc: <span className="font-bold text-emerald-400">{fmtPct(testMetrics.selected_signal_accuracy)}</span></div>
                <div>Coverage: <span className="font-bold">{fmtPct(testMetrics.signal_coverage)}</span></div>
                <div>Profit Factor: <span className="font-bold">{testMetrics.profit_factor}</span></div>
                <div>Net Profit: <span className="font-bold">${testMetrics.net_profit_after_costs}</span></div>
                <div>Max DD: <span className="font-bold text-rose-400">{fmtPct(testMetrics.max_drawdown)}</span></div>
              </div>
            ) : (
              <div className="text-muted-foreground">No V2 training run recorded yet for {symbol}.</div>
            )}
          </div>

          <div className="border-t border-border/30 pt-3">
            <div className="font-bold uppercase tracking-wider text-[10px] text-muted-foreground mb-2 flex items-center gap-1.5">
              <Activity className="w-3.5 h-3.5 text-primary" /> Backtest Stats
            </div>
            {btToShow?.metrics ? (
              <div className="grid grid-cols-2 gap-2 font-mono">
                <div>Trades: <span className="font-bold">{btToShow.metrics.total_trades}</span></div>
                <div>Win Rate: <span className="font-bold">{fmtPct(btToShow.metrics.win_rate)}</span></div>
                <div>PF: <span className="font-bold">{btToShow.metrics.profit_factor}</span></div>
                <div>Sharpe: <span className="font-bold">{btToShow.metrics.sharpe_ratio}</span></div>
                <div>Net PnL: <span className="font-bold">${btToShow.metrics.net_profit}</span></div>
                <div>Max DD: <span className="font-bold text-rose-400">{fmtPct(btToShow.metrics.max_drawdown)}</span></div>
              </div>
            ) : (
              <div className="text-muted-foreground">Click &quot;Run Backtest&quot; to evaluate chronologically after costs.</div>
            )}
          </div>

          <div className="border-t border-border/30 pt-3">
            <div className="font-bold uppercase tracking-wider text-[10px] text-muted-foreground mb-2 flex items-center gap-1.5">
              <Clock className="w-3.5 h-3.5 text-primary" /> Live Paper Trading
            </div>
            {paperSummary ? (
              <div className="grid grid-cols-2 gap-2 font-mono">
                <div>Equity: <span className="font-bold">${paperSummary.current_equity}</span></div>
                <div>Realized: <span className="font-bold">${paperSummary.realized_pnl}</span></div>
                <div>Closed: <span className="font-bold">{paperSummary.total_closed_trades}</span></div>
                <div>Signals: <span className="font-bold">{paperSignalsQuery.data?.signals?.length ?? 0}</span></div>
              </div>
            ) : (
              <div className="text-muted-foreground">Paper trading idle.</div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

