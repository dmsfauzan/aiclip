"use client";
import { create } from "zustand";

export type ToastTone = "success" | "error" | "info";
export type ToastItem = { id: number; message: string; tone: ToastTone };

type ToastState = { toasts: ToastItem[]; push: (message: string, tone?: ToastTone, durationMs?: number) => void; dismiss: (id: number) => void };

let sequence = 0;

export const useToastStore = create<ToastState>((set, get) => ({
  toasts: [],
  push: (message, tone = "info", durationMs = 5500) => {
    const id = ++sequence;
    set({ toasts: [...get().toasts.slice(-3), { id, message, tone }] });
    if (durationMs > 0) window.setTimeout(() => get().dismiss(id), durationMs);
  },
  dismiss: (id) => set({ toasts: get().toasts.filter((item) => item.id !== id) }),
}));

export function toast(message: string, tone: ToastTone = "info") {
  useToastStore.getState().push(message, tone);
}
