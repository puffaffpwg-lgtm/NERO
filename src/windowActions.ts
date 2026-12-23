export type WindowAction = "minimize" | "maximize" | "close";
export type WindowControls = {
  minimize(): Promise<void>;
  toggleMaximize(): Promise<void>;
  isMaximized(): Promise<boolean>;
  close(): Promise<void>;
};

export async function performWindowAction(window: WindowControls, action: WindowAction): Promise<boolean | undefined> {
  switch (action) {
    case "minimize": await window.minimize(); return;
    case "maximize": await window.toggleMaximize(); return window.isMaximized();
    case "close": await window.close(); return;
    default: throw new Error("unsupported_window_action");
  }
}
