import assert from "node:assert/strict";
import { test } from "node:test";
import { decimals, detailPath, localTime, normalizeDnr, percent, plainText, slugify, truncate, url } from "../src/format.ts";

const check = <T>(f: (value: T) => unknown, cases: [T, unknown][]) => {
  for (const [value, expected] of cases) assert.equal(f(value), expected, String(value));
};

test("slugs", () =>
  check(slugify, [
    ["Åsa Öberg-Ek", "asa-oberg-ek"],
    ["Hanna Victoria Mörck", "hanna-victoria-morck"],
    ["  Per -  Olof (S) ", "per-olof-s"],
    ["O'Brien_", "obrien"],
    ["José Ibáñez", "jose-ibanez"],
  ]));

test("case numbers", () => {
  check(normalizeDnr, [
    ["KS2025/1122", "KS 2025/1122"],
    ["ks  2025/1122", "KS 2025/1122"],
    ["KSN-2025-00008", "KSN-2025-00008"],
  ]);
  assert.equal(detailPath.case("stockholms-stad", "ks 2018/1049"), "/arenden/stockholms-stad/KS 2018/1049/");
  assert.equal(url.case("stockholms-stad", "KS 2018/1049"), "/arenden/stockholms-stad/KS%202018/1049/");
});

test("long texts are cut to the given length", () => {
  assert.equal(truncate("åäö", 3), "åäö");
  assert.equal(truncate("åäöx", 3), "åä…");
  assert.equal(truncate("👍👍👍👍", 3), "👍👍…");
});

test("numbers", () => {
  assert.equal(decimals(0.756, 2), "0,76");
  assert.deepEqual([[1, 8], [3, 8], [1, 3], [2, 3], [1, 1]].map(([a, b]) => percent(a, b)), [12, 38, 33, 67, 100]);
});

test("times are Swedish, summer and winter", () =>
  check(localTime, [
    ["2026-10-14 21:15:34.194115", "2026-10-14 23:15"],
    ["2026-12-31 23:30:00", "2027-01-01 00:30"],
    [null, ""],
  ]));

test("plain text", () => assert.equal(plainText("## **Beslut**\n\n att  `x`"), "Beslut att x"));
