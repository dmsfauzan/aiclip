import type { Metadata } from "next";
import "./globals.css";
import { Sidebar } from "@/components/sidebar";
import { EngineProvider } from "@/components/engine-provider";
import { Toaster } from "@/components/toaster";
export const metadata: Metadata = {
  title: "Clipforge — Local AI Clipper Studio",
  description: "Tempa klip, siap posting. Local-first AI video clipping studio.",
  icons: { icon: { url: "/clipforge-logo.svg", type: "image/svg+xml" }, shortcut: "/clipforge-logo.svg", apple: "/apple-icon.png" },
};
const THEME_SCRIPT = `try{var t=localStorage.getItem('clipforge:theme');if(t==='light'){document.documentElement.classList.remove('dark');}else{document.documentElement.classList.add('dark');}}catch(e){}`;
export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) { return <html lang="id" className="dark" suppressHydrationWarning><head><script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} /></head><body><EngineProvider><Sidebar/><main className="min-h-screen lg:pl-64"><div className="mx-auto max-w-[1500px] p-5 sm:p-8">{children}</div></main><Toaster /></EngineProvider></body></html>; }
