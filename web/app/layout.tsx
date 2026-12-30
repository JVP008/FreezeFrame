import type { Metadata } from "next";
import "@fontsource-variable/dm-sans";
import "@fontsource-variable/inter";
import "./style.css";

export const metadata: Metadata = {
  title: "FreezeFrame — Precision Payment Hold Intelligence",
  description:
    "Static product showcase illustrating time-bounded relay detection, response-delay impact, and targeted hold comparisons on a fictional 09:08 UTC snapshot.",
};

const themeScript = `(function(){try{var t=localStorage.getItem('ff-theme');document.documentElement.dataset.theme=t==='dark'?'dark':'light';}catch(e){document.documentElement.dataset.theme='light';}})();`;

export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <html
      lang="en"
      data-theme="light"
      className="ff-fonts"
      suppressHydrationWarning
    >
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeScript }} />
      </head>
      <body>{children}</body>
    </html>
  );
}
