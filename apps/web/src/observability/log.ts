// JSON logs on stdout in store-api's shape (event, level, logger, timestamp + fields), so both
// services can be searched and parsed the same way.
type Level = "info" | "warning" | "error";

export function log(level: Level, event: string, fields: Record<string, unknown> = {}): void {
  const line = { ...fields, event, level, logger: "web", timestamp: new Date().toISOString() };
  (level === "error" ? process.stderr : process.stdout).write(`${JSON.stringify(line)}\n`);
}
