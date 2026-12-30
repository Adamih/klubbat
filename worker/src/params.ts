// Reading query parameters. Unusable values count as not given.

export function text(params: URLSearchParams, name: string): string | null {
  return params.getAll(name).at(-1)?.trim() || null;
}

export function integer(params: URLSearchParams, name: string): number | null {
  const raw = text(params, name);
  return raw && /^[+-]?\d{1,15}$/.test(raw) ? Number(raw) : null;
}

export function date(params: URLSearchParams, name: string): string | null {
  const raw = text(params, name);
  if (!raw || !/^\d{4}-\d{2}-\d{2}$/.test(raw)) return null;
  const parsed = new Date(`${raw}T00:00:00Z`);
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().startsWith(raw) ? raw : null;
}

/** Collects bound values and hands out their placeholders. */
export class Bindings {
  readonly values: (string | number)[] = [];
  add(value: string | number): string {
    this.values.push(value);
    return `?${this.values.length}`;
  }
}
