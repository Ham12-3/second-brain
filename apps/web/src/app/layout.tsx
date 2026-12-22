import type { Metadata } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import "./globals.css";

import Link from "next/link";
import { Suspense } from "react";

import { logout } from "@/app/login/actions";
import { getAppName } from "@/lib/api";

async function AppName() {
  return (await getAppName()) ?? "Second brain";
}

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export async function generateMetadata(): Promise<Metadata> {
  // The product name comes from the API (APP_NAME), so it lives in one place.
  "use cache";
  const name = await getAppName();
  return { title: name ?? "Second brain", description: "Your personal second brain" };
}

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}>
      <body className="flex min-h-full flex-col">
        <header className="border-b">
          <nav className="mx-auto flex w-full max-w-3xl items-center gap-4 px-6 py-3 text-sm">
            <Link href="/" className="font-semibold">
              <Suspense fallback="Second brain">
                <AppName />
              </Suspense>
            </Link>
            <Link href="/chat" className="text-muted-foreground hover:text-foreground">
              Chat
            </Link>
            <Link href="/inbox" className="text-muted-foreground hover:text-foreground">
              Inbox
            </Link>
            <Link href="/notes" className="text-muted-foreground hover:text-foreground">
              Notes
            </Link>
            <Link href="/entities" className="text-muted-foreground hover:text-foreground">
              People &amp; projects
            </Link>
            <Link href="/briefs" className="text-muted-foreground hover:text-foreground">
              Briefs
            </Link>
            <Link href="/approvals" className="text-muted-foreground hover:text-foreground">
              Approvals
            </Link>
            <Link href="/runs" className="text-muted-foreground hover:text-foreground">
              Runs
            </Link>
            <form action={logout} className="ml-auto">
              <button type="submit" className="text-muted-foreground hover:text-foreground">
                Sign out
              </button>
            </form>
          </nav>
        </header>
        {children}
      </body>
    </html>
  );
}
