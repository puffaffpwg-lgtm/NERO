const paths: Record<string, string> = {
  route: "M7 10V7a5 5 0 0 1 10 0v3M5 10h14v11H5ZM12 14v3",
  eye: "M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Zm10-3a3 3 0 1 0 0 6 3 3 0 0 0 0-6",
  home: "M3 10 12 3l9 7M5 9v12h5v-7h4v7h5V9",
  history: "M3 10a9 9 0 1 1 2 9M3 4v6h6M12 7v5l3 2",
  memory: "M12 3 3 8l9 5 9-5-9-5ZM3 12l9 5 9-5M3 16l9 5 9-5",
  discord: "M7 5 4 6 2 17l5 3 2-3h6l2 3 5-3-2-11-3-1M8 11v3m8-3v3M7 17h10",
  actions: "m13 2-9 12h7l-1 8 10-13h-7l1-7Z",
  settings: "M9 3h6l1 4 4 1v7l-4 1-1 5H9l-1-5-4-1V8l4-1 1-4ZM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6",
  mic: "M9 5a3 3 0 0 1 6 0v7a3 3 0 0 1-6 0V5ZM5 11v1a7 7 0 0 0 14 0v-1M12 19v3m-4 0h8",
  arrow: "M12 20V4m-6 6 6-6 6 6",
};
export default function InterfaceIcon({ name }: { name: string }) {
  return <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[name] ?? paths.home} /></svg>;
}
