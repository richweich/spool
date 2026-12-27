"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useId, useState, useSyncExternalStore } from "react";

import { useSession } from "@/components/session-provider";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api/client";
import { UNREACHABLE, errorMessage } from "@/lib/api/errors";
import { safeNextPath, withNext } from "@/lib/next-path";

const COPY = {
  login: {
    title: "Welcome back",
    intro: "Log in to send something across the miles.",
    submit: "Log in",
    pending: "Logging in…",
    switchText: "New to Spool?",
    switchLink: { href: "/signup", label: "Create an account" },
  },
  signup: {
    title: "Create your account",
    intro: "One account for everything you send.",
    submit: "Create account",
    pending: "Creating account…",
    switchText: "Already have an account?",
    switchLink: { href: "/login", label: "Log in" },
  },
} as const;

// Mirrors store-api's SignupRequest (10..128); the server checks again either way.
const PASSWORD_MIN = 10;
const PASSWORD_MAX = 128;

type Mode = "login" | "signup";

const noSubscription = () => () => {};

/** Where to go afterwards: `?next=`, checked by safeNextPath, or null. Read from the location
 * after hydration (the server renders without it), not with useSearchParams: that needs a
 * <Suspense> whose fallback form is swapped for a new one once the page loads, wiping whatever
 * the visitor (or their password manager) had typed into the first. */
function useNextPath(): string | null {
  const search = useSyncExternalStore(
    noSubscription,
    () => window.location.search,
    () => "",
  );
  return safeNextPath(new URLSearchParams(search).get("next"));
}

/** Log in or sign up, then go to `?next=` (see useNextPath) or home. */
export function AuthForm({ mode }: { mode: Mode }) {
  const copy = COPY[mode];
  const next = useNextPath();
  const router = useRouter();
  const { session, setUser } = useSession();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ids = { email: useId(), password: useId(), hint: useId(), error: useId() };

  // Already signed in (a bookmark, the back button): nothing to do here.
  useEffect(() => {
    if (session.status === "signed-in" && !pending) router.replace(next ?? "/");
  }, [session.status, pending, router, next]);

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const body = { email: String(form.get("email")), password: String(form.get("password")) };
    setPending(true);
    setError(null);
    try {
      const { data, error } =
        mode === "login"
          ? await api.POST("/api/auth/login", { body })
          : await api.POST("/api/auth/signup", { body });
      if (data) {
        setUser(data);
        router.push(next ?? "/");
        return; // keep the button disabled until the next page renders
      }
      setError(errorMessage(error));
    } catch {
      setError(UNREACHABLE);
    }
    setPending(false);
  }

  return (
    <section className="mx-auto flex w-full max-w-sm flex-1 flex-col justify-center gap-8 px-4 py-16">
      <div className="flex flex-col gap-2">
        <h1 className="font-display text-3xl font-semibold tracking-tight">{copy.title}</h1>
        <p className="text-sm text-muted-foreground">{copy.intro}</p>
      </div>

      <form
        className="flex flex-col gap-5"
        onSubmit={onSubmit}
        // Editing a field is a new attempt: drop the old error and the red outlines with it.
        onInput={() => setError(null)}
        aria-describedby={error ? ids.error : undefined}
      >
        <div className="flex flex-col gap-2">
          <Label htmlFor={ids.email}>Email</Label>
          <Input
            id={ids.email}
            name="email"
            type="email"
            autoComplete="email"
            required
            aria-invalid={error ? true : undefined}
          />
        </div>
        <div className="flex flex-col gap-2">
          <Label htmlFor={ids.password}>Password</Label>
          <Input
            id={ids.password}
            name="password"
            type="password"
            autoComplete={mode === "login" ? "current-password" : "new-password"}
            required
            minLength={mode === "signup" ? PASSWORD_MIN : undefined}
            maxLength={PASSWORD_MAX}
            aria-describedby={mode === "signup" ? ids.hint : undefined}
            aria-invalid={error ? true : undefined}
          />
          {mode === "signup" && (
            <p id={ids.hint} className="text-xs text-muted-foreground">
              At least {PASSWORD_MIN} characters.
            </p>
          )}
        </div>

        {error && (
          <p id={ids.error} role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}

        <Button type="submit" disabled={pending}>
          {pending ? copy.pending : copy.submit}
        </Button>
      </form>

      <p className="text-sm text-muted-foreground">
        {copy.switchText}{" "}
        <Link
          href={withNext(copy.switchLink.href, next)}
          className="font-medium text-foreground underline underline-offset-4"
        >
          {copy.switchLink.label}
        </Link>
      </p>
    </section>
  );
}
