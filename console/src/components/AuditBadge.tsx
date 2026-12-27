import { verifyAudit } from "../api/endpoints";
import { useLoad } from "../useLoad";
import { Chip } from "./ui";

const INTERVAL_MS = 60_000;

/** The names of the broken chains, or null when the check itself failed. */
async function brokenChains(): Promise<{ broken: string[] | null }> {
  try {
    const chains = Object.entries(await verifyAudit());
    return { broken: chains.filter(([, chain]) => !chain.ok).map(([name]) => name) };
  } catch {
    return { broken: null };
  }
}

export function AuditBadge() {
  const { data } = useLoad(brokenChains, () => INTERVAL_MS);
  if (!data) return <Chip>Audit: checking</Chip>;
  if (!data.broken) return <Chip tone="warning">Audit: unavailable</Chip>;
  if (data.broken.length) return <Chip tone="bad">Audit broken: {data.broken.join(", ")}</Chip>;
  return <Chip tone="good">Audit verified</Chip>;
}
