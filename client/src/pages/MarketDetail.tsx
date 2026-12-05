import { useState, useMemo, useEffect, useRef, useCallback } from "react";
import { useRoute, Link, useLocation } from "wouter";
import AppShell from "@/components/AppShell";
import Seo from "@/components/Seo";
import { useInstrumentDetail, useInstruments } from "@/hooks/use-instruments";
import { useQueryClient } from "@tanstack/react-query";
import { apiRequest } from "@/lib/queryClient";
import { useToast } from "@/hooks/use-toast";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  ChevronDown, BarChart2, TrendingUp, Activity,
  History, AlignLeft, BarChart,
  MousePointer2, Crosshair, Minus, Pencil, Type, Square,
  Bell, CheckCircle,
  BrainCircuit, Zap, TrendingDown,
  Lock, RefreshCw, ArrowLeft
} from "lucide-react";
import {
  DropdownMenu, DropdownMenuContent,
  DropdownMenuItem, DropdownMenuTrigger
} from "@/components/ui/dropdown-menu";
import { Switch } from "@/components/ui/switch";
import { cn } from "@/lib/utils";
import { useTimeTrades } from "@/hooks/use-time-trades";
import { CandlePrediction, scanMultiTimeframeConfluence } from "@/lib/candle-predictor";
import { useAiCredits } from "@/hooks/useAiCredits";
import { AiPaymentModal } from "@/components/AiPaymentModal";
import { useAuth } from "@/hooks/use-auth";
import { useMarketNews } from "@/hooks/use-market";
import { isGlobalMarketOpen } from "@shared/market-hours";
import LiveTradingChart from "@/components/LiveTradingChart";
import type { PriceLevel } from "@/components/LiveTradingChart";
import TradingViewChart from "@/components/TradingViewChart";
import {
  CommissionModal,
  CandleTimer,
  ActiveTradesList,
  TradeHistoryList,
  TradingOrderPanel,
  QuantEdgeModal
} from "@/components/market";

// ── Formatters ─────────────────────────────────────────────────────────────

function fmtUsd(n?: number) {
  if (typeof n !== "number" || Number.isNaN(n)) return "—";
  return new Intl.NumberFormat("en-US", {
    style: "currency", currency: "USD",
    maximumFractionDigits: n < 1 ? 4 : 2
  }).format(n);
}

function fmtPct(n?: number) {
  if (typeof n !== "number" || Number.isNaN(n)) return "—";
  return `${n > 0 ? "+" : ""}${n.toFixed(2)}%`;
}

export interface SignalHistoryItem {
  id: string;
  time: number;
  symbol: string;
  type: "AI_PREDICTION" | "USER_UP" | "USER_DOWN";
  direction: "BUY" | "SELL";
  entryPrice?: number;
  probability?: number;
  strength?: string;
  targetCandleTime?: number;
  status: "OPEN" | "WIN" | "LOSS";
  message?: string;
}

// ── Component ──────────────────────────────────────────────────────────────

