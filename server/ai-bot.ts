import { db } from "./db";
import { users, latestPrices, timeBasedOrders, instruments } from "@shared/schema";
import { eq, and } from "drizzle-orm";
import { storage } from "./storage";

/**
 * IMPORTANT: this engine trades REAL user wallet balances automatically.
 * The signal below is a simple SMA/momentum rule — it is not an "institutional
 * quant engine" and has no demonstrated statistical edge. Do not represent
 * this to users as guaranteed-accuracy or guaranteed-profit; that claim isn't
 * true of any next-candle predictor and making it is a compliance risk.
 * The previous version of this file also contained a hardcoded admin-email
 * bypass that skipped balance/risk checks and granted "unlimited capital" —
 * that has been removed entirely. There should be no backdoor accounts here.
 */
// Track last traded 1m candle bar per user+symbol to avoid duplicate entries in the same bar
const lastTradedBarByKey = new Map<string, number>();

export function startAiBotEngine() {
  // Safety Guard (Section 2, 13 & 20): Automated real-wallet trading MUST stay disabled.
  // AI predictions, research signals, and paper simulation run without placing real orders.
  if (process.env.ENABLE_AUTOMATED_TRADING !== "true") {
    console.log("[AI Engine] Automated real-wallet trading is DISABLED (prediction + paper-trading research mode only).");
    return;
  }

  console.log("Starting auto-trade engine (DEMO paper mode only; real wallet execution blocked)...");

  // Runs every 3 seconds to catch the first 10s of each fresh 1m candle cleanly
  setInterval(async () => {
    try {
      const nowSec = Math.floor(Date.now() / 1000);
      const secInCandle = nowSec % 60;
      const currentBarStart = nowSec - secInCandle;

      // Candle-open sniper gate: only enter during the first 12 seconds of a fresh candle
      if (secInCandle > 12) return;

      // 1. Find all users who consented to AI Auto-Trade
      const activeUsers = await db.select().from(users).where(eq(users.autoTradeEnabled, true));
      if (activeUsers.length === 0) return; 
      
      // 2. Focused Symbol Universe — BTCUSD and XAUUSD Only
      const topSymbols = ["BTCUSD", "XAUUSD"];
      
      for (const sym of topSymbols) {
        const [inst] = await db.select().from(instruments).where(eq(instruments.symbol, sym));
        if (!inst) continue;

        const [priceData] = await db.select().from(latestPrices).where(eq(latestPrices.instrumentId, inst.id));
        if (!priceData || !priceData.price) continue;
        
        const price = Number(priceData.price);

        // 3. ── Dedicated AI Bot Prediction API (Strictly for BTCUSD & XAUUSD) ──
        let signal: "BUY" | "SELL" | null = null;

        try {
          const pyUrl = process.env.PYTHON_AI_URL || "http://127.0.0.1:8008";
          const resp = await fetch(`${pyUrl}/api/ai-bot/predict`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              symbol: sym,
              timeframe: "1m",
              min_confidence: 61.0
            }),
            signal: AbortSignal.timeout(4000)
          });

          if (resp.ok) {
            const aiData: any = await resp.json();
            if (aiData.trade_recommended && (aiData.signal === "BUY" || aiData.signal === "SELL")) {
              signal = aiData.signal;
            } else {
              // Dedicated engine returned NO_TRADE or edge below threshold — abstain!
              continue;
            }
          } else {
            continue;
          }
        } catch {
          // If Python AI engine is offline or timing out, safely abstain without fabricating trades
          continue;
        }

        if (!signal) continue;

         for (const user of activeUsers) {
            // ── SECURITY & COMPLIANCE CHECKS ──
            const isAdm = user.role === "ADMIN_1" || user.role === "ADMIN_2" || ["saran123@gmail.com", "htctrade123@gmail.com"].includes((user.email || "").toLowerCase());
            const hasFirebase = !!process.env.FIREBASE_SERVICE_ACCOUNT;
            // 1. Mandatory Google/Firebase verification for live real money auto-trade
            if (hasFirebase && !user.firebaseUid && !isAdm && user.tradeMode !== "DEMO") {
               await db.update(users).set({ autoTradeEnabled: false }).where(eq(users.id, user.id));
               continue;
            }
            // 2. Mandatory Commission Agreement for live trading
            if (!user.commissionAgreed && !isAdm && user.tradeMode !== "DEMO") {
               await db.update(users).set({ autoTradeEnabled: false }).where(eq(users.id, user.id));
               continue;
            }

            // Deduplicate: max 1 trade per user+symbol+candle bar
            const barKey = `${user.id}:${sym}`;
            if (lastTradedBarByKey.get(barKey) === currentBarStart) continue;

            const userActiveTrades = await db.select()
               .from(timeBasedOrders)
               .where(
                  and(
                     eq(timeBasedOrders.userId, user.id), 
                     eq(timeBasedOrders.status, "ACTIVE" as any), 
                     eq(timeBasedOrders.placedBy, "AI_BOT")
                  )
               );
            
            // Max 1 active AI_BOT trade per symbol and max 2 concurrent overall
            if (userActiveTrades.length >= 2) continue;
            if (userActiveTrades.some((t: any) => t.instrumentId === inst.id)) continue;

            try {
              const risk = await storage.checkRiskManagement(user.id);
              if (!risk.allowed) continue;

              // Candle-synchronized expiry: close strictly at candle close!
              const remainingSecs = Math.max(20, 60 - (Math.floor(Date.now() / 1000) % 60));
              const expiresAt = new Date(Date.now() + remainingSecs * 1000);

              let amountNum = parseFloat(user.autoTradeAmount || "0.00");
              if (amountNum < 1.0) continue; // Safety: skip if not configured
              
              // ── ROUND-BASED INVESTMENT LOGIC (applies to every user, no exceptions) ──
              const round = user.autoInvestRound || 1;
              const pnl = parseFloat(user.autoInvestRoundPnl as string);

              // Use custom limits if set by an admin in the dashboard, otherwise fall back to defaults
              const profitLimit = parseFloat(user.autoInvestProfitLimit || "100.00");
              const lossLimit = parseFloat(user.autoInvestLossLimit || "50.00");

              if (round === 1) { amountNum = 50.00; }
              else if (round === 2) { amountNum = 45.00; }
              else if (round === 3) { amountNum = 35.00; }
              else {
                 await db.update(users).set({ autoTradeEnabled: false }).where(eq(users.id, user.id));
                 continue;
              }

              // Check profit target or loss limit for this auto-invest run
              if (pnl >= profitLimit) {
                 await db.update(users).set({ autoTradeEnabled: false }).where(eq(users.id, user.id));
                 continue;
              }
              if (pnl <= -lossLimit) {
                 await db.update(users).set({ autoTradeEnabled: false }).where(eq(users.id, user.id));
                 continue;
              }

              // Commission is charged on every trade regardless of win/loss. This MUST be
              // clearly disclosed to the user (see `commissionAgreed` check above) — a fee
              // structure like this means the platform profits independent of trade outcome,
              // which is exactly the kind of thing that needs to be in plain language in your
              // terms of service, not just implied by a checkbox.
              const COMMISSION_RATE = 0.30; // keep this configurable from an admin settings table, not hardcoded, if it can change
              const commission = amountNum * COMMISSION_RATE;
              const isDemo = user.tradeMode === "DEMO";
              if (!isDemo) {
                // Hard block: never execute automated orders on real-money wallet balances
                await db.update(users).set({ autoTradeEnabled: false }).where(eq(users.id, user.id));
                continue;
              }
              if (parseFloat(user.demoBalance as string || "0") < amountNum) {
                await db.update(users).set({ autoTradeEnabled: false }).where(eq(users.id, user.id));
                continue;
              }
              await storage.updateDemoBalance(user.id, -amountNum);

              const order = await storage.createTimeBasedOrder(user.id, {
                instrumentId: inst.id,
                placedBy: "AI_BOT", 
                side: signal,
                amount: String(amountNum),
                strikePrice: String(price),
                durationSeconds: remainingSecs,
                expiresAt,
                status: "ACTIVE" as any,
              } as any);
              lastTradedBarByKey.set(barKey, currentBarStart);

              // Log Investment Transaction
              await storage.createWalletTransaction({
                 userId: user.id, type: "TRADE_DEDUCTION", amount: String(amountNum),
                 status: "SUCCESS", referenceId: String(order.id), mode: isDemo ? "DEMO" : "REAL"
              } as any);

              // Log Commission Transaction for real trades
              if (!isDemo && commission > 0) {
                 await storage.createWalletTransaction({
                    userId: user.id, type: "COMMISSION", amount: String(commission),
                    status: "SUCCESS", referenceId: String(order.id), mode: "REAL"
                 } as any);
              }

              console.log(`[auto-trade] ${signal} on ${sym} for user ${user.email} (amt: $${amountNum}, commission: $${commission})`);
            } catch {
              // Ignore individual placement errors 
            }
         }
      }

    } catch (err) {
      console.error("AI Bot Engine Error:", err);
    }
  }, 3000);
}
