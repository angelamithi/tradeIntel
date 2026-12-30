import { create } from "zustand";

/** Interface state only. Server data belongs to TanStack Query. */
export const useUi = create<{ menuOpen: boolean; setMenuOpen: (open: boolean) => void }>((set) => ({
  menuOpen: false,
  setMenuOpen: (menuOpen) => set({ menuOpen }),
}));
