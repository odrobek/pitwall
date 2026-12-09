import "../style.css";

export const metadata = { title: process.env.NEXT_PUBLIC_DASHBOARD_NAME || "Pitwall" };

export default function RootLayout({ children }) {
  return <html lang="en"><body>{children}</body></html>;
}
