import { useState, type FormEvent } from "react";
import QuotexPriceChart from "@/components/QuotexPriceChart";
import type { Candle } from "@/lib/quotex-otc";
import AppShell from "@/components/AppShell";
import Seo from "@/components/Seo";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { forecastQuotex, maxOtcCsvBytes, minimumOtcCandles, parseQuotexCandles } from "@/lib/quotex-otc";

const percent = (value: number) => (value * 100).toFixed(1) + "%";

export default function QuotexOtc() {
  const [file, setFile] = useState<File>();
  const [payout, setPayout] = useState("88");
  const [chart, setChart] = useState<{ candles: Candle[]; source: string }>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<ReturnType<typeof forecastQuotex>>();

  async function analyze(event: FormEvent) {
    event.preventDefault();
    setError("");
    setChart(undefined);
    setResult(undefined);
    if (file && file.size > maxOtcCsvBytes) {
      setError("Choose a CSV no larger than 5 MB.");
      return;
    }
    setBusy(true);
    try {
      let csv: string;
      if (file) {
        csv = await file.text();
      } else {
        const response = await fetch("/api/markets/quotex-btc-otc/history");
        const payload = await response.json();
        if (!response.ok || typeof payload.csv !== "string") throw Error(payload.message || "NexDeve is unavailable.");
        csv = payload.csv;
      }
      const candles = parseQuotexCandles(csv);
      setChart({ candles, source: file?.name ?? "NexDeve" });
      setResult(forecastQuotex(candles, Number(payout) / 100));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not read candle history.");
    } finally {
      setBusy(false);
    }
  }

  const pUp = result?.pUp;
  const signal = result && pUp != null && Math.max(pUp, 1 - pUp) > result.cutoff
    ? (pUp > 0.5 ? "UP" : "DOWN") : "Pass";

  return (
    <AppShell title="Quotex Bitcoin (OTC)" subtitle="One-minute forecasts and paper backtesting">
      <Seo title="Quotex Bitcoin (OTC)" description="Evaluate one-minute direction forecasts on Quotex candle history." />
      <QuotexPriceChart history={chart} />
      <div className="grid max-w-4xl gap-5 md:grid-cols-2">
        <form onSubmit={analyze} className="space-y-4 rounded-2xl border bg-card p-5">
          <h2 className="text-lg font-semibold">Candle history</h2>
          <p className="text-sm text-muted-foreground">
            Load history from NexDeve or upload at least {minimumOtcCandles} consecutive closed Quotex BTC/OTC candles in ascending order.
            Use a CSV with <code>timestamp,close</code> and a candle close time in ISO 8601 with a time zone,
            Unix seconds, or Unix milliseconds. The file stays in your browser.
          </p>
          <label className="block space-y-1 text-sm">
            <span>Quotex candle CSV</span>
            <Input type="file" accept=".csv,text/csv" disabled={busy}
              onChange={event => { setFile(event.target.files?.[0]); setChart(undefined); setResult(undefined); setError(""); }} />
          </label>
          <label className="block space-y-1 text-sm">
            <span>Net payout on a win (%)</span>
            <Input type="number" min="0.01" max="100" step="0.01" required value={payout} disabled={busy}
              onChange={event => { setPayout(event.target.value); setResult(undefined); setError(""); }} />
          </label>
          <Button type="submit" disabled={busy}>{busy ? "Analyzing…" : file ? "Analyze history" : "Load from NexDeve"}</Button>
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        </form>
        <section aria-live="polite" className="space-y-3 rounded-2xl border bg-card p-5">
          <h2 className="text-lg font-semibold">Forecast and backtest</h2>
          {!result ? <p className="text-sm text-muted-foreground">Load candle history to generate a forecast.</p> : (
            <>
              <p className="text-sm">Forecast ending {new Date(result.forecastEnds).toLocaleString()}</p>
              <p className="text-sm text-muted-foreground">Forecast time is based on the last candle in the file.</p>
              {pUp == null ? <p>Forecast requires 200 resolved moving outcomes to warm up.</p> : (
                <>
                  <p className="text-2xl font-semibold">{signal}</p>
                  <p>Estimated on a move · UP {percent(pUp)} · DOWN {percent(1 - pUp)}</p>
                  <p>Break-even win rate · {percent(result.cutoff)}</p>
                </>
              )}
              <div className="space-y-2 border-t pt-3 text-sm">
                <p>{result.scored} moving outcomes scored · {result.flats} flat outcomes</p>
                {result.accuracy != null && result.baselineAccuracy != null && result.brier != null && (
                  <>
                    <p>Model accuracy {percent(result.accuracy)} · majority baseline {percent(result.baselineAccuracy)}</p>
                    <p>Brier score {result.brier.toFixed(3)} · lower is better</p>
                    <p>Paper results at the selected payout · {result.paperWins} wins, {result.paperLosses} losses, {result.paperNetUnits.toFixed(2)} net stake units</p>
                  </>
                )}
                <p className="text-muted-foreground">Paper results use consecutive candle closes and treat flat outcomes as refunds. Actual entry and settlement quotes can differ.</p>
              </div>
            </>
          )}
        </section>
      </div>
    </AppShell>
  );
}
