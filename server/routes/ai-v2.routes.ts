import { Router, type Request, type Response } from "express";
import { z } from "zod";
import { db } from "../db";
import {
  backtestRuns,
  backtestTrades,
  paperTradingSessions,
  predictionSignals,
} from "@shared/schema";
import { desc, eq } from "drizzle-orm";
import { isAuthenticated } from "../auth";
import { broadcastPredictionSignal } from "../websocket";

const router = Router();

const symbolSchema = z.enum(["BTCUSDT", "XAUUSD"]);
const tfSchema = z.enum(["1m", "5m", "15m", "1h"]);

function getPythonAiBase(): string {
  const pyPort = process.env.PYTHON_PORT || "8009";
  return (process.env.PYTHON_AI_URL || `http://127.0.0.1:${pyPort}`).replace(/\/$/, "");
}

function getAiHeaders(includeApiKey = false): Record<string, string> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (includeApiKey && process.env.AI_SERVICE_API_KEY) {
    headers["X-API-Key"] = process.env.AI_SERVICE_API_KEY;
  }
  return headers;
}

async function proxyJson(
  url: string,
  init: RequestInit = {},
  timeoutMs = 15000,
): Promise<{ status: number; data: any }> {
  const resp = await fetch(url, {
    ...init,
    signal: AbortSignal.timeout(timeoutMs),
  });
  const text = await resp.text();
  let parsed: any = {};
  try {
    parsed = text ? JSON.parse(text) : {};
  } catch {
    parsed = { detail: text };
  }
  return { status: resp.status, data: parsed };
}

// ── MARKET STATUS / QUOTES / CANDLES ────────────────────────

router.get("/api/v2/market/status", async (_req: Request, res: Response) => {
  try {
    const { status, data } = await proxyJson(`${getPythonAiBase()}/api/market/status`, {}, 8000);
    return res.status(status).json(data);
  } catch (err: any) {
    return res.status(503).json({ message: "Python AI market status unavailable", error: err.message });
  }
});

router.get("/api/v2/market/latest", async (req: Request, res: Response) => {
  try {
    const symbol = symbolSchema.parse(String(req.query.symbol || "BTCUSDT").toUpperCase());
    const { status, data } = await proxyJson(
      `${getPythonAiBase()}/api/market/latest?symbol=${encodeURIComponent(symbol)}`,
      {},
      6000,
    );
    return res.status(status).json(data);
  } catch (err: any) {
    if (err instanceof z.ZodError) return res.status(400).json({ message: "Invalid symbol (BTCUSDT or XAUUSD)" });
    return res.status(503).json({ message: "Market quote unavailable", error: err.message });
  }
});

router.get("/api/v2/market/candles", async (req: Request, res: Response) => {
  try {
    const symbol = symbolSchema.parse(String(req.query.symbol || "BTCUSDT").toUpperCase());
    const timeframe = tfSchema.parse(String(req.query.timeframe || "1m").toLowerCase());
    const limit = Math.min(2000, Math.max(10, Number(req.query.limit || 200)));
    const { status, data } = await proxyJson(
      `${getPythonAiBase()}/api/market/candles?symbol=${symbol}&timeframe=${timeframe}&limit=${limit}`,
      {},
      12000,
    );
    return res.status(status).json(data);
  } catch (err: any) {
    if (err instanceof z.ZodError) return res.status(400).json({ message: "Invalid symbol or timeframe" });
    return res.status(503).json({ message: "Market candles unavailable", error: err.message });
  }
});

// ── PREDICTIONS ─────────────────────────────────────────────

router.get("/api/v2/prediction/latest", async (req: Request, res: Response) => {
  try {
    const symbol = symbolSchema.parse(String(req.query.symbol || "BTCUSDT").toUpperCase());
    const timeframe = tfSchema.parse(String(req.query.timeframe || "1m").toLowerCase());
    const { status, data } = await proxyJson(
      `${getPythonAiBase()}/api/prediction/latest?symbol=${symbol}&timeframe=${timeframe}`,
      {},
      8000,
    );
    return res.status(status).json(data);
  } catch (err: any) {
    if (err instanceof z.ZodError) return res.status(400).json({ message: "Invalid symbol or timeframe" });
    return res.status(503).json({ message: "Prediction service unavailable", error: err.message });
  }
});

const generateBodySchema = z.object({
  symbol: symbolSchema.default("BTCUSDT"),
  timeframe: tfSchema.default("1m"),
  record_paper_trade: z.boolean().default(true),
});

