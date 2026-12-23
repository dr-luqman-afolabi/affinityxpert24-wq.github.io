"use client";
import { use } from "react";
import { Wizard } from "@/components/wizard/Wizard";

export default function SubmissionPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return <Wizard id={id} />;
}
