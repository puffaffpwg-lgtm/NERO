export type AppId = "notepad" | "calculator" | "paint";
export type ActionPermissions = {
  enabled: boolean;
  launch: boolean;
  activate: boolean;
  volume: boolean;
  registered_apps: AppId[];
};
export type ActionSnapshot = {
  permissions: ActionPermissions;
  applications: { id: AppId; name: string }[];
  audit: { time: string; action: string; status: string; actor: string }[];
};

export async function changeActionPermissions(
  previous: ActionPermissions,
  next: ActionPermissions,
  confirm: () => boolean,
  save: (payload: { permissions: ActionPermissions; confirmed: boolean }) => Promise<ActionSnapshot & { status: string }>,
) {
  const expands = (["enabled", "launch", "activate", "volume"] as const).some(key => next[key] && !previous[key])
    || next.registered_apps.some(id => !previous.registered_apps.includes(id));
  if (expands && !confirm()) return null;
  return save({ permissions: next, confirmed: expands });
}
