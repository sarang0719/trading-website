import { useEffect, useRef, useState } from "react";
import { createChart, CandlestickSeries, LineSeries, ColorType, type UTCTimestamp } from "lightweight-charts";
import type { Candle } from "@/lib/quotex-otc";
import { Button } from "@/components/ui/button";

const example: Candle[] = [];
for (let i = 0; i < 90; i++) {
  const open = example[i - 1]?.close ?? 50000;
  const close = open + 12 * Math.sin(i * 0.23) + 19 * Math.cos(i * 1.43);
  example.push({ timestamp: Date.UTC(2026, 0, 1, 9, i), close,
    ohlc: { open, high: Math.max(open, close) + 8, low: Math.min(open, close) - 9 } });
}

export default function QuotexPriceChart({ history }: { history?: { candles: Candle[]; source: string } }) {
  const [showExample, setShowExample] = useState(false);
  const container = useRef<HTMLDivElement>(null);
  const candles = history?.candles ?? (showExample ? example : undefined);
  const withOhlc = candles?.every(row => row.ohlc !== undefined);

  useEffect(() => {
    if (!container.current || !candles) return;
    const chart = createChart(container.current, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: "#101923" }, textColor: "#becbd3" },
      grid: { vertLines: { color: "#23313d" }, horzLines: { color: "#23313d" } },
      timeScale: { timeVisible: true, secondsVisible: false },
    });
    const time = (row: Candle) => (row.timestamp / 1000) as UTCTimestamp;
    if (withOhlc) {
      chart.addSeries(CandlestickSeries).setData(candles.map(row => ({ time: time(row), ...row.ohlc!, close: row.close })));
    } else {
      chart.addSeries(LineSeries, { color: "#59dcca", lineWidth: 2 })
        .setData(candles.map(row => ({ time: time(row), value: row.close })));
    }
    chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, candles.length - 100), to: candles.length + 2 });
    return () => chart.remove();
  }, [candles, withOhlc]);

  return <section aria-label="Bitcoin OTC price chart" className="mb-5 max-w-4xl rounded-2xl border bg-card p-5">
    <h2 className="text-lg font-semibold">Bitcoin (OTC) price chart</h2>
    {candles ? <>
      <p className="mb-3 text-sm text-muted-foreground">
        {history?.source ?? "Simulated example"} · 1 minute · {withOhlc ? "Candlesticks" : "Closing prices"} · UTC
      </p>
      <div ref={container} className="h-72 w-full overflow-hidden rounded-lg sm:h-80" />
      {!history && <Button variant="ghost" onClick={() => setShowExample(false)}>Close example</Button>}
    </> : <div className="mt-3 space-y-3">
      <p className="text-sm text-muted-foreground">Load candle history below to plot closing prices. Include open, high and low for candlesticks.</p>
      <Button variant="outline" onClick={() => setShowExample(true)}>View example chart</Button>
    </div>}
  </section>;
}
