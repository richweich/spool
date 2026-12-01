/** The message to show for a failed API call. Every store-api error looks like
 * {"error": {"code", "message"}} and its message is written for customers; anything else (an
 * error page from a proxy in front of the API) gets a generic one. */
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
