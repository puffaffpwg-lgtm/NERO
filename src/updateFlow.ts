/** Download must verify signature/version before service shutdown is permitted. */
export async function installVerifiedUpdate(steps: {
  assertIdle: () => void;
  assertDiscordStopped: () => Promise<void>;
  download: () => Promise<void>;
  shutdown: () => Promise<void>;
  install: () => Promise<void>;
}): Promise<void> {
  steps.assertIdle();
  await steps.assertDiscordStopped();
  await steps.download();
  steps.assertIdle();
  await steps.assertDiscordStopped();
  await steps.shutdown();
  await steps.install();
}
