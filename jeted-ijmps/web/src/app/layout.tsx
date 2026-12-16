import type { Metadata } from "next";
import Link from "next/link";
import "./globals.css";
import { SessionNav } from "@/components/SessionNav";

export const metadata: Metadata = {
  title: { default: "JETED — Journal of Enterprise, Technology and Economic Development", template: "%s · JETED" },
  description: "Peer-reviewed research on enterprise, technology and economic development. University of Kigali.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <a className="skip" href="#main">Skip to content</a>
        <header className="site">
          <div className="bar">
            <Link className="brand" href="/">JETED · University of Kigali</Link>
            <nav aria-label="Main" className="row">
              <Link href="/articles">Articles</Link>
              <SessionNav />
            </nav>
          </div>
        </header>
        <main id="main">{children}</main>
        <footer className="site">
          Editorial office: <a href="mailto:JETED@uok.ac.rw">JETED@uok.ac.rw</a> · Placeholder styling until University of Kigali brand assets are supplied.
        </footer>
      </body>
    </html>
  );
}
