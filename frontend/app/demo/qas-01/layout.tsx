import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Escrow · QAS-01 신뢰성 데모",
  description: "반품 운송장 접수와 자동 지급 경합을 검증하는 기술 시연 화면",
};

export default function DemoLayout({ children }: { children: React.ReactNode }) {
  return children;
}