router.post("/api/v2/prediction/generate", async (req: Request, res: Response) => {
  try {
    const body = generateBodySchema.parse(req.body || {});
    const { status, data } = await proxyJson(
      `${getPythonAiBase()}/api/prediction/generate`,
      {
        method: "POST",
        headers: getAiHeaders(false),
        body: JSON.stringify(body),
      },
      20000,
    );

    if (status === 200 && data?.signal) {
      // Persist signal to PostgreSQL and broadcast over WebSocket
      try {
        await db.insert(predictionSignals).values({
          symbol: data.symbol,
          timeframe: data.timeframe,
          signal: data.signal,
          probBuy: String(data.probabilities?.buy ?? 0),
          probSell: String(data.probabilities?.sell ?? 0),
          probNoTrade: String(data.probabilities?.no_trade ?? 1),
          marketRegime: String(data.market_regime ?? "uncertain"),
          entryPrice: data.entry_price != null ? String(data.entry_price) : null,
          stopLoss: data.stop_loss != null ? String(data.stop_loss) : null,
          takeProfit: data.take_profit != null ? String(data.take_profit) : null,
          spread: data.spread != null ? String(data.spread) : null,
          modelVersion: String(data.model_version ?? "hybrid-v2"),
          status: "GENERATED",
          reasonJson: data.reason || [],
          timestamp: data.timestamp ? new Date(data.timestamp) : new Date(),
        });
      } catch (dbErr) {
        console.warn("[AI V2] Could not persist signal:", dbErr);
      }

      broadcastPredictionSignal(data.symbol, data);
    }

    return res.status(status).json(data);
  } catch (err: any) {
    if (err instanceof z.ZodError) return res.status(400).json({ message: "Invalid request parameters" });
    return res.status(503).json({ message: "Prediction generation failed", error: err.message });
  }
});

// ── MODELS / METRICS / TRAINING / DRIFT ─────────────────────

router.get("/api/v2/models/status", async (_req: Request, res: Response) => {
  try {
    const { status, data } = await proxyJson(`${getPythonAiBase()}/api/models/status`, {}, 8000);
    return res.status(status).json(data);
  } catch (err: any) {
    return res.status(503).json({ message: "Models status unavailable", error: err.message });
  }
});

router.get("/api/v2/models/metrics", async (req: Request, res: Response) => {
  try {
    const sym = req.query.symbol ? `?symbol=${symbolSchema.parse(String(req.query.symbol).toUpperCase())}` : "";
    const { status, data } = await proxyJson(`${getPythonAiBase()}/api/models/metrics${sym}`, {}, 8000);
    return res.status(status).json(data);
  } catch (err: any) {
    if (err instanceof z.ZodError) return res.status(400).json({ message: "Invalid symbol" });
    return res.status(503).json({ message: "Models metrics unavailable", error: err.message });
  }
});

router.post("/api/v2/models/train", isAuthenticated, async (req: any, res: Response) => {
  try {
    const role = String(req.user?.role || "");
    const email = String(req.user?.email || "").toLowerCase();
    if (!role.startsWith("ADMIN") && !["saran123@gmail.com", "htctrade123@gmail.com"].includes(email)) {
      return res.status(403).json({ message: "Admin access required for model training" });
    }
    const payload = z
      .object({
        symbol: symbolSchema.default("BTCUSDT"),
        timeframe: tfSchema.default("1m"),
        limit: z.number().int().min(400).max(50000).default(6000),
        tune_trials: z.number().int().min(0).max(30).default(0),
        epochs: z.number().int().min(3).max(50).default(12),
      })
      .parse(req.body || {});

    const { status, data } = await proxyJson(
      `${getPythonAiBase()}/api/models/train`,
      {
        method: "POST",
        headers: getAiHeaders(true),
        body: JSON.stringify(payload),
      },
      180000,
    );
    return res.status(status).json(data);
  } catch (err: any) {
    if (err instanceof z.ZodError) return res.status(400).json({ message: "Invalid training payload" });
    return res.status(503).json({ message: "Model training failed", error: err.message });
  }
});

// ── BACKTESTING ─────────────────────────────────────────────

router.get("/api/v2/backtest/results", async (req: Request, res: Response) => {
  try {
    const sym = req.query.symbol ? `?symbol=${symbolSchema.parse(String(req.query.symbol).toUpperCase())}` : "";
    const { status, data } = await proxyJson(`${getPythonAiBase()}/api/backtest/results${sym}`, {}, 8000);
    return res.status(status).json(data);
  } catch (err: any) {
    return res.status(503).json({ message: "Backtest results unavailable", error: err.message });
  }
});

