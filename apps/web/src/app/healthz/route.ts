// Liveness and readiness for the web container. The web app renders without the API (the
// footer shows when the API is down), so readiness doesn't check store-api.
export function GET() {
  return Response.json({ status: "ok" });
}
