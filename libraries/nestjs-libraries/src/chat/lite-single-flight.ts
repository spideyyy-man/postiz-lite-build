// Cache an in-flight initialization, not only its completed result.
// Failure clears the cache so a later legitimate request can retry.
export function createSingleFlight<T>() {
  let pending: Promise<T> | undefined;
  return {
    get(factory: () => Promise<T>): Promise<T> {
      if (!pending) {
        pending = Promise.resolve().then(factory).catch(error => {
          pending = undefined;
          throw error;
        });
      }
      return pending;
    },
  };
}
export function shouldStartMcp(env: Record<string, string | undefined>) {
  return !(env.CONTENT_OS_LITE === 'true' && env.CONTENT_OS_LITE_MCP === 'off');
}