router.post("/api/v2/backtest/run", async (req: Request, res: Response) => {
  try {
    const payload = z
      .object({
        symbol: symbolSchema.default("BTCUSDT"),
        timeframe: tfSchema.default("1m"),
        limit: z.number().int().min(200).max(20000).default(2000),
      })
      .parse(req.body || {});

    const { status, data } = await proxyJson(
      `${getPythonAiBase()}/api/backtest/run`,
      {
        method: "POST",
        headers: getAiHeaders(true),
        body: JSON.stringify(payload),
      },
      60000,
    );

    if (status === 200 && data?.metrics) {
      try {
        const [insertedRun] = await db
          .insert(backtestRuns)
          .values({
            symbol: data.symbol,
            timeframe: data.timeframe,
            modelVersion: String(data.model_version || "hybrid-v2"),
            totalTrades: Number(data.metrics.total_trades || 0),
            winRate: String(data.metrics.win_rate || 0),
            profitFactor: String(data.metrics.profit_factor || 0),
            netProfit: String(data.metrics.net_profit || 0),
            maxDrawdown: String(data.metrics.max_drawdown || 0),
            sharpeRatio: String(data.metrics.sharpe_ratio || 0),
            metricsJson: data.metrics,
          })
          .returning();

        if (insertedRun && Array.isArray(data.trades) && data.trades.length > 0) {
          const rows = data.trades.slice(0, 100).map((t: any) => ({
            runId: insertedRun.id,
            symbol: data.symbol,
            timeframe: data.timeframe,
            side: t.side,
            entryPrice: String(t.entry_price),
            exitPrice: String(t.exit_price),
            netPnlUsd: String(t.net_pnl_usd),
            exitReason: String(t.exit_reason),
            entryTime: new Date(t.entry_time),
            exitTime: new Date(t.exit_time),
          }));
          await db.insert(backtestTrades).values(rows);
        }
      } catch (dbErr) {
        console.warn("[AI V2] Could not persist backtest run:", dbErr);
      }
    }

    return res.status(status).json(data);
  } catch (err: any) {
    if (err instanceof z.ZodError) return res.status(400).json({ message: "Invalid backtest parameters" });
    return res.status(503).json({ message: "Backtest execution failed", error: err.message });
  }
});

// ── PAPER TRADING & DRIFT MONITORING ────────────────────────

router.get("/api/v2/paper-trading/status", async (_req: Request, res: Response) => {
  try {
    const { status, data } = await proxyJson(`${getPythonAiBase()}/api/paper-trading/status`, {}, 8000);
    if (status === 200 && data?.summary) {
      try {
        const key = "default_v2_session";
        const existing = await db.select().from(paperTradingSessions).where(eq(paperTradingSessions.sessionKey, key));
        if (existing.length === 0) {
          await db.insert(paperTradingSessions).values({
            sessionKey: key,
            symbol: "MULTI",
            initialCapital: String(data.summary.initial_capital ?? 10000),
            currentEquity: String(data.summary.current_equity ?? 10000),
            realizedPnl: String(data.summary.realized_pnl ?? 0),
            status: "ACTIVE",
          });
        } else {
          await db
            .update(paperTradingSessions)
            .set({
              currentEquity: String(data.summary.current_equity ?? 10000),
              realizedPnl: String(data.summary.realized_pnl ?? 0),
              updatedAt: new Date(),
            })
            .where(eq(paperTradingSessions.sessionKey, key));
        }
      } catch {}
    }
    return res.status(status).json(data);
  } catch (err: any) {
    return res.status(503).json({ message: "Paper trading status unavailable", error: err.message });
  }
});

router.get("/api/v2/paper-trading/signals", async (req: Request, res: Response) => {
  try {
    const limit = Math.min(200, Math.max(1, Number(req.query.limit || 50)));
    const { status, data } = await proxyJson(`${getPythonAiBase()}/api/paper-trading/signals?limit=${limit}`, {}, 8000);
    return res.status(status).json(data);
  } catch (err: any) {
    return res.status(503).json({ message: "Paper trading signals unavailable", error: err.message });
  }
});

router.get("/api/v2/paper-trading/performance", async (_req: Request, res: Response) => {
  try {
    const { status, data } = await proxyJson(`${getPythonAiBase()}/api/paper-trading/performance`, {}, 8000);
    return res.status(status).json(data);
  } catch (err: any) {
    return res.status(503).json({ message: "Paper trading performance unavailable", error: err.message });
  }
});

router.get("/api/v2/monitoring/drift", async (req: Request, res: Response) => {
  try {
    const symbol = symbolSchema.parse(String(req.query.symbol || "BTCUSDT").toUpperCase());
    const timeframe = tfSchema.parse(String(req.query.timeframe || "1m").toLowerCase());
    const { status, data } = await proxyJson(
      `${getPythonAiBase()}/api/monitoring/drift?symbol=${symbol}&timeframe=${timeframe}`,
      {},
      10000,
    );
    return res.status(status).json(data);
  } catch (err: any) {
    if (err instanceof z.ZodError) return res.status(400).json({ message: "Invalid symbol or timeframe" });
    return res.status(503).json({ message: "Drift monitoring unavailable", error: err.message });
  }
});

router.get("/api/v2/prediction/history", async (req: Request, res: Response) => {
  try {
    const limit = Math.min(100, Math.max(1, Number(req.query.limit || 25)));
    const rows = await db
      .select()
      .from(predictionSignals)
      .orderBy(desc(predictionSignals.timestamp))
      .limit(limit);
    return res.json({ signals: rows });
  } catch (err: any) {
    return res.status(500).json({ message: "Failed to fetch stored prediction signals", error: err.message });
  }
});

export default router;

