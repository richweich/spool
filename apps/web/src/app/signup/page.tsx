import type { Metadata } from "next";
import { Suspense } from "react";

import { AuthForm, AuthFormFromUrl } from "@/components/auth-form";

export const metadata: Metadata = { title: "Sign up" };

export default function SignupPage() {
  return (
    <Suspense fallback={<AuthForm mode="signup" />}>
      <AuthFormFromUrl mode="signup" />
    </Suspense>
  );
}
