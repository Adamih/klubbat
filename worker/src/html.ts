// Small helpers for filling in the page shells rendered by Django
// (website/publish.py).

/** Escape text for HTML, with the same entities as Django. */
export function escapeHtml(text: string): string {
  const entities: Record<string, string> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#x27;" };
  return text.replace(/[&<>"']/g, (char) => entities[char]);
}

/** Put html into the shell's empty <!--slot:name--> section. */
export function fillSlot(page: string, name: string, html: string): string {
  const marker = `<!--slot:${name}-->`;
  if (!page.includes(marker)) throw new Error(`The page shell has no slot "${name}"`);
  return page.replace(marker, () => marker + html);
}

/** Mark the option with this value as selected in the <select> called name. */
export function selectOption(page: string, name: string, value: string | null): string {
  const start = page.indexOf(`<select name="${name}">`);
  if (start < 0 || !value) return page;
  const end = page.indexOf("</select>", start);
  const options = page.slice(start, end).replace(/ selected>/g, " >");
  const option = `<option value="${escapeHtml(value)}" `;
  return page.slice(0, start) + options.replace(option + ">", () => option + "selected>") + page.slice(end);
}

/** Set the value of the <input> called name. */
export function setInput(page: string, name: string, value: string | null): string {
  if (!value) return page;
  return page.replace(`name="${name}" value=""`, () => `name="${name}" value="${escapeHtml(value)}"`);
}

/** The query string without the given parameters, ready for a "?...&sida=" link
 * and written the way Django writes it. */
export function queryWithout(params: URLSearchParams, ...names: string[]): string {
  const rest = new URLSearchParams(params);
  for (const name of names) rest.delete(name);
  return escapeHtml(rest.toString().replaceAll("*", "%2A").replaceAll("%7E", "~"));
}
