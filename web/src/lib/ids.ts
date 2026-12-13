/** Server IDs are ULIDs (Crockford base32, 26 characters). Check one before putting it in a URL. */
const ULID = /^[0-9A-HJKMNP-TV-Z]{26}$/;

export function isUlid(value: string | null | undefined): value is string {
  return typeof value === "string" && ULID.test(value);
}