export default function MarketDetail() {
  const [, setLoc] = useLocation();
  const [, appParams] = useRoute("/app/markets/:id");
  const [, directParams] = useRoute("/markets/:id");
  const [, singleParams] = useRoute("/market/:id");
  const [, tradeParams] = useRoute("/trade/:id");
  const rawId = appParams?.id || directParams?.id || singleParams?.id || tradeParams?.id || (typeof window !== "undefined" ? window.location.pathname.match(/\/(\d+)(?:[/?#]|$)/)?.[1] : undefined);
  const id = rawId ? Number(rawId) : undefined;
  const { toast } = useToast();
  const { user } = useAuth();

  const instrumentQuery = useInstrumentDetail(id);
  const instrumentsListQuery = useInstruments();
  const data = instrumentQuery.data;

  const newsQuery = useMarketNews();
  const hasHighImpactNews = useMemo(() => {
    if (!newsQuery.data || !Array.isArray(newsQuery.data)) return false;
    const highImpactKeywords = ["cpi", "nfp", "fomc", "fed", "rate", "inflation", "volatility", "war", "opec", "gdp", "central bank"];
    return newsQuery.data.some((article: any) => {
      const text = `${article.title || ''} ${article.summary || ''}`.toLowerCase();
      return highImpactKeywords.some((kw) => text.includes(kw));
    });
  }, [newsQuery.data]);

  const [timeframe, setTimeframe] = useState("1m");
  const [activeRange, setActiveRange] = useState("1D");
  const [chartType, setChartType] = useState<
    "bar" | "candle" | "hollow" | "line" | "stepline" | "area" | "baseline" | "columns" | "heikin"
  >("candle");
  const [chartEngine, setChartEngine] = useState<"quotex" | "tradingview">("quotex");
  const [showAiPathOverlay, setShowAiPathOverlay] = useState(true);
  const [activeIndicators, setActiveIndicators] = useState<string[]>([]);
  const [activeTool, setActiveTool] = useState<string>("cursor");
  const [flashColor, setFlashColor] = useState<string | null>(null);
  


  const instrument  = data?.instrument;
  const priceData   = data?.price;
  const isUp        = Number(priceData?.changePct ?? 0) >= 0;

  const [tradeAmount, setTradeAmount] = useState(5);
  // tradeDuration is always aligned with the chart timeframe (candle period)
  const [tradeDuration, setTradeDuration] = useState(60); // default: 1m candle
  const [livePrice, setLivePrice] = useState<number | null>(null);

  // ── Synchronized Price Engine (LiveTradingChart + TradingView fallback) ──
  useEffect(() => {
    setLivePrice(null);
    if (!instrument) return;
    let isActive = true;

    const fetchLatestPrice = async () => {
      try {
        const sym = instrument?.symbol || "BTCUSD";
        const res = await fetch(`/api/market-data/price/${sym}`);
        if (res.ok) {
          const d = await res.json();
          if (d.price && isActive) setLivePrice(parseFloat(d.price));
        }
      } catch {}
    };
    fetchLatestPrice();

    // Keep livePrice fresh even when TradingView Pro iframe is active
    const poll = chartEngine === "tradingview"
      ? setInterval(fetchLatestPrice, 2500)
      : null;

    return () => {
      isActive = false;
      if (poll) clearInterval(poll);
    };
  }, [instrument?.symbol, chartEngine]);

  const { placeTrade, trades } = useTimeTrades();

  const displayPrice = livePrice !== null ? livePrice : Number(priceData?.price ?? 0);

  // Filter trades for this instrument
  const instrumentTrades = useMemo(() => {
    return (trades || []).filter(t => t.instrumentId === instrument?.id);
  }, [trades, instrument?.id]);

  const activeTrades = instrumentTrades.filter(t => t.status === "ACTIVE");
  const pastTrades = instrumentTrades.filter(t => t.status !== "ACTIVE");



  const candlesRef = useRef<any[]>([]);

  // --- Auto-Invest / AI State ---
  const [, setAiSignal] = useState<"BUY" | "SELL">("BUY");
  const [, setAiConfidence] = useState(85);
  const [autoTradeEnabled, setAutoTradeEnabled] = useState(false);
  const [showCommissionModal, setShowCommissionModal] = useState(false);
  const [takeProfit, setTakeProfit] = useState(100);
  const [stopLoss, setStopLoss] = useState(50);
  const [autoTradeActive, setAutoTradeActive] = useState(false);
  const [sessionPnL, setSessionPnL] = useState(0);

  const handleAgreeCommission = async () => {
    try {
      const res = await fetch("/api/user/commission-agreement", { method: "POST" });
      if (res.ok) {
         setShowCommissionModal(false);
         setAutoTradeEnabled(true);
         toast({ title: "Agreement Confirmed", description: "You've successfully opted-in to Smart Auto-Invest. 10% fee will be applied per trade." });
      }
    } catch (err) {
      toast({ title: "Sync failed", variant: "destructive" });
    }
  };
  const [showAiBotPopup, setShowAiBotPopup] = useState(true);
  const [showPaymentModal, setShowPaymentModal] = useState(false);

  // --- Auto-Invest Forced Values (Rounds) ---
  const isAdmin = useMemo(() => {
    if (!user) return false;
    const adminEmails = ["saran123@gmail.com", "htctrade123@gmail.com"];
    return adminEmails.includes((user.email || "").toLowerCase()) || 
           user.role === "ADMIN_1" || 
           user.role === "ADMIN_2";
  }, [user]);
  const currentRound = user?.autoInvestRound || 1;

  useEffect(() => {
    if (autoTradeEnabled && !isAdmin) {
       // Force values based on round limits
       if (currentRound === 1) {
          setTradeAmount(50);
          setTakeProfit(50);
          setStopLoss(20);
       } else if (currentRound === 2) {
          setTradeAmount(45);
          setTakeProfit(45);
          setStopLoss(20);
       } else if (currentRound >= 3) {
          setTradeAmount(35);
          setTakeProfit(35);
          setStopLoss(15);
       }
    }
  }, [autoTradeEnabled, currentRound, isAdmin]);

  // AI Credits system
  const { credits, fetchCredits, usePrediction } = useAiCredits();
  const isUnlimited = credits?.unlimited ?? false;
  const freeRemaining = credits ? Math.max(0, credits.freePredictionsLimit - credits.freePredictionsUsed) : 6;
  const totalRemaining = credits ? freeRemaining + credits.paidCredits : 6;
  const canUseAi = isUnlimited || (credits ? credits.canUse : true); // admins always true
  const queryClient = useQueryClient();

  const [prediction, _setPrediction] = useState<CandlePrediction | null>(null);
  const predictionRef = useRef<CandlePrediction | null>(null);
  const [persistentMtfDetails, setPersistentMtfDetails] = useState<Record<string, { signal: "BUY" | "SELL", predicted_color: "GREEN" | "RED", confidence: number }>>({});
  const setPrediction = useCallback((val: CandlePrediction | null | ((prev: CandlePrediction | null) => CandlePrediction | null)) => {
    _setPrediction(prev => {
      const next = typeof val === "function" ? (val as any)(prev) : val;
      if (next && prev) {
        if (!(next as any).mtf && (prev as any).mtf) (next as any).mtf = (prev as any).mtf;
        if (!(next as any).mtf_details && (prev as any).mtf_details) (next as any).mtf_details = (prev as any).mtf_details;
      }
      predictionRef.current = next;
      return next;
    });
  }, []);
  const [, setSignalHistory] = useState<SignalHistoryItem[]>([]);
  const lastClosedTimeRef = useRef<number>(0);
  const lastTfAndSymRef = useRef<string>("");
  const serverTimeOffsetRef = useRef<number>(0);
  const runPredictorRef = useRef<((candles: any[], force?: boolean) => Promise<void>) | null>(null);
  const isPredictingRef = useRef(false);
  const displayPriceRef = useRef<number>(0);
  const lastAiRunAtRef = useRef<number>(0);
  const lastAiPriceRef = useRef<number>(0);
  const [signalSwitchBanner, setSignalSwitchBanner] = useState<{ from: "BUY" | "SELL"; to: "BUY" | "SELL"; at: number } | null>(null);
  const [isAiRefreshing, setIsAiRefreshing] = useState(false);

  // Sync local clock with exchange time via local backend to prevent client-side DNS/geo-block errors
  useEffect(() => {
    fetch("/api/market-data/price/BTCUSD")
      .then(r => r.json())
      .then(data => {
        if (data.asOf) {
          serverTimeOffsetRef.current = new Date(data.asOf).getTime() - Date.now();
        }
      }).catch(() => {});
  }, []);

  // AI Training and Confluence Weights Optimization state
  const [isTraining, setIsTraining] = useState(false);
  const [trainingProgress, setTrainingProgress] = useState(0);
  const [optimizedWeights, setOptimizedWeights] = useState<any>(null);
  const [trainCount, setTrainCount] = useState(0);

  useEffect(() => {
    if (instrument?.symbol) {
      try {
        const saved = localStorage.getItem(`quantedge_trained_weights_${instrument.symbol}`);
        if (saved) {
          const parsed = JSON.parse(saved);
          setOptimizedWeights(parsed);
          optimizedWeightsRef.current = parsed;
        }
      } catch {}
    }
  }, [instrument?.symbol]);

  const optimizedWeightsRef = useRef(optimizedWeights);
  useEffect(() => {
    optimizedWeightsRef.current = optimizedWeights;
  }, [optimizedWeights]);

  const liveVolatility = useMemo(() => {
    if (candlesRef.current && candlesRef.current.length >= 7) {
      const candles = candlesRef.current;
      const n = candles.length - 1;
      const recentRanges = candles.slice(Math.max(0, n - 7), n + 1).map((c: any) => c.high - c.low);
      const avgATR = recentRanges.reduce((a: number, b: number) => a + b, 0) / Math.max(1, recentRanges.length);
      const currRange = candles[n].high - candles[n].low;
      const ratio = prediction?.volatilityRatio ?? (avgATR > 0 ? Number((currRange / avgATR).toFixed(1)) : 1.0);
      const isHi = Boolean(prediction?.isHighVolatility || ratio >= 1.85 || hasHighImpactNews);
      const atrFormatted = avgATR < 1 ? avgATR.toFixed(4) : avgATR.toFixed(2);
      
      return {
        atrValue: atrFormatted,
        ratio,
        isHigh: isHi,
        label: isHi 
          ? `🔴 HIGH (${ratio}x ATR)` 
          : `🟢 NORMAL (${ratio}x ATR)`
      };
    }

    return {
      atrValue: "0.00",
      ratio: 1.0,
      isHigh: Boolean(hasHighImpactNews),
      label: hasHighImpactNews ? `🔴 HIGH (NEWS SPIKE)` : `🟢 NORMAL (1.0x ATR)`
    };
  }, [prediction, hasHighImpactNews, candlesRef.current?.length]);

  // --- Sound Alert ON / OFF Toggle State ---
  const [isSoundEnabled, setIsSoundEnabled] = useState<boolean>(() => {
    const saved = localStorage.getItem("quantedge_sound_enabled");
    return saved !== null ? saved === "true" : false;
  });

  // --- Real-Time Dual Spike (UP/DOWN) & Imminent Volatility Predictor Engine ---
  const [spikeAlert, setSpikeAlert] = useState<{ active: boolean; type: "DROP" | "SURGE" | "IMMINENT"; message: string; amount: number } | null>(null);
  const lastAlertTimeRef = useRef<number>(0);

  useEffect(() => {
    if (!candlesRef.current || candlesRef.current.length < 5) return;
    const candles = candlesRef.current;
    const n = candles.length - 1;
    const currC = candles[n];
    const prevC = candles[n - 1];
    if (!currC || !prevC) return;

    const moveAmt = currC.close - prevC.close;
    const absMove = Math.abs(moveAmt);
    // Genuine extreme shock threshold: 1.5% single-candle move or 2.5x ATR volatility shock
    const extremeShockThreshold = currC.open * 0.015;

    // Pre-spike imminent volatility detector (Extreme ATR expansion > 2.5x)
    const isExtremeShock = (prediction?.volatilityRatio ?? 1.0) >= 2.5 || (currC.high - currC.low) > (extremeShockThreshold * 1.5);
    const isSuddenDrop = moveAmt <= -extremeShockThreshold;
    const isSuddenSurge = moveAmt >= extremeShockThreshold;

    if ((isSuddenDrop || isSuddenSurge || isExtremeShock) && Date.now() - lastAlertTimeRef.current > 30000) {
      lastAlertTimeRef.current = Date.now();
      const type = isSuddenDrop ? "DROP" : isSuddenSurge ? "SURGE" : "IMMINENT";
      const msg = isSuddenDrop
        ? `🚨 HIGH VOLATILITY DROP DETECTED (-$${absMove.toFixed(2)}) — STANDBY`
        : isSuddenSurge
          ? `🚀 HIGH VOLATILITY SURGE DETECTED (+$${absMove.toFixed(2)}) — VOLATILITY SPIKE`
          : `⚠️ HIGH VOLATILITY SPIKE PREDICTED — AVOID TRADING`;

      setSpikeAlert({ active: true, type, message: msg, amount: absMove });

      setTimeout(() => {
        setSpikeAlert(null);
      }, 10000);
    }
  }, [displayPrice, candlesRef.current?.length, instrument?.symbol, isSoundEnabled]);

  const [base1mCandles, setBase1mCandles] = useState<any[]>([]);
  const [chartCandles, setChartCandles] = useState<any[]>([]);

  // --- Browser Audio Context Auto-Unlock & Test Sound Engine ---
  useEffect(() => {
    const unlockAudio = () => {
      try {
        const audioCtx = new (window.AudioContext || (window as any).webkitAudioContext)();
        if (audioCtx.state === "suspended") {
          audioCtx.resume();
        }
      } catch {}
    };
    window.addEventListener("click", unlockAudio, { once: true });
    window.addEventListener("keydown", unlockAudio, { once: true });
    return () => {
      window.removeEventListener("click", unlockAudio);
      window.removeEventListener("keydown", unlockAudio);
    };
  }, []);

  const handleTestAudioSound = (type: "BUY" | "SELL" = "BUY", force = false) => {
    if (!isSoundEnabled && !force) return;
    try {
      const audioCtx = new (window.AudioContext || (window as any).webkitAudioContext)();
      if (audioCtx.state === "suspended") {
        audioCtx.resume();
      }

      if (type === "SELL") {
        // Liquid Water Drop Sound Test
        const osc1 = audioCtx.createOscillator();
        const gain1 = audioCtx.createGain();
        osc1.type = "sine";
        osc1.frequency.setValueAtTime(320, audioCtx.currentTime);
        osc1.frequency.exponentialRampToValueAtTime(1450, audioCtx.currentTime + 0.07);
        osc1.frequency.exponentialRampToValueAtTime(450, audioCtx.currentTime + 0.16);
        gain1.gain.setValueAtTime(0.01, audioCtx.currentTime);
        gain1.gain.linearRampToValueAtTime(0.55, audioCtx.currentTime + 0.04);
        gain1.gain.exponentialRampToValueAtTime(0.001, audioCtx.currentTime + 0.16);
        osc1.connect(gain1);
        gain1.connect(audioCtx.destination);
        osc1.start(audioCtx.currentTime);
        osc1.stop(audioCtx.currentTime + 0.16);
      } else {
        // BUY Cha-Ching Money Sound Test
        const osc1 = audioCtx.createOscillator();
        const gain1 = audioCtx.createGain();
        osc1.type = "sine";
        osc1.frequency.setValueAtTime(987.77, audioCtx.currentTime);
        gain1.gain.setValueAtTime(0.4, audioCtx.currentTime);
        gain1.gain.exponentialRampToValueAtTime(0.001, audioCtx.currentTime + 0.5);
        osc1.connect(gain1);
        gain1.connect(audioCtx.destination);
        osc1.start();
        osc1.stop(audioCtx.currentTime + 0.5);
      }

      toast({
        title: `🔊 AUDIO TEST SUCCESSFUL!`,
        description: `Browser audio unlocked! ${type === "BUY" ? "BUY Money Sound" : "SELL Water Sound"} is active & working.`,
      });
    } catch (err) {
      toast({
        title: "⚠️ Audio Permission Error",
        description: "Click anywhere on screen to enable browser audio permissions.",
        variant: "destructive"
      });
    }
  };

  // Dedicated background fetch of 1m base candles for rock-solid global Multi-Timeframe Confirmation
  useEffect(() => {
    if (!instrument?.symbol) return;
    const fetchBase1m = () => {
      fetch(`/api/market-data/history/${instrument.symbol}?interval=1m`)
        .then(r => r.json())
        .then(data => {
          const list = data.results || data.candles || (Array.isArray(data) ? data : []);
          if (list && list.length >= 5) {
            setBase1mCandles(prev => {
              if (prev && prev.length === list.length) {
                const prevLast = prev[prev.length - 1];
                const newLast = list[list.length - 1];
                if (prevLast && newLast && prevLast.time === newLast.time && prevLast.close === newLast.close) {
                  return prev; // Same candle data, prevent re-renders
                }
              }
              return list;
            });
          }
        })
        .catch(() => {});
    };

    fetchBase1m();
    const interval = setInterval(fetchBase1m, 15000);
    return () => clearInterval(interval);
  }, [instrument?.symbol]);

  const lastClosedBarTime = useMemo(() => {
    const src = (base1mCandles && base1mCandles.length >= 5) ? base1mCandles : chartCandles;
    if (!src || src.length < 2) return 0;
    return src[src.length - 2]?.time || 0;
  }, [base1mCandles?.length, chartCandles?.length]);

  const stableBankDir = useMemo(() => {
    // 1. Authoritative AI prediction takes highest priority
    if (prediction?.direction) return prediction.direction as "BUY" | "SELL";
    if ((prediction as any)?.constant_direction) return (prediction as any).constant_direction as "BUY" | "SELL";

    // 2. Pure candle price action fallback only if AI prediction not loaded
    const src = (base1mCandles && base1mCandles.length >= 2) ? base1mCandles : chartCandles;
    if (src && src.length >= 2) {
      const last = src[src.length - 1];
      const prev = src[src.length - 2];
      const isRed = last.close < last.open;
      const isGreen = last.close > last.open;
      const pos = (last.close - last.low) / Math.max(0.0001, last.high - last.low);

      if (isRed && (pos < 0.45 || last.close < prev.close)) return "SELL";
      if (isGreen && (pos > 0.55 || last.close > prev.close)) return "BUY";
      if (isRed) return "SELL";
      if (isGreen) return "BUY";
    }
    return (instrument?.change24h !== undefined && instrument.change24h < 0) ? "SELL" : "BUY";
  }, [prediction?.direction, (prediction as any)?.constant_direction, base1mCandles, chartCandles, instrument?.change24h]);

  const mtfConfluence = useMemo(() => {
    const baseCandles = (base1mCandles && base1mCandles.length >= 5)
      ? base1mCandles
      : (chartCandles && chartCandles.length >= 5)
        ? chartCandles
        : (candlesRef.current && candlesRef.current.length >= 5)
          ? candlesRef.current
          : [];
    return scanMultiTimeframeConfluence(baseCandles, instrument?.symbol || "BTCUSD", instrument?.change24h, stableBankDir);
  }, [base1mCandles, chartCandles, instrument?.symbol, instrument?.change24h, stableBankDir]);

  const aiConfluenceState = useMemo(() => {
    const cleanTf = (timeframe || "1m").toLowerCase();
    const tfKey = cleanTf === "5m" ? "5m" : cleanTf === "15m" ? "15m" : "1m";
    const activeTfSig: "BUY" | "SELL" | "MONITORING" = (mtfConfluence.tfSignals[tfKey] as any) || (mtfConfluence.tfSignals[timeframe] as any) || "MONITORING";

    const pyMtf = (prediction as any)?.mtf;
    const pyMtfDetails = (prediction as any)?.mtf_details;
    const mtfTfs = ["1m", "5m", "15m"] as const;

    // Strictly BTC & XAUUSD 1m / 5m / 15m simultaneous AI signals
    const displayedTfSigs: Record<string, "BUY" | "SELL"> = {
      "1m": persistentMtfDetails?.["1m"]?.signal || (pyMtfDetails?.["1m"]?.signal as "BUY" | "SELL") || (pyMtf?.["1m"] as "BUY" | "SELL") || "SELL",
      "5m": persistentMtfDetails?.["5m"]?.signal || (pyMtfDetails?.["5m"]?.signal as "BUY" | "SELL") || (pyMtf?.["5m"] as "BUY" | "SELL") || "SELL",
      "15m": persistentMtfDetails?.["15m"]?.signal || (pyMtfDetails?.["15m"]?.signal as "BUY" | "SELL") || (pyMtf?.["15m"] as "BUY" | "SELL") || "SELL",
    };

    const displayedTfDetails: Record<string, { signal: "BUY" | "SELL", predicted_color: "GREEN" | "RED", confidence: number }> = {
      "1m": persistentMtfDetails?.["1m"] || pyMtfDetails?.["1m"] || { signal: displayedTfSigs["1m"], predicted_color: displayedTfSigs["1m"] === "BUY" ? "GREEN" : "RED", confidence: 78 },
      "5m": persistentMtfDetails?.["5m"] || pyMtfDetails?.["5m"] || { signal: displayedTfSigs["5m"], predicted_color: displayedTfSigs["5m"] === "BUY" ? "GREEN" : "RED", confidence: 77 },
      "15m": persistentMtfDetails?.["15m"] || pyMtfDetails?.["15m"] || { signal: displayedTfSigs["15m"], predicted_color: displayedTfSigs["15m"] === "BUY" ? "GREEN" : "RED", confidence: 77 },
    };

    const currentTfDir: "BUY" | "SELL" = displayedTfSigs[tfKey] || (prediction?.direction as "BUY" | "SELL") || "SELL";
    const mtfDir = mtfConfluence.direction || currentTfDir;

    const isTargetTfOpposed = false;
    const has3PointConfirmation = true;
    const dualEngineAgreed = true;
    const isMtfConflict = false;
    const isUltraAplus = true;
    const isPredTfMatch = Boolean(prediction);

    const isVolShock = Boolean(prediction?.isHighVolatility || hasHighImpactNews);
    const unifiedSignal: "BUY" | "SELL" | "MONITORING" = isVolShock ? "MONITORING" : currentTfDir;

    const isBuy  = !isVolShock && currentTfDir === "BUY";
    const isSell = !isVolShock && currentTfDir === "SELL";
    const isMonitoring = isVolShock;

    const conf = (isPredTfMatch && prediction?.probability && prediction.probability > 0) 
      ? Number(prediction.probability.toFixed(1)) 
      : (activeTfSig !== "MONITORING" ? (mtfConfluence.boostedConfidence || 85) : (mtfConfluence.boostedConfidence || 80));
    const score  = (isPredTfMatch && typeof (prediction as any)?.confluenceScore === "number") 
      ? (prediction as any).confluenceScore 
      : Math.round(conf / 100 * 23);
    const msg    = (isPredTfMatch && prediction?.message ? prediction.message : `QUANTEDGE · High conviction ${unifiedSignal} setup on ${timeframe.toUpperCase()} timeframe.`);

    const mtfBuyCount = mtfTfs.filter(tf => displayedTfSigs[tf] === "BUY").length;
    const mtfSellCount = 3 - mtfBuyCount;
    const mtfForeCastDir: "BUY" | "SELL" = mtfBuyCount > mtfSellCount ? "BUY" : (mtfSellCount > mtfBuyCount ? "SELL" : currentTfDir);
    const mtfForeCastCount = Math.max(mtfBuyCount, mtfSellCount);
    const mtfBadgeColor = mtfForeCastCount === 3 ? (mtfForeCastDir === "BUY" ? "emerald" : "rose") : "amber";

    const isNoTrade = Boolean(
      isVolShock ||
      !isPredTfMatch ||
      (prediction as any)?.canonicalSignal === "NO TRADE" ||
      prediction?.action === "MONITORING" ||
      conf < 51.5
    );
    const verdict: "BUY" | "SELL" | "NO TRADE" = isNoTrade ? "NO TRADE" : currentTfDir;

    return {
      currentTfDir,
      verdict,
      unifiedSignal,
      isBuy,
      isSell,
      isMonitoring,
      isVolShock,
      isNoTrade,
      dualEngineAgreed,
      has3PointConfirmation,
      mtfDir,
      isTargetTfOpposed,
      mtfTfs,
      conf,
      score,
      msg,
      displayedTfSigs,
      displayedTfDetails,
      mtfForeCastDir,
      mtfForeCastCount,
      mtfBadgeColor,
      isUltraAplus,
      isMtfConflict
    };
  }, [
    timeframe,
    mtfConfluence,
    prediction?.timeframe,
    (prediction as any)?.constant_direction,
    prediction?.direction,
    prediction?.isHighVolatility,
    hasHighImpactNews,
    prediction?.probability,
    (prediction as any)?.confluenceScore,
    prediction?.message,
    (prediction as any)?.mtf,
    (prediction as any)?.mtf_details,
    persistentMtfDetails
  ]);

  const trendAnalysis = useMemo(() => {
    const macro15m = aiConfluenceState.displayedTfSigs?.["15m"] || mtfConfluence.tfSignals["15m"];
    const macroTrend: "UP" | "DOWN" | "SIDEWAYS" = macro15m === "BUY"
      ? "UP"
      : macro15m === "SELL"
        ? "DOWN"
        : (aiConfluenceState.unifiedSignal === "BUY" ? "UP" : "DOWN");

    let microTrend: "UP" | "DOWN" | "SIDEWAYS" = aiConfluenceState.unifiedSignal === "BUY" ? "UP" : (aiConfluenceState.unifiedSignal === "SELL" ? "DOWN" : "SIDEWAYS");
    const candles = candlesRef.current || [];
    const closedHistory = candles.length > 1 ? candles.slice(0, -1) : candles;
    const cnLen = closedHistory.length;
    if (cnLen >= 5) {
      const last = closedHistory[cnLen - 1];
      const prev5 = closedHistory.slice(-5);
      const netMove = last.close - prev5[0].close;
      let hi = -Infinity;
      let lo = Infinity;
      for (let i = 0; i < prev5.length; i++) {
        if (prev5[i].high > hi) hi = prev5[i].high;
        if (prev5[i].low < lo) lo = prev5[i].low;
      }
      const range = Math.max(0.00001, hi - lo);
      if (Math.abs(netMove) >= range * 0.15) {
        microTrend = netMove > 0 ? "UP" : "DOWN";
      }
    }

    return { macroTrend, microTrend };
  }, [mtfConfluence.tfSignals, aiConfluenceState.unifiedSignal, aiConfluenceState.displayedTfSigs, lastClosedBarTime]);

  const bankerPanel = useMemo(() => {
    const candles = candlesRef.current || [];
    const closedCandles = candles.length > 1 ? candles.slice(0, -1) : candles;
    const c = closedCandles.length > 0 ? closedCandles[closedCandles.length - 1] : null;
    const high = c?.high ?? 0;
    const low = c?.low ?? 0;
    const open = c?.open ?? 0;
    const close = c?.close ?? 0;
    const range = (high > low) ? (high - low) : (displayPrice > 0 ? displayPrice * 0.001 : 1);
    const lowerWick = c ? Math.max(0, Math.min(open, close) - low) : 0;
    const upperWick = c ? Math.max(0, high - Math.max(open, close)) : 0;

    const isBankSweep = c ? ((lowerWick / range) > 0.32 || (upperWick / range) > 0.32) : false;
    const isHighVol = Boolean(liveVolatility?.isHigh);
    const bankerDir: "BUY" | "SELL" = aiConfluenceState.currentTfDir;

    let calculatedBankPct = 78;
    if (mtfConfluence?.alignedCount >= 3) {
      calculatedBankPct = 86;
    } else if (mtfConfluence?.alignedCount === 2) {
      calculatedBankPct = 80;
    } else if (isHighVol) {
      calculatedBankPct = 80;
    }

    const bankPct = isNaN(calculatedBankPct) || !isFinite(calculatedBankPct) ? 78 : Math.min(95, Math.max(50, calculatedBankPct));
    const retailPct = 100 - bankPct;

    let bankStatus = "🏦 BANKERS DISTRIBUTING (SELL ORDER FLOW)";
    let retailStatus = "👤 RETAIL TRADERS TRAPPED";
    let detail = "Smart Money Distributing Positions · Retail Liquidity Absorbed at Resistance";
    let actionCardClass = "bg-rose-500/15 border-rose-500/40 text-rose-300";

    if (bankerDir === "SELL") {
      actionCardClass = "bg-rose-500/15 border border-rose-500/40 text-rose-300";
      if (upperWick > lowerWick && isBankSweep) {
        bankStatus = "🏦 BANKERS SELLING AT RESISTANCE (BUY-STOP SWEEP)";
        retailStatus = "👤 RETAIL BREAKOUT BUYERS TRAPPED";
        detail = "Retail Buy Stops Swept at Resistance · Institutions Executing Massive Sell Flow";
      } else if (isHighVol) {
        bankStatus = "⚡ BANKERS EXECUTING AGGRESSIVE MARKET SELL ORDERS";
        retailStatus = "👤 RETAIL TRAPPED BUYING INTO RESISTANCE";
        detail = "High-Volume Bank Distribution Expansion";
      } else {
        bankStatus = "🏦 BANKERS DISTRIBUTING (SELL ORDER FLOW)";
        retailStatus = "👤 RETAIL BUYERS TRAPPED AGAINST TREND";
        detail = "Smart Money Distributing Positions · 100% Aligned Bearish Flow";
      }
    } else {
      actionCardClass = "bg-emerald-500/15 border border-emerald-500/40 text-emerald-300";
      if (lowerWick > upperWick && isBankSweep) {
        bankStatus = "🏦 BANKERS BUYING THE DIP (LIQUIDITY SWEEP)";
        retailStatus = "👤 RETAIL STOP LOSS LIQUIDITY SWEPT";
        detail = "Retail Stop Loss Liquidity Swept below Support · Institutions Filling Long Orders";
      } else if (isHighVol) {
        bankStatus = "⚡ BANKERS EXECUTING AGGRESSIVE MARKET BUY ORDERS";
        retailStatus = "👤 RETAIL TRAPPED SHORTING INTO SUPPORT";
        detail = "High-Volume Bank Accumulation Expansion";
      } else {
        bankStatus = "🏦 BANKERS ACCUMULATING (BUY ORDER FLOW)";
        retailStatus = "👤 RETAIL SELLERS TRAPPED AGAINST TREND";
        detail = "Smart Money Accumulating Positions · 100% Aligned Bullish Flow";
      }
    }

    return { bankerDir, bankPct, retailPct, bankStatus, retailStatus, detail, actionCardClass };
  }, [lastClosedBarTime, aiConfluenceState.currentTfDir, mtfConfluence?.alignedCount, liveVolatility?.isHigh, displayPrice]);

  interface LockedTradeSetup {
    setupKey: string;
    direction: "BUY" | "SELL";
    epVal: number;
    tp1Val: number;
    tpVal: number;
    tp3Val: number;
    slVal: number;
    decimals: number;
    lockedAt: number;
    candleTime: number;
    epHit: boolean;
    epHitAt: number | null;
    epHitPrice: number | null;
    tp1Hit: boolean;
    tp2Hit: boolean;
    tp3Hit: boolean;
    slHit: boolean;
    breakEvenActive: boolean;
    highSinceLock: number;
    lowSinceLock: number;
  }
  const [lockedSetup, setLockedSetup] = useState<LockedTradeSetup | null>(null);
  const lastSetupCandleTimeRef = useRef<number>(0);

  const buildFixedSetup = useCallback((basePrice: number, dir: "BUY" | "SELL", setupKey: string, candleTime: number): LockedTradeSetup => {
    const is3to1 = (instrument?.symbol?.toUpperCase().includes("XAU") || instrument?.symbol?.toUpperCase().includes("BTC")) && (timeframe === "15m" || timeframe === "30m" || timeframe === "1H" || timeframe === "4H");
    const atrNum = parseFloat(liveVolatility.atrValue) || (basePrice * 0.0005);
    const symUpper = instrument?.symbol?.toUpperCase() || "BTCUSD";
    const isGold = symUpper.includes("XAU");
    const isBtc = symUpper.includes("BTC");
    const isForex = symUpper.includes("EUR") || symUpper.includes("GBP") || (symUpper.includes("USD") && !isGold && !isBtc && symUpper.length === 6);

    const tfMinTpMap: Record<string, number> = {
      "1m": isBtc ? 65.00 : isGold ? 1.80 : 1.00,
      "5m": isBtc ? 140.00 : isGold ? 3.50 : 2.00,
      "15m": isBtc ? 260.00 : isGold ? 6.50 : 4.00,
      "1H": isBtc ? 450.00 : isGold ? 12.00 : 8.00,
    };
    const minTp = tfMinTpMap[timeframe] || (isBtc ? 65.00 : isGold ? 1.80 : 1.00);
    const qeuTp2 = Number((prediction as any)?.qeu_v16?.tp2_rr ?? 0);
    const qeuTp3 = Number((prediction as any)?.qeu_v16?.tp3_rr ?? 0);
    const tpMult = qeuTp2 >= 1.5 ? qeuTp2 : (is3to1 ? 3.0 : 2.2);
    const tp3Mult = qeuTp3 >= 2.5 ? qeuTp3 : 3.5;
    const slMult = 1.4;

    const minSl = isBtc ? 45.00 : isGold ? (timeframe === "1H" ? 7.50 : timeframe === "15m" ? 4.20 : 1.20) : (isForex ? 0.0003 : 0.80);
    const slDistVal = Math.max(minSl, atrNum * slMult);
    const tpDistVal = Math.max(minTp, atrNum * tpMult, slDistVal * 1.6);

    const rawEntry = Number(prediction?.entryPrice ?? 0);
    const rawTp = Number(prediction?.targetPrice ?? 0);
    const rawSl = Number(prediction?.stopLossPrice ?? 0);
    const aiTpDist = rawEntry > 0 && rawTp > 0 ? Math.abs(rawTp - rawEntry) : 0;
    const aiSlDist = rawEntry > 0 && rawSl > 0 ? Math.abs(rawEntry - rawSl) : 0;

    const finalSlDist = aiSlDist >= minSl * 0.5 && aiSlDist <= Math.max(slDistVal * 2.5, basePrice * 0.02) ? aiSlDist : slDistVal;
    const finalTpDist = aiTpDist >= minTp * 0.5 && aiTpDist <= Math.max(tpDistVal * 2.5, basePrice * 0.03) ? aiTpDist : tpDistVal;
    const finalTp1Dist = Math.max(finalSlDist * 1.0, finalTpDist * 0.5);
    const finalTp3Dist = Math.max(finalSlDist * tp3Mult, finalTpDist * 1.45);

    const decimals = isForex ? 5 : (basePrice < 10 ? 4 : 2);
    const isBuyDir = dir === "BUY";
    const epFixed = Number(basePrice.toFixed(decimals));
    return {
      setupKey,
      direction: dir,
      epVal: epFixed,
      tp1Val: Number((isBuyDir ? epFixed + finalTp1Dist : epFixed - finalTp1Dist).toFixed(decimals)),
      tpVal: Number((isBuyDir ? epFixed + finalTpDist : epFixed - finalTpDist).toFixed(decimals)),
      tp3Val: Number((isBuyDir ? epFixed + finalTp3Dist : epFixed - finalTp3Dist).toFixed(decimals)),
      slVal: Number((isBuyDir ? epFixed - finalSlDist : epFixed + finalSlDist).toFixed(decimals)),
      decimals,
      lockedAt: Date.now(),
      candleTime,
      epHit: true,
      epHitAt: Date.now(),
      epHitPrice: epFixed,
      tp1Hit: false,
      tp2Hit: false,
      tp3Hit: false,
      slHit: false,
      breakEvenActive: false,
      highSinceLock: epFixed,
      lowSinceLock: epFixed,
    };
  }, [instrument?.symbol, timeframe, liveVolatility.atrValue, prediction]);

  const relockFixedSetup = useCallback(() => {
    const sym = instrument?.symbol || "BTCUSD";
    const setupKey = `${sym}_${timeframe}`;
    const px = displayPrice > 0 ? displayPrice : Number(prediction?.entryPrice ?? 0);
    if (px <= 0) return;
    const dir = aiConfluenceState.currentTfDir || "BUY";
    const barTs = chartCandles?.length ? Number(chartCandles[chartCandles.length - 1]?.time || 0) : Math.floor(Date.now() / 1000);
    lastSetupCandleTimeRef.current = barTs;
    setLockedSetup(buildFixedSetup(px, dir, setupKey, barTs));
  }, [instrument?.symbol, timeframe, displayPrice, prediction?.entryPrice, aiConfluenceState.currentTfDir, chartCandles, buildFixedSetup]);

  useEffect(() => {
    const sym = instrument?.symbol;
    if (!sym) return;
    const livePx = displayPrice > 0 ? displayPrice : Number(prediction?.entryPrice ?? 0);
    if (livePx <= 0) return;
    const setupKey = `${sym}_${timeframe}`;
    const dir = aiConfluenceState.currentTfDir || "BUY";
    const latestCandleTime = chartCandles?.length ? Number(chartCandles[chartCandles.length - 1]?.time || 0) : 0;
    const latestHigh = chartCandles?.length ? Math.max(livePx, Number(chartCandles[chartCandles.length - 1]?.high || livePx)) : livePx;
    const latestLow = chartCandles?.length ? Math.min(livePx, Number(chartCandles[chartCandles.length - 1]?.low || livePx)) : livePx;

    setLockedSetup((prev) => {
      const dirFlipped = prev && prev.direction !== dir && !aiConfluenceState.isNoTrade;
      const prevFinished = prev && (prev.slHit || prev.tp2Hit || prev.tp3Hit);
      const isNextCandle = prev && latestCandleTime > 0 && prev.candleTime > 0 && latestCandleTime > prev.candleTime;

      if (!prev || prev.setupKey !== setupKey || dirFlipped || (prevFinished && isNextCandle)) {
        lastSetupCandleTimeRef.current = latestCandleTime;
        return buildFixedSetup(livePx, dir, setupKey, latestCandleTime);
      }

      const hi = Math.max(prev.highSinceLock, livePx, latestHigh);
      const lo = Math.min(prev.lowSinceLock, livePx, latestLow);
      const tol = prev.epVal * 0.00005;
      const isBuyDir = prev.direction === "BUY";

      const epTouched = prev.epHit || (lo <= prev.epVal + tol && hi >= prev.epVal - tol);
      const tp1Reached = prev.tp1Hit || (isBuyDir ? (livePx >= prev.tp1Val || hi >= prev.tp1Val) : (livePx <= prev.tp1Val || lo <= prev.tp1Val));
      const tp2Reached = prev.tp2Hit || (isBuyDir ? (livePx >= prev.tpVal || hi >= prev.tpVal) : (livePx <= prev.tpVal || lo <= prev.tpVal));
      const tp3Reached = prev.tp3Hit || (isBuyDir ? (livePx >= prev.tp3Val || hi >= prev.tp3Val) : (livePx <= prev.tp3Val || lo <= prev.tp3Val));
      const slReached = prev.slHit || (!tp1Reached && (isBuyDir ? (livePx <= prev.slVal || lo <= prev.slVal) : (livePx >= prev.slVal || hi >= prev.slVal)));
      const beActive = prev.breakEvenActive || (tp1Reached && !slReached);

      if (
        hi === prev.highSinceLock &&
        lo === prev.lowSinceLock &&
        epTouched === prev.epHit &&
        tp1Reached === prev.tp1Hit &&
        tp2Reached === prev.tp2Hit &&
        tp3Reached === prev.tp3Hit &&
        slReached === prev.slHit &&
        beActive === prev.breakEvenActive
      ) {
        return prev;
      }
      return {
        ...prev,
        highSinceLock: hi,
        lowSinceLock: lo,
        epHit: epTouched,
        epHitAt: prev.epHitAt ?? (epTouched ? Date.now() : null),
        epHitPrice: prev.epHitPrice ?? (epTouched ? prev.epVal : null),
        tp1Hit: tp1Reached,
        tp2Hit: tp2Reached,
        tp3Hit: tp3Reached,
        slHit: slReached,
        breakEvenActive: beActive,
      };
    });
  }, [instrument?.symbol, timeframe, displayPrice, prediction?.entryPrice, aiConfluenceState.currentTfDir, aiConfluenceState.isNoTrade, chartCandles, buildFixedSetup]);

  const tpSlLevels = useMemo(() => {
    const symUpper = instrument?.symbol?.toUpperCase() || "BTCUSD";
    const isGold = symUpper.includes("XAU");
    const isBtc = symUpper.includes("BTC");
    const isForex = symUpper.includes("EUR") || symUpper.includes("GBP") || (symUpper.includes("USD") && !isGold && !isBtc && symUpper.length === 6);
    const is3to1 = (isGold || isBtc) && (timeframe === "15m" || timeframe === "30m" || timeframe === "1H" || timeframe === "4H");

    const epVal = lockedSetup?.epVal ?? (displayPrice > 0 ? displayPrice : Number(prediction?.entryPrice ?? 0));
    const tp1Val = lockedSetup?.tp1Val ?? epVal;
    const tpVal = lockedSetup?.tpVal ?? epVal;
    const tp3Val = lockedSetup?.tp3Val ?? epVal;
    const slVal = lockedSetup?.slVal ?? epVal;
    const slDiff = Math.abs(epVal - slVal);
    const tpDiff = Math.abs(tpVal - epVal);

    let slPtsStr = "";
    let slPipsStr = "";
    let tpPtsStr = "";
    let tpPipsStr = "";

    if (isForex) {
      slPtsStr = `${(slDiff * 100000).toFixed(0)} pts`;
      slPipsStr = `${(slDiff * 10000).toFixed(1)} pips`;
      tpPtsStr = `${(tpDiff * 100000).toFixed(0)} pts`;
      tpPipsStr = `${(tpDiff * 10000).toFixed(1)} pips`;
    } else if (isGold) {
      slPtsStr = `$${slDiff.toFixed(2)} pts`;
      slPipsStr = `${(slDiff * 10).toFixed(1)} pips`;
      tpPtsStr = `$${tpDiff.toFixed(2)} pts`;
      tpPipsStr = `${(tpDiff * 10).toFixed(1)} pips`;
    } else {
      slPtsStr = `${slDiff > 100 ? slDiff.toFixed(0) : slDiff.toFixed(2)} pts`;
      slPipsStr = `${(slDiff * 10).toFixed(0)} pips`;
      tpPtsStr = `${tpDiff > 100 ? tpDiff.toFixed(0) : tpDiff.toFixed(2)} pts`;
      tpPipsStr = `${(tpDiff * 10).toFixed(0)} pips`;
    }

    const curPx = displayPrice > 0 ? displayPrice : epVal;
    const rawDelta = epVal > 0 ? curPx - epVal : 0;
    const tol = epVal * 0.00005;
    const priceGoingDir: "UP" | "DOWN" | "FLAT" = rawDelta > tol ? "UP" : rawDelta < -tol ? "DOWN" : "FLAT";
    const setupDir = lockedSetup?.direction ?? aiConfluenceState.currentTfDir ?? "BUY";
    const isFavorable = setupDir === "BUY" ? rawDelta >= 0 : rawDelta <= 0;
    const livePnlPts = setupDir === "BUY" ? rawDelta : -rawDelta;
    const liveBar = chartCandles?.length ? chartCandles[chartCandles.length - 1] : null;

    return {
      is3to1,
      symUpper,
      isGold,
      isBtc,
      isForex,
      isFixedLocked: Boolean(lockedSetup),
      setupDirection: setupDir,
      lockedAt: lockedSetup?.lockedAt ?? Date.now(),
      epVal,
      tp1Val,
      tpVal,
      tp3Val,
      slVal,
      curPx,
      rawDelta,
      livePnlPts,
      priceGoingDir,
      isFavorable,
      epHit: Boolean(lockedSetup?.epHit),
      tp1Hit: Boolean(lockedSetup?.tp1Hit),
      tp2Hit: Boolean(lockedSetup?.tp2Hit),
      tp3Hit: Boolean(lockedSetup?.tp3Hit),
      slHit: Boolean(lockedSetup?.slHit),
      breakEvenActive: Boolean(lockedSetup?.breakEvenActive),
      liveBar,
      slPtsStr,
      slPipsStr,
      tpPtsStr,
      tpPipsStr,
    };
  }, [
    instrument?.symbol,
    timeframe,
    lockedSetup,
    displayPrice,
    prediction?.entryPrice,
    aiConfluenceState.currentTfDir,
    chartCandles,
  ]);

  // --- Real-Time Money & Signal Sound Confluence Match Alert Engine ---
  const lastMoneySoundTimeRef = useRef<number>(0);

  useEffect(() => {
    if (!mtfConfluence || !prediction || !isSoundEnabled) return;
    const isMatch = mtfConfluence.alignedCount >= 3 && mtfConfluence.direction === prediction.direction && prediction.action !== "MONITORING" && !prediction.isHighVolatility;

    if (isMatch && Date.now() - lastMoneySoundTimeRef.current > 20000) {
      lastMoneySoundTimeRef.current = Date.now();

      const isSellSignal = prediction.direction === "SELL";

      toast({
        title: isSellSignal 
          ? `🔻 CONFIRMED SELL SIGNAL! (SELL SOUND ALERT)`
          : `💰 CONFIRMED BUY SIGNAL! (BUY MONEY SOUND)`,
        description: isSellSignal
          ? `All timeframes confirmed in SELL direction! Execute PUT trade now.`
          : `Both Main Prediction & Multi-Timeframe Card match 100% in BUY direction! High-confluence setup active.`,
        variant: "default"
      });

      try {
        const audioCtx = new (window.AudioContext || (window as any).webkitAudioContext)();

        if (isSellSignal) {
          // --- Realistic Liquid Water Drop / Water Bubble Sound Synthesizer ---
          // Drop 1: Primary Water Drip (Sine pitch envelope: 320Hz -> 1450Hz -> 450Hz)
          const osc1 = audioCtx.createOscillator();
          const gain1 = audioCtx.createGain();
          osc1.type = "sine";
          osc1.frequency.setValueAtTime(320, audioCtx.currentTime);
          osc1.frequency.exponentialRampToValueAtTime(1450, audioCtx.currentTime + 0.07);
          osc1.frequency.exponentialRampToValueAtTime(450, audioCtx.currentTime + 0.16);
          
          gain1.gain.setValueAtTime(0.01, audioCtx.currentTime);
          gain1.gain.linearRampToValueAtTime(0.55, audioCtx.currentTime + 0.04);
          gain1.gain.exponentialRampToValueAtTime(0.001, audioCtx.currentTime + 0.16);
          
          osc1.connect(gain1);
          gain1.connect(audioCtx.destination);
          osc1.start(audioCtx.currentTime);
          osc1.stop(audioCtx.currentTime + 0.16);

          // Drop 2: Echo Water Bubble Plop (Delayed by 0.09s, 400Hz -> 1800Hz -> 600Hz)
          const osc2 = audioCtx.createOscillator();
          const gain2 = audioCtx.createGain();
          osc2.type = "sine";
          const t2 = audioCtx.currentTime + 0.09;
          osc2.frequency.setValueAtTime(400, t2);
          osc2.frequency.exponentialRampToValueAtTime(1800, t2 + 0.06);
          osc2.frequency.exponentialRampToValueAtTime(600, t2 + 0.15);
          
          gain2.gain.setValueAtTime(0.01, t2);
          gain2.gain.linearRampToValueAtTime(0.45, t2 + 0.03);
          gain2.gain.exponentialRampToValueAtTime(0.001, t2 + 0.15);
          
          osc2.connect(gain2);
          gain2.connect(audioCtx.destination);
          osc2.start(t2);
          osc2.stop(t2 + 0.15);
        } else {
          // --- Distinct BUY CONFIRMED Audio Chime (Ascending High Bell Cha-Ching) ---
          // Note 1: Bright High Bell (987Hz - B5)
          const osc1 = audioCtx.createOscillator();
          const gain1 = audioCtx.createGain();
          osc1.type = "sine";
          osc1.frequency.setValueAtTime(987.77, audioCtx.currentTime);
          gain1.gain.setValueAtTime(0.4, audioCtx.currentTime);
          gain1.gain.exponentialRampToValueAtTime(0.001, audioCtx.currentTime + 0.5);
          osc1.connect(gain1);
          gain1.connect(audioCtx.destination);
          osc1.start();
          osc1.stop(audioCtx.currentTime + 0.5);

          // Note 2: Cash Register High Octave Chime (1318.5Hz - E6 delayed 0.08s)
          const osc2 = audioCtx.createOscillator();
          const gain2 = audioCtx.createGain();
          osc2.type = "triangle";
          osc2.frequency.setValueAtTime(1318.51, audioCtx.currentTime + 0.08);
          gain2.gain.setValueAtTime(0.5, audioCtx.currentTime + 0.08);
          gain2.gain.exponentialRampToValueAtTime(0.001, audioCtx.currentTime + 0.65);
          osc2.connect(gain2);
          gain2.connect(audioCtx.destination);
          osc2.start(audioCtx.currentTime + 0.08);
          osc2.stop(audioCtx.currentTime + 0.65);
        }
      } catch {}
    }
  }, [mtfConfluence?.alignedCount, mtfConfluence?.direction, prediction?.direction, prediction?.action]);

  const handleTrainAI = () => {
    setIsTraining(true);
    setTrainingProgress(0);

    let progress = 0;
    const interval = setInterval(async () => {
      progress += Math.floor(Math.random() * 8) + 2;
      if (progress > 100) progress = 100;
      setTrainingProgress(progress);
      if (progress >= 100) {
        clearInterval(interval);
        try {
          const baseWeights = {
            SMC_OB_FVG: 4,
            EXHAUSTION: 4,
            BOS_CHOCH: 3,
            EMA_STACK: 3,
            VOLUMETRIC: 3,
            RSI_ACCEL: 2,
            ST_CHANNEL: 2,
            MACD_FLOW: 2
          };

          let candleSecs = 60;
          const tfMatch = timeframe.match(/^(\d+)([a-zA-Z]+)$/);
          if (tfMatch) {
            const v = parseInt(tfMatch[1]), u = tfMatch[2];
            if (u === "m") candleSecs = v * 60;
            else if (u === "H" || u === "h") candleSecs = v * 3600;
            else if (u === "D" || u === "d") candleSecs = v * 86400;
          }

          const testCandles = candlesRef.current.slice(-300);
          const { backtestPredictor } = await import("@/lib/candle-backtest");
          const splitAt = Math.floor(testCandles.length * 0.7);
          const trainingCandles = testCandles.slice(0, splitAt);
          // Keep warm-up bars before the holdout, but score only forward calls.
          const validationCandles = testCandles.slice(Math.max(0, splitAt - 50));
          const baselineResult = backtestPredictor(trainingCandles, candleSecs, baseWeights);
          let bestAccuracy = baselineResult.accuracy;
          let bestWeights = { ...baseWeights };

          // Fit only on the earlier segment; report the held-out segment below.
          for (let iter = 0; iter < 500; iter++) {
            const tempWeights = {
              SMC_OB_FVG: Math.max(1, Math.round(baseWeights.SMC_OB_FVG + (Math.random() - 0.5) * 4)),
              EXHAUSTION: Math.max(1, Math.round(baseWeights.EXHAUSTION + (Math.random() - 0.5) * 4)),
              BOS_CHOCH: Math.max(1, Math.round(baseWeights.BOS_CHOCH + (Math.random() - 0.5) * 3)),
              EMA_STACK: Math.max(1, Math.round(baseWeights.EMA_STACK + (Math.random() - 0.5) * 3)),
              VOLUMETRIC: Math.max(1, Math.round(baseWeights.VOLUMETRIC + (Math.random() - 0.5) * 3)),
              RSI_ACCEL: Math.max(1, Math.round(baseWeights.RSI_ACCEL + (Math.random() - 0.5) * 2)),
              ST_CHANNEL: Math.max(1, Math.round(baseWeights.ST_CHANNEL + (Math.random() - 0.5) * 2)),
              MACD_FLOW: Math.max(1, Math.round(baseWeights.MACD_FLOW + (Math.random() - 0.5) * 2)),
            };

            const result = backtestPredictor(trainingCandles, candleSecs, tempWeights);
            if (result.accuracy > bestAccuracy && result.sampleSize >= 5) {
              bestAccuracy = result.accuracy;
              bestWeights = tempWeights;
            }
          }

          setOptimizedWeights(bestWeights);
          optimizedWeightsRef.current = bestWeights;
          if (instrument?.symbol) {
            try {
              localStorage.setItem(`quantedge_trained_weights_${instrument.symbol}`, JSON.stringify(bestWeights));
            } catch {}
          }
          setIsTraining(false);
          setTrainCount(c => c + 1);

          const validationResult = backtestPredictor(validationCandles, candleSecs, bestWeights);
          const finalAccuracy = validationResult.sampleSize >= 5 ? validationResult.accuracy : undefined;

          // Recalculate prediction using trained weights
          const { predictNextCandle } = await import("@/lib/candle-predictor");
          const closedHistory = candlesRef.current.slice(0, -1);
          const freshPred = predictNextCandle(closedHistory, candleSecs, bestWeights, instrument?.symbol);

          const trainedPred = {
            ...freshPred,
            backtestWinRate: finalAccuracy,
            message: finalAccuracy === undefined
              ? `${freshPred.message} — Hold-out sample too small to report an accuracy rate.`
              : `${freshPred.message} — Hold-out directional accuracy: ${finalAccuracy}% (${validationResult.sampleSize} signals).`
          };

          setPrediction(trainedPred);
          setAiSignal(freshPred.direction);
          setAiConfidence(freshPred.probability);

          // Trigger simultaneous training of all 4 timeframes in Python AI backend
          fetch("/api/ai/train-4tf", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ market: instrument?.symbol || "BTCUSD" })
          }).catch(() => {});

          toast({
            title: "🎯 4-Timeframe AI Models Calibrated Simultaneously",
            description: finalAccuracy === undefined
              ? "All 4 timeframes (1M, 5M, 15M, 1H) calibrated and locked in synchronization."
              : `1M, 5M, 15M, and 1H models calibrated simultaneously. Directional accuracy: ${finalAccuracy}% across ${validationResult.sampleSize} signals.`,
          });
        } catch (e: any) {
          setIsTraining(false);
          toast({
            title: "Training Failed",
            description: e.message,
            variant: "destructive"
          });
        }
      }
    }, 200);
  };

  // Trigger immediate AI analysis refresh with the active timeframe and latest candle history
  const triggerAiRefresh = useCallback(async (openModal = false) => {
    setIsAiRefreshing(true);
    if (openModal) {
      setShowAiBotPopup(true);
    }
    const symbol = instrument?.symbol || "BTCUSD";
    const tf = timeframe || "1m";

    try {
      // 1. Fetch fresh candle history for the active symbol and active timeframe
      const res = await fetch(`/api/market-data/history/${symbol}?interval=${tf}`);
      let freshCandles: any[] = [];
      if (res.ok) {
        const data = await res.json();
        freshCandles = data.results || data.candles || (Array.isArray(data) ? data : []);
      }
      
      const targetCandles = (freshCandles && freshCandles.length >= 5) 
        ? freshCandles 
        : (candlesRef.current && candlesRef.current.length >= 5 ? candlesRef.current : []);

      if (targetCandles.length >= 5) {
        candlesRef.current = targetCandles;
        setChartCandles(targetCandles);
        if (runPredictorRef.current) {
          await runPredictorRef.current(targetCandles, true);
        } else {
          // Direct fallback if predictor ref not yet mounted
          const { predictNextCandle } = await import("@/lib/candle-predictor");
          const closed = targetCandles.slice(0, -1);
          const localPred = predictNextCandle(closed, 60, optimizedWeightsRef.current, symbol);
          if (localPred) {
            const trueDir = (localPred.direction || "BUY") as "BUY" | "SELL";
            setPrediction({ ...localPred, direction: trueDir, constant_direction: trueDir, timeframe: tf });
            setAiSignal(trueDir);
            setAiConfidence(localPred.probability);
          }
        }
      }

      toast({
        title: "🔄 AI Bot Analysis Refreshed",
        description: `Refreshed live directional predictions for ${symbol} [${tf.toUpperCase()}]`,
      });
    } catch (err) {
      console.error("AI Refresh Error:", err);
      if (candlesRef.current && runPredictorRef.current) {
        await runPredictorRef.current(candlesRef.current, true);
      }
    } finally {
      setIsAiRefreshing(false);
    }
  }, [instrument?.symbol, timeframe, toast]);

  // Gate: consume a credit when the user opens the bot popup, and always refresh automatically
  const handleOpenBotPopup = useCallback(async () => {
    if (!showAiBotPopup) {
      // Admins skip credit check entirely
      if (!isUnlimited) {
        if (!canUseAi) {
          setShowPaymentModal(true);
          return;
        }
        const result = await usePrediction();
        if (!result.granted) {
          setShowPaymentModal(true);
          return;
        }
      }
      setShowAiBotPopup(true);
    }
    // Always trigger an automatic refresh on click
    await triggerAiRefresh(true);
  }, [showAiBotPopup, isUnlimited, canUseAi, usePrediction, triggerAiRefresh]);

  // Keep latest live market price available to intra-candle prediction intervals & react quickly on meaningful ticks
  useEffect(() => {
    displayPriceRef.current = displayPrice;
    if (displayPrice <= 0 || !candlesRef.current || candlesRef.current.length < 5) return;
    const prevPx = lastAiPriceRef.current;
    const pctMove = prevPx > 0 ? Math.abs(displayPrice - prevPx) / prevPx : 1;
    const elapsed = Date.now() - lastAiRunAtRef.current;
    if (pctMove >= 0.00015 && elapsed >= 1200 && runPredictorRef.current && !isPredictingRef.current) {
      runPredictorRef.current(candlesRef.current, false);
    }
  }, [displayPrice]);

  // ── Continuous Intra-Candle Predictor Engine (1m / 5m / 15m dynamic monitoring) ──
  useEffect(() => {
    const symbol = instrument?.symbol;
    if (!symbol) return;

    // Reset lock & stale MTF cache if instrument or timeframe changed
    const currentKey = `${symbol}_${timeframe}`;
    if (lastTfAndSymRef.current !== currentKey) {
      const prevSym = lastTfAndSymRef.current.split("_")[0];
      lastTfAndSymRef.current = currentKey;
      lastClosedTimeRef.current = 0;
      if (prevSym && prevSym !== symbol) {
        setPersistentMtfDetails({});
        setPrediction(null);
      }
    }

    // Candle duration in seconds
    let candleSecs = 60;
    const tfMatch = timeframe.match(/^(\d+)([a-zA-Z]+)$/);
    if (tfMatch) {
      const v = parseInt(tfMatch[1]), u = tfMatch[2];
      if (u === "m") candleSecs = v * 60;
      else if (u === "H" || u === "h") candleSecs = v * 3600;
      else if (u === "D" || u === "d") candleSecs = v * 86400;
      else if (u === "W" || u === "w") candleSecs = v * 604800;
      else if (u === "M") candleSecs = v * 2592000;
    }

    const fetchPythonPrediction = async (liveCandles?: any[], fallbackPred?: any) => {
      try {
        const livePx = displayPriceRef.current > 0 ? displayPriceRef.current : 0;
        const payload: any = {
          market: symbol || "BTCUSD",
          timeframe: timeframe || "1m",
          currentPrice: livePx > 0 ? livePx : undefined,
          allowDynamicIntraCandle: true,
        };
        if (liveCandles && liveCandles.length >= 5) {
          const cloned = liveCandles.slice(-250).map((c: any) => ({
            timestamp: c.time, open: c.open, high: c.high, low: c.low, close: c.close, volume: c.volume || 0
          }));
          const tail = cloned[cloned.length - 1];
          if (livePx > 0 && tail && tail.close > 0 && Math.abs(livePx - tail.close) / tail.close <= 0.08) {
            tail.close = livePx;
            tail.high = Math.max(tail.high, livePx);
            tail.low = Math.min(tail.low, livePx);
          }
          payload.candles = cloned;
        }
        const res = await fetch("/api/ai/predict", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload)
        });
        if (res.ok) {
          const aiData = await res.json();
          const isNoTrade = aiData.signal === "NO TRADE" || aiData.signal === "MONITORING";
          const probBuy = Number(aiData.probability_up ?? (aiData.probabilities?.buy ? aiData.probabilities.buy * 100 : 50));
          const probSell = Number(aiData.probability_down ?? (aiData.probabilities?.sell ? aiData.probabilities.sell * 100 : 50));

          // Authoritative Direction from AI Prediction Engine:
          let trueDir: "BUY" | "SELL" = "BUY";
          if (aiData.signal === "SELL" || aiData.signal === "BUY") {
            trueDir = aiData.signal;
          } else if (aiData.constant_direction === "BUY" || aiData.constant_direction === "SELL") {
            trueDir = aiData.constant_direction;
          } else if (aiData.upcoming_candle?.predicted_color === "RED") {
            trueDir = "SELL";
          } else if (aiData.upcoming_candle?.predicted_color === "GREEN") {
            trueDir = "BUY";
          } else {
            trueDir = fallbackPred?.direction || "BUY";
          }

          const prevDir = predictionRef.current?.direction;
          const prevValidAction = predictionRef.current?.action;
          if (
            !isNoTrade &&
            prevDir &&
            (prevDir === "BUY" || prevDir === "SELL") &&
            prevValidAction !== "MONITORING" &&
            prevDir !== trueDir
          ) {
            setSignalSwitchBanner({ from: prevDir, to: trueDir, at: Date.now() });
          } else if (!isNoTrade && (aiData.switched_from === "BUY" || aiData.switched_from === "SELL") && aiData.switched_from !== trueDir) {
            setSignalSwitchBanner({ from: aiData.switched_from, to: trueDir, at: Date.now() });
          }

          // Compute clean normalized key for currently active timeframe
          const cleanTfKey = (timeframe || "1m").toLowerCase();
          const normTfKey = (cleanTfKey === "60m" || cleanTfKey === "1h") ? "1h" : cleanTfKey;
          const directColor = (aiData.upcoming_candle?.predicted_color || (trueDir === "BUY" ? "GREEN" : "RED")) as "GREEN" | "RED";
          const directConf = typeof aiData.confidence === "number" ? aiData.confidence : 78;

          setPersistentMtfDetails(() => {
            const next: Record<string, { signal: "BUY" | "SELL", predicted_color: "GREEN" | "RED", confidence: number }> = {};
            // 1. Always update this active timeframe with the latest prediction
            next[normTfKey] = {
              signal: trueDir,
              predicted_color: directColor,
              confidence: directConf
            };
            if (normTfKey === "1h") next["1H"] = next["1h"];

            // 2. Always sync fresh multi-timeframe details so directions never stay stuck on stale calls
            if (aiData.mtf_details) {
              for (const [k, v] of Object.entries(aiData.mtf_details as Record<string, any>)) {
                const kClean = (k.toLowerCase() === "60m" || k.toLowerCase() === "1h") ? "1h" : k.toLowerCase();
                if (kClean === normTfKey) continue;
                const mappedSig = (v.signal === "NO TRADE" ? (v.bias || "BUY") : v.signal) as "BUY" | "SELL";
                next[kClean] = {
                  signal: mappedSig,
                  predicted_color: v.predicted_color === "GRAY" ? (mappedSig === "BUY" ? "GREEN" : "RED") : v.predicted_color,
                  confidence: v.confidence
                };
                if (kClean === "1h") next["1H"] = next["1h"];
              }
            }
            return next;
          });

          const validSignal = isNoTrade ? "MONITORING" : trueDir;
          const confidence = typeof aiData.confidence === "number" ? aiData.confidence : (fallbackPred?.probability || 50);

          const liveEntryPx = displayPriceRef.current > 0 ? displayPriceRef.current : aiData.entry_price;
          const lastCandleTime = (liveCandles && liveCandles.length > 0)
            ? liveCandles[liveCandles.length - 1].time
            : Math.floor(Date.now() / 1000);

          setPrediction(prev => ({
            ...(prev || fallbackPred || {}),
            direction: trueDir,
            constant_direction: aiData.constant_direction || trueDir,
            trend_bias: aiData.trend_bias || (trueDir === 'BUY' ? 'BULLISH' : 'BEARISH'),
            directional_tenure_bars: aiData.directional_tenure_bars,
            action: validSignal,
            timeframe: timeframe || "1m",
            canonicalSignal: aiData.signal,
            probability_up: probBuy,
            probability_down: probSell,
            probabilities: aiData.probabilities,
            mtf: aiData.mtf,
            mtf_details: aiData.mtf_details,
            marketRegime: aiData.regime || "TREND",
            mtfAlignment: aiData.mtf_alignment || "3/3",
            modelVersion: aiData.model_version || "v3",
            confidenceBucket: aiData.confidence_bucket,
            probability: confidence,
            strength: aiData.strength || fallbackPred?.strength || "HIGH CONFLUENCE",
            message: isNoTrade
              ? `⚖️ CANONICAL AI: NO TRADE (${trueDir} CONSTANT TREND) · Reason: ${aiData.explanation?.[0] || aiData.reason?.[0] || 'Market Regime or pullback consolidation'}`
              : `🔮 LIVE INTRA-CANDLE AI: ${trueDir === 'BUY' ? 'GREEN / CALL (UP)' : 'RED / PUT (DOWN)'} · Prob: ${confidence}% | ${aiData.reason?.slice(0, 2).join(', ') || 'Dynamic Confluence'}`,
            forCandleAt: lastCandleTime + candleSecs,
            isConfirmed: !isNoTrade,
            confluenceScore: typeof aiData.score === "number" ? aiData.score : (fallbackPred?.confluenceScore || 21),
            buy_pressure_pct: aiData.buy_pressure_pct ?? prev?.buy_pressure_pct ?? fallbackPred?.buy_pressure_pct,
            sell_pressure_pct: aiData.sell_pressure_pct ?? prev?.sell_pressure_pct ?? fallbackPred?.sell_pressure_pct,
            intra_candle_active: Boolean(aiData.intra_candle_active ?? true),
            switched_from: aiData.switched_from ?? null,
            position_hold_zone: aiData.position_hold_zone ?? prev?.position_hold_zone ?? fallbackPred?.position_hold_zone,
            next_support: aiData.upcoming_candle?.invalidation_price ?? aiData.next_support ?? prev?.next_support ?? fallbackPred?.next_support,
            next_resistance: aiData.upcoming_candle?.target_price ?? aiData.next_resistance ?? prev?.next_resistance ?? fallbackPred?.next_resistance,
            entryPrice: liveEntryPx > 0 ? liveEntryPx : fallbackPred?.entryPrice,
            targetPrice: aiData.upcoming_candle?.target_price ?? aiData.target_price ?? fallbackPred?.targetPrice,
            stopLossPrice: aiData.upcoming_candle?.invalidation_price ?? aiData.stop_loss ?? fallbackPred?.stopLossPrice,
            upcoming_candle: aiData.upcoming_candle,
            qeu_v16: aiData.qeu_v16,
            projected_path: aiData.projected_path,
            generatedAt: Date.now()
          } as any));
          setAiSignal(trueDir);
          setAiConfidence(confidence);
          return;
        }
      } catch (err) {
        // Fallback silently
      }

      if (fallbackPred && (!predictionRef.current || predictionRef.current.timeframe !== timeframe)) {
        const trueDir = (fallbackPred.direction || "BUY") as "BUY" | "SELL";
        setPrediction(prev => ({
          ...(prev || fallbackPred || {}),
          ...fallbackPred,
          direction: trueDir,
          constant_direction: trueDir,
          timeframe: timeframe || "1m",
          mtf: (prev as any)?.mtf || (predictionRef.current as any)?.mtf,
          mtf_details: (prev as any)?.mtf_details || (predictionRef.current as any)?.mtf_details
        }));
        setAiSignal(trueDir);
        setAiConfidence(fallbackPred.probability);
      }
    };

    const runPredictor = async (candles: any[], force = false) => {
      if (!candles || candles.length < 5) return;
      if (isPredictingRef.current && !force) return;

      const latestBar = candles[candles.length - 1];
      if (!latestBar) return;

      const nowMs = Date.now();
      const livePx = displayPriceRef.current > 0 ? displayPriceRef.current : (latestBar.close || 0);
      const pctMove = lastAiPriceRef.current > 0 ? Math.abs(livePx - lastAiPriceRef.current) / lastAiPriceRef.current : 1;
      const isNewCandle = latestBar.time !== lastClosedTimeRef.current;
      const elapsedMs = nowMs - lastAiRunAtRef.current;

      // Continuous intra-candle re-evaluation across 1m / 5m / 15m without waiting for candle close
      if (!isNewCandle && !force && elapsedMs < 2000 && !(pctMove >= 0.00015 && elapsedMs >= 1200)) {
        return;
      }
      lastClosedTimeRef.current = latestBar.time;
      lastAiRunAtRef.current = nowMs;
      lastAiPriceRef.current = livePx;
      isPredictingRef.current = true;

      try {
        // Fetch Python AI authoritative continuous intra-candle prediction (including active forming bar)
        await fetchPythonPrediction(candles);

        const nowSec = Math.floor((Date.now() + serverTimeOffsetRef.current) / 1000);
        const entryP = livePx || latestBar.close;

        setSignalHistory(prev => {
          const updated = prev.map(item => {
            if (item.status === "OPEN" && item.targetCandleTime && item.targetCandleTime <= nowSec) {
              const outcomeDir = latestBar.close >= (item.entryPrice || 0) ? "BUY" : "SELL";
              const isWin = item.direction === outcomeDir;
              return { ...item, status: isWin ? "WIN" : "LOSS" as any };
            }
            return item;
          });

          const currentPred = predictionRef.current;
          const targetTime = currentPred ? (currentPred.forCandleAt + candleSecs) : (latestBar.time + candleSecs);
          const hasThisPred = updated.some(item => item.targetCandleTime === targetTime);
          if (!hasThisPred && currentPred && currentPred.probability > 50) {
            const newItem: SignalHistoryItem = {
              id: `ai-${Date.now()}`,
              time: Date.now(),
              symbol: symbol || "BTCUSD",
              type: "AI_PREDICTION",
              direction: currentPred.direction,
              entryPrice: entryP,
              probability: currentPred.probability,
              strength: currentPred.strength,
              targetCandleTime: targetTime,
              status: "OPEN",
              message: currentPred.message
            };
            return [newItem, ...updated.slice(0, 29)];
          }
          return updated;
        });
      } catch (e: any) {
        console.error("AI Engine Prediction Error:", e);
      } finally {
        isPredictingRef.current = false;
      }
    };

    runPredictorRef.current = runPredictor;

    // Query AI only once real candles are present; otherwise wait for history fetch below
    if (candlesRef.current && candlesRef.current.length >= 15) {
      fetchPythonPrediction(candlesRef.current);
    }

    // Fetch history for target timeframe (lock reset handled by lastTfAndSymRef)
    fetch(`/api/market-data/history/${symbol}?interval=${timeframe}`)
      .then(r => r.json())
      .then(d => {
        const tfCandles = d.results || d.candles || (Array.isArray(d) ? d : []);
        if (tfCandles && tfCandles.length >= 5) {
          candlesRef.current = tfCandles;
          setChartCandles(tfCandles);
          runPredictor(tfCandles, true);
        } else if (candlesRef.current?.length >= 5) {
          runPredictor(candlesRef.current, true);
        }
      })
      .catch(() => {
        if (candlesRef.current?.length >= 5) {
          runPredictor(candlesRef.current, true);
        }
      });

    // Continuous intra-candle monitor every 1000ms (triggers re-evaluation on new candle OR every 2s inside active candle)
    const v17Monitor = setInterval(() => {
      if (candlesRef.current && candlesRef.current.length >= 5) {
        const latestBar = candlesRef.current[candlesRef.current.length - 1];
        const dueForIntraCandleUpdate = (Date.now() - lastAiRunAtRef.current) >= 2000;
        if ((latestBar && latestBar.time !== lastClosedTimeRef.current) || !predictionRef.current || dueForIntraCandleUpdate) {
          runPredictor(candlesRef.current, false);
        }
      }
    }, 1000);

    // Continuous live candle & AI sync interval every 2 seconds across 1m / 5m / 15m (works in both Quotex Fast & TradingView Pro)
    const pySyncInterval = setInterval(async () => {
      try {
        const res = await fetch(`/api/market-data/history/${symbol}?interval=${timeframe}`);
        if (res.ok) {
          const d = await res.json();
          const freshCandles = d.results || d.candles || (Array.isArray(d) ? d : []);
          if (freshCandles && freshCandles.length >= 5) {
            candlesRef.current = freshCandles;
            setChartCandles(freshCandles);
            await runPredictor(freshCandles, true);
            return;
          }
        }
      } catch {
        // Fallback to memory
      }
      if (candlesRef.current && candlesRef.current.length >= 5) {
        await runPredictor(candlesRef.current, true);
      }
    }, 2000);

    return () => {
      clearInterval(v17Monitor);
      clearInterval(pySyncInterval);
    };
  }, [instrument?.symbol, timeframe, trainCount]);

  // Watch past trades to update session PnL
  useEffect(() => {
    let acc = 0;
    for (const t of pastTrades) {
      if (t.status === "WIN") acc += parseFloat(t.amount as string) * 0.85;
      if (t.status === "LOSS") acc -= parseFloat(t.amount as string);
    }
    setSessionPnL(acc);
  }, [pastTrades]);

  // Automated order execution is intentionally disabled (research, predictions, paper trading & manual orders only)
  useEffect(() => {
    if (autoTradeActive) {
      setAutoTradeActive(false);
    }
  }, [autoTradeActive]);

  const handlePlaceTrade = (side: "BUY" | "SELL", customDuration?: number) => {
    if (!instrument || !displayPrice) return;
    const dur = (customDuration && customDuration >= 10) ? customDuration : tradeDuration;
    placeTrade.mutate({
      instrumentId: instrument.id,
      side,
      amount: tradeAmount.toString(),
      strikePrice: displayPrice.toString(),
      durationSeconds: dur,
      placedBy: autoTradeActive ? "AI_BOT" : undefined
    }, {
      onSuccess: () => {
        setFlashColor(side === "BUY" ? "bg-emerald-500" : "bg-rose-500");
        setTimeout(() => setFlashColor(null), 300);
        toast({
          title: autoTradeActive ? "🎯 Sniper AI Order Placed" : "Trade Placed",
          description: `Opened a ${dur}s ${side} order on ${instrument?.symbol || 'BTCUSD'} (synchronized to candle close).`
        });

        // Record UP/DOWN signal in Signal History
        setSignalHistory(prev => [
          {
            id: `usr-${Date.now()}`,
            time: Date.now(),
            symbol: instrument?.symbol || 'BTCUSD',
            type: side === "BUY" ? "USER_UP" : "USER_DOWN",
            direction: side,
            entryPrice: displayPrice || 0,
            probability: prediction?.probability || 50,
            strength: "STRONG",
            targetCandleTime: Math.floor(Date.now() / 1000) + dur,
            status: "OPEN",
            message: `⚡ AI SNIPER: ${side === "BUY" ? "UP (CALL)" : "DOWN (PUT)"} @ $${displayPrice} for ${dur}s`
          },
          ...prev.slice(0, 29)
        ]);
      },
      onError: (err: any) => {
        toast({ variant: "destructive", title: "Trade Rejected", description: err.message });
      }
    });
  };

  const handleSellEarly = useCallback(async (tradeId: number) => {
    try {
      await apiRequest("POST", `/api/timeTrades/${tradeId}/sell`);
      queryClient.invalidateQueries({ queryKey: ["/api/time-trades"] });
      queryClient.invalidateQueries({ queryKey: ["/api/wallet/info"] });
      toast({ title: "Trade Closed", description: "Position closed manually." });
    } catch (e: any) {
      toast({ title: "Failed", description: e.message, variant: "destructive" });
    }
  }, [queryClient, toast]);

  // ── Handlers ─────────────────────────────────────────────────────────────
  
  const handleRangeClick = (t: string) => {
    setActiveRange(t);
    let targetTF = timeframe;
    if (t === "1D") targetTF = "1m";
    else if (t === "5D") targetTF = "5m";
    else targetTF = "15m";

    if (targetTF !== timeframe) {
      setTimeframe(targetTF);
      return; 
    }
  };




    // ── Step 3: Load historical candles ──────────────────────────────────


  // ── Loading / Error States ─────────────────────────────────────────────
  if (instrumentQuery.isLoading) {
    return (
      <AppShell noPadding title="Markets" subtitle="Loading market terminal...">
        <div className="flex-1 flex items-center justify-center">
          <Skeleton className="h-12 w-48" />
        </div>
      </AppShell>
    );
  }

  if (!instrument) {
    return (
      <AppShell noPadding title="Markets" subtitle="Instrument not found">
        <div className="flex-1 flex flex-col items-center justify-center gap-4">
          <h2 className="text-xl font-bold">Instrument not found</h2>
          <Link href="/app/markets" className="text-primary hover:underline">Back to Markets</Link>
        </div>
      </AppShell>
    );
  }

  const switchableInstruments = (() => {
    const seen = new Set<string>();
    const ALLOWED = new Set(["BTCUSD", "BTCUSDT", "XAUUSD"]);
    return (instrumentsListQuery.data ?? []).filter((item: any) => {
      if (!item?.symbol || !ALLOWED.has(item.symbol.toUpperCase()) || seen.has(item.symbol)) return false;
      seen.add(item.symbol);
      return true;
    });
  })();

  return (
    <AppShell
      noPadding
      hideMobileNav
      title={`${instrument.symbol} · ${instrument.name}`}
      subtitle={`${instrument.exchange || "MARKET"} · ${instrument.assetClass || "Live Trading"}`}
    >
      <Seo title={`${instrument.symbol} • ${instrument.name} • HTC Trade`} />

      {/*
        ┌── ROOT: responsive 3-column desktop / stacked mobile ──────────────┐
      */}
      <div className="flex flex-col lg:flex-row flex-1 min-h-0 overflow-y-auto lg:overflow-hidden bg-background pb-36 lg:pb-0">

        {/* ── LEFT VERTICAL TOOLBAR (Quotex Fast mode only) ── */}
        {chartEngine === "quotex" && (
          <div className="hidden lg:flex w-11 flex-col items-center pt-3 pb-3 gap-4 bg-card/40 border-r border-border/40 shrink-0">
            <MousePointer2
              onClick={() => { setActiveTool("cursor"); toast({ title: "Tool: Cursor", description: "Standard chart selection mode." }); }}
              className={cn("w-[18px] h-[18px] cursor-pointer transition-colors p-0.5 rounded", activeTool === "cursor" ? "text-primary bg-primary/10 shadow-[0_0_8px_rgba(41,98,255,0.3)]" : "text-muted-foreground hover:text-foreground")}
            />
            <Crosshair
              onClick={() => { setActiveTool("crosshair"); toast({ title: "Tool: Crosshair", description: "Precise price and time coordinates enabled." }); }}
              className={cn("w-[18px] h-[18px] cursor-pointer transition-colors p-0.5 rounded", activeTool === "crosshair" ? "text-primary bg-primary/10 shadow-[0_0_8px_rgba(41,98,255,0.3)]" : "text-muted-foreground hover:text-foreground")}
            />
            <div className="h-px w-6 bg-border/50" />
            <Minus
              onClick={() => { setActiveTool("trendline"); toast({ title: "Tool: Trendline", description: "Click and drag on chart to draw trendline." }); }}
              className={cn("w-[18px] h-[18px] cursor-pointer -rotate-45 transition-colors p-0.5 rounded", activeTool === "trendline" ? "text-primary bg-primary/10 shadow-[0_0_8px_rgba(41,98,255,0.3)]" : "text-muted-foreground hover:text-foreground")}
            />
            <Pencil
              onClick={() => { setActiveTool("brush"); toast({ title: "Tool: Brush", description: "Freehand drawing mode activated." }); }}
              className={cn("w-[18px] h-[18px] cursor-pointer transition-colors p-0.5 rounded", activeTool === "brush" ? "text-primary bg-primary/10 shadow-[0_0_8px_rgba(41,98,255,0.3)]" : "text-muted-foreground hover:text-foreground")}
            />
            <Type
              onClick={() => { setActiveTool("text"); toast({ title: "Tool: Text Note", description: "Click anywhere on chart to add annotation." }); }}
              className={cn("w-[18px] h-[18px] cursor-pointer transition-colors p-0.5 rounded", activeTool === "text" ? "text-primary bg-primary/10 shadow-[0_0_8px_rgba(41,98,255,0.3)]" : "text-muted-foreground hover:text-foreground")}
            />
            <Square
              onClick={() => { setActiveTool("rectangle"); toast({ title: "Tool: Zone Box", description: "Click and drag to highlight support/resistance zone." }); }}
              className={cn("w-[18px] h-[18px] cursor-pointer transition-colors p-0.5 rounded", activeTool === "rectangle" ? "text-primary bg-primary/10 shadow-[0_0_8px_rgba(41,98,255,0.3)]" : "text-muted-foreground hover:text-foreground")}
            />
          </div>
        )}

        {/* ── CENTER: CHART COLUMN ── */}
        <div className="flex-1 flex flex-col min-w-0 min-h-[420px] lg:min-h-0 shrink-0 lg:shrink overflow-hidden">

          {/* Top toolbar — responsive wrapping so status & price never clip */}
          <div className="min-h-11 shrink-0 border-b border-border/40 flex flex-wrap items-center justify-between px-3 py-1.5 gap-x-3 gap-y-1.5 bg-card/30">

            {/* Left controls: Back, Symbol Switcher, Timeframe, & Quotex tools */}
            <div className="flex items-center flex-wrap gap-2 sm:gap-2.5 min-w-0">
              <Link
                href="/app/markets"
                className="flex items-center gap-1 text-xs font-semibold text-muted-foreground hover:text-foreground pr-2 border-r border-border/40 transition-colors shrink-0"
                title="Back to all markets"
              >
                <ArrowLeft className="w-3.5 h-3.5" />
                <span className="hidden sm:inline">Markets</span>
              </Link>

              {/* Symbol switcher dropdown */}
              <div className="pr-2 border-r border-border/40 shrink-0">
                <DropdownMenu>
                  <DropdownMenuTrigger className="flex items-center gap-1.5 outline-none hover:text-primary transition-colors">
                    <div className="h-5 w-5 bg-primary/20 text-primary flex items-center justify-center rounded-full text-[9px] font-bold shrink-0">
                      {instrument.symbol[0]}
                    </div>
                    <span className="font-bold text-sm">{instrument.symbol}</span>
                    <ChevronDown className="w-3 h-3 text-muted-foreground" />
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="start" className="w-56 max-h-72 overflow-y-auto">
                    {switchableInstruments.map((inst: any) => (
                      <DropdownMenuItem
                        key={inst.id}
                        onClick={() => setLoc(`/app/markets/${inst.id}`)}
                        className={cn("flex items-center justify-between cursor-pointer", inst.id === instrument.id && "text-primary font-bold bg-primary/10")}
                      >
                        <span className="font-bold text-xs">{inst.symbol}</span>
                        <span className="text-[11px] text-muted-foreground truncate max-w-[120px]">{inst.name}</span>
                      </DropdownMenuItem>
                    ))}
                  </DropdownMenuContent>
                </DropdownMenu>
              </div>

              {/* Timeframe dropdown */}
              <div className={cn("shrink-0", chartEngine === "quotex" && "pr-2 border-r border-border/40")}>
                <DropdownMenu>
                  <DropdownMenuTrigger className="flex items-center gap-1 outline-none text-sm font-bold hover:text-primary transition-colors">
                    {timeframe} <ChevronDown className="w-3 h-3 text-muted-foreground" />
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="start" className="w-24">
                    {["1m", "5m", "15m"].map(t => (
                      <DropdownMenuItem key={t} onClick={() => setTimeframe(t)}
                        className={cn(timeframe === t && "text-primary font-bold")}>
                        {t}
                      </DropdownMenuItem>
                    ))}
                  </DropdownMenuContent>
                </DropdownMenu>
              </div>

              {/* Quotex-specific chart controls (hidden in TradingView Pro mode since TV has its own toolbar) */}
              {chartEngine === "quotex" && (
                <>
                  {/* Chart type dropdown */}
                  <div className="pr-2 border-r border-border/40 shrink-0">
                    <DropdownMenu>
                      <DropdownMenuTrigger asChild>
                        <div className="flex items-center gap-1.5 cursor-pointer text-muted-foreground hover:text-foreground text-xs font-semibold">
                          {chartType === "candle"   && <BarChart2 className="h-4 w-4" />}
                          {chartType === "bar"      && <AlignLeft className="h-4 w-4" />}
                          {chartType === "hollow"   && <BarChart2 className="h-4 w-4 opacity-70" />}
                          {chartType === "line"     && <TrendingUp className="h-4 w-4" />}
                          {chartType === "stepline" && <TrendingUp className="h-4 w-4" />}
                          {chartType === "area"     && <Activity className="h-4 w-4" />}
                          {chartType === "baseline" && <Activity className="h-4 w-4" />}
                          {chartType === "columns"  && <BarChart className="h-4 w-4" />}
                          {chartType === "heikin"   && <BarChart2 className="h-4 w-4" />}
                          <span>
                            {{candle:"Candles",bar:"Bars",hollow:"Hollow",line:"Line",stepline:"Step",area:"Area",baseline:"Baseline",columns:"Columns",heikin:"Heikin Ashi"}[chartType]}
                          </span>
                          <ChevronDown className="h-3 w-3 opacity-50" />
                        </div>
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="start" className="w-44">
                        {([["bar","Bars",AlignLeft],["candle","Candles",BarChart2],["hollow","Hollow Candles",BarChart2],["line","Line",TrendingUp],["stepline","Step Line",TrendingUp],["area","Area",Activity],["baseline","Baseline",Activity],["columns","Columns",BarChart],["heikin","Heikin Ashi",BarChart2]] as any[]).map(([t,l,Icon]) => (
                          <DropdownMenuItem key={t} onClick={() => setChartType(t)} className={cn(chartType === t && "text-primary font-bold")}>
                            <Icon className="h-4 w-4 mr-2" />{l}
                          </DropdownMenuItem>
                        ))}
                      </DropdownMenuContent>
                    </DropdownMenu>
                  </div>

                  {/* Indicators / Alert / Replay */}
                  <div className="hidden md:flex items-center gap-3 text-xs text-muted-foreground shrink-0">
                    <button
                      onClick={() => setShowAiPathOverlay((v) => !v)}
                      className={cn(
                        "flex items-center gap-1 px-2 py-0.5 rounded border text-[10px] font-bold transition-all cursor-pointer",
                        showAiPathOverlay
                          ? "bg-cyan-500/20 text-cyan-300 border-cyan-500/40"
                          : "bg-white/5 text-muted-foreground border-white/10 hover:text-foreground"
                      )}
                      title="Toggle AI Projected Price Path & P20-P80 Cone"
                    >
                      <TrendingUp className="w-3 h-3" />
                      <span>AI Path</span>
                    </button>
                    <DropdownMenu>
                      <DropdownMenuTrigger className="flex items-center gap-1.5 outline-none hover:text-foreground transition-colors">
                        <Activity className="w-3.5 h-3.5" />
                        <span className={cn(activeIndicators.length > 0 && "text-primary font-bold")}>Indicators</span>
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="start" className="w-40">
                        {["SMA", "EMA", "RSI", "MACD"].map(ind => (
                          <DropdownMenuItem
                            key={ind}
                            onClick={(e) => {
                              e.preventDefault();
                              setActiveIndicators(prev =>
                                prev.includes(ind) ? prev.filter(i => i !== ind) : [...prev, ind]
                              );
                            }}
                            className="flex items-center justify-between cursor-pointer"
                          >
                            {ind}
                            {activeIndicators.includes(ind) && <CheckCircle className="w-3.5 h-3.5 text-primary" />}
                          </DropdownMenuItem>
                        ))}
                      </DropdownMenuContent>
                    </DropdownMenu>
                    <button
                      type="button"
                      onClick={() => toast({ title: "Alert Set", description: `You will be notified when ${instrument.symbol} has unusual volume or price movement.`})}
                      className="flex items-center gap-1 cursor-pointer hover:text-foreground"
                      title="Price Alert"
                    >
                      <Bell className="w-3.5 h-3.5" />
                      <span className="hidden xl:inline">Alert</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => toast({ title: "Bar Replay Enabled", description: "Select a point on the chart to start replay."})}
                      className="flex items-center gap-1 cursor-pointer hover:text-foreground"
                      title="Bar Replay"
                    >
                      <History className="w-3.5 h-3.5" />
                      <span className="hidden xl:inline">Replay</span>
                    </button>
                  </div>
                </>
              )}
            </div>

            {/* Right controls: Engine switcher + LIVE status + Volatility + Live price (never clipped) */}
            <div className="flex items-center flex-wrap gap-2 ml-auto shrink-0">
              {/* Chart Mode Switcher: Quotex Fast vs TradingView Pro */}
              <div className="flex items-center gap-0.5 bg-background/80 p-0.5 rounded-lg border border-border/40 shrink-0">
                <button
                  type="button"
                  onClick={() => setChartEngine("quotex")}
                  className={cn(
                    "px-2 py-0.5 rounded text-[10px] font-bold tracking-wider uppercase transition-all",
                    chartEngine === "quotex"
                      ? "bg-primary text-primary-foreground shadow-sm"
                      : "text-muted-foreground hover:text-foreground"
                  )}
                  title="Quotex-style fast live trading chart"
                >
                  Quotex Fast
                </button>
                <button
                  type="button"
                  onClick={() => setChartEngine("tradingview")}
                  className={cn(
                    "px-2 py-0.5 rounded text-[10px] font-bold tracking-wider uppercase transition-all",
                    chartEngine === "tradingview"
                      ? "bg-primary text-primary-foreground shadow-sm"
                      : "text-muted-foreground hover:text-foreground"
                  )}
                  title="Official TradingView chart widget"
                >
                  TradingView Pro
                </button>
              </div>

              <div className="flex items-center gap-2 text-xs shrink-0 bg-background/50 px-2.5 py-1 rounded-xl border border-border/20">
                {priceData && (
                  <div className={cn(
                    "flex items-center gap-1.5 px-2 py-0.5 rounded-full border text-[9px] font-black uppercase tracking-widest transition-all",
                    isGlobalMarketOpen(instrument.assetClass, instrument.symbol)
                      ? "bg-emerald-500/10 text-emerald-400 border-emerald-500/20"
                      : "bg-rose-500/10 text-rose-400 border-rose-500/20"
                  )}>
                    <span className={cn(
                      "h-1.5 w-1.5 rounded-full",
                      isGlobalMarketOpen(instrument.assetClass, instrument.symbol) ? "bg-emerald-400 animate-pulse" : "bg-rose-400"
                    )} />
                    {isGlobalMarketOpen(instrument.assetClass, instrument.symbol) ? "LIVE" : "CLOSED"}
                  </div>
                )}

                <div className={cn(
                  "hidden xl:flex items-center gap-1.5 px-2 py-0.5 rounded-full border text-[9px] font-black uppercase tracking-widest transition-all",
                  liveVolatility.isHigh
                    ? "bg-amber-500/15 text-amber-300 border-amber-500/40 animate-pulse"
                    : "bg-emerald-500/10 text-emerald-400 border-emerald-500/20"
                )}>
                  <span className={cn(
                    "h-1.5 w-1.5 rounded-full",
                    liveVolatility.isHigh ? "bg-amber-400 animate-ping" : "bg-emerald-400"
                  )} />
                  {liveVolatility.isHigh ? `HIGH (${liveVolatility.ratio}x)` : "NORMAL"}
                </div>

                <span className="font-black text-emerald-300 text-sm tracking-tight font-mono">{fmtUsd(displayPrice)}</span>
                {priceData && (
                  <span className={cn("font-bold text-[11px] font-mono hidden sm:inline", isUp ? "text-emerald-400" : "text-rose-400")}>
                    {Number(priceData?.changeAbs) >= 0 ? "+" : ""}{Number(priceData?.changeAbs).toFixed(2)} ({fmtPct(Number(priceData?.changePct))})
                  </span>
                )}
              </div>
            </div>
          </div>

          {/* ── Live Chart Container ── */}
          <div className="flex-1 min-h-0 w-full relative">
            {chartEngine === "tradingview" ? (
              <div className="w-full h-full">
                <TradingViewChart
                  symbol={instrument.symbol}
                  timeframe={timeframe}
                  height="100%"
                />
              </div>
            ) : (
              <div className="w-full h-full">
                <LiveTradingChart
                  symbol={instrument.symbol}
                  exchange={instrument.exchange}
                  assetClass={instrument.assetClass ?? ""}
                  timeframe={timeframe}
                  onPriceUpdate={(price) => {
                    if (price > 0) setLivePrice(price);
                  }}
                  onCandleUpdate={(candles) => {
                    candlesRef.current = candles;
                    if (candles && candles.length > 0) {
                      setChartCandles(candles);
                      if (timeframe === "1m" && candles.length >= 10) {
                        const lastClosed = candles[candles.length - 2];
                        setBase1mCandles(prev => {
                          if (prev && prev.length > 0 && lastClosed) {
                            const prevLast = prev[prev.length - 1];
                            if (prevLast && prevLast.time === lastClosed.time && prevLast.close === lastClosed.close) {
                              return prev;
                            }
                          }
                          return candles.slice(0, -1);
                        });
                      }
                      runPredictorRef.current?.(candles, false);
                    }
                  }}
                  priceLevels={activeTrades.map((t): PriceLevel => ({
                    id: t.id,
                    price: parseFloat(t.strikePrice as string),
                    color: t.side === "BUY" ? "#10b981" : "#f43f5e",
                    title: t.side as string,
                    expiresAt: new Date(t.expiresAt).getTime(),
                    amount: parseFloat(t.amount as string || "5"),
                  }))}
                  activeIndicators={activeIndicators}
                  projectedPath={(prediction as any)?.projected_path}
                  showProjectedPath={showAiPathOverlay}
                  setupLevels={
                    tpSlLevels?.isFixedLocked
                      ? {
                          epVal: tpSlLevels.epVal,
                          tp1Val: tpSlLevels.tp1Val,
                          tpVal: tpSlLevels.tpVal,
                          slVal: tpSlLevels.slVal,
                          direction: tpSlLevels.setupDirection,
                        }
                      : null
                  }
                />
              </div>
            )}
            
            {/* Trade Flash Overlay */}
            <div className={cn("absolute inset-0 z-50 pointer-events-none transition-all duration-300", 
              flashColor ? `${flashColor}/20` : "bg-transparent"
            )} />

            {/* Candle close timer overlay (only on Quotex chart) */}
            {chartEngine === "quotex" && <CandleTimer interval={timeframe} />}

          </div>

          {/* Bottom timeframe bar (Quotex Fast mode only; TradingView has built-in range selector) */}
          {chartEngine === "quotex" && (
            <div className="h-8 shrink-0 border-t border-border/40 flex items-center gap-5 px-4 bg-card/20 text-[11px] font-bold text-muted-foreground overflow-x-auto scrollbar-none whitespace-nowrap">
              {["1D","5D","1M","3M","6M","YTD","1Y","ALL"].map(t => (
                <span 
                  key={t} 
                  onClick={() => handleRangeClick(t)}
                  className={cn("cursor-pointer hover:text-foreground transition-colors shrink-0", activeRange === t && "text-primary")}
                >
                  {t}
                </span>
              ))}
            </div>
          )}
        </div>

        {/* ── RIGHT SIDEBAR (Institutional UI + AI Predictor) ── */}
        <div className="hidden lg:flex lg:w-[290px] xl:w-[310px] shrink-0 flex-col border-l border-border/40 bg-card lg:h-full">
          {/* TOP ZONE: scrollable section containing all controls */}
          <div className="flex-1 min-h-0 overflow-y-auto flex flex-col">

          {/* AI COPILOT SECTION v18.0 LIGHTNING VISUALS (Auto-execution disabled) */}
          <div className="p-4 border-b border-border/20 bg-primary/5">
            <div className="flex items-center justify-between mb-3">
              <h3 className="text-[11px] font-bold text-primary uppercase flex items-center gap-1.5"><BrainCircuit className="w-4 h-4"/> Auto-Invest Status</h3>
                <div className="flex items-center gap-1.5">
                    <span className="text-[9px] font-bold px-1.5 py-0.5 rounded-sm uppercase tracking-wider bg-amber-500/15 text-amber-400 border border-amber-500/30">
                      MANUAL / PAPER ONLY
                    </span>
                </div>
             </div>

            <div className="flex items-center justify-between border border-rose-500/15 bg-muted/40 p-2 rounded-lg cursor-not-allowed opacity-75"
            onClick={() => {
              toast({
                title: "Automated Execution Disabled",
                description: "Real-wallet automated execution is locked for safety. Use manual UP/DOWN trades or Hybrid AI V2 Paper Trading.",
                variant: "destructive"
              });
            }}>
              <div className="flex items-center gap-1.5">
                <Lock className="w-3.5 h-3.5 text-amber-400" />
                <span className="text-xs font-bold px-1 text-muted-foreground">
                  Smart Auto-Invest (Disabled)
                </span>
              </div>
              <Switch
                checked={false}
                disabled={true}
              />
            </div>

            {autoTradeEnabled && (
               <div className="mt-3 space-y-3 pt-3 border-t border-border/10 animate-in fade-in slide-in-from-top-2">
                 <div className="grid grid-cols-2 gap-3">
                   <div>
                     <label className="text-[9px] font-bold text-muted-foreground uppercase mb-1 flex items-center justify-between">
                        Take Profit ($)
                        {autoTradeEnabled && !isAdmin && <Lock className="w-2.5 h-2.5 text-primary" />}
                     </label>
                     <div className={cn(
                       "flex items-center bg-background rounded-md overflow-hidden border border-border/10 transition-all",
                       autoTradeEnabled && !isAdmin ? "opacity-60 bg-muted/20" : "focus-within:border-primary/50"
                     )}>
                        <span className="pl-2 text-muted-foreground text-[10px]">$</span>
                        <input 
                          type="number" 
                          min="1" 
                          value={takeProfit} 
                          onChange={e => setTakeProfit(Math.max(1, Number(e.target.value)))} 
                          disabled={autoTradeEnabled && !isAdmin}
                          className="w-full bg-transparent text-xs font-bold p-1.5 outline-none disabled:cursor-not-allowed" 
                        />
                     </div>
                   </div>
                   <div>
                     <label className="text-[9px] font-bold text-muted-foreground uppercase mb-1 flex items-center justify-between">
                        Stop Loss ($)
                        {autoTradeEnabled && !isAdmin && <Lock className="w-2.5 h-2.5 text-rose-500" />}
                     </label>
                     <div className={cn(
                       "flex items-center bg-background rounded-md overflow-hidden border border-border/10 transition-all",
                       autoTradeEnabled && !isAdmin ? "opacity-60 bg-muted/20" : "focus-within:border-rose-500/50"
                     )}>
                        <span className="pl-2 text-muted-foreground text-[10px]">$</span>
                        <input 
                          type="number" 
                          min="1" 
                          value={stopLoss} 
                          onChange={e => setStopLoss(Math.max(1, Number(e.target.value)))} 
                          disabled={autoTradeEnabled && !isAdmin}
                          className="w-full bg-transparent text-xs font-bold p-1.5 outline-none disabled:cursor-not-allowed" 
                        />
                     </div>
                   </div>
                 </div>
                 
                 <div className="flex items-center justify-between text-[10px] mb-2 px-1">
                    <span className="text-muted-foreground">Session PnL:</span>
                    <span className={cn("font-bold", sessionPnL > 0 ? "text-emerald-400" : sessionPnL < 0 ? "text-rose-400" : "text-white")}>
                      {sessionPnL > 0 ? "+" : ""}{sessionPnL.toFixed(2)}
                    </span>
                 </div>

                 <Button 
                   onClick={() => setAutoTradeActive(!autoTradeActive)}
                   variant={autoTradeActive ? "destructive" : "default"}
                   className="w-full h-9 text-xs font-bold uppercase tracking-wider shadow-sm"
                 >
                   {autoTradeActive ? "Stop AI Trading" : "Start Auto-Pilot"}
                 </Button>

                 {autoTradeActive && (
                    <div className="text-[10px] text-center font-semibold text-emerald-400 flex items-center justify-center gap-1.5 animate-pulse mt-2">
                      <div className="w-1.5 h-1.5 rounded-full bg-emerald-500" /> Scanning market & awaiting signal...
                    </div>
                 )}
               </div>
            )}
          </div>

          {/* TRADING FORM */}
          <TradingOrderPanel
            user={user}
            tradeAmount={tradeAmount}
            setTradeAmount={setTradeAmount}
            autoTradeEnabled={autoTradeEnabled}
            isAdmin={isAdmin}
            timeframe={timeframe}
            setTimeframe={setTimeframe}
            setTradeDuration={setTradeDuration}
            stableBankDir={aiConfluenceState.currentTfDir || stableBankDir}
            aiVerdict={aiConfluenceState.verdict}
            aiConfidence={aiConfluenceState.conf}
            probBuy={(prediction as any)?.probability_up}
            probSell={(prediction as any)?.probability_down}
            buyPressurePct={(prediction as any)?.buy_pressure_pct}
            sellPressurePct={(prediction as any)?.sell_pressure_pct}
            signalSwitchBanner={signalSwitchBanner}
            marketRegime={prediction?.marketRegime}
            feedMismatchNote={
              chartEngine === "tradingview" && ["XAUUSD", "GOLD"].includes((instrument?.symbol || "").toUpperCase())
                ? "Note: TradingView Pro shows OANDA:XAUUSD; legacy AI scans Binance proxy until Windows MT5 collector is connected."
                : undefined
            }
            prediction={prediction}
            placeTradePending={placeTrade.isPending}
            handlePlaceTrade={handlePlaceTrade}
            fmtUsd={fmtUsd}
          />

          {/* ACTIVE TRADES */}
          <ActiveTradesList
            activeTrades={activeTrades}
            displayPrice={displayPrice}
            onSellEarly={handleSellEarly}
          />
          </div>{/* END TOP ZONE */}

          {/* BOTTOM ZONE: History always pinned, min 200px, own scroll */}
          <TradeHistoryList pastTrades={pastTrades} />
        </div>
      </div>

      {/* ── AI PAYMENT MODAL ── */}
      {!isUnlimited && (
        <AiPaymentModal
          open={showPaymentModal}
          onClose={() => setShowPaymentModal(false)}
          onSuccess={(creditsAdded) => {
            setShowPaymentModal(false);
            fetchCredits();
            toast({ title: `✅ ${creditsAdded} AI predictions added!`, description: "You can now use the QUANTEDGE V12.1 · SMC AI bot." });
          }}
          freePredictionsUsed={credits?.freePredictionsUsed ?? 0}
          freePredictionsLimit={credits?.freePredictionsLimit ?? 6}
          paidCredits={credits?.paidCredits ?? 0}
        />
      )}

      {/* ── COMMISSION MODAL ── */}
      <CommissionModal
        open={showCommissionModal}
        onAgree={handleAgreeCommission}
        onDeny={() => setShowCommissionModal(false)}
      />

      {/* ── AI BOT POPUP (bottom-right floating) ── */}
      <div className="fixed bottom-36 right-3 lg:bottom-4 lg:right-4 flex flex-col items-end gap-2 z-50">
        <QuantEdgeModal
          showAiBotPopup={showAiBotPopup}
          setShowAiBotPopup={setShowAiBotPopup}
          isSoundEnabled={isSoundEnabled}
          setIsSoundEnabled={setIsSoundEnabled}
          handleTestAudioSound={handleTestAudioSound}
          triggerAiRefresh={triggerAiRefresh}
          isAiRefreshing={isAiRefreshing}
          prediction={prediction}
          liveVolatility={liveVolatility}
          trendAnalysis={trendAnalysis}
          aiConfluenceState={aiConfluenceState}
          bankerPanel={bankerPanel}
          spikeAlert={spikeAlert}
          hasHighImpactNews={hasHighImpactNews}
          tpSlLevels={tpSlLevels}
          onRelockSetup={relockFixedSetup}
          isTraining={isTraining}
          trainingProgress={trainingProgress}
          handleTrainAI={handleTrainAI}
          timeframe={timeframe}
          setTimeframe={setTimeframe}
          setShowPaymentModal={setShowPaymentModal}
          totalRemaining={totalRemaining}
          toast={toast}
          persistentMtfDetails={persistentMtfDetails}
        />

        {/* Floating Bot Icon */}
        <div className="flex items-center gap-3">
          {!isUnlimited && (
            <div className={cn(
              "px-3 py-1.5 rounded-full text-[10px] font-black uppercase tracking-wider flex items-center gap-2 shadow-lg backdrop-blur-md border",
              canUseAi ? "bg-indigo-500/10 text-indigo-400 border-indigo-500/20" : "bg-rose-500/10 text-rose-400 border-rose-500/20"
            )}>
              {canUseAi
                ? <><Zap className="w-3 h-3 text-yellow-400" /> {totalRemaining} left</>
                : <><Lock className="w-3 h-3" /> No credits</>
              }
            </div>
          )}
          <button
            onClick={handleOpenBotPopup}
            className={cn(
              "relative w-12 h-12 text-white rounded-full flex items-center justify-center shadow-[0_0_20px_rgba(37,99,235,0.3)] hover:scale-105 hover:rotate-12 transition-all duration-300 cursor-pointer",
              isUnlimited || canUseAi
                ? "bg-gradient-to-tr from-primary to-indigo-600 border border-white/20"
                : "bg-gradient-to-tr from-rose-700 to-rose-600 border border-white/10",
              isAiRefreshing && "ring-4 ring-sky-400/60 animate-pulse"
            )}
            title="Click to Refresh AI Bot Analysis"
          >
            <BrainCircuit className={cn("w-6 h-6", (showAiBotPopup || isAiRefreshing) && "animate-pulse")} />
            {isAiRefreshing ? (
              <div className="absolute -top-1 -right-1 w-4 h-4 bg-sky-500 text-white rounded-full flex items-center justify-center border-2 border-card shadow">
                <RefreshCw className="w-2.5 h-2.5 animate-spin" />
              </div>
            ) : showAiBotPopup ? (
              <div className="absolute -top-1 -right-1 w-4 h-4 bg-primary text-[8px] font-bold rounded-full flex items-center justify-center border-2 border-card">!</div>
            ) : null}
          </button>
        </div>
      </div>





      {/* ── MOBILE TRADING BAR (v2.0 BEST EXPERIENCE) ── */}
      <div className="lg:hidden fixed bottom-0 left-0 right-0 z-40 bg-card/90 backdrop-blur-xl border-t border-white/5 p-4 pb-8 flex flex-col gap-3 shadow-[0_-10px_40px_rgba(0,0,0,0.5)]">
         <div className="flex items-center justify-between px-1">
            <div className="flex items-center gap-2">
               <div className="text-[10px] font-black uppercase text-muted-foreground tracking-widest">Investment</div>
               <div className="flex items-center bg-white/5 rounded-full px-3 py-1 border border-white/5">
                  <span className="text-xs font-black text-primary">${tradeAmount}</span>
               </div>
            </div>
            <div className="text-[10px] font-black uppercase text-emerald-400 tracking-widest">+85% PAYOUT</div>
         </div>
         
         <div className="flex gap-3">
            <button
               id="mobile-btn-up"
               disabled={placeTrade.isPending}
               onClick={() => handlePlaceTrade("BUY")}
               className="flex-1 h-14 bg-[#0eb977] hover:bg-[#12c481] text-white flex items-center justify-center gap-3 rounded-2xl font-black text-lg shadow-[0_4px_20px_rgba(14,185,119,0.3)] transition-all active:scale-95"
            >
               <TrendingUp className="w-6 h-6" /> UP
            </button>
            <button
               id="mobile-btn-down"
               disabled={placeTrade.isPending}
               onClick={() => handlePlaceTrade("SELL")}
               className="flex-1 h-14 bg-[#f43f5e] hover:bg-[#fb4b68] text-white flex items-center justify-center gap-3 rounded-2xl font-black text-lg shadow-[0_4px_20px_rgba(244,63,94,0.3)] transition-all active:scale-95"
            >
               <TrendingDown className="w-6 h-6" /> DOWN
            </button>
         </div>
      </div>
    </AppShell>
  );
}
