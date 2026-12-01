/** Navigation state that keeps the phone drawer open: picking an area on the rail
 * shows its first channel behind the drawer while the user browses its channels. */
export const BROWSING = { browsing: true } as const;

export function isBrowsing(state: unknown): boolean {
  return (
    typeof state === "object" &&
    state !== null &&
    (state as { browsing?: unknown }).browsing === true
  );
}
