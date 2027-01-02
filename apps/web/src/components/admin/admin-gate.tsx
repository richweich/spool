import Link from "next/link";

import { Button } from "@/components/ui/button";

/**
 * What an admin page shows instead of its content when the API says no: 401 (signed out, or
 * the session ended) or 403 (signed in, not an admin). The API decides, not this page: the
 * role on screen could be stale, the one on the server isn't.
 */
export function AdminGate({ status, next }: { status: 401 | 403; next: string }) {
  if (status === 403) {
    return (
      <p role="alert" className="text-muted-foreground">
        This page is for Spool&apos;s admins.
      </p>
    );
  }
  return (
    <div className="flex flex-col items-start gap-4">
      <p role="alert" className="text-muted-foreground">
        Log in with an admin account to see this page.
      </p>
      <Button asChild>
        <Link href={`/login?next=${encodeURIComponent(next)}`}>Log in</Link>
      </Button>
    </div>
  );
}
