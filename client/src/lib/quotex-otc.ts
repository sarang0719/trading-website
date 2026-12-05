const minute = 60_000;
const warmup = 200;
const windows = [1, 3, 5, 10, 20];
export const minimumOtcCandles = 20 + warmup + 2;
export const maxOtcCsvBytes = 5_000_000;

export type Candle = { timestamp: number; close: number; ohlc?: { open: number; high: number; low: number } };

export function parseQuotexCandles(csv: string): Candle[] {
  const lines = csv.trim().split(/\r?\n/);
  const fields = (line: string) =>
    (line.match(/("(?:[^"]|"")*"|[^,]*)(,|$)/g) ?? [])
      .map(value => value.replace(/,$/, "").trim().replace(/^"(.*)"$/, "$1"));
  const header = fields(lines.shift() ?? "").map(value => value.toLowerCase());
  const timeColumn = header.indexOf("timestamp");
  const closeColumn = header.indexOf("close");
  if (timeColumn < 0 || closeColumn < 0) throw new Error("The CSV must include timestamp and close columns.");
  if (lines.length < minimumOtcCandles) throw new Error(`Upload at least ${minimumOtcCandles} consecutive candles.`);

  const [openIndex, highIndex, lowIndex] = ["open", "high", "low"].map(name => header.indexOf(name));
  const hasOhlc = Math.min(openIndex, highIndex, lowIndex) >= 0;
  const candles: Candle[] = [];
  for (let i = 0; i < lines.length; i++) {
    const row = fields(lines[i]);
    const stamp = row[timeColumn] ?? "";
    const timestamp = /^\d{10}$/.test(stamp) ? Number(stamp) * 1000
      : /^\d{13}$/.test(stamp) ? Number(stamp)
      : /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,3})?(?:Z|[+-]\d\d:\d\d)$/.test(stamp)
        ? Date.parse(stamp) : NaN;
    const close = Number(row[closeColumn]);
    if (!Number.isFinite(timestamp) || timestamp % minute !== 0 || !Number.isFinite(close) || close <= 0) {
      throw new Error(`Invalid candle on CSV line ${i + 2}. Check the timestamp and closing price.`);
    }
    if (i > 0 && timestamp - candles[i - 1].timestamp !== minute) {
      throw new Error(`Expected consecutive 1-minute candles in ascending order on CSV line ${i + 2}.`);
    }
    const candle: Candle = { timestamp, close };
    if (hasOhlc) {
      const [open, high, low] = [openIndex, highIndex, lowIndex].map(index => Number(row[index]));
      if ([open, high, low].every(price => Number.isFinite(price) && price > 0) &&
          high >= Math.max(open, close) && low <= Math.min(open, close)) {
        candle.ohlc = { open, high, low };
      }
    }
    candles.push(candle);
  }
  if (candles[candles.length - 1].timestamp > Date.now()) {
    throw new Error("The last candle close time is in the future.");
  }
  return candles;
}

export function forecastQuotex(candles: Candle[], payout: number) {
  if (candles.length < minimumOtcCandles) throw new Error("More candles are required.");
  if (!Number.isFinite(payout) || payout <= 0 || payout > 1) throw new Error("Enter a payout above 0% and up to 100%.");
  const prices = candles.map(candle => Math.log(candle.close));
  const weights = Array<number>(windows.length + 1).fill(0);
  const breakEven = 1 / (1 + payout);
  let previous: { vector: number[]; pUp: number } | undefined;
  let trained = 0, upCount = 0, scored = 0, correct = 0, flats = 0;
  let baselineCorrect = 0, brier = 0, paperWins = 0, paperLosses = 0;

  for (let i = 20; i < prices.length; i++) {
    // Score the previous forecast before training on its now-resolved outcome.
    if (previous) {
      if (candles[i].close === candles[i - 1].close) {
        if (trained >= warmup) flats++;
      } else {
        const up = Number(candles[i].close > candles[i - 1].close);
        const predictedUp = previous.pUp >= 0.5;
        if (trained >= warmup) {
          const hit = Number(predictedUp) === up;
          scored++;
          correct += Number(hit);
          baselineCorrect += Number(Number(upCount * 2 >= trained) === up);
          brier += (previous.pUp - up) ** 2;
          if (Math.max(previous.pUp, 1 - previous.pUp) > breakEven) {
            paperWins += Number(hit);
            paperLosses += Number(!hit);
          }
        }
        const error = up - previous.pUp;
        for (let j = 0; j < weights.length; j++) {
          weights[j] += 0.025 * (error * previous.vector[j] - (j > 0 ? 0.002 * weights[j] : 0));
        }
        trained++;
        upCount += up;
      }
    }
    let sumSquared = 0;
    for (let j = i - 19; j <= i; j++) sumSquared += (prices[j] - prices[j - 1]) ** 2;
    const volatility = Math.max(Math.sqrt(sumSquared / 20), 1e-9);
    const vector = [1, ...windows.map(window => {
      const momentum = (prices[i] - prices[i - window]) / (volatility * Math.sqrt(window));
      return Math.min(4, Math.max(-4, momentum));
    })];
    const logit = vector.reduce((sum, value, j) => sum + value * weights[j], 0);
    previous = { vector, pUp: 1 / (1 + Math.exp(-logit)) };
  }

  return {
    pUp: trained >= warmup ? previous!.pUp : null,
    cutoff: breakEven,
    asOf: candles[candles.length - 1].timestamp,
    forecastEnds: candles[candles.length - 1].timestamp + minute,
    scored,
    flats,
    accuracy: scored ? correct / scored : null,
    baselineAccuracy: scored ? baselineCorrect / scored : null,
    brier: scored ? brier / scored : null,
    paperWins,
    paperLosses,
    paperNetUnits: payout * paperWins - paperLosses,
  };
}
