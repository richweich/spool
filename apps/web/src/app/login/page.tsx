import type { Metadata } from "next";
import { Suspense } from "react";

import { AuthForm, AuthFormFromUrl } from "@/components/auth-form";

export const metadata: Metadata = { title: "Log in" };

export default function LoginPage() {
  return (
    <Suspense fallback={<AuthForm mode="login" />}>
      <AuthFormFromUrl mode="login" />
    </Suspense>
  );
}
