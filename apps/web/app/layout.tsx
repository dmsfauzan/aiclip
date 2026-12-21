import type { Metadata } from "next";
import "./globals.css";
import { Sidebar } from "@/components/sidebar";
import { EngineProvider } from "@/components/engine-provider";
import { Toaster } from "@/components/toaster";
export const metadata: Metadata = { title: "ClipForge · Local AI Studio", description: "Local-first AI Video Clipper" };
export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) { return <html lang="id" className="dark"><body><EngineProvider><Sidebar/><main className="min-h-screen lg:pl-64"><div className="mx-auto max-w-[1500px] p-5 sm:p-8">{children}</div></main><Toaster /></EngineProvider></body></html>; }
