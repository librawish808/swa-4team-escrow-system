import type { Metadata } from "next";
export const metadata: Metadata = { title: "내 거래 · Escrow", description: "내 에스크로 거래와 입금, 배송, 정산 상태를 확인하세요." };
export default function TransactionsLayout({ children }: { children: React.ReactNode }) { return children; }
