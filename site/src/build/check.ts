// Compares a running site with the last build, and tries the Worker's pages.

import { readFileSync } from "node:fs";
import path from "node:path";
import { filesIn } from "./assets.ts";
import { Problem } from "./wrangler.ts";

/** Pages the Worker puts together, and something each must contain. */
const DYNAMIC: Record<string, string> = {
  "/?q=skola": '<li class="result">',
  "/rostningar/": '<li class="vote-row">',
  "/beslut/": '<li class="decision-row">',
};

function pick<T>(items: T[], count: number): T[] {
  if (!count || count >= items.length) return items;
  return items.map((item) => [Math.random(), item] as const).sort((a, b) => a[0] - b[0]).slice(0, count).map(([, item]) => item);
}

/** sample: how many pages to compare; 0 for all. */
export async function check(site: string, out: string, sample: number): Promise<void> {
  const files = (await filesIn(out)).filter((name) => name.endsWith("index.html"));
  if (!files.length) throw new Problem("Nothing has been built here. Run: npm run build");
  const root = site.replace(/\/+$/, "");
  // Meeting pages link to agenda items, and those to cases.
  const meetings = files.filter((name) => /^moter\/\d/.test(name)).map((name) => readFileSync(path.join(out, name), "utf8"));
  const items = [...new Set(meetings.flatMap((page) => page.match(/\/arende\/\d+\//g) ?? []))];

  const expected = new Map<string, (body: Buffer) => string | null>();
  for (const [address, part] of Object.entries(DYNAMIC)) {
    expected.set(address, (body) => (body.includes(part) ? null : "no rows"));
  }
  for (const address of pick(items, Math.ceil(sample / 5))) {
    expected.set(address, (body) => (body.includes("<h2>Dokument</h2>") ? null : "not an agenda item"));
  }
  for (const name of pick(files, sample)) {
    const address = encodeURI(`/${name.replace(/index\.html$/, "")}`);
    expected.set(address, (body) => (body.equals(readFileSync(path.join(out, name))) ? null : "not the page built here"));
  }

  const problems: string[] = [];
  const queue = expected.entries();
  const worker = async () => {
    for (const [address, problemWith] of queue) {
      try {
        const response = await fetch(root + address, { signal: AbortSignal.timeout(60_000) });
        const body = Buffer.from(await response.arrayBuffer());
        const problem = response.status === 200 ? problemWith(body) : `status ${response.status}`;
        if (problem) problems.push(`${address}: ${problem}`);
      } catch (error) {
        problems.push(`${address}: ${error}`);
      }
    }
  };
  await Promise.all(Array.from({ length: 6 }, worker));
  if (problems.length) {
    throw new Problem([...problems.slice(0, 20), `${problems.length} of ${expected.size} pages are wrong.`].join("\n"));
  }
  console.log(`${expected.size} pages, with search and lists: all correct.`);
}
