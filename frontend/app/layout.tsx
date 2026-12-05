import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import { Geist, Geist_Mono } from "next/font/google";
import "./globals.css";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "Escrow · 사람과 사람 사이, 안심을 잇다",
  description: "거래 등록과 초대부터 입금 확인, 상품 발송, 구매확정까지. 서로의 안심을 잇는 중고거래 에스크로 서비스.",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
};

const themeInitScript = `try{var v=localStorage.getItem("color-scheme");if(v==="light"||v==="dark"){document.documentElement.dataset.theme=v;var m=document.querySelector('meta[name="color-scheme"]');if(m)m.content=v;}}catch(e){}`;

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html
      lang="ko"
      suppressHydrationWarning
      className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}
    >
      <head>
        <meta name="color-scheme" content="light dark" />
        <script dangerouslySetInnerHTML={{ __html: themeInitScript }} />
      </head>
      <body className="min-h-full flex flex-col">
        {process.env.PUBLIC_DEMO === "true" && (
          <aside className="border-b border-[var(--border)] bg-[var(--blue-soft)] px-4 py-2 text-center text-xs leading-relaxed text-[var(--foreground)]">
            공개 데모 · 실제 결제·송금·배송은 발생하지 않습니다. 가상의 계정·배송 정보를 사용해 주세요.
          </aside>
        )}
        {children}
      </body>
    </html>
  );
}
