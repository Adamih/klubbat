import assert from "node:assert/strict";
import { test } from "node:test";
import { meetingPage, meetingsPage } from "../src/templates/pages.ts";
import type { MeetingPage } from "../src/types.ts";

const MEETING: MeetingPage = {
  id: 1,
  title: "Kommunfullmäktige 27 januari",
  date: "2025-01-27",
  body: "Kommunfullmäktige",
  authority: "Uppsala kommun",
  sourceUrl: "https://example.se/mote/",
  agenda: [],
  documents: [],
};

test("agenda items lead to their pages, with or without a number", () => {
  const item = { dnr: null, decisions: [], votes: [] };
  const html = String(
    meetingPage({
      ...MEETING,
      agenda: [
        { ...item, id: 7, number: 5, numberEnd: 6, title: "Ny skola" },
        { ...item, id: 8, number: null, numberEnd: null, title: "Frågestund" },
      ],
    }),
  );
  assert.match(html, /<a href="\/arende\/7\/">Punkt 5–6<\/a>: Ny skola/);
  assert.match(html, /<a href="\/arende\/8\/">Frågestund<\/a>/);
});

test("an empty meeting list says so", () => assert.match(String(meetingsPage([])), /Inga möten att visa ännu/));
