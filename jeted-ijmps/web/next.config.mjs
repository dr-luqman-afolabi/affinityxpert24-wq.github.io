/** The browser talks to ONE origin: this app. /api/v1/* is forwarded to the IJMPS API, so the session cookie stays first-party
 *  and no CORS is needed. In production the University's web server (Nginx/IIS) does this forwarding instead and these rewrites
 *  are simply never reached. */
const API = process.env.JETED_API_URL ?? "http://127.0.0.1:8000";

/** @type {import('next').NextConfig} */
const nextConfig = {
  poweredByHeader: false,
  async rewrites() {
    return [{ source: "/api/v1/:path*", destination: `${API}/api/v1/:path*` }];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
        ],
      },
    ];
  },
};
export default nextConfig;
