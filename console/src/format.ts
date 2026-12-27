const inr = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" });
const usd = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 2,
  // A run can cost less than a cent.
  maximumFractionDigits: 4,
});
const dateTime = new Intl.DateTimeFormat("en-IN", { dateStyle: "medium", timeStyle: "short" });

export const formatINR = (amount: number) => inr.format(amount);
export const formatUSD = (amount: number) => usd.format(amount);
export const formatDuration = (ms: number) =>
  ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
export const formatDateTime = (iso: string) => dateTime.format(new Date(iso));
