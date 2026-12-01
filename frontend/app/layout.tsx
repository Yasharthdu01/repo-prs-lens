import type { Metadata } from "next";
import Link from "next/link";
import "./globals.css";

export const metadata: Metadata = {
  title: "RepoLens",
  description: "Understand any GitHub repo: dependency graph, explanations, Q&A and PR reviews with impact analysis.",
};

function Logo() {
  return (
    <svg width="28" height="28" viewBox="0 0 28 28" aria-hidden="true">
      <rect x="1" y="1" width="26" height="26" rx="7" fill="#18181B" />
      <circle cx="9" cy="10" r="3" fill="#fff" />
      <circle cx="19" cy="9" r="3" fill="#fff" />
      <circle cx="14" cy="19" r="3" fill="#A5B4FC" />
      <path d="M11 11.5L13 17M17 11L15 17" stroke="#fff" strokeWidth="1.5" />
    </svg>
  );
}

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen font-sans antialiased">
        <header className="border-b border-zinc-200 bg-white">
          <div className="mx-auto flex max-w-6xl items-center gap-3 px-6 py-3.5">
            <Link href="/" className="flex items-center gap-2.5">
              <Logo />
              <span className="text-xl font-semibold tracking-tight">RepoLens</span>
            </Link>
          </div>
        </header>
        <main className="mx-auto max-w-6xl px-6 pb-16 pt-7">{children}</main>
      </body>
    </html>
  );
}
