/** The message to show for a failed API call. store-api errors look like
 * {"error": {"code", "message"}} and their messages are written for customers; anything else
 * (FastAPI's 422 format until S1 moves it into ours, a proxy error page) gets a generic one. */
export function errorMessage(error: unknown): string {
  if (typeof error === "object" && error !== null && "error" in error) {
    const detail = (error as { error: unknown }).error;
    if (typeof detail === "object" && detail !== null && "message" in detail) {
      const message = (detail as { message: unknown }).message;
      if (typeof message === "string" && message) return message;
    }
  }
  return "Something went wrong. Please try again.";
}

export const UNREACHABLE = "Can't reach the store right now. Please try again in a moment.";
