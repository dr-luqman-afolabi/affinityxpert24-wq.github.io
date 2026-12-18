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
        <div className="idbar">
          <div className="bar">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img className="uoklogo" src="/uok-logo.png" width={93} height={31} alt="University of Kigali" />
            <span className="pf"><strong>UoK Journals</strong><small>Scholarly Publishing Platform</small></span>
          </div>
        </div>
        <header className="site">
          <div className="bar">
            <Link className="brand" href="/">JETED<small>Journal of Enterprise, Technology and Economic Development</small></Link>
            <nav aria-label="Main" className="row">
              <Link href="/articles">Articles</Link>
              <SessionNav />
            </nav>
          </div>
        </header>
        <main id="main">{children}</main>
        <footer className="site">
          <div className="bar">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <span className="flogo"><img src="/uok-logo.png" width={93} height={31} alt="University of Kigali" /></span>
            <span>
              Editorial office: <a href="mailto:JETED@uok.ac.rw">JETED@uok.ac.rw</a><br />
              Colours and logo follow the University of Kigali website. They are to be confirmed against its brand guide.
            </span>
          </div>
        </footer>
      </body>
    </html>
  );
}
