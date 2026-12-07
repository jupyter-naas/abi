/** The texts of a session's usage: the context's token counts and the cost. */

/** 1200 → "1.2k", 3000000 → "3M". */
export function compactCount(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1).replace(/\.0$/, '')}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1).replace(/\.0$/, '')}k`;
  return String(n);
}

/**
 * The cost as money ("$0.0123"). The currency comes from the agent: a code that is not an
 * ISO 4217 code ("credits") gives the amount and the code as they are ("0.5 credits").
 */
export function formatCost(amount: number, currency: string | null | undefined): string {
  const code = currency?.trim() || 'USD';
  try {
    return new Intl.NumberFormat('en-US', { style: 'currency', currency: code, maximumFractionDigits: 4 }).format(amount);
  } catch {
    const number = new Intl.NumberFormat('en-US', { maximumFractionDigits: 4 }).format(amount);
    return `${number} ${code}`;
  }
}
