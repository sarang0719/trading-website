import axios from "axios";
import { Router } from "express";

const router = Router();
const client = axios.create({
  baseURL: "https://market.nexdeve.com/api/v1",
  timeout: 8000,
  maxRedirects: 0,
  maxContentLength: 2_000_000,
});

type Instrument = { symbol: string; base_currency: string; venue: string; market_code: string; is_active: boolean };
type Bar = { timestamp: number; close: number; is_closed: boolean };
type Result = { status: number; body: { message?: string; csv?: string } };

async function loadCandles(): Promise<Result> {
  const key = process.env.NEXDEVE_API_KEY?.trim();
  if (!key) return { status: 503, body: { message: "NexDeve is not configured on the server." } };
  const headers = { Authorization: `Bearer ${key}` };
  try {
    const catalog = await client.get("/instruments", { headers });
    if (!catalog.data?.success || !Array.isArray(catalog.data.data)) throw Error();
    const instrument = catalog.data.data.find((row: Instrument) =>
      row.is_active && row.venue === "quotex" && row.market_code === "otc" &&
      row.base_currency === "BTC" && /^BTC(?:USD|USDT)_OTC$/i.test(row.symbol)
    );
    if (!instrument) return { status: 503, body: { message: "NexDeve's catalogue has no active Quotex Bitcoin (OTC) instrument. Use a Quotex CSV." } };
    const response = await client.get("/candles", { headers, params: { symbol: instrument.symbol, timeframe: "M1", limit: 500 } });
    const series = response.data?.data;
    if (!response.data?.success || series?.symbol !== instrument.symbol || series.venue !== "quotex" ||
        series.market !== "otc" || series.timeframe !== "M1" || !Array.isArray(series.candles)) throw Error();
    const closed = (series.candles as Bar[]).filter(row => row.is_closed === true);
    if (!closed.length || closed.some(row => !Number.isSafeInteger(row.timestamp) || row.timestamp % 60 !== 0 ||
      !Number.isFinite(row.close) || row.close <= 0 || (row.timestamp + 60) * 1000 > Date.now())) throw Error();
    // M1 buckets are identified by their opening timestamp. The importer expects close time.
    const csv = ["timestamp,close", ...closed.map(row => `${row.timestamp + 60},${row.close}`)].join("\n");
    return { status: 200, body: { csv } };
  } catch (error) {
    const status = axios.isAxiosError(error) ? error.response?.status : undefined;
    const message = status ? `NexDeve returned HTTP ${status}.` : "NexDeve candle data could not be verified.";
    return { status: 503, body: { message } };
  }
}

let cached: { expires: number; request: Promise<Result> } | undefined;
router.get("/api/markets/quotex-btc-otc/history", async (_req, res) => {
  if (!cached || Date.now() >= cached.expires) cached = { expires: Date.now() + 60_000, request: loadCandles() };
  const result = await cached.request;
  res.status(result.status).json(result.body);
});

export default router;
