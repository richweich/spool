import type { Metadata } from "next";
import { Suspense } from "react";

import { DetailSkeleton, ReviewDetail } from "@/components/admin/review-detail";

export const metadata: Metadata = { title: "Review" };

type Props = PageProps<"/admin/reviews/[orderId]">;

// The page is static; only the order ID comes from the request (inside <Suspense>, like /p/[slug]).
export default function ReviewPage({ params }: Props) {
  return (
    <section className="mx-auto flex w-full max-w-6xl flex-col gap-8 px-4 py-12 sm:px-6 sm:py-16">
      <Suspense fallback={<DetailSkeleton />}>
        <Review params={params} />
      </Suspense>
    </section>
  );
}

async function Review({ params }: Pick<Props, "params">) {
  return <ReviewDetail orderId={(await params).orderId} />;
}
