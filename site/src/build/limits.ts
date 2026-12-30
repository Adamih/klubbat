// Stop before anything is uploaded if it would not fit Cloudflare's free plan.

import type { Assets } from "./assets.ts";
import type { Export } from "./d1.ts";

const MAX_FILES = 20_000;
const MAX_FILE_BYTES = 25 * 1024 * 1024;
const MAX_DATABASE_BYTES = 500_000_000;
const MAX_ROWS_PER_DAY = 100_000;
// D1 stores the exported SQL with the search index on top: measured 294 MB for 180 MB.
const DATABASE_BYTES_PER_SQL_BYTE = 1.7;

/** What is over a limit, and what is close to one. */
export function checkLimits(
  assets: Pick<Assets, "files" | "largest">,
  database: Pick<Export, "rows" | "bytes">,
  info: { database_size: number; rows_written_24h: number },
  replaces: boolean,
): { problems: string[]; warnings: string[] } {
  const size = database.bytes * DATABASE_BYTES_PER_SQL_BYTE + (replaces ? 0 : info.database_size);
  // Past the daily limit D1 also stops answering searches. The limit is per UTC
  // day; counting the last 24 hours errs on the safe side.
  const rows = database.rows ? database.rows + info.rows_written_24h : 0;
  const problems: string[] = [];
  const warnings: string[] = [];
  const checks: [string, number, number][] = [
    ["files on the site", assets.files + 1, MAX_FILES],
    ["bytes in the largest page", assets.largest, MAX_FILE_BYTES],
    ["bytes in the database (estimate)", Math.round(size), MAX_DATABASE_BYTES],
    ["database rows written within 24 hours", rows, MAX_ROWS_PER_DAY],
  ];
  for (const [what, value, limit] of checks) {
    const line = `${what}: ${value.toLocaleString("en")} of ${limit.toLocaleString("en")}`;
    if (value > limit) problems.push(line);
    else if (value > limit * 0.8) warnings.push(line);
  }
  return { problems, warnings };
}
