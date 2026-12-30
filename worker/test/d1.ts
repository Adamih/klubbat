// D1 is SQLite, so the tests run the Worker's real queries on Node's SQLite.
import { DatabaseSync, type SQLInputValue } from "node:sqlite";

class Statement {
  readonly db: DatabaseSync;
  readonly sql: string;
  readonly values: SQLInputValue[];
  constructor(db: DatabaseSync, sql: string, values: SQLInputValue[] = []) {
    this.db = db;
    this.sql = sql;
    this.values = values;
  }
  bind(...values: SQLInputValue[]) {
    return new Statement(this.db, this.sql, values);
  }
  async all() {
    return { results: this.db.prepare(this.sql).all(...this.values) };
  }
  async first(column?: string) {
    const row = this.db.prepare(this.sql).get(...this.values);
    return row ? (column ? row[column] : row) : null;
  }
}

/** The parts of D1's interface that the Worker uses. */
export function asD1(db: DatabaseSync): D1Database {
  return {
    prepare: (sql: string) => new Statement(db, sql),
    batch: (statements: Statement[]) => Promise.all(statements.map((statement) => statement.all())),
  } as unknown as D1Database;
}
